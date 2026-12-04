"""Journal de l'executant : une ligne par releve, en ajout seul et chaine (I-1c).

Fichier `FICHIER`, dans un repertoire a lui, au compte de l'executant (INV-3) ;
distinct du journal des decisions (`journal`), dont il reprend la mecanique sans ses
lignes : `journal.Entree` est taillee pour les crochets, et une seconde forme de ligne
dans le meme fichier casserait sa verification monotone des versions. Ne sont
importes de `journal` que des noms publics ; l'ouverture privee et la sequence
d'ecriture sont reproduites (`_ouvrir_prive`, `_ouvrir`, `ecrire`), comme
`executant_magasin_noms` reproduit `magasin._lier_sortie` (precedent P-1, registre
I-1b2).

Une ligne JSON ASCII, cles en ordre fixe, `prec` en dernier, au plus `LIGNE_MAX`
octets saut de ligne compris : `garde_ligne` le prouve a l'import sur le pire cas.
Deux types (`TypeLigne`) : `releve`, une seule par execution d'un releve, ecrite
avant toute publication ; `refus_depart`, quand le releve n'a pas lieu (INV-5,
cadrage I-1c §4). Aucune valeur sans grammaire (INV-9) : des enumerations, des
identifiants de racine (fichier root), des references de cible (`REFERENCE_INFRA`),
des empreintes sha256 et des compteurs bornes. Jamais un nom, ses octets ou son
hexadecimal, un chemin, le `chemin` d'une `SortieRejetee`, un texte d'exception, la
cle ou un derive autre que les references, une taille, une date ou un proprietaire
d'entree. Le flux d'erreur de `sophia-noms --approuver` porte des noms (PA1-1) : il
n'a aucune place ici.

`resumer` lit une `Execution`, qui porte les noms tiers de la cible et des entrees
listees : comme `executant_rapport.projeter`, il refait hors de son `except` toute
`TypeError`/`ValueError` exacte de `_resumer`, apres `del` de ses parametres, et la
trace consignee avec `capture_locals` s'arrete a son cadre (mecanisme A1, registre
I-1b1, mesure du 2026-12-01, Python 3.14.10 ; refaite le 2026-12-03 sur cinq refus
de `resumer` et `ligne_releve` : aucun cadre de `src/sophia` ne garde le nom).
`ligne_releve` fait de meme pour le rapport et les octets du fichier root. La cle
n'entre jamais dans ce module.

`ecrire` et `controler` prennent le verrou exclusif en essais `LOCK_NB` espaces de
`_PAS_VERROU_S`, jusqu'a l'echeance du releve et au plus `ATTENTE_VERROU_MAX` :
l'attente est bornee, au contraire de `journal.ecrire`. Des ecrivains qui se passent
le verrou sans trou affameraient ces essais (dit par `journal._verrouiller_partage`
et le registre SL4b1b2a, non mesure ici) : en I-1, le minuteur est le seul
ecrivain (cadrage I-1c §5).

Chaine, ajout seul et residus : ceux de `journal` (docstring de `journal`), plus un
propre a ce journal, local au zvol de la VM (decision Q-C) : un retour arriere du
zvol coupe la fin du fichier sans casser la chaine. Le tirage par le NAS (I-1f) doit
exiger que chaque copie prolonge la precedente octet pour octet.
"""

import fcntl
import hashlib
import io
import json
import math
import os
import re
import stat
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from sophia.executant_magasin_noms import CodeMagasinNoms
from sophia.executant_parcours import (
    CauseTroncature,
    ResultatDu,
    ResultatListe,
    ResultatStat,
)
from sophia.executant_rapport import (
    CATEGORIES_RAPPORTEES,
    COMPTE_MAX,
    SECTIONS_MAX,
    Execution,
    Rapport,
    serialiser,
)
from sophia.executant_reference import REFERENCE_INFRA, REFERENCE_OCTETS
from sophia.executant_requete import (
    IDENTIFIANT_RACINE,
    REFUS_FATAL,
    CategorieErreur,
    OperationA0,
    Refus,
    Requete,
    RequeteRefusee,
)
from sophia.journal import (
    FS_APPEND_FL,
    LIGNE_MAX,
    PREC_INITIAL,
    JournalAltere,
    JournalIndisponible,
    LireAttributs,
    horodatage_courant,
    lire_attributs_fd,
)
from sophia.sortie_lecteur import (
    HORODATAGE_UTC,
    CodeRejet,
    Grammaire,
    SortieRejetee,
    decoder_strict,
)

FICHIER = "executant.jsonl"
VERSION = 1
# Requetes resumees par ligne : les sections qu'un rapport examine. Au-dela,
# `omis_requetes`.
REQUETES_MAX = SECTIONS_MAX
# Duree d'un releve, en millisecondes : 10**7 (pres de trois heures). Choisi au
# cadrage I-1c, aucune mesure.
DUREE_MAX_MS = 10**7
# `errno` d'un refus du magasin des noms. 4095 : choisi au cadrage I-1c, au-dela de
# tout numero Linux (souvenir, non verifie).
ERRNO_MAX = 4095
# Valeur d'un champ facultatif absent. Hors de toute enumeration (`garde_ligne`).
ABSENT = "-"
# `noms.issue` d'un rangement abouti. Hors de `CodeMagasinNoms` (`garde_ligne`).
ISSUE_RANGEE = "range"
_EMPREINTE = Grammaire("empreinte", re.compile(r"[0-9a-f]{64}", re.ASCII))
# Pas des essais du verrou. Choisi, non mesure : le pas de `journal`.
_PAS_VERROU_S = 0.01
# Attente du verrou, en secondes, quelle que soit l'echeance passee : une echeance
# lointaine (`1e300`) ne la rend pas illimitee. 30 : choisi, non mesure ; un seul
# ecrivain en I-1, dont l'ecriture tient en un `write` et un `fsync`.
ATTENTE_VERROU_MAX = 30.0


class TypeLigne(StrEnum):
    RELEVE = "releve"
    # Le releve n'a pas eu lieu. A1+ y ajoutera une ligne d'intention, avant l'action.
    REFUS_DEPART = "refus_depart"


class MotifDepart(StrEnum):
    """Pourquoi un releve n'a pas eu lieu. I-1d peut en ajouter, par nouvelle
    `VERSION`."""

    FICHIER_RACINES = "fichier_racines"
    CLE = "cle"
    LOCALE = "locale"
    RACINE = "racine"
    DISJONCTION = "disjonction"
    MAGASIN = "magasin"


class CauseIndisponible(StrEnum):
    """Cause d'un `JournalIndisponible`, dans son message fixe :
    `journal de l'executant <etat> (<cause>)`, ou `(<cause>, errno <n>)` quand une
    `OSError` porte un `errno` entier de 0 a `ERRNO_MAX`. Etat `inaccessible` pour
    les causes d'ouverture (`CAUSES_INACCESSIBLE`), `non ecrit` pour les autres ;
    `journal de l'executant occupe`, sans cause, si le verrou n'est pas pris a temps.
    """

    # Ouverture du repertoire ou du fichier en echec (`OSError`).
    OUVERTURE = "ouverture"
    # Repertoire a un autre compte, ou ouvert aux tiers.
    REPERTOIRE = "repertoire"
    # Pas un fichier regulier, a ce compte, en 0600, a un seul lien.
    FICHIER = "fichier"
    # `lire_attributs` en echec (`OSError` ou `ValueError`).
    ATTRIBUTS = "attributs"
    # Fichier sans l'attribut append-only.
    APPEND = "append"
    # `flock` ou l'horloge en echec (`OSError`, ou `ValueError` de l'horloge).
    VERROU = "verrou"
    # Taille ou queue illisible (`fstat`, `pread`).
    LECTURE = "lecture"
    # Derniere ligne tronquee, trop longue ou non conforme : refusee jusqu'a
    # reparation par root (EXPLOITATION §3.16).
    QUEUE = "queue"
    # Ligne a ecrire de plus de `LIGNE_MAX` octets (exclu par `garde_ligne`).
    LIGNE = "ligne"
    # `write` en echec.
    ECRITURE = "ecriture"
    # `write` court : la queue est desormais non conforme.
    PARTIELLE = "partielle"
    # `fsync` en echec : la ligne est ecrite, sans garantie qu'elle dure.
    FSYNC = "fsync"
    # `close` en echec, apres tout le reste : la ligne peut etre ecrite.
    FERMETURE = "fermeture"


CAUSES_INACCESSIBLE = frozenset(
    {
        CauseIndisponible.OUVERTURE,
        CauseIndisponible.REPERTOIRE,
        CauseIndisponible.FICHIER,
        CauseIndisponible.ATTRIBUTS,
        CauseIndisponible.APPEND,
    }
)


def _conforme(grammaire: Grammaire, valeur: object) -> bool:
    return (
        type(valeur) is str
        and grammaire.motif.fullmatch(valeur) is not None
        and (grammaire.cle is None or grammaire.cle(valeur))
    )


def _compte(valeur: object, maximum: int = COMPTE_MAX) -> bool:
    return type(valeur) is int and 0 <= valeur <= maximum


def _membre(valeur: object, enumeration: type[StrEnum]) -> bool:
    return type(valeur) is enumeration


@dataclass(frozen=True)
class ResumeRequete:
    """Une requete d'un releve et son issue, sans rien de l'arbre lu.

    `cible` : reference de la cible (`REFERENCE_INFRA`) ou `None`. `erreurs` : total
    des echecs comptes par categorie. `rendues` : entrees decrites une a une par
    `executer` (`lister` : ses entrees ; `stat` : 1 ; `du` : 0, une somme). Refusee
    (`refus` non nul) : `categorie` pour `cible_inaccessible` seul, `rejet` pour
    `illisible` seul (facultatif), et rien d'autre (causes vides, compteurs a 0).
    `TypeError` (type) ou `ValueError` (valeur), messages fixes.
    """

    operation: OperationA0
    racine: str
    cible: str | None
    refus: Refus | None
    categorie: CategorieErreur | None
    rejet: CodeRejet | None
    causes: frozenset[CauseTroncature]
    erreurs: int
    rendues: int
    omis: int

    def __post_init__(self) -> None:
        if (
            not _membre(self.operation, OperationA0)
            or type(self.racine) is not str
            or (self.cible is not None and type(self.cible) is not str)
            or (self.refus is not None and not _membre(self.refus, Refus))
            or (
                self.categorie is not None
                and not _membre(self.categorie, CategorieErreur)
            )
            or (self.rejet is not None and not _membre(self.rejet, CodeRejet))
            or type(self.causes) is not frozenset
            or not all(_membre(c, CauseTroncature) for c in self.causes)
        ):
            raise TypeError("resume de requete : champ mal type")
        if (
            not _conforme(IDENTIFIANT_RACINE, self.racine)
            or (self.cible is not None and not _conforme(REFERENCE_INFRA, self.cible))
            or not all(_compte(n) for n in (self.erreurs, self.rendues, self.omis))
        ):
            raise ValueError("resume de requete : valeur hors grammaire")
        if self.refus is None:
            coherent = self.categorie is None and self.rejet is None
        else:
            coherent = (
                not self.causes
                and self.erreurs == self.rendues == self.omis == 0
                and (self.refus is Refus.CIBLE_INACCESSIBLE)
                == (self.categorie is not None)
                and self.categorie not in REFUS_FATAL
                and (self.rejet is None or self.refus is Refus.ILLISIBLE)
            )
        if not coherent:
            raise ValueError("resume de requete : champs incoherents")


@dataclass(frozen=True)
class ResumeNoms:
    """Le rangement des noms du releve (`executant_magasin_noms.ranger_noms`).

    `issue` : `None` pour un rangement abouti (`ISSUE_RANGEE` au journal), sinon le
    `code` du `MagasinNomsRefuse` ; `errno` son numero, `None` sans `OSError` (et
    toujours pour un rangement abouti) ; jamais son message. `refs` : references a
    ranger (`len(projection.noms)`) ; `nouvelles` : celles de ce releve absentes des
    anterieurs (`nouvelles`), au plus `refs`.
    """

    issue: CodeMagasinNoms | None
    errno: int | None
    refs: int
    nouvelles: int

    def __post_init__(self) -> None:
        if (
            (self.issue is not None and not _membre(self.issue, CodeMagasinNoms))
            or (self.errno is not None and type(self.errno) is not int)
            or type(self.refs) is not int
            or type(self.nouvelles) is not int
        ):
            raise TypeError("resume des noms : champ mal type")
        if (
            (self.errno is not None and not _compte(self.errno, ERRNO_MAX))
            or (self.issue is None and self.errno is not None)
            or not _compte(self.refs)
            or not _compte(self.nouvelles, self.refs)
        ):
            raise ValueError("resume des noms : valeur hors grammaire")


@dataclass(frozen=True)
class LigneReleve:
    """Ce qu'un releve a fait, prete AVANT publication : elle prouve que le releve
    est pret, pas qu'il a ete publie ni recu (cadrage I-1c §4).

    `horodatage` : `rapport.releve` ; `racines_conf` : sha256 des octets du fichier
    root ; `rapport` : sha256 du rapport serialise (`ligne_releve`). 1 a
    `REQUETES_MAX` requetes ; `omis_requetes` celles d'au-dela.
    """

    horodatage: str
    racines_conf: str
    rapport: str
    duree_ms: int
    requetes: tuple[ResumeRequete, ...]
    omis_requetes: int
    noms: ResumeNoms

    def __post_init__(self) -> None:
        if (
            type(self.requetes) is not tuple
            or not all(type(r) is ResumeRequete for r in self.requetes)
            or type(self.noms) is not ResumeNoms
        ):
            raise TypeError("ligne de releve : champ mal type")
        if (
            not _conforme(HORODATAGE_UTC, self.horodatage)
            or not _conforme(_EMPREINTE, self.racines_conf)
            or not _conforme(_EMPREINTE, self.rapport)
            or not _compte(self.duree_ms, DUREE_MAX_MS)
            or not 1 <= len(self.requetes) <= REQUETES_MAX
            or not _compte(self.omis_requetes)
        ):
            raise ValueError("ligne de releve : valeur hors grammaire")


@dataclass(frozen=True)
class LigneRefusDepart:
    """Le releve n'a pas eu lieu : `motif`, et `rejet` si le refus vient d'un
    decodage (le fichier root, par exemple). `horodatage` : l'instant du refus."""

    horodatage: str
    motif: MotifDepart
    rejet: CodeRejet | None

    def __post_init__(self) -> None:
        if not _membre(self.motif, MotifDepart) or (
            self.rejet is not None and not _membre(self.rejet, CodeRejet)
        ):
            raise TypeError("ligne de refus de depart : champ mal type")
        if not _conforme(HORODATAGE_UTC, self.horodatage):
            raise ValueError("ligne de refus de depart : valeur hors grammaire")


type Ligne = LigneReleve | LigneRefusDepart


# --- Construction ---------------------------------------------------------------


def _refaite(erreur: TypeError | ValueError) -> TypeError | ValueError:
    """Une exception neuve, de type exact et aux memes `args`, pour la lever hors de
    l'`except` : ni `__context__` ni cadres internes (mecanisme A1)."""
    return type(erreur)(*erreur.args)


def _exacte(erreur: BaseException) -> bool:
    # Par identite : `in` sur un tuple de types compare par `==`, qu'une metaclasse
    # peut redefinir (D1, registre I-1b1).
    t = type(erreur)
    return t is TypeError or t is ValueError


def resumer(execution: Execution, cible_ref: str | None) -> ResumeRequete:
    """Le resume d'une `Execution` : son operation, sa racine, `cible_ref` (la
    reference de la cible, que l'appelant tire de la cle ; `None` s'il n'en a pas),
    et son issue reduite a des enumerations et des compteurs.

    Leve `TypeError` (argument ou champ mal type) ou `ValueError` (reference hors
    `REFERENCE_INFRA`, resultat d'une autre operation que la requete, compteur hors
    borne, refus incoherent), messages fixes. Ni le message, ni les variables
    locales des cadres de la trace ne portent un nom (docstring du module) ; une
    sous-classe de `TypeError`/`ValueError`, ou toute autre exception, traverse telle
    quelle avec ses cadres.
    """
    try:
        return _resumer(execution, cible_ref)
    except (TypeError, ValueError) as erreur:
        if not _exacte(erreur):
            raise
        refus = _refaite(erreur)
    del execution, cible_ref
    raise refus


def _erreurs(erreurs: object) -> int:
    """Total de `erreurs`, validees comme `executant_rapport._causes_et_erreurs` :
    categories rapportees, chacune de 1 a `COMPTE_MAX`."""
    if type(erreurs) is not dict and type(erreurs) is not MappingProxyType:
        raise TypeError("execution : erreurs mal typees")
    total = 0
    for categorie, nombre in erreurs.items():
        if not _membre(categorie, CategorieErreur) or type(nombre) is not int:
            raise TypeError("execution : erreurs mal typees")
        if categorie not in CATEGORIES_RAPPORTEES or not 1 <= nombre <= COMPTE_MAX:
            raise ValueError("execution : erreurs hors borne")
        total += nombre
    if total > COMPTE_MAX:
        raise ValueError("execution : erreurs hors borne")
    return total


def _resumer(execution: object, cible_ref: object) -> ResumeRequete:
    if type(execution) is not Execution:
        raise TypeError("execution : une Execution attendue")
    if cible_ref is not None and not _conforme(REFERENCE_INFRA, cible_ref):
        raise ValueError("cible : une reference attendue")
    requete = execution.requete
    issue = execution.issue
    if type(requete) is not Requete:
        raise TypeError("execution : une Requete attendue")
    if type(issue) is RequeteRefusee:
        return ResumeRequete(
            requete.operation,
            requete.racine,
            cible_ref,
            issue.motif,
            issue.categorie,
            issue.rejet,
            frozenset(),
            0,
            0,
            0,
        )
    t = type(issue)
    if t is ResultatStat:
        operation, rendues, omis = OperationA0.STAT, 1, 0
    elif t is ResultatListe:
        operation, rendues, omis = OperationA0.LISTER, len(issue.entrees), issue.omis
    elif t is ResultatDu:
        operation, rendues, omis = OperationA0.DU, 0, issue.omis
    else:
        raise TypeError("execution : un resultat ou un refus attendu")
    if requete.operation is not operation:
        raise ValueError("execution : resultat d'une autre operation")
    return ResumeRequete(
        operation,
        requete.racine,
        cible_ref,
        None,
        None,
        None,
        issue.causes,
        _erreurs(issue.erreurs),
        rendues,
        omis,
    )


def ligne_releve(
    rapport: Rapport,
    racines_conf: bytes,
    duree_ms: int,
    requetes: Sequence[ResumeRequete],
    noms: ResumeNoms,
) -> LigneReleve:
    """La ligne d'un releve : horodatage et empreinte de `rapport`, empreinte des
    octets du fichier root `racines_conf`, et les `REQUETES_MAX` premiers resumes de
    `requetes` (tuple ou liste, au moins un), le reste compte dans `omis_requetes`.

    Leve `TypeError`/`ValueError` a message fixe, refaite hors de l'`except` apres
    `del` des parametres : le rapport (noms approuves) et le fichier root ne restent
    dans aucun cadre de la trace (docstring du module).
    """
    try:
        return _ligne_releve(rapport, racines_conf, duree_ms, requetes, noms)
    except (TypeError, ValueError) as erreur:
        if not _exacte(erreur):
            raise
        refus = _refaite(erreur)
    del rapport, racines_conf, duree_ms, requetes, noms
    raise refus


def _ligne_releve(
    rapport: object,
    racines_conf: object,
    duree_ms: object,
    requetes: object,
    noms: object,
) -> LigneReleve:
    if type(rapport) is not Rapport or type(racines_conf) is not bytes:
        raise TypeError("ligne de releve : un Rapport et des octets attendus")
    t = type(requetes)
    if t is not tuple and t is not list:
        raise TypeError("ligne de releve : un tuple ou une liste de resumes attendu")
    empreinte_rapport = hashlib.sha256(serialiser(rapport).encode("ascii")).hexdigest()
    return LigneReleve(
        horodatage=rapport.releve,
        racines_conf=hashlib.sha256(racines_conf).hexdigest(),
        rapport=empreinte_rapport,
        duree_ms=duree_ms,
        requetes=tuple(requetes[:REQUETES_MAX]),
        omis_requetes=max(0, len(requetes) - REQUETES_MAX),
        noms=noms,
    )


def ligne_refus_depart(
    motif: MotifDepart,
    rejet: CodeRejet | None = None,
    *,
    horodateur: Callable[[], str] = horodatage_courant,
) -> LigneRefusDepart:
    """La ligne d'un releve qui n'a pas lieu, a l'instant de `horodateur`."""
    return LigneRefusDepart(horodateur(), motif, rejet)


# --- Serialisation --------------------------------------------------------------


def _absent(valeur: StrEnum | None) -> str:
    return ABSENT if valeur is None else valeur.value


def _requete_donnees(
    operation: str,
    racine: str,
    cible: str,
    refus: str,
    categorie: str,
    rejet: str,
    causes: Iterable[str],
    erreurs: int,
    rendues: int,
    omis: int,
) -> dict[str, object]:
    return {
        "operation": operation,
        "racine": racine,
        "cible": cible,
        "refus": refus,
        "categorie": categorie,
        "rejet": rejet,
        "causes": sorted(causes),
        "erreurs": erreurs,
        "rendues": rendues,
        "omis": omis,
    }


def _noms_donnees(
    issue: str, errno: int | str, refs: int, nouvelles: int
) -> dict[str, object]:
    return {"issue": issue, "errno": errno, "refs": refs, "nouvelles": nouvelles}


def _donnees(ligne: Ligne) -> dict[str, object]:
    """Les champs de `ligne`, dans l'ordre du journal, sans `prec`."""
    if type(ligne) is LigneRefusDepart:
        return {
            "version": VERSION,
            "type": TypeLigne.REFUS_DEPART.value,
            "horodatage": ligne.horodatage,
            "motif": ligne.motif.value,
            "rejet": _absent(ligne.rejet),
        }
    noms = ligne.noms
    return {
        "version": VERSION,
        "type": TypeLigne.RELEVE.value,
        "horodatage": ligne.horodatage,
        "racines_conf": ligne.racines_conf,
        "rapport": ligne.rapport,
        "duree_ms": ligne.duree_ms,
        "requetes": [
            _requete_donnees(
                r.operation.value,
                r.racine,
                ABSENT if r.cible is None else r.cible,
                _absent(r.refus),
                _absent(r.categorie),
                _absent(r.rejet),
                (c.value for c in r.causes),
                r.erreurs,
                r.rendues,
                r.omis,
            )
            for r in ligne.requetes
        ],
        "omis_requetes": ligne.omis_requetes,
        "noms": _noms_donnees(
            ISSUE_RANGEE if noms.issue is None else noms.issue.value,
            ABSENT if noms.errno is None else noms.errno,
            noms.refs,
            noms.nouvelles,
        ),
    }


def _octets(donnees: Mapping[str, object], prec: str) -> bytes:
    """La ligne : JSON ASCII sans espace, cles dans l'ordre de `donnees`, puis
    `prec`, puis le saut de ligne."""
    texte = json.dumps(
        {**donnees, "prec": prec},
        ensure_ascii=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return texte.encode("ascii") + b"\n"


def _plus_long(enumeration: Iterable[str]) -> str:
    return max(enumeration, key=len)


def _longueur_pire_cas() -> int:
    """Longueur de la plus longue ligne possible : `REQUETES_MAX` requetes a la
    racine de 64 caracteres, aux plus longues valeurs de chaque enumeration, toutes
    les causes et tous les compteurs au maximum, meme ceux qu'une ligne coherente
    n'a pas ensemble ; et la plus longue ligne `refus_depart`."""
    requete = _requete_donnees(
        _plus_long(OperationA0),
        "a" * 64,
        "0" * (2 * REFERENCE_OCTETS),
        _plus_long(Refus),
        _plus_long(CategorieErreur),
        _plus_long(CodeRejet),
        (c.value for c in CauseTroncature),
        COMPTE_MAX,
        COMPTE_MAX,
        COMPTE_MAX,
    )
    releve = {
        "version": VERSION,
        "type": TypeLigne.RELEVE.value,
        "horodatage": "0001-01-01T00:00:00Z",
        "racines_conf": "0" * 64,
        "rapport": "0" * 64,
        "duree_ms": DUREE_MAX_MS,
        "requetes": [requete] * REQUETES_MAX,
        "omis_requetes": COMPTE_MAX,
        "noms": _noms_donnees(
            _plus_long([ISSUE_RANGEE, *CodeMagasinNoms]),
            ERRNO_MAX,
            COMPTE_MAX,
            COMPTE_MAX,
        ),
    }
    refus = {
        "version": VERSION,
        "type": TypeLigne.REFUS_DEPART.value,
        "horodatage": "0001-01-01T00:00:00Z",
        "motif": _plus_long(MotifDepart),
        "rejet": _plus_long(CodeRejet),
    }
    return max(len(_octets(d, PREC_INITIAL)) for d in (releve, refus))


def garde_ligne() -> int:
    """Longueur de la plus longue ligne possible, saut de ligne compris ; leve
    `AssertionError` si elle depasse `LIGNE_MAX`, ou si `ABSENT` ou `ISSUE_RANGEE`
    est aussi une valeur d'enumeration qu'il remplace. Appelee a l'import : une
    enumeration plus longue ou une borne plus grande casse l'import."""
    for enumeration in (Refus, CategorieErreur, CodeRejet, CodeMagasinNoms):
        if ABSENT in {e.value for e in enumeration}:
            raise AssertionError("journal de l'executant : marqueur d'absence ambigu")
    if ISSUE_RANGEE in {c.value for c in CodeMagasinNoms}:
        raise AssertionError("journal de l'executant : issue de rangement ambigue")
    longueur = _longueur_pire_cas()
    if longueur > LIGNE_MAX:
        raise AssertionError("journal de l'executant : ligne pire cas trop longue")
    return longueur


# --- Relecture ------------------------------------------------------------------

_CLES_RELEVE = (
    "version",
    "type",
    "horodatage",
    "racines_conf",
    "rapport",
    "duree_ms",
    "requetes",
    "omis_requetes",
    "noms",
    "prec",
)
_CLES_REFUS = ("version", "type", "horodatage", "motif", "rejet", "prec")
_CLES_REQUETE = (
    "operation",
    "racine",
    "cible",
    "refus",
    "categorie",
    "rejet",
    "causes",
    "erreurs",
    "rendues",
    "omis",
)
_CLES_NOMS = ("issue", "errno", "refs", "nouvelles")


class _HorsSchema(Exception):
    """Ligne relue hors du schema ferme. Interne a `_relire`, et distincte des
    `TypeError`/`ValueError` : un defaut de ce module n'y passe pas pour une ligne
    alteree."""


# `args` des refus des constructeurs (`ResumeRequete`, `ResumeNoms`, `LigneReleve`,
# `LigneRefusDepart`, ci-dessus) : relus, ils disent une ligne hors grammaire. Le
# produit couvre des couples qu'aucun ne leve, sans effet. Un message change la-haut
# et pas ici : la ligne relue leve au lieu d'etre refusee (bruyant, jamais admise).
_REFUS_DE_CONSTRUCTEUR = frozenset(
    (f"{objet} : {nature}",)
    for objet in (
        "resume de requete",
        "resume des noms",
        "ligne de releve",
        "ligne de refus de depart",
    )
    for nature in ("champ mal type", "valeur hors grammaire", "champs incoherents")
)


def _cles(valeur: object, cles: tuple[str, ...]) -> dict:
    """`valeur` si c'est un objet a exactement `cles`, dans cet ordre."""
    if type(valeur) is not dict or tuple(valeur) != cles:
        raise _HorsSchema
    return valeur


def _valeur[E: StrEnum](valeur: object, enumeration: type[E]) -> E:
    """Le membre de `enumeration` de valeur `valeur` ; `_HorsSchema` sinon."""
    if type(valeur) is str:
        try:
            return enumeration(valeur)
        except ValueError:
            pass
    raise _HorsSchema


def _enum[E: StrEnum](valeur: object, enumeration: type[E]) -> E | None:
    """`None` pour `ABSENT`, sinon le membre de `enumeration` ; `_HorsSchema`."""
    return None if valeur == ABSENT else _valeur(valeur, enumeration)


def _requete_relue(valeur: object) -> ResumeRequete:
    d = _cles(valeur, _CLES_REQUETE)
    causes = d["causes"]
    if type(causes) is not list:
        raise _HorsSchema
    cible = d["cible"]
    return ResumeRequete(
        _valeur(d["operation"], OperationA0),
        d["racine"],
        None if cible == ABSENT and type(cible) is str else cible,
        _enum(d["refus"], Refus),
        _enum(d["categorie"], CategorieErreur),
        _enum(d["rejet"], CodeRejet),
        frozenset(_valeur(c, CauseTroncature) for c in causes),
        d["erreurs"],
        d["rendues"],
        d["omis"],
    )


def _ligne_relue(donnees: object) -> tuple[Ligne, str]:
    """La ligne et son `prec`, depuis le JSON decode. `_HorsSchema` hors schema, ou
    le refus d'un constructeur (`_REFUS_DE_CONSTRUCTEUR`). L'egalite des octets est
    controlee par `_relire`."""
    if type(donnees) is not dict:
        raise _HorsSchema
    if donnees.get("version") != VERSION or type(donnees.get("version")) is not int:
        raise _HorsSchema
    if donnees.get("type") == TypeLigne.REFUS_DEPART.value:
        d = _cles(donnees, _CLES_REFUS)
        ligne: Ligne = LigneRefusDepart(
            d["horodatage"],
            _valeur(d["motif"], MotifDepart),
            _enum(d["rejet"], CodeRejet),
        )
    else:
        d = _cles(donnees, _CLES_RELEVE)
        if d["type"] != TypeLigne.RELEVE.value or type(d["requetes"]) is not list:
            raise _HorsSchema
        n = _cles(d["noms"], _CLES_NOMS)
        issue = n["issue"]
        errno = n["errno"]
        ligne = LigneReleve(
            d["horodatage"],
            d["racines_conf"],
            d["rapport"],
            d["duree_ms"],
            tuple(_requete_relue(r) for r in d["requetes"]),
            d["omis_requetes"],
            ResumeNoms(
                None
                if issue == ISSUE_RANGEE and type(issue) is str
                else _valeur(issue, CodeMagasinNoms),
                None if errno == ABSENT and type(errno) is str else errno,
                n["refs"],
                n["nouvelles"],
            ),
        )
    prec = d["prec"]
    if not _conforme(_EMPREINTE, prec):
        raise _HorsSchema
    return ligne, prec


def _relire(octets: bytes) -> tuple[Ligne, str] | None:
    """La ligne `octets` (sans son saut de ligne) et son `prec`, si elle est conforme
    au schema ferme ET s'ecrit exactement ainsi ; `None` sinon. Le JSON relu est
    reserialise et compare octet pour octet : ordre des cles, espaces, echappements,
    causes triees sans doublon, tout ecart est une non-conformite.

    Toute autre exception (un defaut de ce module, une `TypeError`/`ValueError` qui
    n'est pas un refus de constructeur) traverse : elle n'est pas une ligne alteree.
    """
    try:
        donnees = decoder_strict(octets, LIGNE_MAX)
    except SortieRejetee:
        return None
    refusee = False
    try:
        ligne, prec = _ligne_relue(donnees)
    except _HorsSchema:
        refusee = True
    except (TypeError, ValueError) as erreur:
        if not (_exacte(erreur) and erreur.args in _REFUS_DE_CONSTRUCTEUR):
            raise
        refusee = True
    if refusee:
        return None
    if _octets(_donnees(ligne), prec) != octets + b"\n":
        return None
    return ligne, prec


# --- Fichier --------------------------------------------------------------------

_ECRITURE = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


class _Echec(Exception):
    """Cause d'un journal indisponible, et `errno` de l'`OSError` qui l'a faite.
    Interne : `_acceder` en tire un `JournalIndisponible` a message fixe, leve hors
    de tout `except` ; ni l'`OSError` (son `filename` est un chemin) ni ses cadres ne
    le suivent."""

    def __init__(
        self, cause: CauseIndisponible, erreur: BaseException | None = None
    ) -> None:
        super().__init__(cause)
        self.cause = cause
        self.errno = _errno(erreur)


def _errno(erreur: BaseException | None) -> int | None:
    """`errno` d'une `OSError` s'il est entier de 0 a `ERRNO_MAX` ; `None` sinon."""
    numero = erreur.errno if isinstance(erreur, OSError) else None
    return numero if _compte(numero, ERRNO_MAX) else None


def _indisponible(cause: CauseIndisponible, numero: int | None) -> JournalIndisponible:
    """`JournalIndisponible` au message fixe de `cause` (`CauseIndisponible`)."""
    etat = "inaccessible" if cause in CAUSES_INACCESSIBLE else "non ecrit"
    detail = cause.value if numero is None else f"{cause.value}, errno {numero}"
    return JournalIndisponible(f"journal de l'executant {etat} ({detail})")


def _ouvrir_prive(repertoire: Path, nom: str, drapeaux: int) -> int:
    """Ouvre `nom` sous `repertoire`, et refuse ce qu'un tiers aurait pu poser.

    Forme de `journal._ouvrir_prive` (lue le 2026-12-03, journal.py:759) : repertoire
    ouvert sans suivre de lien, fichier ouvert relativement a lui (`dir_fd`), sans
    `O_CREAT` dans `drapeaux` ; `O_NONBLOCK` : un FIFO ne bloque pas l'ouverture.
    Repertoire a ce compte, ferme aux tiers ; fichier regulier, a ce compte, en 0600,
    sans second lien dur. `OSError`, ou `_Echec` (`REPERTOIRE`, `FICHIER`),
    descripteur ferme.
    """
    dossier = os.open(repertoire, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        etat = os.fstat(dossier)
        if etat.st_uid != os.geteuid() or stat.S_IMODE(etat.st_mode) & 0o077:
            raise _Echec(CauseIndisponible.REPERTOIRE)
        descripteur = os.open(nom, drapeaux, 0o600, dir_fd=dossier)
    except BaseException:
        os.close(dossier)
        raise
    # La fermeture de `dossier` sous le `try` de `descripteur` : en echec, elle ne
    # laisse pas `descripteur` ouvert (le `finally` de `journal._ouvrir_prive` le
    # laisserait, journal.py:759).
    try:
        os.close(dossier)
        etat = os.fstat(descripteur)
        if (
            not stat.S_ISREG(etat.st_mode)
            or etat.st_uid != os.geteuid()
            or stat.S_IMODE(etat.st_mode) != 0o600
            or etat.st_nlink != 1
        ):
            raise _Echec(CauseIndisponible.FICHIER)
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


def _ouvrir(repertoire: Path, lire_attributs: LireAttributs) -> int:
    """Ouvre `FICHIER` sous `repertoire` en lecture et ajout, avec les controles de
    `_ouvrir_prive`, et exige `FS_APPEND_FL` lu sur le descripteur ouvert. `OSError`
    de l'ouverture ; `_Echec` (`ATTRIBUTS`, `APPEND`, et ceux de `_ouvrir_prive`)."""
    descripteur = _ouvrir_prive(repertoire, FICHIER, _ECRITURE)
    try:
        if not _attributs(descripteur, lire_attributs) & FS_APPEND_FL:
            raise _Echec(CauseIndisponible.APPEND)
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


def _attributs(descripteur: int, lire_attributs: LireAttributs) -> int:
    """`lire_attributs(descripteur)` ; son `OSError` ou sa `ValueError` devient
    `_Echec(ATTRIBUTS)`, levee hors de l'`except`."""
    echec = None
    try:
        return lire_attributs(descripteur)
    except (OSError, ValueError) as erreur:
        echec = _Echec(CauseIndisponible.ATTRIBUTS, erreur)
    raise echec


def _queue(descripteur: int, taille: int) -> str:
    """Empreinte de la derniere ligne, `PREC_INITIAL` pour un fichier vide.

    `_Echec(QUEUE)` si la fin n'est pas une ligne entiere et conforme : derniere
    ecriture tronquee, ligne trop longue, retouchee ou d'un autre schema ; `OSError`
    de `pread`. Forme de `journal._queue_versionnee` (journal.py:722).
    """
    if taille == 0:
        return PREC_INITIAL
    lu = min(taille, LIGNE_MAX + 1)
    queue = os.pread(descripteur, lu, taille - lu)
    if len(queue) != lu or not queue.endswith(b"\n"):
        raise _Echec(CauseIndisponible.QUEUE)
    debut = queue.rfind(b"\n", 0, len(queue) - 1)
    if debut == -1 and lu < taille:
        raise _Echec(CauseIndisponible.QUEUE)
    derniere = queue[debut + 1 : -1]
    if _relire(derniere) is None:
        raise _Echec(CauseIndisponible.QUEUE)
    return hashlib.sha256(derniere).hexdigest()


def _verrouiller(
    descripteur: int, echeance: float, horloge: Callable[[], float]
) -> bool:
    """Verrou exclusif sur `descripteur`, essaye tous les `_PAS_VERROU_S` jusqu'a
    `echeance` de `horloge`, et au plus `ATTENTE_VERROU_MAX` apres la premiere
    lecture de `horloge` ; `False` alors. Un essai a toujours lieu, meme echeance
    passee. Libere a la fermeture du descripteur (flock(2), non mesure ici)."""
    plafond = None
    while True:
        try:
            fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            return True
        maintenant = horloge()
        if plafond is None:
            plafond = maintenant + ATTENTE_VERROU_MAX
        # `min` garde `echeance` face a un plafond NaN ; `reste` est alors NaN.
        reste = min(echeance, plafond) - maintenant
        # `not reste > 0` : une horloge qui rend NaN arrete l'attente.
        if not reste > 0:
            return False
        time.sleep(min(_PAS_VERROU_S, reste))


def _exiger_echeance(echeance: object) -> float:
    """`echeance` en flottant fini ; un `int` trop grand pour un flottant est refuse
    (`float(10**400)` leve `OverflowError`, mesure le 2026-12-03, Python 3.14)."""
    if type(echeance) is not float and type(echeance) is not int:
        raise TypeError("echeance : un nombre attendu")
    instant = None
    try:
        instant = float(echeance)
    except OverflowError:
        pass
    if instant is None or not math.isfinite(instant):
        raise ValueError("echeance : un nombre fini attendu")
    return instant


def _acceder(
    repertoire: Path,
    ligne: Ligne | None,
    echeance: float,
    horloge: Callable[[], float],
    lire_attributs: LireAttributs,
) -> None:
    """Ouvre le journal, prend le verrou, relit la queue ; puis, si `ligne`, l'ecrit
    chainee en un seul `write` et `fsync`. `JournalIndisponible` a message fixe
    (`_indisponible`), leve hors de tout `except`.

    Une `OSError` prend la cause de l'etape ou elle survient (`etape`) ; une
    `ValueError` n'est attendue que de `horloge` (`VERROU`) et de `lire_attributs`
    (`_attributs`), toute autre traverse : un defaut de ce module n'est pas un journal
    indisponible. Le descripteur est ferme sur tout chemin ; un `close` en echec fait
    `FERMETURE` si rien d'autre n'a echoue, et ne masque pas une exception en vol.
    """
    cause: CauseIndisponible | None = None
    numero: int | None = None
    try:
        descripteur = _ouvrir(repertoire, lire_attributs)
    except _Echec as echec:
        cause, numero = echec.cause, echec.errno
    except OSError as erreur:
        cause, numero = CauseIndisponible.OUVERTURE, _errno(erreur)
    if cause is not None:
        raise _indisponible(cause, numero)
    occupe = False
    etape = CauseIndisponible.VERROU
    try:
        if not _verrouiller(descripteur, echeance, horloge):
            occupe = True
        else:
            etape = CauseIndisponible.LECTURE
            prec = _queue(descripteur, os.fstat(descripteur).st_size)
            if ligne is not None:
                octets = _octets(_donnees(ligne), prec)
                if len(octets) > LIGNE_MAX:
                    raise _Echec(CauseIndisponible.LIGNE)
                etape = CauseIndisponible.ECRITURE
                if os.write(descripteur, octets) != len(octets):
                    raise _Echec(CauseIndisponible.PARTIELLE)
                etape = CauseIndisponible.FSYNC
                os.fsync(descripteur)
    except _Echec as echec:
        cause, numero = echec.cause, echec.errno
    except OSError as erreur:
        cause, numero = etape, _errno(erreur)
    except ValueError:
        if etape is not CauseIndisponible.VERROU:
            raise
        cause = etape
    finally:
        # Sous Linux, `close` libere le descripteur meme en echec (close(2), non
        # mesure ici) : aucun nouvel essai.
        try:
            os.close(descripteur)
        except OSError as erreur:
            if cause is None and not occupe:
                cause, numero = CauseIndisponible.FERMETURE, _errno(erreur)
    if cause is not None:
        raise _indisponible(cause, numero)
    if occupe:
        raise JournalIndisponible("journal de l'executant occupe")


def controler(
    repertoire: Path,
    *,
    echeance: float,
    horloge: Callable[[], float] = time.monotonic,
    lire_attributs: LireAttributs = lire_attributs_fd,
) -> None:
    """Pre-controle du journal sous `repertoire`, sans rien ecrire (cadrage I-1c §4,
    etape 1) : il s'ouvre en lecture et ajout, prive, avec `FS_APPEND_FL` ; le verrou
    se prend avant `echeance` (instant de `horloge`), en au plus `ATTENTE_VERROU_MAX`
    secondes ; la derniere ligne est entiere et conforme. `JournalIndisponible`
    sinon, message fixe (`CauseIndisponible`). Ne garantit pas l'ecriture qui
    suivra : l'appelant ne publie que si `ecrire` reussit.

    `TypeError`/`ValueError` sur une `echeance` qui n'est pas un nombre fini, sans
    rien ouvrir. Ce que leve `horloge` ou `lire_attributs` hors `OSError` et
    `ValueError` traverse, descripteur ferme ; de meme un defaut de ce module.
    """
    instant = _exiger_echeance(echeance)
    _acceder(repertoire, None, instant, horloge, lire_attributs)


def ecrire(
    repertoire: Path,
    ligne: Ligne,
    *,
    echeance: float,
    horloge: Callable[[], float] = time.monotonic,
    lire_attributs: LireAttributs = lire_attributs_fd,
) -> None:
    """Ajoute `ligne` au journal de `repertoire`, chainee a la derniere ligne.

    Sequence de `journal.ecrire` : a l'ouverture, fichier prive portant l'attribut
    append-only (lu par `lire_attributs` sur le descripteur ouvert) ; puis, sous
    verrou exclusif pris avant `echeance` (instant de `horloge`) et en au plus
    `ATTENTE_VERROU_MAX` secondes, relire la queue, calculer `prec`, un seul `write`,
    `fsync`. Rien n'est cree.

    `JournalIndisponible`, message fixe (`inaccessible`, `occupe`, `non ecrit`, et la
    `CauseIndisponible`), si quoi que ce soit manque. Ce qui est alors ecrit : rien
    avant le `write` ; apres un `write` partiel (`partielle`), une queue que
    l'ecriture suivante refusera (`queue`) jusqu'a reparation par root ; apres un
    `write` entier et un `fsync` (`fsync`) ou un `close` (`fermeture`) qui echoue, la
    ligne entiere, sans garantie qu'elle dure. Toute autre exception (interruption,
    defaut de ce module) traverse telle quelle : la ligne peut alors etre ecrite.
    `TypeError` sans rien ouvrir si `ligne` n'est pas une `LigneReleve` ou une
    `LigneRefusDepart` ; `TypeError`/`ValueError` sur l'`echeance`.
    """
    if type(ligne) is not LigneReleve and type(ligne) is not LigneRefusDepart:
        raise TypeError("ligne : une LigneReleve ou une LigneRefusDepart attendue")
    instant = _exiger_echeance(echeance)
    _acceder(repertoire, ligne, instant, horloge, lire_attributs)


def _lignes_chainees(lignes: Iterable[bytes]) -> Iterator[Ligne]:
    """Les lignes de `lignes` (lues comme par `readline(LIGNE_MAX + 1)`), depuis le
    debut, chacune entiere, conforme et chainee a la precedente ; la premiere a
    `PREC_INITIAL`. `JournalAltere(numero)` sinon, `numero` depuis 1."""
    attendu = PREC_INITIAL
    for numero, ligne in enumerate(lignes, start=1):
        if len(ligne) > LIGNE_MAX or not ligne.endswith(b"\n"):
            raise JournalAltere(numero)
        relue = _relire(ligne[:-1])
        if relue is None or relue[1] != attendu:
            raise JournalAltere(numero)
        attendu = hashlib.sha256(ligne[:-1]).hexdigest()
        yield relue[0]


def verifier_chaine_executant(fichier: Path) -> int:
    """Nombre de lignes de `fichier` si la chaine tient et que chaque ligne est
    conforme au schema ferme ; `JournalAltere` sinon : `ligne` 0 pour ce qui n'est
    pas un fichier regulier (repertoire, FIFO...), `n` pour la premiere ligne fautive
    ou illisible (`OSError` en cours de lecture). `OSError` si le fichier ne s'ouvre
    pas, ou si son `fstat` ou sa fermeture echoue (cette derniere masquerait alors un
    `JournalAltere`). Une queue coupee juste apres une ligne entiere ne se voit pas
    (docstring du module).

    Le descripteur reste a ce cadre (`closefd=False`) et se ferme une fois, sur tout
    chemin : `io.FileIO` refuse un repertoire sans fermer le descripteur recu (mesure
    du 2026-12-04, Python 3.14.10), d'ou le `fstat` prealable.
    """
    numero = 0
    illisible = False
    descripteur = os.open(fichier, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise JournalAltere(0)
        brut = io.FileIO(descripteur, "rb", closefd=False)
        with io.BufferedReader(brut) as entree:
            lignes = iter(lambda: entree.readline(LIGNE_MAX + 1), b"")
            try:
                for _ in _lignes_chainees(lignes):
                    numero += 1
            except OSError:
                illisible = True
    finally:
        os.close(descripteur)
    if illisible:
        raise JournalAltere(numero + 1)
    return numero


garde_ligne()
