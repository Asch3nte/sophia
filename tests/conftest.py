"""Copie du paquet, pour un banc qui doit toucher aux prompts ou les lire a neuf.

Les prompts se chargent une seule fois par processus (`charger_agents`) et le depot ne
se modifie pas : ces bancs travaillent sur une copie, dans un sous-processus.
"""

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "sophia"
DELAI_COPIE = 30.0
GARDE = """
import sys
import sophia
assert sophia.__file__.startswith(sys.argv[1]), sophia.__file__
"""


@dataclass
class Copie:
    racine: Path
    prompts: Path

    def lancer(self, code: str, *args, chemin: str = "/nonexistent"):
        """Execute `code` avec la copie sur le chemin d'import, jamais celle du depot."""
        return subprocess.run(
            [sys.executable, "-c", GARDE + code, str(self.racine), *map(str, args)],
            env={
                "PATH": chemin,
                "HOME": str(self.racine.parent),
                "PYTHONPATH": str(self.racine / "src"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "LANG": "C.UTF-8",
            },
            cwd=self.racine.parent,
            check=False,
            capture_output=True,
            text=True,
            timeout=DELAI_COPIE,
        )


@pytest.fixture
def copie(tmp_path):
    racine = tmp_path / "copie"
    shutil.copytree(
        SRC,
        racine / "src" / "sophia",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return Copie(racine, racine / "src" / "sophia" / "prompts")
