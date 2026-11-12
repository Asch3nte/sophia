"""Definitions neutres des agents : qui peut quoi, sans rien du moteur.

Ce module ne connait ni outil ni moteur. Le passage aux noms concrets se fait
dans `rendu_claude_code`, qui verifie aussi que les outils rendus ne donnent pas
plus que ce qui est declare ici.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from pathlib import Path

from sophia.lecture import lire_regulier
from sophia.sortie_lecteur import SCHEMA_LECTEUR, Objet

# Un nom devient un chemin de fichier et entre dans `Agent(...)` au rendu.
NOM_AGENT = re.compile(r"[a-z][a-z0-9-]{0,31}", re.ASCII)
# L'agent du fil principal du profil de Sophia, le seul qui delegue.
AGENT_PRINCIPAL = "sophia"
# Les agents dont un profil peut faire son fil principal, et nul autre : le Lecteur
# tourne dans un profil a lui (registre V0-2b2b, decision D5).
# Le fil principal du profil du Lecteur : l'unique definition de son nom.
PRINCIPAL_LECTEUR = "lecteur"
PRINCIPAUX: frozenset[str] = frozenset({AGENT_PRINCIPAL, PRINCIPAL_LECTEUR})


class Capacite(StrEnum):
    """Les trois capacites de la regle de deux (cadrage 2.4)."""

    CONTENU_NON_FIABLE = "contenu_non_fiable"
    DONNEES_PRIVEES = "donnees_privees"
    ACTION_EXTERIEURE = "action_exterieure"


class Droit(StrEnum):
    """Droits abstraits, traduits en outils par le rendu."""

    LIRE_DOCUMENTS = "lire_documents"
    DELEGUER = "deleguer"


class RegleDeDeuxViolee(ValueError):
    """Un agent cumule les trois capacites, seul ou par delegation."""


class DefinitionInvalide(ValueError):
    """Definition inutilisable : ensemble incoherent, valeur ou prompt inutilisable."""


@dataclass(frozen=True)
class DefinitionAgent:
    """Un agent.

    `contexte_isole` : il ne recoit aucun contexte de projet. `contrat_sortie` : le
    schema que sa sortie devrait respecter. Rendu et politique ne lisent que sa
    presence : elle donne l'outil de sortie structuree (`rendu_claude_code.outils_de`)
    et le droit de rendre sa sortie, au fil principal seul (`politique.decider`) ; le
    schema lui-meme, rien ne le lit aujourd'hui (ni rendu, ni crochet, ni validation :
    verifie par `grep`). Il n'exempte de rien la regle de deux, voir
    `verifier_fermeture`.
    """

    nom: str
    role: str
    capacites: frozenset[Capacite]
    droits: frozenset[Droit]
    prompt: str
    delegue_a: tuple[str, ...] = ()
    contexte_isole: bool = False
    # `hash=False` : un `Objet` porte un dict, il ferait de l'agent un inhashable.
    contrat_sortie: Objet | None = field(default=None, hash=False)


# Ce que chaque droit donne, quel que soit le moteur : lire un document, c'est
# recevoir du contenu non fiable ; deleguer, c'est agir vers l'exterieur (cadrage
# 2.4, registre V0-2b2b). `rendu_claude_code` classe `Read` et `Agent` d'apres cette
# table : une seule regle pour la definition et pour le rendu.
CAPACITES_PAR_DROIT: Mapping[Droit, frozenset[Capacite]] = {
    Droit.LIRE_DOCUMENTS: frozenset({Capacite.CONTENU_NON_FIABLE}),
    Droit.DELEGUER: frozenset({Capacite.ACTION_EXTERIEURE}),
}


def verifier_droits(agent: DefinitionAgent) -> None:
    """Leve `DefinitionInvalide` si les droits de `agent` depassent ses capacites."""
    donnees = frozenset().union(*(CAPACITES_PAR_DROIT[d] for d in agent.droits))
    if not donnees <= agent.capacites:
        raise DefinitionInvalide(f"{agent.nom} : droits au-dela des capacites")


def verifier_regle_de_deux(agent: DefinitionAgent) -> None:
    """Leve `RegleDeDeuxViolee` si `agent` cumule les trois capacites."""
    if agent.capacites >= frozenset(Capacite):
        raise RegleDeDeuxViolee(f"{agent.nom} cumule les trois capacites")


def verifier_noms(agent: DefinitionAgent) -> None:
    """Leve `DefinitionInvalide` si `agent` porte ou delegue a un nom hors grammaire."""
    for nom in (agent.nom, *agent.delegue_a):
        if not isinstance(nom, str) or NOM_AGENT.fullmatch(nom) is None:
            raise DefinitionInvalide(f"nom d'agent invalide : {nom!r}")


def _fermeture(
    agent: DefinitionAgent, par_nom: Mapping[str, DefinitionAgent]
) -> frozenset[Capacite]:
    """Capacites de `agent` et de tout ce qu'il peut commander, de proche en proche."""
    capacites = set(agent.capacites)
    vus = {agent.nom}
    a_voir = list(agent.delegue_a)
    while a_voir:
        nom = a_voir.pop()
        if nom in vus:
            continue
        vus.add(nom)
        delegue = par_nom[nom]
        capacites |= delegue.capacites
        a_voir.extend(delegue.delegue_a)
    return frozenset(capacites)


def verifier_fermeture(agents: Iterable[DefinitionAgent]) -> None:
    """Applique la regle de deux a travers les delegations d'un ensemble coherent.

    Commander un agent, c'est disposer de ses capacites, et recevoir sa reponse,
    c'est recevoir son contenu non fiable. Aucune exemption : un `contrat_sortie`
    ne coupe rien, il borne ce que l'agent rend, pas ce qui atteint son delegant
    (registre V0-2b2b, decision D3). Le Lecteur (`CONTENU_NON_FIABLE`) ne peut donc etre dans le `delegue_a` de `sophia`,
    qui porte les deux autres capacites : la fermeture cumulerait les trois.
    """
    agents = tuple(agents)
    par_nom = {agent.nom: agent for agent in agents}
    for agent in agents:
        if _fermeture(agent, par_nom) >= frozenset(Capacite):
            raise RegleDeDeuxViolee(
                f"{agent.nom} cumule les trois capacites par delegation"
            )


def verifier_definitions(agents: Iterable[DefinitionAgent]) -> None:
    """Verifie les noms, la regle de deux, fermeture comprise, droits et delegations."""
    agents = tuple(agents)
    for agent in agents:
        verifier_noms(agent)
    noms = [agent.nom for agent in agents]
    if len(set(noms)) != len(noms):
        raise DefinitionInvalide("nom d'agent en double")
    for agent in agents:
        verifier_regle_de_deux(agent)
        verifier_droits(agent)
        if bool(agent.delegue_a) != (Droit.DELEGUER in agent.droits):
            raise DefinitionInvalide(f"{agent.nom} : droit et delegations divergent")
        inconnus = set(agent.delegue_a) - set(noms)
        if inconnus or agent.nom in agent.delegue_a:
            raise DefinitionInvalide(f"{agent.nom} : delegation invalide")
    verifier_fermeture(agents)


# Un prompt tient en quelques Kio ; la borne n'est la que contre un fichier sans fin.
TAILLE_MAX_PROMPT = 2**20
# Sur le systeme de fichiers : `lire_regulier` ouvre un chemin, pas une ressource.
PROMPTS = Path(__file__).parent / "prompts"


def _lire_prompt(nom: str) -> str:
    """Prompt `nom` livre avec le paquet, en fichier regulier d'au plus 1 Mio.

    Un FIFO ou un lien vers /dev/zero a sa place est refuse, sans blocage ni lecture
    sans fin (`lire_regulier`). Le message garde le motif de refus de `lire_regulier`
    (`ValueError` : taille, type), jamais le contenu du fichier. Chargement depuis un
    zip non pris en charge : deploiement prevu en installation dans un venv.
    """
    try:
        return lire_regulier(PROMPTS / f"{nom}.md", TAILLE_MAX_PROMPT)
    except (OSError, ValueError, MemoryError) as erreur:
        motif = ""
        if isinstance(erreur, ValueError) and not isinstance(
            erreur, UnicodeDecodeError
        ):
            motif = f" : {erreur}"
        raise DefinitionInvalide(
            f"prompt illisible : {nom}.md ({type(erreur).__name__}){motif}"
        ) from erreur


def _prompt_sophia() -> str:
    """Prompt de Sophia, complete de ce que la personne a ecrit, s'il y en a.

    Un commentaire non ferme est refuse : le gabarit entrerait dans le prompt.
    """
    ajout = re.sub(
        r"<!--.*?-->",
        "",
        _lire_prompt("valeurs_et_style").removeprefix("\ufeff"),
        flags=re.DOTALL,
    )
    if "<!--" in ajout:
        raise DefinitionInvalide("valeurs_et_style.md : commentaire non ferme")
    prompt = _lire_prompt("sophia")
    if ajout.strip():
        prompt += f"\n## Valeurs et style de l'utilisateur\n\n{ajout.strip()}\n"
    return prompt


# Rempli a la demande par `__getattr__` : lire les prompts a l'import leverait avant
# que `main` puisse rendre l'erreur.
AGENTS: tuple[DefinitionAgent, ...]


def __getattr__(nom: str) -> tuple[DefinitionAgent, ...]:
    if nom == "AGENTS":
        return charger_agents()
    raise AttributeError(f"module {__name__!r} has no attribute {nom!r}")


# Tableau cadrage 4. Une capacite bornee compte comme detenue : « demande
# seulement » (Sophia) et « contexte minimal » (Contradicteur) y sont donc, pour
# que la regle de deux se calcule sur le pire cas.
@cache
def charger_agents() -> tuple[DefinitionAgent, ...]:
    """Lit les prompts et rend les definitions ; `DefinitionInvalide` sur un prompt."""
    return (
        DefinitionAgent(
            nom=AGENT_PRINCIPAL,
            role="Assistante principale : recoit des donnees structurees et delegue.",
            capacites=frozenset({Capacite.DONNEES_PRIVEES, Capacite.ACTION_EXTERIEURE}),
            droits=frozenset({Droit.DELEGUER}),
            delegue_a=("comptable", "operateur", "contradicteur"),
            prompt=_prompt_sophia(),
        ),
        DefinitionAgent(
            nom=PRINCIPAL_LECTEUR,
            role="Lit un document non fiable et rend uniquement des champs types.",
            capacites=frozenset({Capacite.CONTENU_NON_FIABLE}),
            droits=frozenset({Droit.LIRE_DOCUMENTS}),
            contexte_isole=True,
            contrat_sortie=SCHEMA_LECTEUR,
            prompt=_lire_prompt("lecteur"),
        ),
        DefinitionAgent(
            nom="comptable",
            role="Tient les depenses et le rapprochement bancaire.",
            capacites=frozenset({Capacite.DONNEES_PRIVEES}),
            droits=frozenset(),
            prompt=_lire_prompt("comptable"),
        ),
        DefinitionAgent(
            nom="operateur",
            role="Prepare l'agenda et les virements, sous validation humaine.",
            capacites=frozenset({Capacite.DONNEES_PRIVEES, Capacite.ACTION_EXTERIEURE}),
            droits=frozenset(),
            prompt=_lire_prompt("operateur"),
        ),
        DefinitionAgent(
            nom="contradicteur",
            role="Fait un seul passage critique avant une decision qui compte.",
            capacites=frozenset({Capacite.DONNEES_PRIVEES}),
            droits=frozenset(),
            contexte_isole=True,
            prompt=_lire_prompt("contradicteur"),
        ),
    )
