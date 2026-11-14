"""Relecture des sorties publiees, pour Sophia : revalidees, bornees, sans texte.

Une sortie publiee (`magasin.publier_sortie`) derive d'un document tiers : relue, elle
est une entree tierce. Elle n'est rendue qu'apres revalidation contre `SCHEMA_SORTIE`
(`verifier_sortie_sophia`) et seulement si ses octets sont exactement son JSON
canonique (`magasin.canonique`) : ce sont ces octets-la, lus une seule fois, qui sont
rendus. Ainsi revalidee, une sortie est une donnee structuree au sens de
`docs/cadrage.md` §4 (decision D6 de la personne, 2026-11-13, `docs/DOMAINE.md`).
Le moyen de la pousser a Sophia (hook `SessionStart`) est hors de ce module.

Aucun message de `SortieIllisible` ne porte chemin ni contenu, et elle n'enchaine
aucune exception. Ce module n'importe ni le journal ni le crochet.
"""

import enum
import errno
import json
import os
import re
import stat
from collections.abc import Collection, Mapping
from pathlib import Path
from types import MappingProxyType

from sophia.document import LONGUEUR_EMPREINTE
from sophia.magasin import MODE_SORTIE, SUFFIXE_SORTIE, canonique
from sophia.repertoires import exiger_repertoire_prive, ouvrir_repertoire
from sophia.sortie_lecteur import (
    CodeRejet,
    SortieRejetee,
    _exiger_comptes,
    decoder_strict,
    verifier_rebatie,
    verifier_sortie_sophia,
)

# A appliquer par `fullmatch` : `$` laisserait passer un saut de ligne final.
NOM_SORTIE = re.compile(
    rf"[0-9a-f]{{{LONGUEUR_EMPREINTE}}}{re.escape(SUFFIXE_SORTIE)}", re.ASCII
)
# En octets : le plus grand JSON canonique d'un objet admis par
# `verifier_sortie_sophia`, calcule le 2026-11-13 (Python 3.14.7) sur l'objet qui
# prend a chaque champ sa plus longue valeur : les deux blocs presents (le schema de
# sortie ne verifie pas leur coherence avec `type_document` ; `verifier_rebatie`, qui
# la refuse, passe apres la borne, qui reste donc large), invitation hors journee
# entiere (deux horodatages UTC de 20 signes, deux dates nulles), montant
# `-MONTANT_MAX_CENTIMES`, toutes les anomalies, trois identifiants de 64 signes
# (`IDENTIFIANT_COMPTE`), plus longue valeur de chaque enumeration. Suppose : un
# identifiant d'emetteur tient lui aussi en 64 signes ASCII ; `emetteurs` n'a pas de
# grammaire, et une sortie qui en porte un plus long est refusee (`TAILLE`).
TAILLE_MAX_SORTIE = 1029
# Decision de la personne du 2026-11-13 (Q4) : au-dela, les sorties sont refusees
# en bloc (`TROP_ENTREES`) plutot que tronquees dans un ordre que le repertoire choisit.
MAX_ENTREES = 10_000
# Budget par defaut de `rendre_sorties`, en caracteres : la valeur de la decision Q4
# de la personne (2026-11-13), sous le plafond de 10 000 caracteres d'un
# `additionalContext` (documente, non mesure ; registre SL5). Ce n'est plus le budget
# du crochet `SessionStart` : la decision (A) du 2026-11-14 borne son objet stdout a
# `select.PIPE_BUF` octets, et il derive ses budgets de cette borne
# (`crochet_claude_code._rendre`). Reste le defaut d'un appel direct.
BUDGET_SORTIES = 8000
LIBELLE_SORTIES = "sorties"


class CodeIllisible(enum.Enum):
    """Pourquoi une sortie n'est pas relue : ensemble ferme."""

    NOM = "nom"
    SORTIES = "sorties"
    TROP_ENTREES = "trop_entrees"
    TYPE = "type"
    LIEN = "lien"
    MODE = "mode"
    REMPLACEE = "remplacee"
    TAILLE = "taille"
    ENCODAGE = "encodage"
    JSON = "json"
    SCHEMA = "schema"
    CANONIQUE = "canonique"


class SortieIllisible(Exception):
    """Une sortie, ou le repertoire des sorties, est refusee a la relecture.

    `args == (code,)` : ni chemin, ni contenu, ni cause chainee. Ne derive pas de
    `ValueError`.
    """

    def __init__(self, code: CodeIllisible) -> None:
        super().__init__(code)
        self.code = code


class _SortiesNonPrivees(Exception):
    """Interne : `exiger_repertoire_prive` refuse les sorties."""


# errno de `os.open(O_NOFOLLOW | O_NONBLOCK)` sur ce qui n'est pas un fichier
# regulier ouvrable, mesures le 2026-11-13 (Python 3.14.7, Linux) : lien symbolique
# `ELOOP`, socket Unix `ENXIO`. Un FIFO s'ouvre (sans ecrivain compris). L'entree est
# classee par `os.stat` avant l'ouverture : ces cas ne surviennent plus que si elle est
# remplacee entre les deux.
_CODE_PAR_ERRNO = {errno.ELOOP: CodeIllisible.LIEN, errno.ENXIO: CodeIllisible.TYPE}


def _nom_valide(nom: object) -> bool:
    return type(nom) is str and NOM_SORTIE.fullmatch(nom) is not None


def _exiger_referentiels(
    emetteurs: Collection[str], comptes: Mapping[str, str]
) -> tuple[frozenset[str], Mapping[str, str]]:
    """Copies figees des referentiels, a passer a chaque relecture : un iterable a
    usage unique (generateur) serait sinon epuise par la premiere sortie relue
    (`verifier_sortie_sophia` itere `emetteurs` a chaque appel).

    Leve `SortieRejetee` (`ENTREE`) sur des referentiels mal formes, comme
    `verifier_sortie_sophia` : un defaut de l'appelant, pas de la sortie, qu'il ne
    faut pas compter comme une sortie ecartee. La copie de `comptes` est celle qui
    est exigee bien formee.
    """
    if isinstance(emetteurs, (str, bytes)) or not isinstance(comptes, Mapping):
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    comptes_figes = MappingProxyType(dict(comptes))
    _exiger_comptes(comptes_figes)
    return frozenset(emetteurs), comptes_figes


def _ouvrir_sorties(sorties: Path) -> int:
    """Descripteur des `sorties`, exigees existantes et privees ; jamais creees.

    Leve `SortieIllisible` `SORTIES` (hors des blocs `except`), fd ferme : absent,
    lien, non prive, `OSError` ou `ValueError` de l'ouverture (NUL dans le chemin).
    Un `TypeError` (`sorties` de mauvais type) traverse. Forme de
    `magasin._ouvrir_sorties`.
    """
    try:
        descripteur = ouvrir_repertoire(sorties)
    except OSError, ValueError:
        descripteur = None
    if descripteur is None:
        raise SortieIllisible(CodeIllisible.SORTIES)
    try:
        exiger_repertoire_prive(descripteur, LIBELLE_SORTIES, _SortiesNonPrivees)
        prive = True
    except OSError, _SortiesNonPrivees:
        prive = False
    except BaseException:
        os.close(descripteur)
        raise
    if not prive:
        os.close(descripteur)
        raise SortieIllisible(CodeIllisible.SORTIES)
    return descripteur


def _lire_borne(descripteur: int, maximum: int) -> bytes | None:
    """Ce que rend `descripteur` jusqu'a sa fin, `None` au-dela de `maximum` octets.
    Forme de `magasin._lire_borne`, dont la borne est fixe."""
    morceaux = []
    lus = 0
    while lus <= maximum:
        morceau = os.read(descripteur, maximum + 1 - lus)
        if not morceau:
            return b"".join(morceaux)
        lus += len(morceau)
        morceaux.append(morceau)
    return None


def _classer(etat: os.stat_result) -> CodeIllisible | None:
    """Le refus que vaut l'etat d'une entree, `None` si elle peut etre lue."""
    if stat.S_ISLNK(etat.st_mode):
        return CodeIllisible.LIEN
    if not stat.S_ISREG(etat.st_mode):
        return CodeIllisible.TYPE
    if etat.st_nlink != 1:
        return CodeIllisible.LIEN
    if stat.S_IMODE(etat.st_mode) != MODE_SORTIE or etat.st_uid != os.geteuid():
        return CodeIllisible.MODE
    return None


def _lire(
    repertoire: int,
    nom: str,
    *,
    emetteurs: Collection[str],
    comptes: Mapping[str, str],
) -> tuple[bytes, dict[str, object]]:
    """Les octets de la sortie `nom` de `repertoire` et l'objet qu'ils portent.

    `nom` est deja dans la grammaire. Chaque refus est leve hors de tout `except`.
    L'entree est classee avant d'etre ouverte : un etat qui lui est propre (lien, FIFO,
    mode 0000, autre proprietaire) l'ecarte au lieu de faire echouer l'ouverture, et
    le classement n'ouvre jamais un FIFO. Un FIFO substitue entre `stat` et `open` est
    en revanche ouvert, sans bloquer grace a `O_NONBLOCK`, puis ecarte (REMPLACEE) :
    ne pas retirer ce drapeau. Une `OSError` de l'ouverture d'une entree classee
    lisible (refus d'un module de securite, bail, `chmod` concurrent du compte)
    traverse.
    """
    # `stat` sans suivre de lien ne demande aucun droit Unix sur l'entree elle-meme,
    # seulement la recherche dans le repertoire (stat(2), Linux man-pages) : un mode
    # 0000 se classe ici `MODE` sans EACCES (mesure le 2026-11-14, sonde P2 du
    # registre SL5, non root) ; un autre proprietaire de meme (mesure, sonde P10-1 :
    # /etc/shadow, root 0000, classe MODE sans open). Un module de securite (LSM)
    # peut refuser le `stat` (EACCES) : residuel accepte, compte sophia ou root.
    avant = os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
    code = _classer(avant)
    if code is not None:
        raise SortieIllisible(code)
    try:
        descripteur = os.open(
            nom,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=repertoire,
        )
    except OSError as erreur:
        code = _CODE_PAR_ERRNO.get(erreur.errno)
        if code is None:
            raise
    if code is not None:
        raise SortieIllisible(code)
    try:
        etat = os.fstat(descripteur)
        if (etat.st_dev, etat.st_ino) != (avant.st_dev, avant.st_ino):
            # Remplacee entre `stat` et ouverture : ce n'est plus l'entree classee.
            code = CodeIllisible.REMPLACEE
        else:
            code = _classer(etat)
        if code is None:
            octets = _lire_borne(descripteur, TAILLE_MAX_SORTIE)
            if octets is None:
                code = CodeIllisible.TAILLE
    finally:
        os.close(descripteur)
    if code is not None:
        raise SortieIllisible(code)
    if not octets.isascii():
        raise SortieIllisible(CodeIllisible.ENCODAGE)
    donnees = None
    try:
        donnees = decoder_strict(octets, TAILLE_MAX_SORTIE)
    except SortieRejetee:
        code = CodeIllisible.JSON
    if code is None:
        try:
            verifier_sortie_sophia(donnees, emetteurs=emetteurs, comptes=comptes)
            verifier_rebatie(donnees)
        except SortieRejetee:
            code = CodeIllisible.SCHEMA
    if code is not None:
        raise SortieIllisible(code)
    if canonique(donnees) != octets:
        raise SortieIllisible(CodeIllisible.CANONIQUE)
    return octets, donnees


def _lister(repertoire: int, maximum: int) -> tuple[tuple[str, ...], int]:
    """Voir `lister_sorties`, sur un descripteur deja exige prive."""
    retenus = []
    ecartes = 0
    examinees = 0
    # `scandir` sur un descripteur : le descripteur reste utilisable apres
    # (mesure le 2026-11-13, Python 3.14.7).
    with os.scandir(repertoire) as entrees:
        for entree in entrees:
            examinees += 1
            if examinees > MAX_ENTREES:
                break
            if not _nom_valide(entree.name):
                ecartes += 1
                continue
            try:
                instant = entree.stat(follow_symlinks=False).st_mtime_ns
            except FileNotFoundError:
                # Retrait concurrent : seul etat illisible benin. Toute autre
                # `OSError` (EIO, EMFILE...) est une panne, qui traverse : `stat`
                # sans suivre de lien ne depend d'aucun droit sur l'entree
                # (stat(2)), un EACCES ici vient du repertoire, pas d'elle (droits
                # Unix ; un LSM peut aussi le refuser sur l'entree : residuel accepte).
                ecartes += 1
                continue
            retenus.append((instant, entree.name))
    if examinees > MAX_ENTREES:
        raise SortieIllisible(CodeIllisible.TROP_ENTREES)
    retenus.sort(reverse=True)
    return tuple(nom for _, nom in retenus[:maximum]), ecartes


def lire_sortie(
    sorties: Path,
    nom: str,
    *,
    emetteurs: Collection[str],
    comptes: Mapping[str, str],
) -> dict[str, object]:
    """La sortie `nom` de `sorties`, revalidee. Leve `SortieIllisible`, `OSError`.

    Ordre : grammaire de `nom` (`NOM`) avant tout acces au systeme de fichiers ;
    referentiels (`SortieRejetee` `ENTREE`, qui traverse) ; repertoire existant et
    prive (`SORTIES`) ; avant toute ouverture, par `stat` sans suivre de lien : pas un
    lien (`LIEN`), fichier regulier (`TYPE`), a un seul lien (`LIEN`), 0400 et au
    compte (`MODE`), un autre proprietaire compris sans privilege ; ouverture sans
    suivre de lien ni bloquer, puis memes controles sur le fichier ouvert, qui doit
    etre l'entree classee (`REMPLACEE`, ou `LIEN`/`TYPE` si l'ouverture le revele) ;
    au plus `TAILLE_MAX_SORTIE` octets (`TAILLE`) ; ASCII (`ENCODAGE`) ; JSON strict
    (`JSON`) ; objet de `SCHEMA_SORTIE` resolu contre `emetteurs` et `comptes`, de
    la forme que `rebatir_pour_sophia` produit (`verifier_rebatie`) (`SCHEMA`) ;
    octets egaux a son JSON canonique (`CANONIQUE`). Les octets sont lus une fois :
    ceux qui sont valides sont ceux que porte l'objet rendu. Une autre
    `OSError` (fichier absent, lecture en echec, ouverture refusee d'une entree
    classee lisible) traverse, `filename` reduit a `nom` ; un `TypeError` (`sorties`
    de mauvais type) aussi. Les referentiels sont copies une fois (iterable a usage
    unique admis).
    """
    if not _nom_valide(nom):
        raise SortieIllisible(CodeIllisible.NOM)
    emetteurs, comptes = _exiger_referentiels(emetteurs, comptes)
    repertoire = _ouvrir_sorties(sorties)
    try:
        _, sortie = _lire(repertoire, nom, emetteurs=emetteurs, comptes=comptes)
    finally:
        os.close(repertoire)
    return sortie


def lister_sorties(sorties: Path, *, maximum: int) -> tuple[tuple[str, ...], int]:
    """Les noms de sorties de `sorties`, les plus recentes d'abord, et le compte des
    entrees ecartees. Leve `SortieIllisible` `SORTIES` ou `TROP_ENTREES`,
    `ValueError`, `OSError`, `TypeError`.

    Seuls les noms de la grammaire `NOM_SORTIE` sont retenus ; les autres, et ceux
    retirees pendant le listage, sont comptes, jamais nommes. Ordre : `(st_mtime_ns,
    nom)` decroissant, sans suivre de lien (le lien est retenu ici, refuse a la
    lecture). Au plus `maximum` noms (entier positif ou nul, sinon `ValueError`).
    Au-dela de `MAX_ENTREES` entrees examinees, toutes noms confondus : `TROP_ENTREES`. Une `OSError` autre que
    l'absence d'une entree (retrait concurrent, comptee) traverse, `filename` reduit
    au nom de l'entree ; un `TypeError` (`sorties` de mauvais type) aussi.
    """
    if type(maximum) is not int or maximum < 0:
        raise ValueError("maximum : entier positif ou nul attendu")
    repertoire = _ouvrir_sorties(sorties)
    try:
        return _lister(repertoire, maximum)
    finally:
        os.close(repertoire)


def _ligne_compte(omises: int, ecartees: int) -> str:
    return (
        json.dumps(
            {"ecartees": ecartees, "omises": omises},
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    )


# Les deux comptes portent sur des entrees examinees : chacun tient en `MAX_ENTREES`.
# Ce que tout budget de `rendre_sorties` reserve a la ligne de compte : son minimum,
# et ce dont un appelant qui derive son budget a besoin (`crochet_claude_code._rendre`).
RESERVE_COMPTE = len(_ligne_compte(MAX_ENTREES, MAX_ENTREES))


def rendre_sorties(
    sorties: Path,
    *,
    emetteurs: Collection[str],
    comptes: Mapping[str, str],
    budget: int = BUDGET_SORTIES,
) -> str:
    """Les sorties valides de `sorties`, une ligne JSON canonique chacune, les plus
    recentes d'abord, en au plus `budget` caracteres ASCII.

    La derniere ligne compte, sans les nommer, les sorties `omises` et `ecartees` :
    `{"ecartees":E,"omises":O}`. Une sortie refusee a la relecture (`SortieIllisible`,
    referentiel ancien compris) ou retiree entre listage et relecture est ecartee :
    comptee, ni deplacee ni
    retiree (decision Q5, 2026-11-13) ; une entree hors grammaire aussi. La premiere
    sortie valide qui ne tient plus dans le budget n'est pas coupee : elle et toutes
    les suivantes, non lues, sont omises ; aucune plus ancienne ne vient combler.
    `ecartees` est un minimum : les sorties omises ne sont pas lues, et celles qui
    auraient ete ecartees n'y figurent pas.
    Leve `SortieIllisible` `SORTIES` (repertoire refuse) ou `TROP_ENTREES` (plus de
    `MAX_ENTREES` entrees), `SortieRejetee` `ENTREE` (referentiels), `ValueError`
    (budget non entier ou trop petit pour la ligne de compte). Un etat propre a une
    sortie (lien, type, mode, proprietaire) l'ecarte avant toute ouverture. Toute
    `OSError` autre que l'absence d'une sortie traverse : panne (EIO, EMFILE), ou
    ouverture refusee d'une sortie classee lisible (refus d'un module de securite,
    bail) ; echec ferme, rien rendu, `filename` reduit au nom ; un `TypeError`
    (`sorties` de mauvais type) aussi. Les referentiels sont copies une fois.
    """
    if type(budget) is not int or budget < RESERVE_COMPTE:
        raise ValueError("budget : entier au moins egal a la ligne de compte attendu")
    emetteurs, comptes = _exiger_referentiels(emetteurs, comptes)
    disponible = budget - RESERVE_COMPTE
    lignes: list[str] = []
    omises = 0
    repertoire = _ouvrir_sorties(sorties)
    try:
        noms, ecartees = _lister(repertoire, MAX_ENTREES)
        for rang, nom in enumerate(noms):
            try:
                octets, _ = _lire(repertoire, nom, emetteurs=emetteurs, comptes=comptes)
            except SortieIllisible, FileNotFoundError:
                # `FileNotFoundError` : retrait entre listage et relecture. Une
                # autre `OSError` survient sur une sortie deja classee lisible
                # (`_lire`) : panne, refus d'un module de securite, bail, ou `chmod`
                # concurrent du compte entre `stat` et `open` (residuel accepte :
                # sortie MODE, sondee P10) ; compter tout EACCES ferait d'un refus du
                # repertoire entier N sorties ecartees. Elle traverse (echec ferme).
                ecartees += 1
                continue
            ligne = octets.decode("ascii") + "\n"
            if len(ligne) > disponible:
                omises = len(noms) - rang
                break
            lignes.append(ligne)
            disponible -= len(ligne)
    finally:
        os.close(repertoire)
    lignes.append(_ligne_compte(omises, ecartees))
    return "".join(lignes)
