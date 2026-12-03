"""Noms approuves (I-1b1) : octets exacts, texte admis, rendu terminal ASCII.

Ecrit depuis le contrat du registre sophia-i1 (« I-1b1 — contrat », P-3, Q2, Q3).
"""

import traceback

import pytest

from sophia.executant_noms import (
    NOM_AFFICHE_MAX,
    NOMS_APPROUVES_MAX,
    NomsApprouves,
    decoder_noms_approuves,
    nom_affichable,
    rendu_terminal,
)
from sophia.sortie_lecteur import CodeRejet, SortieRejetee


def test_constantes():
    assert NOM_AFFICHE_MAX == 64
    assert NOMS_APPROUVES_MAX == 4096


# --- nom_affichable ---------------------------------------------------------


@pytest.mark.parametrize(
    ("nom", "texte"),
    [
        (b"a", "a"),
        (b"rapport 2026.pdf", "rapport 2026.pdf"),
        ("été".encode(), "été"),
        ("日本語".encode(), "日本語"),
        ("\U0001f600".encode(), "\U0001f600"),
        (b".cache", ".cache"),
        (b"...", "..."),
    ],
)
def test_affichable(nom, texte):
    assert nom_affichable(nom) == texte


@pytest.mark.parametrize(
    "nom",
    [
        b"\xff",  # UTF-8 invalide
        b"a\xc3",  # sequence tronquee
        b"\xed\xa0\x80",  # substitut encode : refuse par l'UTF-8 strict
        b"\xed\xb2\x80",  # moitie basse isolee
        b"\xc0\xaf",  # surlongue
        b"a\nb",  # controle
        b"a\tb",
        b"a\x1bb",  # ESC
        b"a\x7fb",  # DEL
        b"a\r",
        "a\u0085b".encode(),  # C1 NEL
        "a\u009bb".encode(),  # CSI C1
        "a\u2028b".encode(),  # separateur de ligne
        "a\u2029b".encode(),
        "a\u200bb".encode(),  # espace de largeur nulle
        "a\u200eb".encode(),  # marque bidi
        "a\u202eb".encode(),  # RLO
        "a\u2066b".encode(),  # isolat bidi
        "a\ufeffb".encode(),  # BOM
        "a\u00adb".encode(),  # trait d'union conditionnel
        "a\ue000b".encode(),  # usage prive
        b"",  # vide
        b".",
        b"..",
        b"a/b",
        b"a\0b",
        b"n" * 256,  # > NAME_MAX
    ],
)
def test_non_affichable(nom):
    assert nom_affichable(nom) is None


def test_limite_64_caracteres_pas_octets():
    assert nom_affichable(b"a" * 64) == "a" * 64
    assert nom_affichable(b"a" * 65) is None
    # 64 caracteres de 2 octets : 128 octets, affichable (caracteres, pas octets).
    assert nom_affichable("é".encode() * 64) == "é" * 64
    assert nom_affichable("é".encode() * 65) is None
    # 64 caracteres astraux : 256 octets > NAME_MAX, donc refuse par composant_admis.
    assert nom_affichable("\U0001f600".encode() * 64) is None
    assert nom_affichable("\U0001f600".encode() * 63) == "\U0001f600" * 63


@pytest.mark.parametrize("nom", ["a", bytearray(b"a"), None, 1, memoryview(b"a")])
def test_nom_affichable_exige_bytes(nom):
    with pytest.raises(TypeError):
        nom_affichable(nom)


def test_nom_affichable_refuse_sous_classe_de_bytes():
    class Faux(bytes):
        pass

    # Soit refuse (TypeError), soit traite comme non affichable : jamais accepte.
    try:
        assert nom_affichable(Faux(b"a")) is None
    except TypeError:
        pass


def test_texte_rendu_sans_substitut_isole():
    for nom in (b"ok", "é".encode(), "\U0001f600x".encode()):
        texte = nom_affichable(nom)
        assert texte is not None
        texte.encode("utf-8")  # leverait sur un substitut isole


# --- NomsApprouves ----------------------------------------------------------


def test_approuves_octets_exacts_nfc_nfd_casse():
    import unicodedata

    nfc = unicodedata.normalize("NFC", "é").encode()
    nfd = unicodedata.normalize("NFD", "é").encode()
    assert nfc != nfd
    approuves = NomsApprouves([nfc])
    assert nfc in approuves
    assert nfd not in approuves
    assert b"A" not in NomsApprouves([b"a"])
    assert b"a" not in NomsApprouves([b"A"])
    assert b"a " not in NomsApprouves([b"a"])


def test_approuves_in_faux_pour_non_bytes():
    approuves = NomsApprouves([b"a"])
    assert "a" not in approuves
    assert bytearray(b"a") not in approuves
    assert None not in approuves
    assert 97 not in approuves
    assert ["a"] not in approuves  # non hachable : faux, pas d'exception


def test_approuves_len_doublons_fusionnes():
    assert len(NomsApprouves()) == 0
    assert len(NomsApprouves([b"a", b"b", b"a"])) == 2
    assert len(NomsApprouves((b"a", b"a"))) == 1
    assert len(NomsApprouves(frozenset({b"a"}))) == 1


def test_approuves_egalite_et_hash():
    a = NomsApprouves([b"a", b"b"])
    b = NomsApprouves([b"b", b"a"])
    assert a == b
    assert hash(a) == hash(b)
    assert a != NomsApprouves([b"a"])
    assert a != {b"a", b"b"}
    assert a != frozenset({b"a", b"b"})


def test_approuves_non_iterable():
    approuves = NomsApprouves([b"secret"])
    with pytest.raises(TypeError):
        iter(approuves)
    with pytest.raises(TypeError):
        list(approuves)


def test_approuves_repr_sans_nom():
    approuves = NomsApprouves([b"nom-secret", b"autre"])
    for texte in (repr(approuves), str(approuves), f"{approuves}", repr([approuves])):
        assert "secret" not in texte
        assert "autre" not in texte
    assert repr(approuves) == "NomsApprouves(<2 noms>)"
    assert repr(NomsApprouves()) == "NomsApprouves(<0 noms>)"


@pytest.mark.parametrize(
    "nom",
    [b"\xff", b"a\nb", b"", b"..", b"a/b", b"x" * 65, "a\u202eb".encode()],
)
def test_approuves_refuse_nom_non_approuvable(nom):
    with pytest.raises(ValueError) as info:
        NomsApprouves([b"ok", nom])
    assert "ok" not in str(info.value)


@pytest.mark.parametrize("element", ["a", 1, None, (b"a",)])
def test_approuves_refuse_element_pas_bytes(element):
    with pytest.raises(TypeError) as info:
        NomsApprouves([element])
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_BYTES


# --- decoder_noms_approuves -------------------------------------------------


def _hex(nom: bytes) -> str:
    return nom.hex()


def test_decoder_nominal_et_vide():
    resultat = decoder_noms_approuves([_hex(b"a"), _hex("é".encode())])
    assert resultat == NomsApprouves([b"a", "é".encode()])
    assert decoder_noms_approuves([]) == NomsApprouves()


def _rejet(donnees):
    with pytest.raises(SortieRejetee) as info:
        decoder_noms_approuves(donnees)
    return info.value.code, info.value.chemin


@pytest.mark.parametrize("donnees", [None, "61", {"a": 1}, ("61",), 1, {"61"}, b"61"])
def test_decoder_pas_une_liste(donnees):
    assert _rejet(donnees) == (CodeRejet.TYPE, "$")


@pytest.mark.parametrize("element", [1, None, b"61", ["61"], True, {"a": 1}])
def test_decoder_element_pas_chaine(element):
    assert _rejet(["61", element]) == (CodeRejet.TYPE, "$[1]")


def test_decoder_trop_long():
    plein = [_hex(b"n%d" % i) for i in range(NOMS_APPROUVES_MAX)]
    assert len(decoder_noms_approuves(plein)) == 4096
    assert _rejet([*plein, _hex(b"zz")]) == (CodeRejet.LISTE, "$")


@pytest.mark.parametrize(
    "valeur",
    ["", "6", "61 ", "A1", "zz", "0x61", "6g", " 61", "61\n", "é", "61" * 256],
)
def test_decoder_hex_invalide(valeur):
    assert _rejet(["61", valeur]) == (CodeRejet.VALEUR, "$[1]")


@pytest.mark.parametrize(
    "nom", [b"\xff", b"a\nb", b"..", b".", b"x" * 65, "a\u200bb".encode(), b"a\0b"]
)
def test_decoder_nom_non_approuvable(nom):
    assert _rejet(["61", _hex(nom)]) == (CodeRejet.VALEUR, "$[1]")


def test_decoder_doublon():
    assert _rejet(["61", "62", "61"]) == (CodeRejet.LISTE, "$[2]")
    assert _rejet(["61", "61"]) == (CodeRejet.LISTE, "$[1]")


def test_decoder_hex_majuscule_est_une_valeur():
    assert _rejet(["61", "6A"]) == (CodeRejet.VALEUR, "$[1]")


def test_decoder_premier_defaut_dans_l_ordre_de_la_liste():
    assert _rejet([1, "zz"]) == (CodeRejet.TYPE, "$[0]")
    assert _rejet(["zz", 1]) == (CodeRejet.VALEUR, "$[0]")


def test_decoder_dans_un_element_type_puis_valeur_puis_doublon():
    # Un doublon non approuvable est une VALEUR (approuvable avant doublon).
    assert _rejet(["ff", "ff"]) == (CodeRejet.VALEUR, "$[0]")


def test_decoder_chemin_sans_nom():
    _code, chemin = _rejet(["6e6f6d2d736563726574", "zz"])
    assert chemin == "$[1]"
    with pytest.raises(SortieRejetee) as info:
        decoder_noms_approuves(["ff"])
    assert "ff" not in str(info.value)


# --- rendu_terminal ---------------------------------------------------------


def test_rendu_les_256_octets():
    vus = set()
    for octet in range(256):
        rendu = rendu_terminal(bytes([octet]))
        if 0x20 <= octet <= 0x7E and octet != 0x5C:
            assert rendu == chr(octet)
        else:
            assert rendu == f"\\x{octet:02x}"
        assert rendu.isascii()
        assert all(0x20 <= ord(c) <= 0x7E for c in rendu)
        vus.add(rendu)
    assert len(vus) == 256  # injectif octet par octet


def test_rendu_barre_inverse_et_injectivite():
    assert rendu_terminal(b"\\") == "\\x5c"
    assert rendu_terminal(b"\\x41") == "\\x5cx41"
    assert rendu_terminal(b"\x41") == "A"
    assert rendu_terminal(b"\\x41") != rendu_terminal(b"A")
    assert rendu_terminal(b"\xff") != rendu_terminal(b"\\xff")


@pytest.mark.parametrize(
    "nom",
    [
        b"\x1b[31mrouge\x1b[0m",  # CSI
        b"\x1b]52;c;ZXZpbA==\x07",  # OSC 52 presse-papiers
        b"\x1b]52;c;ZXZpbA==\x1b\\",
        b"\x9b31m",  # CSI 8 bits
        b"a\rb\nc",
        b"\x00\x07\x08\x7f",
        "a\u202eb".encode(),  # bidi RLO
        "\u2066x\u2069".encode(),
        "\u200b".encode(),
        b"\xff\xfe\xfd",  # non UTF-8
        "é".encode(),
        "\U0001f600".encode(),
    ],
)
def test_rendu_ascii_imprimable_seulement(nom):
    rendu = rendu_terminal(nom)
    assert rendu.isascii()
    assert rendu.isprintable()
    assert "\x1b" not in rendu
    assert all(0x20 <= ord(c) <= 0x7E for c in rendu)
    # Les octets sont recuperables : le rendu est reversible.
    import re

    assert (
        re.sub(r"\\x([0-9a-f]{2})", lambda m: chr(int(m.group(1), 16)), rendu).encode(
            "latin-1"
        )
        == nom
    )


def test_rendu_vide_et_longueur():
    assert rendu_terminal(b"") == ""
    assert len(rendu_terminal(b"\xff" * 10)) == 40


@pytest.mark.parametrize("nom", ["a", bytearray(b"a"), None, 1])
def test_rendu_exige_bytes(nom):
    with pytest.raises(TypeError):
        rendu_terminal(nom)


def test_aucun_nom_dans_les_messages_d_exception():
    secret = b"nom-secret-xyz"
    erreurs = []
    for appel in (
        lambda: NomsApprouves([secret + b"\n"]),
        lambda: decoder_noms_approuves([(secret + b"\n").hex()]),
        lambda: decoder_noms_approuves([secret.hex(), secret.hex()]),
        lambda: nom_affichable(secret.decode()),
        lambda: rendu_terminal(secret.decode()),
    ):
        with pytest.raises((ValueError, TypeError)) as info:
            appel()
        erreurs.append(info.value)
    for e in erreurs:
        for texte in (str(e), repr(e), repr(e.args)):
            assert "secret" not in texte
            assert secret.hex() not in texte


# === Revision 4 : type concret exact, controle avant toute iteration ===


_MSG_TYPE = "noms approuves : un frozenset, tuple ou list attendu"
_MSG_BYTES = "noms approuves : des bytes attendus"
_MSG_NON_APPROUVABLE = "noms approuves : nom non approuvable"
_MSG_TROP = "noms approuves : trop de noms"
_SECRET = b"".join((b"secret", b"-xyz"))


def test_approuves_conteneurs_concrets_acceptes():
    for conteneur in ([b"a", b"b"], (b"a", b"b"), frozenset({b"a", b"b"})):
        assert len(NomsApprouves(conteneur)) == 2
        assert b"a" in NomsApprouves(conteneur)


def _espion_conteneur(base):
    appels = []

    class Espion(base):
        def __iter__(self):
            appels.append("__iter__")
            raise RuntimeError("code appelant execute")

        def __len__(self):
            appels.append("__len__")
            return 1

        def __hash__(self):
            appels.append("__hash__")
            return 0

        def __eq__(self, autre):
            appels.append("__eq__")
            return False

        def __getitem__(self, i):
            appels.append("__getitem__")
            raise RuntimeError("code appelant execute")

    return Espion, appels


@pytest.mark.parametrize("base", [list, tuple, frozenset])
def test_approuves_sous_classe_de_conteneur_refusee_sans_code_appelant(base):
    classe, appels = _espion_conteneur(base)
    objet = classe([b"a"])
    appels.clear()
    with pytest.raises(TypeError) as info:
        NomsApprouves(objet)
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_TYPE
    assert appels == []


def test_approuves_objet_a_iter_refuse_sans_code_appelant():
    appels = []

    class Piege:
        def __iter__(self):
            appels.append("__iter__")
            raise RuntimeError("code appelant execute")

        def __len__(self):
            appels.append("__len__")
            return 1

        def __hash__(self):
            appels.append("__hash__")
            return 0

    with pytest.raises(TypeError) as info:
        NomsApprouves(Piege())
    assert str(info.value) == _MSG_TYPE
    assert appels == []


def test_approuves_iterable_non_concret_refuse_sans_consommation():
    consommes = []

    def generateur():
        consommes.append(1)
        yield b"a"

    gen = generateur()
    for inadmis in (
        gen,
        iter([b"a"]),
        {b"a"},
        {b"a": 1},
        "a",
        b"a",
        bytearray(b"a"),
        None,
        5,
        range(3),
        (n for n in [b"a"]),
        map(bytes, [b"a"]),
    ):
        with pytest.raises(TypeError) as info:
            NomsApprouves(inadmis)
        assert str(info.value) == _MSG_TYPE
    assert consommes == []
    assert next(gen) == b"a"  # le generateur n'a pas ete consomme par le refus


def test_approuves_generateur_infini_refuse_immediatement():
    def infini():
        while True:
            yield b"a"

    with pytest.raises(TypeError):
        NomsApprouves(infini())


def _espion_bytes():
    appels = []

    class FauxBytes(bytes):
        def __hash__(self):
            appels.append("__hash__")
            return 0

        def __eq__(self, autre):
            appels.append("__eq__")
            return True

        def __len__(self):
            appels.append("__len__")
            return 1

        def __iter__(self):
            appels.append("__iter__")
            return iter(())

        def decode(self, *a, **k):
            appels.append("decode")
            return "a"

    return FauxBytes, appels


@pytest.mark.parametrize("conteneur", [list, tuple])
def test_approuves_sous_classe_de_bytes_refusee_sans_code_appelant(conteneur):
    classe, appels = _espion_bytes()
    element = classe(b"a")
    appels.clear()
    with pytest.raises(TypeError) as info:
        NomsApprouves(conteneur([b"ok", element]))
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_BYTES
    assert appels == []


def test_approuves_element_hachable_non_bytes_sans_appel_de_hash():
    appels = []

    class Hachable:
        def __hash__(self):
            appels.append("__hash__")
            return 1

        def __eq__(self, autre):
            appels.append("__eq__")
            return False

    with pytest.raises(TypeError) as info:
        NomsApprouves([Hachable()])
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_BYTES
    assert appels == []


@pytest.mark.parametrize("element", [bytearray(b"a"), [b"a"], {1}, {1: 2}])
def test_approuves_element_non_hachable_typeerror_fixe(element):
    with pytest.raises(TypeError) as info:
        NomsApprouves([b"ok", element])
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_BYTES


@pytest.mark.parametrize("element", ["a", 1, None, (b"a",), ([],), memoryview(b"a")])
def test_approuves_element_str_ou_autre_typeerror_fixe(element):
    with pytest.raises(TypeError) as info:
        NomsApprouves([element])
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_BYTES


def test_approuves_element_a_metaclasse_piege_sans_appel_de_metaclasse():
    appels = []

    class Meta(type):
        def __getattribute__(cls, nom):
            appels.append(nom)
            raise RuntimeError("code appelant execute")

        def __hash__(cls):
            appels.append("meta-hash")
            return 0

    class Objet(metaclass=Meta):
        pass

    instance = Objet()
    appels.clear()
    with pytest.raises(TypeError) as info:
        NomsApprouves([instance])
    assert type(info.value) is TypeError
    assert str(info.value) == _MSG_BYTES
    assert appels == []


def test_approuves_element_a_metaclasse_sans_hash_typeerror_sans_appel():
    appels = []

    class Meta(type):
        def __getattribute__(cls, nom):
            appels.append(nom)
            raise RuntimeError("code appelant execute")

    class Objet(metaclass=Meta):
        __hash__ = None

    instance = Objet()
    appels.clear()
    with pytest.raises(TypeError) as info:
        NomsApprouves([instance])
    assert str(info.value) == _MSG_BYTES
    assert appels == []


def _conteneur_a_metaclasse_eq_vraie():
    """r50 (version minimale) : `Meta.__eq__` rend True ; `type(noms) in (...)` y tomberait."""
    appels = []

    class Meta(type):
        def __eq__(cls, autre):
            appels.append("Meta.__eq__")
            return True

        __hash__ = type.__hash__

    class Faux(metaclass=Meta):
        def __len__(self):
            appels.append("__len__")
            return 1

        def __iter__(self):
            appels.append("__iter__")
            yield b"bon"

    return Faux(), appels


def test_approuves_conteneur_a_metaclasse_eq_vraie_refuse_sans_code_appelant():
    faux, appels = _conteneur_a_metaclasse_eq_vraie()
    with pytest.raises(TypeError) as info:
        NomsApprouves(faux)
    assert type(info.value) is TypeError
    assert appels == []


# --- borne par len ---


def test_approuves_borne_exacte_par_type():
    distincts = [b"n%d" % i for i in range(NOMS_APPROUVES_MAX)]
    assert len(NomsApprouves(distincts)) == 4096
    assert len(NomsApprouves(tuple(distincts))) == 4096
    assert len(NomsApprouves(frozenset(distincts))) == 4096
    for trop in (
        [*distincts, b"un-de-plus"],
        (*distincts, b"un-de-plus"),
        frozenset([*distincts, b"un-de-plus"]),
    ):
        with pytest.raises(ValueError) as info:
            NomsApprouves(trop)
        assert str(info.value) == _MSG_TROP


@pytest.mark.parametrize("conteneur", [list, tuple])
def test_approuves_borne_sur_len_doublons_compris(conteneur):
    assert len(NomsApprouves(conteneur([b"a"] * NOMS_APPROUVES_MAX))) == 1
    with pytest.raises(ValueError) as info:
        NomsApprouves(conteneur([b"a"] * (NOMS_APPROUVES_MAX + 1)))
    assert str(info.value) == _MSG_TROP
    distincts = [b"n%d" % i for i in range(NOMS_APPROUVES_MAX)]
    with pytest.raises(ValueError):
        NomsApprouves(conteneur([*distincts, *distincts]))


def test_approuves_borne_avant_l_examen_des_elements():
    # Plus de 4096 elements non hachables : la borne gagne (ValueError), pas le
    # TypeError de l'element.
    with pytest.raises(ValueError) as info:
        NomsApprouves([bytearray()] * (NOMS_APPROUVES_MAX + 1))
    assert str(info.value) == _MSG_TROP


def test_approuves_type_du_conteneur_avant_la_borne():
    class Gros(list):
        pass

    with pytest.raises(TypeError):
        NomsApprouves(Gros([b"a"] * (NOMS_APPROUVES_MAX + 1)))


# --- A1 : aucun nom dans les cadres de la trace, sur chaque refus ---


class _ListeSecrete(list):
    pass


def _refus_a1():
    """(identifiant, appel) : chaque appel refuse et porte `_SECRET` dans sa donnee."""
    secret = _SECRET
    return [
        ("sous-classe", lambda: NomsApprouves(_ListeSecrete([secret]))),
        ("generateur", lambda: NomsApprouves(n for n in [secret])),
        ("set", lambda: NomsApprouves({secret})),
        ("dict", lambda: NomsApprouves({secret: 1})),
        ("trop", lambda: NomsApprouves([secret] * (NOMS_APPROUVES_MAX + 1))),
        ("non-bytes", lambda: NomsApprouves([secret, bytearray(secret)])),
        ("hachable", lambda: NomsApprouves([secret, secret.decode()])),
        (
            "sous-bytes",
            lambda: NomsApprouves([secret, type("B", (bytes,), {})(secret)]),
        ),
        ("metaclasse-eq", lambda: NomsApprouves(_conteneur_a_metaclasse_eq_vraie()[0])),
        ("non-approuvable", lambda: NomsApprouves([secret + b"\n"])),
        ("non-approuvable-tuple", lambda: NomsApprouves((secret, secret + b"/"))),
    ]


@pytest.mark.parametrize("ident", [i for i, _ in _refus_a1()])
def test_approuves_a1_sans_nom_dans_les_cadres(ident):
    appel = dict(_refus_a1())[ident]
    with pytest.raises((TypeError, ValueError)) as info:
        appel()
    exc = info.value
    te = traceback.TracebackException.from_exception(exc, capture_locals=True)
    morceaux = [str(exc), repr(exc.args)]
    for cadre in te.stack:
        # Cadres du banc (lambda, cette fonction) : population de l'appelant, hors lot.
        if cadre.filename != __file__:
            morceaux += [cadre.line or "", repr(cadre.locals)]
    texte = "\n".join(morceaux)
    assert "secret-xyz" not in texte
    assert _SECRET.hex() not in texte
    assert exc.__context__ is None
