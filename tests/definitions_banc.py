"""Definitions de banc ou le Lecteur a un principal : les regles Read de la boite.

Depuis V0-2b2b SL1, le Lecteur n'est dans aucun `delegue_a` des definitions reelles
(regle de deux sans exemption, decision D3) : aucun appelant reel n'atteint plus les
regles Read de la boite (§2.2), qui n'ont pas change. Ces definitions les rendent
atteignables sans toucher a la production : le principal y perd `DONNEES_PRIVEES`
et `operateur`, ne garde que `ACTION_EXTERIEURE` + le droit `DELEGUER`, et ne delegue
qu'au Lecteur reel (fermeture AE + CNF : la regle de deux et `verifier_droits` sont
satisfaites). Les autres agents sont les reels : un banc qui delegue a `comptable`
ou `contradicteur` ne peut donc plus s'appuyer sur ce jeu, il prend les definitions
reelles. Le jeu passe `verifier_definitions` (verifie a chaque appel). A remplacer en
SL2, quand le Lecteur aura son principal reel.
"""

from dataclasses import replace

from sophia.agents import (
    AGENT_PRINCIPAL,
    Capacite,
    DefinitionAgent,
    Droit,
    charger_agents,
    verifier_definitions,
)

LECTEUR = "lecteur"


def agents_avec_lecteur() -> tuple[DefinitionAgent, ...]:
    """Les definitions reelles, sauf le principal : [AE] seul, DELEGUER, delegue au Lecteur."""
    reelles = charger_agents()
    par_nom = {agent.nom: agent for agent in reelles}
    principal = replace(
        par_nom[AGENT_PRINCIPAL],
        capacites=frozenset({Capacite.ACTION_EXTERIEURE}),
        droits=frozenset({Droit.DELEGUER}),
        delegue_a=(LECTEUR,),
    )
    agents = tuple(
        principal if agent.nom == AGENT_PRINCIPAL else agent for agent in reelles
    )
    verifier_definitions(agents)
    return agents
