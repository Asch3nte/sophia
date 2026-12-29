"""Lanceur de Sophia : rend les profils, verifie ou ils tombent, cede la place au
moteur.

Deux repertoires d'execution : celui de Sophia, ou le moteur est lance, et celui du
Lecteur, qui porte son profil et la boite d'entree (registre V0-2b2b, D5, D11). Le
magasin et les sorties vivent hors des deux. Les verifications et la construction de
la commande n'ecrivent rien : seuls `prendre_verrou`, `ecrire_profil`,
`ecrire_profil_lecteur`, `remettre_settings`, `preparer_repertoire_prive`,
`preparer_journal`, `lire_version_moteur` (qui lance le moteur) et `executer` ont un
effet.
"""

import argparse
import codecs
import contextlib
import errno
import fcntl
import json
import math
import os
import pwd
import re
import selectors
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import IO, NoReturn

from sophia.agents import (
    AGENT_PRINCIPAL,
    PRINCIPAL_LECTEUR,
    DefinitionInvalide,
    avec_valeurs_et_style,
    charger_agents,
    section_valeurs_et_style,
)
from sophia.disjonction import (
    LancementRefuse,
    _ascendance,
    _cause,
    _exiger_disjoint,
    _exiger_disjoint_par_identite,
    _present,
    _resoudre,
)
from sophia.journal import (
    ABSENT,
    ATTENTE_VERROU_S,
    FS_APPEND_FL,
    FS_IOC_GETFLAGS,  # noqa: F401 - reexporte (bancs)
    OUVERTURE_AVEC_MEMOIRE,
    OUVERTURE_SANS_MEMOIRE,
    Constat,
    Entree,
    Evenement,
    JournalIndisponible,
    SansObjet,
    lire_attributs_fd,
)
from sophia.journal import FICHIER as FICHIER_JOURNAL
from sophia.journal import ecrire as ecrire_journal
from sophia.lecture import lire_regulier
from sophia.rendu_claude_code import (
    MODULE_CROCHET,
    ProfilRendu,
    rendre_profil,
)
from sophia.repertoires import (
    ACCES_TIERS,
    BOITE_ENTREE,
    ECRITURE_TIERCE,
    exiger_repertoire_prive,
    ouvrir_repertoire,
)
from sophia.souvenirs import CodeIllisible, SouvenirIllisible, relire_souvenirs

MARQUEURS_PROPRES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".git", ".mcp.json")
MARQUEURS_ANCETRES = (*MARQUEURS_PROPRES, ".claude")
REPERTOIRE_PROFIL = ".claude"
SETTINGS_UTILISATEUR = "settings.json"
ETAT_UTILISATEUR = ".claude.json"
# Present, meme vide, il peut etre retenu a la place de .claude.json : vide avec un
# bit d'ecriture et .claude.json absent, ou non vide selon l'etat de .claude.json
# (`$_()`, binaire 2.1.319, lu dans l'extrait de la passe 2, non mesure). Les controles de .claude.json liraient alors le mauvais fichier.
ETAT_HISTORIQUE = ".config.json"
CONTEXTE_INTERDIT = "CLAUDE.md"
EXTENSIONS_INTERDITES = ("agents", "commands", "skills", "rules")
# Ni l'un ni l'autre ne vit apres un lancement reussi.
PROFIL_EN_CONSTRUCTION = ".profil-construction"
PROFIL_ANCIEN = ".profil-ancien"
# Hors de .claude/, que le lancement remplace, et de la boite d'entree.
FICHIER_VERROU = ".sophia-verrou"
# Tout ce que la racine d'une execution peut porter : `.profil-*` n'y figure que par
# les deux restes que le lancement retire. Un autre nom y survivrait, a portee de
# lecture du moteur. La boite d'entree n'est que chez le Lecteur : dans l'execution de
# Sophia, elle est un nom non prevu comme un autre, refuse sans etre deplacee (D14).
CONTENU_EXECUTION_SOPHIA = frozenset(
    {
        REPERTOIRE_PROFIL,
        FICHIER_VERROU,
        PROFIL_EN_CONSTRUCTION,
        PROFIL_ANCIEN,
    }
)
CONTENU_EXECUTION_LECTEUR = CONTENU_EXECUTION_SOPHIA | {BOITE_ENTREE}
# Large pour un etat de compte dedie, sans permettre d'epuiser la memoire.
TAILLE_MAX_LUE = 16 * 2**20
# Decision P3 de la personne (registre sophia-v0-3, V0-3f1) : 16 Kio, pour ce fichier
# seul.
TAILLE_MAX_VALEURS_ET_STYLE = 16384
MOTEUR = "claude"
# Le seul argument que le lanceur sache transmettre au moteur, sur option du meme nom.
OPTION_REMOTE_CONTROL = "--remote-control"
# La seule version acceptee : la derniere mesuree sur la VM (2026-11-10). Une autre,
# superieure comprise, arrete tout lancement : le comportement de `onFailure`, des
# crochets et des reglages geres n'est garanti que par la mesure. Mise a jour du
# moteur : mesurer, puis relever cette constante (docs/EXPLOITATION.md §3.2).
VERSION_MOTEUR_ATTENDUE = (2, 1, 322)
_VERSION = re.compile(r"([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?: .*)?", re.ASCII)
# `<moteur> --version` : borne en temps et en octets, la sortie attendue tient en une
# ligne courte (« 2.1.319 (Claude Code) », mesure le 2026-11-08).
DELAI_VERSION_S = 5.0
# Intervalle maximal entre deux tentatives de `prendre_verrou` qui attend.
PAS_VERROU_S = 0.1
# Attente du verrou du config dir par `ecrire_profil`, lue a chaque appel. Un autre
# lancement le tient le temps de preparer et refaire son profil d'execution, de
# balayer et d'ecrire settings.json : mediane 13,41 ms, max 14,83 ms, dont 11,10 ms
# de `_remplacer_profil` (100 appels, profil reel de 5 fichiers, btrfs ; registre
# `sophia-balayage-settings`, passe adverse 1).
ATTENTE_CONFIG_S = 5.0
# Nom des temporaires de `_ecrire_settings` : `mkstemp(prefix=PREFIXE_SETTINGS)`,
# suffixe de `tempfile._RandomNameSequence`, 8 caracteres de `[a-z0-9_]` (detail
# interne de CPython, lu le 2026-11-22 sur 3.14.10 : `characters` et
# `len(next(...))`). Prefixe propre a Sophia : un `.settings-<8 car.>` que le compte
# pose lui-meme (copie `.settings-original`, `.settings-20261122`) n'est pas un des
# notres et n'est jamais retire, pas plus que les temporaires d'avant ce prefixe.
PREFIXE_SETTINGS = ".sophia-settings-"
_TEMPORAIRE_SETTINGS = re.compile(r"\.sophia-settings-[a-z0-9_]{8}", re.ASCII)
# Ce que portait un settings.json ecarte du profil, garde a cote de lui
# (`_garder_ecart`) : `.1` est la plus recente. Hors du motif `_TEMPORAIRE_SETTINGS`,
# jamais balaye. Le moteur ne les lit pas comme reglages : ni les crochets ni l'`env`
# d'une copie ne prennent effet, en `-p` comme en session (mesure le 2026-12-24,
# 2.1.322, faux serveur, hors VM ; les memes dans settings.json, si).
PREFIXE_ECARTES = "sophia-reglages-ecartes."
NOMBRE_ECARTES = 10
# Au-dela, la copie est tronquee : elle sert a comprendre, pas a etre remise.
TAILLE_MAX_ECARTE = 2**20
SORTIE_VERSION_MAX = 256

# Sans `TMPDIR` : le moteur y rangerait `claude-<uid>` (documentation, non mesure), hors de
# `TEMPORAIRE_MOTEUR`, ou le menage efface.
ENVIRONNEMENT_CONSERVE = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "TERM",
        "XDG_RUNTIME_DIR",
    }
)
PREFIXE_CONSERVE = "LC_"

ENVIRONNEMENT_IMPOSE = {
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_FORK_SUBAGENT": "0",
    "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "1",
    "CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS": "1",
    # Reconnu par `claude doctor` (« disabled (set by env) », mesure le 2026-11-10,
    # moteur 2.1.322) ; effet sur une vraie mise a jour non constate (aucune disponible).
    "DISABLE_AUTOUPDATER": "1",
}


@dataclass(frozen=True)
class Lancement:
    repertoire: Path
    commande: tuple[str, ...]
    environnement: Mapping[str, str]
    verrou: int
    # Descripteur du repertoire d'execution, ouvert des le verrou pris, avant la
    # revalidation (`_ancrer_execution`) ; le chemin doit encore le designer apres
    # elle, puis dans `executer`, qui s'y place par `fchdir`. Un echange suivi d'un
    # retour pendant la revalidation n'est pas vu (`preparer_lancement`).
    ancre: int
    # Repertoire du journal, resolu, et `--memoire` ou non : ce que `executer` consigne
    # (`_consigner_ouverture`). Sans defaut : un lancement qui les oublierait ouvrirait
    # une session hors de toute epoque.
    journal: Path
    avec_memoire: bool
    # Verrou du repertoire du journal (`verrouiller_journal`), herite par le moteur
    # comme `verrou`.
    verrou_journal: int
    # Config dir, resolu, et le settings.json qui doit s'y trouver encore une fois
    # l'ouverture consignee (`executer`, `_exiger_settings`).
    config: Path
    settings: str
    # Repertoire de memoire, resolu : `executer` y retire et efface ce que la personne a
    # demande d'oublier (`_faire_menage`). `None` : `--sans-memoire`, aucun menage.
    memoire: Path | None = None


def _exiger_parent_sur(argument: str, resolu: Path) -> None:
    """Refuse `resolu` si son premier ancetre present peut etre modifie par un autre
    compte que root ou celui-ci.

    Qui ecrit ce parent y remplace `resolu` par un lien, entre la revalidation et les
    ecritures ou apres le retour (passe adverse 2 SL4a1, C3-2, q1_course.py). Meme
    lecture du mode que `_exiger_sans_ecriture_tierce` (`ECRITURE_TIERCE`), plus le
    proprietaire : root ou ce compte, seuls autres a pouvoir le `chmod`. Les ACL ne
    sont pas lues. Plus permissif que `modifiable_par_le_compte`, qui garde le parent du
    journal contre ce compte meme : ici, ce compte ecrit deja ces repertoires. Les
    ancetres plus hauts ne sont pas examines (comme pour le journal, decision P1). Un
    parent absent sera cree en 0700 par ce compte : c'est son premier ancetre
    present qui est examine.
    """
    for ancetre in resolu.parents:
        try:
            etat = os.stat(ancetre)
        except FileNotFoundError, NotADirectoryError:
            continue
        except OSError as erreur:
            raise LancementRefuse(
                f"{argument} : parent illisible : {ancetre} ({_cause(erreur)})"
            ) from erreur
        if etat.st_uid not in (0, os.geteuid()) or etat.st_mode & ECRITURE_TIERCE:
            raise LancementRefuse(
                f"{argument} : parent modifiable par un autre compte que root ou "
                f"celui-ci : {ancetre} ; le donner a root ou a ce compte, sans "
                "ecriture pour le groupe ni les autres"
            )
        return


def _exiger_vrai_repertoire(chemin: Path) -> None:
    if _present(chemin) and (chemin.is_symlink() or not chemin.is_dir()):
        raise LancementRefuse(f"pas un repertoire reel : {chemin}")


def _exiger_sans_ecriture_tierce(repertoire: Path) -> None:
    """Refuse un repertoire ou le groupe ou les autres peuvent ecrire. Absent : accepte.

    Le proprietaire n'est pas verifie : un compte dedie `sophia` passe, en 0700 comme
    en 0755. Une lecture tierce passe ici, `_fermer_aux_tiers` la retire.
    """
    try:
        mode = os.lstat(repertoire).st_mode
    except FileNotFoundError, NotADirectoryError:
        return
    except OSError as erreur:
        raise LancementRefuse(f"illisible : {repertoire}") from erreur
    if mode & ECRITURE_TIERCE:
        raise LancementRefuse(
            f"inscriptible par le groupe ou les autres : {repertoire} ; le passer en "
            "0700, ou donner un repertoire reserve a Sophia"
        )


def _exiger_contenu_ferme(repertoire: Path, contenu: frozenset[str]) -> None:
    """Refuse tout nom hors de `contenu`. Le contenu de la boite d'entree n'est pas vu."""
    try:
        noms = sorted(os.listdir(repertoire))
    except FileNotFoundError, NotADirectoryError:
        return
    except OSError as erreur:
        raise LancementRefuse(f"illisible : {repertoire}") from erreur
    for nom in noms:
        if nom not in contenu:
            raise LancementRefuse(f"contenu non prevu : {repertoire / nom}")


def verifier_repertoire_execution(
    repertoire: Path, *, depot: Path, home: Path, contenu: frozenset[str]
) -> Path:
    """Rend `repertoire` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Refuse un repertoire qui est dans `depot` ou `home`, ou qui les contient, un
    marqueur sur lui ou un ancetre, un lien a la place de ce qu'on y genere, l'ecriture
    au groupe ou aux autres, et tout nom hors de `contenu` :
    `CONTENU_EXECUTION_SOPHIA` ou `CONTENU_EXECUTION_LECTEUR`.
    """
    resolu = _resoudre(repertoire)
    _exiger_disjoint(resolu, (_resoudre(depot), _resoudre(home)))
    _exiger_vrai_repertoire(resolu)
    _exiger_sans_ecriture_tierce(resolu)
    for marqueur in MARQUEURS_PROPRES:
        if _present(resolu / marqueur):
            raise LancementRefuse(f"marqueur interdit : {resolu / marqueur}")
    for ancetre in resolu.parents:
        for marqueur in MARQUEURS_ANCETRES:
            if _present(ancetre / marqueur):
                raise LancementRefuse(f"marqueur interdit : {ancetre / marqueur}")
    _exiger_vrai_repertoire(resolu / REPERTOIRE_PROFIL)
    # Hors de `contenu`, la boite est refusee par son nom : « contenu non prevu ».
    if BOITE_ENTREE in contenu:
        _exiger_vrai_repertoire(resolu / BOITE_ENTREE)
    _exiger_contenu_ferme(resolu, contenu)
    return resolu


def _exiger_prive(repertoire: Path) -> None:
    """Refuse `repertoire` s'il n'est pas un repertoire du compte, ferme aux tiers.

    Rien n'est corrige : ni `chmod`, ni `chown`. Le message nomme le repertoire, et
    la cause d'un echec d'ouverture (`strerror`, sans le `filename` de l'erreur).
    """
    try:
        descripteur = ouvrir_repertoire(repertoire)
    except OSError as erreur:
        raise LancementRefuse(
            f"pas un repertoire reel, ou illisible : {repertoire} ({_cause(erreur)})"
        ) from erreur
    try:
        exiger_repertoire_prive(descripteur, str(repertoire), LancementRefuse)
    finally:
        os.close(descripteur)


def verifier_repertoire_prive(repertoire: Path, *, interdits: Iterable[Path]) -> Path:
    """Rend `repertoire` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Pour le magasin et les sorties : ne recoupe aucun des `interdits`, deja resolus.
    Absent, il passe ici : `preparer_repertoire_prive` le cree. Present, il doit etre
    un vrai repertoire, au compte et ferme aux tiers (`_exiger_prive`). Son contenu
    n'est pas examine.
    """
    resolu = _resoudre(repertoire)
    _exiger_disjoint(resolu, interdits)
    _exiger_vrai_repertoire(resolu)
    if _present(resolu):
        _exiger_prive(resolu)
    return resolu


def preparer_repertoire_prive(repertoire: Path, *, argument: str) -> None:
    """Cree `repertoire` s'il manque, en 0700, puis l'exige prive. Sous le verrou.

    Un repertoire present n'est ni corrige ni vide ; rien n'y est lu ni ecrit. Une
    `OSError` de creation (ancetre qui est un fichier, parent non inscriptible,
    systeme en lecture seule ou plein, non-repertoire pose entre-temps) devient un
    refus qui nomme `argument` et `repertoire`.
    """
    try:
        _creer_prive(repertoire)
    except OSError as erreur:
        raise LancementRefuse(
            f"{argument} : creation impossible : {repertoire} ({_cause(erreur)})"
        ) from erreur
    _exiger_prive(repertoire)


def _repertoire_vide(chemin: Path) -> bool:
    """Faux pour un lien, un fichier ou un repertoire illisible : on ne sait pas."""
    if chemin.is_symlink():
        return False
    try:
        with os.scandir(chemin) as entrees:
            return next(entrees, None) is None
    except OSError:
        return False


def _lire_regulier(fichier: Path) -> str:
    """`lire_regulier` borne a `TAILLE_MAX_LUE`."""
    return lire_regulier(fichier, TAILLE_MAX_LUE)


def lire_valeurs_et_style(chemin: Path) -> str:
    """Section valeurs et style tiree de `chemin` ; vide s'il n'y a rien a ajouter
    (`agents.section_valeurs_et_style`).

    « Ecrit par la personne seule » est tenu par le deploiement (parent root,
    fichier au compte de la personne : docs/EXPLOITATION.md §3.4 et §3.12), pas par
    ce controle : il refuse seulement un parent ou un fichier a ce compte ou
    inscriptible par le groupe ou les autres ; tout autre proprietaire passe.

    Lu par le lanceur seul, avant tout verrou et toute ecriture (`main`). Tout est
    examine sur les descripteurs ouverts, dans cet ordre : `chemin` absolu ; son
    parent direct ouvert sans suivre de lien au dernier composant
    (`ouvrir_repertoire`), ni a ce compte ni inscriptible par le groupe ou les
    autres ; le fichier ouvert dans ce parent en `O_NOFOLLOW | O_NONBLOCK` (un lien
    est refuse ; un FIFO ne bloque pas, mesure citee par
    `lecture.lire_octets_regulier`), regulier, d'un autre compte que celui-ci, sans
    ecriture pour le groupe ni les autres, d'au plus `TAILLE_MAX_VALEURS_ET_STYLE`
    octets, lu jusqu'a la fin en mode bloquant (`O_NONBLOCK` retire une fois le
    fichier reconnu regulier : une lecture ne s'arrete pas sur EAGAIN au milieu du
    fichier) ; puis UTF-8 strict et la forme
    (`section_valeurs_et_style`). Les ancetres plus hauts que le parent et les ACL ne
    sont pas examines (comme `_exiger_parent_sur`, decision P1). Tout refus est un
    `LancementRefuse` qui dit quoi corriger, sans le contenu du fichier.
    """
    argument = "--valeurs-et-style"
    if not chemin.is_absolute():
        raise LancementRefuse(f"{argument} : chemin absolu attendu : {chemin}")
    try:
        parent = ouvrir_repertoire(chemin.parent)
    except OSError as erreur:
        raise LancementRefuse(
            f"{argument} : repertoire illisible ou lien : {chemin.parent} "
            f"({_cause(erreur)})"
        ) from erreur
    try:
        try:
            etat = os.fstat(parent)
        except OSError as erreur:
            raise LancementRefuse(
                f"{argument} : repertoire illisible : {chemin.parent} "
                f"({_cause(erreur)})"
            ) from erreur
        if etat.st_uid == os.geteuid() or etat.st_mode & ECRITURE_TIERCE:
            raise LancementRefuse(
                f"{argument} : repertoire modifiable par ce compte, le groupe ou les "
                f"autres : {chemin.parent} ; le donner a un autre compte (root au "
                "deploiement, docs/EXPLOITATION.md §3.4), sans ecriture pour le "
                "groupe ni les autres"
            )
        try:
            descripteur = os.open(
                chemin.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parent,
            )
        except FileNotFoundError as erreur:
            raise LancementRefuse(
                f"{argument} : absent : {chemin} ; le poser (docs/EXPLOITATION.md "
                "§3.12)"
            ) from erreur
        except PermissionError as erreur:
            raise LancementRefuse(
                f"{argument} : lecture refusee a ce compte : {chemin} "
                f"({_cause(erreur)}) ; le donner au groupe sophia en 0640 "
                "(docs/EXPLOITATION.md §3.12)"
            ) from erreur
        except OSError as erreur:
            raise LancementRefuse(
                f"{argument} : illisible ou lien : {chemin} ({_cause(erreur)})"
            ) from erreur
    finally:
        os.close(parent)
    try:
        etat = os.fstat(descripteur)
        if not stat.S_ISREG(etat.st_mode):
            raise LancementRefuse(f"{argument} : pas un fichier regulier : {chemin}")
        if etat.st_uid == os.geteuid():
            raise LancementRefuse(
                f"{argument} : fichier de ce compte, qui pourrait le reecrire : "
                f"{chemin} ; le donner a la personne (docs/EXPLOITATION.md §3.12)"
            )
        if etat.st_mode & ECRITURE_TIERCE:
            raise LancementRefuse(
                f"{argument} : inscriptible par le groupe ou les autres : {chemin} ; "
                "le passer en 0640"
            )
        os.set_blocking(descripteur, True)
        lu = bytearray()
        while len(lu) <= TAILLE_MAX_VALEURS_ET_STYLE:
            morceau = os.read(descripteur, TAILLE_MAX_VALEURS_ET_STYLE + 1 - len(lu))
            if not morceau:
                break
            lu += morceau
        contenu = bytes(lu)
    except OSError as erreur:
        raise LancementRefuse(
            f"{argument} : illisible : {chemin} ({_cause(erreur)})"
        ) from erreur
    finally:
        os.close(descripteur)
    if len(contenu) > TAILLE_MAX_VALEURS_ET_STYLE:
        raise LancementRefuse(
            f"{argument} : plus de {TAILLE_MAX_VALEURS_ET_STYLE} octets : {chemin} ; "
            "le raccourcir"
        )
    try:
        return section_valeurs_et_style(contenu.decode("utf-8"))
    except UnicodeDecodeError as erreur:
        raise LancementRefuse(
            f"{argument} : pas en UTF-8 valide : {chemin} ; l'enregistrer en UTF-8"
        ) from erreur
    except DefinitionInvalide as erreur:
        raise LancementRefuse(f"{argument} : {chemin} : {erreur}") from erreur


def _creer_prive(chemin: Path) -> None:
    """Cree `chemin` et ses parents manquants en 0700 ; l'existant reste tel quel.

    `mkdir(parents=True)` laisserait les parents sous umask. Niveau par niveau, sans
    recursion, un parent cree entre-temps par un autre (`FileExistsError`) est accepte
    s'il se resout en repertoire, lien suivi compris ; sinon l'erreur remonte. Chaque
    niveau est tente au plus deux fois, en montant puis en descendant.
    """
    manquants = []
    while not _creer_niveau(chemin):
        if chemin.parent == chemin:
            raise LancementRefuse(f"aucun parent existant : {chemin}")
        manquants.append(chemin)
        chemin = chemin.parent
    # Le parent existe : un ENOENT a la descente a deux causes, que rien ici ne
    # distingue : un systeme qui refuse la creation (mkdir sous /proc), ou un parent
    # retire entre-temps (course). Dans les deux cas : refus, sans reprise.
    for niveau in reversed(manquants):
        if not _creer_niveau(niveau):
            raise LancementRefuse(f"parent absent ou creation refusee : {niveau}")


def _creer_niveau(chemin: Path) -> bool:
    """Cree `chemin` en 0700 ; faux si le parent manque. Un repertoire present passe."""
    try:
        chemin.mkdir(mode=0o700)
    except FileExistsError:
        if not chemin.is_dir():
            raise
    except FileNotFoundError:
        return False
    return True


def _exiger_sans_mcp(fichier: Path) -> None:
    """Refuse un etat du moteur qui declare des serveurs MCP ou un `env`, ou illisible.

    Regarde le premier niveau et `projects.*` : une entree de projet porte elle aussi
    des serveurs (portee locale, texte d'aide du binaire 2.1.319, lu).

    Ceinture seulement. La garde du config dir est la frontiere OS : compte `sophia`
    dedie, 0700, aucun agent n'y ecrit ; qui y ecrit a deja le compte (decision du
    2026-11-08). Ce controle ne couvre donc pas les autres cles de .claude.json, que
    le moteur lit aussi (`remoteControlAtStartup`, `cachedGrowthBookFeatures`...,
    rapporte par la passe adverse 2, non verifie ici), ni `projects.*.env`, ni les
    autres fichiers que le moteur lit ou ecrit dans le config dir, ni une ecriture
    posterieure au controle, moteur compris. `env` est refuse parce qu'il defait
    `construire_environnement` (passe 2, non verifie ici) ; `env: {}`, valeur par
    defaut du moteur, passe.
    """
    etat = _lire_etat_moteur(fichier)
    if etat is not None:
        _exiger_etat_sans_mcp(etat, fichier)


def _lire_etat_moteur(fichier: Path) -> dict | None:
    """L'etat du moteur analyse, `None` s'il est absent ; refus s'il est illisible.

    Invalide ou autre chose qu'un objet JSON compte comme illisible.
    """
    if not _present(fichier):
        return None
    try:
        etat = json.loads(_lire_regulier(fichier))
    except (OSError, ValueError, RecursionError, MemoryError) as erreur:
        raise LancementRefuse(f"illisible ou invalide : {fichier}") from erreur
    if not isinstance(etat, dict):
        raise LancementRefuse(f"illisible ou invalide : {fichier}")
    return etat


def _exiger_etat_sans_mcp(etat: dict, fichier: Path) -> None:
    """Les verdicts de `_exiger_sans_mcp` sur `etat`, deja lu depuis `fichier`."""
    env = etat.get("env", {})
    if not isinstance(env, dict) or env:
        raise LancementRefuse(
            f"variables d'environnement declarees : {fichier} ; seul `env: {{}}` "
            "est accepte"
        )
    projets = etat.get("projects", {})
    if not isinstance(projets, dict) or not all(
        isinstance(projet, dict) for projet in projets.values()
    ):
        raise LancementRefuse(f"illisible ou invalide : {fichier}")
    if etat.get("mcpServers") or any(
        projet.get("mcpServers") for projet in projets.values()
    ):
        raise LancementRefuse(f"serveurs MCP declares : {fichier}")


def _exiger_sans_etat_historique(fichier: Path) -> None:
    """Refuse `fichier` present, de tout type, meme vide : voir `ETAT_HISTORIQUE`."""
    try:
        os.lstat(fichier)
    except FileNotFoundError, NotADirectoryError:
        return
    except OSError as erreur:
        raise LancementRefuse(f"illisible : {fichier}") from erreur
    raise LancementRefuse(
        f"etat historique du moteur : {fichier} ; donner un config dir dedie a Sophia"
    )


def verifier_confiance_dossier(config: Path, *, execution: Path) -> None:
    """Refuse la session interactive si `execution` n'a pas la confiance du dossier.

    `config` et `execution` sont deja resolus. Accepte si, dans
    `<config>/.claude.json`, `projects[k].hasTrustDialogAccepted` vaut le booleen
    JSON `true` (`is True`, pas la verite JS) pour `k` le texte de `execution` ou
    de l'un de ses ancetres jusqu'a `/` (decision de la personne du 2026-11-10,
    D13). Une entree non `true` sur `execution` n'empeche pas un ancetre `true` de
    valoir. C'est la regle du moteur : `jD()` teste l'entree du repertoire courant
    puis `Wy()`/`jy()` remontent par `..` jusqu'a `/`, la cle etant
    `path.normalize(resolve(cwd))` [lu dans le binaire 2.1.321 par la passe
    adverse 1 de SL4a2, registre du lot ; non mesure]. Sinon (fichier absent, ou
    rien de `true` sur la chaine) refuse en nommant ce qui a ete trouve pour
    `execution` et le geste qui pose le drapeau ; si `execution` ou `config` manque
    ou n'est pas utilisable par le compte, le refus renvoie d'abord aux gestes root
    (D15, `_refus_confiance`). N'ecrit rien et ne repare rien : le moteur pose le
    drapeau quand on accepte son dialogue.

    Propre a la session interactive : en `-p`, les crochets tournent sans confiance
    et `-p` n'ecrit pas d'entree `projects` (mesure le 2026-11-09, M7, DOMAINE.md),
    d'ou une etape hors de `verifier_config_dir` et de `_verifier_chemins`, que le
    lancement `-p` du Lecteur reprendra. Ceinture seulement : qu'en interactif les
    crochets ne tournent pas sans confiance est documente, non mesure (M7).

    `.claude.json` n'est lu qu'apres la garde de `ETAT_HISTORIQUE`, une seule fois
    dans cette etape : les verdicts de `_exiger_sans_mcp` et celui-ci portent sur la
    meme lecture (`verifier_config_dir` relit le fichier au tronc commun). Le
    fichier peut changer apres ce controle, moteur compris (meme reserve que
    `_exiger_sans_mcp`).
    """
    _exiger_sans_etat_historique(config / ETAT_HISTORIQUE)
    fichier = config / ETAT_UTILISATEUR
    etat = _lire_etat_moteur(fichier)
    if etat is None:
        raise LancementRefuse(
            _refus_confiance(config, execution, fichier, "fichier absent")
        )
    _exiger_etat_sans_mcp(etat, fichier)
    # `_exiger_etat_sans_mcp` a refuse un `projects` qui ne serait pas un objet
    # d'objets.
    projets = etat.get("projects", {})
    chaine = (PurePosixPath(execution), *PurePosixPath(execution).parents)
    if any(
        projets.get(str(repertoire), {}).get("hasTrustDialogAccepted") is True
        for repertoire in chaine
    ):
        return
    projet = projets.get(str(execution))
    if projet is None:
        trouve = "aucune entree pour ce repertoire"
    elif "hasTrustDialogAccepted" not in projet:
        trouve = "cle absente"
    else:
        trouve = f"valeur {_apercu_json(projet['hasTrustDialogAccepted'])}"
    raise LancementRefuse(_refus_confiance(config, execution, fichier, trouve))


def _refus_confiance(config: Path, execution: Path, fichier: Path, trouve: str) -> str:
    """Le message de refus de `verifier_confiance_dossier`, geste et verification.

    Si `execution` ou `config` manque, ou n'est pas un repertoire au compte courant
    et inscriptible par lui, l'installation est incomplete. Config, ou run absent : le
    geste (a) ne pourrait pas poser le drapeau (`env -C` echoue sur un repertoire
    absent ; sous `/srv/sophia` root 0755, le compte ne peut pas creer `config`, donc
    `.claude.json` non plus). Run present mais non inscriptible ou pas au compte : le
    lanceur ne pourrait ensuite ni prendre son verrou (`.sophia-verrou`) ni ecrire le
    profil (passes adverses 1 a 3 de SL4a2, registre du lot). Le message nomme alors les
    chemins et leur cause et renvoie aux gestes root d'EXPLOITATION.md §3, puis au
    geste §3.8 (a), sans calculer de commande de creation (decision de la personne
    du 2026-11-10, D15). Les sondes ne font que `stat` et `access`.

    Sinon, le geste (decision de la personne du 2026-11-10, D11) lance `claude` a la
    main, sans le lanceur : celui-ci refuserait avant que le dialogue ne s'affiche.
    Le repertoire d'execution est au compte en 0700 (EXPLOITATION.md §3) : `cd` se
    fait sous le compte (`env -C`) ; `-i` donne le `PATH` ou se trouve `claude`
    (EXPLOITATION.md §2.5).
    """
    manques = [
        f"{shlex.quote(str(chemin))} {cause}"
        for chemin in (execution, config)
        if (cause := _cause_installation(chemin)) is not None
    ]
    debut = (
        f"confiance du dossier non acceptee pour {execution} dans {fichier} : {trouve}"
    )
    if manques:
        return (
            f"{debut} ; installation incomplete : {' ; '.join(manques)} ; faire "
            "d'abord les gestes root de docs/EXPLOITATION.md §3 (en-tete : "
            "repertoire d'execution et config dir au compte en 0700), puis le geste "
            "§3.8 (a)"
        )
    compte = shlex.quote(_nom_compte())
    filtre = f".projects[{json.dumps(str(execution), ensure_ascii=False)}]"
    filtre += ".hasTrustDialogAccepted"
    return (
        f"{debut} ; geste, une fois, par ssh : `sudo -u {compte} -i env -C "
        f"{shlex.quote(str(execution))} DISABLE_AUTOUPDATER=1 "
        f"CLAUDE_CONFIG_DIR={shlex.quote(str(config))} claude`, accepter le "
        "dialogue de confiance, quitter aussitot (/exit) ; verifier : "
        f"`sudo -u {compte} jq {shlex.quote(filtre)} "
        f"{shlex.quote(str(fichier))}` (attendu : true)"
    )


def _cause_installation(chemin: Path) -> str | None:
    """Ce qui empeche le compte courant de se servir du repertoire `chemin`, ou None.

    N'ecrit rien et ne leve pas : une `OSError` de `stat` autre qu'une absence rend
    « illisible ».
    """
    try:
        etat = os.stat(chemin)
    except FileNotFoundError, NotADirectoryError:
        return "absent"
    except OSError:
        return "illisible"
    if not stat.S_ISDIR(etat.st_mode):
        return "pas un repertoire"
    if etat.st_uid != os.geteuid():
        return "pas au compte courant"
    if not os.access(chemin, os.W_OK | os.X_OK, effective_ids=True):
        return "non inscriptible par le compte courant"
    return None


def _nom_compte() -> str:
    """Le nom du compte courant pour `sudo -u`, ou `#<uid>` s'il manque a la base."""
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return f"#{os.getuid()}"


def _apercu_json(valeur: object) -> str:
    """`valeur` en JSON court pour un message : ni objet ni tableau deroules."""
    if isinstance(valeur, dict):
        return "objet"
    if isinstance(valeur, list):
        return "tableau"
    texte = json.dumps(valeur, ensure_ascii=True)
    return texte if len(texte) <= 60 else f"{texte[:57]}..."


def _regulier_prive(etat: os.stat_result) -> bool:
    """Un fichier tel que `mkstemp` le cree : regulier, au compte, 0600, un seul nom."""
    return (
        stat.S_ISREG(etat.st_mode)
        and etat.st_uid == os.geteuid()
        and stat.S_IMODE(etat.st_mode) == 0o600
        and etat.st_nlink == 1
    )


def _lire_settings(fichier: Path) -> bytes | None:
    """Les octets du settings.json `fichier`, au plus `TAILLE_MAX_ECARTE`, sans les
    decoder ; `None` s'il est absent. N'ecrit rien.

    `LancementRefuse` si ce n'est pas un fichier ordinaire du compte : lien symbolique
    (jamais suivi), autre type, autre proprietaire, ou illisible par le compte. Mode et
    nombre de noms ne comptent pas : la remise pose un fichier neuf, en 0600, et ne
    touche ni aux droits ni au contenu de l'ancien."""
    illisible = (
        f"reglages illisibles : {fichier} ; donner un config dir dedie a Sophia, ou "
        "deplacer ce fichier s'il ne sert a aucun compte (le lancement le recree)"
    )
    try:
        descripteur = os.open(
            fichier, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        )
    except FileNotFoundError:
        return None
    except OSError as erreur:
        if erreur.errno == errno.ELOOP:
            raise LancementRefuse(f"lien symbolique : {fichier}") from erreur
        raise LancementRefuse(illisible) from erreur
    try:
        etat = os.fstat(descripteur)
        if not stat.S_ISREG(etat.st_mode):
            raise LancementRefuse(illisible)
        if etat.st_uid != os.geteuid():
            raise LancementRefuse(f"reglages d'un autre compte : {fichier}")
        with open(descripteur, "rb", closefd=False) as entree:
            return entree.read(TAILLE_MAX_ECARTE)
    except (OSError, MemoryError) as erreur:
        raise LancementRefuse(illisible) from erreur
    finally:
        os.close(descripteur)


def verifier_config_dir(
    config_dir: Path, *, execution: Path, lecteur: Path, depot: Path
) -> Path:
    """Rend `config_dir` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Il porte les transcriptions et les identifiants : il ne recoupe ni `execution` ni
    `lecteur`, les repertoires d'execution des deux sessions, deja resolus, ni `depot`.
    Il ne porte rien qui ajouterait du contexte, des capacites ou des serveurs MCP au
    profil, et le groupe et les autres n'y ecrivent pas. Un settings.json qui n'est pas
    un fichier ordinaire du compte est refuse (`_lire_settings`) ; son contenu n'est pas
    juge ici : different du profil, il est remis avant tout lancement du moteur, l'ancien
    garde a cote (`ecrire_profil`, `remettre_settings` ; decision de la personne du
    2026-12-23). Etre sous le home n'est ni exige ni refuse.
    """
    resolu = _resoudre(config_dir)
    _exiger_disjoint(resolu, (execution, lecteur, _resoudre(depot)))
    _exiger_vrai_repertoire(resolu)
    _exiger_sans_ecriture_tierce(resolu)
    if _present(resolu / CONTEXTE_INTERDIT):
        raise LancementRefuse(f"contexte interdit : {resolu / CONTEXTE_INTERDIT}")
    # plugins/ n'est pas controle : attend la mesure M2.
    for nom in EXTENSIONS_INTERDITES:
        if _present(resolu / nom) and not _repertoire_vide(resolu / nom):
            raise LancementRefuse(f"extensions interdites : {resolu / nom}")
    _exiger_sans_mcp(resolu / ETAT_UTILISATEUR)
    _exiger_sans_etat_historique(resolu / ETAT_HISTORIQUE)
    _lire_settings(resolu / SETTINGS_UTILISATEUR)
    return resolu


def verifier_journal(
    journal: Path,
    *,
    execution: Path,
    lecteur: Path,
    config: Path,
    depot: Path,
    home: Path,
) -> Path:
    """Rend `journal` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Le repertoire du journal ne recoupe ni `execution` ni `lecteur`, les repertoires
    d'execution des deux sessions, ni `config`, ni `depot`, ni `home`. `execution`,
    `lecteur` et `config` sont deja resolus. Absent, il passe ici : `preparer_journal`
    le refuse.
    """
    resolu = _resoudre(journal)
    _exiger_disjoint(
        resolu, (execution, lecteur, config, _resoudre(depot), _resoudre(home))
    )
    _exiger_vrai_repertoire(resolu)
    _exiger_sans_ecriture_tierce(resolu)
    return resolu


def lire_attributs_fs(fichier: Path) -> int:
    """Drapeaux `FS_*_FL` de `fichier`, sans lien suivi (`journal.lire_attributs_fd`).

    Le descripteur est ouvert en `O_NOFOLLOW | O_NONBLOCK` (un FIFO ne bloque pas) et
    doit etre un fichier regulier. `OSError` si l'ouverture ou l'ioctl echoue.
    """
    descripteur = os.open(fichier, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise OSError(f"pas un fichier regulier : {fichier}")
        return lire_attributs_fd(descripteur)
    finally:
        os.close(descripteur)


def modifiable_par_le_compte(repertoire: Path) -> bool:
    """Vrai si ce compte peut ecrire dans `repertoire`, ou se le rendre inscriptible.

    Inscriptible pour le compte effectif (`os.access`), ou a lui : son proprietaire
    peut toujours le `chmod` (chmod(2)). Ou inscriptible par le groupe ou les autres.
    Suit les liens : `repertoire` est resolu. `OSError` s'il ne se lit pas.
    """
    etat = os.stat(repertoire)
    return (
        etat.st_uid == os.geteuid()
        or bool(etat.st_mode & ECRITURE_TIERCE)
        or os.access(repertoire, os.W_OK, effective_ids=True)
    )


def exiger_journal_protege(
    journal: Path,
    *,
    lire_attributs: Callable[[Path], int] = lire_attributs_fs,
    parent_modifiable: Callable[[Path], bool] = modifiable_par_le_compte,
) -> None:
    """Exige le fichier du journal avec l'attribut append-only, et un parent sur.

    Verifie deux choses, et seulement elles : la presence de l'attribut, et que le
    parent de `journal` n'est pas modifiable par le compte. Ni mode, ni proprietaire,
    ni nombre de liens. Alerte precoce : ce qui fait foi est la verification de
    `journal.ecrire`. (a) `journal/journal.jsonl` doit exister et porter l'attribut
    append-only. Le journal le relit a chaque ecriture, sur le descripteur ouvert, et
    refuse sans lui : le lanceur le dit avant la session plutot que de laisser chaque
    appel echouer. Une erreur de lecture de l'attribut est un refus. Le lanceur ne cree
    pas le fichier : le geste est celui de root (`docs/EXPLOITATION.md`). (b) Le parent
    de `journal` ne doit pas etre modifiable par ce compte (`parent_modifiable`) : sinon
    il y deplacerait le repertoire du journal. Sur un systeme de fichiers ordinaire, un
    journal mis a la place n'a pas l'attribut et chaque ecriture le refuse : un deni de
    service, pas une falsification. Face a du code execute sous le compte (ex. un
    systeme de fichiers FUSE qui repond l'attribut), ce n'est plus vrai : hors
    frontiere, voir la docstring de `sophia.journal`. Les ancetres au-dessus du
    parent ne sont pas examines (decision de la personne sur P1, registre V0-2a) : le
    meme deplacement par eux n'est vu qu'a l'ecriture. Rien ici n'empeche ce compte
    d'ajouter au vrai journal des lignes forgees et bien chainees (residu accepte,
    docstring de `sophia.journal`).
    `journal` est resolu ; les deux lecteurs se remplacent pour les bancs.
    """
    fichier = journal / FICHIER_JOURNAL
    try:
        attributs = lire_attributs(fichier)
    except FileNotFoundError as erreur:
        raise LancementRefuse(
            f"journal absent : {fichier} ; root doit le creer en ajout seul "
            f"(touch, chown au compte de Sophia, chmod 600, chattr +a) : le lanceur "
            "ne le cree pas"
        ) from erreur
    except OSError as erreur:
        raise LancementRefuse(
            f"attributs illisibles : {fichier} ; il faut un fichier regulier, sur un "
            "systeme de fichiers qui porte l'attribut append-only, que root cree en "
            "ajout seul (touch, chown au compte de Sophia, chmod 600, chattr +a)"
        ) from erreur
    if not attributs & FS_APPEND_FL:
        raise LancementRefuse(
            f"journal sans l'attribut append-only : {fichier} ; root doit poser "
            "chattr +a"
        )
    parent = journal.parent
    try:
        modifiable = parent_modifiable(parent)
    except OSError as erreur:
        raise LancementRefuse(f"illisible : {parent}") from erreur
    if modifiable:
        raise LancementRefuse(
            f"le parent du journal est a ce compte, ou inscriptible par lui, le "
            f"groupe ou les autres : {parent} ; le repertoire du journal s'y "
            "deplacerait. Le donner a root, en 0755 ou moins"
        )


def preparer_journal(journal: Path) -> None:
    """Exige le repertoire du journal, a ce compte, et le ferme aux tiers. Ne cree rien.

    Le crochet refuse tout appel si le repertoire du journal n'est pas a lui et
    ferme aux tiers (`journal._ouvrir`) : le lanceur le dit avant le moteur plutot
    que de laisser chaque appel echouer. Absent, il est refuse : son fichier ne
    s'ecrit qu'en ajout seul, pose par root, qui pose donc aussi le repertoire.
    """
    _exiger_journal_present(journal)
    _exiger_vrai_repertoire(journal)
    _fermer_aux_tiers(journal)
    if os.lstat(journal).st_uid != os.geteuid():
        raise LancementRefuse(f"journal d'un autre compte : {journal}")


def _exiger_journal_present(journal: Path) -> None:
    if not _present(journal):
        raise LancementRefuse(
            f"repertoire du journal absent : {journal} ; root doit le creer, au "
            "compte de Sophia en 0700, avec son journal.jsonl en ajout seul : le "
            "lanceur ne le cree pas"
        )


def verifier_version_moteur(texte: str) -> tuple[int, int, int]:
    """Version lue dans `texte`, sortie de `<moteur> --version`, ou `LancementRefuse`.

    Fonction pure. Forme attendue : `X.Y.Z`, suivi ou non d'un blanc et d'un texte
    (« 2.1.319 (Claude Code) », mesure le 2026-11-08). Refuse une version
    autre que `VERSION_MOTEUR_ATTENDUE` (superieure comprise), ou illisible.
    """
    trouve = _VERSION.fullmatch(texte.strip()) if type(texte) is str else None
    if trouve is None:
        raise LancementRefuse("version du moteur illisible")
    version = (int(trouve[1]), int(trouve[2]), int(trouve[3]))
    if version != VERSION_MOTEUR_ATTENDUE:
        attendue = ".".join(map(str, VERSION_MOTEUR_ATTENDUE))
        raise LancementRefuse(
            f"version du moteur non attendue : {'.'.join(map(str, version))}, "
            f"attendue {attendue}"
        )
    return version


class _Echeance(Exception):
    """L'echeance de `_lire_jusqu_a_la_fin` est passee avant la fin du flux."""


class _Depassement(Exception):
    """Le flux de `_lire_jusqu_a_la_fin` a donne plus que son maximum."""


def _lire_jusqu_a_la_fin(descripteur: int, maximum: int, echeance: float) -> bytes:
    """Ce que `descripteur` donne jusqu'a sa fin, au plus `maximum` octets.

    `_Echeance` passe `echeance` (`time.monotonic`), `_Depassement` au-dela de
    `maximum` : jamais plus de `maximum + 1` octets demandes. Seul usage :
    `lire_version_moteur`, par `_lire_borne`, qui ne distingue pas les deux."""
    lu = bytearray()
    with selectors.DefaultSelector() as selecteur:
        selecteur.register(descripteur, selectors.EVENT_READ)
        while True:
            reste = echeance - time.monotonic()
            if reste <= 0 or not selecteur.select(reste):
                raise _Echeance
            morceau = os.read(descripteur, maximum + 1 - len(lu))
            if not morceau:
                return bytes(lu)
            lu += morceau
            if len(lu) > maximum:
                raise _Depassement


def _lire_borne(descripteur: int, maximum: int, echeance: float) -> bytes | None:
    """`_lire_jusqu_a_la_fin`, `None` au-dela de `maximum` octets ou passe
    `echeance`, sans dire lequel."""
    try:
        return _lire_jusqu_a_la_fin(descripteur, maximum, echeance)
    except _Echeance, _Depassement:
        return None


def lire_version_moteur(
    moteur: str, environnement: Mapping[str, str], repertoire: Path
) -> str:
    """La sortie de `<moteur> --version`, lance comme le sera la session.

    Meme environnement (donc meme `CLAUDE_CONFIG_DIR`), meme repertoire courant,
    stdin et stderr sur `os.devnull`. `LancementRefuse` si le moteur ne se lance pas,
    ne rend pas 0, ecrit plus de `SORTIE_VERSION_MAX` octets, autre chose que de
    l'ASCII, ou ne finit pas en `DELAI_VERSION_S` : il est alors tue. Ce que
    `--version` ecrit dans le config dir n'est pas connu (non mesure).

    `LancementRefuse` aussi, sans lancer, si l'appelant ignore SIGCHLD : le noyau
    recolterait le moteur seul et `wait` rendrait 0 quel que soit son code (mesure
    le 2026-11-10, Python 3.14.7 : `exit 1` rendu 0 sous SIG_IGN).
    """
    if signal.getsignal(signal.SIGCHLD) is signal.SIG_IGN:
        raise LancementRefuse("SIGCHLD ignore : code du moteur perdu")
    echeance = time.monotonic() + DELAI_VERSION_S
    try:
        processus = subprocess.Popen(
            [moteur, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=repertoire,
            env=dict(environnement),
        )
    except (OSError, ValueError, subprocess.SubprocessError) as erreur:
        raise LancementRefuse(f"moteur non lance ({type(erreur).__name__})") from None
    with processus:
        try:
            sortie = _lire_borne(
                processus.stdout.fileno(), SORTIE_VERSION_MAX, echeance
            )
            code = (
                None
                if sortie is None
                else processus.wait(max(0.0, echeance - time.monotonic()))
            )
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if processus.poll() is None:
                processus.kill()
    if sortie is None or code is None:
        raise LancementRefuse("version du moteur : sortie trop longue ou delai depasse")
    if code != 0:
        raise LancementRefuse(f"version du moteur : code {code}")
    try:
        return sortie.decode("ascii")
    except UnicodeDecodeError:
        raise LancementRefuse("version du moteur illisible") from None


def commande_crochet() -> tuple[str, ...]:
    """La commande du crochet : cet interpreteur, sans resoudre son lien.

    Un venv tient a son chemin : `.venv/bin/python` resolu en /usr/bin/python3.14
    ne trouve plus le paquet (mesure le 2026-11-08). `-I` : ni variables PYTHON*,
    ni site utilisateur, ni repertoire courant dans le chemin d'import ; le moteur
    lance le crochet depuis le repertoire d'execution de sa session (non verifie
    ici), qui peut porter ce que le contenu ferme n'a pas encore vu : un paquet
    `sophia/` pose la entre deux lancements. Sous `-I -m`, un paquet du repertoire
    courant n'est pas importe (mesure le 2026-11-08).
    """
    # Aucun refus ne cite le chemin : il peut porter des octets que stderr ne
    # rendrait pas tels quels (comme `construire_commande` pour le PATH).
    if not sys.executable:
        raise LancementRefuse("interpreteur : introuvable")
    if not os.path.isabs(sys.executable):
        raise LancementRefuse("interpreteur : chemin absolu attendu")
    # `command` du hook : meme refus que `_exiger_sans_dollar`, sans la valeur.
    if "$" in sys.executable:
        raise LancementRefuse("interpreteur : `$` interdit dans le chemin")
    _exiger_utf8("interpreteur", sys.executable, DetailEncodage.INTERPRETEUR)
    return (sys.executable, "-I", "-m", MODULE_CROCHET)


def construire_environnement(
    base: Mapping[str, str], config_dir: Path
) -> dict[str, str]:
    """Liste blanche de `base`, puis ce que le lanceur impose. Le reste disparait."""
    conserve = {
        nom: valeur
        for nom, valeur in base.items()
        if nom in ENVIRONNEMENT_CONSERVE or nom.startswith(PREFIXE_CONSERVE)
    }
    return {**conserve, **ENVIRONNEMENT_IMPOSE, "CLAUDE_CONFIG_DIR": str(config_dir)}


def construire_commande(
    environnement: Mapping[str, str], *, remote_control: bool = False
) -> tuple[str, ...]:
    """Le moteur en chemin absolu et resolu, trouve par le PATH de `environnement`.

    N'ecrit rien. Le chemin rendu est celui de `os.path.realpath` (liens suivis,
    installeur natif : `~/.local/bin/claude` -> `versions/X`) : `--version` et `exec`
    visent ainsi le meme fichier, un lien qui bascule entre les deux ne change rien
    (repro faux moteur de la passe adverse 1, registre ; `argv[0]` devient le nom
    du fichier versionne, effet sur le moteur non mesure).

    Resolu ici, avant le changement de repertoire d'`executer`, et sans aucune
    entree relative : `execvpe` essaierait une entree vide dans le repertoire
    courant (mesure le 2026-11-07, PATH ":/nonexistent"), soit le repertoire
    d'execution. Une entree absolue inscriptible par un tiers n'est pas detectee.

    Aucun argument transmis, sauf `OPTION_REMOTE_CONTROL` si `remote_control` : une
    option pourrait defaire les reglages rendus. Le moteur la declare
    `--remote-control [name]` et prend pour nom l'argument qui suit (mesure le
    2026-12-23 sur 2.1.322, hors VM : `--remote-control mcp --help` rend l'aide
    generale, pas celle de `mcp`) : elle reste en dernier, et aucun nom n'est transmis.

    Les refus ne citent pas le PATH : il vient de l'environnement de l'appelant et
    peut porter des octets que stderr ne rendrait pas tels quels.
    """
    chemin = environnement.get("PATH", "")
    if not all(os.path.isabs(entree) for entree in chemin.split(os.pathsep)):
        raise LancementRefuse("PATH absent ou a entree relative")
    moteur = shutil.which(MOTEUR, path=chemin)
    if moteur is None:
        raise LancementRefuse(f"{MOTEUR} introuvable dans le PATH")
    options = (OPTION_REMOTE_CONTROL,) if remote_control else ()
    return (os.path.realpath(moteur), *options)


class VerrouTenu(LancementRefuse):
    """Le verrou est tenu par une autre description de fichier jusqu'a l'echeance de
    `prendre_verrou`."""


def _exiger_attente(attente: float) -> float:
    """`attente` en secondes, nombre fini et positif ou nul ; sinon `TypeError` ou
    `ValueError`."""
    if type(attente) not in (int, float):
        raise TypeError("attente : nombre de secondes attendu")
    try:
        fini = math.isfinite(attente)
    except OverflowError:  # un `int` hors de `float` ; leve par `isfinite` (mesure).
        fini = False
    if not fini or attente < 0:
        raise ValueError("attente : nombre fini, positif ou nul, attendu")
    return float(attente)


def _verrouiller(
    descripteur: int,
    chemin: Path,
    attente: float,
    horloge: Callable[[], float],
    sommeil: Callable[[float], object],
) -> None:
    tenu = _attendre_flock(descripteur, attente, horloge, sommeil)
    if tenu is not None:
        raise VerrouTenu(
            f"une session tient deja {chemin.parent} : attendre sa fin, ou "
            "donner un autre repertoire d'execution"
        ) from tenu
    etat = os.fstat(descripteur)
    if not stat.S_ISREG(etat.st_mode) or etat.st_size != 0:
        raise LancementRefuse(f"verrou qui n'est pas un fichier vide : {chemin}")


def prendre_verrou(
    execution: Path,
    *,
    attente: float = 0.0,
    horloge: Callable[[], float] = time.monotonic,
    sommeil: Callable[[float], object] = time.sleep,
) -> int:
    """Prend le verrou d'une session sur `execution` et rend son descripteur.

    Sert aux deux repertoires d'execution, celui de Sophia et celui du Lecteur. Cree
    `execution` s'il manque, en 0700 : le verrou y vit, il ne peut pas preceder cela.
    Le fichier reste vide : la session qui y tourne n'y trouve que son nom. Le verrou
    tient tant qu'un descripteur issu de cette ouverture reste ouvert, `os.close` le
    libere.
    Refuse aussi une seconde prise dans le meme processus (mesure le 2026-11-07).

    `attente` : secondes pendant lesquelles un verrou tenu est reessaye, sur le meme
    descripteur, par `flock` non bloquant toutes les `PAS_VERROU_S` au plus ; `0`,
    une seule tentative, aucun sommeil. L'echeance est `horloge()` + `attente`, lue
    une fois ; une derniere tentative a lieu a l'echeance, puis `VerrouTenu`. Seul
    `BlockingIOError` est reessaye : toute autre erreur de `flock` remonte sans
    attendre. `attente` non numerique, non finie ou negative : `TypeError` ou
    `ValueError`, avant toute creation ou ouverture. Le sommeil a lieu dans le fil
    appelant, sans gestionnaire de signal ; une exception qu'il leve
    (`KeyboardInterrupt`) remonte, descripteur ferme.
    """
    attente = _exiger_attente(attente)
    _creer_prive(execution)
    chemin = execution / FICHIER_VERROU
    drapeaux = os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        descripteur = os.open(chemin, drapeaux, 0o600)
    except OSError as erreur:
        raise LancementRefuse(f"verrou inutilisable : {chemin}") from erreur
    try:
        _verrouiller(descripteur, chemin, attente, horloge, sommeil)
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


def _attendre_flock(
    descripteur: int,
    attente: float,
    horloge: Callable[[], float],
    sommeil: Callable[[float], object],
) -> BlockingIOError | None:
    """`flock(LOCK_EX | LOCK_NB)` sur `descripteur`, reessaye tant que le verrou est
    tenu et que l'attente dure ; `None` une fois pris, sinon le dernier
    `BlockingIOError`. Toute autre erreur de `flock` remonte sans attendre."""
    echeance = horloge() + attente
    dormi = 0.0
    while True:
        try:
            fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as erreur:
            maintenant = horloge()
            # `dormi` borne l'attente meme si `horloge` recule : la somme des
            # sommeils demandes ne depasse jamais `attente`.
            if maintenant >= echeance or dormi >= attente:
                return erreur
            pas = min(PAS_VERROU_S, echeance - maintenant, attente - dormi)
            sommeil(pas)
            dormi += pas
            continue
        return None


def verrouiller_config_dir(
    config_dir: Path,
    *,
    attente: float = ATTENTE_CONFIG_S,
    horloge: Callable[[], float] = time.monotonic,
    sommeil: Callable[[float], object] = time.sleep,
) -> int:
    """Prend le verrou exclusif de `config_dir` et rend son descripteur ; `os.close`
    le libere.

    Distinct du verrou d'execution : deux lancements a repertoires d'execution
    distincts peuvent partager un config dir, et le balayage de l'un retirerait le
    temporaire en vol de l'autre (registre `sophia-balayage-settings`, contrat 1).
    L'objet verrouille est le repertoire lui-meme, ouvert par `ouvrir_repertoire`
    (`O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`) : aucun fichier n'entre dans
    le config dir. `flock` sur ce descripteur exclut une seconde ouverture du meme
    repertoire, et survit a `os.scandir` sur lui (mesure le 2026-11-22, Python
    3.14.10, systeme de fichiers de `/tmp` ; celui de `/srv/sophia` non mesure). La
    mort du porteur le libere, ses descripteurs fermes (flock(2), documente).

    `attente` : comme `prendre_verrou` (pas `PAS_VERROU_S`, echeance lue une fois,
    `0` pour un seul essai), validee avant toute ouverture (`TypeError`,
    `ValueError`). Verrou encore tenu a l'echeance : `VerrouTenu`. Ouverture ou
    `flock` en echec pour une autre cause : `LancementRefuse`. Une autre exception
    (`KeyboardInterrupt` pendant le sommeil) traverse, descripteur ferme.

    L'ouverture est dans le `try` qui ferme : une interruption entre elle et
    l'attente ne laisse pas de descripteur ouvert. Reste ouverte, sans masque de
    signal (contrat 6), celle qui tombe entre l'`os.open` de `ouvrir_repertoire` et
    l'affectation de son resultat.
    """
    attente = _exiger_attente(attente)
    descripteur: int | None = None
    try:
        try:
            descripteur = ouvrir_repertoire(config_dir)
            tenu = _attendre_flock(descripteur, attente, horloge, sommeil)
        except OSError as erreur:
            raise LancementRefuse(
                f"verrou du config dir inutilisable : {config_dir} ({_cause(erreur)})"
            ) from erreur
        if tenu is not None:
            raise VerrouTenu(
                f"verrou du config dir tenu : {config_dir} : un autre lancement y "
                "ecrit, reessayer"
            ) from tenu
    except BaseException as erreur:
        if descripteur is not None:
            _fermer_sans_masquer(descripteur, erreur)
        raise
    return descripteur


def verrouiller_journal(journal: Path) -> int:
    """Prend, sans attendre, le verrou exclusif du repertoire `journal` et rend son
    descripteur ; `os.close` le libere.

    Une seule Sophia par journal : deux sessions ouvertes sur le meme melangeraient
    leurs epoques (`journal.sessions_sous_memoire`), et les textes d'une session
    `--sans-memoire` pourraient etre rendus a une autre (registre
    `sophia-memoire-auto`, S1). Le verrou d'execution ne l'exclut pas : deux
    repertoires d'execution peuvent nommer un seul journal.

    L'objet verrouille est le repertoire, ouvert par `ouvrir_repertoire` : aucun fichier
    n'y entre. Ce n'est pas le verrou des ecritures, pose sur `journal.jsonl`
    (`journal.ecrire`) : les crochets, `sophia-resumer`, `sophia-oublier` et le Lecteur
    ne prennent pas celui-ci et ecrivent pendant qu'il est tenu.

    Tenu : `VerrouTenu`. Repertoire absent : le refus de `preparer_journal`. Ouverture ou
    `flock` en echec pour une autre cause : `LancementRefuse`.
    """
    _exiger_journal_present(journal)
    descripteur: int | None = None
    try:
        try:
            descripteur = ouvrir_repertoire(journal)
            fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as erreur:
            raise VerrouTenu(
                f"une autre Sophia utilise deja ce journal : {journal} : attendre sa "
                "fin, ou donner un autre journal"
            ) from erreur
        except OSError as erreur:
            raise LancementRefuse(
                f"verrou du journal inutilisable : {journal} ({_cause(erreur)})"
            ) from erreur
    except BaseException as erreur:
        if descripteur is not None:
            _fermer_sans_masquer(descripteur, erreur)
        raise
    return descripteur


@dataclass(frozen=True)
class Balayage:
    """Bilan de `balayer_settings_orphelins`. `retires` compte les temporaires
    retires. `echecs` compte la liste du repertoire et chaque temporaire en echec
    pour une autre cause que `ENOENT` ; `premier_errno` est l'errno du premier,
    `None` sans echec. `liste_en_echec` : la liste du
    repertoire a echoue, qui compte pour un echec, et aucun nom n'a ete examine."""

    retires: int
    echecs: int
    premier_errno: int | None
    liste_en_echec: bool = False


def balayer_settings_orphelins(repertoire: int) -> Balayage:
    """Retire de `repertoire` (descripteur, sous le verrou du config dir) les
    temporaires laisses par un `_ecrire_settings` interrompu.

    Un reste nait d'un signal entre la creation de `mkstemp` et le `try`, ou d'un
    SIGKILL pendant l'ecriture (registre `sophia-banc-ecrivains-fd`, passe adverse 1,
    mesure du relecteur, non refaite ici). Retire : une entree directe nommee
    exactement `_TEMPORAIRE_SETTINGS` qui, vue par `lstat`, verifie
    `_regulier_prive` ; le reste est laisse en place. Aucune recursion, aucun lien suivi ; liste, `stat` et
    `unlink` passent par le descripteur (`dir_fd`). Le temporaire d'un autre
    lancement en vol n'est pas vu : il tient le meme verrou (`ecrire_profil`).

    N'echoue pas sur une `OSError` : `ENOENT` est ignore, toute autre est comptee
    dans `echecs`. `KeyboardInterrupt` et toute exception hors `OSError` remontent.
    Une liste en echec, meme a mi-parcours, rend `Balayage(0, 1, errno, True)` : les
    noms deja lus ne sont pas examines.
    """
    retires = 0
    echecs = 0
    premier_errno: int | None = None
    try:
        with os.scandir(repertoire) as entrees:
            noms = [entree.name for entree in entrees]
    except FileNotFoundError:
        return Balayage(0, 0, None)
    except OSError as erreur:
        return Balayage(0, 1, erreur.errno, liste_en_echec=True)
    for nom in noms:
        if not _TEMPORAIRE_SETTINGS.fullmatch(nom):
            continue
        try:
            if not _regulier_prive(
                os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
            ):
                continue
            os.unlink(nom, dir_fd=repertoire)
        except FileNotFoundError:
            continue
        except OSError as erreur:
            echecs += 1
            if premier_errno is None:
                premier_errno = erreur.errno
            continue
        retires += 1
    return Balayage(retires, echecs, premier_errno)


def _avertir_config_dir(texte: str) -> None:
    """Sur stderr, `sophia : avertissement : config dir : <texte>` ; le lancement
    continue. Au mieux, comme `avertir_doublons` : stderr ferme ou `None` ne fait pas
    echouer le lancement, jamais sur stdout."""
    if sys.stderr is None:
        return
    try:
        print(
            f"sophia : avertissement : config dir : {texte}",
            file=sys.stderr,
            flush=True,
        )
    except OSError, ValueError:
        pass


def avertir_balayage(
    balayage: Balayage, avertir: Callable[[str], object] = _avertir_config_dir
) -> None:
    """Par `avertir` (stderr), une ligne si des temporaires ont ete retires, puis une si le
    balayage a des echecs ; le lancement continue. La ligne de retrait est ecrite
    des que le bilan rendu compte un retrait ; elle est muette si le balayage ou
    l'ecriture de la ligne est interrompu (KeyboardInterrupt : le bilan n'est
    jamais rendu), si stderr est indisponible (silence voulu, au mieux) ou si le
    processus est tue pendant le balayage (SIGKILL, OOM). Seuls nos propres
    temporaires du motif sont concernes.
    Une liste en echec a son propre libelle : aucun retrait n'a ete tente."""
    if balayage.retires:
        avertir(f"{balayage.retires} {PREFIXE_SETTINGS}* orphelin(s) retire(s)")
    if not balayage.echecs:
        return
    code = balayage.premier_errno
    nom = errno.errorcode.get(code, str(code)) if code is not None else "inconnu"
    if balayage.liste_en_echec:
        avertir(
            f"liste en echec, aucun {PREFIXE_SETTINGS}* orphelin retire, errno {nom}"
        )
        return
    avertir(
        f"{balayage.echecs} echec(s) au retrait des {PREFIXE_SETTINGS}* orphelins,"
        f" premier errno {nom}"
    )


def _sous_profil(relatif: str) -> PurePosixPath:
    """Chemin de `relatif` sous .claude/, ou `LancementRefuse`.

    Ne s'appuie pas sur `verifier_definitions`. Plus etroit que le repertoire
    d'execution : hors de .claude/, un fichier echapperait au remplacement d'un
    bloc et pourrait tomber dans la boite d'entree.
    """
    parties = PurePosixPath(relatif).parts
    if (
        "\0" in relatif
        or ".." in parties
        or len(parties) < 2
        or parties[0] != REPERTOIRE_PROFIL
    ):
        raise LancementRefuse(f"chemin hors du profil : {relatif!r}")
    return PurePosixPath(*parties[1:])


def _retirer(chemin: Path) -> None:
    if chemin.is_dir() and not chemin.is_symlink():
        shutil.rmtree(chemin)
    elif _present(chemin):
        chemin.unlink()


def _prive(chemin: str, drapeaux: int) -> int:
    """`opener` de `open` : le fichier nait en 0600, sans dependre de l'umask."""
    return os.open(chemin, drapeaux, 0o600)


def _ecrire_sur_disque(sortie: IO, contenu: str | bytes) -> None:
    sortie.write(contenu)
    sortie.flush()
    os.fsync(sortie.fileno())


def _remplacer_profil(execution: Path, fichiers: Mapping[PurePosixPath, str]) -> None:
    """Remplace .claude/ d'un bloc : jamais de .claude/ partiel ni sans ses reglages.

    Deux renommages, car `os.rename` ne remplace pas un repertoire non vide (ENOTEMPTY,
    mesure le 2026-11-07). Entre eux, .claude/ manque ; un lancement interrompu la
    laisse ainsi, ou laisse des restes que le suivant retire.
    """
    construction = execution / PROFIL_EN_CONSTRUCTION
    ancien = execution / PROFIL_ANCIEN
    actif = execution / REPERTOIRE_PROFIL
    _retirer(construction)
    _retirer(ancien)
    construction.mkdir(mode=0o700)
    try:
        for relatif, contenu in fichiers.items():
            fichier = construction / relatif
            _creer_prive(fichier.parent)
            with open(fichier, "x", encoding="utf-8", opener=_prive) as sortie:
                _ecrire_sur_disque(sortie, contenu)
        if _present(actif):
            os.rename(actif, ancien)
        os.rename(construction, actif)
    finally:
        _retirer(construction)
    _retirer(ancien)


def _ecrire_settings(fichier: Path, contenu: str | bytes) -> None:
    """Ecrit `fichier` d'un bloc, par un temporaire `PREFIXE_SETTINGS` du meme
    repertoire. Seul ecrivain de ces temporaires ; appele sous le verrou du config
    dir (`ecrire_profil`, `remettre_settings`), pour settings.json comme pour la copie
    d'un contenu ecarte, en octets. `ecrire_profil` retire avant lui ceux qu'un
    lancement interrompu a laisses (`balayer_settings_orphelins`)."""
    mode, encodage = ("w", "utf-8") if isinstance(contenu, str) else ("wb", None)
    descripteur, temporaire = tempfile.mkstemp(
        prefix=PREFIXE_SETTINGS, dir=fichier.parent
    )
    try:
        # closefd=False : le fd reste a nous seuls, ferme une fois. Avec fdopen, un echec apres la
        # creation du FileIO le ferme deja (mesure le 2026-11-22, codec inconnu, CPython 3.14) :
        # le refermer pourrait toucher un numero reutilise.
        try:
            with open(descripteur, mode, encoding=encodage, closefd=False) as sortie:
                _ecrire_sur_disque(sortie, contenu)
        except BaseException:
            # Une erreur de close ne masque pas l'origine.
            with contextlib.suppress(OSError):
                os.close(descripteur)
            raise
        os.close(descripteur)
        os.replace(temporaire, fichier)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def _garder_ecart(config_dir: Path, contenu: bytes) -> Path:
    """Garde `contenu`, celui d'un settings.json ecarte du profil, dans le config dir, et
    rend le chemin de la copie : `PREFIXE_ECARTES` et `1`, en 0600. Sous le verrou du
    config dir. Un repertoire sous un nom de copie ne compte pas parmi les rangs : la
    copie prend alors le premier autre. Aucun rang : `LancementRefuse`, rien d'ecrit.

    Les copies precedentes reculent d'un rang jusqu'au premier rang libre ; sans rang
    libre, la plus ancienne des `NOMBRE_ECARTES` est perdue. Un contenu egal a la
    derniere copie la remplace sans rien decaler : le moteur reecrit parfois les memes
    cles a chaque session, elles chasseraient les autres copies.

    Une copie plutot qu'un renommage : settings.json reste en place jusqu'a ce que
    `_ecrire_settings` le remplace d'un bloc, il ne manque a aucun instant. Interrompu
    entre les deux, l'ecart est toujours la et le lancement suivant recommence."""
    noms = [
        config_dir / f"{PREFIXE_ECARTES}{rang}" for rang in range(1, NOMBRE_ECARTES + 1)
    ]
    copies = [nom for nom in noms if nom.is_symlink() or not nom.is_dir()]
    if not copies:
        raise LancementRefuse(
            f"reglages ecartes impossibles a garder : {noms[0]} a .{NOMBRE_ECARTES} sont "
            "tous des repertoires ; en deplacer un, puis relancer"
        )
    derniere = None
    with contextlib.suppress(LancementRefuse):
        derniere = _lire_settings(copies[0])
    if derniere != contenu:
        libre = next(
            (i for i, copie in enumerate(copies) if not _present(copie)),
            len(copies) - 1,
        )
        for i in range(libre, 0, -1):
            os.replace(copies[i - 1], copies[i])
    _ecrire_settings(copies[0], contenu)
    return copies[0]


def remettre_settings(config_dir: Path, settings: str) -> Path | None:
    """Remet `settings` dans le settings.json de `config_dir` s'il en differe, quel que
    soit son contenu, et rend le chemin de la copie de l'ancien (`_garder_ecart`).
    `None` : rien n'a ete ecrit, le fichier est egal a `settings` ou absent ; absent, il
    n'est pas cree.

    Pour le Lecteur, dont l'appelant compare ensuite. Egal ou absent : aucun verrou.
    Sinon sous le verrou du config dir (`LancementRefuse` s'il est tenu a l'echeance),
    le fichier relu sous lui. `LancementRefuse` aussi pour un fichier que
    `_lire_settings` refuse, `OSError` si une ecriture echoue. Aucune ecriture sur
    stderr : le verrou du Lecteur est tenu (`reprise`, `declenchement`).

    Une session de Sophia peut tourner sur ce config dir (mesure le 2026-12-24, 2.1.322,
    faux serveur, hors VM) : son crochet refuse le changement (`changement_config`), elle
    garde le modele choisi, et son choix suivant reecrit aussi les precedents, que la
    remise suivante ecarte de nouveau.
    Le moteur ne prend pas ce verrou : ce qu'il ecrit entre la relecture et le
    remplacement est perdu, copie comprise."""
    fichier = config_dir / SETTINGS_UTILISATEUR
    egaux = (None, settings.encode())
    if _lire_settings(fichier) in egaux:
        return None
    copie = None
    verrou = verrouiller_config_dir(config_dir, attente=ATTENTE_CONFIG_S)
    try:
        ancien = _lire_settings(fichier)
        if ancien not in egaux:
            copie = _garder_ecart(config_dir, ancien)
            _ecrire_settings(fichier, settings)
    except BaseException as erreur:
        _fermer_sans_masquer(verrou, erreur)
        raise
    os.close(verrou)
    return copie


def _exiger_settings(config_dir: Path, settings: str) -> None:
    """`LancementRefuse` si le settings.json de `config_dir` n'est pas `settings`, octet
    pour octet. Une ecriture posterieure a cette lecture n'est pas vue : le moteur lit
    le fichier lui-meme, plus tard."""
    fichier = config_dir / SETTINGS_UTILISATEUR
    if _lire_settings(fichier) != settings.encode():
        raise LancementRefuse(
            f"reglages changes pendant le lancement : {fichier} ; relancer"
        )


def _avertir_ecart(copie: Path | None, avertir: Callable[[str], object]) -> None:
    """Une ligne si settings.json differait du profil : ou est la copie, rien d'elle."""
    if copie is not None:
        avertir(f"reglages differents du profil, non conserves ; copie : {copie}")


def _fermer_aux_tiers(repertoire: Path) -> None:
    """Retire au groupe et aux autres ce que `repertoire` leur laisse en lecture.

    Corrige plutot que refuse : 0755 est ce que laisse `install -d`, et le geste ne
    perd rien. Rien a faire en 0700 ; sur un repertoire d'un autre compte, `OSError`.
    """
    mode = stat.S_IMODE(os.stat(repertoire).st_mode)
    if mode & ACCES_TIERS:
        os.chmod(repertoire, mode & ~ACCES_TIERS)


def ecrire_profil(
    execution: Path,
    config_dir: Path,
    profil: ProfilRendu,
    *,
    avertir: Callable[[str], object] = _avertir_config_dir,
) -> None:
    """Ecrit le profil de Sophia, sous le verrou.

    Le repertoire de profil est refait de zero : sans cela, un fichier d'agent retire des definitions ou un reglage local pose
    a la main survivrait au rendu. Aucune boite d'entree : elle est chez le Lecteur
    (`ecrire_profil_lecteur`). Tout ce qui est cree l'est en 0700 ou 0600.

    Un second verrou, celui du config dir (`verrouiller_config_dir`, attente
    `ATTENTE_CONFIG_S` lue a l'appel), est pris avant toute ecriture et tenu le temps
    de refaire le profil, de retirer les temporaires orphelins puis d'ecrire
    settings.json. Verrou refuse : `LancementRefuse`, profil et settings.json intacts
    (seuls le config dir cree s'il manque et ses droits fermes aux tiers ont change).
    Un settings.json au contenu autre que le profil est garde a cote avant d'etre
    remplace (`_garder_ecart`) ; un que `_lire_settings` refuse l'est avant toute
    ecriture. Remplace, il est relu et compare (`_exiger_settings`).

    `avertir` recoit une ligne par avertissement, verrou du config dir libere :
    temporaires retires, balayage en echec (`avertir_balayage`), reglages ecartes avec le
    chemin de leur copie, liberation du verrou en echec apres l'ecriture. Aucun n'arrete
    le lancement. `preparer_lancement` les retient jusqu'a la liberation du verrou du
    Lecteur : un stderr bloque arreterait sinon les lectures avec le lancement.
    """
    reglages = config_dir / SETTINGS_UTILISATEUR
    _lire_settings(reglages)
    fichiers = {
        _sous_profil(relatif): contenu
        for relatif, contenu in profil.fichiers_execution.items()
    }
    # Avant le verrou : `ouvrir_repertoire` veut un config dir present.
    _creer_prive(config_dir)
    _fermer_aux_tiers(config_dir)
    verrou: int | None = None
    balayage: Balayage | None = None
    copie: Path | None = None
    liberation: OSError | None = None
    try:
        verrou = verrouiller_config_dir(config_dir, attente=ATTENTE_CONFIG_S)
        _creer_prive(execution)
        _fermer_aux_tiers(execution)
        _remplacer_profil(execution, fichiers)
        balayage = balayer_settings_orphelins(verrou)
        ancien = _lire_settings(reglages)
        if ancien not in (None, profil.settings_utilisateur.encode()):
            copie = _garder_ecart(config_dir, ancien)
        _ecrire_settings(reglages, profil.settings_utilisateur)
        _exiger_settings(config_dir, profil.settings_utilisateur)
        # `verrou` passe a `None` avant le close, dans le `try` : une interruption
        # avant l'echange le ferme par l'`except`, une interruption apres le close
        # ne le referme pas. Entre l'echange et l'appel, aucun gestionnaire de
        # signal execute : mesure sur CPython 3.14.10, SIGALRM toutes les 20 us
        # pendant 4219 appels, aucun aux offsets de l'echange, tous ceux vus a
        # l'offset du `CALL os.close` apres la fermeture (registre
        # `sophia-balayage-settings`, passe adverse 1 ; echantillonnage, pas preuve).
        libre, verrou = verrou, None
        try:
            os.close(libre)
        except OSError as echec:
            # settings.json est ecrit : pas d'echec brut. Linux libere le
            # descripteur, donc le verrou, meme quand close echoue (close(2),
            # documente ; non mesure ici).
            liberation = echec
    except BaseException as erreur:
        if verrou is not None:
            _fermer_sans_masquer(verrou, erreur)
        if balayage is not None:
            avertir_balayage(balayage, avertir)
        _avertir_ecart(copie, avertir)
        raise
    avertir_balayage(balayage, avertir)
    _avertir_ecart(copie, avertir)
    if liberation is not None:
        avertir(f"liberation du verrou en echec ({_cause(liberation)})")


def ecrire_profil_lecteur(lecteur: Path, profil: ProfilRendu) -> None:
    """Ecrit le profil du Lecteur dans `lecteur`, sous le verrou pris sur `lecteur`.

    Le repertoire de profil est refait de zero, comme celui de Sophia. Les reglages
    du config dir, partages, ne sont pas ecrits ici (`ecrire_profil`). La boite
    d'entree est creee, jamais videe. Tout ce qui est cree l'est en 0700 ou 0600 ;
    une boite preexistante garde son mode, sous une racine fermee aux tiers. Appele
    au lancement de Sophia, et a rappeler par le lancement du Lecteur (SL4b).
    """
    fichiers = {
        _sous_profil(relatif): contenu
        for relatif, contenu in profil.fichiers_execution.items()
    }
    _creer_prive(lecteur)
    _fermer_aux_tiers(lecteur)
    _remplacer_profil(lecteur, fichiers)
    (lecteur / BOITE_ENTREE).mkdir(mode=0o700, exist_ok=True)


@dataclass(frozen=True)
class _Chemins:
    """Les chemins d'un lancement, resolus et verifies."""

    execution: Path
    lecteur: Path
    config: Path
    journal: Path
    magasin: Path
    sorties: Path


def _exiger_sans_dollar(chemins: Iterable[tuple[str, Path]]) -> None:
    """`LancementRefuse` nommant l'option, jamais la valeur, si l'un des `chemins`,
    resolu, contient `$`. N'ecrit rien.

    Ce sont les chemins que `rendre_hooks` porte dans les hooks, resolus comme il les
    recoit : un lien qui mene a un nom en `$` est refuse aussi. Le moteur substitue
    `${CLAUDE_PROJECT_DIR}` dans `command` et `args` (mesures p3 et q4, registre
    sophia-sl5, moteur 2.1.322) ; refuser tout `$` en couvre davantage que `${`
    (q2, meme registre). La garde de `rendre_hooks` reste en filet ; ce refus-ci
    nomme l'option (decision de la personne, 2026-11-14). A la premiere passe de
    `_verifier_chemins` il arrive avant tout verrou et toute ecriture ; la
    revalidation sous verrou (`_revalider_sous_verrou`) l'applique aussi, apres la
    creation du verrou. L'interpreteur au Lecteur n'est pas ici : `lancer_lecteur`
    le refuse en `PROFIL`, verrou tenu.
    """
    for argument, chemin in chemins:
        if "$" in str(_resoudre(chemin)):
            raise LancementRefuse(f"{argument} : `$` interdit dans le chemin")


class DetailEncodage(StrEnum):
    """Ce qui ne s'encode pas en UTF-8 strict : un ensemble ferme, jamais la valeur
    ni le nom d'une variable. Le Lecteur et le resumeur, qui ne lisent pas le texte
    du refus, le portent en `detail` de leur code `encodage` : l'operateur
    apprend la categorie a corriger, pas laquelle des variables ou arguments de cette
    categorie (SF2, relecture echecs silencieux du lot Restes de V0-3e2)."""

    # Le chemin d'une option, hors frontiere (`_exiger_encodable`, `--memoire`) :
    # le message nomme l'option.
    CHEMIN = "chemin"
    # Le repertoire ou tourne le moteur (`cwd`), tel que passe ou reel.
    REPERTOIRE = "repertoire"
    # `CLAUDE_CONFIG_DIR`, pose d'apres `--config-dir` (`_OPTION_DE_VARIABLE`).
    CONFIG_DIR = "config_dir"
    # Le nom d'une variable d'environnement transmise.
    NOM = "nom"
    # La valeur d'une variable d'environnement transmise, hors config dir.
    VALEUR = "valeur"
    # Une variable de locale transmise (`_VARIABLES_DE_LOCALE`) au jeu non UTF-8,
    # sa valeur s'encodant.
    LOCALE = "locale"
    MOTEUR = "moteur"
    # Un argument du moteur apres le premier (l'argv du resumeur, prompt compris).
    ARGUMENT = "argument"
    # L'interpreteur du crochet (`sys.executable`, `commande_crochet`).
    INTERPRETEUR = "interpreteur"
    PROFIL = "profil"
    SETTINGS = "settings"


class EncodageRefuse(LancementRefuse):
    """Un refus d'encodage UTF-8 strict. `str()` est le message, sans la valeur ;
    `detail`, ce qui ne s'encode pas (`DetailEncodage`)."""

    def __init__(self, message: str, detail: DetailEncodage) -> None:
        super().__init__(message)
        self.detail = detail


def _exiger_utf8(argument: str, texte: str, detail: DetailEncodage) -> None:
    """`EncodageRefuse` nommant `argument`, jamais la valeur, de `detail`, si `texte`
    n'a pas d'encodage UTF-8 strict (un octet invalide du nom, rendu par `os.fsdecode` en
    substitut `\\udcXX`). N'ecrit rien.

    Ne vaut que si l'encodage des fichiers de Python est UTF-8 : sous une locale
    ISO-8859-1 (`LANG=fr_BE`), tout octet se decode, aucun substitut n'apparait et ce
    refus ne voit plus rien (H3-1, passe hostile 3 V0-3e2, mesure du relecteur ;
    `sys.getfilesystemencoding()` = `iso8859-1` sous `LC_ALL=fr_BE.iso88591`, mesure
    ici, Python 3.14). `main` refuse donc d'abord cet encodage
    (`_exiger_encodage_utf8`) ; un appelant qui passe outre `main` doit en faire
    autant.

    Les profils s'ecrivent en UTF-8 strict (`open(..., encoding="utf-8")`, lu :
    `_remplacer_profil`) : sans ce refus, l'echec viendrait sous verrou, par un message
    qui ne nomme aucune option (mesure H1 de la passe hostile 1 V0-3e2).
    """
    if not _encodable(texte):
        raise EncodageRefuse(f"{argument} : chemin non UTF-8", detail)


def _encodable(texte: str) -> bool:
    try:
        texte.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


# Variables que le lanceur pose d'apres une option : leur refus nomme l'option.
_OPTION_DE_VARIABLE = {"CLAUDE_CONFIG_DIR": "--config-dir"}
# Les variables de locale, celles que liste `locale` (glibc, mesure le 2026-11-18) :
# seules elles sont jugees par `_locale_utf8`. Un autre `LC_*` conserve
# (`LC_TERMINAL`, que des terminaux envoient par ssh) n'est pas une locale.
_VARIABLES_DE_LOCALE = frozenset(
    {
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "LC_NUMERIC",
        "LC_TIME",
        "LC_COLLATE",
        "LC_MONETARY",
        "LC_MESSAGES",
        "LC_PAPER",
        "LC_NAME",
        "LC_ADDRESS",
        "LC_TELEPHONE",
        "LC_MEASUREMENT",
        "LC_IDENTIFICATION",
    }
)
# Locales sans jeu de caracteres a juger : vide (ignoree, comme absente : sous
# `LC_ALL=` et `LANG=fr_BE.iso88591`, Python prend iso8859-1), `C` et `POSIX`
# (Python y passe en mode UTF-8, `-I` compris, et Node decode l'environnement en
# UTF-8 : mesures le 2026-11-18, Python 3.14.10, Node 22.23.1 ; argv : mesure du
# relecteur sous `fr_BE.iso88591`, H3-1).
_LOCALES_SANS_JEU = frozenset({"", "C", "POSIX"})


def _locale_utf8(valeur: str) -> bool:
    """Vrai si `valeur`, nom de locale `langue[_territoire][.jeu][@modificateur]`,
    designe le jeu UTF-8, ou est l'une des `_LOCALES_SANS_JEU`. Sans `.jeu`
    (`fr_BE`), le jeu est celui par defaut de la locale, ISO-8859-1 pour `fr_BE`
    (H3-1, mesure du relecteur) : refuse. Le jeu est compare normalise comme le fait
    glibc pour `UTF-8` / `utf8` : casse et ponctuation ignorees (non verifie dans
    les sources de glibc ; `fr_BE.utf8` est le nom liste par `locale -a`)."""
    if valeur in _LOCALES_SANS_JEU:
        return True
    _, point, jeu = valeur.partition("@")[0].rpartition(".")
    return bool(point) and re.sub(r"[^0-9a-z]", "", jeu.lower()) == "utf8"


def _exiger_transmis_utf8(
    repertoire: Path,
    commande: Sequence[str],
    environnement: Mapping[str, str],
    *,
    profils: Iterable[tuple[str, ProfilRendu]] = (),
    settings: str | None = None,
) -> None:
    """La frontiere : ce que l'appelant lui passe s'encode en UTF-8 strict, sinon
    `EncodageRefuse`, jamais la valeur. Elle ne controle que cela : chaque appelant
    doit lui passer tout ce que son lancement transmet, ou garantir le reste
    ailleurs. N'ecrit rien ; appelee une fois, tout rendu, avant le premier verrou
    (`preparer_lancement`, qui passe tout). Le Lecteur
    (`lecteur_claude_code.preparer_lecteur`) et le resumeur
    (`resumeur_claude_code._lancer_resumeur`) l'appellent aussi, avant leur premier
    lancement du moteur, sans profils ni reglages : `profils` vide et `settings`
    `None` n'ont rien a controler. Ils ne lisent pas son texte : leur refus est le
    code `encodage`, son `detail` en detail (`DetailEncodage`).

    Le Lecteur ne passe que son repertoire, `(moteur,)` et l'environnement sans
    jeton : l'argv de son `-p` (`_argv`, `PROMPT.format(chemin=...)`) et le profil
    rendu pour le document `nom` restent hors de ce controle. Le profil porte la
    commande du crochet (`commande_crochet`, `sys.executable`), rendue sous verrou :
    le Lecteur juge l'encodage de `sys.executable` a cote de cet appel, avant son
    verrou (`lecteur_claude_code.preparer_lecteur`, H1-1, passe hostile 1). Le
    journal du profil s'encode deja (`_verifier_chemins`, `_exiger_encodable`) ; la
    definition d'agent du Lecteur s'encode parce que `lecture.lire_regulier` decode
    en UTF-8 strict (`lecture.py:31` ; un decodage assoupli rouvrirait H1-1) ; le
    reste est ASCII (lu) : le chemin du Lecteur passe `_CHEMIN_ADMIS` avant, `nom`
    doit satisfaire `document.NOM_DOCUMENT` (hexadecimal et extension), et le jeton,
    lu a chaque `-p`, est de l'ASCII graphique (`jeton`). Le moteur, premier element
    de l'argv, passe par `commande`. Le resumeur
    passe son argv complet (`argv_resumeur`, prompt compris), sans le jeton, et juge
    a part le chemin reel de son repertoire (`resumeur_claude_code`, H1-2).

    Le moteur decode en UTF-8 avec remplacement : `CLAUDE_CONFIG_DIR` a l'octet
    `\\xff` lui fait ouvrir, et creer en 0755, un `config\\ufffd` que le lanceur
    n'a ni verifie ni ferme (H2-1, passe hostile 2 V0-3e2, moteur 2.1.327, mesure du
    relecteur, non refaite ici). Profils et reglages, eux, s'ecrivent en UTF-8 strict
    (`_remplacer_profil`, `_ecrire_settings`, lu) et echoueraient sous verrou. D'ou un refus sur ce qui est
    transmis, non sur des options enumerees : le repertoire de la session (`cwd` de
    `executer` et de `--version`), l'environnement entier (noms et valeurs, variables
    conservees de `base` comprises), `commande`, pour chaque profil ses chemins
    relatifs et ses contenus, et `settings`, les reglages utilisateur qu'ecrit
    `ecrire_profil` (celui du Lecteur n'en ecrit pas, `ecrire_profil_lecteur`, lu).

    Messages : `<option> : chemin non UTF-8` quand l'element vient d'une option
    (repertoire d'execution, `CLAUDE_CONFIG_DIR`), sinon un nom stable :
    `environnement <NOM> : non UTF-8` (`environnement : nom non UTF-8` si le nom
    lui-meme ne s'encode pas), `moteur : chemin non UTF-8`, `<profil> : non UTF-8`,
    `settings.json : non UTF-8`. Une variable de locale transmise
    (`_VARIABLES_DE_LOCALE`) dont le jeu n'est pas UTF-8 est refusee
    `environnement <NOM> : locale non UTF-8`, apres le controle de sa valeur : le
    moteur et le crochet en heriteraient (H3-1, passe hostile 3 V0-3e2). Chaque
    refus porte son `detail` (`DetailEncodage`) ; le premier element refuse decide
    seul, dans l'ordre du code : le repertoire, l'environnement (`CLAUDE_CONFIG_DIR`
    d'abord, puis chaque variable, son nom avant sa valeur, sa valeur avant sa
    locale), la commande, les profils, les reglages.

    Le controle porte sur la chaine Python, pas sur les octets transmis : il ne vaut
    que sous un encodage des fichiers UTF-8, qu'exige `main`
    (`_exiger_encodage_utf8`) avant cette frontiere, comme le `_executer` de
    `sophia-deposer`, `sophia-reprendre` et `sophia-resumer`. Les refus nommes plus tot (`_verifier_chemins`,
    `sonder_memoire`, `commande_crochet`) restent : ils precedent les autres gardes
    de ces chemins et servent aussi au Lecteur ; ce refus-ci en est le filet, et la
    seule garde de ce qui n'est pas une option.
    """
    _exiger_utf8("--repertoire-execution", str(repertoire), DetailEncodage.REPERTOIRE)
    for nom in sorted(environnement, key=lambda nom: nom not in _OPTION_DE_VARIABLE):
        if not _encodable(nom):
            raise EncodageRefuse("environnement : nom non UTF-8", DetailEncodage.NOM)
        if nom in _OPTION_DE_VARIABLE:
            _exiger_utf8(
                _OPTION_DE_VARIABLE[nom], environnement[nom], DetailEncodage.CONFIG_DIR
            )
        elif not _encodable(environnement[nom]):
            raise EncodageRefuse(
                f"environnement {nom} : non UTF-8", DetailEncodage.VALEUR
            )
        elif nom in _VARIABLES_DE_LOCALE and not _locale_utf8(environnement[nom]):
            raise EncodageRefuse(
                f"environnement {nom} : locale non UTF-8", DetailEncodage.LOCALE
            )
    for rang, argument in enumerate(commande):
        if rang == 0:
            _exiger_utf8("moteur", argument, DetailEncodage.MOTEUR)
        else:
            _exiger_utf8("argument du moteur", argument, DetailEncodage.ARGUMENT)
    for libelle, profil in profils:
        for relatif, contenu in profil.fichiers_execution.items():
            if not (_encodable(relatif) and _encodable(contenu)):
                raise EncodageRefuse(f"{libelle} : non UTF-8", DetailEncodage.PROFIL)
    if settings is not None and not _encodable(settings):
        raise EncodageRefuse(
            f"{SETTINGS_UTILISATEUR} : non UTF-8", DetailEncodage.SETTINGS
        )


def _exiger_encodable(chemins: Iterable[tuple[str, Path]]) -> None:
    """Soeur de `_exiger_sans_dollar`, sur les memes chemins, et sur le config dir
    (`_verifier_chemins`) : refus `_exiger_utf8` de chacun, resolu comme
    `rendre_hooks` le recoit. N'ecrit rien."""
    for argument, chemin in chemins:
        _exiger_utf8(argument, str(_resoudre(chemin)), DetailEncodage.CHEMIN)


def _verifier_chemins(
    execution: Path,
    lecteur: Path,
    config: Path,
    journal: Path,
    magasin: Path,
    sorties: Path,
    *,
    depot: Path,
    home: Path,
) -> _Chemins:
    """Resout et verifie les six chemins, ou leve `LancementRefuse`. N'ecrit rien.

    Les deux repertoires d'execution sont disjoints ; le magasin ne recoupe ni eux,
    ni le config dir, ni le journal, ni `depot`, ni `home` ; les sorties pas davantage,
    ni le magasin. Chaque disjonction se verifie par le texte resolu, puis sous un
    autre nom (`_exiger_disjoint_par_identite`). Le parent des deux repertoires
    d'execution, du magasin et des sorties n'est modifiable que par root ou ce compte
    (`_exiger_parent_sur`) ; celui du journal a sa propre garde
    (`exiger_journal_protege`).

    Avant tout cela, `_exiger_sans_dollar` et `_exiger_encodable` : les chemins qu'un
    hook porte (les deux repertoires d'execution, le journal, les sorties) ne
    contiennent pas `$` et s'encodent en UTF-8 strict. Le config dir s'encode aussi,
    avant `verifier_config_dir` et `verifier_confiance_dossier`, dont les refus citent
    le chemin : un `--config-dir` non UTF-8 est refuse par son option, jamais par sa
    valeur. Un hook ne le porte que sous `--memoire` (`--reprise`) : `$` n'y est
    refuse que la, par `preparer_lancement`.
    """
    portes = (
        ("--repertoire-execution", execution),
        ("--repertoire-lecteur", lecteur),
        ("--journal", journal),
        ("--sorties", sorties),
    )
    _exiger_sans_dollar(portes)
    _exiger_encodable(portes)
    _exiger_encodable((("--config-dir", config),))
    meme_execution = verifier_repertoire_execution(
        execution, depot=depot, home=home, contenu=CONTENU_EXECUTION_SOPHIA
    )
    meme_lecteur = verifier_repertoire_execution(
        lecteur, depot=depot, home=home, contenu=CONTENU_EXECUTION_LECTEUR
    )
    _exiger_disjoint(meme_lecteur, (meme_execution,))
    meme_config = verifier_config_dir(
        config,
        execution=meme_execution,
        lecteur=meme_lecteur,
        depot=depot,
    )
    meme_journal = verifier_journal(
        journal,
        execution=meme_execution,
        lecteur=meme_lecteur,
        config=meme_config,
        depot=depot,
        home=home,
    )
    interdits = (
        meme_execution,
        meme_lecteur,
        meme_config,
        meme_journal,
        _resoudre(depot),
        _resoudre(home),
    )
    meme_magasin = verifier_repertoire_prive(magasin, interdits=interdits)
    meme_sorties = verifier_repertoire_prive(
        sorties, interdits=(*interdits, meme_magasin)
    )
    execution_nomme = ("--repertoire-execution", meme_execution)
    lecteur_nomme = ("--repertoire-lecteur", meme_lecteur)
    config_nomme = ("--config-dir", meme_config)
    journal_nomme = ("--journal", meme_journal)
    depot_nomme = ("le depot", _resoudre(depot))
    home_nomme = ("le home", _resoudre(home))
    magasin_nomme = ("--magasin", meme_magasin)
    # Les memes paires que la comparaison textuelle ci-dessus.
    for (argument, resolu), interdits_nommes in (
        (execution_nomme, (depot_nomme, home_nomme)),
        (lecteur_nomme, (depot_nomme, home_nomme, execution_nomme)),
        (config_nomme, (execution_nomme, lecteur_nomme, depot_nomme)),
        (
            journal_nomme,
            (execution_nomme, lecteur_nomme, config_nomme, depot_nomme, home_nomme),
        ),
        (
            magasin_nomme,
            (
                execution_nomme,
                lecteur_nomme,
                config_nomme,
                journal_nomme,
                depot_nomme,
                home_nomme,
            ),
        ),
        (
            ("--sorties", meme_sorties),
            (
                execution_nomme,
                lecteur_nomme,
                config_nomme,
                journal_nomme,
                depot_nomme,
                home_nomme,
                magasin_nomme,
            ),
        ),
    ):
        _exiger_disjoint_par_identite(argument, resolu, interdits_nommes)
    for argument, resolu in (
        execution_nomme,
        lecteur_nomme,
        magasin_nomme,
        ("--sorties", meme_sorties),
    ):
        _exiger_parent_sur(argument, resolu)
    return _Chemins(
        meme_execution,
        meme_lecteur,
        meme_config,
        meme_journal,
        meme_magasin,
        meme_sorties,
    )


OPTION_MEMOIRE = "--memoire"


def repertoire_transcriptions(config: Path, execution: Path) -> Path:
    """Ou le moteur ecrit les transcriptions des sessions de `execution` :
    `<config>/projects/<encodage>`, l'encodage etant le chemin, tout caractere hors
    lettres et chiffres ASCII remplace par `-`.

    Mesure pour `/` seul (registre `sophia-v0-3`, cadrage expert V0-3d ;
    `/srv/sophia/run` ne porte rien d'autre) ; suppose pour le reste. Un encodage faux
    nomme un repertoire absent, que le crochet dit (`reprise_panne`)."""
    encodage = re.sub(r"[^a-zA-Z0-9]", "-", str(execution))
    return config / "projects" / encodage


def _exiger_memoire_a_l_ecart(
    chemin: Path, interdits: Iterable[tuple[str, Path]]
) -> None:
    """Les gardes des autres chemins, appliquees a `chemin` (`--memoire`), avec des
    messages qui ne portent aucun chemin : ceux de `_exiger_disjoint`,
    `_exiger_disjoint_par_identite` et `_exiger_parent_sur` les nomment (lu).

    Disjonction (B9) contre chacun des `interdits` (nom, chemin resolu), par le texte
    puis par identite, l'interdit nomme par son option ; puis le premier ancetre
    present, ni a un autre compte que root et celui-ci, ni inscriptible par le groupe
    ou les autres. Un refus nait d'une `OSError` (stat d'un niveau) si et seulement
    s'il en porte la cause (`raise ... from erreur`, lu dans les trois) : c'est ce qui
    distingue « illisible » ici. L'ascendance de `chemin` est lue d'abord, seule : une
    `OSError` y est « illisible » pour `--memoire` ; celle qui vient ensuite de la
    comparaison est celle de l'ascendance de l'interdit, nommee par lui (`<nom>
    illisible`), jamais imputee a `--memoire` (S1, relecture normale V0-3e2).
    """
    try:
        _ascendance(chemin, OPTION_MEMOIRE)
    except LancementRefuse as refus:
        raise LancementRefuse(
            f"{OPTION_MEMOIRE} : illisible ({_cause(refus.__cause__)})"
        ) from None
    for nom, interdit in interdits:
        try:
            _exiger_disjoint(chemin, (interdit,))
        except LancementRefuse:
            raise LancementRefuse(f"{OPTION_MEMOIRE} : recoupe {nom}") from None
        try:
            _exiger_disjoint_par_identite(OPTION_MEMOIRE, chemin, ((nom, interdit),))
        except LancementRefuse as refus:
            if isinstance(refus.__cause__, OSError):
                raise LancementRefuse(
                    f"{OPTION_MEMOIRE} : {nom} illisible ({_cause(refus.__cause__)})"
                ) from None
            raise LancementRefuse(
                f"{OPTION_MEMOIRE} : recoupe {nom} sous un autre nom (casse ou "
                "montage de l'interdit ou d'un ancetre)"
            ) from None
    try:
        _exiger_parent_sur(OPTION_MEMOIRE, chemin)
    except LancementRefuse as refus:
        if isinstance(refus.__cause__, OSError):
            raise LancementRefuse(
                f"{OPTION_MEMOIRE} : parent illisible ({_cause(refus.__cause__)})"
            ) from None
        raise LancementRefuse(
            f"{OPTION_MEMOIRE} : parent modifiable par un autre compte que root ou "
            "celui-ci ; le donner a root ou a ce compte, sans ecriture pour le "
            "groupe ni les autres"
        ) from None


def sonder_memoire(
    memoire: Path, *, interdits: Iterable[tuple[str, Path]]
) -> tuple[Path, int]:
    """Le chemin de `memoire` que le hook portera, et le nombre de noms `DOUBLON`
    qu'y voit la relecture ; sinon `LancementRefuse` nommant `--memoire`, jamais la
    valeur. Lecture seule : rien n'est cree, verrouille, ni lu hors du listage.

    Les ancetres sont resolus, pas le dernier composant : un lien a sa place est
    refuse ici (code `memoire`), comme le crochet le refuserait a chaque session
    (`repertoires.ouvrir_repertoire`, `O_NOFOLLOW` au dernier composant, lu), au lieu
    d'etre suivi puis porte resolu au hook. Un dernier composant `..` reste tel quel
    et se refuse de meme (`EINVAL`, meme fonction). `$` : le refus de
    `_exiger_sans_dollar`, sur ce chemin-ci, sans le resoudre de nouveau : le refus
    de `disjonction._resoudre` nommerait la valeur (lu). Puis les gardes des autres
    chemins (`_exiger_memoire_a_l_ecart`) : disjonction contre `interdits` (nom,
    chemin resolu), parent sur (decision de la personne, registre `sophia-v0-3`,
    V0-3e2).

    Puis `souvenirs.relire_souvenirs(maximum=0)` : il ouvre le repertoire, l'exige
    prive et au compte, le liste (au plus `MAX_ENTREES` noms) et n'ouvre aucun
    souvenir : a `maximum=0`, sa liste a lire est vide (`candidats[:0]`, lu,
    `relire_souvenirs`). Les `DOUBLON` sont classes au listage (`_candidats`, lu) :
    ils sont vus. Ne sont pas vus : un ecart qui tient au contenu d'un fichier, ni une
    `OSError` d'ENTREE (`EACCES` apres un `chmod`, `EIO`), puisqu'aucune entree n'est
    ouverte : le crochet, lui, les rencontre, abandonne alors toute la relecture et
    le signale (`memoire_panne`, ligne `debut_memoire`) a chaque session ; la sonde
    peut donc accepter une memoire que le crochet refusera (S2, relecture normale
    V0-3e2 ; residu assume). Tout refus du repertoire est un refus du lancement, son
    code `CodeIllisible` seul au message, suivi du nom de l'errno pour
    `memoire_panne` ; une `OSError` du listage est `memoire_panne`, sans son texte,
    qui porterait le chemin.

    Avant la relecture : le chemin s'encode en UTF-8 strict (`_exiger_utf8`, comme les
    autres chemins rendus) ; un dernier composant lien est refuse `memoire`, avant
    les gardes, dont l'identite suit les liens (`os.stat`) et l'aurait annonce comme un
    recoupement sous un autre nom. Apres elle : le repertoire doit etre lisible ET
    traversable par ce processus (`os.access`, `effective_ids=True`), `memoire` sinon :
    un `0600` ou `0400` passe la relecture a `maximum=0` (le listage ne demande que
    la lecture) mais le crochet ne peut ensuite ouvrir aucun souvenir (H2, passe
    hostile 1 V0-3e2 ; mesure du relecteur, test_h4.py).
    """
    try:
        absolu = memoire.absolute()
        chemin = absolu.parent.resolve() / absolu.name
    except (OSError, RuntimeError) as erreur:
        raise LancementRefuse(f"{OPTION_MEMOIRE} : chemin irresolvable") from erreur
    if "$" in str(chemin):
        raise LancementRefuse(f"{OPTION_MEMOIRE} : `$` interdit dans le chemin")
    _exiger_utf8(OPTION_MEMOIRE, str(chemin), DetailEncodage.CHEMIN)
    try:
        est_lien = stat.S_ISLNK(os.lstat(chemin).st_mode)
    except OSError:
        est_lien = False  # absent ou illisible : les gardes et la relecture le diront
    if est_lien:
        raise LancementRefuse(f"{OPTION_MEMOIRE} : {CodeIllisible.MEMOIRE.value}")
    _exiger_memoire_a_l_ecart(chemin, interdits)
    try:
        releve = relire_souvenirs(chemin, maximum=0)
    except SouvenirIllisible as refus:
        cause = (
            "" if refus.errno is None else f" {errno.errorcode.get(refus.errno, '?')}"
        )
        raise LancementRefuse(f"{OPTION_MEMOIRE} : {refus.code.value}{cause}") from None
    except OSError as erreur:
        raise LancementRefuse(
            f"{OPTION_MEMOIRE} : {CodeIllisible.MEMOIRE_PANNE.value}"
            f" {errno.errorcode.get(erreur.errno, '?')}"
        ) from None
    if not os.access(chemin, os.R_OK | os.X_OK, effective_ids=True):
        raise LancementRefuse(f"{OPTION_MEMOIRE} : {CodeIllisible.MEMOIRE.value}")
    doublons = sum(1 for ecart in releve.ecartes if ecart.code is CodeIllisible.DOUBLON)
    return chemin, doublons


def avertir_doublons(doublons: int) -> None:
    """Sur stderr, si `doublons` > 0 : le compte seul, ni nom, ni date, ni session
    (decision Q-E de la personne, registre `sophia-v0-3`, 2026-11-18). Le lancement
    continue : chaque session les ecarte encore (`DOUBLON`, ligne de comptes)."""
    if not doublons or sys.stderr is None:
        return
    # Au mieux : stderr ferme (`EBADF` a l'ecriture, `ValueError` si l'objet est ferme)
    # ne fait pas echouer le lancement ; jamais sur stdout (`print(file=None)` y
    # ecrirait, d'ou le test de `None`). Mesure du silent-failure-hunter (S3), non
    # refaite ici.
    try:
        print(
            f"sophia : avertissement : {OPTION_MEMOIRE} : {doublons} nom(s) en"
            " doublon, ecarte(s) a chaque relecture",
            file=sys.stderr,
            flush=True,
        )
    except OSError, ValueError:
        pass


class VerrouRemplace(LancementRefuse):
    """Le fichier de verrou d'un repertoire d'execution n'est plus celui qu'on tient."""


def _revalider_sous_verrou(
    verrous: Iterable[tuple[int, Path]],
    chemins: _Chemins,
    *,
    depot: Path,
    home: Path,
) -> None:
    """Refait les verifications : ce qui a change depuis la premiere passe est refuse.

    `chemins` sont les chemins deja resolus : ils doivent le rester, et chaque
    fichier verrouille doit etre celui que son repertoire d'execution designe :
    `verrous` porte les paires (descripteur, repertoire d'execution), les deux
    sessions au lancement de Sophia ; un verrou qui n'est plus le fichier designe
    leve `VerrouRemplace` (`_exiger_verrou_designe`, que le lancement du Lecteur
    appelle a part, sans paire ici, pour classer aussi un verrou supprime). Tout se
    relit par chemin : un echange pendant ces controles, suivi d'un retour avant leur
    fin, n'est pas vu ; seule une revalidation par descripteur le fermerait. Pour le
    repertoire de Sophia, un echange apres ce controle est refuse : `preparer_lancement`
    l'a ancre avant et exige ensuite que le chemin designe encore l'ancre. Le
    repertoire du Lecteur n'a pas d'ancre. Un `.sophia-verrou` vide peut rester
    la ou un echange d'avant la prise de verrou a envoye `prendre_verrou`.
    """
    memes = _verifier_chemins(
        chemins.execution,
        chemins.lecteur,
        chemins.config,
        chemins.journal,
        chemins.magasin,
        chemins.sorties,
        depot=depot,
        home=home,
    )
    if memes != chemins:
        raise LancementRefuse(
            f"chemins changes pendant le lancement : {chemins.execution}"
        )
    for descripteur, repertoire in verrous:
        _exiger_verrou_designe(descripteur, repertoire)


def _exiger_verrou_designe(descripteur: int, repertoire: Path) -> None:
    """`VerrouRemplace` si le fichier verrouille par `descripteur` n'est plus celui que
    `repertoire` designe ; `OSError` (dont `FileNotFoundError` s'il n'y est plus) si
    son etat ne se lit pas."""
    fichier = repertoire / FICHIER_VERROU
    if not os.path.samestat(os.fstat(descripteur), os.lstat(fichier)):
        raise VerrouRemplace(f"verrou remplace : {fichier}")


class RepertoireRemplace(LancementRefuse):
    """Le repertoire d'execution n'est plus celui qui a ete ancre sous verrou."""


# Les causes d'ouverture qui disent que le chemin ne designe plus un repertoire :
# absent (ENOENT), autre chose qu'un repertoire ou un lien (ENOTDIR : un lien au
# dernier composant le rend sous O_DIRECTORY|O_NOFOLLOW, mesure le 2026-11-15,
# Linux, Python 3.14.7), boucle de liens dans un ancetre (ELOOP), repertoire
# supprime sur un montage reseau (ESTALE, non verifie). Toute autre cause (EACCES,
# EMFILE, EIO...) ne dit rien d'un echange : elle est un refus « illisible ».
_ERRNOS_REMPLACE = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ESTALE})


def _ouvrir_execution(repertoire: Path) -> int:
    """Ouvre `repertoire` sans suivre de lien au dernier composant
    (`ouvrir_repertoire`).

    `RepertoireRemplace` si la cause dit qu'il n'y est plus (`_ERRNOS_REMPLACE`),
    sinon `LancementRefuse` « illisible ». Le message porte la cause, pas le
    `filename` de l'erreur.
    """
    try:
        return ouvrir_repertoire(repertoire)
    except OSError as erreur:
        if erreur.errno in _ERRNOS_REMPLACE:
            raise RepertoireRemplace(
                f"repertoire d'execution remplace : {repertoire} ({_cause(erreur)})"
            ) from erreur
        raise LancementRefuse(
            f"repertoire d'execution illisible : {repertoire} ({_cause(erreur)})"
        ) from erreur


def _etat_ouvert(descripteur: int, libelle: str) -> os.stat_result:
    """`os.fstat(descripteur)`, ou `LancementRefuse` « `libelle` (cause) »."""
    try:
        return os.fstat(descripteur)
    except OSError as erreur:
        raise LancementRefuse(f"{libelle} ({_cause(erreur)})") from erreur


def _fermer_sans_masquer(descripteur: int, erreur: BaseException) -> None:
    """Ferme `descripteur` pendant que `erreur` remonte, sans la remplacer.

    Un `os.close` qui leve dans un gestionnaire remplacerait l'exception d'origine
    (un refus, `KeyboardInterrupt`) par une `OSError` brute. Son echec part en note
    de `erreur` (`add_note`) : rien ne touche a sa chaine `__cause__` /
    `__context__`, que relever `erreur` depuis l'`except` du `close` aurait
    reecrite. `main` n'imprime que `str(erreur)` : la note n'apparait que dans une
    trace. Seule `OSError` est retenue.
    """
    try:
        os.close(descripteur)
    except OSError as echec:
        erreur.add_note(f"fermeture d'un descripteur en echec : {_cause(echec)}")


def _exiger_verrou_dans(ancre: int, verrou: int, repertoire: Path) -> None:
    """`RepertoireRemplace` si le repertoire ouvert en `ancre` ne contient plus, sous
    `FICHIER_VERROU` et sans suivre de lien, le fichier que tient `verrou`.

    L'identite du repertoire seule ne suffit pas : un inode recycle la reproduit
    (C3 de V0-2c1) ; le fichier de verrou tenu, lui, ne peut pas avoir ete libere.
    Un `fstat` du verrou qui echoue : `LancementRefuse` « verrou inutilisable ».
    """
    try:
        etat = os.stat(FICHIER_VERROU, dir_fd=ancre, follow_symlinks=False)
    except OSError as erreur:
        raise _verrou_manquant(ancre, repertoire, erreur) from erreur
    tenu = _etat_ouvert(verrou, f"verrou inutilisable : {repertoire / FICHIER_VERROU}")
    if not os.path.samestat(tenu, etat):
        raise _verrou_manquant(ancre, repertoire, None)


def _chemin_designe_ancre(ancre: int, repertoire: Path) -> bool:
    """Vrai si `repertoire`, rouvert (`_ouvrir_execution`), designe encore `ancre`.

    Toute erreur du diagnostic (chemin disparu, lien, `fstat` en echec) vaut faux :
    elle ne doit pas remplacer le refus que `_verrou_manquant` va rendre.
    """
    try:
        designe = _ouvrir_execution(repertoire)
    except OSError, LancementRefuse:
        return False
    try:
        return os.path.samestat(os.fstat(designe), os.fstat(ancre))
    except OSError:
        return False
    finally:
        try:
            os.close(designe)
        except OSError:
            pass


def _verrou_manquant(
    ancre: int, repertoire: Path, erreur: OSError | None
) -> RepertoireRemplace:
    """Le refus de `_exiger_verrou_dans`, au libelle juste : « repertoire remplace »
    si l'ancre est supprimee (`st_nlink == 0`, mesure jetable : 1 avant `rmdir`, 0
    apres, sur un descripteur garde) ou si `repertoire` ne la designe plus (renomme
    puis recree, verrou deplace dans le neuf) ; « verrou absent ou remplace »
    seulement si le chemin designe toujours l'ancre. Dans le doute (erreur du
    diagnostic), « repertoire ». `erreur` : l'`OSError` du `stat` du verrou, s'il y
    en a une.
    """
    cause = f" ({_cause(erreur)})" if erreur is not None else ""
    try:
        supprime = os.fstat(ancre).st_nlink == 0
    except OSError:
        supprime = True
    if supprime or not _chemin_designe_ancre(ancre, repertoire):
        return RepertoireRemplace(
            f"repertoire d'execution remplace : {repertoire}{cause}"
        )
    return RepertoireRemplace(
        f"verrou du repertoire d'execution absent ou remplace : {repertoire}{cause}"
    )


def _ancrer_execution(verrou: int, repertoire: Path) -> int:
    """Ouvre `repertoire` sans suivre de lien et rend son descripteur, s'il contient
    le fichier que tient `verrou` ; sinon un refus (`_ouvrir_execution`,
    `_exiger_verrou_dans`), rien ne reste ouvert.
    """
    ancre = _ouvrir_execution(repertoire)
    try:
        _exiger_verrou_dans(ancre, verrou, repertoire)
    except BaseException as erreur:
        _fermer_sans_masquer(ancre, erreur)
        raise
    return ancre


def _exiger_ancre_designee(ancre: int, verrou: int, repertoire: Path) -> None:
    """`RepertoireRemplace` si `ancre` ne contient plus le verrou tenu, ou si
    `repertoire` ne designe plus ce repertoire.

    Un descripteur garde suit son repertoire renomme : le controle du verrou seul
    passerait apres un renommage suivi d'une recreation, ou d'un lien a la place du
    chemin. D'ou la reouverture du chemin (`_ouvrir_execution`), comparee a l'ancre.
    Un repertoire renomme puis remis a sa place reste le meme : il passe. Appele
    deux fois : par `preparer_lancement` apres la revalidation sous verrou, par
    `executer` avant `fchdir`.
    """
    _exiger_verrou_dans(ancre, verrou, repertoire)
    illisible = f"repertoire d'execution illisible : {repertoire}"
    designe = _ouvrir_execution(repertoire)
    try:
        meme = os.path.samestat(
            _etat_ouvert(designe, illisible), _etat_ouvert(ancre, illisible)
        )
    except BaseException as erreur:
        _fermer_sans_masquer(designe, erreur)
        raise
    if meme:
        os.close(designe)
        return
    refus = RepertoireRemplace(f"repertoire d'execution remplace : {repertoire}")
    _fermer_sans_masquer(designe, refus)
    raise refus


def _exiger_courant_designe(repertoire: Path) -> None:
    """`RepertoireRemplace` si le repertoire courant n'a plus `repertoire` pour
    chemin, compare en octets. Appele par `executer` juste apres `fchdir`.

    `_exiger_ancre_designee` ne suit pas de lien au dernier composant seulement : un
    ancetre renomme sous un nom non UTF-8 et remplace par un lien vers lui passe, et
    le moteur demarre avec un `getcwd` que la frontiere n'a pas vu (H3-2, passe
    hostile 3 V0-3e2, mesure du relecteur pendant `--version`, non refaite ici). Le
    chemin de `getcwd` est celui du noyau, sans lien : `repertoire` l'est aussi
    (`verifier_repertoire_execution` rend le chemin resolu, lu). Un repertoire supprime
    apres `fchdir` (`rmdir` du cwd : `getcwd` en `FileNotFoundError`, errno 2,
    attrape ; mesure de la passe hostile 4, non refaite ici) est refuse de meme. Ce qui
    renomme entre ce controle et le premier `getcwd` du moteur, apres `exec`, n'est
    pas vu (mesure de la passe hostile 2 V0-3e2 : <= 0,05 s apres `exec`).
    """
    try:
        courant = os.getcwdb()
    except FileNotFoundError as erreur:
        raise RepertoireRemplace(
            f"repertoire d'execution deplace : {repertoire}"
        ) from erreur
    if courant != os.fsencode(repertoire):
        raise RepertoireRemplace(f"repertoire d'execution deplace : {repertoire}")


def preparer_lancement(
    repertoire_execution: Path,
    config_dir: Path,
    repertoire_journal: Path,
    *,
    repertoire_lecteur: Path,
    magasin: Path,
    sorties: Path,
    memoire: Path | None,
    depot: Path,
    home: Path,
    base: Mapping[str, str],
    valeurs_et_style: str,
    remote_control: bool = False,
    version_moteur: Callable[[str, Mapping[str, str], Path], str] = (
        lire_version_moteur
    ),
    lire_attributs: Callable[[Path], int] = lire_attributs_fs,
    parent_modifiable: Callable[[Path], bool] = modifiable_par_le_compte,
) -> Lancement:
    """Verifie tout, verrouille, ecrit les profils et rend de quoi executer le moteur.

    Rien n'est ecrit au journal, aucune conversation n'est effacee : appele seul, comme
    controle a blanc (`docs/EXPLOITATION.md` §2.5), il n'ouvre aucune session. La ligne
    `ouverture` et le menage sont a `executer`.

    Trois verrous : celui de l'execution de Sophia, celui du repertoire du journal
    (`verrouiller_journal`), puis celui du Lecteur, pris sans attendre ; un echec a l'un
    d'eux est un refus, et rien n'est encore ecrit hors des fichiers de verrou. Les
    verifications sont refaites sous les trois. Le profil du Lecteur s'ecrit sous son
    verrou, qui est relache avant le retour, succes ou echec : la session de Sophia ne le
    tient pas. Sur un succes, restent pris les verrous de Sophia et du journal
    (`Lancement.verrou`, `Lancement.verrou_journal`), et le repertoire d'execution reste
    ouvert dans `Lancement.ancre` : trois descripteurs, que ferme `executer`, ou a defaut
    trois `os.close`.

    L'ancre est prise des le verrou de Sophia pris, avant la revalidation : le
    repertoire doit alors contenir le fichier de verrou tenu. Apres la revalidation,
    avant les profils, le chemin doit encore designer l'ancre
    (`_exiger_ancre_designee`). Sinon `RepertoireRemplace`. Un echange suivi d'un
    retour pendant la revalidation elle-meme n'est pas vu : seule une revalidation
    par le descripteur le fermerait (docs/EXPLOITATION.md §1).

    Le magasin et les sorties sont crees s'ils manquent, rien n'y est lu
    ni ecrit. Puis le journal est exige tel que root le pose : ni son repertoire ni
    son fichier ne sont crees (`preparer_journal`, `exiger_journal_protege` ;
    `lire_attributs` et `parent_modifiable` remplacables pour les bancs). Les profils
    nomment les chemins resolus : ils se rendent apres eux ; celui de sophia seul
    porte les sorties (hook `SessionStart`, `rendre_hooks`). La version du moteur se
    lit en dernier, sous le verrou, avec l'environnement et le repertoire de la
    session (`version_moteur`, remplacable pour ne pas lancer le moteur) : profil et
    journal sont alors en place, `--version` ne trouve rien que la session ne
    trouverait. Toute version autre que `VERSION_MOTEUR_ATTENDUE` : refus. La
    confiance du dossier de Sophia (`verifier_confiance_dossier`) est exigee apres la
    premiere passe des chemins, puis de nouveau sous les verrous, apres la version du
    moteur. Le refus de cette
    revalidation arrive apres l'ecriture des profils, du magasin / des sorties et du
    journal (inevitable : `--version` d'abord) : « refus avant ecriture » ne vaut que
    pour la premiere passe.

    Tout rendu, environnement et commande construits, avant le premier verrou :
    `_exiger_transmis_utf8`, un refus si ce qui sera transmis au moteur ne s'encode
    pas en UTF-8 strict.

    `valeurs_et_style` : la section que rend `lire_valeurs_et_style`, deja lue ;
    ajoutee au prompt du profil sophia seul (`avec_valeurs_et_style`), vide : pas de
    section.

    `remote_control` : la commande porte `OPTION_REMOTE_CONTROL` (`construire_commande`) ;
    ni les profils ni l'environnement n'en dependent, ni `--version`, lance sans elle.

    `memoire` : le repertoire de memoire (`--memoire`), ou `None` (`--sans-memoire`),
    sans defaut. Donne, il est tenu a l'ecart des autres chemins resolus (disjonction,
    parent sur) et sonde apres la premiere passe des chemins, avant tout
    verrou et toute ecriture (`sonder_memoire`, lecture seule, ne le cree jamais) ;
    un refus n'a rien laisse. Des noms en doublon s'annoncent sur stderr a ce moment,
    verrou non pris (`avertir_doublons`), et le lancement continue. Le profil sophia
    porte alors le second hook `SessionStart` et le troisieme, celui de la reprise, au
    repertoire des transcriptions du config dir (`rendre_hooks`,
    `repertoire_transcriptions` ; ni exige ni cree ici, le moteur le cree) : `$` est
    donc refuse aussi dans `--config-dir`. La memoire n'entre
    pas dans la revalidation sous verrou : la sonde avertit tot, elle ne garde rien.
    Le verrou du lancement ne protege pas la memoire, que `sophia-resumer` et
    `sophia-oublier` changent sous le leur (`souvenirs.verrouiller_memoire`) a tout
    moment de la session ; le crochet la rouvre, l'exige privee et la relit a chaque
    `SessionStart`, en echec ferme signale (`crochet_claude_code._rendre_memoire`).
    """
    chemins = _verifier_chemins(
        repertoire_execution,
        repertoire_lecteur,
        config_dir,
        repertoire_journal,
        magasin,
        sorties,
        depot=depot,
        home=home,
    )
    verifier_confiance_dossier(chemins.config, execution=chemins.execution)
    reprise = None
    if memoire is not None:
        _exiger_sans_dollar((("--config-dir", chemins.config),))
        reprise = repertoire_transcriptions(chemins.config, chemins.execution)
        memoire, doublons = sonder_memoire(
            memoire,
            interdits=(
                ("--repertoire-execution", chemins.execution),
                ("--repertoire-lecteur", chemins.lecteur),
                ("--config-dir", chemins.config),
                ("--journal", chemins.journal),
                ("--magasin", chemins.magasin),
                ("--sorties", chemins.sorties),
                ("le depot", _resoudre(depot)),
                ("le home", _resoudre(home)),
            ),
        )
        avertir_doublons(doublons)
    crochet = commande_crochet()
    profil = rendre_profil(
        avec_valeurs_et_style(charger_agents(), valeurs_et_style),
        principal=AGENT_PRINCIPAL,
        commande_crochet=crochet,
        execution=chemins.execution,
        journal=chemins.journal,
        sorties=chemins.sorties,
        memoire=memoire,
        reprise=reprise,
    )
    # Sans document : toute lecture est refusee jusqu'a ce que `lancer_lecteur`
    # reecrive le profil pour le document qu'il traite (registre SL4b2, decision A2).
    profil_lecteur = rendre_profil(
        principal=PRINCIPAL_LECTEUR,
        commande_crochet=crochet,
        execution=chemins.lecteur,
        journal=chemins.journal,
        document=None,
    )
    environnement = construire_environnement(base, chemins.config)
    commande = construire_commande(environnement, remote_control=remote_control)
    _exiger_transmis_utf8(
        chemins.execution,
        commande,
        environnement,
        profils=(("profil sophia", profil), ("profil lecteur", profil_lecteur)),
        settings=profil.settings_utilisateur,
    )
    ancre: int | None = None
    verrou_journal: int | None = None
    avertissements: list[str] = []
    verrou = prendre_verrou(chemins.execution)
    try:
        ancre = _ancrer_execution(verrou, chemins.execution)
        verrou_journal = verrouiller_journal(chemins.journal)
        verrou_lecteur = prendre_verrou(chemins.lecteur)
        try:
            _revalider_sous_verrou(
                ((verrou, chemins.execution), (verrou_lecteur, chemins.lecteur)),
                chemins,
                depot=depot,
                home=home,
            )
            _exiger_ancre_designee(ancre, verrou, chemins.execution)
            ecrire_profil(
                chemins.execution,
                chemins.config,
                profil,
                avertir=avertissements.append,
            )
            ecrire_profil_lecteur(chemins.lecteur, profil_lecteur)
            preparer_repertoire_prive(chemins.magasin, argument="--magasin")
            preparer_repertoire_prive(chemins.sorties, argument="--sorties")
            preparer_journal(chemins.journal)
            exiger_journal_protege(
                chemins.journal,
                lire_attributs=lire_attributs,
                parent_modifiable=parent_modifiable,
            )
            verifier_version_moteur(
                version_moteur(commande[0], environnement, chemins.execution)
            )
            # Apres `--version`, qui lance le moteur sur ce config dir et pourrait
            # reecrire .claude.json ou settings.json (non mesure).
            verifier_confiance_dossier(chemins.config, execution=chemins.execution)
        finally:
            os.close(verrou_lecteur)
            # Apres : ecrire sur un stderr bloque tiendrait le verrou du Lecteur.
            for avertissement in avertissements:
                _avertir_config_dir(avertissement)
        # Apres `--version` et apres les avertissements : un stderr bloque les retient
        # sans limite, et settings.json peut changer pendant ce temps (mesure le
        # 2026-12-24, hors VM).
        _exiger_settings(chemins.config, profil.settings_utilisateur)
        # Dans le `try` : un echec de la construction ferme encore les trois.
        return Lancement(
            chemins.execution,
            commande,
            environnement,
            verrou,
            ancre,
            journal=chemins.journal,
            avec_memoire=memoire is not None,
            verrou_journal=verrou_journal,
            config=chemins.config,
            settings=profil.settings_utilisateur,
            memoire=memoire,
        )
    except BaseException as erreur:
        if verrou_journal is not None:
            _fermer_sans_masquer(verrou_journal, erreur)
        if ancre is not None:
            _fermer_sans_masquer(ancre, erreur)
        _fermer_sans_masquer(verrou, erreur)
        raise


def _avertir_ouverture(texte: str) -> None:
    """Sur stderr, `sophia : avertissement : journal : <texte>` ; le lancement
    continue. Au mieux, comme `_avertir_config_dir`."""
    if sys.stderr is None:
        return
    try:
        print(
            f"sophia : avertissement : journal : {texte}", file=sys.stderr, flush=True
        )
    except OSError, ValueError:
        pass


def _consigner_ouverture(lancement: Lancement) -> None:
    """Ecrit la ligne `ouverture` du lancement : avec ou sans memoire, rien d'autre
    (registre `sophia-memoire-auto`, contrat M-b, §2.1).

    Elle ouvre l'epoque ou `journal.sessions_sous_memoire` range les lignes de la session
    qui suit. Non ecrite, l'epoque precedente continue. Sous `--sans-memoire`, les textes
    de cette session pourraient alors etre rendus a une autre : `LancementRefuse`. Sous
    `--memoire`, au pire la session est ecartee a tort : un avertissement, et le
    lancement continue.

    L'attente du verrou du journal est bornee (`ATTENTE_VERROU_S`) : `ecrire` n'en a pas
    par defaut, et rien d'autre ne limite un lancement. Une ligne ecrite dont le `fsync`
    ou la fermeture echoue compte comme non ecrite (`journal.ecrire`).
    """
    try:
        ecrire_journal(
            lancement.journal,
            Entree(
                evenement=Evenement.OUVERTURE,
                session=ABSENT,
                principal=AGENT_PRINCIPAL,
                appelant=ABSENT,
                outil=ABSENT,
                classe=SansObjet.SANS_OBJET,
                verdict=Constat.CONSTATE,
                motif=None,
                mode=(
                    OUVERTURE_AVEC_MEMOIRE
                    if lancement.avec_memoire
                    else OUVERTURE_SANS_MEMOIRE
                ),
                empreinte_entree=ABSENT,
                tool_use_id=ABSENT,
            ),
            lire_attributs=lire_attributs_fd,
            attente=ATTENTE_VERROU_S,
        )
    except (JournalIndisponible, OSError) as erreur:
        # `OSError` : la fermeture du journal, que `ecrire` laisse traverser.
        cause = (
            str(erreur)
            if isinstance(erreur, JournalIndisponible)
            else type(erreur).__name__
        )
        if not lancement.avec_memoire:
            raise LancementRefuse(
                f"--sans-memoire : ouverture non consignee au journal : {cause}"
            ) from erreur
        _avertir_ouverture(
            f"ouverture non consignee ({cause}) ; cette conversation pourrait ne pas"
            " etre reprise a la suivante"
        )


# Ce que le menage a fait des oublis demandes (`demandes.coder_issues`), pour le crochet
# de reprise, qui herite de l'environnement du moteur (documente ; non mesure sur la VM) et
# le dit dans l'extrait. Le journal n'a pas de forme pour le porter, et stderr est
# recouvert par le moteur. Jamais repris de l'environnement recu
# (`construire_environnement`).
VARIABLE_MENAGE = "SOPHIA_MENAGE"
# Le moteur y range `claude-<uid>` (documentation), faute de `TMPDIR`
# (`ENVIRONNEMENT_CONSERVE`) ; le menage y efface.
TEMPORAIRE_MOTEUR = Path("/tmp")


def _avertir_menage(texte: str) -> None:
    """Sur stderr, `sophia : menage : <texte>` ; au mieux, comme
    `_avertir_config_dir`."""
    if sys.stderr is None:
        return
    try:
        print(f"sophia : menage : {texte}", file=sys.stderr, flush=True)
    except OSError, ValueError:
        pass


def _faire_menage(lancement: Lancement) -> tuple[Mapping[str, str], frozenset[int]]:
    """Efface ce que la personne a demande d'oublier (`menage.faire_menage`) et rend
    l'environnement du moteur, `VARIABLE_MENAGE` en plus s'il y a quelque chose a dire, un
    menage qui n'a pas abouti compris ; et `Bilan.a_redire`, pour `_redire_menage`.

    Rien sous `--sans-memoire` : le repertoire des souvenirs n'est pas connu, et la session
    ne recevrait pas l'annonce ; l'ouverture suivante avec memoire s'en charge. Aucune
    `Exception` n'en sort, import compris : le lancement continue. Sur stderr, des comptes
    seuls."""
    if lancement.memoire is None:
        return lancement.environnement, frozenset()
    non_fait = {
        **lancement.environnement,
        VARIABLE_MENAGE: "non_fait",  # `demandes.MENAGE_NON_FAIT` : l'import peut echouer.
    }
    try:
        from sophia.demandes import EFFACEES, coder_issues
        from sophia.menage import faire_menage

        bilan = faire_menage(
            config=lancement.config,
            encodage=repertoire_transcriptions(
                lancement.config, lancement.repertoire
            ).name,
            memoire=lancement.memoire,
            journal=lancement.journal,
            temporaire=TEMPORAIRE_MOTEUR,
            lire_attributs=lire_attributs_fd,
        )
        if bilan.souvenirs or bilan.incomplet:
            _avertir_menage(
                f"{bilan.souvenirs} souvenir(s) de conversations ecartees retire(s)"
                + (", d'autres restent, non rendus" if bilan.incomplet else "")
            )
        if bilan.echec is not None:
            _avertir_menage_echoue(bilan.echec)
        if not bilan.issues:
            return lancement.environnement, bilan.a_redire
        effacees = sum(issue in EFFACEES for _, issue in bilan.issues)
        _avertir_menage(
            f"{effacees} conversation(s) effacee(s), "
            f"{len(bilan.issues) - effacees} ecartee(s) sans etre effacee(s)"
        )
        annonce = coder_issues(bilan.issues, non_fait=bilan.echec is not None)
        return {
            **lancement.environnement,
            VARIABLE_MENAGE: annonce,
        }, bilan.a_redire
    except JournalIndisponible:
        # Rien sur stderr : `_consigner_ouverture` ecrit juste apres dans le meme journal,
        # et le dit.
        return non_fait, frozenset()
    except Exception as erreur:  # noqa: BLE001 - rien n'empeche de lancer Sophia.
        _avertir_menage_echoue(type(erreur).__name__)
        return non_fait, frozenset()


def _avertir_menage_echoue(cause: str) -> None:
    _avertir_menage(
        f"non fait ou interrompu ({cause}) ; les conversations a oublier restent ecartees"
    )


def _redire_menage(lancement: Lancement, a_redire: frozenset[int]) -> None:
    """Le moteur ne demarre pas : ce que `_faire_menage` lui donnait a dire est note pour
    l'ouverture suivante (`menage.redire_plus_tard`). Au mieux."""
    if not a_redire:
        return
    with contextlib.suppress(Exception):  # Ne masque pas le refus de lancer.
        from sophia.menage import redire_plus_tard

        redire_plus_tard(
            lancement.config,
            repertoire_transcriptions(lancement.config, lancement.repertoire).name,
            a_redire,
        )


def executer(lancement: Lancement) -> NoReturn:
    """Remplace le processus courant par le moteur, qui herite des deux verrous, celui
    de l'execution et celui du journal.

    Fait d'abord le menage (`_faire_menage`), le seul effacement definitif du lanceur :
    sous le verrou d'execution, donc sans Sophia ouverte dans ce repertoire ; apres un
    premier passage des controles qui refusent, pour ne rien effacer d'un lancement deja
    refuse ; avant la ligne `ouverture`, qui dit quelles demandes sont nouvelles. Il peut
    durer (`menage.LECTURE_MAX_S`) : les controles sont refaits apres lui. S'ils refusent,
    ou si `exec` echoue, ce qu'il avait a dire se redit a l'ouverture suivante
    (`_redire_menage`).

    Consigne ensuite l'ouverture (`_consigner_ouverture`), ici et non dans
    `preparer_lancement`, qui sert aussi de controle a blanc. Apres
    `_exiger_ancre_designee` : le verrou tenu est encore celui du repertoire, la ligne ne
    tombe pas au milieu de la session d'une autre Sophia. Avant `fchdir` et
    `_exiger_courant_designe` : l'attente du journal n'allonge pas la fenetre entre ce
    dernier controle et `exec`. Les reglages sont relus apres elle (`_exiger_settings`) :
    l'attente du verrou, ou un stderr bloque sur l'avertissement, laisse a un tiers le
    temps de les changer. Un lancement qui echoue ensuite laisse une epoque sans session,
    que le suivant clot.

    Le moteur demarre dans le repertoire ancre par `preparer_lancement`, par
    `fchdir`, jamais par chemin : s'il ne contient plus le verrou tenu ou si
    `lancement.repertoire` ne le designe plus (`_exiger_ancre_designee`), refus
    avant tout changement de repertoire. L'ancre est fermee avant `exec` (elle est
    de toute facon `O_CLOEXEC`, `ouvrir_repertoire`) : seuls les verrous sont herites.
    Apres `fchdir`, le repertoire courant doit encore avoir `lancement.repertoire`
    pour chemin (`_exiger_courant_designe`) : sinon refus, ancre et verrous fermes,
    profils deja ecrits laisses tels quels. Ce qui renomme le repertoire ou un
    ancetre entre ce controle et le premier `getcwd` du moteur,
    apres `exec`, n'est pas vu.

    `os.open` rend un descripteur ferme par `exec` : sans `os.set_inheritable`, le
    verrou tombe a `exec` (mesure le 2026-11-07, Python 3.14.7, enfant python).
    `claude` garde ouvert le descripteur recu et ne le transmet ni a un crochet, ni a
    une commande de l'outil Bash, ni a un processus que celle-ci laisse en arriere-plan :
    le verrou tombe avec lui (mesure le 2026-12-27, moteur 2.1.358, hors VM ;
    `VERSION_MOTEUR_ATTENDUE` non mesuree). Les fermetures ne sont
    atteintes que si `exec` n'a pas eu lieu. Sur un echec, elles ne masquent pas
    l'exception qui remonte (`_fermer_sans_masquer`) ; sur un succes de `fchdir`,
    un `os.close` de l'ancre qui leve reste une erreur.
    """
    a_redire: frozenset[int] = frozenset()
    try:
        try:
            _exiger_ancre_designee(
                lancement.ancre, lancement.verrou, lancement.repertoire
            )
            environnement = lancement.environnement
            if lancement.memoire is not None:
                _exiger_settings(lancement.config, lancement.settings)
                environnement, a_redire = _faire_menage(lancement)
                _exiger_ancre_designee(
                    lancement.ancre, lancement.verrou, lancement.repertoire
                )
            _consigner_ouverture(lancement)
            _exiger_settings(lancement.config, lancement.settings)
            os.fchdir(lancement.ancre)
            _exiger_courant_designe(lancement.repertoire)
        except BaseException as erreur:
            _fermer_sans_masquer(lancement.ancre, erreur)
            raise
        os.close(lancement.ancre)
        os.set_inheritable(lancement.verrou, True)
        os.set_inheritable(lancement.verrou_journal, True)
        os.execvpe(
            lancement.commande[0],
            list(lancement.commande),
            dict(environnement),
        )
    except BaseException as erreur:
        if isinstance(erreur, (LancementRefuse, OSError, KeyboardInterrupt)):
            _redire_menage(lancement, a_redire)
        _fermer_sans_masquer(lancement.verrou_journal, erreur)
        _fermer_sans_masquer(lancement.verrou, erreur)
        raise
    else:
        # Atteint seulement si un `execvpe` remplace revient sans lever (bancs).
        os.close(lancement.verrou_journal)
        os.close(lancement.verrou)


def _depot() -> Path:
    # src/sophia/lanceur.py -> racine, en installation editable (uv sync ; mesure le
    # 2026-11-07). Ailleurs ce chemin ne designe rien d'utile : le marqueur .git
    # refuse encore un depot comme repertoire d'execution, rien comme config dir.
    return Path(__file__).resolve().parents[2]


def _home() -> Path:
    # La base des comptes, pas $HOME : elle ne depend pas de l'environnement recu.
    try:
        compte = pwd.getpwuid(os.getuid())
    except KeyError as erreur:
        raise LancementRefuse("compte absent de la base des comptes") from erreur
    home = Path(compte.pw_dir)
    if not home.is_absolute():
        raise LancementRefuse(f"home inutilisable : {compte.pw_dir!r}")
    return home


# (descripteur, attribut de `sys`, mode de `open`), dans l'ordre des descripteurs.
_FLUX_STANDARD = ((0, "stdin", "r"), (1, "stdout", "w"), (2, "stderr", "w"))


def rouvrir_flux_standard() -> None:
    """Rouvre sur /dev/null, heritables, ceux des descripteurs 0, 1 et 2 qui sont
    fermes, et rend a `sys` l'objet que Python a laisse a `None`. A appeler avant
    tout `open` durable.

    Sous `sophia ... 2>&-`, Python met `sys.stderr` a `None` et le descripteur 2
    reste libre (mesure du relecteur, H2-2, passe hostile 2 V0-3e2) : un refus de
    `main`, `print(file=None)`, partait sur stdout, et le premier `os.open` durable,
    le verrou, prenait le numero 2 (`os.open` rend le plus petit libre) : le moteur
    heritait son verrou pour stderr. Un `os.open` de Python n'est pas heritable
    (PEP 446) : sans `os.set_inheritable`, le descripteur rouvert serait ferme a
    l'`exec` et le moteur retrouverait le trou. Descripteurs pris par ordre
    croissant : les plus bas etant ouverts, `os.open` rend celui qui manque ; le
    `dup2` n'est la que pour le cas contraire. L'objet rendu a `sys` ne ferme pas le
    descripteur (`closefd=False`). Ce qui est ecrit sur un flux rouvert est perdu.
    """
    for descripteur, nom, mode in _FLUX_STANDARD:
        try:
            os.fstat(descripteur)
        except OSError as erreur:
            if erreur.errno != errno.EBADF:
                raise
            ouvert = os.open(os.devnull, os.O_RDWR)
            if ouvert != descripteur:
                os.dup2(ouvert, descripteur)
                os.close(ouvert)
            os.set_inheritable(descripteur, True)
        if getattr(sys, nom) is None:
            # Sans `with` : le flux de `sys` vit jusqu'a la sortie du processus.
            flux = open(  # noqa: SIM115
                descripteur, mode, errors="backslashreplace", closefd=False
            )
            setattr(sys, nom, flux)


def _exiger_encodage_utf8() -> None:
    """`LancementRefuse` si l'encodage des fichiers de Python n'est pas UTF-8.

    Tous les refus « non UTF-8 » (`_exiger_utf8`, la frontiere) reposent sur les
    substituts `\\udcXX` qu'un octet invalide laisse sous cet encodage. Sous une
    locale ISO-8859-1, tout octet se decode : un `--config-dir` a `\\xff` allait a
    l'exec, et un chemin non ASCII valide (`sortiés`) etait ecrit dans les hooks sous
    d'autres octets que ceux verifies (H3-1, passe hostile 3 V0-3e2, mesure du
    relecteur). `C` et `POSIX` donnent UTF-8 (mode UTF-8 de Python, mesure le
    2026-11-18) ; `PYTHONUTF8=1` aussi, le jeu de la locale transmise est alors juge
    par la frontiere. Le message est en ASCII : il s'ecrit sous tout jeu de stderr
    qui etend l'ASCII.
    """
    if codecs.lookup(sys.getfilesystemencoding()).name != "utf-8":
        raise LancementRefuse("encodage des fichiers non UTF-8 (locale)")


def main(
    arguments: Sequence[str] | None = None,
    *,
    version_moteur: Callable[[str, Mapping[str, str], Path], str] = (
        lire_version_moteur
    ),
    lire_attributs: Callable[[Path], int] = lire_attributs_fs,
    parent_modifiable: Callable[[Path], bool] = modifiable_par_le_compte,
) -> int:
    # Avant argparse, qui ecrit sur stderr, et avant tout verrou.
    rouvrir_flux_standard()
    # Avant argparse aussi : l'interpreteur decode l'argv a l'amorcage, avant
    # argparse, qui le consommerait tel quel ; d'ou le refus avant lui.
    try:
        _exiger_encodage_utf8()
    except LancementRefuse as erreur:
        print(f"sophia : {erreur}", file=sys.stderr)
        return 1
    analyseur = argparse.ArgumentParser(prog="sophia", description="Lance Sophia.")
    analyseur.add_argument("--repertoire-execution", type=Path, required=True)
    analyseur.add_argument("--config-dir", type=Path, required=True)
    analyseur.add_argument("--journal", type=Path, required=True)
    analyseur.add_argument("--repertoire-lecteur", type=Path, required=True)
    analyseur.add_argument("--magasin", type=Path, required=True)
    analyseur.add_argument("--sorties", type=Path, required=True)
    analyseur.add_argument("--valeurs-et-style", type=Path, required=True)
    # L'une ou l'autre, sans defaut (cadrage expert V0-3e, comme `--valeurs-et-style`) :
    # argparse rend 2 avant tout verrou et toute ecriture si aucune ou les deux.
    avec_memoire = analyseur.add_mutually_exclusive_group(required=True)
    avec_memoire.add_argument(OPTION_MEMOIRE, type=Path)
    avec_memoire.add_argument("--sans-memoire", action="store_true")
    # Sans valeur : un nom de session donne ici est refuse par argparse (code 2).
    analyseur.add_argument(OPTION_REMOTE_CONTROL, action="store_true")
    options = analyseur.parse_args(arguments)
    try:
        # Avant tout verrou et toute ecriture : un refus ici n'a rien laisse.
        valeurs_et_style = lire_valeurs_et_style(options.valeurs_et_style)
        executer(
            preparer_lancement(
                options.repertoire_execution,
                options.config_dir,
                options.journal,
                repertoire_lecteur=options.repertoire_lecteur,
                magasin=options.magasin,
                sorties=options.sorties,
                memoire=options.memoire,
                depot=_depot(),
                home=_home(),
                base=os.environ,
                valeurs_et_style=valeurs_et_style,
                remote_control=options.remote_control,
                version_moteur=version_moteur,
                lire_attributs=lire_attributs,
                parent_modifiable=parent_modifiable,
            )
        )
    except (
        LancementRefuse,
        OSError,
        ValueError,
        MemoryError,
        RecursionError,
    ) as erreur:
        print(f"sophia : {str(erreur) or 'memoire insuffisante'}", file=sys.stderr)
        return 1
