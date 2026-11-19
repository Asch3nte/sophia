"""Contrat de sortie du Lecteur : deux schemas fermes et validation en echec ferme.

Les schemas sont des arbres de noeuds introspectables : ce qui n'est pas exprimable
ici ne peut pas sortir du Lecteur. `SCHEMA_LECTEUR` est ce que le Lecteur emet, lu
par `valider_sortie` ; ses seuls textes sont des `TexteBorne`. `SCHEMA_SORTIE` est
ce que Sophia lira : chaque texte y devient une reference opaque attribuee par notre
code (`rebatir_pour_sophia`), le texte allant au magasin (`magasin`), que la
personne seule lit (la garde contre la lecture par un modele est posee en V0-2b2b).
Bibliotheque standard seulement, et rien n'est ecrit ici. Le message, le code et le
chemin d'une `SortieRejetee` ne viennent que du schema, et elle n'enchaine aucune exception. Ses cadres de `__traceback__`, eux,
gardent `brut`, les textes decodes (`donnees`, `texte`) et le document (`source`,
`_verifier_source`) en variables locales (lu dans le code) : consigner un rejet avec ses variables locales
restitue l'entree (mesure le 2026-11-07, `TracebackException(capture_locals=True)`).
"""

import json
import re
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import NoReturn

from sophia.document import EXTENSION_TEXTE, extension_du_contenu

# En caracteres pour un str, en octets pour des bytes.
TAILLE_MAX = 8192
MONTANT_MAX_CENTIMES = 10_000_000_000
# Bornes des textes, en caracteres. 140 : le champ de communication libre d'un
# virement SEPA (non verifie ici, de memoire). Les autres : choisies, aucune norme.
LIBELLE_MAX = 140
TITRE_MAX = 256
LIEU_MAX = 256
TEXTE_MAX = 4096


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
    # Texte absent du document `.txt` source (`valider_sortie`, `document`).
    SOURCE = "source"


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
class TexteBorne:
    """Texte de 1 a `maximum` caracteres, sans controle ni separateur de ligne.

    Refuse toute categorie Unicode `C` (controle, format, substitut isole, usage
    prive, non attribue), `Zl`, `Zp` et les invisibles hors `C` (`INVISIBLES`). Un
    substitut isole (`"\\ud800"` en JSON)
    ne s'encode pas en UTF-8 : admis, il ferait echouer l'ecriture au magasin apres
    la validation. Un non attribue l'est selon la base Unicode de l'interpreteur.
    """

    maximum: int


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
    | TexteBorne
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
    """Un instant reel, et exprimable en UTC : `0001-01-01T00:00:00+23:59` tombe en
    l'an 0, que `datetime` refuse (`OverflowError`, mesure le 2026-11-09)."""
    try:
        datetime.fromisoformat(valeur).astimezone(UTC)
    except ValueError, OverflowError:
        return False
    return True


def _en_utc(valeur: str) -> str:
    """Un horodatage valide (`HORODATAGE`) reecrit en UTC, `Z`, a la seconde.

    Le decalage emis par le Lecteur (`Z`, `+00:00`, `-00:00` pour un meme instant)
    serait sinon recopie tel quel vers Sophia : un canal (passe adverse 1, H2).
    `isoformat` complete l'annee sur 4 chiffres (`0005`, mesure le 2026-11-09).
    """
    instant = datetime.fromisoformat(valeur).astimezone(UTC)
    return instant.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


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
# Sortie vers Sophia : UTC seul (`_en_utc`).
HORODATAGE_UTC = Grammaire(
    "horodatage_utc",
    _ascii(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T"
        r"([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z"
    ),
    _horodatage_reel,
)
IBAN = Grammaire("iban", _ascii(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{12,23}"), _cle_iban)
# Forme normalisee : les 12 chiffres, sans les +++ ni les barres.
COMMUNICATION_STRUCTUREE = Grammaire(
    "communication_structuree", _ascii(r"[0-9]{12}"), _cle_communication
)
# Reference d'un texte au magasin : 128 bits tires par `magasin.nouvelle_reference`,
# jamais emis par le modele. 32 hex, distinct des 64 hex d'un nom de document.
REFERENCE = Grammaire("reference", _ascii(r"[0-9a-f]{32}"))
# Identifiant local d'un compte (valeur du referentiel `comptes`) : choisi par nous.
IDENTIFIANT_COMPTE = Grammaire("identifiant_compte", _ascii(r"[a-z0-9_]{1,64}"))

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
# Ajoutee par notre code seul : le Lecteur qui l'emet est rejete.
IBAN_INCONNU = "iban_inconnu"
ANOMALIES_SORTIE = ANOMALIES | {IBAN_INCONNU}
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
        "libelle": Champ(TexteBorne(LIBELLE_MAX), nullable=True),
    }
)

INVITATION_AGENDA = Objet(
    {
        "statut": Champ(Enumeration(STATUTS_INVITATION)),
        "debut": Champ(HORODATAGE),
        "fin": Champ(HORODATAGE, nullable=True),
        "journee_entiere": Champ(Booleen()),
        "organisateur_id": Champ(IdentifiantLocal("emetteurs"), nullable=True),
        "titre": Champ(TexteBorne(TITRE_MAX), nullable=True),
        "lieu": Champ(TexteBorne(LIEU_MAX), nullable=True),
    }
)

SCHEMA_LECTEUR = Objet(
    {
        "type_document": Champ(Enumeration(TYPES_DOCUMENT)),
        "langue": Champ(Enumeration(LANGUES)),
        "categorie": Champ(Enumeration(CATEGORIES), nullable=True),
        "emetteur_id": Champ(IdentifiantLocal("emetteurs"), nullable=True),
        "date_document": Champ(DATE, nullable=True),
        "texte": Champ(TexteBorne(TEXTE_MAX), nullable=True),
        "anomalies": Champ(ListeBornee(Enumeration(ANOMALIES), len(ANOMALIES))),
        "ligne_bancaire": Champ(LIGNE_BANCAIRE, nullable=True),
        "invitation_agenda": Champ(INVITATION_AGENDA, nullable=True),
    }
)

# Ce que Sophia lira : aucun texte, aucun IBAN en clair. Bati par
# `rebatir_pour_sophia`, il est revalide a la relecture des sorties publiees
# (`sorties.lire_sortie`, `verifier_sortie_sophia` puis `verifier_rebatie`) : c'est la
# frontiere de la decision D6 (`docs/DOMAINE.md`). Tout champ texte ajoute ici serait
# pousse a Sophia.
LIGNE_BANCAIRE_SORTIE = Objet(
    {
        "date_operation": Champ(DATE),
        "date_valeur": Champ(DATE, nullable=True),
        "montant_centimes": Champ(
            EntierBorne(-MONTANT_MAX_CENTIMES, MONTANT_MAX_CENTIMES)
        ),
        "devise": Champ(Enumeration(DEVISES)),
        "compte_contrepartie_id": Champ(IdentifiantLocal("comptes"), nullable=True),
        "ref_iban_contrepartie": Champ(REFERENCE, nullable=True),
        "communication_structuree": Champ(COMMUNICATION_STRUCTUREE, nullable=True),
        "ref_libelle": Champ(REFERENCE, nullable=True),
    }
)

INVITATION_AGENDA_SORTIE = Objet(
    {
        "statut": Champ(Enumeration(STATUTS_INVITATION)),
        # Forme fixe : les quatre cles sont toujours presentes. `journee_entiere`
        # vrai : `date_*` portent la date civile locale, `debut`/`fin` sont null ;
        # faux : l'inverse (`_verifier_invitation_sortie`). La presence d'une cle
        # n'est pas un canal.
        "debut": Champ(HORODATAGE_UTC, nullable=True),
        "fin": Champ(HORODATAGE_UTC, nullable=True),
        "date_debut": Champ(DATE, nullable=True),
        "date_fin": Champ(DATE, nullable=True),
        "journee_entiere": Champ(Booleen()),
        "organisateur_id": Champ(IdentifiantLocal("emetteurs"), nullable=True),
        "ref_titre": Champ(REFERENCE, nullable=True),
        "ref_lieu": Champ(REFERENCE, nullable=True),
    }
)

SCHEMA_SORTIE = Objet(
    {
        "type_document": Champ(Enumeration(TYPES_DOCUMENT)),
        "langue": Champ(Enumeration(LANGUES)),
        "categorie": Champ(Enumeration(CATEGORIES), nullable=True),
        "emetteur_id": Champ(IdentifiantLocal("emetteurs"), nullable=True),
        "date_document": Champ(DATE, nullable=True),
        "ref_texte": Champ(REFERENCE, nullable=True),
        "anomalies": Champ(
            ListeBornee(Enumeration(ANOMALIES_SORTIE), len(ANOMALIES_SORTIE))
        ),
        "ligne_bancaire": Champ(LIGNE_BANCAIRE_SORTIE, nullable=True),
        "invitation_agenda": Champ(INVITATION_AGENDA_SORTIE, nullable=True),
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


# Profondeur d'imbrication maximale d'un document (objets et tableaux). Les entrees
# legitimes (sortie du Lecteur, `tool_input`, lignes du journal) en ont moins de 8 ;
# `journal.empreinte` (`json.dumps`) leve `RecursionError` entre 20 000 et 52 000
# objets imbriques (mesure le 2026-11-09).
PROFONDEUR_MAX = 64


def _trop_profond(donnees: object) -> bool:
    """Vrai si `donnees` depasse `PROFONDEUR_MAX`. Parcours iteratif, sans recursion."""
    a_voir = [(donnees, 1)]
    while a_voir:
        valeur, profondeur = a_voir.pop()
        if type(valeur) is dict:
            enfants = valeur.values()
        elif type(valeur) is list:
            enfants = valeur
        else:
            continue
        if profondeur > PROFONDEUR_MAX:
            return True
        a_voir.extend((enfant, profondeur + 1) for enfant in enfants)
    return False


def decoder_strict(brut: str | bytes, maximum: int) -> object:
    """Decode le JSON strict d'au plus `maximum` caracteres ou octets.

    Cle dupliquee, flottant, NaN et Infinity refuses ; octets decodes en UTF-8
    seulement ; imbrication au-dela de `PROFONDEUR_MAX` refusee (`JSON`). Leve
    `SortieRejetee` au chemin `$`. Partage avec le crochet et le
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
    if code is None and _trop_profond(donnees):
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
        case TexteBorne():
            attendu = str
            valide = type(valeur) is str and texte_admis(valeur, noeud.maximum)
        case IdentifiantLocal():
            attendu = str
            valide = type(valeur) is str and valeur in emetteurs
    # `type(...) is`, pas `isinstance` : True passerait pour un entier.
    if type(valeur) is not attendu:
        raise SortieRejetee(CodeRejet.TYPE, chemin)
    if not valide:
        raise SortieRejetee(CodeRejet.VALEUR, chemin)


# Invisibles que la categorie `C` ne couvre pas : selecteurs de variation (FE00-FE0F,
# E0100-E01EF, mongols 180B-180D et 180F), joint de graphemes (034F), voyelles
# inherentes khmeres (17B4-17B5), bouche-trous hangul (115F-1160, 3164, FFA0). Chacun
# porte des bits sans rien montrer : `"Loyer"` suivi de 11 selecteurs passait (passe
# adverse 1 V0-2b2). Ce sont exactement les `Default_Ignorable_Code_Point` hors
# categorie `C` (DerivedCoreProperties 17.0.0 confronte a `unicodedata` 16.0.0, Python
# 3.14.7, mesure le 2026-11-09). Liste explicite, pas tout `Mn` : une marque combinante
# visible (NFD) reste admise. Un emoji suivi de FE0F fait rejeter toute la sortie.
INVISIBLES = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F}
    | {0x3164, 0xFFA0}
    | set(range(0xFE00, 0xFE10))
    | set(range(0xE0100, 0xE01F0))
)


def _caractere_admis(signe: str) -> bool:
    if ord(signe) in INVISIBLES:
        return False
    categorie = unicodedata.category(signe)
    return not categorie.startswith("C") and categorie not in ("Zl", "Zp")


def texte_admis(texte: str, maximum: int) -> bool:
    """La regle de `TexteBorne` : 1 a `maximum` caracteres, tous admis. Une seule regle,
    pour le schema d'entree et pour le magasin (`magasin.ranger`)."""
    return 1 <= len(texte) <= maximum and all(_caractere_admis(s) for s in texte)


def _verifier_blocs(sortie: Mapping[str, object]) -> None:
    """Un bloc existe si et seulement si `type_document` l'annonce. Memes cles dans
    `SCHEMA_LECTEUR` et `SCHEMA_SORTIE`."""
    for bloc in ("ligne_bancaire", "invitation_agenda"):
        if (sortie[bloc] is not None) != (sortie["type_document"] == bloc):
            raise SortieRejetee(CodeRejet.COHERENCE, f"$.{bloc}")


def _verifier_coherence(sortie: Mapping[str, object]) -> None:
    """Un bloc existe si et seulement si `type_document` l'annonce ; bornes d'une
    invitation."""
    _verifier_blocs(sortie)
    invitation = sortie["invitation_agenda"]
    if not isinstance(invitation, dict):
        return
    if invitation["journee_entiere"]:
        # Une journee entiere commence et finit a 00:00:00 heure locale (texte du
        # Lecteur, decalage quelconque) ; on n'en garde que la date civile.
        for cle in ("debut", "fin"):
            valeur = invitation[cle]
            if valeur is not None and valeur[11:19] != "00:00:00":
                raise SortieRejetee(CodeRejet.COHERENCE, f"$.invitation_agenda.{cle}")
        fin = invitation["fin"]
        if fin is not None and fin[:10] < invitation["debut"][:10]:
            raise SortieRejetee(CodeRejet.COHERENCE, "$.invitation_agenda.fin")
    elif invitation["fin"] is not None:
        debut = datetime.fromisoformat(invitation["debut"])
        if datetime.fromisoformat(invitation["fin"]) < debut:
            raise SortieRejetee(CodeRejet.COHERENCE, "$.invitation_agenda.fin")


def _verifier_invitation_sortie(sortie: Mapping[str, object]) -> None:
    """Forme fixe de l'invitation de sortie (`INVITATION_AGENDA_SORTIE`), sur une
    `sortie` deja conforme au schema ; sinon `COHERENCE`."""
    invitation = sortie["invitation_agenda"]
    if not isinstance(invitation, Mapping):
        return
    jour = invitation["journee_entiere"]
    portee, autre = ("date_", "") if jour else ("", "date_")
    for borne in ("debut", "fin"):
        if invitation[autre + borne] is not None or (
            borne == "debut" and invitation[portee + borne] is None
        ):
            raise SortieRejetee(CodeRejet.COHERENCE, f"$.invitation_agenda.{borne}")
    debut, fin = invitation[portee + "debut"], invitation[portee + "fin"]
    if fin is not None and fin < debut:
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


def _textes(
    objet: Objet, valeur: Mapping[str, object], chemin: str
) -> Iterator[tuple[str, str]]:
    """Les `TexteBorne` non nuls d'un objet valide, avec leur chemin."""
    for nom, champ in objet.champs.items():
        element = valeur[nom]
        if element is None:
            continue
        if isinstance(champ.type, TexteBorne):
            yield f"{chemin}.{nom}", element
        elif isinstance(champ.type, Objet):
            yield from _textes(champ.type, element, f"{chemin}.{nom}")


# Borne ASCII seulement : un IBAN compact ne se lit pas comme le morceau d'une suite
# alphanumerique ASCII plus longue. Elle n'empeche ni une suite groupee plus longue
# (`BE71 0961 2345 6769 0000` : la graphie groupee n'est bornee qu'a ses extremites),
# ni un voisin non ASCII (`éBE71...`, chiffre pleine chasse) ; passe adverse 2, P2-2,
# mesure. Sans consequence sur le canal : la valeur rendue reste fixee par
# l'occurrence choisie, aucun bit de plus que « quelle occurrence, ou null ».
_HORS_IBAN = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _graphies_iban(iban: str) -> tuple[str, str]:
    """Les deux graphies d'un IBAN admises dans un `.txt` : compacte, et par groupes
    de 4 separes d'une seule espace U+0020 (`BE71 0961 2345 6769`)."""
    groupes = " ".join(iban[debut : debut + 4] for debut in range(0, len(iban), 4))
    return iban, groupes


def _iban_present(source: str, iban: str) -> bool:
    return any(_occurrence_bornee(source, graphie) for graphie in _graphies_iban(iban))


def _occurrence_bornee(source: str, graphie: str) -> bool:
    """`graphie` parait dans `source`, sensible a la casse, ni precedee ni suivie d'un
    caractere de `_HORS_IBAN`. Toute position est essayee, chevauchements compris.

    Recherche litterale, sans `re` : `re.search` et `re.compile` passent par
    `re._compile`, qui range le motif compile dans les caches du module (`_cache`,
    `_cache2` ; CPython 3.14 `Lib/re/__init__.py:324-371`, lu), et un motif construit
    sur l'IBAN y survivrait a l'appel. `str.find` ne retient rien.
    """
    debut = source.find(graphie)
    while debut != -1:
        fin = debut + len(graphie)
        if (debut == 0 or source[debut - 1] not in _HORS_IBAN) and (
            fin == len(source) or source[fin] not in _HORS_IBAN
        ):
            return True
        debut = source.find(graphie, debut + 1)
    return False


def _graphies_communication(communication: str) -> tuple[str, str]:
    """Les deux graphies d'une communication structuree admises dans un `.txt` :
    `+++123/4567/89012+++` et `***123/4567/89012***`."""
    corps = f"{communication[:3]}/{communication[3:7]}/{communication[7:]}"
    return f"+++{corps}+++", f"***{corps}***"


def _verifier_source(sortie: Mapping[str, object], source: str) -> None:
    """Confronte au texte `source` d'un `.txt` les textes, l'IBAN et la communication.

    Chaque `TexteBorne` doit en etre une sous-chaine exacte. L'IBAN (connu ou non de
    `comptes`) et la communication structuree, normalises par le schema (majuscules
    compactes, 12 chiffres), doivent y paraitre sous l'une des deux graphies de
    `_graphies_iban` / `_graphies_communication`. Le document n'est jamais normalise :
    seule la valeur, deja fixee par le schema, est declinee en deux graphies, et
    chacune est une suite contigue. Ordre des rejets : textes (ordre du schema),
    puis IBAN, puis communication.
    """
    for chemin, texte in _textes(SCHEMA_LECTEUR, sortie, "$"):
        if texte not in source:
            raise SortieRejetee(CodeRejet.SOURCE, chemin)
    ligne = sortie["ligne_bancaire"]
    if not isinstance(ligne, Mapping):
        return
    iban = ligne["iban_contrepartie"]
    if iban is not None and not _iban_present(source, iban):
        raise SortieRejetee(CodeRejet.SOURCE, "$.ligne_bancaire.iban_contrepartie")
    communication = ligne["communication_structuree"]
    if communication is not None and not any(
        graphie in source for graphie in _graphies_communication(communication)
    ):
        raise SortieRejetee(
            CodeRejet.SOURCE, "$.ligne_bancaire.communication_structuree"
        )


def valider_sortie(
    brut: str | bytes,
    *,
    emetteurs: Collection[str] = frozenset(),
    document: bytes | None = None,
) -> dict[str, object]:
    """Rend l'objet valide, rebati par `SCHEMA_LECTEUR`, ou leve `SortieRejetee`. Pure.

    `emetteurs` est le referentiel local des identifiants : vide, tout identifiant
    non null est refuse. Une chaine ou des octets sont rejetes (`ENTREE`) : `in` y
    serait un test de sous-chaine. Seuls les blancs que JSON admet sont toleres
    autour de l'objet ; ils ne survivent pas au decodage. `document` : les octets du
    document lu ; `None`, rien n'est confronte au document (le chemin du magasin,
    `magasin.ranger_sortie`, l'exige). Son type se deduit du contenu par la meme
    regle que le depot (`document.extension_du_contenu`), pas d'un nom : d'aucun type
    admis, `ENTREE` avant tout decodage de `brut` ; `.txt`, `_verifier_source` ; PDF et
    images, rien n'est verifie, aucun analyseur n'est embarque. Les textes de l'objet
    rendu sont ceux du Lecteur : il ne va a aucun modele tel quel.
    """
    if isinstance(emetteurs, (str, bytes)):
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    extension = None
    if document is not None:
        if type(document) is not bytes:
            raise SortieRejetee(CodeRejet.ENTREE, "$")
        extension = extension_du_contenu(document)
        if extension is None:
            raise SortieRejetee(CodeRejet.ENTREE, "$")
    donnees = decoder_strict(brut, TAILLE_MAX)
    _valider_objet(SCHEMA_LECTEUR, donnees, "$", emetteurs)
    _verifier_coherence(donnees)
    if extension == EXTENSION_TEXTE:
        # Ne leve pas : `extension_du_contenu` vient de le decoder en UTF-8 strict.
        _verifier_source(donnees, document.decode("utf-8"))
    return _rebatir(SCHEMA_LECTEUR, donnees)


def _exiger_comptes(comptes: object) -> Mapping[str, str]:
    """Le referentiel `comptes`, IBAN vers identifiant local (`IDENTIFIANT_COMPTE`),
    sinon `ENTREE`."""
    if not isinstance(comptes, Mapping) or not all(
        type(iban) is str
        and type(identifiant) is str
        and IDENTIFIANT_COMPTE.motif.fullmatch(identifiant) is not None
        for iban, identifiant in comptes.items()
    ):
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    return comptes


def verifier_sortie_sophia(
    sortie: Mapping[str, object],
    *,
    emetteurs: Collection[str],
    comptes: Mapping[str, str],
) -> None:
    """Leve `SortieRejetee` si `sortie` n'est pas un objet de `SCHEMA_SORTIE`. Pure.

    Les identifiants sont resolus contre `emetteurs` et les valeurs de `comptes`
    (un seul referentiel, comme `valider_sortie` : le nom du referentiel d'un
    `IdentifiantLocal` n'est pas lu). `comptes` est d'abord exige bien forme,
    grammaire des identifiants comprise (`ENTREE`).
    """
    if isinstance(emetteurs, (str, bytes)):
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    comptes = _exiger_comptes(comptes)
    _valider_objet(SCHEMA_SORTIE, sortie, "$", {*emetteurs, *comptes.values()})
    _verifier_invitation_sortie(sortie)


def verifier_rebatie(sortie: Mapping[str, object]) -> None:
    """Leve `SortieRejetee` (`COHERENCE`) si `sortie`, deja conforme a `SCHEMA_SORTIE`
    (`verifier_sortie_sophia`), n'a pas une forme que `rebatir_pour_sophia` produit.
    Pure.

    Ce que `rebatir_pour_sophia` garantit et que le schema n'exprime pas : blocs
    coherents avec `type_document` (`valider_sortie`, `_verifier_coherence`) ;
    anomalies triees (sans doublon : `ListeBornee`) ; `ref_iban_contrepartie` et
    `compte_contrepartie_id` exclusifs, `iban_inconnu` present si et seulement si
    `ref_iban_contrepartie` est non nul ; references toutes distinctes. Les
    identifiants (`emetteur_id`, `organisateur_id`) relevent des referentiels, pas
    d'ici.
    """
    _verifier_blocs(sortie)
    anomalies = sortie["anomalies"]
    if anomalies != sorted(anomalies):
        raise SortieRejetee(CodeRejet.COHERENCE, "$.anomalies")
    ligne = sortie["ligne_bancaire"]
    ref_iban = None
    if isinstance(ligne, Mapping):
        ref_iban = ligne["ref_iban_contrepartie"]
        if ref_iban is not None and ligne["compte_contrepartie_id"] is not None:
            raise SortieRejetee(CodeRejet.COHERENCE, "$.ligne_bancaire")
    if (IBAN_INCONNU in anomalies) != (ref_iban is not None):
        raise SortieRejetee(CodeRejet.COHERENCE, "$.anomalies")
    invitation = sortie["invitation_agenda"]
    references = [sortie["ref_texte"]]
    if isinstance(ligne, Mapping):
        references += [ref_iban, ligne["ref_libelle"]]
    if isinstance(invitation, Mapping):
        references += [invitation["ref_titre"], invitation["ref_lieu"]]
    tirees = [reference for reference in references if reference is not None]
    if len(set(tirees)) != len(tirees):
        raise SortieRejetee(CodeRejet.COHERENCE, "$")


def rebatir_pour_sophia(
    valide: Mapping[str, object],
    *,
    comptes: Mapping[str, str],
    reference: Callable[[], str],
) -> tuple[dict[str, object], dict[str, str]]:
    """Batit la sortie de `SCHEMA_SORTIE` et ce qu'il faut ranger au magasin. Pure.

    `valide` est un objet rendu par `valider_sortie`. Chaque texte non nul, et
    l'IBAN absent de `comptes`, recoit une reference tiree de `reference` ; le
    second element associe chaque reference a son texte. Un IBAN de `comptes`
    devient son identifiant ; un IBAN absent, une reference et l'anomalie
    `iban_inconnu`. Aucun texte ni IBAN n'entre dans la sortie. Leve `SortieRejetee`
    (`ENTREE`) sur un `comptes` mal forme, `ValueError` sur une reference hors
    grammaire ou deja tiree dans l'appel : un defaut de notre code, pas du Lecteur.
    """
    comptes = _exiger_comptes(comptes)
    a_ranger: dict[str, str] = {}

    def ranger(texte: object) -> str | None:
        if texte is None:
            return None
        attribuee = reference()
        if (
            type(attribuee) is not str
            or REFERENCE.motif.fullmatch(attribuee) is None
            or attribuee in a_ranger
        ):
            raise ValueError("reference hors grammaire ou deja tiree")
        a_ranger[attribuee] = texte
        return attribuee

    anomalies = set(valide["anomalies"])
    ligne = valide["ligne_bancaire"]
    ligne_sortie = None
    if isinstance(ligne, Mapping):
        iban = ligne["iban_contrepartie"]
        compte = comptes.get(iban) if iban is not None else None
        if iban is not None and compte is None:
            anomalies.add(IBAN_INCONNU)
        ligne_sortie = {
            "date_operation": ligne["date_operation"],
            "date_valeur": ligne["date_valeur"],
            "montant_centimes": ligne["montant_centimes"],
            "devise": ligne["devise"],
            "compte_contrepartie_id": compte,
            "ref_iban_contrepartie": ranger(iban if compte is None else None),
            "communication_structuree": ligne["communication_structuree"],
            "ref_libelle": ranger(ligne["libelle"]),
        }
    invitation = valide["invitation_agenda"]
    invitation_sortie = None
    if isinstance(invitation, Mapping):
        jour = invitation["journee_entiere"]
        debut, fin = invitation["debut"], invitation["fin"]
        invitation_sortie = {
            "statut": invitation["statut"],
            "debut": None if jour else _en_utc(debut),
            "fin": None if jour or fin is None else _en_utc(fin),
            # Date civile locale : les dix premiers signes du texte du Lecteur.
            "date_debut": debut[:10] if jour else None,
            "date_fin": fin[:10] if jour and fin is not None else None,
            "journee_entiere": invitation["journee_entiere"],
            "organisateur_id": invitation["organisateur_id"],
            "ref_titre": ranger(invitation["titre"]),
            "ref_lieu": ranger(invitation["lieu"]),
        }
    sortie = {
        "type_document": valide["type_document"],
        "langue": valide["langue"],
        "categorie": valide["categorie"],
        "emetteur_id": valide["emetteur_id"],
        "date_document": valide["date_document"],
        "ref_texte": ranger(valide["texte"]),
        "anomalies": sorted(anomalies),
        "ligne_bancaire": ligne_sortie,
        "invitation_agenda": invitation_sortie,
    }
    return sortie, a_ranger
