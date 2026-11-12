"""Contrat de sortie `-p` (V0-2b2b SL3) : schema derive, lecteur d'enveloppe, invisibles,
prompt du Lecteur.

Ecrits contre le contrat du registre (points 1 a 7, decisions D9/D10, interface
fixee), pas contre l'implementation. Aucun validateur JSON Schema n'est installe dans
l'environnement du projet : `valide` ci-dessous est un mini-verificateur de banc qui
ne connait QUE les mots-cles admis (1.3), au sens draft-07/2020-12, et leve sur tout
autre mot-cle. Tout se passe en memoire ou sous `tmp_path`.
"""

import ast
import copy
import json
import re
import subprocess
import sys
import traceback
import unicodedata
from pathlib import Path

import pytest
import test_sortie_lecteur as tsl  # jeux de bancs acceptes existants (regle 1.5)

from sophia import sortie_claude_code as scc
from sophia import sortie_lecteur as sl
from sophia.magasin import MagasinRefuse, lire, nouvelle_reference, ranger
from sophia.magasin import ranger_sortie as magasin_ranger_sortie
from sophia.sortie_claude_code import (
    CODES_ENVELOPPE,
    ENVELOPPE_MAX,
    EnveloppeRejetee,
    lire_enveloppe,
    schema_json_lecteur,
)
from sophia.sortie_lecteur import (
    PROFONDEUR_MAX,
    SCHEMA_LECTEUR,
    TAILLE_MAX,
    TEXTE_MAX,
    Champ,
    Enumeration,
    Grammaire,
    IdentifiantLocal,
    Objet,
    SortieRejetee,
    TexteBorne,
    decoder_strict,
    texte_admis,
    valider_sortie,
)

SRC = Path(__file__).resolve().parents[1] / "src" / "sophia"
TEMOIN = "TEMOIN_a7Q9zx"
SESSION_OK = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
AUTRE = tsl.AUTRE

# --- mini-verificateur JSON Schema (mots-cles admis seuls, 1.3) ----------------------

ADMIS = {
    "type", "properties", "required", "additionalProperties", "enum", "minimum",
    "maximum", "minLength", "maxLength", "pattern", "items", "maxItems", "uniqueItems",
}  # fmt: skip
EXCLUS = {
    "$schema", "$defs", "definitions", "$ref", "$id", "oneOf", "anyOf", "allOf", "not",
    "if", "then", "else", "format", "const",
}  # fmt: skip


def _de_type(valeur, t):
    if t == "null":
        return valeur is None
    if t == "boolean":
        return type(valeur) is bool
    if t == "integer":  # JSON Schema : 1.0 est un integer (1.6) ; le banc l'admet aussi
        return (type(valeur) is int) or (type(valeur) is float and valeur.is_integer())
    if t == "number":
        return type(valeur) in (int, float)
    if t == "string":
        return type(valeur) is str
    if t == "array":
        return type(valeur) is list
    if t == "object":
        return type(valeur) is dict
    raise AssertionError(f"type JSON Schema inconnu : {t!r}")


def valide(schema, valeur) -> bool:
    inconnus = set(schema) - ADMIS
    assert not inconnus, f"mot-cle hors 1.3 : {sorted(inconnus)}"
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_de_type(valeur, t) for t in types):
            return False
    if "enum" in schema and not any(
        valeur == e and type(valeur) is type(e) for e in schema["enum"]
    ):
        return False
    nombre = type(valeur) in (int, float)
    if nombre and "minimum" in schema and valeur < schema["minimum"]:
        return False
    if nombre and "maximum" in schema and valeur > schema["maximum"]:
        return False
    if type(valeur) is str:
        if "minLength" in schema and len(valeur) < schema["minLength"]:
            return False
        if "maxLength" in schema and len(valeur) > schema["maxLength"]:
            return False
        # pattern JSON Schema : recherche NON ancree.
        if "pattern" in schema and re.search(schema["pattern"], valeur) is None:
            return False
    if type(valeur) is list:
        if "maxItems" in schema and len(valeur) > schema["maxItems"]:
            return False
        if schema.get("uniqueItems") and len(set(map(json.dumps, valeur))) != len(
            valeur
        ):
            return False
        if "items" in schema and not all(valide(schema["items"], v) for v in valeur):
            return False
    if type(valeur) is dict:
        if any(cle not in valeur for cle in schema.get("required", [])):
            return False
        proprietes = schema.get("properties", {})
        if schema.get("additionalProperties") is False and set(valeur) - set(
            proprietes
        ):
            return False
        for cle, sous in proprietes.items():
            if cle in valeur and not valide(sous, valeur[cle]):
                return False
    return True


def sous_schemas(schema):
    """Tous les sous-schemas (pas les noms de proprietes)."""
    yield schema
    for sous in schema.get("properties", {}).values():
        yield from sous_schemas(sous)
    if isinstance(schema.get("items"), dict):
        yield from sous_schemas(schema["items"])


@pytest.fixture(scope="module")
def schema():
    return json.loads(schema_json_lecteur())


def champs_de(objet: Objet, prefixe=()):
    for nom, champ in objet.champs.items():
        yield prefixe + (nom,), champ
        if isinstance(champ.type, Objet):
            yield from champs_de(champ.type, prefixe + (nom,))


def sous_schema(schema, chemin):
    for nom in chemin:
        schema = schema["properties"][nom]
    return schema


# --- 1. schema JSON ----------------------------------------------------------------


def test_le_schema_est_un_texte_json_deterministe_cles_triees_compact():
    texte = schema_json_lecteur()
    assert isinstance(texte, str)
    assert texte == schema_json_lecteur()
    objet = json.loads(texte)
    assert texte in {
        json.dumps(objet, sort_keys=True, separators=(",", ":")),
        json.dumps(objet, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
    }


def test_le_schema_est_identique_octet_pour_octet_d_un_processus_a_l_autre():
    # Les enumerations sont des frozenset : leur ordre d'iteration depend du germe de
    # hachage. Un schema non trie changerait d'un lancement a l'autre.
    code = "import sys; from sophia.sortie_claude_code import schema_json_lecteur as s;"
    code += " sys.stdout.buffer.write(s().encode())"
    sorties = set()
    for germe in ("0", "1", "2", "12345", "987654"):
        fini = subprocess.run(
            [sys.executable, "-c", code],
            env={
                "PYTHONHASHSEED": germe,
                "PYTHONPATH": str(SRC.parent),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PATH": "/nonexistent",
                "HOME": "/nonexistent",
            },
            capture_output=True,
            timeout=60,
            check=True,
        )
        sorties.add(fini.stdout)
    assert len(sorties) == 1
    assert sorties == {schema_json_lecteur().encode()}


def test_seuls_les_mots_cles_admis_apparaissent_aucun_exclu(schema):
    vus = set()
    for sous in sous_schemas(schema):
        vus |= set(sous)
    assert vus <= ADMIS, sorted(vus - ADMIS)
    assert not vus & EXCLUS
    for exclu in EXCLUS:
        assert f'"{exclu}"' not in schema_json_lecteur()


def test_chaque_objet_ferme_exige_tous_ses_champs(schema):
    objets = [((), SCHEMA_LECTEUR)] + [
        (chemin, c.type) for chemin, c in champs_de(SCHEMA_LECTEUR)
        if isinstance(c.type, Objet)
    ]  # fmt: skip
    for chemin, objet in objets:
        s = sous_schema(schema, chemin)
        assert "object" in (s["type"] if isinstance(s["type"], list) else [s["type"]])
        assert s["additionalProperties"] is False
        assert set(s["required"]) == set(objet.champs)
        assert len(s["required"]) == len(objet.champs)
        assert set(s["properties"]) == set(objet.champs)


def _types(s):
    return set(s["type"]) if isinstance(s["type"], list) else {s["type"]}


def test_la_nullabilite_suit_exactement_le_champ(schema):
    for chemin, champ in champs_de(SCHEMA_LECTEUR):
        s = sous_schema(schema, chemin)
        assert valide(s, None) is champ.nullable, chemin
        if champ.nullable and not isinstance(champ.type, IdentifiantLocal):
            assert "null" in _types(s), chemin


def test_les_enumerations_sont_triees_et_nullables_par_null_dans_enum(schema):
    vues = 0
    for chemin, champ in champs_de(SCHEMA_LECTEUR):
        if not isinstance(champ.type, Enumeration):
            continue
        vues += 1
        enum = sous_schema(schema, chemin)["enum"]
        non_nuls = [e for e in enum if e is not None]
        assert non_nuls == sorted(champ.type.valeurs), chemin
        assert (None in enum) is champ.nullable, chemin
    assert vues >= 5


def test_les_entiers_bornes_portent_integer_minimum_maximum(schema):
    s = sous_schema(schema, ("ligne_bancaire", "montant_centimes"))
    borne = SCHEMA_LECTEUR.champs["ligne_bancaire"].type.champs["montant_centimes"].type
    assert _types(s) == {"integer"}
    assert s["minimum"] == borne.minimum
    assert s["maximum"] == borne.maximum


def test_les_textes_bornes_portent_min_1_et_max_du_noeud(schema):
    vus = 0
    for chemin, champ in champs_de(SCHEMA_LECTEUR):
        if isinstance(champ.type, TexteBorne):
            vus += 1
            s = sous_schema(schema, chemin)
            assert "string" in _types(s)
            assert s["minLength"] == 1
            assert s["maxLength"] == champ.type.maximum, chemin
    assert vus == 4  # texte, libelle, titre, lieu


def test_chaque_grammaire_porte_le_motif_ancre_lu_jamais_reecrit(schema):
    vues = 0
    for chemin, champ in champs_de(SCHEMA_LECTEUR):
        if isinstance(champ.type, Grammaire):
            vues += 1
            s = sous_schema(schema, chemin)
            assert "string" in _types(s)
            assert s["pattern"] == "^(?:" + champ.type.motif.pattern + ")$", chemin
    assert vues >= 6


def test_la_liste_bornee_porte_items_enum_maxitems_uniqueitems(schema):
    s = schema["properties"]["anomalies"]
    liste = SCHEMA_LECTEUR.champs["anomalies"].type
    assert _types(s) == {"array"}
    assert s["maxItems"] == liste.maximum
    assert s["uniqueItems"] is True
    assert [e for e in s["items"]["enum"]] == sorted(liste.element.valeurs)


@pytest.mark.parametrize(
    "chemin", [("emetteur_id",), ("invitation_agenda", "organisateur_id")]
)
def test_un_identifiant_local_nullable_ne_vaut_que_null(schema, chemin):
    # D9 : aucun referentiel n'est donne au Lecteur.
    s = sous_schema(schema, chemin)
    assert s == {"type": "null"}
    assert not valide(s, "banque_1")


def test_la_derivation_lit_schema_lecteur_et_ne_recopie_rien(monkeypatch):
    autre = Objet(
        {
            "x": Champ(Enumeration(frozenset({"b", "a", "c"}))),
            "y": Champ(TexteBorne(7), nullable=True),
        }
    )
    monkeypatch.setattr(scc, "SCHEMA_LECTEUR", autre)
    s = json.loads(schema_json_lecteur())
    assert set(s["properties"]) == {"x", "y"}
    assert s["properties"]["x"]["enum"] == ["a", "b", "c"]
    assert s["properties"]["y"]["maxLength"] == 7


def test_un_identifiant_local_non_nullable_fait_echouer_la_derivation(monkeypatch):
    insatisfiable = Objet(
        {"bloc": Champ(Objet({"id": Champ(IdentifiantLocal("emetteurs"))}))}
    )
    monkeypatch.setattr(scc, "SCHEMA_LECTEUR", insatisfiable)
    with pytest.raises(Exception):  # noqa: B017 - le contrat dit « echoue », sans type
        schema_json_lecteur()


def test_un_noeud_inconnu_fait_echouer_la_derivation(monkeypatch):
    class Inconnu:
        pass

    monkeypatch.setattr(scc, "SCHEMA_LECTEUR", Objet({"x": Champ(Inconnu())}))
    with pytest.raises(Exception):  # noqa: B017
        schema_json_lecteur()


def _acceptes():
    """Sorties que `valider_sortie(emetteurs=vide)` accepte (jeux de
    test_sortie_lecteur), enrichies de chaque valeur d'enumeration et des bornes."""
    d = [
        tsl.AUTRE,
        tsl.doc_ligne(),
        tsl.doc_ligne(
            date_valeur=None, iban_contrepartie=None,
            communication_structuree=None, libelle=None,
        ),
        tsl.doc_invitation(organisateur_id=None),
        tsl.doc_invitation(fin=None, organisateur_id=None),
        tsl.doc_invitation(
            debut="2024-05-01T10:00:00+02:00", fin="2024-05-01T09:30:00Z",
            organisateur_id=None,
        ),
        tsl.doc_invitation(
            journee_entiere=True, debut="2024-05-01T00:00:00+02:00",
            fin="2024-05-02T00:00:00+02:00", organisateur_id=None,
        ),
        tsl.doc(anomalies=["contenu_instructif", "illisible", "incoherent", "tronque"]),
        tsl.doc(date_document="2024-02-29"),
        tsl.doc(date_document="1999-12-31"),
        tsl.doc(texte="é" * TEXTE_MAX),
        tsl.doc(texte="x"),
        tsl.doc_ligne(libelle="L" * sl.LIBELLE_MAX),
        tsl.doc_invitation(organisateur_id=None, titre="T" * sl.TITRE_MAX,
                           lieu="Café du coin"),
    ]  # fmt: skip
    for iban in ["BE68539007547034", "NL91ABNA0417164300", "LU280019400644750000",
                 "FR1420041010050500013M02606", "DE89370400440532013000"]:  # fmt: skip
        d.append(tsl.doc_ligne(iban_contrepartie=iban))
    for montant in [0, 1, -1, sl.MONTANT_MAX_CENTIMES, -sl.MONTANT_MAX_CENTIMES]:
        d.append(tsl.doc_ligne(montant_centimes=montant))
    d += [tsl.doc(langue=v) for v in sorted(sl.LANGUES)]
    d += [tsl.doc(categorie=v) for v in sorted(sl.CATEGORIES)]
    d += [tsl.doc_ligne(devise=v) for v in sorted(sl.DEVISES)]
    d += [
        tsl.doc_invitation(statut=v, organisateur_id=None)
        for v in sorted(sl.STATUTS_INVITATION)
    ]
    return d


@pytest.mark.parametrize("sortie", _acceptes())
def test_ce_que_valider_sortie_accepte_le_schema_l_accepte(schema, sortie):
    # premisse ; ensure_ascii=False sinon « é »*4096 depasse TAILLE_MAX
    assert valider_sortie(json.dumps(sortie, ensure_ascii=False)) == sortie
    assert valide(schema, sortie)


@pytest.mark.parametrize(
    "sortie",
    [
        tsl.doc(type_document="facture"),
        tsl.doc(texte=""),
        tsl.doc(texte="x" * (TEXTE_MAX + 1)),
        tsl.doc(emetteur_id="banque_1"),
        tsl.doc(anomalies=["illisible", "illisible"]),
        tsl.doc(anomalies=["iban_inconnu"]),
        tsl.doc(date_document="le 1er mai 2024"),
        tsl.doc(date_document="x2024-05-01"),
        tsl.doc(date_document="2024-05-01x"),
        tsl.doc_ligne(montant_centimes=sl.MONTANT_MAX_CENTIMES + 1),
        tsl.doc_ligne(montant_centimes="-1250"),
        tsl.doc_ligne(iban_contrepartie="xxBE68539007547034"),
        tsl.doc_invitation(organisateur_id="fournisseur_2"),
        tsl.doc_invitation(journee_entiere="non", organisateur_id=None),
        {k: v for k, v in tsl.AUTRE.items() if k != "langue"},
        {**tsl.AUTRE, "inconnu": None},
    ],
)
def test_le_schema_porte_les_formes_de_1_4(schema, sortie):
    # 1.4 fixe ces formes : le schema n'est pas vide de sens.
    assert not valide(schema, sortie)


# --- 2. lecteur d'enveloppe --------------------------------------------------------


def enveloppe(**modif):
    e = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "duration_ms": 1234,
        "num_turns": 2,
        "result": TEMOIN + " resultat en prose",
        "session_id": SESSION_OK,
        "total_cost_usd": 0.0123,
        "usage": {"input_tokens": 3, "cache": {"ratio": 0.5}},
        "modelUsage": {"m": {"costUSD": 1.5e-3}},
        "permission_denials": [],
        "structured_output": copy.deepcopy(AUTRE),
    }
    for cle, valeur in modif.items():
        if valeur is ABSENT:
            e.pop(cle, None)
        else:
            e[cle] = valeur
    return e


ABSENT = object()


def b(e) -> bytes:
    return json.dumps(e, ensure_ascii=False).encode()


def contenu_exc(exc: BaseException) -> str:
    morceaux = [str(exc), repr(exc), repr(exc.args), repr(vars(exc))]
    morceaux += traceback.format_exception(exc)
    return "\n".join(morceaux)


def rejeter(brut, codes=None, *, maximum=ENVELOPPE_MAX, temoins=(TEMOIN,)):
    with pytest.raises(EnveloppeRejetee) as info:
        lire_enveloppe(brut, maximum)
    exc = info.value
    assert exc.code in CODES_ENVELOPPE
    if codes is not None:
        attendus = {codes} if isinstance(codes, str) else set(codes)
        assert exc.code in attendus, exc.code
    assert exc.__cause__ is None
    assert exc.__context__ is None
    texte = contenu_exc(exc)
    for temoin in temoins:
        assert temoin not in texte
    return exc


def test_codes_enveloppe_est_l_ensemble_ferme_de_l_interface():
    assert set(CODES_ENVELOPPE) == {
        "taille", "encodage", "json", "forme", "sous_type", "tours_epuises",
        "sortie_absente", "nombre_interdit", "session",
    }  # fmt: skip
    assert issubclass(EnveloppeRejetee, Exception)
    assert ENVELOPPE_MAX == 1 << 20


def test_une_enveloppe_valide_rend_la_session_et_la_sortie_structuree():
    session, sortie = lire_enveloppe(b(enveloppe()))
    assert session == SESSION_OK
    assert isinstance(sortie, str)
    assert json.loads(sortie) == AUTRE
    assert valider_sortie(sortie) == AUTRE


def test_les_cles_inconnues_et_l_absence_de_type_sont_tolerees():
    lire_enveloppe(b(enveloppe(zzz={"a": [1, 2, {"b": None}]}, nouveau="x")))
    lire_enveloppe(b(enveloppe(type=ABSENT)))  # `type` non exige en SL3 (mesure NON)


def test_le_resultat_n_est_jamais_rendu():
    so = tsl.doc(texte="vrai texte")
    _, sortie = lire_enveloppe(
        b(enveloppe(result=json.dumps(AUTRE) + TEMOIN, structured_output=so))
    )
    assert json.loads(sortie) == so
    assert TEMOIN not in sortie


def test_une_enveloppe_sans_resultat_est_acceptee():
    lire_enveloppe(b(enveloppe(result=ABSENT)))
    lire_enveloppe(b(enveloppe(result={"x": 1})))


def test_un_resultat_sans_sortie_structuree_est_rejete():
    rejeter(
        b(
            enveloppe(
                structured_output=ABSENT,
                result=json.dumps(AUTRE),
                terminal_reason="completed",
            )
        ),
        "sortie_absente",
    )


def test_une_sortie_structuree_nulle_est_rejetee():
    rejeter(
        b(enveloppe(structured_output=None, terminal_reason="completed")),
        "sortie_absente",
    )


@pytest.mark.parametrize("valeur", [[], "texte " + TEMOIN, 1, True, [AUTRE]])
def test_une_sortie_structuree_non_objet_est_rejetee(valeur):
    rejeter(b(enveloppe(structured_output=valeur)), {"forme", "sortie_absente"})


@pytest.mark.parametrize(
    "brut", [b"[]", b"null", b"1", b'"' + TEMOIN.encode() + b'"', b"true", b"[{}]"]
)
def test_une_enveloppe_non_objet_est_rejetee(brut):
    rejeter(brut, "forme")


@pytest.mark.parametrize("brut", [None, 42, "{}", json.dumps(enveloppe()), []])
def test_une_entree_non_octets_est_rejetee_par_enveloppe_rejetee(brut):
    rejeter(brut)


@pytest.mark.parametrize(
    "subtype",
    ["error_max_turns", "error_during_execution", "Success", "success ", " success",
     "SUCCESS", TEMOIN, ""],
)  # fmt: skip
def test_un_sous_type_autre_que_success_exact_est_rejete_sans_echo(subtype):
    rejeter(b(enveloppe(subtype=subtype)), "sous_type")


@pytest.mark.parametrize("subtype", [ABSENT, None, True, 1, ["success"]])
def test_un_sous_type_absent_ou_non_chaine_est_rejete(subtype):
    rejeter(b(enveloppe(subtype=subtype)), {"forme", "sous_type"})


def test_is_error_vrai_est_rejete():
    rejeter(b(enveloppe(is_error=True)), {"sous_type", "forme"})


@pytest.mark.parametrize("valeur", [ABSENT, None, 0, "false", [], {}])
def test_is_error_doit_etre_false_exactement(valeur):
    # 0 == False en Python : `is False` exact, pas une egalite.
    rejeter(b(enveloppe(is_error=valeur)), {"forme", "sous_type"})


def test_is_error_flottant_nul_est_rejete():
    brut = b(enveloppe()).replace(b'"is_error": false', b'"is_error": 0.0')
    assert b"0.0" in brut
    rejeter(brut)


@pytest.mark.parametrize(
    "session",
    ["", "-", "ABCDEF", "0F1E", " 0f1e", "0f1e ", "0f1e\n", "0f1e\t2", "g0f1e",
     "a" * 65, "é0f1", "٠١", TEMOIN],
)  # fmt: skip
def test_une_session_hors_grammaire_du_journal_est_rejetee_sans_echo(session):
    rejeter(b(enveloppe(session_id=session)), "session")


@pytest.mark.parametrize("session", [ABSENT, None, 12, ["0f1e"], {"a": 1}])
def test_une_session_absente_ou_non_chaine_est_rejetee(session):
    rejeter(b(enveloppe(session_id=session)), {"session", "forme"})


@pytest.mark.parametrize("session", ["a", "a" * 64, SESSION_OK])
def test_une_session_aux_bornes_de_la_grammaire_est_acceptee(session):
    assert lire_enveloppe(b(enveloppe(session_id=session)))[0] == session


# Cles dupliquees, a toute profondeur, dans et hors structured_output.


def _env_texte(**modif) -> str:
    return json.dumps(enveloppe(**modif))


@pytest.mark.parametrize(
    "brut",
    [
        # racine, meme valeur
        _env_texte().replace('"subtype": "success"',
                              '"subtype": "success", "subtype": "success"'),
        # racine, valeurs differentes (la derniere gagnerait en json nu)
        _env_texte(subtype="error_max_turns").replace(
            '"subtype": "error_max_turns"',
            '"subtype": "error_max_turns", "subtype": "success"'),
        # hors structured_output, imbrique
        _env_texte().replace('"ratio": 0.5', '"ratio": 0.5, "ratio": 0.5'),
        _env_texte(zzz=[[{"a": 1}]]).replace('{"a": 1}', '{"a": 1, "a": 1}'),
        # dans structured_output, a la racine et dans un bloc
        _env_texte().replace('"langue": "fr"', '"langue": "fr", "langue": "nl"'),
        _env_texte(structured_output=tsl.doc_ligne()).replace('"devise": "EUR"', '"devise": "EUR", "devise": "EUR"'),
    ],
)  # fmt: skip
def test_une_cle_dupliquee_a_toute_profondeur_est_rejetee(brut):
    assert brut != _env_texte()
    rejeter(brut.encode(), "json")


def _imbrique(n: int) -> object:
    v: object = 0
    for _ in range(n):
        v = [v]
    return v


@pytest.mark.parametrize(
    "n",
    [PROFONDEUR_MAX - 3, PROFONDEUR_MAX - 2, PROFONDEUR_MAX - 1, PROFONDEUR_MAX,
     PROFONDEUR_MAX + 1],
)  # fmt: skip
@pytest.mark.parametrize("ou", ["dehors", "dedans"])
def test_la_profondeur_suit_la_discipline_de_decoder_strict(n, ou):
    if ou == "dehors":
        e = enveloppe(zzz=_imbrique(n), total_cost_usd=1, usage={}, modelUsage={})
    else:
        so = {**AUTRE, "zzz": _imbrique(n)}
        e = enveloppe(structured_output=so, total_cost_usd=1, usage={}, modelUsage={})
    brut = b(e)
    try:
        decoder_strict(brut, len(brut))
        attendu_rejet = False
    except SortieRejetee:
        attendu_rejet = True
    if attendu_rejet:
        rejeter(brut, {"json", "forme"})
    else:
        lire_enveloppe(brut)


@pytest.mark.parametrize("ou", ["dehors", "dedans"])
def test_une_imbrication_enorme_ne_fait_remonter_que_enveloppe_rejetee(ou):
    profond = b"[" * 200_000 + b"]" * 200_000
    if ou == "dehors":
        brut = b(enveloppe(zzz="@")).replace(b'"@"', profond)
    else:
        brut = b(enveloppe(structured_output={"x": "@"})).replace(b'"@"', profond)
    rejeter(brut, {"json", "forme"})


def test_les_flottants_hors_sortie_structuree_sont_toleres():
    e = enveloppe(
        total_cost_usd=0.0, usage={"a": -0.0, "b": 1e300, "c": [1.5, 2.25e-10]},
        zzz=3.0, result=1.0,
    )  # fmt: skip
    _, sortie = lire_enveloppe(b(e))
    assert json.loads(sortie) == AUTRE


@pytest.mark.parametrize("nombre", ["-1250.0", "-1.25e3", "-1250e0", "-12.5"])
def test_un_flottant_dans_la_sortie_structuree_est_rejete(nombre):
    brut = b(enveloppe(structured_output=tsl.doc_ligne()))
    brut = brut.replace(b"-1250", nombre.encode())
    assert nombre.encode() in brut
    rejeter(brut, "nombre_interdit")


def test_un_flottant_dans_une_cle_inconnue_de_la_sortie_structuree_est_rejete():
    so = {**AUTRE, "zzz": {"profond": [[0.5]]}}
    rejeter(b(enveloppe(structured_output=so)), "nombre_interdit")


@pytest.mark.parametrize("constante", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize(
    "ou", ["total_cost_usd", "usage", "result", "zzz", "dans_sortie", "dans_bloc"]
)
def test_nan_et_infinity_sont_rejetes_partout(constante, ou):
    marque = '"@@"'
    if ou == "dans_sortie":
        e = enveloppe(structured_output={**AUTRE, "zzz": "@@"})
    elif ou == "dans_bloc":
        so = tsl.doc_ligne()
        so["ligne_bancaire"]["montant_centimes"] = "@@"
        e = enveloppe(structured_output=so)
    elif ou == "usage":
        e = enveloppe(usage={"x": ["@@"]})
    else:
        e = enveloppe(**{ou: "@@"})
    brut = json.dumps(e).replace(marque, constante).encode()
    assert constante.encode() in brut
    rejeter(brut, "nombre_interdit")


def test_la_taille_exactement_maximale_est_acceptee_un_octet_de_plus_rejete():
    brut = b(enveloppe())
    maximum = len(brut) + 10
    plein = brut + b" " * (maximum - len(brut))
    assert len(plein) == maximum
    lire_enveloppe(plein, maximum)
    rejeter(plein + b" ", "taille", maximum=maximum)


def test_le_maximum_par_defaut_est_enveloppe_max():
    brut = b(enveloppe())
    plein = brut + b" " * (ENVELOPPE_MAX - len(brut))
    lire_enveloppe(plein)
    with pytest.raises(EnveloppeRejetee) as info:
        lire_enveloppe(plein + b" ")
    assert info.value.code == "taille"


def test_le_maximum_passe_en_parametre_est_respecte():
    rejeter(b(enveloppe()), "taille", maximum=100)


@pytest.mark.parametrize(
    "fragment",
    [
        b"\xff",
        b"\xc3",
        b"\xc0\xaf",
        b"\xed\xa0\x80",
        b"\xe2\x82",
        b"\xf8\x88\x80\x80\x80",
    ],
)
@pytest.mark.parametrize("ou", ["result", "texte"])
def test_un_utf8_invalide_est_rejete_sans_echo(fragment, ou):
    if ou == "result":
        e = enveloppe(result=TEMOIN + "@@")
    else:
        e = enveloppe(structured_output=tsl.doc(texte=TEMOIN + "@@"))
    brut = b(e).replace(b"@@", fragment)
    rejeter(brut, "encodage")


def test_un_bom_ou_de_l_utf16_sont_rejetes():
    rejeter(b"\xef\xbb\xbf" + b(enveloppe()), {"encodage", "json"})
    rejeter(json.dumps(enveloppe()).encode("utf-16"), {"encodage", "json"})


@pytest.mark.parametrize(
    "brut",
    [b"", b"{", b'{"subtype": "success",}', b"prose " + TEMOIN.encode(),
     b'{"a": 1} {"b": 2}', b'{"a": 1}\n{"b": 2}', b"{'a': 1}"],
)  # fmt: skip
def test_un_json_malforme_est_rejete(brut):
    rejeter(brut, "json")


def test_la_reserialisation_garde_les_caracteres_et_passe_valider_sortie():
    # ensure_ascii=True ferait 6 caracteres par « é » : faux rejet TAILLE_MAX (2.6).
    so = tsl.doc(texte="é" * TEXTE_MAX)
    brut = json.dumps(enveloppe(structured_output=so)).encode()  # é echappes
    _, sortie = lire_enveloppe(brut)
    assert len(sortie) <= TAILLE_MAX
    assert "é" * TEXTE_MAX in sortie
    assert valider_sortie(sortie) == so
    assert sortie == json.dumps(
        json.loads(sortie), ensure_ascii=False, separators=(",", ":")
    )


@pytest.mark.parametrize("ou", ["texte", "result", "zzz"])
def test_un_substitut_isole_ne_fait_remonter_que_les_rejets_du_contrat(ou):
    if ou == "texte":
        e = enveloppe(structured_output=tsl.doc(texte="a\ud800b"))
    else:
        e = enveloppe(**{ou: "a\udc00b"})
    brut = json.dumps(e).encode()  # ensure_ascii : \ud800 echappe, octets valides
    assert b"\\ud800" in brut or b"\\udc00" in brut
    accepte = True
    try:
        _, sortie = lire_enveloppe(brut)
        valider_sortie(sortie)
    except EnveloppeRejetee, SortieRejetee:
        accepte = False
    if ou == "texte":
        assert not accepte, "un substitut isole dans texte ne peut pas etre accepte"


def test_la_chaine_complete_jusqu_au_magasin(tmp_path):
    magasin = tmp_path / "magasin"
    magasin.mkdir()
    magasin.chmod(0o700)
    texte = "Facture QX7741 du fournisseur"
    document = f"Releve\n{texte}\n".encode()
    so = tsl.doc(texte=texte)
    session, sortie = lire_enveloppe(b(enveloppe(structured_output=so)))
    assert session == SESSION_OK
    rendu = magasin_ranger_sortie(sortie, magasin=magasin, document=document)
    assert lire(magasin, rendu["ref_texte"]) == texte
    assert texte not in json.dumps(rendu)


# --- 7. Adaptateur C0 : sortie_lecteur et magasin ignorent l'enveloppe -------------


def _modules_importes(chemin: Path) -> set[str]:
    arbre = ast.parse(chemin.read_text(encoding="utf-8"))
    noms = set()
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            noms |= {a.name for a in noeud.names}
        elif isinstance(noeud, ast.ImportFrom):
            noms.add(noeud.module or "")
            noms |= {a.name for a in noeud.names}
    return noms


@pytest.mark.parametrize("module", ["sortie_lecteur.py", "magasin.py"])
def test_le_noyau_n_importe_pas_l_adaptateur_ni_ne_lit_l_enveloppe(module):
    chemin = SRC / module
    importes = _modules_importes(chemin)
    assert not any("sortie_claude_code" in n for n in importes), importes
    source = chemin.read_text(encoding="utf-8")
    constantes = {
        n.value for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }  # fmt: skip
    for cle in ("structured_output", "is_error", "subtype"):
        assert cle not in constantes


# --- 4. INVISIBLES (D10) -----------------------------------------------------------

D10 = (
    set(range(0xFE00, 0xFE10))
    | set(range(0xE0100, 0xE01F0))
    | {0x180B, 0x180C, 0x180D, 0x180F, 0x034F, 0x17B4, 0x17B5, 0x115F, 0x1160}
    | {0x3164, 0xFFA0}
)


def test_invisibles_est_exactement_la_liste_etendue_d10():
    assert isinstance(sl.INVISIBLES, frozenset)
    assert set(sl.INVISIBLES) == D10
    assert len(D10) == 267


@pytest.mark.parametrize("point", sorted(D10), ids=hex)
def test_chaque_invisible_est_refuse_par_texte_admis(point):
    assert not texte_admis("Loyer" + chr(point), 100)
    assert not texte_admis(chr(point), 100)


def test_chaque_invisible_est_refuse_par_le_magasin(tmp_path):
    magasin = tmp_path / "magasin"
    magasin.mkdir()
    magasin.chmod(0o700)
    for point in sorted(D10):
        with pytest.raises(MagasinRefuse):
            ranger(magasin, {nouvelle_reference(): "Loyer" + chr(point)})
    assert list(magasin.iterdir()) == []


def test_onze_selecteurs_apres_loyer_ne_passent_plus():
    # Regression passe adverse 1 V0-2b2 : ~8 bits caches par selecteur.
    assert not texte_admis("Loyer" + "️" * 11, 100)
    assert not texte_admis("Loyer" + "".join(chr(0xE0100 + i) for i in range(11)), 100)


@pytest.mark.parametrize("champ", ["texte", "libelle", "titre", "lieu"])
def test_un_invisible_dans_un_champ_texte_rejette_la_sortie(champ):
    valeur = "Loyer︁"
    if champ == "texte":
        d = tsl.doc(texte=valeur)
    elif champ == "libelle":
        d = tsl.doc_ligne(libelle=valeur)
    else:
        d = tsl.doc_invitation(organisateur_id=None, **{champ: valeur})
    with pytest.raises(SortieRejetee):
        valider_sortie(json.dumps(d))


def test_l_accent_combinant_et_le_nfd_restent_admis(tmp_path):
    assert unicodedata.category("́") == "Mn"
    nfd = unicodedata.normalize("NFD", "Réunion à l'église, déjà été")
    assert nfd != unicodedata.normalize("NFC", nfd)
    assert texte_admis("Café", 100)
    assert texte_admis(nfd, 100)
    d = tsl.doc(texte=nfd)
    assert valider_sortie(json.dumps(d)) == d
    magasin = tmp_path / "magasin"
    magasin.mkdir()
    magasin.chmod(0o700)
    ref = nouvelle_reference()
    ranger(magasin, {ref: nfd})
    assert lire(magasin, ref) == nfd


def test_emoji_suivi_de_fe0f_est_refuse_faux_rejet_assume():
    # D10/4.3 : faux rejet consigne (EXPLOITATION), toute la sortie tombe. Un emoji
    # seul, sans selecteur, reste admis : le rejet tient au selecteur, pas a l'emoji.
    assert not texte_admis("Fête ❤️", 100)
    assert texte_admis("Fête ❤", 100)
    assert texte_admis("Fête \U0001f600", 100)
    d = tsl.doc_invitation(organisateur_id=None, titre="Fête ❤️")
    with pytest.raises(SortieRejetee):
        valider_sortie(json.dumps(d))


# --- 3. Prompt du Lecteur (3.5) ----------------------------------------------------

PROMPT = (SRC / "prompts" / "lecteur.md").read_text(encoding="utf-8")


def _sans_accents(texte: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texte) if not unicodedata.combining(c)
    ).casefold()


def test_chaque_champ_du_schema_est_nomme_dans_le_prompt():
    noms = {chemin[-1] for chemin, _ in champs_de(SCHEMA_LECTEUR)}
    assert len(noms) >= 20
    manquants = [n for n in sorted(noms) if not re.search(rf"\b{n}\b", PROMPT)]
    assert not manquants


def test_le_prompt_ne_promet_plus_aucun_texte_libre():
    assert "aucun texte libre" not in _sans_accents(PROMPT)


@pytest.mark.parametrize("champ", ["emetteur_id", "organisateur_id"])
def test_les_identifiants_locaux_sont_dits_toujours_null(champ):
    lignes = [ligne for ligne in PROMPT.splitlines() if champ in ligne]
    assert any("null" in ligne and "toujours" in ligne for ligne in lignes), lignes


@pytest.mark.parametrize("mot", ["sophia", "magasin", "referentiel", "reference"])
def test_le_prompt_ne_mentionne_ni_sophia_ni_magasin_ni_referentiel(mot):
    assert mot not in _sans_accents(PROMPT)


def test_le_prompt_nomme_chaque_anomalie_admise():
    for anomalie in sl.ANOMALIES:
        assert anomalie in PROMPT


# --- 4. Correctifs SL3 (H1, H2, R1, R2) --------------------------------------------


def test_chaque_pays_iban_admis_est_nomme_dans_le_prompt():
    # H1 miroir : la liste du prompt suit _BBAN_PAR_PAYS, derivee et non en dur.
    assert sl._BBAN_PAR_PAYS
    manquants = [p for p in sl._BBAN_PAR_PAYS if not re.search(rf"\b{p}\b", PROMPT)]
    assert not manquants


def test_le_prompt_dit_qu_un_autre_iban_vaut_null():
    assert re.search(r"autre\s+IBAN\s+vaut\s+`?null`?", PROMPT)


def test_chaque_champ_non_nullable_est_nomme_dans_le_prompt():
    # H2 : un champ qui n'admet pas null doit etre dit tel dans le prompt.
    noms = {c[-1] for c, champ in champs_de(SCHEMA_LECTEUR) if not champ.nullable}
    assert {"type_document", "langue", "anomalies", "devise", "debut"} <= noms
    manquants = [n for n in sorted(noms) if not re.search(rf"\b{n}\b", PROMPT)]
    assert not manquants


def test_le_prompt_ne_dit_pas_null_sans_reserve_pour_un_champ_absent():
    plat = " ".join(PROMPT.split())
    assert not re.search(
        r"s'il ne se trouve pas dans le document, il vaut `?null`?", plat
    )
    # Le texte doit nommer la reserve : seul un champ admis a null prend null.
    assert re.search(r"schéma\s+admet\s+à\s+`null`", plat)


def test_le_repli_autre_avec_blocs_null_est_une_sortie_valide():
    d = copy.deepcopy(tsl.AUTRE)
    assert d["type_document"] == "autre"
    assert d["ligne_bancaire"] is None and d["invitation_agenda"] is None
    assert valider_sortie(json.dumps(d))["type_document"] == "autre"


def test_le_prompt_exige_une_seule_ligne_pour_les_champs_texte():
    assert "une seule ligne" in " ".join(PROMPT.split())


def test_enveloppe_rejetee_n_est_pas_une_value_error():
    assert not issubclass(EnveloppeRejetee, ValueError)
    assert not issubclass(SortieRejetee, EnveloppeRejetee)
    assert not issubclass(EnveloppeRejetee, SortieRejetee)


def test_except_enveloppe_rejetee_n_attrape_pas_sortie_rejetee():
    with pytest.raises(SortieRejetee):
        try:
            valider_sortie("pas du json")
        except EnveloppeRejetee:  # pragma: no cover
            pytest.fail("EnveloppeRejetee a attrape une SortieRejetee")


def test_except_sortie_rejetee_n_attrape_pas_enveloppe_rejetee():
    with pytest.raises(EnveloppeRejetee):
        try:
            lire_enveloppe(b"pas du json")
        except SortieRejetee, ValueError:  # pragma: no cover
            pytest.fail("une EnveloppeRejetee a ete prise pour une ValueError")


# --- SL4b2b (L) : tours epuises, echecs annonces, succes sans sortie ------------------

TOURS = {"subtype": "error_max_turns", "is_error": True, "terminal_reason": "max_turns"}


def test_sl4b2b_les_trois_marques_ensemble_sont_des_tours_epuises():
    rejeter(b(enveloppe(**TOURS)), "tours_epuises")


def test_sl4b2b_b3_succes_en_erreur_d_api_est_un_sous_type():
    # Mesure B3 : subtype success, is_error true, terminal_reason api_error.
    rejeter(b(enveloppe(is_error=True, terminal_reason="api_error")), "sous_type")


@pytest.mark.parametrize(
    ("modif", "code"),
    [
        ({**TOURS, "is_error": False}, "sous_type"),
        ({**TOURS, "terminal_reason": ABSENT}, "sous_type"),
        ({**TOURS, "terminal_reason": "api_error"}, "sous_type"),
        ({**TOURS, "terminal_reason": 1}, "sous_type"),
        ({**TOURS, "terminal_reason": None}, "sous_type"),
        ({**TOURS, "terminal_reason": ["max_turns"]}, "sous_type"),
        ({**TOURS, "terminal_reason": "Max_turns"}, "sous_type"),
        ({**TOURS, "terminal_reason": "max_turns "}, "sous_type"),
        ({**TOURS, "subtype": "error_max_turns "}, "sous_type"),
        ({**TOURS, "subtype": "Error_max_turns"}, "sous_type"),
        ({**TOURS, "subtype": "success"}, "sous_type"),
        ({**TOURS, "subtype": "error_during_execution"}, "sous_type"),
        ({**TOURS, "is_error": 1}, "forme"),
    ],
    ids=lambda m: str(sorted(m.items(), key=str)) if isinstance(m, dict) else m,
)
def test_sl4b2b_hors_des_trois_marques_exactes_ni_tours_epuises(modif, code):
    rejeter(b(enveloppe(**modif)), code)


@pytest.mark.parametrize(
    "subtype", ["", "Success", "error_max_turns ", "error_during_execution"]
)
@pytest.mark.parametrize("raison", [ABSENT, "completed", "max_turns"])
def test_sl4b2b_un_sous_type_autre_que_success_exact_est_un_sous_type(subtype, raison):
    rejeter(b(enveloppe(subtype=subtype, terminal_reason=raison)), "sous_type")


@pytest.mark.parametrize(
    "raison", [ABSENT, "api_error", None, 1, ["completed"], "Completed", "completed "]
)
@pytest.mark.parametrize("sortie", [ABSENT, None], ids=["absente", "nulle"])
def test_sl4b2b_un_succes_sans_sortie_hors_completed_est_un_sous_type(raison, sortie):
    rejeter(b(enveloppe(structured_output=sortie, terminal_reason=raison)), "sous_type")


@pytest.mark.parametrize("sortie", [ABSENT, None], ids=["absente", "nulle"])
def test_sl4b2b_un_succes_sans_sortie_completed_est_sortie_absente(sortie):
    rejeter(
        b(enveloppe(structured_output=sortie, terminal_reason="completed")),
        "sortie_absente",
    )


@pytest.mark.parametrize("raison", [ABSENT, "api_error", "completed", None, 1])
def test_sl4b2b_un_succes_avec_sortie_est_accepte_quel_que_soit_terminal_reason(raison):
    session, sortie = lire_enveloppe(b(enveloppe(terminal_reason=raison)))
    assert session == SESSION_OK
    assert json.loads(sortie) == AUTRE


def test_sl4b2b_aucune_valeur_du_message_n_est_recopiee():
    canari = "CANARI_k3Z9"
    cas = [
        enveloppe(**{**TOURS, "terminal_reason": canari}),
        enveloppe(subtype=canari, terminal_reason=canari, result=canari),
        enveloppe(structured_output=ABSENT, terminal_reason=canari, result=canari),
        enveloppe(is_error=True, terminal_reason=canari, result=canari),
        enveloppe(**TOURS, result=canari),
        enveloppe(structured_output=None, terminal_reason="completed", result=canari),
    ]
    for e in cas:
        rejeter(b(e), temoins=(canari,))
