"""Reference d'une entree (I-1b1) : HMAC tronque, jamais de cle visible.

Ecrit depuis le contrat du registre sophia-i1 (« I-1b1 — contrat », decision R5) :
le message signe est recalcule ici a la main par la stdlib, pas par le module.
"""

import copy
import hashlib
import hmac
import pickle

import pytest

from sophia.executant_reference import (
    CHEMIN_MAX,
    CLE_OCTETS,
    PREFIXE,
    REFERENCE_INFRA,
    REFERENCE_OCTETS,
    Cle,
    reference,
)

OCTETS = bytes(range(32))
CLE = Cle(OCTETS)


def _attendu(octets: bytes, racine: str, composants: tuple[bytes, ...]) -> str:
    message = b"sophia-exec/ref/v1\0" + racine.encode("ascii") + b"\0"
    message += b"/".join(composants)
    return hmac.new(octets, message, hashlib.sha256).digest()[:8].hex()


def test_constantes():
    assert CLE_OCTETS == 32
    assert PREFIXE == b"sophia-exec/ref/v1\0"
    assert REFERENCE_OCTETS == 8
    assert CHEMIN_MAX == 33


@pytest.mark.parametrize(
    ("racine", "composants"),
    [
        ("a", ()),
        ("srv", (b"x",)),
        ("srv", (b"dir", b"fichier.txt")),
        ("r0_x", (b"\xff\xfe", b"\x01")),
        ("a" * 64, (b"n" * 255,)),
        ("a", tuple(b"c%d" % i for i in range(33))),
    ],
)
def test_vecteurs_hmac_recalcules(racine, composants):
    ref = reference(CLE, racine, composants)
    assert ref == _attendu(OCTETS, racine, composants)
    assert REFERENCE_INFRA.motif.fullmatch(ref)
    assert len(ref) == 16


def test_vecteur_fige():
    # Valeur calculee une fois par la stdlib : fige le format du message (v1).
    assert reference(CLE, "srv", (b"a", b"b")) == _attendu(OCTETS, "srv", (b"a", b"b"))
    autre = Cle(b"\x07" * 32)
    assert reference(autre, "srv", (b"a",)) == _attendu(b"\x07" * 32, "srv", (b"a",))
    assert reference(autre, "srv", (b"a",)) != reference(CLE, "srv", (b"a",))


def test_stable_et_deterministe():
    a = reference(CLE, "r", (b"a",))
    assert a == reference(Cle(OCTETS), "r", (b"a",))
    assert a == reference(CLE, "r", (b"a",))


def test_non_ambiguite_racine_composants():
    # Le NUL separe la racine des composants, `/` les composants entre eux.
    assert reference(CLE, "ab", (b"c",)) != reference(CLE, "a", (b"bc",))
    assert reference(CLE, "a", (b"bc",)) != reference(CLE, "a", (b"b", b"c"))
    assert reference(CLE, "a", ()) != reference(CLE, "a", (b"a",))
    assert reference(CLE, "r", ()) != reference(CLE, "s", ())
    assert reference(CLE, "r", (b"a", b"b")) != reference(CLE, "r", (b"b", b"a"))


def test_la_racine_seule_est_le_message_a_composants_vides():
    assert reference(CLE, "r", ()) == _attendu(OCTETS, "r", ())


def test_pas_de_collision_sur_un_echantillon():
    refs = {reference(CLE, "r", (b"f%d" % i,)) for i in range(2000)}
    assert len(refs) == 2000


@pytest.mark.parametrize("octets", [b"", b"x" * 31, b"x" * 33, b"x" * 64])
def test_cle_de_mauvaise_longueur_refusee(octets):
    with pytest.raises(ValueError, match="cle : 32 octets attendus"):
        Cle(octets)


@pytest.mark.parametrize(
    "octets", ["x" * 32, bytearray(32), memoryview(bytes(32)), None, 32]
)
def test_cle_pas_bytes_refusee(octets):
    with pytest.raises(ValueError):
        Cle(octets)


def test_cle_sous_classe_de_bytes_refusee():
    class Faux(bytes):
        pass

    with pytest.raises(ValueError):
        Cle(Faux(bytes(32)))


def test_aucune_cle_dans_repr_str():
    secret = b"\xa5" * 32
    cle = Cle(secret)
    for texte in (
        repr(cle),
        str(cle),
        f"{cle}",
        f"{cle!r}",
        repr([cle]),
        repr({"k": cle}),
    ):
        assert "masquee" in texte or texte.startswith(("[", "{"))
        assert secret.hex() not in texte
        assert repr(secret) not in texte
        assert "a5a5" not in texte
    assert repr(cle) == "Cle(<masquee>)"
    assert str(cle) == "Cle(<masquee>)"


def test_cle_sans_dict_ni_attribut_libre():
    cle = Cle(OCTETS)
    assert not hasattr(cle, "__dict__")
    with pytest.raises(AttributeError):
        cle.autre = 1  # type: ignore[attr-defined]


def test_cle_ni_copie_ni_serialisation():
    for operation in (
        copy.copy,
        copy.deepcopy,
        pickle.dumps,
        lambda c: pickle.dumps(c, protocol=0),
        lambda c: pickle.dumps(c, protocol=pickle.HIGHEST_PROTOCOL),
    ):
        with pytest.raises(TypeError, match="cle : ni copie ni serialisation"):
            operation(CLE)


def test_erreur_de_cle_ne_porte_pas_les_octets():
    with pytest.raises(ValueError) as info:
        Cle(b"secret-court")
    assert "secret" not in str(info.value)
    assert "secret" not in repr(info.value)


@pytest.mark.parametrize("cle", [OCTETS, "x", None, object()])
def test_cle_pas_une_cle_refusee(cle):
    with pytest.raises(TypeError):
        reference(cle, "r", ())


def test_cle_sous_classe_refusee():
    class Sous(Cle):
        __slots__ = ()

    with pytest.raises(TypeError):
        reference(Sous(OCTETS), "r", ())


@pytest.mark.parametrize(
    "racine",
    ["", "A", "1a", "a-b", "a b", "a\0", "é", "a" * 65, "a/b", None, b"a", 3],
)
def test_racine_invalide_refusee(racine):
    with pytest.raises(ValueError):
        reference(CLE, racine, ())


@pytest.mark.parametrize(
    "composants",
    [
        [b"a"],
        b"a",
        "a",
        (b"",),
        (b"a/b",),
        (b"a\0",),
        (b".",),
        (b"..",),
        ("a",),
        (b"n" * 256,),
        (b"a", None),
        None,
        tuple(b"c" for _ in range(34)),
    ],
)
def test_composants_invalides_refuses(composants):
    with pytest.raises(ValueError):
        reference(CLE, "r", composants)


def test_frontieres_composants():
    assert reference(CLE, "r", (b"n" * 255,))
    assert reference(CLE, "a" * 64, ())
    assert reference(CLE, "r", tuple(b"c" for _ in range(CHEMIN_MAX)))
    with pytest.raises(ValueError):
        reference(CLE, "r", tuple(b"c" for _ in range(CHEMIN_MAX + 1)))


def test_messages_d_erreur_sans_valeur():
    secret = b"nom-secret-xyz"
    for racine, comp in (("R", (secret,)), ("r", (secret, b"/"))):
        with pytest.raises(ValueError) as info:
            reference(CLE, racine, comp)
        assert "secret" not in str(info.value)
        assert "secret" not in repr(info.value.args)
    with pytest.raises(ValueError) as info:
        reference(CLE, "nom_secret_xyz!", ())
    assert "secret" not in str(info.value)
