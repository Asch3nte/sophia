"""Lecture bornee d'un fichier regulier, partagee par le lanceur et les definitions."""

import os
import stat
from pathlib import Path


def lire_regulier(fichier: Path, maximum: int) -> str:
    """Contenu de `fichier`, regulier et d'au plus `maximum` octets.

    Leve `OSError`, `ValueError` (decodage compris) ou `MemoryError`. Un lien vers un
    fichier regulier passe. `O_NONBLOCK` : sans lui, ouvrir un FIFO sans ecrivain
    bloque (mesure le 2026-11-07).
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
    return contenu.decode("utf-8")
