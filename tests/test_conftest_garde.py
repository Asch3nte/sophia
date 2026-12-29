"""Aucun banc n'atteint un vrai repertoire du moteur (`conftest.aucun_vrai_repertoire`).

Lot M-b2b : le menage efface pour de bon, et `lanceur.TEMPORAIRE_MOTEUR` vaut `/tmp`. La
garde remplace la constante pour toute la suite, arrete avant l'appel systeme ce qui vise
`/tmp/claude-<uid>`, `~/.claude`, `CLAUDE_CONFIG_DIR` ou `/srv/sophia`, et fait echouer le
banc, meme si le code teste a avale l'erreur. Ces bancs-ci essaient d'y aller : l'essai
est arrete avant de toucher quoi que ce soit.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import _VRAIS, RESUMER, VraiRepertoireAtteint

from sophia import lanceur, menage

CONFTEST = Path(__file__).resolve().parent / "conftest.py"
VRAI = Path(f"/tmp/claude-{os.geteuid()}")
ABSENT = (
    "absent-du-banc-mb2b"  # Meme la garde ouverte, il n'y aurait rien a cet endroit.
)


def test_la_constante_ne_designe_jamais_le_vrai_temporaire(aucun_vrai_repertoire):
    assert Path(aucun_vrai_repertoire.basetemp) in lanceur.TEMPORAIRE_MOTEUR.parents
    assert not lanceur.TEMPORAIRE_MOTEUR.exists()


@pytest.mark.parametrize("racine", _VRAIS)
@pytest.mark.parametrize(
    "geste",
    [
        os.listdir,
        os.scandir,
        os.unlink,
        os.rmdir,
        os.mkdir,
        lambda p: os.open(p, os.O_RDONLY),
        lambda p: Path(p).write_bytes(b""),
        lambda p: os.rename(p, f"{p}-bis"),
        lambda p: os.chmod(p, 0o700),
    ],
    ids=[
        "listdir",
        "scandir",
        "unlink",
        "rmdir",
        "mkdir",
        "os.open",
        "open",
        "rename",
        "chmod",
    ],
)
def test_un_geste_sur_un_vrai_repertoire_est_arrete(
    aucun_vrai_repertoire, geste, racine
):
    with pytest.raises(VraiRepertoireAtteint):
        geste(os.path.join(racine, ABSENT))
    assert len(aucun_vrai_repertoire.atteintes) == 1
    aucun_vrai_repertoire.atteintes.clear()


def test_un_retrait_relatif_a_un_descripteur_est_arrete(aucun_vrai_repertoire):
    """La voie du menage : `unlink(nom, dir_fd=...)`."""
    fd = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(VraiRepertoireAtteint):
            os.unlink(f"{VRAI.name}/{ABSENT}", dir_fd=fd)
    finally:
        os.close(fd)
    aucun_vrai_repertoire.atteintes.clear()


def test_le_menage_n_ouvre_pas_le_vrai_tmp(tmp_path, aucun_vrai_repertoire):
    """`/tmp` lui-meme, que d'autres bancs peuvent lire, est ferme au menage."""
    tmp_path.chmod(0o700)
    (tmp_path / "projects" / ABSENT).mkdir(parents=True, mode=0o700)
    with menage._ouvrir_lieux(tmp_path, ABSENT, Path("/tmp")) as lieux:
        lieux.fin = float("inf")
        with pytest.raises(VraiRepertoireAtteint):
            menage._effacer_temporaire(lieux, "x")
    aucun_vrai_repertoire.atteintes.clear()


OUBLIER = "from sophia.oubli import point_d_entree; point_d_entree()"
LIEUX = ["--config", "/x", "--execution", "/x"]


@pytest.mark.parametrize(
    "commande",
    [
        [sys.executable, "-c", "", *LIEUX],
        [sys.executable, "-c", OUBLIER, *LIEUX],
        [sys.executable, "-c", OUBLIER, "--config=/x", "--execution=/x"],
        [sys.executable, "-m", "sophia.oubli", *LIEUX],
        ["sophia-oublier", *LIEUX],
        [os.fsencode(x) for x in ("sophia-oublier", *LIEUX)],
        ["/bin/sh", "-c", "sophia-oublier --config /x --execution /x"],
        # Se faire passer pour `sophia-resumer`, ou pour une ouverture sans memoire.
        [sys.executable, "-c", f"{RESUMER}; {OUBLIER}", *LIEUX],
        [sys.executable, "-c", OUBLIER, *LIEUX, "-c", RESUMER],
        [sys.executable, "-c", OUBLIER, *LIEUX, "--resumeur", "/x"],
        ["sophia-oublier", "-c", RESUMER, *LIEUX],
        [sys.executable, "-c", OUBLIER, *LIEUX, "--sans-memoire"],
        [sys.executable, "-I", "-m", "sophia.oubli", *LIEUX],
        [sys.executable, "-m", "sophia.oubli", *LIEUX, "-m", "sophia.resumer"],
        ["sophia-oublier", "-I", "-m", "sophia.resumer", *LIEUX],
    ],
    ids=range(15),
)
def test_un_menage_en_sous_processus_est_arrete(aucun_vrai_repertoire, commande):
    """La constante n'y serait pas remplacee."""
    with pytest.raises(VraiRepertoireAtteint):
        subprocess.run(commande, check=False)
    assert len(aucun_vrai_repertoire.atteintes) == 1
    aucun_vrai_repertoire.atteintes.clear()


@pytest.mark.parametrize(
    "debut",
    [
        ["-c", RESUMER],
        ["-I", "-m", "sophia.resumer"],
        ["-s", "-P", "-m", "sophia.resumer"],
    ],
    ids=["code", "module isole", "module"],
)
def test_sophia_resumer_en_sous_processus_n_est_pas_un_menage(tmp_path, debut):
    """Il prend `--config` et `--execution`, et n'efface rien : arguments invalides, ici."""
    fini = subprocess.run(
        [sys.executable, *debut, *LIEUX],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (fini.returncode, fini.stdout) == (2, "")
    assert fini.stderr == "sophia-resumer : arguments invalides\n"


INTERNE = """
import os
import sys

sys.path.insert(0, {tests!r})
from conftest_du_depot import aucun_vrai_repertoire, garde_des_vrais_repertoires
"""
BANCS = f"""
import contextlib
import os


def test_qui_avale_l_erreur():
    with contextlib.suppress(OSError):
        os.listdir("{VRAI / ABSENT}")


def test_innocent(tmp_path):
    (tmp_path / "f").touch()
    os.unlink(tmp_path / "f")
"""


def test_un_banc_qui_avale_l_erreur_echoue_quand_meme(tmp_path):
    """Dans un pytest a part : le banc fautif, et lui seul, est en echec."""
    projet = tmp_path / "projet"
    projet.mkdir()
    # Sous un autre nom : `conftest` est deja celui du projet interne.
    (projet / "conftest_du_depot.py").write_text(CONFTEST.read_text())
    (projet / "conftest.py").write_text(INTERNE.format(tests=str(projet)))
    (projet / "test_interne.py").write_text(BANCS)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    fini = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        + ["--basetemp", str(tmp_path / "base"), str(projet)],
        cwd=projet,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert fini.returncode == 1, fini.stdout[-2000:]
    assert "2 passed, 1 error" in fini.stdout, fini.stdout[-2000:]
    assert "test_qui_avale_l_erreur" in fini.stdout
