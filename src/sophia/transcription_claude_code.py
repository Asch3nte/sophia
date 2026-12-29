"""Transcription : les tours d'une conversation, lus dans le JSONL ecrit par le moteur.

Adaptateur en lecture seule de la transcription de Claude Code
(`projects/<cwd>/<session>.jsonl` du config dir), dont le format n'est pas fige :
la structure suivie ici est celle releve sur un echantillon (moteur 2.1.322, releve
V0-3a du 2026-11-16, registre `sophia-v0-3`). N'en sortent que les tours tapes par
l'utilisateur et le texte de Sophia (decision Q1 C de la personne, 2026-11-15) :
ni raisonnement, ni appel ou resultat d'outil, ni piece jointe de crochet (sorties
du Lecteur, souvenirs reinjectes), ni commande locale, ni resume de compaction. Un
message tape pendant un tour arrive en piece jointe : c'est un tour (`_tour_en_file`). Ce
qui sort reste un texte tiers pour qui le lit.

L'ordre est celui de la chaine `parentUuid`, pas celui des lignes ni des horodatages
(14 inversions d'horodatage dans l'ordre du fichier, releve V0-3a §5). Un message
d'une forme non prevue, un bloc non texte (image, question a choix) ou une derniere
ligne coupee est une lacune : comptee (`Transcription.lacunes`), jamais rendue ni
devinee, le reste est rendu (decision M7 de la personne, 2026-12-27, qui leve Q-P1 a
Q-P3 sur ces formes). Des echanges retires par un retour en arriere que le moteur a
annonce en ajoutent une, une seule pour la coupe (`_chaine`) ; les lacunes des echanges
retires restent comptees. Restent des refus de la transcription entiere : ramification ou
chaine rompue, sous-agent, autre session, ligne illisible ailleurs qu'a la fin, borne
depassee, droits.

`demandes_humaines` lit le meme fichier pour les seules demandes de la personne sur la
memoire (`demandes.reconnaitre`), dans l'ordre des lignes ; la chaine n'y dit que
quelles annulations sont prouvees. `Familles` reunit les copies d'une meme conversation et
repond, pour elles toutes, aux deux seules questions qu'un appelant pose : `ecart`, faut-il
l'ecarter et pourquoi ; `effacable`, peut-on l'effacer.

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
cadre de la fonction publique appelee (`lire_transcription`, `demandes_humaines`),
dont les locales ne tiennent aucun texte lu. Toute
autre exception qui sort (`OSError`, `MemoryError`, `KeyboardInterrupt`) sort, au
mieux, apres que `_proteger` a vide les cadres termines de sa trace et de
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
import math
import os
import re
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import chain
from typing import NamedTuple, NoReturn

from sophia.demandes import (
    ANNULATIONS,
    Demande,
    DemandeDatee,
    EtatMemoire,
    annulation_posterieure,
    annulation_tenace,
    demande_active,
    demandes_du_journal,
    oubli_dementi,
    reconnaitre,
    sans_recopies,
)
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
# Entre un texte de Sophia et le precedent, ou le premier du tour, au-dela : deux tours
# (`_assembler`). Un seul daterait le second du premier, parfois de la veille (registre
# `sophia-memoire-auto`, H3 et F3). Valeur du contrat, non mesuree.
ECART_FUSION = timedelta(minutes=10)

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
# Tete de la ligne de la commande `/clear`, dans le fichier de la session qu'elle ouvre.
# Releve local du 2026-12-27 (moteurs 2.1.205 a 2.1.357, structure seule) : toujours en
# tete, sans `turnOrigin`, `origin` ni `promptSource`.
TETE_CLEAR = "<command-name>/clear</command-name>"
# Commande locale qui ferme ou quitte la conversation, sans argument : pas un geste apres
# un oubli (`_finit_par_oubli`).
_COMMANDE_DE_FIN = re.compile(
    r"<command-name>/(?:exit|clear)</command-name>"
    r"(?!.*<command-args>(?!\s*</command-args>))",
    re.DOTALL,
)
_TETE_COMMANDE = "<command-name>"
_TETE_SORTIE = "<local-command-stdout>"
# Une ligne `user` qui porte l'un d'eux a vrai n'est jamais un tour humain.
DRAPEAUX_NON_HUMAINS = ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")
# Parmi eux, ceux qui font ecarter une ligne sans `turnOrigin` (cadrage V0-3c §3).
DRAPEAUX_ECARTES = ("isMeta", "isCompactSummary")
# Un tour humain porte aussi l'une de ces `promptSource` et `origin.kind ==
# ORIGINE_HUMAINE`. Releve local du 2026-11-16 (6 897 transcriptions, moteurs
# 2.1.312 a 2.1.325, comptes de cles seulement) sur les lignes `turnOrigin ==
# "human"` : `typed` 230 et `queued` 10, toutes `origin` `{kind: "human"}` ;
# `suggestion_accepted` 32 (suggestion du modele acceptee par la personne : admise,
# registre `sophia-memoire-auto`, contrat M-a, A2) ; ecartees ici, 29 sans
# `promptSource`, dont la sortie d'une commande `!` (`<bash-stdout>`, texte tiers,
# passe hostile 1 V0-3c).
# Une suggestion acceptee est rendue comme un tour, mais le modele en a ecrit le texte :
# elle ne leve ni n'efface rien (`demandes_humaines`, `_finit_par_oubli`).
SOURCE_SUGGEREE = "suggestion_accepted"
SOURCES_HUMAINES = frozenset({"typed", "queued", SOURCE_SUGGEREE})
ORIGINE_HUMAINE = "human"
# `turnOrigin` et `origin.kind` d'une fin de delegation, ecrite par le moteur : les
# deux ensemble font ignorer la ligne (mesure 1 du registre `sophia-memoire-auto`).
TOUR_DE_TACHE = "task_notification"
ORIGINE_TACHE = "task-notification"
# Outil dont la reponse humaine arrive en `tool_result`, jamais lue : chaque appel est
# une lacune (entree propre de ces reponses : lot ulterieur). 136 appels et 130 reponses au releve local, aucune
# reponse sans son appel dans le meme fichier.
OUTIL_QUESTION = "AskUserQuestion"
# `message.model` d'une ligne `assistant` ecrite par le moteur, pas par le modele
# (erreur d'API, limite d'usage : passe hostile 1 V0-3c). Releve local du
# 2026-11-16 : 3 501 lignes `<synthetic>`, toutes avec `isApiErrorMessage` a vrai, et
# aucun `isApiErrorMessage` sans `<synthetic>`. Une telle ligne est ignoree.
MODELE_SYNTHETIQUE = "<synthetic>"
# Pieces jointes `queued_command` : un message tape pendant un tour y arrive (N1).
SOUS_TYPE_EN_FILE = "queued_command"
MODE_EN_FILE_HUMAIN = "prompt"
ORIGINES_NON_HUMAINES = frozenset({ORIGINE_TACHE, "peer"})
# Mouvements de la file des messages, lignes `queue-operation`. Releve local du 2026-12-28
# (900 transcriptions, comptes seulement) : aucun autre, et autant d'entrees que de sorties
# a la fin de 879 fichiers sur les 880 qui en portent.
MISE_EN_FILE = "enqueue"
SORTIES_DE_FILE = frozenset({"dequeue", "remove"})
# Blocs d'une ligne `assistant` ecartes par decision (Q1 C), pas des lacunes.
BLOCS_ECARTES = frozenset({"thinking", "redacted_thinking", "tool_use"})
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
    # Ne sort plus de `lire_transcription` : une lacune depuis M-a. Le crochet le leve
    # (aucun tour humain, mais des lacunes).
    FORME_INCONNUE = "forme_inconnue"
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
    croissant. `lacunes` : le nombre de passages que la lecture n'a pas su rendre
    (docstring du module) ; il ne dit ni ou, ni quoi. `effacee` : la session porte la
    commande `/clear` (`_commande_clear`). `dernier_apport` : l'horodatage du dernier
    texte retenu dans l'ordre de la chaine, fusionne compris, et non le plus tardif : une
    horloge corrigee peut le faire reculer. `None` sans tour, ou si la construction ne le
    donne pas. `apports` : les horodatages de tous les textes retenus, le dernier
    compris."""

    session: str
    tours: tuple[Tour, ...]
    versions: frozenset[str]
    ignorees: tuple[tuple[str, int], ...]
    lacunes: int = 0
    effacee: bool = False
    dernier_apport: datetime | None = None
    apports: frozenset[datetime] = frozenset()


class _Refus(Exception):
    """Interne : porte un code jusqu'a `lire_transcription`, qui leve hors de son
    `except`."""

    def __init__(self, code: CodeTranscription) -> None:
        self.code = code


class _Lacune(Exception):
    """Interne : la ligne n'est pas lisible comme un tour. Rattrapee par `_retenir`,
    qui la compte et garde le noeud sans texte. Ne porte rien."""


# Ce qu'une ligne donne a un tour : role, texte, horodatage.
_Apport = tuple[str, str, datetime]


class _Noeud(NamedTuple):
    """Interne : une ligne de la chaine. `conversation` vaut pour une ligne `user` ou
    `assistant`, ou un message en file d'origine humaine prouvee, qui donne un texte ou
    une lacune ; `apport` est `(role, texte, horodatage)` si la ligne donne du texte a
    un tour."""

    parent: str | None
    logique: str | None
    conversation: bool
    apport: _Apport | None


@dataclass
class _Lecture:
    """Interne : ce que la lecture ligne a ligne retient, sans les lignes."""

    noeuds: dict[str, _Noeud] = field(default_factory=dict)
    derniere: str | None = None
    feuille_annoncee: str | None = None
    # Vrai si aucune ligne de `conversation` (`_Noeud`) ne suit cette annonce.
    annonce_finale: bool = False
    versions: set[str] = field(default_factory=set)
    inconnues: dict[str, int] = field(default_factory=dict)
    caracteres: int = 0
    lacunes: int = 0
    effacee: bool = False
    # Uuid et texte des tours humains rendus sans lacune : `_deja_rendu`.
    rendus: set[tuple[str, str]] = field(default_factory=set)


def lire_transcription(projet: int, session: str) -> Transcription:
    """La transcription `<session>.jsonl` du repertoire ouvert `projet`.

    `session` doit etre un UUID en minuscules (`UUID_MOTEUR`), et `projet` un
    descripteur de 0 a `2**31 - 1` (`ENTREE` sinon : `AT_FDCWD` est negatif, et
    au-dela `os.stat` deborde). Leve `TranscriptionIllisible` hors de tout `except` ;
    une `OSError` autre que `ELOOP`/`ENXIO` a l'ouverture traverse. Toute exception
    autre que `TranscriptionIllisible` sort cadres vides (docstring du module).
    """
    code, transcription = _proteger(_lire, projet, session)
    if code is not None:
        raise TranscriptionIllisible(code)
    return transcription


def demandes_humaines(projet: int, session: str) -> tuple[DemandeDatee, ...]:
    """Les demandes de la personne sur la memoire (`demandes.reconnaitre`) que porte la
    transcription `<session>.jsonl` du repertoire ouvert `projet`, dans l'ordre du
    fichier ; vide s'il n'y en a pas. Aucun texte n'en sort. Elles ne disent pas a elles
    seules quoi faire : `Familles`.

    Seul compte un tour humain prouve (`_tour_humain`, `_tour_en_file`) ; ce qui y serait
    une lacune est ignore, une derniere ligne coupee aussi. Un message deja vu
    (`_deja_rendu`) ne compte qu'une fois, a sa premiere place.

    `DemandeDatee.prouvee` n'est vrai que d'une annulation tapee, non suggeree par le
    modele (`SOURCE_SUGGEREE`), dans la conversation gardee (`_uuids_gardes`) : ni retiree
    par un retour en arriere annonce, ni hors de la chaine. Une ramification n'empeche pas
    une demande de proteger.

    Memes arguments, ouverture, bornes de fichier et exceptions que `lire_transcription`,
    et memes controles d'une ligne (JSON, session, sous-agent), mais seulement sur celles
    qui peuvent porter une demande (`_peut_etre_humaine`) : sur un fichier inchange, ce qui
    est refuse ici l'est aussi la-bas, pas l'inverse. Un refus peut ne pas durer : une
    conversation qui s'ecrit pendant la lecture (`EN_COURS`) peut se lire juste apres. Une
    telle ligne illisible refuse tout, plutot que de
    cacher une annulation. Une seconde lecture, entiere, n'a lieu que s'il y a une
    annulation tapee.
    """
    code, demandes = _proteger(_lire_demandes, projet, session)
    if code is not None:
        raise TranscriptionIllisible(code)
    return demandes


class Ecart(enum.Enum):
    """Pourquoi une conversation n'est ni resumee, ni reprise dans une autre."""

    OUBLIEE = "oubliee"
    SANS_MEMOIRE = "sans_memoire"
    OUBLI_DEMANDE = "oubli_demande"
    CONFIDENTIELLE = "confidentielle"


class Empechement(enum.Enum):
    """Pourquoi une conversation ne peut pas etre effacee : ensemble ferme."""

    # Son dernier geste n'est pas un oubli tape seul (`_finit_par_oubli`).
    SUITE = "suite"
    COPIE = "copie"
    # Elle, ou une autre du repertoire qui pourrait en etre une copie, ne se lit pas.
    ILLISIBLE = "illisible"
    # Une annulation d'oubli la vise, ou peut la viser : `demandes.annulation_posterieure`.
    ANNULATION = "annulation"
    # De meme, et redire l'oubli n'y changerait rien : `demandes.annulation_tenace`.
    ANNULATION_TENACE = "annulation_tenace"


class Familles:
    """Les conversations du repertoire ouvert `projet`, copies reunies, devant l'`etat` de
    la memoire au journal.

    Une famille : les sessions qui partagent au moins un `uuid` de ligne, de proche en
    proche, ou dont l'une nomme l'autre (`_lire_marques`), son fichier disparu compris.
    `/branch` garde les `uuid` des lignes qu'il recopie, et ne recopie que ce qui suit la
    derniere compaction (mesure VM du 2026-12-28, moteur 2.1.322, registre
    `sophia-memoire-auto`, serie 3) : comparer les premieres lignes ne suffirait pas. Une
    famille n'a qu'un etat, celui de tous ses membres.

    `ecart` et `effacable` (dont `empechement` dit la raison) sont les seules reponses : la
    premiere ne permet jamais d'effacer. `copies_presentes` ne sert qu'a noter une demande au nom de chaque copie, tant
    que leurs fichiers les relient. Les lectures sont faites a la demande et gardees : un
    objet vaut pour un instant, a refaire apres une attente. `echeance`, un instant de
    `time.monotonic` : au-dela, plus aucune transcription n'est lue pour reunir les copies,
    et ce qui manque compte comme un fichier refuse. Un autre fichier refuse
    (lien, droits), enorme ou en panne ne fait rien lever, et rend `effacable` faux ; seule
    une panne, `OSError`, sur une copie de la session ou sur une session que le journal
    ecarte traverse. `projet` a `None` (repertoire absent) : le journal seul decide.

    Residus : une session que le journal ecarte, au fichier refuse, n'ecarte que les copies
    qui la nomment ; deux copies de part et d'autre d'une compaction, dont l'originale a disparu,
    si l'une des deux au moins ne la nomme pas ; une demande que le journal a manquee n'ecarte les copies que si
    l'etat n'est pas vide, ou si la session qui la porte est examinee avant elles. Le moteur
    retire les vieux fichiers, et avec eux ce qui relie une famille : une copie nee apres une
    demande n'est plus ecartee si toutes les conversations qu'elle nomme, ou dont elle
    partage des lignes, ont disparu sans que le journal porte la demande a leur nom ; une
    annulation tapee dans une conversation disparue depuis ne leve plus rien, la famille est
    de nouveau ecartee jusqu'a ce que l'annulation soit tapee dans l'un de ses membres.
    """

    def __init__(
        self, projet: int | None, etat: EtatMemoire, *, echeance: float = math.inf
    ) -> None:
        self._projet = projet
        self._etat = etat
        self._echeance = echeance
        # Faux : rien ne peut ecarter une conversation, sauf ce qu'elle dit elle-meme.
        self._demandes_ailleurs = any(etat)
        self._dites: dict[str, tuple[DemandeDatee, ...]] = {}
        # Les sessions dont les demandes n'ont pas pu etre lues : le code du refus, `None`
        # si la transcription est absente.
        self._non_lues: dict[str, CodeTranscription | None] = {}
        self._groupes: dict[str, set[str]] | None = None
        # Les sessions dont `_grouper` a lu la transcription, en entier ou non.
        self._presentes: set[str] = set()
        # Quand un oubli a ete annule, dans chacune (`_Marques.annulations`).
        self._annulations: dict[str, tuple[datetime | None, ...]] = {}
        # Vrai si tous les fichiers de session du repertoire ont ete lus en entier.
        self._groupes_surs = False

    def ecart(self, session: str) -> Ecart | None:
        """Pourquoi ecarter `session` ; `None` : rien ne s'y oppose.

        Une session oubliee ou sans memoire ecarte sa famille, et aucune annulation n'y
        fait rien ; sinon `demandes.demande_active` sur les demandes de toute la famille.
        Une annulation que le journal seul porte ne leve rien si la transcription ou elle a
        ete envoyee n'a pas ete lue en entier. Quand c'est ce doute seul qui ecarterait
        `session`, et que sa propre transcription n'a pas ete lue, le refus de cette lecture
        est leve au lieu d'etre tu : `TranscriptionIllisible`, ou `FileNotFoundError` si
        elle est absente. Repertoire absent : rien ne pourra etre lu, le journal decide.
        `OSError` si le repertoire ne se parcourt pas, ou panne (docstring de la classe).
        Rien n'est lu que la session
        elle-meme, une fois, si ni le journal ni elle ne portent de demande."""
        if not self._demandes_ailleurs and not self._dites_par(session):
            return None
        self._demandes_ailleurs = True
        famille = self.famille(session)
        if not famille.isdisjoint(self._etat.oubliees):
            return Ecart.OUBLIEE
        if not famille.isdisjoint(self._etat.sans_memoire):
            return Ecart.SANS_MEMOIRE
        dites = self._dites_en(famille)
        lues = None if self._projet is None else famille.difference(self._non_lues)
        demande = demande_active(
            demandes_du_journal(self._etat.lignes, famille, lues=lues), dites
        )
        if (
            demande is not None
            and session in self._non_lues
            and demande_active(demandes_du_journal(self._etat.lignes, famille), dites)
            is None
        ):
            code = self._non_lues[session]
            if code is None:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT))
            raise TranscriptionIllisible(code)
        if demande is Demande.OUBLI:
            return Ecart.OUBLI_DEMANDE
        return None if demande is None else Ecart.CONFIDENTIELLE

    def effacable(self, session: str) -> bool:
        """La seule autorisation d'effacer `session` pour toujours sur la foi de ce que la
        personne y a tape. Faux au moindre doute (`empechement`) : la conversation est
        alors ecartee, et l'oubli se redemande. Vrai, `ecart` ne rend jamais `None` ni
        `CONFIDENTIELLE`. Ne leve pas d'`OSError`."""
        return self.empechement(session) is None

    def empechement(self, session: str) -> Empechement | None:
        """Pourquoi `session` n'est pas effacable, le premier trouve ; `None` : elle l'est.
        Sa transcription seule est lue si elle ne finit pas par un oubli. Ne leve pas
        d'`OSError`."""
        try:
            code, finie = _proteger(_finit_par_oubli, self._projet, session)
            if code is not None:
                return Empechement.ILLISIBLE
            if finie is not True:
                return Empechement.SUITE
            if self.famille(session) != {session}:
                return Empechement.COPIE
            if not self._groupes_surs:
                return Empechement.ILLISIBLE
            dites = self._dites_par(session)
            oublis = [d.instant for d in dites if d.demande is Demande.OUBLI]
            lignes = self._etat.lignes
            notees = demandes_du_journal(
                sans_recopies(lignes, session, self.annulations(session)), {session}
            )
            annulees = tuple(chain.from_iterable(self._annulations.values()))
            if (
                not oublis
                or oubli_dementi(notees, dites)
                or annulation_posterieure(lignes, session, oublis[-1], annulees)
            ):
                tenace = annulation_tenace(
                    lignes, notees, dites, annulees, datetime.now(UTC)
                )
                return (
                    Empechement.ANNULATION_TENACE if tenace else Empechement.ANNULATION
                )
        except OSError:
            return Empechement.ILLISIBLE
        return None

    def famille(self, session: str) -> frozenset[str]:
        """`session` et toutes ses copies, a tout degre. `OSError` : `ecart`."""
        if self._groupes is None:
            self._groupes = self._grouper()
        return frozenset(self._groupes.get(session, {session}))

    def copies_presentes(self, session: str) -> tuple[frozenset[str], bool]:
        """Les copies de `session` dont la transcription est dans le repertoire et s'ouvre ;
        et vrai s'il ne peut pas y en avoir d'autre : celle de `session` comprise, tous les
        fichiers de session ont ete lus en entier. `OSError` : `ecart`."""
        famille = self.famille(session)
        return (
            (famille & self._presentes) - {session},
            self._groupes_surs and session in self._presentes,
        )

    def annulations(self, session: str) -> tuple[datetime | None, ...]:
        """L'instant de chaque annulation d'oubli que porte la transcription de `session`
        (`_annulation_d_oubli`) ; vide si elle n'a pas ete lue. `OSError` : `ecart`."""
        self.famille(session)
        return self._annulations.get(session, ())

    def _grouper(self) -> dict[str, set[str]]:
        groupes: dict[str, set[str]] = {}
        porteurs: dict[bytes, str] = {}

        def unir(une: str, autre: str) -> None:
            groupe = groupes.setdefault(une, {une})
            absorbe = groupes.setdefault(autre, {autre})
            if absorbe is not groupe:
                groupe |= absorbe
                groupes.update(dict.fromkeys(absorbe, groupe))

        if self._projet is None:
            return groupes
        visees = {ligne.session for ligne in self._etat.lignes}
        visees |= self._etat.oubliees | self._etat.sans_memoire
        surs = True
        for nom in os.listdir(self._projet):
            session = nom.removesuffix(SUFFIXE_TRANSCRIPTION)
            if session == nom or UUID_MOTEUR.fullmatch(session) is None:
                continue
            if time.monotonic() >= self._echeance:
                surs = False
                break
            marques = None
            try:
                _, marques = _proteger(
                    partial(_lire_marques, echeance=self._echeance),
                    self._projet,
                    session,
                )
            except FileNotFoundError:
                pass
            except OSError:
                # Une panne sur un fichier qui en ecarte d'autres ne se tait pas.
                if session in visees:
                    raise
            if marques is None:
                surs = False
                continue
            self._presentes.add(session)
            self._annulations[session] = marques.annulations
            surs = surs and marques.entieres
            for nommee in marques.nommees:
                unir(session, nommee)
            for uuid in marques.uuids:
                porteur = porteurs.setdefault(uuid, session)
                if porteur != session:
                    unir(porteur, session)
        self._groupes_surs = surs
        return groupes

    def _dites_par(self, session: str) -> tuple[DemandeDatee, ...]:
        """`demandes_humaines` ; vide si la transcription est absente ou refusee
        (`_non_lues`). Une autre `OSError` traverse."""
        if session not in self._dites:
            self._dites[session] = ()
            try:
                self._dites[session] = demandes_humaines(self._projet, session)
            except FileNotFoundError:
                self._non_lues[session] = None
            except TranscriptionIllisible as refus:
                self._non_lues[session] = refus.code
        return self._dites[session]

    def _dites_en(self, famille: frozenset[str]) -> tuple[DemandeDatee, ...]:
        """Les demandes de toute la `famille`, un message recopie comptant une fois. Entre
        plusieurs fichiers, seuls les horodatages ordonnent ; au meme instant, l'annulation
        passe avant la demande, qui reste donc active. Une annulation n'est prouvee que si
        chaque copie qui la porte la garde."""
        if len(famille) == 1:
            return self._dites_par(*famille)
        vues: dict[tuple[str | None, Demande], DemandeDatee] = {}
        for session in famille:
            for dite in self._dites_par(session):
                cle = (dite.ligne, dite.demande)
                if cle not in vues or not dite.prouvee:
                    vues[cle] = dite
        return tuple(
            sorted(
                vues.values(), key=lambda d: (d.instant, d.demande not in ANNULATIONS)
            )
        )


def _proteger[T](
    lire: Callable[[int, str], T], projet: int, session: str
) -> tuple[CodeTranscription | None, T | None]:
    """Ce que rend `lire(projet, session)`, ou le code de son refus. Les arguments sont
    controles avant (`lire_transcription`) ; toute autre exception sort cadres vides
    (docstring du module)."""
    if (
        type(projet) is not int
        or not 0 <= projet <= _DESCRIPTEUR_MAX
        or type(session) is not str
        or UUID_MOTEUR.fullmatch(session) is None
    ):
        return CodeTranscription.ENTREE, None
    # L'exception que traite l'appelant, s'il appelle depuis un `except` : la
    # chaine `__context__` de ce qui sort d'ici y aboutit, et ses cadres sont les
    # siens.
    avant = sys.exception()
    try:
        # Les textes lus ne vivent que dans les cadres de `lire` et de ce qu'il
        # appelle, jamais dans celui-ci.
        return None, lire(projet, session)
    except _Refus as refus:
        return refus.code, None
    except BaseException as erreur:
        _vider_cadres(erreur, avant)
        raise


def _lire(projet: int, session: str) -> Transcription:
    descripteur, etat = _ouvrir(projet, session + SUFFIXE_TRANSCRIPTION)
    try:
        lecture = _lire_lignes(descripteur, session, etat)
    finally:
        _fermer(descripteur)
    return _assembler(lecture, session)


def _tour_de_la_personne(donnees: dict, genre: str) -> tuple[_Apport | None, int]:
    """L'apport humain et les lacunes d'une ligne de type `genre` ; leve `_Lacune`."""
    if genre == "attachment":
        return _tour_en_file(donnees)
    if genre == "user":
        return _tour_humain(donnees)
    return None, 0


def _lire_demandes(projet: int, session: str) -> tuple[DemandeDatee, ...]:
    # `prouvee` : ce que la ligne seule en dit, la conversation gardee non lue.
    vues: list[DemandeDatee] = []
    # Ne sert qu'a `_deja_rendu` : elle ne garde que le texte des demandes.
    lecture = _Lecture()

    def voir(ligne: bytes) -> None:
        if not _peut_etre_humaine(ligne):
            return
        donnees = _decoder(ligne)
        genre = _genre(donnees, session)
        try:
            apport, _ = _tour_de_la_personne(donnees, genre)
        except _Lacune:
            return
        demande = None if apport is None else reconnaitre(apport[1])
        if demande is None:
            return
        uuid = _uuid_ou_rien(donnees.get("uuid"))
        if uuid is None:
            raise _Refus(CodeTranscription.FORME)
        if not _deja_rendu(lecture, donnees, uuid, apport):
            annule = demande in ANNULATIONS
            vues.append(
                DemandeDatee(
                    demande,
                    apport[2],
                    prouvee=annule and not _suggeree(donnees),
                    ligne=uuid,
                )
            )

    descripteur, etat = _ouvrir(projet, session + SUFFIXE_TRANSCRIPTION)
    try:
        _parcourir_lignes(descripteur, etat, voir)
        gardes: set[str] = set()
        if any(dite.prouvee for dite in vues):
            # Le meme fichier, inchange : `_parcourir_lignes` compare encore a `etat`.
            os.lseek(descripteur, 0, os.SEEK_SET)
            gardes = _uuids_gardes(descripteur, session, etat)
    finally:
        _fermer(descripteur)
    return tuple(
        replace(dite, prouvee=dite.prouvee and dite.ligne in gardes) for dite in vues
    )


def _suggeree(donnees: dict) -> bool:
    """Vrai si un tour humain est une suggestion acceptee, ligne `user` ou piece jointe
    (forme non relevee pour celle-ci)."""
    piece = donnees.get("attachment")
    return SOURCE_SUGGEREE in (
        donnees.get("promptSource"),
        piece.get("promptSource") if type(piece) is dict else None,
    )


@dataclass
class _Fil:
    """Interne : les liens entre les lignes, sans rien exiger d'eux."""

    liens: dict[str, str | None] = field(default_factory=dict)
    derniere: str | None = None
    # La ligne que designe le dernier `last-prompt`.
    feuille: str | None = None

    def noter(self, donnees: dict, genre: str) -> str | None:
        """Range une ligne ; rend son `uuid`."""
        if genre == "last-prompt" and type(donnees.get("leafUuid")) is str:
            self.feuille = donnees["leafUuid"]
        uuid = _uuid_ou_rien(donnees.get("uuid"))
        if uuid is None:
            return None
        parent = _uuid_ou_rien(donnees.get("parentUuid"))
        if parent is None:
            parent = _uuid_ou_rien(donnees.get("logicalParentUuid"))
        self.liens.setdefault(uuid, parent)
        self.derniere = uuid
        return uuid

    def remonter(self, uuid: str | None) -> set[str]:
        """`uuid` et ses ancetres ; un lien rompu ou un cycle arrete la remontee."""
        atteints: set[str] = set()
        while uuid in self.liens and uuid not in atteints:
            atteints.add(uuid)
            uuid = self.liens[uuid]
        return atteints


def _uuids_gardes(descripteur: int, session: str, initial: os.stat_result) -> set[str]:
    """Les `uuid` de la conversation que `_chaine` garderait, sans rien exiger d'elle : ce
    qu'on atteint en remontant depuis la derniere ligne et, si un retour en arriere est
    annonce sans rien apres lui, aussi depuis la ligne qu'il designe. Une ligne illisible
    est ignoree ; ce qui n'est pas atteint n'est pas garde."""
    lecture = _Lecture()
    fil = _Fil()

    def voir(ligne: bytes) -> None:
        try:
            donnees = _decoder(ligne)
            genre = _genre(donnees, session)
            uuid = fil.noter(donnees, genre)
            if genre == "last-prompt":
                lecture.annonce_finale = True
            if uuid is not None and _apport_de(lecture, donnees, genre, uuid)[2]:
                lecture.annonce_finale = False
        except _Refus:
            return

    _parcourir_lignes(descripteur, initial, voir)
    gardes = fil.remonter(fil.derniere)
    if lecture.annonce_finale:
        gardes &= fil.remonter(fil.feuille)
    return gardes


def _finit_par_oubli(projet: int, session: str) -> bool:
    """Vrai si le dernier geste de la personne dans la conversation est un oubli
    (`demandes.reconnaitre`) tape, seul dans son message, sans image ni autre bloc, non
    suggere, et que rien ne l'a retire.

    Toute ligne qui le suit doit etre surement sans geste (`_geste_possible`) ; la derniere
    ligne et la derniere feuille annoncee apres lui doivent en descendre ; aucun message ne
    doit attendre dans la file. Refus, donc pas d'effacement : une ligne illisible, meme
    ailleurs, et ce que `_ouvrir`, `_parcourir_lignes` et `_genre` refusent. Une derniere
    ligne coupee rend faux.

    Residu : revenir en arriere juste apres l'oubli et partir sans rien taper n'ecrit
    aucune ligne (mesure VM, moteur 2.1.322, registre `sophia-memoire-auto`, serie 4) :
    rien ne le montre ici, et l'oubli tient. Seule l'annulation y renonce, ce que disent
    l'annonce et le prompt ; tout message tape ensuite empeche d'effacer."""
    fil = _Fil()
    oubli: str | None = None
    fermee = False
    en_file = 0

    def voir(ligne: bytes) -> None:
        nonlocal oubli, fermee, en_file
        donnees = _decoder(ligne)
        genre = _genre(donnees, session)
        uuid = fil.noter(donnees, genre)
        if genre == "queue-operation":
            operation = donnees.get("operation")
            if operation == MISE_EN_FILE:
                en_file += 1
            elif type(operation) is str and operation in SORTIES_DE_FILE:
                en_file -= 1
            else:
                raise _Refus(CodeTranscription.FORME)
        try:
            apport, lacunes = _tour_de_la_personne(donnees, genre)
        except _Lacune:
            apport, lacunes = None, 1
        if (
            apport is not None
            and lacunes == 0
            and not _suggeree(donnees)
            and reconnaitre(apport[1]) is Demande.OUBLI
        ):
            oubli, fermee, fil.feuille = uuid, False, None
        elif apport is not None or lacunes or _geste_possible(donnees, genre, fermee):
            oubli = None
        elif genre in ("user", "system"):
            fermee = fermee or _commande_de_fin(_texte_local(donnees, genre))

    descripteur, etat = _ouvrir(projet, session + SUFFIXE_TRANSCRIPTION)
    try:
        coupee = _parcourir_lignes(descripteur, etat, voir)
    finally:
        _fermer(descripteur)
    return (
        oubli is not None
        and not coupee
        and en_file == 0
        and oubli in fil.remonter(fil.derniere)
        and (fil.feuille is None or oubli in fil.remonter(fil.feuille))
    )


def _texte_local(donnees: dict, genre: str) -> object:
    """Ou une ligne `user` ou `system` porte le texte d'une commande locale."""
    return _contenu(donnees) if genre == "user" else donnees.get("content")


def _commande_de_fin(contenu: object) -> bool:
    return type(contenu) is str and _COMMANDE_DE_FIN.match(contenu) is not None


def _geste_possible(donnees: dict, genre: str, fermee: bool) -> bool:
    """Vrai si une ligne qui n'est ni un tour humain ni une lacune peut encore porter un
    geste de la personne. Liste de ce qui n'en porte pas : le reste en est un.

    Un resultat d'outil en est toujours un : la reponse a une question (`OUTIL_QUESTION`) et
    le mot joint a un accord ou a un refus y arrivent, et rien ici ne les distingue d'un
    resultat ordinaire. `fermee` : une commande de fin suit deja l'oubli, sa sortie n'est
    donc pas celle d'une autre commande."""
    if genre == "assistant":
        return False
    if genre == "attachment":
        return _en_file_humaine(donnees)
    if genre == "queue-operation":
        return donnees["operation"] == MISE_EN_FILE
    if genre not in ("user", "system"):
        return genre not in TYPES_METADONNEES or "uuid" in donnees
    if donnees.get("turnOrigin") == ORIGINE_HUMAINE:
        return True
    contenu = _texte_local(donnees, genre)
    if type(contenu) is list:
        return any(type(b) is dict and b.get("type") == "tool_result" for b in contenu)
    if type(contenu) is str and contenu.startswith(_TETE_COMMANDE):
        return not _commande_de_fin(contenu)
    if type(contenu) is str and contenu.startswith(_TETE_SORTIE):
        return not fermee
    return False


# Sur les octets d'une ligne, a tout niveau, sans la decoder. Dans une chaine JSON les
# guillemets sont echappes : un texte tiers n'en fabrique pas. Un objet d'outil, si.
# Reunir deux conversations sans rapport n'est pas sans danger : l'annulation de l'une
# leverait la protection de l'autre. `_uuid_de_ligne` et `_copie_de` ne gardent donc que le
# premier niveau de la ligne.
_UUID = rb"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
_UUID_DE_LIGNE = re.compile(rb'"uuid"\s*:\s*"' + _UUID + rb'"')
_COPIE_DE = re.compile(
    rb'"forkedFrom"\s*:\s*\{[^{}]*?"sessionId"\s*:\s*"' + _UUID + rb'"'
)
# Debut d'une ligne de la chaine telle que le moteur l'ecrit. Releve local du 2026-12-28
# (5 520 transcriptions, moteur 2.1.322 compris) : les 93 625 lignes a `uuid`, sans
# exception, et chacune n'en porte qu'un.
_DEBUT_DE_CHAINE = b'{"parentUuid":'
# Une date de la forme relevee (`HORODATAGE`), jamais rendue.
_DATE_SUBSTITUEE = "2026-01-01T00:00:00.000Z"


class _Marques(NamedTuple):
    """Interne : ce qui relie une transcription a ses copies, et l'instant de chaque
    annulation d'oubli qu'elle porte, `None` si sa date ne se lit pas. `entieres` : le
    fichier a ete lu jusqu'au bout, et tout ce qui pouvait en nommer une autre compris."""

    uuids: frozenset[bytes]
    nommees: frozenset[str]
    annulations: tuple[datetime | None, ...]
    entieres: bool


def _uuid_de_ligne(ligne: bytes) -> tuple[list[bytes], bool]:
    """L'`uuid` de premier niveau de `ligne`, s'il y en a un ; faux si la ligne, entiere,
    ne se decode pas.

    Une ligne de la chaine en a toujours un (`_retenir` refuse l'autre) : le seul qu'elle
    porte est donc le sien, sans la decoder. Toute autre qui en porte est decodee. Au-dela
    de `LIGNE_MAX`, pas de decodage : tous sont rendus, ceux des objets compris. Personne ne
    lit une telle transcription (`_parcourir_lignes`), que reunir a tort ne peut donc pas
    faire rendre, et une annulation que le journal porte pour elle ne leve rien."""
    vus = _UUID_DE_LIGNE.findall(ligne)
    if (
        not vus
        or len(ligne) > LIGNE_MAX
        or (len(vus) == 1 and ligne.startswith(_DEBUT_DE_CHAINE))
    ):
        return vus, True
    try:
        donnees = _decoder(ligne)
    except _Refus:
        # Coupee, c'est une ecriture interrompue : une copie n'en a rien recopie.
        return [], not ligne.endswith(b"\n")
    uuid = donnees.get("uuid") if type(donnees) is dict else None
    if type(uuid) is not str or UUID_MOTEUR.fullmatch(uuid) is None:
        return [], True
    return [uuid.encode()], True


def _copie_de(ligne: bytes, connues: set[str]) -> tuple[set[str], bool]:
    """La session que le `forkedFrom` de premier niveau de `ligne` nomme ; faux comme
    `_uuid_de_ligne`, et meme regle au-dela de `LIGNE_MAX`. Une copie en porte un par ligne
    recopiee : une ligne qui ne nomme que des `connues` n'est pas decodee."""
    vues = {source.decode() for source in _COPIE_DE.findall(ligne)}
    if vues <= connues or len(ligne) > LIGNE_MAX:
        return vues, True
    try:
        donnees = _decoder(ligne)
    except _Refus:
        return set(), not ligne.endswith(b"\n")
    origine = donnees.get("forkedFrom") if type(donnees) is dict else None
    source = origine.get("sessionId") if type(origine) is dict else None
    if type(source) is not str or UUID_MOTEUR.fullmatch(source) is None:
        return set(), True
    return {source}, True


def _annulation_d_oubli(ligne: bytes) -> tuple[datetime | None, ...]:
    """L'instant de l'annulation d'oubli que porte `ligne`, s'il y en a une ; `None` si sa
    date ne se lit pas. Une annulation suggeree, retiree par un retour en arriere, ou mise
    en file sans avoir ete envoyee, en est une : ici elle ne fait que proteger. Residu :
    celle d'une ligne qui ne se decode pas, ou au-dela de `LIGNE_MAX`, n'est pas vue."""
    en_file = b'"queue-operation"' in ligne
    if not (en_file or _peut_etre_humaine(ligne)) or len(ligne) > LIGNE_MAX:
        return ()
    try:
        donnees = _decoder(ligne)
    except _Refus:
        return ()
    if type(donnees) is not dict:
        return ()
    if donnees.get("type") == "queue-operation":
        texte = donnees.get("content")
        if type(texte) is not str or reconnaitre(texte) is not Demande.OUBLI_ANNULE:
            return ()
        try:
            return (_horodatage(donnees),)
        except _Lacune:
            return (None,)
    # Seconde lecture, date substituee : la date seule manquait-elle ?
    for lue in (donnees, donnees | {"timestamp": _DATE_SUBSTITUEE}):
        try:
            apport, _ = _tour_de_la_personne(lue, lue.get("type"))
        except _Lacune:
            continue
        if apport is None or reconnaitre(apport[1]) is not Demande.OUBLI_ANNULE:
            return ()
        return (apport[2] if lue is donnees else None,)
    return ()


def _lire_marques(projet: int, session: str, *, echeance: float = math.inf) -> _Marques:
    """Les `uuid` de la transcription et les sessions dont elle se dit la copie :
    `forkedFrom.sessionId` (moteur 2.1.322) et une ligne `derived-from` de `via` `fork`
    (2.1.341, registre `sophia-memoire-auto`, J1) ; ses annulations d'oubli.
    Un fichier trop grand ou qui change donne ce qui en est lu, au plus `TAILLE_MAX` octets,
    et avant `echeance` (`Familles`).

    Une ligne se lit d'une piece, meme au-dela de `LIGNE_MAX` : coupee, un `uuid` a cheval
    sur la coupure serait perdu."""
    uuids: set[bytes] = set()
    nommees: set[str] = set()
    annulations: list[datetime | None] = []
    entieres = True
    lus = 0
    descripteur, _ = _ouvrir(projet, session + SUFFIXE_TRANSCRIPTION, toute_taille=True)
    try:
        with open(descripteur, "rb", closefd=False) as fichier:
            while (
                lus < TAILLE_MAX
                and time.monotonic() < echeance
                and (ligne := fichier.readline(TAILLE_MAX - lus))
            ):
                lus += len(ligne)
                propres, lisible = _uuid_de_ligne(ligne)
                uuids.update(propres)
                entieres = entieres and lisible
                annulations += _annulation_d_oubli(ligne)
                if b'"forkedFrom"' in ligne:
                    sources, lisible = _copie_de(ligne, nommees)
                    nommees |= sources
                    entieres = entieres and lisible
                if b'"derived-from"' in ligne:
                    try:
                        nommees |= _derivee_de(_decoder(ligne))
                    except _Refus:
                        entieres = False
            entieres = entieres and lus == os.fstat(descripteur).st_size
    finally:
        _fermer(descripteur)
    return _Marques(frozenset(uuids), frozenset(nommees), tuple(annulations), entieres)


def _derivee_de(donnees: object) -> set[str]:
    """Les sessions qu'une ligne `derived-from` dit copiees ; `clear`, `compact` et
    `resume` y figurent aussi, qui ne copient rien (meme registre)."""
    if type(donnees) is not dict or donnees.get("type") != "derived-from":
        return set()
    sources = donnees.get("sessions")
    return {
        source["id"]
        for source in (sources if type(sources) is list else ())
        if type(source) is dict
        and source.get("via") == "fork"
        and type(source.get("id")) is str
        and UUID_MOTEUR.fullmatch(source["id"]) is not None
    }


def _peut_etre_humaine(ligne: bytes) -> bool:
    """Faux si aucune chaine JSON de la ligne ne peut valoir `ORIGINE_HUMAINE`, qu'un
    tour humain exige : ni en clair, ni par un echappement `\\u00XX`. Evite de decoder les
    lignes du modele et des outils, l'essentiel du fichier."""
    return b"human" in ligne or b"\\u00" in ligne


def _vider_cadres(erreur: BaseException, avant: BaseException | None) -> None:
    """Vide les cadres termines de la trace de `erreur`, sauf le premier (celui de
    `_proteger`, qui s'execute), et ceux des exceptions qu'elle enchaine
    (`__context__`, `__cause__`) jusqu'a `avant` exclu. Ces cadres sont tous ceux
    de fonctions appelees sous `_proteger`, donc de ce module ou de la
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


def _ouvrir(
    projet: int, nom: str, *, toute_taille: bool = False
) -> tuple[int, os.stat_result]:
    """Descripteur en lecture seule de l'entree `nom` de `projet` et son `fstat`,
    classee avant ouverture puis exigee la meme une fois ouverte (`REMPLACE`).

    Sequence de `souvenirs._lire`, raisons comprises : `stat` sans suivre de lien
    (un FIFO n'est jamais ouvert a ce stade), ouverture sans suivre de lien ni
    bloquer (`O_NONBLOCK` : FIFO substitue, bail `F_WRLCK`, mesures rapportees la).
    `toute_taille` : `TAILLE_MAX` n'est pas un refus, a l'appelant de borner sa lecture.
    """
    avant = os.stat(nom, dir_fd=projet, follow_symlinks=False)
    admis = {None, CodeTranscription.TAILLE} if toute_taille else {None}
    code = _classer(avant)
    if code not in admis:
        raise _Refus(code)
    code = None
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
    if code not in admis:
        _fermer(descripteur)
        raise _Refus(code)
    return descripteur, etat


def _lire_lignes(descripteur: int, session: str, initial: os.stat_result) -> _Lecture:
    """Lit `descripteur` ligne a ligne (`_parcourir_lignes`), sans garder les lignes :
    seulement la chaine et les textes qui entrent. Une derniere ligne coupee est une
    lacune."""
    lecture = _Lecture()
    if _parcourir_lignes(
        descripteur,
        initial,
        lambda ligne: _retenir(lecture, _decoder(ligne), session),
    ):
        lecture.lacunes += 1
    return lecture


def _parcourir_lignes(
    descripteur: int, initial: os.stat_result, voir: Callable[[bytes], None]
) -> bool:
    """Passe a `voir` chaque ligne entiere de `descripteur` ; vrai si la derniere est
    coupee.

    `TAILLE` est recompte sur les octets lus : un fichier qui grandit apres `fstat`
    n'est pas lu au-dela d'une ligne de plus. Une derniere ligne sans `\\n` est une
    ecriture interrompue, jamais decodee : `readline` ne rend une ligne sans
    `\\n` qu'en fin de fichier ou a la limite, et la limite est testee avant. Une
    lecture qui s'arrete court (`EAGAIN` sous `O_NONBLOCK`, non verifie : `readline`
    rend alors `b""` comme a la fin) ou un fichier qui change pendant la lecture sont
    `EN_COURS` : octets lus differents de `initial.st_size`, ou `(dev, ino, size,
    mtime_ns)` du `fstat` final different de celui de `initial`.
    """
    coupee = False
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
            lignes += 1
            if lignes > LIGNES_MAX:
                raise _Refus(CodeTranscription.TAILLE)
            if not ligne.endswith(b"\n"):
                coupee = True
                break
            voir(ligne)
        final = os.fstat(descripteur)
    if lus != initial.st_size or _empreinte(final) != _empreinte(initial):
        raise _Refus(CodeTranscription.EN_COURS)
    return coupee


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


def _genre(donnees: object, session: str) -> str:
    """Le `type` d'une ligne decodee de `session`, hors d'un sous-agent ; refus sinon."""
    if type(donnees) is not dict:
        raise _Refus(CodeTranscription.FORME)
    genre = donnees.get("type")
    if type(genre) is not str or TYPE_LIGNE.fullmatch(genre) is None:
        raise _Refus(CodeTranscription.FORME)
    # `sessionId` fait foi. `session_id` le double sur une partie des lignes (releve
    # V0-3a §5), mais porte l'ancienne session apres un `/clear` (mesure 2 du registre
    # `sophia-memoire-auto`) : seule sa forme est exigee.
    if "sessionId" in donnees and donnees["sessionId"] != session:
        raise _Refus(CodeTranscription.SESSION)
    if "session_id" in donnees and (
        type(donnees["session_id"]) is not str
        or UUID_MOTEUR.fullmatch(donnees["session_id"]) is None
    ):
        raise _Refus(CodeTranscription.SESSION)
    if _drapeau(donnees, "isSidechain"):
        raise _Refus(CodeTranscription.SIDECHAIN)
    return genre


def _retenir(lecture: _Lecture, donnees: object, session: str) -> None:
    """Range une ligne decodee dans `lecture`, ou refuse la transcription.

    Tout type est controle (session, sous-agent) ; une ligne qui porte `uuid`, ou
    de type `TYPES_CHAINE`, est un noeud de la chaine.
    """
    genre = _genre(donnees, session)
    if genre not in TYPES_CHAINE and genre not in TYPES_METADONNEES:
        lecture.inconnues[genre] = lecture.inconnues.get(genre, 0) + 1
        if len(lecture.inconnues) > INCONNUES_MAX:
            raise _Refus(CodeTranscription.FORME)
    if genre == "last-prompt":
        if type(donnees.get("leafUuid")) is not str:
            raise _Refus(CodeTranscription.FORME)
        lecture.feuille_annoncee = donnees["leafUuid"]
        lecture.annonce_finale = True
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
    apport, lacunes, conversation = _apport_de(lecture, donnees, genre, uuid)
    lecture.lacunes += lacunes
    if apport is not None:
        _exiger_encodable(apport[1])
        # Borne avancee : un texte qui depasse seul, ou une somme qui depasse sans
        # separateurs, depassera aussi une fois assemble ; rien de plus n'est garde.
        lecture.caracteres += len(apport[1])
        if len(apport[1]) > TOUR_MAX or lecture.caracteres > TOTAL_MAX:
            raise _Refus(CodeTranscription.TEXTE)
    if uuid in lecture.noeuds:
        raise _Refus(CodeTranscription.DOUBLON)
    lecture.noeuds[uuid] = _Noeud(parent, logique, conversation, apport)
    if conversation:
        lecture.annonce_finale = False
    lecture.derniere = uuid


def _apport_de(
    lecture: _Lecture, donnees: dict, genre: str, uuid: str
) -> tuple[_Apport | None, int, bool]:
    """L'apport et les lacunes d'une ligne de type `genre`, et si elle est une ligne de
    `conversation` (`_Noeud`). Note dans `lecture` un `/clear` et les tours deja rendus."""
    apport = None
    lacunes = 0
    try:
        if genre == "attachment":
            apport, lacunes = _tour_en_file(donnees)
        elif genre == "user":
            apport, lacunes = _tour_humain(donnees)
            lecture.effacee = lecture.effacee or _commande_clear(donnees)
        elif genre == "assistant":
            apport, lacunes = _texte_sophia(donnees)
    except _Lacune:
        lacunes = 1
    if lacunes == 0 and _deja_rendu(lecture, donnees, uuid, apport):
        apport = None
    # Une ligne hors de la chaine perdrait son tour en silence : elle compte comme une
    # ligne de conversation si elle porte quelque chose ; un appel d'outil, son resultat
    # ou une ligne du moteur ne portent rien. Une piece jointe dont l'origine humaine
    # n'est pas prouvee n'est qu'une lacune, dans la chaine ou hors d'elle.
    conversation = apport is not None or (
        lacunes > 0 and (genre != "attachment" or _en_file_humaine(donnees))
    )
    return apport, lacunes, conversation


def _deja_rendu(
    lecture: _Lecture, donnees: dict, uuid: str, apport: _Apport | None
) -> bool:
    """Vrai si l'`apport` humain de cette ligne, lue sans lacune, est celui d'une ligne
    deja rendue : un message en file (`source_uuid`) et la ligne humaine de cet `uuid`,
    dans un ordre ou l'autre, ou deux messages en file de meme `source_uuid`. Le texte
    doit etre identique et la ligne deja rendue sans lacune (bloc non texte) : sinon ce
    n'est pas prouve le meme message, et les deux sont rendus. Releve local du 2026-12-27 (4 000 transcriptions au plus, structure
    seule) : sur 70 messages en file a `source_uuid`, aucun ne revient en ligne
    `user` ; c'est donc une garde, pas un cas observe."""
    if apport is None or apport[0] != ROLE_UTILISATEUR:
        return False
    cles = {(uuid, apport[1])}
    if donnees["type"] == "attachment":
        source = donnees["attachment"].get("source_uuid")
        if type(source) is str:
            cles.add((source, apport[1]))
    deja = not cles.isdisjoint(lecture.rendus)
    lecture.rendus |= cles
    return deja


def _en_file_humaine(donnees: dict) -> bool:
    """Vrai si une ligne `attachment` est un message en file dont l'origine humaine est
    prouvee : `queued_command`, `commandMode == MODE_EN_FILE_HUMAIN`, `origin.kind ==
    ORIGINE_HUMAINE`, `humanTurn` a vrai, tous dans la piece, et aucun drapeau de
    `DRAPEAUX_NON_HUMAINS` a vrai."""
    piece = donnees.get("attachment")
    if type(piece) is not dict:
        return False
    origine = piece.get("origin")
    return (
        piece.get("type") == SOUS_TYPE_EN_FILE
        and type(origine) is dict
        and origine.get("kind") == ORIGINE_HUMAINE
        and piece.get("commandMode") == MODE_EN_FILE_HUMAIN
        and piece.get("humanTurn") is True
        and not _marquee(donnees)
        and not _marquee(piece)
    )


def _tour_en_file(donnees: dict) -> tuple[_Apport | None, int]:
    """L'apport et les lacunes d'une ligne `attachment`.

    Un message tape pendant un tour n'arrive que la (57 cas, absents de toute ligne
    `user`, releve du relecteur 2026-11-16). Tour humain : `_en_file_humaine` ; son
    texte est `prompt`. Une `origin.kind` de
    `ORIGINES_NON_HUMAINES` l'ignore. Tout autre `queued_command` est une lacune :
    son origine humaine n'est pas prouvee. Toute autre piece jointe est ignoree."""
    piece = donnees.get("attachment")
    if type(piece) is not dict or piece.get("type") != SOUS_TYPE_EN_FILE:
        return None, 0
    origine = piece.get("origin")
    kind = origine.get("kind") if type(origine) is dict else None
    if type(kind) is str and kind in ORIGINES_NON_HUMAINES:
        return None, 0
    if not _en_file_humaine(donnees):
        raise _Lacune
    return _texte_humain(piece.get("prompt"), _horodatage(donnees))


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
    """L'instant d'une ligne de conversation ; hors de la forme relevee, une lacune."""
    valeur = donnees.get("timestamp")
    if type(valeur) is not str or HORODATAGE.fullmatch(valeur) is None:
        raise _Lacune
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
        pass
    if moment is None:
        raise _Lacune
    return moment


def _contenu(donnees: dict) -> object:
    message = donnees.get("message")
    if type(message) is not dict or "content" not in message:
        raise _Lacune
    return message["content"]


def _blocs(contenu: object) -> list[dict]:
    if type(contenu) is not list or not contenu:
        raise _Lacune
    for bloc in contenu:
        if type(bloc) is not dict or type(bloc.get("type")) is not str:
            raise _Lacune
    return contenu


def _marquee(donnees: dict) -> bool:
    """Vrai si un drapeau de `DRAPEAUX_NON_HUMAINS` est present et n'est pas `false`."""
    return any(donnees.get(cle, False) is not False for cle in DRAPEAUX_NON_HUMAINS)


def _texte_humain(contenu: object, horodatage: datetime) -> tuple[_Apport | None, int]:
    """L'apport et les lacunes d'un contenu dont l'origine humaine est prouvee : le
    texte, ou les blocs `text` d'une liste joints par `SEPARATEUR`, chaque autre bloc
    (image collee) valant une lacune. Un texte vide ou blanc ne donne rien."""
    if type(contenu) is str:
        return ((ROLE_UTILISATEUR, contenu, horodatage) if contenu.strip() else None), 0
    textes = []
    lacunes = 0
    for bloc in _blocs(contenu):
        if bloc["type"] != "text" or type(bloc.get("text")) is not str:
            lacunes += 1
        elif bloc["text"].strip():
            textes.append(bloc["text"])
    if not textes:
        return None, lacunes
    return (ROLE_UTILISATEUR, SEPARATEUR.join(textes), horodatage), lacunes


def _tour_humain(donnees: dict) -> tuple[_Apport | None, int]:
    """L'apport et les lacunes d'une ligne `user`.

    Tour humain : `turnOrigin == "human"`, `promptSource` dans `SOURCES_HUMAINES`,
    `origin.kind == ORIGINE_HUMAINE`, aucun drapeau de `DRAPEAUX_NON_HUMAINS` a vrai
    (releve V0-3a §8 : les 6 tours tapes, et eux seuls) ; son contenu : `_texte_humain`.
    Ignores : resultats d'outil (contenu en liste de `tool_result`), fin de delegation
    (`TOUR_DE_TACHE` et `ORIGINE_TACHE` ensemble) et, sans `turnOrigin`, meta, resume
    de compaction ou commande locale. Tout le reste est une lacune, son texte jamais
    rendu, son origine humaine n'etant pas prouvee : `turnOrigin` autre,
    `turnOrigin == "human"` sans les deux autres marques (sortie de commande `!`), ou
    ligne sans `turnOrigin` d'une forme non relevee.
    """
    contenu = _contenu(donnees)
    horodatage = _horodatage(donnees)
    if type(contenu) is list:
        if all(bloc["type"] == "tool_result" for bloc in _blocs(contenu)):
            return None, 0
    elif type(contenu) is not str:
        raise _Lacune
    if "turnOrigin" in donnees:
        source = donnees.get("promptSource")
        origine = donnees.get("origin")
        kind = origine.get("kind") if type(origine) is dict else None
        if donnees["turnOrigin"] == TOUR_DE_TACHE and kind == ORIGINE_TACHE:
            return None, 0
        if (
            donnees["turnOrigin"] != "human"
            or _marquee(donnees)
            or type(source) is not str
            or source not in SOURCES_HUMAINES
            or kind != ORIGINE_HUMAINE
        ):
            raise _Lacune
        return _texte_humain(contenu, horodatage)
    if any(donnees.get(cle) is True for cle in DRAPEAUX_ECARTES) or (
        type(contenu) is str and contenu.startswith(TETES_COMMANDE)
    ):
        return None, 0
    raise _Lacune


def _commande_clear(donnees: dict) -> bool:
    """Vrai si une ligne `user` est la commande `/clear` elle-meme : `TETE_CLEAR` en
    tete, et aucune marque d'une autre origine. Un texte tape qui la cite porte
    `turnOrigin` ; la sortie d'une commande commence par sa propre balise."""
    contenu = _contenu(donnees)
    return (
        type(contenu) is str
        and contenu.startswith(TETE_CLEAR)
        and not any(cle in donnees for cle in ("turnOrigin", "origin", "promptSource"))
        and not _marquee(donnees)
    )


def _texte_sophia(donnees: dict) -> tuple[_Apport | None, int]:
    """L'apport d'une ligne `assistant`, ses blocs `text` joints par `SEPARATEUR`
    (`None` s'il n'en a pas), et ses lacunes. Les blocs de `BLOCS_ECARTES` et les blocs
    `text` vides ou blancs sont ignores ; un appel de `OUTIL_QUESTION` (la reponse
    humaine, en `tool_result`, n'en sort pas) ou un bloc de tout autre type est une
    lacune, le texte de la ligne restant rendu.

    Une ligne du moteur (`message.model == MODELE_SYNTHETIQUE` ou `isApiErrorMessage`
    a vrai) est ignoree entiere, ses blocs non lus."""
    contenu = _contenu(donnees)
    if (
        donnees.get("isApiErrorMessage") is True
        or donnees["message"].get("model") == MODELE_SYNTHETIQUE
    ):
        return None, 0
    if donnees.get("isApiErrorMessage", False) is not False:
        raise _Lacune
    blocs = _blocs(contenu)
    horodatage = _horodatage(donnees)
    textes = []
    lacunes = 0
    for bloc in blocs:
        if bloc["type"] == "text" and type(bloc.get("text")) is str:
            if bloc["text"].strip():
                textes.append(bloc["text"])
        elif bloc["type"] not in BLOCS_ECARTES or bloc.get("name") == OUTIL_QUESTION:
            lacunes += 1
    if not textes:
        return None, lacunes
    return (ROLE_SOPHIA, SEPARATEUR.join(textes), horodatage), lacunes


def _chaine(lecture: _Lecture) -> tuple[list[_Noeud], bool]:
    """Les noeuds de la chaine, de la racine a la feuille, et si un retour en arriere en
    a retire des textes.

    Feuille : derniere ligne du fichier qui porte `uuid`. On remonte par
    `parentUuid`, ou par `logicalParentUuid` quand `parentUuid` est nul (frontiere de
    compaction : les tours d'avant la compaction y restent, releve V0-3a §6). Racine :
    `parentUuid` et `logicalParentUuid` nuls, exactement une dans le fichier. Toute
    ligne de `conversation` (`_Noeud`) hors de la chaine, ou un `last-prompt.leafUuid` (le
    dernier du fichier) hors de la chaine, est une ramification. Deux appels d'outil
    paralleles laissent hors de la chaine un appel ou un resultat, sans texte : ils sont
    toleres (registre `sophia-memoire-auto`, H2). Sur l'echantillon,
    les 73 lignes a `uuid` sont dans la chaine et le dernier `leafUuid` designe la
    feuille (mesure le 2026-11-16).

    Retour en arriere : le dernier `last-prompt`, sans ligne de `conversation` apres lui,
    designe un ancetre de la feuille. La chaine s'arrete alors a cet ancetre, si cela
    retire au moins un texte ; sinon (appel d'outil, piece jointe) rien ne change. Une
    annonce suivie d'une ligne de `conversation` n'est qu'en retard : la chaine reste
    entiere (registre `sophia-memoire-auto`, F2). Residus : un retour en arriere que
    rien n'annonce ne se voit pas, les textes retires sont rendus. Residu accepte : une
    annonce peut retarder d'un texte deja ecrit. Terminal ferme brutalement (ou lecture
    par `sophia-resumer`) pendant que Sophia travaille, apres une telle annonce : le
    dernier message de la personne peut manquer, compte en lacune (registre
    `sophia-memoire-auto`, T1 : 6 cas humains sur 7 738 annonces locales, fenetre 2 a
    95 s).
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
    retires = 0
    while courant is not None:
        if courant in vus:
            raise _Refus(CodeTranscription.CYCLE)
        vus.add(courant)
        if courant == lecture.feuille_annoncee:
            retires = len(chaine)
        noeud = noeuds[courant]
        chaine.append(noeud)
        courant = noeud.parent if noeud.parent is not None else noeud.logique
    if any(
        noeud.conversation and uuid not in vus for uuid, noeud in noeuds.items()
    ) or (lecture.feuille_annoncee is not None and lecture.feuille_annoncee not in vus):
        raise _Refus(CodeTranscription.RAMIFICATION)
    coupee = lecture.annonce_finale and any(
        noeud.apport is not None for noeud in chaine[:retires]
    )
    if coupee:
        del chaine[:retires]
    chaine.reverse()
    return chaine, coupee


def _assembler(lecture: _Lecture, session: str) -> Transcription:
    """Les tours de la chaine : un tour par ligne humaine, et les textes de Sophia
    qui se suivent sans tour humain entre eux fusionnes en un tour, sauf si plus
    d'`ECART_FUSION` separe un texte du precedent, ou du premier du tour, dans un sens ou
    l'autre : il ouvre alors un tour, a son propre horodatage. Deux tours de Sophia
    peuvent donc se suivre. Une chaine coupee (`_chaine`) compte une lacune."""
    tours: list[tuple[str, list[str], datetime]] = []
    precedent = None
    apports = set()
    if not lecture.noeuds:
        # Une seule ligne, coupee : ce n'est pas une conversation sans rien dedans.
        raise _Refus(
            CodeTranscription.EN_COURS if lecture.lacunes else CodeTranscription.VIDE
        )
    chaine, coupee = _chaine(lecture)
    for noeud in chaine:
        if noeud.apport is None:
            continue
        role, texte, horodatage = noeud.apport
        ecart = None if precedent is None else abs(horodatage - precedent)
        precedent = horodatage
        apports.add(horodatage)
        if (
            role == ROLE_SOPHIA
            and tours
            and tours[-1][0] == ROLE_SOPHIA
            and ecart <= ECART_FUSION
            and abs(horodatage - tours[-1][2]) <= ECART_FUSION
        ):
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
        lecture.lacunes + coupee,
        lecture.effacee,
        precedent,
        frozenset(apports),
    )
