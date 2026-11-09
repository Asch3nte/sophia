"""Contrat de sortie du Lecteur : schema ferme et validation en echec ferme.

Le schema est un arbre de noeuds introspectable, sans noeud de texte libre : ce
qui n'est pas exprimable ici ne peut pas sortir du Lecteur. Bibliotheque standard
seulement. Le message, le code et le chemin d'une `SortieRejetee` ne viennent que
du schema, et elle n'enchaine aucune exception. Ses cadres de `__traceback__`, eux,
gardent `brut` en variable locale : consigner un rejet avec ses variables locales
restitue l'entree (mesure le 2026-11-07, `TracebackException(capture_locals=True)`).
"""

import json
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import NoReturn

# En caracteres pour un str, en octets pour des bytes.
TAILLE_MAX = 8192
MONTANT_MAX_CENTIMES = 10_000_000_000


class CodeRejet(StrEnum):
    ENTREE = "entree"
    TAILLE = "taille"
    ENCODAGE = "encodage"
    JSON = "json"
    CLE_DUPLIQUEE = "cle_dupliquee"
    NOMBRE_INTERDIT = "nombre_interdit"
    TYPE = "type"
    CHAMP_MANQUANT = "champ_manquant"
    CHAMP_INCONNU = "champ_inconnu"
    VALEUR = "valeur"
    LISTE = "liste"
    COHERENCE = "coherence"


class SortieRejetee(ValueError):
    """Sortie refusee. `code` et `chemin` ne tiennent que du vocabulaire du schema."""

    def __init__(self, code: CodeRejet, chemin: str) -> None:
        super().__init__(f"sortie rejetee : {code} ({chemin})")
        self.code = code
        self.chemin = chemin


@dataclass(frozen=True)
class Enumeration:
    valeurs: frozenset[str]


@dataclass(frozen=True)
class Grammaire:
    """Texte a grammaire verifiee : `motif` en fullmatch, puis `cle` si elle existe."""

    nom: str
    motif: re.Pattern[str]
    cle: Callable[[str], bool] | None = None


@dataclass(frozen=True)
class EntierBorne:
    minimum: int
    maximum: int


@dataclass(frozen=True)
class Booleen:
    pass


@dataclass(frozen=True)
class IdentifiantLocal:
    """Identifiant resolu contre un referentiel local fourni a la validation."""

    referentiel: str


@dataclass(frozen=True)
class ListeBornee:
    """Liste sans doublon d'au plus `maximum` valeurs."""

    element: Enumeration
    maximum: int


@dataclass(frozen=True)
class Champ:
    """Un champ, toujours present ; `nullable` l'autorise a valoir null."""

    type: Noeud
    nullable: bool = False


@dataclass(frozen=True)
class Objet:
    """Objet ferme : exactement ces champs, ni plus ni moins."""

    champs: Mapping[str, Champ]


type Noeud = (
    Enumeration
    | Grammaire
    | EntierBorne
    | Booleen
    | IdentifiantLocal
    | ListeBornee
    | Objet
)


def _ascii(motif: str) -> re.Pattern[str]:
    return re.compile(motif, re.ASCII)


def _date_reelle(valeur: str) -> bool:
    try:
        date.fromisoformat(valeur)
    except ValueError:
        return False
    return True


def _horodatage_reel(valeur: str) -> bool:
    try:
        datetime.fromisoformat(valeur)
    except ValueError:
        return False
    return True


# Seuls ces pays passent, avec leur structure exacte : un BBAN alphanumerique
# libre de 30 caracteres, dont un tiers peut calculer la cle, serait un canal de
# texte. Un IBAN d'un autre pays se rend en null.
_BBAN_PAR_PAYS = {
    "BE": _ascii(r"[0-9]{12}"),
    "NL": _ascii(r"[A-Z]{4}[0-9]{10}"),
    "LU": _ascii(r"[0-9]{3}[A-Z0-9]{13}"),
    "FR": _ascii(r"[0-9]{10}[A-Z0-9]{11}[0-9]{2}"),
    "DE": _ascii(r"[0-9]{18}"),
}


def _cle_iban(valeur: str) -> bool:
    bban = _BBAN_PAR_PAYS.get(valeur[:2])
    if bban is None or bban.fullmatch(valeur[4:]) is None:
        return False
    chiffres = "".join(str(int(signe, 36)) for signe in valeur[4:] + valeur[:4])
    return int(chiffres) % 97 == 1


def _cle_communication(valeur: str) -> bool:
    """Cle = 10 premiers chiffres modulo 97, 97 si le reste est nul.

    Suppose : norme non lue ; forme verifiee sur un seul exemple, retenu de memoire.
    """
    return int(valeur[10:]) == (int(valeur[:10]) % 97 or 97)


DATE = Grammaire("date", _ascii(r"[0-9]{4}-[0-9]{2}-[0-9]{2}"), _date_reelle)
HORODATAGE = Grammaire(
    "horodatage",
    _ascii(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T"
        r"([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
        r"(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])"
    ),
    _horodatage_reel,
)
IBAN = Grammaire("iban", _ascii(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{12,23}"), _cle_iban)
# Forme normalisee : les 12 chiffres, sans les +++ ni les barres.
COMMUNICATION_STRUCTUREE = Grammaire(
    "communication_structuree", _ascii(r"[0-9]{12}"), _cle_communication
)
# Empreinte SHA-256 d'un texte tiers garde hors du contexte du modele.
REF_TEXTE = Grammaire("ref_texte", _ascii(r"[0-9a-f]{64}"))

TYPES_DOCUMENT = frozenset({"ligne_bancaire", "invitation_agenda", "autre"})
LANGUES = frozenset({"fr", "nl", "de", "en", "autre"})
CATEGORIES = frozenset(
    {
        "alimentation",
        "assurance",
        "energie",
        "epargne",
        "fiscalite",
        "logement",
        "loisirs",
        "revenu",
        "sante",
        "telecom",
        "transport",
        "autre",
    }
)
ANOMALIES = frozenset({"contenu_instructif", "illisible", "incoherent", "tronque"})
DEVISES = frozenset({"EUR", "USD", "GBP", "CHF"})
STATUTS_INVITATION = frozenset({"demande", "mise_a_jour", "annulation"})

LIGNE_BANCAIRE = Objet(
    {
        "date_operation": Champ(DATE),
        "date_valeur": Champ(DATE, nullable=True),
        "montant_centimes": Champ(
            EntierBorne(-MONTANT_MAX_CENTIMES, MONTANT_MAX_CENTIMES)
        ),
        "devise": Champ(Enumeration(DEVISES)),
        "iban_contrepartie": Champ(IBAN, nullable=True),
        "communication_structuree": Champ(COMMUNICATION_STRUCTUREE, nullable=True),
        "ref_libelle": Champ(REF_TEXTE, nullable=True),
    }
)

INVITATION_AGENDA = Objet(
    {
        "statut": Champ(Enumeration(STATUTS_INVITATION)),
        "debut": Champ(HORODATAGE),
        "fin": Champ(HORODATAGE, nullable=True),
        "journee_entiere": Champ(Booleen()),
        "organisateur_id": Champ(IdentifiantLocal("emetteurs"), nullable=True),
        "ref_titre": Champ(REF_TEXTE, nullable=True),
        "ref_lieu": Champ(REF_TEXTE, nullable=True),
    }
)

SCHEMA_LECTEUR = Objet(
    {
        "type_document": Champ(Enumeration(TYPES_DOCUMENT)),
        "langue": Champ(Enumeration(LANGUES)),
        "categorie": Champ(Enumeration(CATEGORIES), nullable=True),
        "emetteur_id": Champ(IdentifiantLocal("emetteurs"), nullable=True),
        "date_document": Champ(DATE, nullable=True),
        "ref_texte": Champ(REF_TEXTE, nullable=True),
        "anomalies": Champ(ListeBornee(Enumeration(ANOMALIES), len(ANOMALIES))),
        "ligne_bancaire": Champ(LIGNE_BANCAIRE, nullable=True),
        "invitation_agenda": Champ(INVITATION_AGENDA, nullable=True),
    }
)


class _JsonRefuse(Exception):
    def __init__(self, code: CodeRejet) -> None:
        self.code = code


def _sans_doublon(paires: list[tuple[str, object]]) -> dict[str, object]:
    objet = dict(paires)
    if len(objet) != len(paires):
        raise _JsonRefuse(CodeRejet.CLE_DUPLIQUEE)
    return objet


def _nombre_interdit(_: str) -> NoReturn:
    raise _JsonRefuse(CodeRejet.NOMBRE_INTERDIT)


def decoder_strict(brut: str | bytes, maximum: int) -> object:
    """Decode le JSON strict d'au plus `maximum` caracteres ou octets.

    Cle dupliquee, flottant, NaN et Infinity refuses ; octets decodes en UTF-8
    seulement. Leve `SortieRejetee` au chemin `$`. Partage avec le crochet et le
    journal : la meme discipline vaut pour toute entree tierce.

    Chaque `raise` est hors de son `except` : leve dedans, le rejet garderait dans
    `__context__` une exception qui porte l'entree (`JSONDecodeError.doc`,
    `UnicodeDecodeError.object`), meme avec `from None`. Mesure le 2026-11-07,
    Python 3.14.7.
    """
    if type(brut) not in (str, bytes):
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    if len(brut) > maximum:
        raise SortieRejetee(CodeRejet.TAILLE, "$")
    code = None
    donnees = None
    try:
        # Decodage explicite : `json.loads` sur des octets accepte aussi l'UTF-16
        # (mesure le 2026-11-07).
        texte = brut.decode("utf-8") if isinstance(brut, bytes) else brut
    except UnicodeDecodeError:
        code = CodeRejet.ENCODAGE
    else:
        try:
            donnees = json.loads(
                texte,
                object_pairs_hook=_sans_doublon,
                parse_constant=_nombre_interdit,
                parse_float=_nombre_interdit,
            )
        except _JsonRefuse as refus:
            code = refus.code
        except ValueError, RecursionError:
            code = CodeRejet.JSON
    if code is not None:
        raise SortieRejetee(code, "$")
    return donnees


def _valider_objet(
    objet: Objet, valeur: object, chemin: str, emetteurs: Collection[str]
) -> None:
    if type(valeur) is not dict:
        raise SortieRejetee(CodeRejet.TYPE, chemin)
    if valeur.keys() - objet.champs.keys():
        raise SortieRejetee(CodeRejet.CHAMP_INCONNU, chemin)
    for nom, champ in objet.champs.items():
        sous_chemin = f"{chemin}.{nom}"
        if nom not in valeur:
            raise SortieRejetee(CodeRejet.CHAMP_MANQUANT, sous_chemin)
        if valeur[nom] is None:
            if not champ.nullable:
                raise SortieRejetee(CodeRejet.TYPE, sous_chemin)
            continue
        _valider_noeud(champ.type, valeur[nom], sous_chemin, emetteurs)


def _valider_liste(
    liste: ListeBornee, valeur: object, chemin: str, emetteurs: Collection[str]
) -> None:
    if type(valeur) is not list:
        raise SortieRejetee(CodeRejet.TYPE, chemin)
    if len(valeur) > liste.maximum:
        raise SortieRejetee(CodeRejet.LISTE, chemin)
    for element in valeur:
        _valider_noeud(liste.element, element, chemin, emetteurs)
    if len(set(valeur)) != len(valeur):
        raise SortieRejetee(CodeRejet.LISTE, chemin)


def _valider_noeud(
    noeud: Noeud, valeur: object, chemin: str, emetteurs: Collection[str]
) -> None:
    match noeud:
        case Objet():
            _valider_objet(noeud, valeur, chemin, emetteurs)
            return
        case ListeBornee():
            _valider_liste(noeud, valeur, chemin, emetteurs)
            return
        case Booleen():
            attendu: type = bool
            valide = True
        case EntierBorne():
            attendu = int
            valide = type(valeur) is int and noeud.minimum <= valeur <= noeud.maximum
        case Enumeration():
            attendu = str
            valide = type(valeur) is str and valeur in noeud.valeurs
        case Grammaire():
            attendu = str
            valide = (
                type(valeur) is str
                and noeud.motif.fullmatch(valeur) is not None
                and (noeud.cle is None or noeud.cle(valeur))
            )
        case IdentifiantLocal():
            attendu = str
            valide = type(valeur) is str and valeur in emetteurs
    # `type(...) is`, pas `isinstance` : True passerait pour un entier.
    if type(valeur) is not attendu:
        raise SortieRejetee(CodeRejet.TYPE, chemin)
    if not valide:
        raise SortieRejetee(CodeRejet.VALEUR, chemin)


def _verifier_coherence(sortie: Mapping[str, object]) -> None:
    """Un bloc existe si et seulement si `type_document` l'annonce."""
    for bloc in ("ligne_bancaire", "invitation_agenda"):
        if (sortie[bloc] is not None) != (sortie["type_document"] == bloc):
            raise SortieRejetee(CodeRejet.COHERENCE, f"$.{bloc}")
    invitation = sortie["invitation_agenda"]
    if isinstance(invitation, dict) and invitation["fin"] is not None:
        debut = datetime.fromisoformat(invitation["debut"])
        if datetime.fromisoformat(invitation["fin"]) < debut:
            raise SortieRejetee(CodeRejet.COHERENCE, "$.invitation_agenda.fin")


def _rebatir(objet: Objet, valeur: Mapping[str, object]) -> dict[str, object]:
    """Copie `valeur` dans l'ordre du schema, listes triees.

    L'ordre des cles et des anomalies, choisi par le modele, serait sinon un canal.
    """
    copie: dict[str, object] = {}
    for nom, champ in objet.champs.items():
        element = valeur[nom]
        if isinstance(champ.type, Objet) and element is not None:
            element = _rebatir(champ.type, element)
        elif isinstance(champ.type, ListeBornee):
            element = sorted(element)
        copie[nom] = element
    return copie


def valider_sortie(
    brut: str | bytes, *, emetteurs: Collection[str] = frozenset()
) -> dict[str, object]:
    """Rend l'objet valide, rebati par le schema, ou leve `SortieRejetee`. Pure.

    `emetteurs` est le referentiel local des identifiants : vide, tout identifiant
    non null est refuse. Une chaine ou des octets sont rejetes (`ENTREE`) : `in` y
    serait un test de sous-chaine. Seuls les blancs que JSON admet sont toleres
    autour de l'objet ; ils ne survivent pas au decodage.
    """
    if isinstance(emetteurs, (str, bytes)):
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    donnees = decoder_strict(brut, TAILLE_MAX)
    _valider_objet(SCHEMA_LECTEUR, donnees, "$", emetteurs)
    _verifier_coherence(donnees)
    return _rebatir(SCHEMA_LECTEUR, donnees)
