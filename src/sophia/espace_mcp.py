"""Serveur MCP de l'espace de travail : cinq outils, et le client de sa socket.

Script `sophia-espace`, lance par le moteur, stdio. Il tourne du cote de confiance :
les definitions d'outils sont ici, constantes, et l'espace arrete ne les change pas.
L'execution est ailleurs, derriere une socket Unix, dans un conteneur dont un script
peut avoir pris le controle : **sa reponse est une entree tierce** (taille, JSON,
types, champs, caracteres de controle, lenteur), refusee en `reponse_invalide`.

Aucun chemin recu n'est ouvert ici, et rien de l'environnement n'est transmis : la
requete ne contient que les arguments valides de l'outil.

Protocole avec l'espace, une connexion par requete : l'espace accueille par
`{"v":1}`, le client envoie une ligne JSON, l'espace repond une ligne JSON. Rien
n'est envoye avant l'accueil : sans lui, rien n'a tourne et le client peut
reessayer. Apres l'envoi, jamais de relance : la commande tournerait deux fois.

Deux delais, chacun global a sa phase et jamais remis a zero par une lecture :
`ACCUEIL_S` pour obtenir une place puis l'accueil, puis le delai de reponse de l'outil.
"""

import argparse
import base64
import json
import os
import re
import signal
import socket
import struct
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from typing import BinaryIO, NoReturn

from sophia.sortie_lecteur import SortieRejetee, decoder_strict

PRISE = "/run/sophia-espace/espace.sock"
VERSIONS_MCP = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

ACCUEIL_S = 20.0
PAUSE_S = 0.2
# Delai de reponse : `attente` plus cette marge, ou `REPONSE_S` sans `attente`.
MARGE_S = 20.0
REPONSE_S = 60.0

APPELS_MAX = 8
# Appels recus et pas encore finis, places comprises : au-dela, refus immediat.
APPELS_EN_FILE_MAX = 64

MIO = 1024 * 1024
ACCUEIL_MAX = 4096
REQUETE_MAX = 12 * MIO
# Meme borne dans `espace_interne`. La plus grosse reponse legitime, 3 images de
# 1 Mio en base64, fait 4 Mio.
REPONSE_MAX = 6 * MIO
# Toute valeur JSON au-dela de la premiere coute une virgule ou une ouverture. Une
# reponse honnete n'en a que dans ses textes (40 000 caracteres au plus) : compter
# avant de decoder evite que 6 Mio de `[0,0,...` deviennent des centaines de Mio.
STRUCTURE_MAX = 100_000

CONTENU_MAX = 5 * MIO
CHEMIN_MAX = 4096
# Un argument de programme tient en 128 Kio, octet nul compris (execve(2),
# MAX_ARG_STRLEN pour des pages de 4 Kio).
COMMANDE_OCTETS_MAX = 131_071
ATTENTE_MAX = 110
PAGES_MAX = 3
DEBUT_MAX = 4_000
FIN_MAX = 20_000
SUIVI_MAX = 8_000
TEXTE_MAX = 40_000
# Une ligne plus longue porte la marque de coupure de l'espace.
LIGNE_MAX = 2_000
COMMANDE_RENDUE_MAX = 200
DETAIL_MAX = 500
TRAVAUX_MAX = 20
IMAGE_MAX = MIO
COTE_MAX = 1568
ENTIER_MAX = 2**63 - 1

_ID_TRAVAIL = re.compile(r"[a-z0-9-]{1,64}")
_PAGES = re.compile(r"([1-9][0-9]{0,5})(?:-([1-9][0-9]{0,5}))?")
_FIN_DE_LIGNE = re.compile(r"\r\n?")
# Categories Unicode Cc (sauf \n et \t) et Cs.
_CONTROLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
# Couleur ou style d'un terminal : un seul controle, ESC.
_COULEUR = re.compile(r"\x1b\[[0-9;:]*m")
# Invisibles, ou capables de changer l'ordre ou la mise en lignes de ce qui est lu.
# U+200C, U+200D et les selecteurs de variante passent : emojis et langues en ont besoin.
_TROMPEURS = re.compile(
    r"[\u061c\u200b\u200e\u200f\u2028-\u202e\u2060\u2066-\u2069\ufeff"
    r"\U000e0000-\U000e007f]"
)
_ETATS = {
    "en_cours": "en cours",
    "fini": "fini",
    "arrete": "arrêté",
    "interrompu": "interrompu par un redémarrage de l'espace",
}
_FINS = {
    "lf": "",
    "crlf": "fins de ligne CRLF",
    "melangees": "fins de ligne mélangées (LF, CRLF, CR)",
}
_SANS_VERSION = {
    "neuf": "Fichier neuf.",
    "identique": "Contenu déjà identique : aucune version gardée.",
    "trop_grand": "Ancien contenu NON gardé : plus de 100 Mio.",
}

# Codes que l'espace peut rendre, et leur sens pour Sophia.
_ERREURS_ESPACE = {
    "argument_invalide": "argument refusé",
    "occupe": "l'espace est occupé, rien n'a été fait ; réessayer plus tard",
    "delai": "délai dépassé",
    "introuvable": "chemin introuvable",
    "pas_un_fichier": "ce n'est pas un fichier régulier",
    "pas_du_texte": "ce n'est pas du texte",
    "trop_grand": "trop grand",
    "ancien_absent": "`ancien` est absent du fichier, rien n'est changé",
    "ancien_multiple": "`ancien` apparaît plusieurs fois, rien n'est changé ; "
    "donner plus de contexte, ou `tout`",
    "travail_inconnu": "travail inconnu",
    "disque_plein": "le disque de l'espace est plein",
    "outil_absent": "un programme manque dans l'espace",
    "interne": "erreur interne",
}
# Codes du client seul. `espace_indisponible` affirme que rien n'a tourne : l'espace
# n'a pas le droit de le dire a sa place.
_ERREURS_CLIENT = {
    "espace_indisponible": "l'espace ne répond pas, rien n'a été lancé",
    "etat_inconnu": "liaison coupée après l'envoi : l'action a pu avoir lieu ; "
    "vérifier avec `suivre` ou `lire` avant de recommencer",
    "reponse_invalide": "réponse de l'espace refusée : l'action a pu avoir lieu ; "
    "vérifier avant de recommencer",
}
_SENS = _ERREURS_ESPACE | _ERREURS_CLIENT


def _schema(proprietes: dict, *requis: str) -> dict:
    return {
        "type": "object",
        "properties": proprietes,
        "required": list(requis),
        "additionalProperties": False,
    }


def _texte(description: str, maximum: int, minimum: int = 1, **autres: object) -> dict:
    bornes = {"minLength": minimum, "maxLength": maximum}
    return {"type": "string", "description": description, **bornes, **autres}


def _entier(description: str, minimum: int, maximum: int, defaut: int) -> dict:
    bornes = {"minimum": minimum, "maximum": maximum, "default": defaut}
    return {"type": "integer", "description": description, **bornes}


def _drapeau(description: str) -> dict:
    return {"type": "boolean", "description": description, "default": False}


_CHEMIN = _texte("Chemin absolu dans l'espace.", CHEMIN_MAX)

# Seule definition des entrees : `_valider` applique ces schemas-la.
OUTILS: tuple[dict, ...] = (
    {
        "name": "executer",
        "description": (
            "Exécute une commande bash dans ton espace de travail isolé (Debian, "
            "root, Internet, sans accès à la maison). Rend l'état, le code de "
            "sortie et la sortie, dont le milieu est omis si elle est longue. Une "
            "commande plus longue que `attente` continue en fond : `suivre` la "
            "relit ou l'arrête. 8 commandes à la fois ; une sortie de plus de 200 Mio "
            "arrête la commande, sauf ce qui reste en fond. Pas d'entrée interactive. "
            "Durables : /partage et /root. /travaux ne garde que les sorties des 200 "
            "dernières commandes (1 Gio au plus) : ne rien y ranger."
        ),
        "inputSchema": _schema(
            {
                "commande": _texte("Commande ou script bash.", 32_768),
                "dossier": _texte(
                    "Dossier de départ, chemin absolu.", CHEMIN_MAX, default="/partage"
                ),
                "attente": _entier(
                    "Secondes à attendre la fin. 0 : rendre la main aussitôt.",
                    0,
                    ATTENTE_MAX,
                    100,
                ),
            },
            "commande",
        ),
    },
    {
        "name": "suivre",
        "description": (
            "Donne l'état d'un travail lancé par `executer` et la fin de sa sortie. "
            "Sans `travail` : liste les 20 derniers. `arreter` arrête le travail ; "
            'avec travail="tous", il redémarre l\'espace et interrompt tout.'
        ),
        "inputSchema": _schema(
            {
                "travail": _texte("Identifiant du travail, ou `tous`.", 64),
                "attente": _entier(
                    "Secondes à attendre la fin du travail.", 0, ATTENTE_MAX, 0
                ),
                "arreter": _drapeau("Arrêter le travail."),
            }
        ),
    },
    {
        "name": "lire",
        "description": (
            "Lit un fichier de l'espace : texte, image ou PDF. Un PDF rend son "
            "texte, ou l'image des pages demandées par `pages`. Un texte long se lit "
            "par morceaux, avec `debut`. L'en-tête dit ce qui n'est pas montré ; un "
            "caractère invisible trompeur est montré ⍰."
        ),
        "inputSchema": _schema(
            {
                "chemin": _CHEMIN,
                "debut": _entier("Première ligne à lire.", 1, 1_000_000_000, 1),
                "lignes": _entier("Nombre de lignes au plus.", 1, 2_000, 2_000),
                "pages": _texte(
                    "PDF ou image de plusieurs pages : page ou intervalle à voir en "
                    "image, 3 pages au plus. Exemple : 1-3.",
                    13,
                ),
            },
            "chemin",
        ),
    },
    {
        "name": "ecrire",
        "description": (
            "Écrit un fichier texte entier dans l'espace, dossiers parents compris. "
            "Un fichier existant est remplacé ; son ancien contenu est gardé 30 jours "
            "au plus dans /versions (1 Gio en tout), sauf au-delà de 100 Mio. Un "
            "programme qui tient le fichier ouvert continue d'écrire dans l'ancien."
        ),
        "inputSchema": _schema(
            {
                "chemin": _CHEMIN,
                "contenu": _texte("Contenu complet, 5 Mio au plus.", CONTENU_MAX, 0),
            },
            "chemin",
            "contenu",
        ),
    },
    {
        "name": "remplacer",
        "description": (
            "Remplace un passage exact d'un fichier texte UTF-8 de l'espace, de 5 Mio "
            "au plus, résultat compris. `ancien` doit y être une seule fois, sauf avec "
            "`tout` (100 000 au plus). Les fins de ligne du fichier sont gardées. "
            "L'ancien contenu est gardé 30 jours au plus dans /versions (1 Gio en "
            "tout). Un programme qui tient le fichier ouvert écrit encore dans l'ancien."
        ),
        "inputSchema": _schema(
            {
                "chemin": _CHEMIN,
                "ancien": _texte("Passage exact à remplacer.", CONTENU_MAX),
                "nouveau": _texte("Texte qui le remplace.", CONTENU_MAX, 0),
                "tout": _drapeau("Remplacer toutes les occurrences."),
            },
            "chemin",
            "ancien",
            "nouveau",
        ),
    },
)
_SCHEMAS: Mapping[str, dict] = {o["name"]: o["inputSchema"] for o in OUTILS}
_TYPES = {"string": str, "integer": int, "boolean": bool}


class ErreurEspace(Exception):
    """Refus d'un appel d'outil : un code de `_SENS`, et un detail deja borne."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code, detail)
        self.code = code
        self.detail = detail

    def __str__(self) -> str:
        suite = f" ({self.detail})" if self.detail else ""
        return f"{self.code} : {_SENS[self.code]}{suite}"


class _LigneRefusee(Exception):
    """Ligne trop longue, ou suivie d'octets que le protocole n'attend pas."""


def _nettoyer(texte: str) -> str:
    """Fins de ligne rendues `\\n`, autres controles et trompeurs remplaces un pour un :
    jamais plus long que `texte`, donc rien a couper ensuite."""
    rendu = _CONTROLE.sub("\ufffd", _FIN_DE_LIGNE.sub("\n", texte))
    return _TROMPEURS.sub("⍰", rendu)


def _sur_une_ligne(texte: str) -> str:
    return re.sub(r"[\n\t]", "\ufffd", _nettoyer(texte))


# --- Arguments : valides avant toute connexion.


def _refuser(detail: str) -> NoReturn:
    raise ErreurEspace("argument_invalide", detail)


def _valider_champ(nom: str, regle: dict, valeur: object) -> None:
    if type(valeur) is not _TYPES[regle["type"]]:
        _refuser(f"`{nom}` : type {regle['type']} attendu")
    if type(valeur) is int and not regle["minimum"] <= valeur <= regle["maximum"]:
        _refuser(f"`{nom}` : de {regle['minimum']} à {regle['maximum']}")
    if type(valeur) is str:
        if not regle["minLength"] <= len(valeur) <= regle["maxLength"]:
            _refuser(
                f"`{nom}` : de {regle['minLength']} à {regle['maxLength']} caractères"
            )
        if re.search(r"[\ud800-\udfff]", valeur):
            _refuser(f"`{nom}` n'est pas de l'Unicode valide")
        octets = len(valeur.encode("utf-8"))
        if nom in ("chemin", "dossier") and (
            not valeur.startswith("/") or octets > CHEMIN_MAX
        ):
            _refuser(f"`{nom}` : chemin absolu de {CHEMIN_MAX} octets au plus attendu")
        if nom in ("chemin", "dossier", "commande") and "\0" in valeur:
            _refuser(f"`{nom}` contient un octet nul")
        if nom == "commande" and octets > COMMANDE_OCTETS_MAX:
            _refuser(f"`commande` : {COMMANDE_OCTETS_MAX} octets au plus")
        if octets > CONTENU_MAX:
            _refuser(f"`{nom}` : 5 Mio au plus")


def _valider(outil: str, arguments: object) -> dict:
    """Arguments de `outil` verifies contre son schema, defauts poses."""
    if type(arguments) is not dict:
        _refuser("`arguments` doit être un objet")
    schema = _SCHEMAS[outil]
    regles = schema["properties"]
    for nom in arguments:
        if nom not in regles:
            coupe = " [... coupé]" if len(nom) > 64 else ""
            _refuser(f"champ inconnu : {_sur_une_ligne(nom[:64])}{coupe}")
    valides = {}
    for nom, regle in regles.items():
        if nom in arguments:
            _valider_champ(nom, regle, arguments[nom])
            valides[nom] = arguments[nom]
        elif nom in schema["required"]:
            _refuser(f"`{nom}` est obligatoire")
        elif "default" in regle:
            valides[nom] = regle["default"]
    if outil == "suivre":
        travail = valides.get("travail")
        if travail is not None and _ID_TRAVAIL.fullmatch(travail) is None:
            _refuser("`travail` : identifiant rendu par `executer`, ou `tous`")
        if travail is None and valides["arreter"]:
            _refuser("`arreter` demande un `travail`")
        if travail == "tous" and not valides["arreter"]:
            _refuser('travail="tous" ne sert qu\'avec `arreter`')
    if "pages" in valides:
        trouve = _PAGES.fullmatch(valides["pages"])
        premiere = int(trouve[1]) if trouve else 0
        derniere = int(trouve[2] or premiere) if trouve else -1
        if not premiere <= derniere < premiere + PAGES_MAX:
            _refuser(f"`pages` : `2` ou `1-3`, {PAGES_MAX} pages au plus")
    return valides


# --- Client de la socket.


class _Appel:
    """Un appel en cours, que le moteur peut annuler pendant qu'un fil le sert."""

    def __init__(self) -> None:
        self._verrou = threading.Lock()
        self._annule = False
        self._prise: socket.socket | None = None

    def attacher(self, prise: socket.socket) -> None:
        with self._verrou:
            if self._annule:
                raise ErreurEspace("espace_indisponible", "appel annulé")
            self._prise = prise

    def annuler(self) -> None:
        """Ne libere que notre attente : l'espace ne lie pas un travail a sa connexion."""
        with self._verrou:
            self._annule = True
            if self._prise is not None:
                with suppress(OSError):
                    self._prise.shutdown(socket.SHUT_RDWR)


def _restant(echeance: float) -> float:
    restant = echeance - time.monotonic()
    if restant <= 0:
        raise TimeoutError
    return restant


def _lire_ligne(prise: socket.socket, maximum: int, echeance: float) -> bytes | None:
    """Une ligne sans son `\\n`, ou None si l'espace a coupe avant de la finir."""
    tampon = bytearray()
    while True:
        prise.settimeout(_restant(echeance))
        try:
            morceau = prise.recv(65_536)
        except ConnectionError:
            return None
        if not morceau:
            return None
        ligne, saut, suite = morceau.partition(b"\n")
        tampon += ligne
        if len(tampon) > maximum or suite:
            raise _LigneRefusee
        if saut:
            return bytes(tampon)


def _decoder(ligne: bytes, maximum: int) -> dict | None:
    """L'objet JSON strict de `ligne`, ou None."""
    if sum(ligne.count(signe) for signe in (b",", b"[", b"{")) > STRUCTURE_MAX:
        return None
    try:
        objet = decoder_strict(ligne, maximum)
    except SortieRejetee:
        return None
    return objet if type(objet) is dict else None


def _erreur_de_l_espace(objet: dict) -> ErreurEspace | None:
    """Le refus que porte `objet`, ou None s'il n'est pas un refus bien forme."""
    regles = {"ok": bool, "erreur": _ERREURS_ESPACE, "detail": DETAIL_MAX}
    with suppress(ErreurEspace):
        if not _verifier(objet, regles)["ok"]:
            return ErreurEspace(objet["erreur"], _sur_une_ligne(objet["detail"]))
    return None


def _verifier_pair(prise: socket.socket, chemin: str) -> None:
    """Le pair est le proprietaire du repertoire de la socket : une socket remplacee
    par un lien vers celle d'un autre compte est refusee."""
    brut = prise.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
    )
    _, uid, _ = struct.unpack("3i", brut)
    if uid != os.stat(os.path.dirname(chemin) or ".").st_uid:
        raise ErreurEspace("espace_indisponible", "la socket est à un autre compte")


def _accueilli(
    prise: socket.socket, chemin: str, appel: _Appel, echeance: float
) -> bool:
    """Vrai si l'espace a accueilli ; faux s'il a coupe avant, donc a reessayer."""
    appel.attacher(prise)
    prise.settimeout(_restant(echeance))
    try:
        prise.connect(chemin)
    except BlockingIOError:
        # File d'attente de la socket pleine : EAGAIN (connect(2), sockets Unix).
        return False
    _verifier_pair(prise, chemin)
    ligne = _lire_ligne(prise, ACCUEIL_MAX, echeance)
    if ligne is None:
        return False
    accueil = _decoder(ligne, ACCUEIL_MAX)
    if accueil == {"v": 1} and type(accueil["v"]) is int:
        return True
    refus = None if accueil is None else _erreur_de_l_espace(accueil)
    if refus is not None and refus.code == "occupe":
        raise refus
    raise ErreurEspace("espace_indisponible", "accueil inattendu")


def _ouvrir(chemin: str, appel: _Appel, echeance: float) -> socket.socket:
    """Connexion accueillie. Reessaie tant que l'espace coupe avant l'accueil (il
    redemarre) : rien n'a ete envoye."""
    detail = "pas d'accueil dans le délai"
    try:
        while True:
            prise = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                accueilli = _accueilli(prise, chemin, appel, echeance)
            except BaseException:
                prise.close()
                raise
            if accueilli:
                return prise
            prise.close()
            time.sleep(min(PAUSE_S, _restant(echeance)))
    except TimeoutError:
        pass
    except _LigneRefusee:
        detail = "accueil inattendu"
    except OSError as erreur:
        detail = os.strerror(erreur.errno) if erreur.errno else "socket inutilisable"
    raise ErreurEspace("espace_indisponible", detail)


def demander(
    chemin: str, requete: dict, delai: float, appel: _Appel, echeance_accueil: float
) -> dict:
    """Envoie `requete` une seule fois et rend les champs de la reponse, dont seuls
    le JSON et `ok`, retire, sont verifies. Leve `ErreurEspace`."""
    ligne = json.dumps(requete, ensure_ascii=False).encode("utf-8") + b"\n"
    if len(ligne) > REQUETE_MAX:
        _refuser("requête de plus de 12 Mio une fois encodée")
    code, detail = "etat_inconnu", ""
    reponse = None
    with _ouvrir(chemin, appel, echeance_accueil) as prise:
        echeance = time.monotonic() + delai
        try:
            # Le delai de `sendall` vaut pour l'envoi entier (documentation de
            # `socket.sendall`, depuis Python 3.5).
            prise.settimeout(_restant(echeance))
            prise.sendall(ligne)
            brut = _lire_ligne(prise, REPONSE_MAX, echeance)
        except TimeoutError:
            code = "delai"
            detail = "l'action a pu avoir lieu ou continue ; vérifier avec `suivre`"
        except _LigneRefusee:
            code, detail = "reponse_invalide", "trop longue, ou suivie d'autre chose"
        except OSError:
            pass
        else:
            if brut is not None:
                code, detail = "reponse_invalide", "JSON refusé"
                reponse = _decoder(brut, REPONSE_MAX)
    if reponse is None:
        raise ErreurEspace(code, detail)
    if reponse.get("ok") is True:
        del reponse["ok"]
        return reponse
    raise _erreur_de_l_espace(reponse) or ErreurEspace("reponse_invalide", "forme")


# --- Reponse de l'espace : champs, types et bornes verifies, puis mise en texte.


def _exiger(condition: bool, champ: str) -> None:
    if not condition:
        raise ErreurEspace("reponse_invalide", f"champ {champ}")


_NATUREL = range(ENTIER_MAX + 1)
_VERSION = {"version": 2 * CHEMIN_MAX, "sans_version": _SANS_VERSION}
# Champs exacts de chaque reponse. Regle : un type, la longueur maximale d'un texte,
# l'intervalle d'un entier, ou les textes permis.
_TRAVAIL = {
    "id": str,
    "etat": _ETATS,
    "code": range(-255, 256),
    "motif": ("sortie_trop_grande",),
    "duree_ms": _NATUREL,
    "taille": _NATUREL,
    "sortie": CHEMIN_MAX,
    "commande": COMMANDE_RENDUE_MAX,
    "perdu": _NATUREL,
    "ouverte": bool,
    "restants": _NATUREL,
}
_LECTURE = {
    "type": ("texte",),
    "texte": TEXTE_MAX,
    "debut": _NATUREL,
    "fin": _NATUREL,
    "reste": bool,
    "pages": _NATUREL,
    "illisibles": _NATUREL,
    "fins": _FINS,
    "bom": bool,
}
_NULS_PERMIS = {"code", "motif", "pages", "page", "version", "sans_version"}


def _verifier(objet: object, regles: Mapping[str, object]) -> dict:
    _exiger(
        type(objet) is dict and objet.keys() == regles.keys(), "manquant ou inconnu"
    )
    for nom, regle in regles.items():
        valeur = objet[nom]
        if valeur is None and nom in _NULS_PERMIS:
            continue
        if type(regle) is type:
            _exiger(type(valeur) is regle, nom)
        elif type(regle) is int:
            _exiger(type(valeur) is str and len(valeur) <= regle, nom)
        else:
            attendu = int if type(regle) is range else str
            _exiger(type(valeur) is attendu and valeur in regle, nom)
    return objet


def _blocs(entete: str, contenu: str) -> list[dict]:
    """En-tete et contenu separes : le contenu, que l'espace choisit, peut imiter
    l'en-tete mais pas en prendre la place. Jamais de bloc sans texte visible : l'API
    les refuse (de memoire, non verifie)."""
    trompeurs = len(_TROMPEURS.findall(contenu))
    couleurs = len(_COULEUR.findall(contenu))
    controles = len(_CONTROLE.findall(_FIN_DE_LIGNE.sub("\n", contenu))) - couleurs
    for quoi, nombre in (
        ("Caractères invisibles trompeurs, montrés ⍰", trompeurs),
        ("Caractères de contrôle, montrés \ufffd", controles),
        ("Séquences de couleur, commençant ici par \ufffd", couleurs),
    ):
        if nombre:
            entete += f"\n{quoi} : {nombre}. Recopier ce texte les perdrait."
    contenu = _nettoyer(contenu)
    if not contenu.strip():
        return [_bloc(f"{entete}\nContenu vide, ou fait de blancs seuls.")]
    return [_bloc(entete), _bloc(contenu)]


def _dire_travail(objet: object) -> str:
    t = _verifier(objet, _TRAVAIL)
    _exiger(_ID_TRAVAIL.fullmatch(t["id"]) is not None and t["id"] != "tous", "id")
    duree = t["duree_ms"]
    morceaux = [f"Travail {t['id']} : {_ETATS[t['etat']]}"]
    if t["motif"] is not None:
        morceaux.append("sortie trop grande")
    if t["code"] is not None:
        morceaux.append(f"code {t['code']}")
    morceaux.append(f"{duree // 1000},{duree % 1000 // 100} s")
    morceaux.append(f"{t['taille']} octets de sortie")
    morceaux.append(f"dans {_sur_une_ligne(t['sortie'])}")
    lignes = [", ".join(morceaux)]
    if t["perdu"]:
        lignes.append(
            f"La FIN de la sortie manque : {t['perdu']} octets ou plus, non gardés "
            "(disque plein, ou plus de 200 Mio)."
        )
    if t["ouverte"]:
        lignes.append(
            "Sortie encore ouverte : un processus resté en fond peut y écrire ; la "
            "relire avec `suivre`."
        )
    if t["restants"]:
        lignes.append(
            f"Processus de ce travail encore vivants : {t['restants']}. Pour les "
            'arrêter : `kill`, ou `suivre` avec travail="tous" et `arreter`.'
        )
    return "\n".join(lignes)


def _dire_execution(reponse: dict, _: dict) -> list[dict]:
    r = _verifier(
        reponse, {"travail": dict, "debut": DEBUT_MAX, "fin": FIN_MAX, "omis": _NATUREL}
    )
    entete, marque = _dire_travail(r["travail"]), ""
    if r["travail"]["etat"] == "en_cours":
        entete += "\nLa commande continue : `suivre` pour la relire ou l'arrêter."
    if r["omis"]:
        entete += f"\nMilieu de la sortie omis : {r['omis']} octets."
        marque = f"\n[... {r['omis']} octets omis ...]\n"
    return _blocs(entete, f"{r['debut']}{marque}{r['fin']}")


def _dire_liste(reponse: dict) -> list[dict]:
    lignes, ecartes = [], 0
    travaux = _verifier(reponse, {"travaux": list})["travaux"]
    _exiger(len(travaux) <= TRAVAUX_MAX, "travaux")
    for travail in travaux:
        try:
            entete = _dire_travail(travail)
        except ErreurEspace:
            ecartes += 1
        else:
            lignes += [entete, f"  {_sur_une_ligne(travail['commande'])}"]
    if ecartes:
        lignes.append(f"Travaux illisibles, écartés de la liste : {ecartes}.")
    return [_bloc("\n".join(lignes) or "Aucun travail.")]


def _dire_suivi(reponse: dict, arguments: dict) -> list[dict]:
    travail = arguments.get("travail")
    if travail is None:
        return _dire_liste(reponse)
    if travail == "tous":
        redemarre = _verifier(reponse, {"redemarrage": bool})["redemarrage"]
        _exiger(redemarre, "redemarrage")
        return [_bloc("L'espace redémarre ; les travaux en cours sont interrompus.")]
    r = _verifier(reponse, {"travail": dict, "fin": SUIVI_MAX, "omis": _NATUREL})
    entete = _dire_travail(r["travail"])
    _exiger(r["travail"]["id"] == travail, "id")
    if r["omis"]:
        entete += f"\nDébut de la sortie omis : {r['omis']} octets."
    return _blocs(entete, r["fin"])


def _dire_lecture(reponse: dict, arguments: dict) -> list[dict]:
    if reponse.get("type") == "images":
        return _dire_images(reponse, arguments)
    r = _verifier(reponse, _LECTURE)
    debut, fin = r["debut"], r["fin"]
    _exiger(fin >= debut - 1, "fin")
    entete = "Aucune ligne" if fin < debut else f"Lignes {debut} à {fin}"
    entete += f" ; la suite : debut={fin + 1}." if r["reste"] else " ; rien après."
    if r["pages"] is not None:
        entete = f"Texte d'un PDF de {r['pages']} pages. {entete}"
    if r["illisibles"]:
        entete += (
            f"\nPas en UTF-8 : {r['illisibles']} octets illisibles, montrés \ufffd "
            "(sauf dans la partie coupée d'une ligne) ; `ecrire` les perdrait. "
            "Convertir d'abord, avec `iconv`."
        )
    if cache := ", ".join(filter(None, (_FINS[r["fins"]], r["bom"] and "BOM"))):
        entete += f"\nNon montré : {cache}. `remplacer` le garde, `ecrire` non."
    if coupees := sum(len(x) > LIGNE_MAX for x in r["texte"].split("\n")):
        entete += f"\nLignes coupées à {LIGNE_MAX} caractères : {coupees}."
    return _blocs(entete, r["texte"])


def _cotes_png(octets: bytes) -> tuple[int, int] | None:
    """Largeur et hauteur d'un PNG entier, de IHDR a IEND ; None sinon."""
    place, noms = 8, []
    while place + 12 <= len(octets) and noms[-1:] != [b"IEND"]:
        taille, nom = struct.unpack_from(">I4s", octets, place)
        noms.append(nom)
        place += 12 + taille
    signe = octets.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
    entier = noms[-1:] == [b"IEND"] and b"IDAT" in noms and place == len(octets)
    return struct.unpack_from(">II", octets, 16) if entier and signe else None


def _cotes_jpeg(octets: bytes) -> tuple[int, int] | None:
    """Largeur et hauteur d'un JPEG entier, de SOF a EOI ; None sinon."""
    place, cotes = 2, []
    while place + 9 <= len(octets):
        fanion, marqueur, taille = struct.unpack_from(">BBH", octets, place)
        if marqueur == 0xDA or fanion != 0xFF or taille < 2:
            break
        # SOF0 a SOF15, moins DHT, JPG et DAC qui partagent la plage.
        if 0xC0 <= marqueur <= 0xCF and marqueur not in (0xC4, 0xC8, 0xCC):
            cotes.append(struct.unpack_from(">HH", octets, place + 5))
        place += 2 + taille
    entier = octets.startswith(b"\xff\xd8\xff") and octets.endswith(b"\xff\xd9")
    image = octets[place : place + 2] == b"\xff\xda" and len(cotes) == 1
    return cotes[0] if entier and image else None


_COTES = {"png": _cotes_png, "jpeg": _cotes_jpeg}


def _dire_images(reponse: dict, arguments: dict) -> list[dict]:
    r = _verifier(reponse, {"type": str, "images": list, "pages": _NATUREL})
    _exiger(1 <= len(r["images"]) <= PAGES_MAX, "images")
    blocs, numeros = [], []
    for image in r["images"]:
        i = _verifier(image, {"format": _COTES, "donnees": str, "page": _NATUREL})
        if i["page"] is not None:
            numeros.append(str(i["page"]))
        try:
            octets = base64.b64decode(i["donnees"], validate=True)
        except ValueError:
            octets = b""
        # Une image que l'API refuse resterait dans la conversation : ne passe que ce
        # qui est entier et a la taille prevue.
        cotes = _COTES[i["format"]](octets) or (0, 0)
        bonne = len(octets) <= IMAGE_MAX and 1 <= min(cotes) <= max(cotes) <= COTE_MAX
        _exiger(bonne, "donnees")
        donnees = base64.b64encode(octets).decode("ascii")
        mime = f"image/{i['format']}"
        blocs.append({"type": "image", "data": donnees, "mimeType": mime})
    mot = "Pages" if len(numeros) > 1 else "Page"
    entete = f"{mot} {', '.join(numeros)}" if numeros else "Image"
    if r["pages"] is not None:
        entete += f" sur {r['pages']}"
        if "pages" not in arguments and r["pages"] > len(blocs):
            entete += " ; les autres se demandent avec `pages`"
    return [_bloc(f"{entete}."), *blocs]


def _dire_version(r: dict) -> str:
    _exiger((r["version"] is None) != (r["sans_version"] is None), "version")
    if r["version"] is None:
        return _SANS_VERSION[r["sans_version"]]
    return f"Version précédente : {_sur_une_ligne(r['version'])}"


def _dire_ecriture(reponse: dict, _: dict) -> list[dict]:
    r = _verifier(reponse, {"taille": _NATUREL, **_VERSION})
    return [_bloc(f"Écrit, {r['taille']} octets. {_dire_version(r)}")]


def _dire_remplacement(reponse: dict, _: dict) -> list[dict]:
    r = _verifier(reponse, {"remplacements": _NATUREL, **_VERSION})
    _exiger(r["remplacements"] >= 1, "remplacements")
    return [_bloc(f"Remplacements : {r['remplacements']}. {_dire_version(r)}")]


def _bloc(texte: str) -> dict:
    return {"type": "text", "text": texte}


_DIRE = {
    "executer": _dire_execution,
    "suivre": _dire_suivi,
    "lire": _dire_lecture,
    "ecrire": _dire_ecriture,
    "remplacer": _dire_remplacement,
}


# --- Serveur MCP : JSON-RPC 2.0, une ligne par message.


def _refus(erreur: ErreurEspace) -> dict:
    return {"content": [_bloc(str(erreur))], "isError": True}


class Serveur:
    """Lit le moteur dans un seul fil ; chaque appel d'outil a le sien."""

    def __init__(self, sortie: BinaryIO, chemin: str) -> None:
        self._sortie = sortie
        self._chemin = chemin
        self._verrou_sortie = threading.Lock()
        self._verrou_appels = threading.Lock()
        self._appels: dict[str | int, _Appel] = {}
        self._places = threading.BoundedSemaphore(APPELS_MAX)

    def servir(self, entree: BinaryIO) -> None:
        """Rend la main a la fin de `entree`, sans attendre les appels en cours."""
        for ligne in entree:
            try:
                message = json.loads(ligne.decode("utf-8"))
            except ValueError, RecursionError:
                self._erreur(None, -32700, "JSON illisible")
                continue
            self._traiter(message)

    def _ecrire(self, message: dict) -> None:
        # ASCII : ni saut de ligne ni demi-codet ne peut sortir d'une chaine.
        ligne = json.dumps({"jsonrpc": "2.0", **message}).encode("ascii") + b"\n"
        # Moteur parti : la fin de son entree arrete le serveur.
        with self._verrou_sortie, suppress(OSError):
            self._sortie.write(ligne)
            self._sortie.flush()

    def _erreur(self, ident: str | int | None, code: int, texte: str) -> None:
        self._ecrire({"id": ident, "error": {"code": code, "message": texte}})

    def _traiter(self, message: object) -> None:
        if type(message) is not dict:
            self._erreur(None, -32600, "un objet JSON-RPC est attendu")
            return
        methode, parametres = message.get("method"), message.get("params", {})
        if "id" not in message:
            if methode == "notifications/cancelled" and type(parametres) is dict:
                self._annuler(parametres.get("requestId"))
            return
        ident = message["id"]
        if "method" not in message and ("result" in message or "error" in message):
            return
        if type(ident) not in (str, int):
            self._erreur(None, -32600, "identifiant invalide")
        elif message.get("jsonrpc") != "2.0" or type(methode) is not str:
            self._erreur(ident, -32600, "requete JSON-RPC 2.0 attendue")
        elif methode not in ("initialize", "ping", "tools/list", "tools/call"):
            self._erreur(ident, -32601, "methode inconnue")
        elif type(parametres) is not dict:
            self._erreur(ident, -32602, "`params` doit etre un objet")
        elif methode == "tools/call":
            self._appeler(ident, parametres)
        elif methode == "initialize":
            demandee = parametres.get("protocolVersion")
            retenue = demandee if demandee in VERSIONS_MCP else VERSIONS_MCP[0]
            resultat = {
                "protocolVersion": retenue,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "sophia-espace", "version": "1"},
            }
            self._ecrire({"id": ident, "result": resultat})
        else:
            resultat = {"tools": OUTILS} if methode == "tools/list" else {}
            self._ecrire({"id": ident, "result": resultat})

    def _annuler(self, ident: object) -> None:
        if type(ident) not in (str, int):
            return
        with self._verrou_appels:
            appel = self._appels.pop(ident, None)
        if appel is not None:
            appel.annuler()

    def _appeler(self, ident: str | int, parametres: dict) -> None:
        outil = parametres.get("name")
        if type(outil) is not str or outil not in _SCHEMAS:
            self._erreur(ident, -32602, "outil inconnu")
            return
        try:
            arguments = _valider(outil, parametres.get("arguments", {}))
        except ErreurEspace as erreur:
            self._ecrire({"id": ident, "result": _refus(erreur)})
            return
        appel = _Appel()
        with self._verrou_appels:
            double = ident in self._appels
            plein = len(self._appels) >= APPELS_EN_FILE_MAX
            if not double and not plein:
                self._appels[ident] = appel
        if double:
            self._erreur(ident, -32600, "identifiant deja en cours")
            return
        if not plein:
            fil = threading.Thread(
                target=self._servir_appel,
                args=(ident, appel, outil, arguments),
                daemon=True,
            )
            try:
                fil.start()
                return
            except RuntimeError, MemoryError:
                with self._verrou_appels:
                    self._appels.pop(ident, None)
        self._ecrire({"id": ident, "result": _refus(ErreurEspace("occupe"))})

    def _servir_appel(
        self, ident: str | int, appel: _Appel, outil: str, arguments: dict
    ) -> None:
        attente = arguments.get("attente")
        delai = REPONSE_S if attente is None else attente + MARGE_S
        requete = {"op": outil, **arguments}
        echeance = time.monotonic() + ACCUEIL_S
        place = self._places.acquire(timeout=ACCUEIL_S)
        try:
            try:
                if not place:
                    raise ErreurEspace("occupe", f"{APPELS_MAX} appels déjà en cours")
                reponse = demander(self._chemin, requete, delai, appel, echeance)
                resultat = {"content": _DIRE[outil](reponse, arguments)}
                del reponse
            except ErreurEspace as erreur:
                resultat = _refus(erreur)
            except Exception:  # noqa: BLE001 - sans reponse, le moteur bloquerait.
                detail = "côté serveur ; l'action a pu avoir lieu"
                resultat = _refus(ErreurEspace("interne", detail))
            with self._verrou_appels:
                # Absent, ou repris par un autre appel : celui-ci a ete annule.
                if self._appels.get(ident) is not appel:
                    return
                del self._appels[ident]
            self._ecrire({"id": ident, "result": resultat})
        finally:
            # Apres l'ecriture : une reponse que le moteur ne lit pas reste en memoire,
            # et seules les places en bornent le nombre.
            if place:
                self._places.release()


def main(arguments: Sequence[str] | None = None) -> None:
    analyseur = argparse.ArgumentParser(
        prog="sophia-espace", description="Serveur MCP de l'espace de travail."
    )
    analyseur.add_argument("--prise", default=PRISE, help="socket de l'espace")
    options = analyseur.parse_args(arguments)
    Serveur(sys.stdout.buffer, options.prise).servir(sys.stdin.buffer)


def point_d_entree() -> NoReturn:
    """Script `sophia-espace`. Sort sans attendre les fils ni les travaux : fermer la
    connexion n'arrete rien dans l'espace."""
    for signal_recu in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signal_recu, lambda *_: os._exit(0))
    main()
    os._exit(0)


if __name__ == "__main__":
    point_d_entree()
