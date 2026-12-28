"""Rendu du profil pour Claude Code : seul module qui connait les noms d'outils.

Sauf mention « lu » sur place, ce qui est dit ici du comportement du moteur vient
de l'avis expert du registre V0-1 (documentation lue, rien execute) : non verifie
ici, a confirmer par les mesures M1 a M4. « Lu » : source embarquee du binaire
2.1.319, lue sans l'executer, pas une mesure ; a relire a chaque version.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sophia.agents import (
    AGENT_PRINCIPAL,
    CAPACITES_PAR_DROIT,
    PRINCIPAL_LECTEUR,
    PRINCIPAUX,
    Capacite,
    DefinitionAgent,
    DefinitionInvalide,
    Droit,
    charger_agents,
    verifier_definitions,
    verifier_noms,
)
from sophia.document import NOM_DOCUMENT

_FIABLE: frozenset[Capacite] = frozenset()
_LECTURE = frozenset({Capacite.CONTENU_NON_FIABLE})
_SORTANT = frozenset({Capacite.ACTION_EXTERIEURE})
_ECRITURE = frozenset({Capacite.DONNEES_PRIVEES, Capacite.ACTION_EXTERIEURE})
_RESEAU = frozenset({Capacite.CONTENU_NON_FIABLE, Capacite.ACTION_EXTERIEURE})
_DONNEES_TIERCES = frozenset({Capacite.CONTENU_NON_FIABLE, Capacite.DONNEES_PRIVEES})
_TOUT = frozenset(Capacite)


# Les outils connus a la version mesuree, classes par capacite : ce releve ne vaut
# que pour elle, et aucune liste ne peut se dire complete. Sert aussi de liste
# d'interdiction : ce qui manque ici reste permis a un agent dont `tools` serait mal
# interprete. Documentation, completee par les noms lus dans le binaire 2.1.319 ;
# de Tmux et WebBrowser, seules des references sont lues, activation non verifiee.
#
# Read ne porte pas DONNEES_PRIVEES alors qu'un repertoire d'execution peut en
# contenir : .claude/agents/sophia.md porte le texte de la personne, et un lancement
# interrompu en laisse copie dans .profil-*. Le profil sophia refuse Read en entier
# (aucun de ses agents ne l'a, voir `refus_du_profil`) ; dans le profil lecteur, seul
# a avoir Read, ce sont les regles Read de `_REFUS_EXPLICITES` qui les retirent, et
# leur effet n'est pas mesure (M3). Agent porte ACTION_EXTERIEURE : c'est le
# « demande seulement » de Sophia.
# Les capacites ne se propagent pas ici par delegation : `verifier_fermeture` s'en
# charge, sur les definitions.
CAPACITES_PAR_OUTIL: Mapping[str, frozenset[Capacite]] = {
    "Agent": CAPACITES_PAR_DROIT[Droit.DELEGUER],
    "AskUserQuestion": _FIABLE,
    "Bash": _TOUT,
    "CronCreate": _SORTANT,
    "CronDelete": _SORTANT,
    "CronList": _FIABLE,
    "Edit": _ECRITURE,
    "EnterPlanMode": _FIABLE,
    "EnterWorktree": _ECRITURE,
    "ExitPlanMode": _FIABLE,
    "ExitWorktree": _ECRITURE,
    "Glob": _LECTURE,
    "Grep": _LECTURE,
    "LSP": _LECTURE,
    "ListAgents": _FIABLE,
    "ListMcpResourcesTool": _DONNEES_TIERCES,
    "Monitor": _TOUT,
    "NotebookEdit": _ECRITURE,
    "PowerShell": _TOUT,
    "PushNotification": _SORTANT,
    "REPL": _TOUT,
    "Read": CAPACITES_PAR_DROIT[Droit.LIRE_DOCUMENTS],
    "ReadMcpResourceDirTool": _DONNEES_TIERCES,
    "ReadMcpResourceTool": _DONNEES_TIERCES,
    "RemoteTrigger": _TOUT,
    "ScheduleWakeup": _SORTANT,
    "SendMessage": _SORTANT,
    "SendUserMessage": _SORTANT,
    "Skill": _TOUT,
    "StructuredOutput": _FIABLE,
    "TaskCreate": _FIABLE,
    "TaskGet": _FIABLE,
    "TaskList": _FIABLE,
    "TaskOutput": _LECTURE,
    "TaskStop": _FIABLE,
    "TaskUpdate": _FIABLE,
    "TeamCreate": _SORTANT,
    "TeamDelete": _SORTANT,
    "Tmux": _TOUT,
    "TodoWrite": _FIABLE,
    "ToolSearch": _FIABLE,
    "WebBrowser": _TOUT,
    "WebFetch": _RESEAU,
    "WebSearch": _RESEAU,
    "Workflow": _TOUT,
    "Write": _ECRITURE,
}

# Sans objet dans les `tools` rendus ; couvre le cas ou `agent` ne s'appliquerait pas
# (M4). Les motifs Read suivent la syntaxe `ignore` du moteur (binaire 2.1.319, extraits
# `vr()` et `Md()`, lus) : `vr()` reduit `x/**` a `x`, ou a `/x` selon son second
# argument (`x` ici d'apres la passe 2, non verifie). Racine d'un motif, lue dans
# `Md()` : `~/...` le home, `//...` la racine `/`, `/...` la racine de la source ; sans
# prefixe (`.claude/**`, `./.claude/**`, `.profil-*/**`), `root: null`. Le moteur rend
# `x` en deny (lu). Ce que vaut `root: null` a l'application reste non verifie, comme
# l'effet (non mesure, M3).
_REFUS_EXPLICITES = (
    "Bash",
    "PowerShell",
    "Monitor",
    "Tmux",
    "REPL",
    "WebFetch",
    "WebSearch",
    "WebBrowser",
    "RemoteTrigger",
    "ScheduleWakeup",
    "SendUserMessage",
    "ReadMcpResourceDirTool",
    "Edit",
    "Write",
    "NotebookEdit",
    "Read(.claude/**)",
    "Read(.profil-*/**)",
    "Agent(Explore)",
    "Agent(Plan)",
    "Agent(general-purpose)",
    "Agent(fork)",
)


class OutilNonClasse(ValueError):
    """Un outil, `mcp__` compris, n'a pas de classement par capacite."""


class CapaciteNonDeclaree(ValueError):
    """Les outils d'un agent lui donnent plus que sa definition."""


@dataclass(frozen=True)
class ProfilRendu:
    """`fichiers_execution` : chemin sous `.claude/`, relatif a l'execution."""

    fichiers_execution: Mapping[str, str]
    settings_utilisateur: str


def capacites_des_outils(outils: Iterable[str]) -> frozenset[Capacite]:
    """Union des capacites de `outils` ; leve `OutilNonClasse` sur un inconnu."""
    capacites: frozenset[Capacite] = frozenset()
    for outil in outils:
        nom = outil.partition("(")[0]
        if nom not in CAPACITES_PAR_OUTIL:
            raise OutilNonClasse(outil)
        capacites |= CAPACITES_PAR_OUTIL[nom]
    return capacites


def outils_de(agent: DefinitionAgent) -> tuple[str, ...]:
    """Traduit les droits abstraits de `agent` en outils, dans un ordre stable.

    Un `contrat_sortie` donne StructuredOutput, l'outil de sortie structuree du
    moteur (son usage avec `--json-schema` : non verifie ici, mesure prevue avant
    SL4b). Il vient de la definition, pas du nom de l'agent, et `verifier_capacites`
    le voit comme les autres.
    """
    outils = []
    if Droit.LIRE_DOCUMENTS in agent.droits:
        outils.append("Read")
    if Droit.DELEGUER in agent.droits:
        outils.append(f"Agent({', '.join(agent.delegue_a)})")
    if agent.contrat_sortie is not None:
        outils.append("StructuredOutput")
    return tuple(outils)


def outils_interdits_de(agent: DefinitionAgent) -> tuple[str, ...]:
    """Tous les outils classes, sauf ceux de `agent`, tries."""
    permis = {outil.partition("(")[0] for outil in outils_de(agent)}
    return tuple(sorted(CAPACITES_PAR_OUTIL.keys() - permis))


def verifier_capacites(agent: DefinitionAgent) -> None:
    """Leve `CapaciteNonDeclaree` si les outils depassent les capacites declarees."""
    if not capacites_des_outils(outils_de(agent)) <= agent.capacites:
        raise CapaciteNonDeclaree(agent.nom)


def refus_du_profil(agents: Iterable[DefinitionAgent]) -> tuple[str, ...]:
    """Le `deny` d'un profil : chaque nom de la table, sauf les outils de ses agents.

    Ordre stable : les regles explicites, puis les noms de la table par ordre
    alphabetique.
    """
    permis = {outil.partition("(")[0] for agent in agents for outil in outils_de(agent)}
    return _REFUS_EXPLICITES + tuple(
        sorted(CAPACITES_PAR_OUTIL.keys() - permis - set(_REFUS_EXPLICITES))
    )


def _scalaire(valeur: str) -> str:
    # Le JSON est du YAML : une chaine JSON est un scalaire YAML. Cela ne vaut qu'une
    # fois le bloc isole, voir `rendre_agent`.
    return json.dumps(valeur, ensure_ascii=False)


def rendre_agent(agent: DefinitionAgent) -> str:
    """Rend le fichier d'un agent : frontmatter, ligne vide, prompt.

    Un `tools` vide n'est pas documente : `disallowedTools`, qui liste tous les outils
    connus, le couvre. Chaque ligne du frontmatter est `cle: <chaine JSON>`, sauf
    `omitClaudeMd: true`.

    `---` est refuse dans le bloc : le motif `pv` du moteur le ferme au premier `---`,
    meme dans une valeur (lu), et sans `tools`, `E3e` rend undefined, soit a priori
    tous les outils (lu, effet non mesure). Le prompt, apres le bloc, reste libre.
    """
    verifier_noms(agent)
    verifier_capacites(agent)
    lignes = [
        f"name: {_scalaire(agent.nom)}",
        f"description: {_scalaire(agent.role)}",
        f"tools: {_scalaire(', '.join(outils_de(agent)))}",
        f"disallowedTools: {_scalaire(', '.join(outils_interdits_de(agent)))}",
    ]
    if agent.contexte_isole:
        lignes.append("omitClaudeMd: true")
    bloc = "\n".join(lignes)
    if "---" in bloc:
        raise DefinitionInvalide(f"{agent.nom!r} : --- dans le frontmatter")
    return f"---\n{bloc}\n---\n\n{agent.prompt}"


def _json(reglages: Mapping[str, object]) -> str:
    return json.dumps(reglages, ensure_ascii=False, indent=2) + "\n"


# Au-dessus de l'echeance interne du crochet (2 s) : il refuse avant que le moteur
# n'abandonne, abandon qui ne vaut refus que par `onFailure`.
DELAI_CROCHET_S = 10
MODULE_CROCHET = "sophia.crochet_claude_code"
# Evenement de hook -> echec ferme. Ce qui est dit du protocole vient de l'avis
# expert V0-2a §1 (documentation lue, non verifie ici, mesures M7 a M9), sauf
# « lu » : binaire 2.1.319, sans l'executer. `onFailure` se lit sur l'objet de hook
# lui-meme, a cote de `command` et `args` (lu, `pee()` et la cle d'identite d'un
# hook) ; il est ignore pour un hook `async` (lu). PostToolUse ne peut rien bloquer :
# l'outil a deja tourne, un echec du crochet n'y change rien.
_EVENEMENTS_CROCHET: Mapping[str, bool] = {
    "PreToolUse": True,
    "PermissionRequest": True,
    "PostToolUse": False,
    "PostToolUseFailure": False,
    "ConfigChange": True,
}
# Hors de la table : seul le profil sophia le porte (`rendre_hooks`), avec
# `--sorties`, un second hook avec `--memoire` si la memoire est donnee, et un troisieme
# avec `--reprise` si le repertoire des transcriptions l'est aussi. Le moteur lance les
# deux premiers sans les fusionner, dans un ordre non stable (mesure VM du 2026-11-19,
# docs/EXPLOITATION.md §2.2) ; avec trois, non mesure. Sans `onFailure` :
# `SessionStart` ne bloque rien (documentation, cadrage SL5b du registre
# sophia-sl5, non verifie ici) ; en echec, le crochet n'ecrit rien ou une constante
# fermee (`crochet_claude_code._debut_session`).
# L'`additionalContext` qu'il emet atteint le modele, sous Remote Control comme en
# interactif apres confiance (mesure M4bis du 2026-11-14, moteur 2.1.322, registre
# sophia-mesures-vm).
DEBUT_SESSION = "SessionStart"
# Hors de la table aussi : les deux profils le portent, sans `matcher` ni
# `onFailure`. `StopFailure` remplace `Stop` sur une erreur de l'API, ne bloque rien,
# et son `matcher` filtrerait le type d'erreur (selon le cadrage expert du registre
# V0-2c, non verifie ici) : sans lui, tout type est journalise, la liste
# fermee est celle du crochet (`crochet_claude_code.ERREURS_ARRET`). Que le moteur
# 2.1.322 accepte un groupe sans `matcher` et y declenche le hook est a mesurer
# (M-S1).
ARRET_EN_ERREUR = "StopFailure"
# Hors de la table aussi : le profil sophia seul le porte, avec ou sans memoire, une
# conversation `--sans-memoire` pouvant aussi etre oubliee. Sans `matcher` : ce hook n'en
# a pas (documentation, contrat M-b §3.2, non verifie ici). Sans `onFailure` : un echec du
# crochet ne doit jamais retenir un message de la personne. Il se declenche a chaque
# message, a la soumission, telephone compris (mesure V2 du 2026-12-28 et M4bis, moteur
# 2.1.322, registres `sophia-memoire-auto-contrat-mb` §12 et `sophia-mesures-vm`).
MESSAGE_SOUMIS = "UserPromptSubmit"


def rendre_hooks(
    commande: Sequence[str],
    *,
    execution: Path,
    journal: Path,
    principal: str,
    document: str | None = None,
    sorties: Path | None = None,
    memoire: Path | None = None,
    reprise: Path | None = None,
) -> dict[str, object]:
    """Les hooks du crochet, un par evenement, sur tout outil (`matcher` « * »).

    Forme exec, `command` et `args`, sans shell : le repertoire courant du moteur est
    le repertoire d'execution, aucun shell n'interprete rien. Le moteur, lui,
    substitue `${CLAUDE_PROJECT_DIR}` dans `args` (mesure p3, passe 1 SL5b2) et dans
    `command` (mesure q4, passe 2), moteur 2.1.322, et ne lance pas un hook hors plugin
    qui cite `${CLAUDE_PLUGIN_ROOT}` ou `${CLAUDE_PLUGIN_DATA}` (p4, registre
    sophia-sl5) ; d'ou le refus de tout `$` dans une chaine rendue, `DefinitionInvalide`
    nommant le champ, pas la valeur. C'est un filet : le lanceur refuse le `$` avant, a
    l'admission (`lanceur._exiger_sans_dollar`, `commande_crochet`). `commande[0]` doit
    etre absolu, suivi de `-I` (mode isole), comme `execution` et `journal`, deja
    resolus par le lanceur ; `principal`, le fil principal attendu du profil, dans `PRINCIPAUX` ;
    sinon `DefinitionInvalide`. Chemins et principal passent par les arguments, pas
    par l'environnement que le moteur transmet : le crochet ne reconnait que ce fil
    principal (`crochet_claude_code._appelant`).

    `document` : le seul document de la boite que la session peut lire, porte par
    `--document <nom>` apres `--principal` sur chaque hook ; `None`, aucun, et le
    crochet refuse toute lecture. Il n'est admis que pour le Lecteur et au nom
    conforme (`NOM_DOCUMENT`), sinon `DefinitionInvalide`. Fige dans l'argv : le
    crochet ne le relit nulle part ailleurs, un profil se reecrit par document.

    `sorties` : le repertoire des sorties publiees, deja resolu par le lanceur.
    Exige, absolu, pour le profil sophia, et refuse pour le Lecteur, sinon
    `DefinitionInvalide`. Il ne passe qu'au hook `DEBUT_SESSION`, ajoute apres ceux de
    `_EVENEMENTS_CROCHET` pour sophia seul, par `--sorties <rep>` apres
    `--principal` : la forme a neuf de `SessionStart` que le crochet admet
    (`crochet_claude_code._arguments`). Aucun autre hook ne le porte.

    `memoire` : le repertoire de memoire, deja resolu par le lanceur, ou `None`.
    Refuse pour le Lecteur, relatif ou portant `$` : `DefinitionInvalide`. Donne, il
    ajoute un second hook `DEBUT_SESSION` au groupe du premier, meme `matcher`, meme
    `timeout`, sans `onFailure`, par `--memoire <rep>` apres `--principal` : l'autre
    forme a neuf de `SessionStart` que le crochet admet, exclusive de `--sorties`
    (`crochet_claude_code._arguments`, lu). Deux hooks, deux processus, deux objets :
    chacun sa borne. `None` : aucun second hook (decision Q-D, registre
    `sophia-v0-3`) ; le crochet ne connait pas l'interrupteur.

    `reprise` : le repertoire ou le moteur ecrit les transcriptions de `execution`, ou
    `None`. Il ajoute un troisieme hook au meme groupe, de meme forme, par `--reprise
    <rep>` (`crochet_claude_code._argument_reprise`). Refuse sans `memoire`, relatif ou
    portant `$` : `DefinitionInvalide` (registre `sophia-memoire-auto`, contrat M-a, B).

    `ARRET_EN_ERREUR` (`StopFailure`) suit, sur les deux profils, de meme forme que
    ceux de la table (`document` compris), sans `onFailure` et sans `matcher`.
    `MESSAGE_SOUMIS` (`UserPromptSubmit`) vient en dernier, pour sophia seul, de meme
    forme.
    """
    commande = tuple(commande)
    if (
        not commande
        or not all(type(partie) is str and partie for partie in commande)
        or not Path(commande[0]).is_absolute()
        or len(commande) < 2
        or commande[1] != "-I"
        or not execution.is_absolute()
        or not journal.is_absolute()
    ):
        raise DefinitionInvalide("commande du crochet ou chemins non absolus")
    for champ, valeur in (
        *((f"commande[{i}]", partie) for i, partie in enumerate(commande)),
        ("execution", str(execution)),
        ("journal", str(journal)),
        *(() if sorties is None else (("sorties", str(sorties)),)),
        *(() if memoire is None else (("memoire", str(memoire)),)),
        *(() if reprise is None else (("reprise", str(reprise)),)),
    ):
        if "$" in valeur:
            raise DefinitionInvalide(f"`$` interdit dans {champ} du crochet")
    if type(principal) is not str or principal not in PRINCIPAUX:
        raise DefinitionInvalide(f"principal hors ensemble : {principal!r}")
    if document is not None and (
        type(document) is not str
        or not NOM_DOCUMENT.fullmatch(document)
        or principal != PRINCIPAL_LECTEUR
    ):
        raise DefinitionInvalide("document hors forme, ou hors du Lecteur")
    if principal == AGENT_PRINCIPAL:
        if not isinstance(sorties, Path) or not sorties.is_absolute():
            raise DefinitionInvalide("sorties exigees, absolues, pour sophia")
    elif sorties is not None:
        raise DefinitionInvalide("sorties hors du profil sophia")
    if memoire is not None and (
        not isinstance(memoire, Path)
        or not memoire.is_absolute()
        or principal != AGENT_PRINCIPAL
    ):
        raise DefinitionInvalide("memoire absolue, pour sophia seul")
    if reprise is not None and (
        not isinstance(reprise, Path) or not reprise.is_absolute() or memoire is None
    ):
        raise DefinitionInvalide("reprise absolue, avec memoire seulement")
    suite = () if document is None else ("--document", document)

    def crochet(evenement: str, *fin: str) -> dict[str, object]:
        return {
            "type": "command",
            "command": commande[0],
            "args": [
                *commande[1:],
                evenement,
                "--execution",
                str(execution),
                "--journal",
                str(journal),
                "--principal",
                principal,
                *fin,
            ],
            "timeout": DELAI_CROCHET_S,
        }

    hooks: dict[str, object] = {}
    for evenement, ferme in _EVENEMENTS_CROCHET.items():
        rendu = crochet(evenement, *suite)
        if ferme:
            rendu["onFailure"] = "block"
        hooks[evenement] = [{"matcher": "*", "hooks": [rendu]}]
    hooks[ARRET_EN_ERREUR] = [{"hooks": [crochet(ARRET_EN_ERREUR, *suite)]}]
    if sorties is not None:
        debut = [crochet(DEBUT_SESSION, "--sorties", str(sorties))]
        if memoire is not None:
            debut.append(crochet(DEBUT_SESSION, "--memoire", str(memoire)))
        if reprise is not None:
            debut.append(crochet(DEBUT_SESSION, "--reprise", str(reprise)))
        hooks[DEBUT_SESSION] = [{"matcher": "*", "hooks": debut}]
    if principal == AGENT_PRINCIPAL:
        hooks[MESSAGE_SOUMIS] = [{"hooks": [crochet(MESSAGE_SOUMIS)]}]
    return hooks


def agents_du_profil(
    principal: str, agents: Iterable[DefinitionAgent] | None = None
) -> tuple[DefinitionAgent, ...]:
    """`principal` et ce qu'il peut commander, de proche en proche.

    Dans l'ordre d'`agents` ; sans `agents`, les definitions reelles.
    `DefinitionInvalide` si `principal` est hors `PRINCIPAUX` ou absent, ou si
    l'ensemble entier ne passe pas `verifier_definitions` : un profil ne se tire que
    d'un ensemble valide.
    """
    if type(principal) is not str or principal not in PRINCIPAUX:
        raise DefinitionInvalide(f"principal hors ensemble : {principal!r}")
    agents = charger_agents() if agents is None else tuple(agents)
    verifier_definitions(agents)
    par_nom = {agent.nom: agent for agent in agents}
    if principal not in par_nom:
        raise DefinitionInvalide(f"agent principal absent : {principal}")
    vus: set[str] = set()
    a_voir = [principal]
    while a_voir:
        nom = a_voir.pop()
        if nom not in vus:
            vus.add(nom)
            a_voir.extend(par_nom[nom].delegue_a)
    return tuple(agent for agent in agents if agent.nom in vus)


def rendre_settings_projet(
    agents: Iterable[DefinitionAgent] | None = None,
    *,
    principal: str,
    commande_crochet: Sequence[str],
    execution: Path,
    journal: Path,
    document: str | None = None,
    sorties: Path | None = None,
    memoire: Path | None = None,
    reprise: Path | None = None,
) -> str:
    """Reglages du profil de `principal`, tire d'`agents` par `agents_du_profil`.

    `document`, `sorties`, `memoire` et `reprise` : voir `rendre_hooks`.

    `permissions.disableAutoMode`, pour sophia seul : sous Remote Control, le moteur
    rapportait `permission_mode` « auto » (mesure M4 du 2026-11-14, 2.1.322, sans le
    lanceur), que le crochet refuse pour tout outil (`MODES_REFUSES`). `"disable"` est
    la seule valeur du schema (code du binaire 2.1.322 et documentation, lus le
    2026-12-23) ; effet sous Remote Control non mesure (docs/EXPLOITATION.md §5).
    Ceinture : le refus du crochet reste la garde.

    Pour sophia seul aussi, deux cles sur qui peut lui parler (mesure le 2026-12-23,
    2.1.322, faux serveur, hors VM). `crossSessionInbound: "refuse"` : le message d'une
    autre session du compte est rejete avant le modele, celui du telephone passe ; les
    origines `github_webhook`, `session_inbox` et `signal_subscription` passent encore.
    `remoteControlAtStartup: false` : sans `--remote-control`, ni la meme cle a `true`
    dans `.claude.json` ni un drapeau du serveur n'ouvrent de session distante ;
    l'option marche toujours, `/remote-control` tape au terminal aussi."""
    profil = agents_du_profil(principal, agents)
    # Le profil du Lecteur (`-p`) n'est pas concerne et reste inchange.
    sans_auto = {"disableAutoMode": "disable"} if principal == AGENT_PRINCIPAL else {}
    a_distance = (
        {"crossSessionInbound": "refuse", "remoteControlAtStartup": False}
        if principal == AGENT_PRINCIPAL
        else {}
    )
    return _json(
        {
            "agent": principal,
            "autoMemoryEnabled": False,
            "disableClaudeAiConnectors": True,
            "hooks": rendre_hooks(
                commande_crochet,
                execution=execution,
                journal=journal,
                principal=principal,
                document=document,
                sorties=sorties,
                memoire=memoire,
                reprise=reprise,
            ),
            **a_distance,
            "permissions": {
                "blockReadsOutsideWorkingDirectories": True,
                "disableBypassPermissionsMode": "disable",
                **sans_auto,
                "defaultMode": "dontAsk",
                "deny": list(refus_du_profil(profil)),
            },
        }
    )


def rendre_settings_utilisateur() -> str:
    return _json({"syncClaudeAiSkills": False, "syncClaudeAiPlugins": False})


# Le module de securite livre avec le moteur, par son nom lu dans le binaire 2.1.319.
_MODULE_SECURITE = "cc-plugin-sec-default@builtin"


def rendre_settings_managed() -> str:
    """Reglages geres, a installer par root dans /etc/claude-code/ : rendu seul.

    Lu dans le binaire 2.1.319 : `allowManagedModsOnly` sous
    `pluginConfigs[<module>].options` des reglages de politique (`xlo()`),
    `disableSideloadFlags` a leur premier niveau (`zq()`). Sans eux, un mod pourrait
    approuver ce que les refus et le crochet refusent (avis expert V0-2a §1, non
    verifie ici).

    `disableClaudeAiConnectors` et `permissions.deny` tiennent face a un settings de
    projet invalide (mesure le 2026-11-10, moteur 2.1.322) ; les refus propres au projet
    et les crochets, eux, sont alors perdus : la preuve de crochet reste necessaire.
    `deny` est l'intersection des refus rendus des profils sophia et du Lecteur, dans
    l'ordre du profil sophia. Le Lecteur PERMET `StructuredOutput` (mesure le
    2026-11-10 : absent de son refus rendu), donc l'intersection l'exclut d'elle-meme ;
    le filtre explicite de `_refus_communs` est une garde.
    """
    return _json(
        {
            "disableSideloadFlags": True,
            "pluginConfigs": {
                _MODULE_SECURITE: {"options": {"allowManagedModsOnly": True}}
            },
            "disableClaudeAiConnectors": True,
            "permissions": {"deny": list(_refus_communs())},
        }
    )


def _refus_communs() -> tuple[str, ...]:
    """Les refus que les profils sophia et Lecteur rendent tous deux, dans l'ordre
    du profil sophia.

    Le Lecteur permet `StructuredOutput` : l'intersection l'exclut d'elle-meme. Le
    filtre explicite est une garde : si les deux profils le refusaient un jour, le
    managed le refuserait globalement et casserait le Lecteur."""
    refus_sophia = refus_du_profil(agents_du_profil(AGENT_PRINCIPAL, None))
    refus_lecteur = refus_du_profil(agents_du_profil(PRINCIPAL_LECTEUR, None))
    return tuple(
        regle
        for regle in refus_sophia
        if regle in refus_lecteur and regle != "StructuredOutput"
    )


def rendre_profil(
    agents: Iterable[DefinitionAgent] | None = None,
    *,
    principal: str,
    commande_crochet: Sequence[str],
    execution: Path,
    journal: Path,
    document: str | None = None,
    sorties: Path | None = None,
    memoire: Path | None = None,
    reprise: Path | None = None,
) -> ProfilRendu:
    """Rend le profil de `principal`, deterministe ; refuse un ensemble invalide.

    Sans `agents`, les definitions reelles. Seuls `principal` et ce qu'il peut
    commander sont rendus, voir `agents_du_profil` : le profil sophia ne porte pas le
    Lecteur, celui du Lecteur ne porte que lui. Les hooks portent `principal` au
    crochet, et `document`, le seul document que la session peut lire ; celui de
    sophia porte en plus le hook `SessionStart` et ses `sorties`, et, si `memoire`
    est donnee, le second hook `SessionStart` de la memoire, puis celui de `reprise`.
    `commande_crochet`, `execution`, `journal`, `document`, `sorties`, `memoire` et
    `reprise` : voir `rendre_hooks`.
    """
    profil = agents_du_profil(principal, agents)
    fichiers = {
        f".claude/agents/{agent.nom}.md": rendre_agent(agent) for agent in profil
    }
    fichiers[".claude/settings.json"] = rendre_settings_projet(
        profil,
        principal=principal,
        commande_crochet=commande_crochet,
        execution=execution,
        journal=journal,
        document=document,
        sorties=sorties,
        memoire=memoire,
        reprise=reprise,
    )
    return ProfilRendu(fichiers, rendre_settings_utilisateur())
