"""Requete de l'executant A0 (I-1a) : grammaire fermee, entree tierce (INV-2, INV-14, INV-16).

Les bancs sont ecrits depuis le contrat du registre sophia-i1 (« I-1a — contrat »),
pas depuis le code.
"""

import copy
import errno
import json
import pickle
import traceback

import pytest

from sophia.executant_requete import (
    COMPOSANTS_MAX,
    NOM_MAX,
    REFUS_FATAL,
    TAILLE_MAX_REQUETE,
    CategorieErreur,
    Cible,
    OperationA0,
    Refus,
    Requete,
    RequeteRefusee,
    categorie,
    composant_admis,
    decoder_requete,
)
from sophia.sortie_lecteur import CodeRejet


def _json(**champs) -> str:
    base = {"operation": "stat", "racine": "nas", "cible": []}
    base.update(champs)
    return json.dumps(base)


def _refus(brut) -> RequeteRefusee:
    with pytest.raises(RequeteRefusee) as info:
        decoder_requete(brut)
    return info.value


# --- grammaire fermee -------------------------------------------------------


def test_operations_sont_exactement_lister_stat_du():
    assert {o.value for o in OperationA0} == {"lister", "stat", "du"}


@pytest.mark.parametrize("operation", ["lister", "stat", "du"])
def test_decodage_nominal(operation):
    r = decoder_requete(_json(operation=operation, cible=["61", "fffe"]))
    assert r == Requete(OperationA0(operation), "nas", Cible((b"a", b"\xff\xfe")))


def test_decodage_accepte_bytes():
    r = decoder_requete(_json().encode())
    assert r.cible.composants == ()


@pytest.mark.parametrize(
    "operation", ["read", "head", "cat", "LISTER", "", "lister ", "du\x00"]
)
def test_operation_hors_enum_refusee(operation):
    assert _refus(_json(operation=operation)).motif is Refus("operation_hors_grammaire")


def test_construction_directe_str_nue_refusee():
    with pytest.raises(RequeteRefusee) as info:
        Requete("stat", "nas", Cible(()))  # type: ignore[arg-type]
    assert info.value.motif is Refus("operation_hors_grammaire")


def test_construction_directe_racine_et_cible_controlees():
    with pytest.raises(RequeteRefusee) as info:
        Requete(OperationA0("stat"), "Nas", Cible(()))
    assert info.value.motif is Refus("racine_invalide")
    with pytest.raises(RequeteRefusee) as info:
        Requete(OperationA0("stat"), "nas", (b"a",))  # type: ignore[arg-type]
    assert info.value.motif is Refus("cible_invalide")


# --- racine -----------------------------------------------------------------


@pytest.mark.parametrize(
    "racine",
    [
        "",
        "Nas",
        "1nas",
        "_nas",
        "na-s",
        "na s",
        "a/b",
        "nas\n",
        "nás",
        "é",
        "a" * 65,
        "\x00",
        "../x",
    ],
)
def test_racine_hors_grammaire(racine):
    assert _refus(_json(racine=racine)).motif is Refus("racine_invalide")


@pytest.mark.parametrize("racine", ["a", "nas", "a_1", "a" * 64, "z0_9"])
def test_racine_admise(racine):
    assert decoder_requete(_json(racine=racine)).racine == racine


def test_racine_chiffres_arabes_non_ascii_refuses():
    # \d / [0-9] : seuls les chiffres ASCII sont admis
    assert _refus(_json(racine="a١")).motif is Refus("racine_invalide")


# --- cible ------------------------------------------------------------------


@pytest.mark.parametrize(
    "cible",
    [
        [""],  # composant vide
        ["2f"],  # "/"
        ["00"],  # NUL
        ["612f62"],  # a/b
        ["610062"],  # a\0b
        ["2e"],  # "."
        ["2e2e"],  # ".."
        ["6"],  # hex impair
        ["abc"],
        ["FF"],  # majuscule
        ["Ab"],
        ["zz"],
        ["0x61"],
        [" 61"],
        ["61\n"],
        ["61", ""],
        ["ff" * (NOM_MAX + 1)],  # 256 octets
        ["61"] * (COMPOSANTS_MAX + 1),
    ],
)
def test_cible_invalide(cible):
    assert _refus(_json(cible=cible)).motif is Refus("cible_invalide")


def test_cible_bornes_admises():
    assert decoder_requete(_json(cible=["ff" * NOM_MAX])).cible.composants == (
        b"\xff" * NOM_MAX,
    )
    assert (
        len(decoder_requete(_json(cible=["61"] * COMPOSANTS_MAX)).cible.composants)
        == COMPOSANTS_MAX
    )


def test_cible_point_dans_un_nom_admis():
    # "..a" et "a." sont des noms ordinaires ; seuls "." et ".." sont refuses
    r = decoder_requete(_json(cible=["2e2e61", "612e"]))
    assert r.cible.composants == (b"..a", b"a.")


def test_composant_admis():
    assert composant_admis(b"a")
    assert composant_admis(b"\xff")
    assert composant_admis(b"x" * NOM_MAX)
    for mauvais in (
        b"",
        b".",
        b"..",
        b"a/b",
        b"a\x00",
        b"x" * (NOM_MAX + 1),
        "a",
        None,
        1,
        bytearray(b"a"),
    ):
        assert not composant_admis(mauvais)


def test_cible_construction_directe():
    assert Cible(()).composants == ()
    for mauvais in (
        [b"a"],
        (b"",),
        (b"/",),
        (b"..",),
        ("a",),
        (b"a",) * (COMPOSANTS_MAX + 1),
        b"a",
    ):
        with pytest.raises(RequeteRefusee) as info:
            Cible(mauvais)  # type: ignore[arg-type]
        assert info.value.motif is Refus("cible_invalide")


def test_cible_et_requete_figees():
    c = Cible((b"a",))
    with pytest.raises(AttributeError):
        c.composants = ()  # type: ignore[misc]
    r = Requete(OperationA0("du"), "nas", c)
    with pytest.raises(AttributeError):
        r.racine = "x"  # type: ignore[misc]


# --- JSON strict, schema ferme ---------------------------------------------


@pytest.mark.parametrize(
    "brut",
    [
        "",
        "pas du json",
        "stat",
        '"stat"',
        "[]",
        "null",
        "42",
        "{}",
        '{"operation": "stat", "racine": "nas"}',  # cible manquante
        '{"operation": "stat", "cible": []}',  # racine manquante
        '{"racine": "nas", "cible": []}',  # operation manquante
        '{"operation": "stat", "racine": "nas", "cible": [], "extra": 1}',
        '{"operation": "stat", "operation": "du", "racine": "nas", "cible": []}',  # doublon
        '{"operation": "stat", "racine": "nas", "racine": "nas", "cible": []}',
        '{"operation": "stat", "racine": "nas", "cible": [], "cible": []}',
        '{"operation": "stat", "racine": "nas", "cible": [],}',
        '{"operation": "stat", "racine": "nas", "cible": [] } x',
        "{'operation': 'stat', 'racine': 'nas', 'cible': []}",
        '{"operation": "stat", "racine": "nas", "cible": NaN}',
        '{"operation": 1, "racine": "nas", "cible": []}',
        '{"operation": null, "racine": "nas", "cible": []}',
        '{"operation": ["stat"], "racine": "nas", "cible": []}',
        '{"operation": "stat", "racine": 1, "cible": []}',
        '{"operation": "stat", "racine": null, "cible": []}',
        '{"operation": "stat", "racine": "nas", "cible": "61"}',
        '{"operation": "stat", "racine": "nas", "cible": null}',
        '{"operation": "stat", "racine": "nas", "cible": {}}',
        '{"operation": true, "racine": "nas", "cible": []}',
    ],
)
def test_json_non_conforme_illisible(brut):
    assert _refus(brut).motif is Refus("illisible")


def test_octets_non_utf8_illisibles():
    assert _refus(
        b'{"operation": "stat", "racine": "n\xff", "cible": []}'
    ).motif is Refus("illisible")


def test_taille_max_requete():
    assert TAILLE_MAX_REQUETE == 32 * (2 * 255 + 3) + 256
    trop = _json(racine="nas") + " " * (TAILLE_MAX_REQUETE)
    assert _refus(trop).motif is Refus("illisible")
    assert _refus(trop.encode()).motif is Refus("illisible")


def test_requete_maximale_legitime_tient_dans_la_borne():
    r = _json(cible=["ff" * NOM_MAX] * COMPOSANTS_MAX, racine="a" * 64)
    assert len(r.encode()) <= TAILLE_MAX_REQUETE
    assert len(decoder_requete(r).cible.composants) == COMPOSANTS_MAX


def test_taille_limite_exacte():
    base = _json()
    juste = base + " " * (TAILLE_MAX_REQUETE - len(base))
    assert len(juste.encode()) == TAILLE_MAX_REQUETE
    assert decoder_requete(juste).operation is OperationA0("stat")
    assert _refus(juste + " ").motif is Refus("illisible")


# --- ordre des controles ----------------------------------------------------


def test_ordre_illisible_avant_operation():
    brut = '{"operation": "read", "racine": "N", "cible": ["zz"], "x": 1}'
    assert _refus(brut).motif is Refus("illisible")


def test_ordre_operation_avant_racine_avant_cible():
    assert _refus(_json(operation="read", racine="N", cible=["zz"])).motif is Refus(
        "operation_hors_grammaire"
    )
    assert _refus(_json(racine="N", cible=["zz"])).motif is Refus("racine_invalide")
    assert _refus(_json(cible=["zz"])).motif is Refus("cible_invalide")


# --- RequeteRefusee ---------------------------------------------------------


def test_refus_sans_cause_ni_contexte_ni_nom():
    secret = "SECRET_NOM_TIERS"
    for brut in (
        "{" + secret,
        _json(operation=secret),
        _json(racine=secret.upper()),
        _json(cible=[secret.encode().hex() + "2f"]),
        _json(cible=[secret]),
    ):
        e = _refus(brut)
        assert e.__cause__ is None
        assert e.__context__ is None
        assert str(e) == f"requete refusee : {e.motif}"
        assert (
            secret not in str(e)
            and secret not in repr(e)
            and secret not in repr(e.args)
        )


def test_refus_leve_hors_except_pas_de_contexte_apres_json_invalide():
    # le decodeur interne echoue ; le refus ne doit pas enchainer cette exception
    e = _refus("{pas json")
    assert e.__suppress_context__ is False or e.__context__ is None
    assert e.__context__ is None


def test_invariant_categorie_cible_inaccessible():
    e = RequeteRefusee(Refus("cible_inaccessible"), CategorieErreur("acces"))
    assert e.categorie is CategorieErreur("acces")
    assert e.motif is Refus("cible_inaccessible")
    assert str(e) == "requete refusee : cible_inaccessible"
    with pytest.raises(TypeError):
        RequeteRefusee(Refus("cible_inaccessible"))
    for motif in Refus:
        if motif is Refus("cible_inaccessible"):
            continue
        assert RequeteRefusee(motif).categorie is None
        with pytest.raises(TypeError):
            RequeteRefusee(motif, CategorieErreur("autre"))


def test_enumerations_refus_et_categories():
    assert {r.value for r in Refus} >= {
        "illisible",
        "operation_hors_grammaire",
        "racine_invalide",
        "cible_invalide",
        "racine_inconnue",
        "racine_inutilisable",
        "cible_inaccessible",
        "cible_pas_repertoire",
        "cible_autre_montage",
        "ressource_epuisee",
        "erreur_interne",
    }
    assert {c.value for c in CategorieErreur} == {
        "acces",
        "disparue",
        "pas_repertoire",
        "remplacee",
        "boucle",
        "nom_trop_long",
        "io",
        "ressource",
        "interne",
        "autre",
    }


@pytest.mark.parametrize(
    ("code", "attendu"),
    [
        (errno.EACCES, CategorieErreur("acces")),
        (errno.EPERM, CategorieErreur("acces")),
        (errno.ENOENT, CategorieErreur("disparue")),
        (errno.ENOTDIR, CategorieErreur("pas_repertoire")),
        (errno.ELOOP, CategorieErreur("boucle")),
        (errno.ENAMETOOLONG, CategorieErreur("nom_trop_long")),
        (errno.EIO, CategorieErreur("io")),
        (errno.ESTALE, CategorieErreur("io")),
        (errno.ETIMEDOUT, CategorieErreur("io")),
        (errno.EMFILE, CategorieErreur("ressource")),
        (errno.ENFILE, CategorieErreur("ressource")),
        (errno.ENOMEM, CategorieErreur("ressource")),
        (errno.EBADF, CategorieErreur("interne")),
        (errno.EBUSY, CategorieErreur("autre")),
    ],
)
def test_categorie_errno(code, attendu):
    assert categorie(OSError(code, "texte", b"nom_secret")) is attendu


def test_categorie_sans_errno():
    assert categorie(OSError("sans code")) is CategorieErreur("autre")


@pytest.mark.parametrize("element", ["61", "null", '["61"]'])
def test_element_de_cible_pas_une_chaine_illisible(element):
    brut = '{"operation": "stat", "racine": "nas", "cible": [' + element + "]}"
    assert _refus(brut).motif is Refus("illisible")


def test_type_de_cible_avant_operation():
    # un defaut de type JSON precede les controles de valeur : illisible, pas operation
    brut = '{"operation": "rm", "racine": "nas", "cible": [61]}'
    assert _refus(brut).motif is Refus("illisible")


# --- revision 1 : refus fatals, copie, serialisation ------------------------------

_FATALES = (CategorieErreur("ressource"), CategorieErreur("interne"))
_ORDINAIRES = [c for c in CategorieErreur if c not in _FATALES]


def test_refus_fatal_table():
    assert dict(REFUS_FATAL) == {
        CategorieErreur("ressource"): Refus("ressource_epuisee"),
        CategorieErreur("interne"): Refus("erreur_interne"),
    }
    with pytest.raises(TypeError):
        REFUS_FATAL[CategorieErreur("acces")] = Refus("illisible")  # type: ignore[index]


@pytest.mark.parametrize("fatale", _FATALES)
def test_categorie_fatale_jamais_portee_par_un_refus(fatale):
    with pytest.raises(TypeError):
        RequeteRefusee(Refus("cible_inaccessible"), fatale)
    for motif in Refus:
        if motif is not Refus("cible_inaccessible"):
            with pytest.raises(TypeError):
                RequeteRefusee(motif, fatale)


def test_refus_fatals_sans_categorie():
    for motif in (Refus("ressource_epuisee"), Refus("erreur_interne")):
        e = RequeteRefusee(motif)
        assert e.categorie is None
        assert str(e) == f"requete refusee : {motif}"


def _tous_les_refus():
    for motif in Refus:
        if motif is Refus("cible_inaccessible"):
            for c in _ORDINAIRES:
                yield RequeteRefusee(motif, c)
        else:
            yield RequeteRefusee(motif)


def test_args_sont_motif_categorie_et_rejet():
    # I-1c (EF-7) : `args` passe a trois elements ; `rejet` nul hors `illisible`.
    for e in _tous_les_refus():
        assert e.rejet is None
        assert e.args == (e.motif, e.categorie, None)
        assert str(e) == f"requete refusee : {e.motif}"


@pytest.mark.parametrize(
    "copie",
    [
        copy.copy,
        copy.deepcopy,
        lambda e: pickle.loads(pickle.dumps(e)),
    ],
    ids=["copy", "deepcopy", "pickle"],
)
def test_refus_survit_a_la_copie_et_a_la_serialisation(copie):
    for e in _tous_les_refus():
        autre = copie(e)
        assert isinstance(autre, RequeteRefusee)
        assert autre.motif is e.motif
        assert autre.categorie is e.categorie
        assert autre.rejet is e.rejet
        assert autre.args == e.args
        assert str(autre) == str(e)


# --- Bornes(duree) hors flottant ----------------------------------------------------


@pytest.mark.parametrize("duree", [10**400, -(10**400)])
def test_duree_entier_non_convertible_en_flottant_valeur_erreur(duree):
    from sophia.executant_parcours import Bornes

    with pytest.raises(ValueError):
        Bornes(duree=duree)


# --- EF-7 (I-1c) : `rejet` dit pourquoi une requete est illisible --------------------
#
# Contrat : registre sophia-i1, « I-1c — Cadrage expert-domaine » §1 et « I-1c —
# contrat (implementeur) ». `rejet` est non nul ssi le motif est `illisible` ; il porte
# le code de `SortieRejetee` tel quel, ou l'ecart au schema ; jamais son `chemin`.

_OBJET_VALIDE = '{"operation":"stat","racine":"nas","cible":[]}'


@pytest.mark.parametrize(
    ("brut", "code"),
    [
        # sortie_lecteur.decoder_strict
        (42, "entree"),
        (None, "entree"),
        (bytearray(b"{}"), "entree"),
        ("x" * (TAILLE_MAX_REQUETE + 1), "taille"),
        (b"x" * (TAILLE_MAX_REQUETE + 1), "taille"),
        (b"\xff\xfe", "encodage"),
        (_OBJET_VALIDE.encode("utf-16"), "encodage"),
        ("", "json"),
        ("{", "json"),
        ("{} {}", "json"),
        (
            '{"operation":"stat","operation":"du","racine":"nas","cible":[]}',
            "cle_dupliquee",
        ),
        ('{"operation":"stat","racine":"nas","cible":[1.5]}', "nombre_interdit"),
        ('{"operation":"stat","racine":"nas","cible":[NaN]}', "nombre_interdit"),
        # schema : pas un objet
        ("[]", "entree"),
        ("1", "entree"),
        ('"stat"', "entree"),
        ("null", "entree"),
        # schema : cles
        ('{"operation":"stat","racine":"nas"}', "champ_manquant"),
        ("{}", "champ_manquant"),
        ('{"operation":"stat","racine":"nas","cible":[],"x":1}', "champ_inconnu"),
        # E-2 : cle en trop prioritaire sur cle manquante
        ('{"operation":"stat","racine":"nas","x":1}', "champ_inconnu"),
        # schema : types
        ('{"operation":1,"racine":"nas","cible":[]}', "type"),
        ('{"operation":null,"racine":"nas","cible":[]}', "type"),
        ('{"operation":"stat","racine":1,"cible":[]}', "type"),
        ('{"operation":"stat","racine":"nas","cible":"61"}', "type"),
        ('{"operation":"stat","racine":"nas","cible":{}}', "type"),
        ('{"operation":"stat","racine":"nas","cible":[1]}', "type"),
        ('{"operation":"stat","racine":"nas","cible":[null]}', "type"),
        ('{"operation":"stat","racine":"nas","cible":["61",["62"]]}', "type"),
    ],
)
def test_ef7_rejet_par_cause(brut, code):
    e = _refus(brut)
    assert e.motif is Refus("illisible")
    assert e.rejet is CodeRejet(code)
    assert e.categorie is None
    assert e.args == (Refus("illisible"), None, CodeRejet(code))
    assert str(e) == "requete refusee : illisible"


@pytest.mark.parametrize(
    ("brut", "motif"),
    [
        (_json(operation="lire"), "operation_hors_grammaire"),
        (_json(racine="Nas"), "racine_invalide"),
        (_json(cible=["2f"]), "cible_invalide"),
        (_json(cible=["zz"]), "cible_invalide"),
    ],
)
def test_ef7_rejet_nul_hors_illisible(brut, motif):
    e = _refus(brut)
    assert e.motif is Refus(motif)
    assert e.rejet is None
    assert e.args == (Refus(motif), None, None)


def test_ef7_taille_juste_sous_la_borne_n_est_pas_un_rejet_de_taille():
    brut = _json(cible=[]) + " " * (TAILLE_MAX_REQUETE - len(_json(cible=[])))
    assert len(brut) == TAILLE_MAX_REQUETE
    assert decoder_requete(brut).operation is OperationA0("stat")


def _sans_trace_de_sortie(e):
    """Ni le chemin ni le message de `SortieRejetee` ne sortent : ni dans la chaine
    d'exceptions, ni dans les attributs."""
    texte = "".join(traceback.format_exception(e)) + repr(e) + repr(e.args)
    assert "sortie rejetee" not in texte
    assert "$" not in texte
    assert not hasattr(e, "chemin")
    assert not hasattr(e, "code")


@pytest.mark.parametrize(
    "brut",
    [
        "{",
        '{"operation":"stat","racine":"nas","cible":[],"x":1}',
        '{"operation":"stat","racine":"nas","cible":[1]}',
        b"\xff",
        "x" * (TAILLE_MAX_REQUETE + 1),
    ],
)
def test_ef7_aucun_chemin_de_sortie_rejetee(brut):
    _sans_trace_de_sortie(_refus(brut))


def test_ef7_construction_a_la_main():
    for code in CodeRejet:
        e = RequeteRefusee(Refus("illisible"), None, code)
        assert e.rejet is code
        assert e.args == (Refus("illisible"), None, code)
        assert str(e) == "requete refusee : illisible"
    nu = RequeteRefusee(Refus("illisible"))  # E-1 : admis sans rejet
    assert nu.rejet is None
    assert nu.args == (Refus("illisible"), None, None)
    assert RequeteRefusee(
        Refus("illisible"), rejet=CodeRejet("json")
    ).rejet is CodeRejet("json")


_MESSAGE_REJET = "^un code de rejet accompagne illisible, et lui seul$"


@pytest.mark.parametrize("motif", [m for m in Refus if m is not Refus("illisible")])
def test_ef7_rejet_hors_illisible_type_error(motif):
    categorie = (
        CategorieErreur("acces") if motif is Refus("cible_inaccessible") else None
    )
    with pytest.raises(TypeError, match=_MESSAGE_REJET):
        RequeteRefusee(motif, categorie, CodeRejet("json"))


@pytest.mark.parametrize("rejet", ["json", b"json", 0, Refus("illisible"), True])
def test_ef7_rejet_hors_code_rejet_type_error(rejet):
    with pytest.raises(TypeError, match=_MESSAGE_REJET):
        RequeteRefusee(Refus("illisible"), None, rejet)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "copie",
    [copy.copy, copy.deepcopy, lambda e: pickle.loads(pickle.dumps(e))],
    ids=["copy", "deepcopy", "pickle"],
)
def test_ef7_rejet_survit_a_la_copie(copie):
    for code in CodeRejet:
        e = RequeteRefusee(Refus("illisible"), None, code)
        autre = copie(e)
        assert type(autre) is RequeteRefusee
        assert (autre.motif, autre.categorie, autre.rejet) == (e.motif, None, code)
        assert autre.rejet is code
        assert autre.args == e.args
        assert str(autre) == str(e)
    decode = _refus('{"operation":"stat","racine":"nas","cible":[],"x":1}')
    assert copie(decode).rejet is CodeRejet("champ_inconnu")
