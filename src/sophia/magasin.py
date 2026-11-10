"""Magasin des textes du Lecteur : ecrit par notre code seul, lu par la personne.

Chaque texte que rend le Lecteur (libelle, titre, lieu, texte) et chaque IBAN absent
du referentiel `comptes` se range dans un fichier nomme par sa reference, tiree ici
(`nouvelle_reference`) ; seule la reference va a Sophia (`ranger_sortie`). Le magasin
est un repertoire existant, fourni par l'appelant : le lanceur le place hors des
repertoires d'execution et le cree (`--magasin`, V0-2b2b SL4a1). Ce module
n'importe pas le journal : aucun texte n'y entre. Aucun message de `MagasinRefuse` ne porte texte ni chemin ;
les `OSError` remontent telles quelles, avec leur `filename` (chemin du magasin ou
reference). Ce que la personne seule lit, ce sont les textes ranges ici ; ce que
Sophia lira, ce sont les sorties rebaties, qui ne portent que des references. Que
nul modele ne lise les textes est une garde posee en V0-2b2b, pas ici.
"""

import os
import secrets
import stat
from collections.abc import Collection, Mapping
from pathlib import Path
from types import MappingProxyType

from sophia.repertoires import ecrire_tout, exiger_repertoire_prive, ouvrir_repertoire
from sophia.sortie_lecteur import (
    REFERENCE,
    TEXTE_MAX,
    CodeRejet,
    SortieRejetee,
    rebatir_pour_sophia,
    texte_admis,
    valider_sortie,
    verifier_sortie_sophia,
)

MODE_TEXTE = 0o400
# En octets : 4 par caractere UTF-8 au plus, sur le plus long texte du schema.
TAILLE_MAX_TEXTE = 4 * TEXTE_MAX
OCTETS_REFERENCE = 16
LIBELLE = "magasin"
AUCUN_COMPTE: Mapping[str, str] = MappingProxyType({})


class MagasinRefuse(Exception):
    """Le magasin refuse. Le message ne porte ni texte, ni chemin."""


def nouvelle_reference() -> str:
    """32 hex minuscules tires par `secrets` (128 bits) : aucun n'est choisi par le
    modele. Forme mesuree le 2026-11-09 (`secrets.token_hex(16)`, Python 3.14)."""
    return secrets.token_hex(OCTETS_REFERENCE)


def _reference_valide(reference: object) -> bool:
    return type(reference) is str and REFERENCE.motif.fullmatch(reference) is not None


def _encoder(texte: object) -> bytes | None:
    """`texte` en UTF-8, `None` s'il est refuse par `TexteBorne` (`texte_admis`), non
    encodable ou trop grand.

    Rend `None` plutot que lever : levee dans le `except`, l'erreur garderait en
    `__context__` une `UnicodeEncodeError` dont `.object` est le texte (meme
    discipline que `sortie_lecteur.decoder_strict`).
    """
    if type(texte) is not str or not texte_admis(texte, TEXTE_MAX):
        return None
    try:
        octets = texte.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return octets if len(octets) <= TAILLE_MAX_TEXTE else None


def _creer(repertoire: int, reference: str, octets: bytes, crees: list[str]) -> None:
    """Cree `reference` en 0400 avec `octets`, sans jamais ecraser ni suivre de lien.

    `O_CREAT | O_EXCL` echoue sur un nom present, lien symbolique compris, ou qu'il
    pointe (open(2) ; non mesure ici). Le descripteur rendu par la creation ecrit
    malgre le mode 0400 (open(2), et meme geste que `depot._publier`). `fchmod`
    impose 0400 quel que soit le masque.
    """
    try:
        descripteur = os.open(
            reference,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            MODE_TEXTE,
            dir_fd=repertoire,
        )
    except FileExistsError:
        descripteur = None
    if descripteur is None:
        raise MagasinRefuse("magasin : reference deja presente")
    crees.append(reference)
    try:
        ecrire_tout(descripteur, octets)
        os.fchmod(descripteur, MODE_TEXTE)
        os.fsync(descripteur)
    finally:
        os.close(descripteur)


def ranger(repertoire: Path, textes: Mapping[str, str]) -> None:
    """Range chaque texte de `textes` sous sa reference. Leve `MagasinRefuse`, `OSError`.

    Tout est verifie avant la premiere creation : references (grammaire `REFERENCE`),
    textes (la regle de `TexteBorne` : non vides, sans controle ni separateur de
    ligne, au plus `TEXTE_MAX` caracteres ; UTF-8, `TAILLE_MAX_TEXTE` octets), puis le repertoire,
    ouvert sans suivre de lien au dernier composant et exige au compte, ferme aux
    tiers (`repertoires.exiger_repertoire_prive`). Chaque fichier est synchronise, puis le
    repertoire. Un echec en cours de route retire au mieux ce que cet appel a cree,
    puis remonte, portant l'attribut `non_retires` : le tuple des references que le
    retrait n'a pas pu enlever (vide si tout l'a ete). Un arret brutal laisse aussi
    des orphelins, que rien ne signale ; aucune sortie ne les designe
    (`ranger_sortie` ne rend qu'apres `ranger`).
    """
    if not isinstance(textes, Mapping):
        raise MagasinRefuse("magasin : textes invalides")
    encodes: dict[str, bytes] = {}
    for reference, texte in textes.items():
        octets = _encoder(texte)
        if not _reference_valide(reference) or octets is None:
            raise MagasinRefuse("magasin : reference ou texte invalide")
        encodes[reference] = octets
    descripteur = ouvrir_repertoire(repertoire)
    try:
        exiger_repertoire_prive(descripteur, LIBELLE, MagasinRefuse)
        crees: list[str] = []
        try:
            for reference, octets in encodes.items():
                _creer(descripteur, reference, octets, crees)
            os.fsync(descripteur)
        except BaseException as erreur:
            non_retires = []
            for reference in crees:
                try:
                    os.unlink(reference, dir_fd=descripteur)
                except OSError:
                    non_retires.append(reference)
            # Attribut, pas message : l'appelant sait quels orphelins restent.
            erreur.non_retires = tuple(non_retires)
            raise
    finally:
        os.close(descripteur)


def _lire_borne(descripteur: int) -> bytes | None:
    """Ce que rend `descripteur` jusqu'a sa fin, `None` au-dela de `TAILLE_MAX_TEXTE`."""
    morceaux = []
    lus = 0
    while lus <= TAILLE_MAX_TEXTE:
        morceau = os.read(descripteur, TAILLE_MAX_TEXTE + 1 - lus)
        if not morceau:
            return b"".join(morceaux)
        lus += len(morceau)
        morceaux.append(morceau)
    return None


def lire(repertoire: Path, reference: str) -> str:
    """Le texte range sous `reference`, pour la personne. Leve `MagasinRefuse`, `OSError`.

    La reference est verifiee par sa grammaire avant tout acces au systeme de
    fichiers : un nom hors grammaire (`..`, `/`, nul) n'est jamais ouvert. Le
    repertoire est exige comme par `ranger` ; le fichier, ouvert sans suivre de lien
    ni bloquer sur un FIFO, doit etre regulier et tenir en `TAILLE_MAX_TEXTE` octets
    d'UTF-8 strict.
    """
    if not _reference_valide(reference):
        raise MagasinRefuse("magasin : reference hors grammaire")
    repertoire_fd = ouvrir_repertoire(repertoire)
    try:
        exiger_repertoire_prive(repertoire_fd, LIBELLE, MagasinRefuse)
        descripteur = os.open(
            reference,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=repertoire_fd,
        )
    finally:
        os.close(repertoire_fd)
    try:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise MagasinRefuse("magasin : pas un fichier regulier")
        octets = _lire_borne(descripteur)
    finally:
        os.close(descripteur)
    if octets is None:
        raise MagasinRefuse("magasin : texte trop grand")
    texte = None
    # Hors du `except` : `UnicodeDecodeError.object` porte les octets (cf. `_encoder`).
    try:
        texte = octets.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if texte is None:
        raise MagasinRefuse("magasin : texte non UTF-8")
    return texte


def ranger_sortie(
    brut: str | bytes,
    *,
    magasin: Path,
    document: bytes,
    emetteurs: Collection[str] = frozenset(),
    comptes: Mapping[str, str] = AUCUN_COMPTE,
) -> dict[str, object]:
    """Valide la sortie brute du Lecteur, range ses textes, rend ce que Sophia lira.

    Ordre : `valider_sortie` (schema, coherence, `emetteurs`, sous-chaines si
    `document` est un `.txt`), puis `rebatir_pour_sophia` (`comptes`, references),
    puis `ranger`. Rien n'est ecrit avant la fin de la validation, et la sortie
    n'est rendue qu'apres `ranger` : une sortie rendue ne designe que des textes
    ranges. `document` est exige (octets, sinon `SortieRejetee` `ENTREE`) : absent,
    la confrontation au `.txt` serait sautee en silence. Leve `SortieRejetee` (rien
    n'est ecrit), `MagasinRefuse` ou `OSError`.
    """
    if type(document) is not bytes:
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    valide = valider_sortie(brut, emetteurs=emetteurs, document=document)
    sortie, textes = rebatir_pour_sophia(
        valide, comptes=comptes, reference=nouvelle_reference
    )
    verifier_sortie_sophia(sortie, emetteurs=emetteurs, comptes=comptes)
    ranger(magasin, textes)
    return sortie
