# Sophia — document de cadrage

> Validé le 2026-11-04. Base : `reports/Sophia assistant personnel état des lieux.md`.
> Ce document fixe le **périmètre** et les **principes**. Le détail d'implémentation
> vit dans les lots de travail, pas ici.
>
> **Révisé le 2026-12-27** (décision de la personne, `docs/scoping/free-action.md`) : §2.4, §2.5, §4, §4.1, §6, §7 et §9.
> Ces révisions sont des **règles décidées, pas encore en service** : le code ferme toujours à Sophia le web, les
> fichiers et les scripts, et n'a aucun canal de validation. Internet s'ouvre au lot L1, l'espace de travail au lot L2,
> le « oui » au lot L3. D'ici là, les règles précédentes s'appliquent.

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
   Corollaire : **Sophia ne modifie jamais ses propres garde-fous** (paliers,
   politique de l'exécutant, réglages managed, hooks, sudoers, comptes, clés,
   journal, son propre paquet). C'est un geste de l'utilisateur seul (décision du
   2026-11-16).
4. **La règle de deux.** Aucun agent ne cumule les trois capacités suivantes :
   - lire du contenu non fiable (mails, factures, web) ;
   - accéder aux données privées ;
   - agir ou émettre vers l'extérieur.

   Elle s'applique aux **modèles**, pas à un exécutant déterministe (§4.1). Tout
   agent exposé à du contenu tiers ne rend que des **champs typés**, jamais de
   texte libre.

   **Exception nominative : Sophia** (décision du 2026-12-27). Elle lira le web
   et les fichiers, connaît la personne et agira. Compensations : aucun secret à
   sa portée, « oui » de la personne pour les trois familles du point 5,
   annulation, journal. Risque accepté : une page piégée peut lui faire sortir ce
   qu'elle sait, par une recherche ou un script. Tous les autres agents restent
   sous la règle. **État du code** : l'exception n'existe pas encore, la règle
   s'applique aussi à Sophia ; ouverture en L1 (web) et L2 (fichiers, scripts).
5. **Sophia agit librement, sauf pour l'irréversible** (décision du 2026-12-27).
   Le « oui » de la personne n'est demandé que pour trois familles d'actions, par
   une carte que le programme déclenche ; sans réponse, **aucun effet** :
   - **paiement** : tout ce qui engage de l'argent. Sophia prépare, l'utilisateur
     signe avec itsme (inchangé) ;
   - **envoi à quelqu'un** : tout contenu remis à un tiers ou publié au nom de la
     personne ;
   - **suppression définitive** : ce qu'aucun instantané d'au moins 30 jours ni
     aucune copie ne rend, dont rollback et purge de snapshots.

   Pas de « oui » pour un message à soi-même, un rendez-vous sans invité ou un
   fichier récupérable. Limite acceptée : un script a tout internet, son envoi
   anonyme échappe au « oui ».

   **État du code** : la carte n'existe pas ; toute action à valider est refusée.
   Jusqu'au lot L3, la règle antérieure s'applique : suppressions et envois sous
   validation humaine, refus par défaut sans réponse. Seule exception, à partir de
   L2 : les suppressions récupérables dans l'espace de travail.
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
| **Sophia** (principale, planificatrice), état actuel | non : elle ne reçoit que des données structurées **des agents** ; ce que l'utilisateur colle ou joint lui arrive directement (risque accepté jusqu'à V0-2) | oui | demande seulement : elle émet un plan typé, l'exécutant agit |
| **Sophia, règle décidée le 2026-12-27** (en service en L1, L2 et L3, pas avant) | oui : web, fichiers, Source Library (exception, §2.4) | oui | libre dans son espace de travail isolé ; « oui » pour les trois familles (§2.5) ; infrastructure : plan typé, l'exécutant agit |
| **Lecteur** (mails, factures, PDF) | oui | non, juste le document traité | **non**, aucun réseau |
| **Comptable** (Firefly, rapprochement) | non : lecture **filtrée**, sans texte tiers | oui | non |
| **Opérateur** (agenda, préparation de virements) | non : lecture **filtrée**, sans texte tiers | oui | oui, avec validation |
| **Veilleur** (état de l'infra) | noms de fichiers seulement, rendus en listes typées (filtrage ou références : à trancher en I-1) | oui, métadonnées (noms, tailles, dates, propriétaires), jamais le contenu | non, lecture seule |
| **Explorateur** (installation) | oui (documentation tierce) | **non**, ni donnée privée ni secret | seulement dans un bac à sable jetable ; rend une recette |
| **Relecteur de recette** | oui (la recette) | non | non |
| **Contradicteur** | non | contexte minimal | non |

Le Lecteur, comme tout agent exposé à du contenu tiers, renvoie **uniquement
des champs typés**, jamais de texte libre, vers les autres agents. Cette règle ne
couvrira pas ce que Sophia lira elle-même sur le web (§2.4). Il n'y aura pas de
session Étude séparée : Sophia lira Source Library par un adaptateur en lecture
seule (décision du 2026-12-27, lot E1, non construit).

### 4.1 Action sur l'infrastructure (décisions du 2026-11-16)

**Portée** (décision du 2026-12-27) : cette section vaut pour l'infrastructure et
les identités de la personne, pas pour l'espace de travail de Sophia. Cet espace
sera un conteneur isolé, sous le compte `sophia-travail`, sans aucun secret, où
elle créera, modifiera, supprimera, lancera des scripts et installera des
logiciels librement. **État du code** : il n'existe pas ; il se construit en P1,
non branché, et s'ouvre en L2.

**Le modèle ne fait jamais l'action.** Il émet un plan typé ; un **exécutant
déterministe** (un programme, pas un modèle), sous un compte Unix distinct de la
VM (`sophia-exec`, sudoers étroit), classe chaque opération, applique le palier,
prend le snapshot, exécute, vérifie et journalise. Son journal est écrit hors du
périmètre de tout rollback (dataset NAS dédié, pas le zvol de la VM). Le NAS
s'atteint par une clé d'API TrueNAS à rôle restreint (création de snapshot, sans
suppression ni rollback), sous réserve de la mesure M-a ; sinon SSH dédié et
`sudo zfs` limité.

**Paliers** : P0 geste de l'utilisateur seul ; P1 Sophia propose, l'utilisateur
exécute ; P2 validation par opération ; P3 validation du plan ; P4 seul, avec
snapshot, journal et compte rendu.

**Classes d'action** (notées A, à ne pas confondre avec les classes de constats
de l'atelier) :

| Classe | Contenu | Palier |
|---|---|---|
| A0 | lecture (lister, stat, du, état des services et pools) | P4 |
| A1 | écriture réversible sur cible snapshotable (snapshot auto, rétention ≥ 30 j) | P3, P4 visé |
| A2 | transformation de service (santé vérifiée après, rollback proposé, jamais auto) | P3 |
| A3 | destruction, dont rollback et purge de snapshots | P2, refus par défaut |
| A4 | installation, sur recette | P2 |
| A5 | envoi ou effet réseau | P2, refus par défaut |
| A6 | garde-fous et privilèges | P0 |
| libre | commande libre, texte exact, snapshot si possible ; réseau = A5 | P2 |

- **Paliers à réviser, non tranché** : le §2.5 ne réserve plus le « oui » qu'à
  trois familles. L'avis du 2026-12-27 en déduit : A1 et A2 en P4 avec snapshot et
  contrôle de santé, A3 en P2, A5 en P2 au nom de la personne, A6 en P0. Le
  cadrage validé ne cite pas ces paliers : le tableau ci-dessus reste en vigueur
  jusqu'à confirmation par la personne, avant I-2.
- **La classe dépend de la cible** : une écriture sur une cible sans snapshot
  est une A3. L'exécutant constate le snapshot avant d'agir. Les cibles sans
  snapshot sont incluses ; leur retour arrière s'ajoute machine par machine.
- Ouvrir un port ou une ACL vers l'extérieur reste interdit à tout palier (§2.6).
- **Les paliers vivent dans un fichier root** : seul l'utilisateur les monte ;
  Sophia peut proposer une montée une fois, chiffres à l'appui ; un incident
  redescend automatiquement d'un palier.
- **Extension** : on ajoute des types d'opération ou des cibles à l'exécutant,
  jamais une permission à un modèle ; par le cycle du §6 plus un geste root.
- **Installation depuis une documentation tierce** : l'Explorateur travaille en
  machine jetable et rend une recette ; le harnais en calcule le manifeste
  (fichiers, paquets, unités, ports, comptes, flux) ; un contrôle déterministe
  refuse A6, les sources non épinglées et les divergences ; le Relecteur relit ;
  l'utilisateur valide un résumé typé ; l'exécutant prend le snapshot, applique,
  vérifie la santé et journalise.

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
sont audités et leur version est **figée**. Il en va de même des recettes
d'installation (§4.1).

Ces règles valent pour tout ce qui se branche au moteur. Dans l'espace de travail
isolé, Sophia installera et écrira librement (décision du 2026-12-27, en service
en L2 seulement) ; rien n'en sort vers le moteur ni vers la bibliothèque sans ce
cycle.

Le **catalogue** (quels outils existent et ce qu'ils font) peut s'appuyer sur un
graphe de connaissances (Graphify), placé derrière une interface remplaçable.
Graphify n'est **jamais** utilisé pour la mémoire de vie.

## 7. Feuille de route

| Version | Contenu | Condition pour passer à la suivante |
|---|---|---|
| **v0** | Profil Claude Code « Sophia » en interactif : personnalité, mémoire par résumés, contradicteur, garde-fous (hooks), journal, agenda CalDAV, dépenses en lecture seule (Enable Banking vers Firefly III), accès mobile par Remote Control, puis PWA dans le tailnet | utilisée au quotidien pendant 2 semaines, jeu anti-complaisance en place |
| **v1** | Bibliothèque d'outils avec quarantaine, catalogue, factures (mail vers Paperless-ngx, rapprochement des domiciliations, alertes) | aucun outil publié sans validation |
| **v2** | Adaptateur moteur et modèle local sur le PC fixe (GPU NVIDIA), autonomie (tâches planifiées), bot dans le tailnet | jeu anti-complaisance et tests d'injection passés par le moteur local |
| **v3** | Parc informatique : suite des lots I (A2, A5, cibles hors ZFS), TrueNAS en WebSocket avec compte de service dédié, snapshot ZFS avant toute écriture risquée, validation sur le téléphone | — |

Ordre décidé le 2026-12-27 (`docs/scoping/free-action.md`) : souvenirs automatiques
(M-b, M-c), puis internet et espace de travail (L1 et L2, déployés ensemble), le
« oui » (L3), l'agenda (L4), la gematria (U2), Source Library (E1), I-1d et la
suite, enfin l'interface web (W). P1, l'espace non branché, avance en parallèle.

Lots d'action sur l'infrastructure (§4.1), insérés avant la v3 (décision du
2026-11-16) :

- **I-1**, juste après V0-3 (la v0 recule d'un lot) : compte exécutant, lecture
  seule A0 sur des racines désignées, journal hors VM, Veilleur typé.
- **I-2** : snapshot ZFS et A1 sur un dataset dédié, en P3. Préalables : scinder
  l'accès NAS, mesure M-a (clé d'API restreinte possible ?).
- **I-3** : bac à sable et recettes (A4). Préalable : mesure M-b (clone de zvol :
  temps, espace).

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
  le scinder avant I-2. Tranché le 2026-11-16 : clé d'API TrueNAS à rôle
  restreint, sous réserve de la mesure M-a ; sinon SSH dédié et `sudo zfs` limité.
- **Écrivain/décideur séparé** (préalable à tout outil qui exécute du code) :
  forme tranchée le 2026-11-16, l'exécutant déterministe sous le compte
  `sophia-exec` (§4.1). Non construit. Pour l'espace de travail, c'est le compte
  `sophia-travail` qui tient ce rôle (décision du 2026-12-27). Non construit.
