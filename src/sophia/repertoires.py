"""Briques de repertoire et d'ecriture partagees, sans dependance du projet.

Module feuille (bibliotheque standard seule) : ouverture d'un repertoire sans suivre
de lien, controle d'un repertoire ferme aux tiers, ecriture complete d'un descripteur,
et les constantes de mode et de nom qu'ils partagent. Le lanceur, le depot, le magasin
et le crochet y puisent ; aucun ne passe par un autre pour y arriver.
"""

import errno
import os
import stat
from pathlib import Path

BOITE_ENTREE = "boite_entree"
ECRITURE_TIERCE = 0o022
ACCES_TIERS = 0o077


def ouvrir_repertoire(nom: str | Path, *, dir_fd: int | None = None) -> int:
    """Descripteur d'un repertoire, sans suivre de lien au dernier composant.

    Partage par le lanceur, le depot et le magasin. `nom` passe par `Path`, qui retire `/` et
    `.` finaux et `//` (mesure le 2026-11-09) : Linux suit un lien nomme `lien/` ou
    `lien/.` malgre `O_NOFOLLOW` (passe adverse 1 de V0-2b2, H4, a2.py). Un dernier
    composant qui n'est pas un nom (`..`, `/`, `.`) est refuse (`EINVAL`) : `O_NOFOLLOW`
    n'y porterait sur rien. Les ancetres ne sont pas examines.
    """
    chemin = Path(nom)
    if chemin.name in ("", ".."):
        raise OSError(errno.EINVAL, "repertoire : dernier composant sans nom")
    return os.open(
        chemin,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        dir_fd=dir_fd,
    )


def exiger_repertoire_prive(
    descripteur: int, libelle: str, refus: type[Exception]
) -> None:
    """Leve `refus` si `descripteur` n'est pas un repertoire du compte, ferme aux tiers.

    Partage par le lanceur, le depot et le magasin. Le message porte `libelle` tel
    que fourni : le magasin n'y met aucun chemin, le lanceur y met celui du
    repertoire.
    """
    etat = os.fstat(descripteur)
    if not stat.S_ISDIR(etat.st_mode):
        raise refus(f"{libelle} : pas un repertoire")
    if etat.st_uid != os.geteuid():
        raise refus(f"{libelle} : pas au compte courant")
    if stat.S_IMODE(etat.st_mode) & ACCES_TIERS:
        raise refus(f"{libelle} : acces ouvert au groupe ou aux autres")


def ecrire_tout(descripteur: int, contenu: bytes) -> None:
    """Ecrit tout `contenu`, ecriture courte reprise. Partage par le depot et le
    magasin."""
    vue = memoryview(contenu)
    while vue:
        vue = vue[os.write(descripteur, vue) :]
