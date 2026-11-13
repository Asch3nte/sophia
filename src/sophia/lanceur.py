"""Lanceur de Sophia : rend les profils, verifie ou ils tombent, cede la place au
moteur.

Deux repertoires d'execution : celui de Sophia, ou le moteur est lance, et celui du
Lecteur, qui porte son profil et la boite d'entree (registre V0-2b2b, D5, D11). Le
magasin et les sorties vivent hors des deux. Les verifications et la construction de
la commande n'ecrivent rien : seuls `prendre_verrou`, `ecrire_profil`,
`ecrire_profil_lecteur`, `preparer_repertoire_prive`, `preparer_journal`,
`lire_version_moteur` (qui lance le moteur) et `executer` ont un effet.
"""

import argparse
import fcntl
import json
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
from pathlib import Path, PurePosixPath
from typing import NoReturn, TextIO

from sophia.agents import AGENT_PRINCIPAL, PRINCIPAL_LECTEUR
from sophia.journal import FICHIER as FICHIER_JOURNAL
from sophia.journal import (
    FS_APPEND_FL,
    FS_IOC_GETFLAGS,  # noqa: F401 - reexporte (bancs)
    lire_attributs_fd,
)
from sophia.lecture import lire_regulier
from sophia.rendu_claude_code import (
    MODULE_CROCHET,
    ProfilRendu,
    rendre_profil,
    rendre_settings_utilisateur,
)
from sophia.repertoires import (
    ACCES_TIERS,
    BOITE_ENTREE,
    ECRITURE_TIERCE,
    exiger_repertoire_prive,
    ouvrir_repertoire,
)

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
MOTEUR = "claude"
# La seule version acceptee : la derniere mesuree sur la VM (2026-11-10). Une autre,
# superieure comprise, arrete tout lancement : le comportement de `onFailure`, des
# crochets et des reglages geres n'est garanti que par la mesure. Mise a jour du
# moteur : mesurer, puis relever cette constante (docs/EXPLOITATION.md §3.2).
VERSION_MOTEUR_ATTENDUE = (2, 1, 322)
_VERSION = re.compile(r"([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?: .*)?", re.ASCII)
# `<moteur> --version` : borne en temps et en octets, la sortie attendue tient en une
# ligne courte (« 2.1.319 (Claude Code) », mesure le 2026-11-08).
DELAI_VERSION_S = 5.0
SORTIE_VERSION_MAX = 256

ENVIRONNEMENT_CONSERVE = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "TERM",
        "TMPDIR",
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


class LancementRefuse(Exception):
    """Une propriete exigee du repertoire d'execution ou du config dir est fausse."""


@dataclass(frozen=True)
class Lancement:
    repertoire: Path
    commande: tuple[str, ...]
    environnement: Mapping[str, str]
    verrou: int


def _cause(erreur: OSError) -> str:
    """La cause d'une `OSError`, sans son `filename` : un niveau cree en chemin peut
    nommer ce que le message n'a pas a porter."""
    return erreur.strerror or type(erreur).__name__


def _resoudre(chemin: Path) -> Path:
    try:
        return chemin.resolve()
    except (OSError, RuntimeError) as erreur:
        raise LancementRefuse(f"chemin irresolvable : {chemin}") from erreur


def _present(chemin: Path) -> bool:
    """Vrai si `chemin` existe, meme lien casse. Illisible compte comme present."""
    try:
        os.lstat(chemin)
    except FileNotFoundError, NotADirectoryError:
        return False
    except OSError:
        return True
    return True


def _dans(chemin: Path, racine: Path) -> bool:
    return chemin == racine or racine in chemin.parents


def _exiger_disjoint(resolu: Path, interdits: Iterable[Path]) -> None:
    """Refuse `resolu` egal a l'un des `interdits`, dedans, ou qui le contient.

    Tous deja resolus.
    """
    for interdit in interdits:
        if _dans(resolu, interdit) or _dans(interdit, resolu):
            raise LancementRefuse(f"{resolu} recoupe {interdit}")


type _Ascendance = tuple[tuple[tuple[int, int], tuple[str, ...]], ...]


def _ascendance(resolu: Path, argument: str) -> _Ascendance:
    """(st_dev, st_ino) de `resolu` et de chacun de ses ancetres presents, chacun avec
    les noms qui y menent a `resolu`. Liens suivis : `resolu` n'en porte plus."""
    niveaux = []
    for niveau in (resolu, *resolu.parents):
        try:
            etat = os.stat(niveau)
        except FileNotFoundError, NotADirectoryError:
            continue
        except OSError as erreur:
            raise LancementRefuse(
                f"{argument} : illisible : {niveau} ({_cause(erreur)})"
            ) from erreur
        niveaux.append(((etat.st_dev, etat.st_ino), resolu.parts[len(niveau.parts) :]))
    return tuple(niveaux)


def _prefixes(suite: tuple[str, ...], autre: tuple[str, ...]) -> bool:
    return suite[: len(autre)] == autre or autre[: len(suite)] == suite


def _exiger_disjoint_par_identite(
    argument: str,
    resolu: Path,
    interdits: Iterable[tuple[str, Path]],
) -> None:
    """Refuse `resolu` s'il recoupe l'un des `interdits` sous un autre nom.

    Complete `_exiger_disjoint`, qui compare le texte resolu : `resolve` ne suit que
    les liens (passe adverse 2 SL4a1, C3-1, q2_alias.py et q2_casefold.py). Par
    identite : un meme repertoire present (st_dev, st_ino) dans les deux ascendances,
    d'ou les noms restants de l'un prolongent ceux de l'autre ; cela voit la casse
    quand l'un des noms existe, et un `mount --bind` de l'interdit ou d'un de ses
    ancetres.

    Non fermes (decision de la personne, 2026-11-10, registre sophia-v0-2b2b) : les
    alias par montage d'un descendant de l'interdit, l'empilement de montages, la
    casse dont aucun nom n'existe, overlay et FUSE. Hors frontiere : ils supposent
    root ou l'operateur. Un montage pose apres ce controle n'est pas vu.
    """
    ascendance = _ascendance(resolu, argument)
    for nom, interdit in interdits:
        if any(
            identite == autre_identite and _prefixes(suite, autre_suite)
            for identite, suite in ascendance
            for autre_identite, autre_suite in _ascendance(interdit, argument)
        ):
            raise LancementRefuse(
                f"{argument} : {resolu} recoupe {interdit} ({nom}) sous un autre nom "
                "(casse ou montage de l'interdit ou d'un ancetre)"
            )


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


def verifier_disjoint(
    argument: str, repertoire: Path, *, interdits: Iterable[tuple[str, Path]]
) -> Path:
    """Rend `repertoire` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Pour un repertoire qu'un autre module tient a l'ecart de ceux du lancement (la
    quarantaine du vidage, B9) : il ne recoupe aucun des `interdits` (nom, chemin),
    resolus ici, ni par le texte resolu (`_exiger_disjoint`), ni sous un autre nom
    (`_exiger_disjoint_par_identite`, memes limites). Le message porte les chemins.
    """
    resolu = _resoudre(repertoire)
    nommes = tuple((nom, _resoudre(interdit)) for nom, interdit in interdits)
    _exiger_disjoint(resolu, (interdit for _, interdit in nommes))
    _exiger_disjoint_par_identite(argument, resolu, nommes)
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


def verifier_config_dir(
    config_dir: Path, *, execution: Path, lecteur: Path, depot: Path, settings: str
) -> Path:
    """Rend `config_dir` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Il porte les transcriptions et les identifiants : il ne recoupe ni `execution` ni
    `lecteur`, les repertoires d'execution des deux sessions, deja resolus, ni `depot`.
    Il ne porte rien qui ajouterait du contexte, des capacites ou des serveurs MCP au
    profil, et le groupe et les autres n'y ecrivent pas. Un settings.json different de `settings` est refuse plutot
    qu'ecrase ou fusionne : c'est peut-etre celui d'un compte en service, et ses
    reglages n'ont pas a entrer dans le profil. Etre sous le home n'est ni exige ni
    refuse.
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
    fichier = resolu / SETTINGS_UTILISATEUR
    if _present(fichier):
        try:
            existant = _lire_regulier(fichier)
        except (OSError, ValueError, MemoryError) as erreur:
            raise LancementRefuse(
                f"reglages illisibles : {fichier} ; donner un config dir dedie a "
                "Sophia, ou deplacer ce fichier s'il ne sert a aucun compte "
                "(le lancement le recree)"
            ) from erreur
        if existant != settings:
            raise LancementRefuse(
                f"reglages differents du profil : {fichier} ; donner un config dir "
                "dedie a Sophia, ou deplacer ce fichier s'il ne sert a aucun compte "
                "(le lancement le recree)"
            )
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
    if not _present(journal):
        raise LancementRefuse(
            f"repertoire du journal absent : {journal} ; root doit le creer, au "
            "compte de Sophia en 0700, avec son journal.jsonl en ajout seul : le "
            "lanceur ne le cree pas"
        )
    _exiger_vrai_repertoire(journal)
    _fermer_aux_tiers(journal)
    if os.lstat(journal).st_uid != os.geteuid():
        raise LancementRefuse(f"journal d'un autre compte : {journal}")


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
    if not sys.executable or not os.path.isabs(sys.executable):
        raise LancementRefuse(f"interpreteur introuvable : {sys.executable!r}")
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


def construire_commande(environnement: Mapping[str, str]) -> tuple[str, ...]:
    """Le moteur en chemin absolu et resolu, trouve par le PATH de `environnement`.

    N'ecrit rien. Le chemin rendu est celui de `os.path.realpath` (liens suivis,
    installeur natif : `~/.local/bin/claude` -> `versions/X`) : `--version` et `exec`
    visent ainsi le meme fichier, un lien qui bascule entre les deux ne change rien
    (repro faux moteur de la passe adverse 1, registre ; `argv[0]` devient le nom
    du fichier versionne, effet sur le moteur non mesure).

    Resolu ici, avant `chdir`, et sans aucune entree relative : `execvpe` essaierait
    une entree vide dans le repertoire courant (mesure le 2026-11-07, PATH
    ":/nonexistent"), soit le repertoire d'execution. Une entree absolue inscriptible
    par un tiers n'est pas detectee. Aucun argument transmis : une option pourrait
    defaire les reglages rendus.
    """
    chemin = environnement.get("PATH", "")
    if not all(os.path.isabs(entree) for entree in chemin.split(os.pathsep)):
        raise LancementRefuse(f"PATH absent ou a entree relative : {chemin!r}")
    moteur = shutil.which(MOTEUR, path=chemin)
    if moteur is None:
        raise LancementRefuse(f"{MOTEUR} introuvable dans le PATH : {chemin!r}")
    return (os.path.realpath(moteur),)


def _verrouiller(descripteur: int, chemin: Path) -> None:
    try:
        fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as erreur:
        raise LancementRefuse(
            f"une session tient deja {chemin.parent} : attendre sa fin, ou donner "
            "un autre repertoire d'execution"
        ) from erreur
    etat = os.fstat(descripteur)
    if not stat.S_ISREG(etat.st_mode) or etat.st_size != 0:
        raise LancementRefuse(f"verrou qui n'est pas un fichier vide : {chemin}")


def prendre_verrou(execution: Path) -> int:
    """Prend le verrou d'une session sur `execution` et rend son descripteur.

    Sert aux deux repertoires d'execution, celui de Sophia et celui du Lecteur. Cree
    `execution` s'il manque, en 0700 : le verrou y vit, il ne peut pas preceder cela.
    Le fichier reste vide : la session qui y tourne n'y trouve que son nom. Le verrou
    tient tant qu'un descripteur issu de cette ouverture reste ouvert, `os.close` le
    libere.
    Refuse aussi une seconde prise dans le meme processus (mesure le 2026-11-07).
    """
    _creer_prive(execution)
    chemin = execution / FICHIER_VERROU
    drapeaux = os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        descripteur = os.open(chemin, drapeaux, 0o600)
    except OSError as erreur:
        raise LancementRefuse(f"verrou inutilisable : {chemin}") from erreur
    try:
        _verrouiller(descripteur, chemin)
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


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


def _ecrire_sur_disque(sortie: TextIO, contenu: str) -> None:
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


def _ecrire_settings(fichier: Path, contenu: str) -> None:
    """Ecrit `fichier` d'un bloc. Nom unique : le config dir est hors verrou."""
    descripteur, temporaire = tempfile.mkstemp(prefix=".settings-", dir=fichier.parent)
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8") as sortie:
            _ecrire_sur_disque(sortie, contenu)
        os.replace(temporaire, fichier)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def _fermer_aux_tiers(repertoire: Path) -> None:
    """Retire au groupe et aux autres ce que `repertoire` leur laisse en lecture.

    Corrige plutot que refuse : 0755 est ce que laisse `install -d`, et le geste ne
    perd rien. Rien a faire en 0700 ; sur un repertoire d'un autre compte, `OSError`.
    """
    mode = stat.S_IMODE(os.stat(repertoire).st_mode)
    if mode & ACCES_TIERS:
        os.chmod(repertoire, mode & ~ACCES_TIERS)


def ecrire_profil(execution: Path, config_dir: Path, profil: ProfilRendu) -> None:
    """Ecrit le profil de Sophia, sous le verrou.

    Le repertoire de profil est refait de zero : sans cela, un fichier d'agent retire des definitions ou un reglage local pose
    a la main survivrait au rendu. Aucune boite d'entree : elle est chez le Lecteur
    (`ecrire_profil_lecteur`). Tout ce qui est cree l'est en 0700 ou 0600.
    """
    if (config_dir / SETTINGS_UTILISATEUR).is_symlink():
        raise LancementRefuse(f"lien symbolique : {config_dir / SETTINGS_UTILISATEUR}")
    fichiers = {
        _sous_profil(relatif): contenu
        for relatif, contenu in profil.fichiers_execution.items()
    }
    _creer_prive(execution)
    _fermer_aux_tiers(execution)
    _remplacer_profil(execution, fichiers)
    _creer_prive(config_dir)
    _fermer_aux_tiers(config_dir)
    _ecrire_settings(config_dir / SETTINGS_UTILISATEUR, profil.settings_utilisateur)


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
    settings: str,
) -> _Chemins:
    """Resout et verifie les six chemins, ou leve `LancementRefuse`. N'ecrit rien.

    Les deux repertoires d'execution sont disjoints ; le magasin ne recoupe ni eux,
    ni le config dir, ni le journal, ni `depot`, ni `home` ; les sorties pas davantage,
    ni le magasin. Chaque disjonction se verifie par le texte resolu, puis sous un
    autre nom (`_exiger_disjoint_par_identite`). Le parent des deux repertoires
    d'execution, du magasin et des sorties n'est modifiable que par root ou ce compte
    (`_exiger_parent_sur`) ; celui du journal a sa propre garde
    (`exiger_journal_protege`).
    """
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
        settings=settings,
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


class VerrouRemplace(LancementRefuse):
    """Le fichier de verrou d'un repertoire d'execution n'est plus celui qu'on tient."""


def _revalider_sous_verrou(
    verrous: Iterable[tuple[int, Path]],
    chemins: _Chemins,
    *,
    depot: Path,
    home: Path,
    settings: str,
) -> None:
    """Refait les verifications : ce qui a change depuis la premiere passe est refuse.

    `chemins` sont les chemins deja resolus : ils doivent le rester, et chaque
    fichier verrouille doit etre celui que son repertoire d'execution designe :
    `verrous` porte les paires (descripteur, repertoire d'execution), les deux
    sessions au lancement de Sophia ; un verrou qui n'est plus le fichier designe
    leve `VerrouRemplace` (`_exiger_verrou_designe`, que le lancement du Lecteur
    appelle a part, sans paire ici, pour classer aussi un verrou supprime). Reduit
    la course sans la fermer : un echange apres ce controle reste possible, seuls des
    chemins ancres par `dir_fd` le fermeraient. Un `.sophia-verrou` vide peut rester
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
        settings=settings,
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


def preparer_lancement(
    repertoire_execution: Path,
    config_dir: Path,
    repertoire_journal: Path,
    *,
    repertoire_lecteur: Path,
    magasin: Path,
    sorties: Path,
    depot: Path,
    home: Path,
    base: Mapping[str, str],
    version_moteur: Callable[[str, Mapping[str, str], Path], str] = (
        lire_version_moteur
    ),
    lire_attributs: Callable[[Path], int] = lire_attributs_fs,
    parent_modifiable: Callable[[Path], bool] = modifiable_par_le_compte,
) -> Lancement:
    """Verifie tout, verrouille, ecrit les profils et rend de quoi executer le moteur.

    Deux verrous : celui de l'execution de Sophia, puis celui du Lecteur, pris sans
    attendre ; un echec a l'un ou l'autre est un refus. Les verifications sont refaites
    sous les deux. Le profil du Lecteur s'ecrit sous son verrou, qui est relache avant
    le retour, succes ou echec : la session de Sophia ne le tient pas. Sur un succes,
    seul le verrou de Sophia reste pris dans `Lancement.verrou`, jusqu'a `executer` ou
    `os.close`. Le magasin et les sorties sont crees s'ils manquent, rien n'y est lu
    ni ecrit. Puis le journal est exige tel que root le pose : ni son repertoire ni
    son fichier ne sont crees (`preparer_journal`, `exiger_journal_protege` ;
    `lire_attributs` et `parent_modifiable` remplacables pour les bancs). Les profils
    nomment les chemins resolus : ils se rendent apres eux. La version du moteur se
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
        settings=rendre_settings_utilisateur(),
    )
    verifier_confiance_dossier(chemins.config, execution=chemins.execution)
    crochet = commande_crochet()
    profil = rendre_profil(
        principal=AGENT_PRINCIPAL,
        commande_crochet=crochet,
        execution=chemins.execution,
        journal=chemins.journal,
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
    commande = construire_commande(environnement)
    verrou = prendre_verrou(chemins.execution)
    try:
        verrou_lecteur = prendre_verrou(chemins.lecteur)
        try:
            _revalider_sous_verrou(
                ((verrou, chemins.execution), (verrou_lecteur, chemins.lecteur)),
                chemins,
                depot=depot,
                home=home,
                settings=profil.settings_utilisateur,
            )
            ecrire_profil(chemins.execution, chemins.config, profil)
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
            # reecrire .claude.json (non mesure).
            verifier_confiance_dossier(chemins.config, execution=chemins.execution)
        finally:
            os.close(verrou_lecteur)
    except BaseException:
        os.close(verrou)
        raise
    return Lancement(chemins.execution, commande, environnement, verrou)


def executer(lancement: Lancement) -> NoReturn:
    """Remplace le processus courant par le moteur, qui herite du verrou.

    `os.open` rend un descripteur ferme par `exec` : sans `os.set_inheritable`, le
    verrou tombe a `exec` (mesure le 2026-11-07, Python 3.14.7, enfant python : le
    comportement de `claude` lui-meme n'est pas verifie). `finally` n'est atteint
    que si `exec` n'a pas eu lieu.
    """
    try:
        os.chdir(lancement.repertoire)
        os.set_inheritable(lancement.verrou, True)
        os.execvpe(
            lancement.commande[0],
            list(lancement.commande),
            dict(lancement.environnement),
        )
    finally:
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


def main(
    arguments: Sequence[str] | None = None,
    *,
    version_moteur: Callable[[str, Mapping[str, str], Path], str] = (
        lire_version_moteur
    ),
    lire_attributs: Callable[[Path], int] = lire_attributs_fs,
    parent_modifiable: Callable[[Path], bool] = modifiable_par_le_compte,
) -> int:
    analyseur = argparse.ArgumentParser(prog="sophia", description="Lance Sophia.")
    analyseur.add_argument("--repertoire-execution", type=Path, required=True)
    analyseur.add_argument("--config-dir", type=Path, required=True)
    analyseur.add_argument("--journal", type=Path, required=True)
    analyseur.add_argument("--repertoire-lecteur", type=Path, required=True)
    analyseur.add_argument("--magasin", type=Path, required=True)
    analyseur.add_argument("--sorties", type=Path, required=True)
    options = analyseur.parse_args(arguments)
    try:
        executer(
            preparer_lancement(
                options.repertoire_execution,
                options.config_dir,
                options.journal,
                repertoire_lecteur=options.repertoire_lecteur,
                magasin=options.magasin,
                sorties=options.sorties,
                depot=_depot(),
                home=_home(),
                base=os.environ,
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
