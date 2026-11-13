"""Verification de disjonction, module feuille : la stdlib seule, aucun module de
Sophia.

Porte la garde B9 (un repertoire tenu a l'ecart de ceux du lancement ne recoupe
aucun des interdits) et l'exception `LancementRefuse`, que le lanceur et le Lecteur
levent et attrapent, et que le vidage attrape. Le vidage l'importe d'ici plutot que du lanceur, qui
tire tout le moteur (registre sophia-sl4b2, SL4b2d-suite). N'ecrit rien.
"""

import os
from collections.abc import Iterable
from pathlib import Path


class LancementRefuse(Exception):
    """Une propriete exigee du repertoire d'execution ou du config dir est fausse."""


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
