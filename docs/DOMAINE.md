# Domaine — sophia

Ce document porte la connaissance metier du projet : ce qu'il faut savoir pour
prendre une decision de conception correcte, et **pourquoi**.

C'est la matiere de l'agent `expert-domaine`. Le perimetre et les principes
vivent dans `docs/cadrage.md` ; l'etat des lieux dans `reports/` et
`research_notes/`.

## Statut des affirmations

Chaque fait porte l'un de ces trois statuts, jamais melanges :

- **Mesure** — verifie sur le systeme reel, avec la date et la methode.
- **Documente** — affirme par une source citee, non verifie ici.
- **Suppose** — deduit, plausible, non etabli.

## Invariants

Les contraintes non negociables, avec leur origine. Un invariant sans son
« pourquoi » ne permet a personne de raisonner sur les cas non prevus.

| Invariant | Statut | Origine |
|---|---|---|
| Aucune couche de valeur ne depend d'un fournisseur de modele : le moteur passe par un adaptateur | Documente | `docs/cadrage.md` §2.1 — le moteur est Claude aujourd'hui, un modele local demain |
| Les garde-fous sont dans le code, jamais seulement dans le prompt | Documente | `docs/cadrage.md` §2.3 — un prompt peut etre oublie a la compaction ou contourne par une injection |
| Regle de deux : aucun agent ne cumule contenu non fiable, donnees privees et action vers l'exterieur | Documente | `docs/cadrage.md` §2.4 et §4 |
| Le Lecteur ne renvoie que des champs types, jamais de texte libre | Documente | `docs/cadrage.md` §4 |
| Paiements : Sophia prepare, l'utilisateur signe avec itsme. Suppressions et envois : validation humaine, refus par defaut sans reponse | Documente | `docs/cadrage.md` §2.5 |
| Rien n'est expose sur Internet : tout passe par le tailnet (exception transitoire : Remote Control, connexion sortante via Anthropic, jusqu'a la PWA) | Documente | `docs/cadrage.md` §2.6, decision du 2026-11-07 |
| Un outil cree par Sophia n'est jamais publie automatiquement ; les MCP tiers sont audites et leur version est figee | Documente | `docs/cadrage.md` §6 — sinon un mail piege peut s'installer comme porte derobee permanente |
| Memoire de vie par resumes : pas d'extraction de faits sur l'utilisateur | Documente | `docs/cadrage.md` §5 — etude MIST et Jain et al. (CHI 2026) : la complaisance passe de 1,6 % a 40,2 % |

## Contraintes externes

Faits de chargement du moteur (Claude Code). Aucun n'est une mesure sur le moteur
reel a ce jour : M1 a M6 restent a faire (`RESTE_A_FAIRE.md`, V0-1).

- `CLAUDE.md` est charge depuis le repertoire courant **et tous ses parents**.
  Statut : Documente (documentation officielle de Claude Code, lue le 2026-11-07).
- `~/.claude/CLAUDE.md` se charge malgre `CLAUDE_CONFIG_DIR`. Statut : Documente
  (source officielle) ; le mecanisme (remontee d'ancetre) est Suppose, a mesurer
  (M1). Ce qui a ete « lu dans le binaire 2.1.319 » n'est pas une mesure.
- `tools` absent dans la definition d'un sous-agent = heritage de tous les outils,
  MCP compris ; `tools` vide : comportement non documente, d'ou un
  `disallowedTools` complet rendu aussi. Statut : Documente ; a mesurer (M3).
- Aucun schema de sortie pour un sous-agent interactif : la validation de la
  sortie du Lecteur est a notre charge. Statut : Documente.
- L'auto memory (`memory` en frontmatter, `autoMemoryEnabled`) est contraire au
  §5 du cadrage (pas d'extraction de faits) : bannie. Statut : Documente.
- **Propriete du repertoire d'execution** : aucun ancetre ne porte `CLAUDE.md`,
  `CLAUDE.local.md`, `AGENTS.md` ni `.claude/`, et il est hors de `/home/aschnt`
  et du depot. Le lanceur refuse de demarrer sinon. Statut : decision de
  conception, sa suffisance est Suppose (M1).
- **Config dir = zone de confiance par frontiere OS** (decision du 2026-11-08) :
  compte Unix `sophia`, 0700, aucun agent n'y ecrit ; qui y ecrit a deja le
  compte. Ceinture : le lanceur refuse un `env` non vide dans `.claude.json`
  (`env: {}` accepte) ; pas de liste fermee des cles. Statut : decision de la
  personne ; l'effet sur le moteur n'est pas mesure.
- **Comptes Anthropic** (decision du 2026-11-08) : usage credits plafonnes sur le
  compte principal, second compte en secours **manuel**, sans bascule
  automatique, un config dir par compte. Raisons : Remote Control est lie au
  compte ; les conditions EEE du 8 octobre 2025 encadrent l'acces automatise et le
  contournement des protections. Statut : Documente (conditions d'Anthropic) ;
  lecture non juridique, a ne pas tenir pour un avis.

### Garde-fous V0-2a (branche `v0-2a-garde-fous`, non fusionnee)

Gestes root, procedures et inventaire complet : `docs/EXPLOITATION.md`. Ici,
seulement ce qui oriente une decision de conception. « Lu » = lu dans le binaire
2.1.319 sans l'executer : pas une mesure. Aucun de ces faits n'est mesure : M7 a
M11 restent a faire (`RESTE_A_FAIRE.md`).

- **Frontiere de securite** (decision de la personne, 2026-11-09) : les
  garde-fous protegent contre le modele et contre les tiers, **pas** contre du
  code arbitraire execute sous le compte Unix `sophia` (substitution du journal,
  FUSE, ptrace du crochet). D'ou : aucun outil qui execute du code avant un
  ecrivain/decideur separe sous un autre compte. Statut : decision.
- **Un hook en echec est ouvert par defaut** : timeout, crash, executable absent,
  JSON invalide, code autre que 0 ou 2 ne bloquent pas. Statut : Documente.
- **`onFailure: "block"`** (>= 2.1.295) fait d'un echec un blocage ; sans effet
  sur Stop, SubagentStop et les hooks `async`. Statut : Documente ; « tout echec
  non `succeeded` bloque, sauf `cancelled` » : lu. En dessous de 2.1.295, la cle
  serait ignoree avec un simple avertissement : Suppose — d'ou le refus du
  lanceur.
- **`PostToolUse` ne bloque pas** : l'outil a deja tourne. Consequence pour V0-2b :
  le filtrage de la sortie du Lecteur ne peut pas reposer sur PostToolUse seul.
  Statut : Documente.
- **`PermissionRequest` n'honore pas le code 2** : le refus passe par la decision
  JSON `deny`. Statut : Documente. Tourne-t-il sous `dontAsk` : Suppose (M9).
- **Aucun delai sur les invites du moteur** : sans reponse, la session attend ;
  ce n'est pas un refus. L'echeance de la validation humaine est donc dans notre
  code. Statut : Documente.
- **`dontAsk` ne suffit pas** : Remote Control permet de changer de mode depuis le
  telephone. Statut : Documente (M10).
- **Mods** : sans reglages geres, un mod peut approuver ce que `deny` et les hooks
  refusent, et les hooks projet passent apres les mods. Statut : Documente ;
  emplacement des cles de parade : lu.
- **Confiance du dossier** : les hooks ne s'executent pas tant que
  `hasTrustDialogAccepted` n'est pas pose. Statut : Documente (M7).
- **Rechargement a chaud** des hooks et permissions. Statut : Documente.
- **Principal reconnu** a `agent_type` sophia sans `agent_id`. Statut : Suppose
  (M7).

## Pieges connus

- Le bloc `env` du projet ne peut pas poser `CLAUDE_CONFIG_DIR` : seul le lanceur
  le fait. `--bare` et `--safe-mode` sont exclus. Statut : Documente.
- Le deny de permissions s'applique au principal **et** aux sous-agents.
  Statut : Documente.
- `~/.claude/CLAUDE.md` et le `CLAUDE.md` de l'atelier peuvent fuir dans Sophia
  par remontee des parents : verifier la propriete du repertoire d'execution.
  Statut : voir ci-dessus (M1).
