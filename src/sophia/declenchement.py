"""Declenchement au depot : `sophia-deposer` depose un document, puis vide la boite.

`sophia-deposer`, lance sous le compte de Sophia, avec les options de
`sophia-reprendre` (`reprise._OPTIONS`), toutes requises, une fois, absolues et non
vides, puis `--` et le fichier : `--repertoire-execution` (celui de Sophia),
`--config-dir`, `--journal`, `--repertoire-lecteur`, `--magasin`, `--sorties`,
`--quarantaine`. Le document se depose dans la boite du repertoire du Lecteur,
`--repertoire-lecteur` (`depot.deposer`). L'ancienne forme, `--repertoire-execution
<lecteur> -- <fichier>` seule, est refusee en arguments invalides (code 2) : les six
autres options manquent. Ni aide, ni abreviation (`depot._Analyseur`).

Sequence, une fois, sans relance : le depot, sans aucun verrou ; refuse, code 1 et
rien d'autre. Fait (un document deja present et conforme compte comme fait) : le nom
nu sur le descripteur 1, avant toute prise de verrou ; si cette annonce echoue,
code 1 et pas de vidage. Puis le passage de `sophia-reprendre`
(`reprise._vider_une_fois`) : `preparer_lecteur`, qui attend le verrou du Lecteur au
plus `reprise.ATTENTE_VERROU_LECTEUR_S`, un seul `vider` sous ce verrou, relache par
`os.close` avant tout message et avant le rapport. Aucune ecriture sur un flux herite
tant que ce verrou est tenu. Strictement sequentiel, dans le fil de l'appelant : ni
fil, ni `fork`, ni gestionnaire de signal ; seul `point_d_entree` masque SIGINT apres
`main` (`depot._terminer`).

Codes de sortie (`reprise.Sortie`, meme sens que pour `sophia-reprendre`) : 0, depot
fait et vidage au bout ; 1, refus ou panne : si stdout porte un nom, le depot est
fait (le vidage a pu l'etre aussi, rapport tronque ou absent : ne pas s'y fier) ;
encodage des fichiers non UTF-8 (`encodage des fichiers non UTF-8 (locale)`,
controle avant les arguments : des arguments invalides rendent alors 1, pas 2),
rien lu, rien depose ; ce qui serait transmis au moteur non UTF-8, document depose,
nom sur stdout, `preparation refusee (encodage <detail>)` (`lanceur.DetailEncodage`, detail absent
pour un refus de frontiere qui n'est pas un refus d'encodage), aucun verrou ni
moteur ; 2,
arguments invalides, rien touche ; 3, depot fait, verrou du Lecteur encore tenu a
l'echeance, boite non videe : relancer `sophia-reprendre` ; 4, depot fait, vidage
arrete, rapport sur stdout. stdout : la ligne du nom, puis le rapport de
`sophia-reprendre` (`reprise._lignes`), en ASCII. stderr : un message fixe
`sophia-deposer : ...`, jamais un chemin, ni le nom d'origine, ni le texte d'une
exception.
"""

import errno
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from sophia.depot import (
    DepotRefuse,
    _annoncer,
    _ArgumentsInvalides,
    _sortir,
    _terminer,
    deposer,
)
from sophia.disjonction import LancementRefuse
from sophia.lanceur import _exiger_encodage_utf8
from sophia.reprise import _ENCODAGE, Sortie, _analyseur, _chemins, _vider_une_fois

_PROG = "sophia-deposer"
_DEPOSE = "document depose, "
_OCCUPE = f"{_DEPOSE}repertoire du Lecteur occupe, relancer sophia-reprendre"


def _executer(arguments: Sequence[str] | None) -> int:
    # Avant l'analyse d'argv, comme `lanceur.main` : sous un autre encodage, les
    # refus « non UTF-8 » ne voient rien (`lanceur._exiger_encodage_utf8`). Message
    # fixe, en ASCII : jamais le texte de l'exception.
    try:
        _exiger_encodage_utf8()
    except LancementRefuse:
        return _sortir(f"{_PROG} : {_ENCODAGE}", Sortie.REFUS)
    analyseur = _analyseur(
        _PROG, "Depose un document dans la boite d'entree de Sophia, puis la vide."
    )
    analyseur.add_argument("fichier", type=Path)
    options = analyseur.parse_args(arguments)
    chemins = _chemins(analyseur, options)
    try:
        nom = deposer(options.fichier, chemins["repertoire_lecteur"])
    except DepotRefuse as erreur:
        message = str(erreur)
    except OSError as erreur:
        # Le texte d'une OSError porte le chemin : seul le nom de l'erreur sort.
        message = f"erreur systeme {errno.errorcode.get(erreur.errno, '?')}"
    except ValueError, MemoryError, RecursionError, RuntimeError:
        # RuntimeError : boucle de liens a la resolution, selon la version de Python.
        message = "refus"
    else:
        # Le nom sort avant la prise du verrou du Lecteur : une annonce qui bloque ne
        # le tient pas. Elle echoue (stdout ferme, rompu, plein, SIGINT) : depot fait,
        # boite non videe, code 1. SIGINT peut tomber apres un `os.write` complet
        # (`depot._annoncer`) : le nom est alors peut-etre rendu.
        try:
            _annoncer(nom)
        except Exception:  # noqa: BLE001 - nom non rendu : code 1, depot fait.
            return _sortir(
                f"{_PROG} : {_DEPOSE}sortie standard indisponible, nom non rendu, "
                "boite non videe",
                Sortie.REFUS,
            )
        except BaseException:  # noqa: BLE001 - interruption : write peut-etre complet.
            return _sortir(
                f"{_PROG} : {_DEPOSE}sortie standard interrompue, nom peut-etre rendu, "
                "boite non videe",
                Sortie.REFUS,
            )
        return _vider_une_fois(_PROG, chemins, _OCCUPE, _DEPOSE)
    return _sortir(f"{_PROG} : {message}", Sortie.REFUS)


def main(arguments: Sequence[str] | None = None) -> int:
    """Depose, annonce, vide une fois ; rend un code de `Sortie`.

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
    """Script `sophia-deposer` : `main`, puis sortie par le code qu'il rend, ou 1.

    Cadre, masque et residus non promis : `depot._terminer`.
    """
    _terminer(main)


if __name__ == "__main__":
    point_d_entree()
