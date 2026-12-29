"""Oubli d'un souvenir, par la personne : `sophia-oublier`, hors du modele.

`sophia-oublier`, lance sous le compte de Sophia, avec `--memoire` (le repertoire des
souvenirs) et `--journal` (le repertoire du journal), toutes deux requises, une
fois, absolues et non vides, puis `--` et l'identifiant de la session dont le
souvenir est a oublier, dans la grammaire `journal.SESSION` ; une session dont aucune
copie n'est presente doit etre un identifiant complet
(`journal.SESSION_COMPLETE`, decision Q3 du 2026-11-17). Ni aide, ni
abreviation, ni option repetee (`depot._Analyseur`). Aucun outil rendu au moteur ne
la lance : le modele n'a pas `Bash` (`rendu_claude_code._REFUS_EXPLICITES`) et
`rendu_claude_code.outils_de` ne rend que `Read`, `Agent(...)` et
`StructuredOutput`. La lancer est la validation humaine de la suppression
(registre `sophia-v0-3`, V0-3f2) : aucune confirmation n'est demandee (decision O2).

Sequence, une fois, sans relance : le verrou de la memoire est pris
(`souvenirs.verrouiller_memoire`, `ATTENTE_MEMOIRE_S` au plus ; non obtenu, rien
n'est journalise), puis, sous lui (`souvenirs.oublier_souvenir`), les copies de la
session sont listees et une seule ligne `oubli` est ecrite au journal pour toutes
(decision O4), meme sans copie : l'oubli est alors anticipe, et un resume a venir de
la session la trouve au journal (decision Q1 du 2026-11-17, qui remplace O3).
Puis chaque copie est retiree, et le verrou rendu avant tout message, sauf
l'alerte qui suit. Si une copie a un autre lien dur, stderr le dit AVANT la ligne
(`_prevenir`), verrou tenu : une interruption apres elle (SIGTERM, SIGHUP) ne le
perd pas. Journal indisponible : rien n'est retire, mais la
ligne peut etre ecrite (ecriture entiere, `fsync` en echec : `journal.ecrire`). Ce qui est
promis : le souvenir n'est plus relu ni rendu depuis la memoire ; rien n'est efface
(decision O6, `docs/EXPLOITATION.md` §3.13), sauf avec les deux options suivantes.

`--config` (le config dir de Sophia) et `--execution` (son repertoire d'execution),
facultatives, ensemble : l'oubli fait, la transcription et ce que le moteur garde de la
session sont effaces pour de bon (`menage.effacer_commandee`), sous le verrou d'execution,
pris sans attendre avant celui de la memoire. Tenu, une Sophia est ouverte : l'oubli se fait,
rien d'autre n'est efface, code 1. L'ouverture suivante ne l'efface pas pour cette seule
raison, mais seulement si la conversation finit par un oubli tape (`menage`) : rien au
journal ne distingue cette demande d'un oubli sans ces options, il faut relancer. Une
conversation qui a une copie (`/branch`) non oubliee n'est pas effacee : oublier chacune
d'abord. Oublier une conversation ecarte toutes ses copies ; stderr le dit chaque fois.

Codes de sortie (`Sortie`) : 0, oublie : chaque copie retiree sur stdout,
`oublie <date>_<session>.json` ; 1, refus ou panne, ou oubli fait avec une copie qui
avait un autre lien dur (decision O5) : stdout porte ce qui a ete retire, peut-etre
rien, et stderr dit ce qui est sur (ligne ecrite, ou "peut etre ecrite") ; memoire
occupee (verrou non obtenu) : rien n'est journalise ; 2, arguments invalides, ou
session sans copie qui n'est pas un identifiant du moteur, rien touche ni journalise ;
3, aucun souvenir de cette session, oubli journalise : elle ne sera pas resumee. Avec
`--config` et `--execution` : 0, transcription effacee, souvenir ou non ; 1, elle ne l'est
pas, pas toute, ou un element a son nom reste, et stderr dit pourquoi.
stderr : un message fixe `sophia-oublier : ...`, un code ferme et le nom d'un errno
au plus ; jamais un chemin, ni l'identifiant recu, ni le texte d'une exception.
"""

import enum
import errno
import os
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from sophia.depot import (
    _Analyseur,
    _annoncer,
    _ArgumentsInvalides,
    _sortir,
    _terminer,
    _UneFois,
)
from sophia.journal import (
    ABSENT,
    SESSION,
    SESSION_COMPLETE,
    Constat,
    Entree,
    Evenement,
    Horodateur,
    JournalAltere,
    JournalIndisponible,
    SansObjet,
    ecrire,
    horodatage_courant,
)
from sophia.magasin import _fermer
from sophia.souvenirs import (
    CodeOubli,
    CodeVerrou,
    Oubli,
    OubliRefuse,
    VerrouRefuse,
    oublier_souvenir,
    verrouiller_memoire,
)

_PROG = "sophia-oublier"
_OPTIONS = ("--memoire", "--journal")
_OPTIONS_EFFACEMENT = ("--config", "--execution")
_EXTRAIT_RESTE = (
    "une autre conversation, ouverte depuis, comme celle d'ou l'on vient, peut en garder "
    "l'extrait"
)
_SUITE = (
    "si elle a des copies (/branch), originale comprise, elles sont ecartees aussi : ni "
    "resumees ni reprises"
)


class Sortie(enum.IntEnum):
    """Codes de sortie ; 1 et 2 ont le sens de ceux de `sophia-reprendre`. `ABSENT` :
    aucune copie, oubli journalise (anticipe)."""

    OUBLIE = 0
    REFUS = 1
    ARGUMENTS = 2
    ABSENT = 3


def _entree(session: str, horodater: Horodateur = horodatage_courant) -> Entree:
    """La ligne d'oubli de `session` : la session seule, tout le reste `ABSENT` ; `t`
    de `horodater`."""
    return Entree(
        evenement=Evenement.OUBLI,
        session=session,
        principal=ABSENT,
        appelant=ABSENT,
        outil=ABSENT,
        classe=SansObjet.SANS_OBJET,
        verdict=Constat.CONSTATE,
        motif=None,
        mode=ABSENT,
        empreinte_entree=ABSENT,
        tool_use_id=ABSENT,
        t=horodater(),
    )


class _LigneNonConstruite(Exception):
    """La ligne d'oubli ne s'est pas construite (`_entree` a leve, `horodater`
    compris) : rien n'est ecrit au journal."""


def _journaliser(journal: Path, session: str, horodater: Horodateur) -> None:
    """La ligne d'oubli de `session`, construite avant toute ecriture : une
    construction qui echoue leve `_LigneNonConstruite`, distincte de ce que leve
    `ecrire`."""
    try:
        entree = _entree(session, horodater)
    except Exception as erreur:  # Rien d'ecrit, quelle que soit la cause.
        raise _LigneNonConstruite from erreur
    ecrire(journal, entree)


def _cause(code: CodeOubli | CodeVerrou, cause: int | None) -> str:
    """Le code ferme, suivi du nom de l'errno s'il y en a un."""
    if cause is None:
        return code.value
    return f"{code.value} {errno.errorcode.get(cause, '?')}"


def _prevenir(noms: tuple[str, ...]) -> None:
    """Avant la ligne : le contenu de `len(noms)` fichiers survivra sous un autre lien
    dur. Au mieux (`_sortir`) : jamais une exception, jamais un nom ni un chemin."""
    _sortir(
        f"{_PROG} : attention, {len(noms)} fichier(s) ont un autre lien dur : "
        "si l'oubli se poursuit, le contenu survit sous un autre nom",
        Sortie.REFUS,
    )


def _annoncer_retires(oubli: Oubli) -> str | None:
    """Ecrit `oublie <nom>` par nom retire sur le descripteur 1 ; `None` si fait,
    sinon la cause : `indisponible` (ecriture refusee) ou `interrompue` (signal,
    `KeyboardInterrupt`, pendant ou juste apres l'ecriture : noms peut-etre listes).
    Les noms sont ceux de `NOM_SOUVENIR` : ASCII, sans blanc."""
    if not oubli.retires:
        return None
    try:
        _annoncer("\n".join(f"oublie {nom}" for nom in oubli.retires))
    except Exception:  # noqa: BLE001 - noms non rendus : le code 1 le dit.
        return "indisponible"
    except BaseException:  # noqa: BLE001 - interruption : write peut-etre complet.
        return "interrompue"
    return None


def _rendre(oubli: Oubli, refus: CodeOubli | None, cause: int | None) -> int:
    """stdout puis stderr d'un oubli journalise, et son code.

    Les trois alertes se cumulent : refus (`relancer`), noms non (ou peut-etre) listes,
    contenu survivant sous un autre lien dur. Un refus ne masque pas les deux autres :
    la relance ne retrouve plus les copies deja retirees (code 3).

    Aucune copie retiree et aucun refus : code 3, l'oubli est anticipe (decision Q1
    du 2026-11-17)."""
    if refus is None and not oubli.retires:
        return _sortir(
            f"{_PROG} : aucun souvenir de cette session, oubli journalise : "
            "elle ne sera pas resumee",
            Sortie.ABSENT,
        )
    echec = _annoncer_retires(oubli)
    if refus is None and echec is None and not oubli.autres_liens:
        return Sortie.OUBLIE
    message = f"{_PROG} : "
    if refus is not None:
        message += f"{_cause(refus, cause)}, "
    message += f"oubli journalise, {len(oubli.retires)} copie(s) retiree(s)"
    if echec == "indisponible":
        message += ", noms non listes : sortie standard indisponible"
    elif echec == "interrompue":
        message += ", noms peut-etre listes : sortie standard interrompue"
    if oubli.autres_liens:
        message += (
            f", mais {len(oubli.autres_liens)} avai(en)t un autre lien dur : "
            "le contenu survit sous un autre nom"
        )
    if refus is not None:
        message += ", relancer"
    return _sortir(message, Sortie.REFUS)


def _verrouiller_execution(execution: Path) -> int | str:
    """Le verrou d'execution de Sophia, pris sans attendre ; sinon pourquoi rien ne peut etre
    efface. `execution` n'est pas cree : un repertoire sans fichier de verrou n'est pas
    celui d'une Sophia."""
    from sophia.disjonction import LancementRefuse
    from sophia.lanceur import (
        FICHIER_VERROU,
        VerrouTenu,
        _ancrer_execution,
        prendre_verrou,
    )

    try:
        os.stat(execution / FICHIER_VERROU, follow_symlinks=False)
        verrou = prendre_verrou(execution)
    except VerrouTenu:
        return "une Sophia est ouverte, la fermer"
    except LancementRefuse, OSError, ValueError:
        return "repertoire d'execution inutilisable"
    try:
        # Le verrou tenu est bien celui du repertoire que `execution` designe.
        _fermer(_ancrer_execution(verrou, execution))
    except BaseException as erreur:
        _fermer(verrou)
        if isinstance(erreur, (LancementRefuse, OSError)):
            return "repertoire d'execution inutilisable"
        raise
    return verrou


def _effacer(
    config: Path,
    execution: Path,
    journal: Path,
    session: str,
    temporaire: Path | None,
) -> str | None:
    """Efface la transcription de `session` et ses voisins, verrou d'execution tenu ;
    `None` si fait, sinon pourquoi pas. `temporaire` : `main`."""
    from sophia.demandes import IssueOubli
    from sophia.lanceur import TEMPORAIRE_MOTEUR, repertoire_transcriptions
    from sophia.menage import effacer_commandee

    try:
        issue, copies = effacer_commandee(
            config=config,
            encodage=repertoire_transcriptions(config, execution).name,
            session=session,
            journal=journal,
            temporaire=TEMPORAIRE_MOTEUR if temporaire is None else temporaire,
        )
    except JournalIndisponible, JournalAltere, OSError:
        return "transcription non effacee, journal ou config inutilisable"
    return {
        IssueOubli.EFFACEE: None,
        IssueOubli.EFFACEE_RESTES: (
            "transcription effacee, mais des elements a son nom n'ont pas la forme "
            f"attendue et restent ; {_EXTRAIT_RESTE}"
        ),
        IssueOubli.ABSENTE: "transcription absente, rien d'autre n'est efface",
        IssueOubli.COPIE: (
            f"transcription non effacee, {copies} copie(s) (/branch) : "
            "oublier chacune d'abord"
        ),
        IssueOubli.ILLISIBLE: (
            "transcription non effacee : une transcription du repertoire ne se lit pas, "
            "des copies ont pu echapper"
        ),
        IssueOubli.REPORTEE: (
            "transcription non effacee : un autre programme tient l'historique du moteur "
            "ou le journal, relancer ; si cela dure, ouvrir Sophia, y envoyer un message, "
            "la fermer, puis relancer"
        ),
    }.get(issue, "effacement commence, pas fini, relancer")


def _executer(
    arguments: Sequence[str] | None,
    horodater: Horodateur,
    temporaire: Path | None,
) -> int:
    analyseur = _Analyseur(prog=_PROG, description="Oublie le souvenir d'une session.")
    for option in _OPTIONS:
        analyseur.add_argument(option, required=True, action=_UneFois)
    for option in _OPTIONS_EFFACEMENT:
        analyseur.add_argument(option, action=_UneFois)
    analyseur.add_argument("session")
    options = analyseur.parse_args(arguments)
    # `Path('')` vaut `Path('.')` : une valeur vide designerait le repertoire courant.
    if not all(
        valeur and os.path.isabs(valeur)
        for valeur in (options.memoire, options.journal)
    ):
        analyseur.error("chemin vide ou relatif")
    effacement = (options.config, options.execution)
    if effacement != (None, None) and not all(
        valeur and os.path.isabs(valeur) for valeur in effacement
    ):
        analyseur.error("--config et --execution : ensemble, absolus et non vides")
    session = options.session
    if SESSION.fullmatch(session) is None:
        analyseur.error("session hors grammaire")
    memoire = Path(options.memoire)
    journal = Path(options.journal)
    if options.config is None:
        return _oublier(memoire, journal, session, horodater)
    if SESSION_COMPLETE.fullmatch(session) is None:
        analyseur.error("--config : identifiant complet attendu")
    # Resolus, comme le lanceur : l'encodage du repertoire des transcriptions en depend.
    config = Path(options.config).resolve()
    execution = Path(options.execution).resolve()
    tenu = _verrouiller_execution(execution)
    try:
        code = _oublier(memoire, journal, session, horodater)
        if code not in (Sortie.OUBLIE, Sortie.ABSENT):
            return _sortir(f"{_PROG} : transcription non effacee, relancer", code)
        if type(tenu) is str:
            manque = f"transcription non effacee : {tenu}, puis relancer"
        else:
            manque = _effacer(config, execution, journal, session, temporaire)
    finally:
        if type(tenu) is int:
            _fermer(tenu)
    if manque is not None:
        return _sortir(f"{_PROG} : {manque}", Sortie.REFUS)
    return _sortir(f"{_PROG} : transcription effacee ; {_EXTRAIT_RESTE}", Sortie.OUBLIE)


def _oublier(memoire: Path, journal: Path, session: str, horodater: Horodateur) -> int:
    """L'oubli seul : la ligne, puis le souvenir retire ; un code de `Sortie`."""
    try:
        verrou = verrouiller_memoire(memoire)
    except VerrouRefuse as refus:
        if refus.code is CodeVerrou.OCCUPEE:
            return _sortir(
                f"{_PROG} : memoire occupee, rien n'est journalise, relancer",
                Sortie.REFUS,
            )
        return _sortir(
            f"{_PROG} : {_cause(refus.code, refus.errno)}, "
            "rien n'est journalise ni retire",
            Sortie.REFUS,
        )
    except BaseException:  # noqa: BLE001 - interruption pendant l'attente du verrou.
        # Ni ligne ni retrait avant le verrou : le message de `main` serait faux.
        return _sortir(
            f"{_PROG} : interrompu, rien n'est journalise ni retire, relancer",
            Sortie.REFUS,
        )
    # Sous le verrou, l'oubli seul : les messages attendent qu'il soit rendu, sauf
    # l'alerte de `_prevenir`, qui doit preceder la ligne.
    issue: Oubli | JournalIndisponible | OubliRefuse | _LigneNonConstruite
    try:
        issue = oublier_souvenir(
            memoire,
            session,
            journaliser=lambda: _journaliser(journal, session, horodater),
            prevenir=_prevenir,
            anticipable=lambda valeur: SESSION_COMPLETE.fullmatch(valeur) is not None,
        )
    except (JournalIndisponible, OubliRefuse, _LigneNonConstruite) as probleme:
        issue = probleme
    finally:
        _fermer(verrou)
    if isinstance(issue, _LigneNonConstruite):
        # Rien d'ecrit (`_journaliser`), et rien de retire : `oublier_souvenir`
        # appelle `journaliser` avant `_retirer` et laisse traverser ce qu'il leve
        # (souvenirs.py, `oublier_souvenir`, lu).
        return _sortir(
            f"{_PROG} : ligne d'oubli non construite, rien n'est journalise ni retire",
            Sortie.REFUS,
        )
    if isinstance(issue, JournalIndisponible):
        return _sortir(
            f"{_PROG} : journal indisponible, rien n'est retire, "
            "la ligne d'oubli peut etre ecrite",
            Sortie.REFUS,
        )
    if isinstance(issue, OubliRefuse):
        if issue.oubli is not None:
            return _rendre(issue.oubli, issue.code, issue.errno)
        if issue.code is CodeOubli.ABSENT:
            # Aucune copie et pas un identifiant du moteur (decision Q3).
            return _sortir(
                f"{_PROG} : arguments invalides, rien n'est journalise",
                Sortie.ARGUMENTS,
            )
        return _sortir(
            f"{_PROG} : {_cause(issue.code, issue.errno)}, "
            "rien n'est journalise ni retire",
            Sortie.REFUS,
        )
    code = _rendre(issue, None, None)
    return _sortir(f"{_PROG} : {_SUITE}", code)


def main(
    arguments: Sequence[str] | None = None,
    *,
    horodater: Horodateur = horodatage_courant,
    temporaire: Path | None = None,
) -> int:
    """Oublie une fois le souvenir d'une session ; rend un code de `Sortie`.

    Un seul cadre : toute exception, `KeyboardInterrupt` et `SystemExit` compris, sort
    par `_sortir`. Ne touche ni aux descripteurs ni aux signaux : un banc l'appelle en
    processus sans perdre ses flux. La sortie du processus est `point_d_entree`.
    `horodater` donne le `t` de la ligne d'oubli (`horodatage_courant` ; un autre ne
    sert qu'aux bancs, sans option ni variable d'environnement). S'il leve
    (`Exception`), ou rend une valeur hors grammaire (`Entree` leve `ValueError`),
    la ligne n'est pas ecrite et rien n'est retire (`souvenirs.oublier_souvenir` :
    l'exception de `journaliser` traverse, avant tout retrait) : refus, et stderr le
    dit (`ligne d'oubli non construite`). Ce qui traverse jusqu'ici est une
    interruption ou un imprevu dont l'effet n'est pas connu : son message dit que
    l'oubli a pu etre journalise, pas qu'il l'a ete. `temporaire` : ou le moteur range
    `claude-<uid>`, `lanceur.TEMPORAIRE_MOTEUR` par defaut ; de meme, un autre ne sert
    qu'aux bancs.
    """
    try:
        return _executer(arguments, horodater, temporaire)
    except _ArgumentsInvalides:
        return _sortir(f"{_PROG} : arguments invalides", Sortie.ARGUMENTS)
    except BaseException:  # noqa: BLE001 - interruption ou imprevu : refus, sans trace.
        return _sortir(
            f"{_PROG} : interrompu, l'oubli a pu etre journalise "
            "et des copies retirees, relancer",
            Sortie.REFUS,
        )


def point_d_entree() -> NoReturn:
    """Script `sophia-oublier` : `main`, puis sortie par le code qu'il rend, ou 1.

    Cadre, masque et residus non promis : `depot._terminer`.
    """
    _terminer(main)


if __name__ == "__main__":
    point_d_entree()
