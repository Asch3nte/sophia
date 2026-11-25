"""Reprise de la boite d'entree, par la personne : un vidage, hors du modele.

`sophia-reprendre`, lance sous le compte de Sophia, avec les arguments du lanceur
plus la quarantaine, toutes requises, une fois, absolues et non vides :
`--repertoire-execution` (celui de Sophia, pas celui du Lecteur ; avant SL4b2f,
`sophia-deposer` recevait sous ce nom celui du Lecteur : il recoit desormais ces
memes options, dans le meme sens), `--config-dir`, `--journal`,
`--repertoire-lecteur`, `--magasin`, `--sorties`, `--quarantaine`. Ni aide, ni abreviation, ni positionnel (`depot._Analyseur`).

Une invocation, un seul passage : `preparer_lecteur`, qui prend le verrou du
Lecteur en l'attendant au plus `ATTENTE_VERROU_LECTEUR_S` (pas celui de Sophia),
puis un seul `vidage.vider` sous ce verrou, relache par `os.close` en sortant.
Aucune relance. Strictement sequentiel, dans le fil de l'appelant : ni fil, ni
`fork`, ni gestionnaire de signal ; deux masques seulement : `_vider_une_fois`
bloque `ARRETS_DU_TERMINAL` (Ctrl-Z) le temps du verrou, `point_d_entree` masque
SIGINT apres `main` (`depot._terminer`). La composition (`_analyseur`, `_chemins`,
`_vider_une_fois`, `_rendre`) sert aussi `sophia-deposer` (`declenchement`), qui
ne change que le nom du programme en tete des messages et le message du code 3.

Codes de sortie (`Sortie`) : 0, vidage au bout, rapport sur stdout, stderr vide ;
1, refus ou panne (preparation refusee, exception hors refus, interruption, stdout
indisponible), sans rapport, mais le vidage peut etre fait malgre ce code (stdout
indisponible ou interrompu pendant l'ecriture : stdout peut porter un rapport
tronque, voire entier apres une interruption, ne pas s'y fier) ; encodage des
fichiers non UTF-8 (`encodage des fichiers non UTF-8 (locale)`, controle avant les
arguments : des arguments invalides rendent alors 1, pas 2), rien lu ni ecrit ; ce
qui serait transmis au moteur non UTF-8 (`preparation refusee (encodage <detail>)`,
`<detail>` dans `lanceur.DetailEncodage`, absent pour un refus de frontiere qui
n'est pas un refus d'encodage : `preparation refusee (encodage)`), aucun verrou ni
moteur ; 2, arguments
invalides, rien touche ; 3, verrou du Lecteur encore tenu a l'echeance, rien fait ;
4, vidage arrete, rapport sur stdout. stderr : un message fixe
`sophia-reprendre : ...`, jamais un chemin, ni le texte d'une exception ; un refus
de preparation ou de vidage par son code (`CodeLecture`), une `OSError` par le nom
de son errno. Un code 0 peut porter des lignes `non_retire` : a verifier a la main
avant tout retrait (le rapport le dit ; pas de code propre, decision Q1).

stdout : le `Rapport`, seul, en ASCII, une ligne par element, champs separes par
une espace, dans l'ordre des champs du `Rapport` puis dans l'ordre de chacun :

    traite <nom>
    quarantaine <nom> <issue|->            (- : epuise sans verdict)
    alteration <nom> <code>
    deja_fait <nom>
    deja_faits_avant <entier>              (toujours present, une fois)
    ignore <nom|-> <code>                  (- : nom hors grammaire)
    arret <nom|-> <issue> <code> <detail|->
    non_traite <nom>
    non_retire <nom> <reference>

`<nom>` verifie par `NOM_DOCUMENT`, `<reference>` par `REFERENCE`, `<issue>`,
`<code>` et `<detail>` sont la valeur d'un code ferme, verifiee `[a-z0-9_]+`. Un
element qui n'y satisfait pas : aucun rapport, code 1.
"""

import argparse
import contextlib
import enum
import errno
import os
import re
import signal
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from sophia.depot import (
    _Analyseur,
    _annoncer,
    _ArgumentsInvalides,
    _sortir,
    _terminer,
    _UneFois,
)
from sophia.disjonction import LancementRefuse
from sophia.document import NOM_DOCUMENT
from sophia.lanceur import _depot, _exiger_encodage_utf8, _home
from sophia.lecteur_claude_code import (
    ARRETS_DU_TERMINAL,
    CodeLecture,
    LectureRefusee,
    lecture_pour_vidage,
    lieux_du_vidage,
    preparer_lecteur,
)
from sophia.magasin import AUCUN_COMPTE
from sophia.sortie_lecteur import REFERENCE
from sophia.vidage import Rapport, vider

# Ce que la reprise attend : en general le lancement de `sophia`, qui tient le verrou
# du Lecteur le temps des profils et de `--version` (au plus ~5 s, DELAI_VERSION_S,
# lanceur.py:103 et 1365-1393, lu) ; pas un vidage entier, qui le tient bien plus
# longtemps (decision Q2 du 2026-11-13). Sans garantie : une reprise lancee juste
# apres `sophia` peut rendre 3.
ATTENTE_VERROU_LECTEUR_S = 5.0

_PROG = "sophia-reprendre"
_OPTIONS = (
    "--repertoire-execution",
    "--config-dir",
    "--journal",
    "--repertoire-lecteur",
    "--magasin",
    "--sorties",
    "--quarantaine",
)
_CODE = re.compile(r"[a-z0-9_]+", re.ASCII)
# Partage par `sophia-deposer` (`declenchement`).
_ENCODAGE = "encodage des fichiers non UTF-8 (locale)"
_AUCUN = "-"


class Sortie(enum.IntEnum):
    """Codes de sortie ; 0, 1 et 2 ont le sens de ceux de `sophia-deposer`."""

    FAIT = 0
    REFUS = 1
    ARGUMENTS = 2
    OCCUPE = 3
    ARRETE = 4


class _Inexprimable(Exception):
    """Un element du `Rapport` hors de la forme de stdout."""


def _nom(nom: object) -> str:
    if type(nom) is not str or NOM_DOCUMENT.fullmatch(nom) is None:
        raise _Inexprimable
    return nom


def _nom_ou_aucun(nom: object) -> str:
    return _AUCUN if nom is None else _nom(nom)


def _code(code: object) -> str:
    if not isinstance(code, enum.Enum):
        raise _Inexprimable
    valeur = code.value
    if type(valeur) is not str or _CODE.fullmatch(valeur) is None:
        raise _Inexprimable
    return valeur


def _code_ou_aucun(code: object) -> str:
    return _AUCUN if code is None else _code(code)


def _reference(reference: object) -> str:
    if type(reference) is not str or REFERENCE.motif.fullmatch(reference) is None:
        raise _Inexprimable
    return reference


def _lignes(rapport: Rapport) -> list[str]:
    """Les lignes de stdout pour `rapport` (docstring du module), ou `_Inexprimable`."""
    lignes = [f"traite {_nom(nom)}" for nom in rapport.traites]
    lignes += [
        f"quarantaine {_nom(nom)} {_code_ou_aucun(issue)}"
        for nom, issue in rapport.quarantaines
    ]
    lignes += [
        f"alteration {_nom(nom)} {_code(code)}" for nom, code in rapport.alterations
    ]
    lignes += [f"deja_fait {_nom(nom)}" for nom in rapport.deja_faits]
    if type(rapport.deja_faits_avant) is not int or rapport.deja_faits_avant < 0:
        raise _Inexprimable
    lignes.append(f"deja_faits_avant {rapport.deja_faits_avant}")
    lignes += [
        f"ignore {_nom_ou_aucun(nom)} {_code(code)}" for nom, code in rapport.ignores
    ]
    if rapport.arret is not None:
        nom, issue, code, detail = rapport.arret
        lignes.append(
            f"arret {_nom_ou_aucun(nom)} {_code(issue)} {_code(code)} "
            f"{_code_ou_aucun(detail)}"
        )
    lignes += [f"non_traite {_nom(nom)}" for nom in rapport.non_traites]
    lignes += [
        f"non_retire {_nom(nom)} {_reference(reference)}"
        for nom, reference in rapport.non_retires
    ]
    return lignes


def _analyseur(prog: str, description: str) -> _Analyseur:
    """L'analyseur des `_OPTIONS`, requises et donnees une fois ; partage par
    `sophia-deposer` (`declenchement`), qui y ajoute son fichier."""
    analyseur = _Analyseur(prog=prog, description=description)
    for option in _OPTIONS:
        analyseur.add_argument(option, required=True, action=_UneFois)
    return analyseur


def _chemins(analyseur: _Analyseur, options: argparse.Namespace) -> dict[str, Path]:
    """Les `_OPTIONS` lues par `analyseur`, en chemins ; code 2 si l'une est vide ou
    relative. Les autres attributs de `options` sont laisses a l'appelant."""
    cles = (option.removeprefix("--").replace("-", "_") for option in _OPTIONS)
    valeurs = {cle: getattr(options, cle) for cle in cles}
    # `Path('')` vaut `Path('.')` : une valeur vide designerait le repertoire courant.
    if not all(valeur and os.path.isabs(valeur) for valeur in valeurs.values()):
        analyseur.error("chemin vide ou relatif")
    return {cle: Path(valeur) for cle, valeur in valeurs.items()}


def _executer(arguments: Sequence[str] | None) -> int:
    # Avant l'analyse d'argv, comme `lanceur.main` : sous un autre encodage, les
    # refus « non UTF-8 » ne voient rien (`lanceur._exiger_encodage_utf8`). Message
    # fixe, en ASCII : jamais le texte de l'exception.
    try:
        _exiger_encodage_utf8()
    except LancementRefuse:
        return _sortir(f"{_PROG} : {_ENCODAGE}", Sortie.REFUS)
    analyseur = _analyseur(_PROG, "Vide une fois la boite d'entree de Sophia.")
    chemins = _chemins(analyseur, analyseur.parse_args(arguments))
    return _vider_une_fois(
        _PROG, chemins, "repertoire du Lecteur occupe, rien n'est fait"
    )


def _vider_une_fois(
    prog: str, chemins: dict[str, Path], occupe: str, depose: str = ""
) -> int:
    """Un passage : `preparer_lecteur` puis un seul `vider` sous le verrou du Lecteur,
    relache avant tout message ; rend un code de `Sortie`.

    Partage par `sophia-reprendre` et `sophia-deposer` (`declenchement`), qui ne
    different que par `prog`, en tete de chaque message, par `occupe`, le message du
    code 3, et par `depose`, prefixe des autres messages (`sophia-deposer` y dit que
    le document est deja depose ; vide pour `sophia-reprendre`). N'ecrit rien sur un
    flux herite tant que le verrou est tenu.

    `ARRETS_DU_TERMINAL` (Ctrl-Z, lecture ou ecriture d'arriere-plan) sont bloques
    avant la prise du verrou et le masque d'avant est retabli apres sa fermeture,
    avant tout message (constat F1-1, passe 1/3 SL4b2f : Ctrl-Z arretait le processus
    verrou tenu, sans borne). Un arret demande pendant le vidage reste en attente et
    prend effet au retablissement, verrou libre ; messages et rapport partent a la
    reprise (`fg`) (mesure le 2026-11-13, noyau local : SIGTSTP recu bloque reste
    en attente, processus en etat S ; etat T des `SIG_SETMASK` du masque d'avant).
    Masque, pas gestionnaire : SIGTSTP, SIGTTIN et SIGTTOU gardent leur
    disposition. Lecture et blocage comme `lecteur_claude_code.lancer_lecteur`
    (blocage dans le `try`, dont le `finally` retablit le masque lu ; raison dans sa
    docstring, non re-mesuree ici). Le `-p` ne les herite pas bloques
    (`lancer_lecteur`) ; le `--version` et l'auxiliaire du journal, dans le groupe
    au premier plan, les heritent et doivent les heriter (voir
    `ARRETS_DU_TERMINAL`). Exception : le residuel P2-1 (`_vider_sous_verrou`) ; un
    `KeyboardInterrupt` verrou tenu retablit le masque en remontant, et un Ctrl-Z
    dans cette fenetre arrete le processus verrou tenu.
    """
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, ARRETS_DU_TERMINAL)
        issue = _vider_sous_verrou(chemins)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, masque)
    if issue is None:
        return _sortir(f"{prog} : {occupe}", Sortie.OCCUPE)
    if isinstance(issue, str):
        return _sortir(f"{prog} : {depose}{issue}", Sortie.REFUS)
    return _rendre(issue, prog)


def _vider_sous_verrou(chemins: dict[str, Path]) -> Rapport | str | None:
    """Le corps de `_vider_une_fois`, sans aucune ecriture : le `Rapport` du vidage,
    le libelle d'un refus ou d'une panne, ou `None` si le verrou du Lecteur est
    encore tenu a l'echeance. Le verrou, s'il a ete pris, est ferme au retour.
    """
    try:
        preparation = preparer_lecteur(
            chemins["repertoire_execution"],
            chemins["config_dir"],
            chemins["journal"],
            repertoire_lecteur=chemins["repertoire_lecteur"],
            magasin=chemins["magasin"],
            sorties=chemins["sorties"],
            depot=_depot(),
            home=_home(),
            base=os.environ,
            attente=ATTENTE_VERROU_LECTEUR_S,
        )
    except LectureRefusee as refus:
        if refus.code is CodeLecture.VERROU_TENU:
            return None
        # `str(refus)` est son code, ferme (`LectureRefusee.__str__`) ; `detail`
        # aussi, pose a la preparation pour `ENCODAGE` seul (`DetailEncodage`).
        if refus.detail is None:
            return f"preparation refusee ({refus.code})"
        return f"preparation refusee ({refus.code} {refus.detail})"
    except LancementRefuse:
        # `_home` : le message porte le home du compte.
        return "compte inutilisable"
    except OSError as erreur:
        # Le texte d'une OSError porte le chemin : seul le nom de l'erreur sort.
        return f"erreur systeme {errno.errorcode.get(erreur.errno, '?')}"
    except Exception:  # noqa: BLE001 - tout autre refus de preparation : un libelle.
        return "refus"
    try:
        lire = lecture_pour_vidage(preparation, comptes=AUCUN_COMPTE)
        return vider(
            preparation.verrou,
            quarantaine=chemins["quarantaine"],
            **lieux_du_vidage(preparation),
            lire=lire,
        )
    except LectureRefusee as refus:
        return f"vidage refuse ({refus.code})"
    except OSError as erreur:
        return f"erreur systeme {errno.errorcode.get(erreur.errno, '?')}"
    except Exception:  # noqa: BLE001 - panne hors refus : sans rapport, sans trace.
        return "vidage interrompu, aucun rapport"
    finally:
        # Un echec de fermeture ne doit ni masquer le code ni perdre le rapport :
        # le verrou tombe de toute facon a la sortie du processus.
        with contextlib.suppress(OSError):
            os.close(preparation.verrou)
        # Aucune ecriture sur un flux herite tant que le verrou est tenu : le message
        # sort apres la fermeture, dans `_vider_une_fois`, comme le rapport (constat
        # P1-1 : un stderr qui bloque gardait le verrou ; mesure du registre,
        # test_a/test_b/test_e). Exception acceptee (passe 2/3, P2-1, mesure du
        # registre test_p2_c/f/g) : un KeyboardInterrupt asynchrone avant le try ou
        # dans le finally avant os.close (et, dans preparer_lecteur, entre
        # prendre_verrou et _revalider) fait partir « interrompu » verrou tenu ; rl
        # tombe a la sortie du processus, l'effet n'est durable que si stderr bloque.


def _rendre(rapport: Rapport, prog: str = _PROG) -> int:
    """Ecrit `rapport` sur le descripteur 1 et rend le code de sortie qu'il porte.

    Une ecriture courte suivie d'un echec laisse un rapport tronque sur stdout avec le
    code 1 : le code 1 dit de ne pas se fier a stdout.
    """
    try:
        texte = "\n".join(_lignes(rapport))
    except _Inexprimable:
        return _sortir(f"{prog} : rapport inexprimable, non rendu", Sortie.REFUS)
    try:
        _annoncer(texte)
    except OSError:
        return _sortir(
            f"{prog} : sortie standard indisponible, rapport non rendu", Sortie.REFUS
        )
    except BaseException:  # noqa: BLE001 - interruption : write peut-etre complet.
        return _sortir(f"{prog} : interrompu, rapport peut-etre rendu", Sortie.REFUS)
    if rapport.arret is not None:
        return _sortir(f"{prog} : vidage arrete", Sortie.ARRETE)
    return Sortie.FAIT


def main(arguments: Sequence[str] | None = None) -> int:
    """Vide une fois et rend le rapport ; rend un code de `Sortie`.

    Un seul cadre : toute exception, `KeyboardInterrupt` et `SystemExit` compris, sort
    par `_sortir`. Ne touche ni aux descripteurs ni aux signaux : un banc l'appelle en
    processus sans perdre ses flux. La sortie du processus est `point_d_entree`.
    """
    try:
        return _executer(arguments)
    except _ArgumentsInvalides:
        return _sortir(f"{_PROG} : arguments invalides", Sortie.ARGUMENTS)
    except BaseException:  # noqa: BLE001 - interruption ou imprevu : refus, sans trace.
        return _sortir(f"{_PROG} : interrompu", Sortie.REFUS)


def point_d_entree() -> NoReturn:
    """Script `sophia-reprendre` : `main`, puis sortie par le code qu'il rend, ou 1.

    Cadre, masque et residus non promis : `depot._terminer`.
    """
    _terminer(main)


if __name__ == "__main__":
    point_d_entree()
