"""Rapport de l'executant au palier A0 : ce que Sophia recevra d'un releve (I-1e).

`projeter` reduit les resultats d'`executant_parcours.executer` a des champs types
(INV-7) : chaque entree y est une reference (`executant_reference`), son nom n'y
figure que s'il est approuve par la personne (`executant_noms`). `serialiser` en
donne le JSON canonique ASCII, `decoder_rapport` le relit en schema ferme et refuse,
a motif enumere (`RegleRapport`), les seules incoherences que cette enumeration
nomme. Hors REFUS_AVEC_RESULTAT, ERREURS_SANS_CAUSE, MODIFIE_NON_REVERIFIE et
ECHEANCE_NON_REVERIFIE, aucune relation entre `causes` et l'operation ou les champs
n'est verifiee ; hors FORME_OPERATION (presence des champs par operation) et
ENTREE_CIBLE (`lister` d'un fichier), `omis` n'est tenu que par DECOMPTE (`enfants` =
entrees + `omis_projection` + `omis`), et `omis_minimum` n'est compare qu'a
`enfants_complet`. Sont donc acceptes, entre autres : un `stat` de cause `profondeur`,
`entrees` ou `parcours`, un `du` de cause `entrees`, un `lister` de cause `profondeur`,
`omis` > 0 sans cause qui l'explique, cause `entrees` avec `omis` = 0 (r42,
2026-12-01). Il ne connait ni la cle, ni les approbations, ni les
executions : un `nom` admis n'est pas un nom approuve (I-1e), et
`noms_omis`/`omis_sections` ne se recoupent pas. Qui rend un texte relu ne peut donc pas
y lire ces coherences comme verifiees.

Aucune levee de `projeter` ni de `decoder_rapport` ne restitue un nom ou la cle, ni
par son message, ni par les variables locales de ses cadres (trace consignee avec
`capture_locals`, le vecteur mesure par `sortie_lecteur`) : chacun refait, hors de
son `except`, une exception neuve aux memes arguments, apres avoir retire ses
parametres de son cadre (`del`). La trace s'arrete donc au cadre public ; les cadres
internes (`_section`, `_Projeteur.entree`, la lecture du schema), qui tiennent les
resultats d'`executer` et les noms, n'y sont plus, ni en `__context__` (mesure le
2026-12-01, Python 3.14.10). `projeter` refait toute `TypeError`/`ValueError` EXACTE
sortie de `_projeter`, qu'elle vienne du lot, d'un objet de l'appelant ou d'un defaut
de programmation (r32, 2026-12-01) : type et `args` gardes, cadres internes et contexte
perdus, donc la ligne d'un tel defaut n'est plus dans la trace (seul un appel direct de
`_projeter` la donne). Seules les sous-classes de `TypeError`/`ValueError` et les autres
types (`KeyError`, `MemoryError`...) passent telles quelles avec leurs cadres, de meme
que tout ce que leve `decoder_rapport` hors `RapportRejete`. Restent aussi hors de
portee : le cadre de l'appelant, qui detient deja ces octets.

Le rapport tient en `RAPPORT_MAX` (INV-15), longueur mesuree par
`souvenirs.longueur_echappee`. Ce qui n'y tient pas est compte, jamais tu :
sections (`omis_sections`), entrees de `lister` (`omis_projection` de la section),
noms des cibles (`noms_omis`). Un rapport trop long a la fin de la construction
n'est pas tronque : `RapportImpossible`.

Lecture des champs, pour qui les rend (repris du contrat I-1a, registre I-1) :
- `causes` vide : lecture complete et exacte pour un arbre immobile, re-verification
  comprise. `non_reverifie` ne dit pas « lecture allee au bout » : seulement que la
  re-verification finale ne l'est pas.
- `erreurs` compte des echecs de lecture ET de re-verification, par categorie : ce
  n'est pas « N entrees illisibles ».
- `omis` est celui de l'executant ; `omis_projection` ne compte que les entrees
  retirees par le budget du rapport : les deux ne s'additionnent pas en un « manque ».
- `du.doublons` : (peripherique, inode) deja vus, pas seulement des liens durs.
- `enfants` et `autre_montage` : `null` n'est pas zero, c'est « non compte ».
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from itertools import pairwise
from types import MappingProxyType

from sophia.executant_noms import NOM_AFFICHE_MAX, NomsApprouves, nom_affichable
from sophia.executant_parcours import (
    CauseTroncature,
    Enfants,
    Entree,
    EntreeNommee,
    Resultat,
    ResultatDu,
    ResultatListe,
    ResultatStat,
    TypeEntree,
)
from sophia.executant_reference import REFERENCE_INFRA, Cle, reference
from sophia.executant_requete import (
    IDENTIFIANT_RACINE,
    REFUS_FATAL,
    CategorieErreur,
    OperationA0,
    Refus,
    Requete,
    RequeteRefusee,
    composant_admis,
)
from sophia.sortie_lecteur import (
    HORODATAGE_UTC,
    Grammaire,
    SortieRejetee,
    decoder_strict,
    texte_admis,
)
from sophia.souvenirs import longueur_echappee

VERSION = 1
# Borne du rapport serialise, en `souvenirs.longueur_echappee` (octets ASCII une fois
# dans une chaine JSON, guillemets exclus). 4096 (`select.PIPE_BUF` sous Linux, un
# seul `write` atomique comme `crochet_claude_code._rendre`), moins l'objet de debut
# de session a contexte vide (`len(crochet_claude_code.injection(""))` = 83, mesure le
# 2026-12-01, Python 3.14.10), moins 256 reserves a l'en-tete et aux separateurs que
# I-1e ajoutera (choisi, aucune mesure : I-1e refuse de rendre si son en-tete n'y
# tient pas). Litteral : un module neutre n'importe pas le crochet.
RAPPORT_MAX = 4096 - 83 - 256
# Sections examinees par rapport : au-dela, `omis_sections`. Cadrage I-1b.
SECTIONS_MAX = 8
# Sections a leur pire cas, sans entree ni nom, dont `garde_budget` prouve qu'elles
# tiennent toujours : 8 n'y tiendraient pas (registre I-1, contrat I-1b1). Au-dela,
# une section tient ou non selon ses valeurs, et sinon s'ajoute a `omis_sections`.
SECTIONS_GARANTIES = 4

# Bornes des entiers du rapport. Un entier hors borne fait refuser la projection
# (`HORS_BORNE`) : jamais rabote.
# Compteurs (omis, erreurs, enfants, entrees de `du`) : au plus un par nom lu, et
# `Bornes.parcours` vaut 100 000 par defaut. 2**31 : cadrage I-1b.
COMPTE_MAX = 2**31
# `st_size` est un `off_t`, `st_mtime` un `time_t` : 64 bits signes sous Linux x86-64
# (souvenir, non verifie). `mtime` en secondes : `mtime_ns // 10**9`.
SIGNE64_MIN = -(2**63)
SIGNE64_MAX = 2**63 - 1
# `uid_t`, `gid_t` : 32 bits non signes (souvenir, non verifie).
IDENTIFIANT_MAX = 2**32 - 1
# Sommes de `du` : au plus 4 * COMPTE_MAX entrees comptees (repertoires, fichiers,
# liens, autres), chacune d'au plus 2**63 octets apparents ou 2**63 blocs de 512
# octets (`blkcnt_t`, souvenir, non verifie) : 2**33 * 2**72.
SOMME_MAX = 2**105
# `st_mtime_ns` d'un `time_t` 64 bits : secondes * 10**9 + nanosecondes.
_MTIME_NS_MIN = SIGNE64_MIN * 10**9
_MTIME_NS_MAX = SIGNE64_MAX * 10**9 + 10**9 - 1

# Refus leves au decodage d'une requete : une `Execution` porte une `Requete` deja
# construite, ils n'ont pas de section.
_REFUS_DE_DECODAGE = frozenset(
    {
        Refus.ILLISIBLE,
        Refus.OPERATION_HORS_GRAMMAIRE,
        Refus.RACINE_INVALIDE,
        Refus.CIBLE_INVALIDE,
    }
)
REFUS_RAPPORTES = frozenset(Refus) - _REFUS_DE_DECODAGE
CATEGORIES_RAPPORTEES = frozenset(CategorieErreur) - frozenset(REFUS_FATAL)
CHAMPS_RAPPORT = frozenset(
    {"version", "releve", "sections", "omis_sections", "noms_omis"}
)
CHAMPS_SECTION = frozenset(
    {
        "operation",
        "racine",
        "cible",
        "refus",
        "categorie",
        "causes",
        "erreurs",
        "omis",
        "omis_minimum",
        "omis_projection",
        "entree",
        "entrees",
        "du",
    }
)
CHAMPS_ENTREE = frozenset(
    {
        "ref",
        "type",
        "taille",
        "mtime",
        "uid",
        "gid",
        "autre_montage",
        "enfants",
        "enfants_complet",
        "nom",
    }
)
CHAMPS_DU = frozenset(
    {
        "taille_apparente",
        "taille_disque",
        "repertoires",
        "fichiers",
        "liens",
        "autres",
        "doublons",
        "montages",
    }
)


@dataclass(frozen=True)
class EntreeRapport:
    """Une entree, sans son nom sauf approuve. `enfants`/`enfants_complet` : `None`
    pour un non-repertoire ou un repertoire d'un autre peripherique (non comptes)."""

    ref: str
    type: TypeEntree
    taille: int
    mtime: int
    uid: int
    gid: int
    autre_montage: bool
    enfants: int | None
    enfants_complet: bool | None
    nom: str | None = field(repr=False)


@dataclass(frozen=True)
class SommeDu:
    taille_apparente: int
    taille_disque: int
    repertoires: int
    fichiers: int
    liens: int
    autres: int
    doublons: int
    montages: int


@dataclass(frozen=True)
class Section:
    """Une requete et ce qu'elle a rendu. `cible` : reference de la cible.

    Refusee (`refus` non nul) : `categorie` pour `cible_inaccessible` seul, et rien
    d'autre (`causes`, `erreurs` vides, `omis_projection` 0, le reste `None`).
    Sinon, selon `operation` : `lister` porte `entree` (le repertoire), `entrees`,
    `omis`, `omis_minimum` ; `stat` porte `entree` seule ; `du` porte `du`, `omis` et
    `omis_minimum` faux.
    """

    operation: OperationA0
    racine: str
    cible: str
    refus: Refus | None
    categorie: CategorieErreur | None
    causes: frozenset[CauseTroncature]
    erreurs: Mapping[CategorieErreur, int]
    omis: int | None
    omis_minimum: bool | None
    omis_projection: int
    entree: EntreeRapport | None
    entrees: tuple[EntreeRapport, ...] | None
    du: SommeDu | None


@dataclass(frozen=True)
class Rapport:
    version: int
    releve: str
    sections: tuple[Section, ...]
    omis_sections: int
    noms_omis: int


@dataclass(frozen=True)
class Execution:
    """Une requete et son issue : le resultat d'`executer`, ou son refus."""

    # `repr=False` : la cible et les entrees de `lister` portent des noms tiers.
    requete: Requete = field(repr=False)
    issue: Resultat | RequeteRefusee = field(repr=False)


@dataclass(frozen=True)
class Projection:
    """`rapport` et, pour chaque reference qu'il porte, la racine et les composants
    qu'elle designe (le magasin de noms, I-1b2). `noms` ne s'affiche pas."""

    rapport: Rapport
    noms: Mapping[str, tuple[str, tuple[bytes, ...]]] = field(repr=False)


class MotifImpossible(StrEnum):
    # Deux chemins distincts du rapport ont la meme reference (64 bits).
    COLLISION_REFERENCE = "collision_reference"
    # Un entier du resultat sort de sa borne (`COMPTE_MAX`, `SIGNE64_*`, ...).
    HORS_BORNE = "hors_borne"
    # Le resultat contredit le contrat d'`executer` (operation et type de resultat,
    # decompte, enfants, refus de decodage, ...), ou le rapport construit ne se relit
    # pas par `decoder_rapport`.
    INCOHERENT = "incoherent"
    # Defense finale : le rapport construit depasse `RAPPORT_MAX`.
    DEPASSEMENT = "depassement"


class RapportImpossible(Exception):
    """La projection refuse de rendre un rapport. Erreur interne : rien n'est publie.
    Ne porte que `motif`, jamais un nom, une reference ou une cle. `regle` et
    `chemin` (vocabulaire du schema, `RapportRejete`) disent, pour `INCOHERENT`,
    quelle regle de `decoder_rapport` a refuse le rapport construit ; `None` sinon."""

    def __init__(
        self,
        motif: MotifImpossible,
        regle: RegleRapport | None = None,
        chemin: str | None = None,
    ) -> None:
        if not isinstance(motif, MotifImpossible):
            raise TypeError("motif hors enumeration")
        super().__init__(motif)
        self.motif = motif
        self.regle = regle
        self.chemin = chemin

    def __str__(self) -> str:
        if self.regle is None:
            return f"rapport impossible : {self.motif}"
        return f"rapport impossible : {self.motif} ({self.regle} {self.chemin})"


class RegleRapport(StrEnum):
    """Motif d'un refus de `decoder_rapport`, dans l'ordre ou les regles s'appliquent."""

    # JSON non strict (`decoder_strict`), ou plus de `RAPPORT_MAX` caracteres/octets.
    ILLISIBLE = "illisible"
    # Longueur echappee au-dela de `RAPPORT_MAX`.
    TAILLE = "taille"
    # Schema, au chemin du defaut.
    TYPE = "type"
    CHAMPS = "champs"
    VALEUR = "valeur"
    LISTE = "liste"
    # Coherences, au chemin de la section ou de l'entree.
    REFUS_CATEGORIE = "refus_categorie"
    REFUS_AVEC_RESULTAT = "refus_avec_resultat"
    FORME_OPERATION = "forme_operation"
    ERREURS_SANS_CAUSE = "erreurs_sans_cause"
    MODIFIE_NON_REVERIFIE = "modifie_non_reverifie"
    ECHEANCE_NON_REVERIFIE = "echeance_non_reverifie"
    ENFANTS = "enfants"
    ENTREE_CIBLE = "entree_cible"
    OMIS_MINIMUM = "omis_minimum"
    DECOMPTE = "decompte"
    ORDRE_ENTREES = "ordre_entrees"
    # Deux entrees d'un `lister` sous une meme reference, ou une entree sous celle du
    # repertoire liste : `projeter` refuse l'un et l'autre (`incoherent`, collision).
    # Une meme reference dans deux sections reste admise (deux instants).
    REFERENCES = "references"
    # Le texte n'est pas `serialiser` du rapport qu'il porte.
    NON_CANONIQUE = "non_canonique"


class RapportRejete(ValueError):
    """Rapport refuse. `regle` et `chemin` ne tiennent que du vocabulaire du schema."""

    def __init__(self, regle: RegleRapport, chemin: str) -> None:
        super().__init__(regle, chemin)
        self.regle = regle
        self.chemin = chemin

    def __str__(self) -> str:
        return f"rapport rejete : {self.regle} ({self.chemin})"


# --- Serialisation --------------------------------------------------------------


def _entree_json(entree: EntreeRapport) -> dict[str, object]:
    return {
        "ref": entree.ref,
        "type": str(entree.type),
        "taille": entree.taille,
        "mtime": entree.mtime,
        "uid": entree.uid,
        "gid": entree.gid,
        "autre_montage": entree.autre_montage,
        "enfants": entree.enfants,
        "enfants_complet": entree.enfants_complet,
        "nom": entree.nom,
    }


def _section_json(section: Section) -> dict[str, object]:
    du = section.du
    return {
        "operation": str(section.operation),
        "racine": section.racine,
        "cible": section.cible,
        "refus": None if section.refus is None else str(section.refus),
        "categorie": None if section.categorie is None else str(section.categorie),
        "causes": sorted(str(c) for c in section.causes),
        "erreurs": {str(c): n for c, n in section.erreurs.items()},
        "omis": section.omis,
        "omis_minimum": section.omis_minimum,
        "omis_projection": section.omis_projection,
        "entree": None if section.entree is None else _entree_json(section.entree),
        "entrees": (
            None
            if section.entrees is None
            else [_entree_json(e) for e in section.entrees]
        ),
        "du": None if du is None else {c: getattr(du, c) for c in sorted(CHAMPS_DU)},
    }


def serialiser(rapport: Rapport) -> str:
    """JSON canonique de `rapport` : cles triees, sans espace, ASCII
    (`ensure_ascii`). Ne valide pas : `decoder_rapport` le fait. Leve `TypeError` si
    `rapport` n'est pas un `Rapport`."""
    if type(rapport) is not Rapport:
        del rapport
        raise TypeError("serialiser : un Rapport attendu")
    donnees = {
        "version": rapport.version,
        "releve": rapport.releve,
        "sections": [_section_json(s) for s in rapport.sections],
        "omis_sections": rapport.omis_sections,
        "noms_omis": rapport.noms_omis,
    }
    return json.dumps(
        donnees,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def mesurer(rapport: Rapport) -> int:
    """Longueur de `rapport` dans l'unite de `RAPPORT_MAX`."""
    return longueur_echappee(serialiser(rapport))


# --- Garde statique du budget ---------------------------------------------------


def _plus_long(minimum: int, maximum: int) -> int:
    """La borne qui s'ecrit avec le plus de caracteres."""
    return minimum if len(str(minimum)) > len(str(maximum)) else maximum


def _plus_longue(valeurs: Sequence[StrEnum]) -> StrEnum:
    return max(valeurs, key=lambda v: (len(v.value), v.value))


def squelette_pire_cas(sections: int) -> Rapport:
    """Un rapport de `sections` sections au plus long que le schema admet sans entree
    de `lister` ni nom : chaque champ a sa valeur la plus longue, independamment des
    coherences (toutes les causes, toutes les categories rapportees, chaque entier a
    son plus grand nombre de caracteres). Ni `"` ni `\\` dans ses valeurs : sa longueur
    echappee majore celle de tout squelette reel de meme nombre de sections
    (raisonne : memes cles, chaque valeur au moins aussi longue, aucune ne s'echappe
    plus ; non prouve ailleurs).

    La forme de section la plus longue est retenue parmi `lister` (repertoire,
    entrees vides), `stat`, `du` et une section refusee.
    """
    compte = _plus_long(0, COMPTE_MAX)
    signe = _plus_long(SIGNE64_MIN, SIGNE64_MAX)
    entree = EntreeRapport(
        ref="0" * 16,
        type=TypeEntree(_plus_longue(list(TypeEntree))),
        taille=signe,
        mtime=signe,
        uid=IDENTIFIANT_MAX,
        gid=IDENTIFIANT_MAX,
        autre_montage=False,
        enfants=compte,
        enfants_complet=False,
        nom=None,
    )
    somme = _plus_long(-SOMME_MAX, SOMME_MAX)
    du = SommeDu(somme, somme, compte, compte, compte, compte, compte, compte)
    base = Section(
        operation=OperationA0(_plus_longue(list(OperationA0))),
        racine="a" * 64,
        cible="0" * 16,
        refus=None,
        categorie=None,
        causes=frozenset(CauseTroncature),
        erreurs=MappingProxyType(dict.fromkeys(CATEGORIES_RAPPORTEES, compte)),
        omis=compte,
        omis_minimum=False,
        omis_projection=compte,
        entree=None,
        entrees=None,
        du=None,
    )
    formes = (
        replace(base, entree=entree, entrees=()),
        replace(base, entree=entree, omis=None, omis_minimum=None),
        replace(base, du=du),
        replace(
            base,
            refus=Refus(_plus_longue(sorted(REFUS_RAPPORTES))),
            categorie=CategorieErreur(_plus_longue(sorted(CATEGORIES_RAPPORTEES))),
            causes=frozenset(),
            erreurs=MappingProxyType({}),
            omis=None,
            omis_minimum=None,
        ),
    )
    forme = max(formes, key=lambda s: mesurer(_rapport_pire((s,))))
    return _rapport_pire((forme,) * sections)


def _rapport_pire(sections: tuple[Section, ...]) -> Rapport:
    return Rapport(
        version=VERSION,
        releve="0001-01-01T00:00:00Z",
        sections=sections,
        omis_sections=_plus_long(0, COMPTE_MAX),
        noms_omis=SECTIONS_MAX,
    )


def garde_budget() -> int:
    """Longueur du pire squelette de `SECTIONS_GARANTIES` sections ; leve
    `AssertionError` s'il depasse `RAPPORT_MAX`. Appelee a l'import : une valeur
    d'enumeration plus longue ou une borne plus grande casse l'import."""
    longueur = mesurer(squelette_pire_cas(SECTIONS_GARANTIES))
    if longueur > RAPPORT_MAX:
        raise AssertionError("budget du rapport : squelette pire cas trop long")
    return longueur


# --- Projection -----------------------------------------------------------------


def _borne(valeur: object, minimum: int, maximum: int) -> int:
    if type(valeur) is not int or not minimum <= valeur <= maximum:
        raise RapportImpossible(MotifImpossible.HORS_BORNE)
    return valeur


def _incoherent() -> RapportImpossible:
    return RapportImpossible(MotifImpossible.INCOHERENT)


def _horodatage(releve: datetime) -> str:
    if type(releve) is not datetime:
        raise TypeError("releve : un datetime attendu")
    if releve.tzinfo is None or releve.utcoffset() is None:
        raise ValueError("releve : un datetime avec fuseau attendu")
    texte = None
    try:
        # `0001-01-01T00:00:00+01:00` tombe avant l'an 1 : OverflowError (meme cas
        # que `sortie_lecteur._horodatage_reel`).
        instant = releve.astimezone(UTC).replace(tzinfo=None, microsecond=0)
        texte = instant.isoformat(timespec="seconds") + "Z"
    except OverflowError, ValueError:
        pass
    if texte is None or not _conforme(HORODATAGE_UTC, texte):
        raise ValueError("releve : horodatage hors grammaire")
    return texte


@dataclass
class _Projeteur:
    """Calcule les references d'une projection et detecte leurs collisions."""

    cle: Cle
    approuves: NomsApprouves
    chemins: dict[str, tuple[str, tuple[bytes, ...]]] = field(
        default_factory=dict, repr=False
    )

    def ref(self, racine: str, composants: tuple[bytes, ...]) -> str:
        valeur = reference(self.cle, racine, composants)
        connu = self.chemins.setdefault(valeur, (racine, composants))
        if connu != (racine, composants):
            raise RapportImpossible(MotifImpossible.COLLISION_REFERENCE)
        return valeur

    def nom(self, composants: tuple[bytes, ...]) -> str | None:
        """Le nom du dernier composant s'il est approuve et affichable."""
        if not composants or composants[-1] not in self.approuves:
            return None
        return nom_affichable(composants[-1])

    def entree(
        self, racine: str, composants: tuple[bytes, ...], entree: Entree, nom: bool
    ) -> EntreeRapport:
        if type(entree) is not Entree or not isinstance(entree.type, TypeEntree):
            raise _incoherent()
        enfants = entree.enfants
        if enfants is not None and type(enfants) is not Enfants:
            raise _incoherent()
        sans_enfants = entree.type is not TypeEntree.REPERTOIRE or entree.autre_montage
        if (enfants is None) != sans_enfants or type(entree.autre_montage) is not bool:
            raise _incoherent()
        if enfants is not None and type(enfants.complet) is not bool:
            raise _incoherent()
        return EntreeRapport(
            ref=self.ref(racine, composants),
            type=entree.type,
            taille=_borne(entree.taille, SIGNE64_MIN, SIGNE64_MAX),
            mtime=_borne(entree.mtime_ns, _MTIME_NS_MIN, _MTIME_NS_MAX) // 10**9,
            uid=_borne(entree.uid, 0, IDENTIFIANT_MAX),
            gid=_borne(entree.gid, 0, IDENTIFIANT_MAX),
            autre_montage=entree.autre_montage,
            enfants=None if enfants is None else _borne(enfants.nombre, 0, COMPTE_MAX),
            enfants_complet=None if enfants is None else enfants.complet,
            nom=self.nom(composants) if nom else None,
        )


def _causes_et_erreurs(
    issue: Resultat,
) -> tuple[frozenset[CauseTroncature], Mapping[CategorieErreur, int]]:
    causes = issue.causes
    if not isinstance(issue.erreurs, Mapping):
        raise _incoherent()
    erreurs = dict(issue.erreurs)
    if type(causes) is not frozenset or not all(
        isinstance(c, CauseTroncature) for c in causes
    ):
        raise _incoherent()
    if not all(isinstance(c, CategorieErreur) for c in erreurs) or not (
        erreurs.keys() <= CATEGORIES_RAPPORTEES
    ):
        raise _incoherent()
    for nombre in erreurs.values():
        _borne(nombre, 1, COMPTE_MAX)
    return causes, MappingProxyType(erreurs)


@dataclass
class _Brouillon:
    """Une section en construction : son squelette, puis ce qu'on peut y ajouter."""

    section: Section
    # Nom de la cible, a ajouter a `section.entree` si le budget le permet.
    nom: str | None
    # Entrees de `lister`, dans l'ordre du rapport (taille decroissante, reference).
    entrees: tuple[EntreeRapport, ...]


def _section(projeteur: _Projeteur, execution: Execution) -> _Brouillon:
    requete = execution.requete
    if type(requete) is not Requete:
        raise TypeError("execution : une Requete attendue")
    racine = requete.racine
    composants = requete.cible.composants
    operation = requete.operation
    cible = projeteur.ref(racine, composants)
    issue = execution.issue
    vide = Section(
        operation=operation,
        racine=racine,
        cible=cible,
        refus=None,
        categorie=None,
        causes=frozenset(),
        erreurs=MappingProxyType({}),
        omis=None,
        omis_minimum=None,
        omis_projection=0,
        entree=None,
        entrees=None,
        du=None,
    )
    if type(issue) is RequeteRefusee:
        if issue.motif not in REFUS_RAPPORTES:
            raise _incoherent()
        section = replace(vide, refus=issue.motif, categorie=issue.categorie)
        return _Brouillon(section, None, ())
    attendu = {
        OperationA0.LISTER: ResultatListe,
        OperationA0.STAT: ResultatStat,
        OperationA0.DU: ResultatDu,
    }[operation]
    if type(issue) is not attendu:
        raise _incoherent()
    causes, erreurs = _causes_et_erreurs(issue)
    vide = replace(vide, causes=causes, erreurs=erreurs)
    if type(issue) is ResultatStat:
        entree = projeteur.entree(racine, composants, issue.entree, nom=False)
        return _Brouillon(replace(vide, entree=entree), projeteur.nom(composants), ())
    if type(issue) is ResultatDu:
        sommes = [
            _borne(getattr(issue, c), -SOMME_MAX, SOMME_MAX)
            for c in ("taille_apparente", "taille_disque")
        ] + [
            _borne(getattr(issue, c), 0, COMPTE_MAX)
            for c in (
                "repertoires",
                "fichiers",
                "liens",
                "autres",
                "doublons",
                "montages",
            )
        ]
        section = replace(
            vide,
            omis=_borne(issue.omis, 0, COMPTE_MAX),
            omis_minimum=False,
            du=SommeDu(*sommes),
        )
        return _Brouillon(section, None, ())
    repertoire = projeteur.entree(racine, composants, issue.repertoire, nom=False)
    if repertoire.type is not TypeEntree.REPERTOIRE or repertoire.autre_montage:
        raise _incoherent()
    omis = _borne(issue.omis, 0, COMPTE_MAX)
    if (
        type(issue.entrees) is not tuple
        or repertoire.enfants != len(issue.entrees) + omis
    ):
        raise _incoherent()
    entrees = []
    for nommee in issue.entrees:
        if type(nommee) is not EntreeNommee or not composant_admis(nommee.nom):
            raise _incoherent()
        chemin = composants + (nommee.nom,)
        entrees.append(projeteur.entree(racine, chemin, nommee.entree, nom=True))
    entrees.sort(key=lambda e: (-e.taille, e.ref))
    if len({e.ref for e in entrees}) != len(entrees):
        raise _incoherent()
    section = replace(
        vide,
        omis=omis,
        omis_minimum=not repertoire.enfants_complet,
        omis_projection=len(entrees),
        entree=repertoire,
        entrees=(),
    )
    return _Brouillon(section, projeteur.nom(composants), tuple(entrees))


@dataclass
class _Construction:
    """Le rapport en construction : chaque ajout est mesure sur le rapport entier, et
    retenu seulement s'il tient. Les compteurs `omis_*` partent de leur maximum et ne
    font que descendre : un ajout retenu ne peut pas allonger un compteur."""

    releve: str
    sections: list[Section]
    omis_sections: int
    noms_omis: int

    def rapport(self, sections: list[Section], omis: int, noms: int) -> Rapport:
        return Rapport(VERSION, self.releve, tuple(sections), omis, noms)

    def essayer(self, sections: list[Section], omis: int, noms: int) -> bool:
        if mesurer(self.rapport(sections, omis, noms)) > RAPPORT_MAX:
            return False
        self.sections, self.omis_sections, self.noms_omis = sections, omis, noms
        return True


def _construire(releve: str, brouillons: list[_Brouillon], total: int) -> Rapport:
    """Sections dans l'ordre tant qu'elles tiennent ; puis les noms des cibles, dans
    l'ordre des sections ; puis les entrees de `lister`, rang par rang d'une section
    a l'autre, chaque section s'arretant a sa premiere entree qui ne tient pas."""
    noms = sum(b.nom is not None for b in brouillons)
    construction = _Construction(releve, [], total, noms)
    retenus: list[_Brouillon] = []
    for brouillon in brouillons:
        sections = [*construction.sections, brouillon.section]
        if not construction.essayer(sections, construction.omis_sections - 1, noms):
            break
        retenus.append(brouillon)
    noms = sum(b.nom is not None for b in retenus)
    construction.noms_omis = noms
    for indice, brouillon in enumerate(retenus):
        if brouillon.nom is None:
            continue
        section = construction.sections[indice]
        entree = replace(section.entree, nom=brouillon.nom)
        sections = list(construction.sections)
        sections[indice] = replace(section, entree=entree)
        construction.essayer(
            sections, construction.omis_sections, construction.noms_omis - 1
        )
    ouvertes = [i for i, b in enumerate(retenus) if b.entrees]
    rang = 0
    while ouvertes:
        for indice in list(ouvertes):
            brouillon = retenus[indice]
            section = construction.sections[indice]
            sections = list(construction.sections)
            sections[indice] = replace(
                section,
                entrees=(*section.entrees, brouillon.entrees[rang]),
                omis_projection=section.omis_projection - 1,
            )
            fini = rang + 1 == len(brouillon.entrees)
            if not construction.essayer(
                sections, construction.omis_sections, construction.noms_omis
            ):
                fini = True
            if fini:
                ouvertes.remove(indice)
        rang += 1
    return construction.rapport(
        construction.sections, construction.omis_sections, construction.noms_omis
    )


def projeter(
    executions: Sequence[Execution],
    *,
    cle: Cle,
    approuves: NomsApprouves,
    releve: datetime,
) -> Projection:
    """Le rapport d'un releve : une section par `Execution`, dans l'ordre, au plus
    `SECTIONS_MAX` examinees ; `releve`, l'instant du releve (horloge de l'appelant),
    en UTC a la seconde.

    Leve `TypeError` (argument mal type), `ValueError` (`releve` sans fuseau ou hors
    `HORODATAGE_UTC`, ou `executions` vide : un releve sans requete n'est pas un
    rapport « rien a signaler »), `RapportImpossible` (collision de reference, entier hors
    borne, resultat incoherent, defense finale). Ne leve jamais en laissant passer un
    nom ou la cle dans un message, ni dans les variables locales d'un cadre de la
    trace (docstring du module).
    """
    try:
        return _projeter(executions, cle, approuves, releve)
    except RapportImpossible as erreur:
        refus = RapportImpossible(erreur.motif, erreur.regle, erreur.chemin)
    except (TypeError, ValueError) as erreur:
        if type(erreur) not in (TypeError, ValueError):
            raise
        refus = type(erreur)(*erreur.args)
    del executions, cle, approuves, releve
    raise refus


def _projeter(
    executions: Sequence[Execution],
    cle: Cle,
    approuves: NomsApprouves,
    releve: datetime,
) -> Projection:
    t = type(executions)
    if not (t is tuple or t is list) or not all(
        type(e) is Execution for e in executions
    ):
        raise TypeError("executions : une sequence d'Execution attendue")
    if type(cle) is not Cle:
        raise TypeError("cle : une Cle attendue")
    if type(approuves) is not NomsApprouves:
        raise TypeError("approuves : des NomsApprouves attendus")
    horodatage = _horodatage(releve)
    if not executions:
        raise ValueError("executions : au moins une Execution attendue")
    if len(executions) > COMPTE_MAX:
        raise RapportImpossible(MotifImpossible.HORS_BORNE)
    projeteur = _Projeteur(cle, approuves)
    brouillons = [_section(projeteur, e) for e in executions[:SECTIONS_MAX]]
    rapport = _construire(horodatage, brouillons, len(executions))
    texte = serialiser(rapport)
    if longueur_echappee(texte) > RAPPORT_MAX:
        raise RapportImpossible(MotifImpossible.DEPASSEMENT)
    try:
        relu = decoder_rapport(texte)
    except RapportRejete as refus:
        raise RapportImpossible(
            MotifImpossible.INCOHERENT, refus.regle, refus.chemin
        ) from None
    if relu != rapport:
        raise _incoherent()
    noms = {s.cible: projeteur.chemins[s.cible] for s in rapport.sections}
    for section in rapport.sections:
        for entree in section.entrees or ():
            noms[entree.ref] = projeteur.chemins[entree.ref]
    return Projection(rapport, MappingProxyType(noms))


# --- Decodage -------------------------------------------------------------------


def _conforme(grammaire: Grammaire, valeur: object) -> bool:
    return (
        type(valeur) is str
        and grammaire.motif.fullmatch(valeur) is not None
        and (grammaire.cle is None or grammaire.cle(valeur))
    )


def _rejet(regle: RegleRapport, chemin: str) -> RapportRejete:
    return RapportRejete(regle, chemin)


def _objet(valeur: object, champs: frozenset[str], chemin: str) -> dict:
    if type(valeur) is not dict:
        raise _rejet(RegleRapport.TYPE, chemin)
    if valeur.keys() != champs:
        raise _rejet(RegleRapport.CHAMPS, chemin)
    return valeur


def _entier(valeur: object, minimum: int, maximum: int, chemin: str) -> int:
    if type(valeur) is not int:
        raise _rejet(RegleRapport.TYPE, chemin)
    if not minimum <= valeur <= maximum:
        raise _rejet(RegleRapport.VALEUR, chemin)
    return valeur


def _booleen(valeur: object, chemin: str, nul: bool = False) -> bool | None:
    if nul and valeur is None:
        return None
    if type(valeur) is not bool:
        raise _rejet(RegleRapport.TYPE, chemin)
    return valeur


def _nul_ou_entier(valeur: object, maximum: int, chemin: str) -> int | None:
    return None if valeur is None else _entier(valeur, 0, maximum, chemin)


def _texte(valeur: object, chemin: str) -> str:
    if type(valeur) is not str:
        raise _rejet(RegleRapport.TYPE, chemin)
    return valeur


def _valeur[E: StrEnum](
    enumeration: type[E], admis: object, valeur: str, chemin: str
) -> E:
    if valeur not in admis:
        raise _rejet(RegleRapport.VALEUR, chemin)
    return enumeration(valeur)


def _lire_entree(valeur: object, chemin: str) -> EntreeRapport:
    donnees = _objet(valeur, CHAMPS_ENTREE, chemin)
    ref = _texte(donnees["ref"], f"{chemin}.ref")
    if not _conforme(REFERENCE_INFRA, ref):
        raise _rejet(RegleRapport.VALEUR, f"{chemin}.ref")
    type_ = _texte(donnees["type"], f"{chemin}.type")
    nom = donnees["nom"]
    if nom is not None:
        nom = _texte(nom, f"{chemin}.nom")
        if not texte_admis(nom, NOM_AFFICHE_MAX):
            raise _rejet(RegleRapport.VALEUR, f"{chemin}.nom")
    return EntreeRapport(
        ref=ref,
        type=_valeur(TypeEntree, set(TypeEntree), type_, f"{chemin}.type"),
        taille=_entier(donnees["taille"], SIGNE64_MIN, SIGNE64_MAX, f"{chemin}.taille"),
        mtime=_entier(donnees["mtime"], SIGNE64_MIN, SIGNE64_MAX, f"{chemin}.mtime"),
        uid=_entier(donnees["uid"], 0, IDENTIFIANT_MAX, f"{chemin}.uid"),
        gid=_entier(donnees["gid"], 0, IDENTIFIANT_MAX, f"{chemin}.gid"),
        autre_montage=_booleen(donnees["autre_montage"], f"{chemin}.autre_montage"),
        enfants=_nul_ou_entier(donnees["enfants"], COMPTE_MAX, f"{chemin}.enfants"),
        enfants_complet=_booleen(
            donnees["enfants_complet"], f"{chemin}.enfants_complet", nul=True
        ),
        nom=nom,
    )


def _lire_du(valeur: object, chemin: str) -> SommeDu:
    donnees = _objet(valeur, CHAMPS_DU, chemin)
    sommes = {
        c: _entier(donnees[c], -SOMME_MAX, SOMME_MAX, f"{chemin}.{c}")
        for c in ("taille_apparente", "taille_disque")
    }
    comptes = {
        c: _entier(donnees[c], 0, COMPTE_MAX, f"{chemin}.{c}")
        for c in CHAMPS_DU - sommes.keys()
    }
    return SommeDu(**sommes, **comptes)


def _lire_causes(valeur: object, chemin: str) -> frozenset[CauseTroncature]:
    if type(valeur) is not list:
        raise _rejet(RegleRapport.TYPE, chemin)
    for indice, cause in enumerate(valeur):
        _valeur(
            CauseTroncature,
            set(CauseTroncature),
            _texte(cause, f"{chemin}[{indice}]"),
            f"{chemin}[{indice}]",
        )
    if any(a >= b for a, b in pairwise(valeur)):
        raise _rejet(RegleRapport.LISTE, chemin)
    return frozenset(CauseTroncature(c) for c in valeur)


def _lire_erreurs(valeur: object, chemin: str) -> Mapping[CategorieErreur, int]:
    if type(valeur) is not dict:
        raise _rejet(RegleRapport.TYPE, chemin)
    erreurs = {}
    for categorie, nombre in valeur.items():
        sous_chemin = f"{chemin}.{categorie}"
        if categorie not in CATEGORIES_RAPPORTEES:
            # La categorie inconnue n'entre pas dans le chemin : texte du rapport lu.
            raise _rejet(RegleRapport.VALEUR, chemin)
        erreurs[CategorieErreur(categorie)] = _entier(
            nombre, 1, COMPTE_MAX, sous_chemin
        )
    return MappingProxyType(erreurs)


def _lire_section(valeur: object, chemin: str) -> Section:
    d = _objet(valeur, CHAMPS_SECTION, chemin)
    operation = _texte(d["operation"], f"{chemin}.operation")
    racine = _texte(d["racine"], f"{chemin}.racine")
    if not _conforme(IDENTIFIANT_RACINE, racine):
        raise _rejet(RegleRapport.VALEUR, f"{chemin}.racine")
    cible = _texte(d["cible"], f"{chemin}.cible")
    if not _conforme(REFERENCE_INFRA, cible):
        raise _rejet(RegleRapport.VALEUR, f"{chemin}.cible")
    refus = d["refus"]
    if refus is not None:
        texte = _texte(refus, f"{chemin}.refus")
        refus = _valeur(Refus, REFUS_RAPPORTES, texte, f"{chemin}.refus")
    categorie = d["categorie"]
    if categorie is not None:
        texte = _texte(categorie, f"{chemin}.categorie")
        categorie = _valeur(
            CategorieErreur, CATEGORIES_RAPPORTEES, texte, f"{chemin}.categorie"
        )
    entrees = d["entrees"]
    if entrees is not None:
        if type(entrees) is not list:
            raise _rejet(RegleRapport.TYPE, f"{chemin}.entrees")
        entrees = tuple(
            _lire_entree(e, f"{chemin}.entrees[{i}]") for i, e in enumerate(entrees)
        )
    return Section(
        operation=_valeur(
            OperationA0, set(OperationA0), operation, f"{chemin}.operation"
        ),
        racine=racine,
        cible=cible,
        refus=refus,
        categorie=categorie,
        causes=_lire_causes(d["causes"], f"{chemin}.causes"),
        erreurs=_lire_erreurs(d["erreurs"], f"{chemin}.erreurs"),
        omis=_nul_ou_entier(d["omis"], COMPTE_MAX, f"{chemin}.omis"),
        omis_minimum=_booleen(d["omis_minimum"], f"{chemin}.omis_minimum", nul=True),
        omis_projection=_entier(
            d["omis_projection"], 0, COMPTE_MAX, f"{chemin}.omis_projection"
        ),
        entree=(
            None
            if d["entree"] is None
            else _lire_entree(d["entree"], f"{chemin}.entree")
        ),
        entrees=entrees,
        du=None if d["du"] is None else _lire_du(d["du"], f"{chemin}.du"),
    )


def _forme_admise(section: Section) -> bool:
    """La forme de `section` non refusee selon son operation (`Section`)."""
    entree = section.entree is not None
    liste = section.entrees is not None
    du = section.du is not None
    omis = section.omis is not None
    if section.operation is OperationA0.LISTER:
        return entree and liste and not du and omis and section.omis_minimum is not None
    sans_projection = section.omis_projection == 0
    if section.operation is OperationA0.STAT:
        return (
            entree
            and not liste
            and not du
            and not omis
            and section.omis_minimum is None
            and sans_projection
        )
    return (
        not entree
        and not liste
        and du
        and omis
        and section.omis_minimum is False
        and sans_projection
    )


def _verifier_entree(entree: EntreeRapport, chemin: str) -> None:
    sans_enfants = entree.type is not TypeEntree.REPERTOIRE or entree.autre_montage
    if (entree.enfants is None) != (entree.enfants_complet is None) or (
        entree.enfants is None
    ) != sans_enfants:
        raise _rejet(RegleRapport.ENFANTS, chemin)


def _verifier_section(section: Section, chemin: str) -> None:
    """Coherences d'une section, dans l'ordre de `RegleRapport`."""
    if (section.categorie is not None) != (section.refus is Refus.CIBLE_INACCESSIBLE):
        raise _rejet(RegleRapport.REFUS_CATEGORIE, chemin)
    if section.refus is not None:
        if (
            section.causes
            or section.erreurs
            or section.omis is not None
            or section.omis_minimum is not None
            or section.omis_projection != 0
            or section.entree is not None
            or section.entrees is not None
            or section.du is not None
        ):
            raise _rejet(RegleRapport.REFUS_AVEC_RESULTAT, chemin)
        return
    if not _forme_admise(section):
        raise _rejet(RegleRapport.FORME_OPERATION, chemin)
    causes = section.causes
    if bool(section.erreurs) != (CauseTroncature.ERREUR in causes):
        raise _rejet(RegleRapport.ERREURS_SANS_CAUSE, chemin)
    if CauseTroncature.NON_REVERIFIE in causes:
        if CauseTroncature.MODIFIE in causes:
            raise _rejet(RegleRapport.MODIFIE_NON_REVERIFIE, chemin)
        if CauseTroncature.ECHEANCE in causes:
            raise _rejet(RegleRapport.ECHEANCE_NON_REVERIFIE, chemin)
    entrees = section.entrees or ()
    if section.entree is not None:
        _verifier_entree(section.entree, f"{chemin}.entree")
    for indice, entree in enumerate(entrees):
        _verifier_entree(entree, f"{chemin}.entrees[{indice}]")
    if section.entree is not None and section.entree.ref != section.cible:
        raise _rejet(RegleRapport.ENTREE_CIBLE, chemin)
    if section.operation is not OperationA0.LISTER:
        return
    repertoire = section.entree
    if repertoire.type is not TypeEntree.REPERTOIRE or repertoire.autre_montage:
        raise _rejet(RegleRapport.ENTREE_CIBLE, chemin)
    if section.omis_minimum != (not repertoire.enfants_complet):
        raise _rejet(RegleRapport.OMIS_MINIMUM, chemin)
    if repertoire.enfants != len(entrees) + section.omis_projection + section.omis:
        raise _rejet(RegleRapport.DECOMPTE, chemin)
    cles = [(-e.taille, e.ref) for e in entrees]
    if any(a >= b for a, b in pairwise(cles)):
        raise _rejet(RegleRapport.ORDRE_ENTREES, chemin)
    references = {e.ref for e in entrees}
    if len(references) != len(entrees) or section.cible in references:
        raise _rejet(RegleRapport.REFERENCES, chemin)


def decoder_rapport(brut: str | bytes) -> Rapport:
    """Le `Rapport` que porte `brut`, ou `RapportRejete`.

    Regles dans l'ordre : `ILLISIBLE` (`decoder_strict`, au plus `RAPPORT_MAX`
    caracteres ou octets), `TAILLE` (longueur echappee), schema ferme (`TYPE`,
    `CHAMPS`, `VALEUR`, `LISTE`, en ordre de document : enveloppe puis sections),
    coherences section par section (`REFUS_CATEGORIE` ... `REFERENCES`), puis
    `NON_CANONIQUE` : `brut` doit etre exactement `serialiser` du rapport lu. La
    `RapportRejete` levee est neuve, sans `__context__`, et sa trace s'arrete a ce
    cadre, qui ne garde plus `brut` (docstring du module).
    """
    try:
        return _decoder_rapport(brut)
    except RapportRejete as rejet:
        refus = RapportRejete(rejet.regle, rejet.chemin)
    del brut
    raise refus


def _decoder_rapport(brut: str | bytes) -> Rapport:
    donnees = None
    illisible = False
    try:
        donnees = decoder_strict(brut, RAPPORT_MAX)
    except SortieRejetee:
        illisible = True
    if illisible:
        raise _rejet(RegleRapport.ILLISIBLE, "$")
    texte = brut.decode("utf-8") if type(brut) is bytes else brut
    if longueur_echappee(texte) > RAPPORT_MAX:
        raise _rejet(RegleRapport.TAILLE, "$")
    d = _objet(donnees, CHAMPS_RAPPORT, "$")
    _entier(d["version"], VERSION, VERSION, "$.version")
    releve = _texte(d["releve"], "$.releve")
    if not _conforme(HORODATAGE_UTC, releve):
        raise _rejet(RegleRapport.VALEUR, "$.releve")
    sections = d["sections"]
    if type(sections) is not list:
        raise _rejet(RegleRapport.TYPE, "$.sections")
    if len(sections) > SECTIONS_MAX:
        raise _rejet(RegleRapport.LISTE, "$.sections")
    rapport = Rapport(
        version=VERSION,
        releve=releve,
        sections=tuple(
            _lire_section(s, f"$.sections[{i}]") for i, s in enumerate(sections)
        ),
        omis_sections=_entier(d["omis_sections"], 0, COMPTE_MAX, "$.omis_sections"),
        noms_omis=_entier(d["noms_omis"], 0, SECTIONS_MAX, "$.noms_omis"),
    )
    for indice, section in enumerate(rapport.sections):
        _verifier_section(section, f"$.sections[{indice}]")
    if serialiser(rapport) != texte:
        raise _rejet(RegleRapport.NON_CANONIQUE, "$")
    return rapport


garde_budget()
