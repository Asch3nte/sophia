"""Ce que toute la suite partage : la copie du paquet, le journal prive, la locale, la
remise des modes, et la garde qui interdit tout vrai repertoire du moteur (lot M-b2b).

La copie : pour un banc qui doit toucher aux prompts ou les lire a neuf.

Les prompts se chargent une seule fois par processus (`charger_agents`) et le depot ne
se modifie pas : ces bancs travaillent sur une copie, dans un sous-processus.
"""

import os
import pwd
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


# --- Aucun banc n'atteint un vrai repertoire du moteur (lot M-b2b) -------------------------
#
# Le menage (`sophia.menage`) efface pour de bon. `lanceur.TEMPORAIRE_MOTEUR` vaut `/tmp` :
# un banc qui passe par `lanceur.executer` ou `sophia-oublier --config --execution`
# atteindrait `/tmp/claude-<uid>`, ou vit le moteur de la personne. Deux protections,
# pour TOUTE la suite : la constante est remplacee, et un crochet d'audit de l'interpreteur
# arrete l'appel systeme, puis fait echouer le banc, meme si le code teste a avale l'erreur.

DEPOT = Path(__file__).resolve().parents[1]
# Pris au chargement : un banc remplace `os.readlink`, `HOME` ou l'environnement.
_readlink = os.readlink
_VRAIS = tuple(
    dict.fromkeys(
        os.path.abspath(chemin)
        for chemin in (
            f"/tmp/claude-{os.geteuid()}",
            Path(pwd.getpwuid(os.getuid()).pw_dir) / ".claude",
            os.environ.get("CLAUDE_CONFIG_DIR") or "/nonexistent",
            "/srv/sophia",  # La VM (`docs/EXPLOITATION.md`).
        )
    )
)
_RETRAITS = ("os.remove", "os.rmdir")
# Evenement d'audit -> rangs du chemin et de son `dir_fd` (documentation de Python).
_CHEMINS = {
    "open": ((0, None),),
    "os.remove": ((0, 1),),
    "os.rmdir": ((0, 1),),
    "os.rename": ((0, 2), (1, 3)),
    "os.link": ((0, 2), (1, 3)),
    "os.symlink": ((1, 2),),
    "os.mkdir": ((0, 2),),
    "os.chmod": ((0, 2),),
    "os.truncate": ((0, None),),
    "os.utime": ((0, 3),),
    "os.listdir": ((0, None),),
    "os.scandir": ((0, None),),
}


# Le seul sous-processus admis avec `--config` et `--execution` : `sophia-resumer`, qui prend
# ces options et n'efface rien, sous les trois formes ou `test_resumer.py` le lance.
# Comparees en entier, a leur place : tout autre code, ou ce texte ailleurs, reste refuse.
RESUMER = "from sophia.resumer import point_d_entree; point_d_entree()"
_RESUMEURS = tuple(
    [sys.executable, *debut]
    for debut in (
        ("-c", RESUMER),
        ("-I", "-m", "sophia.resumer"),
        ("-s", "-P", "-m", "sophia.resumer"),
    )
)


def _menage_a_part(recus) -> bool:
    """Vrai si la commande `recus` peut lancer un menage dans un autre processus."""
    if not isinstance(recus, (list, tuple)):
        recus = [recus]
    textes = [os.fsdecode(x) for x in recus]
    if any(textes[: len(debut)] == debut for debut in _RESUMEURS):
        return False
    # Une commande de shell tient en un argument ; `--option=valeur` vaut `--option valeur`.
    options = {mot.partition("=")[0] for texte in textes for mot in texte.split()}
    return {"--config", "--execution"} <= options


class VraiRepertoireAtteint(PermissionError):
    """Un banc allait toucher un vrai repertoire : arrete avant l'appel systeme."""


def _sous(chemin: str, racines) -> bool:
    return any(chemin == r or chemin.startswith(r + "/") for r in racines)


class Garde:
    """Le crochet d'audit. `admis` : ce que la suite possede, meme sous un vrai
    repertoire (`--basetemp` dans le scratchpad d'une session, copie du depot)."""

    def __init__(self, basetemp: Path):
        self.basetemp = os.path.abspath(basetemp)
        self.admis = (self.basetemp, str(DEPOT), sys.prefix, sys.base_prefix)
        self.active = True
        self.atteintes: list[str] = []

    @staticmethod
    def _absolu(chemin, dir_fd) -> str | None:
        """`None` : relatif a un descripteur que l'evenement ne donne pas, ou ferme."""
        try:
            if type(chemin) is int:
                return _readlink(f"/proc/self/fd/{chemin}")
            chemin = os.fsdecode(chemin)
            if not os.path.isabs(chemin):
                if type(dir_fd) is not int or dir_fd < 0:
                    return None
                chemin = os.path.join(_readlink(f"/proc/self/fd/{dir_fd}"), chemin)
        except OSError, TypeError, ValueError:
            return None
        return os.path.normpath(chemin)

    @staticmethod
    def _par_le_menage() -> bool:
        cadre = sys._getframe(2)
        while cadre is not None:
            if cadre.f_globals.get("__name__") == "sophia.menage":
                return True
            cadre = cadre.f_back
        return False

    def __call__(self, evenement: str, arguments: tuple) -> None:
        if not self.active:
            return
        if evenement == "subprocess.Popen":
            if _menage_a_part(arguments[1]):
                # Aucune fixture n'y remplace la constante : effacerait sous `/tmp`.
                self._arreter(evenement, "menage dans un sous-processus")
            return
        for rang, rang_fd in _CHEMINS.get(evenement, ()):
            dir_fd = None if rang_fd is None else arguments[rang_fd]
            chemin = self._absolu(arguments[rang], dir_fd)
            if chemin is None:
                continue
            if _sous(chemin, _VRAIS) and not _sous(chemin, self.admis):
                self._arreter(evenement, chemin)
            # Le menage, lui, n'a rien a ouvrir ni a retirer hors de la suite.
            repertoire = evenement == "open" and bool(
                (arguments[2] or 0) & os.O_DIRECTORY
            )
            if (
                (repertoire or evenement in _RETRAITS)
                and not _sous(chemin, (self.basetemp,))
                and self._par_le_menage()
            ):
                self._arreter(evenement, chemin)

    def _arreter(self, evenement: str, chemin: str) -> None:
        self.atteintes.append(f"{evenement} {chemin}")
        raise VraiRepertoireAtteint(f"vrai repertoire : {evenement} {chemin}")


@pytest.fixture(scope="session")
def garde_des_vrais_repertoires(tmp_path_factory):
    garde = Garde(tmp_path_factory.getbasetemp())
    sys.addaudithook(garde)  # Ne se retire pas : `active` l'eteint.
    yield garde
    garde.active = False


@pytest.fixture(autouse=True)
def aucun_vrai_repertoire(garde_des_vrais_repertoires, monkeypatch):
    """`lanceur.TEMPORAIRE_MOTEUR` ne designe rien : un chemin absent du `basetemp`, commun a
    la suite, que personne ne cree. Un banc qui en veut un vrai pose le sien ensuite."""
    from sophia import lanceur

    garde = garde_des_vrais_repertoires
    monkeypatch.setattr(
        lanceur, "TEMPORAIRE_MOTEUR", Path(garde.basetemp) / "temporaire-du-moteur"
    )
    garde.atteintes.clear()
    yield garde
    atteintes, garde.atteintes = garde.atteintes, []
    assert not atteintes, f"vrai repertoire atteint : {atteintes}"
