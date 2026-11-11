"""Lecteur : un `-p` du moteur sous le verrou du Lecteur, l'enveloppe rendue telle quelle.

Bancs tires du contrat SL4b1b1 (registre V0-2b2b, sections « Expert-domaine SL4b1b1 »
et « Decisions de la personne SL4b1b1 »), ecrits sans lire `lecteur_claude_code.py`.

Moteur : jamais le vrai. Le PATH donne au Lecteur ne contient que `outils/`, ou
`claude` est un lien vers un fichier versionne (`versions/<version>`), comme
l'installeur natif. Ce fichier est un script `python -I` ecrit par le banc : il
consigne chaque appel (`--version` ou `-p`) dans un journal du banc, puis se
comporte selon des reglages du banc (stdout, rc, sommeil, descendant, SIGTERM ignore).
Il ne lit ni n'ecrit rien hors de `tmp_path`, et ses descendants dorment au plus 20 s :
un defaut d'arret ne laisse rien au-dela, et le banc tue ce qui reste a sa fin.

Managed : jamais /etc. Chaque appel passe `managed=` vers un fichier de `tmp_path`.
Ce fichier appartient au compte du banc ; le contrat exige st_uid 0 (decision Q5).
L'uid 0 se simule en enveloppant `os.stat`, `os.lstat` et `os.fstat` (monkeypatch,
fixture `monde`) : pour les seuls inodes que le banc declare « a root »
(`Monde.a_root`), le resultat porte st_uid 0, tout le reste est inchange. Quelle que
soit la lecture que fait le module (par chemin, sans lien, ou sur descripteur),
c'est le meme inode qui repond. Le banc « non root » ne declare rien.

Journal : `lire_attributs` et `parent_modifiable` sont injectes (attribut ajout-seul
present, parent « a root »), comme dans `test_lanceur.py`.

Echeances : `delai_s` reduit a 1 s par parametre ; aucune attente de 60 s.
"""

import ast
import contextlib
import dataclasses
import enum
import errno
import hashlib
import inspect
import json
import logging
import os
import signal
import stat
import sys
import threading
import time
import traceback
import types
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from sophia import depot as depot_module
from sophia import journal as journal_module
from sophia import lanceur, rendu_claude_code
from sophia import lecteur_claude_code as lc
from sophia.agents import DefinitionInvalide
from sophia.lanceur import (
    FS_APPEND_FL,
    PRINCIPAL_LECTEUR,
    LancementRefuse,
    commande_crochet,
    construire_commande,
    construire_environnement,
    ecrire_profil_lecteur,
    prendre_verrou,
)
from sophia.politique import ClasseAction, Verdict
from sophia.rendu_claude_code import (
    rendre_profil,
    rendre_settings_managed,
    rendre_settings_utilisateur,
)
from sophia.sortie_claude_code import ENVELOPPE_MAX, schema_json_lecteur

Code = lc.CodeLecture
VERSION_OK = ".".join(map(str, lanceur.VERSION_MOTEUR_ATTENDUE)) + " (Claude Code)"
VERSION_AUTRE = "2.1.323 (Claude Code)"
MARQUEURS_MASQUES = {
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    ".git",
    ".claude",
    ".mcp.json",
}
FUITE_STDOUT = b"FUITE-STDOUT-7c1e9a"
FUITE_STDERR = "FUITE-STDERR-4b2d"
FUITE_STDERR_O = FUITE_STDERR.encode()
STDERR_MAX = 64 * 2**10  # contrat S1, recopie : le banc n'emprunte pas la constante
PLUSIEURS_MIO = 4 * 2**20  # bien au-dela de la capacite d'un tube (64 Kio)
BORNE_MANAGED = 64 * 2**10
DELAI_COURT = 1.0
DELAI_LONG = 10.0

# Le faux moteur. `@@...@@` remplaces par le banc : chemins absolus du journal et des
# reglages, version rendue a `--version`. Tout est consigne AVANT d'agir : un appel
# tue garde sa trace. L'environnement est lu dans /proc/self/environ (celui recu a
# l'exec) : Python peut ajouter LC_CTYPE a os.environ sous LANG=C (PEP 538).
MOTEUR = r"""#!@@PYTHON@@ -I
import fcntl, json, os, signal, sys, time

# Masque de signaux recu a l'exec (L1), lu avant toute autre action.
SIGBLK = None
with open("/proc/self/status") as _f:
    for _l in _f:
        if _l.startswith("SigBlk:"):
            SIGBLK = int(_l.split()[1], 16)
AVANT = {}
for _nom in os.listdir("/proc/self/fd"):
    try:
        AVANT[_nom] = os.readlink("/proc/self/fd/" + _nom)
    except OSError:
        pass
# Verrous `flock` portes par chaque descripteur herite (lignes `lock:` de fdinfo) :
# un flock appartient a la description de fichier ouverte, fdinfo le montre sur
# chaque descripteur qui la partage.
VERROUS = {}
for _nom in AVANT:
    try:
        with open("/proc/self/fdinfo/" + _nom) as _f:
            VERROUS[_nom] = [l for l in _f.read().splitlines() if l.startswith("lock:")]
    except OSError:
        pass
JOURNAL = @@JOURNAL@@
REGLAGES = @@REGLAGES@@
VERSION = @@VERSION@@


def environ():
    with open("/proc/self/environ", "rb") as f:
        brut = f.read()
    return dict(
        e.decode("utf-8", "surrogateescape").split("=", 1)
        for e in brut.split(b"\0")
        if e
    )


def noter(entree):
    fd = os.open(JOURNAL, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(entree) + "\n").encode())
    finally:
        os.close(fd)


def ecrire(fd, octets):
    while octets:
        try:
            n = os.write(fd, octets)
        except OSError:
            return
        octets = octets[n:]


fichier = os.path.abspath(__file__)
if sys.argv[1:] == ["--version"]:
    noter({"quoi": "version", "fichier": fichier, "env": environ(),
           "cwd": os.getcwd(), "pid": os.getpid()})
    print(VERSION)
    sys.exit(0)

with open(REGLAGES) as f:
    r = json.load(f)
descendant = None
d = r.get("descendant")
if d is not None:
    d = dict(d, chef=os.getpid())
    lecture, ecriture = os.pipe()
    enfant = os.fork()
    if enfant == 0:
        petit = os.fork()
        if petit == 0:
            os.close(lecture)
            if d.get("hors_groupe"):
                # Forme `cmd >/dev/null &` sous setsid : hors du groupe, que l'arret
                # du groupe (killpg) n'atteint pas.
                os.setsid()
            signal.signal(
                signal.SIGTERM, signal.SIG_IGN if d.get("ignore_term") else signal.SIG_DFL
            )
            nul = os.open(os.devnull, os.O_WRONLY)
            if not d.get("tient_stdout"):
                os.dup2(nul, 1)
            if d.get("stderr"):
                # Ecrit AVANT de rendre son pid : avant toute ecriture du chef.
                ecrire(2, d["stderr"].encode())
            apres = d.get("apres_fin_octets")
            if apres:
                # Attend la fin du chef (pidfd lisible, meme zombie), agrandit le
                # tube puis y ecrit : octets arrives APRES ce que la boucle a lu.
                import select
                pidfd = os.pidfd_open(d["chef"])
                os.write(ecriture, str(os.getpid()).encode())
                os.close(ecriture)
                select.select([pidfd], [], [])
                fcntl.fcntl(2, 1031, 2**20)  # F_SETPIPE_SZ
                ecrire(2, bytes((i * 7) % 251 for i in range(apres)))
                os._exit(0)
            if not d.get("tient_stderr"):
                os.dup2(nul, 2)
            os.close(nul)
            os.write(ecriture, str(os.getpid()).encode())
            os.close(ecriture)
            time.sleep(20)
            os._exit(0)
        os._exit(0)
    os.close(ecriture)
    os.waitpid(enfant, 0)
    descendant = int(os.read(lecture, 64))
    os.close(lecture)
if r.get("ignore_term"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
try:
    os.set_blocking(0, False)
    stdin = os.read(0, 64).decode("latin-1")
except BlockingIOError:
    stdin = "<bloquant>"
except OSError as e:
    stdin = "<erreur %s>" % e.errno
sonde = None
if r.get("sonder_verrou"):
    # Une description neuve sur le fichier de verrou : LOCK_NB echoue s'il est tenu.
    _fd = os.open(r["sonder_verrou"], os.O_RDONLY | os.O_CLOEXEC)
    try:
        fcntl.flock(_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sonde = "libre"
    except BlockingIOError:
        sonde = "tenu"
    finally:
        os.close(_fd)
noter({"quoi": "p", "fichier": fichier, "argv": sys.argv, "env": environ(),
       "cwd": os.getcwd(), "fds": AVANT, "stdin": stdin,
       "stdin_lien": os.readlink("/proc/self/fd/0"),
       "pid": os.getpid(), "pgid": os.getpgid(0), "sid": os.getsid(0),
       "descendant": descendant, "verrous": VERROUS, "sonde": sonde,
       "sigblk": SIGBLK})
# Ce que les crochets ecriraient au journal pendant le -p (SL4b1b2a) : des octets
# prepares par le banc, ajoutes tels quels.
if r.get("ajouter"):
    with open(r["ajouter"]["octets"], "rb") as _f:
        _o = _f.read()
    _fd = os.open(r["ajouter"]["journal"], os.O_WRONLY | os.O_APPEND)
    try:
        os.write(_fd, _o)
    finally:
        os.close(_fd)
sortie = b""
if r.get("stdout"):
    with open(r["stdout"], "rb") as f:
        sortie = f.read()
erreur = b""
if r.get("stderr"):
    with open(r["stderr"], "rb") as f:
        erreur = f.read()
# Ordre des deux flux, ecritures bloquantes : un tube que le parent ne vide pas
# bloque le chef ici, jusqu'a l'echeance.
ordre = r.get("ordre", "stdout_puis_stderr")
if ordre == "stdout_puis_stderr":
    ecrire(1, sortie)
    ecrire(2, erreur)
elif ordre == "stderr_puis_stdout":
    ecrire(2, erreur)
    time.sleep(r.get("pause", 0))
    ecrire(1, sortie)
else:  # "entrelace" : morceaux alternes
    m = r.get("morceau", 4096)
    while sortie or erreur:
        ecrire(1, sortie[:m])
        sortie = sortie[m:]
        ecrire(2, erreur[:m])
        erreur = erreur[m:]
if r.get("fermer_stdout"):
    os.close(1)
if r.get("signal"):
    os.kill(os.getpid(), r["signal"])
time.sleep(r.get("sommeil", 0))
os._exit(r.get("rc", 0))
"""


def vivant(pid: int) -> bool:
    """Vrai si `pid` existe, n'est ni zombie ni mort, et n'a pas SIGKILL en attente."""
    try:
        etat = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
        status = Path(f"/proc/{pid}/status").read_text()
    except FileNotFoundError, ProcessLookupError:
        return False
    if etat in ("Z", "X"):
        return False
    bit = 1 << (signal.SIGKILL - 1)
    for ligne in status.splitlines():
        cle, _, valeur = ligne.partition(":")
        if cle in ("SigPnd", "ShdPnd") and int(valeur.strip(), 16) & bit:
            return False
    return True


def mort_au_retour(pid: int) -> bool:
    """`pid` mort, ou SIGKILL deja en attente. La seconde de grace ne sert qu'a la fin
    asynchrone d'un processus deja frappe par le noyau, pas a l'implementation."""
    fin = time.monotonic() + 1.0
    while vivant(pid):
        if time.monotonic() > fin:
            return False
        time.sleep(0.01)
    return True


def recolte(pid: int) -> bool:
    """Vrai si `pid` n'est plus un enfant a recolter de ce processus."""
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return True
    return False


class Monde:
    def __init__(self, racine: Path):
        self.racine = racine
        self.home = racine / "maison" / "usager"
        self.depot = racine / "depot"
        self.srv = racine / "srv"
        self.execution = self.srv / "run"
        self.lecteur = self.srv / "lecteur"
        self.config = self.srv / "config"
        self.journal = self.srv / "journal"
        self.magasin = self.srv / "magasin"
        self.sorties = self.srv / "sorties"
        self.outils = racine / "outils"
        self.versions = racine / "versions"
        self.managed = racine / "etc" / "managed-settings.json"
        self.journal_moteur = racine / "moteur.jsonl"
        self.reglages = racine / "reglages.json"
        self.sources = racine / "sources"
        self.a_root: set[tuple[int, int]] = set()
        self.verrous: list[tuple[int, os.stat_result]] = []
        self.a_restaurer: list[tuple[Path, int]] = []
        for d in (self.home, self.depot, self.srv, self.outils, self.versions):
            d.mkdir(parents=True)
        for d in (self.journal, self.config, self.lecteur, self.sources):
            d.mkdir(mode=0o700)
        (self.lecteur / "boite_entree").mkdir(mode=0o700)
        # Journal des crochets (SL4b1b2a) : le repere le relit avant le -p. Prive,
        # dans un dossier 0700 ; l'attribut ajout-seul est injecte au lancement.
        descripteur = os.open(
            self.journal / "journal.jsonl", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
        )
        os.close(descripteur)
        (self.config / "settings.json").write_text(rendre_settings_utilisateur())
        self.managed.parent.mkdir()
        # L3 : le dossier du managed doit etre a root, comme le fichier.
        self.declarer_root(self.managed.parent)
        self.poser_managed(rendre_settings_managed().encode())
        self.moteur_versionne = self.ecrire_moteur("2.1.322", VERSION_OK)
        (self.outils / "claude").symlink_to(self.moteur_versionne)
        self.base = {"PATH": str(self.outils), "LANG": "C", "HOME": "/home/quelquun"}
        self.regler()

    # -- moteur -------------------------------------------------------------------
    def ecrire_moteur(self, nom: str, version: str) -> Path:
        fichier = self.versions / nom
        texte = (
            MOTEUR.replace("@@PYTHON@@", sys.executable)
            .replace("@@JOURNAL@@", repr(str(self.journal_moteur)))
            .replace("@@REGLAGES@@", repr(str(self.reglages)))
            .replace("@@VERSION@@", repr(version))
        )
        fichier.write_text(texte)
        fichier.chmod(0o755)
        return fichier

    def regler(self, *, stdout: bytes = b"", stderr: bytes | str = b"", **reglages):
        sortie = self.racine / "stdout.bin"
        sortie.write_bytes(stdout)
        erreur = self.racine / "stderr.bin"
        erreur.write_bytes(stderr.encode() if isinstance(stderr, str) else stderr)
        self.reglages.write_text(
            json.dumps({"stdout": str(sortie), "stderr": str(erreur), **reglages})
        )

    def appels(self) -> list[dict]:
        if not self.journal_moteur.exists():
            return []
        return [
            json.loads(ligne)
            for ligne in self.journal_moteur.read_text().split("\n")
            if ligne
        ]

    def lances(self) -> list[dict]:
        return [a for a in self.appels() if a["quoi"] == "p"]

    def versions_lues(self) -> list[dict]:
        return [a for a in self.appels() if a["quoi"] == "version"]

    # -- managed ------------------------------------------------------------------
    def poser_managed(self, octets: bytes, mode: int = 0o644, *, root: bool = True):
        if self.managed.is_symlink() or self.managed.is_file():
            self.managed.unlink()
        self.managed.write_bytes(octets)
        self.managed.chmod(mode)
        if root:
            self.declarer_root(self.managed)

    def declarer_root(self, chemin: Path):
        etat = os.lstat(chemin)
        self.a_root.add((etat.st_dev, etat.st_ino))

    # -- documents ----------------------------------------------------------------
    def deposer(self, contenu: bytes = b"releve de compte, document du banc\n") -> str:
        source = self.sources / hashlib.sha256(contenu).hexdigest()
        source.write_bytes(contenu)
        return depot_module.deposer(source, self.lecteur)

    @property
    def boite(self) -> Path:
        return self.lecteur / "boite_entree"

    # -- appels du module ---------------------------------------------------------
    def preparer(self, **kw):
        args = {
            "repertoire_lecteur": self.lecteur,
            "magasin": self.magasin,
            "sorties": self.sorties,
            "depot": self.depot,
            "home": self.home,
            "base": self.base,
            "managed": self.managed,
        }
        args.update(kw)
        prep = lc.preparer_lecteur(
            args.pop("execution", self.execution),
            args.pop("config", self.config),
            args.pop("journal", self.journal),
            **args,
        )
        self.verrous.append((prep.verrou, os.fstat(prep.verrou)))
        return prep

    def lancer(self, prep, nom, *, sans_managed=False, **kw):
        args = {
            "managed": self.managed,
            "lire_attributs": lambda fichier: FS_APPEND_FL,
            "lire_attributs_journal": lambda descripteur: FS_APPEND_FL,
            "parent_modifiable": lambda parent: False,
            "delai_s": DELAI_LONG,
        }
        if sans_managed:
            del args["managed"]
        args.update(kw)
        return lc.lancer_lecteur(prep, nom, **args)

    # -- profil -------------------------------------------------------------------
    def profil_attendu(self) -> dict[str, str]:
        return dict(
            rendre_profil(
                principal=PRINCIPAL_LECTEUR,
                commande_crochet=commande_crochet(),
                execution=self.lecteur.resolve(),
                journal=self.journal.resolve(),
            ).fichiers_execution
        )

    def profil_ecrit(self) -> dict[str, str]:
        racine = self.lecteur / ".claude"
        return {
            str(p.relative_to(self.lecteur)): p.read_text()
            for p in sorted(racine.rglob("*"))
            if p.is_file()
        }

    def empreinte_profil(self):
        """Inode du repertoire de profil et octets de tout ce qu'il porte : un profil
        refait de zero change d'inode (le neuf nait avant le retrait de l'ancien)."""
        racine = self.lecteur / ".claude"
        if not racine.exists():
            return None
        return (os.lstat(racine).st_ino, self.profil_ecrit())

    def poser_profil_altere(self):
        """Un profil du Lecteur deja la, puis altere : un refus doit le laisser altere."""
        profil = rendre_profil(
            principal=PRINCIPAL_LECTEUR,
            commande_crochet=commande_crochet(),
            execution=self.lecteur.resolve(),
            journal=self.journal.resolve(),
        )
        ecrire_profil_lecteur(self.lecteur, profil)
        reglages = self.lecteur / ".claude" / "settings.json"
        reglages.write_text("{}")

    def arbre(self, racine: Path):
        return {
            str(p): (p.read_bytes() if p.is_file() and not p.is_symlink() else None)
            for p in [racine, *sorted(racine.rglob("*"))]
        }

    def chmod_temporaire(self, chemin: Path, mode: int):
        self.a_restaurer.append((chemin, stat.S_IMODE(os.lstat(chemin).st_mode)))
        chemin.chmod(mode)

    # -- fin ----------------------------------------------------------------------
    def nettoyer(self):
        for chemin, mode in reversed(self.a_restaurer):
            with contextlib.suppress(OSError):
                chemin.chmod(mode)
        for fd, empreinte in self.verrous:
            with contextlib.suppress(OSError):
                if os.path.samestat(os.fstat(fd), empreinte):
                    os.close(fd)
        # Ce qu'un defaut d'arret aurait laisse : seulement nos faux moteurs.
        pids = set()
        for a in self.appels():
            pids.add(a.get("pid"))
            pids.add(a.get("descendant"))
        for pid in pids - {None}:
            with contextlib.suppress(OSError):
                cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
                if str(self.versions).encode() in cmdline and vivant(pid):
                    os.kill(pid, signal.SIGKILL)


@pytest.fixture
def monde(tmp_path, monkeypatch):
    """Monde clos : marqueurs des ancetres reels de `tmp_path` masques (comme
    `test_lanceur.monde`), umask fixe, uid 0 simule pour les inodes `a_root`."""
    racine = (tmp_path / "monde").resolve()
    racine.mkdir()
    umask = os.umask(0o022)
    m = None
    reel_lstat, reel_stat, reel_fstat = os.lstat, os.stat, os.fstat

    def en_root(resultat):
        if m is None or (resultat.st_dev, resultat.st_ino) not in m.a_root:
            return resultat
        champs = list(resultat)[:10]
        champs[4] = 0
        extras = {
            nom: getattr(resultat, nom)
            for nom in (
                "st_atime",
                "st_mtime",
                "st_ctime",
                "st_atime_ns",
                "st_mtime_ns",
                "st_ctime_ns",
                "st_blksize",
                "st_blocks",
                "st_rdev",
            )
        }
        return os.stat_result(champs, extras)

    def lstat(chemin, *a, **kw):
        if not isinstance(chemin, int):
            p = Path(os.fspath(chemin))
            if p.name in MARQUEURS_MASQUES and p.parent in racine.parents:
                raise FileNotFoundError(2, "masque par le banc", os.fspath(chemin))
        return en_root(reel_lstat(chemin, *a, **kw))

    def stat_(chemin, *a, **kw):
        return en_root(reel_stat(chemin, *a, **kw))

    def fstat(fd):
        return en_root(reel_fstat(fd))

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "stat", stat_)
    monkeypatch.setattr(os, "fstat", fstat)
    m = Monde(racine)
    yield m
    m.nettoyer()
    os.umask(umask)


def nom_valide(monde) -> str:
    return monde.deposer()


def argv_attendu(prep, nom: str) -> list[str]:
    chemin = f"{prep.chemins.lecteur}/boite_entree/{nom}"
    return [
        prep.commande[0],
        "-p",
        "--agent",
        "lecteur",
        "--output-format",
        "json",
        "--no-session-persistence",
        "--json-schema",
        schema_json_lecteur(),
        "--model",
        "claude-haiku-5-5",
        "--max-turns",
        "6",
        "--",
        f"Lis le document {chemin} avec Read et rends sa sortie.",
    ]


def verrou_tenu(monde) -> bool:
    try:
        fd = prendre_verrou(monde.lecteur)
    except LancementRefuse:
        return True
    os.close(fd)
    return False


def _porte_la_fuite(valeur, profondeur=0, marque=FUITE_STDOUT) -> bool:
    if isinstance(valeur, (bytes, bytearray)):
        return marque in valeur
    if isinstance(valeur, memoryview):
        try:
            return marque in valeur.tobytes()
        except ValueError:  # vue liberee
            return False
    if isinstance(valeur, str):
        return marque.decode() in valeur
    if profondeur >= 3:
        return False
    if isinstance(valeur, dict):
        valeurs = list(valeur.values())
    elif isinstance(valeur, (list, tuple, set, frozenset)):
        valeurs = list(valeur)
    elif (
        profondeur == 0
        and hasattr(valeur, "__dict__")
        and not isinstance(valeur, (type, types.ModuleType))
    ):
        valeurs = list(vars(valeur).values())
    else:
        return False
    return any(_porte_la_fuite(v, profondeur + 1, marque) for v in valeurs)


def fuites_de_la_chaine(
    exception: BaseException, marque: bytes = FUITE_STDOUT
) -> list[str]:
    """Ou l'exception, sa chaine (__cause__, __context__) et les variables locales
    des cadres de leurs tracebacks portent FUITE_STDOUT. Les cadres de ce fichier
    de bancs sont ecartes : ils appartiennent au banc, pas au module."""
    fuites = []
    vues = set()
    a_voir = [exception]
    while a_voir:
        e = a_voir.pop()
        if e is None or id(e) in vues:
            continue
        vues.add(id(e))
        if (
            _porte_la_fuite(str(e), marque=marque)
            or _porte_la_fuite(repr(e), marque=marque)
            or _porte_la_fuite(list(e.args), marque=marque)
        ):
            fuites.append(f"{type(e).__name__} : message ou args")
        tb = e.__traceback__
        while tb is not None:
            cadre = tb.tb_frame
            if cadre.f_code.co_filename != __file__:
                for nom, valeur in cadre.f_locals.items():
                    if _porte_la_fuite(valeur, marque=marque):
                        fuites.append(f"{cadre.f_code.co_name}.{nom}")
            tb = tb.tb_next
        a_voir += [e.__cause__, e.__context__]
    return fuites


def exiger_refus(monde, prep, nom, code, *, profil_intact=True, apres_p=False, **kw):
    """Le refus attendu, verrou toujours tenu. Avant le lancement : aucun -p, profil
    non reecrit. `apres_p` (ECHEANCE, STDOUT_DEPASSE) : exactement un -p lance."""
    lances = len(monde.lances())
    profil = monde.empreinte_profil()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom, **kw)
    assert refus.value.code == code
    assert len(monde.lances()) == lances + (1 if apres_p else 0)
    if profil_intact:
        assert monde.empreinte_profil() == profil
    assert verrou_tenu(monde)
    return refus.value


# ---------------------------------------------------------------------------------
# Forme du module : constantes, signatures, types
# ---------------------------------------------------------------------------------


def test_codes_de_lecture_est_un_strenum_qui_porte_tous_les_codes_du_contrat():
    assert issubclass(Code, enum.StrEnum)
    attendus = {
        "CHEMINS",
        "CHEMIN_LECTEUR",
        "VERROU",
        "CONFIG",
        "JOURNAL",
        "MANAGED_RENDU",
        "MANAGED_ABSENT",
        "MANAGED_ILLISIBLE",
        "MANAGED_DIFFERENT",
        "SIGCHLD_IGNORE",
        "PROFIL",
        "VERSION",
        "MOTEUR_NON_LANCE",
        "DOCUMENT_NOM",
        "DOCUMENT_ABSENT",
        "DOCUMENT_NON_CONFORME",
        "DOCUMENT_ILLISIBLE",
        "ECHEANCE",
        "STDOUT_DEPASSE",
    }
    assert attendus <= set(Code.__members__)


def test_les_constantes_du_contrat():
    assert lc.DELAI_LECTEUR_S == 60
    assert lc.GRACE_ARRET_S == 2
    assert lc.MAX_TOURS_LECTEUR == 6
    assert Path(lc.CHEMIN_MANAGED) == Path("/etc/claude-code/managed-settings.json")


def test_les_valeurs_par_defaut_de_lancer_lecteur():
    parametres = inspect.signature(lc.lancer_lecteur).parameters
    assert parametres["delai_s"].default == lc.DELAI_LECTEUR_S == 60
    assert parametres["sortie_max"].default == ENVELOPPE_MAX
    # Arbitrage orchestrateur SL4b1b1 : None = le managed de la preparation.
    assert parametres["managed"].default is None
    assert parametres["version_moteur"].default is lanceur.lire_version_moteur
    assert Path(
        inspect.signature(lc.preparer_lecteur).parameters["managed"].default
    ) == Path(lc.CHEMIN_MANAGED)


def test_lancer_sans_managed_lit_celui_de_la_preparation(monde):
    # Le managed du banc n'est accepte que par l'uid 0 simule : un succes prouve que
    # c'est lui qui a ete lu, et non /etc (lu seulement en cas de defaut).
    nom = monde.deposer()
    prep = monde.preparer(managed=monde.managed)
    assert Path(prep.managed) == monde.managed
    assert monde.lancer(prep, nom, sans_managed=True).code == 0
    monde.managed.unlink()
    exiger_refus(monde, prep, nom, Code.MANAGED_ABSENT, sans_managed=True)


def test_le_lanceur_n_importe_pas_le_lecteur():
    arbre = ast.parse(Path(lanceur.__file__).read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ImportFrom):
            noms = [noeud.module or "", *(a.name for a in noeud.names)]
        elif isinstance(noeud, ast.Import):
            noms = [a.name for a in noeud.names]
        else:
            continue
        assert not any("lecteur_claude_code" in n for n in noms)


# ---------------------------------------------------------------------------------
# Preparation
# ---------------------------------------------------------------------------------


def test_preparer_rend_chemins_environnement_commande_et_verrou_tenu(monde):
    prep = monde.preparer()
    environnement = construire_environnement(monde.base, monde.config.resolve())
    assert prep.environnement == environnement
    assert tuple(prep.commande) == construire_commande(environnement)
    assert tuple(prep.commande) == (str(monde.moteur_versionne),)
    assert prep.chemins.lecteur == monde.lecteur.resolve()
    assert prep.chemins.config == monde.config.resolve()
    assert os.path.samestat(
        os.fstat(prep.verrou), os.lstat(monde.lecteur / lanceur.FICHIER_VERROU)
    )
    assert verrou_tenu(monde)
    with pytest.raises(FrozenInstanceError):
        prep.verrou = -1


def test_preparer_ne_cree_ni_magasin_ni_sorties_ni_profil_et_ne_lance_rien(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    assert not monde.magasin.exists()
    assert not monde.sorties.exists()
    assert monde.empreinte_profil() is None
    assert monde.appels() == []
    monde.lancer(prep, nom)
    assert not monde.magasin.exists()
    assert not monde.sorties.exists()


def test_un_lecteur_deja_verrouille_est_refuse_verrou_sans_fuite_de_descripteur(monde):
    tenu = prendre_verrou(monde.lecteur)
    try:
        avant = set(os.listdir("/proc/self/fd"))
        with pytest.raises(lc.LectureRefusee) as refus:
            monde.preparer()
        assert refus.value.code == Code.VERROU
        assert set(os.listdir("/proc/self/fd")) == avant
    finally:
        os.close(tenu)


def test_une_seconde_preparation_pendant_une_lecture_est_refusee(monde):
    monde.preparer()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    assert refus.value.code == Code.VERROU


@pytest.mark.parametrize("nom", ["lecteur avec blanc", "lecteur-é", "lecteur;x"])
def test_un_chemin_du_lecteur_hors_ascii_sur_est_refuse(monde, nom):
    autre = monde.srv / nom
    autre.mkdir(mode=0o700)
    (autre / "boite_entree").mkdir(mode=0o700)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(repertoire_lecteur=autre)
    assert refus.value.code == Code.CHEMIN_LECTEUR
    assert not (autre / lanceur.FICHIER_VERROU).exists()


def test_un_lecteur_dans_le_depot_est_refuse_chemins(monde):
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(repertoire_lecteur=monde.depot / "lecteur")
    assert refus.value.code == Code.CHEMINS


def test_un_settings_different_a_la_preparation_est_refuse(monde):
    # Different du rendu : _verifier_chemins (CHEMINS) ou le controle propre au
    # Lecteur (CONFIG) ; le contrat ne fixe pas lequel des deux arrive en premier.
    (monde.config / "settings.json").write_text("{}")
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    assert refus.value.code in (Code.CHEMINS, Code.CONFIG)
    assert (monde.config / "settings.json").read_text() == "{}"


def test_preparer_lancement_de_sophia_pendant_une_lecture_est_refuse(monde):
    prep = monde.preparer()
    (monde.config / ".claude.json").write_text(
        json.dumps(
            {
                "projects": {
                    str(monde.execution.resolve()): {"hasTrustDialogAccepted": True}
                }
            }
        )
    )
    with pytest.raises(LancementRefuse, match="tient deja"):
        lanceur.preparer_lancement(
            monde.execution,
            monde.config,
            monde.journal,
            repertoire_lecteur=monde.lecteur,
            magasin=monde.magasin,
            sorties=monde.sorties,
            depot=monde.depot,
            home=monde.home,
            base=monde.base,
            version_moteur=lambda *a: VERSION_OK,
            lire_attributs=lambda f: FS_APPEND_FL,
            parent_modifiable=lambda p: False,
        )
    assert verrou_tenu(monde)
    assert os.fstat(prep.verrou)


# ---------------------------------------------------------------------------------
# Lancement nominal : argv, env, cwd, flux, resultat
# ---------------------------------------------------------------------------------


def test_un_lancement_passe_l_argv_exact_du_contrat(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    assert appel["argv"] == argv_attendu(prep, nom)
    assert appel["fichier"] == prep.commande[0]


def test_l_environnement_est_celui_de_la_preparation_sans_variable_injectee(
    monde, monkeypatch
):
    monkeypatch.setenv("SOPHIA_INJECTEE_PROCESSUS", "fuite")
    monde.base = {**monde.base, "SOPHIA_INJECTEE_BASE": "fuite"}
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    (version,) = monde.versions_lues()
    attendu = construire_environnement(monde.base, monde.config.resolve())
    assert "SOPHIA_INJECTEE_BASE" not in attendu
    assert appel["env"] == attendu == dict(prep.environnement)
    assert version["env"] == appel["env"]


def test_le_moteur_tourne_dans_le_lecteur_stdin_vide_fd_0_a_2_et_le_verrou(monde):
    """K1 (ecart assume a §3 de l'expert) : le chef herite du verrou rl, et de rien
    d'autre que 0-2. Le descripteur herite est le fichier de verrou de rl, et c'est
    la description verrouillee elle-meme (fdinfo montre le flock sur elle)."""
    fichier_verrou = monde.lecteur.resolve() / lanceur.FICHIER_VERROU
    monde.regler(sonder_verrou=str(fichier_verrou))
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    assert appel["cwd"] == str(monde.lecteur.resolve())
    assert appel["stdin_lien"] == os.devnull
    assert appel["stdin"] == ""
    # Q6 renversee (S1) : stderr est un tube, distinct de celui de stdout.
    assert appel["fds"]["2"].startswith("pipe:")
    assert appel["fds"]["1"].startswith("pipe:")
    assert appel["fds"]["2"] != appel["fds"]["1"]
    autres = set(appel["fds"]) - {"0", "1", "2"}
    assert len(autres) == 1, appel["fds"]
    (fd_verrou,) = autres
    assert appel["fds"][fd_verrou] == str(fichier_verrou)
    assert any("FLOCK" in ligne for ligne in appel["verrous"][fd_verrou])
    # Aucun verrou sur 0-2 : le seul flock du chef est celui de rl.
    assert all(appel["verrous"].get(fd, []) == [] for fd in ("0", "1", "2"))
    # Vu d'une description neuve pendant le -p : rl/.sophia-verrou est tenu.
    assert appel["sonde"] == "tenu"


def test_le_moteur_meurt_quand_son_parent_meurt(monde):
    """K1 : PR_SET_PDEATHSIG. Un processus intermediaire appelle lancer_lecteur puis
    est tue par SIGKILL (aucun finally ne court) ; le chef doit mourir aussitot, pas
    a son echeance ni a la fin de son sommeil (20 s)."""
    monde.regler(sommeil=20)
    nom = monde.deposer()
    prep = monde.preparer()
    intermediaire = os.fork()
    if intermediaire == 0:  # pragma: no cover - enfant
        try:
            monde.lancer(prep, nom, delai_s=30)
        finally:
            os._exit(0)
    try:
        fin = time.monotonic() + 10
        while not monde.lances() and time.monotonic() < fin:
            time.sleep(0.02)
        (appel,) = monde.lances()
    finally:
        os.kill(intermediaire, signal.SIGKILL)
        os.waitpid(intermediaire, 0)
    fin = time.monotonic() + 3
    while vivant(appel["pid"]) and time.monotonic() < fin:
        time.sleep(0.02)
    assert not vivant(appel["pid"]), "le chef survit a la mort de son parent"


def test_le_moteur_a_son_propre_groupe_et_sa_propre_session(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    assert appel["pgid"] == appel["pid"] == appel["sid"]
    assert appel["pgid"] != os.getpgid(0)


def test_stdout_rendu_octet_pour_octet(monde):
    sortie = bytes(range(256)) * 3 + b'{"type":"result"}\n\x00\xff' + FUITE_STDOUT
    monde.regler(stdout=sortie)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert type(resultat.stdout) is bytes
    assert resultat.stdout == sortie
    assert resultat.code == 0
    with pytest.raises(FrozenInstanceError):
        resultat.code = 1


def test_un_stdout_vide_est_rendu_vide(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.stdout == b""
    assert resultat.code == 0


@pytest.mark.parametrize("rc", [0, 1, 2, 99])
def test_un_code_de_sortie_est_rendu_sans_refus(monde, rc):
    monde.regler(stdout=b'{"subtype":"error_max_turns"}', rc=rc)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.code == rc
    assert resultat.stdout == b'{"subtype":"error_max_turns"}'


def test_un_moteur_tue_par_un_signal_non_envoye_rend_un_code_negatif(monde):
    monde.regler(stdout=b"partiel", signal=int(signal.SIGUSR1))
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.code == -signal.SIGUSR1
    assert resultat.stdout == b"partiel"


def test_le_chef_est_recolte_au_retour(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert not vivant(appel["pid"])


def test_lancer_ne_ferme_jamais_le_verrou(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    empreinte = os.fstat(prep.verrou)
    monde.lancer(prep, nom)
    assert os.path.samestat(os.fstat(prep.verrou), empreinte)
    assert verrou_tenu(monde)
    with pytest.raises(lc.LectureRefusee):
        monde.lancer(prep, "invalide")
    assert os.path.samestat(os.fstat(prep.verrou), empreinte)
    assert verrou_tenu(monde)


def test_le_config_dir_n_est_pas_ecrit_par_le_lecteur(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    avant = monde.arbre(monde.config)
    monde.lancer(prep, nom)
    monde.lancer(prep, nom)
    assert monde.arbre(monde.config) == avant


def test_sophia_sans_confiance_n_empeche_pas_le_lecteur(monde, monkeypatch):
    """D2 : la confiance du dossier de Sophia n'est ni exigee ni lue. Le config dir n'a
    pas de .claude.json, et la verification de confiance, si elle etait appelee,
    leverait."""

    def interdite(*a, **kw):
        raise AssertionError("verifier_confiance_dossier appele par le Lecteur")

    monkeypatch.setattr(lanceur, "verifier_confiance_dossier", interdite)
    if hasattr(lc, "verifier_confiance_dossier"):
        monkeypatch.setattr(lc, "verifier_confiance_dossier", interdite)
    assert not (monde.config / ".claude.json").exists()
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.code == 0
    assert len(monde.lances()) == 1


# ---------------------------------------------------------------------------------
# Version : a chaque -p, sur commande[0], en dernier
# ---------------------------------------------------------------------------------


def test_chaque_lancement_relit_la_version_avant_son_p(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    monde.lancer(prep, nom)
    assert [a["quoi"] for a in monde.appels()] == ["version", "p", "version", "p"]
    assert all(a["fichier"] == prep.commande[0] for a in monde.appels())


def test_une_version_autre_refuse_sans_lancer_de_p(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.ecrire_moteur("2.1.322", VERSION_AUTRE)
    # Le profil s'ecrit avant la version (ordre du contrat, etapes 7 puis 8) : il
    # n'est pas exige intact ici.
    exiger_refus(monde, prep, nom, Code.VERSION, profil_intact=False)
    assert len(monde.versions_lues()) == 1


def test_un_lien_qui_bascule_apres_la_preparation_ne_change_ni_version_ni_exec(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    neuf = monde.ecrire_moteur("2.1.323", VERSION_AUTRE)
    lien = monde.outils / "claude"
    lien.unlink()
    lien.symlink_to(neuf)
    resultat = monde.lancer(prep, nom)
    assert resultat.code == 0
    assert [a["fichier"] for a in monde.appels()] == [prep.commande[0]] * 2


def test_la_version_est_lue_sur_commande_0_pas_sur_le_lien_du_path(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    bon = monde.ecrire_moteur("2.1.322-bis", VERSION_OK)
    lien = monde.outils / "claude"
    lien.unlink()
    lien.symlink_to(bon)
    monde.ecrire_moteur("2.1.322", VERSION_AUTRE)
    exiger_refus(monde, prep, nom, Code.VERSION, profil_intact=False)


def test_la_version_injectee_recoit_commande_0_et_l_environnement(monde):
    vus = []

    def version(moteur, environnement, repertoire):
        vus.append((moteur, dict(environnement), monde.empreinte_profil()))
        return VERSION_OK

    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    monde.lancer(prep, nom, version_moteur=version)
    ((moteur, environnement, profil),) = vus
    assert moteur == prep.commande[0]
    assert environnement == dict(prep.environnement)
    # La version vient apres l'ecriture du profil : il est deja retabli.
    assert profil is not None and profil[1] == monde.profil_attendu()
    assert monde.versions_lues() == []
    assert len(monde.lances()) == 1


@pytest.mark.parametrize(
    "version",
    [
        lambda *a: VERSION_AUTRE,
        lambda *a: "illisible",
        lambda *a: (_ for _ in ()).throw(LancementRefuse("moteur non lance")),
    ],
    ids=["autre", "illisible", "leve"],
)
def test_une_version_injectee_fausse_ou_qui_leve_refuse_version(monde, version):
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus(
        monde, prep, nom, Code.VERSION, profil_intact=False, version_moteur=version
    )


def test_un_moteur_qui_ne_se_lance_plus_apres_la_version_est_moteur_non_lance(monde):
    def version_puis_retrait(moteur, environnement, repertoire):
        Path(moteur).chmod(0o644)
        return VERSION_OK

    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus(
        monde,
        prep,
        nom,
        Code.MOTEUR_NON_LANCE,
        profil_intact=False,
        version_moteur=version_puis_retrait,
    )


# ---------------------------------------------------------------------------------
# Echeance, groupe, borne de stdout
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("ignore_term", [False, True], ids=["term", "term-ignore"])
def test_l_echeance_arrete_le_chef_et_le_petit_enfant(monde, ignore_term):
    monde.regler(
        stdout=FUITE_STDOUT,
        sommeil=20,
        ignore_term=ignore_term,
        descendant={"tient_stdout": False, "ignore_term": ignore_term},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    duree = time.monotonic() - debut
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert mort_au_retour(appel["descendant"])
    assert DELAI_COURT <= duree < DELAI_COURT + lc.GRACE_ARRET_S + 3
    assert FUITE_STDOUT.decode() not in "".join(traceback.format_exception(refus))


def test_l_echeance_avec_un_petit_enfant_qui_tient_stdout(monde):
    monde.regler(
        stdout=b"debut",
        sommeil=20,
        descendant={"tient_stdout": True, "ignore_term": True},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    assert time.monotonic() - debut < DELAI_COURT + lc.GRACE_ARRET_S + 3
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["descendant"])


def test_eof_avant_la_sortie_du_chef_attend_le_chef(monde):
    monde.regler(stdout=b"tout", fermer_stdout=True, sommeil=0.5, rc=3)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.code == 3
    assert resultat.stdout == b"tout"


def test_eof_puis_chef_qui_ne_sort_pas_est_une_echeance(monde):
    monde.regler(stdout=b"tout", fermer_stdout=True, sommeil=20)
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    (appel,) = monde.lances()
    assert recolte(appel["pid"])


def test_chef_sorti_et_descendant_qui_tient_stdout_rend_sans_attendre(monde):
    monde.regler(
        stdout=b"enveloppe",
        rc=0,
        descendant={"tient_stdout": True, "ignore_term": True},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    resultat = monde.lancer(prep, nom, delai_s=DELAI_LONG)
    assert time.monotonic() - debut < DELAI_LONG / 2
    assert resultat.stdout == b"enveloppe"
    assert resultat.code == 0
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["descendant"])


def test_a_la_sortie_normale_les_orphelins_du_groupe_sont_tues(monde):
    monde.regler(
        stdout=b"enveloppe",
        rc=0,
        descendant={"tient_stdout": False, "ignore_term": True},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    resultat = monde.lancer(prep, nom)
    # Sortie normale : SIGKILL direct des restes, sans la grace de SIGTERM.
    assert time.monotonic() - debut < lc.GRACE_ARRET_S
    assert resultat.stdout == b"enveloppe"
    (appel,) = monde.lances()
    assert mort_au_retour(appel["descendant"])


def test_une_interruption_arrete_le_groupe_et_remonte(monde):
    """K10 : le gestionnaire SIGINT par defaut est pose par le banc (nohup, arriere-
    plan, CI l'ignorent), restaure ensuite : le banc ne saute jamais. K5 : la
    KeyboardInterrupt remonte telle quelle, cadres vides des octets deja lus."""
    monde.regler(
        stdout=FUITE_STDOUT,
        sommeil=20,
        descendant={"tient_stdout": False, "ignore_term": True},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    precedent = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        minuterie = threading.Timer(0.8, os.kill, (os.getpid(), signal.SIGINT))
        minuterie.start()
        try:
            with pytest.raises(KeyboardInterrupt) as interruption:
                monde.lancer(prep, nom, delai_s=DELAI_LONG)
        finally:
            minuterie.cancel()
    finally:
        signal.signal(signal.SIGINT, precedent)
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert mort_au_retour(appel["descendant"])
    assert verrou_tenu(monde)
    assert fuites_de_la_chaine(interruption.value) == []


def test_une_erreur_inattendue_pendant_le_p_est_un_refus_sans_les_octets(
    monde, monkeypatch
):
    """K5 : une OSError qui surgit pendant la lecture de stdout, apres des octets
    deja lus, sort en LectureRefusee ; ni elle, ni sa chaine, ni les variables des
    cadres de leurs tracebacks ne portent ces octets. Groupe arrete, chef recolte,
    verrou tenu."""
    monde.regler(stdout=FUITE_STDOUT * 4, rc=0)
    nom = monde.deposer()
    prep = monde.preparer()
    reel_read = os.read
    piege = {"fd": None, "leve": 0}

    def read(fd, n):
        if fd == piege["fd"]:
            piege["leve"] += 1
            raise OSError(errno.EIO, "erreur injectee par le banc")
        donnees = reel_read(fd, n)
        if FUITE_STDOUT in donnees:
            piege["fd"] = fd
        return donnees

    monkeypatch.setattr(os, "read", read)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom)
    monkeypatch.setattr(os, "read", reel_read)
    assert piege["leve"] >= 1, "l'injection n'a pas ete atteinte"
    assert isinstance(refus.value.code, Code)
    assert fuites_de_la_chaine(refus.value) == []
    texte = "".join(traceback.format_exception(refus.value))
    assert FUITE_STDOUT.decode() not in texte
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert verrou_tenu(monde)


@pytest.mark.parametrize("maximum", [0, 10, ENVELOPPE_MAX])
def test_un_stdout_de_la_taille_exacte_de_la_borne_est_rendu(monde, maximum):
    sortie = b"x" * maximum
    monde.regler(stdout=sortie)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom, sortie_max=maximum)
    assert resultat.stdout == sortie


@pytest.mark.parametrize("maximum", [0, 10, ENVELOPPE_MAX])
def test_un_octet_de_plus_que_la_borne_est_stdout_depasse(monde, maximum):
    monde.regler(stdout=FUITE_STDOUT + b"y" * maximum, sommeil=20)
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.STDOUT_DEPASSE,
        profil_intact=False,
        apres_p=True,
        sortie_max=maximum + len(FUITE_STDOUT) - 1,
    )
    # Arret du groupe des le depassement, sans attendre l'echeance.
    assert time.monotonic() - debut < DELAI_LONG / 2
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    texte = "".join(traceback.format_exception(refus)) + repr(refus.args)
    assert FUITE_STDOUT.decode() not in texte


def test_la_borne_par_defaut_est_enveloppe_max(monde):
    monde.regler(stdout=b"z" * (ENVELOPPE_MAX + 1))
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus(
        monde, prep, nom, Code.STDOUT_DEPASSE, profil_intact=False, apres_p=True
    )


# ---------------------------------------------------------------------------------
# Sortie d'erreur du moteur (S1, Q6 renversee) : gardee, bornee, jamais bloquante
# ---------------------------------------------------------------------------------


def _octets(n: int) -> bytes:
    """`n` octets sans motif court : un prefixe faux ne passe pas pour le bon."""
    return os.urandom(n)


def test_la_borne_de_stderr_est_64_kio():
    assert lc.STDERR_MAX == STDERR_MAX


def test_stderr_rendu_octet_pour_octet_et_stdout_inchange(monde):
    erreur = b"\x00\xff\r\nerreur: \xc3\x28 pas de l'utf-8\n" + FUITE_STDERR_O
    monde.regler(stdout=b"enveloppe", stderr=erreur, rc=1)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.stderr == erreur
    assert resultat.stderr_tronque is False
    assert resultat.stdout == b"enveloppe"
    assert resultat.code == 1


def test_un_stderr_vide_est_rendu_vide_non_tronque(monde):
    monde.regler(stdout=b"enveloppe")
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.stderr == b""
    assert resultat.stderr_tronque is False


@pytest.mark.parametrize("ordre", ["stdout_puis_stderr", "stderr_puis_stdout"])
def test_un_stderr_de_la_taille_exacte_de_la_borne_est_rendu_entier(monde, ordre):
    erreur = _octets(STDERR_MAX)
    sortie = _octets(1000)
    monde.regler(stdout=sortie, stderr=erreur, ordre=ordre)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.stderr == erreur
    assert resultat.stderr_tronque is False
    assert resultat.stdout == sortie


@pytest.mark.parametrize(
    "taille", [STDERR_MAX + 1, PLUSIEURS_MIO], ids=["borne+1", "4-mio"]
)
@pytest.mark.parametrize("ordre", ["stdout_puis_stderr", "stderr_puis_stdout"])
def test_un_stderr_au_dela_de_la_borne_est_tronque_sans_bloquer_ni_refuser(
    monde, taille, ordre
):
    """Le surplus est lu et jete : le chef n'est jamais bloque sur un tube plein
    (il finirait par l'echeance), aucun refus, stdout intact, prefixe garde."""
    erreur = _octets(taille)
    sortie = _octets(2000)
    monde.regler(stdout=sortie, stderr=erreur, ordre=ordre, rc=0)
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    resultat = monde.lancer(prep, nom, delai_s=DELAI_LONG)
    assert time.monotonic() - debut < DELAI_LONG / 2
    assert resultat.stderr_tronque is True
    assert len(resultat.stderr) == STDERR_MAX
    assert resultat.stderr == erreur[:STDERR_MAX]
    assert resultat.stdout == sortie
    assert resultat.code == 0
    (appel,) = monde.lances()
    assert recolte(appel["pid"])


def test_gros_stderr_et_gros_stdout_entrelaces_sans_blocage(monde):
    sortie = _octets(ENVELOPPE_MAX)
    erreur = _octets(PLUSIEURS_MIO)
    monde.regler(stdout=sortie, stderr=erreur, ordre="entrelace", morceau=2**16)
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    resultat = monde.lancer(prep, nom, delai_s=DELAI_LONG)
    assert time.monotonic() - debut < DELAI_LONG / 2
    assert resultat.stdout == sortie
    assert resultat.stderr == erreur[:STDERR_MAX]
    assert resultat.stderr_tronque is True
    assert resultat.code == 0


def test_un_gros_stderr_ne_change_pas_la_borne_de_stdout(monde):
    """Seul stdout est une cause de refus : un stderr abondant ne compte pas dans
    sortie_max, un stdout qui la depasse est refuse meme sous un gros stderr."""
    monde.regler(
        stdout=b"x" * 10, stderr=_octets(PLUSIEURS_MIO), ordre="stderr_puis_stdout"
    )
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom, sortie_max=10)
    assert resultat.stdout == b"x" * 10
    monde.regler(
        stdout=b"x" * 11,
        stderr=_octets(PLUSIEURS_MIO),
        ordre="stderr_puis_stdout",
        sommeil=20,
    )
    exiger_refus(
        monde,
        prep,
        nom,
        Code.STDOUT_DEPASSE,
        profil_intact=False,
        apres_p=True,
        sortie_max=10,
    )


@pytest.mark.parametrize("hors_groupe", [False, True], ids=["groupe", "setsid"])
def test_chef_sorti_et_descendant_qui_ne_tient_que_stderr_rend_sans_attendre(
    monde, hors_groupe
):
    """T1 (S1-1) : chef sorti et stdout a EOF, on n'attend pas l'EOF de stderr.
    Arret du groupe, puis ce qui est deja dans le tube de stderr est garde (ici, ce
    que le descendant a ecrit avant le chef, devant celui du chef : ces octets-la
    sont lus par la boucle, pas par le vidage, voir le banc suivant). Un descendant
    hors du groupe (setsid), que killpg n'atteint pas, ne fait jamais d'un `-p` fini
    une ECHEANCE : stderr seul n'est jamais une cause de refus."""
    monde.regler(
        stdout=b"enveloppe",
        stderr=b"du-chef",
        rc=0,
        descendant={
            "tient_stdout": False,
            "tient_stderr": True,
            "ignore_term": True,
            "hors_groupe": hors_groupe,
            "stderr": "du-descendant;",
        },
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    resultat = monde.lancer(prep, nom, delai_s=DELAI_LONG)
    # Sortie normale : ni echeance, ni grace de SIGTERM.
    assert time.monotonic() - debut < lc.GRACE_ARRET_S
    assert resultat.code == 0
    assert resultat.stdout == b"enveloppe"
    assert resultat.stderr == b"du-descendant;du-chef"
    assert resultat.stderr_tronque is False
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    if not hors_groupe:
        assert mort_au_retour(appel["descendant"])


def test_octets_arrives_dans_stderr_apres_la_boucle_sont_rendus_et_bornes(
    monde, monkeypatch
):
    """H4-1 : ce qui entre dans le tube de stderr une fois le chef sorti et stdout a
    EOF, donc au-dela de ce que la boucle a lu, est lu par le vidage (borne a
    STDERR_MAX, `stderr_tronque` vrai). Un descendant hors groupe attend la fin du
    chef puis ecrit ~300 Kio ; l'arret du groupe est ralenti pour que l'ecriture
    precede le vidage. Sans lecture du tube a la fin, stderr serait vide ; avec une
    seule lecture, il serait garni mais non marque tronque."""
    total = 300_000
    attendu = bytes((i * 7) % 251 for i in range(total))[:STDERR_MAX]
    monde.regler(
        stdout=b"enveloppe",
        stderr=b"",
        rc=0,
        descendant={
            "tient_stdout": False,
            "tient_stderr": True,
            "hors_groupe": True,
            "apres_fin_octets": total,
        },
    )
    nom = monde.deposer()
    prep = monde.preparer()
    vrai = lc._signaler_groupe

    def ralenti(groupe, signal_):
        vrai(groupe, signal_)
        if signal_ == signal.SIGKILL:
            time.sleep(0.5)

    monkeypatch.setattr(lc, "_signaler_groupe", ralenti)
    resultat = monde.lancer(prep, nom, delai_s=DELAI_LONG)
    assert resultat.code == 0
    assert resultat.stdout == b"enveloppe"
    assert resultat.stderr == attendu
    assert resultat.stderr_tronque is True
    (appel,) = monde.lances()
    assert recolte(appel["pid"])


def test_chef_sorti_et_descendant_hors_groupe_qui_tient_stdout_est_une_echeance(
    monde,
):
    """Miroir de T1 : le porteur de stdout hors du groupe (F9, accepte) garde stdout
    ouvert ; sans EOF de stdout, c'est l'echeance, bornee."""
    monde.regler(
        stdout=b"enveloppe",
        rc=0,
        descendant={"tient_stdout": True, "ignore_term": True, "hors_groupe": True},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    assert time.monotonic() - debut < DELAI_COURT + lc.GRACE_ARRET_S + 3
    (appel,) = monde.lances()
    assert recolte(appel["pid"])


def test_l_echeance_avec_un_petit_enfant_qui_tient_stderr(monde):
    monde.regler(
        stderr=FUITE_STDERR,
        sommeil=20,
        descendant={"tient_stdout": False, "tient_stderr": True, "ignore_term": True},
    )
    nom = monde.deposer()
    prep = monde.preparer()
    debut = time.monotonic()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    assert time.monotonic() - debut < DELAI_COURT + lc.GRACE_ARRET_S + 3
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert mort_au_retour(appel["descendant"])
    assert fuites_de_la_chaine(refus, FUITE_STDERR_O) == []


def _exiger_refus_sans_stderr(refus, caplog, capfd):
    """Un refus n'expose rien de stderr : ni message, args, repr, attributs, chaine
    __cause__/__context__, cadres de traceback (K5), ni journal, ni flux."""
    assert fuites_de_la_chaine(refus, FUITE_STDERR_O) == []
    assert not _porte_la_fuite(refus, marque=FUITE_STDERR_O)
    texte = "".join(traceback.format_exception(refus)) + repr(refus) + str(refus)
    assert FUITE_STDERR not in texte
    assert caplog.records == []
    sortie, erreur = capfd.readouterr()
    assert FUITE_STDERR not in sortie + erreur
    assert sortie == "" and erreur == ""


@pytest.mark.parametrize("ordre", ["stdout_puis_stderr", "stderr_puis_stdout"])
def test_une_echeance_n_expose_rien_de_stderr(monde, caplog, capfd, ordre):
    caplog.set_level(logging.DEBUG)
    monde.regler(stdout=b"debut", stderr=FUITE_STDERR_O * 8, ordre=ordre, sommeil=20)
    nom = monde.deposer()
    prep = monde.preparer()
    capfd.readouterr()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    _exiger_refus_sans_stderr(refus, caplog, capfd)


def test_un_stdout_depasse_n_expose_rien_de_stderr(monde, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    monde.regler(
        stdout=b"y" * 64,
        stderr=FUITE_STDERR_O * 8,
        ordre="stderr_puis_stdout",
        sommeil=20,
    )
    nom = monde.deposer()
    prep = monde.preparer()
    capfd.readouterr()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.STDOUT_DEPASSE,
        profil_intact=False,
        apres_p=True,
        sortie_max=10,
    )
    _exiger_refus_sans_stderr(refus, caplog, capfd)


def test_une_erreur_inattendue_apres_du_stderr_lu_est_un_refus_sans_ses_octets(
    monde, monkeypatch, caplog, capfd
):
    """K5 etendu a stderr : stderr ecrit et lu d'abord (pause de 0,5 s), puis une
    OSError sur le tube de stdout ; la LectureRefusee et les cadres ne gardent rien
    des octets de stderr deja lus. L'injection sur le tube de stderr lui-meme est
    le banc suivant (S1-4 : une os.read epiee voit bien ces lectures)."""
    caplog.set_level(logging.DEBUG)
    monde.regler(
        stdout=FUITE_STDOUT,
        stderr=FUITE_STDERR_O * 4,
        ordre="stderr_puis_stdout",
        pause=0.5,
        rc=0,
    )
    nom = monde.deposer()
    prep = monde.preparer()
    reel_read = os.read
    piege = {"fd": None, "leve": 0}

    def read(fd, n):
        if fd == piege["fd"]:
            piege["leve"] += 1
            raise OSError(errno.EIO, "erreur injectee par le banc")
        donnees = reel_read(fd, n)
        if FUITE_STDOUT in donnees:
            piege["fd"] = fd
        return donnees

    capfd.readouterr()
    monkeypatch.setattr(os, "read", read)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom, delai_s=DELAI_LONG)
    monkeypatch.setattr(os, "read", reel_read)
    assert piege["leve"] >= 1, "l'injection n'a pas ete atteinte"
    assert isinstance(refus.value.code, Code)
    _exiger_refus_sans_stderr(refus.value, caplog, capfd)
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert verrou_tenu(monde)


def _descripteurs() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


@pytest.mark.parametrize(
    "injectee",
    [OSError(errno.EIO, "erreur injectee par le banc"), KeyboardInterrupt, SystemExit],
    ids=["eio", "interruption", "systemexit"],
)
def test_une_erreur_sur_le_tube_de_stderr_lui_meme(monde, monkeypatch, injectee):
    """T2 (S1-2, S1-4) : l'erreur surgit sur une seconde lecture du tube de stderr
    (fd repere par la marque ; le chef, bloque sur un tube plein, est vivant).
    OSError : LectureRefusee MOTEUR_ARRETE. KeyboardInterrupt, SystemExit :
    remontes tels quels. Dans les trois cas, rien des octets de stderr deja lus
    dans la chaine ni les cadres (K5), groupe arrete, chef recolte, aucun
    descripteur gagne ni perdu, verrou tenu."""
    monde.regler(
        stdout=FUITE_STDOUT,
        stderr=FUITE_STDERR_O * (4 * STDERR_MAX // len(FUITE_STDERR_O)),
        ordre="stderr_puis_stdout",
        sommeil=20,
    )
    nom = monde.deposer()
    prep = monde.preparer()
    reel_read = os.read
    piege = {"fd": None, "leve": 0}

    def read(fd, n):
        if fd == piege["fd"]:
            piege["leve"] += 1
            raise injectee
        donnees = reel_read(fd, n)
        if FUITE_STDERR_O in donnees:
            piege["fd"] = fd
        return donnees

    attendue = lc.LectureRefusee if isinstance(injectee, OSError) else injectee
    avant = _descripteurs()
    monkeypatch.setattr(os, "read", read)
    with pytest.raises(attendue) as erreur:
        monde.lancer(prep, nom, delai_s=DELAI_LONG)
    monkeypatch.setattr(os, "read", reel_read)
    assert piege["leve"] >= 1, "l'injection n'a pas ete atteinte"
    if attendue is lc.LectureRefusee:
        assert erreur.value.code == Code.MOTEUR_ARRETE
    assert fuites_de_la_chaine(erreur.value, FUITE_STDERR_O) == []
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert _descripteurs() == avant
    assert verrou_tenu(monde)


def test_une_interruption_pendant_la_grace_ne_garde_ni_stdout_ni_stderr(monde):
    """T2 (S1-2) : ECHEANCE, le chef ignore SIGTERM ; la KeyboardInterrupt tombe
    pendant la grace (DELAI_COURT + GRACE_ARRET_S / 2). Elle remonte, le groupe est
    arrete, et ni sa chaine ni les cadres de ses tracebacks ne portent les octets
    deja lus, de stdout comme de stderr (K5). Gestionnaire SIGINT pose et restaure
    comme dans test_une_interruption_arrete_le_groupe_et_remonte."""
    monde.regler(
        stdout=FUITE_STDOUT,
        stderr=FUITE_STDERR_O,
        sommeil=20,
        ignore_term=True,
    )
    nom = monde.deposer()
    prep = monde.preparer()
    precedent = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        minuterie = threading.Timer(
            DELAI_COURT + lc.GRACE_ARRET_S / 2, os.kill, (os.getpid(), signal.SIGINT)
        )
        debut = time.monotonic()
        minuterie.start()
        try:
            with pytest.raises(KeyboardInterrupt) as interruption:
                monde.lancer(prep, nom, delai_s=DELAI_COURT)
        finally:
            minuterie.cancel()
    finally:
        signal.signal(signal.SIGINT, precedent)
    # Tombee pendant la grace, pas apres : sinon le banc ne prouve rien.
    assert time.monotonic() - debut < DELAI_COURT + lc.GRACE_ARRET_S
    assert fuites_de_la_chaine(interruption.value, FUITE_STDOUT) == []
    assert fuites_de_la_chaine(interruption.value, FUITE_STDERR_O) == []
    (appel,) = monde.lances()
    assert recolte(appel["pid"])
    assert mort_au_retour(appel["pid"])
    assert verrou_tenu(monde)


def test_le_repr_du_resultat_ne_porte_pas_stderr_meme_tronque(monde):
    monde.regler(stdout=b"enveloppe", stderr=FUITE_STDERR_O * (STDERR_MAX // 8))
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.stderr_tronque is True
    assert FUITE_STDERR not in repr(resultat)
    assert FUITE_STDERR not in str(resultat)
    with pytest.raises(FrozenInstanceError):
        resultat.stderr = b""


# ---------------------------------------------------------------------------------
# Aucune fuite de stdout
# ---------------------------------------------------------------------------------


def test_ni_repr_ni_str_ni_journal_ni_flux_ne_portent_stdout(monde, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    monde.regler(stdout=FUITE_STDOUT, stderr=FUITE_STDERR)
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert resultat.stdout == FUITE_STDOUT
    assert FUITE_STDOUT.decode() not in repr(resultat)
    assert FUITE_STDOUT.decode() not in str(resultat)
    assert caplog.records == []
    sortie, erreur = capfd.readouterr()
    assert sortie == "" and erreur == ""
    assert resultat.stderr == FUITE_STDERR_O
    assert FUITE_STDERR not in repr(resultat)
    assert FUITE_STDERR not in str(resultat)


def test_un_refus_ne_porte_que_son_code(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.managed.unlink()
    refus = exiger_refus(monde, prep, nom, Code.MANAGED_ABSENT)
    assert str(refus) == str(Code.MANAGED_ABSENT)
    assert {str(a) for a in refus.args} <= {str(Code.MANAGED_ABSENT)}


# ---------------------------------------------------------------------------------
# Managed : rendu, present, a root, sans ecriture tierce, egal au rendu
# ---------------------------------------------------------------------------------


def test_le_managed_egal_au_rendu_et_a_root_laisse_lancer(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    assert monde.lancer(prep, nom).code == 0


def test_le_managed_absent_est_refuse(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.managed.unlink()
    exiger_refus(monde, prep, nom, Code.MANAGED_ABSENT)


@pytest.mark.parametrize(
    "alterer",
    [
        lambda o: o + b" ",
        lambda o: o[:-1],
        lambda o: o[:10] + bytes([o[10] ^ 1]) + o[11:],
        lambda o: b"",
        lambda o: o + b"\x00" * (BORNE_MANAGED - len(o)),
    ],
    ids=["octet-ajoute", "octet-retire", "octet-change", "vide", "borne-exacte"],
)
def test_le_managed_different_du_rendu_est_refuse(monde, alterer):
    nom = monde.deposer()
    prep = monde.preparer()
    octets = alterer(rendre_settings_managed().encode())
    monde.poser_managed(octets)
    exiger_refus(monde, prep, nom, Code.MANAGED_DIFFERENT)


def test_le_managed_au_dela_de_la_borne_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    rendu = rendre_settings_managed().encode()
    monde.poser_managed(rendu + b" " * (BORNE_MANAGED + 1 - len(rendu)))
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_managed_en_lien_vers_un_rendu_conforme_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    cible = monde.managed.parent / "vrai.json"
    cible.write_bytes(rendre_settings_managed().encode())
    cible.chmod(0o644)
    monde.declarer_root(cible)
    monde.managed.unlink()
    monde.managed.symlink_to(cible)
    monde.declarer_root(monde.managed)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_managed_repertoire_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.managed.unlink()
    monde.managed.mkdir(mode=0o755)
    monde.declarer_root(monde.managed)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_managed_fifo_est_illisible_sans_bloquer(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.managed.unlink()
    os.mkfifo(monde.managed, 0o644)
    monde.declarer_root(monde.managed)
    fini = threading.Event()

    def debloquer():
        # Une ouverture bloquante du FIFO attendrait un ecrivain : apres 3 s, le banc
        # en ouvre un et le ferme (EOF). Le banc echoue alors au lieu de pendre.
        if not fini.wait(3):
            os.close(os.open(monde.managed, os.O_RDWR))

    garde = threading.Thread(target=debloquer)
    garde.start()
    try:
        debut = time.monotonic()
        exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)
        assert time.monotonic() - debut < 3
    finally:
        fini.set()
        garde.join()


@pytest.mark.parametrize("mode", [0o664, 0o646, 0o666, 0o620, 0o602])
def test_le_managed_inscriptible_par_le_groupe_ou_les_autres_est_illisible(monde, mode):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_managed(rendre_settings_managed().encode(), mode=mode)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_managed_qui_n_est_pas_a_root_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.a_root.clear()
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


@pytest.mark.skipif(os.geteuid() == 0, reason="root lit un fichier 0000")
def test_le_managed_illisible_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.chmod_temporaire(monde.managed, 0o000)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


@pytest.mark.parametrize(
    "erreur", [ValueError("rendu"), DefinitionInvalide("rendu")], ids=type
)
def test_un_rendu_du_managed_qui_leve_est_managed_rendu(monde, monkeypatch, erreur):
    # Le rendu se remplace la ou le module peut le prendre : dans son module
    # d'origine, et sous son nom dans le module du Lecteur s'il l'y importe.
    def leve():
        raise erreur

    nom = monde.deposer()
    prep = monde.preparer()
    monkeypatch.setattr(rendu_claude_code, "rendre_settings_managed", leve)
    if hasattr(lc, "rendre_settings_managed"):
        monkeypatch.setattr(lc, "rendre_settings_managed", leve)
    exiger_refus(monde, prep, nom, Code.MANAGED_RENDU)


# ---------------------------------------------------------------------------------
# Config dir et journal
# ---------------------------------------------------------------------------------


def test_un_settings_du_config_dir_absent_est_refuse_config_sans_le_recreer(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    (monde.config / "settings.json").unlink()
    exiger_refus(monde, prep, nom, Code.CONFIG)
    assert not (monde.config / "settings.json").exists()


def test_un_settings_absent_des_la_preparation_est_refuse_config_au_lancement(monde):
    (monde.config / "settings.json").unlink()
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus(monde, prep, nom, Code.CONFIG)
    assert not (monde.config / "settings.json").exists()


def test_un_settings_change_apres_la_preparation_est_refuse(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    (monde.config / "settings.json").write_text("{}")
    profil = monde.empreinte_profil()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom)
    # Revalidation (CHEMINS) ou controle du Lecteur (CONFIG) : l'un ou l'autre.
    assert refus.value.code in (Code.CHEMINS, Code.CONFIG)
    assert monde.lances() == []
    assert monde.empreinte_profil() == profil
    assert (monde.config / "settings.json").read_text() == "{}"


@pytest.mark.parametrize(
    "injection",
    [
        {"lire_attributs": lambda f: 0},
        {"lire_attributs": lambda f: (_ for _ in ()).throw(FileNotFoundError(f))},
        {"parent_modifiable": lambda p: True},
    ],
    ids=["sans-ajout-seul", "absent", "parent-modifiable"],
)
def test_un_journal_non_protege_est_refuse_journal(monde, injection):
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus(monde, prep, nom, Code.JOURNAL, **injection)


# ---------------------------------------------------------------------------------
# Verrou relu a chaque -p
# ---------------------------------------------------------------------------------


def test_un_verrou_remplace_apres_la_preparation_est_refuse(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    fichier = monde.lecteur / lanceur.FICHIER_VERROU
    fichier.unlink()
    fichier.touch(mode=0o600)
    profil = monde.empreinte_profil()
    lances = len(monde.lances())
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom)
    assert refus.value.code == Code.VERROU
    assert len(monde.lances()) == lances
    assert monde.empreinte_profil() == profil
    os.fstat(prep.verrou)  # toujours ouvert : ferme par l'appelant seul


def test_un_verrou_supprime_apres_la_preparation_est_refuse_verrou(monde):
    """K3 : le fichier de verrou retire (pas remplace) est un VERROU, pas CHEMINS."""
    nom = monde.deposer()
    prep = monde.preparer()
    (monde.lecteur / lanceur.FICHIER_VERROU).unlink()
    profil = monde.empreinte_profil()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom)
    assert refus.value.code == Code.VERROU
    assert monde.lances() == []
    assert monde.empreinte_profil() == profil
    assert not (monde.lecteur / lanceur.FICHIER_VERROU).exists()
    os.fstat(prep.verrou)


# ---------------------------------------------------------------------------------
# Nom et document
# ---------------------------------------------------------------------------------

HEX = "a" * 64


@pytest.mark.parametrize(
    "nom",
    [
        "",
        "a.txt",
        HEX[:63] + ".txt",
        HEX + "a.txt",
        HEX.upper() + ".txt",
        HEX + ".exe",
        HEX + ".TXT",
        HEX + ".txt\n",
        HEX + ".txt/",
        "../" + HEX + ".txt",
        "/" + HEX + ".txt",
        HEX + ".pdf.txt",
        HEX,
    ],
)
def test_un_nom_non_conforme_est_refuse_document_nom(monde, nom):
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NOM)


def test_un_document_absent_est_refuse(monde):
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, HEX + ".pdf", Code.DOCUMENT_ABSENT)


def _poser_dans_la_boite(monde, nom: str, contenu: bytes, mode: int) -> Path:
    fichier = monde.boite / nom
    fichier.write_bytes(contenu)
    fichier.chmod(mode)
    return fichier


@pytest.mark.parametrize("mode", [0o600, 0o440, 0o404, 0o444, 0o500])
def test_un_document_au_mauvais_mode_est_non_conforme(monde, mode):
    contenu = b"document au mauvais mode\n"
    nom = hashlib.sha256(contenu).hexdigest() + ".txt"
    _poser_dans_la_boite(monde, nom, contenu, mode)
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


def test_un_document_a_l_empreinte_fausse_est_non_conforme(monde):
    nom = hashlib.sha256(b"annonce").hexdigest() + ".txt"
    _poser_dans_la_boite(monde, nom, b"autre contenu", 0o400)
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


def test_un_document_en_lien_est_non_conforme(monde):
    contenu = b"document lie\n"
    nom = hashlib.sha256(contenu).hexdigest() + ".txt"
    cible = monde.sources / "cible"
    cible.write_bytes(contenu)
    cible.chmod(0o400)
    (monde.boite / nom).symlink_to(cible)
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


def test_un_document_a_deux_liens_est_non_conforme(monde):
    nom = monde.deposer()
    os.link(monde.boite / nom, monde.sources / "second-lien")
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


def test_un_repertoire_au_nom_d_un_document_est_non_conforme(monde):
    nom = HEX + ".txt"
    (monde.boite / nom).mkdir(mode=0o700)
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


def test_un_document_fifo_est_non_conforme_sans_bloquer(monde):
    nom = HEX + ".txt"
    os.mkfifo(monde.boite / nom, 0o400)
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


# K4 : une erreur du systeme pendant la conformite n'est pas une alteration du
# document. DOCUMENT_ILLISIBLE (systemique), jamais DOCUMENT_NON_CONFORME.


@pytest.mark.skipif(os.geteuid() == 0, reason="root traverse une boite 0600")
def test_une_boite_non_traversable_a_l_ouverture_du_document_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    # Toujours privee (aucun acces tiers), lisible, mais sans x : l'ouverture du
    # document par la boite echoue en EACCES.
    monde.chmod_temporaire(monde.boite, 0o600)
    exiger_refus(monde, prep, nom, Code.DOCUMENT_ILLISIBLE)


def _ouverture_qui_echoue(monkeypatch, nom: str, numero: int):
    reel_open = os.open

    def ouvrir(chemin, *a, **kw):
        if os.fspath(chemin) == nom or os.path.basename(os.fspath(chemin)) == nom:
            raise OSError(numero, os.strerror(numero), nom)
        return reel_open(chemin, *a, **kw)

    monkeypatch.setattr(os, "open", ouvrir)


@pytest.mark.parametrize(
    "numero", [errno.EACCES, errno.EMFILE, errno.ENFILE, errno.EIO, errno.ENOMEM]
)
def test_une_erreur_systeme_a_l_ouverture_du_document_est_illisible(
    monde, monkeypatch, numero
):
    nom = monde.deposer()
    assert stat.S_IMODE(os.lstat(monde.boite / nom).st_mode) == 0o400
    prep = monde.preparer()
    monde.poser_profil_altere()
    _ouverture_qui_echoue(monkeypatch, nom, numero)
    exiger_refus(monde, prep, nom, Code.DOCUMENT_ILLISIBLE)


def test_une_lecture_du_document_en_echec_est_illisible(monde, monkeypatch):
    nom = monde.deposer()
    document = os.lstat(monde.boite / nom)
    prep = monde.preparer()
    monde.poser_profil_altere()
    reel_read, reel_fstat = os.read, os.fstat
    leve = []

    def read(fd, n):
        etat = reel_fstat(fd)
        if (etat.st_dev, etat.st_ino) == (document.st_dev, document.st_ino):
            leve.append(fd)
            raise OSError(errno.EIO, "erreur injectee par le banc")
        return reel_read(fd, n)

    monkeypatch.setattr(os, "read", read)
    exiger_refus(monde, prep, nom, Code.DOCUMENT_ILLISIBLE)
    assert leve, "la lecture du document n'a pas ete atteinte"


def test_une_erreur_au_fstat_de_la_boite_est_chemins(monde, monkeypatch):
    """K9 : l'OSError du fstat de la boite (controle « repertoire prive ») sort en
    LectureRefusee CHEMINS, pas en OSError brute."""
    nom = monde.deposer()
    boite = os.lstat(monde.boite)
    prep = monde.preparer()
    monde.poser_profil_altere()
    fstat_du_monde = os.fstat
    leve = []

    def fstat(fd):
        etat = fstat_du_monde(fd)
        if (etat.st_dev, etat.st_ino) == (boite.st_dev, boite.st_ino):
            leve.append(fd)
            raise OSError(errno.EIO, "erreur injectee par le banc")
        return etat

    monkeypatch.setattr(os, "fstat", fstat)
    exiger_refus(monde, prep, nom, Code.CHEMINS)
    assert leve, "le fstat de la boite n'a pas ete atteint"


def test_un_document_depose_est_lance_sous_son_chemin_resolu(monde):
    contenu = b"%PDF-1.4 faux pdf du banc"
    nom = monde.deposer(contenu)
    assert nom.endswith(".pdf")
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    assert appel["argv"][-1] == (
        f"Lis le document {monde.lecteur.resolve()}/boite_entree/{nom} "
        "avec Read et rends sa sortie."
    )


# ---------------------------------------------------------------------------------
# Profil du Lecteur : reecrit a chaque -p, jamais sur un refus anterieur
# ---------------------------------------------------------------------------------


def test_le_profil_du_lecteur_est_ecrit_au_lancement(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    assert monde.profil_ecrit() == monde.profil_attendu()


def test_un_profil_altere_est_reecrit(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    (monde.lecteur / ".claude" / "agents" / "intrus.md").parent.mkdir(exist_ok=True)
    (monde.lecteur / ".claude" / "agents" / "intrus.md").write_text("intrus")
    monde.lancer(prep, nom)
    assert monde.profil_ecrit() == monde.profil_attendu()


def test_le_profil_est_reecrit_a_chaque_lancement_meme_intact(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    premier = monde.empreinte_profil()
    monde.lancer(prep, nom)
    second = monde.empreinte_profil()
    assert premier[1] == second[1] == monde.profil_attendu()
    assert premier[0] != second[0]


def test_un_profil_qui_ne_s_ecrit_pas_est_refuse_profil(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    monde.chmod_temporaire(monde.lecteur, 0o500)
    exiger_refus(monde, prep, nom, Code.PROFIL, profil_intact=False)
    assert monde.versions_lues() == []


# ---------------------------------------------------------------------------------
# Ordre des controles (§2) : le premier en defaut l'emporte
# ---------------------------------------------------------------------------------


def test_le_nom_passe_avant_tout(monde):
    prep = monde.preparer()
    monde.managed.unlink()
    (monde.config / "settings.json").unlink()
    exiger_refus(monde, prep, "invalide", Code.DOCUMENT_NOM)


def test_la_revalidation_du_verrou_passe_avant_le_managed(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    fichier = monde.lecteur / lanceur.FICHIER_VERROU
    fichier.unlink()
    fichier.touch(mode=0o600)
    monde.managed.unlink()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom)
    assert refus.value.code == Code.VERROU


def test_le_managed_passe_avant_le_config_dir(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.managed.unlink()
    (monde.config / "settings.json").unlink()
    exiger_refus(monde, prep, nom, Code.MANAGED_ABSENT)


def test_le_config_dir_passe_avant_le_journal(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    (monde.config / "settings.json").unlink()
    exiger_refus(monde, prep, nom, Code.CONFIG, lire_attributs=lambda f: 0)


def test_le_journal_passe_avant_le_document(monde):
    prep = monde.preparer()
    monde.poser_profil_altere()
    exiger_refus(monde, prep, HEX + ".txt", Code.JOURNAL, lire_attributs=lambda f: 0)


def test_le_document_passe_avant_le_profil_et_la_version(monde):
    prep = monde.preparer()
    monde.poser_profil_altere()
    monde.ecrire_moteur("2.1.322", VERSION_AUTRE)
    exiger_refus(monde, prep, HEX + ".txt", Code.DOCUMENT_ABSENT)
    assert monde.versions_lues() == []


# ---------------------------------------------------------------------------------
# L1 (H1) : le masque de signaux du processus est rendu tel qu'avant l'appel, quel
# que soit le chemin ; le moteur demarre avec ce masque-la.
# ---------------------------------------------------------------------------------

# Masque non vide pose par le banc avant l'appel : un code qui « remet a zero » au
# lieu de retablir est vu, comme un code qui laisse tout bloque.
MASQUE_DU_BANC = frozenset({signal.SIGUSR2, signal.SIGWINCH})


def masque_courant() -> set:
    return set(signal.pthread_sigmask(signal.SIG_BLOCK, []))


def en_bits(signaux) -> int:
    return sum(1 << (int(s) - 1) for s in signaux)


@contextlib.contextmanager
def masque_pose(signaux=MASQUE_DU_BANC):
    precedent = signal.pthread_sigmask(signal.SIG_SETMASK, signaux)
    try:
        yield set(signaux)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, precedent)


def _chemin_succes(monde, prep, nom, monkeypatch):
    monde.regler(rc=0)
    assert monde.lancer(prep, nom).code == 0


def _chemin_refus_avant(monde, prep, nom, monkeypatch):
    monde.managed.unlink()
    with pytest.raises(lc.LectureRefusee):
        monde.lancer(prep, nom)


def _chemin_moteur_non_lance(monde, prep, nom, monkeypatch):
    def version_puis_retrait(moteur, environnement, repertoire):
        Path(moteur).chmod(0o644)
        return VERSION_OK

    with pytest.raises(lc.LectureRefusee):
        monde.lancer(prep, nom, version_moteur=version_puis_retrait)


def _chemin_echeance(monde, prep, nom, monkeypatch):
    monde.regler(sommeil=20)
    with pytest.raises(lc.LectureRefusee):
        monde.lancer(prep, nom, delai_s=DELAI_COURT)


def _chemin_erreur_de_lecture(monde, prep, nom, monkeypatch):
    monde.regler(stdout=FUITE_STDOUT * 4, rc=0)
    reel_read = os.read
    piege = {"fd": None}

    def read(fd, n):
        if fd == piege["fd"]:
            raise OSError(errno.EIO, "erreur injectee par le banc")
        donnees = reel_read(fd, n)
        if FUITE_STDOUT in donnees:
            piege["fd"] = fd
        return donnees

    monkeypatch.setattr(os, "read", read)
    try:
        with pytest.raises(lc.LectureRefusee):
            monde.lancer(prep, nom)
    finally:
        monkeypatch.setattr(os, "read", reel_read)


def _chemin_interruption(monde, prep, nom, monkeypatch):
    monde.regler(sommeil=20)
    precedent = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        minuterie = threading.Timer(0.8, os.kill, (os.getpid(), signal.SIGINT))
        minuterie.start()
        try:
            with pytest.raises(KeyboardInterrupt):
                monde.lancer(prep, nom, delai_s=DELAI_LONG)
        finally:
            minuterie.cancel()
    finally:
        signal.signal(signal.SIGINT, precedent)


CHEMINS_DU_MASQUE = {
    "succes": (_chemin_succes, True),
    "refus-avant-lancement": (_chemin_refus_avant, False),
    "moteur-non-lance": (_chemin_moteur_non_lance, False),
    "echeance": (_chemin_echeance, True),
    "erreur-de-lecture": (_chemin_erreur_de_lecture, True),
    "interruption": (_chemin_interruption, True),
}


@pytest.mark.parametrize("chemin", list(CHEMINS_DU_MASQUE))
def test_le_masque_de_signaux_est_rendu_tel_qu_avant_l_appel(
    monde, monkeypatch, chemin
):
    """L1 : succes, refus, exception, interruption : le masque du processus apres
    lancer_lecteur est celui d'avant ; un -p lance a recu ce meme masque."""
    executer, lance = CHEMINS_DU_MASQUE[chemin]
    nom = monde.deposer()
    prep = monde.preparer()
    with masque_pose() as avant:
        executer(monde, prep, nom, monkeypatch)
        apres = masque_courant()
    assert apres == avant
    if lance:
        (appel,) = monde.lances()
        assert appel["sigblk"] == en_bits(avant)


def test_le_moteur_demarre_avec_le_masque_vide_quand_l_appelant_n_en_a_pas(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    with masque_pose(frozenset()):
        assert monde.lancer(prep, nom).code == 0
        assert masque_courant() == set()
    (appel,) = monde.lances()
    assert appel["sigblk"] == 0


def test_une_interruption_juste_apres_le_blocage_des_signaux_ne_laisse_pas_le_masque(
    monde, monkeypatch
):
    """H1, forme deterministe : le signal arrive juste avant le blocage, son
    gestionnaire Python ne passe qu'apres, dans l'enveloppe de pthread_sigmask
    (Lib/signal.py). Le banc rejoue ce moment : le premier appel qui ajoute des
    signaux au masque les bloque reellement, puis leve KeyboardInterrupt. Exige :
    l'interruption remonte, le masque est celui d'avant, et le lancement suivant
    donne au moteur ce masque-la (pas celui qu'aurait laisse l'interruption)."""
    nom = monde.deposer()
    prep = monde.preparer()
    reel = signal.pthread_sigmask
    piege = {"leve": 0}

    def sigmask(comment, signaux):
        precedent = reel(comment, signaux)
        if piege["leve"] == 0 and set(reel(signal.SIG_BLOCK, [])) - set(precedent):
            piege["leve"] += 1
            raise KeyboardInterrupt
        return precedent

    with masque_pose() as avant:
        monkeypatch.setattr(signal, "pthread_sigmask", sigmask)
        try:
            with pytest.raises(KeyboardInterrupt):
                monde.lancer(prep, nom)
        finally:
            monkeypatch.setattr(signal, "pthread_sigmask", reel)
        assert piege["leve"] == 1, "le blocage des signaux n'a pas ete atteint"
        assert masque_courant() == avant
        assert monde.lancer(prep, nom).code == 0
        assert masque_courant() == avant
    appel = monde.lances()[-1]
    assert appel["sigblk"] == en_bits(avant)
    assert verrou_tenu(monde)


def test_le_masque_survit_a_des_interruptions_reelles_pendant_le_blocage(monde):
    """H1, forme de la reproduction : SIGALRM toutes les 100 us, gestionnaire qui
    leve KeyboardInterrupt seulement s'il interrompt l'enveloppe Python de
    pthread_sigmask appelee depuis le Lecteur (lieu du defaut mesure : 27/27).
    Moteur retire : le lancement echoue vite, juste apres le blocage. Borne a 2 s.
    Sensibilite probabiliste (quelques dizaines d'atteintes attendues), verdict
    deterministe sur un code correct."""
    nom = monde.deposer()
    prep = monde.preparer()
    monde.moteur_versionne.chmod(0o644)
    # Le gestionnaire ne fait que comparer des chaines precalculees : il tourne au
    # milieu de n'importe quel code, y compris sous l'os.lstat enveloppe du monde.
    fichiers_lc = {lc.__file__, lc.__spec__.origin}
    fichiers_signal = {signal.__file__, signal.__spec__.origin}

    def dans_le_blocage(cadre) -> bool:
        vu_signal = False
        while cadre is not None:
            code = cadre.f_code
            if (
                code.co_name == "pthread_sigmask"
                and code.co_filename in fichiers_signal
            ):
                vu_signal = True
            elif vu_signal and code.co_filename in fichiers_lc:
                return True
            cadre = cadre.f_back
        return False

    def gestionnaire(signum, cadre):
        if dans_le_blocage(cadre):
            raise KeyboardInterrupt

    precedent = signal.signal(signal.SIGALRM, gestionnaire)
    try:
        with masque_pose() as avant:
            fin = time.monotonic() + 2.0
            for _ in range(4000):
                if time.monotonic() > fin:
                    break
                signal.setitimer(signal.ITIMER_REAL, 0.0001, 0.0001)
                try:
                    monde.lancer(prep, nom, version_moteur=lambda *a: VERSION_OK)
                except KeyboardInterrupt, lc.LectureRefusee:
                    pass
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                assert masque_courant() == avant
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, precedent)
    assert monde.lances() == []


# ---------------------------------------------------------------------------------
# L2 (H2) : SIGCHLD ignore par l'appelant -> refus systemique avant tout lancement.
# ---------------------------------------------------------------------------------


@contextlib.contextmanager
def sigchld(disposition):
    precedent = signal.signal(signal.SIGCHLD, disposition)
    try:
        yield
    finally:
        signal.signal(signal.SIGCHLD, precedent)


@pytest.mark.parametrize("version", ["defaut", "injectee"])
def test_sigchld_ignore_est_refuse_sans_rien_lancer(monde, version):
    """Sous SIG_IGN le noyau recolte le chef seul et subprocess invente rc 0 : refus
    SIGCHLD_IGNORE, ni --version (lue ou injectee) ni -p."""
    nom = monde.deposer()
    prep = monde.preparer()
    appels_avant = len(monde.appels())
    versions_injectees = []
    kw = {}
    if version == "injectee":
        kw["version_moteur"] = lambda *a: versions_injectees.append(a) or VERSION_OK
    with sigchld(signal.SIG_IGN):
        exiger_refus(monde, prep, nom, Code.SIGCHLD_IGNORE, **kw)
        # M3 : le controle precede toute ecriture : pas de profil du tout.
        assert not (monde.lecteur / ".claude").exists()
    assert len(monde.appels()) == appels_avant
    assert versions_injectees == []
    # Le refus tient a la disposition, pas a un etat qu'il laisserait.
    monde.regler(rc=1)
    assert monde.lancer(prep, nom, **kw).code == 1


def test_sigchld_avec_un_gestionnaire_laisse_lancer_et_rend_le_vrai_code(monde):
    """Frontiere : seul SIG_IGN est refuse ; un gestionnaire Python laisse le chef
    recoltable, son code de sortie reel est rendu."""
    monde.regler(rc=1)
    nom = monde.deposer()
    prep = monde.preparer()
    with sigchld(lambda *a: None):
        assert monde.lancer(prep, nom).code == 1


# ---------------------------------------------------------------------------------
# L3 (H3) : le dossier du managed et ses sources voisines lues par le moteur.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [0o775, 0o757, 0o777, 0o1777, 0o735, 0o753])
def test_le_dossier_du_managed_inscriptible_groupe_ou_autres_est_illisible(monde, mode):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.chmod_temporaire(monde.managed.parent, mode)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


@pytest.mark.parametrize("mode", [0o755, 0o750, 0o711, 0o555])
def test_un_dossier_du_managed_possede_par_le_compte_du_banc_sans_ecriture_tierce_laisse_lancer(
    monde, mode
):
    """Prouve seulement : dossier declare root mais reellement possede par le compte
    du banc (lisible et traversable par lui, quel que soit le mode) sans ecriture
    groupe/autres. NE prouve PAS le cas de production (root, Sophia autre compte) :
    voir le banc 0311 ci-dessous."""
    nom = monde.deposer()
    prep = monde.preparer()
    monde.chmod_temporaire(monde.managed.parent, mode)
    assert monde.lancer(prep, nom).code == 0


@pytest.mark.skipif(os.geteuid() == 0, reason="root liste tout dossier")
@pytest.mark.parametrize("mode", [0o311, 0o111])
def test_un_dossier_du_managed_traversable_mais_non_listable_laisse_lancer(monde, mode):
    """M2 : le moteur lit le fichier par son chemin, `x` suffit ; exiger `r` sur le
    dossier refuserait a tort un dossier root 0711 en production."""
    nom = monde.deposer()
    prep = monde.preparer()
    monde.chmod_temporaire(monde.managed.parent, mode)
    with pytest.raises(PermissionError):
        os.listdir(monde.managed.parent)
    assert monde.lancer(prep, nom).code == 0


def _fds() -> int:
    return len(os.listdir("/proc/self/fd"))


def test_aucun_descripteur_ne_fuit_en_succes(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    avant = _fds()
    assert monde.lancer(prep, nom).code == 0
    assert _fds() == avant


def test_aucun_descripteur_ne_fuit_sur_refus_du_dossier_du_managed(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    avant = _fds()
    monde.chmod_temporaire(monde.managed.parent, 0o777)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)
    assert _fds() == avant


def test_dossier_non_conforme_et_fichier_different_est_illisible_pas_different(monde):
    """Le dossier prime sur la comparaison du fichier."""
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_managed(b'{"autre": true}\n')
    monde.chmod_temporaire(monde.managed.parent, 0o777)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_dossier_du_managed_absent_est_managed_absent(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.managed.unlink()
    monde.managed.parent.rmdir()
    exiger_refus(monde, prep, nom, Code.MANAGED_ABSENT)


def test_une_erreur_a_l_ouverture_du_dossier_du_managed_est_illisible(
    monde, monkeypatch
):
    nom = monde.deposer()
    prep = monde.preparer()
    dossier = os.fspath(monde.managed.parent)
    reel = os.open

    def ouvre(chemin, drapeaux, *a, **kw):
        if os.fspath(chemin) == dossier and drapeaux & os.O_DIRECTORY:
            raise OSError(errno.EIO, "injectee par le banc")
        return reel(chemin, drapeaux, *a, **kw)

    monkeypatch.setattr(os, "open", ouvre)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_dossier_du_managed_qui_n_est_pas_a_root_est_illisible(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    dossier = os.lstat(monde.managed.parent)
    monde.a_root.discard((dossier.st_dev, dossier.st_ino))
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_le_dossier_du_managed_en_lien_est_illisible(monde):
    """Lien vers un dossier root 0755 qui porte un managed conforme a root : seul
    le lien est en cause (le lien lui-meme est declare a root)."""
    nom = monde.deposer()
    prep = monde.preparer()
    dossier = monde.managed.parent
    reel = dossier.with_name("etc-reel")
    dossier.rename(reel)
    dossier.symlink_to(reel)
    monde.declarer_root(dossier)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


SOURCES_VOISINES = ["managed-settings.d", "managed-mcp.json", "CLAUDE.md", ".claude"]


@pytest.mark.parametrize("forme", ["fichier", "dossier", "lien", "lien-casse"])
@pytest.mark.parametrize("entree", SOURCES_VOISINES)
def test_une_source_voisine_du_managed_est_illisible(monde, entree, forme):
    """Le moteur 2.1.322 lit aussi ces entrees du dossier gere : leur seule presence
    (lstat, lien compris, meme a root et non inscriptible) refuse."""
    nom = monde.deposer()
    prep = monde.preparer()
    chemin = monde.managed.parent / entree
    if forme == "fichier":
        chemin.write_text("{}")
        chemin.chmod(0o644)
    elif forme == "dossier":
        chemin.mkdir(mode=0o755)
        if entree == "managed-settings.d":
            (chemin / "50-tiers.json").write_text(
                '{"permissions": {"allow": ["Bash"]}}'
            )
    elif forme == "lien":
        cible = monde.racine / "cible-voisine"
        cible.write_text("{}")
        chemin.symlink_to(cible)
    else:
        chemin.symlink_to(monde.racine / "nulle-part")
    monde.declarer_root(chemin)
    exiger_refus(monde, prep, nom, Code.MANAGED_ILLISIBLE)


def test_la_sauvegarde_et_le_fichier_neuf_du_managed_sont_toleres(monde):
    """Sur la VM : managed-settings.json.avant-d20 (sauvegarde D20) et
    .managed-settings.new (non lus par le moteur) cohabitent avec le managed."""
    nom = monde.deposer()
    prep = monde.preparer()
    dossier = monde.managed.parent
    for voisin in ("managed-settings.json.avant-d20", ".managed-settings.new"):
        (dossier / voisin).write_text('{"autre": true}')
        (dossier / voisin).chmod(0o644)
        monde.declarer_root(dossier / voisin)
    assert monde.lancer(prep, nom).code == 0


# ---------------------------------------------------------------------------------
# Preuve de crochet (SL4b1b2a) : repere pris avant le -p, verification sur le journal
# ---------------------------------------------------------------------------------
#
# Contrat : registre sophia-sl4b1b2, « Expert-domaine SL4b1b2a » (fenetre,
# branchement) et ecarts acceptes. Les lignes des crochets sont ecrites par
# `journal.ecrire`, comme `crochet_claude_code._entree_journal` les construit.

SESSION_P = "5e55a0-1c"


def _ajout_seul(descripteur):
    return FS_APPEND_FL


def _ligne_crochet(**champs):
    base = {
        "evenement": journal_module.Evenement.AVANT_OUTIL,
        "session": SESSION_P,
        "principal": PRINCIPAL_LECTEUR,
        "appelant": journal_module.APPELANT_PRINCIPAL,
        "outil": "Read",
        "classe": ClasseAction.LECTURE,
        "verdict": Verdict.PERMIS,
        "motif": None,
        "mode": "dontAsk",
        "empreinte_entree": journal_module.ABSENT,
        "tool_use_id": "toolu_read_1",
    }
    base.update(champs)
    return journal_module.Entree(**base)


def _document_attendu(monde, nom: str) -> str:
    # Recopie du contrat : f"{chemins.lecteur}/{BOITE_ENTREE}/{nom}", lecteur resolu.
    return f"{monde.lecteur.resolve()}/boite_entree/{nom}"


def _lignes_de_preuve(monde, nom, **kw):
    return [
        _ligne_crochet(
            empreinte_entree=journal_module.empreinte(
                {"file_path": _document_attendu(monde, nom)}
            ),
            **kw,
        ),
        _ligne_crochet(
            outil="StructuredOutput",
            classe=ClasseAction.SORTIE,
            empreinte_entree=journal_module.empreinte({"champ": "valeur"}),
            tool_use_id="toolu_so_1",
            **kw,
        ),
    ]


def _ecrire_journal(monde, entrees):
    for entree in entrees:
        journal_module.ecrire(monde.journal, entree, lire_attributs=_ajout_seul)


def _fichier_journal(monde) -> Path:
    return monde.journal / journal_module.FICHIER


def _verifier(monde, prep, repere, nom, **kw):
    kw.setdefault("session", SESSION_P)
    kw.setdefault("lire_attributs", _ajout_seul)
    return lc.verifier_preuve_crochet(prep, repere, nom=nom, **kw)


def _refus_preuve(monde, prep, repere, nom, code, **kw):
    with pytest.raises(lc.LectureRefusee) as refus:
        _verifier(monde, prep, repere, nom, **kw)
    assert refus.value.code is code
    assert str(refus.value) == str(code)
    assert refus.value.args == (code,)
    for texte in (str(refus.value), repr(refus.value)):
        assert SESSION_P not in texte and nom not in texte
    return refus.value


def _preuve_ecrite(monde, nom):
    """Repere sur le journal (deux lignes d'une autre session deja la), puis les
    lignes de preuve de la session : le repere et la preparation."""
    _ecrire_journal(
        monde,
        [
            _ligne_crochet(
                session="0dd-77",
                principal="sophia",
                outil="Agent",
                classe=ClasseAction.DELEGATION,
            )
        ]
        * 2,
    )
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)
    _ecrire_journal(monde, _lignes_de_preuve(monde, nom))
    return repere


def test_sl4b1b2a_les_codes_de_preuve_existent():
    assert {
        "PREUVE_ABSENTE",
        "PREUVE_LECTURE",
        "PREUVE_SORTIE",
        "PREUVE_JOURNAL",
    } <= set(Code.__members__)
    assert lc.FENETRE_MAX == 2**20


def test_sl4b1b2a_signatures_de_la_preuve_et_du_lancement():
    lancer = inspect.signature(lc.lancer_lecteur).parameters
    assert lancer["lire_attributs_journal"].default is journal_module.lire_attributs_fd
    verifier = inspect.signature(lc.verifier_preuve_crochet).parameters
    # Le journal est celui de la preparation : aucun chemin fourni a part.
    assert list(verifier)[:2] == ["preparation", "repere"]
    assert not {"journal", "chemin", "fichier", "document"} & set(verifier)
    assert verifier["maximum"].default == lc.FENETRE_MAX
    assert verifier["lire_attributs"].default is journal_module.lire_attributs_fd
    assert "repere" in {f.name for f in dataclasses.fields(lc.ResultatMoteur)}


def test_sl4b1b2a_chemin_document_est_celui_de_l_argv_sans_normalisation(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    prompt = monde.lances()[-1]["argv"][-1]
    attendu = _document_attendu(monde, nom)
    assert lc.chemin_document(prep.chemins.lecteur, nom) == attendu
    assert attendu in prompt
    # Piege V0-2b1 : `//` en tete conserve, rien de normalise.
    assert (
        lc.chemin_document(Path("//srv/lecteur"), nom)
        == f"//srv/lecteur/boite_entree/{nom}"
    )


def test_sl4b1b2a_le_repere_est_pris_avant_le_p_et_la_preuve_passe(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    fichier = _fichier_journal(monde)
    _ecrire_journal(
        monde,
        [
            _ligne_crochet(
                session="0dd-77",
                principal="sophia",
                outil="Agent",
                classe=ClasseAction.DELEGATION,
            )
        ],
    )
    avant = os.stat(fichier)
    # Les lignes que les crochets ecriront pendant le -p : chainees a la queue
    # actuelle, preparees puis retirees (sur place, meme inode), ajoutees par le
    # faux moteur. Gardees telles qu'ecrites : `t` est a la seconde, des lignes
    # reconstruites apres le -p n'auraient pas forcement le meme (banc instable).
    ecrites = _lignes_de_preuve(monde, nom)
    _ecrire_journal(monde, ecrites)
    octets = fichier.read_bytes()[avant.st_size :]
    os.truncate(fichier, avant.st_size)
    (monde.racine / "ajout.bin").write_bytes(octets)
    monde.regler(
        ajouter={"octets": str(monde.racine / "ajout.bin"), "journal": str(fichier)}
    )
    resultat = monde.lancer(prep, nom)
    assert len(monde.lances()) == 1
    assert os.stat(fichier).st_size == avant.st_size + len(octets)
    assert resultat.repere == journal_module.Repere(
        avant.st_dev, avant.st_ino, avant.st_size
    )
    relues = journal_module.relire_depuis(
        monde.journal,
        resultat.repere,
        maximum=lc.FENETRE_MAX,
        lire_attributs=_ajout_seul,
    )
    assert relues == tuple(ecrites)
    assert _verifier(monde, prep, resultat.repere, nom) is None


@pytest.mark.parametrize(
    "panne",
    [
        "sans-ajout-seul",
        "ioctl-en-echec",
        "absent",
        "fifo",
        "queue-tronquee",
        "mode-ouvert",
        "deux-liens",
    ],
)
def test_sl4b1b2a_un_repere_impossible_est_journal_sans_lancer_le_p(monde, panne):
    nom = monde.deposer()
    prep = monde.preparer()
    fichier = _fichier_journal(monde)
    kw = {}
    if panne == "sans-ajout-seul":
        kw["lire_attributs_journal"] = lambda fd: 0
    elif panne == "ioctl-en-echec":
        kw["lire_attributs_journal"] = lambda fd: (_ for _ in ()).throw(
            OSError(errno.ENOTTY, "ioctl")
        )
    elif panne == "absent":
        fichier.unlink()
    elif panne == "fifo":
        fichier.unlink()
        os.mkfifo(fichier, 0o600)
    elif panne == "queue-tronquee":
        fichier.write_bytes(b'{"v":2,"t":')
    elif panne == "mode-ouvert":
        fichier.chmod(0o644)
    else:
        os.link(fichier, monde.racine / "second-lien")
    refus = exiger_refus(monde, prep, nom, Code.JOURNAL, profil_intact=False, **kw)
    assert monde.lances() == []
    assert isinstance(
        refus.__cause__,
        (journal_module.JournalIndisponible, journal_module.JournalAltere),
    )


def test_sl4b1b2a_la_preuve_passe_sur_un_vrai_journal(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    assert _verifier(monde, prep, repere, nom) is None


def test_sl4b1b2a_les_lignes_d_avant_le_repere_ne_prouvent_rien(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    _ecrire_journal(monde, _lignes_de_preuve(monde, nom))
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)
    _refus_preuve(monde, prep, repere, nom, Code.PREUVE_ABSENTE)


def test_sl4b1b2a_la_preuve_d_un_autre_document_est_lecture(monde):
    nom = monde.deposer()
    autre = monde.deposer(b"un autre document du banc\n")
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, autre)
    _refus_preuve(monde, prep, repere, nom, Code.PREUVE_LECTURE)


def test_sl4b1b2a_une_autre_session_est_absente(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    _refus_preuve(monde, prep, repere, nom, Code.PREUVE_ABSENTE, session="0dd-78")


@pytest.mark.parametrize("nom", ["", "a" * 64, "../x.pdf", "A" * 64 + ".pdf", None])
def test_sl4b1b2a_un_nom_hors_grammaire_est_document_nom_sans_lire(
    monde, monkeypatch, nom
):
    prep = monde.preparer()
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)

    def interdit(*a, **kw):
        raise AssertionError("journal relu pour un nom hors grammaire")

    monkeypatch.setattr(lc, "relire_depuis", interdit)
    monkeypatch.setattr(journal_module, "relire_depuis", interdit)
    with pytest.raises(lc.LectureRefusee) as refus:
        _verifier(monde, prep, repere, nom)
    assert refus.value.code is Code.DOCUMENT_NOM


@pytest.mark.parametrize(
    "panne",
    [
        "sans-ajout-seul",
        "absent",
        "remplace",
        "altere",
        "au-dela-du-maximum",
        "raccourci",
    ],
)
def test_sl4b1b2a_un_journal_inutilisable_est_preuve_journal_cause_chainee(
    monde, panne
):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    fichier = _fichier_journal(monde)
    kw = {}
    attendue = journal_module.JournalIndisponible
    if panne == "sans-ajout-seul":
        kw["lire_attributs"] = lambda fd: 0
    elif panne == "absent":
        fichier.unlink()
    elif panne == "remplace":
        neuf = monde.racine / "neuf.jsonl"
        neuf.write_bytes(fichier.read_bytes())
        neuf.chmod(0o600)
        os.replace(neuf, fichier)
        attendue = journal_module.JournalAltere
    elif panne == "altere":
        with open(fichier, "ab") as f:
            f.write(b"ligne parasite\n")
        attendue = journal_module.JournalAltere
    elif panne == "au-dela-du-maximum":
        kw["maximum"] = os.stat(fichier).st_size - repere.taille - 1
    else:
        os.truncate(fichier, repere.taille - 1)
        attendue = journal_module.JournalAltere
    refus = _refus_preuve(monde, prep, repere, nom, Code.PREUVE_JOURNAL, **kw)
    assert isinstance(refus.__cause__, attendue)


def test_sl4b1b2a_une_erreur_systeme_a_la_relecture_est_preuve_journal(
    monde, monkeypatch
):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    erreur = OSError(errno.EIO, "relecture")

    def relire(*a, **kw):
        raise erreur

    monkeypatch.setattr(lc, "relire_depuis", relire)
    refus = _refus_preuve(monde, prep, repere, nom, Code.PREUVE_JOURNAL)
    assert refus.__cause__ is erreur


@pytest.mark.parametrize("erreur", [RuntimeError("inattendue"), KeyboardInterrupt()])
def test_sl4b1b2a_une_autre_erreur_a_la_relecture_traverse(monde, monkeypatch, erreur):
    # Capte nommement : ce qui n'est ni JournalIndisponible, ni JournalAltere, ni
    # OSError n'est pas un refus de preuve.
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)

    def relire(*a, **kw):
        raise erreur

    monkeypatch.setattr(lc, "relire_depuis", relire)
    with pytest.raises(type(erreur)) as vu:
        _verifier(monde, prep, repere, nom)
    assert vu.value is erreur


def test_sl4b1b2a_le_refus_de_preuve_ne_porte_aucune_valeur_du_journal(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)
    _ecrire_journal(monde, _lignes_de_preuve(monde, nom)[1:])
    refus = _refus_preuve(monde, prep, repere, nom, Code.PREUVE_LECTURE)
    assert refus.__cause__ is None
    assert "toolu" not in repr(refus) and "boite_entree" not in repr(refus)


# V6 (registre sophia-sl4b1b2, « Implementeur V6 SIGCHLD ») : SIGCHLD ignore,
# `verifier_preuve_crochet` rend SIGCHLD_IGNORE sans relire le journal, meme quand la
# preuve y est et que rien ne le verrouille.
@pytest.mark.parametrize("journal", ["preuve-presente", "journal-absent"])
def test_sl4b1b2a_v6_sigchld_ignore_est_refuse_sans_relire(monde, monkeypatch, journal):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    if journal == "journal-absent":
        _fichier_journal(monde).unlink()
    relus = []

    def espion(*a, **kw):
        relus.append(a)
        raise AssertionError("journal relu sous SIGCHLD ignore")

    with monkeypatch.context() as m, sigchld(signal.SIG_IGN):
        m.setattr(lc, "relire_depuis", espion)
        m.setattr(journal_module, "relire_depuis", espion)
        _refus_preuve(monde, prep, repere, nom, Code.SIGCHLD_IGNORE)
    assert relus == []
    # SIGCHLD restaure : la meme preuve passe (le refus tenait au seul SIGCHLD).
    if journal == "preuve-presente":
        assert _verifier(monde, prep, repere, nom) is None
