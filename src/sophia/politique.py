"""Politique de refus par defaut : qui peut faire quoi, sans rien du moteur.

Ce module ne connait ni outil ni moteur : l'adaptateur traduit l'appel du moteur en
`Appelant` et `Operation`, puis applique la `Decision`. Les droits ne sont lus que
dans les definitions de `agents` (`Droit`, `delegue_a`, `capacites`) : aucune table
ne double ici ce qu'elles declarent. Ce qui n'est pas permis par une regle ci-dessous
est refuse.
"""

import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from sophia.agents import PRINCIPAUX, Capacite, DefinitionAgent, Droit
from sophia.document import (
    LONGUEUR_EMPREINTE,
    NOM_DOCUMENT,
    TAILLE_MAX_DOCUMENT,
    empreinte_descripteur,
)


class ClasseAction(StrEnum):
    LECTURE = "lecture"
    DELEGATION = "delegation"
    ACTION_REVERSIBLE = "action_reversible"
    SUPPRESSION = "suppression"
    ENVOI = "envoi"
    PAIEMENT = "paiement"
    # Rendre sa sortie typee, le seul geste du principal qui a un contrat de sortie.
    SORTIE = "sortie"
    INCONNUE = "inconnue"


class Verdict(StrEnum):
    PERMIS = "permis"
    REFUSE = "refuse"
    A_VALIDER = "a_valider"


class Motif(StrEnum):
    APPELANT_INCONNU = "appelant_inconnu"
    OPERATION_INCONNUE = "operation_inconnue"
    DELEGATION_INTERDITE = "delegation_interdite"
    HORS_BOITE = "hors_boite"
    # Un document de la boite, au nom conforme, mais trop grand, echange entre stat
    # et ouverture, ou dont le contenu n'a pas l'empreinte de son nom.
    DOCUMENT_INVALIDE = "document_invalide"
    # Un document de la boite, au nom conforme, mais pas celui que la session traite,
    # ou une session qui n'en traite aucun (registre SL4b2, decisions A2 et A3).
    AUTRE_DOCUMENT = "autre_document"
    DROIT_ABSENT = "droit_absent"
    ENTREE_INVALIDE = "entree_invalide"
    PAIEMENT_INTERDIT = "paiement_interdit"
    SANS_VALIDATION = "sans_validation"
    JOURNAL_INDISPONIBLE = "journal_indisponible"
    ECHEANCE = "echeance"
    # Le moteur tourne dans un mode de permission refuse en bloc (registre V0-2b2b,
    # decision D4) : donne par l'adaptateur, qui seul connait le mode.
    MODE_REFUSE = "mode_refuse"


# Ce qu'une validation humaine peut permettre (cadrage 4, decision du 2026-11-08 pour
# l'action reversible). Le paiement n'y est pas : il n'est jamais soumis.
CLASSES_A_VALIDER = frozenset(
    {ClasseAction.ACTION_REVERSIBLE, ClasseAction.SUPPRESSION, ClasseAction.ENVOI}
)


@dataclass(frozen=True)
class Decision:
    """`motif` est present pour un refus, et seulement pour lui."""

    verdict: Verdict
    classe: ClasseAction
    motif: Motif | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.verdict, Verdict) or not isinstance(
            self.classe, ClasseAction
        ):
            raise TypeError("verdict ou classe hors enumeration")
        if (self.verdict is Verdict.REFUSE) != isinstance(self.motif, Motif):
            raise TypeError("un refus porte un motif, et lui seul")


def refus(classe: ClasseAction, motif: Motif) -> Decision:
    return Decision(Verdict.REFUSE, classe, motif)


@dataclass(frozen=True)
class Appelant:
    """Qui appelle. `nom` : l'agent que l'adaptateur a reconnu, `None` sinon.

    `principal` : l'appel vient du fil principal, pas d'un sous-agent.
    """

    nom: str | None
    principal: bool

    def __post_init__(self) -> None:
        if not (self.nom is None or type(self.nom) is str):
            raise TypeError("nom d'appelant : str ou None")
        if type(self.principal) is not bool:
            raise TypeError("principal : bool")


@dataclass(frozen=True)
class LireDocument:
    chemin: Path

    def __post_init__(self) -> None:
        if not isinstance(self.chemin, Path):
            raise TypeError("chemin : Path")


@dataclass(frozen=True)
class Deleguer:
    agent: str

    def __post_init__(self) -> None:
        if type(self.agent) is not str:
            raise TypeError("agent : str")


@dataclass(frozen=True)
class Action:
    """Une operation que l'adaptateur sait classer, sans regle de permission propre.

    Aucune traduction n'en produit en V0-2a : c'est par elle que les classes soumises
    a validation, et le paiement, entreront.
    """

    classe: ClasseAction
    empreinte: str

    def __post_init__(self) -> None:
        if not isinstance(self.classe, ClasseAction) or type(self.empreinte) is not str:
            raise TypeError("classe : ClasseAction, empreinte : str")


@dataclass(frozen=True)
class Inconnue:
    """Une operation que l'adaptateur ne sait pas traduire, designee par empreinte."""

    empreinte: str

    def __post_init__(self) -> None:
        if type(self.empreinte) is not str:
            raise TypeError("empreinte : str")


@dataclass(frozen=True)
class RendreSortie:
    """Rendre la sortie typee de l'agent. Le contenu n'est pas juge ici : il l'est a
    la reception, par le contrat de sortie (`sortie_lecteur.valider_sortie`)."""


type Operation = LireDocument | Deleguer | RendreSortie | Action | Inconnue


def _classe(operation: Operation) -> ClasseAction:
    match operation:
        case LireDocument():
            return ClasseAction.LECTURE
        case Deleguer():
            return ClasseAction.DELEGATION
        case RendreSortie():
            return ClasseAction.SORTIE
        case Action(classe=classe):
            return classe
        case Inconnue():
            return ClasseAction.INCONNUE
    raise TypeError(f"operation inconnue : {type(operation).__name__}")


def _agent_de(
    appelant: Appelant, par_nom: dict[str, DefinitionAgent], principal: str
) -> DefinitionAgent | None:
    """L'agent qui appelle, ou `None` si l'appel ne tient pas aux definitions.

    Le fil principal est `principal`, le principal attendu de la session, et lui
    seul ; hors `PRINCIPAUX`, personne. Un sous-agent est un agent a qui ce principal
    delegue : le moteur ne lance qu'un niveau de sous-agents (profondeur fixee par le
    lanceur). Le principal annonce comme sous-agent est donc refuse, comme tout nom
    hors des definitions, et tout sous-agent d'un principal qui ne delegue a personne.
    """
    attendu = par_nom.get(principal) if principal in PRINCIPAUX else None
    if appelant.nom is None or attendu is None:
        return None
    if appelant.principal:
        return attendu if appelant.nom == principal else None
    if appelant.nom not in attendu.delegue_a:
        return None
    return par_nom.get(appelant.nom)


def _sous_boite(chemin: Path, boite: Path) -> os.stat_result | None:
    """L'etat de `chemin` s'il designe, directement dans `boite`, un document au nom
    conforme (`NOM_DOCUMENT`), regulier et a lien unique ; `None` sinon.

    `boite` doit etre absolue et deja sans lien : un lien a sa place, ou plus haut,
    la ferait pointer ailleurs. `chemin` doit etre son propre `realpath` : aucun lien,
    aucun `..`, a aucun niveau. `Path` a deja retire `//` interne, `/.` et la barre finale,
    mais conserve `//` en tete (mesure Python 3.14.7, passe adverse 1 de V0-2b1) :
    ce `//` est refuse ici, par la comparaison au `realpath` ; le crochet refuse un `file_path` que `Path` normalise (`_operation`). Ce qui est
    verifie ici l'est a l'instant de la decision ; le moteur ouvre le fichier apres
    (protocole des hooks : la decision precede l'appel, avis expert V0-2a §1). Un
    echange dans l'intervalle n'est pas couvert ici : il suppose d'ecrire dans la
    boite (residu, docs/EXPLOITATION.md §1).
    """
    try:
        if (
            not boite.is_absolute()
            or os.path.realpath(boite) != str(boite)
            or not stat.S_ISDIR(os.lstat(boite).st_mode)
            or not chemin.is_absolute()
            or os.path.realpath(chemin, strict=True) != str(chemin)
            or chemin.parent != boite
            or not NOM_DOCUMENT.fullmatch(chemin.name)
        ):
            return None
        etat = os.lstat(chemin)
    except OSError, ValueError:
        # ValueError : octet nul dans le chemin, leve par lstat et realpath (mesure le
        # 2026-11-08, Python 3.14).
        return None
    # Un second lien dur ferait lire sous la boite un fichier d'ailleurs.
    if not stat.S_ISREG(etat.st_mode) or etat.st_nlink != 1:
        return None
    return etat


def _conforme(etat: os.stat_result) -> bool:
    return (
        stat.S_ISREG(etat.st_mode)
        and etat.st_nlink == 1
        and etat.st_size <= TAILLE_MAX_DOCUMENT
    )


def _empreinte_conforme(chemin: Path, etat: os.stat_result) -> bool:
    """Vrai si le contenu de `chemin` a l'empreinte que porte son nom.

    `etat` : celui que `_sous_boite` a rendu. Le descripteur est ouvert sans suivre
    de lien et doit designer le meme fichier (dev, ino) : un echange entre `lstat` et
    `open` est refuse. N'attrape que `OSError` et `ValueError` : l'echeance du crochet
    (`_Echeance`, une `BaseException`) traverse et donne son refus.
    """
    if etat.st_size > TAILLE_MAX_DOCUMENT:
        return False
    try:
        descripteur = os.open(
            chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        )
    except OSError, ValueError:
        return False
    try:
        ouvert = os.fstat(descripteur)
        if not _conforme(ouvert) or (ouvert.st_dev, ouvert.st_ino) != (
            etat.st_dev,
            etat.st_ino,
        ):
            return False
        empreinte = empreinte_descripteur(descripteur, TAILLE_MAX_DOCUMENT)
    except OSError, ValueError:
        return False
    finally:
        os.close(descripteur)
    return empreinte == chemin.name[:LONGUEUR_EMPREINTE]


def decider(
    appelant: Appelant,
    operation: Operation,
    *,
    agents: Iterable[DefinitionAgent],
    boite: Path,
    principal: str,
    document: str | None = None,
) -> Decision:
    """Verdict de `operation` demandee par `appelant`. Pure, sauf la lecture des
    metadonnees et du contenu (hache, au plus `TAILLE_MAX_DOCUMENT` octets) du
    fichier de `LireDocument`.

    `principal` : le fil principal attendu de la session (`_agent_de`) ; hors
    `PRINCIPAUX`, tout appel est refuse. `RendreSortie` n'est permis qu'a ce fil
    principal, et seulement s'il a un contrat de sortie.

    `document` : le nom, dans `boite`, du seul document que la session traite ;
    `None` si elle n'en traite aucun. `LireDocument` n'est permis que sur lui, et
    jamais sous `None` (`AUTRE_DOCUMENT`) : jugee apres `_sous_boite`, la comparaison
    porte sur un chemin deja ramene a un nom direct de la boite, sans lien ni `..`.

    Ne leve que `TypeError`, sur un argument hors des types attendus. Les
    definitions ne sont pas reverifiees ici (`verifier_definitions` est a l'appelant) ;
    un nom en double refuse tout appel, faute de savoir quelle definition vaut.
    """
    if not isinstance(appelant, Appelant):
        raise TypeError("appelant : Appelant")
    if not isinstance(boite, Path):
        raise TypeError("boite : Path")
    if type(principal) is not str:
        raise TypeError("principal : str")
    if not (document is None or type(document) is str):
        raise TypeError("document : str ou None")
    agents = tuple(agents)
    if not all(isinstance(agent, DefinitionAgent) for agent in agents):
        raise TypeError("agents : DefinitionAgent")
    classe = _classe(operation)
    par_nom = {agent.nom: agent for agent in agents}
    agent = (
        _agent_de(appelant, par_nom, principal) if len(par_nom) == len(agents) else None
    )
    if agent is None:
        return refus(classe, Motif.APPELANT_INCONNU)
    match operation:
        case Deleguer(agent=delegue):
            if (
                appelant.principal
                and Droit.DELEGUER in agent.droits
                and delegue in agent.delegue_a
            ):
                return Decision(Verdict.PERMIS, classe)
            return refus(classe, Motif.DELEGATION_INTERDITE)
        case LireDocument(chemin=chemin):
            if Droit.LIRE_DOCUMENTS not in agent.droits:
                return refus(classe, Motif.DROIT_ABSENT)
            etat = _sous_boite(chemin, boite)
            if etat is None:
                return refus(classe, Motif.HORS_BOITE)
            # Avant l'empreinte : un autre document n'est pas meme ouvert.
            if document is None or chemin.name != document:
                return refus(classe, Motif.AUTRE_DOCUMENT)
            if not _empreinte_conforme(chemin, etat):
                return refus(classe, Motif.DOCUMENT_INVALIDE)
            return Decision(Verdict.PERMIS, classe)
        case RendreSortie():
            # Un sous-agent ne rend pas de sortie typee : seul le fil principal rend
            # la sienne, et seulement s'il en a le contrat.
            if not appelant.principal or agent.contrat_sortie is None:
                return refus(classe, Motif.DROIT_ABSENT)
            return Decision(Verdict.PERMIS, classe)
        case Action():
            if classe is ClasseAction.PAIEMENT:
                return refus(classe, Motif.PAIEMENT_INTERDIT)
            if classe not in CLASSES_A_VALIDER:
                return refus(classe, Motif.OPERATION_INCONNUE)
            # Agir hors de soi est la capacite declaree d'un agent qui agit : sans
            # elle, rien n'est soumis a la personne.
            if Capacite.ACTION_EXTERIEURE not in agent.capacites:
                return refus(classe, Motif.DROIT_ABSENT)
            return Decision(Verdict.A_VALIDER, classe)
    return refus(classe, Motif.OPERATION_INCONNUE)
