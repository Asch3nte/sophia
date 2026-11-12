"""Adaptateur Claude Code du contrat de sortie du Lecteur : schema JSON et enveloppe.

Deux fonctions pures. `schema_json_lecteur` derive de `SCHEMA_LECTEUR` le schema passe
a `-p --json-schema` ; `lire_enveloppe` extrait de la sortie `-p --output-format json`
la session et la sortie structuree, sans en juger le contenu. Ni l'un ni l'autre n'est
une garde : `valider_sortie` reste seul juge, par `magasin.ranger_sortie`, et cette
sortie y passe comme toute autre. `sortie_lecteur` n'importe pas ce module : le
contrat ne connait pas le moteur.

Le message et le code d'une `EnveloppeRejetee` ne viennent que de `CodeEnveloppe` :
ni `result`, ni valeur de `subtype`, ni fragment de l'entree. Seul son attribut
`session` (`TOURS_EPUISES`, `SORTIE_ABSENTE`) en porte un, le `session_id` borne par
`journal.SESSION`, hors du message. Elle n'enchaine aucune exception ; ses cadres de `__traceback__` gardent `brut` et le decode en variables
locales (lu dans le code), comme ceux d'une `SortieRejetee`.
"""

import json
from collections.abc import Iterator
from enum import StrEnum
from typing import NoReturn

from sophia.journal import SESSION
from sophia.sortie_lecteur import (
    PROFONDEUR_MAX,
    SCHEMA_LECTEUR,
    Booleen,
    Champ,
    EntierBorne,
    Enumeration,
    Grammaire,
    IdentifiantLocal,
    ListeBornee,
    Noeud,
    Objet,
    TexteBorne,
)

# Borne de l'enveloppe entiere, en octets. Choisie, non mesuree : la sortie du
# Lecteur tient en `TAILLE_MAX` caracteres, le reste de l'enveloppe est du moteur.
ENVELOPPE_MAX = 1 << 20


class CodeEnveloppe(StrEnum):
    TAILLE = "taille"
    ENCODAGE = "encodage"
    # JSON invalide, cle dupliquee a toute profondeur, imbrication au-dela de
    # `PROFONDEUR_MAX`.
    JSON = "json"
    # Pas un objet, ou un champ lu de type inattendu.
    FORME = "forme"
    # Le moteur annonce un echec autre que des tours epuises : `subtype` autre que
    # `success` ou `is_error` vrai, hors `TOURS_EPUISES` (dont un echec
    # d'authentification : `success`, `is_error` vrai, `terminal_reason`
    # `api_error`, mesure B3 du 2026-11-12, `sophia-mesures-vm.md`) ; ou succes
    # sans `structured_output` dont `terminal_reason` n'est pas `completed`.
    SOUS_TYPE = "sous_type"
    # `subtype` `error_max_turns`, `is_error` vrai et `terminal_reason` `max_turns`,
    # les trois ensemble (mesure t1/t2b, `sophia-mesures-vm.md`).
    TOURS_EPUISES = "tours_epuises"
    # Succes annonce, `terminal_reason` `completed`, sans `structured_output`. Le
    # succes avec sortie porte `completed` (m1b) ; les succes sans sortie mesures
    # (m1a, m1c, m2b) n'ont pas leur `terminal_reason` releve.
    SORTIE_ABSENTE = "sortie_absente"
    # NaN ou Infinity ou qu'ils soient ; flottant dans `structured_output`.
    NOMBRE_INTERDIT = "nombre_interdit"
    SESSION = "session"


CODES_ENVELOPPE = frozenset(code.value for code in CodeEnveloppe)


class EnveloppeRejetee(Exception):
    """Enveloppe refusee. `code` est dans `CODES_ENVELOPPE`.

    `session` est le `session_id` de l'enveloppe pour `TOURS_EPUISES` et
    `SORTIE_ABSENTE` seulement, s'il tient dans la grammaire du journal
    (`journal.SESSION`) ; sinon, et pour tout autre code, `None`. Il sert a relire
    la preuve de crochet de la session (`lecteur_claude_code._accepter`) ; il
    n'entre ni dans `args`, ni dans `str`, ni dans `repr`, qui ne portent que le
    message de `code`."""

    def __init__(self, code: CodeEnveloppe, session: str | None = None) -> None:
        super().__init__(f"enveloppe rejetee : {code}")
        self.code = code
        self.session = session


# --- Schema JSON -------------------------------------------------------------------


def _schema_noeud(noeud: Noeud) -> dict[str, object]:
    """Le schema de `noeud` non nullable. Mots-cles admis seuls : ceux de meme sens en
    draft-07 et 2020-12 (type, properties, required, additionalProperties, enum,
    minimum, maximum, minLength, maxLength, pattern, items, maxItems, uniqueItems)."""
    match noeud:
        case Objet():
            return {
                "type": "object",
                "properties": {
                    nom: _schema_champ(champ) for nom, champ in noeud.champs.items()
                },
                "required": sorted(noeud.champs),
                "additionalProperties": False,
            }
        case Enumeration():
            return {"type": "string", "enum": sorted(noeud.valeurs)}
        case Grammaire():
            # Le motif tel que le validateur le lit, ancre ici : `fullmatch` cote
            # Python. Le validateur garde la cle (`noeud.cle`), que rien n'exprime ici.
            return {"type": "string", "pattern": f"^(?:{noeud.motif.pattern})$"}
        case TexteBorne():
            # Les categories refusees (`texte_admis`) restent au validateur seul.
            return {"type": "string", "minLength": 1, "maxLength": noeud.maximum}
        case EntierBorne():
            # `1.0` passe `integer` en JSON Schema ; le validateur refuse tout flottant.
            return {
                "type": "integer",
                "minimum": noeud.minimum,
                "maximum": noeud.maximum,
            }
        case Booleen():
            return {"type": "boolean"}
        case ListeBornee():
            return {
                "type": "array",
                "items": _schema_noeud(noeud.element),
                "maxItems": noeud.maximum,
                "uniqueItems": True,
            }
        case IdentifiantLocal():
            # Aucun referentiel n'est donne au modele : seul null peut valoir, et un
            # champ qui ne l'admet pas n'aurait aucune valeur satisfaisante.
            raise ValueError(f"identifiant local non nullable : {noeud.referentiel}")
        case _:
            raise TypeError(f"noeud inconnu : {type(noeud).__name__}")


def _schema_champ(champ: Champ) -> dict[str, object]:
    if not champ.nullable:
        return _schema_noeud(champ.type)
    if isinstance(champ.type, IdentifiantLocal):
        return {"type": "null"}
    schema = _schema_noeud(champ.type)
    schema["type"] = [schema["type"], "null"]
    if "enum" in schema:
        schema["enum"] = [*schema["enum"], None]
    return schema


def schema_json_lecteur() -> str:
    """Le schema JSON de `SCHEMA_LECTEUR`, pour `--json-schema`. Deterministe : cles
    triees, separateurs compacts. Jamais plus strict que `valider_sortie` sans
    referentiel ; plus large la ou JSON Schema ne dit rien (cles de controle, dates
    reelles, categories Unicode, flottants, coherence, source)."""
    return json.dumps(
        _schema_noeud(SCHEMA_LECTEUR), sort_keys=True, separators=(",", ":")
    )


# --- Enveloppe ---------------------------------------------------------------------


class _Refus(Exception):
    def __init__(self, code: CodeEnveloppe) -> None:
        self.code = code


class _Flottant:
    """Marque d'un flottant decode : tolere hors `structured_output`, jamais lu."""


_FLOTTANT = _Flottant()


def _sans_doublon(paires: list[tuple[str, object]]) -> dict[str, object]:
    objet = dict(paires)
    if len(objet) != len(paires):
        raise _Refus(CodeEnveloppe.JSON)
    return objet


def _constante_interdite(_: str) -> NoReturn:
    raise _Refus(CodeEnveloppe.NOMBRE_INTERDIT)


def _valeurs(donnees: object) -> Iterator[tuple[object, int]]:
    """Chaque valeur de `donnees` et la profondeur de son conteneur, sans recursion.
    Meme compte que `sortie_lecteur._trop_profond` : la racine est a 1."""
    a_voir = [(donnees, 1)]
    while a_voir:
        valeur, profondeur = a_voir.pop()
        yield valeur, profondeur
        if type(valeur) is dict:
            enfants = valeur.values()
        elif type(valeur) is list:
            enfants = valeur
        else:
            continue
        a_voir.extend((enfant, profondeur + 1) for enfant in enfants)


def _trop_profond(donnees: object) -> bool:
    return any(
        type(valeur) in (dict, list) and profondeur > PROFONDEUR_MAX
        for valeur, profondeur in _valeurs(donnees)
    )


def _decoder(brut: object, maximum: int) -> object:
    """Meme discipline que `sortie_lecteur.decoder_strict`, qu'on ne modifie pas : il
    refuse tout flottant, et l'enveloppe en porte (`total_cost_usd`, registre des
    mesures VM, M5). Chaque `raise` est hors de son `except` (voir `decoder_strict`)."""
    if type(brut) is not bytes:
        raise EnveloppeRejetee(CodeEnveloppe.FORME)
    if len(brut) > maximum:
        raise EnveloppeRejetee(CodeEnveloppe.TAILLE)
    code = None
    donnees = None
    try:
        texte = brut.decode("utf-8")
    except UnicodeDecodeError:
        code = CodeEnveloppe.ENCODAGE
    else:
        try:
            donnees = json.loads(
                texte,
                object_pairs_hook=_sans_doublon,
                parse_constant=_constante_interdite,
                parse_float=lambda _: _FLOTTANT,
            )
        except _Refus as refus:
            code = refus.code
        except ValueError, RecursionError:
            code = CodeEnveloppe.JSON
    if code is None and _trop_profond(donnees):
        code = CodeEnveloppe.JSON
    if code is not None:
        raise EnveloppeRejetee(code)
    return donnees


def _session(donnees: dict[str, object]) -> str | None:
    """Le `session_id` de `donnees` s'il est une `str` de la grammaire du journal
    (`journal.SESSION`), sinon `None`."""
    session = donnees.get("session_id")
    if type(session) is not str or SESSION.fullmatch(session) is None:
        return None
    return session


def lire_enveloppe(brut: bytes, maximum: int = ENVELOPPE_MAX) -> tuple[str, str]:
    """Rend `(session_id, sortie_brute)` de l'objet resultat de `-p`, ou leve
    `EnveloppeRejetee`. Pure : ne lit aucun fichier.

    Succes si et seulement si : un objet JSON, `subtype` vaut `"success"`, `is_error`
    vaut `false`, `structured_output` est un objet sans flottant, `session_id` tient
    dans la grammaire du journal (`journal.SESSION`). `type` n'est pas exige, sa
    valeur n'est pas mesuree. Les autres cles sont ignorees ; `result` n'est jamais lu.
    `sortie_brute` est `structured_output` reserialise en `str`, sans echappement
    ASCII : un texte accentue echappe en `\\uXXXX` depasserait `TAILLE_MAX` a tort.

    Echec annonce (`subtype` autre que `"success"` ou `is_error` vrai) :
    `TOURS_EPUISES` si `subtype` vaut `"error_max_turns"`, `is_error` `true` et
    `terminal_reason` `"max_turns"`, sinon `SOUS_TYPE`. Succes sans
    `structured_output` : `SORTIE_ABSENTE` si `terminal_reason` vaut `"completed"`,
    sinon `SOUS_TYPE`. Comparaisons exactes ; `terminal_reason` n'est lu que dans
    ces deux cas : un succes avec `structured_output` est accepte quel que soit
    `terminal_reason`. `TOURS_EPUISES` et `SORTIE_ABSENTE` portent en `session` le
    `session_id` s'il tient dans `journal.SESSION`, sinon `None` (`_session`).
    """
    donnees = _decoder(brut, maximum)
    if type(donnees) is not dict:
        raise EnveloppeRejetee(CodeEnveloppe.FORME)
    sous_type = donnees.get("subtype")
    erreur = donnees.get("is_error")
    if type(sous_type) is not str or type(erreur) is not bool:
        raise EnveloppeRejetee(CodeEnveloppe.FORME)
    if sous_type != "success" or erreur is not False:
        if (
            sous_type == "error_max_turns"
            and erreur is True
            and donnees.get("terminal_reason") == "max_turns"
        ):
            raise EnveloppeRejetee(CodeEnveloppe.TOURS_EPUISES, _session(donnees))
        raise EnveloppeRejetee(CodeEnveloppe.SOUS_TYPE)
    sortie = donnees.get("structured_output")
    if sortie is None:
        if donnees.get("terminal_reason") == "completed":
            raise EnveloppeRejetee(CodeEnveloppe.SORTIE_ABSENTE, _session(donnees))
        raise EnveloppeRejetee(CodeEnveloppe.SOUS_TYPE)
    if type(sortie) is not dict:
        raise EnveloppeRejetee(CodeEnveloppe.FORME)
    if any(valeur is _FLOTTANT for valeur, _ in _valeurs(sortie)):
        raise EnveloppeRejetee(CodeEnveloppe.NOMBRE_INTERDIT)
    session = _session(donnees)
    if session is None:
        raise EnveloppeRejetee(CodeEnveloppe.SESSION)
    return session, json.dumps(sortie, ensure_ascii=False, separators=(",", ":"))
