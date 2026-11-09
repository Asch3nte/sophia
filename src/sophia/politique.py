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

from sophia.agents import AGENT_PRINCIPAL, Capacite, DefinitionAgent, Droit


class ClasseAction(StrEnum):
    LECTURE = "lecture"
    DELEGATION = "delegation"
    ACTION_REVERSIBLE = "action_reversible"
    SUPPRESSION = "suppression"
    ENVOI = "envoi"
    PAIEMENT = "paiement"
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
    DROIT_ABSENT = "droit_absent"
    ENTREE_INVALIDE = "entree_invalide"
    PAIEMENT_INTERDIT = "paiement_interdit"
    SANS_VALIDATION = "sans_validation"
    JOURNAL_INDISPONIBLE = "journal_indisponible"
    ECHEANCE = "echeance"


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


type Operation = LireDocument | Deleguer | Action | Inconnue


def _classe(operation: Operation) -> ClasseAction:
    match operation:
        case LireDocument():
            return ClasseAction.LECTURE
        case Deleguer():
            return ClasseAction.DELEGATION
        case Action(classe=classe):
            return classe
        case Inconnue():
            return ClasseAction.INCONNUE
    raise TypeError(f"operation inconnue : {type(operation).__name__}")


def _agent_de(
    appelant: Appelant, par_nom: dict[str, DefinitionAgent]
) -> DefinitionAgent | None:
    """L'agent qui appelle, ou `None` si l'appel ne tient pas aux definitions.

    Le fil principal est `AGENT_PRINCIPAL`, et lui seul. Un sous-agent est un agent
    a qui le principal delegue : le moteur ne lance qu'un niveau de sous-agents
    (profondeur fixee par le lanceur). Le principal annonce comme
    sous-agent est donc refuse, comme tout nom hors des definitions.
    """
    principal = par_nom.get(AGENT_PRINCIPAL)
    if appelant.nom is None or principal is None:
        return None
    if appelant.principal:
        return principal if appelant.nom == AGENT_PRINCIPAL else None
    if appelant.nom not in principal.delegue_a:
        return None
    return par_nom.get(appelant.nom)


def _sous_boite(chemin: Path, boite: Path) -> bool:
    """Vrai si `chemin` designe un fichier regulier, a lien unique, strictement sous
    `boite`.

    `boite` doit etre absolue et deja sans lien : un lien a sa place, ou plus haut,
    la ferait pointer ailleurs. `chemin` est resolu, liens suivis, avant comparaison :
    un lien de la boite vers le config dir est refuse. Ce qui est verifie ici l'est a
    l'instant de la decision ; le moteur ouvre le fichier apres (protocole des
    hooks : la decision precede l'appel, avis expert V0-2a §1). Un echange dans
    l'intervalle n'est pas couvert ici : il suppose d'ecrire dans la boite.
    """
    try:
        if (
            not boite.is_absolute()
            or os.path.realpath(boite) != str(boite)
            or not stat.S_ISDIR(os.lstat(boite).st_mode)
            or not chemin.is_absolute()
        ):
            return False
        resolu = Path(os.path.realpath(chemin, strict=True))
        etat = os.stat(resolu)
        # Un second lien dur ferait lire sous la boite un fichier d'ailleurs.
        return (
            boite in resolu.parents
            and stat.S_ISREG(etat.st_mode)
            and etat.st_nlink == 1
        )
    except OSError, ValueError:
        # ValueError : octet nul dans le chemin, leve par lstat et realpath (mesure le
        # 2026-11-08, Python 3.14).
        return False


def decider(
    appelant: Appelant,
    operation: Operation,
    *,
    agents: Iterable[DefinitionAgent],
    boite: Path,
) -> Decision:
    """Verdict de `operation` demandee par `appelant`. Pure, sauf la lecture des
    metadonnees de fichiers pour `LireDocument`.

    Ne leve que `TypeError`, sur un argument hors des types attendus. Les
    definitions ne sont pas reverifiees ici (`verifier_definitions` est a l'appelant) ;
    un nom en double refuse tout appel, faute de savoir quelle definition vaut.
    """
    if not isinstance(appelant, Appelant):
        raise TypeError("appelant : Appelant")
    if not isinstance(boite, Path):
        raise TypeError("boite : Path")
    agents = tuple(agents)
    if not all(isinstance(agent, DefinitionAgent) for agent in agents):
        raise TypeError("agents : DefinitionAgent")
    classe = _classe(operation)
    par_nom = {agent.nom: agent for agent in agents}
    agent = _agent_de(appelant, par_nom) if len(par_nom) == len(agents) else None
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
            if not _sous_boite(chemin, boite):
                return refus(classe, Motif.HORS_BOITE)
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
