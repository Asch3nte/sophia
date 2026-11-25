"""Report des oublis apres une rotation du journal : `sophia-reporter-oublis`.

Le journal est la liste d'oubli (`journal.sessions_oubliees`) : un fichier neuf ne
porte pas les lignes `oubli` du precedent, et une session oubliee redeviendrait
resumable. Pas de rotation sans report des oublis (invariant du manifeste) : cette
commande le fait, et le verifie. Rotation interdite tant que l'outil de rotation root
n'existe pas (`docs/EXPLOITATION.md` §3.5) : elle en est la brique de report, appelee
par aucune procedure.

`sophia-reporter-oublis`, lance sous le compte de Sophia, avec `--ancien` (le fichier
du journal deplace par la rotation), `--journal` (le repertoire du journal neuf) et
`--memoire` (le repertoire des souvenirs), toutes requises, une fois, absolues et
non vides. Ni aide, ni abreviation, ni option repetee (`depot._Analyseur`). Comme
`sophia-oublier`, aucun outil rendu au moteur ne la lance (`oubli`).

Sequence, par tour (`TOURS_MAX` au plus) : la liste d'oubli de l'ancien fichier
(`journal.sessions_oubliees_archive`, chaine entiere verifiee), puis celle du neuf
(`journal.sessions_oubliees`) ; chaque session de l'ancien pas encore traitee, dans
l'ordre, est oubliee comme par `sophia-oublier` : verrou de la memoire
(`souvenirs.verrouiller_memoire`), puis `souvenirs.oublier_souvenir`, une ligne
`oubli` au journal neuf, puis le retrait des copies s'il en reste. Absente du neuf,
l'oubli est toujours anticipable (`anticipable` laisse a `None`) : l'ancien journal
peut porter des sessions de la seule grammaire `journal.SESSION` (prefixes, ecrites
avant la decision Q3 du 2026-11-17), reportees telles quelles. Deja presente dans le
neuf, elle n'est reprise que s'il en reste une copie (`anticipable` toujours faux :
`CodeOubli.ABSENT` avant toute ligne, `souvenirs.py:1278-1283`, et rien n'est
ecrit) ; sinon une ligne de plus et le retrait : une panne apres la ligne d'un
premier passage (`fsync` du journal en echec apres le `write`, `journal.py:715-718` ;
interruption) laisse la session au neuf et ses copies en memoire, et la relance les
retire (passe hostile 2 V0-3d2a, H7). Puis l'ancien fichier est relu : s'il a change
(un ecrivain qui l'avait ouvert avant le deplacement y a ajoute une ligne), un nouveau
tour commence, pour les seules sessions pas encore traitees. Enfin, la liste du neuf
doit contenir celle de l'ancien. Relancer reporte ce qui manque et retire les copies
restantes ; une relance prend donc le verrou de la memoire par session de l'ancien.

Codes de sortie (`Sortie`) : 0, report fait et verifie : stdout
`reporte <n> oubli(s), <m> deja present(s), <k> copie(s) retiree(s)` (`n` sessions
absentes du neuf, `m` les autres sessions de l'ancien, `k` les copies retirees par
cette execution, toutes sessions confondues) ; 1, refus ou panne, ou report fait mais
une copie retiree avait un autre lien dur : stderr dit combien d'oublis ont ete
reportes avant l'arret (`rien n'est reporte` seulement si aucune ligne n'a pu etre
ecrite), et `relancer` si une ligne a pu etre ecrite ou si la cause est passagere (une cause durable apres une ligne ecrite le dit aussi : la relance echouera encore, registre H12) ; 2, arguments
invalides, rien lu ni reporte. stderr : un message fixe `sophia-reporter-oublis :
...`, un code ferme et le nom d'un errno au plus ; jamais un chemin, ni une session,
ni le texte d'une exception.
"""

import enum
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
    Horodateur,
    JournalAltere,
    JournalIndisponible,
    Repere,
    ecrire,
    horodatage_courant,
    sessions_oubliees,
    sessions_oubliees_archive,
)
from sophia.magasin import _fermer
from sophia.oubli import _cause, _entree, _LigneNonConstruite
from sophia.souvenirs import (
    CodeOubli,
    CodeVerrou,
    OubliRefuse,
    VerrouRefuse,
    oublier_souvenir,
    verrouiller_memoire,
)

_PROG = "sophia-reporter-oublis"
_OPTIONS = ("--ancien", "--journal", "--memoire")

# Tours de report au plus : chacun suppose qu'un ecrivain a ajoute une ligne a
# l'ancien fichier pendant le precedent. Choisi, non mesure : hors course (rotation
# session arretee, a tenir par l'outil de rotation), un tour suffit.
TOURS_MAX = 5


class Sortie(enum.IntEnum):
    """Codes de sortie ; 1 et 2 ont le sens de ceux de `sophia-oublier`."""

    REPORTE = 0
    REFUS = 1
    ARGUMENTS = 2


class _Ligne(enum.Enum):
    """La ligne `oubli` de la session en cours, a l'arret."""

    ABSENTE = "absente"
    # `journal.ecrire` a leve `JournalIndisponible` : il le leve aussi apres un
    # `write` entier, quand `fsync` echoue (`journal.py:715-718`).
    INCERTAINE = "incertaine"
    ECRITE = "ecrite"


class _Arret(Exception):
    """Le report s'arrete : `raison`, un texte fixe sans chemin ni session ;
    `relancer`, vrai si la cause est passagere ou si une ligne a pu etre ecrite (une cause durable apres une ligne ecrite le laisse vrai) ; `ligne`, l'etat de
    la ligne `oubli` de la session en cours (`_Ligne.ABSENTE` hors d'un oubli)."""

    def __init__(
        self, raison: str, *, relancer: bool = False, ligne: _Ligne = _Ligne.ABSENTE
    ) -> None:
        super().__init__(raison)
        self.raison = raison
        self.relancer = relancer
        self.ligne = ligne


def _prevenir(noms: tuple[str, ...]) -> None:
    """Avant la ligne : le contenu de `len(noms)` fichiers survivra sous un autre lien
    dur. Au mieux (`_sortir`) : jamais une exception, jamais un nom ni un chemin."""
    _sortir(
        f"{_PROG} : attention, {len(noms)} fichier(s) ont un autre lien dur : "
        "si l'oubli se poursuit, le contenu survit sous un autre nom",
        Sortie.REFUS,
    )


def _lire_ancien(ancien: Path) -> tuple[frozenset[str], Repere]:
    try:
        return sessions_oubliees_archive(ancien)
    except JournalAltere:
        raise _Arret("ancien journal altere") from None
    except JournalIndisponible:
        raise _Arret("ancien journal illisible") from None


def _lire_neuf(journal: Path) -> tuple[frozenset[str], Repere]:
    try:
        return sessions_oubliees(journal)
    except JournalAltere:
        raise _Arret("journal altere") from None
    except JournalIndisponible:
        raise _Arret("journal indisponible", relancer=True) from None


def _jamais(session: str) -> bool:
    return False


def _journaliser(journal: Path, session: str, horodater: Horodateur) -> None:
    """La ligne d'oubli de `session`, construite avant toute ecriture, comme
    `oubli._journaliser` : une construction qui echoue (`horodater` compris) leve
    `_LigneNonConstruite`, rien n'etant ecrit ; `ecrire` est celui de ce module."""
    try:
        entree = _entree(session, horodater)
    except Exception as erreur:  # Rien d'ecrit, quelle que soit la cause.
        raise _LigneNonConstruite from erreur
    ecrire(journal, entree)


def _reporter(
    memoire: Path,
    journal: Path,
    session: str,
    *,
    presente: bool,
    horodater: Horodateur,
) -> tuple[int, int]:
    """Oublie `session` comme `sophia-oublier` ; rend le nombre de copies retirees, et
    parmi elles de celles qui avaient un autre lien dur. Absente du neuf, l'oubli est
    toujours anticipable ; `presente`, il ne l'est jamais et, sans copie, rien n'est
    ecrit : `(0, 0)`. `_Arret` sinon, verrou rendu."""
    try:
        verrou = verrouiller_memoire(memoire)
    except VerrouRefuse as refus:
        if refus.code is CodeVerrou.OCCUPEE:
            raise _Arret("memoire occupee", relancer=True) from None
        raise _Arret(_cause(refus.code, refus.errno)) from None
    try:
        oubli = oublier_souvenir(
            memoire,
            session,
            journaliser=lambda: _journaliser(journal, session, horodater),
            prevenir=_prevenir,
            anticipable=_jamais if presente else None,
        )
    except _LigneNonConstruite:
        # Rien d'ecrit (`oubli._journaliser`), rien de retire : `oublier_souvenir`
        # appelle `journaliser` avant `_retirer` et laisse traverser ce qu'il leve
        # (souvenirs.py, `oublier_souvenir`, lu). Pas de relance de ce seul fait,
        # comme `sophia-oublier` (`oubli._executer`, lu).
        raise _Arret("ligne d'oubli non construite") from None
    except JournalIndisponible:
        raise _Arret(
            "journal indisponible, la ligne d'oubli en cours peut etre ecrite",
            relancer=True,
            ligne=_Ligne.INCERTAINE,
        ) from None
    except OubliRefuse as refus:
        if refus.oubli is None:
            if presente and refus.code is CodeOubli.ABSENT:
                return 0, 0
            raise _Arret(_cause(refus.code, refus.errno)) from None
        # La ligne est ecrite : une relance reprend la session tant qu'une copie reste.
        raise _Arret(
            f"{_cause(refus.code, refus.errno)}, des copies d'une session reportee "
            "peuvent rester dans la memoire",
            relancer=True,
            ligne=_Ligne.ECRITE,
        ) from None
    finally:
        _fermer(verrou)
    return len(oubli.retires), len(oubli.autres_liens)


def _executer(arguments: Sequence[str] | None, horodater: Horodateur) -> int:
    analyseur = _Analyseur(
        prog=_PROG, description="Reporte les oublis d'un journal archive."
    )
    for option in _OPTIONS:
        analyseur.add_argument(option, required=True, action=_UneFois)
    options = analyseur.parse_args(arguments)
    # `Path('')` vaut `Path('.')` : une valeur vide designerait le repertoire courant.
    if not all(
        valeur and os.path.isabs(valeur)
        for valeur in (options.ancien, options.journal, options.memoire)
    ):
        analyseur.error("chemin vide ou relatif")
    ancien = Path(options.ancien)
    journal = Path(options.journal)
    memoire = Path(options.memoire)
    reportes = 0
    retires = 0
    autres_liens = 0
    # Une ligne `oubli` au moins a pu etre ecrite par cette execution.
    ecrit = False
    traitees: set[str] = set()
    try:
        anciens, repere = _lire_ancien(ancien)
        for _ in range(TOURS_MAX):
            presents, repere_neuf = _lire_neuf(journal)
            if (repere_neuf.dev, repere_neuf.ino) == (repere.dev, repere.ino):
                raise _Arret("l'ancien journal est le journal en service")
            for session in sorted(anciens - traitees):
                presente = session in presents
                try:
                    copies, liens = _reporter(
                        memoire,
                        journal,
                        session,
                        presente=presente,
                        horodater=horodater,
                    )
                except _Arret as arret:
                    if arret.ligne is not _Ligne.ABSENTE:
                        ecrit = True
                    if arret.ligne is _Ligne.ECRITE and not presente:
                        reportes += 1
                    raise
                traitees.add(session)
                retires += copies
                autres_liens += liens
                if not presente:
                    reportes += 1
                    ecrit = True
                elif copies:
                    ecrit = True
            relus, repere_relu = _lire_ancien(ancien)
            if repere_relu == repere:
                break
            anciens, repere = relus, repere_relu
        else:
            raise _Arret("l'ancien journal change encore", relancer=True)
        presents, _ = _lire_neuf(journal)
        if not anciens <= presents:
            raise _Arret("report incomplet", relancer=True)
    except _Arret as arret:
        message = f"{_PROG} : {arret.raison}"
        if reportes:
            message += f", {reportes} oubli(s) reporte(s)"
        elif not ecrit:
            message += ", rien n'est reporte"
        if ecrit or arret.relancer:
            message += ", relancer"
        return _sortir(message, Sortie.REFUS)
    bilan = (
        f"reporte {reportes} oubli(s), {len(anciens) - reportes} deja present(s), "
        f"{retires} copie(s) retiree(s)"
    )
    try:
        _annoncer(bilan)
    except Exception:  # noqa: BLE001 - bilan non rendu : le code 1 le dit.
        return _sortir(f"{_PROG} : {bilan}, sortie standard indisponible", Sortie.REFUS)
    if autres_liens:
        return _sortir(
            f"{_PROG} : {autres_liens} copie(s) retiree(s) avai(en)t un autre lien "
            "dur : le contenu survit sous un autre nom",
            Sortie.REFUS,
        )
    return Sortie.REPORTE


def main(
    arguments: Sequence[str] | None = None,
    *,
    horodater: Horodateur = horodatage_courant,
) -> int:
    """Reporte une fois les oublis d'un journal archive ; rend un code de `Sortie`.

    Un seul cadre : toute exception, `KeyboardInterrupt` et `SystemExit` compris, sort
    par `_sortir`. Ne touche ni aux descripteurs ni aux signaux : un banc l'appelle en
    processus sans perdre ses flux. La sortie du processus est `point_d_entree`.
    `horodater` donne le `t` de chaque ligne d'oubli reportee, comme
    `oubli.main` (`horodatage_courant` ; un autre ne sert qu'aux bancs). S'il leve
    (en `Exception`) ou sort de la grammaire, ou si la construction de la ligne leve
    toute autre `Exception` (`_journaliser`), la session en cours n'a ni ligne ni
    retrait : refus `ligne d'oubli non construite`, avec le compte des sessions deja
    reportees, comme tout arret (`_Arret`).
    """
    try:
        return _executer(arguments, horodater)
    except _ArgumentsInvalides:
        return _sortir(f"{_PROG} : arguments invalides", Sortie.ARGUMENTS)
    except BaseException:  # noqa: BLE001 - interruption ou imprevu : refus, sans trace.
        return _sortir(
            f"{_PROG} : interrompu, des oublis ont pu etre reportes, relancer",
            Sortie.REFUS,
        )


def point_d_entree() -> NoReturn:
    """Script `sophia-reporter-oublis` : `main`, puis sortie par le code qu'il rend, ou 1.

    Cadre, masque et residus non promis : `depot._terminer`.
    """
    _terminer(main)


if __name__ == "__main__":
    point_d_entree()
