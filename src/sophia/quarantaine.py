"""Essais d'un document de la boite d'entree, et sa mise en quarantaine.

Neutre : ne connait ni le moteur ni ses codes (registre V0-2b2b, SL4b2c). Chaque
lecture d'un document use un essai, compte dans `<quarantaine>/essais/<sha256>` et
lie a l'inode et a la date de modification (`st_mtime_ns`) du document : un compteur
d'une autre identite vaut zero. `link` et `unlink` ne changent pas `st_mtime_ns`
(mesure le 2026-11-12, noyau 7.2.5, tmpfs et btrfs) ; un nouveau depot porte la date
de son ecriture. Un inode libere puis repris par un redepot ne repart donc a zero que
si les deux ecritures ne tombent pas dans le meme pas de l'horloge du noyau
(granularite non mesuree). Au dernier essai use par le document lui-meme (`essais.compte_un_essai`), le document quitte la
boite pour `<quarantaine>`, accompagne d'une fiche qui ne porte que des codes.

Le deplacement n'est pas une suppression (reserve B8, principe 5 de
`docs/cadrage.md`, levee par la personne le 2026-11-12) aux conditions suivantes,
tenues ici : (a) meme inode, `link` puis `unlink`, jamais de copie ; un autre
systeme de fichiers (`EXDEV`) est un refus sans repli ; (b) le nom de la boite n'est
retire qu'apres le lien en quarantaine rendu durable (`fsync` du repertoire) : le
document existe toujours au moins une fois ; (c) jamais d'ecrasement (`link`
echoue sur un nom present) ; (d) rien n'est purge ici : seul un humain retire un
document de la quarantaine (docs/EXPLOITATION.md §3.10).

Tout se fait sous le verrou du Lecteur, celui que la preparation a pris, et par
descripteur de repertoire : `O_NOFOLLOW` ne porte que sur le dernier composant.
Aucun message de `QuarantaineRefusee` ne porte chemin ni texte ; la cause, s'il y
en a une, est chainee par `from`, et les `OSError` de la chaine (`__cause__`,
`__context__`) passees par ce module sont privees de `filename` et `filename2`
(`_sans_chemin`). Une exception que l'appelant traitait deja a l'entree de la fonction
publique figure aussi dans la chaine (`__context__`) : elle n'est pas touchee, ni ce
qu'elle enchaine.
"""

import enum
import errno
import fcntl
import json
import os
import re
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import NamedTuple

from sophia.depot import document_conforme
from sophia.document import LONGUEUR_EMPREINTE, NOM_DOCUMENT
from sophia.essais import Issue, compte_un_essai
from sophia.repertoires import (
    BOITE_ENTREE,
    ecrire_tout,
    exiger_repertoire_prive,
    ouvrir_repertoire,
)

ESSAIS_MAX = 3
# Quarantaines d'un meme contenu : au-dela, le document reste dans la boite.
QUARANTAINES_MAX = 9
REPERTOIRE_ESSAIS = "essais"
# Recopie de `lanceur.FICHIER_VERROU` (lanceur.py:69) : le contrat ne fait pas
# dependre ce module du lanceur. Une derive refuse tout (VERROU), elle n'ouvre rien.
FICHIER_VERROU = ".sophia-verrou"
MODE_QUARANTAINE = 0o400
# "<essais> <inode> <mtime_ns>\n" : 1 + 1 + 20 + 1 + 20 + 1 octets au plus.
TAILLE_MAX_COMPTEUR = 44
# Ni zero d'essais (un compteur a zero est absent), ni zero en tete ; une date a zero
# s'ecrit "0".
_FORME_COMPTEUR = re.compile(rb"([1-9]) ([1-9][0-9]{0,19}) (0|[1-9][0-9]{0,19})\n")
# Valeur d'un code ferme admis dans une fiche (`verification`, `detail`).
_FORME_CODE = re.compile(r"[a-z][a-z_]{0,39}", re.ASCII)
# Echecs d'ouverture qui disent la forme de ce qui est ouvert ; tout autre `errno`
# (EIO, EMFILE, ENOMEM...) est une panne, `ECRITURE`. EINVAL : dernier composant sans
# nom (`repertoires.ouvrir_repertoire`, repertoires.py:28-29).
_FORMES_COMPTEUR = frozenset(
    {errno.ELOOP, errno.ENXIO, errno.EACCES, errno.EISDIR, errno.ENOTDIR}
)
_FORMES_REPERTOIRE = frozenset(
    {errno.ELOOP, errno.ENOTDIR, errno.ENOENT, errno.EACCES, errno.EINVAL}
)


class CodeQuarantaine(enum.StrEnum):
    # Repertoire absent, lien, ouvert aux tiers, ou chemin portant un NUL.
    REPERTOIRE = "repertoire"
    # Le descripteur n'est pas le verrou du Lecteur, ou une autre description le tient.
    VERROU = "verrou"
    # Compteur d'une autre forme que la sienne (lien, repertoire, mode, contenu...).
    COMPTEUR = "compteur"
    # Le compteur ne porte plus l'essai que l'appelant solde ou annule.
    ETAT = "etat"
    DOCUMENT_ABSENT = "document_absent"
    DOCUMENT_ALTERE = "document_altere"
    # La quarantaine n'est pas sur le systeme de fichiers de la boite (`EXDEV`).
    AUTRE_SYSTEME = "autre_systeme"
    # `QUARANTAINES_MAX` quarantaines de ce contenu deja presentes.
    SATUREE = "saturee"
    # Entree-sortie en echec, ecriture, lecture d'etat ou fermeture.
    ECRITURE = "ecriture"


class QuarantaineRefusee(Exception):
    """Rien n'a ete fait, ou le geste s'est arrete en un point d'ou il reprend.

    Ne porte que `code` : `str()` le rend, `args` ne contient rien d'autre. Pour le
    vidage, `DOCUMENT_ABSENT` et `DOCUMENT_ALTERE` valent une alteration, les autres
    une panne systemique."""

    def __init__(self, code: CodeQuarantaine) -> None:
        super().__init__(code)
        self.code = code

    def __str__(self) -> str:
        return str(self.code)


@dataclass(frozen=True)
class Essai:
    """Un essai commence et compte : `rang` est le compteur apres lui, `inode` et
    `mtime_ns` l'identite du document qu'il a compte."""

    nom: str
    inode: int
    mtime_ns: int
    rang: int


@dataclass(frozen=True)
class Epuise:
    """Le document a use ses `ESSAIS_MAX` essais, ou un geste interrompu l'a deja lie
    en quarantaine (deux liens, `_jumeau`) quel que soit son compteur : rien n'a ete
    ecrit. L'appelant l'acheve par `mettre_en_quarantaine` avec `issue` et
    `verification` a `None` et `essais=ESSAIS_MAX` : le geste ne commence qu'au rang
    `ESSAIS_MAX` (`solder_essai`, ou un `Epuise`). Une fiche deja posee par le geste
    interrompu est gardee (`_poser_fiche`)."""

    nom: str
    inode: int


class _Lieux(NamedTuple):
    boite: int
    quarantaine: int
    essais: int


class _RepertoireRefuse(Exception):
    """Refus de `exiger_repertoire_prive`, converti aussitot en `REPERTOIRE`."""


_TRAITEE_A_L_ENTREE: ContextVar[BaseException | None] = ContextVar(
    "quarantaine_traitee_a_l_entree", default=None
)


def _borne_l_appelant[**P, R](fonction: Callable[P, R]) -> Callable[P, R]:
    """Note l'exception que l'appelant traite a l'entree (`sys.exception()`) pour
    que `_sans_chemin` s'y arrete."""

    @wraps(fonction)
    def enveloppe(*args: P.args, **kwargs: P.kwargs) -> R:
        jeton = _TRAITEE_A_L_ENTREE.set(sys.exception())
        try:
            return fonction(*args, **kwargs)
        finally:
            _TRAITEE_A_L_ENTREE.reset(jeton)

    return enveloppe


@_borne_l_appelant
def commencer_essai(
    verrou: int, lecteur: Path, quarantaine: Path, nom: str
) -> Essai | Epuise:
    """Compte un essai du document `nom` de la boite de `lecteur`, avant sa lecture.

    Le compteur est ecrit et rendu durable avant le retour : un essai interrompu,
    meme par un arret brutal, reste compte (decision B7). Un compteur d'une autre
    identite (inode, `st_mtime_ns`) est celui d'un depot anterieur du meme contenu :
    il vaut zero. Si le `fsync` de `essais/` ou une fermeture echoue apres que le compteur
    est renomme, l'etat d'avant est restaure au mieux (`_decompter` : un de moins, ou
    retrait) et `ECRITURE` est leve : notre panne n'use pas d'essai (decision de la
    personne, 2026-11-12). Un document a deux liens dont le jumeau est en quarantaine
    rend `Epuise` sans lire le compteur : un compteur redescendu ou retire depuis le
    geste interrompu ne le fait pas relire (le Lecteur le refuserait, nlink 1, et
    l'essai serait annule sans fin) ; deux liens sans jumeau, `DOCUMENT_ALTERE`. Leve
    `QuarantaineRefusee`, `TypeError` ou `ValueError` (nom hors grammaire, avant tout
    acces au systeme de fichiers)."""
    _exiger_nom(nom)
    pose: Essai | None = None
    try:
        with _ouvrir(verrou, lecteur, quarantaine) as lieux:
            etat = _document_en_boite(lieux.boite, nom)
            if _jumeau_en_quarantaine(lieux, nom, etat):
                return Epuise(nom, etat.st_ino)
            inode, mtime_ns = etat.st_ino, etat.st_mtime_ns
            empreinte = nom[:LONGUEUR_EMPREINTE]
            compteur = _lire_compteur(lieux.essais, empreinte)
            uses = 0
            if compteur is not None and compteur[1:] == (inode, mtime_ns):
                uses = compteur[0]
            if uses >= ESSAIS_MAX:
                return Epuise(nom, inode)
            essai = Essai(nom, inode, mtime_ns, uses + 1)
            _poser_compteur(lieux.essais, empreinte, essai.rang, inode, mtime_ns)
            pose = essai
            _synchroniser(lieux.essais)
            return essai
    except QuarantaineRefusee:
        if pose is not None:
            # Le compteur renomme est visible : il redescend, ou disparait si sa
            # reecriture echoue aussi. Un repli en echec ne masque pas la panne.
            # Une fermeture en echec a la sortie de `_ouvrir` survient apres le
            # `return` et `essais/` est alors ferme : on le rouvre, le verrou etant
            # toujours tenu par l'appelant (`_ouvrir` le reexige).
            with (
                suppress(QuarantaineRefusee),
                _ouvrir(verrou, lecteur, quarantaine) as lieux,
            ):
                _decompter(lieux, pose)
        raise


@_borne_l_appelant
def solder_essai(
    verrou: int,
    lecteur: Path,
    quarantaine: Path,
    essai: Essai,
    issue: Issue | None,
    verification: enum.Enum | None,
    detail: enum.Enum | None = None,
    *,
    maintenant: Callable[[], float] = time.time,
) -> bool:
    """Solde `essai` selon `issue` (`None` : la lecture a reussi) ; vrai si le
    document a ete mis en quarantaine.

    Succes et `DEJA_FAIT` retirent le compteur ; une issue qui ne compte pas
    (`SYSTEMIQUE`, `ALTERATION`) annule l'essai ; une issue qui compte le laisse, et
    met le document en quarantaine au rang `ESSAIS_MAX`. L'annulation se replie sur
    le retrait du compteur si sa reecriture echoue, et refuse `ETAT` sans rien ecrire
    pour un document dont le jumeau est en quarantaine (`_decompter`). Le compteur doit
    porter `essai` tel que `commencer_essai` l'a rendu, sinon `ETAT` sans rien ecrire.
    `TypeError` pour une `issue` hors `Issue` ou un code hors grammaire, avant tout
    acces au systeme de fichiers."""
    _exiger_essai(essai)
    compte = issue is not None and compte_un_essai(issue)
    _code(verification)
    _code(detail)
    fiche = None
    if compte and essai.rang == ESSAIS_MAX:
        fiche = _fiche(essai.nom, issue, verification, detail, essai.rang, maintenant)
    with _ouvrir(verrou, lecteur, quarantaine) as lieux:
        empreinte = essai.nom[:LONGUEUR_EMPREINTE]
        _exiger_compteur(lieux.essais, essai)
        if issue is None or issue is Issue.DEJA_FAIT:
            _retirer_compteur(lieux.essais, empreinte)
            return False
        if not compte:
            _decompter(lieux, essai)
            return False
        if fiche is None:
            return False
        _deplacer(lieux, essai.nom, fiche, (essai.inode, essai.mtime_ns))
        return True


@_borne_l_appelant
def annuler_essai(verrou: int, lecteur: Path, quarantaine: Path, essai: Essai) -> None:
    """Rend `essai` : le compteur redescend d'un, ou disparait au rang 1 ou si sa
    reecriture echoue (`_decompter`). Pour une lecture interrompue par autre chose
    qu'un refus classe. Le compteur doit porter `essai`, et le document ne pas avoir
    de jumeau en quarantaine (geste interrompu, `_decompter`), sinon `ETAT` sans rien
    ecrire."""
    _exiger_essai(essai)
    with _ouvrir(verrou, lecteur, quarantaine) as lieux:
        _exiger_compteur(lieux.essais, essai)
        _decompter(lieux, essai)


@_borne_l_appelant
def mettre_en_quarantaine(
    verrou: int,
    lecteur: Path,
    quarantaine: Path,
    nom: str,
    *,
    issue: Issue | None,
    verification: enum.Enum | None,
    detail: enum.Enum | None,
    essais: int,
    maintenant: Callable[[], float] = time.time,
) -> None:
    """Deplace `nom` de la boite en quarantaine, avec sa fiche, et retire son compteur.

    Voie d'un document `Epuise` (`issue` et `verification` a `None`, `essais` a
    `ESSAIS_MAX` : dernier essai interrompu avant d'etre solde, ou geste interrompu
    avant sa fiche, dont le verdict est alors perdu) et reprise d'un geste
    interrompu : un document a deux liens dont le jumeau est deja en quarantaine
    reprend la ou il en etait, et une fiche deja posee est gardee. La fiche est construite
    avant tout acces au systeme de fichiers ; une `issue` qui n'use pas d'essai
    (`SYSTEMIQUE`, `ALTERATION`, `DEJA_FAIT`) est refusee avant, `ValueError`."""
    _exiger_nom(nom)
    # `compte_un_essai` leve `TypeError` hors `Issue` (essais.py:36-40).
    if issue is not None and not compte_un_essai(issue):
        raise ValueError("issue qui n'use pas d'essai")
    if type(essais) is not int or not 1 <= essais <= ESSAIS_MAX:
        raise ValueError("essais hors bornes")
    fiche = _fiche(nom, issue, verification, detail, essais, maintenant)
    with _ouvrir(verrou, lecteur, quarantaine) as lieux:
        _deplacer(lieux, nom, fiche, None)


@_borne_l_appelant
def verifier_lieux(verrou: int, lecteur: Path, quarantaine: Path) -> None:
    """Exige ce que chaque geste exige avant d'ecrire : `verrou` tenu sur le fichier
    de verrou de `lecteur`, la boite, la quarantaine et `essais/` presents et
    prives (`_ouvrir`). N'ecrit rien ; pour l'appelant qui lit la boite avant tout
    geste (le vidage). Leve `QuarantaineRefusee`."""
    with _ouvrir(verrou, lecteur, quarantaine):
        pass


def _exiger_nom(nom: str) -> None:
    if type(nom) is not str:
        raise TypeError("nom de document attendu")
    if NOM_DOCUMENT.fullmatch(nom) is None:
        raise ValueError("nom hors de la grammaire des documents")


def _exiger_essai(essai: Essai) -> None:
    if type(essai) is not Essai:
        raise TypeError("essai attendu")
    _exiger_nom(essai.nom)
    if type(essai.inode) is not int or essai.inode < 1:
        raise TypeError("inode attendu")
    if type(essai.mtime_ns) is not int or essai.mtime_ns < 0:
        raise TypeError("date de modification attendue")
    if type(essai.rang) is not int or not 1 <= essai.rang <= ESSAIS_MAX:
        raise TypeError("rang attendu")


def _code(valeur: enum.Enum | None) -> str | None:
    """La valeur d'un code ferme, `None` pour `None` ; `TypeError` sinon."""
    if valeur is None:
        return None
    if (
        not isinstance(valeur, enum.Enum)
        or type(valeur.value) is not str
        or _FORME_CODE.fullmatch(valeur.value) is None
    ):
        raise TypeError("code ferme attendu")
    return valeur.value


def _fiche(
    nom: str,
    issue: Issue | None,
    verification: enum.Enum | None,
    detail: enum.Enum | None,
    essais: int,
    maintenant: Callable[[], float],
) -> bytes:
    """Une ligne JSON ASCII, cles triees : des codes, jamais de contenu."""
    date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(maintenant()))
    valeurs = {
        "version": 1,
        "document": nom,
        "issue": None if issue is None else issue.value,
        "verification": _code(verification),
        "detail": _code(detail),
        "essais": essais,
        "date": date,
    }
    texte = json.dumps(
        valeurs, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return (texte + "\n").encode("ascii")


@contextmanager
def _ouvrir(verrou: int, lecteur: Path, quarantaine: Path) -> Iterator[_Lieux]:
    """Les repertoires du geste, ouverts sans suivre de lien, prives, sous le verrou
    du Lecteur exige avant toute ecriture. `essais/` n'est jamais cree."""
    if type(verrou) is not int:
        raise TypeError("descripteur de verrou attendu")
    with ExitStack() as pile:
        repertoire = _repertoire(pile, lecteur, None, "lecteur")
        _exiger_verrou(verrou, repertoire)
        boite = _repertoire(pile, BOITE_ENTREE, repertoire, "boite d'entree")
        lieu = _repertoire(pile, quarantaine, None, "quarantaine")
        essais = _repertoire(pile, REPERTOIRE_ESSAIS, lieu, "essais")
        yield _Lieux(boite, lieu, essais)


def _repertoire(
    pile: ExitStack, nom: str | Path, dir_fd: int | None, libelle: str
) -> int:
    try:
        descripteur = ouvrir_repertoire(nom, dir_fd=dir_fd)
    except ValueError as erreur:
        # Un NUL dans le chemin (mesure le 2026-11-12, Python 3.14.7).
        raise QuarantaineRefusee(CodeQuarantaine.REPERTOIRE) from erreur
    except OSError as erreur:
        code = _code_panne(erreur, _FORMES_REPERTOIRE, CodeQuarantaine.REPERTOIRE)
        raise QuarantaineRefusee(code) from _sans_chemin(erreur)
    pile.enter_context(_fermant(descripteur))
    try:
        exiger_repertoire_prive(descripteur, libelle, _RepertoireRefuse)
    except _RepertoireRefuse as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.REPERTOIRE) from erreur
    except OSError as erreur:
        # `fstat` d'un descripteur ouvert : une panne, pas une forme.
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    return descripteur


def _exiger_verrou(verrou: int, lecteur: int) -> None:
    """`verrou` est le fichier de verrou de `lecteur`, et ce descripteur le tient.

    `flock` sur une description qui tient deja le verrou exclusif reussit ; sur une
    autre description du meme fichier, dans le meme processus, il echoue (`EAGAIN`) :
    mesure le 2026-11-12, Python 3.14.7, Linux. Le verrou n'est jamais relache ici."""
    try:
        designe = os.stat(FICHIER_VERROU, dir_fd=lecteur, follow_symlinks=False)
        if not os.path.samestat(os.fstat(verrou), designe):
            raise QuarantaineRefusee(CodeQuarantaine.VERROU)
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.VERROU) from _sans_chemin(erreur)


def _document_en_boite(boite: int, nom: str) -> os.stat_result:
    """L'etat du document `nom` ; une date negative ne s'ecrit pas dans un compteur
    et ne vient pas de `sophia-deposer` : `DOCUMENT_ALTERE`."""
    etat = _etat(boite, nom)
    if etat is None:
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ABSENT)
    if not stat.S_ISREG(etat.st_mode) or etat.st_mtime_ns < 0:
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)
    return etat


def _jumeau_en_quarantaine(lieux: _Lieux, nom: str, etat: os.stat_result) -> bool:
    """Vrai si le document `nom`, d'etat `etat`, a deux liens dont l'un est en
    quarantaine (`_jumeau`) : un geste interrompu apres le lien, que seul `_deplacer`
    acheve. Faux pour tout autre nombre de liens ; deux liens sans jumeau,
    `DOCUMENT_ALTERE`."""
    if etat.st_nlink != 2:
        return False
    empreinte, extension = nom.split(".")
    _jumeau(lieux.quarantaine, empreinte, extension, etat)
    return True


def _etat(repertoire: int, nom: str) -> os.stat_result | None:
    """L'etat de `nom` sans suivre de lien, `None` s'il est absent."""
    try:
        return os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)


def _lire_compteur(essais: int, empreinte: str) -> tuple[int, int, int] | None:
    """(essais uses, inode, `st_mtime_ns`), `None` pour un compteur absent ;
    `COMPTEUR` pour toute autre forme que la sienne, jamais lue comme zero ni comme
    epuisee ; `ECRITURE` pour une panne d'entree-sortie (`_FORMES_COMPTEUR`)."""
    try:
        descripteur = os.open(
            empreinte,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=essais,
        )
    except FileNotFoundError:
        return None
    except OSError as erreur:
        code = _code_panne(erreur, _FORMES_COMPTEUR, CodeQuarantaine.COMPTEUR)
        raise QuarantaineRefusee(code) from _sans_chemin(erreur)
    with _fermant(descripteur):
        try:
            etat = os.fstat(descripteur)
            if (
                not stat.S_ISREG(etat.st_mode)
                or etat.st_nlink != 1
                or etat.st_uid != os.geteuid()
                or stat.S_IMODE(etat.st_mode) != MODE_QUARANTAINE
            ):
                raise QuarantaineRefusee(CodeQuarantaine.COMPTEUR)
            contenu = b""
            while len(contenu) <= TAILLE_MAX_COMPTEUR:
                bloc = os.read(descripteur, TAILLE_MAX_COMPTEUR + 1 - len(contenu))
                if not bloc:
                    break
                contenu += bloc
        except OSError as erreur:
            code = _code_panne(erreur, _FORMES_COMPTEUR, CodeQuarantaine.COMPTEUR)
            raise QuarantaineRefusee(code) from _sans_chemin(erreur)
    forme = _FORME_COMPTEUR.fullmatch(contenu)
    if forme is None or int(forme[1]) > ESSAIS_MAX:
        raise QuarantaineRefusee(CodeQuarantaine.COMPTEUR)
    return int(forme[1]), int(forme[2]), int(forme[3])


def _exiger_compteur(essais: int, essai: Essai) -> None:
    if _lire_compteur(essais, essai.nom[:LONGUEUR_EMPREINTE]) != (
        essai.rang,
        essai.inode,
        essai.mtime_ns,
    ):
        raise QuarantaineRefusee(CodeQuarantaine.ETAT)


def _ecrire_compteur(
    essais: int, empreinte: str, uses: int, inode: int, mtime_ns: int
) -> None:
    _poser_compteur(essais, empreinte, uses, inode, mtime_ns)
    _synchroniser(essais)


def _poser_compteur(
    essais: int, empreinte: str, uses: int, inode: int, mtime_ns: int
) -> None:
    """Remplace le compteur d'un coup : fichier `.<empreinte>.nouveau`, rendu
    durable, puis renomme ; le `fsync` de `essais/` revient a l'appelant. Un reste
    d'ecriture interrompue est retire d'abord, sous le verrou ; une ecriture en
    echec retire le sien."""
    nouveau = f".{empreinte}.nouveau"
    try:
        os.unlink(nouveau, dir_fd=essais)
    except FileNotFoundError:
        pass
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    try:
        descripteur = os.open(
            nouveau,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            MODE_QUARANTAINE,
            dir_fd=essais,
        )
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    try:
        try:
            with _fermant(descripteur):
                ecrire_tout(descripteur, f"{uses} {inode} {mtime_ns}\n".encode("ascii"))
                os.fchmod(descripteur, MODE_QUARANTAINE)
                os.fsync(descripteur)
            os.rename(nouveau, empreinte, src_dir_fd=essais, dst_dir_fd=essais)
        except OSError as erreur:
            raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    except QuarantaineRefusee:
        # Un retrait en echec est sans effet sur le refus : le reste sera retire au
        # coup suivant, en tete de cette fonction.
        with suppress(OSError):
            os.unlink(nouveau, dir_fd=essais)
        raise


def _retirer_compteur(essais: int, empreinte: str) -> None:
    try:
        os.unlink(empreinte, dir_fd=essais)
    except FileNotFoundError:
        pass
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    _synchroniser(essais)


def _decompter(lieux: _Lieux, essai: Essai) -> None:
    """Le compteur redescend d'un. Si la reecriture echoue, il est retire : le
    document regagne tous ses essais plutot que d'en garder un use par notre panne
    (decision de la personne, 2026-11-12). Leve `ECRITURE` si le retrait echoue
    aussi, et `ETAT`, sans rien ecrire, si le document a un jumeau confirme en
    quarantaine : son geste reste a achever (`commencer_essai` le rend `Epuise`).
    Toute autre lecture d'etat refusee (document altere, panne `EIO`/`ENOMEM` au
    `stat` ou au balayage de la quarantaine) ne bloque pas : la redescente ou le
    retrait suit, comme pour tout autre document."""
    jumeau = False
    try:
        etat = _etat(lieux.boite, essai.nom)
        if etat is not None:
            jumeau = _jumeau_en_quarantaine(lieux, essai.nom, etat)
    except QuarantaineRefusee:
        # Deux liens sans jumeau (alteration) ou lecture en panne : pas de jumeau
        # confirme, donc pas de geste a achever que l'on sache nommer.
        pass
    if jumeau:
        raise QuarantaineRefusee(CodeQuarantaine.ETAT)
    essais = lieux.essais
    empreinte = essai.nom[:LONGUEUR_EMPREINTE]
    if essai.rang > 1:
        try:
            _ecrire_compteur(
                essais, empreinte, essai.rang - 1, essai.inode, essai.mtime_ns
            )
            return
        except QuarantaineRefusee:
            pass
    _retirer_compteur(essais, empreinte)


def _synchroniser(descripteur: int) -> None:
    try:
        os.fsync(descripteur)
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)


def _deplacer(
    lieux: _Lieux, nom: str, fiche: bytes, identite: tuple[int, int] | None
) -> None:
    """Le geste, dans l'ordre du cadrage : lien en quarantaine, fiche, `fsync` de la
    quarantaine, retrait du nom de la boite, `fsync` de la boite, retrait du compteur.

    Interrompu entre le lien et le retrait, le document a deux liens : quel que soit
    son compteur, `commencer_essai` le rend `Epuise`, et le geste suivant le reconnait
    a son jumeau. `identite` (inode, `st_mtime_ns`),
    si elle est donnee, est celle que l'essai a comptee : un autre document sous ce
    nom est une alteration."""
    empreinte, extension = nom.split(".")
    etat = _etat(lieux.boite, nom)
    if etat is None:
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ABSENT)
    if (
        identite is not None and (etat.st_ino, etat.st_mtime_ns) != identite
    ) or not stat.S_ISREG(etat.st_mode):
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)
    if etat.st_nlink == 1:
        _exiger_conforme(lieux.boite, nom)
        rang = _lier(lieux, nom, empreinte, extension, etat)
    elif etat.st_nlink == 2:
        rang = _jumeau(lieux.quarantaine, empreinte, extension, etat)
    else:
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)
    _poser_fiche(lieux.quarantaine, f"{empreinte}.{rang}.fiche", fiche)
    _synchroniser(lieux.quarantaine)
    # (b) : le nom de la boite ne part que s'il designe encore ce qui est en
    # quarantaine, rendu durable juste au-dessus.
    present = _etat(lieux.boite, nom)
    if present is not None:
        if not os.path.samestat(present, etat):
            raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)
        try:
            os.unlink(nom, dir_fd=lieux.boite)
        except OSError as erreur:
            raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    _synchroniser(lieux.boite)
    _retirer_compteur(lieux.essais, empreinte)


def _exiger_conforme(boite: int, nom: str) -> None:
    try:
        conforme = document_conforme(boite, nom)
    except FileNotFoundError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ABSENT) from _sans_chemin(
            erreur
        )
    except OSError as erreur:
        # Ouverture ou lecture en echec sans alteration attestee (`document_conforme`).
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    if not conforme:
        raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)


def _lier(
    lieux: _Lieux, nom: str, empreinte: str, extension: str, etat: os.stat_result
) -> int:
    """Lie le document au premier rang libre et rend ce rang. Un rang dont la fiche
    est presente sans document est saute : la fiche d'un autre n'est pas reprise."""
    for rang in range(1, QUARANTAINES_MAX + 1):
        if _etat(lieux.quarantaine, f"{empreinte}.{rang}.fiche") is not None:
            continue
        cible = f"{empreinte}.{rang}.{extension}"
        try:
            os.link(
                nom,
                cible,
                src_dir_fd=lieux.boite,
                dst_dir_fd=lieux.quarantaine,
                follow_symlinks=False,
            )
        except FileExistsError:
            continue
        except FileNotFoundError as erreur:
            _sans_chemin(erreur)
            # ENOENT vise la source ou le repertoire cible (supprime, descripteur
            # encore ouvert) : seul un nom parti de la boite est une absence.
            code = CodeQuarantaine.ECRITURE
            if _etat(lieux.boite, nom) is None:
                code = CodeQuarantaine.DOCUMENT_ABSENT
            raise QuarantaineRefusee(code) from erreur
        except OSError as erreur:
            code = CodeQuarantaine.ECRITURE
            if erreur.errno == errno.EXDEV:
                code = CodeQuarantaine.AUTRE_SYSTEME
            raise QuarantaineRefusee(code) from _sans_chemin(erreur)
        lie = _etat(lieux.quarantaine, cible)
        if lie is None or not os.path.samestat(lie, etat):
            # Le nom a change entre l'examen et le lien : le lien pose ici est retire,
            # le document de la boite n'est pas touche.
            try:
                os.unlink(cible, dir_fd=lieux.quarantaine)
            except OSError as erreur:
                raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(
                    erreur
                )
            raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)
        return rang
    raise QuarantaineRefusee(CodeQuarantaine.SATUREE)


def _jumeau(
    quarantaine: int, empreinte: str, extension: str, etat: os.stat_result
) -> int:
    """Le rang ou un geste interrompu a deja lie ce document, sinon `DOCUMENT_ALTERE` :
    un second lien venu d'ailleurs n'est pas une reprise."""
    for rang in range(1, QUARANTAINES_MAX + 1):
        lie = _etat(quarantaine, f"{empreinte}.{rang}.{extension}")
        if lie is not None and os.path.samestat(lie, etat):
            return rang
    raise QuarantaineRefusee(CodeQuarantaine.DOCUMENT_ALTERE)


def _poser_fiche(quarantaine: int, nom: str, fiche: bytes) -> None:
    """Publie `fiche` sous `nom`, 0400, d'un coup (`depot._publier`, depot.py:118) ;
    une fiche deja presente est gardee : c'est celle d'un geste interrompu."""
    try:
        temporaire = os.open(
            ".",
            os.O_TMPFILE | os.O_WRONLY | os.O_CLOEXEC,
            MODE_QUARANTAINE,
            dir_fd=quarantaine,
        )
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)
    with _fermant(temporaire):
        try:
            ecrire_tout(temporaire, fiche)
            os.fchmod(temporaire, MODE_QUARANTAINE)
            os.fsync(temporaire)
            # Lien d'un O_TMPFILE par /proc avec `dst_dir_fd` : mesures de
            # depot.py:138-143.
            os.link(
                f"/proc/self/fd/{temporaire}",
                nom,
                dst_dir_fd=quarantaine,
                follow_symlinks=True,
            )
        except FileExistsError:
            pass
        except OSError as erreur:
            raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)


@contextmanager
def _fermant(descripteur: int) -> Iterator[int]:
    """Ferme `descripteur` en sortie. Une fermeture en echec ne remplace jamais une
    exception deja en cours ; seule, elle devient `ECRITURE`. Pas de nouvel essai :
    close(2) libere le descripteur meme en echec sous Linux (page de manuel, non
    mesure)."""
    try:
        yield descripteur
    except BaseException:
        with suppress(OSError):
            os.close(descripteur)
        raise
    try:
        os.close(descripteur)
    except OSError as erreur:
        raise QuarantaineRefusee(CodeQuarantaine.ECRITURE) from _sans_chemin(erreur)


def _code_panne(
    erreur: OSError, formes: frozenset[int], code: CodeQuarantaine
) -> CodeQuarantaine:
    """`code` si `erreur` dit la forme de ce qui est ouvert, `ECRITURE` sinon."""
    return code if erreur.errno in formes else CodeQuarantaine.ECRITURE


def _sans_chemin(erreur: BaseException) -> BaseException:
    """Retire `filename` et `filename2` des `OSError` de `erreur` et de sa chaine
    (`__cause__`, `__context__`) : un journal qui imprime la chaine n'y lit aucun
    chemin. `del` les remet a vide et `str()` ne les cite plus ; leur mise a `None`
    laisserait `: None` dans le message (mesure le 2026-11-12, Python 3.14.7).

    Le parcours s'arrete a l'exception que l'appelant traitait a l'entree de la
    fonction publique (`_borne_l_appelant`, comparee par identite) : elle n'est pas
    touchee, ni ce qu'elle enchaine."""
    appelant = _TRAITEE_A_L_ENTREE.get()
    vues: set[int] = set()
    pile: list[BaseException | None] = [erreur]
    while pile:
        courante = pile.pop()
        if courante is None or courante is appelant or id(courante) in vues:
            continue
        vues.add(id(courante))
        if isinstance(courante, OSError):
            del courante.filename
            del courante.filename2
        pile += [courante.__cause__, courante.__context__]
    return erreur
