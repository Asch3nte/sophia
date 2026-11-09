"""Lecture bornee d'un fichier regulier, partagee par le lanceur, les definitions et
le depot."""

import os
import stat
from pathlib import Path


def lire_octets_regulier(fichier: Path, maximum: int) -> bytes:
    """Octets de `fichier`, regulier et d'au plus `maximum` octets.

    Leve `OSError`, `ValueError` ou `MemoryError`. Un lien vers un fichier regulier
    passe. `O_NONBLOCK` : sans lui, ouvrir un FIFO sans ecrivain bloque (mesure le
    2026-11-07).
    """
    descripteur = os.open(fichier, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise ValueError(f"pas un fichier regulier : {fichier}")
        with os.fdopen(descripteur, "rb", closefd=False) as entree:
            contenu = entree.read(maximum + 1)
    finally:
        os.close(descripteur)
    if len(contenu) > maximum:
        raise ValueError(f"fichier trop grand : {fichier}")
    return contenu


def lire_regulier(fichier: Path, maximum: int) -> str:
    """`lire_octets_regulier` decode en UTF-8. Leve aussi sur un decodage en echec."""
    return lire_octets_regulier(fichier, maximum).decode("utf-8")
