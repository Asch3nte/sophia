"""Config pytest du depot : seuls les tmp_path des bancs en echec restent sur disque.

Un pytest enfant lit le `pyproject.toml` racine (`-c`) sur un petit fichier de bancs
ecrit dans un dossier temporaire. `--basetemp` pointe sous le tmp_path du banc parent :
il ne change pas la politique de retention, qui s'applique a chaque fixture `tmp_path`
a la fin du banc, quel que soit le basetemp.
"""

import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent

BANCS_ENFANT = """
import os
from pathlib import Path


def _noter(nom, chemin):
    with open(os.environ["SOPHIA_NOTES"], "a") as f:
        f.write(f"{nom}={chemin}\\n")


def test_reussit(tmp_path):
    (tmp_path / "x").write_text("x")
    _noter("reussit", tmp_path)


def test_echoue(tmp_path):
    (tmp_path / "x").write_text("x")
    _noter("echoue", tmp_path)
    assert False
"""


def _passage_enfant(tmp_path, *supplements):
    dossier = tmp_path / "projet"
    dossier.mkdir()
    (dossier / "test_enfant.py").write_text(BANCS_ENFANT)
    notes = tmp_path / "notes.txt"
    env = {"PATH": "/usr/bin:/bin", "SOPHIA_NOTES": str(notes)}
    fini = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-c",
            str(RACINE / "pyproject.toml"),
            f"--rootdir={dossier}",
            f"--basetemp={tmp_path / 'base'}",
            *supplements,
            str(dossier / "test_enfant.py"),
        ],
        cwd=dossier,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    sortie = fini.stdout[-2000:] + fini.stderr[-1000:]
    assert "1 failed, 1 passed" in fini.stdout, sortie
    chemins = dict(ligne.split("=", 1) for ligne in notes.read_text().splitlines())
    return Path(chemins["reussit"]), Path(chemins["echoue"])


def test_config_banc_reussi_ne_laisse_pas_son_tmp_path(tmp_path):
    reussi, _ = _passage_enfant(tmp_path)
    assert not reussi.exists()


def test_config_banc_en_echec_garde_son_tmp_path(tmp_path):
    _, echoue = _passage_enfant(tmp_path)
    assert (echoue / "x").read_text() == "x"


def test_config_temoin_politique_all_garde_le_tmp_path_reussi(tmp_path):
    # Temoin : sans la politique du depot, le banc reussi laisse son repertoire. Prouve
    # que les deux bancs ci-dessus mordent (ils echoueraient si la config disparaissait).
    reussi, echoue = _passage_enfant(tmp_path, "-o", "tmp_path_retention_policy=all")
    assert reussi.exists()
    assert echoue.exists()
