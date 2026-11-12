"""Crochet de Claude Code : traduit un evenement de hook pour la politique, ferme.

Lance par le moteur a chaque evenement rendu par `rendu_claude_code.rendre_hooks`,
en `python -I -m sophia.crochet_claude_code <evenement> --execution <rep> --journal
<rep> --principal <agent>`, suivi pour le Lecteur de `--document <nom>`.
`--principal` est le fil principal attendu du profil, dans `agents.PRINCIPAUX` : le
seul que le crochet reconnaisse ; absent ou hors ensemble, tout evenement est
refuse, avec au mieux une ligne d'erreur interne sans principal. Absent, cette ligne
ne s'ecrit que pour la forme rendue avant `--principal` (`<evenement> --execution
<rep> --journal <rep>`) : tout autre argv est refuse sans ligne. `--document` nomme
le seul document de la boite que la session peut lire (`politique.decider`) ; il
n'est reconnu qu'apres `--principal` du Lecteur et au nom conforme (`NOM_DOCUMENT`),
sinon l'argv est refuse sans ligne. Sans lui, aucune lecture n'est permise. Il est
fige dans l'argv au rendu du profil : le crochet ne le lit ni dans un fichier ni
dans l'environnement. Sauf mention « lu » ou « mesure », ce qui est dit ici du
protocole vient de l'avis expert du registre V0-2a §1 (documentation lue, rien execute) : non verifie
ici, a confirmer par les mesures M7 a M11.

Protocole retenu : code 2 bloque l'appel et montre stderr au modele ; code 0 sans
sortie ne decide rien, les regles du moteur s'appliquent ensuite. Le crochet ne
rend donc jamais `allow` : il ne peut que restreindre. Ce qu'il ecrit sur stderr est
fixe, `sophia: refus <motif>`, sans rien de l'entree : stderr revient au modele.

Frontiere : ces garde-fous protegent contre le modele et contre les tiers ; ils ne
protegent pas contre du code arbitraire execute sous le compte de Sophia
(substitution, FUSE, ptrace). Le durcissement de deploiement et un ecrivain separe
sont hors de ce module.
"""

import os
import re
import signal
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import TextIO

from sophia.agents import (
    NOM_AGENT,
    PRINCIPAL_LECTEUR,
    PRINCIPAUX,
    DefinitionAgent,
    charger_agents,
    verifier_definitions,
)
from sophia.document import NOM_DOCUMENT
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    IDENTIFIANT,
    OUTIL,
    SESSION,
    Constat,
    Entree,
    Evenement,
    JournalIndisponible,
    LireAttributs,
    MotifInterne,
    SansObjet,
    borner,
    ecrire,
    empreinte,
    lire_attributs_fd,
)
from sophia.politique import (
    Appelant,
    ClasseAction,
    Decision,
    Deleguer,
    Inconnue,
    LireDocument,
    Motif,
    Operation,
    RendreSortie,
    Verdict,
    decider,
    refus,
)
from sophia.repertoires import BOITE_ENTREE
from sophia.sortie_lecteur import SortieRejetee, decoder_strict
from sophia.validation import CanalAbsent, valider

# Le seul principal dont l'argv porte `--document`.
_LECTEUR = PRINCIPAL_LECTEUR

AVANT_OUTIL = "PreToolUse"
DEMANDE_PERMISSION = "PermissionRequest"
APRES_OUTIL = "PostToolUse"
ECHEC_OUTIL = "PostToolUseFailure"
CHANGEMENT_CONFIG = "ConfigChange"
EVENEMENTS: Mapping[str, Evenement] = {
    AVANT_OUTIL: Evenement.AVANT_OUTIL,
    DEMANDE_PERMISSION: Evenement.DEMANDE_PERMISSION,
    APRES_OUTIL: Evenement.APRES_OUTIL,
    ECHEC_OUTIL: Evenement.ECHEC_OUTIL,
    CHANGEMENT_CONFIG: Evenement.CHANGEMENT_CONFIG,
}

TAILLE_MAX_ENTREE = 2**20
# PostToolUse et PostToolUseFailure portent le resultat de l'outil, donc le contenu
# d'un PDF lu (`document.TAILLE_MAX_PDF`, 4 Mio) : 8 Mio (2**23) est choisie d'apres
# elle (4/3 x 4 Mio en base64, ~5,33 Mio, plus la marge de l'enveloppe JSON) ; un banc
# tient l'inegalite. Decodage de 14 Mo mesure a ~26 ms (+27 Mio) le 2026-11-10.
TAILLE_MAX_ENTREE_APRES_OUTIL = 2**23
# Sous le timeout rendu (10 s) : le refus vient d'ici avant que le moteur abandonne.
ECHEANCE_S = 2.0
# Sans effet tant que le canal est absent ; borne basse de `valider`.
DELAI_VALIDATION_S = 1.0

# `permission_mode` connus (avis expert V0-2a §1, non verifie) ; un autre s'empreinte.
MODES = frozenset(
    {"default", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions"}
)
# Tout PreToolUse sous ces modes est refuse, quel que soit l'outil ou l'appelant
# (registre V0-2b2b, decision D4 : « auto » seul ; liste fermee des modes admis
# plus tard). Decide avant le chargement des definitions. Un PreToolUse dont
# l'entree meme est illisible (JSON ou evenement invalide) recoit `entree_invalide`,
# pas `mode_refuse` : le mode n'est lu que dans une entree valide.
MODES_REFUSES = frozenset({"auto"})
# Cles admises dans `tool_input` : un ensemble ferme, une cle de plus est refusee.
# Agent : avis expert §5, a confirmer par M11. Read : schema documente, non verifie.
CLES_LIRE = frozenset({"file_path", "offset", "limit"})
# `ARRIERE_PLAN` est exige, et seulement au booleen JSON `false` (registre V0-2b2b,
# decision D1) ; les autres cles d'Agent sont des chaines.
ARRIERE_PLAN = "run_in_background"
CLES_DELEGUER = frozenset({"description", "prompt", "subagent_type", ARRIERE_PLAN})

# StructuredOutput n'a pas d'ensemble : son entree est la sortie typee elle-meme,
# jugee a la reception par le contrat de sortie, pas ici (registre V0-2b2b, contrat
# SL2 point 3).

REFUS = "sophia: refus"
# PermissionRequest n'honore pas le code 2 : le refus passe par la decision JSON.
REFUS_PERMISSION = (
    '{"hookSpecificOutput":{"hookEventName":"PermissionRequest",'
    '"decision":{"behavior":"deny","message":"sophia: refus"}}}'
)


@dataclass(frozen=True)
class Issue:
    code: int
    stdout: str
    stderr: str


PERMIS = Issue(0, "", "")


def _refus(motif: Motif | MotifInterne | None) -> Issue:
    return Issue(2, "", REFUS if motif is None else f"{REFUS} {motif.value}")


def _issue_en_echec(evenement: str, motif: Motif | None = None) -> Issue:
    """Ce que rend un echec interne : le refus propre a l'evenement."""
    if evenement == DEMANDE_PERMISSION:
        return Issue(0, REFUS_PERMISSION, "")
    if evenement in (APRES_OUTIL, ECHEC_OUTIL):
        return PERMIS
    return _refus(motif)


def _appelant(donnees: Mapping[str, object], principal: str) -> Appelant:
    """Le fil principal n'a pas d'`agent_id` ; un sous-agent a les deux champs.

    Seul `principal`, le principal attendu, est reconnu comme fil principal : un
    autre `agent_type` sans `agent_id` est un appelant inconnu. Que le fil principal
    porte en `agent_type` le nom rendu dans le reglage `agent` est suppose (avis
    expert §1, M7) : sinon tout appel du principal est refuse.
    """
    agent_type = donnees.get("agent_type")
    if type(agent_type) is not str:
        return Appelant(None, False)
    if "agent_id" not in donnees:
        if agent_type == principal:
            return Appelant(agent_type, True)
        return Appelant(None, False)
    agent_id = donnees["agent_id"]
    if type(agent_id) is not str or not agent_id:
        return Appelant(None, False)
    return Appelant(agent_type, False)


def _entier_positif(entree: Mapping[str, object], cle: str, minimum: int) -> bool:
    valeur = entree.get(cle, minimum)
    return type(valeur) is int and valeur >= minimum


def _operation(outil: str, entree: Mapping[str, object]) -> Operation | None:
    """L'operation que demande `outil`, `None` si son entree est invalide.

    Seuls Read, Agent et StructuredOutput ont une traduction ; tout autre nom, a la
    casse ou au blanc pres, est une operation inconnue. De StructuredOutput, rien
    n'est lu : `entree` est deja un objet sous les bornes de `decoder_strict`.
    """
    if outil == "Read":
        chemin = entree.get("file_path")
        if (
            not entree.keys() <= CLES_LIRE
            or type(chemin) is not str
            # `Path` retire `//` interne, `/.` et la barre finale, mais conserve
            # `//` en tete (mesure Python 3.14.7, passe adverse 1 de V0-2b1) : la
            # politique, qui compare le chemin a son `realpath`, ne verrait plus
            # les premiers ; `//` en tete est refuse par cette comparaison. Le `file_path` recu doit donc etre deja normal
            # (contrat V0-2b1 C1 : `realpath(file_path) == file_path`).
            or str(Path(chemin)) != chemin
            or not _entier_positif(entree, "offset", 0)
            or not _entier_positif(entree, "limit", 1)
        ):
            return None
        return LireDocument(Path(chemin))
    if outil == "Agent":
        if (
            not entree.keys() <= CLES_DELEGUER
            # `is` : `0 == False`, et `decoder_strict` rend le singleton `False`
            # pour `false` (mesure le 2026-11-09, Python 3.14.7). Absente : `None`.
            or entree.get(ARRIERE_PLAN) is not False
            or not all(
                type(valeur) is str
                for cle, valeur in entree.items()
                if cle != ARRIERE_PLAN
            )
            or "subagent_type" not in entree
        ):
            return None
        return Deleguer(entree["subagent_type"])
    if outil == "StructuredOutput":
        return RendreSortie()
    return Inconnue(empreinte(outil))


def _nom_journal(appelant: Appelant) -> str:
    if appelant.principal:
        return APPELANT_PRINCIPAL
    return borner(appelant.nom, NOM_AGENT) if appelant.nom is not None else ABSENT


def _champ(donnees: Mapping[str, object], cle: str, grammaire: re.Pattern[str]) -> str:
    return borner(donnees[cle], grammaire) if cle in donnees else ABSENT


def _mode(donnees: Mapping[str, object]) -> str:
    if "permission_mode" not in donnees:
        return ABSENT
    mode = donnees["permission_mode"]
    return mode if mode in MODES else f"h:{empreinte(mode)}"


# Verdict, classe et motif d'une ligne : une `Decision`, un constat ou un refus fixe.
Consigne = tuple[
    Verdict | Constat, ClasseAction | SansObjet, Motif | MotifInterne | None
]
CONSTAT: Consigne = (Constat.CONSTATE, SansObjet.SANS_OBJET, None)
REFUS_FIXE: Consigne = (Verdict.REFUSE, SansObjet.SANS_OBJET, MotifInterne.REGLE_FIXE)


def _consigne(decision: Decision) -> Consigne:
    return decision.verdict, decision.classe, decision.motif


def _entree_journal(
    evenement: Evenement,
    donnees: Mapping[str, object],
    principal: str,
    appelant: Appelant,
    consigne: Consigne,
) -> Entree:
    outil_brut = donnees.get("tool_input", ABSENT)
    verdict, classe, motif = consigne
    return Entree(
        evenement=evenement,
        session=_champ(donnees, "session_id", SESSION),
        principal=principal,
        appelant=_nom_journal(appelant),
        outil=_champ(donnees, "tool_name", OUTIL),
        classe=classe,
        verdict=verdict,
        motif=motif,
        mode=_mode(donnees),
        empreinte_entree=ABSENT if outil_brut is ABSENT else empreinte(outil_brut),
        tool_use_id=_champ(donnees, "tool_use_id", IDENTIFIANT),
    )


def _journaliser(journal: Path, entree: Entree, lire_attributs: LireAttributs) -> bool:
    try:
        ecrire(journal, entree, lire_attributs=lire_attributs)
    except JournalIndisponible:
        return False
    return True


def _journaliser_erreur(
    journal: Path, evenement: str, principal: object, lire_attributs: LireAttributs
) -> None:
    """Au mieux, la ligne qui dit qu'une ligne manque : enumerations fixes, rien recu.

    Aucun champ ne vient de l'entree : ce qui a fait echouer la ligne attendue ne
    peut pas faire echouer celle-ci. `principal` n'y entre que s'il est dans
    `PRINCIPAUX`, `ABSENT` sinon.
    """
    if evenement not in EVENEMENTS:
        return
    if evenement in (APRES_OUTIL, ECHEC_OUTIL):
        verdict, classe = Constat.CONSTATE, SansObjet.SANS_OBJET
    else:
        verdict, classe = Verdict.REFUSE, ClasseAction.INCONNUE
    try:
        ecrire(
            journal,
            Entree(
                evenement=EVENEMENTS[evenement],
                session=ABSENT,
                principal=(
                    principal
                    if type(principal) is str and principal in PRINCIPAUX
                    else ABSENT
                ),
                appelant=ABSENT,
                outil=ABSENT,
                classe=classe,
                verdict=verdict,
                motif=MotifInterne.ERREUR_INTERNE,
                mode=ABSENT,
                empreinte_entree=ABSENT,
                tool_use_id=ABSENT,
            ),
            lire_attributs=lire_attributs,
        )
    except Exception:  # noqa: BLE001, S110 - au mieux : l'issue est deja fixee.
        pass


def _mode_refuse(donnees: Mapping[str, object]) -> bool:
    mode = donnees.get("permission_mode")
    return type(mode) is str and mode in MODES_REFUSES


def _decider(
    donnees: Mapping[str, object],
    *,
    execution: Path,
    principal: str,
    document: str | None,
    agents: tuple[DefinitionAgent, ...],
) -> tuple[Appelant, Decision]:
    appelant = _appelant(donnees, principal)
    outil = donnees.get("tool_name")
    entree = donnees.get("tool_input")
    if type(outil) is not str or not outil or type(entree) is not dict:
        return appelant, refus(ClasseAction.INCONNUE, Motif.ENTREE_INVALIDE)
    operation = _operation(outil, entree)
    if operation is None:
        return appelant, refus(ClasseAction.INCONNUE, Motif.ENTREE_INVALIDE)
    decision = decider(
        appelant,
        operation,
        agents=agents,
        boite=execution / BOITE_ENTREE,
        principal=principal,
        document=document,
    )
    if decision.verdict is Verdict.A_VALIDER:
        identifiant = donnees.get("tool_use_id")
        decision = valider(
            identifiant if type(identifiant) is str else "",
            decision.classe,
            CanalAbsent(),
            delai_s=DELAI_VALIDATION_S,
            horloge=time.monotonic,
        )
    return appelant, decision


def traiter(
    evenement: str,
    entree: bytes,
    *,
    execution: Path,
    journal: Path,
    principal: str,
    document: str | None = None,
    agents: Iterable[DefinitionAgent] | None = None,
    lire_attributs: LireAttributs = lire_attributs_fd,
) -> Issue:
    """L'issue de l'evenement `evenement` recu sur `entree`. Ne leve jamais.

    PreToolUse : permis seulement si la politique permet et que le journal a pris la
    decision, en ajout seul (`journal.ecrire`, `lire_attributs` : la lecture reelle,
    remplacable pour les bancs) ; tout autre cas est un refus, journalise au mieux.
    Sous un `permission_mode` de `MODES_REFUSES`, tout PreToolUse dont l'entree est
    valide est refuse (`MODE_REFUSE`) ; une entree invalide recoit `ENTREE_INVALIDE`,
    avant le refus du mode. Le refus de mode precede le chargement des definitions
    et la traduction de l'outil. Un permis que le journal n'a pas pris est suivi, au mieux, d'un
    refus du meme appel (`JOURNAL_INDISPONIBLE`, meme `tool_use_id`) : un `fsync`
    qui echoue laisse la ligne `permis` ecrite. Une ligne `permis` dit que la
    politique a permis et que
    la ligne s'est ecrite, pas que le moteur a execute l'appel : une echeance apres le
    `write`, une sortie impossible ou un signal qui tue le crochet la laissent seule,
    pour un appel que le code 2 (ou `onFailure`) bloque. Le journal peut donc compter
    un permis de trop ; il ne compte pas de refus pour un appel que le crochet a
    rendu permis. PermissionRequest :
    refus constant, journalise au mieux. ConfigChange : refus, la configuration ne
    change pas en cours de session. PostToolUse et PostToolUseFailure : constat
    journalise au mieux, rien ne se decide (l'outil a deja tourne). Une erreur
    interne donne le refus de l'evenement et, au mieux, une ligne `ERREUR_INTERNE`.
    `execution` est le repertoire d'execution resolu. `principal` : le principal
    attendu, seul fil principal reconnu et nomme sur chaque ligne ; hors
    `PRINCIPAUX`, rien n'est lu de l'entree et c'est l'erreur interne, sans principal
    au journal. `document` : le seul document que la session peut lire, `None` pour
    aucun ; nomme hors `NOM_DOCUMENT`, ou pour un autre principal que le Lecteur,
    c'est l'erreur interne, au principal nomme (`_journaliser_erreur`).
    StructuredOutput n'est permis qu'au fil principal qui a un contrat de sortie
    (`politique.decider`) ; son entree n'entre au journal que par son empreinte,
    comme toute autre.
    """
    try:
        if type(principal) is not str or principal not in PRINCIPAUX:
            raise ValueError("principal attendu hors ensemble")
        if document is not None and (
            type(document) is not str
            or not NOM_DOCUMENT.fullmatch(document)
            or principal != _LECTEUR
        ):
            raise ValueError("document hors forme, ou hors du Lecteur")
        return _traiter(
            evenement,
            entree,
            execution,
            journal,
            principal,
            document,
            agents,
            lire_attributs,
        )
    except Exception:  # noqa: BLE001 - echec ferme : toute erreur est un refus.
        _journaliser_erreur(journal, evenement, principal, lire_attributs)
        return _issue_en_echec(evenement)


def borne_entree(evenement: str) -> int:
    """La borne de stdin pour `evenement` : large apres l'outil, `TAILLE_MAX_ENTREE`
    pour tout autre, evenement inconnu compris."""
    if evenement in (APRES_OUTIL, ECHEC_OUTIL):
        return TAILLE_MAX_ENTREE_APRES_OUTIL
    return TAILLE_MAX_ENTREE


def _cle_de_controle(donnees: object) -> bool:
    """Vrai si une cle, a n'importe quel niveau, porte un caractere de controle."""
    pile = [donnees]
    while pile:
        courant = pile.pop()
        if type(courant) is dict:
            if any(not cle.isprintable() for cle in courant):
                return True
            pile.extend(courant.values())
        elif type(courant) is list:
            pile.extend(courant)
    return False


def _traiter(
    evenement: str,
    entree: bytes,
    execution: Path,
    journal: Path,
    principal: str,
    document: str | None,
    agents: Iterable[DefinitionAgent] | None,
    lire_attributs: LireAttributs,
) -> Issue:
    if evenement not in EVENEMENTS:
        return _refus(Motif.ENTREE_INVALIDE)
    apres_coup = evenement in (APRES_OUTIL, ECHEC_OUTIL)
    try:
        donnees = decoder_strict(entree, borne_entree(evenement))
    except SortieRejetee:
        donnees = None
    if (
        type(donnees) is not dict
        or donnees.get("hook_event_name") != evenement
        or _cle_de_controle(donnees)
    ):
        # Rien de l'entree n'est retenu : elle n'est meme pas un evenement valide.
        donnees = {}
        appelant = Appelant(None, False)
        if apres_coup:
            consigne = (Constat.CONSTATE, SansObjet.SANS_OBJET, Motif.ENTREE_INVALIDE)
        else:
            consigne = _consigne(refus(ClasseAction.INCONNUE, Motif.ENTREE_INVALIDE))
    elif evenement == AVANT_OUTIL and _mode_refuse(donnees):
        # Avant le chargement des definitions : le refus ne depend que du mode, et
        # des definitions invalides ne doivent pas le masquer par ERREUR_INTERNE.
        appelant = _appelant(donnees, principal)
        consigne = _consigne(refus(ClasseAction.INCONNUE, Motif.MODE_REFUSE))
    elif evenement == AVANT_OUTIL:
        # Charge ici seulement : seul PreToolUse decide d'apres les definitions.
        agents = charger_agents() if agents is None else tuple(agents)
        verifier_definitions(agents)
        appelant, decision = _decider(
            donnees,
            execution=execution,
            principal=principal,
            document=document,
            agents=agents,
        )
        consigne = _consigne(decision)
    else:
        appelant = _appelant(donnees, principal)
        consigne = CONSTAT if apres_coup else REFUS_FIXE
    consigne_prise = _journaliser(
        journal,
        _entree_journal(EVENEMENTS[evenement], donnees, principal, appelant, consigne),
        lire_attributs,
    )
    if evenement == DEMANDE_PERMISSION:
        return Issue(0, REFUS_PERMISSION, "")
    if apres_coup:
        return PERMIS
    verdict, classe, motif = consigne
    if verdict is not Verdict.PERMIS:
        return _refus(motif)
    if not consigne_prise:
        # `ecrire` a pu laisser la ligne `permis` entiere (`fsync` en echec, voir sa
        # docstring) : le refus qui suit la corrige, au mieux, sous la meme echeance.
        refus_journal = (Verdict.REFUSE, classe, Motif.JOURNAL_INDISPONIBLE)
        _journaliser(
            journal,
            _entree_journal(
                EVENEMENTS[evenement], donnees, principal, appelant, refus_journal
            ),
            lire_attributs,
        )
        return _refus(Motif.JOURNAL_INDISPONIBLE)
    return PERMIS


class _Echeance(BaseException):
    """Levee par l'alarme : `BaseException`, pour traverser les `except Exception`."""


def _alarme(numero: int, cadre: FrameType | None) -> None:
    raise _Echeance


def _arguments(
    argv: Sequence[str],
) -> tuple[str, Path, Path, str, str | None] | None:
    """Evenement, execution, journal, principal et document, dans l'ordre rendu ;
    `None` sinon.

    Sept elements, sans document ; ou neuf, `--document <nom>` apres le principal du
    Lecteur, au nom conforme (`NOM_DOCUMENT`). Toute autre forme, `--document` sur un
    autre principal, repete ou place ailleurs compris, est `None`. L'appartenance d'un
    principal a sept elements a `PRINCIPAUX` se juge dans `traiter`.
    """
    if (
        len(argv) not in (7, 9)
        or argv[1] != "--execution"
        or argv[3] != "--journal"
        or argv[5] != "--principal"
    ):
        return None
    if len(argv) == 7:
        return argv[0], Path(argv[2]), Path(argv[4]), argv[6], None
    if (
        argv[6] != _LECTEUR
        or argv[7] != "--document"
        or not NOM_DOCUMENT.fullmatch(argv[8])
    ):
        return None
    return argv[0], Path(argv[2]), Path(argv[4]), argv[6], argv[8]


def _journal_sans_principal(argv: Sequence[str]) -> Path | None:
    """Le journal d'un argv rendu avant `--principal`, a cinq elements ; `None` sinon.

    Seule cette forme exacte nomme un journal sans principal : une session lancee sur
    un `settings.json` d'avant le deploiement. Tout autre argv malforme n'en nomme
    aucun, et rien ne s'ecrit.
    """
    if len(argv) != 5 or argv[1] != "--execution" or argv[3] != "--journal":
        return None
    return Path(argv[4])


def _sortir(issue: Issue) -> int:
    sys.stdout.write(issue.stdout)
    sys.stdout.flush()
    if issue.stderr:
        sys.stderr.write(issue.stderr + "\n")
        sys.stderr.flush()
    return issue.code


def _flux_perdu(flux: TextIO | None) -> None:
    """Detourne le descripteur de `flux` vers `os.devnull` : le flush final ne leve pas.

    Sans cela, un tampon non vide sur un tube ferme fait dire a l'interpreteur
    « Exception ignored » et sortir en 120 (mesure du banc K5 pour stdout, repro
    /tmp/hostile1/stderr_ferme.py de la passe hostile 1 pour stderr, registre V0-2a).
    `flux` vaut `None` si le descripteur etait ferme au lancement (rapport
    silent-failure-hunter K9, registre V0-2a ; non mesure ici) : rien a detourner.
    """
    try:
        sortie = flux.fileno()
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sortie)
        finally:
            if devnull != sortie:
                os.close(devnull)
    except Exception:  # noqa: BLE001, S110 - au mieux : le code de sortie est 2.
        pass


def _stdout_perdu() -> None:
    """Detourne stdout et stderr : l'un ou l'autre peut avoir perdu son lecteur."""
    _flux_perdu(sys.stdout)
    _flux_perdu(sys.stderr)


def _calculer(argv: Sequence[str], lire_attributs: LireAttributs) -> Issue:
    """L'issue de `argv`, sous l'echeance de `ECHEANCE_S`. Leve ce que l'alarme leve."""
    signal.signal(signal.SIGALRM, _alarme)
    signal.setitimer(signal.ITIMER_REAL, ECHEANCE_S)
    try:
        arguments = _arguments(argv)
        if arguments is None:
            # Forme d'avant `--principal` : la ligne d'erreur interne, avant toute
            # lecture de stdin, au principal `ABSENT` ; l'issue reste le refus.
            journal_seul = _journal_sans_principal(argv)
            if journal_seul is not None:
                _journaliser_erreur(journal_seul, argv[0], None, lire_attributs)
            return _issue_en_echec(argv[0] if argv else "")
        evenement, execution, journal, principal, document = arguments
        entree = sys.stdin.buffer.read(borne_entree(evenement) + 1)
        return traiter(
            evenement,
            entree,
            execution=execution,
            journal=journal,
            principal=principal,
            document=document,
            lire_attributs=lire_attributs,
        )
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main(
    argv: Sequence[str] | None = None,
    *,
    lire_attributs: LireAttributs = lire_attributs_fd,
) -> int:
    """Lit stdin (`borne_entree(evenement)` octets, +1) et rend l'issue en `ECHEANCE_S`.

    L'alarme interrompt une lecture de stdin jamais fermee (mesure le 2026-11-08) ;
    pour un verrou de journal tenu, c'est la regle de la PEP 475 (un gestionnaire qui
    leve interrompt l'appel systeme), non mesuree ici. Toute exception, `SystemExit`
    et `KeyboardInterrupt` compris, donne le refus de l'evenement, sans trace : un
    `SystemExit(0)` venu d'un module importe ne vaut pas permis, et son texte ne sort
    pas. Si la sortie elle-meme echoue, le code est 2 et rien d'autre ne s'ecrit :
    sur un tube sans lecteur (stdout ou stderr), les deux descripteurs sont detournes
    vers `os.devnull`, pour que le flush final ne leve pas ; sur un descripteur 1 ou 2
    ferme au lancement, le flux Python vaut `None` (non verifie ici) et il n'y a rien
    a detourner. Le code rendu est donc celui de l'issue (0 : permis, constat ou refus
    en JSON ; 2 : refus), ou 2. `lire_attributs` (lecture reelle de l'attribut
    append-only du journal) n'a ni option ni variable d'environnement : seul un
    appel en Python le remplace, pour les bancs.
    SIGXFSZ est ignore par CPython au demarrage (mesure le 2026-11-08, Python
    3.14) : un fichier trop grand fait echouer `write`, il ne tue pas.
    """
    argv = sys.argv[1:] if argv is None else list(argv)
    evenement = argv[0] if argv else ""
    try:
        issue = _calculer(argv, lire_attributs)
    except _Echeance:
        issue = _issue_en_echec(evenement, Motif.ECHEANCE)
    except BaseException:  # noqa: BLE001 - echec ferme : refus, sans trace.
        issue = _issue_en_echec(evenement)
    try:
        return _sortir(issue)
    except BaseException:  # noqa: BLE001 - sortie perdue : reste le code de refus.
        _stdout_perdu()
        return 2


if __name__ == "__main__":
    sys.exit(main())
