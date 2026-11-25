"""Copie du paquet, pour un banc qui doit toucher aux prompts ou les lire a neuf.

Les prompts se chargent une seule fois par processus (`charger_agents`) et le depot ne
se modifie pas : ces bancs travaillent sur une copie, dans un sous-processus.
"""

import os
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


def creer_journal_prive(repertoire: Path) -> Path:
    """Le journal tel que root le laisse : `journal.jsonl` vide, 0600, au compte du banc.

    `ecrire` ne cree plus le fichier (pas d'O_CREAT) : un banc qui veut ecrire le
    pre-cree ici. L'attribut append-only (chattr +a) n'est pas pose : seul root le
    peut. `ecrire` et le crochet le relisent a chaque ecriture : un banc qui veut
    ecrire injecte `lire_attributs` (decision P1, registre V0-2a).
    """
    fichier = repertoire / "journal.jsonl"
    descripteur = os.open(fichier, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descripteur)
    return fichier


@pytest.fixture
def journal_prive():
    return creer_journal_prive


@pytest.fixture(autouse=True)
def locale_neutre(monkeypatch):
    """Le refus de locale (`_exiger_transmis_utf8`) juge `os.environ` du processus :
    sans ceci, un banc passe ou echoue selon la locale du poste ou de la CI (LC_TIME
    en fr_BE sans .UTF-8, par exemple). Le banc qui veut sa propre locale la pose
    apres, par `monkeypatch.setenv`, et gagne."""
    for nom in [n for n in os.environ if n.startswith("LC_")]:
        monkeypatch.delenv(nom)
    monkeypatch.delenv("LANGUAGE", raising=False)
    monkeypatch.setenv("LANG", "C.UTF-8")
