"""Magasin des noms (I-1b2) : un fichier par releve, octets exacts, echec ferme.

Ecrit depuis le contrat du registre sophia-i1 (« I-1b2 — Cadrage expert-domaine »
§1, §5, §6 ; « Decisions de la personne » Q-P2 ; « contrat (implementeur) » E-1..E-6),
pas depuis le code. Le magasin est monte sous `tmp_path` (0700, au compte du banc) ;
rien n'est touche hors de lui. Le proprietaire d'un fichier (`st_uid`) ne se change
pas sans root : non couvert ici (dette de testabilite, rapportee au registre).
"""

import errno
import fcntl
import hashlib
import json
import os
import stat
import traceback
from pathlib import Path
from types import MappingProxyType

import pytest

import sophia.executant_magasin_noms as module_magasin
from sophia.executant_magasin_noms import (
    ENTREES_REPERTOIRE_MAX,
    FICHIER_MAX,
    NOM_RELEVE,
    NOMS_PAR_RELEVE_MAX,
    RELEVES_RETENUS,
    CodeMagasinNoms,
    MagasinNomsRefuse,
    NomRange,
    nom_fichier,
    nouvelles,
    ranger_noms,
    resoudre,
)
from sophia.executant_rapport import Projection, Rapport

R1 = "2026-12-01T10:00:00Z"
R2 = "2026-12-02T10:00:00Z"
R3 = "2026-12-03T10:00:00Z"
A = "0123456789abcdef"
B = "fedcba9876543210"
C = "00000000000000ff"
SECRET = b"secret-\x1b[31m-xyz\r\xff"


# --- Montage --------------------------------------------------------------------


@pytest.fixture
def magasin(tmp_path) -> Path:
    repertoire = tmp_path / "noms"
    repertoire.mkdir(mode=0o700)
    repertoire.chmod(0o700)
    return repertoire


def projection(releve: str, noms) -> Projection:
    rapport = Rapport(
        version=1, releve=releve, sections=(), omis_sections=0, noms_omis=0
    )
    return Projection(rapport=rapport, noms=noms)


def canonique(releve: str, noms: dict) -> bytes:
    """Le format du contrat, ecrit a la main : JSON ASCII, cles triees, sans espace."""
    donnees = {
        "noms": {
            ref: {"composants": [c.hex() for c in composants], "racine": racine}
            for ref, (racine, composants) in noms.items()
        },
        "releve": releve,
        "version": 1,
    }
    return json.dumps(
        donnees, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("ascii")


def deposer(repertoire: Path, nom: str, octets: bytes, mode: int = 0o400) -> Path:
    """Un fichier tel qu'un rangement l'aurait laisse (ou pas) : contenu et mode."""
    chemin = repertoire / nom
    descripteur = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(descripteur, octets)
    finally:
        os.close(descripteur)
    chemin.chmod(mode)
    return chemin


def deposer_releve(repertoire: Path, releve: str, noms: dict) -> Path:
    return deposer(repertoire, nom_fichier(releve), canonique(releve, noms))


def etat(repertoire: Path) -> dict:
    """Empreinte du repertoire : noms, contenus, modes, inodes."""
    resultat = {}
    for entree in sorted(os.listdir(repertoire)):
        chemin = repertoire / entree
        st = os.lstat(chemin)
        contenu = b""
        if stat.S_ISREG(st.st_mode) and st.st_mode & 0o400:
            contenu = hashlib.sha256(chemin.read_bytes()).digest()
        resultat[entree] = (st.st_ino, stat.S_IMODE(st.st_mode), contenu)
    return resultat


def refus(appel) -> MagasinNomsRefuse:
    with pytest.raises(MagasinNomsRefuse) as info:
        appel()
    return info.value


def releve_n(i: int) -> str:
    return f"2026-11-{1 + i // 24:02d}T{i % 24:02d}:00:00Z"


# --- Constantes et nom de fichier ---------------------------------------------


def test_constantes():
    assert RELEVES_RETENUS == 30
    assert ENTREES_REPERTOIRE_MAX == 60
    assert NOMS_PAR_RELEVE_MAX == 256
    assert {c.value for c in CodeMagasinNoms} == {
        "absent",
        "repertoire",
        "etranger",
        "trop",
        "corrompu",
        "collision",
        "present",
        "anterieur",
        "occupe",
        "inconnu",
        "lecture",
        "ecriture",
        "purge",
    }


def pire_cas() -> tuple[str, bytes]:
    """Le fichier le plus long du contrat : 256 references, racine de 64 caracteres,
    CHEMIN_MAX (33) composants de 255 octets."""
    releve = "0001-01-01T00:00:00Z"
    composants = tuple([b"\xff" * 255] * 33)
    noms = {f"{i:016x}": ("a" * 64, composants) for i in range(256)}
    return releve, canonique(releve, noms)


def test_fichier_max_est_le_pire_cas():
    _, octets = pire_cas()
    assert len(octets) == FICHIER_MAX


def test_fichier_pire_cas_se_relit(magasin):
    releve, octets = pire_cas()
    deposer(magasin, nom_fichier(releve), octets)
    trouve = resoudre(magasin, f"{255:016x}")
    assert trouve is not None
    assert trouve.composants == tuple([b"\xff" * 255] * 33)


@pytest.mark.parametrize(
    ("releve", "nom"),
    [
        ("2026-12-03T10:11:12Z", "20261203T101112Z.json"),
        ("0001-01-01T00:00:00Z", "00010101T000000Z.json"),
        ("9999-12-31T23:59:59Z", "99991231T235959Z.json"),
    ],
)
def test_nom_fichier(releve, nom):
    assert nom_fichier(releve) == nom
    assert NOM_RELEVE.motif.fullmatch(nom)


def test_nom_fichier_ordre_chronologique():
    releves = [R3, R1, "2025-12-31T23:59:59Z", R2, "2026-12-01T09:59:59Z"]
    assert sorted(releves) == [
        r for _, r in sorted((nom_fichier(r), r) for r in releves)
    ]


@pytest.mark.parametrize(
    "releve",
    [
        "2026-12-03T10:11:12Z\n",
        "2026-13-01T10:11:12Z",
        "2026-02-30T10:11:12Z",
        "2026-12-03T24:00:00Z",
        "2026-12-03 10:11:12Z",
        "20261203T101112Z",
        "",
        "２026-12-03T10:11:12Z",
        None,
        b"2026-12-03T10:11:12Z",
    ],
)
def test_nom_fichier_hors_grammaire(releve):
    with pytest.raises(ValueError):
        nom_fichier(releve)


@pytest.mark.parametrize(
    "nom",
    ["20261203T101112Z.json\n", "20261203T101112Z.JSON", "x20261203T101112Z.json"],
)
def test_nom_releve_fullmatch(nom):
    assert NOM_RELEVE.motif.fullmatch(nom) is None


# --- Rangement nominal ----------------------------------------------------------


def test_ranger_ecrit_le_format_canonique(magasin):
    noms = {A: ("docs", (b"a b", b"\xff\x1b")), B: ("docs", ())}
    ranger_noms(magasin, projection(R1, noms))
    assert os.listdir(magasin) == ["20261201T100000Z.json"]
    fichier = magasin / "20261201T100000Z.json"
    attendu = (
        b'{"noms":{"0123456789abcdef":{"composants":["612062","ff1b"],"racine":"docs"},'
        b'"fedcba9876543210":{"composants":[],"racine":"docs"}},'
        b'"releve":"2026-12-01T10:00:00Z","version":1}'
    )
    assert fichier.read_bytes() == attendu
    st = os.lstat(fichier)
    assert stat.S_ISREG(st.st_mode)
    assert stat.S_IMODE(st.st_mode) == 0o400
    assert st.st_nlink == 1
    assert st.st_uid == os.geteuid()


def test_ranger_sans_noms_range_quand_meme(magasin):
    ranger_noms(magasin, projection(R1, {}))
    assert (magasin / nom_fichier(R1)).read_bytes() == (
        b'{"noms":{},"releve":"2026-12-01T10:00:00Z","version":1}'
    )


def test_ranger_accepte_mapping_proxy(magasin):
    ranger_noms(magasin, projection(R1, MappingProxyType({A: ("r", (b"x",))})))
    assert resoudre(magasin, A) == NomRange("r", (b"x",), R1)


def test_ranger_puis_resoudre(magasin):
    ranger_noms(magasin, projection(R1, {A: ("docs", (b"a", b"b"))}))
    trouve = resoudre(magasin, A)
    assert trouve == NomRange(racine="docs", composants=(b"a", b"b"), releve=R1)
    assert resoudre(magasin, B) is None


def test_ranger_256_noms_admis(magasin):
    noms = {f"{i:016x}": ("r", (b"x%d" % i,)) for i in range(NOMS_PAR_RELEVE_MAX)}
    ranger_noms(magasin, projection(R1, noms))
    assert resoudre(magasin, f"{255:016x}").composants == (b"x255",)


def test_nomrange_ne_montre_pas_les_composants():
    trouve = NomRange(racine="docs", composants=(SECRET,), releve=R1)
    texte = repr(trouve)
    assert SECRET.hex() not in texte
    assert "secret" not in texte
    assert repr(SECRET) not in texte


# --- Refus de rangement : rien d'ecrit ----------------------------------------


def test_present_jamais_d_ecrasement(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {A: ("r", (b"b",))})))
    assert erreur.code is CodeMagasinNoms.PRESENT
    assert etat(magasin) == avant
    assert resoudre(magasin, A).composants == (b"a",)


def test_present_meme_contenu(magasin):
    p = projection(R1, {A: ("r", (b"a",))})
    ranger_noms(magasin, p)
    avant = etat(magasin)
    assert refus(lambda: ranger_noms(magasin, p)).code is CodeMagasinNoms.PRESENT
    assert etat(magasin) == avant


def test_anterieur_horloge_qui_recule(magasin):
    ranger_noms(magasin, projection(R2, {A: ("r", (b"a",))}))
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {B: ("r", (b"b",))})))
    assert erreur.code is CodeMagasinNoms.ANTERIEUR
    assert etat(magasin) == avant


def test_anterieur_au_plus_recent_seulement(magasin):
    """Plus recent que l'un mais pas que le plus recent : anterieur."""
    deposer_releve(magasin, R1, {})
    deposer_releve(magasin, R3, {})
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {})))
    assert erreur.code is CodeMagasinNoms.ANTERIEUR
    assert etat(magasin) == avant


def test_trop_de_noms(magasin):
    deposer_releve(magasin, R1, {})
    avant = etat(magasin)
    noms = {f"{i:016x}": ("r", (b"x",)) for i in range(NOMS_PAR_RELEVE_MAX + 1)}
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, noms)))
    assert erreur.code is CodeMagasinNoms.TROP
    assert etat(magasin) == avant


def test_absent(tmp_path):
    erreur = refus(lambda: ranger_noms(tmp_path / "inexistant", projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.ABSENT
    assert not (tmp_path / "inexistant").exists()


def test_absent_lectures(tmp_path):
    absent = tmp_path / "inexistant"
    assert refus(lambda: resoudre(absent, A)).code is CodeMagasinNoms.ABSENT
    assert refus(lambda: nouvelles(absent, R1)).code is CodeMagasinNoms.ABSENT


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o770, 0o701])
def test_repertoire_ouvert_aux_tiers(magasin, mode):
    magasin.chmod(mode)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.REPERTOIRE
    magasin.chmod(0o700)
    assert os.listdir(magasin) == []
    magasin.chmod(mode)
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.REPERTOIRE
    assert refus(lambda: nouvelles(magasin, R1)).code is CodeMagasinNoms.REPERTOIRE


def test_repertoire_lien_symbolique(magasin, tmp_path):
    lien = tmp_path / "lien"
    lien.symlink_to(magasin)
    erreur = refus(lambda: ranger_noms(lien, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.REPERTOIRE
    assert os.listdir(magasin) == []
    assert refus(lambda: resoudre(lien, A)).code is CodeMagasinNoms.REPERTOIRE


def test_repertoire_fichier(tmp_path):
    fichier = tmp_path / "fichier"
    fichier.write_bytes(b"")
    erreur = refus(lambda: ranger_noms(fichier, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.REPERTOIRE
    assert fichier.read_bytes() == b""


def test_occupe(magasin):
    verrou = os.open(magasin, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
        erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
        assert erreur.code is CodeMagasinNoms.OCCUPE
        assert os.listdir(magasin) == []
        # Les lectures ne prennent pas le verrou.
        assert resoudre(magasin, A) is None
    finally:
        os.close(verrou)
    ranger_noms(magasin, projection(R1, {}))
    assert os.listdir(magasin) == [nom_fichier(R1)]


def test_verrou_rendu_apres_refus(magasin):
    ranger_noms(magasin, projection(R1, {}))
    refus(lambda: ranger_noms(magasin, projection(R1, {})))
    verrou = os.open(magasin, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(verrou)


@pytest.mark.parametrize(
    "etranger",
    [
        "notes.txt",
        ".20261201T100000Z.json",
        "20261201T100000Z.json~",
        "20261201T100000Z.json.tmp",
        "20261201t100000z.json",
    ],
)
def test_etranger(magasin, etranger):
    deposer(magasin, etranger, b"")
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.ETRANGER
    assert etat(magasin) == avant
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.ETRANGER
    assert refus(lambda: nouvelles(magasin, R1)).code is CodeMagasinNoms.ETRANGER


def test_etranger_sous_repertoire(magasin):
    (magasin / "sous").mkdir()
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.ETRANGER


def test_trop_d_entrees(magasin):
    for i in range(ENTREES_REPERTOIRE_MAX + 1):
        deposer_releve(magasin, releve_n(i), {})
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R3, {})))
    assert erreur.code is CodeMagasinNoms.TROP
    assert etat(magasin) == avant
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.TROP
    assert refus(lambda: nouvelles(magasin, releve_n(0))).code is CodeMagasinNoms.TROP


def test_soixante_entrees_admises(magasin):
    for i in range(ENTREES_REPERTOIRE_MAX):
        deposer_releve(magasin, releve_n(i), {A: ("r", (b"x",))} if i == 5 else {})
    assert resoudre(magasin, A) == NomRange("r", (b"x",), releve_n(5))
    assert nouvelles(magasin, releve_n(5)) == frozenset({A})


# --- Ordre des refus -----------------------------------------------------------


def test_ordre_occupe_avant_etranger(magasin):
    deposer(magasin, "notes.txt", b"")
    verrou = os.open(magasin, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
        erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    finally:
        os.close(verrou)
    assert erreur.code is CodeMagasinNoms.OCCUPE


def test_ordre_etranger_avant_present(magasin):
    deposer_releve(magasin, R1, {})
    deposer(magasin, "notes.txt", b"")
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.ETRANGER


def test_ordre_present_avant_corrompu(magasin):
    deposer(magasin, nom_fichier(R1), b"pas du json")
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.PRESENT
    assert etat(magasin) == avant


def test_ordre_anterieur_avant_corrompu(magasin):
    deposer(magasin, nom_fichier(R2), b"pas du json")
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    assert erreur.code is CodeMagasinNoms.ANTERIEUR


def test_ordre_trop_de_noms_avant_corrompu(magasin):
    deposer(magasin, nom_fichier(R1), b"pas du json")
    noms = {f"{i:016x}": ("r", (b"x",)) for i in range(NOMS_PAR_RELEVE_MAX + 1)}
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, noms)))
    assert erreur.code is CodeMagasinNoms.TROP


def test_ordre_corrompu_avant_collision_avec_le_neuf(magasin):
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    deposer(magasin, nom_fichier(R2), b"pas du json")
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R3, {A: ("r", (b"b",))})))
    assert erreur.code is CodeMagasinNoms.CORROMPU
    assert etat(magasin) == avant


def test_ordre_tous_valides_puis_collision_entre_retenus(magasin):
    """Contrat §1 etape 6 : lire et valider TOUS les retenus, PUIS la collision.
    Deux retenus anciens en collision, un plus recent corrompu : `corrompu`."""
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    deposer_releve(magasin, R2, {A: ("r", (b"b",))})
    deposer(magasin, "20261202T110000Z.json", b"pas du json")
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R3, {})))
    assert erreur.code is CodeMagasinNoms.CORROMPU
    assert etat(magasin) == avant


# --- Collision -------------------------------------------------------------------


def test_collision_avec_le_releve_a_ranger(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {A: ("r", (b"b",))})))
    assert erreur.code is CodeMagasinNoms.COLLISION
    assert etat(magasin) == avant


def test_collision_par_la_racine(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {A: ("s", (b"a",))})))
    assert erreur.code is CodeMagasinNoms.COLLISION


def test_collision_racine_contre_enfant(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", ())}))
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {A: ("r", (b"a",))})))
    assert erreur.code is CodeMagasinNoms.COLLISION


def test_meme_ref_meme_chemin_sans_collision(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    ranger_noms(magasin, projection(R2, {A: ("r", (b"a",)), B: ("r", ())}))
    assert sorted(os.listdir(magasin)) == [nom_fichier(R1), nom_fichier(R2)]


def test_collision_entre_retenus(magasin):
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    deposer_releve(magasin, R2, {A: ("r", (b"b",))})
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R3, {})))
    assert erreur.code is CodeMagasinNoms.COLLISION
    assert etat(magasin) == avant
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.COLLISION
    # La ref en collision n'est pas la seule refusee : tout le magasin l'est.
    assert refus(lambda: resoudre(magasin, B)).code is CodeMagasinNoms.COLLISION
    assert refus(lambda: nouvelles(magasin, R2)).code is CodeMagasinNoms.COLLISION


# --- Arguments (E-1, E-2) : avant tout acces au disque --------------------------


def test_projection_type_exact(magasin):
    class Fausse(Projection):
        pass

    p = projection(R1, {})
    with pytest.raises(TypeError):
        ranger_noms(magasin, Fausse(rapport=p.rapport, noms={}))
    with pytest.raises(TypeError):
        ranger_noms(magasin, p.rapport)
    assert os.listdir(magasin) == []


@pytest.mark.parametrize(
    "repertoire", ["/tmp", b"/tmp", None], ids=["str", "bytes", "none"]
)
def test_repertoire_pas_un_path(repertoire):
    with pytest.raises(TypeError):
        ranger_noms(repertoire, projection(R1, {}))
    with pytest.raises(TypeError):
        resoudre(repertoire, A)
    with pytest.raises(TypeError):
        nouvelles(repertoire, R1)


def test_repertoire_relatif(magasin, monkeypatch):
    monkeypatch.chdir(magasin.parent)
    relatif = Path("noms")
    with pytest.raises(ValueError):
        ranger_noms(relatif, projection(R1, {}))
    with pytest.raises(ValueError):
        resoudre(relatif, A)
    with pytest.raises(ValueError):
        nouvelles(relatif, R1)
    assert os.listdir(magasin) == []


@pytest.mark.parametrize(
    "noms",
    [
        {"0123456789ABCDEF": ("r", (b"a",))},
        {A + "\n": ("r", (b"a",))},
        {A: ("R", (b"a",))},
        {A: ("1r", (b"a",))},
        {A: ("r", (b"a/b",))},
        {A: ("r", (b".",))},
        {A: ("r", (b"..",))},
        {A: ("r", (b"",))},
        {A: ("r", (b"a\0",))},
        {A: ("r", (b"x" * 256,))},
        {A: ("r", tuple([b"a"] * 34))},
        {A: ("r", ["a"])},
        {A: ("r", ("a",))},
        {A: ("r",)},
        {A: ["r", (b"a",)]},
    ],
)
def test_projection_hors_schema(magasin, noms):
    """E-1 : ce qui s'ecrirait ne se relirait pas (Q-P2 bloquerait tout)."""
    with pytest.raises(ValueError):
        ranger_noms(magasin, projection(R1, noms))
    assert os.listdir(magasin) == []


def test_projection_chemin_max_admis(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", tuple([b"a"] * 33))}))
    assert len(resoudre(magasin, A).composants) == 33


def test_projection_noms_pas_un_dict(magasin):
    with pytest.raises(TypeError):
        ranger_noms(magasin, projection(R1, [(A, ("r", (b"a",)))]))
    assert os.listdir(magasin) == []


def test_projection_releve_hors_grammaire(tmp_path):
    with pytest.raises(ValueError):
        ranger_noms(tmp_path / "inexistant", projection("2026-12-01T10:00:00Z\n", {}))


@pytest.mark.parametrize(
    "ref",
    [
        "0123456789ABCDEF",
        A + "\n",
        A[:-1],
        A + "0",
        "0123456789abcdeg",
        "０123456789abcdef",
        A[:-1] + "\udcff",
        "",
        None,
        A.encode(),
    ],
)
def test_resoudre_ref_hors_grammaire_avant_tout_acces(tmp_path, monkeypatch, ref):
    """P-2 : la ref est jugee avant toute ouverture. Repertoire inexistant (sinon
    `absent`) et espion sur os.open / os.scandir : aucun appel."""
    appels = []

    def espion(*args, **kwargs):
        appels.append(args)
        raise AssertionError("acces au disque")

    monkeypatch.setattr(os, "open", espion)
    monkeypatch.setattr(os, "scandir", espion)
    with pytest.raises(ValueError):
        resoudre(tmp_path / "inexistant", ref)
    assert appels == []


def test_resoudre_ref_avant_le_repertoire():
    """La ref est jugee avant le repertoire lui-meme : ValueError, pas TypeError."""
    with pytest.raises(ValueError):
        resoudre("pas un path", A + "\n")


def test_nouvelles_releve_hors_grammaire_avant_tout_acces(tmp_path):
    with pytest.raises(ValueError):
        nouvelles(tmp_path / "inexistant", "2026-12-01T10:00:00Z\n")


# --- Lecture en echec ferme (Q-P2) ----------------------------------------------


def contenu_valide(releve: str = R1) -> bytes:
    return canonique(releve, {A: ("r", (b"j",))})


def ecrire_corrompu(magasin: Path, octets: bytes, nom: str | None = None) -> None:
    deposer(magasin, nom or nom_fichier(R1), octets)


BASE = contenu_valide().decode()


@pytest.mark.parametrize(
    "texte",
    [
        BASE.replace('{"noms":', '{"noms": '),
        BASE + "\n",
        " " + BASE,
        "﻿" + BASE,
        BASE.replace('"6a"', '"6A"'),
        BASE.replace('"racine":"r"', '"racine":"\\u0072"'),
        BASE.replace('"version":1', '"version":1,"version":1'),
        BASE.replace(f'"{A}":', f'"{A}":{{"composants":["6a"],"racine":"r"}},"{A}":'),
        (
            '{"releve":"2026-12-01T10:00:00Z","noms":'
            + BASE[len('{"noms":') : BASE.index(',"releve"')]
            + ',"version":1}'
        ),
        BASE.replace(
            '{"composants":["6a"],"racine":"r"}', '{"racine":"r","composants":["6a"]}'
        ),
        BASE.replace('"version":1', '"version":true'),
        BASE.replace('"version":1', '"version":2'),
        BASE.replace('"version":1', '"version":1.0'),
        BASE.replace('"version":1', '"version":"1"'),
        BASE.replace(',"version":1', ""),
        BASE.replace('"version":1', '"version":1,"x":0'),
        BASE.replace('"racine":"r"', '"racine":"r","x":0'),
        BASE.replace('"racine":"r"', '"racine":"R"'),
        BASE.replace('"racine":"r"', '"racine":"é"'),
        BASE.replace('"6a"', '"2f"'),
        BASE.replace('"6a"', '"2e"'),
        BASE.replace('"6a"', '"2e2e"'),
        BASE.replace('"6a"', '"00"'),
        BASE.replace('"6a"', '""'),
        BASE.replace('"6a"', '"6"'),
        BASE.replace('"6a"', '"' + "61" * 256 + '"'),
        BASE.replace('["6a"]', "[" + ",".join(['"61"'] * 34) + "]"),
        BASE.replace('["6a"]', '"6a"'),
        BASE.replace(A, A.upper()),
        BASE.replace(A, A[:-1]),
        BASE.replace("2026-12-01T10:00:00Z", "2026-12-02T10:00:00Z"),
        BASE.replace("2026-12-01T10:00:00Z", "2026-12-01T10:00:00+00:00"),
        BASE.replace('"noms":{', '"noms":[').replace('}},"releve"', '}],"releve"'),
        "[]",
        "null",
        "",
        "pas du json",
    ],
)
def test_fichier_non_canonique_ou_hors_schema(magasin, texte):
    ecrire_corrompu(magasin, texte.encode("utf-8"))
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU
    assert refus(lambda: resoudre(magasin, B)).code is CodeMagasinNoms.CORROMPU


def test_le_fichier_de_base_est_valide(magasin):
    """Temoin des variantes ci-dessus : sans alteration, il se relit."""
    ecrire_corrompu(magasin, BASE.encode())
    assert resoudre(magasin, A) == NomRange("r", (b"j",), R1)


def test_fichier_trop_de_noms(magasin):
    noms = {f"{i:016x}": ("r", (b"x",)) for i in range(NOMS_PAR_RELEVE_MAX + 1)}
    ecrire_corrompu(magasin, canonique(R1, noms))
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU


def test_nom_releve_impossible(magasin):
    deposer(magasin, "20261201T999999Z.json", contenu_valide())
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU


def test_releve_different_du_nom(magasin):
    deposer(magasin, nom_fichier(R2), contenu_valide(R1))
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU
    assert refus(lambda: nouvelles(magasin, R2)).code is CodeMagasinNoms.CORROMPU


@pytest.mark.parametrize("mode", [0o600, 0o444, 0o440, 0o404, 0o500, 0o4400])
def test_mode_autre_que_0400(magasin, mode):
    deposer(magasin, nom_fichier(R1), contenu_valide(), mode=mode)
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU


def test_mode_0400_temoin(magasin):
    deposer(magasin, nom_fichier(R1), contenu_valide(), mode=0o400)
    assert resoudre(magasin, A) is not None


def test_lien_symbolique(magasin, tmp_path):
    cible = deposer(tmp_path, "ailleurs", contenu_valide())
    (magasin / nom_fichier(R1)).symlink_to(cible)
    erreur = refus(lambda: resoudre(magasin, A))
    assert erreur.code is CodeMagasinNoms.CORROMPU
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {})))
    assert erreur.code is CodeMagasinNoms.CORROMPU


def test_tube(magasin):
    os.mkfifo(magasin / nom_fichier(R1), 0o600)
    (magasin / nom_fichier(R1)).chmod(0o400)
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU


def test_lien_dur(magasin, tmp_path):
    fichier = deposer(magasin, nom_fichier(R1), contenu_valide())
    os.link(fichier, tmp_path / "second")
    assert os.lstat(fichier).st_nlink == 2
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU
    avant = etat(magasin)
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {})))
    assert erreur.code is CodeMagasinNoms.CORROMPU
    assert etat(magasin) == avant


def test_taille_au_dela_de_fichier_max(magasin):
    chemin = magasin / nom_fichier(R1)
    descripteur = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.ftruncate(descripteur, FICHIER_MAX + 1)
    finally:
        os.close(descripteur)
    chemin.chmod(0o400)
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU


def test_lecture_refusee_par_le_systeme(magasin):
    """Fichier 0000 : openat en EACCES (banc hors root) -> `lecture`, errno porte."""
    if os.geteuid() == 0:
        pytest.skip("root lit un fichier 0000")
    deposer(magasin, nom_fichier(R1), contenu_valide(), mode=0o000)
    erreur = refus(lambda: resoudre(magasin, A))
    assert erreur.code is CodeMagasinNoms.LECTURE
    assert erreur.errno == errno.EACCES


def test_corrompu_bloque_les_trois(magasin):
    """Q-P2 : un seul fichier corrompu, meme ancien et sans la ref, bloque tout."""
    deposer(magasin, nom_fichier(R1), b"pas du json")
    deposer_releve(magasin, R2, {A: ("r", (b"a",))})
    avant = etat(magasin)
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU
    assert refus(lambda: nouvelles(magasin, R2)).code is CodeMagasinNoms.CORROMPU
    erreur = refus(lambda: ranger_noms(magasin, projection(R3, {})))
    assert erreur.code is CodeMagasinNoms.CORROMPU
    assert etat(magasin) == avant


def test_corrompu_bloque_meme_s_il_est_le_plus_recent(magasin):
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    deposer(magasin, nom_fichier(R2), b"pas du json")
    assert refus(lambda: resoudre(magasin, A)).code is CodeMagasinNoms.CORROMPU


# --- Disparition entre listage et lecture -----------------------------------------


def faire_disparaitre(monkeypatch, magasin: Path, nom: str) -> None:
    """Retire `nom` juste avant que le module ne l'ouvre (purge concurrente)."""
    vrai = os.open

    def ouvrir(chemin, *args, **kwargs):
        if chemin == nom and (magasin / nom).exists():
            os.unlink(magasin / nom)
        return vrai(chemin, *args, **kwargs)

    monkeypatch.setattr(os, "open", ouvrir)


def test_disparu_sous_verrou_refuse_au_rangement(magasin, monkeypatch):
    """SF-4 : sous verrou, un fichier liste puis disparu n'est pas ignore (la
    collision serait controlee sur moins de fichiers) : `lecture` ENOENT, rien d'ecrit."""
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    faire_disparaitre(monkeypatch, magasin, nom_fichier(R1))
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {A: ("r", (b"b",))})))
    monkeypatch.undo()
    assert erreur.code is CodeMagasinNoms.LECTURE
    assert erreur.errno == errno.ENOENT
    assert os.listdir(magasin) == []
    # Le verrou est rendu : le rangement suivant passe.
    ranger_noms(magasin, projection(R2, {A: ("r", (b"b",))}))
    assert os.listdir(magasin) == [nom_fichier(R2)]


def test_disparu_ignore_a_la_nouvelles(magasin, monkeypatch):
    """Sans verrou, `nouvelles` garde la tolerance : le fichier anterieur disparu est
    ignore (ses refs ne sont plus soustraites)."""
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    deposer_releve(magasin, R2, {A: ("r", (b"a",)), B: ("r", (b"b",))})
    assert nouvelles(magasin, R2) == frozenset({B})
    faire_disparaitre(monkeypatch, magasin, nom_fichier(R1))
    assert nouvelles(magasin, R2) == frozenset({A, B})


def test_disparu_ignore_a_la_resolution(magasin, monkeypatch):
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    deposer_releve(magasin, R2, {B: ("r", (b"b",))})
    faire_disparaitre(monkeypatch, magasin, nom_fichier(R1))
    assert resoudre(magasin, A) is None
    assert resoudre(magasin, B) == NomRange("r", (b"b",), R2)


def test_nouvelles_cible_disparue_inconnu(magasin, monkeypatch):
    """E-5 : la cible listee puis retiree n'est pas un faux vide."""
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})
    faire_disparaitre(monkeypatch, magasin, nom_fichier(R1))
    assert refus(lambda: nouvelles(magasin, R1)).code is CodeMagasinNoms.INCONNU


# --- Ecriture -------------------------------------------------------------------


def test_course_au_lien_jamais_d_ecrasement(magasin, monkeypatch):
    """Un nom cree entre le controle et le lien : `present`, et l'intrus intact."""
    intrus = contenu_valide(R2)
    vrai = os.link

    def lier(source, destination, *args, **kwargs):
        if destination == nom_fichier(R2):
            deposer(magasin, nom_fichier(R2), intrus)
        return vrai(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "link", lier)
    erreur = refus(lambda: ranger_noms(magasin, projection(R2, {B: ("r", ())})))
    monkeypatch.undo()
    assert erreur.code is CodeMagasinNoms.PRESENT
    assert (magasin / nom_fichier(R2)).read_bytes() == intrus
    assert os.listdir(magasin) == [nom_fichier(R2)]


def test_ecriture_en_echec(magasin, monkeypatch):
    def lier(*args, **kwargs):
        raise OSError(errno.ENOSPC, "plein")

    monkeypatch.setattr(os, "link", lier)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    monkeypatch.undo()
    assert erreur.code is CodeMagasinNoms.ECRITURE
    assert erreur.errno == errno.ENOSPC
    assert os.listdir(magasin) == []


def test_ecriture_synchronisation_repertoire_en_echec(magasin, monkeypatch):
    """Le nom lie mais non synchronise est retire : le refus ne laisse rien."""
    vrai = os.fsync

    def synchroniser(descripteur):
        if stat.S_ISDIR(os.fstat(descripteur).st_mode):
            raise OSError(errno.EIO, "io")
        return vrai(descripteur)

    monkeypatch.setattr(os, "fsync", synchroniser)
    erreur = refus(lambda: ranger_noms(magasin, projection(R1, {})))
    monkeypatch.undo()
    assert erreur.code is CodeMagasinNoms.ECRITURE
    assert erreur.errno == errno.EIO
    assert os.listdir(magasin) == []


# --- Purge ----------------------------------------------------------------------


def test_purge_a_trente(magasin):
    for i in range(RELEVES_RETENUS):
        ranger_noms(magasin, projection(releve_n(i), {}))
    assert len(os.listdir(magasin)) == RELEVES_RETENUS
    neuf = releve_n(RELEVES_RETENUS)
    ranger_noms(magasin, projection(neuf, {A: ("r", (b"a",))}))
    presents = sorted(os.listdir(magasin))
    assert len(presents) == RELEVES_RETENUS
    assert nom_fichier(releve_n(0)) not in presents
    assert presents[0] == nom_fichier(releve_n(1))
    assert presents[-1] == nom_fichier(neuf)
    assert resoudre(magasin, A).releve == neuf


def test_purge_plusieurs_et_jamais_le_neuf(magasin):
    for i in range(RELEVES_RETENUS + 5):
        deposer_releve(magasin, releve_n(i), {})
    neuf = releve_n(RELEVES_RETENUS + 5)
    ranger_noms(magasin, projection(neuf, {A: ("r", (b"a",))}))
    presents = sorted(os.listdir(magasin))
    attendus = sorted(nom_fichier(releve_n(i)) for i in range(6, RELEVES_RETENUS + 6))
    assert presents == attendus
    assert resoudre(magasin, A) == NomRange("r", (b"a",), neuf)


def test_purge_ne_touche_rien_sous_trente(magasin):
    for i in range(RELEVES_RETENUS - 1):
        deposer_releve(magasin, releve_n(i), {})
    ranger_noms(magasin, projection(releve_n(40), {}))
    assert len(os.listdir(magasin)) == RELEVES_RETENUS


def test_purge_en_echec_range_et_durable(magasin, monkeypatch):
    for i in range(RELEVES_RETENUS):
        deposer_releve(magasin, releve_n(i), {})
    avant = set(os.listdir(magasin))

    def retirer(*args, **kwargs):
        raise OSError(errno.EPERM, "non")

    neuf = releve_n(RELEVES_RETENUS)
    monkeypatch.setattr(os, "unlink", retirer)
    erreur = refus(lambda: ranger_noms(magasin, projection(neuf, {A: ("r", (b"a",))})))
    monkeypatch.undo()
    assert erreur.code is CodeMagasinNoms.PURGE
    assert erreur.errno == errno.EPERM
    assert set(os.listdir(magasin)) == avant | {nom_fichier(neuf)}
    assert resoudre(magasin, A) == NomRange("r", (b"a",), neuf)
    # Le rangement suivant purge ce qui restait.
    ranger_noms(magasin, projection(releve_n(RELEVES_RETENUS + 1), {}))
    assert len(os.listdir(magasin)) == RELEVES_RETENUS


# --- nouvelles et resoudre -----------------------------------------------------


def test_nouvelles(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    ranger_noms(magasin, projection(R2, {A: ("r", (b"a",)), B: ("r", (b"b",))}))
    ranger_noms(magasin, projection(R3, {B: ("r", (b"b",)), C: ("r", ())}))
    assert nouvelles(magasin, R1) == frozenset({A})
    assert nouvelles(magasin, R2) == frozenset({B})
    assert nouvelles(magasin, R3) == frozenset({C})


def test_nouvelles_ignore_les_posterieurs(magasin):
    ranger_noms(magasin, projection(R1, {}))
    ranger_noms(magasin, projection(R2, {A: ("r", (b"a",))}))
    ranger_noms(magasin, projection(R3, {A: ("r", (b"a",))}))
    assert nouvelles(magasin, R2) == frozenset({A})


def test_nouvelles_releve_vide(magasin):
    ranger_noms(magasin, projection(R1, {}))
    assert nouvelles(magasin, R1) == frozenset()


def test_nouvelles_inconnu(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    assert refus(lambda: nouvelles(magasin, R2)).code is CodeMagasinNoms.INCONNU
    assert refus(lambda: nouvelles(magasin, R3)).code is CodeMagasinNoms.INCONNU


def test_nouvelles_magasin_vide_inconnu(magasin):
    assert refus(lambda: nouvelles(magasin, R1)).code is CodeMagasinNoms.INCONNU


def test_resoudre_le_plus_recent_qui_porte_la_ref(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (b"a",))}))
    ranger_noms(magasin, projection(R2, {A: ("r", (b"a",))}))
    ranger_noms(magasin, projection(R3, {B: ("r", ())}))
    assert resoudre(magasin, A) == NomRange("r", (b"a",), R2)
    assert resoudre(magasin, B) == NomRange("r", (), R3)
    assert resoudre(magasin, C) is None


def test_resoudre_magasin_vide(magasin):
    assert resoudre(magasin, A) is None


def test_resoudre_octets_exacts(magasin):
    composants = (b"\xff\xfe", b"\x1b[2J", b"a\\x41", "été".encode())
    ranger_noms(magasin, projection(R1, {A: ("r", composants)}))
    assert resoudre(magasin, A).composants == composants


# --- Hygiene : message et trace -----------------------------------------------


@pytest.mark.parametrize("code", list(CodeMagasinNoms))
def test_message_fixe(code):
    erreur = MagasinNomsRefuse(code, errno.EIO)
    assert str(erreur) == f"magasin des noms : {code.value}"
    assert erreur.code is code
    assert erreur.errno == errno.EIO
    assert MagasinNomsRefuse(code).errno is None


def texte_trace(exc: BaseException) -> str:
    te = traceback.TracebackException.from_exception(exc, capture_locals=True)
    morceaux = [str(exc), repr(exc.args)]
    for cadre in te.stack:
        # Cadres du banc (lambda, cette fonction) : population de l'appelant.
        if cadre.filename != __file__:
            morceaux += [cadre.line or "", repr(cadre.locals)]
    return "\n".join(morceaux)


def sans_nom(exc: BaseException, magasin: Path, ref: str | None = None) -> None:
    texte = texte_trace(exc)
    assert SECRET.hex() not in texte
    assert repr(SECRET) not in texte
    assert "secret" not in texte
    assert exc.__context__ is None
    assert str(magasin) not in str(exc)
    if ref is not None:
        assert ref not in str(exc)


def test_trace_present(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (SECRET,))}))
    with pytest.raises(MagasinNomsRefuse) as info:
        ranger_noms(magasin, projection(R1, {A: ("r", (SECRET,))}))
    sans_nom(info.value, magasin, A)


def test_trace_anterieur(magasin):
    ranger_noms(magasin, projection(R2, {}))
    with pytest.raises(MagasinNomsRefuse) as info:
        ranger_noms(magasin, projection(R1, {A: ("r", (SECRET,))}))
    sans_nom(info.value, magasin, A)


def test_trace_collision(magasin):
    ranger_noms(magasin, projection(R1, {A: ("r", (SECRET,))}))
    with pytest.raises(MagasinNomsRefuse) as info:
        ranger_noms(magasin, projection(R2, {A: ("r", (SECRET + b"2",))}))
    sans_nom(info.value, magasin, A)
    deposer_releve(magasin, R3, {A: ("r", (SECRET + b"3",))})
    with pytest.raises(MagasinNomsRefuse) as info:
        resoudre(magasin, A)
    sans_nom(info.value, magasin, A)
    with pytest.raises(MagasinNomsRefuse) as info:
        nouvelles(magasin, R3)
    sans_nom(info.value, magasin, A)


def test_trace_corrompu(magasin):
    deposer(
        magasin,
        nom_fichier(R1),
        canonique(R1, {A: ("r", (SECRET,))}) + b" ",
    )
    for appel in (
        lambda: resoudre(magasin, A),
        lambda: nouvelles(magasin, R1),
        lambda: ranger_noms(magasin, projection(R2, {})),
    ):
        with pytest.raises(MagasinNomsRefuse) as info:
            appel()
        assert info.value.code is CodeMagasinNoms.CORROMPU
        sans_nom(info.value, magasin, A)


def test_trace_projection_hors_schema(magasin):
    with pytest.raises(ValueError) as info:
        ranger_noms(magasin, projection(R1, {A: ("r", (SECRET + b"/",))}))
    sans_nom(info.value, magasin)


def test_trace_trop(magasin):
    noms = {f"{i:016x}": ("r", (SECRET,)) for i in range(NOMS_PAR_RELEVE_MAX + 1)}
    with pytest.raises(MagasinNomsRefuse) as info:
        ranger_noms(magasin, projection(R1, noms))
    sans_nom(info.value, magasin)


def test_trace_resoudre_ref_hors_grammaire(tmp_path):
    ref = SECRET.decode("latin-1")
    with pytest.raises(ValueError) as info:
        resoudre(tmp_path, ref)
    texte = texte_trace(info.value)
    assert ref not in texte
    assert repr(ref) not in texte
    assert info.value.__context__ is None


# --- SF-2 : le descripteur ne fuit pas sur interruption ----------------------------


def _descripteurs() -> int:
    return len(os.listdir("/proc/self/fd"))


@pytest.mark.parametrize("operation", ["resoudre", "nouvelles", "ranger"])
def test_interruption_pendant_le_controle_ferme_le_descripteur(
    magasin, monkeypatch, operation
):
    deposer_releve(magasin, R1, {A: ("r", (b"a",))})

    def interrompre(*args, **kwargs):
        raise KeyboardInterrupt

    actions = {
        "resoudre": lambda: resoudre(magasin, A),
        "nouvelles": lambda: nouvelles(magasin, R1),
        "ranger": lambda: ranger_noms(magasin, projection(R2, {B: ("r", ())})),
    }
    avant = _descripteurs()
    monkeypatch.setattr(module_magasin, "exiger_repertoire_prive", interrompre)
    with pytest.raises(KeyboardInterrupt):
        actions[operation]()
    monkeypatch.undo()
    assert _descripteurs() == avant
    # Rien n'est reste verrouille ni ecrit.
    assert os.listdir(magasin) == [nom_fichier(R1)]
    ranger_noms(magasin, projection(R2, {B: ("r", ())}))
