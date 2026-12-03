"""Magasin des noms de `sophia-exec` : ce que designe chaque reference d'un rapport.

Le rapport de l'executant ne porte que des references (`executant_reference`) ; la
personne les resout en noms par `sophia-noms`, qui lit ce magasin. Un fichier par
releve, `nom_fichier(rapport.releve)`, porte exactement `Projection.noms` : pour
chaque reference, la racine et les composants du chemin, en octets exacts ecrits en
hexadecimal minuscule (INV-14). Les `RELEVES_RETENUS` plus recents sont gardes
(decision Q1 de la personne, 2026-12-01) ; les plus anciens sont retires a chaque
rangement.

Le repertoire est fourni par l'appelant, chemin absolu, prive au compte courant
(`sophia-exec`, 0700), jamais cree ici : sa creation, son emplacement (hors de tout
arbre lisible par Sophia, INV-3) et sa disjonction d'avec les racines (INV-6) sont
le geste root et les gardes d'I-1d. Ce module n'importe pas `magasin`, qui sert le
compte de Sophia (piege P-1) : il en reprend la forme de lien (`_lier`).

Un fichier ne s'ecrase jamais. Un fichier qui ne se relit pas a l'identique (mode,
proprietaire, lien, taille, JSON canonique, schema ferme, `releve` egal au nom du
fichier) bloque tout le magasin, en lecture comme en rangement, jusqu'a son retrait
par root (decision Q-P2 de la personne, 2026-12-03 : echec ferme). Une meme reference
qui designe deux chemins dans deux fichiers retenus, ou entre le releve a ranger et
un retenu, est une collision (64 bits, `executant_reference`) : refus.

Aucune ecriture au journal (I-1c). Aucune levee de ce module ne restitue un nom,
ni par son message, ni par les variables locales des cadres de sa trace : chaque
fonction publique refait, hors de son `except`, une `MagasinNomsRefuse` neuve aux
memes code et errno, apres avoir retire ses parametres de son cadre (forme
d'`executant_noms.decoder_noms_approuves`). La trace s'arrete donc au cadre public,
sans `__context__` ; le cadre de l'appelant reste hors de portee. Seules
`MagasinNomsRefuse`, et les `TypeError`/`ValueError` des arguments, sont ainsi
refaites : une interruption ou une autre exception passe telle quelle, avec ses
cadres.
"""

import errno
import fcntl
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from sophia.executant_rapport import Projection
from sophia.executant_reference import CHEMIN_MAX, REFERENCE_INFRA
from sophia.executant_requete import (
    COMPOSANT_HEX,
    IDENTIFIANT_RACINE,
    NOM_MAX,
    composant_admis,
)
from sophia.repertoires import ecrire_tout, exiger_repertoire_prive, ouvrir_repertoire
from sophia.sortie_lecteur import (
    HORODATAGE_UTC,
    Grammaire,
    SortieRejetee,
    decoder_strict,
)

# Decision de la personne (Q1, 2026-12-01).
RELEVES_RETENUS = 30
# Choisi, aucune mesure : le double de la retention, pour une purge en echec.
ENTREES_REPERTOIRE_MAX = 60
# Choisi, aucune mesure : majore les references d'un rapport tenu en `RAPPORT_MAX`.
NOMS_PAR_RELEVE_MAX = 256
NOM_RELEVE = Grammaire("nom_releve", re.compile(r"[0-9]{8}T[0-9]{6}Z\.json", re.ASCII))
VERSION = 1
MODE_FICHIER = 0o400

_CHAMPS = frozenset({"noms", "releve", "version"})
_CHAMPS_NOM = frozenset({"composants", "racine"})
# Le releve le plus long de la grammaire : `HORODATAGE_UTC` est de longueur fixe.
_RELEVE_PIRE = "0001-01-01T00:00:00Z"


class CodeMagasinNoms(StrEnum):
    """Motif ferme d'un refus du magasin."""

    # Le repertoire n'existe pas (ENOENT) : le geste root d'I-1d n'a pas eu lieu.
    ABSENT = "absent"
    # Le repertoire ne s'ouvre pas sans lien, ou n'est pas prive au compte courant.
    REPERTOIRE = "repertoire"
    # Une entree du repertoire n'est pas un `NOM_RELEVE`.
    ETRANGER = "etranger"
    # Plus de `ENTREES_REPERTOIRE_MAX` entrees, ou plus de `NOMS_PAR_RELEVE_MAX`
    # references a ranger.
    TROP = "trop"
    # Un fichier retenu ne se relit pas a l'identique (echec ferme, Q-P2).
    CORROMPU = "corrompu"
    COLLISION = "collision"
    # Le fichier du releve existe deja : rien n'est ecrase.
    PRESENT = "present"
    # Le releve n'est pas plus recent que le plus recent du magasin (horloge qui
    # recule, rapport rejoue).
    ANTERIEUR = "anterieur"
    # Un autre rangement tient le verrou.
    OCCUPE = "occupe"
    # `nouvelles` : aucun fichier pour ce releve.
    INCONNU = "inconnu"
    LECTURE = "lecture"
    ECRITURE = "ecriture"
    # Range et durable, mais la retention n'est pas tenue : un ancien reste.
    PURGE = "purge"


class MagasinNomsRefuse(Exception):
    """Le magasin refuse. Message fixe `magasin des noms : <code>` ; `code`, et
    `errno` : le numero de l'`OSError` en cause, ou `None`. Ni chemin, ni reference,
    ni nom ; aucune exception enchainee hors des cadres internes."""

    def __init__(self, code: CodeMagasinNoms, cause: int | None = None) -> None:
        super().__init__(f"magasin des noms : {code.value}")
        self.code = code
        self.errno = cause


@dataclass(frozen=True)
class NomRange:
    """Ce que designe une reference : sa racine, ses composants (octets exacts ;
    vide : la racine elle-meme), et le releve du plus recent fichier qui la porte.
    Les composants ne s'affichent pas."""

    racine: str
    composants: tuple[bytes, ...] = field(repr=False)
    releve: str


class _NonPrive(Exception):
    """Interne : `exiger_repertoire_prive` refuse le repertoire."""


class _ProjectionInvalide(Exception):
    """Interne : `Projection.noms` hors schema ; refaite en `ValueError`."""


def _conforme(grammaire: Grammaire, valeur: object) -> bool:
    return (
        type(valeur) is str
        and grammaire.motif.fullmatch(valeur) is not None
        and (grammaire.cle is None or grammaire.cle(valeur))
    )


def nom_fichier(releve: str) -> str:
    """Le nom du fichier du releve `releve` (`HORODATAGE_UTC`) :
    `AAAA-MM-JJTHH:MM:SSZ` donne `AAAAMMJJTHHMMSSZ.json`. Bijection, et l'ordre des
    noms est celui des instants (chiffres de longueur fixe). Leve `ValueError` hors
    grammaire."""
    if not _conforme(HORODATAGE_UTC, releve):
        del releve
        raise ValueError("releve : horodatage hors grammaire")
    return releve.replace("-", "").replace(":", "") + ".json"


def _canonique(donnees: object) -> bytes:
    """JSON canonique : ASCII, cles triees, sans espace."""
    return json.dumps(
        donnees,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("ascii")


def _longueur_pire_cas() -> int:
    """Longueur calculee du fichier le plus long : `NOMS_PAR_RELEVE_MAX` references,
    racine de 64 caracteres, `CHEMIN_MAX` composants de `NOM_MAX` octets."""
    composant = 2 * NOM_MAX + 2  # "<hex>"
    composants = CHEMIN_MAX * composant + (CHEMIN_MAX - 1)
    racine = 64
    entree = (
        len('"":{"composants":[],"racine":""}')
        + 2 * 8  # reference : `REFERENCE_INFRA`, 16 hexadecimaux
        + composants
        + racine
    )
    enveloppe = len('{"noms":{},"releve":"","version":1}') + len(_RELEVE_PIRE)
    return enveloppe + NOMS_PAR_RELEVE_MAX * entree + (NOMS_PAR_RELEVE_MAX - 1)


FICHIER_MAX = _longueur_pire_cas()


def garde_fichier() -> int:
    """Serialise le fichier pire cas et leve `AssertionError` si sa longueur n'est pas
    `FICHIER_MAX`. Appelee a l'import : une borne ou une grammaire qui change sans
    que le calcul suive casse l'import."""
    composants = [(b"\xff" * NOM_MAX).hex()] * CHEMIN_MAX
    valeur = {"composants": composants, "racine": "a" * 64}
    donnees = {
        "noms": {f"{i:016x}": valeur for i in range(NOMS_PAR_RELEVE_MAX)},
        "releve": _RELEVE_PIRE,
        "version": VERSION,
    }
    if not (
        _conforme(IDENTIFIANT_RACINE, valeur["racine"])
        and _conforme(COMPOSANT_HEX, composants[0])
        and _conforme(REFERENCE_INFRA, "0" * 16)
    ):
        raise AssertionError("magasin des noms : pire cas hors grammaire")
    longueur = len(_canonique(donnees))
    if longueur != FICHIER_MAX:
        raise AssertionError("magasin des noms : FICHIER_MAX ne suit plus le calcul")
    return longueur


# --- Repertoire -----------------------------------------------------------------


def _refaite(erreur: TypeError | ValueError) -> Exception:
    """Une `TypeError` ou `ValueError` exacte et neuve, aux memes `args` : levee hors
    de l'`except`, elle n'emporte ni contexte ni cadre interne."""
    if isinstance(erreur, TypeError):
        return TypeError(*erreur.args)
    return ValueError(*erreur.args)


def _exiger_chemin(repertoire: object) -> None:
    if not isinstance(repertoire, Path):
        raise TypeError("repertoire : un Path attendu")
    if not repertoire.is_absolute():
        raise ValueError("repertoire : chemin absolu attendu")


def _fermer(descripteur: int) -> None:
    """Ferme au mieux : une fermeture en echec ne remplace pas l'issue en cours."""
    try:
        os.close(descripteur)
    except OSError:
        pass


def _ouvrir(repertoire: Path) -> int:
    """Descripteur du repertoire, ouvert sans lien et exige prive ; jamais cree."""
    try:
        descripteur = ouvrir_repertoire(repertoire)
    except FileNotFoundError:
        raise MagasinNomsRefuse(CodeMagasinNoms.ABSENT, errno.ENOENT) from None
    except OSError as erreur:
        raise MagasinNomsRefuse(CodeMagasinNoms.REPERTOIRE, erreur.errno) from None
    cause: int | None = None
    prive = False
    try:
        exiger_repertoire_prive(descripteur, "magasin des noms", _NonPrive)
        prive = True
    except _NonPrive:
        pass
    except OSError as erreur:
        cause = erreur.errno
    finally:
        if not prive:  # refus, ou toute autre exception (interruption comprise).
            _fermer(descripteur)
    if not prive:
        raise MagasinNomsRefuse(CodeMagasinNoms.REPERTOIRE, cause)
    return descripteur


def _lister(repertoire: int) -> list[str]:
    """Les noms du repertoire, tries (donc du plus ancien au plus recent). Au plus
    `ENTREES_REPERTOIRE_MAX` examines au-dela : `trop` ; un nom hors `NOM_RELEVE` :
    `etranger`. `scandir` sur un descripteur le laisse utilisable (mesure le
    2026-11-13, `sorties.py`, et le 2026-12-03 ici : deux listages de suite rendent
    la meme liste, Python 3.14.10, tmpfs)."""
    noms: list[str] = []
    try:
        with os.scandir(repertoire) as entrees:
            for entree in entrees:
                if len(noms) >= ENTREES_REPERTOIRE_MAX:
                    raise MagasinNomsRefuse(CodeMagasinNoms.TROP)
                if not _conforme(NOM_RELEVE, entree.name):
                    raise MagasinNomsRefuse(CodeMagasinNoms.ETRANGER)
                noms.append(entree.name)
    except OSError as erreur:
        raise MagasinNomsRefuse(CodeMagasinNoms.LECTURE, erreur.errno) from None
    noms.sort()
    return noms


# --- Lecture d'un fichier -------------------------------------------------------


def _corrompu() -> MagasinNomsRefuse:
    return MagasinNomsRefuse(CodeMagasinNoms.CORROMPU)


def _octets(repertoire: int, nom: str) -> bytes | None:
    """Le contenu du fichier `nom`, s'il est un fichier regulier du compte, 0400,
    d'un seul lien, d'au plus `FICHIER_MAX` octets ; `None` s'il a disparu depuis le
    listage (purge concurrente). Un lien symbolique est `corrompu` (`ELOOP` sous
    `O_NOFOLLOW`) ; un tube ne bloque pas l'ouverture (`O_NONBLOCK`) et n'est pas
    regulier."""
    try:
        descripteur = os.open(
            nom,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=repertoire,
        )
    except FileNotFoundError:
        return None
    except OSError as erreur:
        if erreur.errno == errno.ELOOP:
            raise _corrompu() from None
        raise MagasinNomsRefuse(CodeMagasinNoms.LECTURE, erreur.errno) from None
    try:
        etat = os.fstat(descripteur)
        if (
            not stat.S_ISREG(etat.st_mode)
            or etat.st_uid != os.geteuid()
            or stat.S_IMODE(etat.st_mode) != MODE_FICHIER
            or etat.st_nlink != 1
            or etat.st_size > FICHIER_MAX
        ):
            raise _corrompu()
        morceaux: list[bytes] = []
        lus = 0
        while lus <= FICHIER_MAX:
            morceau = os.read(descripteur, FICHIER_MAX + 1 - lus)
            if not morceau:
                break
            morceaux.append(morceau)
            lus += len(morceau)
    except OSError as erreur:
        raise MagasinNomsRefuse(CodeMagasinNoms.LECTURE, erreur.errno) from None
    finally:
        _fermer(descripteur)
    if lus > FICHIER_MAX:
        raise _corrompu()
    return b"".join(morceaux)


def _valeur_admise(valeur: object) -> bool:
    """Une valeur `{"composants": [...], "racine": ...}` du schema."""
    if type(valeur) is not dict or valeur.keys() != _CHAMPS_NOM:
        return False
    composants = valeur["composants"]
    return (
        _conforme(IDENTIFIANT_RACINE, valeur["racine"])
        and type(composants) is list
        and len(composants) <= CHEMIN_MAX
        and all(
            _conforme(COMPOSANT_HEX, c) and composant_admis(bytes.fromhex(c))
            for c in composants
        )
    )


def _noms_du_fichier(octets: bytes, nom: str) -> dict[str, dict[str, object]]:
    """Les noms d'un fichier lu : ASCII strict, JSON strict, schema ferme, `releve`
    egal au nom du fichier, et `octets` exactement leur serialisation canonique.
    Tout ecart : `corrompu`."""
    if not octets.isascii():
        raise _corrompu()
    try:
        donnees = decoder_strict(octets, FICHIER_MAX)
    except SortieRejetee:
        donnees = None
    if type(donnees) is not dict or donnees.keys() != _CHAMPS:
        raise _corrompu()
    version, releve, noms = donnees["version"], donnees["releve"], donnees["noms"]
    if (
        type(version) is not int
        or version != VERSION
        or not _conforme(HORODATAGE_UTC, releve)
        or nom_fichier(releve) != nom
        or type(noms) is not dict
        or len(noms) > NOMS_PAR_RELEVE_MAX
        or not all(
            _conforme(REFERENCE_INFRA, ref) and _valeur_admise(valeur)
            for ref, valeur in noms.items()
        )
        or _canonique(donnees) != octets
    ):
        raise _corrompu()
    return noms


def _releves(
    repertoire: int, noms_fichiers: list[str], *, sous_verrou: bool = False
) -> Iterator[tuple[str, dict[str, dict[str, object]]]]:
    """Chaque fichier liste encore present, du plus ancien au plus recent, lu et
    valide : `(nom du fichier, noms)`. Un seul fichier en memoire a la fois. Un fichier
    disparu depuis le listage est ignore, sauf `sous_verrou` : personne d'autre ne
    purge alors, la disparition est un refus `lecture` (`ENOENT`)."""
    for nom in noms_fichiers:
        octets = _octets(repertoire, nom)
        if octets is None:
            if sous_verrou:
                raise MagasinNomsRefuse(CodeMagasinNoms.LECTURE, errno.ENOENT)
            continue
        yield nom, _noms_du_fichier(octets, nom)


class _Empreintes:
    """Reference -> empreinte SHA-256 du chemin canonique qu'elle designe : detecte
    une collision entre fichiers en memoire bornee (references, pas chemins). La
    collision est constatee a `ajouter` mais levee seulement par `controler` :
    tous les fichiers sont lus et valides d'abord (contrat §1 etape 6)."""

    def __init__(self) -> None:
        self._table: dict[str, bytes] = {}
        self._collision = False

    def ajouter(self, noms: dict[str, dict[str, object]]) -> None:
        for ref, valeur in noms.items():
            empreinte = hashlib.sha256(_canonique(valeur)).digest()
            if self._table.setdefault(ref, empreinte) != empreinte:
                self._collision = True

    def controler(self) -> None:
        if self._collision:
            raise MagasinNomsRefuse(CodeMagasinNoms.COLLISION)


# --- Rangement ------------------------------------------------------------------


def _donnees_projection(
    projection: Projection,
) -> tuple[str, dict[str, object] | None]:
    """Le nom du fichier de `projection`, et ses donnees a ecrire ; `None` si elle
    porte plus de `NOMS_PAR_RELEVE_MAX` references (refus `trop`, a son etape). Leve
    `ValueError` (releve hors grammaire), `TypeError` (`noms` d'un autre type) ou
    `_ProjectionInvalide` (une reference ou un chemin hors schema)."""
    releve = getattr(projection.rapport, "releve", None)
    nom = nom_fichier(releve)  # type: ignore[arg-type]
    noms = projection.noms
    if type(noms) not in (dict, MappingProxyType):
        raise TypeError("projection : noms d'un dict attendus")
    if len(noms) > NOMS_PAR_RELEVE_MAX:
        return nom, None
    ecrits: dict[str, object] = {}
    for ref, valeur in noms.items():
        if (
            not _conforme(REFERENCE_INFRA, ref)
            or type(valeur) is not tuple
            or len(valeur) != 2
        ):
            raise _ProjectionInvalide
        racine, composants = valeur
        if (
            not _conforme(IDENTIFIANT_RACINE, racine)
            or type(composants) is not tuple
            or len(composants) > CHEMIN_MAX
            or not all(composant_admis(c) for c in composants)
        ):
            raise _ProjectionInvalide
        ecrits[ref] = {"composants": [c.hex() for c in composants], "racine": racine}
    return nom, {"noms": ecrits, "releve": releve, "version": VERSION}


def _lier(repertoire: int, nom: str, octets: bytes) -> None:
    """Lie dans `repertoire`, sous `nom`, un fichier 0400 qui porte `octets`, puis
    synchronise le repertoire. Forme de `magasin._lier_sortie` (`O_TMPFILE` lie par
    `/proc/self/fd`, `follow_symlinks=True`) : `os.link` ne remplace jamais un nom
    present (`FileExistsError`, mesure le 2026-12-03, Python 3.14.10, tmpfs), d'ou
    `present`. Toute autre `OSError` : `ecriture` ; apres un lien reussi dont la
    synchronisation echoue, le nom est retire au mieux : si ce retrait echoue aussi, le
    fichier complet subsiste malgre `ecriture` et l'essai suivant dit `present`.
    Fenetre non couverte, comme `magasin._lier_sortie` : une interruption entre le
    retour de `os.link` et l'entree du `try` de synchronisation laisse le nom lie,
    complet, et non retire (la synchronisation du repertoire n'a pas eu lieu)."""
    try:
        temporaire = os.open(
            ".",
            os.O_TMPFILE | os.O_WRONLY | os.O_CLOEXEC,
            MODE_FICHIER,
            dir_fd=repertoire,
        )
    except OSError as erreur:
        raise MagasinNomsRefuse(CodeMagasinNoms.ECRITURE, erreur.errno) from None
    refus: MagasinNomsRefuse | None = None
    ferme = True
    fermeture: int | None = None
    try:
        ecrire_tout(temporaire, octets)
        os.fchmod(temporaire, MODE_FICHIER)
        os.fsync(temporaire)
        os.link(
            f"/proc/self/fd/{temporaire}",
            nom,
            dst_dir_fd=repertoire,
            follow_symlinks=True,
        )
    except FileExistsError:
        refus = MagasinNomsRefuse(CodeMagasinNoms.PRESENT)
    except OSError as erreur:
        refus = MagasinNomsRefuse(CodeMagasinNoms.ECRITURE, erreur.errno)
    finally:
        try:
            os.close(temporaire)
        except OSError as erreur:
            ferme, fermeture = False, erreur.errno
    if refus is not None:
        raise refus
    try:
        if not ferme:
            raise OSError  # la cause rapportee est `fermeture`, pas cette erreur.
        os.fsync(repertoire)
    except BaseException as erreur:
        try:
            os.unlink(nom, dir_fd=repertoire)
        except OSError:
            pass
        if not isinstance(erreur, OSError):
            raise
        refus = MagasinNomsRefuse(
            CodeMagasinNoms.ECRITURE, erreur.errno if ferme else fermeture
        )
    if refus is not None:
        raise refus


def _purger(repertoire: int, noms_fichiers: list[str]) -> None:
    """Retire les plus anciens de `noms_fichiers` (tries) tant qu'il en reste plus de
    `RELEVES_RETENUS`, puis synchronise le repertoire. Un fichier deja retire est
    compte comme retire. Toute autre `OSError` : `purge`."""
    excedent = len(noms_fichiers) - RELEVES_RETENUS
    if excedent <= 0:
        return
    try:
        for nom in noms_fichiers[:excedent]:
            try:
                os.unlink(nom, dir_fd=repertoire)
            except FileNotFoundError:
                pass
        os.fsync(repertoire)
    except OSError as erreur:
        raise MagasinNomsRefuse(CodeMagasinNoms.PURGE, erreur.errno) from None


def _ranger(repertoire: Path, nom: str, donnees: dict[str, object] | None) -> None:
    descripteur = _ouvrir(repertoire)
    try:
        try:
            fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MagasinNomsRefuse(CodeMagasinNoms.OCCUPE) from None
        except OSError as erreur:
            raise MagasinNomsRefuse(CodeMagasinNoms.REPERTOIRE, erreur.errno) from None
        presents = _lister(descripteur)
        if nom in presents:
            raise MagasinNomsRefuse(CodeMagasinNoms.PRESENT)
        if presents and nom < presents[-1]:
            raise MagasinNomsRefuse(CodeMagasinNoms.ANTERIEUR)
        if donnees is None:
            raise MagasinNomsRefuse(CodeMagasinNoms.TROP)
        empreintes = _Empreintes()
        for _, noms in _releves(descripteur, presents, sous_verrou=True):
            empreintes.ajouter(noms)
        empreintes.ajouter(donnees["noms"])  # type: ignore[arg-type]
        empreintes.controler()
        _lier(descripteur, nom, _canonique(donnees))
        _purger(descripteur, sorted([*presents, nom]))
    finally:
        # Verrou rendu a la fermeture du dernier descripteur de sa description
        # (flock(2), non mesure ici) : le duplicata de `scandir` est ferme par son
        # `with`, celui-ci l'est ici.
        _fermer(descripteur)


def ranger_noms(repertoire: Path, projection: Projection) -> None:
    """Range `projection.noms` dans `repertoire`, sous `nom_fichier` du releve du
    rapport, puis retire les plus anciens au-dela de `RELEVES_RETENUS`.

    Sequence, sous verrou exclusif non bloquant du repertoire (`flock`) : listage,
    refus si le fichier du releve existe (`present`) ou si un fichier plus recent
    existe (`anterieur`), plus de `NOMS_PAR_RELEVE_MAX` references (`trop`), lecture
    et validation de TOUS les fichiers retenus, controle de collision, lien sans
    ecrasement, synchronisation du repertoire, purge. Un refus avant la purge n'a
    rien ecrit (sauf le residu de `ecriture`, plus bas) ; `purge` dit que le releve est range et durable, mais qu'un ancien
    reste. `ecriture` : refus ; si le lien avait eu lieu et que son retrait a echoue,
    le fichier complet peut subsister (l'essai suivant dit `present`). Un rapport sans
    section se range quand meme (`"noms":{}`).

    Avant tout acces au disque, leve `TypeError` (`repertoire` pas un `Path`,
    `projection` pas une `Projection` exacte, `noms` ni `dict` ni `MappingProxyType`)
    ou `ValueError` (chemin relatif, releve hors `HORODATAGE_UTC`, reference ou
    chemin hors schema : ce qui s'ecrirait ne se relirait pas). Ensuite, leve
    `MagasinNomsRefuse`. Aucun masque de signaux.
    """
    if type(projection) is not Projection:
        del projection
        raise TypeError("ranger_noms : une Projection attendue")
    refus: Exception | None = None
    try:
        _exiger_chemin(repertoire)
        nom, donnees = _donnees_projection(projection)
    except (TypeError, ValueError) as erreur:
        refus = _refaite(erreur)
    except _ProjectionInvalide:
        refus = ValueError("ranger_noms : reference ou chemin hors schema")
    if refus is None:
        try:
            _ranger(repertoire, nom, donnees)
            return
        except MagasinNomsRefuse as erreur:
            refus = MagasinNomsRefuse(erreur.code, erreur.errno)
    nom = donnees = None
    del repertoire, projection, nom, donnees
    raise refus


# --- Lectures -------------------------------------------------------------------


def _nouvelles(repertoire: Path, cible: str) -> frozenset[str]:
    descripteur = _ouvrir(repertoire)
    try:
        presents = _lister(descripteur)
        if cible not in presents:
            raise MagasinNomsRefuse(CodeMagasinNoms.INCONNU)
        empreintes = _Empreintes()
        anterieures: set[str] = set()
        refs: frozenset[str] | None = None
        for nom, noms in _releves(descripteur, presents):
            empreintes.ajouter(noms)
            if nom < cible:
                anterieures.update(noms)
            elif nom == cible:
                refs = frozenset(noms)
        empreintes.controler()
    finally:
        _fermer(descripteur)
    if refs is None:
        # Liste, puis retire par une purge concurrente avant sa lecture.
        raise MagasinNomsRefuse(CodeMagasinNoms.INCONNU)
    return refs - anterieures


def nouvelles(repertoire: Path, releve: str) -> frozenset[str]:
    """Les references du fichier du releve `releve` absentes de tous les fichiers
    retenus de releve strictement anterieur : un fait de chemin (le filtrage par
    approbation est I-1e).

    Sans verrou ; tous les fichiers retenus sont lus et valides, et la collision
    controlee, comme au rangement. Un fichier retire entre listage et lecture est
    ignore. Leve `TypeError`/`ValueError` (`repertoire`, `releve` hors
    `HORODATAGE_UTC`) avant tout acces au disque, puis `MagasinNomsRefuse`
    (`inconnu` : aucun fichier pour ce releve).
    """
    refus: Exception | None = None
    try:
        _exiger_chemin(repertoire)
        cible = nom_fichier(releve)
    except (TypeError, ValueError) as erreur:
        refus = _refaite(erreur)
    if refus is None:
        try:
            return _nouvelles(repertoire, cible)
        except MagasinNomsRefuse as erreur:
            refus = MagasinNomsRefuse(erreur.code, erreur.errno)
    del repertoire, releve
    raise refus


def _releve_de(nom: str) -> str:
    """L'inverse de `nom_fichier`, sur un nom deja valide (`_noms_du_fichier`)."""
    return f"{nom[0:4]}-{nom[4:6]}-{nom[6:8]}T{nom[9:11]}:{nom[11:13]}:{nom[13:15]}Z"


def _resoudre(repertoire: Path, ref: str) -> NomRange | None:
    descripteur = _ouvrir(repertoire)
    trouve: NomRange | None = None
    try:
        presents = _lister(descripteur)
        empreintes = _Empreintes()
        for nom, noms in _releves(descripteur, presents):
            empreintes.ajouter(noms)
            valeur = noms.get(ref)
            if valeur is not None:
                # Du plus ancien au plus recent : le dernier trouve est le plus recent.
                trouve = NomRange(
                    racine=valeur["racine"],  # type: ignore[arg-type]
                    composants=tuple(
                        bytes.fromhex(c)
                        for c in valeur["composants"]  # type: ignore[attr-defined]
                    ),
                    releve=_releve_de(nom),
                )
        empreintes.controler()
    finally:
        _fermer(descripteur)
    return trouve


def resoudre(repertoire: Path, ref: str) -> NomRange | None:
    """Ce que designe `ref` dans le plus recent fichier retenu qui la porte ; `None`
    si aucun ne la porte.

    `ref` est controlee (`REFERENCE_INFRA`, fullmatch) AVANT tout acces au disque
    (piege P-2) : `ValueError` sinon, comme un `repertoire` relatif ; `TypeError` si
    `repertoire` n'est pas un `Path`. Sans verrou ; tous les fichiers retenus sont lus
    et valides, et la collision controlee : un magasin corrompu ne resout rien
    (`MagasinNomsRefuse`).
    """
    if not _conforme(REFERENCE_INFRA, ref):
        del ref
        raise ValueError("resoudre : reference hors grammaire")
    refus: Exception | None = None
    try:
        _exiger_chemin(repertoire)
    except (TypeError, ValueError) as erreur:
        refus = _refaite(erreur)
    if refus is None:
        try:
            return _resoudre(repertoire, ref)
        except MagasinNomsRefuse as erreur:
            refus = MagasinNomsRefuse(erreur.code, erreur.errno)
    del repertoire, ref
    raise refus


garde_fichier()
