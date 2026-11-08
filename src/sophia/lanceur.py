"""Lanceur de Sophia : genere le profil, verifie ou il tombe, cede la place au moteur.

Les verifications et la construction de la commande n'ecrivent rien : seuls
`prendre_verrou`, `ecrire_profil` et `executer` ont un effet.
"""

import argparse
import fcntl
import json
import os
import pwd
import shutil
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NoReturn, TextIO

from sophia.lecture import lire_regulier
from sophia.rendu_claude_code import ProfilRendu, rendre_profil

MARQUEURS_PROPRES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".git", ".mcp.json")
MARQUEURS_ANCETRES = (*MARQUEURS_PROPRES, ".claude")
REPERTOIRE_PROFIL = ".claude"
BOITE_ENTREE = "boite_entree"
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
# Tout ce que la racine peut porter : `.profil-*` n'y figure que par les deux restes
# que le lancement retire. Un autre nom y survivrait, a portee de lecture du moteur.
CONTENU_EXECUTION = frozenset(
    {
        REPERTOIRE_PROFIL,
        BOITE_ENTREE,
        FICHIER_VERROU,
        PROFIL_EN_CONSTRUCTION,
        PROFIL_ANCIEN,
    }
)
ECRITURE_TIERCE = 0o022
ACCES_TIERS = 0o077
# Large pour un etat de compte dedie, sans permettre d'epuiser la memoire.
TAILLE_MAX_LUE = 16 * 2**20
MOTEUR = "claude"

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
}


class LancementRefuse(Exception):
    """Une propriete exigee du repertoire d'execution ou du config dir est fausse."""


@dataclass(frozen=True)
class Lancement:
    repertoire: Path
    commande: tuple[str, ...]
    environnement: Mapping[str, str]
    verrou: int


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


def _exiger_contenu_ferme(repertoire: Path) -> None:
    """Refuse tout nom hors de `CONTENU_EXECUTION`. La boite d'entree n'est pas inspectee."""
    try:
        noms = sorted(os.listdir(repertoire))
    except FileNotFoundError, NotADirectoryError:
        return
    except OSError as erreur:
        raise LancementRefuse(f"illisible : {repertoire}") from erreur
    for nom in noms:
        if nom not in CONTENU_EXECUTION:
            raise LancementRefuse(f"contenu non prevu : {repertoire / nom}")


def verifier_repertoire_execution(repertoire: Path, *, depot: Path, home: Path) -> Path:
    """Rend `repertoire` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Refuse un repertoire qui est dans `depot` ou `home`, ou qui les contient, un
    marqueur sur lui ou un ancetre, un lien a la place de ce qu'on y genere, l'ecriture
    au groupe ou aux autres, et tout contenu hors de `CONTENU_EXECUTION`.
    """
    resolu = _resoudre(repertoire)
    for interdit in (_resoudre(depot), _resoudre(home)):
        if _dans(resolu, interdit) or _dans(interdit, resolu):
            raise LancementRefuse(f"{resolu} recoupe {interdit}")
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
    _exiger_vrai_repertoire(resolu / BOITE_ENTREE)
    _exiger_contenu_ferme(resolu)
    return resolu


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
    """Cree `chemin` et ses parents manquants, chacun en 0700 ; l'existant reste tel quel.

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
    """Cree `chemin` en 0700 ; faux si son parent manque. Un repertoire present passe."""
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
    if not _present(fichier):
        return
    try:
        etat = json.loads(_lire_regulier(fichier))
    except (OSError, ValueError, RecursionError, MemoryError) as erreur:
        raise LancementRefuse(f"illisible ou invalide : {fichier}") from erreur
    if not isinstance(etat, dict):
        raise LancementRefuse(f"illisible ou invalide : {fichier}")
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


def verifier_config_dir(
    config_dir: Path, *, execution: Path, depot: Path, settings: str
) -> Path:
    """Rend `config_dir` resolu, ou leve `LancementRefuse`. N'ecrit rien.

    Il ne recoupe ni `execution` : il porte les transcriptions et les identifiants,
    que le Lecteur atteindrait, ni `depot`. Il ne porte rien qui ajouterait du
    contexte, des capacites ou des serveurs MCP au profil, et le groupe et les autres
    n'y ecrivent pas. Un settings.json different de `settings` est refuse plutot
    qu'ecrase ou fusionne : c'est peut-etre celui d'un compte en service, et ses
    reglages n'ont pas a entrer dans le profil. Etre sous le home n'est ni exige ni
    refuse.
    """
    resolu = _resoudre(config_dir)
    for interdit in (execution, _resoudre(depot)):
        if _dans(resolu, interdit) or _dans(interdit, resolu):
            raise LancementRefuse(f"{resolu} recoupe {interdit}")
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
    """Le moteur en chemin absolu, trouve par le PATH de `environnement`. N'ecrit rien.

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
    return (moteur,)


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

    Cree `execution` s'il manque, en 0700 : le verrou y vit, il ne peut pas preceder
    cela.
    Le fichier reste vide : le Lecteur n'y trouve que son nom. Le verrou tient tant
    qu'un descripteur issu de cette ouverture reste ouvert, `os.close` le libere.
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
    """Ecrit `fichier` d'un bloc. Nom unique : le config dir n'est pas sous le verrou."""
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
    """Ecrit `profil`, sous le verrou. Le repertoire de profil est refait de zero.

    Sans cela, un fichier d'agent retire des definitions ou un reglage local pose
    a la main survivrait au rendu. La boite d'entree est creee, jamais videe. Tout ce
    qui est cree l'est en 0700 ou 0600 ; une boite preexistante garde son mode, sous
    une racine fermee aux tiers.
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
    (execution / BOITE_ENTREE).mkdir(mode=0o700, exist_ok=True)
    _creer_prive(config_dir)
    _fermer_aux_tiers(config_dir)
    _ecrire_settings(config_dir / SETTINGS_UTILISATEUR, profil.settings_utilisateur)


def _revalider_sous_verrou(
    verrou: int,
    execution: Path,
    config: Path,
    *,
    depot: Path,
    home: Path,
    settings: str,
) -> None:
    """Refait les verifications : ce qui a change depuis la premiere passe est refuse.

    `execution` et `config` sont les chemins deja resolus : ils doivent le rester, et
    le fichier verrouille doit etre celui qu'ils designent. Reduit la course sans la
    fermer : un echange apres ce controle reste possible, seuls des chemins ancres par
    `dir_fd` le fermeraient. Un `.sophia-verrou` vide peut rester la ou un echange
    d'avant la prise de verrou a envoye `prendre_verrou`.
    """
    meme_execution = verifier_repertoire_execution(execution, depot=depot, home=home)
    meme_config = verifier_config_dir(
        config, execution=execution, depot=depot, settings=settings
    )
    if (meme_execution, meme_config) != (execution, config):
        raise LancementRefuse(f"chemins changes pendant le lancement : {execution}")
    if not os.path.samestat(os.fstat(verrou), os.lstat(execution / FICHIER_VERROU)):
        raise LancementRefuse(f"verrou remplace : {execution / FICHIER_VERROU}")


def preparer_lancement(
    repertoire_execution: Path,
    config_dir: Path,
    *,
    depot: Path,
    home: Path,
    base: Mapping[str, str],
) -> Lancement:
    """Verifie tout, verrouille, ecrit le profil et rend de quoi executer le moteur.

    Sur un succes, le verrou reste pris dans `Lancement.verrou`, jusqu'a `executer`
    ou `os.close`. Les verifications sont refaites sous le verrou.
    """
    profil = rendre_profil()
    execution = verifier_repertoire_execution(
        repertoire_execution, depot=depot, home=home
    )
    config = verifier_config_dir(
        config_dir,
        execution=execution,
        depot=depot,
        settings=profil.settings_utilisateur,
    )
    environnement = construire_environnement(base, config)
    commande = construire_commande(environnement)
    verrou = prendre_verrou(execution)
    try:
        _revalider_sous_verrou(
            verrou,
            execution,
            config,
            depot=depot,
            home=home,
            settings=profil.settings_utilisateur,
        )
        ecrire_profil(execution, config, profil)
    except BaseException:
        os.close(verrou)
        raise
    return Lancement(execution, commande, environnement, verrou)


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


def main(arguments: Sequence[str] | None = None) -> int:
    analyseur = argparse.ArgumentParser(prog="sophia", description="Lance Sophia.")
    analyseur.add_argument("--repertoire-execution", type=Path, required=True)
    analyseur.add_argument("--config-dir", type=Path, required=True)
    options = analyseur.parse_args(arguments)
    try:
        executer(
            preparer_lancement(
                options.repertoire_execution,
                options.config_dir,
                depot=_depot(),
                home=_home(),
                base=os.environ,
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
