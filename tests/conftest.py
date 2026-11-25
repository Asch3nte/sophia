"""Copie du paquet, pour un banc qui doit toucher aux prompts ou les lire a neuf.

Les prompts se chargent une seule fois par processus (`charger_agents`) et le depot ne
se modifie pas : ces bancs travaillent sur une copie, dans un sous-processus.
"""

import os
import shutil
import stat
import subprocess
import sys
import warnings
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


def rouvrir_arbre(racine: Path, base: Path | None = None) -> None:
    """Remet 0700 sur chaque repertoire de l'arbre, de haut en bas, sans suivre les
    liens : un `rm -rf` ne vide pas un repertoire en 0500 ou 0300, et l'arbre
    resterait sous /tmp/pytest-of-<usager> (fuite d'inodes).

    Un sous-arbre qu'on ne peut pas juger (lstat), rouvrir (chmod) ou lister
    (scandir) donne un avertissement et n'est pas descendu : jamais un saut muet.
    Un chemin qui n'est pas un repertoire ou qui est un lien est ignore, sans bruit
    (c'est le cas normal d'un fichier)."""
    base = racine if base is None else base
    try:
        mode = os.lstat(racine).st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            return
        racine.chmod(0o700)
        enfants = list(os.scandir(racine))
    except OSError as erreur:
        # Un arbre non rouvert fuit des inodes sous /tmp : on le dit au lieu de le taire.
        warnings.warn(
            f"rouvrir_arbre : arbre non rouvert ({type(erreur).__name__}) : "
            f"./{racine.relative_to(base)}",
            stacklevel=2,
        )
        return
    for enfant in enfants:
        rouvrir_arbre(Path(enfant.path), base)


@pytest.fixture(autouse=True)
def arbres_temporaires_rouverts(request):
    """Filet de teardown commun : un banc qui pose un `chmod` restrictif sur un
    repertoire de `tmp_path` le laisse sinon ainsi quand son assertion echoue avant
    la remise du mode. Ne cree rien pour un banc qui n'utilise pas `tmp_path`."""
    if "tmp_path" not in request.fixturenames:
        yield
        return
    racine = request.getfixturevalue("tmp_path")
    yield
    rouvrir_arbre(racine)
