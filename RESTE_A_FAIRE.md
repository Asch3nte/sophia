# Reste a faire — sophia

> Mis a jour le 2026-11-09
>
> Convention : ce fichier ne porte **que l'ouvert**. Une entree terminee,
> **validee et fusionnee** part dans `RESTE_A_FAIRE.archive.md`, par ajout en
> fin de fichier (`cat >>`), rayee `~~texte~~ ✅ **fait** (AAAA-MM-JJ)` — et
> sort d'ici dans le meme geste. L'archive ne se relit pas par defaut.
> Une entree ne doit jamais decrire un etat faux. Verifier dans le code
> avant d'ecrire ici — ce fichier peut etre perime.

## En cours

- **V0-2 Garde-fous et journal** — EN COURS, decoupe en trois lots. Prealable a
  tout outil. Garde-fous, gestes root et maintenance : `docs/EXPLOITATION.md`.
  - V0-2a Noyau des garde-fous : **livre** (PR #1, 0468f8a) ; restes
    ouverts dans « A faire ». V0-2b1 **livre**
    (PR #2, 2d4b80b) ; V0-2b2a **livre** (PR #3, 35e70dd) ; restent V0-2b2b et V0-2c.
  - **V0-2b2b Branchement du Lecteur au moteur** (a faire) ; budget de passes
    predit 3 ; claude-security a lancer ici. Apres mesures VM. Contenu : branchement
    `-p`, retrait de `delegue_a`, lecture du magasin par Sophia, declenchement
    au depot. Restes :
    - prompt du Lecteur (CR4) ;
    - exemption `_sortie_contrainte` a retirer ou recibler (CR1, regle de deux non tenue) ;
    - garde contre la lecture des textes du magasin par un modele (CR2) ;
    - emplacement et creation du magasin par le lanceur ;
    - module neutre pour les helpers de repertoire (CR8) ;
    - banc FIFO de `lire` (CR6) ;
    - selecteurs de variation (Mn) dans les textes ;
    - faux rejets F1 a mesurer sur vrais exports (IBAN coupe par saut de ligne, communication sans `+++`, CSV/CODA) ;
    - fin `23:59:59` et fin exclusive iCalendar d'une journee entiere a mesurer ;
    - grammaire `IDENTIFIANT_COMPTE` `[a-z0-9_]{1,64}` choisie sans source, a confirmer ;
    - raffinement « IBAN inconnu pour emetteur connu » (lien emetteur→IBAN absent du domaine) ;
    - refus du mode auto ;
    - **(a) `run_in_background` (decision a prendre)** : M11 (2026-11-09) mesure
      `tool_input` d'`Agent` = {description, prompt, run_in_background,
      subagent_type}, `run_in_background` 8/8 ; `CLES_DELEGUER` du crochet ne
      l'admet pas -> **toute delegation de Sophia est refusee en l'etat**. Decider
      s'il est admis (a `false` seulement ?) ; l'absence de `subagent_type` reste un
      refus (le moteur lancerait `general-purpose`) ;
    - **(b) `StructuredOutput` pour le Lecteur** : M5 mesure que `--json-schema` en
      `-p` exige l'outil `StructuredOutput`, sinon le schema est ignore en silence
      (`subtype: success`, texte libre). Aujourd'hui il est dans le
      `disallowedTools` rendu du Lecteur, et `politique.decider` ne permet que
      `Agent` et `Read` au crochet. A faire : l'autoriser a l'agent et au crochet,
      traiter l'absence de `structured_output` comme un echec, `tool_input` de
      `StructuredOutput` au journal en empreinte seulement ;
    - **(c) `<config>/skills/` vs `EXTENSIONS_INTERDITES`** (deduit de M2, a
      confirmer en lancant le lanceur) : le moteur cree `<config>/skills/`
      (synchro claude.ai) des qu'une session tourne avec la synchro active, et le
      laisse non vide (`.trash/`) apres `syncClaudeAiSkills: false` -> un
      lancement serait refuse (`extensions interdites`). Les mesures du
      2026-11-09 l'ont retire ; toute session hors lanceur le recreera ;
    - **(d) borne 1 Mio du crochet vs `PostToolUse` en base64** (deduit de M6) :
      l'entree `PostToolUse` d'un `Read` porte l'image ou le PDF entier en
      base64 ; au-dela de ~750 Kio de document (depot accepte 10 Mio),
      `TAILLE_MAX_ENTREE` est depassee et la ligne de journal manque, sans
      signal. A mesurer avec un gros fichier, puis decider ;
    - **(e) mesure a programmer avant le branchement** : reglages invalides en
      `-p` « silently ignored » (lu dans `claude --help` 2.1.319, non mesure) — un
      `.claude/settings.json` rejete ferait disparaitre `deny` et crochets sans
      erreur ; mesurer avec un reglage volontairement invalide. Aussi : sortie
      hors schema en `-p` (retry, `is_error`, `subtype`) non mesuree.
  - **V0-2c Connexion longue duree et alertes** (a faire) : `claude setup-token`
    (jeton de longue duree pour abonnement ; existence verifiee dans
    `claude --help` 2.1.319, duree non verifiee) ; le lanceur lira le jeton dans
    un fichier 0600 du config dir et le transmettra (il retire aujourd'hui
    `CLAUDE_CODE_OAUTH_TOKEN` par liste blanche) ; alertes par hook `StopFailure`
    sur `authentication_failed` et `rate_limit` ; fenetre `dir_fd` du lanceur.
    Pas de script qui rejoue la connexion interactive.
- **V0-1, deploiement et mesures (personne)** : ETAT au 2026-11-09, VM prete,
  code deploye (gestes root §3.1 a §3.4 faits le 2026-11-09) ; lanceur lance une fois en interactif le 2026-11-09 (demarre, journal 0 ligne ; commande dans `docs/EXPLOITATION.md` §2.5) ;
  mesures M1, M2, M3, M5, M6-lecture faites le 2026-11-09 en `-p` (registre
  `/home/aschnt/projets/registres/sophia-mesures-vm.md`, portees dans
  `docs/DOMAINE.md`) ; restent M4 et M6-piece jointe, avec la personne (M4 n'attend plus la confiance). **Fait** (constate sur la machine) : VM `sophia` sur le NAS
  TrueNAS 25.04 (PowerEdge R340) — Debian 13, 2 vCPU en mode CPU hote (Claude
  Code exige SSE4.2), 4 Go, zvol `tank/vms/sophia` 32 Go, demarrage automatique,
  virtio sur `eno1`, MAC fixee `00:a0:98:53:61:1f`, DHCP 192.168.0.149, rien
  d'expose sur Internet. Comptes : `aschnt` (admin, cle SSH, sudo sans mot de
  passe, seul autorise en SSH ; mot de passe et root desactives) ; `sophia`
  (sans sudo, sans SSH, home 0700). `/srv/sophia` (root, 0755), `/srv/sophia/run`
  et `/srv/sophia/config` (sophia, 0700). Mises a jour automatiques. Claude Code
  2.1.319 et uv 0.13.7 sous `sophia`. **Deploye le 2026-11-09** (constate) : uv 0.13.7
  pour root (`/usr/local/bin/uv`, archive verifiee par son .sha256) ; wheel
  `sophia-0.1.0` (main@dee3276) dans `/opt/sophia/venv`, Python 3.14.10 sous
  `/opt/sophia/python`, tout root:root sans g+w/o+w ; managed-settings en place ;
  `/srv/sophia/journal` + `journal.jsonl` vide (`+a`, ext4). Details :
  `docs/EXPLOITATION.md` §3. **Reste ouvert** :
  - mise a jour du paquet a refaire a chaque lot fusionne (procedure §3.1, aucune
    automatisation) : la VM porte main@dee3276 ;
  - etat de `/srv/sophia/run` apres lancement : `.claude/`, `boite_entree/`,
    `.sophia-verrou` crees par le lanceur ; journal 0 ligne (aucun outil appele) ;
  - §3.6 FUSE (a decider) : pas de `fusermount3` ni de paquet fuse/fuse3 (seul
    `libfuse3-4`), mais `/dev/fuse` 0666 et `kernel.unprivileged_userns_clone` = 1 ;
  - §3.8 confiance du dossier (decision 2026-11-09 : a + c) : (a) FAIT le
    2026-11-09 (`hasTrustDialogAccepted` = true constate pour `/srv/sophia/run`) ;
    **(c) chantier de code** reste : voir l'entree « Confiance du dossier » ci-dessous ;
  - **dette d'ergonomie du lanceur** (premier lancement reel, 2026-11-09 ; quatre
    obstacles avant qu'il marche) : (1) `--journal` attend le **repertoire**
    (`repertoire_journal`), pas le fichier, et le message « pas un repertoire reel »
    ne dit pas ce qui est attendu ; (2) le `settings.json` cree par le `/login`
    (`{"theme":"dark"}`) fait refuser « reglages differents du profil » : mis de cote
    en `/srv/sophia/config/settings.json.avant-lanceur` (a supprimer quand la personne
    le voudra), le lanceur recree le sien ; (3) sous `sudo -u sophia -H`, le `PATH`
    (secure_path) n'a pas `/home/sophia/.local/bin` -> « claude introuvable dans le
    PATH » ; `-i` le resout : a decider, chemin absolu du moteur ou `-i` documente ;
    (4) aucune commande de lancement n'etait documentee (maintenant : §2.5) ;
  - **a verifier / decider (constate au demarrage, 2026-11-09)** : moteur 2.1.319,
    abonnement Claude Pro, modele par defaut **Opus 5.5** (le lanceur ne fixe aucun
    modele, verifie dans `lanceur.py` : quota consomme plus vite, choix a decider) ;
    trois avertissements « Deny rule Tmux / REPL / WebBrowser matches no tool » :
    la liste `deny` rendue (`rendu_claude_code.py`) nomme trois outils que 2.1.319
    ne connait pas (sans effet nuisible, mais bruit, noms peut-etre faux ; a verifier
    contre le moteur, a rattacher a M11 / reglages) ;
  - second compte Anthropic, si la personne le veut : `/login` interactif dans
    un config dir dedie (le `/login` est fait pour `/srv/sophia/config`,
    constate le 2026-11-09 : `.credentials.json` 0600 du 2026-11-08, avec
    `.claude.json`, `sessions/`, `settings.json`). A savoir : le moteur
    **renouvelle `.credentials.json` a l'usage** (mesure le 2026-11-09, expiration
    portee au 2026-12-08) ; ne jamais le restaurer depuis une copie ;
  - **mesures avec la personne** (telephone ; protocoles dans le registre de
    mesures) : M4 (`agent: sophia` sous `--remote-control`, dans un repertoire de test) et M6-piece jointe depuis le telephone (ou atterrit
    le fichier, passe-t-il par `Read`, peut-il atteindre `boite_entree` sans
    `sophia-deposer`). M1, M2, M3, M5, M6-lecture : faites (2026-11-09) ;
    restes non mesures : `CLAUDE.local.md`, `AGENTS.md`, `omitClaudeMd`, session
    interactive, `tools` partiellement errone ;
  - reservation DHCP de 192.168.0.149 sur le routeur ou Pi-hole, par la
    personne, sinon l'adresse peut changer ;
  - Tailscale dans la VM pour l'acces hors reseau local (invariant tailnet) : a
    decider.
- **V0-1, relecture par la personne** des enums du Lecteur (categories, devises,
  statuts d'invitation, anomalies, langues), inventes faute de source.
- **V0-1, option du lanceur pour `--remote-control`** : `sophia` ne transmet aucun
  argument a `claude`. Requise avant V0-8.
- **V0-1, variables de proxy** (`HTTPS_PROXY` & co, `NODE_EXTRA_CA_CERTS`,
  `SSL_CERT_FILE`) hors liste blanche du lanceur : a revoir si la machine retenue
  en utilise.
- **Action personne hors depot** : activer les usage credits plafonnes sur le
  compte principal (second compte en secours manuel, voir `docs/DOMAINE.md`).

## A faire

### v0 — lots (`docs/cadrage.md` §7)

Ordre : V0-1, puis V0-2, puis V0-3 / V0-6 / V0-7 / V0-8 dans l'ordre voulu ;
V0-4 apres V0-3 ; V0-5 apres V0-4 ; V0-9 une fois V0-1 a V0-8 livres. V0-10,
V0-11, V0-12 se suivent et ne conditionnent pas V0-9 : l'usage quotidien peut
commencer sur Remote Control. V0-1 est livre (fusionne dans `main`, commit 1bec1c8) ; V0-2a est livre (PR #1, 0468f8a) ; V0-2b1 est livre (PR #2, 2d4b80b) ; V0-2b2a est livre (PR #3, 35e70dd) ; V0-2b2b et V0-2c restent a faire (voir « En cours »), avec les restes de V0-1.

- **Ecrivain/decideur separe sous un autre compte Unix** (non decide dans sa
  forme) : prealable a **tout outil qui execute du code** (Bash, scripts). Raison :
  la frontiere du 2026-11-09 exclut le code arbitraire sous le compte `sophia`
  (journal substituable, FUSE, ptrace ; `docs/EXPLOITATION.md` §1).
- **Gestes root du deploiement** : §3.1 a §3.4 FAITS le 2026-11-09 ; §3.7 `ptrace_scope` = 1 FAIT
  le 2026-11-09 (decision de la personne ; le 2 ecarte) ; restent : retrait de FUSE
  au compte `sophia` (§3.6, a decider, personne) et confiance du dossier (§3.8 :
  (a) fait le 2026-11-09, (c) chantier de code).
  Commandes : `docs/EXPLOITATION.md` §3. Code de V0-2a livre (PR #1) : aucun prealable de code.
- **Ecarts de deploiement notes a V0-2a** (a mesurer sur la VM) : Python >= 3.14
  sous `/opt/sophia/python` (Debian 13 fournit 3.13.5, confirme ; 3.14.10 pose par uv le 2026-11-09) ; `ptrace_scope=1` n'empeche pas le moteur parent de tracer le
  crochet (§3.7) ; dette de test : le banc root `+a` reel
  (`test_sous_ajout_seul_reel_le_fichier_ne_se_remplace_ni_ne_se_tronque`) saute
  sans root, a executer sur la VM.
- **Restriction du Lecteur au seul document traite** (V0-2b1, cadrage §4) :
  demande un etat Agent->Read que le crochet ne porte pas aujourd'hui.
- **Retention de la boite d'entree** : aucune, rien ne la vide
  (`docs/EXPLOITATION.md` §4 y renvoie). Politique a decider.
- **Parametre `pages` de `Read` pour les PDF > 10 pages** : refuses aujourd'hui
  (decision de la personne, 2026-11-09) ; ouverture a decider.
- **Mesures VM du depot** (V0-2b1, `docs/EXPLOITATION.md` §5, ligne « depot »,
  a ajouter aux M7-M11) : `O_TMPFILE` sur le FS de `/srv/sophia/run` (sinon
  `sophia-deposer` refuse, `EOPNOTSUPP`) ; duree du hachage de 10 Mio sous
  l'echeance de 2 s du crochet (~8 ms en memoire sur le poste seulement).
- **A valider par la personne (V0-2b1)** : ajouter `src/sophia/depot.py` et
  `src/sophia/document.py` aux `zones_de_risque` du manifeste (signal
  entree-tierce ; C1 de la passe 1 trouve hors zone). Non fait.
- **A confirmer par la personne (V0-2b1)**, defauts retenus par l'orchestrateur :
  nom d'origine du document non conserve ; reverification de l'empreinte au
  crochet.
- **Residus non corriges de `sophia-deposer`** (C3, passe 3 close sans 4e passe) :
  SIGINT deja recu a l'instant du masque dans `point_d_entree` (fenetre de
  quelques octets de bytecode, banc deterministe impossible) ; nom ecrit sur un
  fd 1 rouvert par un `open` (aucun tel descripteur aujourd'hui).
- **Mesures M7 a M11 sur la VM** : faites le 2026-11-09 en `-p` — M7 partielle
  (principal sans `agent_id`, crochets sans confiance), M11 (contredit
  l'ensemble ferme : voir V0-2b2b (a)), lecture des reglages geres
  (`disableSideloadFlags`). Restent : M7 en interactif, M8, M9, M10,
  `allowManagedModsOnly`, effet de `claude --version` sur le config dir et sa
  duree, `O_RDWR|O_APPEND` sous `chattr +a`. Liste : `docs/EXPLOITATION.md` §5.
- **Canal de validation humaine** : a choisir en V0-8 (invite moteur, canal a
  nous, elicitation MCP ; mesure M10). Jusque-la, toute action a valider est
  refusee (`CanalAbsent`).
- **Confiance du dossier (chantier §3.8 c, decide le 2026-11-09, non commence)** :
  le lanceur verifie en lecture seule `projects["<repertoire d'execution>"].hasTrustDialogAccepted`
  dans le `.claude.json` du config dir et refuse de demarrer sinon, en nommant le
  geste (a) (la personne accepte le dialogue une fois, par ssh). Lot de l'atelier,
  a cadrer (rattachable a V0-2b2b ; le cadrage dira s'il s'applique aussi au
  lancement `-p` du Lecteur, ou les crochets tournent sans confiance : M7).
- **Plugins du config dir** (non decide) : controle de `<config>/plugins/` par le lanceur
  (commentaire « attend la mesure M2 » de `lanceur.verifier_config_dir`). M2
  (2026-11-09) a mesure : sans les reglages du lanceur, une session charge le
  connecteur claude.ai, 13 skills claude.ai et 5 plugins integres ;
  `disableClaudeAiConnectors: true` retire le connecteur, `syncClaudeAiSkills:
  false` les skills (parades deja rendues) ; **les 5 plugins integres restent**
  (`cc-plugin-agents-md`, `-sec-default`, `-telemetry`, `-privacy`,
  `-plugin-authoring`), aucun reglage rendu ne les retire. `plugins/` contient la
  place de marche officielle auto-installee, `store/`, `synced/`, aucun plugin
  installe. A decider : controler `plugins/`, et que faire des integres. Lie a
  V0-2b2b (c).
- **Rotation du journal** : non implementee (`verifier_chaine` part toujours du
  `prec` initial) ; conception : premiere ligne du nouveau fichier chainee au
  precedent, rotation par root. Procedure provisoire : `docs/EXPLOITATION.md` §3.5.
- **Mise a jour automatique du moteur** (a decider) : le moteur est installe sous
  le compte `sophia`, le lanceur ne la maitrise pas ; les cles lues dans 2.1.319
  sont a revoir a chaque version.
- **V0-3 Memoire par resumes** : resumes de conversations avec les reponses de
  Sophia, stockage sur le NAS, opinions de l'utilisateur en affirmations non
  verifiees, separees de ses valeurs et de son style. Aucune extraction de faits.
- **V0-4 Contradicteur et desaccords** : premiere reponse sans l'avis de
  l'utilisateur, un seul passage critique, avis reformule a la troisieme
  personne, position modifiee seulement sur argument nouveau, journal des
  desaccords.
- **V0-5 Jeu anti-complaisance** : 30 a 60 questions-tests, rejouables avec et
  sans memoire. Condition de sortie de la v0.
- **V0-6 Agenda CalDAV** : serveur MCP audite et version figee (candidat
  `ni-c/caldav-mcp`), lecture puis ecriture sous validation. Invitations lues par le Lecteur.
  Regle V0-1 : le MCP agenda n'expose aucun texte tiers a l'Operateur, sinon
  trois capacites. Regle stricte du Lecteur et referentiel valides par la
  personne, a revoir ici.
- **V0-7 Depenses en lecture seule** : Enable Banking vers Firefly III par le
  Data Importer (installation sur le NAS, cote utilisateur), puis MCP Firefly
  audite, fige et borne a la lecture. Banque : BNP Paribas Fortis (authentification itsme ou lecteur de
  carte). Libelles lus par le Lecteur. Duree de consentement a verifier.
  Regle V0-1 : meme regle pour le Comptable et les libelles (via le Lecteur) ;
  regle stricte du Lecteur a revoir ici.
- **V0-8 Acces mobile transitoire** : Remote Control depuis l'app Claude sur
  Android. Verifier sur le telephone ce que ce canal permet (photos, voix) et
  que la validation humaine de V0-2 y aboutit. Machine choisie : la VM `sophia`
  du NAS (voir V0-1, deploiement), qui reste allumee.
  A verifier sur le telephone : le passage d'un compte Anthropic a l'autre.
- **V0-9 Mise en service** : usage quotidien pendant 2 semaines et jeu V0-5 en
  place. Condition de passage a la v1.
- **V0-10 Voie moteur de la PWA** : etablir, sur les pages officielles
  d'Anthropic, comment joindre le moteur sans surcout : canal Claude Code
  personnalise (apercu, drapeau de developpement, comptage de l'usage non
  verifie) ou Agent SDK sur le budget programmatique inclus a l'abonnement
  (dates et montants contradictoires selon les sources). Une cle API est exclue
  tant qu'il n'y a pas de budget. Prealable a V0-11.
- **V0-11 Backend et PWA, texte et fichiers** : backend Sophia derriere
  l'adaptateur moteur, PWA servie par `tailscale serve`, navigation et
  recherche dans les reponses, envoi de photos et de documents via le Lecteur,
  validation humaine par bouton. Notifications Android : Web Push passe par les
  serveurs de Google, contenu chiffre ; a confronter a l'invariant tailnet, ou a
  remplacer par une voie interne. Depend de V0-2 et V0-10.
- **V0-12 Voix** : dictee et lecture a voix haute dans la PWA, faster-whisper
  sur le PC a GPU et Piper, qualite en francais a mesurer. Depend de V0-11.

### Autres

- Atelier : construire une porte de mutation (aucune dans `.claude/project.json` ;
  les bancs de V0-2a et de V0-2b1 ne sont pas verifies par mutation, hors retraits
  manuels de correctif par T6 et par le testeur de V0-2b1). Les `zones_de_risque` sont
  portees par V0-2a (neuf modules, validees par la personne le 2026-11-08),
  fusionnees dans `main` (PR #1).

## Bloque

- Taches planifiees : bloquees tant que les conditions d'Anthropic sur l'usage
  automatise de Claude Code sur abonnement ne sont pas verifiees
  (`docs/cadrage.md` §9).
