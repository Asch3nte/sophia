"""Transcription : les tours d'une conversation, lus dans le JSONL ecrit par le moteur.

Adaptateur en lecture seule de la transcription de Claude Code
(`projects/<cwd>/<session>.jsonl` du config dir), dont le format n'est pas fige :
la structure suivie ici est celle releve sur un echantillon (moteur 2.1.322, releve
V0-3a du 2026-11-16, registre `sophia-v0-3`). N'en sortent que les tours tapes par
l'utilisateur et le texte de Sophia (decision Q1 C de la personne, 2026-11-15) :
ni raisonnement, ni appel ou resultat d'outil, ni piece jointe de crochet (sorties
du Lecteur, souvenirs reinjectes), ni commande locale, ni resume de compaction. Ce
qui sort reste un texte tiers pour qui le lit.

L'ordre est celui de la chaine `parentUuid`, pas celui des lignes ni des horodatages
(14 inversions d'horodatage dans l'ordre du fichier, releve V0-3a §5). Toute forme
non prevue sur les lignes qui portent un tour fait refuser la transcription entiere,
jamais la tronquer ni la deviner : ramification, sous-agent, image collee, borne depassee (decisions Q-P1 a Q-P3 de la
personne, 2026-11-16).

Ce module n'appelle aucun modele, n'ecrit rien, ne journalise rien, ne prend ni
verrou ni attente (l'horodatage se construit depuis les groupes de `HORODATAGE`, sans
`datetime.strptime` qui prend `_strptime._cache_lock` : mesure du relecteur, 2026-11-16,
`verrou_strptime.py`). Le repertoire `projects/<cwd>` est fourni par l'appelant en
descripteur ; l'appelant (`resumer`) l'ouvre depuis un config dir qu'il verifie lui-meme
(`resumer._ouvrir_config`).

`TranscriptionIllisible` ne porte ni chemin ni contenu, et n'en enchaine aucune
autre. Une `OSError` qui traverse (`stat` ou ouverture, `FileNotFoundError` comprise,
lecture) porte dans son texte le nom `<session>.jsonl`, pas le repertoire, comme en
`souvenirs` (meme appel `os.stat(nom, dir_fd=...)`).

Cadres de trace (consigner une exception avec ses variables locales,
`TracebackException(capture_locals=True)`, restitue ce qu'elles tiennent : mesure
du 2026-11-07, `sortie_lecteur`). La trace d'une `TranscriptionIllisible` n'a que le
cadre de `lire_transcription`, dont les locales ne tiennent aucun texte lu. Toute
autre exception qui sort (`OSError`, `MemoryError`, `KeyboardInterrupt`) sort, au
mieux, apres que `lire_transcription` a vide les cadres termines de sa trace et de
celle des exceptions qu'elle enchaine nees pendant l'appel : ceux de ce module et de
la bibliotheque standard qu'il appelle (`json`). Le vidage n'est pas garanti : un
signal (`KeyboardInterrupt`) ou une `MemoryError` qui survient pendant le vidage peut
laisser un cadre non vide (mesure du relecteur, 2026-11-16, `signal9.py` : 9 sur 3000
essais), residu declare. Restent tels quels les cadres de l'appelant, et un cadre que `clear` refuse (generateur suspendu : aucun sur le
chemin de lecture, lu dans le code). Mesure : `/tmp/hv03c/cadres.py`, rejoue le
2026-11-16, Python 3.14.7.
"""

import enum
import errno
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import NamedTuple, NoReturn

from sophia.magasin import _fermer

# Bornes (cadrage expert V0-3c §4, supposees, a recaler sur des sessions reelles :
# l'echantillon fait 125 890 o, sa plus longue ligne 5 654 o). Au-dela, refus entier.
TAILLE_MAX = 64 * 1024 * 1024
# Octets d'une ligne, son `\n` compris.
LIGNE_MAX = 8 * 1024 * 1024
TOURS_MAX = 2000
# Caracteres d'un tour, separateurs compris ; puis de tous les tours rendus.
TOUR_MAX = 100_000
TOTAL_MAX = 400_000
# Lignes du fichier (non relevee : estimation, a recaler) ; types de ligne inconnus et
# versions du moteur distincts, rendus a l'appelant. Au-dela, refus entier.
LIGNES_MAX = 250_000
INCONNUES_MAX = 64
# Imbrication JSON maximale d'une ligne. Mesure du 2026-11-16 sur 3802 transcriptions
# locales : 9 au plus ; 64 laisse plus de sept fois la marge.
PROFONDEUR_MAX = 64
VERSIONS_MAX = 64

# Mode et proprietaire releves sur l'echantillon : `sophia:sophia` 0600.
MODE_TRANSCRIPTION = 0o600
SUFFIXE_TRANSCRIPTION = ".jsonl"
ROLE_UTILISATEUR = "utilisateur"
ROLE_SOPHIA = "sophia"
# Entre deux textes de Sophia fusionnes en un tour.
SEPARATEUR = "\n\n"

# A appliquer par `fullmatch`. Session et uuid du moteur : UUID en minuscules, seule
# forme relevee (73 uuid sur 73, releve V0-3a §5).
UUID_MOTEUR = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII
)
# `YYYY-MM-DDTHH:MM:SS.mmmZ`, seule forme relevee (88 horodatages sur 88).
HORODATAGE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z", re.ASCII
)
# Un type de ligne ou une version hors de ces grammaires est une forme refusee : les
# deux sont rendus a l'appelant (`ignorees`, `versions`), jamais en texte libre.
TYPE_LIGNE = re.compile(r"[a-z][a-z0-9_-]{0,63}", re.ASCII)
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,63}", re.ASCII)

# Types des lignes de la chaine (avec `uuid`) et des metadonnees du moteur (sans),
# releve V0-3a §2. Un autre type est ignore et compte dans `ignorees`.
TYPES_CHAINE = frozenset({"user", "assistant", "system", "attachment"})
TYPES_METADONNEES = frozenset(
    {
        "last-prompt",
        "agent-setting",
        "mode",
        "permission-mode",
        "session-owner",
        "bridge-session",
        "atis-latch",
        "tools-used",
        "cost-state",
        "file-history-snapshot",
        "api-request-blob",
        "api-request",
        "api-request-shape",
        "queue-operation",
    }
)
# Tete d'une ligne `user` de commande locale : `<command-name>` (la commande),
# `<local-command-caveat>` et `<local-command-stdout>` (mesure sur l'echantillon le
# 2026-11-16 : lignes 136 a 138 commencent par ces balises, sans blanc devant).
TETES_COMMANDE = ("<command-name>", "<local-command-")
# Une ligne `user` qui porte l'un d'eux a vrai n'est jamais un tour humain.
DRAPEAUX_NON_HUMAINS = ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")
# Parmi eux, ceux qui font ecarter une ligne sans `turnOrigin` (cadrage V0-3c §3).
DRAPEAUX_ECARTES = ("isMeta", "isCompactSummary")
# Un tour humain porte aussi l'une de ces `promptSource` et `origin.kind ==
# ORIGINE_HUMAINE`. Releve local du 2026-11-16 (6 897 transcriptions, moteurs
# 2.1.312 a 2.1.325, comptes de cles seulement) sur les lignes `turnOrigin ==
# "human"` : `typed` 230 et `queued` 10, toutes `origin` `{kind: "human"}` ;
# ecartees ici, `suggestion_accepted` 32 (suggestion du modele acceptee) et 29 sans
# `promptSource`, dont la sortie d'une commande `!` (`<bash-stdout>`, texte tiers,
# passe hostile 1 V0-3c).
SOURCES_HUMAINES = frozenset({"typed", "queued"})
ORIGINE_HUMAINE = "human"
# Outil dont la reponse humaine arrive en `tool_result` : une transcription qui
# l'appelle est refusee (decision de la personne, 2026-11-16 ; entree propre de ces
# reponses : lot ulterieur). 136 appels et 130 reponses au releve local, aucune
# reponse sans son appel dans le meme fichier.
OUTIL_QUESTION = "AskUserQuestion"
# `message.model` d'une ligne `assistant` ecrite par le moteur, pas par le modele
# (erreur d'API, limite d'usage : passe hostile 1 V0-3c). Releve local du
# 2026-11-16 : 3 501 lignes `<synthetic>`, toutes avec `isApiErrorMessage` a vrai, et
# aucun `isApiErrorMessage` sans `<synthetic>`. Une telle ligne est ignoree.
# Pieces jointes `queued_command` : un message tape pendant un tour y arrive (N1).
SOUS_TYPE_EN_FILE = "queued_command"
ORIGINES_NON_HUMAINES = frozenset({"task-notification", "peer"})
MODELE_SYNTHETIQUE = "<synthetic>"
# Plus grand `dir_fd` accepte par `os.stat`/`os.open` : au-dela, `OverflowError`
# (mesure le 2026-11-16, Python 3.14.7 : 2**31 - 1 donne `EBADF`, 2**31 deborde).
_DESCRIPTEUR_MAX = 2**31 - 1


class CodeTranscription(enum.Enum):
    """Pourquoi une transcription est refusee : ensemble ferme."""

    ENTREE = "entree"
    TYPE = "type"
    LIEN = "lien"
    MODE = "mode"
    REMPLACE = "remplace"
    TAILLE = "taille"
    LIGNE = "ligne"
    EN_COURS = "en_cours"
    JSON = "json"
    FORME = "forme"
    SESSION = "session"
    SIDECHAIN = "sidechain"
    FORME_INCONNUE = "forme_inconnue"
    CONTENU = "contenu"
    DOUBLON = "doublon"
    ORPHELIN = "orphelin"
    RACINE = "racine"
    CYCLE = "cycle"
    RAMIFICATION = "ramification"
    TOURS = "tours"
    TEXTE = "texte"
    VIDE = "vide"


class TranscriptionIllisible(Exception):
    """La transcription est refusee en entier. `args == (code,)`."""

    def __init__(self, code: CodeTranscription) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Tour:
    """Un tour : `role` vaut `ROLE_UTILISATEUR` ou `ROLE_SOPHIA` ; `horodatage`,
    en UTC, est celui de la premiere ligne du tour."""

    role: str
    texte: str
    horodatage: datetime


@dataclass(frozen=True)
class Transcription:
    """Les tours d'une session dans l'ordre de la chaine, les versions du moteur
    vues sur ses lignes, et le nombre de lignes de chaque type inconnu, par type
    croissant."""

    session: str
    tours: tuple[Tour, ...]
    versions: frozenset[str]
    ignorees: tuple[tuple[str, int], ...]


class _Refus(Exception):
    """Interne : porte un code jusqu'a `lire_transcription`, qui leve hors de son
    `except`."""

    def __init__(self, code: CodeTranscription) -> None:
        self.code = code


class _Noeud(NamedTuple):
    """Interne : une ligne de la chaine. `conversation` vaut pour `user` et
    `assistant` ; `apport` est `(role, texte, horodatage)` si la ligne donne du
    texte a un tour."""

    parent: str | None
    logique: str | None
    conversation: bool
    apport: tuple[str, str, datetime] | None


@dataclass
class _Lecture:
    """Interne : ce que la lecture ligne a ligne retient, sans les lignes."""

    noeuds: dict[str, _Noeud] = field(default_factory=dict)
    derniere: str | None = None
    feuille_annoncee: str | None = None
    versions: set[str] = field(default_factory=set)
    inconnues: dict[str, int] = field(default_factory=dict)
    caracteres: int = 0


def lire_transcription(projet: int, session: str) -> Transcription:
    """La transcription `<session>.jsonl` du repertoire ouvert `projet`.

    `session` doit etre un UUID en minuscules (`UUID_MOTEUR`), et `projet` un
    descripteur de 0 a `2**31 - 1` (`ENTREE` sinon : `AT_FDCWD` est negatif, et
    au-dela `os.stat` deborde). Leve `TranscriptionIllisible` hors de tout `except` ;
    une `OSError` autre que `ELOOP`/`ENXIO` a l'ouverture traverse. Toute exception
    autre que `TranscriptionIllisible` sort cadres vides (docstring du module).
    """
    if (
        type(projet) is not int
        or not 0 <= projet <= _DESCRIPTEUR_MAX
        or type(session) is not str
        or UUID_MOTEUR.fullmatch(session) is None
    ):
        raise TranscriptionIllisible(CodeTranscription.ENTREE)
    # L'exception que traite l'appelant, s'il appelle depuis un `except` : la
    # chaine `__context__` de ce qui sort d'ici y aboutit, et ses cadres sont les
    # siens.
    avant = sys.exception()
    code = None
    transcription = None
    try:
        # Les textes lus ne vivent que dans les cadres de `_lire` et de ce qu'il
        # appelle, jamais dans celui-ci.
        transcription = _lire(projet, session)
    except _Refus as refus:
        code = refus.code
    except BaseException as erreur:
        _vider_cadres(erreur, avant)
        raise
    if code is not None:
        raise TranscriptionIllisible(code)
    return transcription


def _lire(projet: int, session: str) -> Transcription:
    descripteur, etat = _ouvrir(projet, session + SUFFIXE_TRANSCRIPTION)
    try:
        lecture = _lire_lignes(descripteur, session, etat)
    finally:
        _fermer(descripteur)
    return _assembler(lecture, session)


def _vider_cadres(erreur: BaseException, avant: BaseException | None) -> None:
    """Vide les cadres termines de la trace de `erreur`, sauf le premier (celui de
    `lire_transcription`, qui s'execute), et ceux des exceptions qu'elle enchaine
    (`__context__`, `__cause__`) jusqu'a `avant` exclu. Ces cadres sont tous ceux
    de fonctions appelees pendant `lire_transcription`, donc de ce module ou de la
    bibliotheque standard : les exceptions enchainees nees pendant l'appel ont ete
    levees et rattrapees sous lui. Un cadre que `clear` refuse (`RuntimeError` : il
    s'execute ou est suspendu, non mesure ici) est laisse tel quel."""
    vues: set[int] = set()
    restantes: list[BaseException | None] = [erreur]
    while restantes:
        courante = restantes.pop()
        if courante is None or courante is avant or id(courante) in vues:
            continue
        vues.add(id(courante))
        trace = courante.__traceback__
        if courante is erreur and trace is not None:
            trace = trace.tb_next
        while trace is not None:
            try:
                trace.tb_frame.clear()
            except RuntimeError:
                pass
            trace = trace.tb_next
        restantes += (courante.__cause__, courante.__context__)


# errno de `os.open(O_NOFOLLOW | O_NONBLOCK)` sur une entree remplacee entre `stat`
# et ouverture par un lien (`ELOOP`) ou une socket (`ENXIO`) : mesures rapportees en
# `sorties._CODE_PAR_ERRNO` (2026-11-13), non remesurees ici.
_CODE_PAR_ERRNO = {
    errno.ELOOP: CodeTranscription.LIEN,
    errno.ENXIO: CodeTranscription.TYPE,
}


def _classer(etat: os.stat_result) -> CodeTranscription | None:
    """Le refus que vaut l'etat de l'entree, `None` si elle peut etre lue."""
    if stat.S_ISLNK(etat.st_mode):
        return CodeTranscription.LIEN
    if not stat.S_ISREG(etat.st_mode):
        return CodeTranscription.TYPE
    if etat.st_nlink != 1:
        return CodeTranscription.LIEN
    if stat.S_IMODE(etat.st_mode) != MODE_TRANSCRIPTION or etat.st_uid != os.geteuid():
        return CodeTranscription.MODE
    if etat.st_size > TAILLE_MAX:
        return CodeTranscription.TAILLE
    return None


def _ouvrir(projet: int, nom: str) -> tuple[int, os.stat_result]:
    """Descripteur en lecture seule de l'entree `nom` de `projet` et son `fstat`,
    classee avant ouverture puis exigee la meme une fois ouverte (`REMPLACE`).

    Sequence de `souvenirs._lire`, raisons comprises : `stat` sans suivre de lien
    (un FIFO n'est jamais ouvert a ce stade), ouverture sans suivre de lien ni
    bloquer (`O_NONBLOCK` : FIFO substitue, bail `F_WRLCK`, mesures rapportees la).
    """
    avant = os.stat(nom, dir_fd=projet, follow_symlinks=False)
    code = _classer(avant)
    if code is not None:
        raise _Refus(code)
    try:
        descripteur = os.open(
            nom,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=projet,
        )
    except OSError as erreur:
        code = _CODE_PAR_ERRNO.get(erreur.errno)
        if code is None:
            raise
    if code is not None:
        raise _Refus(code)
    try:
        etat = os.fstat(descripteur)
        if (etat.st_dev, etat.st_ino) != (avant.st_dev, avant.st_ino):
            code = CodeTranscription.REMPLACE
        else:
            code = _classer(etat)
    except BaseException:
        _fermer(descripteur)
        raise
    if code is not None:
        _fermer(descripteur)
        raise _Refus(code)
    return descripteur, etat


def _lire_lignes(descripteur: int, session: str, initial: os.stat_result) -> _Lecture:
    """Lit `descripteur` ligne a ligne, sans garder les lignes : seulement la chaine
    et les textes qui entrent.

    `TAILLE` est recompte sur les octets lus : un fichier qui grandit apres `fstat`
    n'est pas lu au-dela d'une ligne de plus. Une derniere ligne sans `\\n` est une
    ecriture en cours ou interrompue (`EN_COURS`) : `readline` ne rend une ligne sans
    `\\n` qu'en fin de fichier ou a la limite, et la limite est testee avant. Une
    lecture qui s'arrete court (`EAGAIN` sous `O_NONBLOCK`, non verifie : `readline`
    rend alors `b""` comme a la fin) ou un fichier qui change pendant la lecture sont
    `EN_COURS` : octets lus differents de `initial.st_size`, ou `(dev, ino, size,
    mtime_ns)` du `fstat` final different de celui de `initial`.
    """
    lecture = _Lecture()
    lus = 0
    lignes = 0
    # `closefd=False` : le descripteur reste a l'appelant, qui le ferme.
    with open(descripteur, "rb", closefd=False) as fichier:
        while ligne := fichier.readline(LIGNE_MAX + 1):
            lus += len(ligne)
            if lus > TAILLE_MAX:
                raise _Refus(CodeTranscription.TAILLE)
            if len(ligne) > LIGNE_MAX:
                raise _Refus(CodeTranscription.LIGNE)
            if not ligne.endswith(b"\n"):
                raise _Refus(CodeTranscription.EN_COURS)
            lignes += 1
            if lignes > LIGNES_MAX:
                raise _Refus(CodeTranscription.TAILLE)
            _retenir(lecture, _decoder(ligne), session)
        final = os.fstat(descripteur)
    if lus != initial.st_size or _empreinte(final) != _empreinte(initial):
        raise _Refus(CodeTranscription.EN_COURS)
    return lecture


def _empreinte(etat: os.stat_result) -> tuple[int, int, int, int]:
    return etat.st_dev, etat.st_ino, etat.st_size, etat.st_mtime_ns


class _JsonRefuse(Exception):
    pass


def _sans_doublon(paires: list[tuple[str, object]]) -> dict[str, object]:
    objet = dict(paires)
    if len(objet) != len(paires):
        raise _JsonRefuse
    return objet


def _constante_interdite(_: str) -> NoReturn:
    raise _JsonRefuse


# Une chaine JSON entiere (avec ses echappements) ou un crochet / une accolade :
# les delimiteurs dans une chaine ne comptent pas.
_JETON_IMBRICATION = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"|[\[\]{}]', re.DOTALL)


def _trop_profonde(ligne: bytes) -> bool:
    """Vrai si l'imbrication de la ligne depasse `PROFONDEUR_MAX`. Balayage des
    octets, avant tout decodage : la borne ne depend pas de la pile de la machine."""
    profondeur = 0
    for jeton in _JETON_IMBRICATION.finditer(ligne):
        octet = jeton.group()
        if octet in (b"[", b"{"):
            profondeur += 1
            if profondeur > PROFONDEUR_MAX:
                return True
        elif octet in (b"]", b"}"):
            profondeur -= 1
    return False


def _decoder(ligne: bytes) -> object:
    """Le JSON d'une ligne : UTF-8 strict, cle dupliquee, NaN et Infinity refuses
    (`JSON`). Pas `sortie_lecteur.decoder_strict` : les flottants sont admis, rendus
    en texte (`parse_float=str`), et l'imbrication est bornee par `PROFONDEUR_MAX`
    (`_trop_profonde`, deterministe), `RecursionError` restant rattrape en ceinture ;
    les metadonnees du moteur portent des flottants (`cost-state`, S).

    Le refus est leve hors de l'`except` : leve dedans, il garderait en
    `__context__` l'exception qui porte la ligne (`decoder_strict`, mesure du
    2026-11-07).
    """
    code = CodeTranscription.JSON if _trop_profonde(ligne) else None
    donnees = None
    try:
        if code is not None:
            raise _JsonRefuse
        donnees = json.loads(
            ligne.decode("utf-8"),
            object_pairs_hook=_sans_doublon,
            parse_constant=_constante_interdite,
            parse_float=str,
        )
    except _JsonRefuse, ValueError, RecursionError:
        code = CodeTranscription.JSON
    if code is not None:
        raise _Refus(code)
    return donnees


def _uuid_ou_rien(valeur: object) -> str | None:
    if valeur is None:
        return None
    if type(valeur) is not str or UUID_MOTEUR.fullmatch(valeur) is None:
        raise _Refus(CodeTranscription.FORME)
    return valeur


def _drapeau(donnees: dict, cle: str) -> bool:
    valeur = donnees.get(cle, False)
    if type(valeur) is not bool:
        raise _Refus(CodeTranscription.FORME)
    return valeur


def _retenir(lecture: _Lecture, donnees: object, session: str) -> None:
    """Range une ligne decodee dans `lecture`, ou refuse la transcription.

    Tout type est controle (session, sous-agent) ; une ligne qui porte `uuid`, ou
    de type `TYPES_CHAINE`, est un noeud de la chaine.
    """
    if type(donnees) is not dict:
        raise _Refus(CodeTranscription.FORME)
    genre = donnees.get("type")
    if type(genre) is not str or TYPE_LIGNE.fullmatch(genre) is None:
        raise _Refus(CodeTranscription.FORME)
    # `session_id` double `sessionId` sur une partie des lignes (releve V0-3a §5).
    for cle in ("sessionId", "session_id"):
        if cle in donnees and donnees[cle] != session:
            raise _Refus(CodeTranscription.SESSION)
    if _drapeau(donnees, "isSidechain"):
        raise _Refus(CodeTranscription.SIDECHAIN)
    if genre not in TYPES_CHAINE and genre not in TYPES_METADONNEES:
        lecture.inconnues[genre] = lecture.inconnues.get(genre, 0) + 1
        if len(lecture.inconnues) > INCONNUES_MAX:
            raise _Refus(CodeTranscription.FORME)
    if genre == "last-prompt":
        if type(donnees.get("leafUuid")) is not str:
            raise _Refus(CodeTranscription.FORME)
        lecture.feuille_annoncee = donnees["leafUuid"]
    if genre not in TYPES_CHAINE and "uuid" not in donnees:
        return
    uuid = _uuid_ou_rien(donnees.get("uuid"))
    if uuid is None or "parentUuid" not in donnees or "sessionId" not in donnees:
        raise _Refus(CodeTranscription.FORME)
    parent = _uuid_ou_rien(donnees["parentUuid"])
    logique = _uuid_ou_rien(donnees.get("logicalParentUuid"))
    if genre in TYPES_CHAINE and "version" in donnees:
        version = donnees["version"]
        if type(version) is not str or VERSION.fullmatch(version) is None:
            raise _Refus(CodeTranscription.FORME)
        lecture.versions.add(version)
        if len(lecture.versions) > VERSIONS_MAX:
            raise _Refus(CodeTranscription.FORME)
    if genre == "attachment":
        _controler_piece_jointe(donnees)
    apport = None
    if genre == "user":
        apport = _tour_humain(donnees)
    elif genre == "assistant":
        apport = _texte_sophia(donnees)
    if apport is not None:
        _exiger_encodable(apport[1])
        # Borne avancee : un texte qui depasse seul, ou une somme qui depasse sans
        # separateurs, depassera aussi une fois assemble ; rien de plus n'est garde.
        lecture.caracteres += len(apport[1])
        if len(apport[1]) > TOUR_MAX or lecture.caracteres > TOTAL_MAX:
            raise _Refus(CodeTranscription.TEXTE)
    if uuid in lecture.noeuds:
        raise _Refus(CodeTranscription.DOUBLON)
    lecture.noeuds[uuid] = _Noeud(
        parent, logique, genre in ("user", "assistant"), apport
    )
    lecture.derniere = uuid


def _controler_piece_jointe(donnees: dict) -> None:
    """Refuse (`FORME`) un message mis en file (`queued_command`) qui n'est pas
    prouve non humain : un message tape pendant un tour n'arrive que la (57 cas,
    absents de toute ligne `user`, releve du relecteur 2026-11-16). Seule une
    `origin.kind` dans `ORIGINES_NON_HUMAINES` l'ignore ; origine absente ou
    illisible, echec ferme."""
    piece = donnees.get("attachment")
    if type(piece) is not dict or piece.get("type") != SOUS_TYPE_EN_FILE:
        return
    origine = piece.get("origin")
    if type(origine) is not dict:
        raise _Refus(CodeTranscription.FORME)
    kind = origine.get("kind")
    if type(kind) is not str or kind not in ORIGINES_NON_HUMAINES:
        raise _Refus(CodeTranscription.FORME)


def _exiger_encodable(texte: str) -> None:
    """Refuse (`JSON`) un texte que l'UTF-8 strict n'encode pas (substitut isole
    d'un `\\ud800` JSON, que `json.loads` accepte : mesure du relecteur, 2026-11-16) :
    il ferait lever l'appelant qui l'ecrit ou le passe a un modele. Leve hors de
    l'`except`, comme `_decoder`."""
    code = None
    try:
        texte.encode("utf-8")
    except UnicodeEncodeError:
        code = CodeTranscription.JSON
    if code is not None:
        raise _Refus(code)


def _horodatage(donnees: dict) -> datetime:
    valeur = donnees.get("timestamp")
    if type(valeur) is not str or HORODATAGE.fullmatch(valeur) is None:
        raise _Refus(CodeTranscription.FORME)
    code = None
    moment = None
    try:
        moment = datetime(
            int(valeur[0:4]),
            int(valeur[5:7]),
            int(valeur[8:10]),
            int(valeur[11:13]),
            int(valeur[14:16]),
            int(valeur[17:19]),
            int(valeur[20:23]) * 1000,
            tzinfo=UTC,
        )
    except ValueError:
        code = CodeTranscription.FORME
    if code is not None:
        raise _Refus(code)
    return moment


def _contenu(donnees: dict) -> object:
    message = donnees.get("message")
    if type(message) is not dict or "content" not in message:
        raise _Refus(CodeTranscription.FORME)
    return message["content"]


def _blocs(contenu: object) -> list[dict]:
    if type(contenu) is not list or not contenu:
        raise _Refus(CodeTranscription.FORME)
    for bloc in contenu:
        if type(bloc) is not dict or type(bloc.get("type")) is not str:
            raise _Refus(CodeTranscription.FORME)
    return contenu


def _tour_humain(donnees: dict) -> tuple[str, str, datetime] | None:
    """L'apport d'une ligne `user` : un tour humain, ou `None` si elle est ecartee.

    Tour humain : contenu texte, `turnOrigin == "human"`, `promptSource` dans
    `SOURCES_HUMAINES`, `origin.kind == ORIGINE_HUMAINE`, aucun drapeau de
    `DRAPEAUX_NON_HUMAINS` a vrai (releve V0-3a §8 : les 6 tours tapes, et eux
    seuls). Ecartees : resultats d'outil (contenu en liste de `tool_result`), et
    sans `turnOrigin`, meta, resume de compaction ou commande locale. Le reste est
    refuse : `turnOrigin` autre, `turnOrigin == "human"` sans les deux autres
    marques (sortie de commande `!`, suggestion acceptee), ou ligne texte sans
    `turnOrigin` d'une forme non relevee (`FORME_INCONNUE`, Remote Control non
    mesure) ; bloc autre que `tool_result` dans une liste, image collee comprise
    (`CONTENU`, Q-P3).
    """
    contenu = _contenu(donnees)
    horodatage = _horodatage(donnees)
    drapeaux = {cle: _drapeau(donnees, cle) for cle in DRAPEAUX_NON_HUMAINS}
    if type(contenu) is list:
        for bloc in _blocs(contenu):
            if bloc["type"] != "tool_result":
                raise _Refus(CodeTranscription.CONTENU)
        return None
    if type(contenu) is not str:
        raise _Refus(CodeTranscription.FORME)
    if "turnOrigin" in donnees:
        source = donnees.get("promptSource")
        origine = donnees.get("origin")
        if (
            donnees["turnOrigin"] != "human"
            or any(drapeaux.values())
            or type(source) is not str
            or source not in SOURCES_HUMAINES
            or type(origine) is not dict
            or origine.get("kind") != ORIGINE_HUMAINE
        ):
            raise _Refus(CodeTranscription.FORME_INCONNUE)
        if not contenu.strip():
            return None
        return ROLE_UTILISATEUR, contenu, horodatage
    if any(drapeaux[cle] for cle in DRAPEAUX_ECARTES) or contenu.startswith(
        TETES_COMMANDE
    ):
        return None
    raise _Refus(CodeTranscription.FORME_INCONNUE)


def _texte_sophia(donnees: dict) -> tuple[str, str, datetime] | None:
    """L'apport d'une ligne `assistant` : ses blocs `text`, joints par
    `SEPARATEUR`, ou `None` s'il n'en a pas. Les autres blocs (`thinking`,
    `tool_use`, type inconnu) et les blocs `text` vides ou blancs sont ignores.

    Une ligne du moteur (`message.model == MODELE_SYNTHETIQUE` ou `isApiErrorMessage`
    a vrai, booleen exige : `FORME`) est ignoree entiere, ses blocs non lus. Un appel
    de `OUTIL_QUESTION` fait refuser la transcription (`FORME_INCONNUE`) : la reponse
    humaine, en `tool_result`, n'en sortirait pas."""
    erreur_api = _drapeau(donnees, "isApiErrorMessage")
    contenu = _contenu(donnees)
    if erreur_api or donnees["message"].get("model") == MODELE_SYNTHETIQUE:
        return None
    blocs = _blocs(contenu)
    horodatage = _horodatage(donnees)
    textes = []
    for bloc in blocs:
        if bloc["type"] == "tool_use" and bloc.get("name") == OUTIL_QUESTION:
            raise _Refus(CodeTranscription.FORME_INCONNUE)
        if bloc["type"] == "text":
            if type(bloc.get("text")) is not str:
                raise _Refus(CodeTranscription.FORME)
            if bloc["text"].strip():
                textes.append(bloc["text"])
    if not textes:
        return None
    return ROLE_SOPHIA, SEPARATEUR.join(textes), horodatage


def _chaine(lecture: _Lecture) -> list[_Noeud]:
    """Les noeuds de la chaine, de la racine a la feuille.

    Feuille : derniere ligne du fichier qui porte `uuid`. On remonte par
    `parentUuid`, ou par `logicalParentUuid` quand `parentUuid` est nul (frontiere de
    compaction : les tours d'avant la compaction y restent, releve V0-3a §6). Racine :
    `parentUuid` et `logicalParentUuid` nuls, exactement une dans le fichier. Toute
    ligne `user`/`assistant` hors de la chaine, ou un `last-prompt.leafUuid` (le
    dernier du fichier) hors de la chaine, est une ramification. Sur l'echantillon,
    les 73 lignes a `uuid` sont dans la chaine et le dernier `leafUuid` designe la
    feuille (mesure le 2026-11-16).
    """
    noeuds = lecture.noeuds
    racines = 0
    for noeud in noeuds.values():
        if noeud.parent is not None:
            lien = noeud.parent
        elif noeud.logique is not None:
            lien = noeud.logique
        else:
            racines += 1
            continue
        if lien not in noeuds:
            raise _Refus(CodeTranscription.ORPHELIN)
    if racines != 1:
        raise _Refus(CodeTranscription.RACINE)
    chaine = []
    vus = set()
    courant = lecture.derniere
    while courant is not None:
        if courant in vus:
            raise _Refus(CodeTranscription.CYCLE)
        vus.add(courant)
        noeud = noeuds[courant]
        chaine.append(noeud)
        courant = noeud.parent if noeud.parent is not None else noeud.logique
    if any(
        noeud.conversation and uuid not in vus for uuid, noeud in noeuds.items()
    ) or (lecture.feuille_annoncee is not None and lecture.feuille_annoncee not in vus):
        raise _Refus(CodeTranscription.RAMIFICATION)
    chaine.reverse()
    return chaine


def _assembler(lecture: _Lecture, session: str) -> Transcription:
    """Les tours de la chaine : un tour par ligne humaine, et les textes de Sophia
    qui se suivent sans tour humain entre eux fusionnes en un tour."""
    tours: list[tuple[str, list[str], datetime]] = []
    if not lecture.noeuds:
        raise _Refus(CodeTranscription.VIDE)
    for noeud in _chaine(lecture):
        if noeud.apport is None:
            continue
        role, texte, horodatage = noeud.apport
        if role == ROLE_SOPHIA and tours and tours[-1][0] == ROLE_SOPHIA:
            tours[-1][1].append(texte)
            continue
        tours.append((role, [texte], horodatage))
        if len(tours) > TOURS_MAX:
            raise _Refus(CodeTranscription.TOURS)
    rendus = tuple(
        Tour(role, SEPARATEUR.join(textes), horodatage)
        for role, textes, horodatage in tours
    )
    if any(len(tour.texte) > TOUR_MAX for tour in rendus) or (
        sum(len(tour.texte) for tour in rendus) > TOTAL_MAX
    ):
        raise _Refus(CodeTranscription.TEXTE)
    return Transcription(
        session,
        rendus,
        frozenset(lecture.versions),
        tuple(sorted(lecture.inconnues.items())),
    )
