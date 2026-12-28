"""Resume d'une session en souvenir, par la personne : `sophia-resumer`, hors du modele.

`sophia-resumer`, lance sous le compte de Sophia, avec `--config` (le config dir du
moteur), `--execution` (le repertoire d'execution de la session resumee),
`--memoire` (le repertoire des souvenirs), `--journal` (le repertoire du journal)
et `--resumeur` (le repertoire courant dedie et vide du resumeur,
`/srv/sophia/resumeur`), toutes requises, une fois, absolues et non vides, puis
`--` et l'identifiant complet de la session (`UUID_MOTEUR`). `--execution` doit
s'ecrire `(/[a-z0-9-]+)+` : son encodage de projet est alors `/` remplace par `-`
(seule regle mesuree, registre `sophia-v0-3`, cadrage expert V0-3d). Ni aide, ni
abreviation, ni option repetee (`depot._Analyseur`). Compositeur : il assemble la
transcription et le resumeur, deux adaptateurs du moteur, comme `reprise` compose
le Lecteur.

Sequence, une fois, sans relance (registre `sophia-v0-3`, cadrage expert V0-3d2
§1) : la liste d'oubli est lue au journal (`journal.sessions_sous_memoire`, dont le
`Repere` est garde, avec les demandes de la personne sur la memoire, `demande_memoire`, et
les sessions ouvertes sans memoire) ; une session oubliee s'arrete la. Puis le jour a Bruxelles et
la memoire (`souvenirs.souvenir_present`, au meme jour) : un souvenir de la session
que la relecture rendrait se compare, la transcription lue, a ce qu'elle couvre
(`souvenirs.refus_de_remplacement`, contrat M-b, §2.3) : a jour, tout s'arrete la (3) ;
un nouveau qui couvrirait moins ou commencerait plus tot aussi (1, `transcription
<code>, souvenir garde, rien n'est resume`) ; « moins » : le dernier apport que le
souvenir couvre n'est plus dans la transcription et celui de la transcription lui est
anterieur ; sinon il sera remplace, recalcule depuis la
transcription entiere, jamais complete ; un souvenir present au nom mais que la
relecture ecarterait s'arrete la aussi (1, `souvenir present mais ecarte <code>,
rien n'est resume`, le code de l'ecart, `souvenirs.CodeIllisible`), sans quoi
l'appel au modele serait paye puis refuse par `remplacer_souvenir` (`ECARTE`) ; la session ne se libere que par un geste de la personne, hors de la
commande (docs/EXPLOITATION.md §3.14). Hors de ce controle, `LECTURES_MAX` et
`maximum` : `souvenir_present` ne les applique pas. Une valeur autre que `True`,
`False` ou un `CodeIllisible` est un refus (1, `memoire valeur inattendue, rien
n'est resume`), jamais `interrompu`. Puis le config dir, ouvert sans suivre de
lien, au compte, ferme en ecriture au groupe et aux autres, sans `CLAUDE.md` ; la transcription
`projects/<encodage>/<session>.jsonl`, relative a lui : d'abord ce qui l'ecarte
(`transcription_claude_code.Familles.ecart`), elle ou une copie d'elle (`/branch`) :
oubliee (4, `session oubliee`), ouverte sans memoire (5, `session sans memoire`), ou dont
la personne a demande l'oubli (4, `oubli demande`) ou la confidentialite (5, `session
confidentielle`) sans l'annuler. Si la transcription manque ou est refusee, le journal
decide ; s'il porte une annulation, c'est le refus de la transcription qui est dit. Puis ses tours (`lire_transcription`) ; si elle a des lacunes, leur nombre
est dit sur stderr (`transcription lacunes <n>`) et le resume continue. Un premier
message date apres le jour a Bruxelles s'arrete la (1, `transcription futur, rien n'est
resume`) : le souvenir en prendrait la date, que l'ecriture refuserait (`FUTUR`) apres
l'appel au modele. Puis les
numeros d'identite et de paiement de chaque tour sont masques (`masquage.masquer`),
et de nouveau ceux du souvenir rendu : le modele peut recoller un numero que deux tours
separaient (contrat M-b, §2.2). Puis le resume
(`resumeur_claude_code.resumer`), hors de tout verrou : l'appel au modele dure
jusqu'a `DELAI_RESUMEUR_S`. Puis, et seulement la, le verrou de la memoire
(`souvenirs.verrouiller_memoire`, `ATTENTE_MEMOIRE_S` au plus), et sous lui : le
journal relu depuis le `Repere` (`journal.relire_depuis`, au plus
`FENETRE_OUBLI_MAX` octets), puis en entier s'il a une ligne de plus, une session oubliee pendant le resume, ou que quelque chose
ecarte desormais (memes regle et codes, transcriptions relues), s'arretant la,
la memoire exigee encore la meme que celle verrouillee, le jour a Bruxelles, et
l'ecriture (`souvenirs.ecrire_souvenir`, ou `souvenirs.remplacer_souvenir` si un
souvenir de la session est la, ecrit pendant le resume compris). Le verrou est rendu avant tout message.
L'oubli prend le meme verrou autour de sa ligne : un oubli journalise apres la
relecture attend que l'ecriture soit faite, puis trouve le souvenir et le retire
(cadrage §4). Ordre des verrous : la memoire, puis celui, partage, du journal.

Aucune ligne n'est ecrite au journal (decision Q-E). Tout refus apres l'appel au
modele perd le resume deja paye, et stderr le dit (`resume perdu`) : sous verrou,
`session oubliee`, `oubli demande` (4), `session confidentielle`, `session sans memoire`
(5) et `souvenir deja a
jour` (3) comme les autres, pour ne pas
se confondre avec les memes refus des etapes 2 et 3, qui precedent l'appel ; de
meme `fuseau [<ERRNO>]`, sans suite a l'etape 3, `, resume perdu` a l'etape 8. Sauf
les issues listees plus bas, ou le souvenir a ete publie avant le refus. Sous
verrou, l'ordre est : journal, oubli, memoire retiree, jour, ecriture ; un oubli lu
dans la relecture du journal rend donc 4 meme si la memoire a ete retiree ensuite ;
une memoire retiree sans oubli lu rend 1 (`memoire memoire_retiree`). Aucun souvenir
n'est ecrit dans les deux cas.

Codes de sortie (`Sortie`) : 0, souvenir ecrit, `ecrit <nom>` sur stdout ; 1, refus
ou panne. Rien n'est ecrit, sauf dans les issues suivantes, ou le souvenir a ete
publie par le lien avant le refus (un code 1 sans message, stderr indisponible ou
SIGINT pris apres le retour de `main`, ne dit rien de la publication) : `souvenir
ecrit, nom non liste : sortie standard indisponible` (nom non liste, ou tronque) et
`souvenir ecrit, nom peut-etre liste : sortie standard interrompue` (une
interruption pendant ou juste apres l'ecriture : nom peut-etre liste, entier ou
tronque ; l'exactitude demanderait de masquer SIGINT, ce qui n'est pas fait) ;
`ecriture ecriture <ERRNO>, resume perdu` (fermeture du temporaire ou `fsync` du
repertoire en echec, puis retrait en echec : le message dit « perdu » alors que le
souvenir est publie) ; `ecriture synchronisation <ERRNO>, souvenir remplace, resume a
verifier` (le nouveau est en place, une coupure rendrait l'ancien ou le nouveau) ;
`ecriture memoire_retiree, memoire changee pendant l'ecriture, resume
a verifier` et `ecriture controle_panne <ERRNO>, memoire incertaine apres
publication, resume a verifier` (le souvenir est publie, mais ni l'un ni l'autre
message n'affirme ou il se trouve ni s'il a survecu : pendant l'ecriture ou apres
le lien, root peut renommer, deplacer, reconstruire ou detruire `memoire` ;
decision de la personne, 2026-11-21) ; `interrompu, relancer`, souvenir publie si
l'interruption tombe apres le lien (controle final compris), sauf pendant la
synchronisation du repertoire, ou il est retire au mieux (publie si ce retrait
echoue) ; pour un remplacement, apres le `rename`, le nouveau reste en place,
synchronisation comprise, et jamais n'est retire ; sinon la relance resume de nouveau. Quand le souvenir est dans
`memoire`, la relance rend 3 si la conversation n'a pas continue
(1 `memoire trop_entrees` si ce souvenir a porte la memoire a 10 000 entrees) ;
encodage des fichiers non UTF-8 (`encodage des fichiers non UTF-8 (locale)`,
controle avant les arguments : des arguments invalides rendent alors 1, pas 2),
rien lu ; ce qui serait transmis au moteur non UTF-8 (`resume encodage <detail>`,
`<detail>` dans `lanceur.DetailEncodage`, absent pour un refus de frontiere qui
n'est pas un refus d'encodage : `resume encodage`), apres la
lecture de la transcription et avant tout appel au modele, rien ecrit ; 2,
arguments invalides, rien lu ; 3, souvenir deja a jour (la relecture le rendrait, et il
couvre jusqu'au dernier apport ; present mais ecarte, c'est 1) ; 4, session oubliee,
meme si un souvenir de la session est present, ecarte ou non (la liste d'oubli est lue
avant), ou oubli demande par la personne et non annule ; 5, conversation confidentielle ou
ouverte sans memoire ; 4 et 5 valent aussi pour toutes les copies d'une conversation,
rien de paye si la demande precede le resume, `resume perdu` sinon.
stderr : un message fixe `sophia-resumer : ...`, un code ferme et le nom d'un errno
au plus ; jamais un chemin, ni l'identifiant recu, ni le texte d'une exception, ni
un contenu de la transcription ou du modele.
"""

import argparse
import enum
import errno
import os
import re
import stat
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date as Date
from datetime import datetime, tzinfo
from pathlib import Path
from typing import NoReturn
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sophia.demandes import EtatMemoire
from sophia.depot import (
    _Analyseur,
    _annoncer,
    _ArgumentsInvalides,
    _sortir,
    _terminer,
    _UneFois,
)
from sophia.disjonction import LancementRefuse
from sophia.journal import (
    Entree,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    Repere,
    relire_depuis,
    sessions_sous_memoire,
)
from sophia.lanceur import CONTEXTE_INTERDIT, _exiger_encodage_utf8
from sophia.magasin import _fermer
from sophia.masquage import masquer
from sophia.repertoires import ECRITURE_TIERCE, ouvrir_repertoire
from sophia.resumeur_claude_code import FUSEAU, ResumeRefuse, resumer
from sophia.souvenirs import (
    CodeEcriture,
    CodeIllisible,
    CodeVerrou,
    EcritureRefusee,
    Souvenir,
    SouvenirIllisible,
    VerrouRefuse,
    _memoire_retiree,
    ecrire_souvenir,
    horodatage_de_tour,
    refus_de_remplacement,
    remplacer_souvenir,
    souvenir_de_session,
    souvenir_present,
    verrouiller_memoire,
)
from sophia.transcription_claude_code import (
    UUID_MOTEUR,
    Ecart,
    Familles,
    Transcription,
    TranscriptionIllisible,
    lire_transcription,
)

_PROG = "sophia-resumer"
_OPTIONS = ("--config", "--execution", "--memoire", "--journal", "--resumeur")
_ENCODAGE = "encodage des fichiers non UTF-8 (locale)"

# Octets du journal relus sous le verrou de la memoire, apres le resume : les lignes
# ecrites pendant l'appel au modele (decision P3 de la personne, 2026-11-17). Au-dela,
# le journal est dit indisponible et le resume perdu : jamais une fenetre tronquee.
FENETRE_OUBLI_MAX = 4 * 1024 * 1024

# Repertoire d'execution dont l'encodage de projet est connu : `/` devient `-`
# (mesure, registre `sophia-v0-3`, cadrage expert V0-3d) ; `.`, majuscules et autres
# caracteres non mesures, refuses. Ni `/` final, ni `//`, ni la racine seule.
_EXECUTION = re.compile(r"(?:/[a-z0-9-]+)+", re.ASCII)
_PROJETS = "projects"


class Sortie(enum.IntEnum):
    """Codes de sortie ; 1 et 2 ont le sens de ceux de `sophia-oublier`."""

    ECRIT = 0
    REFUS = 1
    ARGUMENTS = 2
    DEJA_RESUMEE = 3
    OUBLIEE = 4
    CONFIDENTIELLE = 5


class _Refus(Exception):
    """Un refus de la sequence : `raison` est le texte apres `sophia-resumer : `,
    `code` le code de sortie. Ne porte ni chemin ni contenu."""

    def __init__(self, raison: str, code: int = Sortie.REFUS) -> None:
        super().__init__(raison)
        self.raison = raison
        self.code = code


def _nom_errno(cause: int | None) -> str:
    """Le nom de l'errno `cause`, `?` s'il n'en a pas."""
    if cause is None:
        return "?"
    return errno.errorcode.get(cause, "?")


def _avec_errno(code: str, cause: int | None) -> str:
    """Le code ferme, suivi du nom de l'errno s'il y en a un."""
    if cause is None:
        return code
    return f"{code} {_nom_errno(cause)}"


# Ce que dit un refus, et son code, par motif d'ecart.
_ECARTS = {
    Ecart.OUBLIEE: ("session oubliee", Sortie.OUBLIEE),
    Ecart.OUBLI_DEMANDE: ("oubli demande", Sortie.OUBLIEE),
    Ecart.SANS_MEMOIRE: ("session sans memoire", Sortie.CONFIDENTIELLE),
    Ecart.CONFIDENTIELLE: ("session confidentielle", Sortie.CONFIDENTIELLE),
}


def _oubliee_dans(entrees: Sequence[Entree], session: str) -> bool:
    """Vrai si une des `entrees` est la ligne `oubli` de `session`, a l'identique."""
    return any(
        entree.evenement is Evenement.OUBLI and entree.session == session
        for entree in entrees
    )


def _etat_au_journal(journal: Path, suite: str) -> tuple[EtatMemoire, Repere]:
    """Ce que le journal dit de la memoire, lu en entier, et le `Repere` de cette lecture ;
    `_Refus`, suivi de `suite`, s'il ne se lit pas."""
    lignes: list[Entree] = []
    sans_memoire: set[str] = set()
    try:
        _, oubliees, repere = sessions_sous_memoire(
            journal,
            voir_demande=lignes.append,
            voir_sans_memoire=sans_memoire.add,
        )
    except JournalIndisponible:
        raise _Refus(f"journal indisponible{suite}") from None
    except JournalAltere:
        raise _Refus(f"journal altere{suite}") from None
    return EtatMemoire(tuple(lignes), oubliees, frozenset(sans_memoire)), repere


def _exiger_admise(familles: Familles, session: str, suite: str) -> None:
    """`_Refus` si quelque chose ecarte la session (`Familles.ecart`, dont les exceptions
    traversent)."""
    ecart = familles.ecart(session)
    if ecart is not None:
        raison, code = _ECARTS[ecart]
        raise _Refus(f"{raison}{suite}", code)


def _ouvrir_config(config: Path, suite: str) -> int:
    """Descripteur du config dir, ou `_Refus` `config` suivi de `suite`.

    Ceinture propre a cette commande (cadrage V0-3d2 §1, etape 4 ;
    `lanceur.verifier_config_dir` n'est pas reutilise, qui resout le chemin et
    porte les controles du profil de Sophia) : ouvert sans suivre de lien
    (`repertoires.ouvrir_repertoire`), repertoire, au compte, sans ecriture du
    groupe ni des autres, et sans entree `CLAUDE.md`, a tout type : le moteur la
    chargerait comme memoire utilisateur, que les ancetres du repertoire courant
    (`resumeur_claude_code._exiger_ancetres`) ne couvrent pas (mesure Q1, registre
    `sophia-v0-3` ; `CLAUDE_CODE_DISABLE_CLAUDE_MDS` non mesure)."""
    try:
        descripteur = ouvrir_repertoire(config)
    except OSError, ValueError:
        raise _Refus(f"config{suite}") from None
    refuse = True
    try:
        etat = os.fstat(descripteur)
        if (
            stat.S_ISDIR(etat.st_mode)
            and etat.st_uid == os.geteuid()
            and not stat.S_IMODE(etat.st_mode) & ECRITURE_TIERCE
        ):
            try:
                os.stat(CONTEXTE_INTERDIT, dir_fd=descripteur, follow_symlinks=False)
            except FileNotFoundError:
                refuse = False
    except OSError:
        pass
    finally:
        if refuse:
            _fermer(descripteur)
    if refuse:
        raise _Refus(f"config{suite}")
    return descripteur


def _ouvrir_projet(config: Path, encodage: str, suite: str) -> int:
    """Descripteur de `projects/<encodage>` du config dir (`_ouvrir_config`), les autres
    fermes. `OSError` si l'un des deux repertoires ne s'ouvre pas."""
    racine = _ouvrir_config(config, suite)
    try:
        projets = ouvrir_repertoire(_PROJETS, dir_fd=racine)
        try:
            return ouvrir_repertoire(encodage, dir_fd=projets)
        finally:
            _fermer(projets)
    finally:
        _fermer(racine)


def _si_admise[T](
    config: Path,
    encodage: str,
    session: str,
    etat: EtatMemoire,
    lire: Callable[[int, str], T],
    suite: str = "",
) -> T:
    """Ce que rend `lire(projet, session)`, `projet` etant `projects/<encodage>` du config
    dir ouvert, si rien n'ecarte la session (`_exiger_admise`, d'abord, et meme si la
    transcription ne se lit pas) ; `_Refus`, suivi de `suite`, sinon. Chaque descripteur est
    ferme avant de rendre."""
    try:
        projet = _ouvrir_projet(config, encodage, suite)
        try:
            _exiger_admise(Familles(projet, etat), session, suite)
            return lire(projet, session)
        finally:
            _fermer(projet)
    except TranscriptionIllisible as refus:
        code = refus.code.value
    except FileNotFoundError:
        code = "absente"
    except OSError as erreur:
        code = f"panne {_nom_errno(erreur.errno)}"
    # Hors de tout `except` : ni l'`OSError` (qui porte un nom) ni la cause enchainee.
    # Repertoire non lu : le journal seul decide.
    _exiger_admise(Familles(None, etat), session, suite)
    raise _Refus(f"transcription {code}{suite}")


def _resume(refus: ResumeRefuse) -> str:
    """`resume <code>`, suivi du code ferme de la couche qui refuse s'il y en a un ;
    jamais `chemin`."""
    if refus.detail is None:
        return f"resume {refus.code.value}"
    return f"resume {refus.code.value} {refus.detail.value}"


def _maintenant(suite: str) -> datetime:
    """L'instant a Bruxelles (`FUSEAU`), ou `_Refus` `fuseau [<ERRNO>]` suivi de
    `suite`. Calcule a l'etape 3 (`suite` vide) puis de nouveau a l'etape 8, sous le
    verrou : l'appel au modele peut passer minuit."""
    try:
        return datetime.now(ZoneInfo(FUSEAU))
    except ZoneInfoNotFoundError, ValueError:
        raise _Refus(f"fuseau{suite}") from None
    except OSError as erreur:
        # tzdata illisible : sans cela, `interrompu, relancer` (relecture C3).
        raise _Refus(f"fuseau {_nom_errno(erreur.errno)}{suite}") from None


def _ecrire_sous_verrou(
    memoire: Path,
    verrou: int,
    journal: Path,
    repere: Repere,
    souvenir: Souvenir,
    apports: frozenset[str],
    etat: EtatMemoire,
    config: Path,
    encodage: str,
) -> str:
    """Etape 8, sous le verrou de la memoire que l'appelant tient en `verrou` : la
    fin de la liste d'oubli, puis l'ecriture ; rend le nom ecrit, ou leve `_Refus`.
    `apports` : ceux de la transcription resumee (`_apports`). `etat` : la
    memoire au journal jusqu'au `repere` ; `config` et `encodage` : ou relire ce que la
    conversation et ses copies demandent depuis. Des qu'une ligne est arrivee, le journal est
    relu en entier : ce qui dit une session sans memoire (`journal.sessions_sous_memoire`)
    peut preceder le `repere`.
    Rien n'y attend le modele ; seul le verrou partage du journal y est attendu, au
    plus `journal.ATTENTE_VERROU_S` a chacune des deux lectures."""
    try:
        recentes = relire_depuis(journal, repere, maximum=FENETRE_OUBLI_MAX)
    except JournalIndisponible:
        raise _Refus("journal indisponible, resume perdu") from None
    except JournalAltere:
        # Autre fichier que celui du repere (rotation), fichier raccourci, ou ligne
        # non conforme : la liste d'oubli n'est pas lue en entier.
        raise _Refus("journal altere, resume perdu") from None
    if _oubliee_dans(recentes, souvenir.session):
        raise _Refus("session oubliee, resume perdu", Sortie.OUBLIEE)
    if recentes:
        etat, _ = _etat_au_journal(journal, ", resume perdu")
    _si_admise(
        config,
        encodage,
        souvenir.session,
        etat,
        lambda projet, session: None,
        ", resume perdu",
    )
    # `verrouiller_memoire` a deja exige que `memoire` designe le repertoire
    # verrouille (souvenirs.py, `_memoire_retiree` apres `_prendre_verrou`) ; refait
    # ici, juste avant `ecrire_souvenir` qui rouvre `memoire` par son chemin, pour
    # couvrir la relecture du journal. Reste la fenetre jusqu'a cette reouverture
    # (residu de `verrouiller_memoire`, frontiere root).
    retrait = _memoire_retiree(memoire, verrou)
    if retrait is not None:
        raise _Refus(
            f"memoire {_avec_errno(retrait.code, retrait.cause)}, resume perdu"
        )
    aujourd_hui = _maintenant(", resume perdu").date()
    try:
        try:
            return ecrire_souvenir(memoire, souvenir, aujourd_hui=aujourd_hui)
        except EcritureRefusee as refus:
            if refus.code is not CodeEcriture.PRESENT:
                raise
        # Present avant l'appel au modele, ou ecrit depuis : la comparaison se refait
        # contre le souvenir sur disque, sous ce verrou.
        return remplacer_souvenir(
            memoire, souvenir, apports=apports, aujourd_hui=aujourd_hui
        )
    except EcritureRefusee as refus:
        if refus.code is CodeEcriture.A_JOUR:
            raise _Refus(
                "souvenir deja a jour, resume perdu", Sortie.DEJA_RESUMEE
            ) from None
        if refus.code is CodeEcriture.SYNCHRONISATION:
            raise _Refus(
                f"ecriture {_avec_errno(refus.code.value, refus.errno)}, "
                "souvenir remplace, resume a verifier"
            ) from None
        # Pendant l'ecriture (avant le lien compris) ou apres la publication, root
        # peut renommer, deplacer, reconstruire ou detruire `memoire` avant le
        # controle final : aucun message ne peut dire ou est le souvenir ni
        # s'il a survecu. Les deux codes disent donc seulement « a verifier »
        # (relectures F1, H1, P2-1, P2-2 ; decision de la personne 2026-11-21).
        if refus.code is CodeEcriture.MEMOIRE_RETIREE:
            raise _Refus(
                "ecriture memoire_retiree, memoire changee pendant l'ecriture, "
                "resume a verifier"
            ) from None
        if refus.code is CodeEcriture.CONTROLE_PANNE:
            raise _Refus(
                f"ecriture {_avec_errno(refus.code.value, refus.errno)}, "
                "memoire incertaine apres publication, resume a verifier"
            ) from None
        raise _Refus(
            f"ecriture {_avec_errno(refus.code.value, refus.errno)}, resume perdu"
        ) from None
    except OSError as erreur:
        # `OSError` du listage, qui traverse `ecrire_souvenir` (sa
        # docstring) ; elle precede le lien, rien n'est ecrit.
        raise _Refus(
            f"ecriture panne {_nom_errno(erreur.errno)}, resume perdu"
        ) from None


def _apports(transcription: Transcription) -> frozenset[str]:
    """Les horodatages des apports de `transcription`, tels qu'un souvenir les ecrit."""
    return frozenset(map(horodatage_de_tour, transcription.apports))


def _jour_du_souvenir(transcription: Transcription, fuseau: tzinfo) -> str | None:
    """La date qu'aurait le souvenir de `transcription` : le jour a `fuseau` de son
    premier tour, comme `resumer`. `None` si `resumer` la refuse, avant le modele lui
    aussi : aucun tour (`VIDE`), ou un jour hors du calendrier (`ENTREE`)."""
    if not transcription.tours:
        return None
    premier = transcription.tours[0].horodatage
    try:
        return premier.astimezone(fuseau).date().isoformat()
    except OverflowError:
        return None


def _exiger_remplacable(
    memoire: Path,
    session: str,
    transcription: Transcription,
    jour: str,
    aujourd_hui: Date,
) -> None:
    """Avant tout appel au modele : `_Refus` si un souvenir tire de `transcription` ne
    remplacerait pas celui de `session`, `jour` etant sa date. Refait sous le verrou par
    `remplacer_souvenir`."""
    try:
        ancien = souvenir_de_session(memoire, session, aujourd_hui=aujourd_hui)
    except SouvenirIllisible as refus:
        raise _Refus(f"memoire {_avec_errno(refus.code.value, refus.errno)}") from None
    if ancien is None:
        return  # Retire depuis `souvenir_present` : rien a comparer.
    if type(ancien) is CodeIllisible:
        raise _Refus(f"souvenir present mais ecarte {ancien.value}, rien n'est resume")
    refus = refus_de_remplacement(
        ancien,
        jour,
        horodatage_de_tour(transcription.dernier_apport),
        _apports(transcription),
    )
    if refus is CodeEcriture.A_JOUR:
        raise _Refus("souvenir deja a jour", Sortie.DEJA_RESUMEE)
    if refus is not None:
        raise _Refus(f"transcription {refus.value}, souvenir garde, rien n'est resume")


def _masquer_tours(transcription: Transcription) -> Transcription:
    """`transcription`, les numeros de chaque tour masques."""
    return replace(
        transcription,
        tours=tuple(
            replace(tour, texte=masquer(tour.texte)[0]) for tour in transcription.tours
        ),
    )


def _masquer_souvenir(souvenir: Souvenir) -> Souvenir:
    """`souvenir`, les numeros de chaque texte masques. Reste valide : une marque est
    en ASCII et jamais plus longue que ce qu'elle remplace (`masquage`)."""
    return replace(
        souvenir,
        resume=masquer(souvenir.resume)[0],
        positions_sophia=tuple(masquer(p)[0] for p in souvenir.positions_sophia),
        affirmations_utilisateur=tuple(
            replace(a, texte=masquer(a.texte)[0])
            for a in souvenir.affirmations_utilisateur
        ),
    )


def _sequence(options: argparse.Namespace) -> str:
    """Les etapes 2 a 8 du cadrage V0-3d2 §1 ; rend le nom ecrit, ou leve `_Refus`."""
    session = options.session
    memoire = Path(options.memoire)
    journal = Path(options.journal)
    config = Path(options.config)
    etat, repere = _etat_au_journal(journal, "")
    if session in etat.oubliees:
        raise _Refus("session oubliee", Sortie.OUBLIEE)
    # Le jour de la relecture : un souvenir que `relire_souvenirs` ecarterait a ce
    # jour (`FUTUR` compris) n'est pas « deja resume ».
    maintenant = _maintenant("")
    aujourd_hui = maintenant.date()
    try:
        present = souvenir_present(memoire, session, aujourd_hui=aujourd_hui)
    except SouvenirIllisible as refus:
        raise _Refus(f"memoire {_avec_errno(refus.code.value, refus.errno)}") from None
    if isinstance(present, CodeIllisible):
        # Present au nom, mais la relecture l'ecarterait ; `remplacer_souvenir`
        # refuserait le nouveau (`ECARTE`) apres l'appel au modele.
        # Liberation : geste de la personne (docs/EXPLOITATION.md §3.14).
        raise _Refus(f"souvenir present mais ecarte {present.value}, rien n'est resume")
    if present is not True and present is not False:
        # Ni `True`, ni `CodeIllisible`, ni `False` : le contrat de
        # `souvenir_present` est rompu. Echec ferme, avant tout appel au modele ;
        # sans cette branche, une valeur fausse ferait resumer la session sans comparer
        # a son souvenir (relecture F2-sfh).
        raise _Refus("memoire valeur inattendue, rien n'est resume")
    encodage = options.execution.replace("/", "-")
    transcription = _si_admise(config, encodage, session, etat, lire_transcription)
    jour = _jour_du_souvenir(transcription, maintenant.tzinfo)
    if jour is not None:
        if present:
            _exiger_remplacable(memoire, session, transcription, jour, aujourd_hui)
        if jour > aujourd_hui.isoformat():
            # `ecrire_souvenir` le refuserait (`FUTUR`), l'appel au modele deja paye.
            raise _Refus("transcription futur, rien n'est resume")
    if transcription.lacunes:
        # Aucun verrou n'est tenu ici ; stderr au mieux, le resume continue.
        _sortir(f"{_PROG} : transcription lacunes {transcription.lacunes}", 0)
    transcription = _masquer_tours(transcription)
    try:
        souvenir = resumer(
            transcription,
            repertoire=Path(options.resumeur),
            config_dir=config,
            base=os.environ,
        )
    except ResumeRefuse as refus:
        raise _Refus(_resume(refus)) from None
    # Masque et date par le code, jamais par le modele.
    dernier = transcription.dernier_apport
    apports = _apports(transcription)
    souvenir = replace(
        _masquer_souvenir(souvenir),
        dernier_tour=None if dernier is None else horodatage_de_tour(dernier),
    )
    del transcription
    try:
        verrou = verrouiller_memoire(memoire)
    except VerrouRefuse as refus:
        if refus.code is CodeVerrou.OCCUPEE:
            raise _Refus("memoire occupee, resume perdu, relancer") from None
        raise _Refus(
            f"memoire {_avec_errno(refus.code.value, refus.errno)}, resume perdu"
        ) from None
    try:
        return _ecrire_sous_verrou(
            memoire,
            verrou,
            journal,
            repere,
            souvenir,
            apports,
            etat,
            config,
            encodage,
        )
    finally:
        # Rendu avant tout message : `main` n'ecrit qu'apres ce retour.
        _fermer(verrou)


def _executer(arguments: Sequence[str] | None) -> int:
    # Avant l'analyse d'argv, comme `lanceur.main` : sous un autre encodage, les
    # refus « non UTF-8 » ne voient rien (`lanceur._exiger_encodage_utf8`). Message
    # fixe, en ASCII : jamais le texte de l'exception.
    try:
        _exiger_encodage_utf8()
    except LancementRefuse:
        return _sortir(f"{_PROG} : {_ENCODAGE}", Sortie.REFUS)
    analyseur = _Analyseur(prog=_PROG, description="Resume une session en souvenir.")
    for option in _OPTIONS:
        analyseur.add_argument(option, required=True, action=_UneFois)
    analyseur.add_argument("session")
    options = analyseur.parse_args(arguments)
    # `Path('')` vaut `Path('.')` : une valeur vide designerait le repertoire courant.
    if not all(
        valeur and os.path.isabs(valeur)
        for valeur in (
            options.config,
            options.execution,
            options.memoire,
            options.journal,
            options.resumeur,
        )
    ):
        analyseur.error("chemin vide ou relatif")
    if _EXECUTION.fullmatch(options.execution) is None:
        analyseur.error("repertoire d'execution sans encodage connu")
    if UUID_MOTEUR.fullmatch(options.session) is None:
        analyseur.error("session hors grammaire")
    try:
        nom = _sequence(options)
    except _Refus as refus:
        return _sortir(f"{_PROG} : {refus.raison}", refus.code)
    try:
        _annoncer(f"ecrit {nom}")
    except Exception:  # noqa: BLE001 - nom non rendu : le code 1 le dit.
        return _sortir(
            f"{_PROG} : souvenir ecrit, nom non liste : sortie standard indisponible",
            Sortie.REFUS,
        )
    except BaseException:  # noqa: BLE001 - interruption : write peut-etre complet.
        return _sortir(
            f"{_PROG} : souvenir ecrit, nom peut-etre liste : sortie standard interrompue",
            Sortie.REFUS,
        )
    return Sortie.ECRIT


def main(arguments: Sequence[str] | None = None) -> int:
    """Resume une fois une session en souvenir ; rend un code de `Sortie`.

    Un seul cadre : toute exception, `KeyboardInterrupt` et `SystemExit` compris, sort
    par `_sortir`. Ne touche ni aux descripteurs ni aux signaux : un banc l'appelle en
    processus sans perdre ses flux. La sortie du processus est `point_d_entree`.
    """
    try:
        return _executer(arguments)
    except _ArgumentsInvalides:
        return _sortir(f"{_PROG} : arguments invalides", Sortie.ARGUMENTS)
    except BaseException:  # noqa: BLE001 - interruption ou imprevu : refus, sans trace.
        return _sortir(f"{_PROG} : interrompu, relancer", Sortie.REFUS)


def point_d_entree() -> NoReturn:
    """Script `sophia-resumer` : `main`, puis sortie par le code qu'il rend, ou 1.

    Cadre, masque et residus non promis : `depot._terminer`.
    """
    _terminer(main)


if __name__ == "__main__":
    point_d_entree()
