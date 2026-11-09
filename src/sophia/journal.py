"""Journal des decisions, en ajout seul et chaine, sans rien du moteur.

Une ligne JSON par decision, cles en ordre fixe, ASCII, au plus `LIGNE_MAX` octets.
Aucune valeur n'y entre sans enumeration ni grammaire : il ne doit pas devenir un
canal d'injection vers qui le relira. Le fichier n'est jamais cree ici : son absence
est un refus.

Chaque ligne porte l'empreinte de la precedente (`prec`) : `verifier_chaine` detecte
une ligne modifiee, retiree ou inseree avant la derniere, tant que les empreintes
suivantes n'ont pas ete refaites. Elle ne detecte ni une coupure de la queue (les
lignes restantes se chainent encore), ni une reecriture qui refait les empreintes
(sha256 sans secret : qui peut ecrire le fichier les refait). Ce qui interdit les
deux est l'attribut append-only du systeme de fichiers (`chattr +a`) : le fichier ne
s'ouvre plus en ecriture qu'en ajout et ne se tronque plus, et seul root le pose ou
le retire (chattr(1), truncate(2) ; non mesure ici, faute de root). `ecrire` relit
l'attribut a chaque ecriture, sur le descripteur qu'il vient d'ouvrir, et refuse
sans lui : sur un systeme de fichiers ordinaire, un fichier mis a la place du vrai ne
le porte pas, et un `chattr -a` en cours de session se voit a l'ecriture suivante. Le
lanceur l'exige aussi avant la session, comme alerte precoce.

Ce qui reste, accepte par la personne (registre V0-2a, decisions sur H1 et P1) :
des lignes forgees et bien chainees, ajoutees par le compte ecrivain lui-meme (l'ajout
seul les permet, la chaine les accepte) ; le deplacement du repertoire du vrai journal
par un compte qui peut modifier l'un de ses ancetres : tant qu'il dure, chaque
ecriture trouve un fichier absent ou sans l'attribut et refuse (deni de service, pas
falsification) ; et, sur un fichier dont root a retire l'attribut, une coupure de la
queue que rien ne detecte.

Frontiere : ces garde-fous protegent contre le modele et contre les tiers ; ils ne
protegent pas contre du code arbitraire execute sous le compte de Sophia
(substitution du fichier, FUSE, ptrace) : c'est la frontiere. Le durcissement de
deploiement et un ecrivain separe sont hors de ce module.

Quatre valeurs de l'entree recue peuvent s'y recopier telles quelles, et seulement
si elles tiennent dans leur grammaire, courte et sans blanc : `tool_name` (`OUTIL`),
`tool_use_id` (`IDENTIFIANT`), `session_id` (`SESSION`) et `agent_type`
(`agents.NOM_AGENT`). Hors grammaire, elles s'ecrivent `h:<sha256>` (`borner`). Un
modele peut donc choisir ces quatre mots, dans ces limites. Rien d'autre de l'entree
n'est recopie : `tool_input` ne laisse que son empreinte, `permission_mode` une
valeur connue ou son empreinte, et ni prompt, ni sortie d'outil, ni chemin, ni texte
d'erreur n'y entre.

Une ligne decide (`Verdict` de la politique) ou constate (`Constat`) : apres un
outil, rien ne se decide plus, et la ligne ne se fait pas passer pour un refus.

Chaque ligne de version `VERSION` nomme le principal attendu de la session qui l'a
ecrite (`principal`, dans `agents.PRINCIPAUX`) : il vient des arguments du crochet,
rendus par nous, pas de l'entree recue. `appelant` vaut `APPELANT_PRINCIPAL` pour
son fil principal. Les lignes de version `VERSION_SANS_PRINCIPAL`, d'avant cette
attribution (registre V0-2b2b, decision D8), se relisent et se chainent encore, dans
leur grammaire d'alors ; elles ne s'ecrivent plus, et aucune ne suit une ligne de
version `VERSION` (`verifier_chaine`).
"""

import fcntl
import hashlib
import json
import os
import re
import stat
import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from sophia.agents import NOM_AGENT, PRINCIPAUX
from sophia.politique import ClasseAction, Motif, Verdict
from sophia.sortie_lecteur import SortieRejetee, decoder_strict

FICHIER = "journal.jsonl"
VERSION = 2
VERSION_SANS_PRINCIPAL = 1
LIGNE_MAX = 4096
PREC_INITIAL = "0" * 64

# ioctl FS_IOC_GETFLAGS = _IOR('f', 1, long) et FS_APPEND_FL = 0x20 : lus dans
# /usr/include/linux/fs.h:321 et :369, et le codage de _IOR (sens 2 au bit 30, taille
# au bit 16, type au bit 8) dans /usr/include/asm-generic/ioctl.h, le 2026-11-08.
FS_IOC_GETFLAGS = (2 << 30) | (struct.calcsize("l") << 16) | (ord("f") << 8) | 1
FS_APPEND_FL = 0x20
# Valeur d'un champ absent de l'entree recue. Hors de chaque grammaire ci-dessous.
ABSENT = "-"
APPELANT_PRINCIPAL = "principal"

_EMPREINTE = re.compile(r"h:[0-9a-f]{64}", re.ASCII)
SESSION = re.compile(r"[0-9a-f][0-9a-f-]{0,63}", re.ASCII)
OUTIL = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}", re.ASCII)
IDENTIFIANT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}", re.ASCII)
MODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_HORODATAGE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

CLES = (
    "v",
    "t",
    "evenement",
    "session",
    "principal",
    "appelant",
    "outil",
    "classe",
    "verdict",
    "motif",
    "mode",
    "empreinte_entree",
    "tool_use_id",
    "prec",
)
CLES_SANS_PRINCIPAL = tuple(cle for cle in CLES if cle != "principal")
# Ce que la grammaire de `VERSION_SANS_PRINCIPAL` ne connaissait pas.
_CLASSES_APRES_V1 = frozenset({ClasseAction.SORTIE})


class Evenement(StrEnum):
    AVANT_OUTIL = "avant_outil"
    DEMANDE_PERMISSION = "demande_permission"
    APRES_OUTIL = "apres_outil"
    ECHEC_OUTIL = "echec_outil"
    CHANGEMENT_CONFIG = "changement_config"


# Ce que le journal consigne hors de la politique. Aucune valeur ne recoupe celles de
# `Verdict`, `ClasseAction` ou `Motif` : la ligne relue se rattache a une seule.
class Constat(StrEnum):
    """Verdict d'un evenement qui ne decide rien : l'outil a deja tourne."""

    CONSTATE = "constate"


class SansObjet(StrEnum):
    """Classe d'un evenement qui n'est pas une action classable."""

    SANS_OBJET = "sans_objet"


class MotifInterne(StrEnum):
    """Motif que la politique ne donne pas.

    `REGLE_FIXE` : refus constant du crochet, sans decision (demande de permission,
    changement de configuration). `ERREUR_INTERNE` : la ligne attendue n'a pas pu se
    construire ; la ligne minimale ne porte alors aucune donnee de l'entree.
    """

    REGLE_FIXE = "regle_fixe"
    ERREUR_INTERNE = "erreur_interne"


APRES_COUP = frozenset({Evenement.APRES_OUTIL, Evenement.ECHEC_OUTIL})
REFUS_FIXES = frozenset({Evenement.DEMANDE_PERMISSION, Evenement.CHANGEMENT_CONFIG})


class JournalIndisponible(Exception):
    """L'ecriture n'a pas eu lieu, ou pas entiere. Le message ne porte aucune entree."""


class JournalAltere(ValueError):
    """Chaine rompue a `ligne` (1 pour la premiere ; 0 : fichier inutilisable)."""

    def __init__(self, ligne: int) -> None:
        super().__init__(f"journal altere a la ligne {ligne}")
        self.ligne = ligne


def empreinte(valeur: object) -> str:
    """Empreinte d'une valeur JSON, sous forme canonique : cles triees, ASCII.

    `ValueError` ou `TypeError` sur ce que JSON ne represente pas ; `RecursionError`
    sur une imbrication trop profonde (mesure le 2026-11-09, Python 3.14 : 20 000
    objets imbriques passent, 52 000 levent). Une valeur issue de `decoder_strict`
    n'en a pas (`PROFONDEUR_MAX`).
    """
    canonique = json.dumps(
        valeur,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonique.encode("ascii")).hexdigest()


def borner(valeur: object, grammaire: re.Pattern[str]) -> str:
    """`valeur` si c'est une chaine conforme a `grammaire`, son empreinte sinon."""
    if type(valeur) is str and grammaire.fullmatch(valeur):
        return valeur
    return f"h:{empreinte(valeur)}"


def _maintenant() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _borne(valeur: object, grammaire: re.Pattern[str]) -> bool:
    return type(valeur) is str and (
        valeur == ABSENT
        or grammaire.fullmatch(valeur) is not None
        or _EMPREINTE.fullmatch(valeur) is not None
    )


_CHAMPS_BORNES = (
    "session",
    "appelant",
    "outil",
    "mode",
    "empreinte_entree",
    "tool_use_id",
)


def _coherente(entree: Entree) -> bool:
    """Le verdict, la classe et le motif vont ensemble, selon l'evenement.

    Apres coup : `CONSTATE`, `SANS_OBJET`, motif absent sauf entree invalide ou erreur
    interne. Ailleurs : un `Verdict` ; motif present pour un refus et lui seul ;
    `REGLE_FIXE` seulement sur les refus fixes, et `SANS_OBJET` avec lui seul ; un
    refus fixe n'est jamais qu'un refus. `ERREUR_INTERNE` : tous les champs bornes
    `ABSENT`.
    """
    if entree.motif is MotifInterne.ERREUR_INTERNE and any(
        getattr(entree, champ) != ABSENT for champ in _CHAMPS_BORNES
    ):
        return False
    if entree.evenement in APRES_COUP:
        return (
            entree.verdict is Constat.CONSTATE
            and entree.classe is SansObjet.SANS_OBJET
            and entree.motif
            in (None, Motif.ENTREE_INVALIDE, MotifInterne.ERREUR_INTERNE)
        )
    if not isinstance(entree.verdict, Verdict):
        return False
    if (entree.verdict is Verdict.REFUSE) == (entree.motif is None):
        return False
    regle_fixe = entree.motif is MotifInterne.REGLE_FIXE
    if regle_fixe != (entree.classe is SansObjet.SANS_OBJET):
        return False
    if entree.evenement in REFUS_FIXES:
        return entree.verdict is Verdict.REFUSE
    return not regle_fixe


def _horodatage(valeur: object) -> bool:
    if type(valeur) is not str or _HORODATAGE.fullmatch(valeur) is None:
        return False
    try:
        datetime.strptime(valeur, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class Entree:
    """Une decision a journaliser. Toute valeur hors grammaire leve `ValueError`.

    Les champs bornes valent `ABSENT`, une valeur de leur grammaire ou `h:<sha256>`
    (`borner`). `appelant` : `APPELANT_PRINCIPAL` ou un nom d'agent. `principal` :
    le principal attendu, dans `PRINCIPAUX` ; `ABSENT` seulement avec
    `ERREUR_INTERNE` (le crochet n'en avait pas de valide) ; `None` pour une ligne
    relue de version `VERSION_SANS_PRINCIPAL`, qui ne s'ecrit plus (`ecrire`).
    `motif` est `None` hors refus et hors constat d'une entree en defaut ; il s'ecrit
    `ABSENT`. Verdict, classe et motif vont ensemble selon l'evenement (`_coherente`).
    """

    evenement: Evenement
    session: str
    principal: str | None
    appelant: str
    outil: str
    classe: ClasseAction | SansObjet
    verdict: Verdict | Constat
    motif: Motif | MotifInterne | None
    mode: str
    empreinte_entree: str
    tool_use_id: str
    t: str = field(default_factory=_maintenant)

    def __post_init__(self) -> None:
        valide = (
            isinstance(self.evenement, Evenement)
            and isinstance(self.classe, (ClasseAction, SansObjet))
            and isinstance(self.verdict, (Verdict, Constat))
            and (self.motif is None or isinstance(self.motif, (Motif, MotifInterne)))
            and _horodatage(self.t)
            and _borne(self.session, SESSION)
            and (
                self.principal is None
                or (type(self.principal) is str and self.principal in PRINCIPAUX)
                or (
                    self.principal == ABSENT
                    and self.motif is MotifInterne.ERREUR_INTERNE
                )
            )
            and _borne(self.appelant, NOM_AGENT)
            and _borne(self.outil, OUTIL)
            and _borne(self.mode, MODE)
            and _borne(self.tool_use_id, IDENTIFIANT)
            and type(self.empreinte_entree) is str
            and (
                self.empreinte_entree == ABSENT
                or _SHA256.fullmatch(self.empreinte_entree) is not None
            )
            and _coherente(self)
        )
        if not valide:
            raise ValueError("entree de journal hors grammaire")


def _ligne(entree: Entree, prec: str) -> bytes:
    """La ligne de `entree`, fin de ligne comprise. ASCII par construction.

    Sans `principal`, la ligne de version `VERSION_SANS_PRINCIPAL`, cles d'alors :
    sert a relire, `ecrire` ne la rend pas.
    """
    valeurs: dict[str, object] = {
        "v": VERSION if entree.principal is not None else VERSION_SANS_PRINCIPAL,
        "t": entree.t,
        "evenement": entree.evenement.value,
        "session": entree.session,
        "principal": entree.principal,
        "appelant": entree.appelant,
        "outil": entree.outil,
        "classe": entree.classe.value,
        "verdict": entree.verdict.value,
        "motif": ABSENT if entree.motif is None else entree.motif.value,
        "mode": entree.mode,
        "empreinte_entree": entree.empreinte_entree,
        "tool_use_id": entree.tool_use_id,
        "prec": prec,
    }
    if entree.principal is None:
        del valeurs["principal"]
    texte = json.dumps(valeurs, ensure_ascii=True, separators=(",", ":"))
    return texte.encode("ascii") + b"\n"


def _enumere(valeur: object, *enumerations: type[StrEnum]) -> StrEnum:
    """Le membre de la seule enumeration qui porte `valeur`, `ValueError` sinon."""
    for enumeration in enumerations:
        if type(valeur) is str and valeur in {membre.value for membre in enumeration}:
            return enumeration(valeur)
    raise ValueError("valeur hors enumeration")


def _relire(ligne: bytes) -> tuple[int, str] | None:
    """Version et `prec` de `ligne` (sans sa fin), si elle est exactement ce que
    `_ligne` ecrit, dans l'une des deux versions.

    Rebatie puis comparee octet a octet : ordre des cles, blancs et valeurs compris.
    Une ligne de `VERSION_SANS_PRINCIPAL` n'a que sa grammaire d'alors : ni la cle
    `principal`, ni une valeur venue apres elle (`_CLASSES_APRES_V1`).
    """
    try:
        donnees = decoder_strict(ligne, LIGNE_MAX)
    except SortieRejetee:
        return None
    if type(donnees) is not dict:
        return None
    version = donnees.get("v")
    # `type is int` : `True == 1` ; la comparaison des octets le refuserait aussi.
    if type(version) is not int or version not in (VERSION, VERSION_SANS_PRINCIPAL):
        return None
    attribuee = version == VERSION
    if list(donnees) != list(CLES if attribuee else CLES_SANS_PRINCIPAL):
        return None
    prec = donnees["prec"]
    motif = donnees["motif"]
    try:
        entree = Entree(
            evenement=Evenement(donnees["evenement"]),
            session=donnees["session"],
            principal=donnees["principal"] if attribuee else None,
            appelant=donnees["appelant"],
            outil=donnees["outil"],
            classe=_enumere(donnees["classe"], ClasseAction, SansObjet),
            verdict=_enumere(donnees["verdict"], Verdict, Constat),
            motif=None if motif == ABSENT else _enumere(motif, Motif, MotifInterne),
            mode=donnees["mode"],
            empreinte_entree=donnees["empreinte_entree"],
            tool_use_id=donnees["tool_use_id"],
            t=donnees["t"],
        )
    except ValueError, TypeError:
        return None
    if not attribuee and entree.classe in _CLASSES_APRES_V1:
        return None
    # Une ligne attribuee porte une chaine : `None` ne vaut que pour l'ancienne.
    if attribuee and entree.principal is None:
        return None
    if type(prec) is not str or _SHA256.fullmatch(prec) is None:
        return None
    if _ligne(entree, prec) != ligne + b"\n":
        return None
    return version, prec


def _queue(descripteur: int, taille: int) -> str:
    """Empreinte de la derniere ligne, `PREC_INITIAL` pour un fichier vide.

    `ValueError` si la fin n'est pas une ligne entiere et conforme : derniere ecriture
    tronquee, ligne trop longue ou retouchee.
    """
    if taille == 0:
        return PREC_INITIAL
    lu = min(taille, LIGNE_MAX + 1)
    queue = os.pread(descripteur, lu, taille - lu)
    if len(queue) != lu or not queue.endswith(b"\n"):
        raise ValueError("queue du journal tronquee")
    debut = queue.rfind(b"\n", 0, len(queue) - 1)
    if debut == -1 and lu < taille:
        raise ValueError("derniere ligne trop longue")
    derniere = queue[debut + 1 : -1]
    if _relire(derniere) is None:
        raise ValueError("derniere ligne non conforme")
    return hashlib.sha256(derniere).hexdigest()


LireAttributs = Callable[[int], int]


def lire_attributs_fd(descripteur: int) -> int:
    """Drapeaux `FS_*_FL` du fichier ouvert sur `descripteur` (ioctl FS_IOC_GETFLAGS).

    Sur le descripteur, jamais sur un chemin : c'est l'objet deja ouvert qui est lu.
    `OSError` si l'ioctl echoue (systeme de fichiers sans attributs, par exemple).
    """
    tampon = bytearray(struct.calcsize("l"))
    fcntl.ioctl(descripteur, FS_IOC_GETFLAGS, tampon)
    return struct.unpack_from("=i", tampon)[0]


def _ouvrir(repertoire: Path, lire_attributs: LireAttributs) -> int:
    """Ouvre le journal sous `repertoire`, et refuse ce qu'un tiers aurait pu poser.

    Le repertoire est ouvert sans suivre de lien et le fichier ouvert relativement a
    lui (`dir_fd`) : rien ne se substitue entre les deux. Lecture et ecriture, sans
    `O_CREAT` : la queue se relit sur le meme descripteur que celui qui ecrit.
    `O_NONBLOCK` : un FIFO ne bloque pas l'ouverture (`lecture.py`). Le fichier doit
    etre regulier, a ce compte, en 0600, sans second lien dur, et porter
    `FS_APPEND_FL`, lu par `lire_attributs` sur ce descripteur.
    """
    dossier = os.open(repertoire, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        etat = os.fstat(dossier)
        if etat.st_uid != os.geteuid() or stat.S_IMODE(etat.st_mode) & 0o077:
            raise ValueError("repertoire du journal ouvert aux tiers")
        drapeaux = (
            os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        )
        descripteur = os.open(FICHIER, drapeaux, 0o600, dir_fd=dossier)
    finally:
        os.close(dossier)
    try:
        etat = os.fstat(descripteur)
        if (
            not stat.S_ISREG(etat.st_mode)
            or etat.st_uid != os.geteuid()
            or stat.S_IMODE(etat.st_mode) != 0o600
            or etat.st_nlink != 1
        ):
            raise ValueError("journal qui n'est pas un fichier prive")
        if not lire_attributs(descripteur) & FS_APPEND_FL:
            raise ValueError("journal sans l'attribut append-only")
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


def ecrire(
    repertoire: Path,
    entree: Entree,
    *,
    lire_attributs: LireAttributs = lire_attributs_fd,
) -> None:
    """Ajoute `entree` au journal de `repertoire`, chainee a la derniere ligne.

    A l'ouverture, le fichier doit porter l'attribut append-only, lu sur le
    descripteur ouvert par `lire_attributs` (`lire_attributs_fd` ; un autre ne sert
    qu'aux bancs) : absent ou illisible, `JournalIndisponible`. Puis, sous verrou
    exclusif : relire la queue, calculer `prec`, un seul `write`, `fsync`. Le verrou
    attend sans borne : l'echeance est celle de l'appelant. Ni le repertoire ni le
    fichier ne sont crees : un fichier absent est `JournalIndisponible`.

    `JournalIndisponible` si quoi que ce soit manque. Ce qui est alors ecrit : rien
    avant le `write` ; apres un `write` partiel, une queue que l'ecriture suivante
    refusera ; apres un `write` entier et un `fsync` qui echoue, la ligne entiere,
    sans garantie qu'elle dure. Toute autre exception (l'alarme d'un appelant) traverse
    telle quelle, avant ou apres le `write` : la ligne peut alors etre ecrite.
    `TypeError`, sans rien ouvrir, sur une `entree` sans `principal` : la version
    `VERSION_SANS_PRINCIPAL` se relit, elle ne s'ecrit plus.
    """
    if not isinstance(entree, Entree):
        raise TypeError("entree : Entree")
    if entree.principal is None:
        raise TypeError("entree sans principal : ancienne version, relue seulement")
    probleme = None
    try:
        descripteur = _ouvrir(repertoire, lire_attributs)
    except (OSError, ValueError) as erreur:
        probleme = f"journal inaccessible ({type(erreur).__name__})"
    if probleme is not None:
        raise JournalIndisponible(probleme)
    try:
        fcntl.flock(descripteur, fcntl.LOCK_EX)
        prec = _queue(descripteur, os.fstat(descripteur).st_size)
        ligne = _ligne(entree, prec)
        if len(ligne) > LIGNE_MAX:
            raise ValueError("ligne trop longue")
        ecrit = os.write(descripteur, ligne)
        if ecrit != len(ligne):
            raise ValueError("ecriture partielle")
        os.fsync(descripteur)
    except (OSError, ValueError) as erreur:
        probleme = f"journal non ecrit ({type(erreur).__name__})"
    finally:
        os.close(descripteur)
    if probleme is not None:
        raise JournalIndisponible(probleme)


def verifier_chaine(fichier: Path) -> int:
    """Nombre de lignes de `fichier` si la chaine tient, `JournalAltere` sinon.

    Chaque ligne doit etre entiere, conforme et porter l'empreinte de la precedente.
    `OSError` si le fichier ne s'ouvre pas ; un fichier non regulier est altere a la
    ligne 0. Le message ne porte que le numero de ligne. Une queue coupee juste apres
    une ligne entiere ne se voit pas (docstring du module). La chaine traverse le
    passage de `VERSION_SANS_PRINCIPAL` a `VERSION` ; une ligne de la premiere apres
    une ligne de la seconde est une alteration.
    """
    descripteur = os.open(fichier, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descripteur, "rb") as entree:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise JournalAltere(0)
        attendu = PREC_INITIAL
        version_min = VERSION_SANS_PRINCIPAL
        numero = 0
        while ligne := entree.readline(LIGNE_MAX + 1):
            numero += 1
            if len(ligne) > LIGNE_MAX or not ligne.endswith(b"\n"):
                raise JournalAltere(numero)
            relue = _relire(ligne[:-1])
            if relue is None or relue[1] != attendu or relue[0] < version_min:
                raise JournalAltere(numero)
            version_min = relue[0]
            attendu = hashlib.sha256(ligne[:-1]).hexdigest()
    return numero
