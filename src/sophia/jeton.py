"""Jeton longue duree du moteur, lu dans le config dir par descripteur (V0-2c1).

Le jeton de `claude setup-token` (un an, variable `VARIABLE_JETON` : [D], documente,
non mesure sur 2.1.322, registre V0-2c) est pose par la personne dans le fichier
`FICHIER_JETON` du config dir (docs/EXPLOITATION.md §3.11). Seul le Lecteur `-p` le
recoit (decision Q1 de la personne, 2026-11-15) : `lecteur_claude_code.lancer_lecteur`
l'ajoute a son environnement, apres la liste blanche du lanceur ; la session de Sophia
ne le lit jamais. Fichier absent : `None`, repli sur `/login` (decision Q2) ; present
mais non conforme : `JetonRefuse`.

Rien du jeton n'entre dans un message : `JetonRefuse` ne porte qu'un `CodeJeton`, et
les octets lus sont delies avant toute levee. Module feuille : la bibliotheque
standard et `repertoires`. `lecture.lire_octets_regulier` n'est pas utilise : il suit
les liens.
"""

import errno
import os
import re
import stat
from enum import StrEnum
from pathlib import Path

from sophia.repertoires import ouvrir_repertoire

# Nom fixe, sans option (cadrage expert V0-2c) : rien ne le designe ailleurs.
FICHIER_JETON = ".sophia-jeton"
VARIABLE_JETON = "CLAUDE_CODE_OAUTH_TOKEN"
TAILLE_MAX_JETON = 1024
MODE_JETON = 0o600
# ASCII graphique, sans blanc ; au plus un `\n` final, retire du jeton rendu.
_JETON = re.compile(rb"[\x21-\x7e]{1,%d}\n?" % TAILLE_MAX_JETON)
# Le jeton, son `\n` et un octet de plus : au-dela, c'est trop long sans tout lire.
_LECTURE_MAX = TAILLE_MAX_JETON + 2

Identite = tuple[int, int]


class CodeJeton(StrEnum):
    # Le config dir ne s'ouvre pas, ou n'est plus celui dont `identite` a ete prise.
    CONFIG = "config"
    LIEN = "lien"
    TYPE = "type"
    PROPRIETAIRE = "proprietaire"
    MODE = "mode"
    LIENS_MULTIPLES = "liens_multiples"
    # Ouverture refusee autrement que par l'absence ou un lien, ou lecture en echec.
    ILLISIBLE = "illisible"
    TAILLE = "taille"
    FORME = "forme"


class JetonRefuse(Exception):
    """Le fichier du jeton est present mais ne se lit pas, ou n'est pas conforme.

    Ne porte que `code` : `str()` le rend, `args` ne contient que lui. Aucune cause
    n'est chainee : chaque refus est leve hors de tout `except`."""

    def __init__(self, code: CodeJeton) -> None:
        super().__init__(code)
        self.code = code

    def __str__(self) -> str:
        return str(self.code)


def identite_repertoire(chemin: Path) -> Identite:
    """`(st_dev, st_ino)` du repertoire `chemin`, ouvert sans suivre de lien au dernier
    composant (`repertoires.ouvrir_repertoire`). `OSError` traverse."""
    descripteur = ouvrir_repertoire(chemin)
    try:
        etat = os.fstat(descripteur)
    finally:
        os.close(descripteur)
    return etat.st_dev, etat.st_ino


def lire_jeton(config: Path, identite: Identite) -> str | None:
    """Le jeton de `FICHIER_JETON` dans `config`, sans son `\\n` final, ou `None` si le
    fichier est absent. Leve `JetonRefuse`.

    Ordre : `config` ouvert sans suivre de lien et de meme `identite` que le config
    dir revalide (`CONFIG`) ; puis le fichier, ouvert une fois, relatif a ce
    descripteur, sans suivre de lien (`LIEN`) ni bloquer sur un FIFO ; sur le fichier
    ouvert : regulier (`TYPE`), au compte effectif (`PROPRIETAIRE`), mode exact
    `MODE_JETON` (`MODE`), un seul lien (`LIENS_MULTIPLES`) ; au plus
    `TAILLE_MAX_JETON` octets hors `\\n` final (`TAILLE`) ; grammaire `_JETON`
    (`FORME`). Une autre `OSError` de l'ouverture ou de la lecture : `ILLISIBLE`.
    Un `TypeError` (`config` de mauvais type) traverse.
    """
    try:
        repertoire = ouvrir_repertoire(config)
    except OSError, ValueError:
        repertoire = None
    if repertoire is None:
        raise JetonRefuse(CodeJeton.CONFIG)
    try:
        return _lire(repertoire, identite)
    finally:
        os.close(repertoire)


def _lire(repertoire: int, identite: Identite) -> str | None:
    code = None
    try:
        etat = os.fstat(repertoire)
    except OSError:
        code = CodeJeton.CONFIG
    if code is None and (etat.st_dev, etat.st_ino) != tuple(identite):
        code = CodeJeton.CONFIG
    if code is not None:
        raise JetonRefuse(code)
    # `O_NONBLOCK` : un FIFO s'ouvre sans attendre d'ecrivain, puis est refuse `TYPE`
    # (meme raison que `sorties._lire`). `O_NOFOLLOW` : un lien au dernier composant
    # echoue en `ELOOP` (open(2), Linux man-pages ; non mesure ici), meme vers un
    # fichier conforme ou vers rien.
    try:
        descripteur = os.open(
            FICHIER_JETON,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=repertoire,
        )
    except FileNotFoundError:
        return None
    except OSError as erreur:
        code = CodeJeton.LIEN if erreur.errno == errno.ELOOP else CodeJeton.ILLISIBLE
    if code is not None:
        raise JetonRefuse(code)
    octets = None
    try:
        try:
            code = _classer(os.fstat(descripteur))
            if code is None:
                octets = _lire_borne(descripteur)
        except OSError:
            code = CodeJeton.ILLISIBLE
        finally:
            os.close(descripteur)
    except BaseException:
        # `os.close` peut lever apres la lecture : les octets ne restent pas dans le
        # cadre que la trace retient (`lancer_lecteur` efface aussi les cadres).
        octets = None
        raise
    if code is None:
        corps = octets[:-1] if octets.endswith(b"\n") else octets
        if len(corps) > TAILLE_MAX_JETON:
            code = CodeJeton.TAILLE
        elif not _JETON.fullmatch(octets):
            code = CodeJeton.FORME
    if code is not None:
        # Les octets ne restent pas dans le cadre que la trace retient.
        octets = corps = None
        raise JetonRefuse(code)
    return corps.decode("ascii")


def _classer(etat: os.stat_result) -> CodeJeton | None:
    if not stat.S_ISREG(etat.st_mode):
        return CodeJeton.TYPE
    if etat.st_uid != os.geteuid():
        return CodeJeton.PROPRIETAIRE
    if stat.S_IMODE(etat.st_mode) != MODE_JETON:
        return CodeJeton.MODE
    if etat.st_nlink != 1:
        return CodeJeton.LIENS_MULTIPLES
    return None


def _lire_borne(descripteur: int) -> bytes:
    """Au plus `_LECTURE_MAX` octets de `descripteur`, lecture courte reprise."""
    lu = bytearray()
    while len(lu) < _LECTURE_MAX:
        morceau = os.read(descripteur, _LECTURE_MAX - len(lu))
        if not morceau:
            break
        lu += morceau
    return bytes(lu)
