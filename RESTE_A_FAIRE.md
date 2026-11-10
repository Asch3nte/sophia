# Reste a faire — sophia

> Mis a jour le 2026-11-10
>
> Etat present : V0-2b2b SL1, SL2a, SL2b, SL2c, SL3 et SL4a1 fusionnes (PR #4 a
> PR #9, dernier merge 58ba3f7). SL4a2 (confiance du dossier) fait sur la branche
> `v0-2b2b-sl4a2`, NON commite et NON fusionne. Restent SL4b, SL5 et V0-2c.
> Gestes root de SL4a1 (§3.9) et migration D14 faits sur la VM le 2026-11-10.
> Moteur de la VM : 2.1.321 (mis a jour seul le 2026-11-10, depuis 2.1.319).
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
    (PR #2, 2d4b80b) ; V0-2b2a **livre** (PR #3, 35e70dd) ; V0-2b2b SL1 **livre** (PR #4, 9f81ec8), SL2a **livre** (PR #5, 3fecf2d), SL2b **livre** (PR #6, 372d065), SL2c **livre** (PR #7, 708c2d8), SL3 **livre** (PR #8, f53ac33), SL4a1 **livre** (PR #9, 58ba3f7) ; restent SL4a2, SL4b, SL5 et V0-2c.
  - **V0-2b2b Branchement du Lecteur au moteur** — decoupe en six sous-lots
    (avis expert-domaine, registre `/home/aschnt/projets/registres/sophia-v0-2b2b.md`),
    conduits un par session. Ordre : SL1, SL2, SL3, SL4a1, SL4a2, SL4b, SL5. claude-security
    reserve a SL4b. Niveau predit du lot 2, budget 3 passes par sous-lot.
    - **Delegation de Sophia, etat present (SL1 livre, PR #4, 9f81ec8)** : la
      delegation est permise vers comptable, operateur, contradicteur seuls
      (`run_in_background` admis a `false` seul). Entre SL1 et SL4b aucun document
      n'est lisible : voulu.
      - **verification humaine apres fusion** : delegation reelle sophia -> comptable
        avec `run_in_background` a `false` = ligne `permis` au journal (non faite ;
        faisable, SL1 etant fusionne). Elle confirmera aussi que le refus de
        `ListAgents` au `deny` du profil sophia ne gene pas `Agent(...)` (lu dans le
        binaire 2.1.319 : ListAgents = ListPeers ; non mesure) ;
      - **residus SL1 (livre)** : SF3 mode `permission_mode` non hachable -> `erreur_interne`,
        refus ferme, anterieur au lot, non corrige (ferme) ; `ulimit -s` <= 64 Kio :
        l'interpreteur meurt avant `main`, code de sortie hors 0/2 (effet cote moteur
        non mesure) ; profondeur legitime d'un vrai `tool_input` non mesuree
        (< 8 niveaux suppose), borne 64 non verifiee contre le moteur reel ; marge de
        l'echeance de 2 s avec 1 Mio de `{}` non mesuree sur la VM ; `_jeu_par_defaut`
        (heuristique de banc) non mute ; main avec definitions cassees en auto non
        couvert ;
      - **observation outillage** : `delta == complet (3069)` sur ce lot, le delta
        s'escalade en complet ; verifier `tests.unites` du manifeste (fichier non
        rattache ?) ; `atelier-tests.py delta -- crochet` prend le filtre pour un
        chemin. De nouveau le cas sur SL2a : delta = complet = 3161.
    - **SL2 Session du Lecteur : profil et reconnaissance** — decoupe en **SL2a** et
      **SL2b** (decision personne 2026-11-09). Contrat : registre
      `/home/aschnt/projets/registres/sophia-v0-2b2b.md`, « Contrat SL2 », points 2, 3, 5.
      - **SL2b (fusionnee, PR #6, 372d065, archivee)** : restes ouverts, sortis du lot :
        - **P1 (C3 latent, anterieur)** : un sous-agent d'`agent_type` « principal »
          (`agent_id` present) s'ecrit au journal comme le fil principal
          (`"appelant":"principal"`, lignes Post et Permission). Non atteint
          aujourd'hui (Pre refuse). Correctif : hacher un `agent_type` egal a
          `APPELANT_PRINCIPAL`, ou interdire ce nom a `verifier_definitions`. A trancher.
        - **P2** : `empreinte_entree` de `StructuredOutput` = sha256 sans sel ; une
          sortie sans texte se retrouve depuis le journal (49 930 essais, 0,28 s).
          Sans gain aujourd'hui (journal 0600, compte sophia). Correctif possible :
          HMAC a cle hors journal ; a trancher par la personne.
        - **P3** : M7 non mesure sous `agent: lecteur` (`agent_type` du fil principal) ;
          une valeur autre ne donne que des refus.
        - `traiter` sans `principal` leve `TypeError` hors du `try` (appel Python
          seulement, `main` protege) ; `_journaliser_erreur` avale toute exception
          (au mieux), couvert par les bancs tant qu'ils restent.
        - flaky `test_f1` : voir « Autres ».
        - **a faire savoir a la personne** : apres la premiere ligne v2, un retour
          arriere du code arrete tout (`journal_indisponible`) et impose un journal
          neuf ; consigne dans `docs/EXPLOITATION.md` §2.4.
        (fusionnee, PR #6). Le rendu SL2a le donne deja au Lecteur
        (`outils_de`, derive de `contrat_sortie`) ; son usage avec `--json-schema`
        reste a mesurer avant SL4b. **Reste pour SL4** : preuve de crochet (SL4b).
        L'absence de `structured_output` = echec est fait en SL3 (livre, PR #8,
        f53ac33).
    - **Restes de SL4a1 (livre, PR #9, 58ba3f7), hors frontiere** : consignes dans
      `docs/EXPLOITATION.md` §1 — alias par montage d'un descendant, empilement, casse
      sans nom existant, overlay/FUSE ; ancetres au-dela du parent ; `chdir` par chemin
      d'`executer` (fermable par `fchdir`) ; ACL non lues ; parent du config dir sans
      garde ; `OSError` brute d'`ecrire_profil`/`prendre_verrou`.
    - **SL4a2 Confiance du dossier (§3.8 c), session interactive seule** : FAIT SUR
      LA BRANCHE `v0-2b2b-sl4a2`, non commite, non fusionne (rien a archiver).
      Livre : `verifier_confiance_dossier` appelee par `preparer_lancement` en 2
      passes (apres `_verifier_chemins`, puis sous verrou apres
      `verifier_version_moteur`) ; heritage des ancetres (D13) ; refus
      « installation incomplete » renvoyant aux gestes root §3 (D15) ; geste (a) =
      `claude` a la main (D11). Restes : voir « Confiance du dossier » dans « A faire ».
    - **SL4b Lancement `-p` et declenchement au depot** (claude-security ici) :
      sous-processus a arguments fixes, env en liste blanche + `ENVIRONNEMENT_IMPOSE`,
      duree bornee, stdout borne ; `ranger_sortie` + ecriture ; declenchement (decision
      D7) ; **interdire un journal qui capture les variables locales** ; attraper
      `EnveloppeRejetee` et `SortieRejetee` **nommement** (ni l'une ni l'autre n'est
      une `ValueError`) ; **preuve de crochet** (sortie acceptee seulement si le journal porte, pour
      le `session_id`, les `permis` `PreToolUse` Read et StructuredOutput ; neutralise
      (e)) ; (d) ; option de restriction du Lecteur au document. **Mesures VM avant** :
      mesure demandee par l'expert : `-p --agent lecteur --json-schema` avec `tools: Read`
      puis `Read, StructuredOutput` ; (e) reglage invalide en `-p` ; **sessions simultanees sur un meme config dir**
      (nouvelle, ajout de l'expert : conditionne D7) ; duree reelle `-p` sur
      txt/pdf/png ; `O_TMPFILE` sur `/srv/sophia/lecteur` (la boite y vit depuis SL4a1).
      **Prealables de code issus de SL4a1** : `ecrire_profil_lecteur` est un prealable
      obligatoire du lancement du Lecteur (`.claude` absent de rl n'est jamais refuse
      par le lanceur) ; le journal unique est ecrit par deux sessions (chainage `prec`,
      C3 suppose) ; config dir partage ; ouvrir le magasin par fd, pas par chemin.
      **Restes de SL3 (livre) rattaches ici** :
      - invisibles hors D10, toujours admis : `Zs` varies, U+2800, U+303F,
        U+13441-13442, U+16FE4, U+1D159 (consignes dans `docs/EXPLOITATION.md`) ;
      - rejets de sortie entiere restants : cle IBAN fausse, communication fausse,
        date impossible, fin < debut (le modele ne sait pas calculer mod 97) ;
      - devise presente hors enum {EUR, USD, GBP, CHF} sans representation juste
        (consigne au prompt : `autre` + bloc null) : a mesurer a la VM avant SL4b ;
      - cote moteur, non reproductible ici : drapeau ECMA `v` et motif `[+-]` de
        HORODATAGE (erreur de syntaxe sous `v`), `maxLength` compte en UTF-16 (schema
        plus strict sur les astraux), mots-cles non admis par la sortie structuree ;
      - **mesure VM avant SL4b** : `-p --agent lecteur --json-schema <schema derive>`,
        a observer (contrat 7.2) : schema accepte ou refuse par le moteur,
        `structured_output` present, sortie hors schema (retry, `is_error`, `subtype`),
        `type` de l'enveloppe, taille de l'enveloppe (`ENVELOPPE_MAX` 1 Mio, parametre).
      - **(d) borne 1 Mio du crochet vs `PostToolUse` en base64** (deduit de M6) :
        l'entree `PostToolUse` d'un `Read` porte l'image ou le PDF entier en base64 ;
        au-dela de ~750 Kio de document (depot accepte 10 Mio), `TAILLE_MAX_ENTREE`
        est depassee et la ligne de journal manque, sans signal. A mesurer avec un gros
        fichier, puis decider.
      - **(e) mesure avant le branchement** : reglages invalides en `-p` « silently
        ignored » (lu dans `claude --help` 2.1.319, non mesure) — un
        `.claude/settings.json` rejete ferait disparaitre `deny` et crochets sans
        erreur. Aussi : sortie hors schema en `-p` (retry, `is_error`, `subtype`) non
        mesuree.
    - **SL5 Lecture des sorties par Sophia** : decision D6 puis garde ; banc FIFO de
      `lire` (CR6, testeur seul). Mesures avant : M7 interactif, M4. Contrainte : `Read`
      => `CONTENU_NON_FIABLE` (`CAPACITES_PAR_OUTIL`) -> la regle de deux refuse ; la
      capacite « lecture de sorties typees » n'est pas cadree, ce n'est pas a
      l'implementeur de l'inventer.
    - **Decisions de la personne** : D1 (`run_in_background` = `false` seul), D3
      (`_sortie_contrainte` retiree), D4 (refus du mode auto, liste fermee plus tard)
      **prises le 2026-11-09**, portees par SL1. **D5** (emplacement du Lecteur :
      execution separee, profil propre) **prise le 2026-11-09**, portee par SL2a/SL4a1.
      **D8** (attribution du principal au journal, en SL2b) **prise le 2026-11-09**.
      **D9** (referentiels jamais donnes au Lecteur ; `emetteur_id` et
      `organisateur_id` valent `null` seuls) et **D10** (liste etendue des
      invisibles refuses, faux rejets emoji + FE0F assumes) **prises le 2026-11-09**,
      portees par SL3 (livre, PR #8, f53ac33). Signe des montants : negatif = debit (decision
      du 2026-11-09, `docs/DOMAINE.md`). SL3 en un seul lot (decision). **D2** (confiance du dossier exigee pour la
      session interactive seule, le `-p` du Lecteur n'en depend pas) **prise le
      2026-11-10**, portee par SL4a2. **D11** (geste (a) = `claude` lance a la main,
      par ssh, une fois ; a simplifier plus tard en 1 clic dans l'app), **D12**
      (config dir neuf : refus avant toute ecriture, la doc §3.8 le dit
      honnetement), **D13** (confiance heritee d'un ancetre acceptee comme le
      moteur 2.1.321, booleen strict ; [Lu], non mesure) et **D15** (le refus
      renvoie aux gestes root §3 au lieu de calculer des commandes) **prises le
      2026-11-10**, portees par SL4a2 (fait sur la branche, non fusionne). A prendre : **D6** lecture des sorties par
      Sophia (avant SL5 ; non tranche) ; **D7** declenchement (avant SL4b ; depend de la
      mesure des sessions simultanees).
    - **Hors 2b2b** (mesures ou decisions separees) : F1, faux rejets a mesurer sur
      vrais exports (IBAN coupe par saut de ligne, communication sans `+++`, CSV/CODA),
      apres SL4b ; fin `23:59:59` et fin exclusive iCalendar d'une journee entiere, a
      mesurer apres SL4b ; grammaire `IDENTIFIANT_COMPTE` `[a-z0-9_]{1,64}` choisie sans
      source, a confirmer quand `comptes` aura une source ; raffinement « IBAN inconnu
      pour emetteur connu » (lien emetteur->IBAN absent du domaine) ; plugins integres
      du config dir (decision separee, voir « Plugins du config dir ») ; survivants de
      mutation de SL3 sans contrat : `null` dans un enum, ordre de `required`,
      `not sortie`.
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
  2.1.321 (mis a jour seul depuis 2.1.319 le 2026-11-10) et uv 0.13.7 sous `sophia`. **Deploye le 2026-11-09** (constate) : uv 0.13.7
  pour root (`/usr/local/bin/uv`, archive verifiee par son .sha256) ; wheel
  `sophia-0.1.0` (main@dee3276) dans `/opt/sophia/venv`, Python 3.14.10 sous
  `/opt/sophia/python`, tout root:root sans g+w/o+w ; managed-settings en place ;
  `/srv/sophia/journal` + `journal.jsonl` vide (`+a`, ext4). Details :
  `docs/EXPLOITATION.md` §3. **Reste ouvert** :
  - mise a jour du paquet a refaire a chaque lot fusionne (procedure §3.1, aucune
    automatisation) : la VM porte main@58ba3f7 (SL4a1) depuis le 2026-11-10 (roue
    sha256 a9bfb66a...3acda, `--reinstall --no-deps`, managed-settings identiques,
    §3.1). Premier lancement reel du code SL4a1 **FAIT le 2026-11-10** (constat sur
    capture de la personne, commande de `docs/EXPLOITATION.md` §2.5 a six arguments) :
    le moteur demarre en session interactive (2.1.321, Opus 5.5, Claude Pro, `@sophia`,
    `/srv/sophia/run`, mode « don't ask on »), aucun refus du lanceur ; reste non
    mesure : ce que fait le code SL4a1 en session (outils, journal).
    Gestes root de SL4a1 **FAITS le 2026-11-10** (`/srv/sophia/lecteur`, `magasin`,
    `sorties` en sophia:sophia 0700 ; migration D14 : `run/boite_entree` etait vide,
    retiree par `rmdir`) ; la commande de lancement prend six arguments
    (`docs/EXPLOITATION.md` §2.5, §3.9) ;
  - etat de `/srv/sophia/run` (constate le 2026-11-10 apres migration D14) : `.claude`
    et `.sophia-verrou` seuls ; journal 0 ligne (aucun outil appele) ;
  - etat de `/srv/sophia/lecteur` (constate le 2026-11-10 apres la verification sans
    moteur ; lancement reel fait le 2026-11-10 ensuite, voir « Lancement sur la VM », EXPLOITATION §2.5) : `boite_entree/` (0700), `.claude/` et `.sophia-verrou` (sophia, 0600),
    crees par le lanceur ;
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
  - **a verifier / decider (constate au demarrage, 2026-11-09)** : moteur 2.1.319 au demarrage (2.1.321 depuis le 2026-11-10),
    abonnement Claude Pro, modele par defaut **Opus 5.5** (le lanceur ne fixe aucun
    modele, verifie dans `lanceur.py` : quota consomme plus vite, choix a decider) ;
    trois avertissements « Deny rule Tmux / REPL / WebBrowser matches no tool » :
    la liste `deny` rendue (`rendu_claude_code.py`) nomme trois outils que 2.1.319
    ne connait pas (sans effet nuisible, mais bruit, noms peut-etre faux ; a verifier
    contre le moteur, a rattacher a M11 / reglages) .
    **Constate au lancement du 2026-11-10 (2.1.321)** : l'avertissement affiche est
    « Deny rule StructuredOutput matches no tool · check for typos » plus « 1 more
    notice hidden » (non lu) ; les avertissements Tmux / REPL / WebBrowser n'apparaissent
    pas sur la capture (peut-etre masques : ne pas conclure qu'ils ont disparu).
    **A faire** : retrouver d'ou vient la regle deny `StructuredOutput` (liste rendue par
    `rendu_claude_code.py`, managed-settings de la VM, ou autre source) et decider si
    elle doit rester ; lire la notice cachee ;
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
commencer sur Remote Control. V0-1 est livre (fusionne dans `main`, commit 1bec1c8) ; V0-2a est livre (PR #1, 0468f8a) ; V0-2b1 est livre (PR #2, 2d4b80b) ; V0-2b2a est livre (PR #3, 35e70dd) ; V0-2b2b (SL1 livre, PR #4, 9f81ec8 ; SL2a livre, PR #5, 3fecf2d ; SL2b et SL2c livres, PR #6 et PR #7 ; SL3 livre, PR #8, f53ac33 ; SL4a1 livre, PR #9, 58ba3f7 ; SL4a2, SL4b et SL5 restants) et V0-2c restent a faire (voir « En cours »), avec les restes de V0-1.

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
  l'ensemble ferme : D1 prise, traitee par SL1, fusionne : PR #4), lecture des reglages geres
  (`disableSideloadFlags`). Restent : M7 en interactif, M8, M9, M10,
  `allowManagedModsOnly`, effet de `claude --version` sur le config dir et sa
  duree, `O_RDWR|O_APPEND` sous `chattr +a`. Liste : `docs/EXPLOITATION.md` §5.
- **Canal de validation humaine** : a choisir en V0-8 (invite moteur, canal a
  nous, elicitation MCP ; mesure M10). Jusque-la, toute action a valider est
  refusee (`CanalAbsent`).
- **Confiance du dossier (chantier §3.8 c ; SL4a2)** : FAIT SUR LA BRANCHE
  `v0-2b2b-sl4a2`, non commite, non fusionne. Le lanceur lit en lecture seule
  `.claude.json` du config dir (`verifier_confiance_dossier`, `preparer_lancement`,
  2 passes, D2 : interactif seul) ; accepte la confiance du repertoire ou d'un
  ancetre (D13) ; refuse « installation incomplete » (D15) ou nomme le geste (a)
  (D11). Restes ouverts du lot :
  - **Simplifier le geste (a) en 1 clic sur l'app** : a faire apres l'app (D11).
  - **HA8, C3 preexistant, hors SL4a2** : `_exiger_vrai_repertoire` et `_present`
    comptent EACCES comme present ; un parent de run/config non traversable donne
    « pas un repertoire reel » ou « marqueur interdit » au lieu de la vraie cause.
    Correctif : distinguer l'`OSError` de `lstat` (« illisible : <chemin> ») ;
    §3.4 : « root, traversable par le compte, sans ecriture tierce ».
  - **Mesures VM non faites** : forme `sudo -u sophia -i env -C … claude` ; premisse
    « pas de crochets avant confiance en interactif » (M7 reste) ; cle `projects`
    via lien symbolique.
  - **Contrainte D13** : le moteur exige la cle exacte (sans heritage) pour
    `allow`/`additionalDirectories` du projet, hooks/MCP de frontmatter d'agent et
    `.mcp.json` ; a revoir si le profil en ajoute (aucun aujourd'hui).
  - **Au deploiement d'une autre installation** : `sudo install -d -o sophia -g
    sophia -m 0700 /srv/sophia/run /srv/sophia/config` est dans l'en-tete §3 de
    `docs/EXPLOITATION.md` (rien a faire sur la VM actuelle, deja en place).
  - **Pour SL4b** : le profil du Lecteur n'est ecrit que par `preparer_lancement`,
    donc bloque tant que la confiance de Sophia manque.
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
  V0-2b2b SL4a1, point (c).
- **Rotation du journal** : non implementee (`verifier_chaine` part toujours du
  `prec` initial) ; conception : premiere ligne du nouveau fichier chainee au
  precedent, rotation par root. Procedure provisoire : `docs/EXPLOITATION.md` §3.5.
- **Mise a jour automatique du moteur** (a decider) : le moteur est installe sous
  le compte `sophia`, le lanceur ne la maitrise pas ; les cles lues dans 2.1.319
  sont a revoir a chaque version. **Reste ouvert (2026-11-10)** : les constats « lus »
  ou « mesures » dans 2.1.319 (emplacement des cles managed, `disableSideloadFlags`,
  crochets en `-p`, `onFailure`, etc.) ne sont **pas revalides sur 2.1.321** ; et
  decider de figer ou non la version du moteur sur la VM. **Constate le 2026-11-10** : le moteur s'est mis a
  jour seul, 2.1.319 -> 2.1.321 (« Update installed »), pendant la mesure (c), donc
  sous le lanceur : la mise a jour est active et les cles lues dans 2.1.319 ne sont
  plus garanties.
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

- **Banc instable** (mis a jour le 2026-11-10) : `tests/test_crochet_claude_code.py::test_f1_la_ligne_est_celle_d_une_entree_invalide_ordinaire`,
  parametres `[dontAsk]` et `[auto]`, assertion en fin de fonction (vers la ligne 2810).
  Cause constatee : il compare une ligne de journal dont le champ `t` (horodatage a la
  seconde) differe d'une seconde (15:33:45 vs 15:33:44) quand le passage chevauche un
  changement de seconde. Anterieur a SL4a2 (fichier non touche par le lot) ; vu deux fois
  pendant la session SL4a2, sous charge ; deja rouge 1 fois sur 3 sur `[auto]` (testeur SL2b).
  A corriger par le testeur : temps fige ou comparaison hors `t`.

## Bloque

- Taches planifiees : bloquees tant que les conditions d'Anthropic sur l'usage
  automatise de Claude Code sur abonnement ne sont pas verifiees
  (`docs/cadrage.md` §9).
