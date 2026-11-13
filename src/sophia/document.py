"""Ce qu'est un document de la boite d'entree, partage par le depot et la politique.

Un document y porte le nom `<sha256 du contenu>.<extension>`, l'extension deduite des
premiers octets (`extension_du_contenu`), jamais du nom d'origine : un nom choisi par
un tiers n'atteint pas le modele (registre V0-2b1, avis expert §1).
"""

import hashlib
import os
import re

# Decision de la personne du 2026-11-09 : au depot comme au crochet.
TAILLE_MAX_DOCUMENT = 10 * 2**20
# Borne d'un PDF (D17 c), lue par SL4b2 ; la borne du crochet apres l'outil est choisie d'apres elle.
TAILLE_MAX_PDF = 4 * 2**20
EXTENSION_PDF = "pdf"
# Ordre de reconnaissance : la premiere signature qui ouvre le contenu l'emporte ; un
# contenu sans signature n'est `txt` que s'il est de l'UTF-8 strict.
SIGNATURES = (
    (b"%PDF-", EXTENSION_PDF),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
)
EXTENSION_TEXTE = "txt"
EXTENSIONS = (*(extension for _, extension in SIGNATURES), EXTENSION_TEXTE)
LONGUEUR_EMPREINTE = 64
# A appliquer par `fullmatch` : `$` laisserait passer un saut de ligne final.
NOM_DOCUMENT = re.compile(
    rf"[0-9a-f]{{{LONGUEUR_EMPREINTE}}}\.(?:{'|'.join(EXTENSIONS)})", re.ASCII
)
BLOC = 2**20


def extension_du_contenu(contenu: bytes) -> str | None:
    """L'extension que `contenu` justifie, `None` s'il n'est d'aucun type admis."""
    for signature, extension in SIGNATURES:
        if contenu.startswith(signature):
            return extension
    try:
        contenu.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    return EXTENSION_TEXTE


def nom_document(contenu: bytes) -> str | None:
    """Le nom sous lequel `contenu` se depose, `None` si son type n'est pas admis."""
    extension = extension_du_contenu(contenu)
    if extension is None:
        return None
    return f"{hashlib.sha256(contenu).hexdigest()}.{extension}"


def pdf_trop_grand(nom: str, taille: int) -> bool:
    """Vrai si `nom` (forme `NOM_DOCUMENT`) est un PDF de plus de `TAILLE_MAX_PDF`
    octets.

    Comparaison stricte : un PDF de `TAILLE_MAX_PDF` octets pile passe. Partage par le
    depot, qui le refuse, et le vidage, qui l'ignore en boite : la meme borne des deux
    cotes.
    """
    return nom.rpartition(".")[2] == EXTENSION_PDF and taille > TAILLE_MAX_PDF


def empreinte_descripteur(descripteur: int, maximum: int) -> str:
    """sha256 hexadecimal de ce que `descripteur` rend jusqu'a sa fin, par blocs.

    Leve `ValueError` au-dela de `maximum` octets, `OSError` sur une lecture en echec.
    Lit au plus `maximum + 1` octets : un fichier qui grandit pendant la lecture est
    refuse, pas lu sans fin. Ne rattrape rien : une exception levee par un
    gestionnaire de signal (l'echeance du crochet) traverse et interrompt `read`
    (PEP 475 : seul un gestionnaire qui ne leve pas fait reprendre l'appel ; non
    mesure ici).
    """
    empreinte = hashlib.sha256()
    lus = 0
    while lus <= maximum:
        bloc = os.read(descripteur, min(BLOC, maximum + 1 - lus))
        if not bloc:
            return empreinte.hexdigest()
        lus += len(bloc)
        empreinte.update(bloc)
    raise ValueError("document trop grand")
