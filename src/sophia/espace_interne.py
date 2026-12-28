"""Executeur de l'espace de travail : tourne seul, dans le conteneur, comme PID 1.

Moitie non fiable de l'espace : elle execute les commandes de Sophia et touche aux
fichiers. L'autre moitie, cote `sophia`, tient les definitions d'outils et revalide
tout ce qui sort d'ici. Bibliotheque standard seule, aucun import du paquet : le
fichier est copie tel quel dans le conteneur.

Deux processus. Le premier (`_veiller`) est PID 1 : il recolte les orphelins, relaie
l'arret, et tue le second s'il se fige. Le second (`_servir`) ecoute et lance les
travaux ; il est leur pere, donc le seul a pouvoir recolter leur statut : `waitpid(-1)`
du premier ne rend que ses propres enfants (waitpid(2)). La bifurcation precede tout
fil.

Une connexion porte une requete : accueil, une ligne JSON, une reponse, fermeture. Toute
commande est un travail, conduit par un fil (`Travail._conduire`) qui lit sa sortie par
un tube : le plafond s'applique avant l'ecriture sur le disque, pas apres coup.

Rien ici n'est une frontiere de securite : une commande est root dans le conteneur, elle
peut effacer `/versions` ou tuer ce processus. Les frontieres sont celles du conteneur.
Une modification faite par une commande ne laisse aucune version.
"""

import argparse
import base64
import codecs
import contextlib
import errno
import fcntl
import heapq
import io
import json
import math
import os
import re
import secrets
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO

VERSION_PROTOCOLE = 1
KIO = 1024
MIO = 1024 * KIO

CONNEXIONS_MAX = 16
REQUETE_MAX = 12 * MIO
# Ligne de reponse sans son `\n` ; meme borne dans `espace_mcp`, qui refuse au-dela.
REPONSE_MAX = 6 * MIO
DELAI_RESEAU = 30.0
# Conversions d'un `lire` ; sous les 60 s que le client lui accorde (contrat P1, n° 9).
DELAI_FICHIER = 45.0

ATTENTE_MAX = 110
COMMANDE_MAX = 32_768
COMMANDE_OCTETS_MAX = 131_071
CHEMIN_MAX = 4096
DETAIL_MAX = 500
# `commande` dans l'objet travail.
COMMANDE_RENDUE_MAX = 200

TRAVAUX_SIMULTANES = 8
TRAVAUX_GARDES = 200
TRAVAUX_OCTETS = 1024 * MIO
SORTIE_MAX = 200 * MIO
PROCESSUS_MAX = 300
# De SIGTERM a SIGKILL, puis de SIGKILL a la conclusion si des processus demeurent.
GRACE_ARRET = 5.0
GRACE_MORT = 2.0
# Apres la mort du meneur, pour un filtre (`exec > >(…)`) qui n'a pas fini d'ecrire.
GRACE_SORTIE = 1.0
# PID 1 tue le fils au bout de `DELAI_EXTINCTION` : `interrompre_tout` doit y tenir.
GRACE_EXTINCTION = 1.0
DELAI_EXTINCTION = 2.0
DERNIERS = 20
MORCEAU = 64 * KIO

LIGNES_MAX = 2000
LIGNE_CARACTERES = 2000
TEXTE_CARACTERES = 40_000
CONTENU_MAX = 5 * MIO
REMPLACEMENTS_MAX = 100_000
PAGES_MAX = 3
IMAGE_MAX = MIO
IMAGE_COTE = 1568
TEXTE_PDF_MAX = 20 * MIO
# Format, cote et qualite ; le premier qui tient dans `IMAGE_MAX`.
_ESSAIS_IMAGE = (
    ("png", IMAGE_COTE, 85),
    ("jpeg", IMAGE_COTE, 80),
    ("jpeg", 1024, 50),
)
# A la fin d'un texte coupe.
_COUPE = " [... coupé]"
# Une ligne s'edite : dire aussi que le fichier ne contient pas ce qui la suit.
_LIGNE_COUPEE = " [marque de `lire`, absente du fichier]" + _COUPE

VERSION_FICHIER_MAX = 100 * MIO
VERSIONS_OCTETS = 1024 * MIO
VERSIONS_AGE = timedelta(days=30)
FORMAT_VERSION = "%Y%m%dT%H%M%S.%f"
# Versions retirees par passage, et profondeur de `/versions` exploree.
PURGE_MAX = 1000
PROFONDEUR_MAX = 200
ESSAIS_ECRITURE = 3
FORMAT_TRAVAIL = "%Y%m%dt%H%M%S-%f"
# Taille fixe d'`etat.json`, complete par des espaces : sa place est prise au lancement.
# 201 caracteres de commande y tiennent, a six octets l'un une fois echappes.
ETAT_OCTETS = 4 * KIO
# Variable d'environnement de tout ce qu'un travail lance.
_MARQUE = b"\0SOPHIA_TRAVAIL="
# Lu de l'environnement d'un processus, qui peut l'agrandir sans privilege (prctl(2),
# PR_SET_MM_MAP) : au-dela, sa variable n'est pas vue.
ENVIRONNEMENT_MAX = 256 * KIO

_IDENTIFIANT = re.compile(r"[a-z0-9-]{1,64}")
_NOM_VERSION = re.compile(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}")
_PAGES = re.compile(r"([1-9][0-9]{0,5})(?:-([1-9][0-9]{0,5}))?")
_SIGNATURES = (
    (b"%PDF-", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    ((b"GIF87a", b"GIF89a"), "gif"),
    ((b"II*\0", b"MM\0*"), "tiff"),
)
_FTYP = {b"heic": "heic", b"heix": "heic", b"mif1": "heic", b"avif": "avif"}
_FIN_DE_LIGNE = re.compile(rb"\r\n|\r|\n")
# Dans un texte decode, chacun vaut un octet illisible (`_decoder`).
_DEMI_CODETS = re.compile("[\ud800-\udfff]")

# Pose les plafonds dans le processus deja bifurque, puis laisse la place : `preexec_fn`
# n'est pas sur quand des fils existent (documentation de `subprocess`).
_ENVELOPPE = (
    '[ "$1" = 0 ] || ulimit -u "$1" 2>/dev/null; '
    "{ echo 500 >/proc/self/oom_score_adj; } 2>/dev/null; "
    'shift; exec "$@"'
)


class Erreur(StrEnum):
    ARGUMENT_INVALIDE = "argument_invalide"
    OCCUPE = "occupe"
    DELAI = "delai"
    INTROUVABLE = "introuvable"
    PAS_UN_FICHIER = "pas_un_fichier"
    PAS_DU_TEXTE = "pas_du_texte"
    TROP_GRAND = "trop_grand"
    ANCIEN_ABSENT = "ancien_absent"
    ANCIEN_MULTIPLE = "ancien_multiple"
    TRAVAIL_INCONNU = "travail_inconnu"
    DISQUE_PLEIN = "disque_plein"
    OUTIL_ABSENT = "outil_absent"
    INTERNE = "interne"


class Etat(StrEnum):
    EN_COURS = "en_cours"
    FINI = "fini"
    # Par `arreter`, ou par le plafond de sortie.
    ARRETE = "arrete"
    # L'executeur s'est arrete pendant le travail.
    INTERROMPU = "interrompu"


SORTIE_TROP_GRANDE = "sortie_trop_grande"

_ERREURS_OS = {
    numero: erreur
    for erreur, numeros in {
        Erreur.INTROUVABLE: (errno.ENOENT, errno.ELOOP),
        # ENXIO : peripherique sans pilote, ou FIFO sans lecteur.
        Erreur.PAS_UN_FICHIER: (errno.ENOTDIR, errno.EISDIR, errno.ENXIO),
        Erreur.DISQUE_PLEIN: (errno.ENOSPC, errno.EDQUOT),
        Erreur.TROP_GRAND: (errno.EFBIG,),
        Erreur.OCCUPE: (errno.EAGAIN, errno.ENOMEM, errno.EMFILE, errno.ENFILE),
        # Le chemin ou la commande est en cause ; `detail` dit pourquoi.
        Erreur.ARGUMENT_INVALIDE: (
            *(errno.EACCES, errno.EPERM, errno.EROFS, errno.EBUSY),
            *(errno.EINVAL, errno.ENAMETOOLONG, errno.E2BIG),
        ),
    }.items()
    for numero in numeros
}


class Refuse(Exception):
    def __init__(self, erreur: Erreur, detail: str = "") -> None:
        super().__init__(erreur, detail)
        self.erreur = erreur
        self.detail = detail


def _refus_os(erreur: OSError) -> Refuse:
    if erreur.filename == "bash":
        return Refuse(Erreur.OUTIL_ABSENT, "paquet a reinstaller : bash")
    code = _ERREURS_OS.get(erreur.errno, Erreur.INTERNE)
    cible = "" if erreur.filename is None else f" : {erreur.filename}"
    return Refuse(code, f"{erreur.strerror or type(erreur).__name__}{cible}")


# --- Fichiers -----------------------------------------------------------------------


def _ouvrir_regulier(chemin: str | Path) -> int:
    """Descripteur de lecture d'un fichier regulier, sans jamais bloquer.

    `stat` d'abord : ouvrir un peripherique peut deja avoir un effet. `O_NONBLOCK` et
    `fstat` ensuite, si l'entree a change entre les deux ; il reste pose, car un fichier
    de `/proc` se dit regulier et pourrait faire attendre a la lecture (non verifie).
    """
    if not stat.S_ISREG(os.stat(chemin).st_mode):
        raise Refuse(Erreur.PAS_UN_FICHIER, "ce n'est pas un fichier regulier")
    descripteur = os.open(
        chemin, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC
    )
    if not stat.S_ISREG(os.fstat(descripteur).st_mode):
        os.close(descripteur)
        raise Refuse(Erreur.PAS_UN_FICHIER, "ce n'est pas un fichier regulier")
    return descripteur


def _morceaux(descripteur: int, maximum: int) -> Iterator[bytes]:
    """Les `maximum` premiers octets, sans toucher a la position : un script peut
    allonger le fichier pendant la lecture."""
    position = 0
    while morceau := os.pread(descripteur, min(MIO, maximum - position), position):
        position += len(morceau)
        yield morceau


def _lire_borne(descripteur: int, maximum: int) -> bytes:
    """Contenu entier ; `TROP_GRAND` au-dela de `maximum` octets."""
    contenu = b"".join(_morceaux(descripteur, maximum + 1))
    if len(contenu) > maximum:
        raise Refuse(Erreur.TROP_GRAND, f"plus de {maximum} octets")
    return contenu


def _inchange(chemin: str, ancien: os.stat_result | None) -> bool:
    try:
        actuel = os.lstat(chemin)
    except FileNotFoundError:
        return ancien is None
    return ancien is not None and all(
        getattr(actuel, champ) == getattr(ancien, champ)
        for champ in ("st_dev", "st_ino", "st_size", "st_mtime_ns")
    )


@contextlib.contextmanager
def _repertoire(chemin: str | Path, parent: int | None = None) -> Iterator[int]:
    """Descripteur d'un repertoire, jamais atteint par un lien a ce nom : une commande a
    pu en poser un vers un dossier de la personne."""
    options = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descripteur = os.open(chemin, options, dir_fd=parent)
    try:
        yield descripteur
    finally:
        os.close(descripteur)


def _creer(
    chemin: str | Path,
    morceaux: Iterable[bytes],
    modele: os.stat_result | None,
    parent: int | None = None,
) -> None:
    """Fichier nouveau, sur le disque au retour, au proprietaire et au mode de `modele` ;
    un echec ne laisse rien. `parent` : repertoire d'ou part un chemin relatif."""
    options = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
    mode = 0o666 if modele is None else 0o600
    descripteur = os.open(chemin, options, mode, dir_fd=parent)
    try:
        with open(descripteur, "wb", buffering=0):
            for morceau in morceaux:
                vue = memoryview(morceau)
                while vue:
                    vue = vue[os.write(descripteur, vue) :]
            if modele is not None:
                # Proprietaire avant mode : `chown` peut retirer setuid (chown(2)).
                with contextlib.suppress(OSError):
                    os.fchown(descripteur, modele.st_uid, modele.st_gid)
                os.fchmod(descripteur, stat.S_IMODE(modele.st_mode))
            os.fsync(descripteur)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(chemin, dir_fd=parent)
        raise


def _poser(chemin: str, octets: bytes, ancien: os.stat_result | None) -> bool:
    """Remplace `chemin` d'un seul coup ; en echec, l'ancien contenu est intact.

    Faux, et rien n'est change, si le fichier n'est plus celui que decrit `ancien`
    (None : il n'existait pas). Entre ce controle et `rename`, il reste un instant ou
    une ecriture serait perdue.
    """
    nom = f".sophia-{secrets.token_hex(8)}.tmp"
    provisoire = os.path.join(os.path.dirname(chemin), nom)
    _creer(provisoire, [octets], ancien)
    try:
        if not _inchange(chemin, ancien):
            return False
        os.rename(provisoire, chemin)
        return True
    finally:
        # Absent si `rename` a reussi.
        with contextlib.suppress(OSError):
            os.unlink(provisoire)


class Versions:
    """Contenus remplaces : `<racine>/<chemin absolu>/<AAAAMMJJTHHMMSS.micro>`, en UTC."""

    def __init__(self, racine: Path) -> None:
        self.racine = racine

    def garder(self, chemin: str, source: int, avant: os.stat_result) -> Path:
        self.racine.mkdir(parents=True, exist_ok=True)
        with contextlib.ExitStack() as ouverts:
            # La racine est un choix d'installation : elle seule peut etre un lien.
            repertoire = ouverts.enter_context(_repertoire(self.racine.resolve()))
            for nom in Path(chemin).parts[1:]:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(nom, dir_fd=repertoire)
                # Le parent se ferme une fois l'enfant ouvert.
                with ouverts.pop_all():
                    try:
                        enfant = ouverts.enter_context(_repertoire(nom, repertoire))
                    except NotADirectoryError:
                        raise Refuse(
                            Erreur.ARGUMENT_INVALIDE,
                            f"version impossible, fichier inchange : {nom}, sous "
                            f"{self.racine}, est un lien ou n'est pas un repertoire",
                        ) from None
                repertoire = enfant
            while True:
                nom = datetime.now(UTC).strftime(FORMAT_VERSION)
                with contextlib.suppress(FileExistsError):
                    # Si elle s'arrete a la borne, le fichier a change : `_poser` refuse.
                    morceaux = _morceaux(source, VERSION_FICHIER_MAX)
                    _creer(nom, morceaux, avant, repertoire)
                    return Path(f"{self.racine}{chemin}", nom)

    def _parcourir(self) -> Iterator[tuple[str, int, str]]:
        """Date, taille et chemin de chaque version, sans jamais en tenir la liste. Un
        fichier d'un autre nom n'est pas une version."""
        pile = [os.scandir(self.racine)]
        while pile:
            entree = next(pile[-1], None)
            if entree is None:
                pile.pop().close()
            elif entree.is_dir(follow_symlinks=False):
                # Chaque niveau tient un descripteur.
                if len(pile) < PROFONDEUR_MAX:
                    with contextlib.suppress(OSError):
                        pile.append(os.scandir(entree.path))
            elif _NOM_VERSION.fullmatch(entree.name):
                with contextlib.suppress(OSError):
                    taille = entree.stat(follow_symlinks=False).st_size
                    yield entree.name, taille, entree.path

    def purger(self, sauf: Path) -> None:
        """Retire les versions trop vieilles, puis les plus vieilles jusqu'au plafond ;
        `PURGE_MAX` au plus par passage, l'ecriture suivante continue. L'age se lit dans
        le nom."""
        total = 0

        def compter() -> Iterator[tuple[str, int, str]]:
            nonlocal total
            for version in self._parcourir():
                total += version[1]
                yield version

        limite = (datetime.now(UTC) - VERSIONS_AGE).strftime(FORMAT_VERSION)
        for nom, taille, chemin in heapq.nsmallest(PURGE_MAX, compter()):
            if nom >= limite and total <= VERSIONS_OCTETS:
                break
            if chemin == str(sauf):
                continue
            with contextlib.suppress(OSError):
                os.unlink(chemin)
                total -= taille
                for parent in Path(chemin).parents:
                    if parent == self.racine:
                        break
                    parent.rmdir()


# --- Travaux ------------------------------------------------------------------------


def _identite(pid: int) -> tuple[int, int] | None:
    """Groupe et session d'un processus ; None s'il est mort ou zombie."""
    try:
        contenu = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return None
    # « pid (nom) etat ppid pgrp session … » ; le nom peut contenir une parenthese.
    etat, _, groupe, session = contenu[contenu.rindex(b")") + 2 :].split()[:4]
    return None if etat in (b"Z", b"X") else (int(groupe), int(session))


def _membres(session: int) -> dict[int, int]:
    """Groupe de chaque processus vivant de la session, par numero."""
    identites = {int(n): _identite(int(n)) for n in os.listdir("/proc") if n.isdigit()}
    return {pid: i[0] for pid, i in identites.items() if i and i[1] == session}


def _signaler(meneur: int, numero: int) -> None:
    """Signale toute la session de `meneur`, y compris les groupes qu'elle a crees.

    A n'appeler que si le meneur, notre fils, n'est pas recolte : meme zombie, il garde
    son numero, et le noyau n'en donne jamais un qui designe deja un processus, un
    groupe ou une session (mesure le 2026-12-27, `ns_last_pid`). Ce ne peut donc etre que la session du travail.
    """
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(meneur, numero)
    for pid, groupe in _membres(meneur).items():
        if groupe == meneur:
            continue
        with contextlib.suppress(OSError):
            membre = os.pidfd_open(pid)
            try:
                # Relu une fois le processus tenu : si `pid` a change de main avant, la
                # session n'est plus la bonne ; apres, le signal ne trouve personne.
                if (_identite(pid) or (0, 0))[1] == meneur:
                    signal.pidfd_send_signal(membre, numero)
            finally:
                os.close(membre)


def _restants() -> Counter[str]:
    """Nombre de processus vivants par travail, meme sortis de sa session."""
    comptes: Counter[str] = Counter()
    for nom in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError):
            # Un zombie n'en a plus : ESRCH.
            with open(f"/proc/{nom}/environ", "rb", buffering=0) as fichier:
                lu = b"\0" + fichier.read(ENVIRONNEMENT_MAX)
            if (place := lu.find(_MARQUE)) >= 0:
                # Un identifiant est bien plus court que 64 octets.
                valeur = lu[place + len(_MARQUE) :][:64].partition(b"\0")[0]
                comptes[valeur.decode("ascii", "replace")] += 1
    return comptes


def _sous_plafonds(processus_max: int, arguments: Sequence[str]) -> list[str]:
    return ["bash", "-c", _ENVELOPPE, "sophia", str(processus_max), *arguments]


def _environnement() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("LISTEN_")}


def _date(identifiant: str) -> datetime | None:
    """Date de lancement que porte l'identifiant ; None s'il n'a pas ete emis ici."""
    try:
        date = datetime.strptime(identifiant, FORMAT_TRAVAIL).replace(tzinfo=UTC)
    except ValueError:
        return None
    return date if date.strftime(FORMAT_TRAVAIL) == identifiant else None


class Travail:
    """Une commande, son etat et sa sortie.

    `_verrou` couvre l'envoi d'un signal et la recolte du meneur : jamais de signal
    apres la recolte. Le fil est seul a ecrire la sortie et a conclure.
    """

    def __init__(self, racine: Path, identifiant: str, commande: str = "") -> None:
        self.id = identifiant
        # Un caractere de plus que rendu : il dit a la liste que la commande est coupee.
        self.commande = commande[: COMMANDE_RENDUE_MAX + 1]
        self.repertoire = racine / identifiant
        self.sortie = str(self.repertoire / "sortie")
        self.etat = Etat.EN_COURS
        self.code: int | None = None
        self.motif: str | None = None
        self.duree_ms = 0
        self.taille = 0
        # Octets de la fin de la sortie, produits mais pas gardes.
        self.perdu = 0
        # Un processus tient encore l'autre bout du tube.
        self.ouverte = False
        self.fini = threading.Event()
        self._depart = time.monotonic()
        self._verrou = threading.Lock()
        self._processus: subprocess.Popen[bytes] | None = None
        self._recolte = False
        self._descripteur: int | None = None
        self._descripteur_etat: int | None = None
        self._abandonne = False
        self._tuer_a: float | None = None
        self._etat_final = Etat.FINI

    # -- Depuis les connexions --

    def objet(self, restants: Counter[str]) -> dict[str, Any]:
        fini = self.fini.is_set()
        return {
            "id": self.id,
            "etat": self.etat if fini else Etat.EN_COURS,
            "code": self.code if fini else None,
            "motif": self.motif,
            "duree_ms": self.duree_ms if fini else self._ecoule(),
            "taille": self.taille,
            "sortie": self.sortie,
            "commande": self.commande[:COMMANDE_RENDUE_MAX],
            "perdu": self.perdu,
            "ouverte": fini and self.ouverte,
            "restants": restants[self.id] if fini else 0,
        }

    def lancer(
        self, arguments: Sequence[str], dossier: str, a_la_fin: Callable[[], None]
    ) -> None:
        """`a_la_fin` n'est appele que si le lancement reussit."""
        self._a_la_fin = a_la_fin
        tube, ecriture = os.pipe()
        os.set_blocking(tube, False)
        pret = threading.Event()
        fil = threading.Thread(target=self._conduire, args=(tube, pret), daemon=True)
        try:
            # Le fil d'abord, le processus ensuite : jamais de processus sans suivi.
            fil.start()
        except BaseException:
            os.close(tube)
            os.close(ecriture)
            raise
        try:
            self._ouvrir_sortie()
            self.ouverte = True
            self._processus = subprocess.Popen(
                arguments,
                stdin=subprocess.DEVNULL,
                stdout=ecriture,
                stderr=subprocess.STDOUT,
                cwd=dossier,
                env={**_environnement(), "SOPHIA_TRAVAIL": self.id},
                start_new_session=True,
            )
        finally:
            os.close(ecriture)
            pret.set()

    def arreter(self, etat: Etat = Etat.ARRETE, grace: float = GRACE_ARRET) -> None:
        with self._verrou:
            if self._processus is None or self._recolte:
                return
            echeance = time.monotonic() + grace
            if self._tuer_a is None or echeance < self._tuer_a:
                self._tuer_a = echeance
            self._etat_final = etat
            _signaler(self._processus.pid, signal.SIGTERM)

    def extraits(self, tete: int, queue: int) -> tuple[str, str, int]:
        """`tete` premiers caracteres, `queue` derniers, octets gardes non rendus."""
        taille = self.taille
        try:
            fichier = open(_ouvrir_regulier(self.sortie), "rb")  # noqa: SIM115
        except OSError, Refuse:
            # Une commande a pu effacer ou remplacer le fichier.
            return "", "", taille
        with fichier:
            descripteur = fichier.fileno()
            if taille <= 4 * (tete + queue):
                texte = _decoder(os.pread(descripteur, taille, 0))
                coupe = max(tete, len(texte) - queue)
                debut, fin = texte[:tete], texte[coupe:]
            else:
                # Un caractere tient en quatre octets au plus.
                debut = _decoder(os.pread(descripteur, 4 * tete, 0))[:tete]
                fin = _decoder(os.pread(descripteur, 4 * queue, taille - 4 * queue))
                fin = fin[-queue:]
        rendus = len((debut + fin).encode("utf-8", "surrogateescape"))
        return _propre(debut), _propre(fin), max(0, taille - rendus)

    def abandonner(self) -> None:
        """Oublie ce travail fini ; ce qu'un fils en fond ecrit encore est jete.

        La place est rendue sans attendre ce fils, sauf si le fichier a encore un nom :
        deplace ou lie ailleurs par une commande, il n'est plus a l'executeur.
        """
        with self._verrou:
            self._abandonne = True
            self.effacer()
            if self._descripteur is not None:
                with contextlib.suppress(OSError):
                    if os.fstat(self._descripteur).st_nlink == 0:
                        os.ftruncate(self._descripteur, 0)

    def effacer(self) -> None:
        """Ne retire que ce que l'executeur a cree : avec autre chose dedans, le
        repertoire reste, et n'est plus un travail faute de `sortie`."""
        with contextlib.suppress(OSError):
            with _repertoire(self.repertoire) as repertoire:
                for nom in ("etat.json", "sortie"):
                    with contextlib.suppress(OSError):
                        os.unlink(nom, dir_fd=repertoire)
            self.repertoire.rmdir()

    # -- Persistance --

    def _ouvrir_sortie(self) -> None:
        """Disque plein ou `/travaux` abime : la sortie sera perdue, et la perte dite,
        mais une commande qui fait de la place peut encore tourner."""
        with contextlib.suppress(OSError):
            self.repertoire.mkdir(parents=True)
            options = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
            self._descripteur = os.open(self.sortie, options | os.O_APPEND, 0o644)
            etat = self.repertoire / "etat.json"
            self._descripteur_etat = os.open(etat, options, 0o644)
            self._enregistrer()

    def _enregistrer(self) -> None:
        """Reecrit `etat.json` en place : un disque rempli depuis n'y change rien."""
        champs = ("etat", "code", "motif", "duree_ms", "perdu", "commande")
        contenu = _json({champ: getattr(self, champ) for champ in champs})
        # Best-effort : l'etat qui fait foi est en memoire tant que l'executeur vit, et
        # un etat absent ou coupe se relit `interrompu`.
        with self._verrou, contextlib.suppress(OSError):
            if self._descripteur_etat is None or self._abandonne:
                return
            with _repertoire(self.repertoire) as ici:
                nomme = os.stat("etat.json", dir_fd=ici, follow_symlinks=False)
            # Deplace, lie ailleurs ou remplace : il n'est plus a l'executeur.
            garde = os.fstat(self._descripteur_etat)
            if garde.st_nlink == 1 and os.path.samestat(nomme, garde):
                os.pwrite(self._descripteur_etat, contenu.ljust(ETAT_OCTETS), 0)

    @classmethod
    def relire(cls, racine: Path, identifiant: str) -> Travail:
        """Travail d'une vie precedente. Une commande a pu ecrire n'importe quoi dans
        son etat : ce qui n'est pas permis par le protocole est ignore."""
        travail = cls(racine, identifiant)
        travail.fini.set()
        travail.etat = Etat.INTERROMPU
        lu: Any = None
        with contextlib.suppress(OSError, Refuse, ValueError, RecursionError):
            etat = _ouvrir_regulier(travail.repertoire / "etat.json")
            with open(etat, "rb"):
                lu = json.loads(_lire_borne(etat, 64 * KIO))
        lu = lu if isinstance(lu, dict) else {}

        def entier(champ: str, minimum: int, maximum: int) -> int | None:
            valeur = lu.get(champ)
            permis = type(valeur) is int and minimum <= valeur <= maximum
            return valeur if permis else None

        with contextlib.suppress(OSError):
            sortie = os.stat(travail.sortie)
            travail.taille = sortie.st_size
            # Interrompu : jusqu'a la derniere ecriture, faute de mieux.
            ecoule = sortie.st_mtime - _date(identifiant).timestamp()
            travail.duree_ms = max(0, int(ecoule * 1000))
        travail.perdu = entier("perdu", 0, 2**53) or 0
        if isinstance(lu.get("commande"), str):
            travail.commande = lu["commande"][: COMMANDE_RENDUE_MAX + 1]
        if lu.get("etat") in (Etat.FINI, Etat.ARRETE):
            travail.etat = Etat(lu["etat"])
            travail.code = entier("code", -255, 255)
            travail.duree_ms = entier("duree_ms", 0, 2**53) or 0
            if lu.get("motif") == SORTIE_TROP_GRANDE:
                travail.motif = SORTIE_TROP_GRANDE
        return travail

    # -- Dans le fil du travail --

    def _conduire(self, tube: int, pret: threading.Event) -> None:
        pret.wait()
        try:
            if self._processus is not None:
                self._suivre(tube)
        finally:
            if self._processus is not None and not self.fini.is_set():
                # Imprevu : jamais de processus sans suivi, ni de travail sans fin.
                with self._verrou:
                    _signaler(self._processus.pid, signal.SIGKILL)
                self._conclure(tube)
            os.close(tube)
            with self._verrou:
                for descripteur in (self._descripteur, self._descripteur_etat):
                    if descripteur is not None:
                        os.close(descripteur)
                self._descripteur = self._descripteur_etat = None

    def _suivre(self, tube: int) -> None:
        """Lit la sortie jusqu'a sa fin, et conclut apres la mort du meneur.

        Les deux sont distinctes : un fils laisse en fond garde le tube ouvert, le
        travail est fini quand meme et la sortie du fils continue d'etre lue.
        """
        sonde = select.poll()
        sonde.register(tube, select.POLLIN)
        pidfd = os.pidfd_open(self._processus.pid)
        try:
            sonde.register(pidfd, select.POLLIN)
            mort_a: float | None = None
            while not self.fini.is_set():
                presse = self._tuer_a is not None or mort_a is not None
                prets = {d for d, _ in sonde.poll(100 if presse else 500)}
                if tube in prets:
                    self._pomper(tube)
                    if not self.ouverte:
                        sonde.unregister(tube)
                if pidfd in prets:
                    sonde.unregister(pidfd)
                    mort_a = time.monotonic()
                if self._termine(mort_a):
                    self._conclure(tube)
        finally:
            os.close(pidfd)
        while self.ouverte:
            select.select([tube], [], [])
            self._pomper(tube)

    def _termine(self, mort_a: float | None) -> bool:
        """Le meneur est mort, et sa session aussi si le travail est arrete, ou sinon sa
        sortie est complete ; dans les deux cas, sans attendre indefiniment."""
        maintenant = time.monotonic()
        if self._tuer_a is None:
            return mort_a is not None and (
                not self.ouverte or maintenant >= mort_a + GRACE_SORTIE
            )
        if maintenant >= self._tuer_a:
            # A chaque passage : un processus a pu en lancer d'autres entre-temps.
            with self._verrou:
                _signaler(self._processus.pid, signal.SIGKILL)
        return mort_a is not None and (
            maintenant >= self._tuer_a + GRACE_MORT or not _membres(self._processus.pid)
        )

    def _pomper(self, tube: int) -> int:
        """Octets lus ; 0 a la fin du tube, -1 s'il est vide."""
        try:
            octets = os.read(tube, MORCEAU)
        except BlockingIOError:
            return -1
        self.ouverte = bool(octets)
        garde = octets[: SORTIE_MAX - self.taille]
        # Apres une perte, plus rien : ce qui manque est toujours la fin.
        if self._descripteur is None or self._abandonne or self.perdu:
            garde = b""
        ecrits = 0
        with contextlib.suppress(OSError):
            while ecrits < len(garde):
                ecrits += os.write(self._descripteur, garde[ecrits:])
        self.taille += ecrits
        intacte = not self.perdu
        self.perdu += len(octets) - ecrits
        if intacte and self.perdu and self.fini.is_set():
            # Une seule fois : apres un redemarrage, `perdu` est un minimum.
            self._enregistrer()
        trop = self.taille + self.perdu > SORTIE_MAX
        if trop and not self.fini.is_set() and self.motif is None:
            self.motif = SORTIE_TROP_GRANDE
            self._etat_final = Etat.ARRETE
            self._tuer_a = time.monotonic()
        return len(octets)

    def _conclure(self, tube: int) -> None:
        # Ce que le meneur a ecrit avant de mourir est deja dans le tube : sa capacite
        # borne la lecture, meme si un fils en fond ecrit sans fin.
        reste = fcntl.fcntl(tube, fcntl.F_GETPIPE_SZ)
        while reste > 0 and (lus := self._pomper(tube)) > 0:
            reste -= lus
        with self._verrou:
            self.code = self._processus.wait()
            self._recolte = True
            self.etat = self._etat_final
        self.duree_ms = self._ecoule()
        self._enregistrer()
        self._a_la_fin()
        self.fini.set()

    def _ecoule(self) -> int:
        return int((time.monotonic() - self._depart) * 1000)


class Travaux:
    def __init__(self, racine: Path, processus_max: int) -> None:
        self.racine = racine
        self.processus_max = processus_max
        self._places = threading.BoundedSemaphore(TRAVAUX_SIMULTANES)
        self._verrou = threading.Lock()
        self._dernier = ""
        # Les noms d'abord, et les seuls plus recents : `/travaux` peut contenir des
        # centaines de milliers de repertoires. Ce qui n'est pas un travail est laisse.
        recents: list[str] = []
        with contextlib.suppress(OSError), os.scandir(racine) as entrees:
            for entree in entrees:
                if not self._est_un_travail(entree):
                    continue
                heapq.heappush(recents, entree.name)
                if len(recents) > TRAVAUX_GARDES:
                    Travail(racine, heapq.heappop(recents)).effacer()
        # Du plus ancien au plus recent.
        self._travaux = {nom: Travail.relire(racine, nom) for nom in sorted(recents)}

    @staticmethod
    def _est_un_travail(entree: os.DirEntry[str]) -> bool:
        if _date(entree.name) is None or not entree.is_dir(follow_symlinks=False):
            return False
        sortie = Path(entree.path, "sortie")
        return sortie.is_file() and not sortie.is_symlink()

    def lancer(self, commande: str, dossier: str) -> Travail:
        with self._verrou:
            while (nom := f"{datetime.now(UTC):{FORMAT_TRAVAIL}}") == self._dernier:
                pass
            self._dernier = nom
        if not self._places.acquire(blocking=False):
            detail = f"{TRAVAUX_SIMULTANES} travaux sont deja en cours"
            raise Refuse(Erreur.OCCUPE, detail)
        travail = Travail(self.racine, nom, commande)
        # `--` : une commande qui commence par un tiret n'est pas une option.
        bash = ["bash", "-lc", "--", commande]
        arguments = _sous_plafonds(self.processus_max, bash)
        try:
            travail.lancer(arguments, dossier, self._places.release)
        except BaseException as erreur:
            self._places.release()
            travail.effacer()
            if isinstance(erreur, RuntimeError):
                raise Refuse(Erreur.OCCUPE, "aucun fil disponible") from None
            raise
        self._garder(travail)
        return travail

    def trouver(self, identifiant: str) -> Travail:
        with self._verrou:
            travail = self._travaux.get(identifiant)
        if travail is None:
            raise Refuse(Erreur.TRAVAIL_INCONNU, identifiant)
        return travail

    def derniers(self) -> list[Travail]:
        with self._verrou:
            return list(self._travaux.values())[: -DERNIERS - 1 : -1]

    def _garder(self, nouveau: Travail) -> None:
        """Inscrit `nouveau`, et retire les plus anciens finis au-dela des plafonds."""
        retires = []
        with self._verrou:
            self._travaux[nouveau.id] = nouveau
            nombre = len(self._travaux)
            total = sum(t.taille for t in self._travaux.values())
            for travail in list(self._travaux.values()):
                if nombre <= TRAVAUX_GARDES and total <= TRAVAUX_OCTETS:
                    break
                if travail is nouveau or not travail.fini.is_set():
                    continue
                nombre -= 1
                total -= travail.taille
                retires.append(self._travaux.pop(travail.id))
        for travail in retires:
            travail.abandonner()

    def interrompre_tout(self) -> None:
        with self._verrou:
            en_cours = [t for t in self._travaux.values() if not t.fini.is_set()]
        for travail in en_cours:
            travail.arreter(Etat.INTERROMPU, GRACE_EXTINCTION)
        echeance = time.monotonic() + GRACE_EXTINCTION + 0.5
        for travail in en_cours:
            travail.fini.wait(max(0.0, echeance - time.monotonic()))


# --- Texte, images, PDF -------------------------------------------------------------


def _decoder(octets: bytes) -> str:
    """Chaque octet illisible devient un caractere, reversible : les comptes
    d'octets restent exacts. `_propre` avant de rendre."""
    return octets.decode("utf-8", "surrogateescape")


def _propre(texte: str) -> str:
    return _DEMI_CODETS.sub("�", texte)


def _borner(texte: str, maximum: int) -> str:
    """`texte` en `maximum` caracteres au plus, marque comprise s'il a fallu couper."""
    if len(texte) <= maximum:
        return texte
    return texte[: maximum - len(_COUPE)] + _COUPE


def _json(objet: object) -> bytes:
    texte = json.dumps(objet, ensure_ascii=False, separators=(",", ":"))
    return texte.encode("utf-8", "replace")


def _lignes(flux: BinaryIO) -> Iterator[tuple[str, set[bytes], int]]:
    """Debut de chaque ligne sans sa fin, ses fins (vide pour la derniere, `\\r` seul
    compris) et ses octets illisibles.

    Une ligne sans fin est parcourue par morceaux : seul son debut est garde.
    """
    # De quoi depasser la borne de `_tranche`, BOM compris ; le premier morceau y suffit.
    borne = LIGNE_CARACTERES + 2
    decodeur = codecs.getincrementaldecoder("utf-8")("surrogateescape")
    debut, veille, retours, illisibles = "", b"", 0, 0
    while morceau := flux.readline(MORCEAU):
        if b"\0" in morceau:
            raise Refuse(Erreur.PAS_DU_TEXTE, "le fichier contient un octet nul")
        # `\r\n` peut etre a cheval sur deux morceaux.
        bout = veille + morceau[-2:]
        fin = next((f for f in (b"\r\n", b"\n") if bout.endswith(f)), b"")
        veille = morceau[-1:]
        texte = decodeur.decode(morceau)
        debut = debut or texte.removesuffix(fin.decode())[:borne]
        retours += morceau.count(b"\r")
        # `ignore` retire les octets illisibles : bien plus rapide que les chercher.
        illisibles += len(texte) - len(texte.encode("utf-8", "ignore").decode())
        if fin:
            seul = retours > (fin == b"\r\n")
            yield debut, {fin, b"\r"} if seul else {fin}, illisibles
            debut, retours, illisibles = "", 0, 0
    # Un caractere inacheve a la fin du fichier.
    texte = decodeur.decode(b"", final=True)
    if debut := (debut + texte)[:borne]:
        yield debut, {b"\r"} if retours else {b""}, illisibles + len(texte)


def _tranche(flux: BinaryIO, debut: int, lignes: int) -> dict[str, Any]:
    rendues: list[str] = []
    place = TEXTE_CARACTERES
    reste = bom = False
    illisibles = 0
    fins = {b""}
    for numero, (texte, siennes, abimes) in enumerate(_lignes(flux), start=1):
        if numero == 1 and texte.startswith("\ufeff"):
            bom, texte = True, texte.removeprefix("\ufeff")
        fins |= siennes
        if numero < debut:
            continue
        coupee = len(texte) > LIGNE_CARACTERES
        texte = (
            _propre(texte[:LIGNE_CARACTERES])
            + (_LIGNE_COUPEE if coupee else "")
            + ("\n" if siennes & {b"\n", b"\r\n"} else "")
        )
        if len(rendues) == lignes or len(texte) > place:
            reste = True
            break
        rendues.append(texte)
        place -= len(texte)
        illisibles += abimes
    fins -= {b""}
    forme = "lf" if fins <= {b"\n"} else "crlf" if fins == {b"\r\n"} else "melangees"
    return {
        "type": "texte",
        "texte": "".join(rendues),
        "debut": debut,
        "fin": debut + len(rendues) - 1,
        "reste": reste,
        "illisibles": illisibles,
        "fins": forme,
        "bom": bom,
    }


def _format(tete: bytes) -> str | None:
    """Format d'apres la signature, jamais d'apres le nom ; None : du texte, sans doute."""
    for signature, format_ in _SIGNATURES:
        if tete.startswith(signature):
            return format_
    if tete[:4] == b"RIFF" and tete[8:12] == b"WEBP":
        return "webp"
    if tete[:2] == b"BM" and tete[6:10] == b"\0\0\0\0":
        return "bmp"
    return _FTYP.get(tete[8:12]) if tete[4:8] == b"ftyp" else None


class Convertisseur:
    """Outils externes de `lire`. Le fichier leur arrive par l'entree standard, deja
    ouvert et verifie : son nom n'est jamais un argument."""

    def __init__(self, source: int, entree: str, processus_max: int) -> None:
        self._source = source
        self._entree = entree
        self._processus_max = processus_max
        self._echeance = time.monotonic() + DELAI_FICHIER

    def _outil(
        self, noms: Sequence[str], paquet: str, arguments: Sequence[str], maximum: int
    ) -> bytes | None:
        """Sortie de l'outil, ou None s'il echoue ou depasse `maximum` octets."""
        nom = next((n for n in noms if shutil.which(n)), None)
        if nom is None:
            raise Refuse(Erreur.OUTIL_ABSENT, f"paquet a reinstaller : {paquet}")
        os.lseek(self._source, 0, os.SEEK_SET)
        processus = subprocess.Popen(
            _sous_plafonds(self._processus_max, [nom, *arguments]),
            stdin=self._source,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd="/",
            env=_environnement(),
            start_new_session=True,
        )
        lu = bytearray()
        try:
            with processus.stdout as tube:
                sonde = select.poll()
                sonde.register(tube, select.POLLIN)
                while True:
                    if not sonde.poll(max(0.0, self._restant()) * 1000):
                        raise Refuse(Erreur.DELAI, f"{nom} : trop long")
                    morceau = os.read(tube.fileno(), MORCEAU)
                    if not morceau:
                        break
                    lu += morceau
                    if len(lu) > maximum:
                        return None
            code = processus.wait(max(0.0, self._restant()))
        except subprocess.TimeoutExpired:
            raise Refuse(Erreur.DELAI, f"{nom} : trop long") from None
        finally:
            if processus.returncode is None:
                _signaler(processus.pid, signal.SIGKILL)
                processus.wait()
        return bytes(lu) if code == 0 else None

    def _restant(self) -> float:
        return self._echeance - time.monotonic()

    def _poppler(self, nom: str, *arguments: str, maximum: int) -> bytes | None:
        return self._outil((nom,), "poppler-utils", arguments, maximum)

    def _magick(self, *arguments: str, maximum: int) -> bytes | None:
        limites = ("-limit", "memory", "256MiB", "-limit", "map", "512MiB")
        return self._outil(
            ("magick", "convert"), "imagemagick", [*limites, *arguments], maximum
        )

    def nombre_pages(self) -> int | None:
        """None si l'outil ne sait pas le dire."""
        if self._entree in ("png", "jpeg", "bmp"):
            return 1
        if self._entree == "pdf":
            infos = self._poppler("pdfinfo", "/dev/stdin", maximum=MIO)
            motif = rb"^Pages:\s+([0-9]{1,9})$"
        else:
            # `%n` est ecrit une fois par image.
            infos = self._magick(
                *("-ping", f"{self._entree}:-", "-format", "%n\n", "info:-"),
                maximum=MIO,
            )
            motif = rb"\A([0-9]{1,9})$"
        trouve = re.search(motif, infos or b"", re.MULTILINE)
        return int(trouve[1]) if trouve else None

    def texte_pdf(self) -> bytes:
        texte = self._poppler(
            *("pdftotext", "-enc", "UTF-8", "/dev/stdin", "-"), maximum=TEXTE_PDF_MAX
        )
        if texte is None:
            detail = "PDF illisible, protege ou au texte trop long"
            raise Refuse(Erreur.PAS_DU_TEXTE, detail)
        return texte.replace(b"\f", b"\n").replace(b"\0", b"")

    def page(self, numero: int) -> tuple[str, bytes]:
        """Format et octets de la page, en PNG si elle tient dans `IMAGE_MAX`."""
        for format_, cote, qualite in _ESSAIS_IMAGE:
            if self._entree == "pdf":
                donnees = self._poppler(
                    *("pdftoppm", "-f", str(numero), "-l", str(numero)),
                    *("-scale-to", str(cote), f"-{format_}", "/dev/stdin"),
                    maximum=IMAGE_MAX,
                )
            else:
                donnees = self._magick(
                    *(f"{self._entree}:-[{numero - 1}]", "-auto-orient"),
                    *("-resize", f"{cote}x{cote}>", "-background", "white", "-strip"),
                    *(("-alpha", "remove") if format_ == "jpeg" else ()),
                    *("-quality", str(qualite), f"{format_}:-"),
                    maximum=IMAGE_MAX,
                )
            if donnees and _format(donnees[:16]) == format_:
                return format_, donnees
        raise Refuse(Erreur.PAS_DU_TEXTE, f"page {numero} illisible ou irreductible")


# --- Requetes -----------------------------------------------------------------------


_CHAMPS: dict[str, dict[str, type]] = {
    "executer": {"commande": str, "dossier": str, "attente": int},
    "suivre": {"travail": str, "attente": int, "arreter": bool},
    "lire": {"chemin": str, "debut": int, "lignes": int, "pages": str},
    "ecrire": {"chemin": str, "contenu": str},
    "remplacer": {"chemin": str, "ancien": str, "nouveau": str, "tout": bool},
}
_FACULTATIFS = ("travail", "pages")


def _exiger(condition: bool, detail: str) -> None:
    if not condition:
        raise Refuse(Erreur.ARGUMENT_INVALIDE, detail)


def _objet_sans_doublon(paires: list[tuple[str, Any]]) -> dict[str, Any]:
    objet = dict(paires)
    if len(objet) != len(paires):
        raise ValueError("cle en double")
    return objet


def _refuser_flottant(_: str) -> None:
    raise ValueError("flottant")


def _decoder_requete(ligne: bytes) -> tuple[str, dict[str, Any]]:
    try:
        requete = json.loads(
            ligne.decode("utf-8"),
            object_pairs_hook=_objet_sans_doublon,
            parse_float=_refuser_flottant,
            parse_constant=_refuser_flottant,
        )
    except ValueError, RecursionError:
        raise Refuse(Erreur.ARGUMENT_INVALIDE, "requete illisible") from None
    _exiger(isinstance(requete, dict), "requete illisible")
    op = requete.pop("op", None)
    _exiger(isinstance(op, str) and op in _CHAMPS, "operation inconnue")
    champs = _CHAMPS[op]
    _exiger(requete.keys() <= champs.keys(), "champ inconnu")
    for nom, attendu in champs.items():
        if nom not in requete:
            _exiger(nom in _FACULTATIFS, f"champ absent : {nom}")
            continue
        valeur = requete[nom]
        # `type` et non `isinstance` : un booleen n'est pas un entier.
        _exiger(type(valeur) is attendu, f"mauvais type : {nom}")
        if attendu is str:
            _exiger(not _DEMI_CODETS.search(valeur), f"texte invalide : {nom}")
        if nom in ("chemin", "dossier"):
            _exiger(
                valeur.startswith("/")
                and "\0" not in valeur
                and len(valeur.encode("utf-8")) <= CHEMIN_MAX,
                f"{nom} : chemin absolu attendu",
            )
        if nom == "attente":
            _exiger(0 <= valeur <= ATTENTE_MAX, f"attente : 0 a {ATTENTE_MAX}")
    return op, requete


def _intervalle_pages(pages: str) -> tuple[int, int]:
    trouve = _PAGES.fullmatch(pages)
    _exiger(trouve is not None, "pages : « N » ou « N-M »")
    premiere = int(trouve[1])
    derniere = int(trouve[2] or premiere)
    _exiger(0 <= derniere - premiere < PAGES_MAX, f"pages : 1 a {PAGES_MAX} a la fois")
    return premiere, derniere


class Executeur:
    def __init__(
        self, travaux: Travaux, versions: Versions, eteindre: Callable[[], None]
    ) -> None:
        self._travaux = travaux
        self._versions = versions
        self._eteindre = eteindre
        # Deux `remplacer` du meme fichier en parallele : sans lui, l'un serait perdu.
        self._ecriture = threading.Lock()

    def traiter(
        self, ligne: bytes, connexion: socket.socket
    ) -> tuple[dict[str, Any], Callable[[], None] | None]:
        """Reponse, et ce qu'il faut faire une fois qu'elle est envoyee."""
        op, champs = _decoder_requete(ligne)
        if op == "suivre" and champs.get("travail") == "tous":
            _exiger(champs["arreter"], "travail « tous » : seulement avec arreter")
            return {"redemarrage": True}, self._eteindre
        attendre = (connexion,) if op in ("executer", "suivre") else ()
        return getattr(self, f"_{op}")(*attendre, **champs), None

    # -- Travaux --

    def _executer(
        self, connexion: socket.socket, commande: str, dossier: str, attente: int
    ) -> dict[str, Any]:
        _exiger(
            1 <= len(commande) <= COMMANDE_MAX
            and len(commande.encode("utf-8")) <= COMMANDE_OCTETS_MAX
            and "\0" not in commande,
            f"commande : 1 a {COMMANDE_MAX} caracteres, sans octet nul",
        )
        if not os.path.isdir(dossier):
            raise Refuse(Erreur.INTROUVABLE, f"dossier absent : {dossier}")
        travail = self._travaux.lancer(commande, dossier)
        self._patienter(travail, attente, connexion)
        # L'objet avant les extraits : un travail dit fini a toute sa sortie.
        objet = travail.objet(_restants())
        debut, fin, omis = travail.extraits(4000, 20_000)
        return {"travail": objet, "debut": debut, "fin": fin, "omis": omis}

    def _suivre(
        self,
        connexion: socket.socket,
        attente: int,
        arreter: bool,
        travail: str | None = None,
    ) -> dict[str, Any]:
        if travail is None:
            _exiger(not arreter, "arreter : quel travail ?")
            restants = _restants()
            objets = []
            for t in self._travaux.derniers():
                # Seule la liste montre la commande : la coupe n'est marquee que la.
                commande = _borner(t.commande, COMMANDE_RENDUE_MAX)
                objets.append({**t.objet(restants), "commande": commande})
            return {"travaux": objets}
        _exiger(_IDENTIFIANT.fullmatch(travail) is not None, "identifiant invalide")
        suivi = self._travaux.trouver(travail)
        if arreter:
            suivi.arreter()
            # Le temps que l'arret aboutisse : la reponse dit alors l'etat final.
            attente = max(attente, int(GRACE_ARRET + GRACE_MORT) + 1)
        self._patienter(suivi, attente, connexion)
        objet = suivi.objet(_restants())
        _, fin, omis = suivi.extraits(0, 8000)
        return {"travail": objet, "fin": fin, "omis": omis}

    def _patienter(
        self, travail: Travail, attente: int, connexion: socket.socket
    ) -> None:
        """Attend la fin du travail, le delai, ou le depart du client (sa place parmi
        les connexions est alors rendue ; le travail continue)."""
        echeance = time.monotonic() + attente
        sonde = select.poll()
        # Aucun evenement demande : POLLHUP est toujours signale (poll(2)).
        sonde.register(connexion, 0)
        while not travail.fini.wait(min(1.0, max(0.0, echeance - time.monotonic()))):
            if time.monotonic() >= echeance or sonde.poll(0):
                return

    # -- Fichiers --

    def _lire(
        self, chemin: str, debut: int, lignes: int, pages: str | None = None
    ) -> dict[str, Any]:
        _exiger(debut >= 1, "debut : 1 au moins")
        _exiger(1 <= lignes <= LIGNES_MAX, f"lignes : 1 a {LIGNES_MAX}")
        premiere, derniere = (1, 1) if pages is None else _intervalle_pages(pages)
        descripteur = _ouvrir_regulier(chemin)
        with open(descripteur, "rb") as fichier:
            tete = b""
            # Certains fichiers de `/proc` ne se lisent qu'en sequence.
            with contextlib.suppress(OSError):
                tete = os.pread(descripteur, 16, 0)
            entree = _format(tete)
            if entree is None:
                _exiger(pages is None, "pages : ni un PDF, ni une image")
                return {**_tranche(fichier, debut, lignes), "pages": None}
            outils = Convertisseur(descripteur, entree, self._travaux.processus_max)
            nombre = outils.nombre_pages()
            if entree == "pdf" and pages is None:
                texte = io.BytesIO(outils.texte_pdf())
                return {**_tranche(texte, debut, lignes), "pages": nombre}
            seule = entree != "pdf" and nombre in (None, 1)
            _exiger(pages is None or not seule, "pages : l'image n'en a qu'une")
            if nombre is not None:
                _exiger(premiere <= nombre, f"le document a {nombre} pages")
                derniere = min(derniere, nombre)
            images = []
            for numero in range(premiere, derniere + 1):
                format_, donnees = outils.page(numero)
                encodees = base64.b64encode(donnees).decode("ascii")
                page = None if seule else numero
                images.append({"format": format_, "donnees": encodees, "page": page})
        return {"type": "images", "images": images, "pages": None if seule else nombre}

    def _insister(
        self, chemin: str, tenter: Callable[[str], dict[str, Any] | None]
    ) -> dict[str, Any]:
        """Bilan de `tenter`, qui rend None si le fichier a change entre sa lecture et
        son remplacement : poser quand meme perdrait ce qu'un script y a ecrit."""
        if not self._ecriture.acquire(timeout=DELAI_RESEAU):
            raise Refuse(Erreur.OCCUPE, "une autre ecriture dure")
        try:
            for _ in range(ESSAIS_ECRITURE):
                # Le lien est suivi : c'est sa cible qui est remplacee, pas lui.
                if bilan := tenter(os.path.realpath(chemin)):
                    return bilan
        finally:
            self._ecriture.release()
        detail = "le fichier change sans cesse, il est laisse tel quel"
        raise Refuse(Erreur.OCCUPE, detail)

    def _ecrire(self, chemin: str, contenu: str) -> dict[str, Any]:
        octets = contenu.encode("utf-8")
        if len(octets) > CONTENU_MAX:
            raise Refuse(Erreur.TROP_GRAND, f"contenu : {CONTENU_MAX} octets au plus")
        if chemin.endswith("/"):
            raise Refuse(Erreur.PAS_UN_FICHIER, "le chemin designe un repertoire")

        def tenter(reel: str) -> dict[str, Any] | None:
            try:
                source = _ouvrir_regulier(reel)
            except FileNotFoundError:
                os.makedirs(os.path.dirname(reel), exist_ok=True)
                neuf = {"version": None, "sans_version": "neuf"}
                return neuf if _poser(reel, octets, None) else None
            with open(source, "rb"):
                avant = os.fstat(source)
                identique = (
                    avant.st_size == len(octets)
                    and b"".join(_morceaux(source, len(octets) + 1)) == octets
                )
                return self._remplacer_contenu(reel, source, avant, octets, identique)

        return {"taille": len(octets), **self._insister(chemin, tenter)}

    def _remplacer(
        self, chemin: str, ancien: str, nouveau: str, tout: bool
    ) -> dict[str, Any]:
        cherche, pose = ancien.encode("utf-8"), nouveau.encode("utf-8")
        _exiger(bool(cherche), "ancien : vide")
        if max(len(cherche), len(pose)) > CONTENU_MAX:
            detail = f"ancien, nouveau : {CONTENU_MAX} octets au plus"
            raise Refuse(Erreur.TROP_GRAND, detail)

        def tenter(reel: str) -> dict[str, Any] | None:
            source = _ouvrir_regulier(reel)
            with open(source, "rb"):
                avant = os.fstat(source)
                contenu = _lire_borne(source, CONTENU_MAX)
                _exiger_texte(contenu)
                octets, nombre = _substituer(contenu, cherche, pose, tout)
                bilan = self._remplacer_contenu(
                    reel, source, avant, octets, octets == contenu
                )
            return bilan and {"remplacements": nombre, **bilan}

        return self._insister(chemin, tenter)

    def _remplacer_contenu(
        self,
        reel: str,
        source: int,
        avant: os.stat_result,
        octets: bytes,
        identique: bool,
    ) -> dict[str, Any] | None:
        """Version d'abord : si elle echoue, le fichier n'est pas touche."""
        if identique:
            return {"version": None, "sans_version": "identique"}
        if avant.st_size > VERSION_FICHIER_MAX:
            sans = {"version": None, "sans_version": "trop_grand"}
            return sans if _poser(reel, octets, avant) else None
        version = self._versions.garder(reel, source, avant)
        pose = False
        try:
            pose = _poser(reel, octets, avant)
        finally:
            if not pose:
                with contextlib.suppress(OSError):
                    version.unlink()
        if not pose:
            return None
        with contextlib.suppress(OSError):
            self._versions.purger(version)
        return {"version": str(version), "sans_version": None}


def _exiger_texte(contenu: bytes) -> None:
    try:
        contenu.decode("utf-8")
    except UnicodeDecodeError:
        raise Refuse(Erreur.PAS_DU_TEXTE, "le fichier n'est pas en UTF-8") from None
    if b"\0" in contenu:
        raise Refuse(Erreur.PAS_DU_TEXTE, "le fichier contient un octet nul")


def _substituer(
    contenu: bytes, cherche: bytes, pose: bytes, tout: bool
) -> tuple[bytes, int]:
    """Contenu modifie, et nombre de remplacements.

    `lire` ne montre pas les `\\r` : s'il y en a, la recherche ignore la forme des fins
    de ligne. Seuls les passages remplaces sont reconstruits ; le texte pose prend leurs
    fins de ligne, a defaut la plus frequente du fichier.
    """
    texte = contenu
    if b"\r" in contenu:
        texte, cherche, pose = (
            octets.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            for octets in (contenu, cherche, pose)
        )
    position = texte.find(cherche)
    if position < 0:
        raise Refuse(Erreur.ANCIEN_ABSENT, "ancien ne figure pas")
    if not tout and texte.find(cherche, position + 1) >= 0:
        raise Refuse(Erreur.ANCIEN_MULTIPLE, "ancien figure plusieurs fois")
    nombre = texte.count(cherche) if tout else 1
    if nombre > REMPLACEMENTS_MAX:
        detail = f"ancien figure {nombre} fois, {REMPLACEMENTS_MAX} au plus"
        raise Refuse(Erreur.TROP_GRAND, detail)
    doubles = contenu.count(b"\r\n")
    comptes = {fin: contenu.count(fin) - doubles for fin in (b"\n", b"\r")}
    comptes[b"\r\n"] = doubles
    rendu = bytearray()
    # Jusqu'ou `contenu` et `texte` sont traites.
    fait = vu = 0
    for _ in range(nombre):
        position = texte.find(cherche, vu)
        debut = _avancer(contenu, fait, position - vu)
        rendu += contenu[fait:debut]
        fait, vu = _avancer(contenu, debut, len(cherche)), position + len(cherche)
        fins = _FIN_DE_LIGNE.finditer(contenu, debut, fait)
        fin = max(comptes, key=comptes.get)
        # Ligne a ligne : une liste couterait des dizaines de fois le texte.
        for ligne in io.BytesIO(pose):
            if ligne.endswith(b"\n"):
                fin = trouvee[0] if (trouvee := next(fins, None)) else fin
                ligne = ligne[:-1] + fin
            rendu += ligne
        if len(rendu) > CONTENU_MAX:
            break
    rendu += contenu[fait:]
    if len(rendu) > CONTENU_MAX:
        raise Refuse(Erreur.TROP_GRAND, f"resultat : {CONTENU_MAX} octets au plus")
    return bytes(rendu), nombre


def _avancer(contenu: bytes, place: int, nombre: int) -> int:
    """Position a `nombre` octets de `place`, un `\\r\\n` comptant pour un seul."""
    while nombre:
        fin = place + nombre
        if contenu[fin - 1 : fin + 1] == b"\r\n":
            fin += 1
        nombre -= fin - place - contenu.count(b"\r\n", place, fin)
        place = fin
    return place


# --- Connexions ---------------------------------------------------------------------


def _reponse_refus(erreur: Erreur, detail: str) -> bytes:
    detail = _borner(detail, DETAIL_MAX)
    return _json({"ok": False, "erreur": erreur, "detail": detail}) + b"\n"


def _recevoir(connexion: socket.socket) -> bytes | None:
    """La ligne de requete, ou None si elle n'arrive pas entiere : rien n'est execute."""
    recu = bytearray()
    echeance = time.monotonic() + 2 * DELAI_RESEAU
    while time.monotonic() < echeance:
        morceau = connexion.recv(MORCEAU)
        if not morceau:
            return None
        recu += morceau
        if len(recu) > REQUETE_MAX:
            raise Refuse(Erreur.TROP_GRAND, f"requete : {REQUETE_MAX} octets au plus")
        if b"\n" in morceau:
            _exiger(recu.index(b"\n") == len(recu) - 1, "une seule ligne attendue")
            return bytes(recu[:-1])
    return None


class Service:
    def __init__(self, executeur: Executeur) -> None:
        self._executeur = executeur
        self._places = threading.BoundedSemaphore(CONNEXIONS_MAX)

    def accueillir(self, connexion: socket.socket) -> None:
        """Le fil d'abord, l'accueil ensuite : un client accueilli sera servi."""
        connexion.settimeout(DELAI_RESEAU)
        if self._places.acquire(blocking=False):
            try:
                threading.Thread(
                    target=self._servir, args=(connexion,), daemon=True
                ).start()
                return
            except RuntimeError:
                self._places.release()
        # Depuis la boucle d'ecoute : ne jamais y attendre un client.
        connexion.setblocking(False)
        with contextlib.suppress(OSError):
            connexion.send(_reponse_refus(Erreur.OCCUPE, "trop d'appels a la fois"))
        connexion.close()

    def _servir(self, connexion: socket.socket) -> None:
        ensuite = None
        try:
            with connexion:
                connexion.sendall(_json({"v": VERSION_PROTOCOLE}) + b"\n")
                reponse, ensuite = self._repondre(connexion)
                if reponse is not None:
                    connexion.sendall(reponse)
        except OSError:
            # Le client est parti : un travail lance continue.
            pass
        finally:
            self._places.release()
            if ensuite is not None:
                ensuite()

    def _repondre(
        self, connexion: socket.socket
    ) -> tuple[bytes | None, Callable[[], None] | None]:
        ligne = b""
        try:
            ligne = _recevoir(connexion)
            if ligne is None:
                return None, None
            reponse, ensuite = self._executeur.traiter(ligne, connexion)
            charge = _json({"ok": True, **reponse})
            if len(charge) > REPONSE_MAX:
                detail = f"reponse de plus de {REPONSE_MAX} octets, non envoyee ; "
                detail += "l'action a pu avoir lieu"
                raise Refuse(Erreur.TROP_GRAND, detail)
            return charge + b"\n", ensuite
        except Exception as erreur:
            if isinstance(erreur, OSError):
                if not ligne:
                    raise
                refus = _refus_os(erreur)
            elif isinstance(erreur, Refuse):
                # Une copie : `erreur` retiendrait sa pile, donc requete et fichier.
                refus = Refuse(erreur.erreur, erreur.detail)
            else:
                refus = Refuse(Erreur.INTERNE, type(erreur).__name__)
            if refus.erreur is Erreur.INTERNE:
                traceback.print_exc()
            return _reponse_refus(refus.erreur, refus.detail), None

    def attendre_les_reponses(self, delai: float) -> None:
        """Laisse partir les reponses en cours, sans dependre d'elles."""
        echeance = time.monotonic() + delai
        for _ in range(CONNEXIONS_MAX):
            self._places.acquire(timeout=max(0.0, echeance - time.monotonic()))


# --- Processus ----------------------------------------------------------------------


def _servir(ecoute: socket.socket, laisse: int, options: argparse.Namespace) -> int:
    """Boucle d'ecoute, jusqu'a SIGTERM, `tous` ou la mort du pere (`laisse` se ferme)."""
    reveil, alarme = os.pipe()
    os.set_blocking(alarme, False)

    def eteindre(*_: object) -> None:
        with contextlib.suppress(BlockingIOError):
            os.write(alarme, b".")

    signal.signal(signal.SIGTERM, eteindre)
    signal.signal(signal.SIGINT, eteindre)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, _SIGNAUX)

    # Un echec ici se dirait en boucle de redemarrages : chaque travail se passe de
    # repertoire s'il le faut (`Travail._ouvrir_sortie`).
    with contextlib.suppress(OSError):
        options.travaux.mkdir(parents=True, exist_ok=True)
    # Vide au demarrage ; recoit aussi les fils perdus (`threading.excepthook`). Retire
    # puis cree : un FIFO pose a ce nom bloquerait une simple ouverture.
    with contextlib.suppress(OSError):
        journal = options.travaux / ".sophia-executeur.log"
        journal.unlink(missing_ok=True)
        sys.stderr = open(journal, "x", buffering=1, encoding="utf-8")  # noqa: SIM115
    travaux = Travaux(options.travaux, options.processus)
    service = Service(Executeur(travaux, Versions(options.versions), eteindre))

    ecoute.setblocking(False)
    sonde = select.poll()
    for descripteur in (ecoute.fileno(), reveil, laisse):
        sonde.register(descripteur, select.POLLIN)
    while {descripteur for descripteur, _ in sonde.poll()} == {ecoute.fileno()}:
        try:
            connexion, _ = ecoute.accept()
        except BlockingIOError:
            continue
        except OSError:
            # EMFILE, ENOMEM : la connexion reste en file, on y revient.
            time.sleep(0.1)
            continue
        service.accueillir(connexion)
    travaux.interrompre_tout()
    service.attendre_les_reponses(0.3)
    return 0


def _veiller(fils: int) -> int:
    """PID 1 : recolte tout ce qui meurt sous lui et relaie l'arret.

    Les signaux restent bloques et se prennent par `sigtimedwait` : bloques, le noyau
    les garde en attente meme pour PID 1 sans gestionnaire (mesure le 2026-12-27 sous
    `unshare --pid`, Linux 7.3 : SIGTERM relaye, sortie 0). Rend quand le fils meurt ;
    dans le conteneur, la sortie de PID 1 emporte tout le reste (pid_namespaces(7)).
    Un fils gele (SIGSTOP), ou sourd a l'arret, est tue : vivant mais muet, il ne
    serait jamais redemarre.
    """
    echeance = math.inf
    while True:
        # Un an au plus : `sigtimedwait` refuse l'infini (OverflowError).
        delai = min(max(0.0, echeance - time.monotonic()), 3e7)
        recu = signal.sigtimedwait(_SIGNAUX, delai)
        if recu is None:
            os.kill(fils, signal.SIGKILL)
            echeance = math.inf
            continue
        if recu.si_signo != signal.SIGCHLD:
            os.kill(fils, signal.SIGTERM)
            echeance = min(echeance, time.monotonic() + DELAI_EXTINCTION)
            continue
        while True:
            pid, statut = os.waitpid(-1, os.WNOHANG | os.WUNTRACED)
            if pid == 0:
                break
            if pid != fils:
                continue
            if os.WIFSTOPPED(statut):
                os.kill(fils, signal.SIGKILL)
                continue
            code = os.waitstatus_to_exitcode(statut)
            return code if code >= 0 else 128 - code


_SIGNAUX = frozenset({signal.SIGCHLD, signal.SIGTERM, signal.SIGINT})


def _prise(chemin: str | None) -> socket.socket:
    """Socket a l'ecoute : `--prise`, sinon le descripteur 3 passe par systemd."""
    if chemin is not None:
        with contextlib.suppress(FileNotFoundError):
            if stat.S_ISSOCK(os.lstat(chemin).st_mode):
                os.unlink(chemin)
        ecoute = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ecoute.bind(chemin)
        os.chmod(chemin, 0o660)
        ecoute.listen(CONNEXIONS_MAX)
        return ecoute
    if os.environ.get("LISTEN_FDS") != "1":
        raise ValueError("ni --prise, ni socket passee (LISTEN_FDS=1)")
    ecoute = socket.socket(fileno=3)
    ecoute.set_inheritable(False)
    if ecoute.family != socket.AF_UNIX or not ecoute.getsockopt(
        socket.SOL_SOCKET, socket.SO_ACCEPTCONN
    ):
        raise ValueError("le descripteur 3 n'est pas une socket Unix a l'ecoute")
    return ecoute


def main(arguments: Sequence[str] | None = None) -> int:
    analyseur = argparse.ArgumentParser(prog="espace_interne")
    analyseur.add_argument("--prise", help="socket a creer, au lieu du descripteur 3")
    analyseur.add_argument("--travaux", type=Path, default=Path("/travaux"))
    analyseur.add_argument("--versions", type=Path, default=Path("/versions"))
    # RLIMIT_NPROC compte tous les processus et fils de l'uid, pas ceux du travail :
    # hors du conteneur, une session ordinaire depasse deja 300 et toute commande echoue.
    analyseur.add_argument(
        "--processus",
        type=int,
        default=PROCESSUS_MAX,
        help="RLIMIT_NPROC des travaux ; 0 : inchange (hors conteneur)",
    )
    options = analyseur.parse_args(arguments)
    options.travaux = options.travaux.absolute()
    options.versions = options.versions.absolute()
    try:
        ecoute = _prise(options.prise)
    except (OSError, ValueError) as erreur:
        print(f"espace_interne : {erreur}", file=sys.stderr)
        return 2
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    # Bloques avant la bifurcation : aucun signal ne se perd entre les deux.
    signal.pthread_sigmask(signal.SIG_BLOCK, _SIGNAUX)
    laisse, tenue = os.pipe()
    fils = os.fork()
    if fils == 0:
        code = 1
        try:
            os.close(tenue)
            code = _servir(ecoute, laisse, options)
        except BaseException:  # noqa: BLE001 - le fils ne remonte jamais dans `main`.
            traceback.print_exc()
        finally:
            # Sans attendre les fils d'execution, dont certains suivent un tube ouvert.
            os._exit(code)
    os.close(laisse)
    ecoute.close()
    return _veiller(fils)


if __name__ == "__main__":
    sys.exit(main())
