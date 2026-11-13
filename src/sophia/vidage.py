"""Vidage de la boite d'entree : chaque document lu une fois, ses essais soldes.

Neutre : ne connait ni le moteur ni ses codes (decision V1 de la personne, SL4b2d).
La lecture d'un document est injectee (`lire`) : elle rend sur un succes, ou leve
`LectureEchouee`, qui porte l'`Issue` deja classee par l'adaptateur. Bibliotheque :
aucun appelant automatique.

Le verrou du Lecteur est pris par l'appelant et tenu pendant tout le vidage ; il
n'est ni repris ni relache ici. Strictement sequentiel, dans le fil de l'appelant :
ni fil, ni `fork`, ni gestionnaire de signal (N3). Le verrou ne protege pas d'un
geste concurrent du meme processus : `flock` sur la description qui le tient
reussit (mesure citee a `quarantaine._exiger_verrou`).

Avant le premier document : la quarantaine ne recoupe aucun repertoire du lancement
(B9, `disjonction.verifier_disjoint`), puis le verrou et les lieux de la quarantaine
sont exiges (`quarantaine.verifier_lieux`). La boite est ensuite listee une fois, par
descripteur ; cette liste est figee (V3) : un document depose pendant le vidage
attend le suivant. Ordre : `st_mtime_ns` puis nom, lus sans suivre de lien. Un nom
hors `NOM_DOCUMENT` et un PDF de plus de `TAILLE_MAX_PDF` octets sont ignores, sans
essai ni lecture, a chaque vidage (V4). Chaque document est tente une fois (B6) :
une sortie deja publiee le saute sans essai (`magasin.sortie_presente`) ; sinon un
essai est compte (`quarantaine.commencer_essai`), le document lu, puis l'essai
solde selon l'issue (`essais.arrete_le_vidage` pour l'arret).

Un solde ou une mise en quarantaine qui leve n'est jamais suivi d'une annulation :
le compteur ne porte peut-etre plus l'essai (`ETAT`). Une lecture qui leve autre
chose que `LectureEchouee` (une `Exception`) fait annuler l'essai, puis remonte telle
quelle, meme si l'annulation echoue ; une `BaseException` qui n'est pas une
`Exception` (`KeyboardInterrupt`) remonte sans annulation : l'essai reste compte
(B7). Dans ces deux cas, aucun `Rapport` n'est rendu.

Le `Rapport` ne porte que des noms de documents (`NOM_DOCUMENT`), des codes fermes et
des references du magasin : ni chemin, ni texte de document, ni nom hors grammaire.
"""

import enum
import os
import stat
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from sophia.disjonction import LancementRefuse, verifier_disjoint
from sophia.document import NOM_DOCUMENT, TAILLE_MAX_PDF
from sophia.essais import Issue, arrete_le_vidage
from sophia.magasin import PublicationRefusee, sortie_presente
from sophia.quarantaine import (
    ESSAIS_MAX,
    CodeQuarantaine,
    Epuise,
    Essai,
    QuarantaineRefusee,
    annuler_essai,
    commencer_essai,
    mettre_en_quarantaine,
    solder_essai,
    verifier_lieux,
)
from sophia.repertoires import BOITE_ENTREE, ouvrir_repertoire
from sophia.sortie_lecteur import REFERENCE

EXTENSION_PDF = "pdf"
# Refus de la quarantaine qui disent le document change ou parti depuis son depot
# (`QuarantaineRefusee`, quarantaine.py:104-109) ; les autres sont une panne.
_ALTERATIONS_QUARANTAINE = frozenset(
    {CodeQuarantaine.DOCUMENT_ABSENT, CodeQuarantaine.DOCUMENT_ALTERE}
)


class CodeVidage(enum.StrEnum):
    # La quarantaine recoupe un repertoire du lancement, ou ne se resout pas (B9).
    DISJONCTION = "disjonction"
    # La boite ne s'ouvre pas, ne se liste pas, ou l'etat d'un nom ne se lit pas.
    BOITE = "boite"
    # Ignores, sans essai ni lecture.
    HORS_GRAMMAIRE = "hors_grammaire"
    PDF_TROP_GRAND = "pdf_trop_grand"
    # Liste, puis parti avant que son etat soit lu.
    DOCUMENT_ABSENT = "document_absent"


# (nom, issue, code, detail) : `detail`, le code de la couche refusante d'une lecture
# (`LectureEchouee.detail`), seul a nommer par exemple un sous-type d'enveloppe (V7).
type Arret = tuple[str | None, Issue, enum.Enum, enum.Enum | None]


class LectureEchouee(Exception):
    """La lecture injectee de `vider` refuse le document : `issue` est deja classee.

    `verification` est le code ferme du refus, `detail` celui de la couche
    refusante s'il y en a un ; `non_retires`, les references du magasin que cet
    essai a rangees et n'a pas retirees : peut-etre designees par une sortie (aucun
    retour arriere n'est tente pour `ecriture`). Des types attendus,
    sinon `TypeError` a la construction. `str()` rend `issue` ; `args` ne contient
    rien d'autre qu'elle."""

    def __init__(
        self,
        issue: Issue,
        verification: enum.Enum,
        detail: enum.Enum | None = None,
        *,
        non_retires: tuple[str, ...] = (),
    ) -> None:
        if type(issue) is not Issue:
            raise TypeError("issue attendue")
        if not isinstance(verification, enum.Enum):
            raise TypeError("code de verification attendu")
        if detail is not None and not isinstance(detail, enum.Enum):
            raise TypeError("code de detail attendu")
        if type(non_retires) is not tuple or not all(
            type(r) is str and REFERENCE.motif.fullmatch(r) is not None
            for r in non_retires
        ):
            raise TypeError("references du magasin attendues")
        super().__init__(issue)
        self.issue = issue
        self.verification = verification
        self.detail = detail
        self.non_retires = non_retires

    def __str__(self) -> str:
        return str(self.issue)


@dataclass(frozen=True)
class Rapport:
    """Ce que le vidage a fait, en noms de documents et en codes.

    `traites` : sortie publiee. `quarantaines` : (nom, issue), `None` pour un
    document epuise sans verdict. `alterations` : (nom, code), le document saute sans
    essai use. `deja_faits` : sortie publiee par un autre entre le pre-controle et la
    publication (anomalie) ; `deja_faits_avant` : sorties deja publiees au
    pre-controle, sans essai. `ignores` : (nom, code), nom `None` hors grammaire.
    `arret` : (nom, issue, code, detail), nom `None` hors d'un document (disjonction,
    lieux, boite) ; `non_traites` : les documents de la liste apres celui de l'arret.
    Un document figure au plus une fois dans `alterations`.
    `non_retires` : (nom, reference) des textes ranges par l'essai, non retires :
    peut-etre designes par une sortie visible ; a verifier, reference par reference,
    dans le contenu de `sorties/<empreinte>.json` (ex. `grep -F <reference>`) avant
    tout retrait manuel : la seule presence de la sortie ne prouve rien."""

    traites: tuple[str, ...] = ()
    quarantaines: tuple[tuple[str, Issue | None], ...] = ()
    alterations: tuple[tuple[str, enum.Enum], ...] = ()
    deja_faits: tuple[str, ...] = ()
    deja_faits_avant: int = 0
    ignores: tuple[tuple[str | None, CodeVidage], ...] = ()
    arret: Arret | None = None
    non_traites: tuple[str, ...] = ()
    non_retires: tuple[tuple[str, str], ...] = ()


@dataclass
class _Bilan:
    """Le `Rapport` en cours de vidage."""

    traites: list[str] = field(default_factory=list)
    quarantaines: list[tuple[str, Issue | None]] = field(default_factory=list)
    alterations: list[tuple[str, enum.Enum]] = field(default_factory=list)
    deja_faits: list[str] = field(default_factory=list)
    deja_faits_avant: int = 0
    ignores: list[tuple[str | None, CodeVidage]] = field(default_factory=list)
    arret: Arret | None = None
    non_traites: tuple[str, ...] = ()
    non_retires: list[tuple[str, str]] = field(default_factory=list)

    def geler(self) -> Rapport:
        return Rapport(
            tuple(self.traites),
            tuple(self.quarantaines),
            tuple(self.alterations),
            tuple(self.deja_faits),
            self.deja_faits_avant,
            tuple(self.ignores),
            self.arret,
            self.non_traites,
            tuple(self.non_retires),
        )


@dataclass(frozen=True)
class _Lieux:
    verrou: int
    lecteur: Path
    quarantaine: Path
    sorties: Path
    lire: Callable[[str], object]
    maintenant: Callable[[], float]


def vider(
    verrou: int,
    *,
    lecteur: Path,
    quarantaine: Path,
    execution: Path,
    magasin: Path,
    sorties: Path,
    journal: Path,
    config: Path,
    depot: Path,
    home: Path,
    lire: Callable[[str], object],
    maintenant: Callable[[], float] = time.time,
) -> Rapport:
    """Vide la boite de `lecteur` sous `verrou`, tenu par l'appelant ; rend le
    `Rapport`.

    `quarantaine` ne doit recouper aucun des autres chemins (B9, V2) : sinon arret
    `DISJONCTION` avant toute lecture de la boite. `lire(nom)` lit un document :
    son retour est ignore, `LectureEchouee` est un refus classe. Par issue :
    succes, solde et `traites` ; `DOCUMENT`, solde et suite ; `ECHEANCE` et
    `SYSTEMIQUE`, solde et arret ; `ALTERATION`, solde (annule) et `alterations` ;
    `DEJA_FAIT`, solde et `deja_faits`. Un refus de la quarantaine vaut une
    alteration (`DOCUMENT_ABSENT`, `DOCUMENT_ALTERE`) ou un arret systemique qui
    nomme le document (V7). `TypeError` si `verrou` n'est pas un entier, ou si
    `lire` ou `maintenant` n'est pas appelable, avant tout acces."""
    if type(verrou) is not int:
        raise TypeError("descripteur de verrou attendu")
    if not callable(lire) or not callable(maintenant):
        raise TypeError("lecture et horloge attendues")
    bilan = _Bilan()
    interdits = (
        ("lecteur", lecteur),
        ("execution", execution),
        ("magasin", magasin),
        ("sorties", sorties),
        ("journal", journal),
        ("config", config),
        ("depot", depot),
        ("home", home),
    )
    disjointe = True
    try:
        verifier_disjoint("quarantaine", quarantaine, interdits=interdits)
    except LancementRefuse, OSError, ValueError:
        # Le message porte les chemins : seul le code entre au rapport.
        disjointe = False
    if not disjointe:
        bilan.arret = (None, Issue.SYSTEMIQUE, CodeVidage.DISJONCTION, None)
        return bilan.geler()
    code: CodeQuarantaine | None = None
    try:
        verifier_lieux(verrou, lecteur, quarantaine)
    except QuarantaineRefusee as refus:
        code = refus.code
    if code is not None:
        bilan.arret = (None, Issue.SYSTEMIQUE, code, None)
        return bilan.geler()
    file = _lister(lecteur, bilan)
    if file is None:
        bilan.arret = (None, Issue.SYSTEMIQUE, CodeVidage.BOITE, None)
        return bilan.geler()
    lieux = _Lieux(verrou, lecteur, quarantaine, sorties, lire, maintenant)
    for rang, nom in enumerate(file):
        if not _vider_un(lieux, nom, bilan):
            bilan.non_traites = tuple(file[rang + 1 :])
            break
    return bilan.geler()


def _lister(lecteur: Path, bilan: _Bilan) -> list[str] | None:
    """Les documents de la boite dans l'ordre (`st_mtime_ns`, nom), les ignores et
    les absents portes au `bilan` ; `None` si la boite ne se lit pas.

    Par descripteur : `os.listdir` sur un descripteur ne le ferme ni ne l'epuise
    (mesure le 2026-11-13, Python 3.14.7 : deux appels de suite rendent la meme
    liste, `fstat` reussit apres)."""
    try:
        repertoire = ouvrir_repertoire(lecteur)
    except OSError, ValueError:
        return None
    try:
        boite = ouvrir_repertoire(BOITE_ENTREE, dir_fd=repertoire)
    except OSError:
        return None
    finally:
        with suppress(OSError):
            os.close(repertoire)
    file: list[tuple[int, str]] = []
    try:
        for nom in sorted(os.listdir(boite)):
            if type(nom) is not str or NOM_DOCUMENT.fullmatch(nom) is None:
                bilan.ignores.append((None, CodeVidage.HORS_GRAMMAIRE))
                continue
            try:
                etat = os.stat(nom, dir_fd=boite, follow_symlinks=False)
            except FileNotFoundError:
                bilan.alterations.append((nom, CodeVidage.DOCUMENT_ABSENT))
                continue
            # Lien ou non regulier : `DOCUMENT_ALTERE` a `commencer_essai`
            # (`quarantaine._document_en_boite`).
            pdf = nom.rpartition(".")[2] == EXTENSION_PDF
            if pdf and stat.S_ISREG(etat.st_mode) and etat.st_size > TAILLE_MAX_PDF:
                bilan.ignores.append((nom, CodeVidage.PDF_TROP_GRAND))
                continue
            file.append((etat.st_mtime_ns, nom))
    except OSError:
        return None
    finally:
        with suppress(OSError):
            os.close(boite)
    return [nom for _, nom in sorted(file)]


def _vider_un(lieux: _Lieux, nom: str, bilan: _Bilan) -> bool:
    """Tente `nom` une fois ; faux si le vidage s'arrete."""
    publication = None
    try:
        presente = sortie_presente(lieux.sorties, nom)
    except PublicationRefusee as refus:
        publication = refus.code
    if publication is not None:
        # `sorties` absent ou non prive : l'arret nomme le document courant, que
        # `non_traites` (la suite) ne reprend pas.
        bilan.arret = (nom, Issue.SYSTEMIQUE, publication, None)
        return False
    if presente:
        bilan.deja_faits_avant += 1
        return True
    code: CodeQuarantaine | None = None
    try:
        debut = commencer_essai(lieux.verrou, lieux.lecteur, lieux.quarantaine, nom)
    except QuarantaineRefusee as refus:
        code = refus.code
    if code is not None:
        return _refus_quarantaine(nom, code, bilan)
    if isinstance(debut, Epuise):
        return _achever_epuise(lieux, nom, bilan)
    return _lire_et_solder(lieux, debut, bilan)


def _achever_epuise(lieux: _Lieux, nom: str, bilan: _Bilan) -> bool:
    """Met en quarantaine un document qui a use ses essais, sans le lire."""
    code: CodeQuarantaine | None = None
    try:
        mettre_en_quarantaine(
            lieux.verrou,
            lieux.lecteur,
            lieux.quarantaine,
            nom,
            issue=None,
            verification=None,
            detail=None,
            essais=ESSAIS_MAX,
            maintenant=lieux.maintenant,
        )
    except QuarantaineRefusee as refus:
        code = refus.code
    if code is not None:
        return _refus_quarantaine(nom, code, bilan)
    bilan.quarantaines.append((nom, None))
    return True


def _lire_et_solder(lieux: _Lieux, essai: Essai, bilan: _Bilan) -> bool:
    nom = essai.nom
    echec: LectureEchouee | None = None
    try:
        lieux.lire(nom)
    except LectureEchouee as erreur:
        echec = erreur
    except Exception:
        # L'exception d'origine sort, meme si l'annulation echoue : l'essai reste
        # alors compte.
        with suppress(Exception):
            annuler_essai(lieux.verrou, lieux.lecteur, lieux.quarantaine, essai)
        raise
    if echec is None:
        # La sortie est publiee : le document est traite, quoi qu'il advienne du
        # solde (un compteur reste au pire, que le pre-controle rend inutile).
        bilan.traites.append(nom)
        return _solder(lieux, essai, None, None, None, bilan)
    bilan.non_retires += ((nom, reference) for reference in echec.non_retires)
    return _solder(lieux, essai, echec.issue, echec.verification, echec.detail, bilan)


def _solder(
    lieux: _Lieux,
    essai: Essai,
    issue: Issue | None,
    verification: enum.Enum | None,
    detail: enum.Enum | None,
    bilan: _Bilan,
) -> bool:
    """Solde `essai` selon `issue` et la porte au `bilan` ; faux si le vidage
    s'arrete. Un refus du solde n'est suivi d'aucune annulation ; une autre
    exception remonte telle quelle."""
    nom = essai.nom
    code: CodeQuarantaine | None = None
    mis = False
    try:
        mis = solder_essai(
            lieux.verrou,
            lieux.lecteur,
            lieux.quarantaine,
            essai,
            issue,
            verification,
            detail,
            maintenant=lieux.maintenant,
        )
    except QuarantaineRefusee as refus:
        code = refus.code
    # L'anomalie de la lecture est portee avant le solde : une panne du solde ne la
    # perd pas.
    if issue is Issue.ALTERATION and verification is not None:
        bilan.alterations.append((nom, verification))
    elif issue is Issue.DEJA_FAIT and verification is not None:
        bilan.deja_faits.append(nom)
    if code is not None and not _refus_quarantaine(nom, code, bilan):
        # La panne du solde prime dans `arret` (detail de la lecture ecrase) : l'etat
        # des essais n'est plus celui que le vidage suppose.
        return False
    if mis:
        bilan.quarantaines.append((nom, issue))
    if issue is None or verification is None:
        return True
    if arrete_le_vidage(issue):
        bilan.arret = (nom, issue, verification, detail)
        return False
    return True


def _refus_quarantaine(nom: str, code: CodeQuarantaine, bilan: _Bilan) -> bool:
    """Alteration (`DOCUMENT_ABSENT`, `DOCUMENT_ALTERE`) ou arret systemique qui
    nomme le document ; faux si le vidage s'arrete."""
    if code in _ALTERATIONS_QUARANTAINE:
        if all(deja != nom for deja, _ in bilan.alterations):
            bilan.alterations.append((nom, code))
        return True
    bilan.arret = (nom, Issue.SYSTEMIQUE, code, None)
    return False
