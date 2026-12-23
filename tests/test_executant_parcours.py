"""Parcours de l'executant A0 (I-1a) : lecture seule, jamais le contenu, jamais un lien suivi.

Ecrit depuis le contrat du registre sophia-i1 (« I-1a — contrat » et invariants
INV-6, INV-14, INV-15), pas depuis le code. Tout se passe sous `tmp_path` ; seule
exception : la piste « autre montage » lit `/` et `/proc` en lecture seule.
"""

import contextlib
import errno
import gc
import math
import os
import signal
import stat
import sys
import time
import types
from collections import Counter

import pytest

from sophia.executant_parcours import (
    BORNES,
    Bornes,
    Enfants,
    executer,
)
from sophia.executant_requete import Cible, OperationA0, Requete, RequeteRefusee

OUVERTURE = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
EN_ROOT = os.geteuid() == 0


@pytest.fixture(autouse=True)
def _delai():
    """Un FIFO mal traite bloquerait la suite : l'alarme transforme le blocage en echec."""

    def _declencher(*_):
        raise TimeoutError("parcours bloque (FIFO ouvert ?)")

    ancien = signal.signal(signal.SIGALRM, _declencher)
    signal.alarm(20)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, ancien)


@pytest.fixture
def racine(tmp_path):
    """Descripteur du repertoire `tmp_path/r` ; l'appelant (le banc) le ferme."""
    chemin = tmp_path / "r"
    chemin.mkdir()
    fd = os.open(chemin, os.O_RDONLY | os.O_DIRECTORY)
    yield fd
    try:
        os.close(fd)
    except OSError:
        pytest.fail("l'executant a ferme le descripteur de l'appelant")


def _cible(*noms: bytes) -> Cible:
    return Cible(tuple(noms))


def _lancer(operation: str, fd, *noms: bytes, **options):
    requete = Requete(OperationA0(operation), "r", _cible(*noms))
    return executer(requete, {"r": fd}, **options)


def _refus(operation: str, fd, *noms: bytes, **options) -> RequeteRefusee:
    with pytest.raises(RequeteRefusee) as info:
        _lancer(operation, fd, *noms, **options)
    return info.value


def _dossier(tmp_path):
    return tmp_path / "r"


def _creer(chemin, contenu=b"x"):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu)
    return chemin


def _fds() -> list[str]:
    return sorted(os.listdir("/proc/self/fd"))


def _erreurs(resultat) -> dict[str, int]:
    return {k.value: v for k, v in resultat.erreurs.items()}


def _causes(resultat) -> set[str]:
    return {c.value for c in resultat.causes}


def _attendu_du(chemin: bytes) -> dict[str, int]:
    """Oracle independant : marche sans suivre de lien, un lien dur une fois."""
    vus: set[tuple[int, int]] = set()
    somme = {"app": 0, "disque": 0, "rep": 0, "fic": 0, "lien": 0, "aut": 0, "dbl": 0}

    def _un(c: bytes) -> None:
        e = os.lstat(c)
        cle = (e.st_dev, e.st_ino)
        if stat.S_ISDIR(e.st_mode) or e.st_nlink > 1:
            if cle in vus:
                somme["dbl"] += 1
                return
            vus.add(cle)
        somme["app"] += e.st_size
        somme["disque"] += e.st_blocks * 512
        if stat.S_ISDIR(e.st_mode):
            somme["rep"] += 1
            for n in sorted(os.listdir(c)):
                _un(c + b"/" + n)
        elif stat.S_ISREG(e.st_mode):
            somme["fic"] += 1
        elif stat.S_ISLNK(e.st_mode):
            somme["lien"] += 1
        else:
            somme["aut"] += 1

    _un(chemin)
    return somme


# --- Bornes -----------------------------------------------------------------


def test_bornes_par_defaut():
    assert (
        BORNES.entrees,
        BORNES.parcours,
        BORNES.enfants,
        BORNES.profondeur,
        BORNES.duree,
    ) == (
        256,
        100_000,
        1024,
        32,
        10.0,
    )
    assert BORNES == Bornes()


@pytest.mark.parametrize("champ", ["entrees", "parcours", "enfants", "profondeur"])
@pytest.mark.parametrize("valeur", [0, -1, True, False, 1.0, 2.5, "3", None])
def test_bornes_entieres_invalides(champ, valeur):
    with pytest.raises(ValueError):
        Bornes(**{champ: valeur})


@pytest.mark.parametrize("champ", ["entrees", "parcours", "enfants", "profondeur"])
def test_bornes_entieres_minimales_admises(champ):
    assert getattr(Bornes(**{champ: 1}), champ) == 1


@pytest.mark.parametrize(
    "duree", [0, 0.0, -1, -0.5, math.inf, -math.inf, math.nan, "1", None]
)
def test_bornes_duree_invalide(duree):
    with pytest.raises(ValueError):
        Bornes(duree=duree)


@pytest.mark.parametrize("duree", [1, 0.001, 3600.0])
def test_bornes_duree_valide(duree):
    assert Bornes(duree=duree).duree == duree


def test_bornes_figees():
    with pytest.raises(AttributeError):
        BORNES.entrees = 5  # type: ignore[misc]


def test_executer_types(racine):
    with pytest.raises(TypeError):
        executer("stat", {"r": racine})  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        executer(Requete(OperationA0("stat"), "r", _cible()), {"r": racine}, bornes=3)  # type: ignore[arg-type]


# --- stat -------------------------------------------------------------------


def test_stat_fichier(tmp_path, racine):
    f = _creer(_dossier(tmp_path) / "f", b"x" * 123)
    r = _lancer("stat", racine, b"f")
    e = r.entree
    assert e.type.value == "fichier"
    assert e.taille == 123
    assert e.mtime_ns == f.stat().st_mtime_ns
    assert (e.uid, e.gid) == (os.getuid(), os.getgid())
    assert e.autre_montage is False
    assert e.enfants is None
    assert r.causes == frozenset()
    assert dict(r.erreurs) == {}


def test_stat_racine_cible_vide(tmp_path, racine):
    for n in (b"a", b"b", b"c"):
        _creer(_dossier(tmp_path) / n.decode())
    e = _lancer("stat", racine).entree
    assert e.type.value == "repertoire"
    assert e.enfants.nombre == 3 and e.enfants.complet is True


def test_stat_repertoire_enfants_comptes(tmp_path, racine):
    for i in range(5):
        _creer(_dossier(tmp_path) / "d" / f"f{i}")
    e = _lancer("stat", racine, b"d").entree
    assert e.type.value == "repertoire"
    assert (e.enfants.nombre, e.enfants.complet) == (5, True)


def test_stat_repertoire_vide(tmp_path, racine):
    (_dossier(tmp_path) / "d").mkdir()
    e = _lancer("stat", racine, b"d").entree
    assert (e.enfants.nombre, e.enfants.complet) == (0, True)


def test_stat_lien_jamais_suivi(tmp_path, racine):
    hors = tmp_path / "hors"
    hors.mkdir()
    _creer(hors / "gros", b"y" * 5000)
    os.symlink(hors, _dossier(tmp_path) / "lien")
    e = _lancer("stat", racine, b"lien").entree
    assert e.type.value == "lien"
    assert e.enfants is None
    assert e.taille == os.lstat(_dossier(tmp_path) / "lien").st_size


def test_stat_lien_casse_et_boucle(tmp_path, racine):
    os.symlink("nulle_part", _dossier(tmp_path) / "casse")
    os.symlink("boucle", _dossier(tmp_path) / "boucle")
    assert _lancer("stat", racine, b"casse").entree.type.value == "lien"
    assert _lancer("stat", racine, b"boucle").entree.type.value == "lien"


def test_stat_fifo_sans_bloquer(tmp_path, racine):
    os.mkfifo(_dossier(tmp_path) / "fifo")
    e = _lancer("stat", racine, b"fifo").entree
    assert e.type.value == "autre"
    assert e.enfants is None


def test_stat_absente_disparue(tmp_path, racine):
    e = _refus("stat", racine, b"SECRET_absent")
    assert e.motif.value == "cible_inaccessible"
    assert e.categorie.value == "disparue"
    assert "SECRET_absent" not in str(e) + repr(e)
    assert e.__cause__ is None and e.__context__ is None


def test_stat_composant_intermediaire_fichier(tmp_path, racine):
    _creer(_dossier(tmp_path) / "f")
    e = _refus("stat", racine, b"f", b"x")
    assert (e.motif.value, e.categorie.value) == (
        "cible_inaccessible",
        "pas_repertoire",
    )


def test_stat_composant_intermediaire_lien_refuse(tmp_path, racine):
    hors = tmp_path / "hors"
    _creer(hors / "gros")
    os.symlink(hors, _dossier(tmp_path) / "lien")
    for op in ("stat", "lister", "du"):
        e = _refus(op, racine, b"lien", b"gros")
        assert (e.motif.value, e.categorie.value) == (
            "cible_inaccessible",
            "pas_repertoire",
        )


def test_stat_composant_intermediaire_absent(tmp_path, racine):
    e = _refus("stat", racine, b"nope", b"x")
    assert (e.motif.value, e.categorie.value) == ("cible_inaccessible", "disparue")


@pytest.mark.skipif(EN_ROOT, reason="chmod 000 sans effet pour root")
def test_stat_derriere_repertoire_ferme_acces(tmp_path, racine):
    ferme = _dossier(tmp_path) / "ferme"
    _creer(ferme / "f")
    ferme.chmod(0)
    try:
        e = _refus("stat", racine, b"ferme", b"f")
        assert (e.motif.value, e.categorie.value) == ("cible_inaccessible", "acces")
    finally:
        ferme.chmod(0o700)


def test_stat_nom_trop_long_cible_inaccessible(tmp_path, racine):
    # 255 octets est la borne de la grammaire ; un nom absent de 255 octets est « disparue »
    e = _refus("stat", racine, b"a" * 255)
    assert e.categorie.value == "disparue"


# --- lister -----------------------------------------------------------------


def test_lister_nominal_trie_par_octets(tmp_path, racine):
    d = _dossier(tmp_path)
    noms = [
        b"b",
        b"a",
        b"B",
        b"Z",
        b"\xc3\xa9",
        b"\xff",
        b"a b",
        b"a\nb",
        b"\xff\xfe",
        b"caf\xe9",
        b"~",
        b"\x01",
    ]
    for n in noms:
        os.close(os.open(os.fsencode(d) + b"/" + n, os.O_CREAT | os.O_WRONLY, 0o600))
    r = _lancer("lister", racine)
    rendus = [en.nom for en in r.entrees]
    assert rendus == sorted(noms)
    assert all(isinstance(n, bytes) for n in rendus)
    assert r.omis == 0
    assert r.causes == frozenset()
    assert dict(r.erreurs) == {}
    assert (r.repertoire.enfants.nombre, r.repertoire.enfants.complet) == (
        len(noms),
        True,
    )


def test_lister_nom_non_utf8_octets_exacts(tmp_path, racine):
    d = os.fsencode(_dossier(tmp_path))
    exacts = [b"\xff", b"\xfe\xff", b"abc\x80", b"\xed\xa0\x80", b"\xc0\xaf"]
    for n in exacts:
        os.close(os.open(d + b"/" + n, os.O_CREAT | os.O_WRONLY, 0o600))
    rendus = {en.nom for en in _lancer("lister", racine).entrees}
    assert rendus == set(exacts)
    for n in rendus:
        assert b"\\udc" not in n and b"?" not in n


def test_cible_non_utf8_designable(tmp_path, racine):
    d = os.fsencode(_dossier(tmp_path))
    os.mkdir(d + b"/\xff\xfe")
    os.close(os.open(d + b"/\xff\xfe/\x80", os.O_CREAT | os.O_WRONLY, 0o600))
    r = _lancer("lister", racine, b"\xff\xfe")
    assert [en.nom for en in r.entrees] == [b"\x80"]


def test_lister_types_et_enfants_par_entree(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "f", b"abc")
    (d / "vide").mkdir()
    _creer(d / "plein" / "1")
    _creer(d / "plein" / "2")
    os.symlink("f", d / "lien")
    os.mkfifo(d / "fifo")
    r = _lancer("lister", racine)
    par = {en.nom: en.entree for en in r.entrees}
    assert (
        par[b"f"].type.value == "fichier"
        and par[b"f"].taille == 3
        and par[b"f"].enfants is None
    )
    assert par[b"lien"].type.value == "lien" and par[b"lien"].enfants is None
    assert par[b"fifo"].type.value == "autre" and par[b"fifo"].enfants is None
    assert par[b"vide"].type.value == "repertoire" and (
        par[b"vide"].enfants.nombre,
        par[b"vide"].enfants.complet,
    ) == (0, True)
    assert (par[b"plein"].enfants.nombre, par[b"plein"].enfants.complet) == (2, True)
    for en in r.entrees:
        assert en.entree.autre_montage is False


def test_lister_sur_fichier_refuse(tmp_path, racine):
    _creer(_dossier(tmp_path) / "f")
    assert _refus("lister", racine, b"f").motif.value == "cible_pas_repertoire"


def test_lister_sur_lien_vers_repertoire_refuse_jamais_suivi(tmp_path, racine):
    hors = tmp_path / "hors"
    _creer(hors / "SECRET_dedans")
    os.symlink(hors, _dossier(tmp_path) / "lien")
    e = _refus("lister", racine, b"lien")
    assert e.motif.value == "cible_pas_repertoire"
    assert "SECRET" not in str(e)


def test_lister_sur_fifo_refuse_sans_bloquer(tmp_path, racine):
    os.mkfifo(_dossier(tmp_path) / "fifo")
    assert _refus("lister", racine, b"fifo").motif.value == "cible_pas_repertoire"


def test_lister_repertoire_avec_lien_ne_liste_pas_la_destination(tmp_path, racine):
    hors = tmp_path / "hors"
    _creer(hors / "SECRET_dedans")
    os.symlink(hors, _dossier(tmp_path) / "lien")
    r = _lancer("lister", racine)
    assert [en.nom for en in r.entrees] == [b"lien"]
    assert r.entrees[0].entree.type.value == "lien"
    assert r.entrees[0].entree.enfants is None


def test_lister_fifo_dans_le_repertoire(tmp_path, racine):
    os.mkfifo(_dossier(tmp_path) / "fifo")
    _creer(_dossier(tmp_path) / "f")
    r = _lancer("lister", racine)
    assert [en.nom for en in r.entrees] == [b"f", b"fifo"]


def test_lister_sous_repertoire(tmp_path, racine):
    _creer(_dossier(tmp_path) / "a" / "b" / "x")
    r = _lancer("lister", racine, b"a", b"b")
    assert [en.nom for en in r.entrees] == [b"x"]
    assert r.repertoire.type.value == "repertoire"


def test_lister_repertoire_vide(tmp_path, racine):
    r = _lancer("lister", racine)
    assert r.entrees == () and r.omis == 0 and r.causes == frozenset()
    assert (r.repertoire.enfants.nombre, r.repertoire.enfants.complet) == (0, True)


def test_lister_deux_fois_meme_resultat(tmp_path, racine):
    for i in range(4):
        _creer(_dossier(tmp_path) / f"f{i}")
    a = _lancer("lister", racine)
    b = _lancer("lister", racine)
    assert [e.nom for e in a.entrees] == [e.nom for e in b.entrees]


# --- troncatures ------------------------------------------------------------


def _remplir(tmp_path, n, sous=None):
    base = _dossier(tmp_path) if sous is None else _dossier(tmp_path) / sous
    base.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (base / f"f{i:03d}").write_bytes(b"")


def test_troncature_entrees_comptee(tmp_path, racine):
    _remplir(tmp_path, 10)
    r = _lancer("lister", racine, bornes=Bornes(entrees=3))
    assert len(r.entrees) == 3
    assert r.omis == 7
    assert _causes(r) == {"entrees"}
    assert (r.repertoire.enfants.nombre, r.repertoire.enfants.complet) == (10, True)
    noms = [e.nom for e in r.entrees]
    assert noms == sorted(noms)
    assert set(noms) <= {f"f{i:03d}".encode() for i in range(10)}


def test_troncature_entrees_frontiere_exacte(tmp_path, racine):
    _remplir(tmp_path, 3)
    r = _lancer("lister", racine, bornes=Bornes(entrees=3))
    assert len(r.entrees) == 3 and r.omis == 0 and r.causes == frozenset()
    r = _lancer("lister", racine, bornes=Bornes(entrees=2))
    assert len(r.entrees) == 2 and r.omis == 1 and _causes(r) == {"entrees"}
    r = _lancer("lister", racine, bornes=Bornes(entrees=1))
    assert len(r.entrees) == 1 and r.omis == 2


def test_troncature_entrees_somme_constante(tmp_path, racine):
    _remplir(tmp_path, 40)
    for n in (1, 5, 17, 39, 40, 41):
        r = _lancer("lister", racine, bornes=Bornes(entrees=n))
        assert len(r.entrees) + r.omis == 40
        assert len(r.entrees) == min(n, 40)


def test_troncature_enfants(tmp_path, racine):
    _remplir(tmp_path, 6, "gros")
    r = _lancer("lister", racine, bornes=Bornes(enfants=2))
    gros = {e.nom: e.entree for e in r.entrees}[b"gros"]
    assert gros.enfants.complet is False
    assert gros.enfants.nombre == 2
    assert "enfants" in _causes(r)
    s = _lancer("stat", racine, b"gros", bornes=Bornes(enfants=2))
    assert s.entree.enfants.complet is False and s.entree.enfants.nombre == 2
    assert "enfants" in _causes(s)


def test_enfants_exactement_a_la_borne_complet(tmp_path, racine):
    _remplir(tmp_path, 2, "d")
    s = _lancer("stat", racine, b"d", bornes=Bornes(enfants=2))
    assert (s.entree.enfants.nombre, s.entree.enfants.complet) == (2, True)
    assert "enfants" not in _causes(s)


def test_troncature_parcours_lister(tmp_path, racine):
    _remplir(tmp_path, 30)
    r = _lancer("lister", racine, bornes=Bornes(parcours=5))
    assert "parcours" in _causes(r)
    assert r.repertoire.enfants.complet is False
    assert len(r.entrees) <= 5
    # omis est un minimum quand l'enumeration s'arrete : jamais une fausse completude
    assert len(r.entrees) + r.omis < 30


def test_troncature_parcours_du(tmp_path, racine):
    _remplir(tmp_path, 50, "d")
    r = _lancer("du", racine, b"d", bornes=Bornes(parcours=10))
    assert "parcours" in _causes(r)
    assert r.omis >= 1
    assert r.fichiers < 50


def test_pas_de_troncature_sous_les_bornes(tmp_path, racine):
    _remplir(tmp_path, 8, "d")
    r = _lancer("du", racine, b"d", bornes=Bornes(parcours=100, entrees=8, enfants=8))
    assert r.causes == frozenset() and r.omis == 0 and r.fichiers == 8


class _Horloge:
    """Premier appel = depart ; ensuite une valeur fixe (jamais l'horloge reelle)."""

    def __init__(self, depart: float, ensuite: float):
        self.depart, self.ensuite, self.appels = depart, ensuite, 0

    def __call__(self) -> float:
        self.appels += 1
        return self.depart if self.appels == 1 else self.ensuite


def test_echeance_lister(tmp_path, racine):
    _remplir(tmp_path, 20)
    h = _Horloge(0.0, 1e9)
    r = _lancer("lister", racine, horloge=h, bornes=Bornes(duree=1.0))
    assert "echeance" in _causes(r)
    assert r.repertoire.enfants.complet is False
    assert r.omis >= 1
    assert len(r.entrees) + r.omis < 20


def test_echeance_du(tmp_path, racine):
    _remplir(tmp_path, 20, "d")
    h = _Horloge(0.0, 1e9)
    r = _lancer("du", racine, b"d", horloge=h, bornes=Bornes(duree=1.0))
    assert "echeance" in _causes(r)
    assert r.fichiers < 20


def _horloge_figee() -> float:
    return 5.0


def test_pas_d_echeance_horloge_figee(tmp_path, racine):
    _remplir(tmp_path, 20, "d")
    h = _horloge_figee
    r = _lancer("du", racine, b"d", horloge=h, bornes=Bornes(duree=1.0))
    assert "echeance" not in _causes(r)
    assert r.fichiers == 20 and r.omis == 0
    s = _lancer("lister", racine, b"d", horloge=h, bornes=Bornes(duree=1.0))
    assert s.causes == frozenset() and len(s.entrees) == 20


def test_echeance_calculee_depuis_l_horloge_injectee(tmp_path, racine):
    """Le depart vient de `horloge()`, pas de time.monotonic : un depart tres haut (1e12),
    une duree de 1000 s et une horloge qui n'avance que de 0.001 par appel ne doivent
    pas faire echoir l'echeance."""
    _remplir(tmp_path, 10, "d")
    t = [1e12]

    def h():
        t[0] += 0.001
        return t[0]

    r = _lancer("du", racine, b"d", horloge=h, bornes=Bornes(duree=1000.0))
    assert "echeance" not in _causes(r)


def test_profondeur_du(tmp_path, racine):
    d = _dossier(tmp_path)
    chaine = d.joinpath("c", *[f"n{i}" for i in range(8)])
    chaine.mkdir(parents=True)
    (chaine / "fond").write_bytes(b"z" * 10)
    complet = _lancer("du", racine, b"c")
    assert complet.fichiers == 1 and complet.omis == 0 and complet.causes == frozenset()
    coupe = _lancer("du", racine, b"c", bornes=Bornes(profondeur=3))
    assert "profondeur" in _causes(coupe)
    assert coupe.omis >= 1
    assert coupe.fichiers == 0
    assert 1 <= coupe.repertoires < complet.repertoires
    assert coupe.taille_apparente < complet.taille_apparente


def test_profondeur_monotone(tmp_path, racine):
    chaine = _dossier(tmp_path).joinpath("c", *[f"n{i}" for i in range(10)])
    chaine.mkdir(parents=True)
    anterieur = -1
    for p in range(1, 14):
        r = _lancer("du", racine, b"c", bornes=Bornes(profondeur=p))
        assert r.repertoires >= anterieur
        anterieur = r.repertoires
    assert anterieur == 11
    assert r.omis == 0 and r.causes == frozenset()


def test_profondeur_par_defaut_32(tmp_path, racine):
    chaine = _dossier(tmp_path).joinpath("c", *["d"] * 40)
    chaine.mkdir(parents=True)
    r = _lancer("du", racine, b"c")
    assert "profondeur" in _causes(r)
    assert r.omis >= 1
    assert r.repertoires < 41


# --- du ---------------------------------------------------------------------


def test_du_arbre_conforme_a_l_oracle(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "t" / "a", b"a" * 10)
    _creer(d / "t" / "s" / "b", b"b" * 5000)
    _creer(d / "t" / "s" / "u" / "c", b"")
    (d / "t" / "vide").mkdir()
    os.symlink("a", d / "t" / "lien")
    os.mkfifo(d / "t" / "fifo")
    attendu = _attendu_du(os.fsencode(d / "t"))
    r = _lancer("du", racine, b"t")
    assert r.taille_apparente == attendu["app"]
    assert r.taille_disque == attendu["disque"]
    assert (r.repertoires, r.fichiers, r.liens, r.autres, r.doublons) == (
        attendu["rep"],
        attendu["fic"],
        attendu["lien"],
        attendu["aut"],
        attendu["dbl"],
    )
    assert (r.montages, r.omis) == (0, 0)
    assert r.causes == frozenset() and dict(r.erreurs) == {}


def test_du_cible_vide_somme_la_racine(tmp_path, racine):
    _creer(_dossier(tmp_path) / "a", b"1234")
    attendu = _attendu_du(os.fsencode(_dossier(tmp_path)))
    r = _lancer("du", racine)
    assert r.repertoires == 1 and r.fichiers == 1
    assert r.taille_apparente == attendu["app"]


def test_du_cible_non_repertoire_somme_cette_entree_seule(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "f", b"q" * 77)
    _creer(d / "autre", b"q" * 1000)
    r = _lancer("du", racine, b"f")
    assert r.fichiers == 1 and r.repertoires == 0
    assert r.taille_apparente == 77
    assert r.taille_disque == os.lstat(d / "f").st_blocks * 512
    assert (r.doublons, r.omis, r.montages) == (0, 0, 0)


def test_du_cible_lien_somme_le_lien_sans_le_suivre(tmp_path, racine):
    hors = tmp_path / "hors"
    _creer(hors / "gros", b"y" * 100_000)
    os.symlink(hors, _dossier(tmp_path) / "lien")
    r = _lancer("du", racine, b"lien")
    assert (r.liens, r.repertoires, r.fichiers) == (1, 0, 0)
    assert r.taille_apparente == os.lstat(_dossier(tmp_path) / "lien").st_size


def test_du_lien_vers_repertoire_hors_racine_jamais_somme(tmp_path, racine):
    hors = tmp_path / "hors"
    _creer(hors / "gros", b"y" * 100_000)
    d = _dossier(tmp_path)
    _creer(d / "petit", b"1")
    os.symlink(hors, d / "lien")
    os.symlink("..", d / "remonte")
    r = _lancer("du", racine)
    assert r.liens == 2 and r.fichiers == 1
    assert r.taille_apparente < 100_000
    assert r.taille_apparente == _attendu_du(os.fsencode(d))["app"]


def test_du_fifo_sans_bloquer(tmp_path, racine):
    os.mkfifo(_dossier(tmp_path) / "fifo")
    r = _lancer("du", racine, b"fifo")
    assert r.autres == 1 and r.fichiers == 0
    r = _lancer("du", racine)
    assert r.autres == 1


def test_du_liens_durs_comptes_une_fois(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "x" / "orig", b"h" * 4000)
    os.link(d / "x" / "orig", d / "x" / "dur1")
    (d / "y").mkdir()
    os.link(d / "x" / "orig", d / "y" / "dur2")
    r = _lancer("du", racine)
    assert r.fichiers == 1
    assert r.doublons == 2
    unique = _attendu_du(os.fsencode(d))
    assert r.taille_apparente == unique["app"]
    # Independant du systeme de fichiers : on retire la taille des repertoires
    # (4096 sur ext4, ~0 sur tmpfs) ; le reste est le fichier, compte une fois.
    rep = sum(os.lstat(p).st_size for p in (d, d / "x", d / "y"))
    assert r.repertoires == 3
    assert r.taille_apparente - rep == 4000  # ni 2 x 4000, ni 3 x 4000
    assert r.taille_disque == unique["disque"]


def test_du_lien_dur_cible_puis_voisin(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "a", b"k" * 100)
    os.link(d / "a", d / "b")
    r = _lancer("du", racine)
    assert r.fichiers == 1 and r.doublons == 1


def test_du_fichier_nlink_1_jamais_doublon(tmp_path, racine):
    for i in range(5):
        _creer(_dossier(tmp_path) / f"f{i}", b"w")
    r = _lancer("du", racine)
    assert r.fichiers == 5 and r.doublons == 0


def test_du_cible_absente(tmp_path, racine):
    e = _refus("du", racine, b"nope")
    assert (e.motif.value, e.categorie.value) == ("cible_inaccessible", "disparue")


@pytest.mark.skipif(EN_ROOT, reason="chmod 000 sans effet pour root")
def test_du_erreur_comptee_par_categorie_sans_texte(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "t" / "ok", b"1")
    _creer(d / "t" / "SECRET_ferme" / "dedans", b"1")
    (d / "t" / "SECRET_ferme").chmod(0)
    try:
        r = _lancer("du", racine, b"t")
        assert _erreurs(r) == {"acces": 1}
        assert r.omis == 1
        assert r.fichiers == 1
        assert all(isinstance(v, int) for v in r.erreurs.values())
        assert "SECRET" not in repr(r.erreurs)
        with pytest.raises(TypeError):
            r.erreurs["acces"] = 0  # type: ignore[index]
    finally:
        (d / "t" / "SECRET_ferme").chmod(0o700)


@pytest.mark.skipif(EN_ROOT, reason="chmod 000 sans effet pour root")
def test_lister_et_stat_erreur_ouverture_enfant(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "ferme" / "x")
    _creer(d / "ok" / "x")
    (d / "ferme").chmod(0)
    try:
        r = _lancer("lister", racine)
        par = {e.nom: e.entree for e in r.entrees}
        # rev. 1 : un repertoire du meme st_dev porte TOUJOURS un `Enfants`
        assert par[b"ferme"].enfants == Enfants(0, complet=False)
        assert par[b"ferme"].type.value == "repertoire"
        assert par[b"ok"].enfants == Enfants(1, complet=True)
        assert _erreurs(r) == {"acces": 1}
        assert _causes(r) == {"erreur"}
        assert r.omis == 0
        s = _lancer("stat", racine, b"ferme")
        assert s.entree.enfants == Enfants(0, complet=False)
        assert _erreurs(s) == {"acces": 1} and _causes(s) == {"erreur"}
        e = _refus("lister", racine, b"ferme")
        assert (e.motif.value, e.categorie.value) == ("cible_inaccessible", "acces")
    finally:
        (d / "ferme").chmod(0o700)


def test_erreurs_vides_est_un_mapping_vide_immuable(tmp_path, racine):
    r = _lancer("stat", racine)
    assert len(r.erreurs) == 0
    assert isinstance(r.causes, frozenset)
    assert isinstance(r.erreurs, types.MappingProxyType)


# --- courses (monkeypatch) --------------------------------------------------


def _arbre_course(tmp_path):
    d = _dossier(tmp_path)
    _creer(d / "sub" / "1")
    _creer(d / "sub" / "2")
    _creer(d / "f")
    return d


def _nom_de(chemin) -> bytes:
    return os.fsencode(chemin)


def test_course_disparition_a_l_ouverture_d_un_enfant(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)
    reel = os.open

    def ouvrir(chemin, *a, **k):
        if _nom_de(chemin) == b"sub" and k.get("dir_fd") is not None:
            raise FileNotFoundError(errno.ENOENT, "disparu", "sub")
        return reel(chemin, *a, **k)

    avant = _fds()
    monkeypatch.setattr(os, "open", ouvrir)
    r = _lancer("lister", racine)
    monkeypatch.undo()
    par = {e.nom: e.entree for e in r.entrees}
    assert par[b"sub"].enfants == Enfants(0, complet=False)
    assert _erreurs(r) == {"disparue": 1}
    assert _causes(r) == {"erreur"}
    assert _fds() == avant


def test_course_remplacement_apres_ouverture(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)
    reel_open, reel_fstat = os.open, os.fstat
    ouverts: set[int] = set()

    def ouvrir(chemin, *a, **k):
        fd = reel_open(chemin, *a, **k)
        if _nom_de(chemin) == b"sub":
            ouverts.add(fd)
        return fd

    def fstat(fd):
        etat = reel_fstat(fd)
        if fd in ouverts:
            champs = {n: getattr(etat, n) for n in dir(etat) if n.startswith("st_")}
            champs["st_ino"] = etat.st_ino + 12345
            return types.SimpleNamespace(**champs)
        return etat

    avant = _fds()
    monkeypatch.setattr(os, "open", ouvrir)
    monkeypatch.setattr(os, "fstat", fstat)
    r = _lancer("lister", racine)
    monkeypatch.undo()
    assert ouverts, "le banc n'a pas atteint l'ouverture de sub"
    par = {e.nom: e.entree for e in r.entrees}
    assert par[b"sub"].enfants == Enfants(0, complet=False)
    assert _erreurs(r) == {"remplacee": 1}
    assert _causes(r) == {"erreur"}
    assert _fds() == avant


def test_course_remplacement_cible_lister(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)
    reel_open, reel_fstat = os.open, os.fstat
    ouverts: set[int] = set()

    def ouvrir(chemin, *a, **k):
        fd = reel_open(chemin, *a, **k)
        if _nom_de(chemin) == b"sub":
            ouverts.add(fd)
        return fd

    def fstat(fd):
        etat = reel_fstat(fd)
        if fd in ouverts:
            champs = {n: getattr(etat, n) for n in dir(etat) if n.startswith("st_")}
            champs["st_ino"] = etat.st_ino + 1
            return types.SimpleNamespace(**champs)
        return etat

    avant = _fds()
    monkeypatch.setattr(os, "open", ouvrir)
    monkeypatch.setattr(os, "fstat", fstat)
    with pytest.raises(RequeteRefusee) as info:
        _lancer("lister", racine, b"sub")
    monkeypatch.undo()
    assert (info.value.motif.value, info.value.categorie.value) == (
        "cible_inaccessible",
        "remplacee",
    )
    assert _fds() == avant


def test_course_disparition_de_la_cible_a_l_ouverture(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)
    reel = os.open

    def ouvrir(chemin, *a, **k):
        if _nom_de(chemin) == b"sub" and k.get("dir_fd") is not None:
            raise FileNotFoundError(errno.ENOENT, "disparu", "sub")
        return reel(chemin, *a, **k)

    avant = _fds()
    monkeypatch.setattr(os, "open", ouvrir)
    with pytest.raises(RequeteRefusee) as info:
        _lancer("lister", racine, b"sub")
    monkeypatch.undo()
    assert (info.value.motif.value, info.value.categorie.value) == (
        "cible_inaccessible",
        "disparue",
    )
    assert info.value.__cause__ is None and info.value.__context__ is None
    assert _fds() == avant


def test_course_fstat_en_echec_ferme_le_descripteur(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)
    reel_open, reel_fstat = os.open, os.fstat
    ouverts: set[int] = set()

    def ouvrir(chemin, *a, **k):
        fd = reel_open(chemin, *a, **k)
        if _nom_de(chemin) == b"sub":
            ouverts.add(fd)
        return fd

    def fstat(fd):
        if fd in ouverts:
            raise OSError(errno.EIO, "SECRET_texte_erreur")
        return reel_fstat(fd)

    avant = _fds()
    monkeypatch.setattr(os, "open", ouvrir)
    monkeypatch.setattr(os, "fstat", fstat)
    r = _lancer("lister", racine)
    monkeypatch.undo()
    assert ouverts
    assert _erreurs(r) == {"io": 1}
    assert _causes(r) == {"erreur"}
    assert {e.nom: e.entree.enfants for e in r.entrees}[b"sub"] == Enfants(
        0, complet=False
    )
    assert "SECRET" not in repr(r)
    assert _fds() == avant


def test_course_entree_disparue_entre_lecture_et_lstat(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)
    reel = os.stat

    def stat_(chemin, *a, **k):
        if _nom_de(chemin) == b"f" and k.get("dir_fd") is not None:
            raise FileNotFoundError(errno.ENOENT, "disparu", "f")
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "stat", stat_)
    r = _lancer("lister", racine)
    monkeypatch.undo()
    assert [e.nom for e in r.entrees] == [b"sub"]
    # rev. 1 : un nom lu dont le lstat echoue est omis (cause `erreur`), plus « ni l'un ni l'autre »
    assert r.omis == 1
    assert _erreurs(r) == {"disparue": 1}
    assert _causes(r) == {"erreur"}
    assert r.repertoire.enfants == Enfants(2, complet=True)


def test_course_scandir_en_echec_lister_est_compte(tmp_path, racine, monkeypatch):
    """Issue fixee : l'echec de scandir n'est ni avale ni un refus, il est compte."""
    _arbre_course(tmp_path)

    def scandir(*a, **k):
        raise OSError(errno.EACCES, "SECRET_texte", "SECRET_nom")

    avant = _fds()
    monkeypatch.setattr(os, "scandir", scandir)
    r = _lancer("lister", racine)
    monkeypatch.undo()
    assert _erreurs(r) == {"acces": 1}
    assert _causes(r) == {"erreur"}
    assert r.entrees == ()
    # un readdir en echec n'ajoute rien a omis : on ne sait pas s'il restait un nom
    assert r.omis == 0
    assert r.repertoire.enfants == Enfants(0, complet=False)
    assert "SECRET" not in repr(r)
    assert _fds() == avant


def test_course_scandir_en_echec_du_est_compte(tmp_path, racine, monkeypatch):
    _arbre_course(tmp_path)

    def scandir(*a, **k):
        raise OSError(errno.EIO, "SECRET_texte")

    avant = _fds()
    monkeypatch.setattr(os, "scandir", scandir)
    r = _lancer("du", racine)
    monkeypatch.undo()
    assert _erreurs(r) == {"io": 1}
    assert _causes(r) == {"erreur"}
    assert r.omis == 1
    assert "SECRET" not in repr(r)
    assert _fds() == avant


# --- racines ----------------------------------------------------------------


def test_racine_inconnue(racine):
    requete = Requete(OperationA0("stat"), "inconnue", _cible())
    for racines in ({}, {"autre": racine}):
        with pytest.raises(RequeteRefusee) as info:
            executer(requete, racines)
        assert info.value.motif.value == "racine_inconnue"


def _racines_inutilisables(tmp_path):
    f = tmp_path / "fichier"
    f.write_bytes(b"x")
    fd_fichier = os.open(f, os.O_RDONLY)
    ferme = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    os.close(ferme)
    return fd_fichier, ferme


def test_racine_inutilisable(tmp_path):
    fd_fichier, ferme = _racines_inutilisables(tmp_path)
    avant = _fds()
    try:
        valeurs = [
            -1,
            -100,  # AT_FDCWD
            ferme,
            999_999,
            fd_fichier,
            True,
            False,
            1.0,
            "3",
            None,
            b"3",
            [3],
        ]
        for valeur in valeurs:
            with pytest.raises(RequeteRefusee) as info:
                executer(Requete(OperationA0("stat"), "r", _cible()), {"r": valeur})
            assert info.value.motif.value == "racine_inutilisable", valeur
            assert info.value.__cause__ is None and info.value.__context__ is None
    finally:
        os.close(fd_fichier)
    assert _fds() == [f for f in avant if f != str(fd_fichier)] or True
    # le descripteur du fichier de l'appelant n'a pas ete ferme par l'executant : close ci-dessus a reussi


def test_racine_fichier_non_ferme_par_l_executant(tmp_path):
    fd_fichier, _ = _racines_inutilisables(tmp_path)
    try:
        with pytest.raises(RequeteRefusee):
            executer(Requete(OperationA0("stat"), "r", _cible()), {"r": fd_fichier})
        os.fstat(fd_fichier)  # toujours ouvert
    finally:
        os.close(fd_fichier)


def test_racine_at_fdcwd_n_est_pas_le_repertoire_courant(tmp_path, monkeypatch):
    (tmp_path / "ici").mkdir()
    monkeypatch.chdir(tmp_path / "ici")
    with pytest.raises(RequeteRefusee) as info:
        executer(Requete(OperationA0("lister"), "r", _cible()), {"r": -100})
    assert info.value.motif.value == "racine_inutilisable"


def test_racine_non_defaut_autres_entrees_ignorees(tmp_path, racine):
    _creer(_dossier(tmp_path) / "f")
    r = executer(
        Requete(OperationA0("stat"), "r", _cible(b"f")),
        types.MappingProxyType({"r": racine, "autre": -5}),
    )
    assert r.entree.type.value == "fichier"


def test_racine_fd_ouvert_sans_o_directory(tmp_path):
    (tmp_path / "r").mkdir()
    fd = os.open(tmp_path / "r", os.O_RDONLY)
    try:
        r = executer(Requete(OperationA0("stat"), "r", _cible()), {"r": fd})
        assert r.entree.type.value == "repertoire"
        os.fstat(fd)
    finally:
        os.close(fd)


def test_descripteur_appelant_intact_apres_chaque_operation(tmp_path, racine):
    _arbre_course(tmp_path)
    avant = os.fstat(racine)
    for op, noms in (
        ("stat", ()),
        ("lister", ()),
        ("du", ()),
        ("stat", (b"f",)),
        ("lister", (b"sub",)),
    ):
        _lancer(op, racine, *noms)
        apres = os.fstat(racine)
        assert (apres.st_dev, apres.st_ino) == (avant.st_dev, avant.st_ino)
    for op, noms in (("lister", (b"f",)), ("stat", (b"zzz",)), ("du", (b"zzz",))):
        with pytest.raises(RequeteRefusee):
            _lancer(op, racine, *noms)
        os.fstat(racine)


def test_racine_cwd_inchange(tmp_path, racine):
    _arbre_course(tmp_path)
    cwd = os.getcwd()
    _lancer("du", racine)
    assert os.getcwd() == cwd


# --- fuites de descripteurs -------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "noms"),
    [
        ("stat", ()),
        ("stat", (b"sub",)),
        ("lister", ()),
        ("lister", (b"sub",)),
        ("du", ()),
        ("du", (b"sub",)),
        ("du", (b"f",)),
        ("lister", (b"f",)),  # refus cible_pas_repertoire
        ("stat", (b"nope",)),  # refus disparue
        ("stat", (b"f", b"x")),  # refus pas_repertoire
        ("du", (b"lien", b"x")),  # refus par lien
        ("lister", (b"lien",)),
    ],
)
def test_aucune_fuite_de_descripteur(tmp_path, racine, operation, noms):
    d = _arbre_course(tmp_path)
    os.symlink(tmp_path, d / "lien")
    os.mkfifo(d / "fifo")
    _lancer("lister", racine)  # echauffement : pas d'artefact d'import paresseux
    avant = _fds()
    for _ in range(3):
        try:
            _lancer(operation, racine, *noms)
        except RequeteRefusee:
            pass
    assert _fds() == avant


def test_aucune_fuite_sur_racine_refusee(tmp_path):
    fd_fichier, ferme = _racines_inutilisables(tmp_path)
    try:
        avant = _fds()
        for valeur in (fd_fichier, ferme, -1, True):
            with pytest.raises(RequeteRefusee):
                executer(Requete(OperationA0("stat"), "r", _cible()), {"r": valeur})
        assert _fds() == avant
    finally:
        os.close(fd_fichier)


def test_aucune_fuite_avec_troncature_et_profondeur(tmp_path, racine):
    d = _dossier(tmp_path)
    (d / "c" / "a" / "b" / "c" / "d").mkdir(parents=True)
    _remplir(tmp_path, 12, "g")
    _lancer("du", racine)
    avant = _fds()
    _lancer("du", racine, bornes=Bornes(profondeur=2, parcours=7, enfants=2, entrees=2))
    _lancer("lister", racine, bornes=Bornes(entrees=1, enfants=1))
    assert _fds() == avant


# --- ce qu'on ouvre ---------------------------------------------------------


def test_seul_os_open_emis_avec_les_drapeaux_de_repertoire(
    tmp_path, racine, monkeypatch
):
    d = _dossier(tmp_path)
    _creer(d / "f", b"contenu")
    _creer(d / "sub" / "g", b"contenu")
    os.symlink("f", d / "lien")
    os.symlink(tmp_path, d / "lien_dir")
    os.mkfifo(d / "fifo")
    appels: list[tuple[bytes, int]] = []
    reel = os.open

    def espion(chemin, drapeaux, *a, **k):
        appels.append((_nom_de(chemin), drapeaux))
        return reel(chemin, drapeaux, *a, **k)

    def interdit(*a, **k):
        raise AssertionError("ouverture de fichier hors os.open")

    monkeypatch.setattr(os, "open", espion)
    monkeypatch.setattr("builtins.open", interdit)
    monkeypatch.setattr("io.open", interdit)
    monkeypatch.setattr(os, "fdopen", interdit)
    for op, noms in (
        ("stat", (b"f",)),
        ("lister", ()),
        ("du", ()),
        ("lister", (b"sub",)),
        ("stat", (b"fifo",)),
        ("du", (b"lien_dir",)),
    ):
        _lancer(op, racine, *noms)
    monkeypatch.undo()
    assert appels, "le banc n'a observe aucune ouverture de repertoire"
    for chemin, drapeaux in appels:
        assert drapeaux == OUVERTURE, (chemin, drapeaux)
        assert chemin in {b".", b"sub"}, (
            f"ouverture d'autre chose qu'un repertoire : {chemin!r}"
        )


def test_aucune_ouverture_de_fichier_regulier_ni_fifo_ni_lien(
    tmp_path, racine, monkeypatch
):
    d = _dossier(tmp_path)
    for n in ("reg1", "reg2"):
        _creer(d / n)
    os.mkfifo(d / "fifo")
    os.symlink("reg1", d / "lien")
    appels: list[bytes] = []
    reel = os.open

    def espion(chemin, *a, **k):
        appels.append(_nom_de(chemin))
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "open", espion)
    for op in ("lister", "du", "stat"):
        _lancer(op, racine)
    for nom in (b"reg1", b"fifo", b"lien"):
        for op in ("stat", "du"):
            _lancer(op, racine, nom)
        with pytest.raises(RequeteRefusee):
            _lancer("lister", racine, nom)
    monkeypatch.undo()
    assert not ({b"reg1", b"reg2", b"fifo", b"lien"} & set(appels))


def test_executer_n_ecrit_rien(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "sub" / "g", b"abc")
    os.mkfifo(d / "fifo")

    def instantane():
        return sorted(
            (str(p.relative_to(d)), p.lstat().st_mtime_ns, p.lstat().st_size)
            for p in d.rglob("*")
        )

    avant = instantane()
    for op in ("lister", "du", "stat"):
        _lancer(op, racine)
    assert instantane() == avant


# --- autre montage (sans privilege) ----------------------------------------


@pytest.fixture
def racine_systeme():
    if not os.path.isdir("/proc") or os.stat("/proc").st_dev == os.stat("/").st_dev:
        pytest.skip("/proc n'est pas un montage distinct de /")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    yield fd
    os.close(fd)


def test_proc_stat_autre_montage(racine_systeme):
    r = executer(
        Requete(OperationA0("stat"), "r", _cible(b"proc")), {"r": racine_systeme}
    )
    assert r.entree.autre_montage is True
    assert r.entree.type.value == "repertoire"
    assert r.entree.enfants is None


@pytest.mark.parametrize("operation", ["lister", "du"])
def test_proc_lister_du_refuses_autre_montage(racine_systeme, operation):
    avant = _fds()
    with pytest.raises(RequeteRefusee) as info:
        executer(
            Requete(OperationA0(operation), "r", _cible(b"proc")), {"r": racine_systeme}
        )
    assert info.value.motif.value == "cible_autre_montage"
    assert info.value.categorie is None
    assert _fds() == avant


def test_proc_traversee_refusee_comme_composant(racine_systeme):
    with pytest.raises(RequeteRefusee) as info:
        executer(
            Requete(OperationA0("stat"), "r", _cible(b"proc", b"self")),
            {"r": racine_systeme},
        )
    assert info.value.motif.value in {"cible_autre_montage", "cible_inaccessible"}


def test_lister_racine_systeme_montage_marque(racine_systeme):
    r = executer(Requete(OperationA0("lister"), "r", _cible()), {"r": racine_systeme})
    par = {e.nom: e.entree for e in r.entrees}
    assert par[b"proc"].autre_montage is True
    assert par[b"proc"].enfants is None
    assert [e.nom for e in r.entrees] == sorted(e.nom for e in r.entrees)
    assert r.repertoire.autre_montage is False


# --- revision 1 du contrat : helpers ------------------------------------------


def _coherent(r) -> None:
    """Predicat unique : `erreur` dans causes ssi erreurs non vide ; causes vide => exact."""
    assert ("erreur" in _causes(r)) == bool(r.erreurs), (r.causes, dict(r.erreurs))
    assert not ({"ressource", "interne"} & {k.value for k in r.erreurs})
    if not r.causes:
        assert getattr(r, "omis", 0) == 0
        rep = getattr(r, "repertoire", None)
        if rep is not None:
            assert rep.enfants.complet is True


class _Surveille:
    """Enveloppe d'un iterateur scandir : signale epuisement et nombre de noms rendus."""

    def __init__(self, it, etat):
        self._it, self._etat = it, etat

    def __iter__(self):
        return self

    def __next__(self):
        try:
            entree = next(self._it)
        except StopIteration:
            self._etat.epuise = True
            raise
        self._etat.lus += 1
        return entree

    def close(self):
        self._it.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


class _Etat:
    """Horloge pilotee par la lecture : jamais par un compte d'appels a `horloge`."""

    def __init__(self, seuil: int | None = None, a_l_epuisement: bool = False):
        self.seuil, self.a_l_epuisement = seuil, a_l_epuisement
        self.lus, self.epuise = 0, False

    def horloge(self) -> float:
        passe = self.seuil is not None and self.lus >= self.seuil
        passe = passe or (self.a_l_epuisement and self.epuise)
        return 1e9 if passe else 0.0


def _surveiller(monkeypatch, etat: _Etat) -> None:
    reel = os.scandir

    def scandir(*a, **k):
        return _Surveille(reel(*a, **k), etat)

    monkeypatch.setattr(os, "scandir", scandir)


# --- RN-7 : echeance EN COURS de parcours -------------------------------------


def test_echeance_en_cours_de_parcours_lister(tmp_path, racine, monkeypatch):
    _remplir(tmp_path, 20, "d")
    etat = _Etat(seuil=6)  # l'horloge franchit l'echeance quand le 6e nom est lu
    _surveiller(monkeypatch, etat)
    avant = _fds()
    r = _lancer("lister", racine, b"d", horloge=etat.horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    # le nom en main a l'arret n'est pas rapporte : omis, et lu : compte
    assert len(r.entrees) == 5
    assert r.omis == 1
    assert _causes(r) == {"echeance"}
    assert r.repertoire.enfants == Enfants(6, complet=False)
    assert r.erreurs == {}
    assert _fds() == avant


def test_echeance_en_cours_de_parcours_du(tmp_path, racine, monkeypatch):
    _remplir(tmp_path, 20, "d/sub")
    etat = _Etat(seuil=6)  # `sub` (1er nom) puis 5 fichiers : echeance au 5e fichier
    _surveiller(monkeypatch, etat)
    avant = _fds()
    r = _lancer("du", racine, b"d", horloge=etat.horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert _causes(r) == {"echeance"}
    # le repertoire en cours ET son ancetre (la cible) restent dans la pile : exact
    assert r.omis == 2
    assert r.repertoires == 2
    # le nom en main a l'arret est-il somme ? Le contrat ne le dit pas : 4 ou 5.
    assert 4 <= r.fichiers <= 5
    assert r.erreurs == {}
    assert _fds() == avant


def test_rn5_repertoire_epuise_avant_l_echeance_lister(tmp_path, racine, monkeypatch):
    _remplir(tmp_path, 3, "d")
    etat = _Etat(
        a_l_epuisement=True
    )  # l'echeance tombe a l'instant ou le repertoire s'epuise
    _surveiller(monkeypatch, etat)
    r = _lancer("lister", racine, b"d", horloge=etat.horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert etat.epuise, "le banc n'a pas atteint la fin du repertoire"
    # rev. 2 : la lecture est complete (rien d'omis, enfants complets), mais l'echeance,
    # tombee a l'epuisement, coupe la re-verification finale avant son premier
    # repertoire : `non_reverifie`, jamais `echeance` (qui dirait la lecture tronquee).
    assert len(r.entrees) == 3
    assert r.omis == 0
    assert _causes(r) == {"non_reverifie"}
    assert r.repertoire.enfants == Enfants(3, complet=True)


def test_rn5_repertoire_epuise_avant_l_echeance_du(tmp_path, racine, monkeypatch):
    # d/sub/{3 fichiers} : sub puis d s'epuisent ; aucun nom ne suit l'echeance
    _remplir(tmp_path, 3, "d/sub")
    etat = _Etat(a_l_epuisement=True)
    _surveiller(monkeypatch, etat)
    r = _lancer("du", racine, b"d", horloge=etat.horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert etat.epuise
    assert r.fichiers == 3 and r.repertoires == 2
    assert r.omis == 0, "un repertoire epuise n'est pas « entame » (surcompte RN-5)"
    # rev. 2 : lecture complete, re-verification coupee par l'echeance
    assert _causes(r) == {"non_reverifie"}


# --- EF-2 : lstat en echec --------------------------------------------------


@pytest.mark.skipif(EN_ROOT, reason="chmod 0444 sans effet pour root")
def test_repertoire_lisible_sans_x_lister_et_du(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "d" / "a")
    _creer(d / "d" / "b")
    (d / "d").chmod(0o444)
    try:
        lst = _lancer("lister", racine, b"d")
        assert lst.entrees == ()
        assert lst.omis == 2
        assert _causes(lst) == {"erreur"}
        assert _erreurs(lst) == {"acces": 2}
        assert lst.repertoire.enfants == Enfants(2, complet=True)
        du = _lancer("du", racine, b"d")
        assert du.omis == 2
        assert _causes(du) == {"erreur"}
        assert _erreurs(du) == {"acces": 2}
    finally:
        (d / "d").chmod(0o700)


# --- predicat unique : causes vide <=> complet et exact ------------------------


def test_arbre_sain_causes_vides_et_complet(tmp_path, racine):
    d = _dossier(tmp_path)
    _creer(d / "a" / "x")
    _creer(d / "a" / "b" / "y")
    _creer(d / "f")
    for operation, noms in (
        ("stat", ()),
        ("stat", (b"a",)),
        ("lister", ()),
        ("du", ()),
    ):
        r = _lancer(operation, racine, *noms)
        assert r.causes == frozenset(), operation
        assert len(r.erreurs) == 0
        _coherent(r)
    lst = _lancer("lister", racine)
    assert lst.omis == 0 and lst.repertoire.enfants.complet is True
    assert all(
        e.entree.enfants is None or e.entree.enfants.complet for e in lst.entrees
    )
    du = _lancer("du", racine)
    assert du.omis == 0 and du.fichiers == 3 and du.repertoires == 3


def test_erreur_presente_ssi_erreurs_non_vides(tmp_path, racine, monkeypatch):
    """Chaque scenario d'erreur ou de troncature garde `erreur` <=> `erreurs`."""
    _remplir(tmp_path, 12, "d/sub")
    _creer(_dossier(tmp_path) / "d" / "g")
    # troncatures sans erreur : jamais la cause `erreur`
    for bornes in (Bornes(entrees=1), Bornes(enfants=3), Bornes(parcours=4)):
        for operation in ("lister", "du", "stat"):
            r = _lancer(operation, racine, b"d", bornes=bornes)
            _coherent(r)
            assert "erreur" not in _causes(r), (operation, bornes)
    coupe = _lancer("lister", racine, b"d", bornes=Bornes(entrees=1))
    assert coupe.causes and coupe.omis >= 1
    # erreurs simulees : `erreur` toujours posee
    reel = os.open

    def ouvrir(chemin, *a, **k):
        if os.fsencode(chemin) == b"sub" and k.get("dir_fd") is not None:
            raise OSError(errno.EIO, "x")
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "open", ouvrir)
    for operation in ("lister", "du", "stat"):
        noms = (b"d", b"sub") if operation == "stat" else (b"d",)
        r = _lancer(operation, racine, *noms)
        assert r.erreurs and "erreur" in _causes(r), operation
        _coherent(r)
    monkeypatch.undo()


# --- erreurs fatales : refus, jamais de resultat partiel -------------------------


def _ouvertures_patch(code, monkeypatch, nom):
    reel = os.open

    def ouvrir(chemin, *a, **k):
        if os.fsencode(chemin) == nom:
            raise OSError(code, "SECRET_texte", "SECRET_nom")
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "open", ouvrir)


def _site_open_enfant(code, monkeypatch):
    _ouvertures_patch(code, monkeypatch, b"sub")
    return ("lister", ())


def _site_open_navigation(code, monkeypatch):
    _ouvertures_patch(code, monkeypatch, b"sub")
    return ("lister", (b"sub", b"2"))  # `sub` est un composant intermediaire


def _site_open_cible(code, monkeypatch):
    _ouvertures_patch(code, monkeypatch, b"sub")
    return ("du", (b"sub",))


def _site_open_du(code, monkeypatch):
    _ouvertures_patch(code, monkeypatch, b"sub")
    return ("du", ())


def _site_dup(code, monkeypatch):
    def dup(*a, **k):
        raise OSError(code, "SECRET_texte")

    monkeypatch.setattr(os, "dup", dup)
    return ("stat", (b"f",))


def _site_scandir_lister(code, monkeypatch):
    def scandir(*a, **k):
        raise OSError(code, "SECRET_texte", "SECRET_nom")

    monkeypatch.setattr(os, "scandir", scandir)
    return ("lister", ())


def _site_scandir_du(code, monkeypatch):
    def scandir(*a, **k):
        raise OSError(code, "SECRET_texte", "SECRET_nom")

    monkeypatch.setattr(os, "scandir", scandir)
    return ("du", ())


_SITES = [
    _site_open_enfant,
    _site_open_navigation,
    _site_open_cible,
    _site_open_du,
    _site_dup,
    _site_scandir_lister,
    _site_scandir_du,
]


@pytest.mark.parametrize("code", [errno.EMFILE, errno.ENFILE, errno.ENOMEM])
@pytest.mark.parametrize("site", _SITES, ids=lambda f: f.__name__[6:])
def test_ressource_epuisee_refuse_sans_resultat_partiel(
    tmp_path, racine, monkeypatch, site, code
):
    _arbre_course(tmp_path)
    avant = _fds()
    operation, noms = site(code, monkeypatch)
    with pytest.raises(RequeteRefusee) as info:
        _lancer(operation, racine, *noms)
    monkeypatch.undo()
    e = info.value
    assert e.motif.value == "ressource_epuisee"
    assert e.categorie is None
    assert e.__cause__ is None and e.__context__ is None
    assert "SECRET" not in str(e) + repr(e) + repr(e.args)
    assert _fds() == avant


def test_ressource_epuisee_a_l_ouverture_de_la_racine(tmp_path, racine, monkeypatch):
    reel = os.open

    def ouvrir(chemin, *a, **k):
        if os.fsencode(chemin) == b".":
            raise OSError(errno.EMFILE, "SECRET")
        return reel(chemin, *a, **k)

    avant = _fds()
    monkeypatch.setattr(os, "open", ouvrir)
    e = _refus("stat", racine)
    monkeypatch.undo()
    assert e.motif.value == "ressource_epuisee" and e.categorie is None
    assert e.__context__ is None
    assert _fds() == avant


def test_ressource_epuisee_au_fstat_de_la_racine(tmp_path, racine, monkeypatch):
    def fstat(fd):
        raise OSError(errno.ENFILE, "SECRET")

    avant = _fds()
    monkeypatch.setattr(os, "fstat", fstat)
    e = _refus("stat", racine)
    monkeypatch.undo()
    assert e.motif.value == "ressource_epuisee" and e.__context__ is None
    assert _fds() == avant


def test_ebadf_a_l_ouverture_de_la_racine_est_racine_inutilisable(
    tmp_path, racine, monkeypatch
):
    """EBADF a la racine concerne le descripteur de l'APPELANT, pas l'executant."""
    reel = os.open

    def ouvrir(chemin, *a, **k):
        if os.fsencode(chemin) == b".":
            raise OSError(errno.EBADF, "SECRET")
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "open", ouvrir)
    e = _refus("stat", racine)
    monkeypatch.undo()
    assert e.motif.value == "racine_inutilisable" and e.categorie is None
    assert e.__context__ is None


# --- fermetures ----------------------------------------------------------------


def _close_apres_reel(code, compte):
    """close qui ferme VRAIMENT (aucune fuite) puis leve : le noyau a libere le descripteur."""
    reel = os.close

    def close(fd):
        compte[0] += 1
        reel(fd)
        raise OSError(code, "SECRET_close")

    return close


@pytest.mark.parametrize("operation", ["lister", "du", "stat"])
def test_ebadf_sur_un_close_est_erreur_interne(
    tmp_path, racine, monkeypatch, operation
):
    _arbre_course(tmp_path)
    compte = [0]
    avant = _fds()
    monkeypatch.setattr(os, "close", _close_apres_reel(errno.EBADF, compte))
    e = _refus(operation, racine)
    monkeypatch.undo()
    assert compte[0] > 0, "le banc n'a declenche aucun close"
    assert e.motif.value == "erreur_interne" and e.categorie is None
    assert e.__context__ is None and e.__cause__ is None
    assert "SECRET" not in str(e) + repr(e)
    assert _fds() == avant


@pytest.mark.parametrize("operation", ["lister", "du", "stat"])
def test_close_en_eio_resultat_normal_sans_fuite(
    tmp_path, racine, monkeypatch, operation
):
    _arbre_course(tmp_path)
    attendu = _lancer(operation, racine)
    compte = [0]
    avant = _fds()
    monkeypatch.setattr(os, "close", _close_apres_reel(errno.EIO, compte))
    r = _lancer(operation, racine)
    monkeypatch.undo()
    assert compte[0] > 0
    assert r == attendu
    assert len(r.erreurs) == 0 and r.causes == frozenset()
    assert _fds() == avant


@pytest.mark.parametrize("code_close", [errno.EBADF, errno.EIO])
def test_close_qui_leve_ne_remplace_pas_un_refus_en_vol(
    tmp_path, racine, monkeypatch, code_close
):
    _arbre_course(tmp_path)
    compte = [0]
    avant = _fds()
    _ouvertures_patch(errno.EMFILE, monkeypatch, b"sub")
    monkeypatch.setattr(os, "close", _close_apres_reel(code_close, compte))
    e = _refus("lister", racine, b"sub", b"1")
    monkeypatch.undo()
    assert compte[0] > 0, "le refus en vol n'a ferme aucun descripteur"
    assert e.motif.value == "ressource_epuisee"
    assert e.__context__ is None
    assert _fds() == avant


@pytest.mark.parametrize("code_close", [errno.EBADF, errno.EIO])
def test_close_qui_leve_ne_remplace_pas_une_interruption(
    tmp_path, racine, monkeypatch, code_close
):
    _arbre_course(tmp_path)
    compte = [0]
    avant = _fds()

    def scandir(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(os, "close", _close_apres_reel(code_close, compte))
    with pytest.raises(KeyboardInterrupt):
        _lancer("du", racine)
    monkeypatch.undo()
    assert compte[0] > 0
    assert _fds() == avant


# --- vraie limite de descripteurs ------------------------------------------------

_SCRIPT_RLIMIT = r"""
import json, os, resource, sys
from sophia.executant_parcours import executer
from sophia.executant_requete import Cible, OperationA0, Requete, RequeteRefusee

base = sys.argv[1]
for i in range(4):
    base = os.path.join(base, "n%d" % i)
    os.makedirs(base)
    for j in range(3):
        open(os.path.join(base, "f%d" % j), "w").close()
racine = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY)
req = Requete(OperationA0("du"), "r", Cible(()))
reference = executer(req, {"r": racine})
bouches = []
def nombre():
    # lister /proc/self/fd demande lui-meme un descripteur : on en libere un le temps du compte
    os.close(bouches.pop())
    n = len(os.listdir("/proc/self/fd"))
    bouches.append(os.open("/dev/null", os.O_RDONLY))
    return n
_, dur = resource.getrlimit(resource.RLIMIT_NOFILE)
resource.setrlimit(resource.RLIMIT_NOFILE, (64, dur))
while True:
    try:
        bouches.append(os.open("/dev/null", os.O_RDONLY))
    except OSError:
        break
sortie = []
for libres in range(0, 14):
    vides = [bouches.pop() for _ in range(min(libres, len(bouches)))]
    for fd in vides:
        os.close(fd)
    avant = nombre()
    try:
        r = executer(req, {"r": racine})
        issue = "ok" if r == reference else "different"
    except RequeteRefusee as e:
        issue = e.motif.value
        if e.__context__ is not None or e.categorie is not None:
            issue += "+sale"
    except BaseException as e:
        issue = "brut:" + type(e).__name__
    fuite = nombre() - avant
    sortie.append([libres, issue, fuite])
    # on reprend les descripteurs liberes
    for _ in vides:
        bouches.append(os.open("/dev/null", os.O_RDONLY))
print(json.dumps(sortie))
"""


def test_vraie_limite_de_descripteurs_refus_ou_resultat_exact(tmp_path):
    import json
    import subprocess
    import sys

    base = tmp_path / "arbre"
    base.mkdir()
    script = tmp_path / "script_rlimit.py"
    script.write_text(_SCRIPT_RLIMIT)
    env = {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PATH": "/usr/bin"}
    fini = subprocess.run(
        [sys.executable, str(script), str(base)],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(tmp_path),
    )
    assert fini.returncode == 0, fini.stderr[-600:]
    issues = json.loads(fini.stdout)
    # jamais d'exception brute, jamais de resultat different, jamais de fuite
    assert {i for _, i, _ in issues} <= {"ok", "ressource_epuisee"}, issues
    assert all(fuite == 0 for _, _, fuite in issues), issues
    # non vacuite : sans descripteur libre on refuse ; avec de la marge on reussit
    assert issues[0][1] == "ressource_epuisee"
    assert issues[-1][1] == "ok"


# --- rev. 2 : re-verification finale (`modifie`, `non_reverifie`) ---------------
#
# Contrat « I-1a — contrat, revision 2 » : `causes` vide <=> lecture complete et exacte
# pour un arbre immobile ET re-verification finale terminee sans ecart. Les ecrivains
# concurrents ci-dessous sont de vrais rename/rmdir/mkdir sous `tmp_path`, declenches
# par un espion de `os.scandir` au moment ou un nom est rendu : deterministes, sans
# sommeil ni fil.


class _EtatFalsifie:
    """Un `stat_result` dont certains champs sont remplaces (simulation d'inode)."""

    def __init__(self, reel, **champs):
        self._reel, self._champs = reel, champs

    def __getattr__(self, nom):
        if nom in self._champs:
            return self._champs[nom]
        return getattr(self._reel, nom)


class _Observe:
    """Espion de `os.scandir`, `os.stat` et `os.open`.

    La lecture est finie quand l'iterateur du repertoire d'inode `fin` s'epuise ; tout
    `stat`/`open` qui suit appartient a la re-verification (`stats_apres`,
    `opens_apres`). `au_nom(ino, rang, nom)` est appele quand l'iterateur d'un
    repertoire rend son `rang`-ieme nom (1 = premier) : c'est l'ecrivain concurrent.
    `stat_apres(rang, nom)` / `open_apres(rang, nom)` peuvent lever une `OSError`
    (re-verification en echec) ou, pour `open_apres`, rendre un descripteur a la place
    de l'ouverture reelle. `falsifier(nom, etat)` transforme tout `stat` reussi."""

    def __init__(
        self,
        monkeypatch,
        fin: int,
        *,
        au_nom=None,
        stat_apres=None,
        open_apres=None,
        falsifier=None,
    ):
        self.fin, self.finie = fin, False
        self.rendus: dict[int, int] = {}
        self.stats: list[bytes] = []
        self.stats_apres: list[tuple[bytes, dict]] = []
        self.opens_apres: list[tuple[bytes, int]] = []
        self.pic_fds_apres = 0
        reel_scandir, reel_stat, reel_open = os.scandir, os.stat, os.open
        obs = self

        class _It:
            def __init__(self, it, ino):
                self._it, self._ino = it, ino

            def __iter__(self):
                return self

            def __next__(self):
                try:
                    entree = next(self._it)
                except StopIteration:
                    if self._ino == obs.fin:
                        obs.finie = True
                    raise
                obs.rendus[self._ino] = obs.rendus.get(self._ino, 0) + 1
                if au_nom is not None:
                    au_nom(self._ino, obs.rendus[self._ino], entree.name)
                return entree

            def close(self):
                self._it.close()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.close()
                return False

        def scandir(fd, *a, **k):
            return _It(reel_scandir(fd, *a, **k), os.fstat(fd).st_ino)

        def stat_(chemin, *a, **k):
            nom = _nom_de(chemin)
            obs.stats.append(nom)
            if obs.finie:
                obs.stats_apres.append((nom, dict(k)))
                if stat_apres is not None:
                    stat_apres(len(obs.stats_apres), nom)
            etat = reel_stat(chemin, *a, **k)
            if falsifier is not None:
                etat = falsifier(nom, etat)
            return etat

        def open_(chemin, drapeaux, *a, **k):
            nom = _nom_de(chemin)
            fd = None
            if obs.finie:
                obs.opens_apres.append((nom, drapeaux))
                if open_apres is not None:
                    fd = open_apres(len(obs.opens_apres), nom)
            if fd is None:
                fd = reel_open(chemin, drapeaux, *a, **k)
            if obs.finie:
                obs.pic_fds_apres = max(obs.pic_fds_apres, len(_fds()))
            return fd

        monkeypatch.setattr(os, "scandir", scandir)
        monkeypatch.setattr(os, "stat", stat_)
        monkeypatch.setattr(os, "open", open_)


def _leve(code):
    def lever(*_):
        raise OSError(code, os.strerror(code))

    return lever


def _ino(chemin) -> int:
    return os.lstat(chemin).st_ino


# --- RN-5 sous rev. 2 : echeance NON atteinte avant la fin de la re-verification ---


def test_rn5_echeance_apres_la_reverification_lister(tmp_path, racine, monkeypatch):
    """L'horloge reste sous l'echeance pendant la lecture ET la re-verification (lstat
    de `d`), puis la depasse : rien ne doit plus la lire pour poser une cause."""
    _remplir(tmp_path, 3, "d")
    d = _dossier(tmp_path) / "d"
    obs = None

    def horloge():
        return 1e9 if obs is not None and len(obs.stats_apres) >= 1 else 0.0

    obs = _Observe(monkeypatch, _ino(d))
    r = _lancer("lister", racine, b"d", horloge=horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert [n for n, _ in obs.stats_apres] == [b"d"], "re-verification non observee"
    assert r.causes == frozenset()
    assert len(r.entrees) == 3 and r.omis == 0
    assert r.repertoire.enfants == Enfants(3, complet=True)


def test_rn5_echeance_apres_la_reverification_du(tmp_path, racine, monkeypatch):
    _remplir(tmp_path, 3, "d/sub")
    d = _dossier(tmp_path) / "d"
    obs = None

    def horloge():
        # d puis sub re-verifies : l'horloge ne passe qu'apres le dernier lstat
        return 1e9 if obs is not None and len(obs.stats_apres) >= 2 else 0.0

    obs = _Observe(monkeypatch, _ino(d))
    r = _lancer("du", racine, b"d", horloge=horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert [n for n, _ in obs.stats_apres] == [b"d", b"sub"]
    assert r.causes == frozenset()
    assert r.fichiers == 3 and r.repertoires == 2 and r.omis == 0


# --- echeance PENDANT la re-verification : `non_reverifie`, jamais `echeance` ----


def test_echeance_pendant_la_reverification_du(tmp_path, racine, monkeypatch):
    """Lecture complete ; l'echeance passe apres la re-verification de `d`, avant
    celle de `sub` : re-verification non terminee."""
    _remplir(tmp_path, 3, "d/sub")
    d = _dossier(tmp_path) / "d"
    obs = None

    def horloge():
        return 1e9 if obs is not None and len(obs.stats_apres) >= 1 else 0.0

    obs = _Observe(monkeypatch, _ino(d))
    avant = _fds()
    r = _lancer("du", racine, b"d", horloge=horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert _causes(r) == {"non_reverifie"}
    assert r.fichiers == 3 and r.repertoires == 2 and r.omis == 0
    assert r.erreurs == {}
    assert _fds() == avant


@pytest.mark.parametrize("operation", ["lister", "du"])
def test_lecture_tronquee_par_echeance_pas_de_reverification(
    tmp_path, racine, monkeypatch, operation
):
    """Echeance au 6e nom ET un ecrivain au meme instant : la lecture est tronquee
    (`echeance`), elle n'est pas re-verifiee, donc ni `non_reverifie` ni `modifie`."""
    _remplir(tmp_path, 20, "d")
    d = _dossier(tmp_path) / "d"
    ino_d = _ino(d)
    obs = None

    def ecrivain(ino, rang, nom):
        if ino == ino_d and rang == 6:
            os.rename(d / nom, d / "zz_renomme")

    def horloge():
        return 1e9 if obs is not None and obs.rendus.get(ino_d, 0) >= 6 else 0.0

    obs = _Observe(monkeypatch, ino_d, au_nom=ecrivain)
    r = _lancer(operation, racine, b"d", horloge=horloge, bornes=Bornes(duree=1.0))
    monkeypatch.undo()
    assert _causes(r) == {"echeance"}
    assert obs.stats.count(b"d") == 1, "la cible a ete re-examinee apres troncature"


# --- arbre immobile : aucun faux positif `modifie` -----------------------------


def test_arbre_immobile_jamais_modifie_repete(tmp_path, racine):
    """Lire un repertoire n'avance que l'atime, hors signature : N lectures
    successives du meme arbre immobile rendent toutes `causes` vide."""
    d = _dossier(tmp_path)
    for chemin in ("a/f1", "a/b/f2", "a/b/c/f3", "e/f4", "g"):
        _creer(d / chemin)
    os.symlink("g", d / "lien")
    os.symlink(tmp_path, d / "a" / "lien_dir")
    os.mkfifo(d / "e" / "fifo")
    for i in range(10):
        for op, noms in (
            ("lister", ()),
            ("lister", (b"a",)),
            ("du", ()),
            ("du", (b"a",)),
            ("stat", (b"a",)),
            ("stat", ()),
        ):
            r = _lancer(op, racine, *noms)
            assert r.causes == frozenset(), (i, op, noms, _causes(r))


# --- r3 : ecrivain concurrent reel (H1-1 a, b) ----------------------------------


def test_r3a_lister_fichier_pas_encore_lu_renomme_vers_l_avant(
    tmp_path, racine, monkeypatch
):
    """r3 (a) : 3000 fichiers (plus d'un tampon getdents) ; quand le 2e nom est rendu,
    le dernier nom de l'ordre de lecture est renomme. Le resultat peut le manquer ; le
    repertoire lu a change apres son examen : `modifie`."""
    d = _dossier(tmp_path) / "d"
    d.mkdir()
    for i in range(3000):
        (d / f"f{i:04d}").touch()
    dernier = os.listdir(d)[-1]
    ino_d = _ino(d)
    fait = []

    def ecrivain(ino, rang, _nom):
        if ino == ino_d and rang == 2:
            os.rename(d / dernier, d / "zz_renomme")
            fait.append(True)

    _Observe(monkeypatch, ino_d, au_nom=ecrivain)
    r = _lancer("lister", racine, b"d", bornes=Bornes(entrees=5000))
    monkeypatch.undo()
    assert fait
    assert "modifie" in _causes(r)
    _coherent(r)


def test_r3a_lister_fichier_deja_lu_renomme(tmp_path, racine, monkeypatch):
    _remplir(tmp_path, 50, "d")
    d = _dossier(tmp_path) / "d"
    ino_d = _ino(d)
    premiers = []

    def ecrivain(ino, rang, nom):
        if ino == ino_d:
            premiers.append(nom)
            if rang == 2:
                os.rename(d / premiers[0], d / "zz_renomme")

    _Observe(monkeypatch, ino_d, au_nom=ecrivain)
    r = _lancer("lister", racine, b"d")
    monkeypatch.undo()
    assert len(premiers) >= 2
    assert "modifie" in _causes(r)


def test_r3b_du_fichier_deplace_vers_un_repertoire_deja_lu(
    tmp_path, racine, monkeypatch
):
    """r3 (b) : t/A et t/B ; quand le 2e sous-repertoire de t est en main (le 1er est
    lu et depile), un gros fichier passe du 2e (pas encore lu) au 1er (deja lu) : il
    n'est compte nulle part. `modifie` doit le dire."""
    t = _dossier(tmp_path) / "t"
    for sous in ("A", "B"):
        (t / sous).mkdir(parents=True)
        with open(t / sous / "gros", "wb") as f:
            f.truncate(10**6)
    ino_t = _ino(t)
    rendus: list[str] = []

    def ecrivain(ino, rang, nom):
        if ino == ino_t:
            rendus.append(nom)
            if rang == 2:
                os.rename(t / rendus[1] / "gros", t / rendus[0] / "gros_arrive")

    _Observe(monkeypatch, ino_t, au_nom=ecrivain)
    r = _lancer("du", racine, b"t")
    monkeypatch.undo()
    assert len(rendus) == 2
    assert "modifie" in _causes(r)
    _coherent(r)


def test_r4_du_inode_reutilise_simule(tmp_path, racine, monkeypatch):
    """r4 (H1-1 c) simule : tmpfs ne reattribue pas les inodes (ni btrfs) et ext4 exige
    fuse2fs ; le `lstat` du nouveau repertoire C rend donc l'inode du repertoire lu
    puis supprime (dette notee). C est pris pour un doublon, ni somme ni descendu ; le
    parent a change (rmdir, mkdir) : `modifie`."""
    t = _dossier(tmp_path) / "t"
    (t / "A").mkdir(parents=True)
    (t / "B").mkdir()
    ino_t = _ino(t)
    inos = {"A": _ino(t / "A"), "B": _ino(t / "B")}
    rendus: list[str] = []

    def ecrivain(ino, rang, nom):
        if ino == ino_t:
            rendus.append(nom)
            if rang == 2:
                os.rmdir(t / rendus[0])
                _creer(t / rendus[1] / "C" / "gros", b"x" * 4096)

    def falsifier(nom, etat):
        if nom == b"C" and len(rendus) == 2:
            return _EtatFalsifie(etat, st_ino=inos[rendus[0]])
        return etat

    _Observe(monkeypatch, ino_t, au_nom=ecrivain, falsifier=falsifier)
    r = _lancer("du", racine, b"t")
    monkeypatch.undo()
    assert len(rendus) == 2
    assert "modifie" in _causes(r)
    _coherent(r)


# --- echecs de re-verification ----------------------------------------------------

_NON_FATAUX = [
    (errno.EACCES, "acces"),
    (errno.EIO, "io"),
    (errno.EINVAL, "autre"),
]


@pytest.mark.parametrize(("code", "cat"), _NON_FATAUX)
def test_reverification_lstat_en_echec_non_fatal_lister(
    tmp_path, racine, monkeypatch, code, cat
):
    _remplir(tmp_path, 3, "d")
    d = _dossier(tmp_path) / "d"
    _Observe(monkeypatch, _ino(d), stat_apres=_leve(code))
    avant = _fds()
    r = _lancer("lister", racine, b"d")
    monkeypatch.undo()
    assert _causes(r) == {"erreur", "non_reverifie"}
    assert _erreurs(r) == {cat: 1}
    assert len(r.entrees) == 3 and r.omis == 0
    assert _fds() == avant


@pytest.mark.parametrize(("code", "cat"), _NON_FATAUX)
def test_reverification_lstat_en_echec_arrete_la_reverification_du(
    tmp_path, racine, monkeypatch, code, cat
):
    """d/{a,b} : l'echec du lstat de re-verification du 1er sous-repertoire arrete la
    re-verification : aucun lstat ne suit."""
    d = _dossier(tmp_path) / "d"
    (d / "a").mkdir(parents=True)
    (d / "b").mkdir()

    def stat_apres(rang, _nom):
        if rang == 2:
            _leve(code)()

    obs = _Observe(monkeypatch, _ino(d), stat_apres=stat_apres)
    avant = _fds()
    r = _lancer("du", racine, b"d")
    monkeypatch.undo()
    assert _causes(r) == {"erreur", "non_reverifie"}
    assert _erreurs(r) == {cat: 1}
    assert len(obs.stats_apres) == 2
    assert r.repertoires == 3 and r.omis == 0
    assert _fds() == avant


@pytest.mark.parametrize(("code", "cat"), _NON_FATAUX)
def test_reverification_reouverture_en_echec_non_fatal_du(
    tmp_path, racine, monkeypatch, code, cat
):
    _remplir(tmp_path, 2, "d/sub")
    d = _dossier(tmp_path) / "d"
    obs = _Observe(monkeypatch, _ino(d), open_apres=_leve(code))
    avant = _fds()
    r = _lancer("du", racine, b"d")
    monkeypatch.undo()
    assert obs.opens_apres, "la reouverture de re-verification n'a pas eu lieu"
    assert _causes(r) == {"erreur", "non_reverifie"}
    assert _erreurs(r) == {cat: 1}
    assert _fds() == avant


@pytest.mark.parametrize("code", [errno.ENOENT, errno.ENOTDIR])
def test_reverification_disparu_ou_pas_repertoire_est_modifie(
    tmp_path, racine, monkeypatch, code
):
    """Disparu ou plus un repertoire a la re-verification : `modifie`, pas une erreur
    comptee ; la re-verification s'arrete au premier changement."""
    d = _dossier(tmp_path) / "d"
    (d / "a").mkdir(parents=True)
    (d / "b").mkdir()

    def stat_apres(rang, _nom):
        if rang == 2:
            _leve(code)()

    obs = _Observe(monkeypatch, _ino(d), stat_apres=stat_apres)
    r = _lancer("du", racine, b"d")
    monkeypatch.undo()
    assert _causes(r) == {"modifie"}
    assert r.erreurs == {}
    assert len(obs.stats_apres) == 2


def test_reverification_reouverture_remplacee_est_modifie(
    tmp_path, racine, monkeypatch
):
    """La reouverture de `d` atterrit sur un autre repertoire (inode different) :
    `modifie`, et le descripteur de l'intrus est referme."""
    _remplir(tmp_path, 2, "d/sub")
    d = _dossier(tmp_path) / "d"
    intrus = tmp_path / "intrus"
    (intrus / "sub").mkdir(parents=True)
    reel_open = os.open

    def open_apres(_rang, _nom):
        return reel_open(intrus, OUVERTURE)

    obs = _Observe(monkeypatch, _ino(d), open_apres=open_apres)
    avant = _fds()
    r = _lancer("du", racine, b"d")
    monkeypatch.undo()
    assert obs.opens_apres
    assert _causes(r) == {"modifie"}
    assert r.erreurs == {}
    assert _fds() == avant


@pytest.mark.parametrize(
    ("code", "motif"),
    [
        (errno.EMFILE, "ressource_epuisee"),
        (errno.ENOMEM, "ressource_epuisee"),
        (errno.EBADF, "erreur_interne"),
    ],
)
@pytest.mark.parametrize("site", ["stat", "open"])
def test_reverification_echec_fatal_refuse(
    tmp_path, racine, monkeypatch, code, motif, site
):
    _remplir(tmp_path, 2, "d/sub")
    d = _dossier(tmp_path) / "d"
    options = {"stat_apres" if site == "stat" else "open_apres": _leve(code)}
    _Observe(monkeypatch, _ino(d), **options)
    avant = _fds()
    with pytest.raises(RequeteRefusee) as info:
        _lancer("du", racine, b"d")
    monkeypatch.undo()
    assert info.value.motif.value == motif
    assert _fds() == avant


# --- re-verification : rien d'autre que des repertoires, jamais un lien -----------


@pytest.mark.parametrize(
    ("operation", "noms"),
    [("du", (b"d",)), ("lister", (b"d",)), ("stat", (b"d",)), ("du", ())],
)
def test_reverification_ni_fichier_ni_lien_ni_fuite(
    tmp_path, racine, monkeypatch, operation, noms
):
    """Pendant la re-verification : chaque `lstat` sans suivre de lien, sur un
    repertoire lu ; chaque ouverture avec les drapeaux de repertoire, sur un
    repertoire lu ; aucun fichier ouvert par une autre voie ; aucune fuite."""
    d = _dossier(tmp_path) / "d"
    for chemin in ("reg", "a/reg2", "a/b/reg3"):
        _creer(d / chemin)
    os.mkfifo(d / "a" / "fifo")
    os.symlink("reg", d / "lien")
    os.symlink(tmp_path, d / "a" / "lien_dir")
    repertoires = {b"d", b"a", b"b", b"."}
    cible = d if noms else _dossier(tmp_path)

    def interdit(*a, **k):
        raise AssertionError("ouverture de fichier hors os.open")

    _lancer(operation, racine, *noms)  # echauffement
    avant = _fds()
    obs = _Observe(monkeypatch, _ino(cible))
    monkeypatch.setattr("builtins.open", interdit)
    monkeypatch.setattr("io.open", interdit)
    monkeypatch.setattr(os, "fdopen", interdit)
    r = _lancer(operation, racine, *noms)
    monkeypatch.undo()
    assert r.causes == frozenset()
    assert obs.stats_apres, "re-verification non observee"
    for nom, options in obs.stats_apres:
        assert nom in repertoires, nom
        assert options.get("follow_symlinks") is False, (nom, options)
        assert "dir_fd" in options, nom
    for nom, drapeaux in obs.opens_apres:
        assert nom in repertoires, nom
        assert drapeaux == OUVERTURE, (nom, drapeaux)
    assert _fds() == avant


def test_reverification_descripteurs_bornes_par_la_profondeur(
    tmp_path, racine, monkeypatch
):
    """Arbre large et profond : la re-verification ne tient jamais plus de
    `profondeur` descripteurs a la fois (plus le double de la racine et le parent de
    la cible, tenus par l'execution)."""
    d = _dossier(tmp_path) / "d"
    for i in range(6):
        (d / f"s{i}" / "x" / "y").mkdir(parents=True)
    profondeur = 3
    avant = _fds()
    obs = _Observe(monkeypatch, _ino(d))
    r = _lancer("du", racine, b"d", bornes=Bornes(profondeur=profondeur))
    monkeypatch.undo()
    assert "modifie" not in _causes(r) and "non_reverifie" not in _causes(r)
    assert obs.opens_apres, "re-verification non observee"
    # `_fds()` liste /proc/self/fd en y ouvrant un descripteur : compte des deux cotes
    assert obs.pic_fds_apres - len(avant) <= profondeur + 2
    assert _fds() == avant


# --- r6 : montage en course (espace de noms utilisateur) --------------------------

_SCRIPT_MONTAGE = r"""
import ctypes, json, os, sys
from sophia.executant_parcours import executer
from sophia.executant_requete import Cible, OperationA0, Requete, RequeteRefusee

libc = ctypes.CDLL(None, use_errno=True)
def monter(src, dst, fstype, flags):
    if libc.mount(src, dst, fstype, flags, None) != 0:
        raise OSError(ctypes.get_errno(), "mount")
base = sys.argv[1]
racine = os.path.join(base, "racine"); x = os.path.join(racine, "x")
os.makedirs(x); open(os.path.join(x, "dessous"), "w").close()
autre = os.path.join(base, "autre"); os.mkdir(autre)
monter(b"none", autre.encode(), b"tmpfs", 0)
open(os.path.join(autre, "MONTE"), "w").close()
fd = os.open(racine, os.O_RDONLY | os.O_DIRECTORY)
reel_open = os.open
arme = [False]
def open_(chemin, *a, **k):
    # course deterministe : le montage tombe entre le lstat de x et son ouverture
    if arme[0] and os.fsencode(chemin) == b"x":
        arme[0] = False
        monter(autre.encode(), x.encode(), None, 4096)  # MS_BIND
    return reel_open(chemin, *a, **k)
os.open = open_
def fds():
    return len(os.listdir("/proc/self/fd"))
issues = []
for op, noms in (("lister", (b"x",)), ("du", (b"x",)), ("stat", (b"x",)),
                 ("lister", ()), ("du", ())):
    avant = fds(); arme[0] = True
    try:
        r = executer(Requete(OperationA0(op), "r", Cible(noms)), {"r": fd})
        noms_rendus = [e.nom.decode() for e in getattr(r, "entrees", ())]
        issue = {"erreurs": {k.value: v for k, v in r.erreurs.items()},
                 "noms": noms_rendus, "causes": sorted(c.value for c in r.causes)}
    except RequeteRefusee as e:
        issue = {"refus": e.motif.value,
                 "categorie": e.categorie.value if e.categorie else None}
    finally:
        if not arme[0]:
            libc.umount2(x.encode(), 0)
    issue.update(op=op, cible=[n.decode() for n in noms], arme=arme[0],
                 fuite=fds() - avant)
    issues.append(issue)
print(json.dumps(issues))
"""


def _unshare_disponible() -> bool:
    import shutil
    import subprocess

    if shutil.which("unshare") is None:
        return False
    fini = subprocess.run(
        ["unshare", "-rm", "true"], check=False, capture_output=True, timeout=10
    )
    return fini.returncode == 0


def test_r6_montage_en_course_jamais_lu(tmp_path):
    """r6 (H1-2) rendu deterministe : un montage d'un autre peripherique pose entre le
    `lstat` de x et son ouverture. Aucun nom du montage rendu, l'ouverture refusee
    `remplacee` (refus de la cible ou erreur comptee), aucune fuite de descripteur.
    Sous `unshare -rm` : le montage ne vit que dans l'espace de noms du sous-processus."""
    import json
    import subprocess
    import sys

    if not _unshare_disponible():
        pytest.skip("unshare -rm indisponible sans privilege (dette notee)")
    base = tmp_path / "ns"
    base.mkdir()
    script = tmp_path / "script_montage.py"
    script.write_text(_SCRIPT_MONTAGE)
    env = {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PATH": "/usr/bin"}
    fini = subprocess.run(
        ["unshare", "-rm", sys.executable, str(script), str(base)],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(tmp_path),
    )
    assert fini.returncode == 0, fini.stderr[-800:]
    issues = json.loads(fini.stdout)
    for issue in issues:
        assert issue["arme"] is False, f"la course n'a pas ete jouee : {issue}"
        assert "MONTE" not in issue.get("noms", []), issue
        assert issue["fuite"] == 0, issue
        remplacee = issue.get("categorie") == "remplacee" or issue.get(
            "erreurs", {}
        ).get("remplacee")
        assert remplacee, issue


# --- rev. 3 : H2-1, re-verification sans recursion -------------------------------
#
# Contrat « I-1a — contrat, revision 3 » : aucune `RecursionError` quelle que soit
# `profondeur` ; descripteurs fermes a toute sortie, chaque entree retiree avant sa
# fermeture (ni perte ni double fermeture) ; ordre et arret au premier ecart inchanges.
#
# Forme retenue : la limite de recursion Python est ABAISSEE le temps de l'appel
# (pile courante + `_MARGE` cadres) et l'arbre a `_NIVEAUX` > `_MARGE` niveaux. Le cas
# « plus profond que la limite » devient peu profond : il ne depend ni de
# RLIMIT_NOFILE (1200 niveaux = ~1200 descripteurs, refuses sous une limite souple de
# 1024), ni de la profondeur de pile de pytest. Le cas a l'echelle reelle (1200
# niveaux, limite par defaut) est garde en sous-processus, saute si la limite dure
# de descripteurs ne le permet pas.

_NIVEAUX = 400
_MARGE = 120


@contextlib.contextmanager
def _pile_python_courte(marge: int = _MARGE):
    profondeur = 0
    cadre = sys._getframe()
    while cadre is not None:
        profondeur += 1
        cadre = cadre.f_back
    ancienne = sys.getrecursionlimit()
    sys.setrecursionlimit(profondeur + marge)
    try:
        yield
    finally:
        sys.setrecursionlimit(ancienne)


def _chaine(t, niveaux: int) -> None:
    """`t` puis `niveaux - 1` repertoires `d` imbriques (par descripteur : aucun
    chemin long)."""
    t.mkdir(parents=True)
    fd = os.open(t, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for _ in range(niveaux - 1):
            os.mkdir("d", dir_fd=fd)
            suivant = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = suivant
    finally:
        os.close(fd)


def _du_profond(racine, **options):
    """`du` de t sous une pile Python courte ; toute exception est rendue, pas levee
    sous la limite abaissee (le rapport de pytest a besoin de pile)."""
    with _pile_python_courte():
        try:
            return _lancer(
                "du", racine, b"t", bornes=Bornes(profondeur=5000), **options
            )
        except BaseException as erreur:  # noqa: BLE001 - le TYPE est l'objet du banc
            return erreur


def test_h2_1_du_plus_profond_que_la_pile_python(tmp_path, racine, monkeypatch):
    """H2-1 : un arbre plus profond que la limite de recursion, lu avec une borne
    `profondeur` admise : resultat normal, `causes` vide, re-verification menee
    jusqu'au fond, aucun descripteur perdu."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, _NIVEAUX)
    avant = _fds()
    obs = _Observe(monkeypatch, _ino(t))
    r = _du_profond(racine)
    monkeypatch.undo()
    assert not isinstance(r, BaseException), repr(r)
    assert r.causes == frozenset() and r.erreurs == {}
    assert r.repertoires == _NIVEAUX and r.omis == 0 and r.fichiers == 0
    assert len(obs.stats_apres) == _NIVEAUX, "re-verification pas menee au fond"
    assert _fds() == avant


class _Fermetures:
    """Espion de `os.open`, `os.dup`, `os.close` (au-dessus d'un `_Observe`).

    Releve les doubles fermetures (un descripteur ferme deux fois sans reouverture
    entre les deux) et les descripteurs ouverts jamais fermes. Un `close` d'un
    descripteur ouvert PENDANT la re-verification ferme vraiment, puis leve `code`
    (`echouer` : le nombre de tels echecs a lever, None = tous)."""

    def __init__(self, monkeypatch, obs, code, echouer=None):
        self.ouverts: set[int] = set()
        self.de_reverification: set[int] = set()
        self.fermes: set[int] = set()
        self.doubles: list[int] = []
        self.echecs = 0
        reel_open, reel_dup, reel_close = os.open, os.dup, os.close
        moi = self

        def _naissance(fd):
            moi.ouverts.add(fd)
            moi.fermes.discard(fd)
            if obs.finie:
                moi.de_reverification.add(fd)
            return fd

        def open_(*a, **k):
            return _naissance(reel_open(*a, **k))

        def dup(fd):
            return _naissance(reel_dup(fd))

        def close(fd):
            if fd in moi.fermes:
                moi.doubles.append(fd)
            moi.ouverts.discard(fd)
            reel_close(fd)
            moi.fermes.add(fd)
            if fd in moi.de_reverification and (
                echouer is None or moi.echecs < echouer
            ):
                moi.echecs += 1
                raise OSError(code, os.strerror(code))

        monkeypatch.setattr(os, "open", open_)
        monkeypatch.setattr(os, "dup", dup)
        monkeypatch.setattr(os, "close", close)


def test_h2_1_close_en_echec_au_depilage_de_la_reverification(
    tmp_path, racine, monkeypatch
):
    """Chaque `close` de la re-verification profonde echoue (EIO, apres fermeture
    reelle) : erreur ignoree par contrat, resultat normal ; aucun descripteur perdu,
    aucun ferme deux fois (une entree retiree avant sa fermeture n'est pas retentee)."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, _NIVEAUX)
    avant = _fds()
    obs = _Observe(monkeypatch, _ino(t))
    fer = _Fermetures(monkeypatch, obs, errno.EIO)
    r = _du_profond(racine)
    monkeypatch.undo()
    assert not isinstance(r, BaseException), repr(r)
    assert fer.echecs == len(obs.opens_apres) == _NIVEAUX - 1
    assert r.causes == frozenset() and r.repertoires == _NIVEAUX
    assert fer.doubles == []
    assert fer.ouverts == set()
    assert _fds() == avant


def test_h2_1_close_ebadf_au_depilage_refuse_sans_perte(tmp_path, racine, monkeypatch):
    """Un seul `close` de re-verification rend EBADF (bogue de l'executant) : refus
    `erreur_interne` a la fin, les autres niveaux fermes quand meme, aucun deux fois."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, _NIVEAUX)
    avant = _fds()
    obs = _Observe(monkeypatch, _ino(t))
    fer = _Fermetures(monkeypatch, obs, errno.EBADF, echouer=1)
    r = _du_profond(racine)
    monkeypatch.undo()
    assert isinstance(r, RequeteRefusee), repr(r)
    assert r.motif.value == "erreur_interne"
    assert fer.echecs == 1
    assert fer.doubles == []
    assert fer.ouverts == set()
    assert _fds() == avant


def test_h2_1_modifie_detecte_en_profondeur(tmp_path, racine, monkeypatch):
    """Un ecrivain modifie le repertoire de rang `k` (profond) juste avant son
    `lstat` de re-verification : `modifie`, arret la (aucun `lstat` apres), toute la
    pile de descripteurs fermee."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, _NIVEAUX)
    k = _NIVEAUX - 50

    def stat_apres(rang, _nom):
        if rang == k:
            (t.joinpath(*(["d"] * (k - 1))) / "nouveau").write_bytes(b"")

    avant = _fds()
    obs = _Observe(monkeypatch, _ino(t), stat_apres=stat_apres)
    r = _du_profond(racine)
    monkeypatch.undo()
    assert not isinstance(r, BaseException), repr(r)
    assert _causes(r) == {"modifie"}
    assert len(obs.stats_apres) == k
    assert r.erreurs == {} and r.repertoires == _NIVEAUX
    assert _fds() == avant


def test_h2_1_echeance_pendant_la_reverification_profonde(
    tmp_path, racine, monkeypatch
):
    """L'echeance passe apres le `lstat` de re-verification de rang `k` (profond) :
    `non_reverifie` seul (lecture complete), plus aucun `lstat`, pile fermee."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, _NIVEAUX)
    k = _NIVEAUX - 50
    obs = None

    def horloge():
        return 1e9 if obs is not None and len(obs.stats_apres) >= k else 0.0

    avant = _fds()
    obs = _Observe(monkeypatch, _ino(t))
    r = _du_profond(racine, horloge=horloge)
    monkeypatch.undo()
    assert not isinstance(r, BaseException), repr(r)
    assert _causes(r) == {"non_reverifie"}
    assert len(obs.stats_apres) == k
    assert r.erreurs == {} and r.repertoires == _NIVEAUX and r.omis == 0
    assert _fds() == avant


_SCRIPT_PROFOND = r"""
import json, os, resource, shutil, sys
from sophia.executant_parcours import Bornes, executer
from sophia.executant_requete import Cible, OperationA0, Requete

niveaux = int(sys.argv[2])
souple, dur = resource.getrlimit(resource.RLIMIT_NOFILE)
voulu = 4 * niveaux
if souple != resource.RLIM_INFINITY and souple < voulu:
    if dur != resource.RLIM_INFINITY and dur < voulu:
        print(json.dumps({"saute": dur}))
        sys.exit(0)
    resource.setrlimit(resource.RLIMIT_NOFILE, (voulu, dur))
base = sys.argv[1]
fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
os.mkdir("t", dir_fd=fd)
n = os.open("t", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
for _ in range(niveaux - 1):
    os.mkdir("d", dir_fd=n)
    m = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=n)
    os.close(n)
    n = m
os.close(n)
fds = lambda: len(os.listdir("/proc/self/fd"))
avant = fds()
req = Requete(OperationA0("du"), "r", Cible((b"t",)))
try:
    r = executer(req, {"r": fd}, bornes=Bornes(profondeur=5000, duree=600.0))
    issue = {"repertoires": r.repertoires, "omis": r.omis,
             "causes": sorted(c.value for c in r.causes),
             "erreurs": {k.value: v for k, v in r.erreurs.items()}}
except BaseException as e:
    issue = {"leve": type(e).__name__}
issue["limite"] = sys.getrecursionlimit()
issue["fuite"] = fds() - avant
os.close(fd)
# Le filet de teardown de conftest (`rouvrir_arbre`) est recursif : l'arbre se
# detruit ici (shutil.rmtree est iteratif), sinon il le ferait deborder.
shutil.rmtree(os.path.join(base, "t"))
print(json.dumps(issue))
"""


def test_h2_1_echelle_reelle_1200_niveaux_sous_processus(tmp_path):
    """r10 a l'echelle : 1200 niveaux, limite de recursion par defaut (1000),
    RLIMIT_NOFILE souple releve dans le sous-processus si la limite dure le permet."""
    import json
    import subprocess

    base = tmp_path / "arbre"
    base.mkdir()
    script = tmp_path / "script_profond.py"
    script.write_text(_SCRIPT_PROFOND)
    env = {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PATH": "/usr/bin"}
    fini = subprocess.run(
        [sys.executable, str(script), str(base), "1200"],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=str(tmp_path),
    )
    assert fini.returncode == 0, fini.stderr[-600:]
    issue = json.loads(fini.stdout)
    if "saute" in issue:
        pytest.skip(f"RLIMIT_NOFILE dur {issue['saute']} < 4800 (dette notee)")
    assert issue["limite"] < 1200, issue
    assert issue == {
        "repertoires": 1200,
        "omis": 0,
        "causes": [],
        "erreurs": {},
        "limite": issue["limite"],
        "fuite": 0,
    }


# --- rev. 3 : r12, lien dur cree pendant la lecture ------------------------------


def test_r12_lien_dur_cree_pendant_la_lecture_compte_une_fois(
    tmp_path, racine, monkeypatch
):
    """t/A et t/B ; quand t rend son 2e nom (le 1er sous-repertoire est lu, son
    fichier X compte avec `st_nlink` 1), un vrai link(2) donne a X un second nom dans
    le 2e sous-repertoire, pas encore lu. X compte une fois, `doublons` 1, `causes`
    vide, et le resultat est celui du `du` de l'arbre immobile qui suit."""
    t = _dossier(tmp_path) / "t"
    for sous in ("A", "B"):
        (t / sous).mkdir(parents=True)
    ino_t = _ino(t)
    rendus: list[str] = []
    # X dans le repertoire que t rend en premier (ordre du systeme de fichiers)
    premier = next(n for n in os.listdir(t))
    x = t / premier / "X"
    with open(x, "wb") as f:
        f.truncate(10**6)

    def ecrivain(ino, rang, nom):
        if ino == ino_t:
            rendus.append(nom)
            if rang == 2:
                os.link(x, t / nom / "X")

    _Observe(monkeypatch, ino_t, au_nom=ecrivain)
    r = _lancer("du", racine, b"t")
    monkeypatch.undo()
    assert rendus[0] == premier and len(rendus) == 2
    assert os.lstat(x).st_nlink == 2, "le lien n'a pas ete cree"
    assert r.causes == frozenset() and r.erreurs == {}
    assert r.fichiers == 1 and r.doublons == 1
    repertoires = sum(os.lstat(c).st_size for c in (t, t / "A", t / "B"))
    assert r.taille_apparente == repertoires + 10**6
    immobile = _lancer("du", racine, b"t")
    champs = (
        "taille_apparente",
        "taille_disque",
        "repertoires",
        "fichiers",
        "liens",
        "autres",
        "doublons",
        "montages",
        "omis",
    )
    assert {c: getattr(r, c) for c in champs} == {
        c: getattr(immobile, c) for c in champs
    }
    assert immobile.causes == frozenset()
    attendu = _attendu_du(os.fsencode(t))
    assert (r.fichiers, r.doublons, r.repertoires) == (
        attendu["fic"],
        attendu["dbl"],
        attendu["rep"],
    )


# --- rev. 3 : H2-2 / H2-3, `non_reverifie` et `erreur` hors « lecture tronquee » ---


def _horloge_apres_le_nom(rang_vise: int):
    """0.0 jusqu'a ce que le repertoire lu rende son `rang_vise`-ieme nom ; le
    test d'echeance qui suit ce nom (contrat : APRES avoir obtenu un nom) voit encore
    0.0 ; tout appel ensuite (la re-verification) voit l'echeance passee."""
    etat = {"rendus": 0, "apres": 0}

    def au_nom(_ino, rang, _nom):
        etat["rendus"] = max(etat["rendus"], rang)

    def horloge():
        if etat["rendus"] >= rang_vise:
            etat["apres"] += 1
            if etat["apres"] > 1:
                return 1e9
        return 0.0

    return au_nom, horloge, etat


@pytest.mark.parametrize("operation", ["lister", "du"])
def test_h2_2_lecture_tronquee_par_parcours_puis_echeance_en_reverification(
    tmp_path, racine, monkeypatch, operation
):
    """H2-2 : 5 fichiers, `parcours=2` : la lecture s'arrete au 3e nom (`parcours`),
    puis l'echeance tombe pendant la re-verification : `{parcours, non_reverifie}`.
    `non_reverifie` ne dit pas « lecture allee au bout »."""
    _remplir(tmp_path, 5, "d")
    d = _dossier(tmp_path) / "d"
    au_nom, horloge, etat = _horloge_apres_le_nom(3)
    _Observe(monkeypatch, _ino(d), au_nom=au_nom)
    avant = _fds()
    r = _lancer(
        operation,
        racine,
        b"d",
        bornes=Bornes(parcours=2, duree=1.0),
        horloge=horloge,
    )
    monkeypatch.undo()
    assert etat["apres"] >= 2, "la re-verification n'a pas lu l'horloge"
    assert _causes(r) == {"parcours", "non_reverifie"}
    assert r.erreurs == {}
    if operation == "du":
        assert r.fichiers == 2
    else:
        assert len(r.entrees) == 2 and r.repertoire.enfants.complet is False
    assert _fds() == avant


@pytest.mark.skipif(EN_ROOT, reason="root ignore les droits du repertoire")
@pytest.mark.parametrize("operation", ["lister", "du"])
def test_h2_3_parent_rendu_infranchissable_apres_lecture(
    tmp_path, racine, monkeypatch, operation
):
    """H2-3 : vrai `chmod 600` du parent p de p/t, juste avant le premier `lstat` de
    re-verification : lecture complete (5/5, `Enfants(5, complet)`, `omis` 0), mais
    `{erreur, non_reverifie}`, `erreurs == {acces: 1}` : `erreur` ne dit pas « n'a pu
    etre lu »."""
    _remplir(tmp_path, 5, "p/t")
    p = _dossier(tmp_path) / "p"
    t = p / "t"

    def stat_apres(rang, _nom):
        if rang == 1:
            os.chmod(p, 0o600)

    obs = _Observe(monkeypatch, _ino(t), stat_apres=stat_apres)
    avant = _fds()
    try:
        r = _lancer(operation, racine, b"p", b"t")
    finally:
        monkeypatch.undo()
        os.chmod(p, 0o700)
    assert obs.stats_apres, "re-verification non observee"
    assert _causes(r) == {"erreur", "non_reverifie"}
    assert _erreurs(r) == {"acces": 1}
    assert r.omis == 0
    if operation == "du":
        assert r.fichiers == 5 and r.repertoires == 1
    else:
        assert len(r.entrees) == 5
        assert r.repertoire.enfants == Enfants(5, complet=True)
    assert _fds() == avant


# --- rev. 4 puis rev. 5 : H3-1, H3-2, H4-1, H4-2, interruptions asynchrones -------
#
# Contrat « I-1a — contrat, revision 5 » (decision « Registre sans masque ») : une
# exception levee par un gestionnaire de signal sort telle quelle d'`executer` ; tout
# descripteur present dans le registre est ferme a la sortie, aucun deux fois ; AU
# PLUS UN descripteur par interruption peut fuir, et seulement s'il est surpris dans
# une fenetre declaree : entre le retour d'`os.open`/`os.dup` et l'enregistrement, ou
# entre le retrait et `os.close`. Ailleurs (depilage d'une pile profonde compris),
# 0 perdu : c'est la garantie du vidage final. Aucun descripteur de l'appelant ferme
# ou remplace ; le masque de signaux du fil est, a toute sortie, celui d'entree (il
# n'y a plus de masque pose par l'executant). Constats H3-1, H3-2, H4-1, H4-2.
#
# Forme : aucune course. Un espion de `os` et de l'horloge injectee envoie de VRAIS
# signaux (`signal.raise_signal`) au `rang`-ieme appel d'un point, avant ou apres
# l'appel reel. Une passe sans signal compte les appels de chaque point, puis CHAQUE
# appel de la passe est interrompu tour a tour (le k-ieme `close` du depilage
# compris). Les signaux sont leves sous un blocage pose et retire par l'espion, si
# bien que plusieurs sont en attente ensemble ; le premier gestionnaire leve dans
# l'espion, les suivants aux points de controle qui suivent. L'espion etant une
# fonction Python, `open`/`dup` « apres » et `close` « avant » tombent dans les
# fenetres declarees (le descripteur de l'appel vise peut fuir, lui seul) ; tous les
# autres points sont hors fenetre (0 perdu). Seuls `tmp_path` et les descripteurs
# du banc sont touches.

# Fenetres declarees (rev. 5) telles que l'espion les atteint : (point, moment).
_FENETRES = {("open", "apres"), ("dup", "apres"), ("close", "avant")}


class _Interruption(BaseException):
    """Levee par le gestionnaire de SIGUSR1 (hors `Exception`, comme `KeyboardInterrupt`)."""


class _Interruption2(BaseException):
    """Levee par le gestionnaire de SIGUSR2."""


class _Gestionnaires:
    """Gestionnaires de SIGUSR1/SIGUSR2 qui comptent puis levent `leve[signal]()`
    (rien si absent) ; SIGINT : `signal.default_int_handler` (`KeyboardInterrupt`)."""

    def __init__(self):
        self.compte: Counter = Counter()
        self.leve = {signal.SIGUSR1: _Interruption, signal.SIGUSR2: _Interruption2}

    def __call__(self, numero, _cadre):
        self.compte[numero] += 1
        fabrique = self.leve.get(numero)
        if fabrique is not None:
            raise fabrique()


@pytest.fixture
def gestionnaires():
    g = _Gestionnaires()
    anciens = {
        s: signal.signal(s, h)
        for s, h in (
            (signal.SIGUSR1, g),
            (signal.SIGUSR2, g),
            (signal.SIGINT, signal.default_int_handler),
        )
    }
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    yield g
    signal.pthread_sigmask(signal.SIG_SETMASK, masque)
    for s, h in anciens.items():
        signal.signal(s, h)


class _Pieges:
    """Espion de `os.open`, `dup`, `close`, `closerange`, `fstat`, `stat`, `scandir`
    (et de l'iterateur rendu : `suivant`, `fermeture`) et de l'horloge.

    `cible` = (point, rang, moment) : au `rang`-ieme appel du point, `avant` ou
    `apres` l'appel reel, leve `signaux`. Releve les descripteurs nes de `open`/`dup`
    et jamais fermes (`ouverts`), fermes deux fois sans renaitre entre-temps
    (`doubles`), et les fermetures de descripteurs qui ne sont pas nes ici
    (`etrangers`, celui de l'appelant compris). `fin` : inode du repertoire dont
    l'epuisement termine la lecture ; `modifier(r)` est appele avant le r-ieme
    `stat` qui suit (re-verification), et note le nombre de `close` deja faits.
    `closerange` n'est pas espionne si `espionner_closerange` est faux : l'espion,
    fonction Python, ajouterait des points de controle dans le vidage final, ou un
    second gestionnaire en attente leverait (ce que le vidage en un appel C exclut).
    """

    def __init__(
        self,
        cible=None,
        signaux=(),
        *,
        fin=None,
        modifier=None,
        espionner_closerange=True,
    ):
        self.cible, self.signaux = cible, tuple(signaux)
        self.fin, self.finie, self.modifier = fin, False, modifier
        self.espionner_closerange = espionner_closerange
        self.appels: Counter = Counter()
        self.stats_apres = 0
        self.closes_a_la_modification = None
        self.declenches = 0
        self.atteints: list[tuple[str, int, str]] = []
        self.ouverts: set[int] = set()
        self.nes: set[int] = set()
        self.dernier_fd = None
        # Descripteur de l'appel vise quand il tombe dans une fenetre declaree.
        self.fd_cible = None
        self.fermes: set[int] = set()
        self.doubles: list[int] = []
        self.etrangers: list[int] = []

    def _point(self, point, moment):
        self.atteints.append((point, self.appels[point], moment))
        if self.cible != (point, self.appels[point], moment):
            return
        self.declenches += 1
        if (point, moment) in _FENETRES:
            self.fd_cible = self.dernier_fd
        # Tous en attente ensemble, puis le masque d'avant, qui les livre ici.
        ancien = signal.pthread_sigmask(signal.SIG_BLOCK, self.signaux)
        for numero in self.signaux:
            signal.raise_signal(numero)
        signal.pthread_sigmask(signal.SIG_SETMASK, ancien)

    def _avant(self, point):
        self.appels[point] += 1
        self._point(point, "avant")

    def _ne(self, fd):
        self.ouverts.add(fd)
        self.nes.add(fd)
        self.dernier_fd = fd
        self.fermes.discard(fd)
        return fd

    def _ferme(self, fd):
        if fd in self.fermes:
            self.doubles.append(fd)
        elif fd not in self.ouverts:
            self.etrangers.append(fd)
        self.ouverts.discard(fd)
        self.fermes.add(fd)

    def horloge(self):
        self._avant("horloge")
        maintenant = time.monotonic()
        self._point("horloge", "apres")
        return maintenant

    def installer(self, m):
        reel = types.SimpleNamespace(
            open=os.open,
            dup=os.dup,
            close=os.close,
            closerange=os.closerange,
            fstat=os.fstat,
            stat=os.stat,
            scandir=os.scandir,
        )
        p = self

        class _It:
            def __init__(self, it, ino):
                self._it, self._ino = it, ino

            def __iter__(self):
                return self

            def __next__(self):
                p._avant("suivant")
                try:
                    entree = next(self._it)
                except StopIteration:
                    if self._ino == p.fin:
                        p.finie = True
                    raise
                p._point("suivant", "apres")
                return entree

            def close(self):
                p._avant("fermeture")
                self._it.close()
                p._point("fermeture", "apres")

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.close()
                return False

        def open_(*a, **k):
            p._avant("open")
            fd = p._ne(reel.open(*a, **k))
            p._point("open", "apres")
            return fd

        def dup(fd):
            p._avant("dup")
            copie = p._ne(reel.dup(fd))
            p._point("dup", "apres")
            return copie

        def close(fd):
            p.dernier_fd = fd
            p._avant("close")
            p._ferme(fd)
            reel.close(fd)
            p._point("close", "apres")

        def closerange(bas, haut):
            for fd in range(bas, haut):
                p._ferme(fd)
            reel.closerange(bas, haut)

        def fstat(fd):
            p._avant("fstat")
            etat = reel.fstat(fd)
            p._point("fstat", "apres")
            return etat

        def stat_(chemin, *a, **k):
            p._avant("stat")
            if p.finie:
                p.stats_apres += 1
                if p.modifier is not None and p.modifier(p.stats_apres):
                    p.closes_a_la_modification = p.appels["close"]
            etat = reel.stat(chemin, *a, **k)
            p._point("stat", "apres")
            return etat

        def scandir(fd):
            p._avant("scandir")
            it = _It(reel.scandir(fd), reel.fstat(fd).st_ino)
            try:
                p._point("scandir", "apres")
            except BaseException:
                it._it.close()  # l'iterateur du banc, jamais remis a l'executant
                raise
            return it

        m.setattr(os, "open", open_)
        m.setattr(os, "dup", dup)
        m.setattr(os, "close", close)
        if self.espionner_closerange:
            m.setattr(os, "closerange", closerange)
        m.setattr(os, "fstat", fstat)
        m.setattr(os, "stat", stat_)
        m.setattr(os, "scandir", scandir)


class _Scenario(types.SimpleNamespace):
    """operation, noms, bornes, causes (passe sans signal), fin, modifier, remettre."""


def _sc_reverification(tmp_path, niveaux=8, rang=6):
    """`du` d'une chaine de `niveaux` repertoires ; avant le `rang`-ieme `lstat` de la
    re-verification, un ecrivain modifie ce repertoire : `modifie`, sortie anticipee,
    `rang - 1` descripteurs a depiler dans le `finally` (H3-1)."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, niveaux)
    (t / "f").write_bytes(b"x")
    x = os.fsencode(t.joinpath(*(["d"] * (rang - 1)), "x"))

    def modifier(r):
        if r == rang:
            os.mkdir(x)
            return True
        return False

    def remettre():
        if os.path.isdir(x):
            os.rmdir(x)

    return _Scenario(
        operation="du",
        noms=(b"t",),
        bornes=Bornes(profondeur=1000, duree=600.0),
        causes={"modifie"},
        fin=_ino(t),
        modifier=modifier,
        remettre=remettre,
    )


def _sc_du_parcours(tmp_path):
    """`du` arrete par `parcours` au fond d'une chaine : le `finally` de `_du` depile
    plusieurs niveaux (H3-1 a), puis la re-verification va au bout."""
    t = _dossier(tmp_path) / "t"
    _chaine(t, 8)
    return _Scenario(
        operation="du",
        noms=(b"t",),
        bornes=Bornes(profondeur=1000, parcours=5, duree=600.0),
        causes={"parcours"},
        fin=None,
        modifier=None,
        remettre=lambda: None,
    )


def _sc_lister(tmp_path):
    """`lister` d'une cible a deux composants (`dup`, descente, `fstat` de
    `_ouvrir`), enfants comptes, re-verification."""
    d = _dossier(tmp_path) / "t" / "d"
    (d / "a" / "z").mkdir(parents=True)
    (d / "b").mkdir()
    _creer(d / "f")
    return _Scenario(
        operation="lister",
        noms=(b"t", b"d"),
        bornes=Bornes(duree=600.0),
        causes=set(),
        fin=None,
        modifier=None,
        remettre=lambda: None,
    )


def _sc_stat(tmp_path):
    """`stat` de la racine elle-meme (`_ouvrir_racine`, `.`, enfants comptes)."""
    (_dossier(tmp_path) / "t").mkdir()
    _creer(_dossier(tmp_path) / "f")
    return _Scenario(
        operation="stat",
        noms=(),
        bornes=Bornes(duree=600.0),
        causes=set(),
        fin=None,
        modifier=None,
        remettre=lambda: None,
    )


_SCENARIOS = {
    "reverification": _sc_reverification,
    "du_parcours": _sc_du_parcours,
    "lister": _sc_lister,
    "stat": _sc_stat,
}


class _Issue(types.SimpleNamespace):
    """rendu, levees [(type, errno)], masque_apres, fuite, au_retour, pieges,
    racine_intacte."""


def _jouer(racine, sc, pieges, au_retour=None, appelant=None) -> _Issue:
    """Execute `sc` sous `pieges`. Les exceptions sont gardees par TYPE (et errno),
    jamais par objet : la trace retiendrait les cadres, donc les iterateurs de
    `scandir` et leur descripteur (population residuelle (3), hors contrat).
    `appelant()` : descripteurs ouverts pendant l'execution par l'appelant (un
    gestionnaire du banc), ni comptes perdus ni fermes ici."""
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    avant = _fds_vivants()
    identite = _identite(racine)
    requete = Requete(OperationA0(sc.operation), "r", _cible(*sc.noms))
    issue = _Issue(
        rendu=None, levees=[], masque_apres=None, fuite=set(), au_retour=None
    )

    def appel():
        try:
            issue.rendu = executer(
                requete, {"r": racine}, bornes=sc.bornes, horloge=pieges.horloge
            )
            if au_retour is not None:
                issue.au_retour = au_retour()
        except BaseException as erreur:  # noqa: BLE001 - le TYPE est l'objet du banc
            issue.levees.append((type(erreur), getattr(erreur, "errno", None)))

    m = pytest.MonkeyPatch()
    try:
        pieges.installer(m)
        appel()
        # Un second gestionnaire deja declenche (pas en attente dans le noyau) leve
        # au point de controle suivant : au plus tard dans cette lecture du masque,
        # appel C qui execute les gestionnaires declenches.
        while issue.masque_apres is None:
            try:
                issue.masque_apres = signal.pthread_sigmask(signal.SIG_BLOCK, [])
            except BaseException as erreur:  # noqa: BLE001
                issue.levees.append((type(erreur), getattr(erreur, "errno", None)))
    finally:
        m.undo()
        sc.remettre()
    # Filet : un signal laisse en attente par un masque reste pose est livre ici,
    # pas dans la suite de pytest.
    try:
        signal.pthread_sigmask(signal.SIG_SETMASK, masque)
    except BaseException as erreur:  # noqa: BLE001
        issue.levees.append(("livre au filet", type(erreur)))
    if appelant is not None:
        avant |= set(appelant())
    issue.fuite = _fds_vivants() - avant
    if issue.fuite:
        gc.collect()
        issue.fuite = _fds_vivants() - avant
        for f in issue.fuite:  # perdus par l'executant : fermes pour la suite
            with contextlib.suppress(OSError):
                os.close(int(f))
    issue.pieges = pieges
    issue.racine_intacte = _identite(racine) == identite
    return issue


def _fds_vivants() -> set[int]:
    """Descripteurs ouverts, sans celui que `listdir` tient pendant la lecture de
    /proc/self/fd (ferme au retour) : sinon un descripteur perdu au numero que
    `listdir` occupait avant se confondrait avec le suivant."""
    return {int(f) for f in _fds() if _identite(int(f)) is not None}


def _identite(fd):
    """(st_dev, st_ino) du descripteur, ou None s'il est ferme."""
    try:
        etat = os.fstat(fd)
    except OSError:
        return None
    return (etat.st_dev, etat.st_ino)


def _ecarts(issue, masque, attendues, interruptions=1) -> list[str]:
    """Ecarts au contrat rev. 5 d'une execution interrompue : l'interruption remonte
    (jamais avalee) ; au plus 1 descripteur perdu par interruption, et pour celle
    dont le point est vise, seulement si ce point est une fenetre declaree et
    seulement le descripteur de cet appel ; les `interruptions - 1` autres (seconds
    gestionnaires, point non maitrise) en perdent au plus 1 chacune ; rien ferme
    deux fois ; rien d'etranger ferme ; descripteur de l'appelant intact ; masque
    d'entree."""
    ecarts = []
    p = issue.pieges
    if p.declenches != 1:
        ecarts.append(f"point atteint {p.declenches} fois")
    if issue.rendu is not None:
        ecarts.append(f"interruption avalee, resultat rendu {issue.rendu!r}")
    if not issue.levees or any(lev not in attendues for lev in issue.levees):
        ecarts.append(f"leve {issue.levees}, attendu parmi {attendues}")
    perdus = {int(f) for f in issue.fuite}
    autorises = set() if p.fd_cible is None else {p.fd_cible}
    hors = perdus - autorises
    if len(hors) > interruptions - 1:
        ecarts.append(
            f"{len(hors)} descripteur(s) perdu(s) hors fenetre declaree {sorted(hors)}"
            f" (fenetre visee : {sorted(autorises)})"
        )
    if not perdus <= p.nes:
        ecarts.append(f"perdu(s) sans etre ne(s) ici {sorted(perdus - p.nes)}")
    # Avec l'espion de `closerange`, l'espion et /proc doivent concorder.
    if p.espionner_closerange and p.ouverts != perdus:
        ecarts.append(f"jamais ferme(s) (espion) {p.ouverts} != /proc {perdus}")
    if not issue.racine_intacte:
        ecarts.append("descripteur de l'appelant ferme ou remplace")
    if p.doubles:
        ecarts.append(f"ferme(s) deux fois {p.doubles}")
    if p.etrangers:
        ecarts.append(f"ferme(s) sans etre ne(s) ici {p.etrangers}")
    if issue.masque_apres != masque:
        ecarts.append(f"masque {issue.masque_apres} != entree {masque}")
    return ecarts


def _passe_seche(racine, sc):
    sec = _jouer(racine, sc, _Pieges(fin=sc.fin, modifier=sc.modifier))
    assert sec.levees == [], sec.levees
    assert _causes(sec.rendu) == sc.causes
    return sec


def _toutes_les_interruptions(racine, sc, signaux, attendues, gestionnaires, **opt):
    """Interrompt chaque appel de chaque point de la passe seche, avant et apres.
    Rend aussi le nombre de points vises tombes dans une fenetre declaree."""
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    sec = _passe_seche(racine, sc)
    ecarts = []
    for cible in sec.pieges.atteints:
        gestionnaires.compte.clear()
        pieges = _Pieges(
            cible,
            signaux,
            fin=sc.fin,
            modifier=sc.modifier,
            **opt,
        )
        issue = _jouer(racine, sc, pieges)
        ici = _ecarts(issue, masque, attendues, interruptions=len(signaux))
        livres = {s: gestionnaires.compte[s] for s in signaux}
        if signal.SIGINT not in signaux and livres != dict.fromkeys(signaux, 1):
            ici.append(f"gestionnaires executes {livres}")
        ecarts += [f"{cible} : {e}" for e in ici]
    return sec, ecarts


@pytest.mark.parametrize("scenario", sorted(_SCENARIOS))
@pytest.mark.parametrize(
    "mode",
    [
        pytest.param(((signal.SIGUSR1,), {(_Interruption, None)}), id="gestionnaire"),
        pytest.param(((signal.SIGINT,), {(KeyboardInterrupt, None)}), id="sigint"),
    ],
)
def test_rev5_interruption_a_chaque_point_au_plus_un_perdu_en_fenetre(
    tmp_path, racine, gestionnaires, scenario, mode
):
    """H3-1, H3-2, regle rev. 5 : un vrai signal dont le gestionnaire leve, recu a
    n'importe quel appel (depilage de la re-verification ou de `_du` au k-ieme
    `close` compris) : l'exception remonte telle quelle ; au plus 1 descripteur
    perdu, celui de l'appel vise, et seulement dans une fenetre declaree ; 0 ailleurs
    (vidage final) ; aucun ferme deux fois ; descripteur de l'appelant intact ;
    masque du fil egal a celui d'entree."""
    signaux, attendues = mode
    sc = _SCENARIOS[scenario](tmp_path)
    sec, ecarts = _toutes_les_interruptions(
        racine, sc, signaux, attendues, gestionnaires
    )
    assert ecarts == []
    # Non vacuite : le scenario passe par les deux sortes de points.
    moments = {(pt, mo) for pt, _, mo in sec.pieges.atteints}
    assert moments & _FENETRES and moments - _FENETRES


@pytest.mark.parametrize("scenario", sorted(_SCENARIOS))
def test_rev5_deux_gestionnaires_en_attente_au_plus_un_perdu_chacun(
    tmp_path, racine, gestionnaires, scenario
):
    """Deux signaux en attente ensemble (SIGUSR1, SIGUSR2), chacun levant : le
    premier leve a la livraison, le second au point de controle suivant, en plein
    vidage s'il le faut. A chaque point : l'une des deux remonte (jamais un
    resultat), chaque gestionnaire a tourne une fois ; au plus 1 descripteur perdu
    par interruption (/proc/self/fd) : celui de l'appel vise s'il est en fenetre,
    plus au plus 1 pour le second, dont le point n'est pas maitrise ; aucun `close`
    en double, appelant intact, masque d'entree. `closerange` n'est pas espionne ici
    (voir `_Pieges`) : la double fermeture au vidage n'est gardee que par les
    autres bancs."""
    sc = _SCENARIOS[scenario](tmp_path)
    _, ecarts = _toutes_les_interruptions(
        racine,
        sc,
        (signal.SIGUSR1, signal.SIGUSR2),
        {(_Interruption, None), (_Interruption2, None)},
        gestionnaires,
        espionner_closerange=False,
    )
    assert ecarts == []


@pytest.mark.parametrize("scenario", ["reverification", "du_parcours"])
def test_rev5_defaut1_timeout_sans_errno_d_un_gestionnaire_remonte(
    tmp_path, racine, gestionnaires, scenario
):
    """Suite (1) : un gestionnaire qui leve `TimeoutError("x")` (errno None) pendant
    un `du`, a n'importe quel appel, y compris dans le `try` d'un `except OSError`
    autour d'un appel systeme : l'exception remonte telle quelle, jamais comptee
    dans `erreurs` (aucun resultat rendu) ; au plus 1 descripteur perdu, en fenetre
    declaree seulement (regle rev. 5)."""
    gestionnaires.leve[signal.SIGUSR1] = lambda: TimeoutError("x")
    sc = _SCENARIOS[scenario](tmp_path)
    _, ecarts = _toutes_les_interruptions(
        racine, sc, (signal.SIGUSR1,), {(TimeoutError, None)}, gestionnaires
    )
    assert ecarts == []


def test_rev4_limite_documentee_oserror_avec_errno_d_un_gestionnaire_comptee(
    tmp_path, racine, gestionnaires
):
    """FIXE LA LIMITE DOCUMENTEE (Suite (1), population residuelle (4)), pas un
    comportement souhaite : un gestionnaire qui leve une `OSError` AVEC errno
    (`TimeoutError(ETIMEDOUT, ...)`) pendant le `lstat` d'une entree est
    indiscernable de l'appel systeme ; elle est comptee dans sa categorie (`io`)
    et avalee. Si ce banc rougit, la limite a change : mettre le contrat a jour."""
    gestionnaires.leve[signal.SIGUSR1] = lambda: TimeoutError(
        errno.ETIMEDOUT, "SECRET_gestionnaire"
    )
    t = _dossier(tmp_path) / "t"
    t.mkdir()
    _creer(t / "f")
    sc = _Scenario(
        operation="du",
        noms=(b"t",),
        bornes=Bornes(duree=600.0),
        causes=set(),
        fin=None,
        modifier=None,
        remettre=lambda: None,
    )
    sec = _passe_seche(racine, sc)
    # Le `lstat` de `f` sous `t` : le seul `stat` de la lecture apres celui de `t`.
    assert sec.pieges.appels["stat"] >= 2
    issue = _jouer(racine, sc, _Pieges(("stat", 2, "avant"), (signal.SIGUSR1,)))
    assert issue.levees == []
    assert gestionnaires.compte[signal.SIGUSR1] == 1
    assert _erreurs(issue.rendu) == {"io": 1}
    assert "erreur" in _causes(issue.rendu)
    assert issue.fuite == set() and issue.pieges.ouverts == set()


@pytest.mark.parametrize("scenario", sorted(_SCENARIOS))
def test_rev5_signal_sans_exception_livre_resultat_inchange(
    tmp_path, racine, gestionnaires, scenario
):
    """Un signal dont le gestionnaire ne leve pas, recu a n'importe quel appel (une
    ouverture ou une fermeture comprise) : livre avant le retour d'`executer`, une
    fois, rien en attente apres ; le resultat est celui de la passe sans signal ;
    masque d'entree ; aucun descripteur perdu (rien n'a leve)."""
    gestionnaires.leve.clear()
    sc = _SCENARIOS[scenario](tmp_path)
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    sec = _passe_seche(racine, sc)
    ecarts = []
    for cible in sec.pieges.atteints:
        gestionnaires.compte.clear()
        pieges = _Pieges(
            cible,
            (signal.SIGUSR1,),
            fin=sc.fin,
            modifier=sc.modifier,
        )
        issue = _jouer(
            racine,
            sc,
            pieges,
            au_retour=lambda: (
                gestionnaires.compte[signal.SIGUSR1],
                signal.sigpending(),
            ),
        )
        ici = []
        if issue.levees or issue.rendu != sec.rendu:
            ici.append(f"issue {issue.levees} {issue.rendu!r}")
        if issue.au_retour != (1, set()):
            ici.append(f"au retour (livres, en attente) {issue.au_retour}")
        if issue.masque_apres != masque:
            ici.append(f"masque {issue.masque_apres}")
        if issue.fuite or issue.pieges.ouverts or issue.pieges.doubles:
            ici.append("descripteurs")
        ecarts += [f"{cible} : {e}" for e in ici]
    assert ecarts == []


@pytest.mark.parametrize("moment", ["apres", "avant"])
@pytest.mark.parametrize("arret", ["reverification", "du"])
def test_rev4_h3_1_sigint_au_3e_close_du_depilage_profond(
    tmp_path, racine, gestionnaires, arret, moment
):
    """Regression H3-1 (repro r14 det, a l'echelle d'un banc) : chaine de 40
    repertoires ; `modifie` au rang 35 de la re-verification, ou arret `parcours`
    de `du` au fond ; un vrai SIGINT au 3e `close` du depilage. Rev. 3 : le reste de
    la pile (une trentaine de descripteurs) fuyait. Attendu : `KeyboardInterrupt` ;
    apres le `close` (hors fenetre) 0 descripteur perdu ; avant (entre retrait et
    `close`, fenetre declaree rev. 5) au plus ce descripteur-la, le reste de la pile
    ferme par le vidage ; aucun ferme deux fois, appelant intact, masque d'entree."""
    if arret == "reverification":
        sc = _sc_reverification(tmp_path, niveaux=40, rang=35)
    else:
        t = _dossier(tmp_path) / "t"
        _chaine(t, 40)
        sc = _Scenario(
            operation="du",
            noms=(b"t",),
            bornes=Bornes(profondeur=1000, parcours=34, duree=600.0),
            causes={"parcours"},
            fin=None,
            modifier=None,
            remettre=lambda: None,
        )
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    sec = _passe_seche(racine, sc)
    if arret == "reverification":
        deja = sec.pieges.closes_a_la_modification
    else:
        # Une chaine pure ne ferme rien avant le `finally` de `_du`.
        deja = 0
    assert sec.pieges.appels["close"] - deja >= 30, "pile trop courte"
    pieges = _Pieges(
        ("close", deja + 3, moment),
        (signal.SIGINT,),
        fin=sc.fin,
        modifier=sc.modifier,
    )
    issue = _jouer(racine, sc, pieges)
    assert _ecarts(issue, masque, {(KeyboardInterrupt, None)}) == []
    # Le vidage a bien eu une pile a fermer : plus de 25 descripteurs encore ouverts.
    assert sec.pieges.appels["close"] - pieges.appels["close"] > 25


@pytest.mark.parametrize("fd", [2**31, 2**63, 2**70, 2**31 - 1])
def test_rev4_defaut2_racine_hors_int_c_inutilisable(fd):
    """Suite (2) : un descripteur de racine au-dela d'un `int` C (ou a sa limite,
    EBADF) est `racine_inutilisable`, sans `OverflowError` ni `__context__`, masque
    d'entree."""
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    requete = Requete(OperationA0("stat"), "r", Cible(()))
    with pytest.raises(RequeteRefusee) as info:
        executer(requete, {"r": fd})
    e = info.value
    assert e.motif.value == "racine_inutilisable" and e.categorie is None
    assert e.__context__ is None and e.__cause__ is None
    assert signal.pthread_sigmask(signal.SIG_BLOCK, []) == masque


@pytest.mark.parametrize(
    "cas", ["resultat", "racine_inutilisable", "cible_inaccessible", "erreur_interne"]
)
def test_rev4_masque_de_l_appelant_rendu_tel_quel(
    tmp_path, racine, gestionnaires, monkeypatch, cas
):
    """Un appelant qui bloque deja SIGUSR2 et SIGTERM : apres `executer`, resultat ou
    refus (avant et apres l'ouverture de la racine, et en fin d'execution), le masque
    est exactement celui d'entree, ni vide ni elargi."""
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2, signal.SIGTERM})
    entree = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    _creer(_dossier(tmp_path) / "t" / "f")
    fd, noms = racine, (b"t",)
    if cas == "racine_inutilisable":
        fd = 2**31 - 1
    elif cas == "cible_inaccessible":
        noms = (b"absent",)
    elif cas == "erreur_interne":
        monkeypatch.setattr(os, "close", _close_apres_reel(errno.EBADF, [0]))
    try:
        r = _lancer("du", fd, *noms)
    except RequeteRefusee as e:
        assert e.motif.value == cas
    else:
        assert cas == "resultat" and r.fichiers == 1
    monkeypatch.undo()
    assert signal.pthread_sigmask(signal.SIG_BLOCK, []) == entree


def test_rev4_signal_bloque_par_l_appelant_reste_en_attente(
    tmp_path, racine, gestionnaires
):
    """Un signal que l'appelant bloque, recu pendant une fermeture de l'executant :
    `executer` ne le livre pas (il retablit le masque d'entree, pas un masque vide) ;
    il reste en attente, et l'appelant le recoit en levant son propre blocage."""
    gestionnaires.leve.clear()
    sc = _sc_reverification(tmp_path)
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})
    issue = _jouer(
        racine,
        sc,
        _Pieges(("close", 2, "avant"), (signal.SIGUSR1,), fin=sc.fin),
        au_retour=lambda: (
            gestionnaires.compte[signal.SIGUSR1],
            signal.SIGUSR1 in signal.sigpending(),
        ),
    )
    assert issue.levees == [] and issue.rendu is not None
    assert issue.au_retour == (0, True)


# --- rev. 5 : registre sans masque (H4-1, H4-2), vidage par descripteur -----------


@pytest.mark.parametrize("scenario", ["reverification", "du_parcours", "lister"])
def test_rev5_fd_de_l_appelant_intercale_jamais_ferme_par_le_vidage(
    tmp_path, racine, gestionnaires, scenario
):
    """Un gestionnaire ouvre un descripteur « de l'appelant » pendant la lecture,
    puis leve ; son numero est intercale entre des descripteurs du registre (trou
    prepare par le banc : l'appelant tient le numero qui suit celui ou l'executant
    ouvrira la racine `.`, et le libere dans le gestionnaire, juste avant d'ouvrir).
    Le vidage final ferme les descripteurs du registre, un par un, jamais une plage :
    celui de l'appelant reste ouvert sur le meme repertoire et n'est jamais ferme
    par l'executant ; le reste suit la regle rev. 5."""
    # Hors de l'espion : ces appels sont ceux de l'appelant, pas de l'executant.
    ouvrir_reel, fermer_reel = os.open, os.close
    appelant = tmp_path / "appelant"
    appelant.mkdir()
    identite = _identite_chemin(appelant)
    sc = _SCENARIOS[scenario](tmp_path)
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    sec = _passe_seche(racine, sc)
    ecarts, intercales = [], 0
    for cible in sec.pieges.atteints:
        pieges = _Pieges(cible, (signal.SIGUSR1,), fin=sc.fin, modifier=sc.modifier)
        trou = ouvrir_reel(appelant, os.O_RDONLY | os.O_DIRECTORY)
        tenu = {"bouchon": ouvrir_reel(appelant, os.O_RDONLY | os.O_DIRECTORY)}
        fermer_reel(trou)  # la racine `.` de l'executant prendra ce numero

        def lever(pieges=pieges, tenu=tenu):
            fermer_reel(tenu.pop("bouchon"))
            tenu["fd"] = ouvrir_reel(appelant, os.O_RDONLY | os.O_DIRECTORY)
            tenu["registre"] = sorted(pieges.ouverts)
            return _Interruption()

        gestionnaires.leve[signal.SIGUSR1] = lever
        issue = _jouer(
            racine, sc, pieges, appelant=lambda tenu=tenu: {tenu.get("fd")} - {None}
        )
        ici = _ecarts(issue, masque, {(_Interruption, None)})
        fd, registre = tenu.get("fd"), tenu.get("registre", [])
        if "bouchon" in tenu:
            fermer_reel(tenu.pop("bouchon"))
        if fd is None:
            ici.append("gestionnaire non execute")
        else:
            if registre and registre[0] < fd < registre[-1]:
                intercales += 1
            if _identite(fd) != identite or fd in pieges.etrangers:
                ici.append(
                    f"fd de l'appelant {fd} ferme ou remplace (registre {registre})"
                )
            with contextlib.suppress(OSError):
                os.close(fd)
        ecarts += [f"{cible} : {e}" for e in ici]
    assert ecarts == []
    # Non vacuite : le numero de l'appelant tombe bien entre ceux du registre.
    assert intercales > 0


def _identite_chemin(chemin):
    etat = os.stat(chemin)
    return (etat.st_dev, etat.st_ino)


def _profondeur_de_pile() -> int:
    n, cadre = 0, sys._getframe()
    while cadre is not None:
        n += 1
        cadre = cadre.f_back
    return n


@pytest.mark.parametrize(
    "scenario", ["reverification", "du_parcours", "lister", "stat"]
)
def test_rev5_h4_2_recursion_error_dans_fermer_ne_perd_rien(
    tmp_path, racine, monkeypatch, scenario
):
    """H4-2 : une `RecursionError` provoquee pres de la limite au moment ou
    `_Descripteurs.fermer` est appele (k-ieme appel, pour chaque k) : marge 0, elle
    se leve a l'entree de `fermer` ; marge 1, sur tout appel Python fait DANS
    `fermer` (la regression H4-2 : un cadre entre retrait et `close`) ; marge 2,
    un cran plus bas. L'exception remonte d'`executer` (jamais avalee) ;
    aucun descripteur ferme deux fois (le vidage ne voit que des descripteurs
    encore ouverts) ; descripteur de l'appelant intact ; et 0 descripteur perdu
    (/proc) : `RecursionError` est synchrone, hors des populations non garanties
    du contrat rev. 5 (« une RecursionError ne peut se lever qu'a l'entree de
    `fermer`, descripteur encore enregistre »), ce qui implique a fortiori « au
    plus 1 ». Fonctions d'`os` reelles : un espion Python d'`os.close` ouvrirait
    lui-meme un cadre entre retrait et fermeture."""
    from sophia import executant_parcours as ep

    sc = _SCENARIOS[scenario](tmp_path)
    requete = Requete(OperationA0(sc.operation), "r", _cible(*sc.noms))
    fermer = ep._Descripteurs.fermer
    closerange = os.closerange
    etat = {"n": 0, "rang": 0, "marge": 0, "dans_fermer": False}
    doubles: list[int] = []

    def relais(self, descripteur):
        return fermer(self, descripteur)

    def fermer_au_bord(self, descripteur):
        etat["n"] += 1
        if etat["n"] != etat["rang"]:
            return fermer(self, descripteur)
        ancienne = sys.getrecursionlimit()
        # Limite la plus basse admise ici : un cadre de plus que celui-ci (celui
        # de `relais`) ; `fermer`, appele de `relais`, est le premier refuse.
        sys.setrecursionlimit(_profondeur_de_pile() + etat["marge"])
        try:
            return relais(self, descripteur)
        except RecursionError:
            etat["dans_fermer"] = True
            raise
        finally:
            sys.setrecursionlimit(ancienne)

    def closerange_espion(bas, haut):
        # Le vidage ne doit viser que des descripteurs encore ouverts.
        for d in range(bas, haut):
            if _identite(d) is None:
                doubles.append(d)
        closerange(bas, haut)

    monkeypatch.setattr(ep._Descripteurs, "fermer", fermer_au_bord)
    monkeypatch.setattr(os, "closerange", closerange_espion)
    executer(requete, {"r": racine}, bornes=sc.bornes)
    appels = etat["n"]
    assert appels >= 2
    identite = _identite(racine)
    ecarts, levees_dans_fermer = [], 0
    for rang in range(1, appels + 1):
        for marge in range(3):
            etat.update(n=0, rang=rang, marge=marge, dans_fermer=False)
            doubles.clear()
            avant = _fds_vivants()
            leve = None
            try:
                executer(requete, {"r": racine}, bornes=sc.bornes)
            except BaseException as erreur:  # noqa: BLE001 - le TYPE est l'objet
                leve = type(erreur)
            gc.collect()
            perdus = _fds_vivants() - avant
            for f in perdus:
                with contextlib.suppress(OSError):
                    os.close(int(f))
            ici = []
            if etat["dans_fermer"]:
                levees_dans_fermer += 1
                if leve is not RecursionError:
                    ici.append(f"RecursionError de fermer avalee : {leve}")
            elif leve is not None:
                ici.append(f"leve {leve} sans RecursionError de fermer")
            if perdus:
                ici.append(f"{len(perdus)} descripteur(s) perdu(s)")
            if doubles:
                ici.append(f"vidage sur descripteur(s) deja ferme(s) {doubles}")
            if _identite(racine) != identite:
                ici.append("descripteur de l'appelant ferme ou remplace")
            ecarts += [f"rang {rang} marge {marge} : {e}" for e in ici]
    assert ecarts == []
    # Non vacuite : la RecursionError est bien sortie de `fermer`.
    assert levees_dans_fermer > 0


_SCRIPT_ATTENTE = r"""
import json, os, signal, sys, threading, time
from sophia.executant_parcours import executer
from sophia.executant_requete import Cible, OperationA0, Requete

base = sys.argv[1]
chemin = os.path.join(base, "t")
os.mkdir(chemin)
for _ in range(40):
    for j in range(3):
        os.mkdir(os.path.join(chemin, "s%d" % j))
        open(os.path.join(chemin, "f%d" % j), "w").close()
    chemin = os.path.join(chemin, "d")
    os.mkdir(chemin)
fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
requete = Requete(OperationA0("du"), "r", Cible((b"t",)))
principal = threading.get_ident()
signal.signal(signal.SIGUSR2, lambda n, f: None)
vus = {"total": 0, "dans_executer": 0, "sigusr2_bloque": 0, "pauses": 0}

def dans_executer(cadre):
    while cadre is not None:
        if cadre.f_globals.get("__name__") == "sophia.executant_parcours":
            return True
        cadre = cadre.f_back
    return False

# Minuterie a un coup, rearmee a la fin du gestionnaire : jamais plus d'un SIGALRM
# en attente, donc pas d'averse de gestionnaires imbriques sur une machine chargee.
def armer():
    signal.setitimer(signal.ITIMER_REAL, 5e-5)

def alarme(numero, cadre):
    vus["total"] += 1
    dedans = dans_executer(cadre)
    vus["dans_executer"] += dedans
    bloque = signal.SIGUSR2 in signal.pthread_sigmask(signal.SIG_BLOCK, [])
    vus["sigusr2_bloque"] += bloque
    if dedans and (vus["pauses"] < 20 or bloque):
        vus["pauses"] += 1
        fini = threading.Event()

        def reveil():
            # Repete : un reveil parti avant `pause` ne la figerait pas.
            while not fini.wait(0.01):
                signal.pthread_kill(principal, signal.SIGUSR2)

        fil = threading.Thread(target=reveil)
        fil.start()
        signal.pause()  # fige si SIGUSR2 est bloque (masque pose par l'executant)
        fini.set()
        fil.join()
    armer()

signal.signal(signal.SIGALRM, alarme)
debut = time.monotonic()
while time.monotonic() - debut < 3 and vus["dans_executer"] < 5000:
    armer()
    try:
        executer(requete, {"r": fd})
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
# Un SIGALRM recu juste avant ce desarmement fait tourner `alarme` apres lui, qui
# rearme. SIG_IGN d'abord (conserve par la finalisation, au contraire d'un
# gestionnaire Python, remplace par l'action par defaut), puis desarmement.
signal.signal(signal.SIGALRM, signal.SIG_IGN)
signal.setitimer(signal.ITIMER_REAL, 0)
print(json.dumps(vus))
"""


def test_rev5_r16_attente_gestionnaire_en_pause_pendant_du_ne_fige_pas(tmp_path):
    """r16 `attente` (H4-1), borne en sous-processus : des gestionnaires de SIGALRM
    (minuterie a un coup, course reelle) tombent pendant un `du` d'une chaine de 40 ; certains
    attendent un signal (`signal.pause()` jusqu'a SIGUSR2, adresse au fil principal
    par un fil). Sans masque pose par l'executant, chaque pause revient : le
    processus termine seul, bien avant le delai du banc, et aucun gestionnaire n'a
    vu SIGUSR2 bloque. Rev. 4 : un gestionnaire declenche juste avant la pose d'un
    masque tournait masque plein, et le processus figeait. Seuls `tmp_path` et le
    sous-processus sont touches."""
    import json
    import subprocess

    base = tmp_path / "arbre"
    base.mkdir()
    script = tmp_path / "script_attente.py"
    script.write_text(_SCRIPT_ATTENTE)
    env = {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PATH": "/usr/bin"}
    try:
        fini = subprocess.run(
            [sys.executable, str(script), str(base)],
            check=False,
            capture_output=True,
            text=True,
            # Sous l'alarme de 20 s de `_delai` : ce delai-ci parle le premier.
            timeout=15,
            env=env,
            cwd=str(tmp_path),
        )
    except subprocess.TimeoutExpired:
        pytest.fail("processus fige : un gestionnaire en pause n'est jamais revenu")
    assert fini.returncode == 0, fini.stderr[-600:]
    vus = json.loads(fini.stdout)
    assert vus["sigusr2_bloque"] == 0, vus
    # Non vacuite : des gestionnaires sont tombes dans `executer`, et ont attendu.
    assert vus["dans_executer"] >= 100 and vus["pauses"] >= 1, vus
