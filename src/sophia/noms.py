"""Resolution d'une reference en nom, par la personne : `sophia-noms`, hors du modele.

`sophia-noms`, lance sous le compte `sophia-exec` (`ssh -t ... 'sudo -u sophia-exec
.../sophia-noms --noms <repertoire> [--approuver] -- <ref>'`, decision Q-P3 de la
personne, 2026-12-03), avec `--noms` (le magasin des noms,
`executant_magasin_noms`), requise, une fois, absolue et non vide, `--approuver` au
plus une fois, puis `--` (recommande, non exige) et une reference `REFERENCE_INFRA`. Ni aide, ni
abreviation, ni option repetee (`depot._Analyseur`). La reference est controlee
(fullmatch) avant toute ouverture (piege P-2). Sous un autre compte (root compris),
le magasin n'est pas prive au compte courant : refus `repertoire`, voulu.

Sans `--approuver`, stdout porte une ligne par champ : `ref`, `racine`, `releve`,
`chemin` (`.` pour la racine elle-meme), puis, sauf pour la racine, `nom`, `hex` et
`approuvable oui|non`. Un nom tiers ne s'ecrit que par
`executant_noms.rendu_terminal` ou en hexadecimal (piege P-3 ; decision Q-P1 :
rendu strict seul).

Avec `--approuver`, il faut un terminal en entree standard ET sur stderr (`ssh -t`),
controle avant tout affichage. Les memes lignes vont sur stderr, puis la question ; la
reponse est lue une fois, au plus 16 octets : `oui` ou `oui` suivi d'Entree
approuvent, tout le reste abandonne ; ce qui a ete tape avant la question est jete
(`tcflush`). Approuve, stdout recoit exactement `"<hex>"` et
un saut de ligne : l'element a ajouter, par root, a la liste des noms approuves du
fichier root (`executant_noms.decoder_noms_approuves`). Rien n'est ecrit nulle part
(INV-4) : ni fichier root, ni journal. Un nom deja approuve et ajoute deux fois rend
le fichier root invalide (doublon refuse) : `sophia-noms` ne lit pas ce fichier et ne
le voit pas. La racine, et un nom non approuvable (`executant_noms.nom_affichable`),
sont refuses apres l'affichage, sans question.

Codes de sortie (`Sortie`) : 0, affiche (ou approuve) ; 1, refus : magasin refuse,
pas de terminal, flux en echec, interruption, imprevu ; 2, arguments invalides,
reference hors grammaire comprise ; 3, reference inconnue du magasin ; 4, non
approuvable ; 5, abandon. stderr, hors l'affichage d'approbation : un message fixe
`sophia-noms : ...`, un code `CodeMagasinNoms` et le nom d'un errno au plus ; jamais
un chemin, ni la reference recue, ni le texte d'une exception. En mode `--approuver`,
stderr porte en plus les lignes de l'affichage (reference, racine, releve, chemin,
noms par `rendu_terminal` ou hexadecimal) : ce stderr ne doit jamais etre capte dans
un journal (INV-9 ; a garder par I-1c/I-1d : sudoers sans `log_output`). Toute la sortie est ASCII (`rendu_terminal`,
hexadecimal, grammaires ASCII) : aucune locale n'est exigee.
"""

import argparse
import enum
import errno
import os
import termios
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
from sophia.executant_magasin_noms import (
    CodeMagasinNoms,
    MagasinNomsRefuse,
    NomRange,
    resoudre,
)
from sophia.executant_noms import nom_affichable, rendu_terminal
from sophia.executant_reference import REFERENCE_INFRA

_PROG = "sophia-noms"
# Une reponse de plus est un abandon : `oui`, Entree, et de quoi voir qu'il y a plus.
_REPONSE_MAX = 16
_REPONSES_OUI = (b"oui\n", b"oui")


class Sortie(enum.IntEnum):
    """Codes de sortie ; 1 et 2 ont le sens de ceux de `sophia-oublier`."""

    AFFICHE = 0
    REFUS = 1
    ARGUMENTS = 2
    INCONNUE = 3
    NON_APPROUVABLE = 4
    ABANDON = 5


class _DrapeauUneFois(argparse.Action):
    """Drapeau sans valeur, refuse s'il est donne deux fois (comme `_UneFois`)."""

    def __init__(self, option_strings, dest, **options):
        super().__init__(option_strings, dest, nargs=0, default=False, **options)

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, False):
            parser.error("option repetee")
        setattr(namespace, self.dest, True)


def _lignes(ref: str, trouve: NomRange) -> list[str]:
    """Les lignes d'affichage, toutes ASCII : un composant ne s'ecrit que par
    `rendu_terminal`, qui ne rend jamais `/` (absent d'un composant admis)."""
    lignes = [f"ref {ref}", f"racine {trouve.racine}", f"releve {trouve.releve}"]
    if not trouve.composants:
        lignes.append("chemin .")
        return lignes
    nom = trouve.composants[-1]
    lignes += [
        "chemin " + "/".join(rendu_terminal(c) for c in trouve.composants),
        f"nom {rendu_terminal(nom)}",
        f"hex {nom.hex()}",
        f"approuvable {'oui' if nom_affichable(nom) is not None else 'non'}",
    ]
    return lignes


def _ecrire_erreur(texte: str) -> None:
    """Ecrit `texte` sur le descripteur 2, sans tampon ; leve si l'ecriture echoue
    (forme de `depot._annoncer`). Pour l'affichage d'approbation : la personne doit
    avoir vu le nom avant la question, une ecriture perdue n'est pas au mieux."""
    reste = memoryview(texte.encode("ascii"))
    while reste:
        ecrit = os.write(2, reste)
        if ecrit <= 0:
            raise OSError(errno.EIO, "ecriture nulle")
        reste = reste[ecrit:]


def _refus_magasin(refus: MagasinNomsRefuse) -> int:
    if refus.code is CodeMagasinNoms.ABSENT:
        return _sortir(
            f"{_PROG} : magasin absent : le repertoire des noms se cree par le geste "
            "root d'installation",
            Sortie.REFUS,
        )
    cause = refus.code.value
    if refus.errno is not None:
        cause += f" {errno.errorcode.get(refus.errno, '?')}"
    return _sortir(f"{_PROG} : magasin des noms refuse : {cause}", Sortie.REFUS)


def _afficher(ref: str, trouve: NomRange) -> int:
    try:
        _annoncer("\n".join(_lignes(ref, trouve)))
        return Sortie.AFFICHE  # rendu depuis le try : une interruption ici est dite.
    except Exception:  # noqa: BLE001 - affichage non rendu : le code 1 le dit.
        return _sortir(
            f"{_PROG} : sortie standard indisponible, affichage incomplet",
            Sortie.REFUS,
        )
    except BaseException:  # noqa: BLE001 - interruption : write peut-etre partiel.
        return _sortir(
            f"{_PROG} : interrompu, affichage peut-etre incomplet", Sortie.REFUS
        )


def _approuver(ref: str, trouve: NomRange) -> int:
    """Affiche sur stderr, refuse ce qui n'est pas approuvable, sinon demande, lit une
    fois, et imprime l'element approuve sur stdout."""
    nom = trouve.composants[-1] if trouve.composants else None
    approuvable = nom is not None and nom_affichable(nom) is not None
    texte = "\n".join(_lignes(ref, trouve)) + "\n"
    if approuvable:
        texte += (
            "ce nom s'affichera dans le rapport partout ou il apparait, "
            "sous toute racine\napprouver ? taper oui puis Entree : "
        )
    try:
        _ecrire_erreur(texte)
    except Exception:  # noqa: BLE001 - le nom n'a pas ete vu : rien a approuver.
        return _sortir(
            f"{_PROG} : sortie d'erreur indisponible, rien n'est imprime",
            Sortie.REFUS,
        )
    if not approuvable:
        return _sortir(
            f"{_PROG} : non approuvable, rien n'est imprime", Sortie.NON_APPROUVABLE
        )
    try:
        # Ce qui a ete tape avant la question (ou colle) est jete : la reponse lue est
        # celle d'apres l'affichage. Effet de `tcflush(3)` : non verifie ici.
        termios.tcflush(0, termios.TCIFLUSH)
        reponse = os.read(0, _REPONSE_MAX)
    except OSError, termios.error:  # termios.error n'herite pas d'OSError
        return _sortir(f"{_PROG} : reponse illisible, rien n'est imprime", Sortie.REFUS)
    if reponse not in _REPONSES_OUI:
        return _sortir(f"{_PROG} : abandon, rien n'est imprime", Sortie.ABANDON)
    try:
        _annoncer(f'"{nom.hex()}"')  # type: ignore[union-attr]
        return Sortie.AFFICHE  # rendu depuis le try : une interruption ici est dite.
    except Exception:  # noqa: BLE001 - element peut-etre partiel : ne pas le coller.
        return _sortir(
            f"{_PROG} : sortie standard indisponible, l'element imprime est "
            "incomplet ou absent : ne pas le coller",
            Sortie.REFUS,
        )
    except BaseException:  # noqa: BLE001 - interruption : write peut-etre partiel.
        return _sortir(
            f"{_PROG} : interrompu, l'element imprime peut etre incomplet : "
            "ne pas le coller",
            Sortie.REFUS,
        )


def _executer(arguments: Sequence[str] | None) -> int:
    analyseur = _Analyseur(prog=_PROG, description="Resout une reference en nom.")
    analyseur.add_argument("--noms", required=True, action=_UneFois)
    analyseur.add_argument("--approuver", action=_DrapeauUneFois)
    analyseur.add_argument("ref")
    options = analyseur.parse_args(arguments)
    ref = options.ref
    # Premier controle, avant toute ouverture (P-2) : `\n` final et texte non ASCII
    # (surrogateescape compris) ne passent pas un fullmatch `re.ASCII` sur [0-9a-f].
    if REFERENCE_INFRA.motif.fullmatch(ref) is None:
        analyseur.error("reference hors grammaire")
    # `Path('')` vaut `Path('.')` : une valeur vide designerait le repertoire courant.
    if not (options.noms and os.path.isabs(options.noms)):
        analyseur.error("chemin vide ou relatif")
    # Terminal en entree ET sur stderr (la question et le nom y vont), avant tout
    # affichage : sans cela, `oui` se donnerait sans avoir vu le nom.
    if options.approuver and not (os.isatty(0) and os.isatty(2)):
        return _sortir(
            f"{_PROG} : confirmation impossible sans terminal (ssh -t)", Sortie.REFUS
        )
    try:
        trouve = resoudre(Path(options.noms), ref)
    except MagasinNomsRefuse as refus:
        return _refus_magasin(refus)
    if trouve is None:
        return _sortir(f"{_PROG} : reference inconnue du magasin", Sortie.INCONNUE)
    if options.approuver:
        return _approuver(ref, trouve)
    return _afficher(ref, trouve)


def main(arguments: Sequence[str] | None = None) -> int:
    """Resout une reference, et l'approuve si demande ; rend un code de `Sortie`.

    Un seul cadre : toute exception, `KeyboardInterrupt` et `SystemExit` compris, sort
    par `_sortir`. Ne touche ni aux descripteurs ni aux signaux : un banc l'appelle en
    processus sans perdre ses flux. La sortie du processus est `point_d_entree`. Ce
    qui traverse jusqu'ici n'a rien imprime sur stdout : les deux seules ecritures sur
    stdout (`_afficher`, `_approuver`) rattrapent ce qui les interrompt, jusqu'a leur
    `return`. Residu : une interruption entre ce `return` et celui de `main` dit
    « rien n'est imprime » alors que stdout est complet.
    """
    try:
        return _executer(arguments)
    except _ArgumentsInvalides:
        return _sortir(f"{_PROG} : arguments invalides", Sortie.ARGUMENTS)
    except BaseException:  # noqa: BLE001 - interruption ou imprevu : refus, sans trace.
        return _sortir(f"{_PROG} : interrompu, rien n'est imprime", Sortie.REFUS)


def point_d_entree() -> NoReturn:
    """Script `sophia-noms` : `main`, puis sortie par le code qu'il rend, ou 1.

    Cadre, masque et residus non promis : `depot._terminer`.
    """
    _terminer(main)


if __name__ == "__main__":
    point_d_entree()
