"""Executeur de l'espace (contrat P1, §3, §4 et §5 n° 11 a 28 ; format : protocole v1 ;
correctifs H1 a H6, H8, H11, U2 a U4, U7 et W1 du registre sophia-agir).

L'executeur tourne en sous-processus et se joint par sa socket, jamais par import (seule
la constante `REPONSE_MAX` est importee). Sans
conteneur : racines temporaires neuves, HOME factice, `--processus 0` (RLIMIT_NPROC compte
tout l'uid, il ferait echouer chaque commande ici). RLIMIT_NPROC n'est donc pas couvert.

Aucun processus ne survit a un banc : l'environnement de l'executeur porte une marque
unique, heritee par tout ce qu'il lance, et le demontage tue par PID ce qui la porte. Si
pytest meurt sans demontage, PR_SET_PDEATHSIG emporte l'executeur.

Aucun plafond n'est une option de l'executeur. Les vrais seuils sont atteints par des
fichiers creux quand c'est possible ; sinon `AMORCE` remplace la constante du module avant
`main`, et `test_les_plafonds_sont_ceux_du_contrat` garde la vraie valeur. Les pannes
(disque plein, erreur imprevue) s'injectent de la meme facon, tant qu'un temoin existe.

Non couvert ici : un PID recycle entre la lecture de `/proc` et le signal, et l'instant
qui reste entre le dernier controle d'un fichier et son remplacement (residu declare).
"""

import base64
import contextlib
import json
import os
import random
import re
import resource
import secrets
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sophia.espace_interne import REPONSE_MAX

MODULE = Path(__file__).resolve().parents[1] / "src" / "sophia" / "espace_interne.py"
KIO = 1024
MIO = 1024 * KIO
# Large : un poste charge ne doit pas faire rougir. Rien n'attend ce delai au vert.
DELAI = 60.0
MARQUE = "SOPHIA_BANC_ESPACE"
CHEMIN_SYSTEME = "/usr/local/bin:/usr/bin:/bin"

AMORCE = """
import ctypes, importlib.util, json, os, sys
consigne = json.loads(sys.argv[1])
libc = ctypes.CDLL(None)
libc.prctl(1, 9)  # PR_SET_PDEATHSIG, SIGKILL
if os.getppid() != consigne["parent"]:
    sys.exit(3)
if consigne["adoptant"]:
    libc.prctl(36, 1)  # PR_SET_CHILD_SUBREAPER : recoit les orphelins, comme PID 1
if consigne["ecoute"] is not None:
    os.dup2(consigne["ecoute"], 3)
spec = importlib.util.spec_from_file_location("espace_interne", consigne["module"])
module = importlib.util.module_from_spec(spec)
sys.modules["espace_interne"] = module
spec.loader.exec_module(module)
for nom, valeur in consigne["reglages"].items():
    assert hasattr(module, nom), nom
    setattr(module, nom, valeur)
exec(consigne["injection"], {"temoin": consigne["temoin"], "zone": consigne["zone"]})
sys.exit(module.main(sys.argv[2:]))
"""

# Le disque de `zone` est plein tant que `temoin` existe : la moitie passe, puis ENOSPC.
DISQUE_PLEIN = """
import errno, os
vrai_write, vrai_mkdir = os.write, os.mkdir
def plein(chemin):
    return os.path.exists(temoin) and str(chemin).startswith(zone)
def write(descripteur, octets):
    if plein(os.readlink(f"/proc/self/fd/{descripteur}")):
        vrai_write(descripteur, bytes(octets)[: len(octets) // 2])
        raise OSError(errno.ENOSPC, "No space left on device")
    return vrai_write(descripteur, octets)
def mkdir(chemin, *args, **options):
    if plein(chemin):
        raise OSError(errno.ENOSPC, "No space left on device", str(chemin))
    return vrai_mkdir(chemin, *args, **options)
os.write, os.mkdir = write, mkdir
"""

# Un disque vraiment plein tant que `temoin` existe : rien ne s'y cree ni ne s'y allonge,
# mais ce qui est deja ecrit se reecrit en place.
DISQUE_SATURE = """
import errno, os
vrais = os.open, os.write, os.pwrite, os.mkdir
def plein(chemin):
    return os.path.exists(temoin) and str(chemin).startswith(zone)
def refuser():
    raise OSError(errno.ENOSPC, "No space left on device")
def ouvrir(chemin, options, mode=0o777, *, dir_fd=None):
    ici = "" if dir_fd is None else os.readlink(f"/proc/self/fd/{dir_fd}")
    if options & os.O_CREAT and plein(os.path.join(ici, chemin)):
        refuser()
    return vrais[0](chemin, options, mode, dir_fd=dir_fd)
def write(descripteur, octets):
    if plein(os.readlink(f"/proc/self/fd/{descripteur}")):
        refuser()
    return vrais[1](descripteur, octets)
def pwrite(descripteur, octets, place):
    fin = place + len(octets)
    if plein(os.readlink(f"/proc/self/fd/{descripteur}")) and (
        fin > os.fstat(descripteur).st_size
    ):
        refuser()
    return vrais[2](descripteur, octets, place)
def mkdir(chemin, *args, **options):
    if plein(chemin):
        refuser()
    return vrais[3](chemin, *args, **options)
os.open, os.write, os.pwrite, os.mkdir = ouvrir, write, pwrite, mkdir
"""

# La reecriture d'un etat echoue tant que `temoin` existe, qui recoit une ligne par refus.
REECRITURE_EN_PANNE = """
import errno, os
vrai_pwrite = os.pwrite
def pwrite(descripteur, octets, place):
    if os.path.exists(temoin):
        with open(temoin, "a") as f:
            f.write("refus\\n")
        raise OSError(errno.EIO, "Input/output error")
    return vrai_pwrite(descripteur, octets, place)
os.pwrite = pwrite
"""

FSYNC_EN_PANNE = """
import errno, os, stat
vrai_fsync = os.fsync
def fsync(descripteur):
    if os.path.exists(temoin) and stat.S_ISREG(os.fstat(descripteur).st_mode):
        raise OSError(errno.EIO, "Input/output error")
    return vrai_fsync(descripteur)
os.fsync = fsync
"""

ERREUR_IMPREVUE = """
import os
vrai_realpath = os.path.realpath
def realpath(chemin, *args, **options):
    if os.path.exists(temoin):
        raise ZeroDivisionError("panne du banc")
    return vrai_realpath(chemin, *args, **options)
os.path.realpath = realpath
"""

AUCUN_FIL = """
import os, threading
vrai_start = threading.Thread.start
def start(fil):
    if os.path.exists(temoin):
        raise RuntimeError("can't start new thread")
    return vrai_start(fil)
threading.Thread.start = start
"""

# Un script ajoute une ligne a `zone` (un fichier) juste avant que l'ecriture soit posee,
# tant que `temoin` contient des modes, un par ligne : chaque passage en consomme un.
INTRUS = """
import os, stat
vrai_fsync = os.fsync
def fsync(descripteur):
    vrai_fsync(descripteur)
    if not stat.S_ISREG(os.fstat(descripteur).st_mode) or not os.path.exists(temoin):
        return
    # Seul le provisoire du fichier vise compte, pas la copie gardee dans `versions`.
    if os.path.dirname(os.readlink(f"/proc/self/fd/{descripteur}")) != (
        os.path.dirname(zone)
    ):
        return
    with open(temoin) as f:
        modes = f.read().split()
    if not modes:
        return
    with open(temoin, "w") as f:
        f.write(" ".join(modes[1:]))
    if modes[0] == "ajout":
        with open(zone, "ab") as f:
            f.write(b"ligne %d\\n" % len(modes))
        return
    avant = os.stat(zone)
    if modes[0] == "ajout-date":
        with open(zone, "ab") as f:
            f.write(b"ligne 1\\n")
        os.utime(zone, ns=(avant.st_atime_ns, avant.st_mtime_ns))
        return
    with open(zone, "rb") as f:
        contenu = f.read().replace(b"depart", b"DEPART")
    if modes[0] == "sur-place":
        with open(zone, "r+b") as f:
            f.write(contenu)
        return
    assert modes[0] == "echange"
    with open(zone + ".neuf", "wb") as f:
        f.write(contenu)
    os.utime(zone + ".neuf", ns=(avant.st_atime_ns, avant.st_mtime_ns))
    os.rename(zone + ".neuf", zone)
os.fsync = fsync
"""

# Un script allonge `zone` d'un Mio a chaque lecture (12 fois au plus) ; `temoin` recoit
# la taille de chaque copie finie, une par ligne.
CROISSANCE = """
import os
vrai_pread, vrai_fsync, ajouts = os.pread, os.fsync, iter(range(12))
def pread(descripteur, taille, place):
    lu = vrai_pread(descripteur, taille, place)
    if os.readlink(f"/proc/self/fd/{descripteur}") == zone and next(ajouts, None):
        with open(zone, "ab") as f:
            f.write(bytes(1024 * 1024))
    return lu
def fsync(descripteur):
    vrai_fsync(descripteur)
    if "/versions/" in os.readlink(f"/proc/self/fd/{descripteur}"):
        with open(temoin, "a") as f:
            f.write(f"{os.fstat(descripteur).st_size}\\n")
os.pread, os.fsync = pread, fsync
"""

SOURD_A_SIGTERM = """
import signal
vrai_signal = signal.signal
def poser(numero, conduite):
    return vrai_signal(numero, signal.SIG_IGN if numero == signal.SIGTERM else conduite)
signal.signal = poser
"""

CHAMPS_TRAVAIL = {
    *("id", "etat", "code", "motif", "duree_ms", "taille", "sortie", "commande"),
    *("perdu", "ouverte", "restants"),
}
CHAMPS_TEXTE = {
    *("type", "texte", "debut", "fin", "reste", "pages", "illisibles", "fins", "bom")
}
# Les seuls identifiants que l'executeur emet (protocole).
FORME_ID = re.compile(r"\d{8}t\d{6}-\d{6}")
CHAMPS_REPONSE = {
    "executer": {"travail", "debut", "fin", "omis"},
    "ecrire": {"taille", "version", "sans_version"},
    "remplacer": {"remplacements", "version", "sans_version"},
}
DEFAUTS = {
    "suivre": {"attente": 0, "arreter": False},
    "lire": {"debut": 1, "lignes": 2000},
    "remplacer": {"tout": False},
}


def attendre(condition, quoi: str, delai: float = DELAI):
    echeance = time.monotonic() + delai
    while not (resultat := condition()):
        assert time.monotonic() < echeance, f"jamais vu : {quoi}"
        time.sleep(0.02)
    return resultat


def vivant(pid: int) -> bool:
    try:
        contenu = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return False
    return contenu[contenu.rindex(b")") + 2 :].split()[0] not in (b"Z", b"X")


def pere(pid: int) -> int | None:
    try:
        contenu = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return None
    return int(contenu[contenu.rindex(b")") + 2 :].split()[1])


def pids() -> list[int]:
    return [int(nom) for nom in os.listdir("/proc") if nom.isdigit()]


def verifier_travail(travail: dict) -> None:
    assert travail.keys() == CHAMPS_TRAVAIL
    assert FORME_ID.fullmatch(travail["id"])
    assert travail["etat"] in ("en_cours", "fini", "arrete", "interrompu")
    assert travail["code"] is None or type(travail["code"]) is int
    assert travail["motif"] in (None, "sortie_trop_grande")
    assert type(travail["duree_ms"]) is int and travail["duree_ms"] >= 0
    assert type(travail["taille"]) is int and travail["taille"] >= 0
    assert travail["sortie"].startswith("/")
    assert len(travail["commande"]) <= 200
    assert type(travail["perdu"]) is int and travail["perdu"] >= 0
    assert type(travail["ouverte"]) is bool
    assert type(travail["restants"]) is int and travail["restants"] >= 0
    if travail["etat"] == "en_cours":
        assert (travail["ouverte"], travail["restants"]) == (False, 0)


def verifier_forme(op: str, champs: dict, reponse: dict) -> None:
    """Le client refuse toute reponse qui s'ecarte du protocole : champs exacts."""
    if reponse["ok"] is False:
        assert reponse.keys() == {"ok", "erreur", "detail"}
        assert type(reponse["detail"]) is str and len(reponse["detail"]) <= 500
        return
    assert reponse["ok"] is True
    recus = reponse.keys() - {"ok"}
    if op == "suivre":
        if champs.get("travail") == "tous":
            assert recus == {"redemarrage"} and reponse["redemarrage"] is True
            return
        if "travail" not in champs:
            assert recus == {"travaux"} and len(reponse["travaux"]) <= 20
            for travail in reponse["travaux"]:
                verifier_travail(travail)
            return
        assert recus == {"travail", "fin", "omis"}
        assert len(reponse["fin"]) <= 8000
        verifier_travail(reponse["travail"])
    elif op == "lire":
        if reponse["type"] == "images":
            assert recus == {"type", "images", "pages"}
        else:
            assert recus == CHAMPS_TEXTE
            assert len(reponse["texte"]) <= 40_000
            assert type(reponse["reste"]) is bool and type(reponse["bom"]) is bool
            assert type(reponse["illisibles"]) is int and reponse["illisibles"] >= 0
            assert reponse["fins"] in ("lf", "crlf", "melangees")
    else:
        assert recus == CHAMPS_REPONSE[op]
        if op == "executer":
            assert len(reponse["debut"]) <= 4000 and len(reponse["fin"]) <= 20_000
            assert type(reponse["omis"]) is int and reponse["omis"] >= 0
            verifier_travail(reponse["travail"])
        else:
            assert (reponse["version"] is None) != (reponse["sans_version"] is None)


class Banc:
    """Un executeur, ses racines, et tout ce qu'il a lance."""

    def __init__(self) -> None:
        # Court et hors de `tmp_path` : une adresse Unix tient en 107 octets.
        self.base = Path(tempfile.mkdtemp(prefix="sp1-", dir="/tmp"))
        self.prise = self.base / "s"
        self.travaux = self.base / "travaux"
        self.versions = self.base / "versions"
        self.dossier = self.base / "partage"
        self.temoin = self.base / "panne"
        self.outils = self.base / "bin"
        for repertoire in (self.dossier, self.outils, self.base / "maison"):
            repertoire.mkdir()
        self.marque = secrets.token_hex(16)
        self.processus: subprocess.Popen | None = None

    # -- Vie de l'executeur --

    def arguments(self) -> list[str]:
        return [
            *("--travaux", str(self.travaux), "--versions", str(self.versions)),
            *("--processus", "0"),
        ]

    def environnement(self, chemin: str = CHEMIN_SYSTEME, **autres) -> dict[str, str]:
        return {
            "PATH": chemin,
            "HOME": str(self.base / "maison"),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            MARQUE: self.marque,
            **autres,
        }

    def lancer(self, commande: list[str], **options) -> None:
        with open(self.base / "erreurs", "ab") as erreurs:
            self.processus = subprocess.Popen(
                commande,
                stdin=subprocess.DEVNULL,
                stdout=erreurs,
                stderr=erreurs,
                cwd=self.base,
                **options,
            )

    def demarrer(
        self,
        injection: str = "",
        zone: Path | None = None,
        chemin: str = CHEMIN_SYSTEME,
        adoptant: bool = False,
        ecoute: socket.socket | None = None,
        **reglages,
    ) -> Banc:
        assert self.processus is None
        consigne = {
            "parent": os.getpid(),
            "adoptant": adoptant,
            "ecoute": None if ecoute is None else ecoute.fileno(),
            "module": str(MODULE),
            "reglages": reglages,
            "injection": injection,
            "temoin": str(self.temoin),
            "zone": str(zone),
        }
        amorce = [sys.executable, "-c", AMORCE, json.dumps(consigne)]
        if ecoute is None:
            prise = ["--prise", str(self.prise)]
            env, garder = self.environnement(chemin), ()
        else:
            prise = []
            env = self.environnement(chemin, LISTEN_FDS="1")
            garder = (ecoute.fileno(),)
        self.lancer([*amorce, *prise, *self.arguments()], env=env, pass_fds=garder)
        self.attendre_pret()
        return self

    def attendre_pret(self) -> None:
        def accueilli():
            assert self.processus.poll() is None, self.erreurs()
            # Reset : la prise d'un executeur tue, qu'un de ses fils tenait encore.
            with contextlib.suppress(FileNotFoundError, ConnectionError):
                self.connecter()[0].close()
                return True

        attendre(accueilli, "l'accueil de l'executeur")

    def erreurs(self) -> str:
        return (self.base / "erreurs").read_text(errors="replace")

    def fils(self) -> int:
        """PID du processus qui sert : l'enfant du premier."""
        enfants = [pid for pid in pids() if pere(pid) == self.processus.pid]
        assert len(enfants) == 1, enfants
        return enfants[0]

    def attendre_sortie(self) -> int:
        code = self.processus.wait(DELAI)
        self.processus = None
        return code

    def mourir(self) -> None:
        """Mort brutale : ni le pere ni le fils n'ont le temps d'ecrire quoi que ce soit."""
        fils = self.fils()
        os.kill(fils, signal.SIGKILL)
        self.processus.kill()
        self.attendre_sortie()
        attendre(lambda: not vivant(fils), "la mort du fils")

    def marques(self) -> list[int]:
        trouves = []
        cherche = f"{MARQUE}={self.marque}".encode()
        for pid in pids():
            with contextlib.suppress(OSError):
                if cherche in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                    trouves.append(pid)
        return trouves

    def nettoyer(self) -> None:
        cherche = f"{MARQUE}={self.marque}".encode()

        def plus_rien() -> bool:
            for pid in self.marques():
                with contextlib.suppress(OSError):
                    # Le pidfd fige le processus ; la marque relue ensuite est la sienne.
                    descripteur = os.pidfd_open(pid)
                    try:
                        if cherche in Path(f"/proc/{pid}/environ").read_bytes():
                            signal.pidfd_send_signal(descripteur, signal.SIGKILL)
                    finally:
                        os.close(descripteur)
            if self.processus is not None:
                self.processus.poll()
            return not self.marques()

        try:
            attendre(plus_rien, "la mort de tous les processus du banc")
        finally:
            if self.processus is not None:
                self.processus.kill()
                self.processus.wait(DELAI)
            shutil.rmtree(self.base, ignore_errors=True)

    # -- Client --

    def connecter(self) -> tuple[socket.socket, bytes]:
        """Connexion et premiere ligne recue (accueil ou refus)."""
        connexion = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connexion.settimeout(DELAI)
            connexion.connect(str(self.prise))
            ligne = b""
            while not ligne.endswith(b"\n"):
                octet = connexion.recv(1)
                assert octet, "ferme sans accueil"
                ligne += octet
        except BaseException:
            connexion.close()
            raise
        return connexion, ligne

    def envoyer(self, ligne: bytes) -> bytes:
        """Tout ce que l'executeur repond a `ligne`, jusqu'a ce qu'il ferme."""
        connexion, accueil = self.connecter()
        with connexion:
            assert accueil == b'{"v":1}\n'
            connexion.sendall(ligne)
            morceaux = []
            while morceau := connexion.recv(MIO):
                morceaux.append(morceau)
        return b"".join(morceaux)

    def brut(self, ligne: bytes) -> dict:
        recu = self.envoyer(ligne)
        assert recu.count(b"\n") == 1 and recu.endswith(b"\n"), recu[:200]
        assert len(recu) - 1 <= REPONSE_MAX
        return json.loads(recu)

    def requete(self, op: str, **champs) -> dict:
        if op == "executer":
            champs = {"dossier": str(self.dossier), "attente": 50, **champs}
        champs = {**DEFAUTS.get(op, {}), **champs}
        champs = {k: str(v) if isinstance(v, Path) else v for k, v in champs.items()}
        ligne = json.dumps({"op": op, **champs}, ensure_ascii=False)
        reponse = self.brut(ligne.encode() + b"\n")
        verifier_forme(op, champs, reponse)
        return reponse

    def appeler(self, op: str, **champs) -> dict:
        reponse = self.requete(op, **champs)
        assert reponse["ok"], reponse
        return reponse

    def refus(self, op: str, **champs) -> str:
        reponse = self.requete(op, **champs)
        assert not reponse["ok"], reponse
        return reponse["erreur"]

    def executer(self, commande: str, **champs) -> dict:
        return self.appeler("executer", commande=commande, **champs)

    def suivre(self, travail: str, **champs) -> dict:
        return self.appeler("suivre", travail=travail, **champs)

    def fichier(self, nom: str, contenu: bytes = b"") -> Path:
        chemin = self.dossier / nom
        chemin.write_bytes(contenu)
        return chemin

    def contenu_dossier(self) -> list[str]:
        return sorted(p.name for p in self.dossier.iterdir())

    def versions_de(self, chemin: Path) -> list[Path]:
        repertoire = Path(f"{self.versions}{os.path.realpath(chemin)}")
        return sorted(repertoire.iterdir()) if repertoire.is_dir() else []


@pytest.fixture
def arret():
    """Banc non demarre, demonte quoi qu'il arrive."""
    banc = Banc()
    try:
        yield banc
    finally:
        banc.nettoyer()


@pytest.fixture
def banc(arret):
    return arret.demarrer()


@pytest.fixture(scope="module")
def commun():
    """Executeur partage par les bancs qui ne laissent aucun etat (refus, lectures)."""
    banc = Banc()
    try:
        yield banc.demarrer()
    finally:
        banc.nettoyer()


def jusqu_a(temoin: Path) -> str:
    """Commande qui dure jusqu'a ce que le banc cree `temoin` ; 120 s au pire."""
    return (
        f"for _ in $(seq 2400); do [ -e '{temoin}' ] && break; sleep 0.05; done; "
        f"[ -e '{temoin}' ]"
    )


# --- Plafonds reels, demarrage, processus -------------------------------------------


def test_les_plafonds_sont_ceux_du_contrat():
    """Seul banc qui lit le module : les autres remplacent certaines de ces valeurs."""
    code = (
        "import importlib.util, json, sys\n"
        "s = importlib.util.spec_from_file_location('e', sys.argv[1])\n"
        "e = importlib.util.module_from_spec(s); s.loader.exec_module(e)\n"
        "print(json.dumps([e.SORTIE_MAX, e.TRAVAUX_GARDES, e.TRAVAUX_OCTETS,"
        " e.VERSIONS_OCTETS, e.PROCESSUS_MAX, e.DELAI_FICHIER < 60]))"
    )
    lu = subprocess.run(
        [sys.executable, "-B", "-c", code, str(MODULE)],
        capture_output=True,
        check=True,
        timeout=DELAI,
    )
    assert json.loads(lu.stdout) == [200 * MIO, 200, 1024 * MIO, 1024 * MIO, 300, True]


def test_le_fichier_seul_suffit_sans_le_paquet(arret):
    """Il est copie tel quel dans le conteneur : `-I` retire le depot et le venv."""
    copie = shutil.copy(MODULE, arret.base / "executeur.py")
    arret.lancer(
        [
            *(sys.executable, "-I", "-S", copie, "--prise", str(arret.prise)),
            *arret.arguments(),
        ],
        env=arret.environnement(),
    )
    arret.attendre_pret()
    assert arret.executer("echo bonjour")["debut"] == "bonjour\n"


def test_sans_prise_ni_descripteur_il_refuse_de_demarrer(arret):
    arret.lancer(
        [sys.executable, str(MODULE), *arret.arguments()], env=arret.environnement()
    )
    assert arret.attendre_sortie() != 0


def test_le_descripteur_3_sert_et_n_est_pas_herite_par_un_travail(arret):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as ecoute:
        ecoute.bind(str(arret.prise))
        ecoute.listen(16)
        arret.demarrer(ecoute=ecoute)
    vus = arret.executer("readlink /proc/$$/fd/*; echo fin")["debut"]
    assert vus.endswith("fin\n") and "/dev/null" in vus
    assert "socket:" not in vus


def test_sigterm_au_premier_processus_arrete_tout_et_interrompt_les_travaux(banc):
    travail = banc.executer("echo avant; sleep 100", attente=0)["travail"]
    attendre(lambda: banc.suivre(travail["id"])["fin"] == "avant\n", "la sortie")
    banc.processus.terminate()
    assert banc.attendre_sortie() == 0
    attendre(lambda: not banc.marques(), "la fin du travail")
    relu = banc.demarrer().suivre(travail["id"])
    assert (relu["travail"]["etat"], relu["fin"]) == ("interrompu", "avant\n")


def test_si_le_fils_meurt_le_pere_sort(banc):
    os.kill(banc.fils(), signal.SIGKILL)
    assert banc.attendre_sortie() != 0


def test_le_premier_processus_recolte_les_orphelins(arret):
    """Comme sous PID 1 : l'amorce en fait l'adoptant des orphelins de ses descendants."""
    arret.demarrer(adoptant=True)
    libre = arret.base / "libre"
    sortie = arret.executer(f"({jusqu_a(libre)}) >/dev/null & echo $!")["debut"]
    orphelin = int(sortie)
    attendre(lambda: pere(orphelin) == arret.processus.pid, "l'adoption")
    libre.touch()
    # Non recolte, il resterait un zombie, donc une entree de /proc.
    attendre(lambda: not Path(f"/proc/{orphelin}").exists(), "la recolte")


# --- Protocole et refus -------------------------------------------------------------


def test_un_refus_de_requete_illisible_laisse_l_executeur_servir(commun):
    for ligne in (b"\n", b"pas du json\n", b"[]\n", b"null\n", b"\xff\xfe\n", b"{}\n"):
        reponse = commun.brut(ligne)
        assert (reponse["ok"], reponse["erreur"]) == (False, "argument_invalide"), ligne
    profonde = b"[" * 200_000 + b"\n"
    assert commun.brut(profonde)["erreur"] == "argument_invalide"
    assert commun.executer("echo la")["debut"] == "la\n"


LIRE = b'"op":"lire","chemin":"/etc/hostname","debut":1,'


@pytest.mark.parametrize(
    "ligne",
    [
        b'{"op":"detruire"}',
        b'{"op":["lire"]}',
        b"{" + LIRE + b'"lignes":1,"autre":1}',
        b"{" + LIRE + b'"lignes":1,"lignes":1}',
        b"{" + LIRE + b'"lignes":1.0}',
        b"{" + LIRE + b'"lignes":1e2}',
        b"{" + LIRE + b'"lignes":NaN}',
        b"{" + LIRE + b'"lignes":true}',
        b"{" + LIRE + b'"lignes":"1"}',
        b"{" + LIRE + b'"lignes":null}',
        b"{" + LIRE + b'"lignes":1,"pages":null}',
        b"{" + LIRE[:-1] + b"}",
        b'{"op":"suivre","attente":0,"arreter":0}',
        b'{"op":"suivre","travail":null,"attente":0,"arreter":false}',
        b'{"op":"ecrire","chemin":"/nonexistent/x","contenu":"\\ud800"}',
    ],
)
def test_champ_inconnu_absent_double_ou_mal_type(commun, ligne):
    assert commun.brut(ligne + b"\n")["erreur"] == "argument_invalide"


@pytest.mark.parametrize(
    ("op", "champs"),
    [
        ("executer", {"commande": ""}),
        ("executer", {"commande": ":" + " " * 32_768}),
        # 32 768 caracteres, mais un octet de trop pour un argument Linux.
        ("executer", {"commande": "\U0001f600" * 32_768}),
        ("executer", {"commande": "echo a\0b"}),
        ("executer", {"commande": "true", "attente": -1}),
        ("executer", {"commande": "true", "attente": 111}),
        ("executer", {"commande": "true", "dossier": "tmp"}),
        ("executer", {"commande": "true", "dossier": "/tmp\0"}),
        ("suivre", {"arreter": True}),
        ("suivre", {"travail": "tous"}),
        ("suivre", {"travail": ""}),
        ("suivre", {"travail": "../travaux"}),
        ("suivre", {"travail": "A"}),
        ("suivre", {"travail": "a" * 65}),
        ("suivre", {"travail": "a", "attente": 111}),
        ("lire", {"chemin": "etc/hostname"}),
        ("lire", {"chemin": ""}),
        ("lire", {"chemin": "/etc/host\0name"}),
        ("lire", {"chemin": "/" + "a/" * 2048}),
        ("lire", {"chemin": "/etc/hostname", "debut": 0}),
        ("lire", {"chemin": "/etc/hostname", "lignes": 0}),
        ("lire", {"chemin": "/etc/hostname", "lignes": 2001}),
        ("ecrire", {"chemin": "relatif", "contenu": ""}),
        ("remplacer", {"chemin": "/etc/hostname", "ancien": "", "nouveau": "a"}),
    ],
)
def test_valeur_hors_bornes(commun, op, champs):
    assert commun.refus(op, **champs) == "argument_invalide"


@pytest.mark.parametrize(
    "pages", ["", "0", "0-1", "3-1", "1-4", "-1", "1-", "a", "1,2", "1 ", "\u0661"]
)
def test_intervalle_de_pages_invalide(commun, pages):
    chemin = commun.fichier("p.pdf", pdf(4))
    assert commun.refus("lire", chemin=chemin, pages=pages) == "argument_invalide"


@pytest.mark.parametrize(
    "commande", ["#" + "x" * 32_767, "#" + "\U0001f600" * 32_767], ids=["ascii", "utf8"]
)
def test_la_plus_longue_commande_passe(commun, commande):
    travail = commun.executer(commande)["travail"]
    assert (travail["etat"], travail["code"]) == ("fini", 0)
    assert travail["commande"] == commande[:200]


def test_une_requete_coupee_avant_sa_fin_de_ligne_n_est_jamais_executee(banc):
    trace = banc.dossier / "trace"
    champs = {"commande": f"touch {trace}", "dossier": "/tmp", "attente": 0}
    entiere = json.dumps({"op": "executer", **champs}).encode()
    for envoi in (entiere, entiere[:-1], b""):
        connexion, _ = banc.connecter()
        with connexion:
            connexion.sendall(envoi)
            connexion.shutdown(socket.SHUT_WR)
            # La fermeture par l'executeur dit qu'il a tranche.
            assert connexion.recv(100) == b""
    assert banc.appeler("suivre")["travaux"] == []
    assert not trace.exists()
    # Temoin : la meme ligne, terminee, agit.
    travail = banc.brut(entiere + b"\n")["travail"]["id"]
    banc.suivre(travail, attente=50)
    assert trace.exists()


def test_une_requete_de_plus_de_12_mio_n_est_pas_executee(banc):
    cible = banc.dossier / "x"
    debut = json.dumps({"op": "ecrire", "chemin": str(cible), "contenu": "a"}).encode()
    connexion, _ = banc.connecter()
    with connexion, contextlib.suppress(BrokenPipeError, ConnectionResetError):
        connexion.sendall(debut[:-1] + b" " * (12 * MIO) + b"}\n")
        connexion.recv(1000)
    assert banc.executer("echo la")["debut"] == "la\n"
    assert not cible.exists()


def test_seize_connexions_puis_occupe_a_la_place_de_l_accueil(banc):
    ouvertes = []
    try:
        # Celle de `attendre_pret` peut n'etre pas encore rendue.
        def seize():
            while len(ouvertes) < 16:
                connexion, ligne = banc.connecter()
                if ligne != b'{"v":1}\n':
                    connexion.close()
                    return False
                ouvertes.append(connexion)
            return True

        attendre(seize, "seize connexions accueillies")
        connexion, ligne = banc.connecter()
        with connexion:
            assert len(ligne) <= 4096
            refus = json.loads(ligne)
            assert refus.keys() == {"ok", "erreur", "detail"}
            assert (refus["ok"], refus["erreur"]) == (False, "occupe")
            assert connexion.recv(1) == b""
        ouvertes.pop().close()

        def accueillie():
            connexion, ligne = banc.connecter()
            connexion.close()
            return ligne == b'{"v":1}\n'

        attendre(accueillie, "la place rendue")
    finally:
        for connexion in ouvertes:
            connexion.close()


def test_un_fil_impossible_a_creer_rend_occupe_et_ne_tue_pas_l_executeur(arret):
    arret.demarrer(injection=AUCUN_FIL)
    arret.temoin.touch()
    for _ in range(20):
        # Plus de refus que de places : aucune ne doit se perdre.
        connexion, ligne = arret.connecter()
        connexion.close()
        assert json.loads(ligne)["erreur"] == "occupe"
    arret.temoin.unlink()
    assert arret.executer("echo la")["debut"] == "la\n"


def test_une_erreur_interne_ne_ferme_que_sa_connexion(arret):
    arret.demarrer(injection=ERREUR_IMPREVUE)
    cible = arret.fichier("f", b"avant")
    libre = arret.base / "libre"
    travail = arret.executer(jusqu_a(libre), attente=0)["travail"]["id"]
    voisine, _ = arret.connecter()
    with voisine:
        arret.temoin.touch()
        # Plus que de places : une erreur qui garderait la sienne bloquerait la suite.
        for _ in range(20):
            assert arret.refus("ecrire", chemin=cible, contenu="x") == "interne"
        arret.temoin.unlink()
        voisine.sendall(b'{"op":"suivre","attente":0,"arreter":false}\n')
        assert json.loads(voisine.makefile("rb").readline())["ok"] is True
    assert cible.read_bytes() == b"avant"
    assert arret.appeler("ecrire", chemin=cible, contenu="x")["taille"] == 1
    libre.touch()
    assert arret.suivre(travail, attente=50)["travail"]["code"] == 0


# --- Travaux ------------------------------------------------------------------------


def test_une_commande_rend_sa_sortie_fusionnee_et_ses_traces_sur_le_disque(banc):
    recu = banc.executer("echo un; echo deux >&2; echo trois")
    travail = recu["travail"]
    assert (recu["debut"], recu["fin"], recu["omis"]) == ("un\ndeux\ntrois\n", "", 0)
    assert (travail["etat"], travail["code"], travail["motif"]) == ("fini", 0, None)
    assert travail["taille"] == 14
    assert travail["commande"] == "echo un; echo deux >&2; echo trois"
    assert travail["sortie"] == str(banc.travaux / travail["id"] / "sortie")
    assert Path(travail["sortie"]).read_bytes() == b"un\ndeux\ntrois\n"
    json.loads((banc.travaux / travail["id"] / "etat.json").read_bytes())


@pytest.mark.parametrize(
    ("commande", "code"), [("exit 3", 3), ("commande-absente", 127), ("kill -9 $$", -9)]
)
def test_un_echec_de_la_commande_n_est_pas_une_erreur(commun, commande, code):
    travail = commun.executer(commande)["travail"]
    assert (travail["etat"], travail["code"]) == ("fini", code)


def test_cadre_d_execution_d_un_travail(commun):
    """bash de connexion, session propre, stdin vide, dossier demande, OOM a 500."""
    recu = commun.executer(
        "shopt -q login_shell && echo connexion; cat; pwd; "
        'read -r -a s </proc/$$/stat; [ "${s[5]}" = $$ ] && echo session; '
        "cat /proc/$$/oom_score_adj"
    )
    assert recu["debut"].splitlines() == [
        *("connexion", str(commun.dossier), "session", "500")
    ]


def test_une_commande_qui_commence_par_un_tiret_reste_une_commande(commun):
    travail = commun.executer("--version")["travail"]
    assert travail["code"] == 127


def test_dossier_absent(commun):
    absent = commun.base / "absent"
    assert commun.refus("executer", commande="true", dossier=absent) == "introuvable"


def test_un_travail_plus_long_que_l_attente_n_est_jamais_tue(banc):
    libre = banc.base / "libre"
    depart = time.monotonic()
    recu = banc.executer(f"echo debut; {jusqu_a(libre)} && echo fin", attente=1)
    assert time.monotonic() - depart >= 0.9
    travail = recu["travail"]
    assert (travail["etat"], travail["code"]) == ("en_cours", None)
    assert recu["debut"] == "debut\n"
    suite = banc.suivre(travail["id"], attente=1)["travail"]
    assert suite["etat"] == "en_cours"
    libre.touch()
    fini = banc.suivre(travail["id"], attente=50)
    assert (fini["travail"]["etat"], fini["travail"]["code"]) == ("fini", 0)
    assert (fini["fin"], fini["omis"]) == ("debut\nfin\n", 0)


def test_attente_nulle_rend_la_main_aussitot(banc):
    libre = banc.base / "libre"
    depart = time.monotonic()
    travail = banc.executer(jusqu_a(libre), attente=0)["travail"]
    # La commande durerait 120 s ; l'attente par defaut du contrat, 100 s.
    assert time.monotonic() - depart < 20
    assert travail["etat"] == "en_cours"


def test_le_depart_du_client_n_arrete_pas_le_travail_et_rend_sa_place(banc):
    libre, trace = banc.base / "libre", banc.dossier / "trace"
    champs = {"dossier": "/tmp", "attente": 110}
    commande = f"{jusqu_a(libre)} && touch {trace}"
    ligne = json.dumps({"op": "executer", "commande": commande, **champs}).encode()
    connexion, _ = banc.connecter()
    connexion.sendall(ligne + b"\n")
    travail = attendre(lambda: banc.appeler("suivre")["travaux"], "le travail")[0]
    connexion.close()
    suivi = {"op": "suivre", "travail": travail["id"], "attente": 110, "arreter": False}
    partis = 0
    echeance = time.monotonic() + DELAI
    while partis < 32:
        # Deux fois plus de clients partis que de places.
        assert time.monotonic() < echeance, "places jamais rendues"
        connexion, accueil = banc.connecter()
        if accueil == b'{"v":1}\n':
            connexion.sendall(json.dumps(suivi).encode() + b"\n")
            partis += 1
        else:
            time.sleep(0.05)
        connexion.close()
    libre.touch()
    attendre(trace.exists, "la fin du travail abandonne")


def test_un_fils_en_fond_survit_a_la_fin_du_travail_et_peut_encore_ecrire(banc):
    """Le tube du travail ne se ferme pas sous lui : SIGPIPE le tuerait."""
    libre, trace = banc.base / "libre", banc.dossier / "trace"
    recu = banc.executer(
        f"({jusqu_a(libre)}; echo un; sleep 0.3; echo deux; touch {trace}) & echo $!"
    )
    assert (recu["travail"]["etat"], recu["travail"]["code"]) == ("fini", 0)
    fils = int(recu["debut"])
    # Arreter un travail deja fini rend son etat, sans erreur et sans toucher au fils.
    apres = banc.suivre(recu["travail"]["id"], arreter=True)["travail"]
    assert (apres["etat"], apres["code"]) == ("fini", 0)
    assert vivant(fils)
    libre.touch()
    attendre(trace.exists, "la suite du fils")


def test_arreter_envoie_sigterm_a_tout_le_groupe(banc):
    recu = banc.executer(
        "trap 'echo recu; exit 7' TERM; sleep 100 & echo $!; "
        "while :; do sleep 0.05; done",
        attente=1,
    )["travail"]
    fils = int(attendre(lambda: banc.suivre(recu["id"])["fin"], "le numero du fils"))
    assert vivant(fils)
    arrete = banc.suivre(recu["id"], arreter=True)
    assert (arrete["travail"]["etat"], arrete["travail"]["code"]) == ("arrete", 7)
    assert arrete["travail"]["motif"] is None
    assert "recu" in arrete["fin"].splitlines()
    attendre(lambda: not vivant(fils), "la mort du fils")


def test_arreter_tue_apres_cinq_secondes_ce_qui_ignore_sigterm(banc):
    """Deux travaux a la fois, pour n'attendre qu'une fois : l'un ou tout le groupe est
    sourd, l'autre (H2) dont le meneur meurt mais pas un membre d'un autre groupe."""
    traces = [banc.dossier / nom for nom in ("groupe", "a-part")]
    sourds = [boucle(trace, avant='trap "" TERM;') for trace in traces]
    commandes = [f"trap '' TERM; {sourds[0]}; :", f"timeout 60 {sourds[1]} & wait"]
    travaux = [banc.executer(c, attente=0)["travail"]["id"] for c in commandes]
    fils = [numero(trace) for trace in traces]
    assert os.getpgid(fils[1]) != os.getsid(fils[1])

    def arreter(rang):
        depart = time.monotonic()
        travail = banc.suivre(travaux[rang], arreter=True, attente=50)["travail"]
        # Sans attendre : « arrêté » doit deja etre vrai.
        return time.monotonic() - depart, travail, vivant(fils[rang])

    with ThreadPoolExecutor(2) as clients:
        bilans = list(clients.map(arreter, range(2)))
    for (duree, travail, survit), code in zip(bilans, (-9, -15), strict=True):
        assert (travail["etat"], travail["code"]) == ("arrete", code)
        assert duree >= 4.5 and not survit
        assert travail["restants"] == 0


def test_travail_inconnu(commun):
    assert commun.refus("suivre", travail="jamais-vu") == "travail_inconnu"
    assert commun.refus("suivre", travail="a" * 64, arreter=True) == "travail_inconnu"


def test_la_liste_rend_les_vingt_derniers_du_plus_recent_au_plus_ancien(banc):
    assert banc.appeler("suivre")["travaux"] == []
    lances = [banc.executer(f"echo {n}")["travail"]["id"] for n in range(22)]
    assert len(set(lances)) == 22
    listes = [t["id"] for t in banc.appeler("suivre")["travaux"]]
    assert listes == lances[:1:-1]


def test_huit_travaux_simultanes_puis_occupe(banc):
    libre = banc.base / "libre"
    lances = [
        banc.executer(jusqu_a(libre), attente=0)["travail"]["id"] for _ in range(8)
    ]
    trace = banc.dossier / "trace"
    assert banc.refus("executer", commande=f"touch {trace}") == "occupe"
    banc.suivre(lances[0], arreter=True)
    assert banc.executer("echo la")["debut"] == "la\n"
    assert not trace.exists()
    libre.touch()
    for travail in lances[1:]:
        assert banc.suivre(travail, attente=50)["travail"]["code"] == 0


@pytest.mark.parametrize(
    ("taille", "omis"), [(4000, 0), (4001, 0), (24_000, 0), (24_001, 1)]
)
def test_sortie_courte_recollee_sans_trou_puis_coupee_au_milieu(commun, taille, omis):
    contenu = "".join(chr(97 + n % 26) for n in range(taille))
    source = commun.fichier("long", contenu.encode())
    recu = commun.executer(f"cat {source}")
    assert recu["omis"] == omis
    assert recu["debut"] == contenu[:4000]
    assert recu["fin"] == (contenu[4000:] if not omis else contenu[-20_000:])


def test_longue_sortie_multioctet_coupee_entre_deux_caracteres(commun):
    source = commun.fichier("euros", ("€" * 100_000 + "a").encode())
    recu = commun.executer(f"cat {source}")
    assert recu["debut"] == "€" * 4000
    assert recu["fin"] == "€" * 19_999 + "a"
    assert recu["omis"] == 300_001 - 3 * 23_999 - 1
    suivi = commun.suivre(recu["travail"]["id"])
    assert suivi["fin"] == "€" * 7999 + "a"
    assert suivi["omis"] == 300_001 - 3 * 7999 - 1


def test_sortie_binaire_rendue_avec_remplacement(commun):
    recu = commun.executer(r"printf 'a\377b\n'")
    assert (recu["debut"], recu["omis"]) == ("a\ufffdb\n", 0)
    assert recu["travail"]["taille"] == 4


def test_une_sortie_trop_grande_tue_le_groupe(arret):
    arret.demarrer(SORTIE_MAX=100_000)
    juste = arret.executer("head -c 100000 /dev/zero | tr '\\0' x")["travail"]
    assert (juste["etat"], juste["motif"]) == ("fini", None)
    assert juste["taille"] == 100_000
    fils = arret.dossier / "fils"
    recu = arret.executer(
        f"sleep 100 & echo $! >{fils}; head -c 300000 /dev/zero | tr '\\0' x; sleep 100"
    )
    travail = recu["travail"]
    assert (travail["etat"], travail["motif"]) == ("arrete", "sortie_trop_grande")
    assert travail["code"] != 0
    assert Path(travail["sortie"]).stat().st_size == travail["taille"] == 100_000
    # Le milieu omis est encore dans le fichier ; la fin, elle, n'est nulle part.
    assert recu["omis"] == 100_000 - 24_000
    assert travail["perdu"] > 0
    attendre(lambda: not vivant(int(fils.read_text())), "la mort du fils")


def test_conservation_les_plus_anciens_finis_partent_jamais_un_travail_en_cours(arret):
    arret.demarrer(TRAVAUX_GARDES=3)
    libre = arret.base / "libre"
    en_cours = arret.executer(jusqu_a(libre), attente=0)["travail"]["id"]
    finis = [arret.executer("echo x")["travail"]["id"] for _ in range(4)]
    gardes = [t["id"] for t in arret.appeler("suivre")["travaux"]]
    assert gardes == [finis[3], finis[2], en_cours]
    assert arret.refus("suivre", travail=finis[0]) == "travail_inconnu"
    sur_disque = {p.name for p in arret.travaux.iterdir() if p.is_dir()}
    assert sur_disque == set(gardes)
    libre.touch()
    assert arret.suivre(en_cours, attente=50)["travail"]["code"] == 0


def test_conservation_deux_cents_travaux(banc):
    modele = banc.travaux / banc.executer("echo x")["travail"]["id"]
    banc.mourir()
    anciens = [f"20260101t000000-{numero:06}" for numero in range(200)]
    for nom in anciens:
        shutil.copytree(modele, banc.travaux / nom)
    shutil.rmtree(modele)
    banc.demarrer()
    dernier = banc.executer("echo y")["travail"]["id"]
    restes = sorted(p.name for p in banc.travaux.iterdir() if p.is_dir())
    assert restes == [*anciens[1:], dernier]


def test_conservation_un_gio_de_sorties(banc):
    """Fichiers creux : le vrai plafond, sans un octet sur le disque."""
    lances = [banc.executer("echo x")["travail"] for _ in range(3)]
    banc.mourir()
    for travail in lances:
        os.truncate(travail["sortie"], 400 * MIO)
    banc.demarrer()
    dernier = banc.executer("echo y")["travail"]["id"]
    gardes = [t["id"] for t in banc.appeler("suivre")["travaux"]]
    assert gardes == [dernier, lances[2]["id"], lances[1]["id"]]
    assert not Path(lances[0]["sortie"]).exists()


def test_apres_une_mort_brutale_le_travail_est_interrompu_et_sa_sortie_relisible(banc):
    fini = banc.executer("echo complet; exit 4")["travail"]
    travail = banc.executer("echo partiel; sleep 100", attente=1)["travail"]
    attendre(lambda: banc.suivre(travail["id"])["fin"] == "partiel\n", "la sortie")
    banc.mourir()
    banc.demarrer()
    for _ in range(2):
        relu = banc.suivre(travail["id"], attente=5)
        assert (relu["travail"]["etat"], relu["travail"]["code"]) == (
            "interrompu",
            None,
        )
        assert (relu["fin"], relu["travail"]["taille"]) == ("partiel\n", 8)
        assert relu["travail"]["commande"] == "echo partiel; sleep 100"
        lu = banc.appeler("lire", chemin=relu["travail"]["sortie"])
        assert lu["texte"] == "partiel\n"
        assert banc.suivre(fini["id"])["travail"] == fini
        # Une seconde vie ne change rien a ce qui est deja conclu.
        banc.mourir()
        banc.demarrer()


@pytest.mark.parametrize("etat", [b"", b"{", b"[]", b'{"etat":"en_cours","code":"x"}'])
def test_un_etat_abime_n_empeche_pas_le_demarrage(banc, etat):
    travail = banc.executer("echo reste")["travail"]["id"]
    banc.mourir()
    (banc.travaux / travail / "etat.json").write_bytes(etat)
    relu = banc.demarrer().suivre(travail)
    assert (relu["travail"]["etat"], relu["fin"]) == ("interrompu", "reste\n")


def test_tous_avec_arreter_redemarre_l_espace(banc):
    travail = banc.executer("echo la; sleep 100", attente=1)["travail"]["id"]
    assert banc.suivre("tous", arreter=True)["redemarrage"] is True
    banc.attendre_sortie()
    attendre(lambda: not banc.marques(), "la fin des travaux")
    assert banc.demarrer().suivre(travail)["travail"]["etat"] == "interrompu"


def test_disque_plein_une_commande_peut_encore_faire_de_la_place(arret):
    """La sortie n'est gardee nulle part (arbitrage du registre) : la perte est dite."""
    arret.demarrer(injection=DISQUE_PLEIN, zone=arret.travaux)
    gros = arret.fichier("gros", b"x")
    arret.temoin.touch()
    recu = arret.executer(f"rm {gros} && echo efface")
    assert not gros.exists()
    suivi = arret.suivre(recu["travail"]["id"])
    for lu in (recu, suivi):
        travail = lu["travail"]
        assert (travail["etat"], travail["code"]) == ("fini", 0)
        assert (travail["taille"], travail["perdu"]) == (0, 7)
        assert (lu["fin"], lu["omis"]) == ("", 0)
    # La place revenue, les commandes suivantes gardent leur sortie.
    arret.temoin.unlink()
    suivant = arret.executer("echo la")
    assert (suivant["debut"], suivant["travail"]["perdu"]) == ("la\n", 0)


def test_disque_plein_pendant_un_travail_la_perte_est_dite(arret):
    arret.demarrer(injection=DISQUE_PLEIN, zone=arret.travaux)
    libre = arret.base / "libre"
    recu = arret.executer(f"{jusqu_a(libre)} && echo 0123456789", attente=0)
    arret.temoin.touch()
    libre.touch()
    suivi = arret.suivre(recu["travail"]["id"], attente=50)
    travail = suivi["travail"]
    assert (travail["etat"], travail["code"]) == ("fini", 0)
    assert travail["perdu"] > 0
    # Ce qui manque est la fin, et n'est pas presente comme un milieu omis.
    assert "0123456789\n".startswith(suivi["fin"]) and suivi["omis"] == 0
    assert travail["taille"] == len(suivi["fin"])
    assert travail["perdu"] + travail["taille"] == 11


# --- H1 : la purge n'efface que ce que l'executeur a cree ----------------------------

VRAI_NOM = "20260101t000000-000001"


def poser_etrangers(banc: Banc) -> None:
    """Tout ce qu'une personne peut ranger sous `/travaux`, noms trompeurs compris."""

    def poser(chemin: str, contenu: str = "a la personne") -> None:
        fichier = banc.travaux / chemin
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(contenu)

    etat = json.dumps({"etat": "fini", "code": 0, "duree_ms": 1, "debut_ms": 2**52})
    for nom in (
        *("factures", "tous", "zz", "a", "0-001"),
        "20260101t000000-1",  # `strptime` l'accepte, l'executeur ne l'emet pas
        "20260101t000000-0000001",
        "20260101T000000-000001",
        "20261332t000000-000001",
        f"{VRAI_NOM}.bak",
    ):
        poser(f"{nom}/sortie")
        poser(f"{nom}/etat.json", etat)
        poser(f"{nom}/2026.txt")
    # La forme exacte, mais pas de sortie reguliere : pas un travail.
    poser("20260101t000000-000002/etat.json", etat)
    poser("20260101t000000-000003/sortie/dedans")
    poser("20260101t000000-000004/ailleurs")
    (banc.travaux / "20260101t000000-000004/sortie").symlink_to("ailleurs")
    poser("20260101t000000-000005")
    # Le nom que portait le journal de l'executeur : la personne peut l'employer.
    poser("executeur.log")
    vrai = banc.dossier / "vrai"
    vrai.mkdir()
    (vrai / "sortie").write_text("a la personne")
    (banc.travaux / "20260101t000000-000006").symlink_to(vrai)


def photo(racine: Path) -> dict[str, tuple]:
    """Tout ce que contient `racine` : nature, contenu, inode et date."""
    vus = {}
    for chemin in sorted(racine.rglob("*")):
        infos = chemin.lstat()
        contenu = os.readlink(chemin) if chemin.is_symlink() else None
        if chemin.is_file() and contenu is None:
            contenu = chemin.read_bytes()
        cle = str(chemin.relative_to(racine))
        vus[cle] = (infos.st_mode, infos.st_ino, infos.st_mtime_ns, contenu)
    return vus


def test_h1_rien_d_etranger_sous_travaux_n_est_lu_ecrit_ni_efface(arret):
    arret.travaux.mkdir()
    poser_etrangers(arret)
    avant = photo(arret.travaux)
    ailleurs = photo(arret.dossier)
    for _ in range(2):
        # Deux vies : la purge du demarrage, puis celle de chaque commande.
        arret.demarrer(TRAVAUX_GARDES=2)
        assert arret.refus("suivre", travail="factures") == "travail_inconnu"
        assert arret.refus("suivre", travail="20260101t000000-1") == "travail_inconnu"
        finis = [arret.executer(":")["travail"]["id"] for _ in range(5)]
        listes = [t["id"] for t in arret.appeler("suivre")["travaux"]]
        assert listes == [finis[4], finis[3]]
        arret.mourir()
        apres = photo(arret.travaux)
        assert {nom: apres.get(nom) for nom in avant} == avant
        # Temoin : les vrais travaux, eux, sont bien purges.
        siens = {nom.split("/")[0] for nom in apres.keys() - avant.keys()}
        assert siens - {".sophia-executeur.log"} == set(listes)
        assert photo(arret.dossier) == ailleurs


@pytest.mark.parametrize("purge", ["demarrage", "commande"])
def test_h1_un_fichier_range_dans_un_vrai_travail_survit_a_sa_purge(arret, purge):
    arret.demarrer(TRAVAUX_GARDES=2)
    travail = arret.executer("echo x")["travail"]["id"]
    repertoire = arret.travaux / travail
    bilan = repertoire / "bilan" / "2026.txt"
    arret.appeler("ecrire", chemin=bilan, contenu="bilan")
    # Un etat devenu un lien : le lien part, pas ce qu'il designe.
    precieux = arret.fichier("precieux", b"precieux")
    (repertoire / "etat.json").unlink()
    (repertoire / "etat.json").symlink_to(precieux)
    if purge == "commande":
        finis = [arret.executer(":")["travail"]["id"] for _ in range(2)]
    else:
        arret.executer(":")
        arret.mourir()
        arret.demarrer(TRAVAUX_GARDES=1)
        finis = []
    assert sorted(p.name for p in repertoire.rglob("*")) == ["2026.txt", "bilan"]
    assert bilan.read_text() == "bilan" and precieux.read_bytes() == b"precieux"
    # Il ne compte plus, ni dans cette vie ni dans la suivante.
    assert arret.refus("suivre", travail=travail) == "travail_inconnu"
    arret.mourir()
    arret.demarrer(TRAVAUX_GARDES=2)
    if finis:
        listes = [t["id"] for t in arret.appeler("suivre")["travaux"]]
        assert listes == finis[::-1]
    assert arret.refus("suivre", travail=travail) == "travail_inconnu"
    assert bilan.read_text() == "bilan"


def ouverts_sur(pid: int, inode: int) -> list[str]:
    """Descripteurs de `pid` qui tiennent le fichier `inode`."""
    trouves = []
    for chemin in Path(f"/proc/{pid}/fd").iterdir():
        with contextlib.suppress(FileNotFoundError):
            if chemin.stat().st_ino == inode:
                trouves.append(str(chemin))
    return trouves


@pytest.mark.parametrize("geste", ["deplacee", "liee"])
def test_t1_une_sortie_deplacee_ou_liee_n_est_pas_videe_a_la_purge(arret, geste):
    arret.demarrer(TRAVAUX_GARDES=1)
    libre = arret.base / "libre"
    recu = arret.executer(f"echo RESULTAT; ({jusqu_a(libre)}; echo SUITE) &")
    travail = recu["travail"]
    perso = arret.dossier / "resultat.txt"
    (os.rename if geste == "deplacee" else os.link)(travail["sortie"], perso)
    executeur, inode = arret.fils(), perso.stat().st_ino
    arret.executer(":")
    assert arret.refus("suivre", travail=travail["id"]) == "travail_inconnu"
    # Le processus en fond vit encore : l'executeur tient toujours le fichier.
    assert ouverts_sur(executeur, inode)
    assert perso.read_bytes() == b"RESULTAT\n"
    libre.touch()
    attendre(lambda: not ouverts_sur(executeur, inode), "la fin de la sortie")
    # Ce qui est ecrit apres la purge est jete.
    assert perso.read_bytes() == b"RESULTAT\n"


def test_t1_une_sortie_effacee_rend_sa_place_malgre_un_processus_en_fond(arret):
    arret.demarrer(TRAVAUX_GARDES=1)
    libre = arret.base / "libre"
    recu = arret.executer(f"head -c 1000000 /dev/zero; ({jusqu_a(libre)}) &")
    sortie = Path(recu["travail"]["sortie"])
    executeur, inode = arret.fils(), sortie.stat().st_ino
    [tenu] = ouverts_sur(executeur, inode)
    assert os.stat(tenu).st_size == 1_000_000
    arret.executer(":")
    assert not sortie.exists()
    assert os.stat(tenu).st_size == 0


# --- T4 : un repertoire de travail ou de versions remplace n'est pas suivi -----------


def remplacer_repertoire(repertoire: Path, nature: str, cible: Path) -> None:
    if nature == "lien":
        repertoire.symlink_to(cible)
    else:
        repertoire.write_text("a la personne")


@pytest.mark.parametrize("nature", ["lien", "fichier"])
def test_t4_la_purge_ne_touche_pas_ce_qui_remplace_un_travail(arret, nature):
    arret.demarrer(TRAVAUX_GARDES=1)
    libre = arret.base / "libre"
    travail = arret.executer(f"echo R; ({jusqu_a(libre)}) &")["travail"]
    repertoire = arret.travaux / travail["id"]
    cible = arret.dossier / "garde"
    os.rename(repertoire, cible)
    (cible / "notes").write_text("a la personne")
    remplacer_repertoire(repertoire, nature, cible)
    avant, place = photo(arret.dossier), repertoire.lstat()
    arret.executer(":")
    assert arret.refus("suivre", travail=travail["id"]) == "travail_inconnu"
    assert photo(arret.dossier) == avant
    assert repertoire.lstat().st_ino == place.st_ino
    if nature == "fichier":
        assert repertoire.read_text() == "a la personne"
    libre.touch()


@pytest.mark.parametrize("nature", ["lien", "fichier"])
def test_t4_l_etat_final_ne_s_ecrit_pas_a_travers_un_repertoire_remplace(arret, nature):
    arret.demarrer(TRAVAUX_GARDES=1)
    cible = arret.dossier / "cible"
    cible.mkdir()
    for nom in ("etat.json", "sortie"):
        (cible / nom).write_text("a la personne")
    avant = photo(cible)
    pose = f"ln -s '{cible}' \"$d\"" if nature == "lien" else 'echo moi > "$d"'
    recu = arret.executer(
        f"d='{arret.travaux}'/$SOPHIA_TRAVAIL; "
        f"mv \"$d\" '{arret.dossier}/parti' && {pose}"
    )
    travail = recu["travail"]
    assert (travail["etat"], travail["code"]) == ("fini", 0)
    assert photo(cible) == avant
    # Puis la purge du meme travail.
    arret.executer(":")
    assert arret.refus("suivre", travail=travail["id"]) == "travail_inconnu"
    assert photo(cible) == avant
    assert os.path.lexists(arret.travaux / travail["id"])


def place_des_versions(banc: Banc, fichier: Path, niveau: str) -> Path:
    """Ou `Versions` range `fichier` ; ses parents sont crees, pas elle."""
    place = Path(f"{banc.versions}{os.path.realpath(fichier)}")
    if niveau == "intermediaire":
        place = place.parent
    place.parent.mkdir(parents=True, exist_ok=True)
    return place


@pytest.mark.parametrize("niveau", ["final", "intermediaire"])
@pytest.mark.parametrize("nature", ["lien", "fichier"])
def test_t4_une_version_ne_s_ecrit_pas_a_travers_un_repertoire_remplace(
    banc, niveau, nature
):
    fichier = banc.fichier("note", b"ancien")
    cible = banc.base / "cible"
    cible.mkdir()
    # De quoi descendre a travers le lien intermediaire.
    (cible / "note").mkdir()
    remplacer_repertoire(place_des_versions(banc, fichier, niveau), nature, cible)
    avant = photo(cible)
    for op, champs in (
        ("ecrire", {"contenu": "neuf"}),
        ("remplacer", {"ancien": "ancien", "nouveau": "neuf", "tout": False}),
    ):
        reponse = banc.requete(op, chemin=str(fichier), **champs)
        assert reponse.get("erreur") == "argument_invalide", reponse
        assert "version impossible, fichier inchange" in reponse["detail"]
    assert fichier.read_bytes() == b"ancien" and photo(cible) == avant
    assert banc.contenu_dossier() == ["note"]


def test_t4_la_racine_des_versions_peut_etre_un_lien(arret):
    ailleurs = arret.base / "ailleurs"
    ailleurs.mkdir()
    arret.versions.symlink_to(ailleurs)
    arret.demarrer()
    fichier = arret.fichier("note", b"ancien")
    arret.appeler("ecrire", chemin=fichier, contenu="neuf")
    [version] = arret.versions_de(fichier)
    assert version.read_bytes() == b"ancien" and fichier.read_bytes() == b"neuf"


def test_t4_ni_les_refus_ni_les_versions_ne_perdent_de_descripteur(arret):
    arret.demarrer(TRAVAUX_GARDES=1)
    refuse = arret.fichier("refuse", b"ancien")
    place_des_versions(arret, refuse, "final").symlink_to(arret.dossier)
    permis = arret.fichier("permis", b"0")
    executeur = arret.fils()

    def ouverts() -> int:
        return len(os.listdir(f"/proc/{executeur}/fd"))

    def tour(rang: int) -> None:
        assert arret.refus("ecrire", chemin=refuse, contenu="x") == "argument_invalide"
        arret.appeler("ecrire", chemin=permis, contenu=str(rang))
        # Chaque commande purge la precedente, son repertoire remplace par un lien.
        arret.executer(
            f"d='{arret.travaux}'/$SOPHIA_TRAVAIL; rm -r \"$d\"; "
            f"ln -s '{arret.dossier}' \"$d\""
        )

    tour(1)
    repos = attendre(lambda: stable(ouverts), "des descripteurs au repos")
    for rang in range(2, 14):
        tour(rang)
    attendre(lambda: ouverts() <= repos, "le retour des descripteurs")


def stable(mesure) -> int:
    """La mesure, quand elle ne bouge plus pendant 0,2 s."""
    valeur = mesure()
    for _ in range(4):
        time.sleep(0.05)
        if mesure() != valeur:
            return 0
    return valeur


# --- H2 : l'arret atteint toute la session, et elle seule ----------------------------


def boucle(trace: Path, avant: str = "") -> str:
    """Script `sh` qui ecrit son numero, puis une ligne toutes les 50 ms (60 s)."""
    return (
        f"sh -c '{avant} echo $$ >{trace}.pid; "
        f"for i in $(seq 1200); do echo x >>{trace}; sleep 0.05; done'"
    )


def numero(trace: Path) -> int:
    """Numero que `boucle` a ecrit, une fois sa premiere ligne posee."""
    attendre(trace.exists, f"la premiere ligne de {trace.name}")
    return int(Path(f"{trace}.pid").read_text())


def test_h2_arreter_atteint_le_groupe_que_timeout_s_est_cree(banc):
    trace = banc.dossier / "fantome"
    travail = banc.executer(f"timeout 60 {boucle(trace)}; echo fin", attente=0)
    fils = numero(trace)
    assert os.getpgid(fils) != os.getsid(fils)  # sinon le banc ne prouve rien
    arrete = banc.suivre(travail["travail"]["id"], arreter=True)["travail"]
    # Sans attendre : « arrêté » doit deja etre vrai.
    assert not vivant(fils)
    assert (arrete["etat"], arrete["restants"], arrete["ouverte"]) == (
        *("arrete", 0),
        False,
    )


def test_h2_le_plafond_de_sortie_atteint_aussi_le_groupe_de_timeout(arret):
    arret.demarrer(SORTIE_MAX=100_000)
    pid = arret.dossier / "pid"
    commande = f"timeout 60 sh -c 'echo $$ >{pid}; exec yes'; true"
    travail = arret.executer(commande)["travail"]
    assert (travail["etat"], travail["motif"]) == ("arrete", "sortie_trop_grande")
    assert not vivant(int(pid.read_text()))
    assert travail["restants"] == 0


def test_h2_aucune_autre_session_n_est_signalee_et_un_survivant_est_dit(banc):
    voisin, echappe, sien = (banc.dossier / n for n in ("voisin", "echappe", "sien"))
    recu = banc.dossier / "recu"
    guet = f'trap "echo TERM >>{recu}" TERM;'
    autre = banc.executer(boucle(voisin, avant=guet), attente=0)["travail"]["id"]
    commande = f"setsid {boucle(echappe, avant=guet)} & {boucle(sien)}"
    travail = banc.executer(commande, attente=0)["travail"]["id"]
    numeros = [numero(trace) for trace in (voisin, echappe, sien)]
    assert len({os.getsid(n) for n in numeros}) == 3
    arrete = banc.suivre(travail, arreter=True)["travail"]
    assert [vivant(n) for n in numeros] == [True, True, False]
    assert arrete["etat"] == "arrete" and arrete["restants"] >= 1
    assert banc.suivre(autre)["travail"]["etat"] == "en_cours"
    # Chacun a encore ecrit depuis : un `trap` recu l'aurait dit avant.
    for trace in (voisin, echappe):
        taille = trace.stat().st_size
        attendre(lambda t=trace, n=taille: t.stat().st_size > n + 2, "la suite")
    assert not recu.exists()
    # Le survivant parti, la reponse suivante ne le compte plus.
    os.killpg(numeros[1], signal.SIGKILL)
    attendre(
        lambda: banc.suivre(travail)["travail"]["restants"] == 0, "la fin du survivant"
    )


# --- H3 : la fin d'une sortie ------------------------------------------------------

# Le filtre n'ecrit qu'une fois le meneur mort : c'est le cas qui perdait la sortie.
APRES_LE_MENEUR = (
    "while read -r _ _ e _ </proc/$$/stat && [ $e != Z ]; do sleep 0.02; done"
)


def test_h3_un_filtre_qui_ecrit_apres_la_mort_du_meneur_n_est_pas_perdu(banc):
    recu = banc.executer(f"exec > >({APRES_LE_MENEUR}; cat); echo ECHEC; exit 3")
    travail = recu["travail"]
    assert (travail["etat"], travail["code"]) == ("fini", 3)
    assert (recu["debut"], recu["omis"], travail["perdu"]) == ("ECHEC\n", 0, 0)
    assert travail["ouverte"] is False


def test_h3_une_sortie_encore_ouverte_est_dite_puis_se_relit_entiere(banc):
    libre = banc.base / "libre"
    depart = time.monotonic()
    recu = banc.executer(f"exec > >({jusqu_a(libre)}; cat); echo ECHEC")
    # Une seconde de grace au plus ; le filtre, lui, durerait 120 s.
    assert time.monotonic() - depart < 20
    travail = recu["travail"]
    assert (travail["etat"], travail["ouverte"]) == ("fini", True)
    assert recu["debut"] == "" and travail["restants"] >= 1
    libre.touch()

    def refermee():
        relu = banc.suivre(travail["id"])
        return relu if not relu["travail"]["ouverte"] else None

    relu = attendre(refermee, "la fin du filtre")
    assert (relu["fin"], relu["travail"]["perdu"]) == ("ECHEC\n", 0)


def test_h3_fin_perdue_et_milieu_omis_se_distinguent_et_se_relisent(arret):
    arret.demarrer(SORTIE_MAX=50_000)
    recu = arret.executer("seq -w 1 20000; sleep 60")
    travail, garde = recu["travail"], "".join(f"{n:05}\n" for n in range(1, 20001))
    garde = garde[:50_000]
    assert (travail["taille"], recu["omis"]) == (50_000, 26_000)
    assert travail["perdu"] > 0
    # `fin` est la fin de ce qui est garde, pas de ce qui a ete produit.
    assert (recu["debut"], recu["fin"]) == (garde[:4000], garde[-20_000:])
    suivi = arret.suivre(travail["id"])
    assert (suivi["fin"], suivi["omis"]) == (garde[-8000:], 42_000)
    assert suivi["travail"]["perdu"] == travail["perdu"]
    arret.mourir()
    arret.demarrer(SORTIE_MAX=50_000)
    assert arret.suivre(travail["id"])["travail"] == travail


def lancer_une_fuite(banc: Banc) -> tuple[str, Path, Path]:
    """Travail fini dont un fils, en fond, depasse le plafond de sortie (50 000 octets)
    quand `a` existe, continue quand `b` existe, puis ferme la sortie."""
    a, b = banc.base / "a", banc.base / "b"
    verser = "head -c 100000 /dev/zero | tr '\\0' x"
    fond = f"{jusqu_a(a)}; {verser}; {jusqu_a(b)}; {verser}"
    travail = banc.executer(f"({fond}) & echo parti")["travail"]
    assert (travail["etat"], travail["code"]) == ("fini", 0)
    assert (travail["ouverte"], travail["perdu"]) == (True, 0)
    return travail["id"], a, b


def etat_ecrit(banc: Banc, travail: str) -> dict:
    """`etat.json` tel qu'il est sur le disque : entier, et de taille fixe (W1)."""
    octets = (banc.travaux / travail / "etat.json").read_bytes()
    assert len(octets) == 4096
    lu = json.loads(octets)
    assert type(lu) is dict
    return lu


def attendre_perte(banc: Banc, travail: str) -> dict:
    """Le travail, une fois sa sortie refermee apres une perte."""

    def refermee():
        vu = banc.suivre(travail)["travail"]
        return vu if vu["perdu"] and not vu["ouverte"] else None

    return attendre(refermee, "la fin du fils, et sa perte")


def test_u4_une_perte_apres_la_fin_se_dit_encore_apres_un_redemarrage(arret):
    arret.demarrer(SORTIE_MAX=50_000)
    travail, a, b = lancer_une_fuite(arret)
    etat = arret.travaux / travail / "etat.json"
    avant = etat.stat()
    a.touch()
    attendre(lambda: arret.suivre(travail)["travail"]["perdu"], "la perte")
    # La sortie n'est relue qu'une fois l'etat ecrit : ici, il l'est ou va l'etre.
    attendre(lambda: etat.stat().st_mtime_ns != avant.st_mtime_ns, "l'etat reecrit")
    reecrit = etat.stat()
    assert reecrit.st_ino == avant.st_ino
    b.touch()
    total = attendre_perte(arret, travail)["perdu"]
    assert total == len("parti\n") + 200_000 - 50_000
    # Une fois par travail : la suite de la perte ne reecrit rien.
    assert etat.stat().st_mtime_ns == reecrit.st_mtime_ns
    arret.mourir()
    arret.demarrer(SORTIE_MAX=50_000)
    relu = arret.suivre(travail)["travail"]
    assert (relu["etat"], relu["code"]) == ("fini", 0)
    # Un minimum, et jamais plus que la perte reelle.
    assert 1 <= relu["perdu"] <= total


def test_u4_un_etat_impossible_a_reecrire_laisse_le_precedent(arret):
    arret.demarrer(injection=REECRITURE_EN_PANNE, SORTIE_MAX=50_000)
    travail, a, b = lancer_une_fuite(arret)
    precedent = etat_ecrit(arret, travail)
    arret.temoin.touch()
    a.touch()
    b.touch()
    # La panne n'arrete ni la lecture de la sortie, ni ce que cette vie en dit.
    vu = attendre_perte(arret, travail)
    assert vu["perdu"] == len("parti\n") + 200_000 - 50_000
    assert arret.temoin.read_text() == "refus\n"
    arret.temoin.unlink()
    assert etat_ecrit(arret, travail) == precedent
    assert arret.executer("echo la")["debut"] == "la\n"
    arret.mourir()
    arret.demarrer()
    relu = arret.suivre(travail)["travail"]
    assert (relu["etat"], relu["code"]) == ("fini", 0)


def test_u4_la_purge_emporte_tout_ce_que_l_executeur_a_ecrit(arret):
    """Aucun fichier provisoire, meme apres un etat reecrit : le repertoire part."""
    arret.demarrer(TRAVAUX_GARDES=1, SORTIE_MAX=50_000)
    travail, a, b = lancer_une_fuite(arret)
    a.touch()
    b.touch()
    attendre_perte(arret, travail)
    repertoire = arret.travaux / travail
    assert sorted(os.listdir(repertoire)) == ["etat.json", "sortie"]
    arret.executer(":")
    assert not repertoire.exists()


# --- W1 : l'etat final survit a un disque plein --------------------------------------


class BancPlein(Banc):
    """Les travaux sur un vrai tmpfs de 1 Mio, monte dans un espace de noms prive :
    rien d'autre sur la machine ne le voit. Les descripteurs gardes ici le font
    survivre a l'executeur, et le suivant y entre."""

    def __init__(self) -> None:
        super().__init__()
        self.travaux.mkdir()
        self.espaces: list[int] = []

    @staticmethod
    def monter(ou: Path) -> list[str]:
        script = 'mount -t tmpfs -o size=1M none "$0" && exec "$@"'
        return ["unshare", "-rm", "sh", "-c", script, str(ou)]

    def exiger(self) -> None:
        for outil in ("unshare", "nsenter"):
            if shutil.which(outil) is None:
                pytest.skip(f"{outil} absent")
        essai = subprocess.run(
            [*self.monter(self.travaux), "true"],
            check=False,
            capture_output=True,
            text=True,
        )
        if essai.returncode:
            pytest.skip(f"tmpfs prive refuse par ce systeme : {essai.stderr.strip()}")

    def lancer(self, commande: list[str], **options) -> None:
        if not self.espaces:
            super().lancer([*self.monter(self.travaux), *commande], **options)
            return
        utilisateur, montages = self.espaces
        entrer = [
            *("nsenter", f"--user=/proc/self/fd/{utilisateur}"),
            *(f"--mount=/proc/self/fd/{montages}", "--preserve-credentials"),
        ]
        options["pass_fds"] = (*options["pass_fds"], *self.espaces)
        super().lancer([*entrer, *commande], **options)

    def attendre_pret(self) -> None:
        super().attendre_pret()
        if not self.espaces:
            for nom in ("user", "mnt"):
                chemin = f"/proc/{self.processus.pid}/ns/{nom}"
                self.espaces.append(os.open(chemin, os.O_RDONLY | os.O_CLOEXEC))

    def nettoyer(self) -> None:
        try:
            super().nettoyer()
        finally:
            for descripteur in self.espaces:
                os.close(descripteur)


@pytest.fixture
def plein():
    banc = BancPlein()
    try:
        banc.exiger()
        yield banc.demarrer()
    finally:
        banc.nettoyer()


def verifier_relu(banc: Banc, travail: dict, **reglages) -> None:
    """Un redemarrage ne change rien a ce qui est dit d'un travail conclu."""
    banc.mourir()
    banc.demarrer(**reglages)
    assert banc.suivre(travail["id"])["travail"] == travail


@pytest.mark.parametrize("place", ["pleine", "rendue"])
def test_w1_tmpfs_plein_a_la_conclusion(plein, place):
    gros = plein.travaux / "gros"
    recu = plein.executer(
        f"head -c 3000000 /dev/zero 2>/dev/null >'{gros}'; echo fini; exit 3"
    )
    travail = recu["travail"]
    assert (travail["etat"], travail["code"], travail["motif"]) == ("fini", 3, None)
    # Temoin : le disque etait bien plein, rien de la sortie n'a pu etre garde.
    assert (travail["taille"], travail["perdu"]) == (0, len("fini\n"))
    if place == "rendue":
        assert plein.executer(f"rm '{gros}'")["travail"]["code"] == 0
    verifier_relu(plein, travail)


def test_w1_tmpfs_rempli_par_la_sortie_elle_meme(plein):
    recu = plein.executer("head -c 3000000 /dev/zero | tr '\\0' x; exit 3")
    travail = recu["travail"]
    assert (travail["etat"], travail["code"], travail["motif"]) == ("fini", 3, None)
    assert 0 < travail["taille"] < MIO
    assert travail["taille"] + travail["perdu"] == 3_000_000
    verifier_relu(plein, travail)


def test_w1_tmpfs_plein_apres_la_conclusion(plein):
    libre = plein.base / "libre"
    remplir = f"head -c 3000000 /dev/zero 2>/dev/null >'{plein.travaux}/gros'"
    recu = plein.executer(f"({jusqu_a(libre)}; {remplir}; echo 0123456789) & exit 3")
    travail = recu["travail"]
    assert (travail["etat"], travail["code"], travail["perdu"]) == ("fini", 3, 0)
    libre.touch()
    perdu = attendre_perte(plein, travail["id"])
    assert (perdu["etat"], perdu["code"]) == ("fini", 3)
    # Une seule ecriture perdue : le minimum garde est la perte exacte.
    assert (perdu["taille"], perdu["perdu"]) == (0, 11)
    verifier_relu(plein, perdu)


@pytest.mark.parametrize("moment", ["conclusion", "apres"])
def test_w1_disque_sature_sans_privilege(arret, moment):
    """Les memes par injection, pour un systeme qui interdit le tmpfs prive."""
    arret.demarrer(injection=DISQUE_SATURE, zone=arret.travaux)
    libre = arret.base / "libre"
    fin = f"{jusqu_a(libre)}; echo 0123456789"
    if moment == "conclusion":
        travail = arret.executer(f"{fin}; exit 3", attente=0)["travail"]
        assert travail["etat"] == "en_cours"
    else:
        travail = arret.executer(f"({fin}) & exit 3")["travail"]
        assert (travail["etat"], travail["code"]) == ("fini", 3)
    arret.temoin.touch()
    libre.touch()
    arret.suivre(travail["id"], attente=50)
    perdu = attendre_perte(arret, travail["id"])
    assert (perdu["etat"], perdu["code"]) == ("fini", 3)
    assert (perdu["taille"], perdu["perdu"]) == (0, 11)
    # Le disque est encore plein quand l'executeur revient.
    verifier_relu(arret, perdu, injection=DISQUE_SATURE, zone=arret.travaux)


A_LA_PERSONNE = '{"etat":"arrete","code":77,"a":"la personne"}'


def geste_deplace(etat: Path, perso: Path) -> None:
    os.rename(etat, perso / "copie")


def geste_deplace_puis_remplace(etat: Path, perso: Path) -> None:
    # Le deplace garde un seul nom : seul l'inode dit qu'il n'est plus a sa place.
    os.rename(etat, perso / "copie")
    etat.write_text(A_LA_PERSONNE)


def geste_lie(etat: Path, perso: Path) -> None:
    os.link(etat, perso / "lien")


def geste_lien_symbolique(etat: Path, perso: Path) -> None:
    etat.unlink()
    etat.symlink_to(perso / "precieux")


def geste_lien_vers_le_deplace(etat: Path, perso: Path) -> None:
    os.rename(etat, perso / "copie")
    etat.symlink_to(perso / "copie")


def geste_precieux_lie(etat: Path, perso: Path) -> None:
    etat.unlink()
    os.link(perso / "precieux", etat)


def geste_fichier(etat: Path, perso: Path) -> None:
    os.rename(perso / "precieux", etat)


def geste_efface(etat: Path, perso: Path) -> None:
    etat.unlink()


def geste_repertoire(etat: Path, perso: Path) -> None:
    os.rename(etat.parent, perso / "parti")
    etat.parent.mkdir()
    etat.write_text(A_LA_PERSONNE)


def geste_repertoire_lie(etat: Path, perso: Path) -> None:
    os.rename(etat.parent, perso / "parti")
    etat.parent.symlink_to(perso / "parti")


GESTES = {
    nom.removeprefix("geste_"): geste
    for nom, geste in list(globals().items())
    if nom.startswith("geste_")
}


@pytest.mark.parametrize("moment", ["conclusion", "apres"])
@pytest.mark.parametrize("geste", GESTES)
def test_w1_un_etat_qui_n_est_plus_a_sa_place_n_est_jamais_ecrit(arret, geste, moment):
    arret.demarrer(SORTIE_MAX=50_000)
    libre, perso = arret.base / "libre", arret.dossier / "perso"
    perso.mkdir()
    (perso / "precieux").write_text(A_LA_PERSONNE)
    if moment == "conclusion":
        commande = f"{jusqu_a(libre)}; exit 3"
        travail = arret.executer(commande, attente=0)["travail"]["id"]
    else:
        fond = f"{jusqu_a(libre)}; head -c 100000 /dev/zero"
        travail = arret.executer(f"({fond}) & exit 3")["travail"]["id"]
    etat = arret.travaux / travail / "etat.json"
    # Temoin : l'etat est bien celui de l'executeur avant le geste.
    assert etat_ecrit(arret, travail)["etat"] == (
        "en_cours" if moment == "conclusion" else "fini"
    )
    GESTES[geste](etat, perso)

    def fichiers() -> dict[str, tuple]:
        # La sortie d'un travail deplace continue de s'ecrire (T1) : pas l'etat.
        vus = {f"perso/{nom}": vu for nom, vu in photo(perso).items()}
        vus.update((f"travail/{n}", vu) for n, vu in photo(etat.parent).items())
        sorties = ("perso/parti/sortie", "travail/sortie")
        return {nom: vu for nom, vu in vus.items() if nom not in sorties}

    avant = fichiers()
    libre.touch()
    if moment == "conclusion":
        vu = arret.suivre(travail, attente=50)["travail"]
    else:
        vu = attendre_perte(arret, travail)
    # Contenu, inode et date : rien n'a ete ecrit, ni recree sous le nom.
    assert fichiers() == avant
    # Ce qui fait foi est en memoire, et l'executeur sert toujours.
    assert (vu["etat"], vu["code"]) == ("fini", 3)
    assert arret.executer("echo la")["debut"] == "la\n"


COMMANDES_LONGUES = {
    # Six octets chacun une fois echappes : le pire de JSON.
    "controles": "\x01" * 300,
    "emojis": "\U0001f600" * 300,
    "echappes": '"\\' * 150,
    "a-la-borne": "x" * 197,
    "un-de-plus": "x" * 198,
    "enorme": "é" * 20_000,
}


@pytest.mark.parametrize("nom", COMMANDES_LONGUES)
def test_w1_un_etat_long_est_entier_a_chaque_instant(arret, nom):
    """Commande et chemin aux bornes : jamais de JSON coupe, ni de reste du precedent."""
    arret.demarrer(SORTIE_MAX=50_000)
    dossier = arret.dossier.joinpath(*["d" * 200] * 15)
    dossier.mkdir(parents=True)
    libre, fuite = arret.base / "libre", arret.base / "fuite"
    commande = (
        f": '{COMMANDES_LONGUES[nom]}'\n({jusqu_a(fuite)}; head -c 100000 /dev/zero) &"
        f"\n{jusqu_a(libre)}; exit 3"
    )
    travail = arret.executer(commande, dossier=dossier, attente=0)["travail"]
    assert travail["commande"] == commande[:200]
    assert etat_ecrit(arret, travail["id"])["etat"] == "en_cours"
    libre.touch()
    fini = arret.suivre(travail["id"], attente=50)["travail"]
    assert (fini["etat"], fini["code"], fini["perdu"]) == ("fini", 3, 0)
    ecrit = etat_ecrit(arret, travail["id"])
    assert (ecrit["etat"], ecrit["code"]) == ("fini", 3)
    fuite.touch()
    perdu = attendre_perte(arret, travail["id"])
    assert 1 <= etat_ecrit(arret, travail["id"])["perdu"] <= perdu["perdu"]
    arret.mourir()
    arret.demarrer()
    relu = arret.suivre(travail["id"])["travail"]
    assert relu == {**perdu, "perdu": relu["perdu"]}


def test_w1_aucun_descripteur_ne_reste_apres_beaucoup_de_travaux(arret):
    arret.demarrer(TRAVAUX_GARDES=3, SORTIE_MAX=50_000)
    executeur = arret.fils()
    ferme = arret.dossier / "ferme"
    ferme.mkdir(mode=0)
    ici = f"d='{arret.travaux}'/$SOPHIA_TRAVAIL; "
    commandes = [
        ":",
        "exit 3",
        f'{ici}rm "$d/etat.json"',
        f'{ici}ln "$d/etat.json" "$d/lien"',
        f'{ici}rm -r "$d"',
        "head -c 100000 /dev/zero; sleep 60",
        "(sleep 0.05; head -c 100000 /dev/zero) &",
    ]

    def ouverts() -> int:
        return len(os.listdir(f"/proc/{executeur}/fd"))

    def tour() -> None:
        for commande in commandes:
            arret.executer(commande)
        # Un lancement qui echoue apres la creation de l'etat.
        assert arret.requete("executer", commande=":", dossier=ferme)["ok"] is False

    try:
        tour()
        repos = attendre(lambda: stable(ouverts), "des descripteurs au repos")
        for _ in range(15):
            tour()
        attendre(lambda: ouverts() <= repos, "le retour des descripteurs")
    finally:
        ferme.chmod(0o700)


# --- U3 : l'environnement d'un processus appartient au processus ---------------------


def test_u3_un_environnement_enorme_n_est_lu_que_jusqu_a_sa_borne(banc):
    """256 Kio lus au plus, donc rien d'un environnement de 200 Mio : le vrai
    (`prctl(PR_SET_MM_MAP)`) serait trop lourd ici, la borne se voit a la place de la
    variable. Au-dela, elle n'est pas vue : residu declare au protocole."""
    marque = f'{MARQUE}="${MARQUE}"'
    sienne = 'SOPHIA_TRAVAIL="$SOPHIA_TRAVAIL"'
    # Une variable tient en 128 Kio (execve(2)).
    avant, apres = (
        " ".join(f'{lettre}{n}="$gros"' for n in range(3)) for lettre in "AB"
    )
    cas = {
        "tete": (f"{sienne} {marque} {avant} {apres}", 1),
        "sous-la-borne": (f'{marque} A0="$gros" A1="$gros" {sienne} {apres}', 1),
        "au-dela": (f"{marque} {avant} {sienne}", 0),
        # Un nom qui finit de meme n'est pas la variable.
        "autre-nom": (f"{marque} FAUX_{sienne}", 0),
    }
    for nom, (variables, attendu) in cas.items():
        trace = banc.dossier / nom
        recu = banc.executer(
            "gros=$(head -c 100000 /dev/zero | tr '\\0' x); "
            f"env -i {variables} /usr/bin/sleep 300 >/dev/null 2>&1 & echo $! >{trace}"
        )
        pid = int(trace.read_text())
        attendre(
            lambda pid=pid: Path(f"/proc/{pid}/comm").read_text() == "sleep\n",
            f"le processus en fond ({nom})",
        )
        vu = banc.suivre(recu["travail"]["id"])["travail"]
        assert vivant(pid) and vu["restants"] == attendu, nom


# --- H5 et H6 : demarrage borne, executeur gele -------------------------------------


def memoire(pid: int) -> int:
    """Pic de memoire residente du processus, en Kio."""
    statut = Path(f"/proc/{pid}/status").read_text()
    return int(re.search(r"VmHWM:\s+(\d+)", statut)[1])


@pytest.mark.parametrize("nom", ["a{}", "20260101t000000-{:06}"])
def test_h5_la_memoire_du_demarrage_ne_suit_pas_le_nombre_de_dossiers(arret, nom):
    arret.demarrer()
    vide = memoire(arret.fils())
    arret.mourir()
    combien = 8000
    for rang in range(combien):
        repertoire = arret.travaux / nom.format(rang)
        repertoire.mkdir()
        if nom != "a{}":
            (repertoire / "sortie").touch()
    arret.demarrer()
    # Tout garder coutait 4,4 Kio par dossier (mesure de la passe hostile) : 34 Mio.
    assert memoire(arret.fils()) - vide < 10 * KIO
    restes = [p.name for p in arret.travaux.iterdir() if p.is_dir()]
    if nom == "a{}":
        assert len(restes) == combien
    else:
        assert sorted(restes) == [nom.format(n) for n in range(combien - 200, combien)]


def test_h5_beaucoup_de_vieilles_versions_partent_en_quelques_ecritures(banc):
    vieilles = ancienne_version(banc, "autre", 40).parent
    for rang in range(1500):
        (vieilles / f"20200101T000000.{rang:06}").touch()
    a_la_personne = vieilles / "20200101T000000.notes"
    a_la_personne.write_text("a la personne")
    chemin = banc.fichier("f", b"0")
    gardees = []
    for tour in range(1, 6):
        recu = banc.appeler("ecrire", chemin=chemin, contenu=str(tour))
        gardees.append(Path(recu["version"]))
    assert list(vieilles.iterdir()) == [a_la_personne]
    assert banc.versions_de(chemin) == gardees


def test_h6_un_executeur_gele_est_tue_et_le_redemarrage_sert(banc):
    travail = banc.executer("echo la")["travail"]
    os.kill(banc.fils(), signal.SIGSTOP)
    assert banc.attendre_sortie() != 0
    banc.demarrer()
    assert banc.suivre(travail["id"])["travail"] == travail


def test_h6_un_executeur_sourd_a_l_arret_est_tue(arret):
    arret.demarrer(injection=SOURD_A_SIGTERM)
    fils = arret.fils()
    depart = time.monotonic()
    arret.processus.terminate()
    assert arret.attendre_sortie() != 0
    # Deux secondes au contrat ; la marge couvre un poste charge.
    assert 1.5 < time.monotonic() - depart < 20
    assert not vivant(fils)


# --- Lire ---------------------------------------------------------------------------


def test_lire_dit_l_intervalle_rendu_et_s_il_reste_des_lignes(commun):
    chemin = commun.fichier("lignes", b"".join(b"l%d\n" % n for n in range(1, 11)))
    attendus = [
        ((1, 10), "".join(f"l{n}\n" for n in range(1, 11)), 10, False),
        ((1, 9), "".join(f"l{n}\n" for n in range(1, 10)), 9, True),
        ((4, 2), "l4\nl5\n", 5, True),
        ((10, 5), "l10\n", 10, False),
        ((11, 5), "", 10, False),
        ((50, 5), "", 49, False),
    ]
    for (debut, lignes), texte, fin, reste in attendus:
        lu = commun.appeler("lire", chemin=chemin, debut=debut, lignes=lignes)
        assert (lu["type"], lu["texte"], lu["pages"]) == ("texte", texte, None)
        assert (lu["debut"], lu["fin"], lu["reste"]) == (debut, fin, reste)


@pytest.mark.parametrize(
    ("contenu", "texte", "fin"),
    [(b"", "", 0), (b"\n", "\n", 1), (b"a\nb", "a\nb", 2), (b"a\n\n", "a\n\n", 2)],
)
def test_lire_un_petit_fichier(commun, contenu, texte, fin):
    lu = commun.appeler("lire", chemin=commun.fichier("petit", contenu))
    assert (lu["texte"], lu["fin"], lu["reste"]) == (texte, fin, False)


def test_lire_est_borne_a_2000_lignes_et_40_000_caracteres(commun):
    lu = commun.appeler("lire", chemin=commun.fichier("n", b"a\n" * 2001))
    assert (lu["fin"], lu["reste"]) == (2000, True)
    contenu = ("é" * 999 + "\n") * 100
    chemin = commun.fichier("large", contenu.encode())
    lu = commun.appeler("lire", chemin=chemin)
    # Lignes entieres : la suite se demande a `fin` + 1, rien ne doit se perdre.
    assert (lu["texte"], lu["fin"], lu["reste"]) == (contenu[:40_000], 40, True)
    suite = commun.appeler("lire", chemin=chemin, debut=41)
    assert suite["texte"] == contenu[40_000:80_000]


def test_lire_coupe_une_ligne_a_2000_caracteres_entiers(commun):
    chemin = commun.fichier("longue", ("€" * 2500 + "\nsuite\n").encode())
    lu = commun.appeler("lire", chemin=chemin)
    assert lu["texte"].startswith("€" * 2000)
    assert "€" * 2001 not in lu["texte"] and "\ufffd" not in lu["texte"]
    assert lu["texte"].endswith("\nsuite\n")
    assert (lu["fin"], lu["reste"]) == (2, False)


def test_lire_dit_qu_une_ligne_a_ete_coupee(commun):
    """Arbitrage (d) du registre. La forme est libre : la reponse doit seulement se
    distinguer de celle d'un fichier dont la ligne s'arrete vraiment la."""
    entiere = commun.fichier("entiere", b"x" * 2000 + b"\nsuite\n")
    longue = commun.fichier("longue", b"x" * 5000 + b"\nsuite\n")
    reponses = [commun.appeler("lire", chemin=c) for c in (entiere, longue)]
    assert reponses[0]["texte"] == "x" * 2000 + "\nsuite\n"
    assert reponses[0] != reponses[1], "ligne coupee sans le dire"


def test_lire_remplace_l_utf8_invalide_et_refuse_l_octet_nul(commun):
    chemin = commun.fichier("latin", b"caf\xe9 \xff\nok\n")
    assert commun.appeler("lire", chemin=chemin)["texte"] == "caf\ufffd \ufffd\nok\n"
    # Le second nul est au-dela des caracteres rendus de sa ligne.
    for contenu in (b"a\0b\n", b"x" * 100_000 + b"\0\n"):
        chemin = commun.fichier("nul", contenu)
        assert commun.refus("lire", chemin=chemin) == "pas_du_texte"


@pytest.mark.parametrize(
    ("contenu", "texte", "fins", "bom", "illisibles"),
    [
        (b"", "", "lf", False, 0),
        (b"sans fin", "sans fin", "lf", False, 0),
        (b"a\nb\n", "a\nb\n", "lf", False, 0),
        (b"a\r\nb\r\n", "a\nb\n", "crlf", False, 0),
        (b"a\r\nb", "a\nb", "crlf", False, 0),
        (b"a\r\nb\n", "a\nb\n", "melangees", False, 0),
        (b"a\rb\n", None, "melangees", False, 0),
        (b"a\rb", None, "melangees", False, 0),
        (b"\xef\xbb\xbfa\r\n", "a\n", "crlf", True, 0),
        (b"\xef\xbb\xbf", "", "lf", True, 0),
        # Un BOM ailleurs qu'en tete n'en est pas un : il reste dans le texte.
        (b"a\n\xef\xbb\xbfb\n", "a\n\ufeffb\n", "lf", False, 0),
        ("H\xe9l\xe8ne\n".encode("latin-1"), "H\ufffdl\ufffdne\n", "lf", False, 2),
        # Un vrai U+FFFD n'est pas un octet illisible.
        ("\ufffd\n".encode(), "\ufffd\n", "lf", False, 0),
        # Un caractere coupe : chacun de ses octets est illisible.
        (b"\xe2\x82\n", "\ufffd\ufffd\n", "lf", False, 2),
    ],
)
def test_h8_lire_dit_ce_qu_il_ne_montre_pas(
    commun, contenu, texte, fins, bom, illisibles
):
    lu = commun.appeler("lire", chemin=commun.fichier("cache", contenu))
    assert (lu["fins"], lu["bom"], lu["illisibles"]) == (fins, bom, illisibles)
    if texte is not None:
        assert lu["texte"] == texte


def test_h8_les_octets_illisibles_comptes_sont_ceux_des_lignes_rendues(commun):
    chemin = commun.fichier("latin", b"\xe9\n\xe9\xe9\n\xe9\xe9\xe9\n")
    for debut, lignes, attendu in ((1, 1, 1), (2, 1, 2), (2, 2, 5), (4, 1, 0)):
        lu = commun.appeler("lire", chemin=chemin, debut=debut, lignes=lignes)
        assert lu["illisibles"] == attendu, (debut, lignes)


@pytest.mark.parametrize("longueur", [100, 8100, 65534, 65535, 131071])
def test_t2_un_crlf_a_cheval_sur_une_borne_reste_un_crlf(commun, longueur):
    chemin = commun.fichier("longue", b"x" * longueur + b"\r\nb\r\n")
    assert commun.appeler("lire", chemin=chemin)["fins"] == "crlf"


@pytest.mark.parametrize("longueur", [9000, 65535, 131071])
@pytest.mark.parametrize("fin", [b"\n", b"\r\n", b""])
def test_t2_un_retour_seul_loin_dans_une_ligne_est_dit(commun, longueur, fin):
    chemin = commun.fichier("retour", b"x" * longueur + b"\ry" + fin)
    assert commun.appeler("lire", chemin=chemin)["fins"] == "melangees"


@pytest.mark.parametrize(
    ("contenu", "illisibles"),
    [
        (b"x" * 3000 + b"\xe9\n", 1),
        (b"x" * 100_000 + b"\xe9" * 3 + b"x" * 100_000 + b"\xe9\ny\n", 4),
        # Fin de fichier au milieu d'un caractere, loin dans la derniere ligne.
        (b"x" * 70_000 + b"\xe2\x82", 2),
        # Un caractere valide a cheval sur deux morceaux n'est pas illisible.
        (b"x" * 65535 + "\xe9".encode() + b"\n", 0),
    ],
)
def test_t3_les_octets_illisibles_de_la_partie_coupee_sont_comptes(
    commun, contenu, illisibles
):
    lu = commun.appeler("lire", chemin=commun.fichier("coupee", contenu))
    assert lu["illisibles"] == illisibles


def poser_speciaux(banc: Banc) -> list[Path]:
    fifo = banc.dossier / "fifo"
    if not fifo.exists():
        os.mkfifo(fifo)
        (banc.dossier / "lien-fifo").symlink_to(fifo)
    return [
        *(fifo, banc.dossier / "lien-fifo", banc.dossier, banc.prise),
        *(Path("/dev/null"), Path("/dev/zero")),
    ]


def test_lire_ni_fifo_ni_peripherique_ni_repertoire_sans_bloquer(commun):
    for chemin in poser_speciaux(commun):
        depart = time.monotonic()
        assert commun.refus("lire", chemin=chemin) == "pas_un_fichier", chemin
        assert time.monotonic() - depart < 20


@pytest.mark.parametrize(
    ("op", "champs"),
    [("lire", {}), ("remplacer", {"ancien": "a", "nouveau": "b"})],
)
def test_fichier_introuvable(commun, op, champs):
    absent = commun.dossier / "absent"
    assert commun.refus(op, chemin=absent, **champs) == "introuvable"
    assert not absent.exists()


# --- Images et PDF ------------------------------------------------------------------


def png(largeur: int, hauteur: int, bruit: bool = False) -> bytes:
    def bloc(nom: bytes, donnees: bytes) -> bytes:
        somme = struct.pack(">I", zlib.crc32(nom + donnees))
        return struct.pack(">I", len(donnees)) + nom + donnees + somme

    ligne = b"\x20\x80\xc0" * largeur
    pixels = b"".join(
        b"\0" + (os.urandom(3 * largeur) if bruit else ligne) for _ in range(hauteur)
    )
    entete = struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + bloc(b"IHDR", entete)
        + bloc(b"IDAT", zlib.compress(pixels, 1))
        + bloc(b"IEND", b"")
    )


def pdf(pages: int) -> bytes:
    enfants = " ".join(f"{4 + 2 * n} 0 R" for n in range(pages))
    objets = [
        "<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Count {pages}/Kids[{enfants}]>>",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    for numero in range(1, pages + 1):
        trace = f"BT /F1 24 Tf 20 100 Td (page numero {numero}) Tj ET"
        objets.append(
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Resources"
            f"<</Font<</F1 3 0 R>>>>/Contents {len(objets) + 2} 0 R>>"
        )
        objets.append(f"<</Length {len(trace)}>>stream\n{trace}\nendstream")
    corps, places = b"%PDF-1.4\n", []
    for numero, objet in enumerate(objets, start=1):
        places.append(len(corps))
        corps += f"{numero} 0 obj\n{objet}\nendobj\n".encode()
    table = "".join(f"{place:010} 00000 n \n" for place in places)
    fin = (
        f"xref\n0 {len(objets) + 1}\n0000000000 65535 f \n{table}"
        f"trailer\n<</Size {len(objets) + 1}/Root 1 0 R>>\n"
        f"startxref\n{len(corps)}\n%%EOF\n"
    )
    return corps + fin.encode()


def cotes(format_: str, donnees: bytes) -> tuple[int, int]:
    """Largeur et hauteur, lues dans l'image ; echoue si la signature ment."""
    if format_ == "png":
        assert donnees.startswith(b"\x89PNG\r\n\x1a\n")
        return struct.unpack(">II", donnees[16:24])
    assert format_ == "jpeg" and donnees.startswith(b"\xff\xd8\xff")
    place = 2
    while True:
        marque, longueur = struct.unpack(">HH", donnees[place : place + 4])
        if marque in (0xFFC0, 0xFFC1, 0xFFC2):
            hauteur, largeur = struct.unpack(">HH", donnees[place + 5 : place + 9])
            return largeur, hauteur
        place += 2 + longueur


def verifier_image(image: dict, page: int | None) -> tuple[int, int]:
    assert image.keys() == {"format", "donnees", "page"} and image["page"] == page
    donnees = base64.b64decode(image["donnees"], validate=True)
    assert len(donnees) <= MIO
    dimensions = cotes(image["format"], donnees)
    assert max(dimensions) <= 1568
    return dimensions


def exiger_outils(*noms: str) -> None:
    for nom in noms:
        if shutil.which(nom, path=CHEMIN_SYSTEME) is None:
            pytest.skip(f"{nom} absent")


def exiger_imagemagick() -> None:
    if not any(shutil.which(n, path=CHEMIN_SYSTEME) for n in ("magick", "convert")):
        pytest.skip("ImageMagick absent")


def test_lire_une_image_la_reduit_a_1568_px(commun):
    exiger_imagemagick()
    # Le nom ment : seul le contenu decide.
    for (largeur, hauteur), attendu in (((3136, 400), (1568, 200)), ((40, 30),) * 2):
        chemin = commun.fichier("image.txt", png(largeur, hauteur))
        lu = commun.appeler("lire", chemin=chemin)
        assert (lu["type"], lu["pages"], len(lu["images"])) == ("images", None, 1)
        assert verifier_image(lu["images"][0], None) == attendu


def test_lire_une_image_lourde_tient_en_1_mio(commun):
    exiger_imagemagick()
    source = png(1200, 1200, bruit=True)
    assert len(source) > MIO
    lu = commun.appeler("lire", chemin=commun.fichier("bruit.png", source))
    verifier_image(lu["images"][0], None)


def test_lire_un_pdf_en_texte_puis_en_images(commun):
    exiger_outils("pdftotext", "pdfinfo", "pdftoppm")
    chemin = commun.fichier("doc.pdf", pdf(4))
    lu = commun.appeler("lire", chemin=chemin)
    assert (lu["type"], lu["pages"]) == ("texte", 4)
    assert [f"page numero {n}" in lu["texte"] for n in (1, 4, 5)] == [True, True, False]
    lu = commun.appeler("lire", chemin=chemin, pages="2-4")
    assert (lu["type"], lu["pages"]) == ("images", 4)
    for image, page in zip(lu["images"], (2, 3, 4), strict=True):
        verifier_image(image, page)
    lu = commun.appeler("lire", chemin=chemin, pages="1")
    assert [i["page"] for i in lu["images"]] == [1]


def test_pages_sur_autre_chose_qu_un_pdf(commun):
    for contenu in (b"texte\n", png(10, 10)):
        chemin = commun.fichier("autre.pdf", contenu)
        assert commun.refus("lire", chemin=chemin, pages="1") == "argument_invalide"


def tiff(tailles: list[tuple[int, int]], bruit: bool = False) -> bytes:
    """Une page grise par taille, sans compression : la forme d'un courrier numerise."""
    contenu = b"II*\0" + struct.pack("<I", 8)
    for rang, (largeur, hauteur) in enumerate(tailles, start=1):
        pixels = (os.urandom if bruit else b"\x80".__mul__)(largeur * hauteur)
        champs = [
            *((256, 4, largeur), (257, 4, hauteur), (258, 3, 8), (259, 3, 1)),
            *((262, 3, 1), (277, 3, 1), (278, 4, hauteur), (279, 4, len(pixels))),
        ]
        debut = len(contenu) + 2 + 12 * (len(champs) + 1) + 4
        champs.append((273, 4, debut))
        contenu += struct.pack("<H", len(champs))
        for etiquette, genre, valeur in sorted(champs):
            contenu += struct.pack("<HHII", etiquette, genre, 1, valeur)
        pixels += b"\0" * (len(pixels) % 2)
        suivante = 0 if rang == len(tailles) else debut + len(pixels)
        contenu += struct.pack("<I", suivante) + pixels
    return contenu


def test_h8_une_image_de_plusieurs_pages_le_dit_et_les_rend_a_la_demande(commun):
    exiger_imagemagick()
    tailles = [(40, 30), (50, 30), (60, 30), (70, 30)]
    chemin = commun.fichier("courrier", tiff(tailles))
    for pages, rendues in ((None, [1]), ("2", [2]), ("2-4", [2, 3, 4]), ("4-6", [4])):
        champs = {} if pages is None else {"pages": pages}
        lu = commun.appeler("lire", chemin=chemin, **champs)
        assert (lu["type"], lu["pages"]) == ("images", 4), pages
        for image, page in zip(lu["images"], rendues, strict=True):
            assert verifier_image(image, page) == tailles[page - 1]
    assert commun.refus("lire", chemin=chemin, pages="5") == "argument_invalide"
    # Une seule page : rien a annoncer, rien a demander.
    chemin = commun.fichier("seule", tiff(tailles[:1]))
    lu = commun.appeler("lire", chemin=chemin)
    assert lu["pages"] is None and verifier_image(lu["images"][0], None) == (40, 30)
    assert commun.refus("lire", chemin=chemin, pages="1") == "argument_invalide"


def test_outil_desinstalle_dit_le_paquet_a_reinstaller(arret):
    (arret.outils / "bash").symlink_to(shutil.which("bash"))
    arret.demarrer(chemin=str(arret.outils))
    document = arret.fichier("doc.pdf", pdf(1))
    for champs, paquet in (
        ({"chemin": arret.fichier("i.png", png(10, 10))}, "imagemagick"),
        ({"chemin": document}, "poppler-utils"),
        ({"chemin": document, "pages": "1"}, "poppler-utils"),
    ):
        reponse = arret.requete("lire", **champs)
        assert (reponse["ok"], reponse["erreur"]) == (False, "outil_absent")
        assert paquet in reponse["detail"]
    assert arret.appeler("lire", chemin=arret.fichier("t", b"t\n"))["texte"] == "t\n"


def test_une_conversion_trop_longue_rend_delai_et_ne_laisse_rien(arret):
    numero = arret.base / "numero"
    for nom in ("magick", "convert"):
        faux = arret.outils / nom
        faux.write_text(f"#!/bin/sh\necho $$ >{numero}\nexec sleep 100\n")
        faux.chmod(0o755)
    arret.demarrer(chemin=f"{arret.outils}:{CHEMIN_SYSTEME}", DELAI_FICHIER=2.0)
    chemin = arret.fichier("i.png", png(10, 10))
    assert arret.refus("lire", chemin=chemin) == "delai"
    outil = int(numero.read_text())
    attendre(lambda: not vivant(outil), "la mort de l'outil")


# --- Ecrire -------------------------------------------------------------------------

NOM_VERSION = re.compile(r"\d{8}T\d{6}\.\d{6}")


def test_ecrire_un_fichier_neuf_cree_ses_parents(banc):
    chemin = banc.dossier / "a" / "b" / "neuf.txt"
    recu = banc.appeler("ecrire", chemin=chemin, contenu="é\r\n")
    assert recu == {"ok": True, "taille": 4, "version": None, "sans_version": "neuf"}
    assert chemin.read_bytes() == "é\r\n".encode()
    assert [p.name for p in chemin.parent.iterdir()] == ["neuf.txt"]
    assert banc.versions_de(chemin) == []
    vide = banc.appeler("ecrire", chemin=banc.dossier / "vide", contenu="")
    assert (vide["taille"], vide["sans_version"]) == (0, "neuf")


def test_remplacer_un_fichier_garde_son_mode_et_l_ancien_contenu(banc):
    chemin = banc.fichier("script", b"avant \xff\0")
    chemin.chmod(0o751)
    recu = banc.appeler("ecrire", chemin=chemin, contenu="apres")
    assert chemin.read_bytes() == b"apres"
    assert stat.S_IMODE(chemin.stat().st_mode) == 0o751
    version = Path(recu["version"])
    assert banc.versions_de(chemin) == [version]
    assert version.read_bytes() == b"avant \xff\0"
    assert NOM_VERSION.fullmatch(version.name)
    quand = datetime.strptime(version.name, "%Y%m%dT%H%M%S.%f").replace(tzinfo=UTC)
    assert abs(datetime.now(UTC) - quand) < timedelta(minutes=5)
    assert banc.contenu_dossier() == ["script"]


def test_contenu_identique_pas_de_version(banc):
    chemin = banc.fichier("f", b"meme")
    recu = banc.appeler("ecrire", chemin=chemin, contenu="meme")
    assert (recu["version"], recu["sans_version"]) == (None, "identique")
    champs = {"chemin": chemin, "ancien": "me", "nouveau": "me", "tout": True}
    recu = banc.appeler("remplacer", **champs)
    assert (recu["version"], recu["sans_version"]) == (None, "identique")
    assert banc.versions_de(chemin) == [] and chemin.read_bytes() == b"meme"


def test_un_lien_est_suivi_et_reste_un_lien(banc):
    cible = banc.fichier("cible", b"avant")
    lien = banc.dossier / "lien"
    lien.symlink_to("relais")
    (banc.dossier / "relais").symlink_to(cible)
    recu = banc.appeler("ecrire", chemin=lien, contenu="milieu")
    assert Path(recu["version"]).parent == Path(f"{banc.versions}{cible}")
    banc.appeler("remplacer", chemin=lien, ancien="milieu", nouveau="apres")
    assert lien.is_symlink() and os.readlink(lien) == "relais"
    assert cible.read_bytes() == b"apres" and not cible.is_symlink()
    pendant = banc.dossier / "pendant"
    pendant.symlink_to(banc.dossier / "x" / "neuf")
    banc.appeler("ecrire", chemin=pendant, contenu="n")
    assert pendant.is_symlink()
    assert (banc.dossier / "x" / "neuf").read_bytes() == b"n"


def test_ni_fifo_ni_repertoire_ni_peripherique_ne_se_remplacent(commun):
    champs = {"ancien": "a", "nouveau": "b"}
    for chemin in poser_speciaux(commun):
        if chemin.is_relative_to("/dev") and os.geteuid() == 0:
            # Root et un defaut suffiraient a remplacer le vrai peripherique.
            continue
        avant = chemin.lstat()
        assert commun.refus("ecrire", chemin=chemin, contenu="a") == "pas_un_fichier"
        assert commun.refus("remplacer", chemin=chemin, **champs) == "pas_un_fichier"
        assert (chemin.lstat().st_ino, chemin.lstat().st_mode) == (
            avant.st_ino,
            avant.st_mode,
        )
    absent = f"{commun.dossier}/absent/"
    assert commun.refus("ecrire", chemin=absent, contenu="a") == "pas_un_fichier"


def test_contenu_de_5_mio_au_plus(banc):
    chemin = banc.dossier / "gros"
    assert banc.refus("ecrire", chemin=chemin, contenu="é" * (5 * MIO // 2) + "a") == (
        "trop_grand"
    )
    assert not chemin.exists()
    assert banc.appeler("ecrire", chemin=chemin, contenu="a" * 5 * MIO)["taille"] == (
        5 * MIO
    )
    trop = "a" * (5 * MIO + 1)
    champs = {"chemin": chemin, "ancien": "b"}
    assert banc.refus("remplacer", **champs, nouveau=trop) == "trop_grand"
    assert chemin.stat().st_size == 5 * MIO


def test_un_lecteur_ne_voit_jamais_un_contenu_partiel(banc):
    contenus = [lettre * MIO for lettre in "ab"]
    chemin = banc.fichier("f", contenus[0].encode())
    fini = threading.Event()
    vus = set()

    def lecteur():
        while not fini.is_set():
            lu = chemin.read_bytes()
            vus.add((len(lu), lu[:1], lu[-1:]))

    with ThreadPoolExecutor(1) as fils:
        lecture = fils.submit(lecteur)
        try:
            for tour in range(1, 11):
                banc.appeler("ecrire", chemin=chemin, contenu=contenus[tour % 2])
        finally:
            fini.set()
        lecture.result()
    assert vus and vus <= {(MIO, b"a", b"a"), (MIO, b"b", b"b")}


@pytest.mark.parametrize("zone", ["partage", "versions"])
def test_disque_plein_laisse_l_ancien_contenu_intact(arret, zone):
    arret.demarrer(injection=DISQUE_PLEIN, zone=arret.base / zone)
    chemin = arret.fichier("f", b"ancien contenu")
    arret.temoin.touch()
    assert arret.refus("ecrire", chemin=chemin, contenu="neuf") == "disque_plein"
    champs = {"chemin": chemin, "ancien": "ancien", "nouveau": "nouveau"}
    assert arret.refus("remplacer", **champs) == "disque_plein"
    assert chemin.read_bytes() == b"ancien contenu"
    # Aucun provisoire oublie : il prendrait la place qui manque.
    assert arret.contenu_dossier() == ["f"]
    assert arret.appeler("lire", chemin=chemin)["texte"] == "ancien contenu"
    arret.temoin.unlink()
    assert arret.appeler("ecrire", chemin=chemin, contenu="neuf")["version"]
    assert chemin.read_bytes() == b"neuf"


def test_un_fsync_en_echec_fait_echouer_l_ecriture_avant_le_remplacement(arret):
    arret.demarrer(injection=FSYNC_EN_PANNE)
    chemin = arret.fichier("f", b"ancien")
    arret.temoin.touch()
    for cible in (chemin, arret.dossier / "neuf"):
        assert arret.refus("ecrire", chemin=cible, contenu="x") == "interne"
    assert chemin.read_bytes() == b"ancien"
    assert arret.contenu_dossier() == ["f"]


# --- Remplacer ----------------------------------------------------------------------


def test_remplacer_une_occurrence_ou_toutes(banc):
    chemin = banc.fichier("f", "un été, deux étés\n".encode())
    champs = {"chemin": chemin, "ancien": "deux", "nouveau": "trois"}
    recu = banc.appeler("remplacer", **champs)
    assert recu["remplacements"] == 1
    assert Path(recu["version"]).read_text() == "un été, deux étés\n"
    recu = banc.appeler("remplacer", chemin=chemin, ancien="été", nouveau="", tout=True)
    assert recu["remplacements"] == 2
    assert chemin.read_text() == "un , trois s\n"
    assert len(banc.versions_de(chemin)) == 2


@pytest.mark.parametrize(
    ("contenu", "ancien", "tout", "code"),
    [
        (b"abc", "x", False, "ancien_absent"),
        (b"abc", "x", True, "ancien_absent"),
        (b"", "x", False, "ancien_absent"),
        (b"abc", "ABC", False, "ancien_absent"),
        (b"a b a", "a", False, "ancien_multiple"),
        # Deux places possibles qui se chevauchent : ambigu aussi.
        (b"aaa", "aa", False, "ancien_multiple"),
        (b"a\xff", "a", False, "pas_du_texte"),
        (b"a\0", "a", False, "pas_du_texte"),
    ],
)
def test_remplacer_refuse_et_laisse_le_fichier_inchange(
    banc, contenu, ancien, tout, code
):
    chemin = banc.fichier("f", contenu)
    champs = {"chemin": chemin, "ancien": ancien, "nouveau": "n", "tout": tout}
    assert banc.refus("remplacer", **champs) == code
    assert chemin.read_bytes() == contenu
    assert banc.versions_de(chemin) == []


@pytest.mark.parametrize(
    ("avant", "ancien", "nouveau", "apres"),
    [
        # Tout en CRLF : ce que `lire` a montre en LF se retrouve, et le reste en CRLF.
        (b"a\r\nb\r\nc\r\n", "a\nb", "x\ny\nz", b"x\r\ny\r\nz\r\nc\r\n"),
        (b"a\r\nb\r\n", "a\r\nb", "x\r\ny", b"x\r\ny\r\n"),
        (b"a\nb\n", "a\nb", "x\ny", b"x\ny\n"),
        # Melange : rien d'autre que le passage vise ne bouge.
        (b"a\r\nb\nc\r\n", "b", "x", b"a\r\nx\nc\r\n"),
        (b"a\r\nsans fin", "sans", "x", b"a\r\nx fin"),
        # H8 : `lire` a montre « a / b », le passage se trouve quelle que soit sa fin.
        (b"a\r\nb\nc\r\nd\n", "a\nb", "x\ny", b"x\r\ny\nc\r\nd\n"),
        (b"a\nb\r\nc\n", "a\nb\nc", "x", b"x\n"),
        (b"a\rb\rc\n", "a\nb", "x", b"x\rc\n"),
        (b"a\rb\nc\r\n", "c", "x", b"a\rb\nx\r\n"),
        # Passage sans fin de ligne : la plus frequente du fichier.
        (b"a\r\nb\r\nc\nd", "d", "x\ny", b"a\r\nb\r\nc\nx\r\ny"),
        (b"a\r\nb\nc\nd", "d", "x\ny", b"a\r\nb\nc\nx\ny"),
        (b"\xef\xbb\xbfa\r\nb\n", "a\nb", "x", b"\xef\xbb\xbfx\n"),
    ],
)
def test_remplacer_preserve_les_fins_de_ligne(banc, avant, ancien, nouveau, apres):
    chemin = banc.fichier("f", avant)
    banc.appeler("remplacer", chemin=chemin, ancien=ancien, nouveau=nouveau)
    assert chemin.read_bytes() == apres


def test_h8_tout_remplacer_dans_un_fichier_aux_fins_melangees(banc):
    chemin = banc.fichier("f", b"a\r\nb\n1\ra\nb\r\n2\na\rb")
    champs = {"ancien": "a\nb", "nouveau": "x\ny", "tout": True}
    assert banc.appeler("remplacer", chemin=chemin, **champs)["remplacements"] == 3
    assert chemin.read_bytes() == b"x\r\ny\n1\rx\ny\r\n2\nx\ry"
    assert banc.refus("remplacer", chemin=chemin, ancien="y\n", nouveau="z") == (
        "ancien_multiple"
    )


def remplacer_naif(contenu: bytes, ancien: bytes, nouveau: bytes, tout: bool):
    """Reference lente, ecrite depuis le protocole : code du refus, ou l'ensemble des
    contenus permis (plusieurs si deux fins de ligne sont aussi frequentes)."""

    def unites(octets: bytes) -> list[bytes]:
        # Un `\\r` dans le fichier, et toute fin de ligne en vaut une autre.
        motif = rb"\r\n|[\s\S]" if b"\r" in contenu else rb"[\s\S]"
        return re.findall(motif, octets)

    def normales(suite: list[bytes]) -> list[bytes]:
        if b"\r" not in contenu:
            return suite
        return [b"\n" if u in (b"\r\n", b"\r") else u for u in suite]

    brutes, cherche, pose = unites(contenu), unites(ancien), unites(nouveau)
    vues, cherche, pose = normales(brutes), normales(cherche), normales(pose)
    places = [i for i in range(len(vues)) if vues[i : i + len(cherche)] == cherche]
    if not places:
        return "ancien_absent"
    if not tout and len(places) > 1:
        return "ancien_multiple"
    formes = (b"\n", b"\r", b"\r\n")
    fins = [u for u in brutes if u in formes]
    courantes = {
        f for f in formes if fins.count(f) == max(fins.count(g) for g in formes)
    }
    permis = set()
    for courante in courantes if fins else {b"\n"}:
        rendu, i = [], 0
        while i < len(brutes):
            if vues[i : i + len(cherche)] != cherche:
                rendu.append(brutes[i])
                i += 1
                continue
            siennes = [u for u in brutes[i : i + len(cherche)] if u in formes]
            derniere = courante
            for unite in pose:
                if unite == b"\n":
                    derniere = siennes.pop(0) if siennes else derniere
                    unite = derniere
                rendu.append(unite)
            i += len(cherche)
        permis.add(b"".join(rendu))
    return permis


def test_u2_remplacer_egale_une_reference_naive_sur_des_fins_melangees(banc):
    """Tirage a graine fixe ; petits alphabets, pour que passages, chevauchements et
    fins de ligne a cheval se rencontrent souvent."""
    tirage = random.Random(20261228)
    fins = ([b"\n"], [b"\r\n"], [b"\n", b"\r\n"], [b"\n", b"\r\n", b"\r"])
    issues = {"ancien_absent": 0, "ancien_multiple": 0, "remplace": 0}

    def tirer(alphabet: list[bytes], minimum: int, maximum: int) -> bytes:
        combien = tirage.randint(minimum, maximum)
        return b"".join(tirage.choice(alphabet) for _ in range(combien))

    for rang in range(1500):
        siennes = tirage.choice(fins)
        contenu = tirer([b"a", b"a", "\xe9".encode(), *siennes, *siennes], 0, 14)
        ancien = tirer([b"a", "\xe9".encode(), b"\n", b"\r\n", b"\r"], 1, 3)
        nouveau = tirer([b"a", b"c", b"\n", b"\r\n"], 0, 4)
        tout = tirage.random() < 0.5
        attendu = remplacer_naif(contenu, ancien, nouveau, tout)
        chemin = banc.fichier("f", contenu)
        recu = banc.requete(
            "remplacer",
            chemin=chemin,
            ancien=ancien.decode(),
            nouveau=nouveau.decode(),
            tout=tout,
        )
        cas = (contenu, ancien, nouveau, tout)
        if recu["ok"]:
            issues["remplace"] += 1
            assert chemin.read_bytes() in attendu, cas
        else:
            issues[recu["erreur"]] += 1
            assert recu["erreur"] == attendu, cas
            assert chemin.read_bytes() == contenu, cas
        if rang % 100 == 0:
            # Chaque ecriture parcourt les versions gardees : le banc y passerait.
            shutil.rmtree(banc.versions, ignore_errors=True)
    # Temoin : chaque issue est vraiment exercee.
    assert min(issues.values()) > 150, issues


# --- U2 : memoire et bornes de `remplacer` ------------------------------------------


def plafonner(banc: Banc) -> int:
    """Executeur sous 3 Gio d'adresses : une regression rend une erreur, elle ne prend
    pas la memoire du poste. Rend son PID."""
    pid = banc.fils()
    resource.prlimit(pid, resource.RLIMIT_AS, (3 * 1024 * MIO,) * 2)
    return pid


EMOJI = "\U0001f600"
PIRES = {
    # Lignes vides : le plus de fins de ligne par octet.
    "crlf-un-passage": (b"\r\n" * (5 * MIO // 2 - 4) + b"UNIQUE\r\n", "UNIQUE", "x"),
    "crlf-tout-le-fichier": (
        *(b"\r\n" * (5 * MIO // 2), "\n" * (5 * MIO // 2)),
        "\n" * (5 * MIO // 2 - 1) + "x",
    ),
    # Un seul emoji fait passer chaque texte decode a 4 octets par caractere.
    "emoji": (
        EMOJI.encode() + b"a" * (5 * MIO - 6) + b"\r\n",
        *(EMOJI + "a" * (5 * MIO - 6), "\U0001f601" + "b" * (5 * MIO - 6)),
    ),
    "cent-mille": (b"X\r\n" * 100_000 + b"\r\n" * (2 * MIO), "X", "YY"),
}


@pytest.mark.parametrize("cas", PIRES)
def test_u2_le_pire_remplacer_permis_tient_sous_200_mio(arret, cas):
    """200 Mio : contrat U2. Mesure : 109 au pire ; 227 a 295 si la normalisation
    passe par une expression rationnelle, comme avant."""
    contenu, ancien, nouveau = PIRES[cas]
    assert len(contenu) <= 5 * MIO
    arret.demarrer()
    executeur = plafonner(arret)
    chemin = arret.fichier("f", contenu)
    champs = {"ancien": ancien, "nouveau": nouveau, "tout": cas == "cent-mille"}
    recu = arret.appeler("remplacer", chemin=chemin, **champs)
    assert recu["remplacements"] == (100_000 if cas == "cent-mille" else 1)
    assert Path(recu["version"]).stat().st_size == len(contenu)
    assert memoire(executeur) < 200 * KIO


@pytest.mark.parametrize("fin", [b"\n", b"\r\n"])
def test_u2_cent_mille_occurrences_et_pas_une_de_plus(banc, fin):
    champs = {"ancien": "X", "nouveau": "YZ", "tout": True}
    contenu = (b"X" + fin) * 100_001
    chemin = banc.fichier("f", contenu)
    assert banc.refus("remplacer", chemin=chemin, **champs) == "trop_grand"
    assert chemin.read_bytes() == contenu and banc.versions_de(chemin) == []
    chemin.write_bytes((b"X" + fin) * 100_000)
    recu = banc.appeler("remplacer", chemin=chemin, **champs)
    assert recu["remplacements"] == 100_000
    assert chemin.read_bytes() == (b"YZ" + fin) * 100_000


@pytest.mark.parametrize("fin", [b"\n", b"\r\n"])
def test_u2_fichier_et_resultat_de_5_mio_au_plus(banc, fin):
    """Le resultat aussi : sinon `remplacer` ferait un fichier qu'il ne relit plus."""
    corps = b"Z" + fin
    juste = corps + b"a" * (5 * MIO - len(corps))
    chemin = banc.fichier("f", juste)
    champs = {"chemin": chemin, "ancien": "Z"}
    assert banc.refus("remplacer", **champs, nouveau="YY") == "trop_grand"
    assert chemin.read_bytes() == juste and banc.versions_de(chemin) == []
    banc.appeler("remplacer", **champs, nouveau="Y")
    assert chemin.read_bytes() == b"Y" + juste[1:]
    chemin.write_bytes(juste + b"a")
    # Meme pour le raccourcir : c'est la lecture qui est bornee.
    assert banc.refus("remplacer", **champs, nouveau="") == "trop_grand"
    assert chemin.stat().st_size == 5 * MIO + 1
    chemin.write_bytes(juste[:-1])
    banc.appeler("remplacer", **champs, nouveau="YY")
    assert chemin.stat().st_size == 5 * MIO


def test_quarante_refus_ne_retiennent_ni_requete_ni_fichier(banc):
    """Un refus gardait la pile de `remplacer`, donc le fichier et la requete, jusqu'au
    prochain passage du ramasse-miettes."""
    executeur = plafonner(banc)
    contenu = EMOJI.encode() + b"a" * MIO
    chemin = banc.fichier("f", contenu)
    champs = {"ancien": EMOJI + "z" * MIO, "nouveau": EMOJI + "b" * MIO}

    def refuser(combien: int) -> int:
        for _ in range(combien):
            assert banc.refus("remplacer", chemin=chemin, **champs) == "ancien_absent"
        return memoire(executeur)

    chaud = refuser(5)
    # Chaque refus retenu coutait au moins les 3 Mio d'octets de sa demande.
    assert refuser(40) - chaud < 40 * KIO
    assert chemin.read_bytes() == contenu


# --- H4 : un fichier qui change pendant l'operation -----------------------------------

DEPART = b"depart\nTITRE\n"


def ouvrir_a_l_intrus(banc: Banc, modes: list[str]) -> Path:
    """Fichier que l'injection `INTRUS` modifie a chaque essai, un mode par essai."""
    chemin = banc.fichier("journal", DEPART)
    # Date ancienne : une ecriture sur place se voit, quel que soit le pas de l'horloge.
    os.utime(chemin, (1_700_000_000, 1_700_000_000))
    banc.demarrer(injection=INTRUS, zone=chemin)
    banc.temoin.write_text(" ".join(modes))
    return chemin


INTRUSIONS = {
    "ajout": DEPART + b"ligne 1\n",
    # Meme date et meme inode : seule la taille le dit.
    "ajout-date": DEPART + b"ligne 1\n",
    "sur-place": DEPART.replace(b"depart", b"DEPART"),
    "echange": DEPART.replace(b"depart", b"DEPART"),
}


@pytest.mark.parametrize("mode", INTRUSIONS)
@pytest.mark.parametrize("op", ["remplacer", "ecrire"])
def test_h4_ce_qu_un_script_ecrit_pendant_l_operation_n_est_pas_perdu(arret, op, mode):
    chemin = ouvrir_a_l_intrus(arret, [mode])
    if op == "remplacer":
        champs = {"ancien": "TITRE", "nouveau": "NEUF"}
        attendu = INTRUSIONS[mode].replace(b"TITRE", b"NEUF")
    else:
        champs, attendu = {"contenu": "neuf"}, b"neuf"
    recu = arret.appeler(op, chemin=chemin, **champs)
    assert arret.temoin.read_text() == "", "l'intrusion n'a pas eu lieu"
    assert chemin.read_bytes() == attendu
    # Une seule version, et c'est bien le contenu remplace, intrusion comprise.
    assert arret.versions_de(chemin) == [Path(recu["version"])]
    assert Path(recu["version"]).read_bytes() == INTRUSIONS[mode]
    assert arret.contenu_dossier() == ["journal"]


@pytest.mark.parametrize("op", ["remplacer", "ecrire"])
def test_h4_trois_essais_puis_refus_sans_rien_changer(arret, op):
    chemin = ouvrir_a_l_intrus(arret, ["ajout"] * 5)
    champs = (
        {"ancien": "TITRE", "nouveau": "NEUF"}
        if op == "remplacer"
        else {"contenu": "neuf"}
    )
    assert arret.refus(op, chemin=chemin, **champs) == "occupe"
    assert chemin.read_bytes() == DEPART + b"ligne 5\nligne 4\nligne 3\n"
    assert arret.versions_de(chemin) == []
    assert arret.contenu_dossier() == ["journal"]
    # Le fichier au repos, la meme demande passe.
    arret.temoin.unlink()
    arret.appeler(op, chemin=chemin, **champs)


def test_h4_un_fichier_apparu_pendant_ecrire_garde_une_version(arret):
    chemin = ouvrir_a_l_intrus(arret, ["ajout"])
    chemin.unlink()
    recu = arret.appeler("ecrire", chemin=chemin, contenu="neuf")
    assert recu["sans_version"] is None
    assert Path(recu["version"]).read_bytes() == b"ligne 1\n"
    assert chemin.read_bytes() == b"neuf"


def test_remplacements_concurrents_aucun_n_est_perdu(banc):
    chemin = banc.fichier("f", b"".join(b"<%d>\n" % n for n in range(24)))

    def remplacer(numero):
        champs = {"ancien": f"<{numero}>", "nouveau": f"[{numero}]"}
        return banc.appeler("remplacer", chemin=chemin, **champs)["version"]

    with ThreadPoolExecutor(6) as fils:
        versions = list(fils.map(remplacer, range(24)))
    assert chemin.read_text() == "".join(f"[{n}]\n" for n in range(24))
    assert len(set(versions)) == 24


# --- Versions precedentes -----------------------------------------------------------


def test_copie_impossible_l_ecriture_est_refusee(banc):
    chemin = banc.fichier("f", b"ancien")
    shutil.rmtree(banc.versions, ignore_errors=True)
    banc.versions.write_bytes(b"pas un repertoire")
    assert not banc.requete("ecrire", chemin=chemin, contenu="neuf")["ok"]
    champs = {"chemin": chemin, "ancien": "ancien", "nouveau": "neuf"}
    assert not banc.requete("remplacer", **champs)["ok"]
    assert chemin.read_bytes() == b"ancien"
    # Un fichier neuf n'a pas de version a garder.
    assert banc.appeler("ecrire", chemin=banc.dossier / "g", contenu="n")["ok"]


def test_restaurer_par_cp(banc):
    chemin = banc.fichier("f", b"premier")
    version = banc.appeler("ecrire", chemin=chemin, contenu="second")["version"]
    assert banc.executer(f"cp '{version}' '{chemin}'")["travail"]["code"] == 0
    assert chemin.read_bytes() == b"premier"


def test_un_fichier_de_plus_de_100_mio_est_ecrit_sans_version_et_le_dit(banc):
    chemin = banc.fichier("creux")
    os.truncate(chemin, 100 * MIO + 1)
    recu = banc.appeler("ecrire", chemin=chemin, contenu="petit")
    assert (recu["version"], recu["sans_version"]) == (None, "trop_grand")
    assert chemin.read_bytes() == b"petit"
    assert banc.versions_de(chemin) == []


def test_u7_la_copie_d_un_fichier_qui_grandit_s_arrete_a_la_borne(arret):
    """La copie suivait le script : 407 Mio pour une borne de 10 (passe hostile)."""
    chemin = arret.fichier("journal", b"x" * MIO)
    arret.demarrer(injection=CROISSANCE, zone=chemin, VERSION_FICHIER_MAX=3 * MIO)
    recu = arret.appeler("ecrire", chemin=chemin, contenu="neuf")
    copies = [int(taille) for taille in arret.temoin.read_text().split()]
    assert copies and max(copies) <= 3 * MIO
    # Devenu trop grand, il est remplace sans version, et c'est dit : residu declare.
    assert (recu["version"], recu["sans_version"]) == (None, "trop_grand")
    assert chemin.read_bytes() == b"neuf"
    assert arret.versions_de(chemin) == []


def ancienne_version(banc: Banc, nom: str, jours: float, taille: int = 1) -> Path:
    quand = datetime.now(UTC) - timedelta(days=jours)
    repertoire = Path(f"{banc.versions}{banc.dossier}/{nom}")
    repertoire.mkdir(parents=True, exist_ok=True)
    version = repertoire / quand.strftime("%Y%m%dT%H%M%S.%f")
    version.touch()
    os.truncate(version, taille)
    return version


def test_purge_des_versions_de_plus_de_30_jours(banc):
    vieille = ancienne_version(banc, "autre", 30.1)
    recente = ancienne_version(banc, "autre", 29.9)
    chemin = banc.fichier("f", b"ancien")
    nouvelle = Path(banc.appeler("ecrire", chemin=chemin, contenu="x")["version"])
    assert [v.exists() for v in (vieille, recente, nouvelle)] == [False, True, True]


def test_purge_au_dela_de_1_gio_les_plus_anciennes_d_abord(banc):
    """Fichiers creux : le vrai plafond, sans un octet sur le disque."""
    anciennes = [
        ancienne_version(banc, nom, jours, 400 * MIO)
        for nom, jours in (("b", 3), ("a", 2), ("c", 1))
    ]
    chemin = banc.fichier("f", b"ancien")
    nouvelle = Path(banc.appeler("ecrire", chemin=chemin, contenu="x")["version"])
    assert [v.exists() for v in anciennes] == [False, True, True]
    assert nouvelle.read_bytes() == b"ancien"


def test_purge_jamais_la_version_qu_on_vient_de_creer(arret):
    arret.demarrer(VERSIONS_OCTETS=10)
    precedente = ancienne_version(arret, "autre", 1)
    chemin = arret.fichier("f", b"x" * 100)
    nouvelle = Path(arret.appeler("ecrire", chemin=chemin, contenu="y")["version"])
    assert not precedente.exists()
    assert nouvelle.read_bytes() == b"x" * 100
