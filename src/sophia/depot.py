"""Depot d'un document dans la boite d'entree, par la personne, hors du modele.

`sophia-deposer --repertoire-execution <lecteur> -- <fichier>`, lance sous le compte
de Sophia. La boite d'entree vit dans le repertoire d'execution du Lecteur, celui que
le lanceur recoit par `--repertoire-lecteur` (registre V0-2b2b, D5, D14) : c'est lui
qu'on passe ici, pas celui de Sophia, qui n'a pas de boite. Aucun outil rendu au
moteur ne le lance : le modele n'a ni Bash ni ecriture (`rendu_claude_code`). Le
document prend le nom `<sha256>.<extension>`, l'extension deduite du contenu
(`document`) ; le nom d'origine n'est ecrit nulle part, ni dans la boite, ni sur
stdout, ni dans les messages d'erreur ; l'echo des arguments d'`argparse` est coupe
(`_Analyseur.error`).

Publication : le contenu s'ecrit dans un fichier sans nom (`O_TMPFILE`) du
repertoire d'execution du Lecteur, donc hors de la boite et invisible tant qu'il
n'est pas publie, puis se lie dans la boite sous son nom. `link` echoue sur un nom
present (`EEXIST`, mesure le 2026-11-09) : rien n'est jamais ecrase. Un document
deja depose est verifie (regulier, nlink 1, 0400, empreinte egale au nom) : conforme,
c'est un succes sans reecriture ; sinon, un refus qui ne touche a rien. Un depot
interrompu ne laisse aucun nom, ni dans la boite ni dans le repertoire d'execution,
dont le lanceur refuse tout contenu non prevu (`lanceur._exiger_contenu_ferme`).
"""

import argparse
import errno
import os
import signal
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn, TextIO

from sophia.document import (
    LONGUEUR_EMPREINTE,
    TAILLE_MAX_DOCUMENT,
    empreinte_descripteur,
    nom_document,
)
from sophia.lecture import lire_octets_regulier
from sophia.repertoires import (
    BOITE_ENTREE,
    ecrire_tout,
    exiger_repertoire_prive,
    ouvrir_repertoire,
)

MODE_DOCUMENT = 0o400
MESSAGE_PRESENT = "un document de ce nom est deja present et n'est pas conforme"


class DepotRefuse(Exception):
    """Le depot n'a pas eu lieu. Le message ne porte ni chemin ni nom d'origine."""


def _exiger_boite(descripteur: int) -> None:
    """Refuse une boite qui n'est pas un repertoire du compte, ferme aux tiers."""
    exiger_repertoire_prive(descripteur, "boite d'entree", DepotRefuse)


def document_conforme(boite: int, nom: str) -> bool:
    """Vrai si `nom`, dans `boite`, est le document qu'il annonce. N'ecrit rien.

    Regulier, nlink 1, mode 0400 et sha256 du contenu egal aux 64 hex du nom, sur un
    descripteur ouvert sans suivre de lien : ce que la politique exigera a la lecture
    (`politique._empreinte_conforme`). Faux seulement sur une alteration attestee :
    etat non conforme (lien, non regulier, autre mode, plusieurs liens), contenu
    au-dela de `TAILLE_MAX_DOCUMENT` ou empreinte fausse. Une ouverture en echec
    est attestee par l'etat du nom, lu sans suivre de lien (un lien donne `ELOOP`
    a l'ouverture, un mode 0000 `EACCES` hors root : mesure le 2026-11-10) ;
    sinon elle remonte (`OSError`, dont `FileNotFoundError` pour un nom absent),
    comme une lecture en echec. Partage par le depot et le lancement du Lecteur,
    qui distingue l'alteration de la panne.
    """
    try:
        descripteur = os.open(
            nom,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=boite,
        )
    except FileNotFoundError:
        raise
    except OSError:
        if not _etat_conforme(os.stat(nom, dir_fd=boite, follow_symlinks=False)):
            return False
        raise
    try:
        if not _etat_conforme(os.fstat(descripteur)):
            return False
        try:
            empreinte = empreinte_descripteur(descripteur, TAILLE_MAX_DOCUMENT)
        except ValueError:
            return False
    finally:
        os.close(descripteur)
    return empreinte == nom[:LONGUEUR_EMPREINTE]


def _etat_conforme(etat: os.stat_result) -> bool:
    return (
        stat.S_ISREG(etat.st_mode)
        and etat.st_nlink == 1
        and stat.S_IMODE(etat.st_mode) == MODE_DOCUMENT
    )


def _exiger_present_conforme(boite: int, nom: str) -> None:
    """Refuse un `nom` deja present qui n'est pas le document qu'il annonce
    (`document_conforme`). Rien n'est touche : le fichier present n'est ni corrige
    ni retire."""
    try:
        conforme = document_conforme(boite, nom)
    except OSError as erreur:
        raise DepotRefuse(MESSAGE_PRESENT) from erreur
    if not conforme:
        raise DepotRefuse(MESSAGE_PRESENT)


def _publier(execution: int, boite: int, nom: str, contenu: bytes) -> None:
    """Lie dans `boite`, sous `nom`, un fichier 0400 qui porte `contenu`.

    Un `nom` deja present n'est jamais ecrase : il est verifie
    (`_exiger_present_conforme`), puis la boite est synchronisee comme apres un lien.
    Si la synchronisation de la boite echoue apres un lien reussi, le nom publie est
    retire avant le refus : un depot refuse ne laisse pas de nom. `EXDEV` (boite sur
    un autre systeme de fichiers que le repertoire d'execution) et `EOPNOTSUPP`
    (`O_TMPFILE` non pris en charge) remontent en `OSError` : refus, rien n'est
    publie.
    """
    temporaire = os.open(
        ".", os.O_TMPFILE | os.O_WRONLY | os.O_CLOEXEC, MODE_DOCUMENT, dir_fd=execution
    )
    publie = True
    try:
        ecrire_tout(temporaire, contenu)
        os.fchmod(temporaire, MODE_DOCUMENT)
        os.fsync(temporaire)
        try:
            # Un O_TMPFILE se lie par /proc avec `follow_symlinks` (AT_SYMLINK_FOLLOW) :
            # mesure le 2026-11-09 sur tmpfs, ouvert sans O_EXCL, puis le 2026-11-10
            # sur la VM (/srv/sophia/lecteur, Python 3.14.10) : `os.link` avec
            # `dst_dir_fd` passe par linkat. Sans `dst_dir_fd`, EXDEV sous CPython <= 3.13
            # (3.12.14) ; sous 3.14.7, `os.link` suit le lien meme sans (mesure de la
            # passe adverse 1) : on passe `dst_dir_fd` dans tous les cas.
            os.link(
                f"/proc/self/fd/{temporaire}",
                nom,
                dst_dir_fd=boite,
                follow_symlinks=True,
            )
        except FileExistsError:
            publie = False
    finally:
        os.close(temporaire)
    if not publie:
        _exiger_present_conforme(boite, nom)
    try:
        os.fsync(boite)
    except OSError as erreur:
        if not publie:
            raise
        try:
            os.unlink(nom, dir_fd=boite)
        except OSError:
            raise DepotRefuse(
                "synchronisation de la boite en echec, retrait du depot en echec"
            ) from erreur
        raise DepotRefuse("synchronisation de la boite en echec, depot retire") from (
            erreur
        )


def deposer(source: Path, execution: Path) -> str:
    """Depose `source` dans la boite de `execution` ; rend le nom du document.

    `execution` est le repertoire d'execution du Lecteur, qui porte la boite.
    Leve `DepotRefuse`, `OSError`, `ValueError` ou `MemoryError`. `source` est lue
    bornee a `TAILLE_MAX_DOCUMENT` (un lien vers un fichier regulier passe : c'est la
    personne qui la designe).
    """
    try:
        contenu = lire_octets_regulier(source, TAILLE_MAX_DOCUMENT)
    except ValueError as erreur:
        raise DepotRefuse("source : pas un fichier regulier, ou trop grande") from (
            erreur
        )
    nom = nom_document(contenu)
    if nom is None:
        raise DepotRefuse("type non admis (PDF, PNG, JPEG ou texte UTF-8)")
    repertoire = ouvrir_repertoire(execution.resolve(strict=True))
    try:
        boite = ouvrir_repertoire(BOITE_ENTREE, dir_fd=repertoire)
        try:
            _exiger_boite(boite)
            _publier(repertoire, boite, nom, contenu)
        finally:
            os.close(boite)
    finally:
        os.close(repertoire)
    return nom


class _ArgumentsInvalides(Exception):
    """Levee par `_Analyseur.error` : `main` en fait le code 2, sans le message d'argparse."""


class _Analyseur(argparse.ArgumentParser):
    """`argparse` echoue sans recopier les arguments recus (chemin, nom d'origine).

    Ni aide (`-h` sortirait 0 sans depot), ni abreviation d'option, ni option
    repetee : un nom d'origine choisi par un tiers, passe sans `--`, ne peut ni
    se faire passer pour une option ni redefinir `--repertoire-execution`
    (passe adverse 1 de V0-2b1, PA1-1, scripts a1-a1d). Le mode d'emploi met
    `--` avant le fichier : alors tout ce qui suit est le fichier, meme s'il
    commence par `-` (argparse, mesure a1_aide.sh : avec `--`, ENOENT / code 1).
    """

    def __init__(self, **options: object) -> None:
        super().__init__(add_help=False, allow_abbrev=False, **options)  # type: ignore[arg-type]

    def error(self, message: str) -> NoReturn:
        raise _ArgumentsInvalides


class _UneFois(argparse.Action):
    """Refuse une option donnee deux fois (le code 2 de `_Analyseur.error`)."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error("option repetee")
        setattr(namespace, self.dest, values)


def _flux_perdu(flux: TextIO | None) -> None:
    """Detourne le descripteur de `flux` vers `os.devnull` : le flush final ne leve pas.

    Meme geste que `crochet_claude_code._flux_perdu`, copie plutot qu'importee : le
    crochet tire le journal et les agents, que le depot n'a pas a charger. Sans lui,
    un tampon non vide sur un tube rompu ou `/dev/full` fait dire a l'interpreteur
    « Exception ignored » et sortir en 120 (passe adverse 1, PA1-2, a5_tube.sh).
    `flux` vaut `None` si le descripteur etait ferme au lancement : rien a faire.
    """
    if flux is None:
        return
    try:
        sortie = flux.fileno()
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sortie)
        finally:
            if devnull != sortie:
                os.close(devnull)
    except Exception:  # noqa: BLE001, S110 - au mieux : le code de sortie est 1.
        pass


def _sortir(message: str, code: int) -> int:
    """Rend `code` apres avoir ecrit `message` sur stderr, au mieux, jamais sur stdout.

    Seul point de sortie des messages (passe adverse 2, PA2-1 et PA2-2) : stderr
    `None` (ferme au lancement), rompu, plein ou interrompu ne change pas le code, et
    `print(file=None)` n'est pas utilise, qui ecrit sur stdout (mesure b3.sh a). Rien
    n'est detourne ici : un banc qui appelle `main` garde ses flux (passe adverse 3,
    PA3-3) ; c'est `point_d_entree` qui detourne.
    """
    if sys.stderr is not None:
        try:
            sys.stderr.write(message + "\n")
            sys.stderr.flush()
        except BaseException:  # noqa: BLE001, S110 - au mieux : le code porte l'echec.
            pass
    return code


def _annoncer(nom: str) -> None:
    """Ecrit `nom` sur le descripteur 1, sans `sys.stdout` ni son tampon.

    `print` sous `PYTHONUNBUFFERED` passe par un `FileIO` dont `write` rend `None` sur
    `EAGAIN`, que `TextIOWrapper` ignore : rc 0 sans nom (passe adverse 3, PA3-1,
    c5_unbuffered.py). `os.write` leve `BlockingIOError` sur `EAGAIN` (mesure c5,
    correctifs H1-H3) ; une ecriture courte est reprise, et l'ecriture suivante qui
    echoue leve. Un descripteur 1 ferme leve `EBADF`.
    """
    reste = memoryview(f"{nom}\n".encode("ascii"))
    while reste:
        ecrit = os.write(1, reste)
        if ecrit <= 0:
            raise OSError(errno.EIO, "ecriture nulle")
        reste = reste[ecrit:]


def _executer(arguments: Sequence[str] | None) -> int:
    analyseur = _Analyseur(
        prog="sophia-deposer",
        description="Depose un document dans la boite d'entree de Sophia.",
    )
    analyseur.add_argument(
        "--repertoire-execution",
        required=True,
        action=_UneFois,
        help="repertoire d'execution du Lecteur, qui porte la boite d'entree",
    )
    analyseur.add_argument("fichier", type=Path)
    options = analyseur.parse_args(arguments)
    # `Path('')` vaut `Path('.')` : une variable vide designerait le repertoire
    # courant (passe adverse 2, PA2-3, b1_argv.py « vide= »).
    if not options.repertoire_execution or not os.path.isabs(
        options.repertoire_execution
    ):
        analyseur.error("repertoire d'execution vide ou relatif")
    try:
        nom = deposer(options.fichier, Path(options.repertoire_execution))
    except DepotRefuse as erreur:
        message = str(erreur)
    except OSError as erreur:
        # Le texte d'une OSError porte le chemin : seul le nom de l'erreur sort.
        message = f"erreur systeme {errno.errorcode.get(erreur.errno, '?')}"
    except ValueError, MemoryError, RecursionError, RuntimeError:
        # RuntimeError : boucle de liens a la resolution, selon la version de Python.
        message = "refus"
    else:
        # Le depot est fait ; seule l'annonce du nom peut echouer (stdout ferme,
        # rompu, plein, non bloquant plein, SIGINT pendant une ecriture bloquee).
        try:
            _annoncer(nom)
        except BaseException:  # noqa: BLE001 - nom non rendu : code 1, depot fait.
            return _sortir(
                "sophia-deposer : sortie standard indisponible, nom non rendu", 1
            )
        return 0
    return _sortir(f"sophia-deposer : {message}", 1)


def main(arguments: Sequence[str] | None = None) -> int:
    """Depose et annonce ; rend 0 (nom ecrit sur le descripteur 1), 1 ou 2.

    Un seul cadre : toute exception, `KeyboardInterrupt` et `SystemExit` compris, sort
    par `_sortir`. Arguments invalides : 2 ; tout le reste : 1, que le depot soit fait
    ou non (SIGINT pendant le depot ou l'annonce, passe adverse 3, PA3-2). Ne touche ni
    aux descripteurs ni aux signaux : un banc l'appelle en processus sans perdre ses
    flux (PA3-3). La sortie du processus est `point_d_entree`.
    """
    try:
        return _executer(arguments)
    except _ArgumentsInvalides:
        return _sortir("sophia-deposer : arguments invalides", 2)
    except BaseException:  # noqa: BLE001 - interruption ou imprevu : refus, sans trace.
        return _sortir("sophia-deposer : interrompu", 1)


def point_d_entree() -> NoReturn:
    """Script `sophia-deposer` : `main`, puis sortie par le code qu'il rend, seulement.

    Une exception qui echappe a `main` (SIGINT arrive entre deux instructions de son
    cadre, ou apres son retour) donne 1. SIGINT est ensuite masque, puis stdout et
    stderr sont detournes vers `os.devnull` (comme `crochet_claude_code._stdout_perdu`),
    dans le meme cadre protege : le flush de fin d'interpreteur n'ecrit plus sur un
    tube rompu, plein ou bloque (sinon 120, PA1-2, ou blocage, PA3-2), et aucun
    nouveau SIGINT ne se leve apres le masque. A quel instant CPython leve un SIGINT
    deja recu au moment du masque : non verifie ; s'il se leve dans le cadre, il est
    pris. Le code rendu est donc 0, 1 ou 2.
    """
    code = 1
    try:
        try:
            code = main()
        finally:
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
            _flux_perdu(sys.stdout)
            _flux_perdu(sys.stderr)
    except BaseException:  # noqa: BLE001, S110 - le code est deja 1 ou celui de main.
        pass
    sys.exit(code)


if __name__ == "__main__":
    point_d_entree()
