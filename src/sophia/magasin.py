"""Magasin des textes du Lecteur : ecrit par notre code seul, lu par la personne.

Chaque texte que rend le Lecteur (libelle, titre, lieu, texte) et chaque IBAN absent
du referentiel `comptes` se range dans un fichier nomme par sa reference, tiree ici
(`nouvelle_reference`) ; seule la reference va a Sophia (`ranger_sortie`). Le magasin
est un repertoire existant, fourni par l'appelant : le lanceur le place hors des
repertoires d'execution et le cree (`--magasin`, V0-2b2b SL4a1). Ce module
n'importe pas le journal : aucun texte n'y entre. Aucun message de `MagasinRefuse` ne porte texte ni chemin ;
les `OSError` de `ranger` et `lire` remontent telles quelles, avec leur
`filename` quand l'appel porte un nom ; sans nom pour les erreurs sur descripteur
(write, fsync, fstat, ENOSPC) et pour l'EINVAL de `ouvrir_repertoire`, sauf `publier_sortie` et `sortie_presente`, qui les
convertissent en `PublicationRefusee` sans chemin. Celles-ci publient les sorties
rebaties (`<empreinte de nom>.json`, 0400, jamais d'ecrasement) dans un repertoire
`sorties` existant et prive, jamais cree ; un NUL dans son chemin donne `SORTIES`.
Ce que la personne seule lit, ce sont les textes ranges ici ; ce que
Sophia lira, ce sont les sorties rebaties, qui ne portent que des references. Que
nul modele ne lise les textes est une garde posee en V0-2b2b, pas ici.
"""

import enum
import json
import os
import secrets
import stat
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from types import MappingProxyType

from sophia.document import LONGUEUR_EMPREINTE, NOM_DOCUMENT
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
    references: list[str] | None = None,
) -> dict[str, object]:
    """Valide la sortie brute du Lecteur, range ses textes, rend ce que Sophia lira.

    Ordre : `valider_sortie` (schema, coherence, `emetteurs`, sous-chaines si
    `document` est un `.txt`), puis `rebatir_pour_sophia` (`comptes`, references),
    puis `ranger`. Rien n'est ecrit avant la fin de la validation, et la sortie
    n'est rendue qu'apres `ranger` : une sortie rendue ne designe que des textes
    ranges. `document` est exige (octets, sinon `SortieRejetee` `ENTREE`) : absent,
    la confrontation au `.txt` serait sautee en silence. Leve `SortieRejetee` (rien
    n'est ecrit), `MagasinRefuse` ou `OSError`. `references`, si fourni, recoit
    apres `ranger` les references que cet appel a rangees : celles que `retirer`
    reprend si la sortie n'est pas publiee.
    """
    if type(document) is not bytes:
        raise SortieRejetee(CodeRejet.ENTREE, "$")
    valide = valider_sortie(brut, emetteurs=emetteurs, document=document)
    sortie, textes = rebatir_pour_sophia(
        valide, comptes=comptes, reference=nouvelle_reference
    )
    verifier_sortie_sophia(sortie, emetteurs=emetteurs, comptes=comptes)
    ranger(magasin, textes)
    if references is not None:
        references.extend(textes)
    return sortie


def retirer(repertoire: Path, references: Iterable[str]) -> tuple[str, ...]:
    """Retire du magasin les `references` qu'un meme essai vient d'y ranger, quand
    sa sortie n'est pas publiee ; rend celles qui restent (vide si aucune).

    Retour arriere de cet essai, pas une suppression au sens du principe 5 de
    `docs/cadrage.md` (decision V5 de la personne, SL4b2d) : rien d'autre que les
    `references` n'est touche. Leur grammaire est verifiee avant tout acces au
    systeme de fichiers (`MagasinRefuse`, rien n'est retire). Le repertoire est
    ouvert et exige comme par `ranger` ; chaque nom est retire par `unlink` relatif
    a ce descripteur, qui ne suit pas de lien au dernier composant (unlink(2)), puis
    le repertoire est synchronise. Une reference deja absente est retiree. Restent :
    toutes si le repertoire ne s'ouvre pas ou n'est pas prive ; celles dont `unlink`
    echoue ; et celles retirees si la synchronisation echoue, le retrait n'etant
    alors pas durable. Aucune `OSError` ne remonte.
    """
    demandees = tuple(references)
    if not all(_reference_valide(reference) for reference in demandees):
        raise MagasinRefuse("magasin : reference hors grammaire")
    try:
        descripteur = ouvrir_repertoire(repertoire)
    except OSError:
        return demandees
    restantes: list[str] = []
    retirees: list[str] = []
    try:
        try:
            exiger_repertoire_prive(descripteur, LIBELLE, MagasinRefuse)
        except OSError, MagasinRefuse:
            return demandees
        for reference in demandees:
            try:
                os.unlink(reference, dir_fd=descripteur)
            except FileNotFoundError:
                continue
            except OSError:
                restantes.append(reference)
                continue
            retirees.append(reference)
        try:
            os.fsync(descripteur)
        except OSError:
            restantes += retirees
    finally:
        _fermer(descripteur)
    return tuple(r for r in demandees if r in restantes)


MODE_SORTIE = 0o400
SUFFIXE_SORTIE = ".json"
LIBELLE_SORTIES = "sorties"


class CodePublication(enum.Enum):
    """Pourquoi une publication est refusee : ensemble ferme."""

    SORTIES = "sorties"
    PRESENTE = "presente"
    ECRITURE = "ecriture"


class PublicationRefusee(Exception):
    """La publication d'une sortie est refusee. `args == (code,)` : ni chemin, ni
    contenu, ni cause chainee. Ne derive pas de `ValueError`."""

    def __init__(self, code: CodePublication) -> None:
        super().__init__(code)
        self.code = code


class _SortiesNonPrivees(Exception):
    """Interne : `exiger_repertoire_prive` refuse les sorties."""


def _nom_publie(nom: object) -> str | None:
    """Nom de la sortie publiee pour le document `nom`, `None` si `nom` n'est pas un
    nom de document (`NOM_DOCUMENT`)."""
    if type(nom) is not str or NOM_DOCUMENT.fullmatch(nom) is None:
        return None
    return nom[:LONGUEUR_EMPREINTE] + SUFFIXE_SORTIE


def canonique(sortie: object) -> bytes | None:
    """JSON canonique de `sortie` en octets ASCII, `None` s'il n'est pas serialisable.

    Rend `None` plutot que lever, meme motif que `_encoder` : levee dans le `except`,
    l'erreur garderait en `__context__` une exception qui porte la valeur. Toute
    `Exception` (un `Mapping` dont l'iteration ou `__getitem__` leve, `RecursionError`
    comprise) rend `None`, sauf `MemoryError` qui traverse. Une cle de premier niveau
    qui n'est pas un `str` rend `None` (json la convertirait en texte en silence).
    """
    if not isinstance(sortie, Mapping):
        return None
    try:
        donnees = dict(sortie)
        if any(type(cle) is not str for cle in donnees):
            return None
        return json.dumps(
            donnees,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("ascii")
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - echec ferme : toute erreur est un refus.
        return None


def _fermer(descripteur: int) -> bool:
    """Ferme `descripteur` ; rend `False` si `os.close` leve une `OSError` (erreur
    d'ecriture differee d'un systeme de fichiers reseau), qui n'est pas propagee."""
    try:
        os.close(descripteur)
    except OSError:
        return False
    return True


def _ouvrir_sorties(sorties: Path) -> int:
    """Descripteur des `sorties`, exigees existantes et privees ; jamais creees.

    Leve `PublicationRefusee` `SORTIES` (hors des blocs `except`), fd ferme : absent,
    lien, non prive, `OSError` ou `ValueError` de l'ouverture (NUL dans le chemin ;
    mesure : `ouvrir_repertoire(Path("a\\0b"))` leve `ValueError`). Un `TypeError`
    (`sorties` ni `str` ni `os.PathLike` rendant un `str`, mesure :
    `ouvrir_repertoire(3)`) est un defaut de l'appelant : il traverse.
    """
    try:
        descripteur = ouvrir_repertoire(sorties)
    except OSError, ValueError:
        descripteur = None
    if descripteur is None:
        raise PublicationRefusee(CodePublication.SORTIES)
    try:
        exiger_repertoire_prive(descripteur, LIBELLE_SORTIES, _SortiesNonPrivees)
        prive = True
    except OSError, _SortiesNonPrivees:
        prive = False
    except BaseException:
        _fermer(descripteur)
        raise
    if not prive:
        _fermer(descripteur)
        raise PublicationRefusee(CodePublication.SORTIES)
    return descripteur


def _lier_sortie(
    repertoire: int, nom: str, octets: bytes
) -> tuple[CodePublication, int | None] | None:
    """Lie dans `repertoire`, sous `nom`, un fichier 0400 qui porte `octets`.

    Rend `None` si publie, sinon `(code, errno)` : l'errno de l'`OSError` de l'etape
    en cause pour `ECRITURE` (ouverture du temporaire, ecriture, `fchmod`, `fsync`,
    lien, fermeture du temporaire apres lien, synchronisation du repertoire), `None`
    pour `PRESENTE` (`nom` existe deja : rien n'est touche). Jamais `SORTIES`. Forme
    de `depot._publier` (`O_TMPFILE` cree dans le repertoire, lie par
    `/proc/self/fd` avec `dst_dir_fd` et `follow_symlinks=True`), sans reprise de son
    commentaire de mesure : voir `depot._publier`. Appelants : `publier_sortie` et
    `souvenirs.ecrire_souvenir`. Apres un lien reussi, une `OSError` de la fermeture
    du temporaire ou de la synchronisation du repertoire retire le nom au mieux ; une
    autre exception ne le retire au mieux que si elle tombe pendant la
    synchronisation du repertoire (interruption comprise) ; si ce retrait echoue
    aussi, le nom reste publie alors que l'appelant recoit `ECRITURE` (heritage, non
    corrige ici). L'`OSError` devient `ECRITURE`, toute autre exception est relancee.
    Une fermeture qui echoue sur un chemin deja en refus ne remplace pas ce refus.
    Fenetre non couverte : entre le retour d'`os.link` et le debut de la
    synchronisation du repertoire, fermeture du temporaire comprise, une exception
    autre que l'`OSError` de la fermeture (`KeyboardInterrupt`) n'atteint pas le
    retrait et laisse le nom publie (mesure 2026-11-15 par
    `souvenirs.ecrire_souvenir`, alors sur une copie de cette sequence : passe
    hostile 1 V0-3b, repro a3, SIGINT juste apres le lien, la reprise rend
    `PRESENT` ; la fermeture comprise est mesuree par le banc
    `test_pub_keyboardinterrupt_a_la_fermeture_du_temporaire_apres_le_lien_laisse_le_nom_publie`
    de tests/test_magasin.py, qui leve `KeyboardInterrupt` de facon synchrone depuis
    un `os.close` substitue : un futur masque de SIGINT ne le verrait pas, il ne
    prouve donc que l'absence de retrait, pas la livraison d'un vrai signal) ; le
    fichier publie est alors complet et synchronise.
    """
    try:
        temporaire = os.open(
            ".",
            os.O_TMPFILE | os.O_WRONLY | os.O_CLOEXEC,
            MODE_SORTIE,
            dir_fd=repertoire,
        )
    except OSError as erreur:
        return CodePublication.ECRITURE, erreur.errno
    refus: tuple[CodePublication, int | None] | None = None
    # Pas `_fermer` : il ne rend pas l'errno de la fermeture, cause de l'`ECRITURE`.
    ferme = True
    fermeture: int | None = None
    try:
        ecrire_tout(temporaire, octets)
        os.fchmod(temporaire, MODE_SORTIE)
        os.fsync(temporaire)
        os.link(
            f"/proc/self/fd/{temporaire}",
            nom,
            dst_dir_fd=repertoire,
            follow_symlinks=True,
        )
    except FileExistsError:
        refus = CodePublication.PRESENTE, None
    except OSError as erreur:
        refus = CodePublication.ECRITURE, erreur.errno
    finally:
        try:
            os.close(temporaire)
        except OSError as erreur:
            ferme, fermeture = False, erreur.errno
    if refus is not None:
        return refus
    try:
        if not ferme:
            raise OSError  # la cause rapportee est `fermeture`, pas cette erreur.
        os.fsync(repertoire)
    except BaseException as erreur:
        try:
            os.unlink(nom, dir_fd=repertoire)
        except OSError:
            pass
        if not isinstance(erreur, OSError):
            raise
        refus = CodePublication.ECRITURE, erreur.errno if ferme else fermeture
    return refus


def publier_sortie(sorties: Path, nom: str, sortie: Mapping[str, object]) -> str:
    """Publie `sortie` dans `sorties` sous `<empreinte de nom>.json` ; rend ce nom.

    `nom` est un nom de document (`NOM_DOCUMENT`) : la sortie porte son empreinte.
    Contenu : JSON canonique (ASCII, cles triees, sans espace), fichier 0400, jamais
    d'ecrasement. `sorties` doit exister, au compte, ferme aux tiers : jamais cree.
    Leve `PublicationRefusee` : `SORTIES` (absent, lien, non prive), `PRESENTE` (le
    nom existe, rien n'est touche), `ECRITURE` (`nom` ou `sortie` invalides, dont une
    cle de premier niveau non `str` ou un `Mapping` qui leve ; ou une `OSError` du
    temporaire, du lien, de la fermeture du temporaire apres lien ou de la
    synchronisation, `EXDEV` et `EOPNOTSUPP` compris). Une autre exception
    (`KeyboardInterrupt`, `MemoryError`, `TypeError` si `sorties` est de mauvais
    type) traverse. L'echec de fermeture du
    repertoire n'est pas propage : il ne change ni le succes ni le refus (au mieux,
    non mesure). Le refus est leve hors de tout `except` : aucune cause chainee ne
    retient chemin ni contenu.
    """
    publie = _nom_publie(nom)
    octets = canonique(sortie)
    if publie is None or octets is None:
        raise PublicationRefusee(CodePublication.ECRITURE)
    descripteur = _ouvrir_sorties(sorties)
    try:
        refus = _lier_sortie(descripteur, publie, octets)
    finally:
        _fermer(descripteur)
    if refus is not None:
        raise PublicationRefusee(refus[0])
    return publie


def sortie_presente(sorties: Path, nom: str) -> bool:
    """Vrai si la sortie du document `nom` existe deja dans `sorties` (sans suivre de
    lien : un lien du meme nom compte comme present).

    Pre-controle : ne remplace pas le refus `PRESENTE` de `publier_sortie`. Meme
    refus `SORTIES` que lui si `sorties` est absent ou non prive ; `nom` invalide ou
    toute autre `OSError` de `stat` : `ECRITURE` / `SORTIES` respectivement. Un
    `TypeError` (`sorties` de mauvais type), `KeyboardInterrupt` et `MemoryError`
    traversent.
    """
    publie = _nom_publie(nom)
    if publie is None:
        raise PublicationRefusee(CodePublication.ECRITURE)
    descripteur = _ouvrir_sorties(sorties)
    try:
        try:
            os.stat(publie, dir_fd=descripteur, follow_symlinks=False)
            present: bool | None = True
        except FileNotFoundError:
            present = False
        except OSError:
            present = None
    finally:
        _fermer(descripteur)
    if present is None:
        raise PublicationRefusee(CodePublication.SORTIES)
    return present
