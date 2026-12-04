"""Requete de l'executant au palier A0 : grammaire fermee, decodage en echec ferme.

L'executant (cadrage §4.1) ne fait que ce que sa grammaire exprime. Au palier A0,
lecture seule de l'infrastructure (I-1), trois operations : `lister` les entrees
directes d'un repertoire, `stat` d'une entree, `du` d'un sous-arbre. Toute autre
operation est refusee, jamais soumise a validation. L'enumeration est propre a
l'executant : `politique.ClasseAction` reste la taxonomie des outils du moteur.

La requete est une entree tierce : JSON strict (`sortie_lecteur.decoder_strict`),
objet ferme, refus a motif enumere (`Refus`). Une `RequeteRefusee` ne porte que des
valeurs enumerees, et aucun `raise` n'est ecrit dans un `except` : elle n'enchaine
pas l'exception d'origine, dont le message ou `filename` porterait l'entree. Un
refus `illisible` porte en plus `rejet`, le `CodeRejet` qui le distingue (JSON non
strict, ou ecart au schema ferme) : `illisible` reste un seul motif pour le rapport,
le journal de l'executant en garde la cause (EF-7, registre I-1c).

La racine n'est ici qu'un identifiant ; l'appelant la resout en descripteur
(`executant_parcours.executer`). La cible se designe par ses composants en octets,
chacun en hexadecimal minuscule dans le JSON. La designation definitive (noms en
clair ou references, decision D10/R5) se tranche en I-1b : `Cible` et
`_decoder_cible` sont la seule frontiere a remplacer.
"""

import errno
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from sophia.sortie_lecteur import CodeRejet, Grammaire, SortieRejetee, decoder_strict


class OperationA0(StrEnum):
    LISTER = "lister"
    STAT = "stat"
    DU = "du"


class Refus(StrEnum):
    # Au decodage (`decoder_requete`) ou a la construction (`Requete`, `Cible`).
    # JSON non strict, pas un objet a exactement ces champs, ou champ du mauvais type.
    ILLISIBLE = "illisible"
    OPERATION_HORS_GRAMMAIRE = "operation_hors_grammaire"
    RACINE_INVALIDE = "racine_invalide"
    CIBLE_INVALIDE = "cible_invalide"
    # A l'execution (`executant_parcours.executer`).
    RACINE_INCONNUE = "racine_inconnue"
    # Le descripteur fourni pour la racine n'est pas un repertoire lisible.
    RACINE_INUTILISABLE = "racine_inutilisable"
    # Un composant de la cible n'a pu etre examine ou ouvert : `categorie` dit pourquoi.
    CIBLE_INACCESSIBLE = "cible_inaccessible"
    # `lister` d'une entree qui n'est pas un repertoire.
    CIBLE_PAS_REPERTOIRE = "cible_pas_repertoire"
    # Un repertoire a ouvrir est sur un autre peripherique que la racine.
    CIBLE_AUTRE_MONTAGE = "cible_autre_montage"
    # Le processus manque de descripteurs ou de memoire (EMFILE, ENFILE, ENOMEM) :
    # aucun resultat partiel, l'operation entiere est refusee.
    RESSOURCE_EPUISEE = "ressource_epuisee"
    # Le noyau dit invalide un descripteur de l'executant (EBADF) : un bogue, pas
    # une propriete de l'arbre lu.
    ERREUR_INTERNE = "erreur_interne"


class CategorieErreur(StrEnum):
    """Ce qu'une `OSError` devient : jamais son texte, jamais son nom de fichier."""

    ACCES = "acces"
    # Absente, ou retiree entre la lecture du repertoire et son examen.
    DISPARUE = "disparue"
    # Pas un repertoire a l'ouverture. Un lien ouvert avec `O_DIRECTORY | O_NOFOLLOW`
    # rend ENOTDIR, pas ELOOP (mesure le 2026-11-30, Python 3.14.10, Linux 7.3).
    PAS_REPERTOIRE = "pas_repertoire"
    # Ouverte, mais ce n'est plus l'entree examinee (`st_dev`, `st_ino`).
    REMPLACEE = "remplacee"
    BOUCLE = "boucle"
    NOM_TROP_LONG = "nom_trop_long"
    # Le peripherique ou le serveur n'a pas repondu (EIO ; ESTALE, ETIMEDOUT d'un
    # montage NFS `soft`).
    IO = "io"
    AUTRE = "autre"
    # Jamais comptees ni portees par un refus `CIBLE_INACCESSIBLE` : elles refusent
    # l'operation entiere (`REFUS_FATAL`).
    RESSOURCE = "ressource"
    INTERNE = "interne"


# Une erreur de l'execution, pas de l'entree : le refus qui remplace tout resultat.
REFUS_FATAL: Mapping[CategorieErreur, Refus] = MappingProxyType(
    {
        CategorieErreur.RESSOURCE: Refus.RESSOURCE_EPUISEE,
        CategorieErreur.INTERNE: Refus.ERREUR_INTERNE,
    }
)

_CATEGORIES = {
    errno.EACCES: CategorieErreur.ACCES,
    errno.EPERM: CategorieErreur.ACCES,
    errno.ENOENT: CategorieErreur.DISPARUE,
    errno.ENOTDIR: CategorieErreur.PAS_REPERTOIRE,
    errno.ELOOP: CategorieErreur.BOUCLE,
    errno.ENAMETOOLONG: CategorieErreur.NOM_TROP_LONG,
    errno.EIO: CategorieErreur.IO,
    errno.ESTALE: CategorieErreur.IO,
    errno.ETIMEDOUT: CategorieErreur.IO,
    errno.EMFILE: CategorieErreur.RESSOURCE,
    errno.ENFILE: CategorieErreur.RESSOURCE,
    errno.ENOMEM: CategorieErreur.RESSOURCE,
    errno.EBADF: CategorieErreur.INTERNE,
}


def categorie(erreur: OSError) -> CategorieErreur:
    return _CATEGORIES.get(erreur.errno, CategorieErreur.AUTRE)


class RequeteRefusee(Exception):
    """Requete refusee. `categorie` accompagne `CIBLE_INACCESSIBLE`, et lui seul ;
    jamais une categorie de `REFUS_FATAL`. `rejet` n'accompagne qu'`ILLISIBLE`, qui
    peut aussi s'en passer (refus construit a la main) ; `decoder_requete` le pose
    toujours. `str(e)` ne dit que le motif.

    `args` vaut `(motif, categorie, rejet)` : `copy` et `pickle` reconstruisent
    l'exception par `RequeteRefusee(*args)`.
    """

    def __init__(
        self,
        motif: Refus,
        categorie: CategorieErreur | None = None,
        rejet: CodeRejet | None = None,
    ) -> None:
        if not isinstance(motif, Refus):
            raise TypeError("motif hors enumeration")
        if (motif is Refus.CIBLE_INACCESSIBLE) != isinstance(
            categorie, CategorieErreur
        ):
            raise TypeError("une categorie accompagne cible_inaccessible, et lui seul")
        if categorie in REFUS_FATAL:
            raise TypeError("une categorie fatale refuse par son propre motif")
        if rejet is not None and (
            motif is not Refus.ILLISIBLE or not isinstance(rejet, CodeRejet)
        ):
            raise TypeError("un code de rejet accompagne illisible, et lui seul")
        super().__init__(motif, categorie, rejet)
        self.motif = motif
        self.categorie = categorie
        self.rejet = rejet

    def __str__(self) -> str:
        return f"requete refusee : {self.motif}"


# Un nom de repertoire Linux tient en 255 octets (NAME_MAX). 32 composants : choisi.
NOM_MAX = 255
COMPOSANTS_MAX = 32
CHAMPS = frozenset({"operation", "racine", "cible"})
_OPERATIONS = frozenset(operation.value for operation in OperationA0)
# Chaque composant pese au plus 2 * NOM_MAX caracteres hexadecimaux, guillemets et
# virgule compris ; 256 pour le reste de l'objet.
TAILLE_MAX_REQUETE = COMPOSANTS_MAX * (2 * NOM_MAX + 3) + 256

# Identifiant d'une racine : choisi par la personne dans le fichier root (I-1d).
IDENTIFIANT_RACINE = Grammaire(
    "identifiant_racine", re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
)
COMPOSANT_HEX = Grammaire(
    "composant_hex", re.compile(rf"(?:[0-9a-f]{{2}}){{1,{NOM_MAX}}}", re.ASCII)
)


def composant_admis(composant: object) -> bool:
    """Un nom d'entree, et rien d'autre : des octets, 1 a `NOM_MAX`, sans `/` ni NUL,
    ni `.` ni `..`."""
    return (
        type(composant) is bytes
        and 1 <= len(composant) <= NOM_MAX
        and b"/" not in composant
        and b"\0" not in composant
        and composant not in (b".", b"..")
    )


@dataclass(frozen=True)
class Cible:
    """Une entree sous la racine, par ses composants ; vide, la racine elle-meme."""

    composants: tuple[bytes, ...]

    def __post_init__(self) -> None:
        if (
            type(self.composants) is not tuple
            or len(self.composants) > COMPOSANTS_MAX
            or not all(composant_admis(c) for c in self.composants)
        ):
            raise RequeteRefusee(Refus.CIBLE_INVALIDE)


@dataclass(frozen=True)
class Requete:
    operation: OperationA0
    racine: str
    cible: Cible

    def __post_init__(self) -> None:
        if not isinstance(self.operation, OperationA0):
            raise RequeteRefusee(Refus.OPERATION_HORS_GRAMMAIRE)
        if type(self.racine) is not str or not _conforme(
            IDENTIFIANT_RACINE, self.racine
        ):
            raise RequeteRefusee(Refus.RACINE_INVALIDE)
        if not isinstance(self.cible, Cible):
            raise RequeteRefusee(Refus.CIBLE_INVALIDE)


def _conforme(grammaire: Grammaire, valeur: str) -> bool:
    return grammaire.motif.fullmatch(valeur) is not None


def _motif_schema(donnees: object) -> tuple[Refus, CodeRejet | None] | None:
    """Le premier refus du schema ferme et, pour `illisible`, son code de rejet ;
    `None` si `donnees` s'y conforme.

    Champ en trop avant champ manquant, comme `sortie_lecteur._valider_objet`
    (`CHAMP_INCONNU` puis `CHAMP_MANQUANT`, lu le 2026-12-03) ; pas un objet :
    `ENTREE`, choisi au cadrage I-1c (`_valider_objet` dit `TYPE`).
    """
    if type(donnees) is not dict:
        return Refus.ILLISIBLE, CodeRejet.ENTREE
    if not donnees.keys() <= CHAMPS:
        return Refus.ILLISIBLE, CodeRejet.CHAMP_INCONNU
    if donnees.keys() != CHAMPS:
        return Refus.ILLISIBLE, CodeRejet.CHAMP_MANQUANT
    operation, racine, cible = (donnees[c] for c in ("operation", "racine", "cible"))
    # Un element de `cible` qui n'est pas une chaine est un defaut de type : `illisible`,
    # avant tout controle de valeur (contrat I-1a : ordre illisible, operation, racine, cible).
    if (
        type(operation) is not str
        or type(racine) is not str
        or type(cible) is not list
        or not all(type(c) is str for c in cible)
    ):
        return Refus.ILLISIBLE, CodeRejet.TYPE
    if operation not in _OPERATIONS:
        return Refus.OPERATION_HORS_GRAMMAIRE, None
    if not _conforme(IDENTIFIANT_RACINE, racine):
        return Refus.RACINE_INVALIDE, None
    if len(cible) > COMPOSANTS_MAX or not all(
        _conforme(COMPOSANT_HEX, c) for c in cible
    ):
        return Refus.CIBLE_INVALIDE, None
    return None


def _decoder_cible(valeur: list[str]) -> Cible:
    """Frontiere de la designation (D10/R5, I-1b) : composants hexadecimaux deja
    conformes a `COMPOSANT_HEX` -> `Cible`, qui refuse `/`, NUL, `.` et `..`."""
    return Cible(tuple(bytes.fromhex(composant) for composant in valeur))


def decoder_requete(brut: str | bytes) -> Requete:
    """Decode une requete A0, ou leve `RequeteRefusee`.

    Objet ferme `{"operation", "racine", "cible"}` : `operation` dans `OperationA0`,
    `racine` conforme a `IDENTIFIANT_RACINE`, `cible` liste d'au plus
    `COMPOSANTS_MAX` chaines `COMPOSANT_HEX`. JSON strict d'au plus
    `TAILLE_MAX_REQUETE` caracteres ou octets.

    Un refus `illisible` porte `rejet` : le `code` de la `SortieRejetee` de
    `decoder_strict` tel quel, ou l'ecart au schema (`_motif_schema`). Jamais son
    `chemin`.
    """
    refus = None
    donnees = None
    try:
        donnees = decoder_strict(brut, TAILLE_MAX_REQUETE)
    except SortieRejetee as erreur:
        refus = Refus.ILLISIBLE, erreur.code
    if refus is None:
        refus = _motif_schema(donnees)
    if refus is not None:
        raise RequeteRefusee(refus[0], None, refus[1])
    return Requete(
        OperationA0(donnees["operation"]),
        donnees["racine"],
        _decoder_cible(donnees["cible"]),
    )
