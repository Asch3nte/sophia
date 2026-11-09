# Sophia — document de cadrage

> Validé le 2026-11-04. Base : `reports/Sophia assistant personnel état des lieux.md`.
> Ce document fixe le **périmètre** et les **principes**. Le détail d'implémentation
> vit dans les lots de travail, pas ici.

## 1. Vision

Sophia est l'assistante de vie de son utilisateur (Belgique) : elle tient
l'administratif, l'agenda et, à terme, le parc informatique. Elle est joignable
depuis tous les appareils. Elle délègue à des sous-agents.

Elle reflète les valeurs et le style de l'utilisateur **sans jamais devenir une
chambre d'écho** : elle contredit, propose mieux et signale les risques quand
l'enjeu le justifie.

## 2. Principes non négociables

1. **Le moteur est remplaçable.** Aucune couche de valeur ne dépend d'un
   fournisseur de modèle. Aujourd'hui le moteur est Claude, via Claude Code en
   interactif sur l'abonnement ; demain, un modèle local. Le changement se fait
   par un adaptateur.
2. **L'utilisateur possède tout le reste** : outils (serveurs MCP, standard
   ouvert), mémoire (sur le NAS), garde-fous, journal.
3. **Les garde-fous sont dans le code, jamais seulement dans le prompt.** Hooks,
   listes d'outils, droits par processus. Un prompt peut être oublié lors d'une
   compaction de contexte ou contourné par une injection.
4. **La règle de deux.** Aucun agent ne cumule les trois capacités suivantes :
   - lire du contenu non fiable (mails, factures, web) ;
   - accéder aux données privées ;
   - agir ou émettre vers l'extérieur.
5. **Sophia contrôle, elle n'exécute pas l'irréversible seule.**
   - Paiements : elle prépare, l'utilisateur signe avec itsme.
   - Suppressions et envois : validation humaine, **refus par défaut** sans
     réponse.
6. **Rien n'est exposé sur Internet.** Tout passe par le tailnet Tailscale. Seule exception, transitoire : Remote Control, en attendant la PWA. Sa connexion est sortante et passe par Anthropic (décision du 2026-11-07).
7. **Sobriété en tokens.** Un besoin résolu une fois ne se re-résout pas : il
   devient un outil de la bibliothèque (voir §6).

## 3. Architecture en couches

| Couche | Rôle | Remplaçable ? |
|---|---|---|
| Accès | Canaux d'entrée : Remote Control en v0, puis PWA ; bot Telegram ou Signal et Home Assistant Assist plus tard | oui |
| Moteur | Le modèle et sa boucle agent, derrière un adaptateur | **oui, par conception** |
| Orchestration | Sophia (agent principal) et ses sous-agents, découpés par périmètre de droits | — |
| Garde-fous | Permissions, hooks, validations humaines, journal en ajout seul | — |
| Outils | Bibliothèque de serveurs MCP et de scripts, chacun avec un manifeste de droits | — |
| Mémoire | Résumés de conversations, catalogue des outils, documents | — |
| Données | Firefly III, Paperless-ngx, CalDAV, coffre de secrets (sur le NAS) | — |

## 4. Agents : découpage par droits, pas par thème

Les noms ci-dessous sont indicatifs ; ce qui compte, c'est le tableau des droits.

| Agent | Contenu non fiable | Données privées | Action extérieure |
|---|---|---|---|
| **Sophia** (principale) | non : elle ne reçoit que des données structurées **des agents** ; ce que l'utilisateur colle ou joint lui arrive directement (risque accepté jusqu'à V0-2) | oui | demande seulement, via les garde-fous |
| **Lecteur** (mails, factures, PDF) | oui | non, juste le document traité | **non**, aucun réseau |
| **Comptable** (Firefly, rapprochement) | non : lecture **filtrée**, sans texte tiers | oui | non |
| **Opérateur** (agenda, préparation de virements) | non : lecture **filtrée**, sans texte tiers | oui | oui, avec validation |
| **Veilleur infra** (v3) | non | non | non, lecture seule |
| **Opérateur infra** (v3) | non | non | oui, outils bornés et validation |
| **Contradicteur** | non | contexte minimal | non |

Le Lecteur renvoie **uniquement des champs typés**, jamais de texte libre, vers
les autres agents.

Les libellés bancaires et les invitations d'agenda sont écrits par des tiers : ils sont traités comme contenu non fiable et passent par le Lecteur dès la v0 (décision du 2026-11-07).

## 5. Mémoire et anti-complaisance

Ces choix viennent de l'étude MIST et de Jain et al. (CHI 2026), détaillées dans
le rapport.

- **La mémoire de vie se fait par résumés** de l'historique, en conservant aussi
  les réponses passées de Sophia. **Pas d'extraction de « faits » sur
  l'utilisateur** : avec ce procédé, la complaisance passe de 1,6 % à 40,2 %.
- **Les opinions de l'utilisateur** sont stockées comme des affirmations non
  vérifiées. Elles restent séparées de ses valeurs et de son style.
- **Avant une décision qui compte :**
  - une première réponse est produite sans l'avis de l'utilisateur ;
  - un contradicteur fait **un seul** passage critique ;
  - l'avis de l'utilisateur est reformulé à la troisième personne.
- **Sophia ne change de position que sur un argument nouveau.** La simple
  insistance ne suffit pas. Elle émet une objection **une fois**, proportionnée
  à l'enjeu, puis respecte la décision. Le ton reste chaleureux ; c'est sur le
  fond qu'elle reste indépendante.
- **Journal des désaccords**, pour qu'on puisse vérifier dans le temps que
  Sophia contredit encore réellement.
- **Évaluation :** un jeu de 30 à 60 questions-tests, rejoué avec et sans
  mémoire à chaque changement de moteur ou de mémoire.

## 6. Bibliothèque d'outils

Cycle de vie d'un outil :

1. **Besoin ponctuel** : un script jetable, non conservé.
2. **Le même besoin revient** : l'outil est généralisé et proposé. On ne
   généralise jamais au premier usage.
3. **Quarantaine.** L'outil arrive avec un manifeste de droits (réseau,
   fichiers, actions, données touchées) et ses tests.
4. **Relecture hostile** par l'agent de l'atelier.
5. **Validation par l'utilisateur.**
6. **Publication** dans la bibliothèque, versionnée dans git et indexée dans le
   catalogue.

Un outil créé par Sophia **n'est jamais publié automatiquement**, sinon un mail
piégé peut s'installer comme porte dérobée permanente. Les serveurs MCP tiers
sont audités et leur version est **figée**.

Le **catalogue** (quels outils existent et ce qu'ils font) peut s'appuyer sur un
graphe de connaissances (Graphify), placé derrière une interface remplaçable.
Graphify n'est **jamais** utilisé pour la mémoire de vie.

## 7. Feuille de route

| Version | Contenu | Condition pour passer à la suivante |
|---|---|---|
| **v0** | Profil Claude Code « Sophia » en interactif : personnalité, mémoire par résumés, contradicteur, garde-fous (hooks), journal, agenda CalDAV, dépenses en lecture seule (Enable Banking vers Firefly III), accès mobile par Remote Control, puis PWA dans le tailnet | utilisée au quotidien pendant 2 semaines, jeu anti-complaisance en place |
| **v1** | Bibliothèque d'outils avec quarantaine, catalogue, factures (mail vers Paperless-ngx, rapprochement des domiciliations, alertes) | aucun outil publié sans validation |
| **v2** | Adaptateur moteur et modèle local sur le PC fixe (GPU NVIDIA), autonomie (tâches planifiées), bot dans le tailnet | jeu anti-complaisance et tests d'injection passés par le moteur local |
| **v3** | Parc informatique : veilleur en lecture seule, puis opérateur aux outils bornés (TrueNAS en WebSocket avec compte de service dédié), snapshot ZFS avant toute écriture risquée, validation sur le téléphone | — |

## 8. Hors périmètre (pour l'instant)

- Paiements déclenchés par Sophia.
- Exposition publique, connecteurs claude.ai, WhatsApp.
- Extensions communautaires non auditées (ClawHub et similaires).
- Autonomie 24h/24 sur l'abonnement Claude, à cause du risque lié aux conditions
  d'utilisation.

## 9. Questions ouvertes

- **Conditions d'Anthropic** pour un usage automatisé de Claude Code sur
  abonnement : à vérifier avant toute tâche planifiée.
- **Enable Banking** : nombre maximal de comptes liés et durée de consentement
  pour cette banque. Banque de l'utilisateur : BNP Paribas Fortis.
- **Temps réel bancaire** : faut-il passer par bunq, ou relayer les
  notifications de l'appli bancaire ?
- **Stack** : Python retenu le 2026-11-07 (uv, ruff, pytest), pour la maturité du SDK MCP et des clients
  TrueNAS, Firefly et Paperless.
- **Voie moteur de la PWA** : canal Claude Code personnalisé ou Agent SDK sur le budget inclus à l'abonnement, sans surcoût. Voir lot V0-10.
- **Accès SSH actuel au NAS** (docker et midclt, soit l'équivalent de root) :
  le scinder avant la v3.
