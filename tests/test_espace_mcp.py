"""Serveur MCP de l'espace de travail (P1) : ce que voient le moteur et l'espace.

Les bancs sont ecrits depuis le contrat P1 (§3, §4, §5 n° 1 a 10) et le protocole
interne, pas depuis le code. L'espace est un faux executeur, dans ce processus, au
bout d'une vraie socket Unix ; le moteur est un vrai flux stdio.

Les bancs `arbitrage` portent les decisions (a) et (b) de la fin du registre
sophia-agir : fins de ligne normalisees, et toute coupe est dite. Depuis U1, le serveur
ne coupe plus rien lui-meme.
Les bancs `h7`, `h9`, `h10`, `h11`, `u1`, `u5`, `u6`, `w2` et `w3` portent les correctifs
du meme nom.
"""

import base64
import copy
import json
import os
import queue
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from contextlib import suppress
from pathlib import Path

import pytest

from sophia import espace_mcp

# Un fil d'appel qui meurt laisse le moteur sans reponse : c'est un echec.
pytestmark = pytest.mark.filterwarnings(
    "error::pytest.PytestUnhandledThreadExceptionWarning"
)

# Garde-fou des attentes : atteint seulement si le code teste ne repond pas.
DELAI = 10.0
SORTIE_MAX_S = 0.4
MIO = 1024 * 1024
ACCUEIL = b'{"v":1}\n'
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
CODES_ESPACE = (
    "argument_invalide",
    "occupe",
    "delai",
    "introuvable",
    "pas_un_fichier",
    "pas_du_texte",
    "trop_grand",
    "ancien_absent",
    "ancien_multiple",
    "travail_inconnu",
    "disque_plein",
    "outil_absent",
    "interne",
)

TRAVAIL = {
    "id": "t-1",
    "etat": "fini",
    "code": 0,
    "motif": None,
    "duree_ms": 1234,
    "taille": 6,
    "sortie": "/travaux/t-1/sortie",
    "commande": "echo salut",
    "perdu": 0,
    "ouverte": False,
    "restants": 0,
}


def _bloc_png(nom: bytes, donnees: bytes) -> bytes:
    somme = struct.pack(">I", zlib.crc32(nom + donnees))
    return struct.pack(">I", len(donnees)) + nom + donnees + somme


def _ihdr(largeur: int, hauteur: int) -> bytes:
    champs = struct.pack(">IIBBBBB", largeur, hauteur, 8, 0, 0, 0, 0)
    return _bloc_png(b"IHDR", champs)


IEND = _bloc_png(b"IEND", b"")


def _png(largeur: int = 8, hauteur: int = 8, poids: int = 0) -> bytes:
    """PNG gris entier ; avec `poids`, complete a cette taille par un bloc prive."""
    pixels = zlib.compress((b"\0" + b"\x80" * largeur) * hauteur)
    corps = PNG + _ihdr(largeur, hauteur) + _bloc_png(b"IDAT", pixels)
    if poids:
        reste = poids - len(corps) - len(IEND) - 12
        corps += _bloc_png(b"prVt", b"\n" * reste)
    return corps + IEND


def _segment(marqueur: int, donnees: bytes) -> bytes:
    return struct.pack(">BBH", 0xFF, marqueur, len(donnees) + 2) + donnees


def _sof(largeur: int, hauteur: int, marqueur: int = 0xC0) -> bytes:
    return _segment(marqueur, struct.pack(">BHHB3B", 8, hauteur, largeur, 1, 1, 17, 0))


APP0 = _segment(0xE0, b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0")
SOS = _segment(0xDA, b"\x01\x01\0\0\x3f\0")
EOI = b"\xff\xd9"


def _jpeg(largeur: int = 8, hauteur: int = 8, poids: int = 0) -> bytes:
    """Structure entiere d'un JPEG, de SOI a EOI ; les donnees n'y sont pas une image."""
    corps = b"\xff\xd8" + APP0 + _sof(largeur, hauteur) + SOS
    return corps + b"z" * max(3, poids - len(corps) - len(EOI)) + EOI


def _image(octets: bytes = _png(), forme: str = "png", page: int | None = None) -> dict:
    donnees = base64.b64encode(octets).decode("ascii")
    return {"format": forme, "donnees": donnees, "page": page}


# Un echange valide par forme de reponse : outil, arguments, reponse de l'espace.
ECHANGES = {
    "executer": (
        "executer",
        {"commande": "echo salut"},
        {"ok": True, "travail": TRAVAIL, "debut": "salut\n", "fin": "", "omis": 0},
    ),
    "suivre": (
        "suivre",
        {"travail": "t-1"},
        {"ok": True, "travail": TRAVAIL, "fin": "salut\n", "omis": 0},
    ),
    "suivre_liste": ("suivre", {}, {"ok": True, "travaux": [TRAVAIL]}),
    "suivre_tous": (
        "suivre",
        {"travail": "tous", "arreter": True},
        {"ok": True, "redemarrage": True},
    ),
    "lire": (
        "lire",
        {"chemin": "/partage/a"},
        {
            "ok": True,
            "type": "texte",
            "texte": "bonjour\n",
            "debut": 1,
            "fin": 1,
            "reste": False,
            "pages": None,
            "illisibles": 0,
            "fins": "lf",
            "bom": False,
        },
    ),
    "lire_images": (
        "lire",
        {"chemin": "/partage/a.pdf", "pages": "1-2"},
        {
            "ok": True,
            "type": "images",
            "images": [_image(page=1), _image(_jpeg(), "jpeg", 2)],
            "pages": 7,
        },
    ),
    "ecrire": (
        "ecrire",
        {"chemin": "/partage/a", "contenu": "x"},
        {"ok": True, "taille": 1, "version": None, "sans_version": "neuf"},
    ),
    "remplacer": (
        "remplacer",
        {"chemin": "/partage/a", "ancien": "x", "nouveau": "y"},
        {
            "ok": True,
            "remplacements": 2,
            "version": "/versions/partage/a/20261227T101112.000001",
            "sans_version": None,
        },
    ),
}


def _ligne(objet: object) -> bytes:
    return json.dumps(objet).encode() + b"\n"


# --- Faux executeur.


class FauxEspace:
    """Ecoute sur `chemin` et confie chaque connexion a `conduite(espace, prise)`."""

    def __init__(self, chemin: str, conduite) -> None:
        self.conduite = conduite
        self.requetes: list[bytes] = []
        self.connexions = 0
        self.liberer = threading.Event()
        self.arret = threading.Event()
        self._change = threading.Condition()
        self._prises: list[socket.socket] = []
        self._fils: list[threading.Thread] = []
        self._chemin = chemin
        self._ecoute = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._ecoute.bind(chemin)
        self._ecoute.listen(64)
        self._demarrer(self._accepter)

    def _demarrer(self, cible, *arguments) -> None:
        fil = threading.Thread(
            target=cible, args=arguments, name="faux-espace", daemon=True
        )
        self._fils.append(fil)
        fil.start()

    def _accepter(self) -> None:
        while True:
            try:
                prise, _ = self._ecoute.accept()
            except OSError:
                return
            with self._change:
                self.connexions += 1
                self._prises.append(prise)
                self._change.notify_all()
            self._demarrer(self._servir, prise)

    def _servir(self, prise: socket.socket) -> None:
        # Le client peut couper a tout moment : c'est permis par le protocole.
        with prise, suppress(OSError):
            self.conduite(self, prise)

    def recevoir(self, prise: socket.socket) -> bytes | None:
        """Une requete entiere, ou None si le client a coupe avant son `\\n`."""
        tampon = bytearray()
        while not tampon.endswith(b"\n"):
            morceau = prise.recv(MIO)
            if not morceau:
                return None
            tampon += morceau
        with self._change:
            self.requetes.append(bytes(tampon))
            self._change.notify_all()
        return bytes(tampon)

    def attendre(self, *, connexions: int = 0, requetes: int = 0) -> None:
        with self._change:
            assert self._change.wait_for(
                lambda: (
                    self.connexions >= connexions and len(self.requetes) >= requetes
                ),
                DELAI,
            ), f"{self.connexions} connexions, {len(self.requetes)} requetes"

    def fermer(self) -> None:
        self.arret.set()
        self.liberer.set()
        with suppress(OSError):
            self._ecoute.shutdown(socket.SHUT_RDWR)
        self._ecoute.close()
        for prise in self._prises:
            with suppress(OSError):
                prise.shutdown(socket.SHUT_RDWR)
        for fil in self._fils:
            fil.join(DELAI)
            assert not fil.is_alive()
        Path(self._chemin).unlink(missing_ok=True)


def _forme(requete: dict) -> str:
    if requete["op"] == "suivre":
        return {None: "suivre_liste", "tous": "suivre_tous"}.get(
            requete.get("travail"), "suivre"
        )
    if requete["op"] == "lire" and "pages" in requete:
        return "lire_images"
    return requete["op"]


def honnete(espace: FauxEspace, prise: socket.socket) -> None:
    """Repond juste ; la commande `long` attend `espace.liberer`."""
    prise.sendall(ACCUEIL)
    ligne = espace.recevoir(prise)
    if ligne is None:
        return
    requete = json.loads(ligne)
    if requete.get("commande") == "long":
        espace.liberer.wait(DELAI)
    prise.sendall(_ligne(ECHANGES[_forme(requete)][2]))


def repond(brut: bytes):
    """Accueille, lit la requete, rend `brut` et ferme."""

    def conduite(espace, prise):
        prise.sendall(ACCUEIL)
        if espace.recevoir(prise) is not None:
            prise.sendall(brut)

    return conduite


def accueille_par(brut: bytes):
    """Envoie `brut` au lieu de l'accueil, puis note ce que le client dirait."""

    def conduite(espace, prise):
        prise.sendall(brut)
        espace.recevoir(prise)

    return conduite


def goutte_a_goutte(avant: bytes):
    """Envoie `avant`, puis un octet toutes les 20 ms, sans jamais finir la ligne."""

    def conduite(espace, prise):
        if avant:
            prise.sendall(avant)
            espace.recevoir(prise)
        while not espace.arret.wait(0.02):
            prise.sendall(b" ")

    return conduite


# --- Moteur : le client MCP du banc.


class Canal:
    """Envoie des messages au serveur et range ses reponses par identifiant."""

    def __init__(self, vers, depuis) -> None:
        self.vers = vers
        self.lignes: list[bytes] = []
        self._file: queue.Queue = queue.Queue()
        self._recus: list[dict] = []
        self._depuis = depuis
        self._lecteur = threading.Thread(
            target=self._lire, name="faux-moteur", daemon=True
        )
        self._lecteur.start()

    def _lire(self) -> None:
        for ligne in self._depuis:
            self.lignes.append(ligne)
            self._file.put(ligne)
        self._file.put(None)

    def brut(self, octets: bytes) -> None:
        self.vers.write(octets)
        self.vers.flush()

    def envoyer(self, methode: str, ident=None, **parametres) -> None:
        message = {"jsonrpc": "2.0", "method": methode, "params": parametres}
        if ident is not None:
            message["id"] = ident
        self.brut(_ligne(message))

    def appeler(self, ident, outil: str, arguments: dict) -> None:
        self.envoyer("tools/call", ident, name=outil, arguments=arguments)

    def suivant(self, delai: float = DELAI) -> dict:
        try:
            ligne = self._file.get(timeout=delai)
        except queue.Empty:
            pytest.fail("aucune reponse du serveur")
        assert ligne is not None, "le serveur a ferme sa sortie"
        message = json.loads(ligne)
        assert message["jsonrpc"] == "2.0"
        return message

    def reponse(self, ident) -> dict:
        """La reponse a `ident`, type compris (1 n'est pas "1") ; garde les autres."""

        def la_sienne(message):
            return type(message["id"]) is type(ident) and message["id"] == ident

        for message in self._recus:
            if la_sienne(message):
                self._recus.remove(message)
                return message
        while not la_sienne(message := self.suivant()):
            self._recus.append(message)
        return message

    def resultat(self, ident) -> dict:
        return self.reponse(ident)["result"]

    def rien_d_autre(self) -> None:
        """Aucun message en attente : la prochaine ligne repond a notre `ping`."""
        assert self._recus == []
        ident = f"sentinelle-{secrets.token_hex(4)}"
        self.envoyer("ping", ident)
        assert self.suivant() == {"jsonrpc": "2.0", "id": ident, "result": {}}

    def fin_de_lecture(self) -> None:
        self._lecteur.join(DELAI)
        assert not self._lecteur.is_alive()
        self._depuis.close()


class Moteur(Canal):
    """Serveur dans ce processus : ses delais se reduisent par `monkeypatch`."""

    def __init__(self, chemin: str) -> None:
        self._avant = set(threading.enumerate())
        entree, vers = os.pipe()
        depuis, sortie = os.pipe()
        self._entree = os.fdopen(entree, "rb")
        self._sortie = os.fdopen(sortie, "wb")
        super().__init__(os.fdopen(vers, "wb"), os.fdopen(depuis, "rb"))
        serveur = espace_mcp.Serveur(self._sortie, chemin)
        self._serveur = threading.Thread(
            target=serveur.servir, args=(self._entree,), name="faux-moteur", daemon=True
        )
        self._serveur.start()

    def attendre_appels(self) -> None:
        """Joint les fils d'appel du serveur : plus rien ne peut arriver d'eux."""
        for fil in set(threading.enumerate()) - self._avant:
            if not fil.name.startswith("faux-"):
                fil.join(DELAI)
                assert not fil.is_alive()

    def fermer(self) -> None:
        self.vers.close()
        self._serveur.join(DELAI)
        assert not self._serveur.is_alive()
        self.attendre_appels()
        self._entree.close()
        self._sortie.close()
        self.fin_de_lecture()


class MoteurSourd(Moteur):
    """Envoie des appels et ne lit aucune reponse avant `lit.set()`."""

    def __init__(self, chemin: str) -> None:
        self.lit = threading.Event()
        super().__init__(chemin)

    def _lire(self) -> None:
        self.lit.wait()
        super()._lire()

    def fermer(self) -> None:
        self.lit.set()
        super().fermer()


class Processus(Canal):
    """Le vrai programme, en sous-processus. `prelude` s'execute avant lui."""

    PROGRAMME = (
        "import sys\nfrom sophia import espace_mcp\n"
        "exec(sys.argv.pop(1))\nespace_mcp.point_d_entree()\n"
    )

    def __init__(self, *arguments: str, prelude: str = "", **environnement) -> None:
        self.processus = subprocess.Popen(
            [sys.executable, "-c", self.PROGRAMME, prelude, *arguments],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={
                "PATH": "/nonexistent",
                "LANG": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
                **environnement,
            },
        )
        super().__init__(self.processus.stdin, self.processus.stdout)

    def fermer(self) -> bytes:
        """Fin de l'entree, puis fin du processus ; rend sa sortie d'erreur."""
        with suppress(OSError):
            self.vers.close()
        try:
            self.processus.wait(DELAI)
        finally:
            if self.processus.poll() is None:
                self.processus.kill()
                self.processus.wait()
            self.fin_de_lecture()
            with self.processus.stderr as flux:
                erreurs = flux.read()
        return erreurs


class Banc:
    def __init__(self, dossier: str, monkeypatch) -> None:
        self.chemin = f"{dossier}/e.sock"
        self._monkeypatch = monkeypatch
        self._moteurs: list = []
        self._espaces: list[FauxEspace] = []

    def delais(self, **secondes: float) -> None:
        for nom, valeur in secondes.items():
            self._monkeypatch.setattr(espace_mcp, nom, valeur)

    def espace(self, conduite=honnete, chemin: str | None = None) -> FauxEspace:
        espace = FauxEspace(chemin or self.chemin, conduite)
        self._espaces.append(espace)
        return espace

    def moteur(self, chemin: str | None = None, genre: type = Moteur) -> Moteur:
        self._moteurs.append(genre(chemin or self.chemin))
        return self._moteurs[-1]

    def processus(self, *arguments: str, **options) -> Processus:
        arguments = arguments or ("--prise", self.chemin)
        self._moteurs.append(Processus(*arguments, **options))
        return self._moteurs[-1]

    def fermer(self) -> None:
        for espace in self._espaces:
            espace.fermer()
        for moteur in self._moteurs:
            if isinstance(moteur, Moteur) or moteur.processus.returncode is None:
                moteur.fermer()


@pytest.fixture
def banc(monkeypatch):
    # Un chemin de socket Unix tient en 107 octets : `tmp_path` est trop long.
    dossier = tempfile.mkdtemp(prefix="sx-", dir="/tmp")
    banc = Banc(dossier, monkeypatch)
    try:
        yield banc
    finally:
        try:
            banc.fermer()
        finally:
            shutil.rmtree(dossier)


def _blocs(resultat: dict) -> tuple[str, str]:
    """En-tete et contenu : deux blocs, le second absent si l'en-tete dit tout (H9)."""
    assert resultat.get("isError", False) is False, resultat
    types = [bloc["type"] for bloc in resultat["content"]]
    textes = types.count("text")
    assert 1 <= textes <= 2 and types[:textes] == ["text"] * textes
    if textes == 2:
        assert types == ["text"] * 2
    # L'API refuse un bloc de texte vide ou blanc (registre) : aucun ne doit sortir.
    lus = [bloc["text"] for bloc in resultat["content"][:textes]]
    assert all(lu.strip() for lu in lus)
    return lus[0], "".join(lus[1:])


def _texte(resultat: dict) -> str:
    """Tout le texte rendu, quand le banc ne vise pas la separation des blocs."""
    return "\n".join(filter(None, _blocs(resultat)))


def _refus(resultat: dict, code: str) -> str:
    assert resultat.get("isError") is True, resultat
    (bloc,) = resultat["content"]
    assert bloc["type"] == "text"
    assert code in bloc["text"]
    return bloc["text"]


def _echange(banc: Banc, outil: str, arguments: dict, reponse: object) -> dict:
    """Resultat de l'outil quand l'espace rend `reponse` (objet, ou octets bruts)."""
    brut = reponse if type(reponse) is bytes else _ligne(reponse)
    espace = banc.espace(repond(brut))
    moteur = banc.moteur()
    moteur.appeler(1, outil, arguments)
    resultat = moteur.resultat(1)
    assert espace.connexions == 1
    espace.fermer()
    return resultat


def _varier(forme: str, **champs) -> tuple[str, dict, dict]:
    outil, arguments, reponse = ECHANGES[forme]
    return outil, arguments, {**copy.deepcopy(reponse), **champs}


# --- n° 1 et 2 : cycle MCP.


@pytest.mark.parametrize("version", VERSIONS)
def test_initialize_rend_la_version_connue_demandee(banc, version):
    moteur = banc.moteur()
    moteur.envoyer("initialize", 1, protocolVersion=version, capabilities={})
    resultat = moteur.resultat(1)
    assert resultat["protocolVersion"] == version
    assert resultat["capabilities"] == {"tools": {}}
    assert type(resultat["serverInfo"]["name"]) is str
    assert type(resultat["serverInfo"]["version"]) is str


@pytest.mark.parametrize(
    "parametres",
    [
        {"protocolVersion": "2099-01-01"},
        {"protocolVersion": ""},
        {"protocolVersion": ["2024-11-05"]},
        {"protocolVersion": None},
        {},
    ],
)
def test_initialize_rend_la_plus_recente_sinon(banc, parametres):
    moteur = banc.moteur()
    moteur.envoyer("initialize", 1, **parametres)
    assert moteur.resultat(1)["protocolVersion"] == "2025-11-25"


@pytest.mark.parametrize("ident", [0, 7, "", "appel-7", "\ud800\u2028\n"])
def test_ping_rend_l_identifiant_tel_quel(banc, ident):
    moteur = banc.moteur()
    moteur.envoyer("ping", ident)
    assert moteur.suivant() == {"jsonrpc": "2.0", "id": ident, "result": {}}


def test_methode_inconnue_avant_et_apres_initialize(banc):
    moteur = banc.moteur()
    for ident in (1, 3):
        moteur.envoyer("server/discover", ident)
        assert moteur.suivant()["error"]["code"] == -32601
        moteur.envoyer("initialize", ident + 1, protocolVersion=VERSIONS[0])
        assert moteur.suivant()["result"]["protocolVersion"] == VERSIONS[0]


def test_une_notification_n_a_jamais_de_reponse(banc):
    moteur = banc.moteur()
    for methode in (
        "notifications/initialized",
        "notifications/cancelled",
        "notifications/inconnue",
        "ping",
        "methode/inconnue",
    ):
        moteur.envoyer(methode)
    moteur.envoyer("notifications/cancelled", requestId=99)
    moteur.envoyer("notifications/cancelled", requestId=[1])
    moteur.brut(b'{"jsonrpc":"2.0","method":"notifications/x","params":[1]}\n')
    moteur.rien_d_autre()


def test_une_reponse_du_moteur_n_a_pas_de_reponse(banc):
    moteur = banc.moteur()
    moteur.brut(b'{"jsonrpc":"2.0","id":1,"result":{}}\n')
    moteur.brut(b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"x"}}\n')
    moteur.rien_d_autre()


@pytest.mark.parametrize("nom", ["inconnu", "", None, ["lire"], "Executer"])
def test_outil_inconnu_est_une_erreur_json_rpc(banc, nom):
    espace, moteur = banc.espace(), banc.moteur()
    moteur.envoyer("tools/call", 1, name=nom, arguments={})
    assert moteur.suivant()["error"]["code"] == -32602
    assert espace.connexions == 0


# --- n° 3 : stdout pur, lignes illisibles.


@pytest.mark.parametrize(
    "ligne",
    [
        b"pas du json",
        b'{"jsonrpc":"2.0","id":1,"method":"ping"',
        b'{"jsonrpc":"2.0","id":1,"method":"\xff"}',
        b"[" * 200_000,
        b'{"jsonrpc":"2.0","method":"ping","id":' + b"9" * 5000 + b"}",
    ],
    ids=["texte", "tronque", "utf8", "imbrique", "entier-geant"],
)
def test_ligne_illisible_puis_le_serveur_continue(banc, ligne):
    moteur = banc.moteur()
    moteur.brut(ligne + b"\n")
    refus = moteur.suivant()
    assert refus["error"]["code"] == -32700
    assert refus["id"] is None
    moteur.rien_d_autre()


@pytest.mark.parametrize(
    "ligne", [b"[]", b"3", b"null", b'{"id":1}', b'{"jsonrpc":"2.0","id":1,"method":5}']
)
def test_message_mal_forme_une_erreur_puis_le_serveur_continue(banc, ligne):
    moteur = banc.moteur()
    moteur.brut(ligne + b"\n")
    assert moteur.suivant()["error"]["code"] in (-32600, -32601)
    moteur.rien_d_autre()


def test_ligne_demesuree_une_seule_erreur_et_la_suivante_passe(banc):
    """Plus grande que tout tampon d'entree : elle ne se lit pas en plusieurs lignes."""
    moteur = banc.moteur()
    moteur.brut(b"x" * (4 * MIO) + b"\n")
    assert moteur.suivant()["error"]["code"] == -32700
    moteur.rien_d_autre()


def test_stdout_ne_porte_que_du_json_rpc(banc):
    """Le vrai programme, une session melee de fautes : chaque ligne se decode."""
    banc.espace()
    moteur = banc.processus()
    moteur.envoyer("initialize", 1, protocolVersion=VERSIONS[0])
    moteur.envoyer("notifications/initialized")
    moteur.brut(b"illisible\n")
    moteur.envoyer("tools/list", 2)
    for ident, (outil, arguments, _) in enumerate(ECHANGES.values(), 3):
        moteur.appeler(ident, outil, arguments)
    moteur.appeler(50, "lire", {"chemin": "relatif"})
    moteur.appeler(51, "inconnu", {})
    attendus = {None, 1, 2, 50, 51, *range(3, 3 + len(ECHANGES))}
    assert {moteur.suivant()["id"] for _ in attendus} == attendus
    assert moteur.fermer() == b""
    assert len(moteur.lignes) == len(attendus)
    for ligne in moteur.lignes:
        assert ligne.endswith(b"\n")
        assert json.loads(ligne)["jsonrpc"] == "2.0"


# --- n° 4 : concurrence.


def test_un_long_executer_ne_bloque_ni_ping_ni_lire(banc):
    espace, moteur = banc.espace(), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "long"})
    espace.attendre(requetes=1)
    moteur.envoyer("ping", 2)
    assert moteur.suivant()["id"] == 2
    moteur.appeler(3, "lire", {"chemin": "/partage/a"})
    lecture = moteur.suivant()
    assert lecture["id"] == 3
    assert "bonjour" in _texte(lecture["result"])
    espace.liberer.set()
    assert "salut" in _texte(moteur.resultat(1))


def test_huit_appels_sont_vraiment_simultanes(banc):
    barriere = threading.Barrier(8)

    def ensemble(espace, prise):
        prise.sendall(ACCUEIL)
        if espace.recevoir(prise) is not None:
            barriere.wait(DELAI / 2)
            prise.sendall(_ligne(ECHANGES["executer"][2]))

    banc.espace(ensemble)
    moteur = banc.moteur()
    for ident in range(8):
        moteur.appeler(ident, "executer", {"commande": "x"})
    for ident in range(8):
        assert "salut" in _texte(moteur.resultat(ident))


def test_neuvieme_appel_refuse_occupe_sans_connexion(banc):
    espace, moteur = banc.espace(), banc.moteur()
    for ident in range(8):
        moteur.appeler(ident, "executer", {"commande": "long"})
    espace.attendre(requetes=8)
    banc.delais(ACCUEIL_S=0.2)
    moteur.appeler(8, "executer", {"commande": "x"})
    refus = moteur.suivant()
    assert refus["id"] == 8
    _refus(refus["result"], "occupe")
    assert espace.connexions == 8
    espace.liberer.set()
    for ident in range(8):
        _texte(moteur.resultat(ident))


def test_chaque_appel_en_surnombre_a_une_reponse_et_une_seule(banc):
    espace, moteur = banc.espace(), banc.moteur()
    for ident in range(100):
        moteur.appeler(ident, "executer", {"commande": "long"})
    moteur.envoyer("ping", "p")
    assert moteur.reponse("p")["result"] == {}
    assert espace.connexions <= 8
    espace.liberer.set()
    for ident in range(100):
        assert moteur.resultat(ident)["content"]
    moteur.attendre_appels()
    moteur.rien_d_autre()


def test_identifiants_1_et_chaine_1_sont_deux_appels(banc):
    espace, moteur = banc.espace(), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "long"})
    espace.attendre(requetes=1)
    moteur.appeler("1", "lire", {"chemin": "/partage/a"})
    assert "bonjour" in _texte(moteur.resultat("1"))
    espace.liberer.set()
    assert "salut" in _texte(moteur.resultat(1))


def test_reponses_volumineuses_simultanees_non_entremelees(banc):
    """8 images de 1 Mio par un vrai tube : chaque ligne reste un message entier."""
    barriere = threading.Barrier(8)

    def grosse(espace, prise):
        prise.sendall(ACCUEIL)
        ligne = espace.recevoir(prise)
        if ligne is None:
            return
        page = int(json.loads(ligne)["pages"])
        octets = _png(page, page, poids=MIO)
        barriere.wait(DELAI / 2)
        prise.sendall(
            _ligne(_varier("lire_images", images=[_image(octets, page=page)])[2])
        )

    banc.espace(grosse)
    moteur = banc.processus()
    for ident in range(1, 9):
        moteur.appeler(ident, "lire", {"chemin": "/a.pdf", "pages": str(ident)})
    for ident in range(1, 9):
        octets = base64.b64decode(moteur.resultat(ident)["content"][1]["data"])
        assert octets == _png(ident, ident, poids=MIO)


def test_h11_huit_reponses_maximales_tiennent_dans_la_memoire_du_compte(banc):
    """Le pire texte : un seul emoji fait passer tout le texte a 4 octets par caractere.
    Les 512 Mio sont ceux du registre ; le pic de memoire residente s'y compare. Un
    texte de cette taille est refuse (U1), mais apres avoir ete recu et decode."""
    reponse = _varier("lire", texte="\U0001f600")[2]
    vide = len(json.dumps(reponse, ensure_ascii=False).encode())
    texte = "\U0001f600" + "a" * (espace_mcp.REPONSE_MAX - vide)
    brut = json.dumps({**reponse, "texte": texte}, ensure_ascii=False).encode()
    assert len(brut) == espace_mcp.REPONSE_MAX
    barriere = threading.Barrier(8)

    def ensemble(espace, prise):
        prise.sendall(ACCUEIL)
        if espace.recevoir(prise) is not None:
            prise.sendall(brut)
            barriere.wait(DELAI)
            prise.sendall(b"\n")

    banc.espace(ensemble)
    moteur = banc.processus()
    for ident in range(8):
        moteur.appeler(ident, "lire", _L)
    for ident in range(8):
        assert "aaa" not in _refus(moteur.resultat(ident), "reponse_invalide")
    statut = Path(f"/proc/{moteur.processus.pid}/status").read_text()
    assert int(re.search(r"VmHWM:\s+(\d+)", statut)[1]) < 512 * 1024


def test_u5_une_reponse_que_le_moteur_ne_lit_pas_garde_sa_place(banc):
    """Sinon chaque appel de plus laisse une reponse en memoire, sans borne."""
    # Plus qu'un tube n'en contient : l'ecriture de la premiere bloque deja.
    brut = _ligne(_varier("lire", texte=_lignes_de(40_000))[2])
    assert len(brut) > 65_536
    espace = banc.espace(repond(brut))
    moteur = banc.moteur(genre=MoteurSourd)
    for ident in range(12):
        moteur.appeler(ident, "lire", _L)
    espace.attendre(requetes=8)
    with espace._change:
        assert not espace._change.wait_for(lambda: espace.connexions > 8, 0.7)
    # Le moteur lit enfin : chaque place revient, et tous sont servis.
    moteur.lit.set()
    for ident in range(12):
        assert "Ω" in _texte(moteur.resultat(ident))
    assert espace.connexions == 12


# --- n° 5 : annulation, fin de l'entree, signaux.


def test_annulation_plus_de_reponse_et_rien_n_arrete_le_travail(banc):
    espace, moteur = banc.espace(), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "long"})
    espace.attendre(requetes=1)
    moteur.envoyer("notifications/cancelled", requestId=1, reason="utilisateur")
    moteur.envoyer("notifications/cancelled", requestId=1)
    moteur.attendre_appels()
    espace.liberer.set()
    moteur.rien_d_autre()
    # Une seule requete partie : aucun `arreter` envoye dans le dos du moteur.
    assert espace.connexions == 1
    assert [json.loads(r)["op"] for r in espace.requetes] == ["executer"]


def test_annulation_pendant_l_accueil_rien_n_est_envoye(banc):
    def tardif(espace, prise):
        espace.liberer.wait(DELAI)
        prise.sendall(ACCUEIL)
        espace.recevoir(prise)

    espace, moteur = banc.espace(tardif), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x"})
    espace.attendre(connexions=1)
    moteur.envoyer("notifications/cancelled", requestId=1)
    moteur.attendre_appels()
    espace.liberer.set()
    moteur.rien_d_autre()
    assert espace.requetes == []
    assert espace.connexions == 1


def test_annuler_libere_les_places_et_l_identifiant(banc):
    espace, moteur = banc.espace(), banc.moteur()
    for ident in range(8):
        moteur.appeler(ident, "executer", {"commande": "long"})
    espace.attendre(requetes=8)
    for ident in range(8):
        moteur.envoyer("notifications/cancelled", requestId=ident)
    moteur.appeler(0, "lire", {"chemin": "/partage/a"})
    assert "bonjour" in _texte(moteur.resultat(0))
    moteur.attendre_appels()
    moteur.rien_d_autre()


def test_annuler_un_appel_ne_touche_pas_les_autres(banc):
    espace, moteur = banc.espace(), banc.moteur()
    for ident in (1, "1"):
        moteur.appeler(ident, "executer", {"commande": "long"})
    espace.attendre(requetes=2)
    moteur.envoyer("notifications/cancelled", requestId="1")
    espace.liberer.set()
    assert "salut" in _texte(moteur.resultat(1))
    moteur.attendre_appels()
    moteur.rien_d_autre()


@pytest.mark.parametrize("etat", ["repos", "accueil", "reponse"])
@pytest.mark.parametrize("fin", ["eof", signal.SIGINT, signal.SIGTERM])
def test_sortie_immediate_travaux_intacts(banc, fin, etat):
    def muet(espace, prise):
        espace.liberer.wait(DELAI)

    espace = banc.espace(muet if etat == "accueil" else honnete)
    moteur = banc.processus()
    moteur.envoyer("ping", "pret")
    moteur.reponse("pret")
    if etat != "repos":
        moteur.appeler(1, "executer", {"commande": "long"})
        espace.attendre(connexions=1, requetes=etat == "reponse")
    depart = time.monotonic()
    if fin == "eof":
        moteur.vers.close()
    else:
        moteur.processus.send_signal(fin)
    moteur.processus.wait(DELAI)
    assert time.monotonic() - depart < SORTIE_MAX_S
    assert moteur.fermer() == b""
    assert len(moteur.lignes) == 1
    # Rien d'autre que la commande n'est parti : aucun arret demande a l'espace.
    assert espace.connexions == (etat != "repos")
    assert [json.loads(r)["op"] for r in espace.requetes] == ["executer"] * (
        etat == "reponse"
    )


# --- n° 6 et §4 : definitions locales et constantes.


def _outils(moteur: Canal) -> dict[str, dict]:
    moteur.envoyer("tools/list", "liste")
    resultat = moteur.resultat("liste")
    assert "nextCursor" not in resultat
    return {outil["name"]: outil for outil in resultat["tools"]}


def test_outils_listes_espace_arrete(banc):
    sans = _outils(banc.moteur())
    assert list(sans) == ["executer", "suivre", "lire", "ecrire", "remplacer"]
    espace = banc.espace()
    assert _outils(banc.moteur()) == sans
    assert espace.connexions == 0


def test_schemas_des_outils(banc):
    outils = _outils(banc.moteur())
    formes = {}
    for nom, outil in outils.items():
        schema = outil["inputSchema"]
        assert outil["description"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        formes[nom] = (set(schema["properties"]), set(schema.get("required", ())))
    assert formes == {
        "executer": ({"commande", "dossier", "attente"}, {"commande"}),
        "suivre": ({"travail", "attente", "arreter"}, set()),
        "lire": ({"chemin", "debut", "lignes", "pages"}, {"chemin"}),
        "ecrire": ({"chemin", "contenu"}, {"chemin", "contenu"}),
        "remplacer": (
            {"chemin", "ancien", "nouveau", "tout"},
            {"chemin", "ancien", "nouveau"},
        ),
    }

    def regle(outil, champ, *cles):
        proprietes = outils[outil]["inputSchema"]["properties"][champ]
        return tuple(proprietes[cle] for cle in cles)

    bornes = ("type", "minimum", "maximum", "default")
    assert regle("executer", "attente", *bornes) == ("integer", 0, 110, 100)
    assert regle("suivre", "attente", *bornes) == ("integer", 0, 110, 0)
    assert regle("lire", "lignes", *bornes) == ("integer", 1, 2000, 2000)
    assert regle("lire", "debut", "type", "minimum", "default") == ("integer", 1, 1)
    assert regle("executer", "dossier", "type", "default") == ("string", "/partage")
    assert regle("executer", "commande", "type", "minLength", "maxLength") == (
        "string",
        1,
        32_768,
    )
    assert regle("remplacer", "ancien", "minLength") == (1,)
    assert regle("suivre", "arreter", "type", "default") == ("boolean", False)
    assert regle("remplacer", "tout", "type", "default") == ("boolean", False)


def test_appel_sans_espace_puis_espace_revenu(banc):
    banc.delais(ACCUEIL_S=0.3)
    moteur = banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x"})
    _refus(moteur.resultat(1), "espace_indisponible")
    banc.espace()
    moteur.appeler(2, "executer", {"commande": "x"})
    assert "salut" in _texte(moteur.resultat(2))


# --- n° 7 : arguments valides avant toute connexion, et rien d'autre transmis.

_C = {"commande": "x"}
_L = {"chemin": "/a"}
_E = {"chemin": "/a", "contenu": ""}
_R = {"chemin": "/a", "ancien": "x", "nouveau": "y"}
INVALIDES = [
    ("executer", None),
    ("executer", []),
    ("executer", {}),
    ("executer", {"commande": ""}),
    ("executer", {"commande": None}),
    ("executer", {"commande": ["ls"]}),
    ("executer", {"commande": "x" * 32_769}),
    # 32 768 caracteres, mais 131 072 octets : un de trop pour un argument.
    ("executer", {"commande": "\U0001f600" * 32_768}),
    ("executer", {"commande": "a\0b"}),
    ("executer", {"commande": "\ud800"}),
    ("executer", {**_C, "op": "lire"}),
    ("executer", {**_C, "env": {}}),
    ("executer", {**_C, "dossier": "relatif"}),
    ("executer", {**_C, "dossier": ""}),
    ("executer", {**_C, "dossier": None}),
    ("executer", {**_C, "attente": -1}),
    ("executer", {**_C, "attente": 111}),
    ("executer", {**_C, "attente": True}),
    ("executer", {**_C, "attente": 1.0}),
    ("executer", {**_C, "attente": "1"}),
    ("suivre", {"arreter": True}),
    ("suivre", {"travail": "tous"}),
    ("suivre", {"travail": "tous", "arreter": False}),
    ("suivre", {"travail": ""}),
    ("suivre", {"travail": "../etc"}),
    ("suivre", {"travail": "ABC"}),
    ("suivre", {"travail": "t-1\n"}),
    ("suivre", {"travail": "a" * 65}),
    ("suivre", {"travail": "t-1", "arreter": 1}),
    ("suivre", {"travail": "t-1", "attente": 111}),
    ("lire", {}),
    ("lire", {"chemin": "a"}),
    ("lire", {"chemin": "~/a"}),
    ("lire", {"chemin": "/a\0b"}),
    ("lire", {"chemin": "/" + "a" * 4096}),
    ("lire", {"chemin": "/" + "é" * 2048}),
    ("lire", {**_L, "debut": 0}),
    ("lire", {**_L, "lignes": 0}),
    ("lire", {**_L, "lignes": 2001}),
    ("lire", {**_L, "pages": None}),
    ("lire", {**_L, "pages": 1}),
    *(
        ("lire", {**_L, "pages": pages})
        for pages in ("", "0", "0-1", "1-4", "3-1", "1-", "-1", "1-2-3", "1,2", "1-3\n")
    ),
    ("lire", {**_L, "pages": "\uff11"}),
    ("ecrire", _L),
    ("ecrire", {**_E, "contenu": None}),
    ("ecrire", {**_E, "contenu": "x" * (5 * MIO + 1)}),
    ("ecrire", {**_E, "contenu": "é" * (5 * MIO // 2 + 1)}),
    ("ecrire", {**_E, "contenu": "\udfff"}),
    ("remplacer", {**_R, "ancien": ""}),
    ("remplacer", {**_R, "tout": "oui"}),
    ("remplacer", {"chemin": "/a", "ancien": "x"}),
]


def test_arguments_invalides_refuses_sans_aucune_connexion(banc):
    espace, moteur = banc.espace(), banc.moteur()
    acceptes = []
    for ident, (outil, arguments) in enumerate(INVALIDES):
        moteur.appeler(ident, outil, arguments)
        resultat = moteur.resultat(ident)
        texte = resultat["content"][0]["text"]
        if resultat.get("isError") is not True or "argument_invalide" not in texte:
            acceptes.append((outil, repr(arguments)[:80], texte[:80]))
    assert acceptes == []
    assert espace.connexions == 0


# Arguments aux bornes, et la requete exacte attendue : defauts poses, facultatifs
# absents (jamais `null`), rien de plus.
_LIRE = {"op": "lire", "chemin": "/a", "debut": 1, "lignes": 2000}
VALIDES = [
    (
        "executer",
        {"commande": "echo $JETON_BIDON"},
        {
            "op": "executer",
            "commande": "echo $JETON_BIDON",
            "dossier": "/partage",
            "attente": 100,
        },
    ),
    *(
        (
            "executer",
            {"commande": commande, "dossier": "/", "attente": attente},
            {
                "op": "executer",
                "commande": commande,
                "dossier": "/",
                "attente": attente,
            },
        )
        for commande, attente in (("x" * 32_768, 0), ("é\n\t\u2028\"'", 110))
    ),
    ("suivre", {}, {"op": "suivre", "attente": 0, "arreter": False}),
    (
        "suivre",
        {"travail": "a" * 64, "arreter": True, "attente": 110},
        {"op": "suivre", "travail": "a" * 64, "arreter": True, "attente": 110},
    ),
    (
        "suivre",
        {"travail": "tous", "arreter": True},
        {"op": "suivre", "travail": "tous", "attente": 0, "arreter": True},
    ),
    ("lire", _L, _LIRE),
    ("lire", {**_L, "debut": 9, "lignes": 1}, {**_LIRE, "debut": 9, "lignes": 1}),
    ("lire", {**_L, "pages": "2"}, {**_LIRE, "pages": "2"}),
    ("lire", {**_L, "pages": "9-11"}, {**_LIRE, "pages": "9-11"}),
    (
        "lire",
        {"chemin": "/" + "a" * 4095},
        {**_LIRE, "chemin": "/" + "a" * 4095},
    ),
    ("ecrire", _E, {"op": "ecrire", **_E}),
    (
        "ecrire",
        {**_E, "contenu": "x" * (5 * MIO)},
        {"op": "ecrire", **_E, "contenu": "x" * (5 * MIO)},
    ),
    ("remplacer", _R, {"op": "remplacer", **_R, "tout": False}),
    (
        "remplacer",
        {**_R, "nouveau": "", "tout": True},
        {"op": "remplacer", **_R, "nouveau": "", "tout": True},
    ),
]


def test_requete_exacte_rien_de_l_environnement(banc):
    """Le vrai programme, un jeton dans son environnement : il ne sort nulle part."""
    jeton = "sk-bidon-7f3a"
    espace = banc.espace()
    moteur = banc.processus(JETON_BIDON=jeton)
    for ident, (outil, arguments, attendue) in enumerate(VALIDES):
        moteur.appeler(ident, outil, arguments)
        moteur.resultat(ident)
        assert espace.connexions == ident + 1
        ligne = espace.requetes[ident]
        assert ligne.count(b"\n") == 1
        assert json.loads(ligne) == attendue
    assert jeton.encode() not in moteur.fermer()
    assert jeton.encode() not in b"".join([*espace.requetes, *moteur.lignes])


def test_aucun_chemin_recu_n_est_touche_cote_sophia(banc):
    """Un crochet d'audit voit toute ouverture du processus ; le temoin le prouve."""
    marque = "chemin-du-moteur"
    prelude = (
        "import os, sys\n"
        "def voir(nom, args):\n"
        f"    if {marque!r} in repr(args): os.write(2, b'touche\\n')\n"
        "sys.addaudithook(voir)\n"
        "try: open('/nonexistent/' + 'chemin-du' + '-moteur')\n"
        "except OSError: pass\n"
    )
    espace = banc.espace()
    moteur = banc.processus("--prise", banc.chemin, prelude=prelude)
    chemin = f"/tmp/{marque}"
    for ident, (outil, arguments) in enumerate(
        [
            ("executer", {"commande": f"cat {chemin}", "dossier": chemin}),
            ("lire", {"chemin": chemin}),
            ("ecrire", {"chemin": chemin, "contenu": "x"}),
            ("remplacer", {"chemin": chemin, "ancien": "x", "nouveau": "y"}),
        ]
    ):
        moteur.appeler(ident, outil, arguments)
        _texte(moteur.resultat(ident))
    assert len(espace.requetes) == 4
    assert moteur.fermer() == b"touche\n"


# --- §3 : accueil et pair.


def test_pair_d_un_autre_compte_refuse(banc):
    """`/tmp` est a root et la socket a nous : le pair n'est pas le proprietaire du
    repertoire, exactement le cas a refuser, sans rien simuler."""
    if os.stat("/tmp").st_uid == os.getuid():
        pytest.skip("/tmp est a ce compte : le pair en serait le proprietaire")
    chemin = f"/tmp/sx-{secrets.token_hex(8)}.sock"
    banc.delais(ACCUEIL_S=0.5)
    espace, moteur = banc.espace(chemin=chemin), banc.moteur(chemin)
    moteur.appeler(1, "executer", {"commande": "x"})
    _refus(moteur.resultat(1), "espace_indisponible")
    assert espace.connexions >= 1
    assert espace.requetes == []


@pytest.mark.parametrize(
    "accueil",
    [
        b'{"v":2}\n',
        b'{"v":true}\n',
        b'{"v":1.0}\n',
        b'{"v":"1"}\n',
        b'{"v":1,"x":0}\n',
        b'{"v":1,"v":1}\n',
        b'{"v":1}\n{"ok":true}\n',
        b"{}\n",
        b"\n",
        b"bonjour\n",
        b"\xff\n",
        b" " * 5000,
        b'{"ok":true}\n',
        _ligne({"ok": False, "erreur": "interne", "detail": ""}),
        _ligne({"ok": False, "erreur": "occupe"}),
    ],
)
def test_accueil_inattendu_rien_n_est_envoye(banc, accueil):
    banc.delais(ACCUEIL_S=0.5)
    espace, moteur = banc.espace(accueille_par(accueil)), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x"})
    _refus(moteur.resultat(1), "espace_indisponible")
    assert espace.requetes == []


def test_espace_sature_rend_occupe(banc):
    refus = _ligne({"ok": False, "erreur": "occupe", "detail": "16 connexions"})
    espace, moteur = banc.espace(accueille_par(refus)), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x"})
    _refus(moteur.resultat(1), "occupe")
    assert espace.requetes == []


@pytest.mark.parametrize("conduite", ["muet", "goutte"])
def test_sans_accueil_echec_au_delai_global(banc, conduite):
    def muet(espace, prise):
        espace.liberer.wait(DELAI)

    banc.delais(ACCUEIL_S=0.4)
    espace = banc.espace(muet if conduite == "muet" else goutte_a_goutte(b""))
    moteur = banc.moteur()
    depart = time.monotonic()
    moteur.appeler(1, "executer", {"commande": "x"})
    _refus(moteur.resultat(1), "espace_indisponible")
    assert 0.35 <= time.monotonic() - depart < 2
    assert espace.requetes == []


def test_espace_qui_redemarre_l_appel_attend_puis_passe(banc):
    """Coupures avant l'accueil : rien n'a tourne, l'appel attend le retour (§7)."""

    def redemarre(espace, prise):
        if espace.connexions >= 3:
            honnete(espace, prise)

    banc.delais(PAUSE_S=0.01)
    espace, moteur = banc.espace(redemarre), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x"})
    assert "salut" in _texte(moteur.resultat(1))
    assert espace.connexions == 3
    assert len(espace.requetes) == 1


# --- §3 n° 4 et n° 9 : apres l'envoi, delai global et jamais de relance.


def _coupe(espace, prise):
    prise.sendall(ACCUEIL)
    espace.recevoir(prise)


def _coupe_sans_lire(espace, prise):
    prise.sendall(ACCUEIL)
    prise.recv(1)


@pytest.mark.parametrize(
    "conduite",
    [_coupe, repond(b'{"ok":true,'), _coupe_sans_lire],
    ids=["sans-reponse", "reponse-tronquee", "requete-non-lue"],
)
@pytest.mark.parametrize("outil", ["executer", "ecrire"])
def test_coupure_apres_envoi_etat_inconnu_sans_relance(banc, conduite, outil):
    arguments = {
        "executer": {"commande": "x" * 30_000},
        "ecrire": {"chemin": "/a", "contenu": "x" * (4 * MIO)},
    }[outil]
    banc.delais(PAUSE_S=0.01)
    espace, moteur = banc.espace(conduite), banc.moteur()
    moteur.appeler(1, outil, arguments)
    assert "suivre" in _refus(moteur.resultat(1), "etat_inconnu")
    moteur.attendre_appels()
    assert espace.connexions == 1


def test_delais_du_contrat():
    assert espace_mcp.ACCUEIL_S == 20
    assert espace_mcp.MARGE_S == 20
    assert espace_mcp.REPONSE_S == 60
    assert espace_mcp.PRISE == "/run/sophia-espace/espace.sock"


@pytest.mark.parametrize(
    ("outil", "arguments", "delais"),
    [
        ("executer", {"commande": "x", "attente": 0}, {"MARGE_S": 0.4}),
        ("suivre", {"travail": "t-1"}, {"MARGE_S": 0.4}),
        ("lire", _L, {"REPONSE_S": 0.4}),
        ("ecrire", _E, {"REPONSE_S": 0.4}),
        ("remplacer", _R, {"REPONSE_S": 0.4}),
    ],
)
def test_goutte_a_goutte_coupe_au_delai_global(banc, outil, arguments, delais):
    banc.delais(**delais)
    espace, moteur = banc.espace(goutte_a_goutte(ACCUEIL)), banc.moteur()
    depart = time.monotonic()
    moteur.appeler(1, outil, arguments)
    _refus(moteur.resultat(1), "delai")
    assert 0.35 <= time.monotonic() - depart < 2
    assert espace.connexions == 1


def test_l_attente_demandee_s_ajoute_a_la_marge(banc):
    """Reponse a 0,6 s pour une marge de 0,2 s et `attente` 1 : elle est recue."""

    def lente(espace, prise):
        prise.sendall(ACCUEIL)
        if espace.recevoir(prise) is not None:
            espace.arret.wait(0.6)
            prise.sendall(_ligne(ECHANGES["executer"][2]))

    banc.delais(MARGE_S=0.2)
    banc.espace(lente)
    moteur = banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x", "attente": 1})
    assert "salut" in _texte(moteur.resultat(1))


def test_espace_qui_ne_lit_pas_la_requete_coupe_au_delai(banc):
    def sourd(espace, prise):
        prise.sendall(ACCUEIL)
        espace.liberer.wait(DELAI)

    banc.delais(REPONSE_S=0.4)
    espace, moteur = banc.espace(sourd), banc.moteur()
    depart = time.monotonic()
    moteur.appeler(1, "ecrire", {"chemin": "/a", "contenu": "x" * (4 * MIO)})
    _refus(moteur.resultat(1), "delai")
    assert time.monotonic() - depart < 2
    assert espace.connexions == 1


# --- n° 8 : la reponse est une entree tierce.

HOSTILES = {
    "vide": b"\n",
    "null": b"null\n",
    "liste": b"[]\n",
    "texte": b"bonjour\n",
    "tronque": b'{"ok":true\n',
    "utf8": b'{"ok":true,"texte":"\xff"}\n',
    "utf16": '{"ok":true}'.encode("utf-16") + b"\n",
    "imbrique": b'{"ok":' + b"[" * 100_000 + b"\n",
    "entier-geant": b'{"ok":true,"fin":' + b"9" * 5000 + b"}\n",
    "nan": b'{"ok":NaN}\n',
    "deux-lignes": _ligne(ECHANGES["executer"][2]) * 2,
    "octets-en-trop": _ligne(ECHANGES["executer"][2]) + b"x",
    "cle-double": b'{"ok":false,' + _ligne(ECHANGES["executer"][2])[1:],
    "flottant": _ligne(_varier("executer", omis=0.0)[2]),
    # H11 : un octet de trop, sur une reponse sinon valide.
    "trop-long": _ligne(ECHANGES["executer"][2]).rjust(espace_mcp.REPONSE_MAX + 2),
    "sans-fin-de-ligne": b" " * (espace_mcp.REPONSE_MAX + 1),
    "sans-ok": _ligne({}),
    "ok-1": _ligne(_varier("executer", ok=1)[2]),
    "ok-texte": _ligne(_varier("executer", ok="true")[2]),
    "ok-faux-complet": _ligne(_varier("executer", ok=False)[2]),
    "erreur-inconnue": _ligne({"ok": False, "erreur": "bidon", "detail": ""}),
    "erreur-sans-detail": _ligne({"ok": False, "erreur": "interne"}),
    "erreur-detail": _ligne({"ok": False, "erreur": "interne", "detail": 1}),
    "erreur-liste": _ligne({"ok": False, "erreur": ["interne"], "detail": ""}),
    "erreur-en-plus": _ligne(
        {"ok": False, "erreur": "interne", "detail": "", "texte": ""}
    ),
    # Reserves au client : l'espace n'affirme pas que rien n'a tourne.
    **{
        code: _ligne({"ok": False, "erreur": code, "detail": ""})
        for code in ("espace_indisponible", "etat_inconnu", "reponse_invalide")
    },
}


@pytest.mark.parametrize("forme", HOSTILES)
def test_reponse_hostile_refusee_sans_relance(banc, forme):
    espace, moteur = banc.espace(repond(HOSTILES[forme])), banc.moteur()
    moteur.appeler(1, "executer", {"commande": "x"})
    texte = _refus(moteur.resultat(1), "reponse_invalide")
    assert texte.startswith("reponse_invalide")
    moteur.rien_d_autre()
    assert espace.connexions == 1


def test_h11_une_reponse_a_la_borne_exacte_passe(banc):
    juste = _ligne(ECHANGES["executer"][2]).rjust(espace_mcp.REPONSE_MAX + 1)
    assert "salut" in _texte(_echange(banc, "executer", _C, juste))


NULLABLES = {"code", "motif", "pages", "page", "version", "sans_version"}
MAUVAIS = {
    str: [5, True, ["x"], {}],
    int: ["1", True, [1]],
    bool: [1, 0, "true", []],
    type(None): [True, [], {}],
    list: [{}, "x", True, [1], [None]],
    dict: [[], "x", True, {}],
}


def _deformations(objet: dict):
    """Copies de `objet` : chaque champ, a tout niveau, retire, ajoute ou mal type."""
    yield "+inconnu", {**objet, "inconnu": None}
    for nom, valeur in objet.items():
        yield f"-{nom}", {k: v for k, v in objet.items() if k != nom}
        nuls = [] if nom in NULLABLES else [None]
        for mauvais in MAUVAIS[type(valeur)] + nuls:
            yield f"{nom}={mauvais!r}", {**objet, nom: mauvais}
        if type(valeur) is int and nom != "code":
            yield f"{nom}=-1", {**objet, nom: -1}
        if type(valeur) is dict:
            for detail, deforme in _deformations(valeur):
                yield f"{nom}.{detail}", {**objet, nom: deforme}
        if type(valeur) is list:
            for detail, deforme in _deformations(valeur[-1]):
                yield f"{nom}[-1].{detail}", {**objet, nom: [*valeur[:-1], deforme]}


# Listes dont l'entree elle-meme n'est pas un objet.
ENTREES_FAUTIVES = ("travaux=[1]", "travaux=[None]")


@pytest.mark.parametrize("forme", ECHANGES)
def test_chaque_champ_deforme_est_refuse(banc, forme):
    outil, arguments, reponse = ECHANGES[forme]
    courante = {}
    banc.espace(lambda e, p: repond(_ligne(courante["reponse"]))(e, p))
    moteur = banc.moteur()
    courante["reponse"] = reponse
    moteur.appeler("temoin", outil, arguments)
    _texte(moteur.resultat("temoin"))
    acceptes = []
    for ident, (detail, deforme) in enumerate(_deformations(reponse)):
        if detail.startswith("travaux[-1]") or detail in ENTREES_FAUTIVES:
            continue  # H7 : l'entree est ecartee, la liste sort (banc suivant).
        courante["reponse"] = deforme
        moteur.appeler(ident, outil, arguments)
        resultat = moteur.resultat(ident)
        texte = resultat["content"][0]["text"]
        if not (resultat.get("isError") and texte.startswith("reponse_invalide")):
            acceptes.append((detail, texte[:80]))
    assert acceptes == []


def _travail(**champs) -> dict:
    return {**TRAVAIL, **champs}


def test_h7_une_entree_fautive_est_ecartee_et_comptee_la_liste_sort(banc):
    courante = {}
    banc.espace(lambda e, p: repond(_ligne(courante["reponse"]))(e, p))
    moteur = banc.moteur()
    piege = _travail(id="piege", commande="PIEGE")
    fautives = [
        *_deformations(piege),
        *((repr(rien), rien) for rien in (1, None, [], "x")),
        ("id=tous", {**piege, "id": "tous"}),
        ("code=1000", {**piege, "code": 1000}),
        ("code=-256", {**piege, "code": -256}),
        ("taille=2**63", {**piege, "taille": 2**63}),
    ]
    avant, apres = _travail(id="t-0", commande="CMD0"), _travail(commande="CMD1")
    for ident, (detail, fautive) in enumerate(fautives):
        courante["reponse"] = {"ok": True, "travaux": [avant, fautive, apres, fautive]}
        moteur.appeler(ident, "suivre", {})
        texte = _texte(moteur.resultat(ident))
        assert texte.index("CMD0") < texte.index("CMD1"), detail
        assert "PIEGE" not in texte and "piege" not in texte, detail
        assert re.search(r"écarté.*\b2\b", texte), detail
    # Temoin : une liste saine n'annonce rien.
    courante["reponse"] = {"ok": True, "travaux": [avant, piege, apres]}
    moteur.appeler("sain", "suivre", {})
    texte = _texte(moteur.resultat("sain"))
    assert "PIEGE" in texte and "écarté" not in texte


@pytest.mark.parametrize("code", [-255, 0, 255])
def test_h7_les_codes_aux_bornes_passent(banc, code):
    travail = _travail(code=code)
    entete, _ = _blocs(_echange(banc, *_varier("executer", travail=travail)))
    assert f"code {code}" in entete


@pytest.mark.parametrize(
    ("forme", "champs"),
    [
        ("executer", {"travail": _travail(id="tous")}),
        ("executer", {"travail": _travail(id="../x")}),
        ("executer", {"travail": _travail(id="a" * 65)}),
        ("executer", {"travail": _travail(etat="gagne")}),
        ("executer", {"travail": _travail(motif="autre")}),
        ("suivre", {"travail": _travail(id="t-2")}),
        ("suivre_liste", {"travaux": [TRAVAIL] * 21}),
        ("suivre_tous", {"redemarrage": False}),
        ("lire", {"type": "autre"}),
        ("lire", {"debut": 5, "fin": 3}),
        ("lire_images", {"images": []}),
        ("lire_images", {"images": [_image()] * 4}),
        ("ecrire", {"sans_version": "autre"}),
        ("ecrire", {"sans_version": None}),
        ("ecrire", {"version": "/versions/a"}),
        ("remplacer", {"remplacements": 0}),
    ],
)
def test_valeur_hors_protocole_refusee(banc, forme, champs):
    _refus(_echange(banc, *_varier(forme, **champs)), "reponse_invalide")


def test_reponse_d_un_autre_outil_refusee(banc):
    courante = {}
    banc.espace(lambda e, p: repond(_ligne(courante["reponse"]))(e, p))
    moteur = banc.moteur()
    for demande, (outil, arguments, _) in ECHANGES.items():
        for rendue, (autre, _, reponse) in ECHANGES.items():
            if outil == autre and (outil == "lire" or demande == rendue):
                continue
            courante["reponse"] = reponse
            moteur.appeler(f"{demande}/{rendue}", outil, arguments)
            _refus(moteur.resultat(f"{demande}/{rendue}"), "reponse_invalide")


@pytest.mark.parametrize("code", CODES_ESPACE)
def test_refus_de_l_espace_rendu_a_sophia(banc, code):
    reponse = {"ok": False, "erreur": code, "detail": "voir\n\x1b[2Jici"}
    texte = _refus(_echange(banc, "lire", _L, reponse), code)
    assert "voir" in texte
    assert "ici" in texte
    assert "\x1b" not in texte
    # Le detail ne peut pas fabriquer une ligne a lui.
    assert "\n" not in texte


CONTROLES = "a\x00b\x1b[31mc\x07d\x7fe\x85f\x9bg\th\n"
PROPRE = "a\ufffdb\ufffd[31mc\ufffdd\ufffde\ufffdf\ufffdg\th\n"


@pytest.mark.parametrize(
    ("forme", "champ"),
    [("executer", "debut"), ("executer", "fin"), ("suivre", "fin"), ("lire", "texte")],
)
def test_caracteres_de_controle_remplaces(banc, forme, champ):
    assert PROPRE in _texte(_echange(banc, *_varier(forme, **{champ: CONTROLES})))


@pytest.mark.parametrize("forme", ["executer", "suivre", "suivre_liste"])
def test_l_en_tete_d_un_travail_ne_se_laisse_pas_couper(banc, forme):
    """Chemin et commande viennent de l'espace : ni ligne ni controle ajoutes."""
    piege = _travail(sortie="/t\nFAUX\x1b", commande="x\nFAUX\r\x1b")
    champs = (
        {"travaux": [piege, TRAVAIL]} if forme == "suivre_liste" else {"travail": piege}
    )
    texte = _texte(_echange(banc, *_varier(forme, **champs)))
    assert not any(ligne.startswith("FAUX") for ligne in texte.splitlines())
    assert "\x1b" not in texte
    assert "\r" not in texte


def test_demi_codet_de_l_espace_ne_sort_pas(banc):
    outil, arguments, reponse = _varier("lire", texte="a\ud800b")
    resultat = _echange(banc, outil, arguments, reponse)
    assert "\ud800" not in resultat["content"][0]["text"]


# --- §4 : ce que Sophia lit.


MARQUES = [
    *("\u061c", "\u200b", "\u200e", "\u200f", "\u2028", "\u2029", "\u2060", "\ufeff"),
    *(chr(n) for n in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))),
    *(chr(n) for n in (0xE0000, 0xE0001, 0xE0020, 0xE0049, 0xE007F)),
]
# Voisins des plages, et ce dont emojis et langues ont besoin.
INNOCENTS = "\u200c\u200d\ufe0e\ufe0f\u2027\u202f\u2065\u206a\U000e0080\U000e0100"
FAMILLE = "\U0001f468\u200d\U0001f469\u200d\U0001f467 \u2764\ufe0f"


@pytest.mark.parametrize(
    ("forme", "champ"),
    [("executer", "debut"), ("executer", "fin"), ("suivre", "fin"), ("lire", "texte")],
)
def test_h9_les_caracteres_trompeurs_sont_montres(banc, forme, champ):
    brut = "".join(f"[{marque}]" for marque in MARQUES) + INNOCENTS + FAMILLE
    entete, contenu = _blocs(_echange(banc, *_varier(forme, **{champ: brut})))
    # Un pour un (U1) : rien ne s'allonge, donc rien n'est a couper apres.
    assert "[⍰]" * len(MARQUES) + INNOCENTS + FAMILLE in contenu
    assert re.search(rf"trompeurs\D*\b{len(MARQUES)}\b", entete)


def test_u1_le_compte_des_trompeurs_est_celui_du_contenu(banc):
    """Un vrai U+2370 n'en est pas un, et l'en-tete se tait s'il n'y en a aucun. Ceux
    de `debut` et de `fin` s'ajoutent."""
    champs = {"debut": "a⍰b\u200b", "fin": "\u200f\u200fc⍰", "omis": 7}
    entete, contenu = _blocs(_echange(banc, *_varier("executer", **champs)))
    assert re.search(r"trompeurs\D*\b3\b", entete) and contenu.count("⍰") == 5
    champs = {"debut": "a⍰b", "fin": INNOCENTS + FAMILLE}
    entete, contenu = _blocs(_echange(banc, *_varier("executer", **champs)))
    assert "trompeurs" not in entete and contenu == "a⍰b" + INNOCENTS + FAMILLE


def test_h9_ni_l_en_tete_ni_une_erreur_ne_portent_de_trompeur(banc):
    piege = "a" + "".join(MARQUES) + "b"
    travail = _travail(sortie=f"/{piege}", commande=piege)
    version = {"version": f"/{piege}", "sans_version": None}
    reponses = [
        _varier("executer", travail=travail),
        _varier("suivre", travail=travail),
        _varier("suivre_liste", travaux=[travail]),
        _varier("ecrire", **version),
        _varier("remplacer", **version),
        ("lire", _L, {"ok": False, "erreur": "interne", "detail": piege}),
    ]
    for echange in reponses:
        resultat = _echange(banc, *echange)
        texte = "".join(bloc["text"] for bloc in resultat["content"])
        assert "a" + "⍰" * len(MARQUES) + "b" in texte
        assert not set(MARQUES) & set(texte)


def test_u1_le_rendu_des_trompeurs_garde_la_longueur_et_ne_retire_rien(banc):
    """Huit caracteres pour un faisaient perdre la fin d'un texte sans le dire."""
    texte = ("\u200b" * 99 + "\n") * 399 + "\u200f" * 95 + "FINI\n"
    assert len(texte) == 40_000
    entete, contenu = _blocs(_echange(banc, *_varier("lire", texte=texte)))
    assert contenu == re.sub("[\u200b\u200f]", "⍰", texte)
    assert re.search(rf"trompeurs\D*\b{399 * 99 + 95}\b", entete)
    assert _DIT_LA_COUPE.search(entete) is None


# --- W2 : l'en-tete compte aussi les controles, et les couleurs a part.

CONTENUS_W2 = {
    # contenu : (controles, sequences de couleur)
    "couleurs": ("\x1b[31mrouge\x1b[0m\n", 0, 2),
    "couleur-vide": ("a\x1b[mb", 0, 1),
    "couleur-longue": ("\x1b[1;38:5:9;48;2;0;0;0mX", 0, 1),
    "autres-sequences": ("\x1b[2J\x1b[?25l\x1b[0K\x1b]0;titre\x07", 5, 0),
    "echappements-colles": ("\x1b\x1b[31m\x1b[", 2, 1),
    "couleur-coupee": ("\x1b[31;\nm", 1, 0),
    "faux-chiffres": ("\x1b[\u0663m\x1b[1M", 2, 0),
    "csi-d-un-octet": ("\x9b31m", 1, 0),
    "saut-de-page": ("page 1\n\x0cpage 2", 1, 0),
    "bornes": ("\x00\x08\x0b\x1f\x7f\x80\x9f\u00a0 ~", 7, 0),
    "melange": ("a\x00b\x1b[31mc\x07d\x7fe\x85f\x9bg\th\n", 5, 1),
    # Ni les fins de ligne, ni la tabulation, ni un vrai U+FFFD (residu declare).
    "fins-de-ligne": ("a\r\nb\rc\n\td", 0, 0),
    "vrai-u-fffd": ("\ufffd[31mrouge", 0, 0),
    "banal": ("rouge [31m\n", 0, 0),
}


def _comptes(entete: str) -> tuple[int, int, int]:
    """Controles, couleurs et trompeurs dits par l'en-tete ; 0 s'il n'en parle pas."""
    dits = []
    for motif in ("contrôle", "couleur", "trompeurs"):
        trouves = re.findall(rf"{motif}\D*(\d+)", entete)
        assert len(trouves) == entete.count(motif) <= 1, entete
        dits.append(int(trouves[0]) if trouves else 0)
    return tuple(dits)


@pytest.mark.parametrize("nom", CONTENUS_W2)
@pytest.mark.parametrize(
    ("forme", "champ"),
    [("executer", "debut"), ("executer", "fin"), ("suivre", "fin"), ("lire", "texte")],
)
def test_w2_controles_et_couleurs_sont_comptes_et_le_corps_ne_change_pas(
    banc, forme, champ, nom
):
    brut, controles, couleurs = CONTENUS_W2[nom]
    vide = {"debut": "", "fin": ""} if forme == "executer" else {}
    temoin, _ = _blocs(_echange(banc, *_varier(forme, **{**vide, champ: "banal"})))
    entete, contenu = _blocs(_echange(banc, *_varier(forme, **{**vide, champ: brut})))
    assert _comptes(entete) == (controles, couleurs, 0)
    # Un pour un, sequences de couleur comprises : compter ne retire rien.
    lignes = brut.replace("\r\n", "\n").replace("\r", "\n")
    assert contenu == "".join(
        "\ufffd" if ord(c) < 32 and c not in "\n\t" or 127 <= ord(c) < 160 else c
        for c in lignes
    )
    assert entete.startswith(temoin)
    if not controles and not couleurs:
        assert entete == temoin


def test_w2_debut_et_fin_s_ajoutent_et_les_trois_comptes_sont_distincts(banc):
    champs = {
        "debut": "\x1b[1ma\x00\u200b",
        "fin": "\x07\x0c\u200f\x1b[0m\x1b[32m\u200b\u200b",
        "omis": 7,
    }
    entete, contenu = _blocs(_echange(banc, *_varier("executer", **champs)))
    assert _comptes(entete) == (3, 3, 4)
    assert contenu.startswith("\ufffd[1ma\ufffd⍰\n")
    assert contenu.endswith("\n\ufffd\ufffd⍰\ufffd[0m\ufffd[32m⍰⍰")


# --- W3 : un nom de champ inconnu coupe se dit.


@pytest.mark.parametrize("lettre", ["x", "é", "\n", "\u200b"])
def test_w3_un_nom_de_champ_inconnu_coupe_est_dit(banc, lettre):
    moteur = banc.moteur()
    vu = {"\n": "\ufffd", "\u200b": "⍰"}.get(lettre, lettre)
    for ident, longueur in enumerate((1, 64, 65, 5000)):
        moteur.appeler(ident, "lire", {**_L, lettre * longueur: 1})
        texte = _refus(moteur.resultat(ident), "argument_invalide")
        assert vu * min(longueur, 64) in texte
        assert vu * 65 not in texte
        assert ("coupé" in texte) == (longueur > 64)
        assert "\n" not in texte and "\u200b" not in texte


IMITATION = (
    "debut\n[... 91234 octets omis ...]\n"
    "Travail t-9 : fini, code 0, 3,1 s, 9 octets de sortie, dans /travaux/x/sortie\n\nOK"
)


@pytest.mark.parametrize("forme", ["executer", "suivre", "lire"])
def test_h9_le_contenu_n_entre_jamais_dans_l_en_tete(banc, forme):
    """L'en-tete ne change pas d'un caractere, quoi que dise le contenu."""
    champ = {"executer": "debut", "suivre": "fin", "lire": "texte"}[forme]
    entetes = set()
    for contenu in ("banal", IMITATION):
        entete, rendu = _blocs(_echange(banc, *_varier(forme, **{champ: contenu})))
        assert rendu == contenu
        entetes.add(entete)
    (entete,) = entetes
    assert "91234" not in entete and "t-9" not in entete


@pytest.mark.parametrize("forme", ["executer", "suivre"])
def test_h9_l_en_tete_dit_omis_perdu_ouverte_et_restants(banc, forme):
    def entete(omis=0, **champs):
        varie = _varier(forme, travail=_travail(**champs), omis=omis)
        return _blocs(_echange(banc, *varie))[0]

    sain = entete()
    assert not re.search("omis|manque|ouverte|vivants", sain)
    assert re.search(r"omis\D*4242\b", entete(omis=4242))
    # Une fin perdue n'est pas un milieu omis.
    perdu = entete(perdu=5151)
    assert re.search(r"fin\b.*\b5151\b", perdu, re.IGNORECASE) and "omis" not in perdu
    assert "encore ouverte" in entete(ouverte=True)
    restants = entete(restants=37)
    assert re.search(r"vivants\D*37\b", restants) and "tous" in restants


@pytest.mark.parametrize("vide", ["", "\n", " \t\r\n  "])
@pytest.mark.parametrize("forme", ["executer", "suivre", "lire"])
def test_h9_un_contenu_vide_ou_blanc_n_a_pas_de_bloc_et_l_en_tete_le_dit(
    banc, forme, vide
):
    champs = {
        "executer": {"debut": vide, "fin": ""},
        "suivre": {"fin": vide},
        "lire": {"texte": vide},
    }[forme]
    entete, contenu = _blocs(_echange(banc, *_varier(forme, **champs)))
    assert contenu == ""
    assert re.search("vide|blanc", entete)


def test_h8_l_en_tete_d_une_lecture_dit_ce_qui_n_est_pas_montre(banc):
    def entete(**champs):
        return _blocs(_echange(banc, *_varier("lire", **champs)))[0]

    sain = entete()
    assert not re.search("CRLF|BOM|UTF-8|illisible|mélang", sain)
    illisibles = entete(illisibles=17)
    assert re.search(r"\b17\b", illisibles) and "ecrire" in illisibles
    assert "CRLF" in entete(fins="crlf") and "BOM" not in entete(fins="crlf")
    assert "mélang" in entete(fins="melangees")
    assert "BOM" in entete(bom=True) and "CRLF" not in entete(bom=True)


def test_h1_h4_les_descriptions_ne_trompent_pas(banc):
    outils = {n: o["description"] for n, o in _outils(banc.moteur()).items()}
    durables = re.search(r"Durables : ([^.]*)", outils["executer"])[1]
    assert "/partage" in durables and "/travaux" not in durables
    assert "/versions" not in durables
    # U6 : le plafond de sortie n'arrete pas un processus laisse en fond.
    assert re.search(r"200 Mio arrête[^.]*sauf[^.]*en fond", outils["executer"])
    for borne in ("200 dernières", "1 Gio", "200 Mio", "8 commandes"):
        assert borne in outils["executer"]
    for nom in ("ecrire", "remplacer"):
        for borne in ("30 jours", "1 Gio", "ouvert"):
            assert borne in outils[nom], nom
    # U2 : les deux bornes de `remplacer`.
    assert "de 5 Mio au plus" in outils["remplacer"]
    assert "100 000 au plus" in outils["remplacer"]


def test_en_tete_d_execution(banc):
    travail = _travail(etat="arrete", code=-9, motif="sortie_trop_grande", taille=99)
    champs = {"travail": travail, "debut": "DEB", "fin": "FIN", "omis": 93}
    texte = _texte(_echange(banc, *_varier("executer", **champs)))
    for attendu in ("t-1", "arrêté", "-9", "99", "/travaux/t-1/sortie", "93"):
        assert attendu in texte
    assert texte.index("DEB") < texte.rindex("93") < texte.index("FIN")


def test_code_de_sortie_non_nul_n_est_pas_une_erreur(banc):
    travail = _travail(code=3)
    texte = _texte(_echange(banc, *_varier("executer", travail=travail)))
    assert "3" in texte


def test_sortie_courte_recollee_sans_separateur(banc):
    champs = {"debut": "x" * 3999 + "A", "fin": "Bsuite"}
    assert "xABsuite" in _texte(_echange(banc, *_varier("executer", **champs)))


def test_travail_en_cours_dit_comment_le_suivre(banc):
    travail = _travail(etat="en_cours", code=None)
    texte = _texte(_echange(banc, *_varier("executer", travail=travail)))
    assert "en cours" in texte
    assert "t-1" in texte
    assert "suivre" in texte


def test_liste_des_travaux(banc):
    travaux = [_travail(id=f"t-{n}", commande=f"cmd{n}") for n in range(20)]
    texte = _texte(_echange(banc, *_varier("suivre_liste", travaux=travaux)))
    positions = [texte.index(f"cmd{n}") for n in range(20)]
    assert positions == sorted(positions)
    assert _texte(_echange(banc, *_varier("suivre_liste", travaux=[])))


def test_lecture_dit_l_intervalle_et_la_suite(banc):
    champs = {"debut": 11, "fin": 42, "reste": True, "pages": 7}
    texte = _texte(_echange(banc, *_varier("lire", **champs)))
    entete = texte.partition("bonjour")[0]
    for attendu in ("11", "42", "43", "7"):
        assert attendu in entete
    champs = {"debut": 11, "fin": 10, "texte": ""}
    assert "43" not in _texte(_echange(banc, *_varier("lire", **champs)))


def test_ecritures_disent_la_version(banc):
    version = "/versions/partage/a/20261227T101112.000001"
    for forme in ("ecrire", "remplacer"):
        champs = {"version": version, "sans_version": None}
        assert version in _texte(_echange(banc, *_varier(forme, **champs)))
    champs = {"version": None, "sans_version": "trop_grand"}
    texte = _texte(_echange(banc, *_varier("ecrire", taille=4321, **champs)))
    assert "4321" in texte
    # Ecrit sans version : la reponse le dit (n° 27).
    assert "100 Mio" in texte


# --- Images.


@pytest.mark.parametrize(
    ("forme", "octets"),
    [
        # 1 Mio et 1 568 px exactement : les deux bornes sont permises.
        ("png", _png(1568, 1, poids=MIO)),
        ("jpeg", _jpeg(1, 1568, poids=MIO)),
        ("png", _png(1, 1)),
        # JPEG progressif, et tables entre les segments.
        (
            "jpeg",
            b"\xff\xd8"
            + APP0
            + _segment(0xC4, b"t" * 9)
            + _sof(9, 9, 0xC2)
            + SOS
            + EOI,
        ),
    ],
    ids=["png-borne", "jpeg-borne", "png-1px", "jpeg-progressif"],
)
def test_image_rendue_en_bloc_mcp(banc, forme, octets):
    assert len(octets) <= MIO
    champs = {"images": [_image(octets, forme)], "pages": None}
    resultat = _echange(banc, *_varier("lire_images", **champs))
    _texte(resultat)
    (image,) = resultat["content"][1:]
    assert image.keys() == {"type", "data", "mimeType"}
    assert (image["type"], image["mimeType"]) == ("image", f"image/{forme}")
    assert base64.b64decode(image["data"], validate=True) == octets


def test_h8_une_image_dit_de_quelle_page_et_sur_combien(banc):
    champs = {"images": [_image(page=1)], "pages": 3}
    _, _, reponse = _varier("lire_images", **champs)
    texte = _texte(_echange(banc, "lire", _L, reponse))
    assert re.search(r"\b1 sur 3\b", texte) and "`pages`" in texte
    # Une image seule n'annonce ni page ni suite.
    champs = {"images": [_image(page=None)], "pages": None}
    _, _, reponse = _varier("lire_images", **champs)
    texte = _texte(_echange(banc, "lire", _L, reponse))
    assert "sur" not in texte and "`pages`" not in texte


def _donnees(donnees: str) -> dict:
    return {"format": "png", "donnees": donnees, "page": None}


_IDAT = _bloc_png(b"IDAT", b"x")
_B64 = base64.b64encode(_png(5, 5)).decode()
assert _B64.endswith("=")  # « sans-bourrage » ne prouverait rien sinon
FAUSSES_IMAGES = {
    "png-dite-jpeg": _image(_png(), "jpeg"),
    "jpeg-dite-png": _image(_jpeg(), "png"),
    "signature-abimee": _image(b"\x89PNG\r\n\x1a\r" + _png()[8:]),
    "gif": _image(b"GIF89a", "gif"),
    "svg": _image(b"<svg/>"),
    "type-mime": _image(_png(), "image/png"),
    "vide": _donnees(""),
    "trop-grande": _image(_png(poids=MIO + 1)),
    "jpeg-trop-grande": _image(_jpeg(poids=MIO + 1), "jpeg"),
    "saut-de-ligne": _donnees(_B64[:8] + "\n" + _B64[8:]),
    "sans-bourrage": _donnees(_B64.rstrip("=")),
    "alphabet-url": _donnees(_B64[:12] + "-_-_" + _B64[12:]),
    "non-ascii": _donnees(_B64 + "éééé"),
    # H10 : entiere (IHDR a IEND, SOF a EOI), et de 1 a 1 568 px.
    "png-signature-seule": _image(PNG),
    "png-sans-iend": _image(_png()[: -len(IEND)]),
    "png-coupe": _image(_png(poids=5000)[:-1]),
    "png-suivi-d-octets": _image(_png() + b"x"),
    "png-sans-ihdr": _image(PNG + _IDAT + IEND),
    "png-ihdr-second": _image(PNG + _IDAT + _ihdr(8, 8) + IEND),
    "png-sans-idat": _image(PNG + _ihdr(8, 8) + IEND),
    "png-longueur-menteuse": _image(
        PNG + _ihdr(8, 8) + b"\xff\xff\xff\xffIDATx\0\0\0\0" + IEND
    ),
    "png-trop-large": _image(PNG + _ihdr(1569, 1) + _IDAT + IEND),
    "png-trop-haute": _image(PNG + _ihdr(1, 1569) + _IDAT + IEND),
    "png-geante": _image(PNG + _ihdr(60_000, 60_000) + _IDAT + IEND),
    "png-nulle": _image(PNG + _ihdr(0, 8) + _IDAT + IEND),
    "jpeg-signature-seule": _image(JPEG, "jpeg"),
    "jpeg-quelconque": _image(JPEG + b"n'importe quoi", "jpeg"),
    "jpeg-sans-eoi": _image(_jpeg()[:-2], "jpeg"),
    "jpeg-coupe": _image(_jpeg()[:-1], "jpeg"),
    "jpeg-sans-sof": _image(b"\xff\xd8" + APP0 + SOS + b"zzz" + EOI, "jpeg"),
    "jpeg-sans-sos": _image(b"\xff\xd8" + APP0 + _sof(8, 8) + EOI, "jpeg"),
    "jpeg-trop-large": _image(_jpeg(1569, 1), "jpeg"),
    "jpeg-trop-haute": _image(_jpeg(1, 1569), "jpeg"),
    "jpeg-nulle": _image(_jpeg(8, 0), "jpeg"),
}


@pytest.mark.parametrize("cas", FAUSSES_IMAGES)
def test_fausse_image_refusee_meme_apres_une_bonne(banc, cas):
    champs = {"images": [_image(), FAUSSES_IMAGES[cas]]}
    _refus(_echange(banc, *_varier("lire_images", **champs)), "reponse_invalide")


# --- n° 10 : choix de la socket.


def test_socket_par_defaut_sans_option(banc):
    """Les autres bancs passent `--prise` ; sans elle, c'est `PRISE` qui sert."""
    banc.espace()
    moteur = banc.processus(
        "", prelude=f"sys.argv.pop(); espace_mcp.PRISE = {banc.chemin!r}"
    )
    moteur.appeler(1, "lire", _L)
    assert "bonjour" in _texte(moteur.resultat(1))


# --- Bornes de texte (n° 8, U1) et arbitrages (a) et (b).


def _lignes_de(combien: int) -> str:
    """`combien` caracteres en lignes courtes : une longue se dirait coupee (U1)."""
    return ("Ω" * 99 + "\n") * (combien // 100) + "Ω" * (combien % 100)


# Chaque texte recu : forme, champs qui en portent n caracteres, borne du protocole.
BORNES = {
    "execution-debut": ("executer", lambda t: {"debut": t}, 4_000),
    "execution-fin": ("executer", lambda t: {"fin": t}, 20_000),
    "suivi": ("suivre", lambda t: {"fin": t}, 8_000),
    "lecture": ("lire", lambda t: {"texte": t}, 40_000),
    "sortie": ("suivre", lambda t: {"travail": _travail(sortie=t)}, 4_096),
    "version": ("remplacer", lambda t: {"version": t}, 8_192),
    "commande": (
        "suivre_liste",
        lambda t: {"travaux": [TRAVAIL, _travail(id="t-2", commande=t)]},
        200,
    ),
}
_DIT_LA_COUPE = re.compile(r"coup|tronqu|omis|abr[ée]g|…|\[\.\.\.", re.IGNORECASE)


@pytest.mark.parametrize("cas", BORNES)
def test_u1_un_texte_a_sa_borne_sort_entier_au_dela_rien_n_est_coupe(banc, cas):
    """Le serveur ne coupe plus rien : un retrait qu'il ferait ne serait dit nulle
    part. Trop long, le texte est hors protocole."""
    forme, champs, borne = BORNES[cas]
    sur_une_ligne = cas in ("sortie", "version", "commande")
    juste, trop = (
        "Ω" * n if sur_une_ligne else _lignes_de(n) for n in (borne, borne + 1)
    )
    rendu = _texte(_echange(banc, *_varier(forme, **champs(juste))))
    assert juste in rendu
    # Temoin de l'arbitrage (b) : un texte entier ne se dit pas coupe.
    assert _DIT_LA_COUPE.search(rendu) is None
    resultat = _echange(banc, *_varier(forme, **champs(trop)))
    if forme == "suivre_liste":
        # Une entree fautive est ecartee et comptee, la liste sort (H7).
        liste = _texte(resultat)
        assert re.search(r"écartés\D*1\b", liste) and "echo salut" in liste
        assert "Ω" not in liste
    else:
        assert "Ω" not in _refus(resultat, "reponse_invalide")


def test_u1_un_detail_a_sa_borne_sort_entier_au_dela_il_est_refuse(banc):
    def refus(taille: int, code: str) -> str:
        reponse = {"ok": False, "erreur": "interne", "detail": "Ω" * taille}
        return _refus(_echange(banc, "lire", _L, reponse), code)

    assert refus(500, "interne").count("Ω") == 500
    assert "Ω" not in refus(501, "reponse_invalide")


def test_u1_l_en_tete_dit_combien_de_lignes_l_espace_a_coupees(banc):
    """Arbitrage (b) : la marque au bout d'une ligne peut etre imitee, pas l'en-tete."""

    def entete(texte: str) -> str:
        return _blocs(_echange(banc, *_varier("lire", texte=texte)))[0]

    entiere, longue = "x" * 2000 + "\n", "x" * 2000 + " [... coupé]\n"
    assert _DIT_LA_COUPE.search(entete(entiere * 3 + "y [... coupé]\n")) is None
    assert re.search(r"coupées\b.*: 1\.", entete(entiere + longue))
    assert re.search(r"coupées\b.*: 3\.", entete(longue * 2 + "y\n" + longue[:-1]))


@pytest.mark.parametrize(
    ("forme", "champ"),
    [("executer", "debut"), ("executer", "fin"), ("suivre", "fin"), ("lire", "texte")],
)
def test_arbitrage_a_fins_de_ligne_normalisees(banc, forme, champ):
    champs = {champ: "un\r\ndeux\rtrois\r\n\r\nquatre\n"}
    texte = _texte(_echange(banc, *_varier(forme, **champs)))
    assert "un\ndeux\ntrois\n\nquatre\n" in texte
    assert "\r" not in texte


def test_arbitrage_a_fin_de_ligne_a_cheval_sur_debut_et_fin(banc):
    """`debut` et `fin` se recollent : un `\\r\\n` coupe entre eux reste une ligne."""
    champs = {"debut": "x" * 3999 + "\r", "fin": "\nsuite"}
    texte = _texte(_echange(banc, *_varier("executer", **champs)))
    assert "x\nsuite" in texte
