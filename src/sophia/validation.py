"""Validation humaine : refus sans reponse, sans rien du moteur.

Le moteur n'a pas de delai sur ses invites : sans reponse, la session attend, ce
n'est pas un refus (avis expert V0-2a §2, documentation, non verifie ici). Le delai
est donc ici. La reponse de la personne passe par un `CanalValidation`, jamais par
le modele ; en V0-2a, seul `CanalAbsent` existe, et tout ce qui demande validation
est refuse.
"""

import math
import time
from collections.abc import Callable
from enum import Enum
from typing import Protocol

from sophia.politique import (
    CLASSES_A_VALIDER,
    ClasseAction,
    Decision,
    Motif,
    Verdict,
    refus,
)

DELAI_MIN_S = 1.0
DELAI_MAX_S = 3600.0


class Reponse(Enum):
    """`Enum` et non `StrEnum` : une chaine « acceptee » ne vaut pas acceptation."""

    ACCEPTEE = "acceptee"
    REFUSEE = "refusee"


class CanalValidation(Protocol):
    def demander(
        self, identifiant: str, classe: ClasseAction, echeance: float
    ) -> Reponse | None:
        """Soumet la demande et rend la reponse, ou `None` sans reponse.

        `echeance` est dans le temps de l'horloge passee a `valider` : le canal
        rend la main au plus tard a cet instant. Ce qui arrive apres est refuse.
        """
        ...


class CanalAbsent:
    """Aucun canal vers la personne : rien n'est jamais accepte."""

    def demander(
        self, identifiant: str, classe: ClasseAction, echeance: float
    ) -> Reponse | None:
        return None


def valider(
    identifiant: str,
    classe: ClasseAction,
    canal: CanalValidation,
    *,
    delai_s: float,
    horloge: Callable[[], float] = time.monotonic,
) -> Decision:
    """Permis seulement si `canal` rend `Reponse.ACCEPTEE` avant l'echeance.

    Le paiement est refuse sans que le canal soit appele, comme toute classe hors de
    `CLASSES_A_VALIDER`. Une exception du canal ou de l'horloge, `None`, une autre
    valeur, ou une reponse lue apres `horloge() + delai_s` : refus. `ValueError` si
    `delai_s` sort de [`DELAI_MIN_S`, `DELAI_MAX_S`].

    Le canal peut ne jamais rendre la main : rien ici ne l'interrompt. La borne est
    alors l'echeance du processus appelant.
    """
    if type(identifiant) is not str or not isinstance(classe, ClasseAction):
        raise TypeError("identifiant : str, classe : ClasseAction")
    if (
        type(delai_s) not in (int, float)
        or math.isnan(delai_s)
        or not DELAI_MIN_S <= delai_s <= DELAI_MAX_S
    ):
        raise ValueError(f"delai hors de [{DELAI_MIN_S}, {DELAI_MAX_S}] s")
    if classe is ClasseAction.PAIEMENT:
        return refus(classe, Motif.PAIEMENT_INTERDIT)
    if classe not in CLASSES_A_VALIDER:
        return refus(classe, Motif.SANS_VALIDATION)
    try:
        echeance = horloge() + delai_s
        reponse = canal.demander(identifiant, classe, echeance)
        a_temps = horloge() <= echeance
    except Exception:  # noqa: BLE001 - un canal qui echoue n'a pas accepte.
        return refus(classe, Motif.SANS_VALIDATION)
    # `a_temps` est faux pour une horloge qui rend NaN : la comparaison echoue.
    if a_temps is not True:
        return refus(classe, Motif.ECHEANCE)
    if reponse is not Reponse.ACCEPTEE:
        return refus(classe, Motif.SANS_VALIDATION)
    return Decision(Verdict.PERMIS, classe)
