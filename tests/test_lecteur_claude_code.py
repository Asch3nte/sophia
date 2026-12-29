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

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import ast
import contextlib
import copy
import dataclasses
import enum
import errno
import fcntl
import gc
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
from collections.abc import Mapping
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import ClassVar

import pytest

from sophia import depot as depot_module
from sophia import journal as journal_module
from sophia import lanceur, rendu_claude_code, sortie_claude_code
from sophia import lecteur_claude_code as lc
from sophia import magasin as mg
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
from sophia.magasin import CodePublication
from sophia.politique import ClasseAction, Motif, Verdict
from sophia.rendu_claude_code import (
    rendre_profil,
    rendre_settings_managed,
    rendre_settings_utilisateur,
)
from sophia.sortie_claude_code import (
    ENVELOPPE_MAX,
    CodeEnveloppe,
    schema_json_lecteur,
)
from sophia.sortie_lecteur import CodeRejet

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
PROFIL = {}
for _rac, _ds, _fs in os.walk(".claude"):
    for _f in _fs:
        with open(os.path.join(_rac, _f)) as _h:
            PROFIL[os.path.join(_rac, _f)] = _h.read()
noter({"quoi": "p", "fichier": fichier, "argv": sys.argv, "env": environ(),
       "profil": PROFIL,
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
    def profil_attendu(self, document: str) -> dict[str, str]:
        """Le profil du Lecteur pour le seul `document` qu'il traite (SL4b2a)."""
        return dict(
            rendre_profil(
                principal=PRINCIPAL_LECTEUR,
                commande_crochet=commande_crochet(),
                execution=self.lecteur.resolve(),
                journal=self.journal.resolve(),
                document=document,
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


def test_un_lecteur_deja_verrouille_est_refuse_verrou_tenu_sans_fuite_de_descripteur(
    monde,
):
    # SL4b2e (E2 tranche) : un verrou tenu, meme a attente 0, est VERROU_TENU.
    tenu = prendre_verrou(monde.lecteur)
    try:
        gc.collect()  # voir le commentaire de tete
        avant = set(os.listdir("/proc/self/fd"))
        with pytest.raises(lc.LectureRefusee) as refus:
            monde.preparer()
        assert refus.value.code == Code.VERROU_TENU
        assert set(os.listdir("/proc/self/fd")) == avant
    finally:
        os.close(tenu)


def test_une_seconde_preparation_pendant_une_lecture_est_refusee(monde):
    monde.preparer()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    assert refus.value.code == Code.VERROU_TENU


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


def test_un_settings_different_a_la_preparation_est_accepte_sans_etre_ecrit(monde):
    """U1, « toujours reparer » : `lancer_lecteur` le remet, pas la preparation."""
    (monde.config / "settings.json").write_text("{}")
    avant = sorted(os.listdir(monde.config))
    monde.preparer()
    assert (monde.config / "settings.json").read_text() == "{}"
    assert sorted(os.listdir(monde.config)) == avant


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
            memoire=None,
            depot=monde.depot,
            home=monde.home,
            base=monde.base,
            valeurs_et_style="",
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


def test_le_lecteur_ne_recoit_jamais_tmpdir(monde, tmp_path):
    """M-b2b, R3 : le moteur rangerait ses fichiers hors du `/tmp` que le menage regarde."""
    monde.base = {
        **monde.base,
        "TMPDIR": str(tmp_path),
        "CLAUDE_CODE_TMPDIR": str(tmp_path),
    }
    nom = monde.deposer()
    monde.lancer(monde.preparer(), nom)
    (appel,) = monde.lances()
    (version,) = monde.versions_lues()
    for recu in (appel["env"], version["env"]):
        assert not {"TMPDIR", "CLAUDE_CODE_TMPDIR"} & set(recu)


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
    assert profil is not None and profil[1] == monde.profil_attendu(nom)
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
    gc.collect()  # voir le commentaire de tete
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


def test_un_settings_change_apres_la_preparation_est_remis(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    _u1_confiance(monde)
    (monde.config / "settings.json").write_text("{}")
    monde.lancer(prep, nom)
    assert len(monde.lances()) == 1
    assert (monde.config / "settings.json").read_text() == rendre_settings_utilisateur()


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
    assert monde.profil_ecrit() == monde.profil_attendu(nom)


def test_un_profil_altere_est_reecrit(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    (monde.lecteur / ".claude" / "agents" / "intrus.md").parent.mkdir(exist_ok=True)
    (monde.lecteur / ".claude" / "agents" / "intrus.md").write_text("intrus")
    monde.lancer(prep, nom)
    assert monde.profil_ecrit() == monde.profil_attendu(nom)


def test_le_profil_est_reecrit_a_chaque_lancement_meme_intact(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    premier = monde.empreinte_profil()
    monde.lancer(prep, nom)
    second = monde.empreinte_profil()
    assert premier[1] == second[1] == monde.profil_attendu(nom)
    assert premier[0] != second[0]


def test_sl4b2a_le_profil_ecrit_nomme_le_document_traite_sur_chaque_crochet(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    reglages = json.loads(monde.profil_ecrit()[".claude/settings.json"])
    hooks = reglages["hooks"]
    assert hooks, "aucun hook : le banc ne garde rien"
    for evenement, groupes in hooks.items():
        (groupe,) = groupes
        (crochet,) = groupe["hooks"]
        args = crochet["args"]
        assert args[-4:] == ["--principal", "lecteur", "--document", nom], evenement
        assert args.count("--document") == 1, evenement


def test_sl4b2a_deux_lancements_deux_profils_sans_residu(monde):
    premier = monde.deposer()
    second = monde.deposer(b"un autre document, pour le second -p\n")
    assert premier != second
    prep = monde.preparer()
    monde.lancer(prep, premier)
    assert monde.profil_ecrit() == monde.profil_attendu(premier)
    monde.lancer(prep, second)
    ecrit = monde.profil_ecrit()
    assert ecrit == monde.profil_attendu(second)
    # Aucun residu du premier document dans aucun fichier du profil.
    assert not any(premier in texte for texte in ecrit.values())
    assert len(monde.lances()) == 2


def test_sl4b2a_le_profil_est_ecrit_avant_chaque_p_pour_le_document_de_ce_p(monde):
    # Le profil est lu par le faux moteur AU lancement du -p lui-meme (pas a --version).
    premier = monde.deposer()
    second = monde.deposer(b"un autre document, pour le second -p\n")
    prep = monde.preparer()
    monde.lancer(prep, premier)
    monde.lancer(prep, second)
    vus = [
        {chemin.removeprefix(".claude/"): t for chemin, t in a["profil"].items()}
        for a in monde.lances()
    ]
    attendu = [
        {c.removeprefix(".claude/"): t for c, t in monde.profil_attendu(d).items()}
        for d in (premier, second)
    ]
    assert vus == attendu
    assert vus[0] != vus[1]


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
    gc.collect()  # voir le commentaire de tete
    avant = _fds()
    assert monde.lancer(prep, nom).code == 0
    assert _fds() == avant


def test_aucun_descripteur_ne_fuit_sur_refus_du_dossier_du_managed(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    gc.collect()  # voir le commentaire de tete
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


# --- V0-2c2 S5 : journal v2 ancien, v2 puis v3, et `arret_en_erreur` -------------
#
# Contrat S5 (registre V0-2c) : la preuve de crochet lit un journal ecrit avant la
# version 3 (cle `erreur`), et une fenetre v2 puis v3 ; jamais une v2 apres une v3 ;
# une ligne `arret_en_erreur` ne vaut jamais preuve de PreToolUse et ne declenche
# jamais PREUVE_PRINCIPAL. Les lignes v2 sont les v3 ecrites par `journal.ecrire`,
# ramenees a la grammaire v2 (sans `erreur`, `v` 2) et rechainees sur place.


def _v3_en_v2(ligne: bytes) -> bytes:
    donnees = json.loads(ligne)
    assert donnees["v"] == 3 and donnees["erreur"] == "-"
    del donnees["erreur"]
    donnees["v"] = 2
    return json.dumps(donnees, separators=(",", ":")).encode()


def _ramener_en_v2(monde, rangs):
    """Ramene en v2 les lignes du journal aux `rangs` (0 = premiere), et rechaine."""
    fichier = _fichier_journal(monde)
    prec = journal_module.PREC_INITIAL
    sorties = []
    for rang, ligne in enumerate(fichier.read_bytes().splitlines()):
        if rang in rangs:
            ligne = _v3_en_v2(ligne)
        donnees = json.loads(ligne)
        donnees["prec"] = prec
        ligne = json.dumps(donnees, separators=(",", ":")).encode()
        sorties.append(ligne)
        prec = hashlib.sha256(ligne).hexdigest()
    fichier.write_bytes(b"".join(x + b"\n" for x in sorties))


def _arret_crochet(**champs):
    """Une ligne `arret_en_erreur` comme le crochet l'ecrit (S2)."""
    base = {
        "evenement": journal_module.Evenement.ARRET_EN_ERREUR,
        "outil": journal_module.ABSENT,
        "classe": journal_module.SansObjet.SANS_OBJET,
        "verdict": journal_module.Constat.CONSTATE,
        "empreinte_entree": journal_module.ABSENT,
        "tool_use_id": journal_module.ABSENT,
        "erreur": "overloaded",
    }
    base.update(champs)
    return _ligne_crochet(**base)


def _preuve_ecrite_sur_v2(monde, nom, rangs_preuve):
    """Comme `_preuve_ecrite`, les deux lignes d'avant le repere en v2 (ramenees
    avant le repere : il tombe sur leur fin) ; puis les lignes de preuve, celles aux
    `rangs_preuve` (2 : Read, 3 : StructuredOutput) ramenees en v2."""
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
    _ramener_en_v2(monde, {0, 1})
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)
    _ecrire_journal(monde, _lignes_de_preuve(monde, nom))
    _ramener_en_v2(monde, set(rangs_preuve))
    return repere


def test_c2_s5_la_preuve_passe_sur_un_journal_v2_ancien(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite_sur_v2(monde, nom, {2, 3})
    assert journal_module.verifier_chaine(_fichier_journal(monde)) == 4
    assert b'"v":3' not in _fichier_journal(monde).read_bytes()
    assert _verifier(monde, prep, repere, nom) is None


def test_c2_s5_la_preuve_passe_sur_une_fenetre_v2_puis_v3(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    # Les deux lignes d'avant le repere et le Read en v2 ; StructuredOutput en v3.
    repere = _preuve_ecrite_sur_v2(monde, nom, {2})
    assert journal_module.verifier_chaine(_fichier_journal(monde)) == 4
    assert _verifier(monde, prep, repere, nom) is None


def test_c2_s5_une_v2_apres_une_v3_dans_la_fenetre_est_preuve_journal(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    # Le Read reste en v3, StructuredOutput passe en v2 apres lui.
    _ramener_en_v2(monde, {0, 1, 3})
    _refus_preuve(monde, prep, repere, nom, Code.PREUVE_JOURNAL)


def test_c2_s5_une_fenetre_v2_apres_un_repere_pose_sur_une_v3_est_preuve_journal(
    monde,
):
    # S5 : « une v2 apres une v3 est refusee » ; la v3 est ici la ligne d'avant le
    # repere, que `verifier_chaine` juge aussi.
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    _ramener_en_v2(monde, {2, 3})
    with pytest.raises(journal_module.JournalAltere):
        journal_module.verifier_chaine(_fichier_journal(monde))
    _refus_preuve(monde, prep, repere, nom, Code.PREUVE_JOURNAL)


@pytest.mark.parametrize("principal", ["lecteur", "sophia"])
def test_c2_s5_des_arrets_en_erreur_seuls_ne_valent_pas_preuve(monde, principal):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)
    _ecrire_journal(
        monde,
        [
            _arret_crochet(principal=principal, erreur=erreur)
            for erreur in ("rate_limit", "hors_liste", "server_error")
        ],
    )
    _refus_preuve(monde, prep, repere, nom, Code.PREUVE_ABSENTE)


@pytest.mark.parametrize(
    "champs",
    [
        {"principal": "sophia"},
        {"appelant": journal_module.ABSENT},
        {"appelant": "redacteur"},
        {
            "motif": Motif.ENTREE_INVALIDE,
            "erreur": journal_module.ABSENT,
            "session": journal_module.ABSENT,
            "appelant": journal_module.ABSENT,
            "mode": journal_module.ABSENT,
        },
    ],
    ids=["sophia", "appelant-absent", "sous-agent", "entree-invalide"],
)
def test_c2_s5_un_arret_en_erreur_ne_declenche_jamais_preuve_principal(monde, champs):
    nom = monde.deposer()
    prep = monde.preparer()
    repere = _preuve_ecrite(monde, nom)
    _ecrire_journal(monde, [_arret_crochet(**champs)])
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


# ---------------------------------------------------------------------------------
# SL4b1b2b2 : accepter_sortie (registre sophia-sl4b1b2, « Expert-domaine SL4b1b2b »,
# « Decisions de la personne » du 2026-11-11, « Contrat b2 »). Ordre attendu : nom,
# enveloppe, code de sortie, preuve, sortie deja publiee, relecture du document,
# ranger_sortie, publier_sortie. Le temoin est dans le texte de la sortie, donc dans
# stdout, dans la sortie brute et dans les octets du document.
# ---------------------------------------------------------------------------------

TEMOIN_B2 = "TEMOINb2-Kq83vz"
TEMOIN_B2_O = TEMOIN_B2.encode()
T_TEXTE_B2 = f"Facture {TEMOIN_B2} du fournisseur"
T_LIBELLE_B2 = "LOYER QX7742"
IBAN_B2 = "NL91ABNA0417164300"
DOC_B2 = f"Releve du banc b2\n{T_TEXTE_B2}\n{T_LIBELLE_B2} {IBAN_B2}\n".encode()
TAILLE_MAX_DOCUMENT_B2 = 10 * 2**20  # contrat (<= TAILLE_MAX_DOCUMENT), recopie


def _sortie_b2(**modif):
    sortie = {
        "type_document": "ligne_bancaire",
        "langue": "fr",
        "categorie": None,
        "emetteur_id": None,
        "date_document": None,
        "texte": T_TEXTE_B2,
        "anomalies": [],
        "ligne_bancaire": {
            "date_operation": "2024-02-29",
            "date_valeur": None,
            "montant_centimes": -1250,
            "devise": "EUR",
            "iban_contrepartie": IBAN_B2,
            "communication_structuree": None,
            "libelle": T_LIBELLE_B2,
        },
        "invitation_agenda": None,
    }
    sortie.update(modif)
    return sortie


def _enveloppe_b2(sortie=None, *, session=SESSION_P, **champs) -> bytes:
    enveloppe = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "session_id": session,
        "result": f"resume {TEMOIN_B2}",
        "structured_output": _sortie_b2() if sortie is None else sortie,
    }
    enveloppe.update(champs)
    return json.dumps(enveloppe).encode()


def _b2(monde, *, contenu=DOC_B2, preuve=True, magasin=True, sorties=True):
    """Magasin et sorties prives (que preparer ne cree pas), document depose,
    preparation, repere, puis les lignes de preuve de SESSION_P sur le document."""
    if magasin:
        monde.magasin.mkdir(mode=0o700)
    if sorties:
        monde.sorties.mkdir(mode=0o700)
    nom = monde.deposer(contenu)
    prep = monde.preparer()
    repere = journal_module.reperer(monde.journal, lire_attributs=_ajout_seul)
    if preuve:
        _ecrire_journal(monde, _lignes_de_preuve(monde, nom))
    return nom, prep, repere


def _resultat_b2(repere, stdout=None, code=0):
    return lc.ResultatMoteur(
        stdout=_enveloppe_b2() if stdout is None else stdout,
        code=code,
        stderr=b"",
        stderr_tronque=False,
        repere=repere,
    )


def _accepter_b2(prep, nom, resultat, **kw):
    kw.setdefault("lire_attributs_journal", _ajout_seul)
    return lc.accepter_sortie(prep, nom, resultat, **kw)


def _refus_b2(prep, nom, resultat, code, detail=None, **kw):
    with pytest.raises(lc.LectureRefusee) as refus:
        _accepter_b2(prep, nom, resultat, **kw)
    assert refus.value.code is code
    assert refus.value.detail is detail
    assert refus.value.args == (code,)
    assert str(refus.value) == str(code)
    return refus.value


def _liste(repertoire: Path):
    return sorted(os.listdir(repertoire)) if repertoire.exists() else None


def _etat_b2(monde):
    """Ce qu'un refus ne doit pas toucher : magasin, sorties, journal."""
    return (
        _liste(monde.magasin),
        _liste(monde.sorties),
        _fichier_journal(monde).read_bytes(),
    )


def _publie_attendu(nom: str) -> str:
    return nom[:64] + ".json"


def _references_b2(sortie):
    trouvees = []
    for cle, valeur in sortie.items():
        if isinstance(valeur, dict):
            trouvees += _references_b2(valeur)
        elif cle.startswith("ref_") and valeur is not None:
            trouvees.append(valeur)
    return trouvees


def _exiger_publiee(monde, nom, publie):
    """La sortie publiee : `<sha256>.json`, seule dans sorties, reguliere, 0400, un
    lien, JSON canonique, sans aucun texte, chaque reference rangee au magasin."""
    assert publie == _publie_attendu(nom)
    assert os.listdir(monde.sorties) == [publie]
    fichier = monde.sorties / publie
    etat = os.lstat(fichier)
    assert stat.S_ISREG(etat.st_mode)
    assert stat.S_IMODE(etat.st_mode) == 0o400
    assert etat.st_nlink == 1
    octets = fichier.read_bytes()
    objet = json.loads(octets)
    canonique = json.dumps(
        objet, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode()
    assert octets == canonique
    assert TEMOIN_B2_O not in octets
    assert T_LIBELLE_B2.encode() not in octets and IBAN_B2.encode() not in octets
    assert "texte" not in objet
    assert mg.lire(monde.magasin, objet["ref_texte"]) == T_TEXTE_B2
    bloc = objet["ligne_bancaire"]
    assert mg.lire(monde.magasin, bloc["ref_libelle"]) == T_LIBELLE_B2
    assert mg.lire(monde.magasin, bloc["ref_iban_contrepartie"]) == IBAN_B2
    assert bloc["montant_centimes"] == -1250
    assert set(os.listdir(monde.magasin)) == set(_references_b2(objet))
    return objet


# -- forme -------------------------------------------------------------------------


def test_sl4b1b2b2_codes_et_signature_du_contrat():
    attendus = {
        "ENVELOPPE": "enveloppe",
        "MOTEUR_CODE": "moteur_code",
        "SORTIE": "sortie",
        "MAGASIN": "magasin",
        "SORTIES": "sorties",
        "SORTIE_PRESENTE": "sortie_presente",
        "PUBLICATION": "publication",
    }
    for membre, valeur in attendus.items():
        assert Code[membre].value == valeur
    parametres = inspect.signature(lc.accepter_sortie).parameters
    assert list(parametres)[:3] == ["preparation", "nom", "resultat"]
    assert parametres["comptes"].kind is inspect.Parameter.KEYWORD_ONLY
    assert (
        parametres["lire_attributs_journal"].default is journal_module.lire_attributs_fd
    )
    # D9 : aucun emetteur ne se passe a l'acceptation.
    assert "emetteurs" not in parametres
    assert not issubclass(lc.LectureRefusee, ValueError)


# -- succes de bout en bout --------------------------------------------------------


def test_sl4b1b2b2_succes_range_publie_et_rend_le_nom(monde):
    nom, prep, repere = _b2(monde)
    journal = _fichier_journal(monde).read_bytes()
    document = (monde.boite / nom).read_bytes()
    publie = _accepter_b2(prep, nom, _resultat_b2(repere))
    objet = _exiger_publiee(monde, nom, publie)
    assert objet["type_document"] == "ligne_bancaire"
    assert objet["ligne_bancaire"]["compte_contrepartie_id"] is None
    # Rien de nouveau au journal, document laisse tel quel, verrou toujours tenu.
    assert _fichier_journal(monde).read_bytes() == journal
    assert (monde.boite / nom).read_bytes() == document
    assert stat.S_IMODE(os.lstat(monde.boite / nom).st_mode) == 0o400
    assert verrou_tenu(monde)


def test_sl4b1b2b2_succes_apres_un_vrai_lancement_du_lecteur(monde):
    """lancer_lecteur puis accepter_sortie : les crochets ecrivent la preuve pendant
    le -p (faux moteur, motif du banc sl4b1b2a), stdout est l'enveloppe."""
    monde.magasin.mkdir(mode=0o700)
    monde.sorties.mkdir(mode=0o700)
    nom = monde.deposer(DOC_B2)
    prep = monde.preparer()
    fichier = _fichier_journal(monde)
    avant = os.stat(fichier)
    _ecrire_journal(monde, _lignes_de_preuve(monde, nom))
    octets = fichier.read_bytes()[avant.st_size :]
    os.truncate(fichier, avant.st_size)
    (monde.racine / "ajout.bin").write_bytes(octets)
    monde.regler(
        stdout=_enveloppe_b2(),
        ajouter={"octets": str(monde.racine / "ajout.bin"), "journal": str(fichier)},
    )
    resultat = monde.lancer(prep, nom)
    assert resultat.code == 0
    publie = _accepter_b2(prep, nom, resultat)
    _exiger_publiee(monde, nom, publie)


def test_sl4b1b2b2_les_comptes_sont_transmis_au_rebatissage(monde):
    nom, prep, repere = _b2(monde)
    publie = _accepter_b2(
        prep, nom, _resultat_b2(repere), comptes={IBAN_B2: "compte_proprio"}
    )
    objet = json.loads((monde.sorties / publie).read_bytes())
    assert objet["ligne_bancaire"]["compte_contrepartie_id"] == "compte_proprio"


def test_sl4b1b2b2_un_emetteur_annonce_est_refuse_aucun_emetteur_connu(monde):
    """D9 : le referentiel des emetteurs est vide a l'acceptation."""
    nom, prep, repere = _b2(monde)
    stdout = _enveloppe_b2(_sortie_b2(emetteur_id="banque_1"))
    with pytest.raises(lc.LectureRefusee) as refus:
        _accepter_b2(prep, nom, _resultat_b2(repere, stdout))
    assert refus.value.code is Code.SORTIE
    assert isinstance(refus.value.detail, CodeRejet)
    assert os.listdir(monde.magasin) == [] and os.listdir(monde.sorties) == []


def test_sl4b1b2b2_une_seconde_acceptation_est_sortie_presente_sans_rien_ecrire(monde):
    nom, prep, repere = _b2(monde)
    resultat = _resultat_b2(repere)
    publie = _accepter_b2(prep, nom, resultat)
    contenu = (monde.sorties / publie).read_bytes()
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, resultat, Code.SORTIE_PRESENTE)
    assert _etat_b2(monde) == etat
    assert (monde.sorties / publie).read_bytes() == contenu


# -- ordre -------------------------------------------------------------------------


def _lecture_tracee():
    lus = []

    def lire(descripteur):
        lus.append(descripteur)
        return FS_APPEND_FL

    return lus, lire


def test_sl4b1b2b2_le_nom_passe_avant_l_enveloppe_et_le_journal(monde):
    _, prep, repere = _b2(monde)
    lus, lire = _lecture_tracee()
    for nom in ("", HEX + ".exe", "../" + HEX + ".txt", None, 7):
        _refus_b2(
            prep,
            nom,
            _resultat_b2(repere, b"{", code=1),
            Code.DOCUMENT_NOM,
            lire_attributs_journal=lire,
        )
    assert lus == []


@pytest.mark.parametrize("rc", [1, 2, 255, -9])
@pytest.mark.parametrize(
    ("stdout", "detail"),
    [
        (b"", CodeEnveloppe.JSON),
        (b"{", CodeEnveloppe.JSON),
        (b"\xff\xfe", CodeEnveloppe.ENCODAGE),
        (
            json.dumps({"subtype": "error_max_turns", "is_error": True}).encode(),
            CodeEnveloppe.SOUS_TYPE,
        ),
    ],
)
def test_sl4b1b2b2_rc_non_nul_et_enveloppe_invalide_est_enveloppe(
    monde, rc, stdout, detail
):
    nom, prep, repere = _b2(monde, preuve=False)
    lus, lire = _lecture_tracee()
    _refus_b2(
        prep,
        nom,
        _resultat_b2(repere, stdout, code=rc),
        Code.ENVELOPPE,
        detail,
        lire_attributs_journal=lire,
    )
    assert lus == []


@pytest.mark.parametrize("rc", [1, 2, 255, -9])
@pytest.mark.parametrize("journal", ["sans-preuve", "inutilisable"])
def test_sl4b1b2b2_rc_non_nul_et_enveloppe_valide_est_moteur_code_avant_la_preuve(
    monde, rc, journal
):
    nom, prep, repere = _b2(monde, preuve=False)
    lus, lire = _lecture_tracee()
    if journal == "inutilisable":
        _fichier_journal(monde).chmod(0o644)
    etat = _etat_b2(monde)
    _refus_b2(
        prep,
        nom,
        _resultat_b2(repere, code=rc),
        Code.MOTEUR_CODE,
        lire_attributs_journal=lire,
    )
    assert lus == []  # le journal n'a pas ete relu
    assert _etat_b2(monde) == etat


def test_sl4b1b2b2_rc_non_nul_avec_preuve_vraie_reste_moteur_code(monde):
    nom, prep, repere = _b2(monde)
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere, code=1), Code.MOTEUR_CODE)
    assert _etat_b2(monde) == etat


def _alterer_document(monde, nom):
    fichier = monde.boite / nom
    fichier.chmod(0o600)
    fichier.write_bytes(DOC_B2 + b"altere\n")
    fichier.chmod(0o400)


@pytest.mark.parametrize(
    "autre",
    [
        "sortie-invalide",
        "sortie-presente",
        "sorties-absentes",
        "document-altere",
        "magasin-absent",
    ],
)
@pytest.mark.parametrize("preuve", ["absente", "autre-document", "autre-session"])
def test_sl4b1b2b2_une_preuve_fausse_passe_avant_toute_validation(monde, preuve, autre):
    nom, prep, repere = _b2(
        monde,
        preuve=preuve != "absente",
        sorties=autre != "sorties-absentes",
        magasin=autre != "magasin-absent",
    )
    if preuve == "autre-document":
        # Les lignes ecrites portent le document `nom` ; on accepte un autre nom.
        nom_accepte = monde.deposer(DOC_B2 + b"autre\n")
    else:
        nom_accepte = nom
    session = "abc-1" if preuve == "autre-session" else SESSION_P
    stdout = _enveloppe_b2(session=session)
    if autre == "sortie-invalide":
        stdout = _enveloppe_b2(_sortie_b2(champ_du_banc=TEMOIN_B2), session=session)
    elif autre == "sortie-presente":
        (monde.sorties / _publie_attendu(nom_accepte)).write_bytes(b"{}")
    elif autre == "document-altere":
        _alterer_document(monde, nom_accepte)
    etat = _etat_b2(monde)
    attendu = Code.PREUVE_LECTURE if preuve == "autre-document" else Code.PREUVE_ABSENTE
    _refus_b2(prep, nom_accepte, _resultat_b2(repere, stdout), attendu)
    assert _etat_b2(monde) == etat


@pytest.mark.parametrize(
    "autre", ["sortie-invalide", "document-altere", "document-absent", "magasin-absent"]
)
def test_sl4b1b2b2_sortie_deja_presente_passe_avant_document_et_validation(
    monde, autre
):
    nom, prep, repere = _b2(monde, magasin=autre != "magasin-absent")
    stdout = None
    if autre == "sortie-invalide":
        stdout = _enveloppe_b2(_sortie_b2(champ_du_banc=TEMOIN_B2))
    elif autre == "document-altere":
        _alterer_document(monde, nom)
    elif autre == "document-absent":
        (monde.boite / nom).unlink()
    deja = monde.sorties / _publie_attendu(nom)
    deja.write_bytes(b'{"deja":1}')
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere, stdout), Code.SORTIE_PRESENTE)
    assert _etat_b2(monde) == etat
    assert deja.read_bytes() == b'{"deja":1}'


@pytest.mark.parametrize("sorties", ["absentes", "groupe", "lien"])
@pytest.mark.parametrize("autre", ["document-absent", "sortie-invalide"])
def test_sl4b1b2b2_sorties_inutilisables_passent_avant_le_document(
    monde, sorties, autre
):
    nom, prep, repere = _b2(monde, sorties=sorties == "groupe")
    if sorties == "groupe":
        monde.sorties.chmod(0o750)
    elif sorties == "lien":
        cible = monde.srv / "vraies-sorties"
        cible.mkdir(mode=0o700)
        monde.sorties.symlink_to(cible)
    stdout = None
    if autre == "document-absent":
        (monde.boite / nom).unlink()
    else:
        stdout = _enveloppe_b2(_sortie_b2(champ_du_banc=TEMOIN_B2))
    etat = _etat_b2(monde)
    _refus_b2(
        prep, nom, _resultat_b2(repere, stdout), Code.SORTIES, CodePublication.SORTIES
    )
    assert _etat_b2(monde) == etat
    assert not (monde.srv / "vraies-sorties").exists() or not os.listdir(
        monde.srv / "vraies-sorties"
    )


def test_sl4b1b2b2_document_altere_passe_avant_la_validation(monde):
    nom, prep, repere = _b2(monde)
    _alterer_document(monde, nom)
    stdout = _enveloppe_b2(_sortie_b2(champ_du_banc=TEMOIN_B2))
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere, stdout), Code.DOCUMENT_NON_CONFORME)
    assert _etat_b2(monde) == etat


@pytest.mark.parametrize("panne", ["magasin-absent", "sorties-0500"])
def test_sl4b1b2b2_la_validation_passe_avant_le_rangement_et_la_publication(
    monde, panne
):
    nom, prep, repere = _b2(monde, magasin=panne != "magasin-absent")
    if panne == "sorties-0500":
        monde.chmod_temporaire(monde.sorties, 0o500)
    stdout = _enveloppe_b2(_sortie_b2(champ_du_banc=TEMOIN_B2))
    etat = _etat_b2(monde)
    _refus_b2(
        prep, nom, _resultat_b2(repere, stdout), Code.SORTIE, CodeRejet.CHAMP_INCONNU
    )
    assert _etat_b2(monde) == etat


# -- codes et detail ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("stdout", "detail"),
    [
        (b" " * (ENVELOPPE_MAX + 1), CodeEnveloppe.TAILLE),
        (b"\xff", CodeEnveloppe.ENCODAGE),
        (b'{"a":', CodeEnveloppe.JSON),
        (b"[]", CodeEnveloppe.FORME),
        (_enveloppe_b2(subtype="error_during_execution"), CodeEnveloppe.SOUS_TYPE),
        (_enveloppe_b2(is_error=True), CodeEnveloppe.SOUS_TYPE),
        (
            _enveloppe_b2(structured_output=None, terminal_reason="completed"),
            CodeEnveloppe.SORTIE_ABSENTE,
        ),
        # Sans `completed`, un succes sans sortie n'est plus un document sans sortie.
        (_enveloppe_b2(structured_output=None), CodeEnveloppe.SOUS_TYPE),
        (
            _enveloppe_b2(
                subtype="error_max_turns", is_error=True, terminal_reason="max_turns"
            ),
            CodeEnveloppe.TOURS_EPUISES,
        ),
        (
            _enveloppe_b2(_sortie_b2(montant_flottant=1.5)),
            CodeEnveloppe.NOMBRE_INTERDIT,
        ),
        (_enveloppe_b2(session="SESSION-MAJ"), CodeEnveloppe.SESSION),
    ],
)
def test_sl4b1b2b2_enveloppe_porte_son_code_d_enveloppe(monde, stdout, detail):
    nom, prep, repere = _b2(monde)
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere, stdout), Code.ENVELOPPE, detail)
    assert _etat_b2(monde) == etat


@pytest.mark.parametrize(
    ("sortie", "detail"),
    [
        (_sortie_b2(champ_du_banc="x"), CodeRejet.CHAMP_INCONNU),
        (
            {k: v for k, v in _sortie_b2().items() if k != "langue"},
            CodeRejet.CHAMP_MANQUANT,
        ),
        (_sortie_b2(langue=5), CodeRejet.TYPE),
        (_sortie_b2(texte=f"{TEMOIN_B2} absent du document"), CodeRejet.SOURCE),
    ],
)
def test_sl4b1b2b2_sortie_porte_son_code_de_rejet_sans_rien_ranger(
    monde, sortie, detail
):
    nom, prep, repere = _b2(monde)
    etat = _etat_b2(monde)
    _refus_b2(
        prep, nom, _resultat_b2(repere, _enveloppe_b2(sortie)), Code.SORTIE, detail
    )
    assert _etat_b2(monde) == etat


@pytest.mark.parametrize("magasin", ["absent", "groupe", "fichier"])
def test_sl4b1b2b2_magasin_inutilisable_est_magasin_sans_rien_publier(monde, magasin):
    nom, prep, repere = _b2(monde, magasin=False)
    if magasin == "groupe":
        monde.magasin.mkdir(mode=0o700)
        monde.magasin.chmod(0o770)
    elif magasin == "fichier":
        monde.magasin.write_bytes(b"")
    _refus_b2(prep, nom, _resultat_b2(repere), Code.MAGASIN)
    assert os.listdir(monde.sorties) == []


def test_sl4b1b2b2_sorties_non_inscriptibles_est_publication_ecriture(monde):
    nom, prep, repere = _b2(monde)
    monde.chmod_temporaire(monde.sorties, 0o500)
    _refus_b2(
        prep,
        nom,
        _resultat_b2(repere),
        Code.PUBLICATION,
        CodePublication.ECRITURE,
    )
    assert os.listdir(monde.sorties) == []


@pytest.mark.parametrize(
    ("course", "code", "detail"),
    [
        ("presente", Code.SORTIE_PRESENTE, CodePublication.PRESENTE),
        ("sorties-ouvertes", Code.SORTIES, CodePublication.SORTIES),
    ],
)
def test_sl4b1b2b2_refus_de_la_publication_apres_le_rangement(
    monde, monkeypatch, course, code, detail
):
    """Ce qui change entre le pre-controle et la publication : le refus de
    publier_sortie, avec son CodePublication ; rien d'ecrase."""
    nom, prep, repere = _b2(monde)
    reel = lc.ranger_sortie
    concurrente = monde.sorties / _publie_attendu(nom)

    def ranger_puis_course(*a, **kw):
        sortie = reel(*a, **kw)
        if course == "presente":
            concurrente.write_bytes(b'{"autre":1}')
        else:
            monde.chmod_temporaire(monde.sorties, 0o750)
        return sortie

    monkeypatch.setattr(lc, "ranger_sortie", ranger_puis_course)
    _refus_b2(prep, nom, _resultat_b2(repere), code, detail)
    if course == "presente":
        assert concurrente.read_bytes() == b'{"autre":1}'
        assert os.listdir(monde.sorties) == [concurrente.name]
    else:
        assert os.listdir(monde.sorties) == []


@pytest.mark.parametrize(
    "preuve",
    [
        "absente",
        "lecture",
        "sortie",
        "journal-sans-ajout-seul",
        "journal-autre-principal",
    ],
)
def test_sl4b1b2b2_les_codes_de_preuve_remontent_sans_detail(monde, preuve):
    nom, prep, repere = _b2(monde, preuve=False)
    kw = {}
    if preuve == "lecture":
        _ecrire_journal(monde, _lignes_de_preuve(monde, nom)[1:])
        code = Code.PREUVE_LECTURE
    elif preuve == "sortie":
        _ecrire_journal(monde, _lignes_de_preuve(monde, nom)[:1])
        code = Code.PREUVE_SORTIE
    elif preuve == "journal-sans-ajout-seul":
        _ecrire_journal(monde, _lignes_de_preuve(monde, nom))
        kw["lire_attributs_journal"] = lambda descripteur: 0
        code = Code.PREUVE_JOURNAL
    elif preuve == "journal-autre-principal":
        _ecrire_journal(monde, _lignes_de_preuve(monde, nom, principal="sophia"))
        code = Code.PREUVE_PRINCIPAL
    else:
        code = Code.PREUVE_ABSENTE
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere), code, **kw)
    assert _etat_b2(monde) == etat


def test_sl4b1b2b2_sigchld_ignore_est_refuse_avant_la_relecture(monde):
    nom, prep, repere = _b2(monde)
    lus, lire = _lecture_tracee()
    with sigchld(signal.SIG_IGN):
        _refus_b2(
            prep,
            nom,
            _resultat_b2(repere),
            Code.SIGCHLD_IGNORE,
            lire_attributs_journal=lire,
        )
    assert lus == []


def _taille_excessive(monde, nom):
    fichier = monde.boite / nom
    fichier.chmod(0o600)
    with open(fichier, "r+b") as f:
        f.truncate(TAILLE_MAX_DOCUMENT_B2 + 1)
    fichier.chmod(0o400)


def _lien_symbolique(monde, nom):
    fichier = monde.boite / nom
    vrai = monde.racine / "vrai-document"
    os.rename(fichier, vrai)
    fichier.symlink_to(vrai)


def _deux_liens(monde, nom):
    os.link(monde.boite / nom, monde.racine / "second-lien-du-document")


def _mode(mode):
    def alterer(monde, nom):
        (monde.boite / nom).chmod(mode)

    return alterer


def _remplace_par_un_repertoire(monde, nom):
    (monde.boite / nom).unlink()
    (monde.boite / nom).mkdir(mode=0o700)


def _remplace_par_un_fifo(monde, nom):
    (monde.boite / nom).unlink()
    os.mkfifo(monde.boite / nom, 0o400)


@pytest.mark.parametrize(
    ("alterer", "code"),
    [
        (_alterer_document, Code.DOCUMENT_NON_CONFORME),
        (_lien_symbolique, Code.DOCUMENT_NON_CONFORME),
        (_deux_liens, Code.DOCUMENT_NON_CONFORME),
        (_mode(0o600), Code.DOCUMENT_NON_CONFORME),
        (_mode(0o444), Code.DOCUMENT_NON_CONFORME),
        (_mode(0o440), Code.DOCUMENT_NON_CONFORME),
        (_taille_excessive, Code.DOCUMENT_NON_CONFORME),
        (_remplace_par_un_repertoire, Code.DOCUMENT_NON_CONFORME),
        (_remplace_par_un_fifo, Code.DOCUMENT_NON_CONFORME),
        (lambda monde, nom: (monde.boite / nom).unlink(), Code.DOCUMENT_ABSENT),
        (
            lambda monde, nom: monde.chmod_temporaire(monde.boite, 0o600),
            Code.DOCUMENT_ILLISIBLE,
        ),
        (lambda monde, nom: monde.chmod_temporaire(monde.boite, 0o750), Code.CHEMINS),
    ],
    ids=[
        "empreinte-differente",
        "lien",
        "nlink-2",
        "0600",
        "0444",
        "0440",
        "taille",
        "repertoire",
        "fifo",
        "absent",
        "boite-non-traversable",
        "boite-non-privee",
    ],
)
def test_sl4b1b2b2_document_relu_dans_la_boite(monde, alterer, code):
    nom, prep, repere = _b2(monde)
    alterer(monde, nom)
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere), code)
    assert _etat_b2(monde) == etat


def test_sl4b1b2b2_extension_differente_est_non_conforme(monde):
    """Meme empreinte, extension autre que celle des octets (signature PDF sous
    `<sha>.txt`) : `nom_document(octets) != nom`, l'extension compte autant que
    l'empreinte."""
    contenu = b"%PDF-1.4\n" + DOC_B2
    nom, prep, repere = _b2(monde, contenu=contenu, preuve=False)
    assert nom.endswith(".pdf")
    autre = nom[:64] + ".txt"
    os.rename(monde.boite / nom, monde.boite / autre)
    _ecrire_journal(monde, _lignes_de_preuve(monde, autre))
    etat = _etat_b2(monde)
    _refus_b2(prep, autre, _resultat_b2(repere), Code.DOCUMENT_NON_CONFORME)
    assert _etat_b2(monde) == etat


def test_sl4b1b2b2_document_de_taille_maximale_n_est_pas_refuse_a_la_relecture(monde):
    contenu = (DOC_B2 + b" " * TAILLE_MAX_DOCUMENT_B2)[:TAILLE_MAX_DOCUMENT_B2]
    assert len(contenu) == TAILLE_MAX_DOCUMENT_B2
    nom, prep, repere = _b2(monde, contenu=contenu)
    try:
        _accepter_b2(prep, nom, _resultat_b2(repere))
    except lc.LectureRefusee as refus:
        assert refus.code not in (
            Code.DOCUMENT_NON_CONFORME,
            Code.DOCUMENT_ILLISIBLE,
            Code.DOCUMENT_ABSENT,
        )


def test_sl4b1b2b2_document_dont_la_lecture_echoue_est_illisible(monde, monkeypatch):
    nom, prep, repere = _b2(monde)
    document = os.lstat(monde.boite / nom)
    reel_read, reel_fstat = os.read, os.fstat
    leve = []

    def read(fd, n):
        etat = reel_fstat(fd)
        if (etat.st_dev, etat.st_ino) == (document.st_dev, document.st_ino):
            leve.append(fd)
            raise OSError(errno.EIO, "erreur injectee par le banc")
        return reel_read(fd, n)

    monkeypatch.setattr(os, "read", read)
    etat = _etat_b2(monde)
    _refus_b2(prep, nom, _resultat_b2(repere), Code.DOCUMENT_ILLISIBLE)
    assert leve
    assert _etat_b2(monde) == etat


def test_sl4b1b2b2_les_octets_ranges_sont_ceux_relus(monde, monkeypatch):
    """Le document confronte a la sortie est celui relu dans la boite, octet pour
    octet (pas un `document` absent ni d'une lecture anterieure)."""
    nom, prep, repere = _b2(monde)
    vus = []
    reel = lc.ranger_sortie

    def espion(*a, **kw):
        vus.append(kw.get("document"))
        assert kw.get("emetteurs") == frozenset()
        return reel(*a, **kw)

    monkeypatch.setattr(lc, "ranger_sortie", espion)
    _accepter_b2(prep, nom, _resultat_b2(repere))
    assert vus == [DOC_B2]


def test_sl4b1b2b2_boite_absente_est_document_absent(monde):
    nom, prep, repere = _b2(monde)
    (monde.boite / nom).unlink()
    monde.boite.rmdir()
    _refus_b2(prep, nom, _resultat_b2(repere), Code.DOCUMENT_ABSENT)


# -- non-regression du refactor _exiger_document -> _dans_la_boite (par lancer) ----


def test_sl4b1b2b2_lancer_boite_absente_est_document_absent(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    (monde.boite / nom).unlink()
    monde.boite.rmdir()
    exiger_refus(monde, prep, nom, Code.DOCUMENT_ABSENT)


def test_sl4b1b2b2_lancer_boite_non_privee_est_chemins(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    monde.chmod_temporaire(monde.boite, 0o750)
    exiger_refus(monde, prep, nom, Code.CHEMINS)


def test_sl4b1b2b2_lancer_document_trop_grand_est_non_conforme(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.poser_profil_altere()
    _taille_excessive(monde, nom)
    exiger_refus(monde, prep, nom, Code.DOCUMENT_NON_CONFORME)


# -- hygiene -----------------------------------------------------------------------


def _scenario(nom_du_cas, monde, monkeypatch):
    """Prepare un refus : (prep, nom, resultat, kw, code). Le temoin est partout ou
    le contrat interdit qu'il fuie : stdout, sortie, octets du document."""
    kw = {}
    magasin = nom_du_cas != "magasin"
    nom, prep, repere = _b2(monde, magasin=magasin)
    stdout = None
    code_rc = 0
    if nom_du_cas == "enveloppe-json":
        stdout = b'{"x":"' + TEMOIN_B2_O + b'"'
    elif nom_du_cas == "enveloppe-sous-type":
        stdout = _enveloppe_b2(subtype="error_max_turns")
    elif nom_du_cas == "moteur-code":
        code_rc = 1
    elif nom_du_cas == "preuve-lecture":
        nom = monde.deposer(DOC_B2 + b"autre\n")
    elif nom_du_cas == "preuve-journal":
        kw["lire_attributs_journal"] = lambda descripteur: 0
    elif nom_du_cas == "sortie-presente":
        (monde.sorties / _publie_attendu(nom)).write_bytes(b"{}")
    elif nom_du_cas == "document-remplace":
        _alterer_document(monde, nom)
    elif nom_du_cas == "document-lien":
        _lien_symbolique(monde, nom)
    elif nom_du_cas == "document-illisible":
        document = os.lstat(monde.boite / nom)
        reel_read, reel_fstat = os.read, os.fstat

        def read(fd, n):
            etat = reel_fstat(fd)
            if (etat.st_dev, etat.st_ino) == (document.st_dev, document.st_ino):
                raise OSError(errno.EIO, "erreur injectee par le banc")
            return reel_read(fd, n)

        monkeypatch.setattr(os, "read", read)
    elif nom_du_cas == "sortie-champ-inconnu":
        stdout = _enveloppe_b2(_sortie_b2(champ_du_banc=TEMOIN_B2))
    elif nom_du_cas == "sortie-source":
        stdout = _enveloppe_b2(_sortie_b2(texte=f"{TEMOIN_B2} hors document"))
    elif nom_du_cas == "publication":
        monde.chmod_temporaire(monde.sorties, 0o500)
    elif nom_du_cas == "sorties":
        monde.chmod_temporaire(monde.sorties, 0o750)
    codes = {
        "enveloppe-json": Code.ENVELOPPE,
        "enveloppe-sous-type": Code.ENVELOPPE,
        "moteur-code": Code.MOTEUR_CODE,
        "preuve-lecture": Code.PREUVE_LECTURE,
        "preuve-journal": Code.PREUVE_JOURNAL,
        "sortie-presente": Code.SORTIE_PRESENTE,
        "document-remplace": Code.DOCUMENT_NON_CONFORME,
        "document-lien": Code.DOCUMENT_NON_CONFORME,
        "document-illisible": Code.DOCUMENT_ILLISIBLE,
        "sortie-champ-inconnu": Code.SORTIE,
        "sortie-source": Code.SORTIE,
        "magasin": Code.MAGASIN,
        "publication": Code.PUBLICATION,
        "sorties": Code.SORTIES,
    }
    return prep, nom, _resultat_b2(repere, stdout, code_rc), kw, codes[nom_du_cas]


CAS_D_HYGIENE = [
    "enveloppe-json",
    "enveloppe-sous-type",
    "moteur-code",
    "preuve-lecture",
    "preuve-journal",
    "sortie-presente",
    "document-remplace",
    "document-lien",
    "document-illisible",
    "sortie-champ-inconnu",
    "sortie-source",
    "magasin",
    "publication",
    "sorties",
]
# Les refus decides par accepter_sortie lui-meme : aucune cause, aucun contexte.
CAS_SANS_CHAINE = {
    "enveloppe-json",
    "enveloppe-sous-type",
    "moteur-code",
    "sortie-presente",
    "sortie-champ-inconnu",
    "sortie-source",
    "magasin",
    "publication",
    "sorties",
}


def _refus_du_cas(cas, monde, monkeypatch):
    prep, nom, resultat, kw, code = _scenario(cas, monde, monkeypatch)
    with pytest.raises(lc.LectureRefusee) as refus:
        _accepter_b2(prep, nom, resultat, **kw)
    assert refus.value.code is code
    return refus.value


@pytest.mark.parametrize("cas", CAS_D_HYGIENE)
def test_sl4b1b2b2_hygiene_aucun_temoin_ni_dans_la_chaine_ni_dans_aucun_cadre(
    monde, monkeypatch, cas
):
    """Contrat : ni args, ni str, ni __cause__/__context__ (graphe entier), ni les
    f_locals d'aucun cadre de la trace (hors ceux du banc) ne portent le temoin."""
    refus = _refus_du_cas(cas, monde, monkeypatch)
    assert TEMOIN_B2 not in str(refus) + repr(refus) + repr(refus.args)
    assert fuites_de_la_chaine(refus, TEMOIN_B2_O) == []


@pytest.mark.parametrize("cas", CAS_D_HYGIENE)
def test_sl4b1b2b2_hygiene_cadres_internes_vides_hors_facade(monde, monkeypatch, cas):
    """Ce que _vider_cadres garantit, meme si le cadre de la facade retient ses
    arguments (documente) : aucun cadre sous accepter_sortie ne garde le temoin."""
    refus = _refus_du_cas(cas, monde, monkeypatch)
    fuites = [
        f
        for f in fuites_de_la_chaine(refus, TEMOIN_B2_O)
        if not f.startswith("accepter_sortie.")
    ]
    assert fuites == []


@pytest.mark.parametrize("cas", sorted(CAS_SANS_CHAINE))
def test_sl4b1b2b2_hygiene_refus_du_module_sans_cause_ni_contexte(
    monde, monkeypatch, cas
):
    refus = _refus_du_cas(cas, monde, monkeypatch)
    assert refus.__cause__ is None
    assert refus.__context__ is None


@pytest.mark.parametrize("cas", CAS_D_HYGIENE)
def test_sl4b1b2b2_hygiene_rien_journalise_ni_ecrit_ni_descripteur_fui(
    monde, monkeypatch, caplog, capfd, cas
):
    prep, nom, resultat, kw, code = _scenario(cas, monde, monkeypatch)
    journal = _fichier_journal(monde).read_bytes()
    caplog.set_level(logging.DEBUG)
    gc.collect()  # voir le commentaire de tete
    avant = _fds()
    with pytest.raises(lc.LectureRefusee) as refus:
        _accepter_b2(prep, nom, resultat, **kw)
    assert refus.value.code is code
    assert _fds() == avant
    assert caplog.records == []
    sortie, erreur = capfd.readouterr()
    assert TEMOIN_B2 not in sortie + erreur
    assert _fichier_journal(monde).read_bytes() == journal
    assert verrou_tenu(monde)


def test_sl4b1b2b2_succes_sans_descripteur_fui_ni_journalisation(monde, caplog, capfd):
    nom, prep, repere = _b2(monde)
    caplog.set_level(logging.DEBUG)
    gc.collect()  # voir le commentaire de tete
    avant = _fds()
    _accepter_b2(prep, nom, _resultat_b2(repere))
    assert _fds() == avant
    assert caplog.records == []
    sortie, erreur = capfd.readouterr()
    assert TEMOIN_B2 not in sortie + erreur


# -- ce qui traverse ---------------------------------------------------------------


def test_sl4b1b2b2_une_valueerror_de_rebatir_remonte_telle_quelle(monde, monkeypatch):
    nom, prep, repere = _b2(monde)

    def rebatir(*a, **kw):
        raise ValueError("defaut interne du banc")

    monkeypatch.setattr(mg, "rebatir_pour_sophia", rebatir)
    gc.collect()  # voir le commentaire de tete
    avant = _fds()
    with pytest.raises(ValueError) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere))
    assert type(erreur.value) is ValueError
    assert _fds() == avant
    assert os.listdir(monde.magasin) == [] and os.listdir(monde.sorties) == []
    fuites = [
        f
        for f in fuites_de_la_chaine(erreur.value, TEMOIN_B2_O)
        if not f.startswith("accepter_sortie.")
    ]
    assert fuites == []


@pytest.mark.parametrize("exception", [KeyboardInterrupt, MemoryError])
@pytest.mark.parametrize("ou", ["enveloppe", "rangement", "publication"])
def test_sl4b1b2b2_keyboardinterrupt_et_memoryerror_traversent(
    monde, monkeypatch, exception, ou
):
    nom, prep, repere = _b2(monde)

    def lever(*a, **kw):
        raise exception

    if ou == "enveloppe":
        monkeypatch.setattr(lc, "lire_enveloppe", lever)
    elif ou == "rangement":
        monkeypatch.setattr(mg, "ranger", lever)
    else:
        monkeypatch.setattr(lc, "publier_sortie", lever)
    gc.collect()  # voir le commentaire de tete
    avant = _fds()
    with pytest.raises(exception) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere))
    assert type(erreur.value) is exception
    assert _fds() == avant
    assert os.listdir(monde.sorties) == []
    fuites = [
        f
        for f in fuites_de_la_chaine(erreur.value, TEMOIN_B2_O)
        if not f.startswith("accepter_sortie.")
    ]
    assert fuites == []


# -- appelee dans un `except` de l'appelant ---------------------------------------


class _RessourceDeLAppelant:
    """Tenue par le seul cadre de `_aide_de_l_appelant` : finalisee des que ce cadre
    est vide ou libere. `finalisees` porte le numero de chaque ressource finalisee :
    le compte global bougerait aussi quand le ramasse-miettes recolte, pendant
    l'appel, les ressources de bancs precedents (cycles exception-cadre)."""

    finalisees: ClassVar[list] = []
    numeros: ClassVar = iter(range(1 << 62))

    def __init__(self):
        self.numero = next(type(self).numeros)

    def __del__(self):
        type(self).finalisees.append(self.numero)


def _aide_de_l_appelant(exception):
    ressource = _RessourceDeLAppelant()
    etat_de_l_appelant = {"cle": "valeur de l'appelant"}
    # Les deux noms doivent rester des locaux vivants du cadre : on les lit ici.
    _ = (ressource, etat_de_l_appelant)
    raise exception


def _instantane_des_cadres(x):
    """(cadre, {nom: id de la valeur}, numero de la ressource) pour chaque cadre de
    `_aide_de_l_appelant` de la seule trace de x (`x.__traceback__`) : ni cause, ni
    contexte, ni les autres cadres ; ce qui est au-dela de x se garde par des bancs
    dedies (`_vider_cadres`). Des identites et non les valeurs : l'instantane ne
    doit pas tenir la ressource, sinon un cadre vide ne la finaliserait pas."""
    instantane = []
    tb = x.__traceback__
    while tb is not None:
        # pas le cadre du banc lui-meme, qui se remplit legitimement
        if tb.tb_frame.f_code.co_name == "_aide_de_l_appelant":
            locaux = tb.tb_frame.f_locals
            ressource = locaux.get("ressource")
            numero = getattr(ressource, "numero", None)
            del ressource
            identites = {nom: id(valeur) for nom, valeur in locaux.items()}
            del locaux
            instantane.append((tb.tb_frame, identites, numero))
        tb = tb.tb_next
    return instantane


def _exiger_cadres_de_l_appelant_intacts(x, instantane, finalisees_avant):
    apres = _instantane_des_cadres(x)
    assert [f for f, _, _ in apres] == [f for f, _, _ in instantane]
    for (cadre, avant, _), (_, maintenant, _) in zip(instantane, apres):
        assert maintenant == avant, cadre.f_code.co_name
    assert len(apres) == 1
    assert {"etat_de_l_appelant", "ressource"} <= apres[0][1].keys()
    finalisees = _RessourceDeLAppelant.finalisees[finalisees_avant:]
    assert instantane[0][2] not in finalisees


def _chaine_contient(exception, cherchee):
    vues, a_voir = set(), [exception]
    while a_voir:
        e = a_voir.pop()
        if e is None or id(e) in vues:
            continue
        vues.add(id(e))
        if e is cherchee:
            return True
        a_voir += [e.__cause__, e.__context__]
    return False


@pytest.mark.parametrize("cas", CAS_D_HYGIENE)
def test_sl4b1b2b2_appelee_dans_un_except_les_cadres_de_l_appelant_sont_intacts(
    monde, monkeypatch, cas
):
    """Contrat : refus dans un `except X` de l'appelant -> (1) f_locals des cadres de
    X intacts, (2) objet tenu par ce seul cadre non finalise pendant l'appel, (3)
    X reste dans la chaine (`__context__` direct pour les refus sans cause), (4)
    les cadres internes du module restent vides et sans temoin."""
    prep, nom, resultat, kw, code = _scenario(cas, monde, monkeypatch)
    try:
        _aide_de_l_appelant(RuntimeError("panne de l'appelant"))
    except RuntimeError as x:
        instantane = _instantane_des_cadres(x)
        finalisees = len(_RessourceDeLAppelant.finalisees)
        with pytest.raises(lc.LectureRefusee) as refus:
            _accepter_b2(prep, nom, resultat, **kw)
        assert refus.value.code is code
        _exiger_cadres_de_l_appelant_intacts(x, instantane, finalisees)
        if cas in CAS_SANS_CHAINE:
            assert refus.value.__context__ is x
            assert refus.value.__cause__ is None
        else:
            assert _chaine_contient(refus.value, x)
        fuites = [
            f
            for f in fuites_de_la_chaine(refus.value, TEMOIN_B2_O)
            if not f.startswith("accepter_sortie.")
        ]
        assert fuites == []
        # les cadres internes : vides (hors facade et hors ceux de l'appelant)
        tb = refus.value.__traceback__
        while tb is not None:
            nom_cadre = tb.tb_frame.f_code.co_name
            if tb.tb_frame.f_code.co_filename == lc.__file__ and nom_cadre not in (
                "accepter_sortie",
            ):
                assert dict(tb.tb_frame.f_locals) == {}, nom_cadre
            tb = tb.tb_next


@pytest.mark.parametrize("ou", ["keyboardinterrupt", "valueerror-de-rebatir"])
def test_sl4b1b2b2_exception_qui_traverse_dans_un_except_laisse_l_appelant_intact(
    monde, monkeypatch, ou
):
    nom, prep, repere = _b2(monde)
    if ou == "keyboardinterrupt":
        attendue = KeyboardInterrupt

        def lever(*a, **kw):
            raise KeyboardInterrupt

        monkeypatch.setattr(lc, "lire_enveloppe", lever)
    else:
        attendue = ValueError

        def lever(*a, **kw):
            raise ValueError("defaut interne du banc")

        monkeypatch.setattr(mg, "rebatir_pour_sophia", lever)
    try:
        _aide_de_l_appelant(RuntimeError("panne de l'appelant"))
    except RuntimeError as x:
        instantane = _instantane_des_cadres(x)
        finalisees = len(_RessourceDeLAppelant.finalisees)
        with pytest.raises(attendue) as erreur:
            _accepter_b2(prep, nom, _resultat_b2(repere))
        assert type(erreur.value) is attendue
        _exiger_cadres_de_l_appelant_intacts(x, instantane, finalisees)
        assert _chaine_contient(erreur.value, x)
        fuites = [
            f
            for f in fuites_de_la_chaine(erreur.value, TEMOIN_B2_O)
            if not f.startswith("accepter_sortie.")
        ]
        assert fuites == []


# -- _vider_cadres (voie A) : tout le graphe, cadres du paquet seulement ----------
# Contrat : apres une exception qui traverse accepter_sortie, (1) aucun cadre du
# paquet sophia, ni de la bibliotheque standard appelee sous sophia, de tout le
# graphe (cause, contexte, sous-exceptions, cycles) ne retient le temoin ; (2) les
# cadres de l'appelant, de ses rappels et de la stdlib qu'ils appellent restent
# intacts, et ce qu'ils tiennent seuls n'est pas finalise pendant l'appel.


def _graphe(exception):
    """Chaque noeud du graphe une fois : __cause__, __context__, sous-exceptions."""
    vues, a_voir, noeuds = set(), [exception], []
    while a_voir:
        e = a_voir.pop()
        if e is None or id(e) in vues:
            continue
        vues.add(id(e))
        noeuds.append(e)
        a_voir += [e.__cause__, e.__context__]
        if isinstance(e, BaseExceptionGroup):
            a_voir += list(e.exceptions)
    return noeuds


def _cadres_du_graphe(exception):
    cadres = []
    for e in _graphe(exception):
        tb = e.__traceback__
        while tb is not None:
            cadres.append(tb.tb_frame)
            tb = tb.tb_next
    return cadres


def _cadres_du_paquet(exception):
    return [
        c
        for c in _cadres_du_graphe(exception)
        if str(c.f_globals.get("__name__")).partition(".")[0] == "sophia"
    ]


def _fuites_du_graphe(exception):
    """Cadres hors de ce fichier de bancs (le paquet, la stdlib) dont un local porte
    le temoin, sur tout le graphe, sous-exceptions comprises. Le cadre de la facade
    n'est pas excepte : il delie ses arguments avant de relever."""
    return [
        f"{cadre.f_globals.get('__name__')}:{cadre.f_code.co_name}.{nom}"
        for cadre in _cadres_du_graphe(exception)
        if cadre.f_code.co_filename != __file__
        for nom, valeur in cadre.f_locals.items()
        if _porte_la_fuite(valeur, marque=TEMOIN_B2_O)
    ]


class _ComptesQuiAppellent(Mapping):
    """Un `comptes` de l'appelant : toute consultation execute `rappel`."""

    def __init__(self, rappel):
        self.rappel = rappel

    def __getitem__(self, cle):
        return self.rappel(cle)

    def get(self, cle, defaut=None):
        return self.rappel(cle)

    def __contains__(self, cle):
        return self.rappel(cle)

    def __iter__(self):
        return self.rappel()

    def __len__(self):
        return self.rappel()


class _ComptesQuiAppellentDirectement(_ComptesQuiAppellent):
    """Comme `_ComptesQuiAppellent`, mais les vues (`items`, `keys`, `values`)
    executent elles aussi `rappel` : la premiere consultation par le paquet
    (`_exiger_comptes` -> `comptes.items()`) l'execute sans passer par la vue de
    `collections.abc`, dont le generateur termine a un `f_back` None. La chaine
    `f_back` du rappel remonte alors, par un cadre de l'appelant, jusqu'au
    paquet : seule cette variante prouve que le cadre du rappel n'est pas vide
    parce qu'un de ses ancetres serait `sophia`."""

    def items(self):
        return self.rappel()

    def keys(self):
        return self.rappel()

    def values(self):
        return self.rappel()


def _par_le_rappel(par, rappel):
    if par == "journal":
        return {"lire_attributs_journal": rappel}
    if par == "comptes-direct":
        return {"comptes": _ComptesQuiAppellentDirectement(rappel)}
    return {"comptes": _ComptesQuiAppellent(rappel)}


# Variante `comptes` des bancs a rappel : le rappel est atteint par la vue
# `ItemsView.__iter__` de `collections.abc` (generateur stdlib termine, `f_back`
# None) ; elle prouve que le cadre du rappel reste intact quand sa chaine `f_back`
# est coupee, pas qu'un ancetre `sophia` ne suffit pas a le faire vider. La
# variante `comptes-direct` le prouve (passe adverse 3/3, constat 6).
_PAR_RAPPEL = ["journal", "comptes", "comptes-direct"]


def _cadre_nomme(exception, nom):
    trouves = [c for c in _cadres_du_graphe(exception) if c.f_code.co_name == nom]
    assert len(trouves) == 1, nom
    return trouves[0]


@pytest.mark.parametrize("par", _PAR_RAPPEL)
@pytest.mark.parametrize("quoi", ["raise-x", "raise-nu"])
def test_sl4b1b2b2_vider_cadres_rappel_qui_releve_x_de_l_appelant(monde, par, quoi):
    """P2-1 : un rappel releve l'exception x que l'appelant traite ; Python ajoute a
    x.__traceback__ les cadres du module traverses : aucun ne retient le temoin, et
    les cadres de l'appelant (celui de x, celui du rappel) restent intacts."""
    nom, prep, repere = _b2(monde)
    try:
        _aide_de_l_appelant(RuntimeError("panne de l'appelant"))
    except RuntimeError as x:
        relevee = x

        def rappel(*a):
            if quoi == "raise-x":
                raise relevee
            raise  # noqa: PLE0704 -- releve x, que l'appelant traite : le cas garde

        instantane = _instantane_des_cadres(x)
        finalisees = len(_RessourceDeLAppelant.finalisees)
        with pytest.raises(RuntimeError) as erreur:
            _accepter_b2(prep, nom, _resultat_b2(repere), **_par_le_rappel(par, rappel))
        assert erreur.value is x
        assert _fuites_du_graphe(x) == []
        _exiger_cadres_de_l_appelant_intacts(x, instantane, finalisees)
        if quoi == "raise-x":  # un `raise` nu n'ajoute pas le cadre du rappel
            assert "a" in _cadre_nomme(x, "rappel").f_locals


def test_sl4b1b2b2_vider_cadres_x_releve_puis_absorbe_en_contexte_d_un_refus(monde):
    """P2-1, refus documente : le rappel `comptes` releve l'OSError x que l'appelant
    traite ; le module la range en MAGASIN, x revient en __context__ du refus avec
    les cadres du module traverses : vides du temoin, l'appelant intact."""
    nom, prep, repere = _b2(monde)
    try:
        _aide_de_l_appelant(OSError(errno.EIO, "panne de l'appelant"))
    except OSError as x:
        relevee = x

        def rappel(*a):
            raise relevee

        instantane = _instantane_des_cadres(x)
        finalisees = len(_RessourceDeLAppelant.finalisees)
        with pytest.raises(lc.LectureRefusee) as refus:
            _accepter_b2(
                prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
            )
        assert refus.value.code is Code.MAGASIN
        assert refus.value.__context__ is x
        assert _fuites_du_graphe(refus.value) == []
        _exiger_cadres_de_l_appelant_intacts(x, instantane, finalisees)


@pytest.mark.parametrize("par", _PAR_RAPPEL)
@pytest.mark.parametrize("comment", ["from-ancienne", "raise-ancienne", "generateur"])
def test_sl4b1b2b2_vider_cadres_exception_anterieure_de_l_appelant_intacte(
    monde, par, comment
):
    """P2-2 : appel hors de tout except ; le rappel fait remonter une exception de
    l'appelant anterieure a l'appel (`from`, relevee, ou __context__ pose par la
    reprise d'un generateur suspendu dans un except) : ses cadres et celui du rappel
    restent intacts, sa ressource n'est pas finalisee pendant l'appel."""
    nom, prep, repere = _b2(monde)
    generateur = None
    if comment == "generateur":

        def suspendu():
            try:
                _aide_de_l_appelant(LookupError("ancienne erreur de l'appelant"))
            except LookupError as a:
                yield a
                raise RuntimeError("leve par le generateur de l'appelant")

        generateur = suspendu()
        ancienne = next(generateur)
    else:
        try:
            _aide_de_l_appelant(LookupError("ancienne erreur de l'appelant"))
        except LookupError as a:
            ancienne = a  # gardee par l'appelant (reessai, disjoncteur)

    def rappel(*a):
        if comment == "from-ancienne":
            raise RuntimeError("rappel") from ancienne
        if comment == "raise-ancienne":
            raise ancienne
        next(generateur)

    assert sys.exception() is None
    instantane = _instantane_des_cadres(ancienne)
    finalisees = len(_RessourceDeLAppelant.finalisees)
    with pytest.raises(BaseException) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere), **_par_le_rappel(par, rappel))
    assert _chaine_contient(erreur.value, ancienne)
    _exiger_cadres_de_l_appelant_intacts(ancienne, instantane, finalisees)
    assert "a" in _cadre_nomme(erreur.value, "rappel").f_locals
    assert _fuites_du_graphe(erreur.value) == []


def test_sl4b1b2b2_vider_cadres_au_dela_de_x_le_cadre_de_x0_est_intact(monde):
    """x est leve dans `except X0` de l'appelant, l'appel se fait dans `except x` :
    X0, au __context__ de x, garde ses cadres et sa ressource."""
    nom, prep, repere = _b2(monde)
    try:
        _aide_de_l_appelant(LookupError("X0 de l'appelant"))
    except LookupError as x0:
        try:
            raise RuntimeError("x, leve en traitant X0")
        except RuntimeError as x:
            assert x.__context__ is x0
            instantane = _instantane_des_cadres(x0)
            finalisees = len(_RessourceDeLAppelant.finalisees)
            with pytest.raises(lc.LectureRefusee) as refus:
                _accepter_b2(prep, nom, _resultat_b2(repere, code=1))
            assert refus.value.code is Code.MOTEUR_CODE
            assert refus.value.__context__ is x
            _exiger_cadres_de_l_appelant_intacts(x0, instantane, finalisees)


_ENVELOPPE_TEMOIN_INVALIDE = b'{"x":"' + TEMOIN_B2_O + b'"'


def _rejet_du_paquet_avec_temoin():
    """Une exception dont la trace porte des cadres du paquet qui tiennent le temoin
    (lire_enveloppe, _decoder : brut, texte), levee et rattrapee par un rappel."""
    try:
        sortie_claude_code.lire_enveloppe(_ENVELOPPE_TEMOIN_INVALIDE)
    except sortie_claude_code.EnveloppeRejetee as interne:
        retenue = interne
    assert _fuites_du_graphe(retenue) != []  # sinon le banc ne prouve rien
    return retenue


def test_sl4b1b2b2_vider_cadres_parcourt_les_sous_exceptions_d_un_groupe(monde):
    """Le rappel leve un ExceptionGroup (hors de tout except : sans contexte) dont la
    sous-exception porte des cadres du paquet : ils sont vides."""
    nom, prep, repere = _b2(monde)

    def rappel(*a):
        groupe = ExceptionGroup("groupe du rappel", [_rejet_du_paquet_avec_temoin()])
        raise groupe

    with pytest.raises(ExceptionGroup) as erreur:
        _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    groupe = erreur.value
    assert groupe.__context__ is None and groupe.__cause__ is None
    assert _fuites_du_graphe(groupe) == []
    du_paquet = _cadres_du_paquet(groupe.exceptions[0])
    assert {c.f_code.co_name for c in du_paquet} >= {"lire_enveloppe", "_decoder"}
    for cadre in du_paquet:
        assert dict(cadre.f_locals) == {}, cadre.f_code.co_name


def test_sl4b1b2b2_vider_cadres_cycle_de_contexte_sans_boucle(monde):
    """Un cycle de __context__ (pose par le rappel) se parcourt une fois et sans
    boucle ; les cadres du paquet du noeud du cycle sont vides."""
    nom, prep, repere = _b2(monde)
    retenues = []

    def rappel(*a):
        retenue = _rejet_du_paquet_avec_temoin()
        tete = RuntimeError("tete du cycle")
        tete.__context__ = retenue
        retenue.__context__ = tete
        retenues.append(retenue)
        raise tete

    with pytest.raises(RuntimeError) as erreur:
        _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    (retenue,) = retenues
    assert erreur.value.__context__ is retenue
    assert retenue.__context__ is erreur.value  # le cycle est bien la
    assert _fuites_du_graphe(erreur.value) == []
    du_paquet = _cadres_du_paquet(retenue)
    assert {c.f_code.co_name for c in du_paquet} >= {"lire_enveloppe", "_decoder"}
    for cadre in du_paquet:
        if cadre.f_code.co_name != "accepter_sortie":  # s'execute : non videable
            assert dict(cadre.f_locals) == {}, cadre.f_code.co_name


@pytest.mark.parametrize("exception", [KeyboardInterrupt, MemoryError])
def test_sl4b1b2b2_vider_cadres_stdlib_appelee_sous_sophia_est_videe(
    monde, monkeypatch, exception
):
    """Interruption pendant le decodage JSON de stdout (`sortie_claude_code._decoder`
    -> json.loads -> decode -> raw_decode, qui tiennent le texte) : les cadres json
    sont vides. L'interruption est levee par un crochet execute sous un `__name__`
    `sophia.*` : un faux du module de bancs serait un cadre d'appelant, et la stdlib
    au-dessus de lui ne serait plus `sous sophia`."""
    nom, prep, repere = _b2(monde)
    espace = {"__name__": "sophia.banc_interruption", "exception": exception}
    exec("def crochet(paires):\n    raise exception\n", espace)  # noqa: S102
    monkeypatch.setattr(sortie_claude_code, "_sans_doublon", espace["crochet"])
    with pytest.raises(exception) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere))
    stdlib = [
        c
        for c in _cadres_du_graphe(erreur.value)
        if c.f_globals.get("__name__", "").partition(".")[0] == "json"
    ]
    assert {c.f_code.co_name for c in stdlib} >= {"loads", "decode", "raw_decode"}
    for cadre in stdlib:
        assert dict(cadre.f_locals) == {}, cadre.f_code.co_name
    assert _fuites_du_graphe(erreur.value) == []


def test_sl4b1b2b2_vider_cadres_laisse_la_stdlib_appelee_par_un_rappel(monde):
    """La stdlib qu'appelle un rappel de l'appelant (json.loads dans `comptes`) est a
    l'appelant : ses cadres ne sont pas vides, ni celui du rappel."""
    nom, prep, repere = _b2(monde)
    texte = '{"cle": "valeur du rappel"}'

    def crochet(paires):
        raise RuntimeError("crochet du rappel")

    def rappel(*a):
        json.loads(texte, object_pairs_hook=crochet)

    with pytest.raises(RuntimeError) as erreur:
        _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    stdlib = [
        c
        for c in _cadres_du_graphe(erreur.value)
        if c.f_globals.get("__name__", "").partition(".")[0] == "json"
    ]
    assert {c.f_code.co_name for c in stdlib} >= {"loads", "decode", "raw_decode"}
    for cadre in stdlib:
        assert cadre.f_locals.get("s") == texte, cadre.f_code.co_name
    assert "a" in _cadre_nomme(erreur.value, "rappel").f_locals
    assert _fuites_du_graphe(erreur.value) == []


# -- _vider_cadres (P3) : graphe qui leve, pile profonde, cause seule, __name__ ----
# Contrat : (1) une exception de l'appelant dont le graphe se lit mal (propriete
# qui leve, `__class__` menteur, globales dont `get` leve) sort telle quelle de
# `accepter_sortie`, et les cadres du paquet de tout son graphe REEL sont vides ;
# (2) si le choix des cadres leve, ce qui est deja choisi est vide, l'exception
# d'origine sort, la facade a delie ses arguments ; (3) le vidage d'une trace
# stdlib profonde sous sophia est lineaire ; (4) `__cause__` seule est parcourue ;
# (5) un cadre a globales sans `__name__` texte est a l'appelant.

_CAUSE_BRUTE = BaseException.__dict__["__cause__"].__get__
_CONTEXTE_BRUT = BaseException.__dict__["__context__"].__get__
_TRACE_BRUTE = BaseException.__dict__["__traceback__"].__get__
_SOUS_EXCEPTIONS_BRUTES = BaseExceptionGroup.__dict__["exceptions"].__get__


def _cadres_par_descripteurs(exception):
    """Les cadres du graphe REEL (champs C), sans passer par les proprietes que
    l'exception redefinit : le banc ne doit pas lever la ou le code ne le doit
    pas."""
    vues, a_voir, cadres = set(), [exception], []
    while a_voir:
        e = a_voir.pop()
        if e is None or id(e) in vues:
            continue
        vues.add(id(e))
        tb = _TRACE_BRUTE(e)
        while tb is not None:
            cadres.append(tb.tb_frame)
            tb = tb.tb_next
        a_voir += [_CAUSE_BRUTE(e), _CONTEXTE_BRUT(e)]
        if issubclass(type(e), BaseExceptionGroup):
            a_voir += list(_SOUS_EXCEPTIONS_BRUTES(e))
    return cadres


def _fuites_par_descripteurs(exception):
    return [
        f"{dict.get(c.f_globals, '__name__')}:{c.f_code.co_name}.{nom}"
        for c in _cadres_par_descripteurs(exception)
        if c.f_code.co_filename != __file__
        for nom, valeur in c.f_locals.items()
        if _porte_la_fuite(valeur, marque=TEMOIN_B2_O)
    ]


def _recue_de(appel):
    """L'exception que leve `appel`, rendue HORS de tout except : une assertion
    rouge du banc ne doit pas l'avoir en `__context__`, sinon pytest, qui lit la
    chaine par attributs, leve sur la propriete piegee en formatant le rouge
    (INTERNALERROR, session interrompue : constate sous mutant)."""
    try:
        appel()
    except BaseException as e:  # noqa: BLE001 - l'identite est le contrat
        recue = e
    else:
        pytest.fail("accepter_sortie n'a pas leve")
    return recue


class _GroupeDontLesExceptionsLevent(ExceptionGroup):
    @property
    def exceptions(self):
        raise RuntimeError("propriete exceptions piegee")


class _ContexteQuiLeve(Exception):
    @property
    def __context__(self):
        raise RuntimeError("propriete __context__ piegee")


class _ClasseMenteuse(Exception):
    @property
    def __class__(self):
        return ExceptionGroup


def _exception_piegee(quoi, retenue):
    """L'exception de l'appelant, dont le graphe reel mene a `retenue` (cadres du
    paquet qui tiennent le temoin) : sous-exception, contexte pose par le champ C,
    ou cause. Un code qui lirait le graphe par la propriete piegee leverait avant
    d'atteindre `retenue`."""
    if quoi == "exceptions":
        return _GroupeDontLesExceptionsLevent("groupe de l'appelant", [retenue])
    if quoi == "__context__":
        piegee = _ContexteQuiLeve("contexte piege de l'appelant")
        BaseException.__dict__["__context__"].__set__(piegee, retenue)
        return piegee
    piegee = _ClasseMenteuse("classe menteuse de l'appelant")
    piegee.__cause__ = retenue
    return piegee


@pytest.mark.parametrize("quoi", ["exceptions", "__context__", "__class__"])
def test_sl4b1b2b2_vider_cadres_propriete_piegee_l_appelant_recoit_la_sienne(
    monde, quoi
):
    """P3-1 : le rappel `comptes` leve, hors de tout except, une exception dont une
    propriete du graphe leve ou ment : l'appelant recoit CETTE exception (identite,
    type exact), et aucun cadre hors bancs du graphe reel, facade comprise, ne
    retient le temoin."""
    nom, prep, repere = _b2(monde)
    retenue = _rejet_du_paquet_avec_temoin()
    piegee = _exception_piegee(quoi, retenue)
    classe = type(piegee)
    del retenue

    def rappel(*a):
        raise piegee

    recue = _recue_de(
        lambda: _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    )
    assert recue is piegee
    assert type(recue) is classe
    assert _fuites_par_descripteurs(recue) == []
    noms = {c.f_code.co_name for c in _cadres_par_descripteurs(recue)}
    assert {"_accepter", "lire_enveloppe", "_decoder"} <= noms


class _GlobalesPiegees(dict):
    def get(self, *a, **kw):
        raise RuntimeError("get piege des globales du rappel")


def _corps_du_rappel_a_globales_piegees(*a):
    garde = "valeur du rappel"  # noqa: F841 - local vivant du cadre, lu par le banc
    raise ERREUR_DU_RAPPEL  # noqa: F821 - resolue dans les globales piegees


def test_sl4b1b2b2_vider_cadres_globales_dont_get_leve_l_appelant_recoit_la_sienne(
    monde,
):
    """P3-1 : le rappel `comptes` est une fonction dont les globales sont une
    sous-classe de `dict` dont `get` leve ; son exception porte en cause une
    exception du paquet avec le temoin : l'appelant recoit la sienne, la cause est
    videe, le cadre du rappel reste intact."""
    nom, prep, repere = _b2(monde)
    erreur = RuntimeError("panne du rappel a globales piegees")
    erreur.__cause__ = _rejet_du_paquet_avec_temoin()
    globales = _GlobalesPiegees(
        __name__=__name__, __builtins__=__builtins__, ERREUR_DU_RAPPEL=erreur
    )
    rappel = types.FunctionType(_corps_du_rappel_a_globales_piegees.__code__, globales)
    recue = _recue_de(
        lambda: _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    )
    assert recue is erreur
    assert _fuites_par_descripteurs(recue) == []
    (cadre,) = [
        c
        for c in _cadres_par_descripteurs(recue)
        if c.f_code is _corps_du_rappel_a_globales_piegees.__code__
    ]
    assert cadre.f_locals.get("garde") == "valeur du rappel"


class _PanneDuChoix(Exception):
    """Ce que leve le choix des cadres (doublure de `MemoryError`)."""


@pytest.mark.parametrize("panne", [_PanneDuChoix, MemoryError])
def test_sl4b1b2b2_vider_cadres_choix_qui_leve_vide_le_deja_choisi(
    monde, monkeypatch, panne
):
    """P3-1 : le choix des cadres leve au 3e cadre examine : les cadres deja juges du
    paquet sont vides (sauf la facade, qui s'execute), l'exception d'origine sort
    (identite), la facade a delie ses arguments."""
    nom, prep, repere = _b2(monde)
    juges = []
    original = lc._cadre_de_sophia

    def choisir(cadre, *args, **kwargs):
        if len(juges) == 2:
            raise panne("panne pendant le choix des cadres")
        verdict = original(cadre, *args, **kwargs)
        juges.append((cadre, verdict))
        return verdict

    monkeypatch.setattr(lc, "_cadre_de_sophia", choisir)
    origine = RuntimeError("panne du rappel")

    def rappel(*a):
        raise origine

    recue = _recue_de(
        lambda: _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    )
    monkeypatch.undo()
    assert recue is origine
    assert [c.f_code.co_name for c, v in juges] == ["accepter_sortie", "_accepter"]
    assert all(v for _, v in juges)
    facade, interne = (c for c, _ in juges)
    assert dict(interne.f_locals) == {}
    arguments = {"preparation", "nom", "resultat", "comptes", "lire_attributs_journal"}
    assert not arguments & set(facade.f_locals)
    assert not [
        nom_local
        for nom_local, valeur in facade.f_locals.items()
        if _porte_la_fuite(valeur, marque=TEMOIN_B2_O)
    ]


def test_sl4b1b2b2_vider_cadres_pile_stdlib_profonde_sous_sophia_est_lineaire():
    """P3-2 : une RecursionError de `copy.deepcopy` appele sous sophia porte ~8 000
    cadres stdlib, tous attribues au paquet : `_vider_cadres` les vide tous, en
    moins d'une seconde (quadratique avant P3 : 5,9 s mesures a 8 068 cadres)."""
    espace = {"__name__": "sophia.banc_profond", "copy": copy}
    exec("def copier(d):\n    tenu = d\n    copy.deepcopy(tenu)\n", espace)  # noqa: S102
    profond = []
    for _ in range(9000):
        profond = [profond]
    ancienne = sys.getrecursionlimit()
    sys.setrecursionlimit(len(inspect.stack(0)) + 8000)
    try:
        espace["copier"](profond)
    except RecursionError as e:
        erreur = e
    else:
        pytest.fail("pas de RecursionError")
    finally:
        sys.setrecursionlimit(ancienne)
    cadres = _cadres_par_descripteurs(erreur)
    stdlib = [c for c in cadres if c.f_globals.get("__name__") == "copy"]
    assert len(stdlib) >= 7000
    debut = time.perf_counter()
    lc._vider_cadres(erreur)
    duree = time.perf_counter() - debut
    assert duree < 1.0, duree
    assert [c for c in stdlib if c.f_locals] == []
    (copier,) = [c for c in cadres if c.f_code.co_name == "copier"]
    assert dict(copier.f_locals) == {}


def test_sl4b1b2b2_vider_cadres_parcourt_la_cause_seule(monde):
    """C4 : le rappel fait `raise ... from retenue` hors de tout except : `retenue`
    n'est que `__cause__` (`__context__` None) ; ses cadres du paquet sont vides."""
    nom, prep, repere = _b2(monde)
    retenues = []

    def rappel(*a):
        retenue = _rejet_du_paquet_avec_temoin()
        retenues.append(retenue)
        raise RuntimeError("rappel") from retenue

    with pytest.raises(RuntimeError) as erreur:
        _accepter_b2(
            prep, nom, _resultat_b2(repere), comptes=_ComptesQuiAppellent(rappel)
        )
    (retenue,) = retenues
    assert erreur.value.__context__ is None
    assert erreur.value.__cause__ is retenue
    assert _fuites_du_graphe(erreur.value) == []
    du_paquet = _cadres_du_paquet(retenue)
    assert {c.f_code.co_name for c in du_paquet} >= {"lire_enveloppe", "_decoder"}
    for cadre in du_paquet:
        assert dict(cadre.f_locals) == {}, cadre.f_code.co_name


@pytest.mark.parametrize("nom_module", ["absent", 42, None])
def test_sl4b1b2b2_vider_cadres_globales_sans_nom_texte_sous_sophia_reste_intact(
    nom_module,
):
    """C4 : un cadre dont les globales n'ont pas de `__name__` texte, appele par un
    cadre `sophia.*`, est a l'appelant : intact ; le cadre du paquet est vide."""
    anonyme = {"__builtins__": __builtins__}
    if nom_module != "absent":
        anonyme["__name__"] = nom_module
    exec(  # noqa: S102
        "def leve():\n    garde = 'valeur de l appelant'\n    raise ValueError(garde)\n",
        anonyme,
    )
    paquet = {"__name__": "sophia.banc_nom", "leve": anonyme["leve"]}
    exec("def appelle():\n    tenu = 'local du paquet'\n    leve()\n", paquet)  # noqa: S102
    try:
        paquet["appelle"]()
    except ValueError as e:
        erreur = e
    lc._vider_cadres(erreur)
    assert _cadre_nomme(erreur, "leve").f_locals.get("garde") == "valeur de l appelant"
    assert dict(_cadre_nomme(erreur, "appelle").f_locals) == {}


# -- SL4b2b (A) : le classement suit l'enveloppe, pas le code de sortie -----------------


def test_sl4b2b_rc_1_est_classe_par_l_enveloppe_pas_par_moteur_code(monde):
    # B3 : succes annonce, is_error vrai, terminal_reason api_error.
    nom, prep, repere = _b2(monde, preuve=False)
    stdout = _enveloppe_b2(is_error=True, terminal_reason="api_error")
    refus = _refus_b2(
        prep,
        nom,
        _resultat_b2(repere, stdout, code=1),
        Code.ENVELOPPE,
        CodeEnveloppe.SOUS_TYPE,
    )
    assert lc.classer_refus(refus) == "systemique"


_T1 = {
    "subtype": "error_max_turns",
    "is_error": True,
    "terminal_reason": "max_turns",
    "structured_output": None,
}


def test_sl4b2b_rc_1_t1_sans_ligne_du_crochet_est_preuve_absente(monde):
    # t1 sur un journal sans ligne PreToolUse de la session : le crochet n'a rien
    # vu, ce n'est plus le document (C1/C4) mais PREUVE_ABSENTE, detail = l'enveloppe.
    nom, prep, repere = _b2(monde, preuve=False)
    refus = _refus_b2(
        prep,
        nom,
        _resultat_b2(repere, _enveloppe_b2(**_T1), code=1),
        Code.PREUVE_ABSENTE,
        CodeEnveloppe.TOURS_EPUISES,
    )
    assert lc.classer_refus(refus) == "systemique"


def test_sl4b2b_rc_1_t1_avec_un_read_permis_sans_sortie_est_l_enveloppe(monde):
    # t1, crochet sain (Read permis du document attendu, pas de StructuredOutput) :
    # le modele a epuise ses tours, DOCUMENT.
    nom, prep, repere = _b2(monde, preuve=False)
    _ecrire_journal(monde, _lignes_de_preuve(monde, nom)[:1])
    refus = _refus_b2(
        prep,
        nom,
        _resultat_b2(repere, _enveloppe_b2(**_T1), code=1),
        Code.ENVELOPPE,
        CodeEnveloppe.TOURS_EPUISES,
    )
    assert lc.classer_refus(refus) == "document"


# --- SL4b2d : P6/V5, retour arriere du rangement ; lecture et lieux du vidage -------
# Contrat : registre sophia-sl4b2.md, « # SL4b2d Vidage » (V1, V5) : un refus de la
# publication apres le rangement retire les references de CET essai et rien
# d'autre ; ce qui ne se retire pas remonte en `non_retires` jusqu'au Rapport.


def _texte_etranger(monde) -> str:
    """Une reference d'un autre essai, deja au magasin : jamais touchee."""
    reference = mg.nouvelle_reference()
    fd = os.open(monde.magasin / reference, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    os.write(fd, b"texte d'un autre essai")
    os.close(fd)
    return reference


def _course_apres_rangement(monde, monkeypatch, nom, course, panne=None):
    """`ranger_sortie` reel, puis la course qui fait refuser la publication, puis la
    panne de retrait ; rend la liste des references rangees par cet appel (lue au
    magasin, pas dans le code)."""
    reel = lc.ranger_sortie
    rangees: list[str] = []

    def ranger_puis_course(*a, **kw):
        avant = set(os.listdir(monde.magasin))
        sortie = reel(*a, **kw)
        rangees.extend(sorted(set(os.listdir(monde.magasin)) - avant))
        assert rangees
        if course == "presente":
            (monde.sorties / _publie_attendu(nom)).write_bytes(b'{"autre":1}')
        else:
            monde.chmod_temporaire(monde.sorties, 0o750)
        if panne == "0500":
            monde.chmod_temporaire(monde.magasin, 0o500)
        elif panne == "unlink":
            vrai = os.unlink
            visee = rangees[0]

            def unlink(chemin, *x, **k):
                if chemin == visee:
                    raise OSError(errno.EIO, "retrait simule")
                return vrai(chemin, *x, **k)

            monkeypatch.setattr(os, "unlink", unlink)
        elif panne == "fsync":
            vrai_fsync = os.fsync
            magasin = os.lstat(monde.magasin)

            def fsync(descripteur):
                if os.path.samestat(os.fstat(descripteur), magasin):
                    raise OSError(errno.EIO, "fsync simule")
                return vrai_fsync(descripteur)

            monkeypatch.setattr(os, "fsync", fsync)
        return sortie

    monkeypatch.setattr(lc, "ranger_sortie", ranger_puis_course)
    return rangees


@pytest.mark.parametrize(
    ("course", "code", "detail"),
    [
        ("presente", Code.SORTIE_PRESENTE, CodePublication.PRESENTE),
        ("sorties-ouvertes", Code.SORTIES, CodePublication.SORTIES),
    ],
)
def test_sl4b2d_refus_de_publication_retire_les_textes_de_cet_essai_seulement(
    monde, monkeypatch, course, code, detail
):
    nom, prep, repere = _b2(monde)
    etranger = _texte_etranger(monde)
    rangees = _course_apres_rangement(monde, monkeypatch, nom, course)
    refus = _refus_b2(prep, nom, _resultat_b2(repere), code, detail)
    assert refus.non_retires == ()
    assert os.listdir(monde.magasin) == [etranger]
    assert rangees


@pytest.mark.parametrize(
    ("panne", "restent"),
    [("0500", "toutes"), ("unlink", "premiere"), ("fsync", "toutes")],
)
def test_sl4b2d_retrait_en_echec_designe_les_non_retires(
    monde, monkeypatch, panne, restent
):
    nom, prep, repere = _b2(monde)
    etranger = _texte_etranger(monde)
    rangees = _course_apres_rangement(monde, monkeypatch, nom, "presente", panne)
    refus = _refus_b2(
        prep, nom, _resultat_b2(repere), Code.SORTIE_PRESENTE, CodePublication.PRESENTE
    )
    attendues = set(rangees) if restent == "toutes" else {rangees[0]}
    assert set(refus.non_retires) == attendues
    assert len(refus.non_retires) == len(attendues)
    presents = set(os.listdir(monde.magasin))
    assert etranger in presents
    if panne != "fsync":
        assert presents == {etranger, *attendues}
    assert refus.args == (Code.SORTIE_PRESENTE,)


def _quarantaine_du_vidage(monde) -> Path:
    quarantaine = monde.racine / "quarantaine"
    quarantaine.mkdir(mode=0o700)
    (quarantaine / "essais").mkdir(mode=0o700)
    return quarantaine


def test_sl4b2d_lieux_du_vidage_nomment_les_arguments_de_vider(monde):
    from sophia import vidage

    monde.magasin.mkdir(mode=0o700)
    monde.sorties.mkdir(mode=0o700)
    prep = monde.preparer()
    lieux = lc.lieux_du_vidage(prep)
    parametres = inspect.signature(vidage.vider).parameters
    nommes = {
        n for n, p in parametres.items() if p.kind is inspect.Parameter.KEYWORD_ONLY
    }
    assert set(lieux) == nommes - {"quarantaine", "lire", "maintenant"}
    attendus = {
        "lecteur": monde.lecteur,
        "execution": monde.execution,
        "magasin": monde.magasin,
        "sorties": monde.sorties,
        "journal": monde.journal,
        "config": monde.config,
        "depot": monde.depot,
        "home": monde.home,
    }
    assert {k: Path(v).resolve() for k, v in lieux.items()} == {
        k: v.resolve() for k, v in attendus.items()
    }
    lus = []
    rapport = vidage.vider(
        prep.verrou,
        quarantaine=_quarantaine_du_vidage(monde),
        lire=lus.append,
        **lieux,
    )
    assert rapport == vidage.Rapport()
    assert lus == []


def test_sl4b2d_non_retires_remontent_jusqu_au_rapport_du_vidage(monde, monkeypatch):
    """De bout en bout : lieux et lecture fabriques par l'adaptateur, le -p remplace
    par son resultat ; le refus de publication et le retrait en echec arrivent au
    Rapport, nominatifs."""
    from sophia import vidage
    from sophia.essais import Issue

    nom, prep, repere = _b2(monde)
    rangees = _course_apres_rangement(monde, monkeypatch, nom, "presente", "0500")
    monkeypatch.setattr(lc, "lancer_lecteur", lambda p, n, **kw: _resultat_b2(repere))
    lire = lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul)
    rapport = vidage.vider(
        prep.verrou,
        quarantaine=_quarantaine_du_vidage(monde),
        lire=lire,
        **lc.lieux_du_vidage(prep),
    )
    assert rapport.deja_faits == (nom,)
    assert rapport.arret is None
    assert sorted(rapport.non_retires) == sorted((nom, r) for r in rangees)
    assert Issue.DEJA_FAIT is lc.classer_refus(
        lc.LectureRefusee(Code.SORTIE_PRESENTE, CodePublication.PRESENTE)
    )


def _echouee(lire, nom):
    from sophia.vidage import LectureEchouee

    with pytest.raises(LectureEchouee) as info:
        lire(nom)
    echec = info.value
    assert echec.__cause__ is None
    assert echec.__context__ is None
    return echec


def test_sl4b2d_lecture_pour_vidage_succes_rend_le_nom_publie(monde, monkeypatch):
    nom, prep, repere = _b2(monde)
    monkeypatch.setattr(lc, "lancer_lecteur", lambda p, n, **kw: _resultat_b2(repere))
    lire = lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul)
    publie = lire(nom)
    assert publie == _publie_attendu(nom)
    assert os.listdir(monde.sorties) == [publie]


@pytest.mark.parametrize("cas", ["enveloppe", "moteur_code"])
def test_sl4b2d_lecture_pour_vidage_mappe_le_refus_d_acceptation(
    monde, monkeypatch, cas
):
    nom, prep, repere = _b2(monde)
    if cas == "enveloppe":
        resultat = _resultat_b2(repere, stdout=b"pas une enveloppe")
    else:
        resultat = _resultat_b2(repere, code=1)
    with pytest.raises(lc.LectureRefusee) as attendu:
        _accepter_b2(prep, nom, resultat)
    attendu = attendu.value
    monkeypatch.setattr(lc, "lancer_lecteur", lambda p, n, **kw: resultat)
    echec = _echouee(
        lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul), nom
    )
    assert echec.issue is lc.classer_refus(attendu)
    assert echec.verification is attendu.code
    assert echec.detail is attendu.detail
    assert echec.non_retires == ()
    assert echec.args == (echec.issue,)


def test_sl4b2d_lecture_pour_vidage_mappe_le_refus_du_lancement(monde, monkeypatch):
    nom, prep, _ = _b2(monde)
    reference = mg.nouvelle_reference()
    refus = lc.LectureRefusee(
        Code.PUBLICATION, CodePublication.ECRITURE, non_retires=(reference,)
    )

    def lancer(p, n, **kw):
        raise refus

    monkeypatch.setattr(lc, "lancer_lecteur", lancer)
    echec = _echouee(lc.lecture_pour_vidage(prep), nom)
    assert echec.issue is lc.classer_refus(refus)
    assert echec.verification is Code.PUBLICATION
    assert echec.detail is CodePublication.ECRITURE
    assert echec.non_retires == (reference,)


def test_sl4b2d_lecture_pour_vidage_laisse_passer_les_autres_exceptions(
    monde, monkeypatch
):
    nom, prep, _ = _b2(monde)
    origine = RuntimeError("panne du banc")

    def lancer(p, n, **kw):
        raise origine

    monkeypatch.setattr(lc, "lancer_lecteur", lancer)
    with pytest.raises(RuntimeError) as info:
        lc.lecture_pour_vidage(prep)(nom)
    assert info.value is origine


def test_sl4b2d_lecture_pour_vidage_un_refus_inclassable_remonte(monde, monkeypatch):
    """ENVELOPPE sans `CodeEnveloppe` : `classer_refus` leve, rien n'est invente."""
    from sophia.vidage import LectureEchouee

    nom, prep, _ = _b2(monde)

    def lancer(p, n, **kw):
        raise lc.LectureRefusee(Code.ENVELOPPE)

    monkeypatch.setattr(lc, "lancer_lecteur", lancer)
    with pytest.raises((TypeError, KeyError)) as info:
        lc.lecture_pour_vidage(prep)(nom)
    assert not isinstance(info.value, LectureEchouee)


def test_sl4b2d_lecture_pour_vidage_transmet_ses_options(monde, monkeypatch):
    nom, prep, repere = _b2(monde)
    vus = {}

    def lancer(p, n, **kw):
        vus["lancer"] = (p, n, kw)
        return _resultat_b2(repere)

    reel = lc.accepter_sortie

    def accepter(p, n, r, **kw):
        vus["accepter"] = kw
        return reel(p, n, r, **kw)

    monkeypatch.setattr(lc, "lancer_lecteur", lancer)
    monkeypatch.setattr(lc, "accepter_sortie", accepter)
    comptes = {IBAN_B2: "compte_proprio"}
    lire = lc.lecture_pour_vidage(
        prep, comptes=comptes, lire_attributs_journal=_ajout_seul, delai_s=7.5
    )
    lire(nom)
    p, n, kw = vus["lancer"]
    assert p is prep and n == nom
    assert kw["lire_attributs_journal"] is _ajout_seul and kw["delai_s"] == 7.5
    assert vus["accepter"]["lire_attributs_journal"] is _ajout_seul
    assert vus["accepter"]["comptes"] == comptes


# --- SL4b2d, passe adverse 1/3 : A1 (retrait apres un lien reussi), A2 (cadres) ------
# Contrat : registre sophia-sl4b2.md, « Contrat correctifs passe adverse 1/3 SL4b2d ».


def _refs_de(objet):
    if isinstance(objet, dict):
        for cle, valeur in objet.items():
            if cle.startswith("ref_") and isinstance(valeur, str):
                yield valeur
            else:
                yield from _refs_de(valeur)
    elif isinstance(objet, list):
        for valeur in objet:
            yield from _refs_de(valeur)


def _espion_presente(monkeypatch):
    appels = []
    vrai = lc.sortie_presente

    def espion(*a, **k):
        appels.append(a)
        return vrai(*a, **k)

    monkeypatch.setattr(lc, "sortie_presente", espion)
    return appels


def _panne_ecriture(monde, monkeypatch, nom, *, avant_lien, autre=False):
    """Refus ECRITURE. `avant_lien` : le fsync du temporaire (nlink 0) echoue, aucun
    lien de notre part (avec `autre`, la sortie d'un AUTRE est publiee juste avant) ;
    sinon le lien reussit puis le fsync du repertoire des sorties echoue. Le retrait
    des textes n'est pas en panne : un retrait tente se verrait."""
    publie = _publie_attendu(nom)
    sorties = os.lstat(monde.sorties)
    vrai_fsync = os.fsync

    def fsync(fd):
        st = os.fstat(fd)
        if avant_lien:
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 0:
                if autre:
                    fd2 = os.open(
                        monde.sorties / publie,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                        0o400,
                    )
                    os.write(fd2, b'{"autre_essai": true, "ref_x": "pas-la-notre"}')
                    os.close(fd2)
                raise OSError(errno.ENOSPC, "fsync temporaire simule")
        elif os.path.samestat(st, sorties):
            raise OSError(errno.EIO, "fsync sorties simule")
        return vrai_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    return publie


@pytest.mark.parametrize(
    ("avant_lien", "autre"),
    [(False, False), (True, False), (True, True)],
    ids=["apres-lien", "avant-lien", "avant-lien-sortie-d-un-autre"],
)
def test_sl4b2d_a1a_refus_ecriture_ne_retire_rien_et_liste_toutes_les_references(
    monde, monkeypatch, avant_lien, autre
):
    """ECRITURE est le seul code qui peut suivre un lien : aucun retrait, aucune
    relecture de `sortie_presente`, toutes les references de l'essai en `non_retires`."""
    nom, prep, repere = _b2(monde)
    avant = set(os.listdir(monde.magasin))
    appels = _espion_presente(monkeypatch)
    _panne_ecriture(monde, monkeypatch, nom, avant_lien=avant_lien, autre=autre)
    refus = _refus_b2(
        prep, nom, _resultat_b2(repere), Code.PUBLICATION, CodePublication.ECRITURE
    )
    monkeypatch.undo()
    nos_textes = set(os.listdir(monde.magasin)) - avant
    assert nos_textes
    assert set(refus.non_retires) == nos_textes
    assert len(refus.non_retires) == len(nos_textes)
    assert len(appels) == 1  # le pre-controle seul, jamais apres le refus
    # Apres-lien : le fsync seul est en panne, donc le rollback du lien reussit et la
    # sortie n'existe plus ; le contrat n'exige pas qu'elle reste, on n'y lit rien.


@pytest.mark.parametrize(
    "lien_reste", [False, True], ids=["rollback-reussi", "lien-reste"]
)
def test_sl4b2d_a1a_vidage_suivant_voit_la_sortie_et_ses_textes_existent(
    monde, monkeypatch, lien_reste
):
    """Rollback reussi : sortie absente, le document est relu au vidage suivant (les
    textes du premier essai restent, non retires). Lien reste (retrait du lien aussi
    en panne) : sortie visible, ses textes existent, le suivant ne relit rien."""
    from sophia import vidage

    nom, prep, repere = _b2(monde)
    publie = _publie_attendu(nom)
    lancements = []

    def lancer(p, n, **kw):
        lancements.append(n)
        return _resultat_b2(repere)

    monkeypatch.setattr(lc, "lancer_lecteur", lancer)
    lire = lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul)
    quarantaine = _quarantaine_du_vidage(monde)
    lieux = lc.lieux_du_vidage(prep)
    avant = set(os.listdir(monde.magasin))
    _panne_ecriture(monde, monkeypatch, nom, avant_lien=False)
    if lien_reste:
        vrai_unlink = os.unlink

        def unlink(chemin, *a, **k):
            if chemin == publie:
                raise OSError(errno.EROFS, "retrait de la sortie simule")
            return vrai_unlink(chemin, *a, **k)

        monkeypatch.setattr(os, "unlink", unlink)
    premier = vidage.vider(prep.verrou, quarantaine=quarantaine, lire=lire, **lieux)
    monkeypatch.undo()
    monkeypatch.setattr(lc, "lancer_lecteur", lancer)
    magasin = set(os.listdir(monde.magasin))
    nos_textes = magasin - avant
    assert nos_textes
    assert {r[-1] for r in premier.non_retires} == nos_textes
    assert len(lancements) == 1
    existe = (monde.sorties / publie).exists()
    assert existe is lien_reste
    second = vidage.vider(prep.verrou, quarantaine=quarantaine, lire=lire, **lieux)
    assert second.non_retires == () or not lien_reste
    if lien_reste:
        refs = set(_refs_de(json.loads((monde.sorties / publie).read_text())))
        assert refs and refs <= magasin
        assert second.deja_faits_avant == 1
        assert len(lancements) == 1
    else:
        assert second.deja_faits_avant == 0
        assert len(lancements) == 2
    assert nos_textes <= set(os.listdir(monde.magasin))


def test_sl4b2d_a1c_sortie_absente_retrait_borne_toujours_effectif(monde, monkeypatch):
    """Aucun lien : la sortie est absente, les textes de cet essai se retirent, pas
    ceux d'un autre."""
    nom, prep, repere = _b2(monde)
    etranger = _texte_etranger(monde)
    _course_apres_rangement(monde, monkeypatch, nom, "sorties-ouvertes")
    refus = _refus_b2(
        prep, nom, _resultat_b2(repere), Code.SORTIES, CodePublication.SORTIES
    )
    assert refus.non_retires == ()
    assert os.listdir(monde.magasin) == [etranger]
    assert not (monde.sorties / _publie_attendu(nom)).exists()


TEMOIN_A2 = "TEXTE-DU-DOCUMENT-TEMOIN-0xC0FFEE"


def _leve_de(lire, nom, classe):
    try:
        lire(nom)
    except classe as erreur:
        return erreur
    raise AssertionError("aucune exception")


def _verifier_cadres(erreur):
    """Aucun cadre de la chaine (hors le premier, celui de l'appelant) ne porte le
    stdout du document ni une LectureRefusee ; cause et contexte vides."""
    assert erreur.__cause__ is None
    assert erreur.__context__ is None
    tb = erreur.__traceback__.tb_next
    vus = 0
    while tb is not None:
        for cle, valeur in tb.tb_frame.f_locals.items():
            assert not isinstance(valeur, lc.LectureRefusee), (
                tb.tb_frame.f_code.co_name,
                cle,
            )
            assert TEMOIN_A2 not in repr(valeur), (tb.tb_frame.f_code.co_name, cle)
        vus += 1
        tb = tb.tb_next
    assert vus >= 1


def test_sl4b2d_a2_trace_de_lecture_echouee_ne_retient_ni_stdout_ni_refus(
    monde, monkeypatch
):
    from sophia.vidage import LectureEchouee

    nom, prep, repere = _b2(monde)
    sortie = _sortie_b2()
    sortie["inconnu"] = TEMOIN_A2
    resultat = _resultat_b2(repere, stdout=_enveloppe_b2(sortie))
    assert TEMOIN_A2.encode() in resultat.stdout
    boite = [resultat]
    del resultat, sortie
    monkeypatch.setattr(lc, "lancer_lecteur", lambda p, n, **kw: boite.pop())
    lire = lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul)
    _verifier_cadres(_leve_de(lire, nom, LectureEchouee))


def test_sl4b2d_a2_exception_hors_refus_apres_le_moteur_ne_retient_pas_stdout(
    monde, monkeypatch
):
    nom, prep, repere = _b2(monde)
    sortie = _sortie_b2()
    sortie["inconnu"] = TEMOIN_A2
    boite = [_resultat_b2(repere, stdout=_enveloppe_b2(sortie))]
    del sortie
    monkeypatch.setattr(lc, "lancer_lecteur", lambda p, n, **kw: boite.pop())

    def accepter_qui_echoue(*args, **kw):
        del args, kw  # le faux ne retient pas lui-meme le resultat
        raise RuntimeError("panne hors refus")

    monkeypatch.setattr(lc, "accepter_sortie", accepter_qui_echoue)
    lire = lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul)
    erreur = _leve_de(lire, nom, RuntimeError)
    tb = erreur.__traceback__.tb_next
    assert tb is not None
    while tb is not None:
        for cle, valeur in tb.tb_frame.f_locals.items():
            assert not isinstance(valeur, lc.ResultatMoteur), (
                tb.tb_frame.f_code.co_name,
                cle,
            )
            assert TEMOIN_A2 not in repr(valeur), (tb.tb_frame.f_code.co_name, cle)
        tb = tb.tb_next


@pytest.mark.parametrize("classe", [KeyboardInterrupt, SystemExit])
def test_sl4b2d_b3_classer_refus_interrompu_ne_retient_ni_resultat_ni_stdout(
    monde, monkeypatch, classe
):
    """Une BaseException levee pendant `classer_refus` : le `ResultatMoteur` et le
    stdout du document sont deja deliés dans tous les cadres de la trace (et de son
    contexte). `refus` peut subsister : on n'en dit rien."""
    nom, prep, repere = _b2(monde)
    sortie = _sortie_b2()
    sortie["inconnu"] = TEMOIN_A2
    boite = [_resultat_b2(repere, stdout=_enveloppe_b2(sortie))]
    del sortie
    monkeypatch.setattr(lc, "lancer_lecteur", lambda p, n, **kw: boite.pop())

    def classer(refus):
        del refus
        raise classe

    monkeypatch.setattr(lc, "classer_refus", classer)
    lire = lc.lecture_pour_vidage(prep, lire_attributs_journal=_ajout_seul)
    erreur = _leve_de(lire, nom, classe)
    chaine, vues = [], 0
    courante = erreur
    while courante is not None and courante not in chaine:
        chaine.append(courante)
        courante = courante.__context__ or courante.__cause__
    for exc in chaine:
        tb = exc.__traceback__
        while tb is not None:
            for cle, valeur in tb.tb_frame.f_locals.items():
                assert not isinstance(valeur, lc.ResultatMoteur), (
                    tb.tb_frame.f_code.co_name,
                    cle,
                )
                assert TEMOIN_A2 not in repr(valeur), (tb.tb_frame.f_code.co_name, cle)
            vues += 1
            tb = tb.tb_next
    assert vues >= 1


# --- SL4b2e : preparer_lecteur et l'attente du verrou (banc 9) ----------------------
# Contrat : registre sophia-sl4b2.md, « Cadrage SL4b2e ... — contrat », banc 9 : un
# verrou encore tenu a l'echeance est VERROU_TENU (occupe), un verrou inutilisable
# VERROU (panne) ; meme issue SYSTEMIQUE. Le detenteur est un vrai processus.

TENIR_LE_LECTEUR = """
import sys, time
from pathlib import Path
from sophia.lanceur import prendre_verrou
fd = prendre_verrou(Path(sys.argv[1]))
print("tenu", flush=True)
duree = float(sys.argv[2])
if duree < 0:
    sys.stdin.read()
else:
    time.sleep(duree)
"""


@contextlib.contextmanager
def _detenteur(repertoire: Path, duree: float = -1.0):
    """Un autre processus tient le verrou de `repertoire` : jusqu'a la fin du bloc
    (`duree` < 0), ou `duree` secondes puis sort."""
    import subprocess

    proc = subprocess.Popen(
        [sys.executable, "-c", TENIR_LE_LECTEUR, str(repertoire), str(duree)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert proc.stdout.readline() == b"tenu\n"
        yield proc
    finally:
        proc.kill()
        proc.wait(DELAI_LONG)
        proc.stdin.close()
        proc.stdout.close()


def _libre(repertoire: Path) -> bool:
    fd = os.open(repertoire / lanceur.FICHIER_VERROU, os.O_RDONLY)
    try:
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    finally:
        os.close(fd)


def test_sl4b2e_9_verrou_tenu_jusqu_a_l_echeance_est_verrou_tenu(monde):
    with _detenteur(monde.lecteur):
        gc.collect()  # voir le commentaire de tete
        avant = set(os.listdir("/proc/self/fd"))
        debut = time.monotonic()
        with pytest.raises(lc.LectureRefusee) as refus:
            monde.preparer(attente=0.2)
        assert time.monotonic() - debut >= 0.2
        assert refus.value.code == Code.VERROU_TENU
        assert set(os.listdir("/proc/self/fd")) == avant
    assert monde.appels() == []
    from sophia.essais import Issue

    assert lc.classer_refus(refus.value) is Issue.SYSTEMIQUE


def test_sl4b2e_9_l_attente_est_transmise_un_detenteur_qui_sort_laisse_preparer(monde):
    with _detenteur(monde.lecteur, duree=0.3):
        prep = monde.preparer(attente=5.0)
    assert not _libre(monde.lecteur)
    os.close(prep.verrou)
    assert _libre(monde.lecteur)


@pytest.mark.parametrize("forme", ["non_vide", "lien", "flock_eio"])
def test_sl4b2e_9_verrou_inutilisable_est_verrou_pas_verrou_tenu(
    monde, monkeypatch, forme
):
    import fcntl

    fichier = monde.lecteur / lanceur.FICHIER_VERROU
    if forme == "non_vide":
        fichier.write_bytes(b"pas vide")
    elif forme == "lien":
        fichier.symlink_to(monde.racine / "ailleurs")
    else:
        reel = fcntl.flock

        def flock(fd, operation):
            if os.readlink(f"/proc/self/fd/{fd}") == str(fichier.resolve()):
                raise OSError(errno.EIO, "panne du banc")
            return reel(fd, operation)

        monkeypatch.setattr(fcntl, "flock", flock)
    gc.collect()  # voir le commentaire de tete
    avant = set(os.listdir("/proc/self/fd"))
    debut = time.monotonic()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(attente=5.0)
    # Refus immediat : bien en deca de l'attente donnee.
    assert time.monotonic() - debut < 2.5
    assert refus.value.code == Code.VERROU
    assert set(os.listdir("/proc/self/fd")) == avant


@pytest.mark.parametrize("attente", [-1.0, float("nan"), float("inf"), "5", None])
def test_sl4b2e_9_attente_invalide_refusee_sans_creer_le_verrou(monde, attente):
    with pytest.raises((TypeError, ValueError, lc.LectureRefusee)):
        monde.preparer(attente=attente)
    assert not (monde.lecteur / lanceur.FICHIER_VERROU).exists()
    assert monde.appels() == []


def test_sl4b2e_9_verrou_tenu_est_systemique_dans_la_table():
    from sophia.essais import Issue

    assert lc.classer_refus(lc.LectureRefusee(Code.VERROU_TENU)) is Issue.SYSTEMIQUE
    assert Code.VERROU_TENU is not Code.VERROU


# --- SL5b2 R5 : `$` refuse a l'admission du Lecteur ; filet autour du rendu ------


def _arbre_lecteur(racine):
    vu = {}
    for base, dirs, fichiers in os.walk(racine):
        for n in dirs + fichiers:
            p = os.path.join(base, n)
            s = os.lstat(p)
            vu[p] = (s.st_mode, s.st_size, s.st_mtime_ns, s.st_ino)
    return vu


def _chemin_a_dollar(monde, champ, nom):
    """Un chemin de plus que le monde pose deja, rendu admissible hors son `$`."""
    d = monde.srv / nom
    d.mkdir(mode=0o700)
    if champ == "journal":
        fd = os.open(d / "journal.jsonl", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    if champ == "repertoire_lecteur":
        (d / "boite_entree").mkdir(mode=0o700)
    return d


OPTION_DU_CHAMP = {
    "journal": "--journal",
    "execution": "--repertoire-execution",
    "repertoire_lecteur": "--repertoire-lecteur",
    "sorties": "--sorties",
}
CHAMPS_LECTEUR = ["journal", "execution", "repertoire_lecteur", "sorties"]


@pytest.mark.parametrize("champ", CHAMPS_LECTEUR)
def test_sl5b2_r5_temoin_le_chemin_sans_dollar_est_admis(monde, champ):
    monde.magasin.mkdir(mode=0o700)
    monde.sorties.mkdir(mode=0o700)
    d = _chemin_a_dollar(monde, champ, "sans_dollar")
    prep = monde.preparer(**{champ: d})
    os.close(prep.verrou)


@pytest.mark.parametrize("champ", CHAMPS_LECTEUR)
@pytest.mark.parametrize("nom", ["a$b", "${CLAUDE_PROJECT_DIR}"])
def test_sl5b2_r5_un_dollar_dans_un_chemin_du_lecteur_est_refuse_a_l_admission(
    monde, champ, nom
):
    monde.magasin.mkdir(mode=0o700)
    monde.sorties.mkdir(mode=0o700)
    d = _chemin_a_dollar(monde, champ, "dollar" + nom)
    avant = _arbre_lecteur(monde.racine)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(**{champ: d})
    option = OPTION_DU_CHAMP[champ]
    assert refus.value.code is Code.CHEMINS
    cause = refus.value.__cause__
    assert cause is not None
    assert option in str(cause)
    for texte in (str(refus.value), str(cause)):
        assert "dollar" + nom not in texte
        assert str(d) not in texte
    assert _arbre_lecteur(monde.racine) == avant


@pytest.mark.parametrize(
    "erreur",
    [
        lambda: DefinitionInvalide("un chemin refuse par le rendu"),
        lambda: UnicodeEncodeError("utf-8", "\udcff", 0, 1, "surrogate"),
    ],
    ids=["DefinitionInvalide", "UnicodeEncodeError"],
)
def test_sl5b2_r5_filet_un_rendu_qui_leve_une_valueerror_est_refuse_profil(
    monde, monkeypatch, erreur
):
    nom = monde.deposer()
    prep = monde.preparer()

    def casse(*a, **k):
        raise erreur()

    monkeypatch.setattr(lc, "rendre_profil", casse)
    exiger_refus(monde, prep, nom, Code.PROFIL, profil_intact=False)
    assert monde.versions_lues() == []
    assert monde.lances() == []


def test_sl5b2_r5_vider_rend_un_rapport_et_non_une_exception_sur_un_rendu_refuse(
    monde, monkeypatch
):
    from sophia import vidage
    from sophia.essais import Issue

    nom, prep, _ = _b2(monde)

    def casse(*a, **k):
        raise DefinitionInvalide("un chemin refuse par le rendu")

    monkeypatch.setattr(lc, "rendre_profil", casse)
    # Journal vu protege (lire_attributs, Path -> int) : le refus atteint le rendu.
    lire = lc.lecture_pour_vidage(
        prep,
        lire_attributs_journal=_ajout_seul,
        lire_attributs=lambda fichier: FS_APPEND_FL,
        parent_modifiable=lambda parent: False,
        managed=monde.managed,
        delai_s=DELAI_LONG,
    )
    rapport = vidage.vider(
        prep.verrou,
        quarantaine=_quarantaine_du_vidage(monde),
        lire=lire,
        **lc.lieux_du_vidage(prep),
    )
    assert rapport.arret is not None
    assert rapport.arret[:3] == (nom, Issue.SYSTEMIQUE, Code.PROFIL)


def test_sl5b2_s2_un_interpreteur_a_dollar_est_refuse_profil_sans_moteur(
    monde, monkeypatch
):
    valeur = "/opt/dollar$bin/python"
    nom = monde.deposer()
    monde.magasin.mkdir(mode=0o700)
    monde.sorties.mkdir(mode=0o700)
    monkeypatch.setattr(sys, "executable", valeur)
    prep = monde.preparer()
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.lancer(prep, nom)
    assert refus.value.code is Code.PROFIL
    cause = refus.value.__cause__
    assert isinstance(cause, LancementRefuse)
    assert not isinstance(cause, DefinitionInvalide)
    assert "interpreteur" in str(cause)
    for texte in (str(refus.value), str(cause)):
        assert valeur not in texte
        assert "dollar$bin" not in texte
    assert monde.versions_lues() == []
    assert monde.lances() == []


# --- V0-3d1 : `_lancer` partage avec le resumeur (registre sophia-v0-3, CONTRAT
# OBSERVABLE V0-3d1) : stdin /dev/null par defaut, aucun verrou herite si None. -----

_SONDE_LANCER = r"""
import json, os, sys
fds = {}
for n in os.listdir("/proc/self/fd"):
    try:
        fds[n] = os.readlink("/proc/self/fd/" + n)
    except OSError:
        pass
sys.stdout.write(json.dumps({"fds": fds, "stdin": os.read(0, 64).decode("latin-1")}))
"""


def _lancer_sonde(tmp_path, **k):
    argv = (sys.executable, "-I", "-c", _SONDE_LANCER)
    sortie = lc._lancer(
        argv, {"PATH": "/usr/bin"}, tmp_path, delai_s=DELAI_LONG, sortie_max=2**16, **k
    )
    assert type(sortie) is tuple and len(sortie) == 4
    stdout, code, _, tronque = sortie
    assert code == 0 and tronque is False
    return json.loads(stdout)


def test_lancer_sans_entree_donne_dev_null_et_sans_verrou_rien_au_dela_de_0_a_2(
    tmp_path,
):
    vu = _lancer_sonde(tmp_path, verrou=None)
    assert vu["fds"]["0"] == os.devnull
    assert vu["stdin"] == ""
    assert set(vu["fds"]) == {"0", "1", "2"}


def test_lancer_avec_entree_la_donne_en_stdin(tmp_path):
    fd = os.memfd_create("sonde", os.MFD_CLOEXEC)
    try:
        os.write(fd, b"bonjour")
        os.lseek(fd, 0, os.SEEK_SET)
        vu = _lancer_sonde(tmp_path, verrou=None, entree=fd)
    finally:
        os.close(fd)
    assert vu["fds"]["0"].startswith("/memfd:sonde")
    assert vu["stdin"] == "bonjour"
    assert set(vu["fds"]) == {"0", "1", "2"}


def test_lancer_avec_verrou_le_transmet_seul(tmp_path):
    verrou = tmp_path / "verrou"
    fd = os.open(verrou, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        vu = _lancer_sonde(tmp_path, verrou=fd)
    finally:
        os.close(fd)
    assert vu["fds"]["0"] == os.devnull
    autres = set(vu["fds"]) - {"0", "1", "2"}
    assert len(autres) == 1
    assert vu["fds"][autres.pop()] == str(verrou)


# ---------------------------------------------------------------------------------
# Frontiere UTF-8 transmise au moteur (lot « restes V0-3e2 », bancs boite noire 1, 2, 5, 7)
# ---------------------------------------------------------------------------------


def test_le_code_encodage_existe_et_est_systemique():
    """`classer_refus` ne leve pas `KeyError` : un refus de frontiere est une panne du
    poste, pas un defaut du document (il se rejouerait a l'identique sur le suivant)."""
    assert Code.ENCODAGE.value == "encodage"
    assert lc.classer_refus(lc.LectureRefusee(Code.ENCODAGE)) == "systemique"


@pytest.mark.parametrize(
    "base_extra",
    [{"LC_TIME": "fr_BE"}, {"HOME": "/h\udcff"}, {"LANG": "fr_BE"}],
    ids=["locale-sans-utf8", "home-octet-invalide", "lang-sans-utf8"],
)
def test_une_valeur_non_utf8_transmise_au_moteur_est_refusee_sans_verrou_ni_moteur(
    monde, base_extra
):
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(base={**monde.base, **base_extra})
    assert refus.value.code == Code.ENCODAGE
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))
    assert monde.appels() == []


@pytest.mark.parametrize("locale", ["C", "POSIX", "", "fr_BE.UTF-8", "fr_BE.utf8"])
def test_les_locales_utf8_ou_neutres_ne_sont_pas_refusees(monde, locale):
    prep = monde.preparer(base={**monde.base, "LC_ALL": locale})
    assert prep is not None


def _fichiers(racine: Path) -> set[Path]:
    return set(racine.rglob("*"))


def test_un_interpreteur_non_utf8_est_encodage_avant_verrou_ni_moteur_ni_essai(
    monde, monkeypatch
):
    """H1-1 : `sys.executable` entre dans le profil de chaque document (crochet) ;
    non UTF-8, il se refuse a la preparation, pas sous verrou en `profil`."""
    monde.deposer()
    avant = _fichiers(monde.racine)
    monkeypatch.setattr(sys, "executable", "/opt/venv\udcff/bin/python")
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    assert refus.value.code == Code.ENCODAGE
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))
    assert monde.appels() == []  # ni --version ni -p
    assert _fichiers(monde.racine) == avant  # aucun compteur d'essai ecrit


def test_un_interpreteur_utf8_accentue_est_accepte(monde, monkeypatch):
    monkeypatch.setattr(sys, "executable", "/opt/venv-\u00e9/bin/python")
    assert monde.preparer() is not None


def test_un_config_dir_non_utf8_au_lecteur_est_refuse_chemins(monde):
    config = monde.srv / "conf\udcff"
    config.mkdir(mode=0o700)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(config=config)
    assert refus.value.code == Code.CHEMINS
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))


# --- SF2 (lot Residus, contrat R-b) : le refus `ENCODAGE` porte son detail ferme ------
# `lanceur.DetailEncodage` : ce qui ne s'encode pas, jamais la valeur ni le nom de la
# variable. Membres atteignables au Lecteur : nom, valeur, locale, moteur,
# interpreteur (le repertoire passe `_CHEMIN_ADMIS` avant, le config dir est
# `CHEMINS`, l'argv du `-p` n'est pas transmis a la frontiere).

D = lanceur.DetailEncodage


def _moteur_au_chemin_reel_non_utf8(monde) -> Path:
    """Un PATH valide dont `claude` mene, par lien, a un moteur au nom non UTF-8."""
    outils = monde.racine / "outils_lien"
    outils.mkdir()
    vrai = monde.versions / "m\udcffoteur"
    vrai.write_bytes(monde.moteur_versionne.read_bytes())
    vrai.chmod(0o755)
    (outils / "claude").symlink_to(vrai)
    return outils


def _exiger_encodage(refus, detail, *interdits):
    assert refus.code == Code.ENCODAGE
    assert refus.detail is detail
    assert str(refus) == "encodage"
    # Chainage inchange : la cause est le refus de la frontiere, de meme detail.
    assert isinstance(refus.__cause__, lanceur.EncodageRefuse)
    assert refus.__cause__.detail is detail
    texte = str(refus) + repr(refus) + repr(refus.detail)
    for interdit in ("\udcff", "udcff", *interdits):
        assert interdit not in texte


@pytest.mark.parametrize(
    ("extra", "detail", "interdits"),
    [
        ({"LC_TIME": "fr_BE"}, D.LOCALE, ("LC_TIME", "fr_BE")),
        ({"LANG": "fr_BE.ISO-8859-1"}, D.LOCALE, ("LANG", "8859")),
        ({"HOME": "/h\udcff"}, D.VALEUR, ("HOME", "/h")),
        ({"LC_\udcff": "fr"}, D.NOM, ("LC_",)),
    ],
    ids=["locale", "lang", "valeur", "nom"],
)
def test_sf2_lecteur_encodage_porte_le_detail_de_l_environnement_avant_verrou(
    monde, extra, detail, interdits
):
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(base={**monde.base, **extra})
    _exiger_encodage(refus.value, detail, *interdits)
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))
    assert monde.appels() == []


def test_sf2_lecteur_moteur_au_chemin_reel_non_utf8_est_encodage_moteur(monde):
    outils = _moteur_au_chemin_reel_non_utf8(monde)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(base={**monde.base, "PATH": str(outils)})
    _exiger_encodage(refus.value, D.MOTEUR, "outils_lien", "m\udcff")
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))
    assert monde.appels() == []


def test_sf2_lecteur_interpreteur_non_utf8_est_encodage_interpreteur(
    monde, monkeypatch
):
    monkeypatch.setattr(sys, "executable", "/opt/venv\udcff/bin/python")
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    _exiger_encodage(refus.value, D.INTERPRETEUR, "venv")
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))
    assert monde.appels() == []


@pytest.mark.parametrize(
    ("extra", "interpreteur", "detail"),
    [
        # Pour une meme variable : son nom avant sa valeur, sa valeur avant sa
        # locale. L'ordre entre variables differentes n'est pas au contrat.
        ({"LC_\udcff": "/h\udcff"}, False, D.NOM),
        ({"LC_TIME": "fr_BE\udcff"}, False, D.VALEUR),
        # L'environnement passe avant l'interpreteur (jugé apres la frontiere).
        ({"HOME": "/h\udcff"}, True, D.VALEUR),
        ({"PATH": None}, True, D.MOTEUR),
    ],
    ids=[
        "nom-avant-valeur",
        "valeur-avant-locale",
        "env-avant-interp",
        "moteur-avant-interp",
    ],
)
def test_sf2_lecteur_le_premier_element_refuse_decide_seul(
    monde, monkeypatch, extra, interpreteur, detail
):
    base = {**monde.base, **extra}
    if base["PATH"] is None:
        base["PATH"] = str(_moteur_au_chemin_reel_non_utf8(monde))
    if interpreteur:
        monkeypatch.setattr(sys, "executable", "/opt/venv\udcff/bin/python")
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(base=base)
    assert refus.value.code == Code.ENCODAGE
    assert refus.value.detail is detail


def test_sf2_lecteur_les_autres_refus_de_preparation_gardent_detail_none(monde):
    config = monde.srv / "conf\udcff"
    config.mkdir(mode=0o700)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer(config=config)
    assert refus.value.code == Code.CHEMINS
    assert refus.value.detail is None


# --- RN-6/EF-5 (lot Residus) : tout `LancementRefuse` de la frontiere est `ENCODAGE` --


def test_ef5_lecteur_un_refus_de_frontiere_non_encodage_est_encodage_sans_detail(
    monde, monkeypatch
):
    refus_frontiere = lanceur.LancementRefuse("autre refus de la frontiere")
    assert not isinstance(refus_frontiere, lanceur.EncodageRefuse)

    def refuse(*_args, **_kw):
        raise refus_frontiere

    monkeypatch.setattr(lc, "_exiger_transmis_utf8", refuse)
    with pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    assert refus.value.code == Code.ENCODAGE
    assert refus.value.detail is None
    assert str(refus.value) == "encodage"
    assert refus.value.__cause__ is refus_frontiere
    assert not list(monde.racine.rglob(lanceur.FICHIER_VERROU))
    assert monde.appels() == []


# --- U1, « toujours reparer » : un settings.json au contenu different -----------------
#
# `preparer_lecteur` l'accepte sans ecrire ; `lancer_lecteur` garde l'ancien a cote et
# remet le canonique, muet, avant sa comparaison octet pour octet et donc avant
# `--version` et `-p`. La copie elle-meme (rotation, bornes, arret brutal) est eprouvee
# dans `test_lanceur.py` (`test_u1_ecart_*`).

_U1_CANONIQUE = rendre_settings_utilisateur().encode()
_U1_ECARTS = {
    "theme": b'{"theme": "dark"}',
    "hooks": b'{"hooks": {"Stop": []}}',
    "env": b'{"env": {"A": "b"}}',
    "meme_longueur": _U1_CANONIQUE.replace(b"false", b" true", 1),
    "un_octet_de_plus": _U1_CANONIQUE + b"\n",
    "invalide": b'{"theme": ',
    "vide": b"",
    "non_utf8": b"\xff\xfe\x00",
    "tres_imbrique": b"[" * 200_000,
    "tres_gros": _U1_CANONIQUE + b" " * (17 * 2**20),
}


def _u1_confiance(monde, repertoire: Path | None = None, valeur=True):
    """La confiance que la remise exige (H3-2), celle de `execution` par defaut. Hors
    de la fixture `monde` : sans ecart, le Lecteur s'en passe (D2)."""
    cle = str((repertoire or monde.execution).resolve())
    (monde.config / ".claude.json").write_text(
        json.dumps({"projects": {cle: {"hasTrustDialogAccepted": valeur}}})
    )


def _u1_poser(
    monde, contenu: bytes = _U1_ECARTS["hooks"], mode=0o600, *, confiance=True
) -> Path:
    if confiance:
        _u1_confiance(monde)
    fichier = monde.config / "settings.json"
    fichier.write_bytes(contenu)
    fichier.chmod(mode)
    return fichier


def _u1_etat(chemin: Path) -> tuple:
    """Sans lire le contenu : le `ctime` trahit toute ecriture et tout `chmod`."""
    e = os.lstat(chemin)
    return (e.st_mode, e.st_nlink, e.st_ino, e.st_size, e.st_ctime_ns)


def _u1_etats(monde) -> dict[str, tuple]:
    """Le config dir : un fichier cree, meme retire ensuite, change le repertoire."""
    return {p.name: _u1_etat(p) for p in (monde.config, *monde.config.iterdir())}


def _u1_copies(monde) -> dict[str, bytes]:
    prefixe = "sophia-reglages-ecartes."
    return {
        p.name.removeprefix(prefixe): p.read_bytes()
        for p in monde.config.iterdir()
        if p.name.startswith(prefixe)
    }


def _u1_exiger_remis(monde):
    fichier = monde.config / "settings.json"
    assert fichier.read_bytes() == _U1_CANONIQUE
    e = os.lstat(fichier)
    assert stat.S_ISREG(e.st_mode)
    assert (stat.S_IMODE(e.st_mode), e.st_nlink) == (0o600, 1)


def _u1_autour_du_remplacement(monkeypatch, fichier: Path, avant=None, apres=None):
    reel = os.replace

    def replace(source, cible, *a, **kw):
        vise = Path(os.fspath(cible)) == fichier
        if vise and avant is not None:
            avant()
        rendu = reel(source, cible, *a, **kw)
        if vise and apres is not None:
            apres()
        return rendu

    monkeypatch.setattr(os, "replace", replace)


def _u1_tenir(config: Path) -> int:
    fd = os.open(config, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _u1_exiger_refus(monde, prep, nom, code):
    """Refus avant `--version` comme avant `-p`, profil et verrou inchanges."""
    appels = monde.appels()
    exiger_refus(monde, prep, nom, code)
    assert monde.appels() == appels
    os.close(_u1_tenir(monde.config))  # le verrou du config dir est rendu


@pytest.mark.parametrize("cas", _U1_ECARTS)
def test_u1_ecart_lecteur_garde_et_remet_tout_contenu_avant_le_moteur(
    monde, capfd, cas
):
    contenu = _U1_ECARTS[cas]
    assert contenu != _U1_CANONIQUE
    _u1_poser(monde, contenu)
    avant = _u1_etats(monde)
    prep = monde.preparer()
    assert _u1_etats(monde) == avant  # la preparation n'ecrit rien ici
    vus = []

    def version(*a, **kw):
        vus.append((monde.config / "settings.json").read_bytes())
        return lanceur.lire_version_moteur(*a, **kw)

    monde.lancer(prep, monde.deposer(), version_moteur=version)
    assert vus == [_U1_CANONIQUE]
    assert len(monde.lances()) == 1
    _u1_exiger_remis(monde)
    assert _u1_copies(monde) == {"1": contenu[: 2**20]}
    copie = os.lstat(monde.config / "sophia-reglages-ecartes.1")
    assert stat.S_IMODE(copie.st_mode) == 0o600
    assert tuple(capfd.readouterr()) == ("", "")


def test_u1_ecart_lecteur_remet_a_chaque_document_sous_le_verrou(monde, monkeypatch):
    fichier = _u1_poser(monde, b"premier")
    prep = monde.preparer()
    tenus = []

    def sonder():
        try:
            os.close(_u1_tenir(monde.config))
        except BlockingIOError:
            tenus.append((True, verrou_tenu(monde)))
        else:
            tenus.append((False, verrou_tenu(monde)))

    _u1_autour_du_remplacement(monkeypatch, fichier, avant=sonder)
    monde.lancer(prep, monde.deposer(b"document 1"))
    _u1_poser(monde, b"second")  # une session de Sophia a choisi entre deux documents
    monde.lancer(prep, monde.deposer(b"document 2"))
    monde.lancer(prep, monde.deposer(b"document 3"))  # rien a remettre
    assert tenus == [(True, True)] * 2
    assert len(monde.lances()) == 3
    _u1_exiger_remis(monde)
    assert _u1_copies(monde) == {"1": b"second", "2": b"premier"}


@pytest.mark.parametrize("forme", ["0644", "0400", "deux_noms"])
def test_u1_ecart_lecteur_ni_le_mode_ni_un_second_nom_ne_comptent(monde, forme):
    mode = 0o644 if forme == "deux_noms" else int(forme, 8)
    fichier = _u1_poser(monde, mode=mode)
    autre = monde.racine / "second_nom"
    if forme == "deux_noms":
        os.link(fichier, autre)
    prep = monde.preparer()
    monde.lancer(prep, monde.deposer())
    assert len(monde.lances()) == 1
    _u1_exiger_remis(monde)
    if forme == "deux_noms":
        assert autre.read_bytes() == _U1_ECARTS["hooks"]
        assert stat.S_IMODE(os.lstat(autre).st_mode) == 0o644


def _u1_poser_non_contenu(monde, forme):
    """Le contenu vise est canonique : seule la forme refuse."""
    fichier = monde.config / "settings.json"
    if forme == "illisible":
        _u1_poser(monde, _U1_CANONIQUE, 0o200)
        return
    fichier.unlink()
    if forme == "lien":
        (monde.racine / "ailleurs.json").write_bytes(_U1_CANONIQUE)
        fichier.symlink_to(monde.racine / "ailleurs.json")
    elif forme == "repertoire":
        fichier.mkdir()
    else:
        assert forme == "fifo"
        os.mkfifo(fichier)


@contextlib.contextmanager
def _u1_sans_bloquer(secondes=20):
    """Un `open` bloquant sur une FIFO echoue ici au lieu de geler la suite."""

    def declencher(*_):
        raise AssertionError("pas termine dans le delai")

    ancien = signal.signal(signal.SIGALRM, declencher)
    signal.alarm(secondes)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, ancien)


_U1_NON_CONTENUS = [
    "lien",
    "repertoire",
    "fifo",
    pytest.param(
        "illisible",
        marks=pytest.mark.skipif(
            os.geteuid() == 0, reason="root ignore les permissions"
        ),
    ),
]


@pytest.mark.parametrize("forme", _U1_NON_CONTENUS)
def test_u1_ecart_lecteur_refuse_a_la_preparation_ce_qui_n_est_pas_un_contenu(
    monde, forme
):
    _u1_poser_non_contenu(monde, forme)
    avant = _u1_etats(monde)
    with _u1_sans_bloquer(), pytest.raises(lc.LectureRefusee) as refus:
        monde.preparer()
    assert refus.value.code == Code.CHEMINS
    assert _u1_etats(monde) == avant
    assert monde.appels() == []


@pytest.mark.parametrize("forme", _U1_NON_CONTENUS)
def test_u1_ecart_lecteur_refuse_a_la_revalidation_ce_qui_n_est_pas_un_contenu(
    monde, forme
):
    nom = monde.deposer()
    prep = monde.preparer()
    _u1_poser_non_contenu(monde, forme)
    avant = _u1_etats(monde)
    with _u1_sans_bloquer():
        _u1_exiger_refus(monde, prep, nom, Code.CHEMINS)
    assert _u1_etats(monde) == avant


@pytest.mark.parametrize("forme", _U1_NON_CONTENUS)
def test_u1_ecart_lecteur_ce_qui_cesse_d_etre_un_contenu_ensuite_est_config(
    monde, monkeypatch, forme
):
    """Change pendant l'attente du verrou du config dir, revalidation passee."""
    nom = monde.deposer()
    _u1_poser(monde)
    prep = monde.preparer()
    reel, avant = lanceur.verrouiller_config_dir, []

    def verrouiller(*a, **kw):
        fd = reel(*a, **kw)
        _u1_poser_non_contenu(monde, forme)
        avant.append(_u1_etats(monde))
        return fd

    monkeypatch.setattr(lanceur, "verrouiller_config_dir", verrouiller)
    with _u1_sans_bloquer():
        _u1_exiger_refus(monde, prep, nom, Code.CONFIG)
    assert avant == [_u1_etats(monde)]


@pytest.mark.parametrize("cas", ["hooks", "meme_longueur", "un_octet_de_plus", "vide"])
def test_u1_ecart_lecteur_compare_octet_pour_octet_apres_la_remise(
    monde, monkeypatch, cas
):
    """Le moteur ne prend pas le verrou : s'il reecrit le fichier juste apres la remise,
    le document est refuse, il n'est pas lu sous ces reglages. A longueur egale, seule
    la comparaison des octets le voit, pas la borne de lecture."""
    nom = monde.deposer()
    fichier = _u1_poser(monde, _U1_ECARTS["env"])
    prep = monde.preparer()
    _u1_autour_du_remplacement(
        monkeypatch, fichier, apres=lambda: fichier.write_bytes(_U1_ECARTS[cas])
    )
    _u1_exiger_refus(monde, prep, nom, Code.CONFIG)
    assert fichier.read_bytes() == _U1_ECARTS[cas]


def test_u1_ecart_lecteur_refuse_les_reglages_geres_avant_de_remettre(monde):
    nom = monde.deposer()
    _u1_poser(monde)
    prep = monde.preparer()
    monde.poser_managed(b"{}")
    avant = _u1_etats(monde)
    _u1_exiger_refus(monde, prep, nom, Code.MANAGED_DIFFERENT)
    assert _u1_etats(monde) == avant


def test_u1_ecart_lecteur_verrou_du_config_dir_tenu_est_config(monde, monkeypatch):
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    nom = monde.deposer()
    _u1_poser(monde)
    prep = monde.preparer()
    avant = _u1_etats(monde)
    porteur = _u1_tenir(monde.config)
    try:
        exiger_refus(monde, prep, nom, Code.CONFIG)
    finally:
        os.close(porteur)
    assert monde.appels() == []
    assert _u1_etats(monde) == avant
    monde.lancer(prep, nom)
    assert len(monde.lances()) == 1


def test_u1_ecart_lecteur_un_canonique_ne_demande_pas_le_verrou(monde, monkeypatch):
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    nom = monde.deposer()
    prep = monde.preparer()
    porteur = _u1_tenir(monde.config)
    try:
        monde.lancer(prep, nom)
    finally:
        os.close(porteur)
    assert len(monde.lances()) == 1
    assert _u1_copies(monde) == {}


@pytest.mark.parametrize("cible", ["copie", "remise"])
@pytest.mark.parametrize(
    "erreur", [OSError(errno.ENOSPC, "disque plein"), MemoryError()], ids=["os", "mem"]
)
def test_u1_ecart_lecteur_une_panne_est_config_puis_se_reprend(
    monde, capfd, cible, erreur
):
    nom = monde.deposer()
    fichier = _u1_poser(monde)
    prep = monde.preparer()
    avant = _u1_etat(fichier)
    vise = fichier if cible == "remise" else monde.config / "sophia-reglages-ecartes.1"

    def panne():
        raise erreur

    with pytest.MonkeyPatch.context() as mp:
        _u1_autour_du_remplacement(mp, vise, avant=panne)
        _u1_exiger_refus(monde, prep, nom, Code.CONFIG)
    assert _u1_etat(fichier) == avant
    assert not [p for p in os.listdir(monde.config) if p.startswith(".sophia-settings")]
    # Un temporaire laisse par un arret brutal ne bloque pas la reprise.
    orphelin = monde.config / f"{lanceur.PREFIXE_SETTINGS}abcdefgh"
    orphelin.write_text("{")
    orphelin.chmod(0o600)
    monde.lancer(prep, nom)
    assert len(monde.lances()) == 1
    _u1_exiger_remis(monde)
    assert _u1_copies(monde) == {"1": _U1_ECARTS["hooks"]}
    assert tuple(capfd.readouterr()) == ("", "")


# H3-2 : la remise seulement sur un config dir qui porte la confiance de `execution`.

_U1_SANS_CONFIANCE = {
    "sans_fichier": None,
    "autre_dossier": lambda m: _u1_confiance(m, m.racine / "ailleurs"),
    "celui_du_lecteur": lambda m: _u1_confiance(m, m.lecteur),
    "sous_dossier": lambda m: _u1_confiance(m, m.execution / "sous"),
    "faux": lambda m: _u1_confiance(m, valeur=False),
    "texte": lambda m: _u1_confiance(m, valeur="true"),
    "un": lambda m: _u1_confiance(m, valeur=1),
    "sans_projet": lambda m: (m.config / ".claude.json").write_text("{}"),
}


@pytest.mark.parametrize("cas", _U1_SANS_CONFIANCE)
def test_u1_ecart_lecteur_sans_confiance_refuse_sans_rien_ecrire(monde, capfd, cas):
    nom = monde.deposer()
    fichier = _u1_poser(monde, confiance=False)
    if _U1_SANS_CONFIANCE[cas] is not None:
        _U1_SANS_CONFIANCE[cas](monde)
    prep = monde.preparer()
    avant = _u1_etats(monde)
    _u1_exiger_refus(monde, prep, nom, Code.CONFIG)
    assert _u1_etats(monde) == avant  # ni copie, ni temporaire, ni remise
    assert fichier.read_bytes() == _U1_ECARTS["hooks"]
    assert monde.appels() == []
    assert tuple(capfd.readouterr()) == ("", "")


def test_u1_ecart_lecteur_la_confiance_retiree_apres_la_preparation_refuse(monde):
    nom = monde.deposer()
    _u1_poser(monde)
    prep = monde.preparer()
    (monde.config / ".claude.json").unlink()
    avant = _u1_etats(monde)
    _u1_exiger_refus(monde, prep, nom, Code.CONFIG)
    assert _u1_etats(monde) == avant


def test_u1_ecart_lecteur_la_confiance_d_un_ancetre_suffit(monde):
    _u1_poser(monde, confiance=False)
    _u1_confiance(monde, monde.srv)
    prep = monde.preparer()
    monde.lancer(prep, monde.deposer())
    assert len(monde.lances()) == 1
    _u1_exiger_remis(monde)


@pytest.mark.parametrize("cas", _U1_SANS_CONFIANCE)
def test_u1_ecart_lecteur_sans_ecart_la_confiance_n_est_pas_exigee(monde, cas):
    if _U1_SANS_CONFIANCE[cas] is not None:
        _U1_SANS_CONFIANCE[cas](monde)
    prep = monde.preparer()
    monde.lancer(prep, monde.deposer())
    assert len(monde.lances()) == 1
    assert _u1_copies(monde) == {}


def test_u1_ecart_lecteur_dix_repertoires_est_config_puis_se_reprend(monde):
    nom = monde.deposer()
    fichier = _u1_poser(monde)
    repertoires = [
        monde.config / f"sophia-reglages-ecartes.{rang}" for rang in range(1, 11)
    ]
    for repertoire in repertoires:
        repertoire.mkdir()
    prep = monde.preparer()
    avant = _u1_etats(monde)
    _u1_exiger_refus(monde, prep, nom, Code.CONFIG)
    assert _u1_etats(monde) == avant
    assert fichier.read_bytes() == _U1_ECARTS["hooks"]

    repertoires[9].rmdir()
    monde.lancer(prep, nom)
    assert len(monde.lances()) == 1
    _u1_exiger_remis(monde)
    assert repertoires[9].read_bytes() == _U1_ECARTS["hooks"]
    assert all(r.is_dir() for r in repertoires[:9])


# H3-6 : la seconde comparaison, apres `--version` et le repere du journal.


@pytest.mark.parametrize("moment", ["version", "repere"])
@pytest.mark.parametrize(
    "forme", ["hooks", "meme_longueur", "un_octet_de_plus", "supprime", "lien", "fifo"]
)
def test_u1_ecart_lecteur_reecrit_avant_le_p_est_config_sans_p(
    monde, monkeypatch, forme, moment
):
    nom = monde.deposer()
    _u1_confiance(monde)
    fichier = monde.config / "settings.json"
    prep = monde.preparer()
    faits, apres = [], []

    def reecrire():
        if forme in _U1_ECARTS:
            fichier.write_bytes(_U1_ECARTS[forme])
        elif forme == "supprime":
            fichier.unlink()
        else:
            _u1_poser_non_contenu(monde, forme)
        faits.append(forme)
        apres.append(_u1_etats(monde))

    def version(*a, **kw):
        lue = lanceur.lire_version_moteur(*a, **kw)
        if moment == "version":
            reecrire()
        return lue

    reel = lc.reperer

    def reperer(*a, **kw):
        repere = reel(*a, **kw)
        if moment == "repere":
            reecrire()
        return repere

    monkeypatch.setattr(lc, "reperer", reperer)
    with _u1_sans_bloquer():
        exiger_refus(
            monde,
            prep,
            nom,
            Code.CONFIG,
            profil_intact=False,
            version_moteur=version,
        )
    assert faits == [forme]
    assert monde.lances() == []
    assert apres == [_u1_etats(monde)]  # pas de seconde remise
