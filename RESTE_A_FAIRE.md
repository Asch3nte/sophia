# Reste a faire — sophia

> Mis a jour le 2026-12-29. **Etat present** : main@201720c (PR #103, M-b1, fusionnee) ; **la VM porte cd92d95**
> (M-b1, deploye le 2026-12-28). **M-b2a (PR #105, brouillon, f5a2dc4) et M-b2b (branche `lot-mb2b-effacement`) codes,
> NON fusionnes, NON deployes ; a deployer ENSEMBLE**, apres les mesures V4. **Ensuite M-c.**
> **File des lots** (cadrage `docs/scoping/free-action.md`, valide par la personne le 2026-12-27) : M-b, M-c, puis L1+L2
> (deployes ensemble), L3, L4, U2 (gematria), E1, I-1d, W. **En parallele** : P1.
> **Rien de ce cadrage n'est en service** : web, fichiers et scripts restent fermes a Sophia jusqu'a L1 et L2, le « oui » jusqu'a L3.
> **Lot I-1 (lecture seule de l'infra, A0) EN COURS** : I-1a (PR #92), I-1b1 (PR #94), I-1b2 (PR #95) et I-1c (PR #96) fusionnes ;
> **prochain sous-lot d'I-1 : I-1d, apres E1** ; I-1d..I-1g a faire ; registre `sophia-i1`.
> **Passe 2 des mesures VM faite le 2026-11-23** (agent seul, 0 appel au modele ; registre `sophia-v0-3`, « Mesures VM post-deploiement, passe 2 »).
> **Decisions du 2026-11-23** : P3 (`ECHEANCE_S` 2 s gardee) et M-S1 (doc corrigee) closes. **Restant a la personne** : geste root §3.15 sur la VM
> (drop-in `Defaults>sophia pam_service=sudo-i`, ferme C2 ; voir « Autres ») et mesures VM (voir « Lot « mesures VM post-deploiement » »).
> V0-3 reste EN COURS (mesures et restes). Ouverts inchanges : §3.10 quarantaine non faite (`sophia-deposer` refusera
> `repertoire` avant), jeton §3.11, FUSE §3.6, nettoyages divers ; chantier « Outil de rotation root du journal » (rotation
> du journal INTERDITE d'ici la) ; miroir F2 (`DISABLE_AUTOUPDATER` dans managed) : a la personne ; banc instable `test_arrets_du_terminal` (voir « Autres »).
>
> Convention : ce fichier ne porte **que l'ouvert**. Une entree terminee,
> **validee et fusionnee** part dans `RESTE_A_FAIRE.archive.md`, par ajout en
> fin de fichier (`cat >>`), rayee `~~texte~~ ✅ **fait** (AAAA-MM-JJ)` — et
> sort d'ici dans le meme geste. L'archive ne se relit pas par defaut.
> Une entree ne doit jamais decrire un etat faux. Verifier dans le code
> avant d'ecrire ici — ce fichier peut etre perime.

## En cours

- [ ] **Memoire automatique** — EN COURS (reste M-b, puis M-c) ; **avant L1**. Cadrage
  `docs/scoping/automatic-memory.md`, valide le 2026-12-27 ; il **remplace la decision Q2** (resume par commande
  explicite) ; registre `/home/aschnt/projets/registres/sophia-memoire-auto.md`.
  - **M-b** souvenir remplacable, masquage, mode confidentiel, oubli de la transcription : EN COURS.
    - Vu sur la VM le 2026-12-28 : ligne `ouverture` sur le vrai journal `+a` ; verrou du journal tenu par le seul moteur
      (2.1.322) pendant la session, libre apres ; V5 : 1 souvenir, 11 textes, 0 masquage ; seconde Sophia refusee, mais par
      le verrou du repertoire d'execution.
    - **Non fait sur la VM** (M-b1, fusionne) : heritage du verrou par un Bash de Sophia, `--sans-memoire`, telephone,
      masquage d'un vrai numero, refus propre au verrou du journal.
    - Residus acceptes de M-b1 : EXPLOITATION §2.2 (session sans aucune ligne sous `--sans-memoire`) et §3.14
      (masquage, message futur, meme milliseconde, 32 dates).
    - **M-b2a** (demandes reconnues, crochet `UserPromptSubmit`, mode confidentiel, familles de copies,
      `Familles.effacable`, code 5 de `sophia-resumer`) : code, commite (f5a2dc4), PR #105 en brouillon. **NON fusionne,
      NON deploye.** Passes hostiles closes (3/3).
    - **M-b2b** (effacement reel a l'ouverture, `menage.py` ; `sophia-oublier --config --execution` ; EXPLOITATION §2.5,
      §2.7, §3.13), empile sur b2a : code et teste par fichiers nommes. **NON fusionne, NON deploye.** Passes hostiles
      closes (3/3, dernier constat C3), retouche finale sans 4e passe : W2 et W3 faits, W1 non retenu. Ni `delta` ni
      suite complete au dernier rapport de test.
    - **A deployer ensemble** : l'annonce « effacee a la prochaine ouverture » n'est vraie qu'avec b2b.
    - **A mesurer sur la VM avant le deploiement (V4)** :
      - photo envoyee du telephone avec l'oubli (piece jointe, `uploads/`) ;
      - conversation avec outils, images et collages longs : ou sont le texte et l'identifiant ; noms reels de
        `file-history`, `uploads`, `image-cache`, `dev-mods`, `tasks`, `debug` ;
      - emplacement reel de `claude-<uid>` (le menage ne regarde que `/tmp`) ;
      - duree d'une ouverture avec oubli, sans oubli, cout d'une demande et du crochet memoire ;
      - profil reel de Sophia (fin de session apres un oubli, forme de `/exit`) ;
      - `/resume`, ouverture et telephone normaux apres un effacement ; aucun fichier recree apres effacement ;
      - fichier d'une copie juste apres `/branch` ; premier message d'une conversation ; `derived-from` existe-t-il sur le
        2.1.322.
    - Residus acceptes, a connaitre (EXPLOITATION §2.7) : extrait garde par une autre conversation ; identifiant sans
      texte ; copies, sauvegardes, Anthropic ; horloge reculee avec annulation manquee ; toute annulation posterieure
      bloque, et une annulation recopiee peut bloquer un oubli legitime, meme a journal complet quand elle a ete tapee pendant une
      reponse (redire debloque ; la condition W1 prevue pour l'eviter a ete jugee insuffisante et n'est pas dans le code) ; ligne illisible de
      `history.jsonl` ; annulation que seuls `superseded-*`, `orphaned-*` ou `history.jsonl` porteraient, ou dans une
      ligne indecodable de plus de 8 Mio que le journal a manquee ; date d'annulation illisible ou future
      (`sophia-oublier`) ; moteur ou programme lance a la main pendant le menage ; verrou tenu plus de 10 s par nous
      (machine suspendue) ; lecture de plus de 10 s : jamais efface ; beaucoup de collages avec un historique de plus de
      150 Mio : peut rester inacheve (extrapole) ; au-dela d'environ 1 Gio de transcriptions, aucun souvenir injecte des
      qu'une demande est au journal (extrapole) ; sous-repertoire en lecture seule : inacheve pour toujours (a revoir en
      L2).
    - Residus acceptes de M-b2a : retour en arriere apres l'oubli puis depart sans rien taper ; copie disparue ; deux
      copies de part et d'autre d'une compaction, originale disparue ; demande manquee par le journal ; un fichier de
      session illisible rend l'annonce reduite et empeche tout effacement ; messages en file avec deux copies ouvertes ;
      deux annulations dans la meme seconde ; demande envoyee pendant une ouverture sans memoire ; « annule la
      suppression » sans aucune annonce.
    - Dettes de test : perte d'une ligne d'`history.jsonl` par un ecrivain sans verrou non figee ; collage garde par une
      ligne illisible sans l'identifiant ; processus tue entre le menage et `exec` ; refus redit une fois de trop si la
      ligne `ouverture` ne s'ecrit pas ; copies avec journal troue hors tirage aleatoire ; panne pendant la commande avec
      annulation en file ; reprise du verrou par un vrai moteur et `sophia-oublier --config` par son vrai processus
      jamais joues ; autre compte et autre disque (root requis) ; duree reelle sur la VM ; echeance du crochet memoire sur
      de gros volumes.
    - Non fait : `.remplacement.tmp` de la memoire (laisse par un arret brutal d'un remplacement) n'est pas traite par le
      menage.
  - **M-c** resumes automatiques par un timer de la VM, seuils, plafond, alertes : a faire.
  - **M-d** « retiens ca » : a faire.
  - **M-e** conversations de plus de 100 000 caracteres : a faire.
  - **Retour arriere** : une fois une ligne `debut_reprise` ecrite au journal, l'ancien code refuse le journal.
- [ ] **Restes de M-a pour les sous-lots suivants** (registre `sophia-memoire-auto`) :
  - M-b : revoir la coupe d'un long texte de Sophia (seul le debut est garde).
  - M-c : conditions d'usage automatise de l'abonnement (Q8) a verifier ; jeton d'un an a poser par la personne ; jeu V0-5 a
    trancher ; ne pas reprendre le critere « une ligne `debut_memoire` » seul.
  - M-e : revoir `TOURS_MAX` (2000, la regle des 10 minutes multiplie les tours) et la borne des 100 000 caracteres.
  - Journal lu en entier a chaque ouverture : vers 35 000 lignes (estime hors VM), l'echeance de 2 s supprime l'extrait
    (l'echec est dit).
- [ ] **Mesures VM de M-a** (restantes) : `/clear` puis `/exit` sans rien dire ; `/resume` (`session_id`, `source`) ;
  `/branch` : mesure le 2026-12-28 (lignes recopiees avec leurs `uuid`, `source` `fork` ; registre `sophia-memoire-auto`) ; delegations paralleles et `leafUuid` hors chaine ; `/clear`
  depuis le telephone.

- **V0-3 Memoire par resumes** — EN COURS, decoupe en six sous-lots a..f (une PR chacun ;
  registre `/home/aschnt/projets/registres/sophia-v0-3.md`). Resumes de conversations avec
  les reponses de Sophia, stockage sur le NAS, opinions de l'utilisateur en affirmations non
  verifiees, separees de ses valeurs et de son style. Aucune extraction de faits.
  - **Decisions de la personne (2026-11-15)**, details au registre « Decisions de la personne » :
    Q1 resume relu = texte tiers, admis apres validation de forme typee ; seuls les tours
    user/assistant sont resumes. Q2 commande explicite `sophia-resumer`, agent isole `-p` sans
    outil, `--no-session-persistence`, notre code ecrit apres validation. Q4 `/srv/sophia/memoire`
    sur le disque VM, sophia:sophia 0700. Q5 N derniers resumes en SessionStart (et compact),
    objet dedie de 4096 o, interrupteur `--sans-memoire`. Q6 JSON canonique par conversation
    {date, resume, positions_sophia[], affirmations_utilisateur[]}, rendu « le AAAA-MM-JJ,
    l'utilisateur a affirme que ... (non verifie) ». Q7a valeurs et style hors paquet
    (`/srv/sophia/valeurs_et_style.md`). Q7b commande `sophia-oublier <id>`, oubli journalise
    sans contenu. E1 : accents permis a l'ecriture ; `_citer` en `ensure_ascii=False` (le canal
    SessionStart echappe deja en ASCII). E2 : cout d'echappement R7 accepte.
  - **V0-3d** resumeur + `sophia-resumer`, decoupe en d1 / d2a / d2b (b, c, d1, d2a et d2b fusionnes, **deployes** le 2026-11-20, main@6f1b210). **V0-3e**
    reinjection, **decoupee en e1 (fusionne, PR #62, deploye) / e2 (fusionne, PR #64, deploye)** (voir « Restes ouverts de V0-3e »). **V0-3f** : f1 (valeurs/style hors paquet) et f2 (`sophia-oublier`)
    fusionnes.
    - **V0-3d2a** (oubli anticipe) : PR #56 (638a955, 2026-11-17) integree a main, **deploye** (2026-11-20) ; entree
      archivee. L'attente du verrou memoire (10 s) a ete mesuree sur la VM le 2026-11-18 : ~0,5 s
      avec une fenetre de 4 Mio (voir d2b). Rotation du journal INTERDITE : voir le chantier « Outil de
      rotation root du journal » (section A faire), inchange.
    - **V0-3d2b** (commande `sophia-resumer`) : PR #58 (2e874d4, 2026-11-18) integree a main, **deploye** (2026-11-20) ;
      entree archivee. **Le code ne s'importait pas sur le Python de la VM : correctif F_SEAL
      fusionne (PR #60, 48f3827) et deploye le 2026-11-20 (main@6f1b210).** Reste ouvert :
      - **(a) Mesures VM restantes** — **PASSE 1 FAITE le 2026-11-21** (registre sophia-v0-3, « Mesures VM V0-3d2b (a),
        passe 1 ») : faux serveur local, 0 appel au modele pour A2, A3, A4a. **Reste ouvert** :
        - **A2** (depot git a marqueur, `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS`) : MESURE le 2026-11-21, conforme
          (marqueur absent avec la variable, present sans). Faux serveur, 0 appel.
        - **A4a** (`CLAUDE_CODE_DISABLE_CLAUDE_MDS`, config temporaire) : MESURE le 2026-11-21, conforme.
          **A4b** (`/etc/claude-code/CLAUDE.md`) reste un geste de la personne, prevu pendant P-1.
        - **A3** (`ultracode`) : non discriminant par faux serveur (le declencheur n'est vu dans aucun cas, meme sans
          la variable). **Decision de la personne (2026-11-21)** : pas de repli avec le vrai modele ; residu inscrit,
          la variable reste posee par precaution.
        - (A1 : echec du 2026-11-21 00:31 sous 6f1b210, REFAIT et MESURE conforme le 2026-11-21 sous 3729e3f : rc 0, souvenir 1 744 o,
          relance rc 3 sans appel au modele ; lot « Resume trop long », fusionne PR #74.)
      - **(b) Nettoyage par la personne** des deux repertoires vides (0775) de d1 sous
        `/srv/sophia/config/projects/` (origine etablie : mesures VM de d1 sans
        `CLAUDE_CODE_DISABLE_AUTO_MEMORY` ; `sophia-resumer` n'en cree pas) :
        `sudo -u sophia rmdir /srv/sophia/config/projects/-tmp-tmp-2m7GQTf50N-cwd/memory
        /srv/sophia/config/projects/-tmp-tmp-2m7GQTf50N-cwd
        /srv/sophia/config/projects/-tmp-mesL12-EJzE1J-cwd/memory
        /srv/sophia/config/projects/-tmp-mesL12-EJzE1J-cwd`.
        Restent aussi sur la VM (constat 2026-11-21) : `mesure-sl5b fin`, `/tmp/sophia-0.1.0-py3-none-any.whl` et
        `/tmp/valeurs_et_style.exemple.md`.
      - **(c) Dette de testabilite** : `main` de `resumer.py` sans point d'injection (bancs par
        remplacement de noms importes dans `sophia.resumer`, dont `datetime` et `os`).
      - Recreation/report du journal et restauration ZFS : decisions P1/P2, renvoyees au chantier
        « Outil de rotation root du journal » (section A faire). Reparation d'un journal altere et
        ENOSPC du journal : voir ce meme chantier.
    - **Decisions de la personne (2026-11-16/17)**, registre « V0-3d resumeur + sophia-resumer » :
      modele `claude-haiku-5-5` ; borne d'entree 100 000 caracteres de l'entree citee, refus
      au-dela ; garde par drapeaux/env du moteur (`--tools StructuredOutput`,
      `--strict-mcp-config`, `CLAUDE_CODE_DISABLE_FILE_MENTIONS/CLAUDE_MDS/GIT_INSTRUCTIONS/WORKFLOWS=1`,
      cwd vide dedie + regle des ancetres) ; journal = liste d'oubli + oubli anticipe (d2a) ;
      recos de l'expert retenues (session explicite, rattachement par index de tour, refus en
      stderr + code, pas de fenetre, verrou memoire en d2a, oubli definitif, session reprise = residu).
  - **Restes de V0-3c** (V0-3c fusionne, PR #51, main@40255f6 ; deploye le 2026-11-20) :
    - **Constat a verifier (mesure VM V0-3e2, 2026-11-20), V0-3c/V0-3d ; inscrit au lot « mesures VM post-deploiement »** : sous Remote Control, les tours de la personne venus du telephone ont
      `promptSource=queued`, `origin.kind=human`, `turnOrigin=human`. Realite dans `src/sophia/transcription_claude_code.py` : `SOURCES_HUMAINES`
      = {`typed`, `queued`} accepte ces lignes `user` ; seule la piece jointe `queued_command` (`_controler_piece_jointe`) est refusee (`FORME`)
      sans `origin.kind` non humain. Non mesure : si une session pilotee depuis le telephone ecrit aussi des pieces jointes `queued_command`
      (auquel cas `sophia-resumer` la refuserait entiere). A mesurer sur la transcription de la session 5d6ca613 (comptes de types de lignes seuls).
    - **(personne + agent de releve)** echantillon complementaire sur la VM : Remote Control
      (entrypoint, turnOrigin/promptSource/origin.kind), rewind, image collee, sous-agents,
      compaction auto et multiple, reponse AskUserQuestion, taille max ligne/fichier. Les
      plafonds (TAILLE 64 Mio, LIGNE 8 Mio, LIGNES 250 000, TOURS 2000, TOUR 100 000 car.,
      TOTAL 400 000 car., 64 types/versions) sont SUPPOSES, a recaler.
    - **Refus fermes** (decision personne 2026-11-16), a lever par lots ulterieurs une fois la
      forme mesuree : ramification/rewind (branche active seule), image collee, reponse
      AskUserQuestion (entree propre), depassement des bornes de texte (decision : pas de fenetre).
    - **Mesure corpus local** (moteur 2.1.325, comptes seuls) : ~45 % des transcriptions
      refusees (FORME_INCONNUE surtout) ; sessions avec commande `!`, suggestion acceptee ou
      message tape pendant le travail (queued_command) refusees entieres. Les refus de
      `sophia-resumer` (d2b, ecrit) sortent en stderr + code seulement : **aucun refus n'est
      journalise** (decision de l'expert : refus en stderr + code) ; a rouvrir si on veut les voir.
    - **Pour V0-3d2b** : `sophia-resumer` doit tourner sous le compte sophia (ouverture :
      proprietaire == euid, mode 0600) ; (conversion UTC -> date Bruxelles : traitee par d1,
      fusionne) ; un tour de Sophia peut paraphraser un tool_result (residu accepte, couvert
      par l'isolement du resumeur + revalidation `souvenirs.py`).
    - **Residus declares** : vidage des cadres de traceback au mieux (signal/MemoryError pendant
      le vidage) ; tool_result AskUserQuestion sans son tool_use non detecte ; queue-operation
      enqueue non traite ; ligne `<synthetic>` controlee sur message/content seulement ; aucune
      passe de mutation ; claude-security non lance sur V0-3c (choix de l'orchestrateur, deux
      passes adverses faites).
  - **Restes de V0-3f2** (fusionne, PR #46, dfb32a3 ; deploye le 2026-11-20) :
    - **O1** : la liste d'oubli (journal) et l'oubli anticipe sont fusionnes en V0-3d2a (PR #56,
      deploye) ; la consultation par le resumeur date de d2b (PR #58, deploye ; le residu de
      resurrection par un resumeur ancien ne vaut plus depuis le deploiement du 2026-11-20).
    - **(personne, geste)** effacement reel : snapshots du NAS a purger (`docs/EXPLOITATION.md`
      §3.13) ; l'oubli du code ne retire pas les copies de snapshot.
    - Residus declares : lien pose entre `stat` et `unlink` non signale ; avertissement emis
      meme si le journal echoue ensuite ; attribut `a`, i/a de copie, LSM -> `non_retire` apres
      la ligne ; un `relire_souvenirs` deja ouvert peut rendre la copie apres code 0 ;
      `ecrire_souvenir` concurrent apres la derniere relecture non detecte.
    - Non prouve : copie d'un autre proprietaire, vrais SIGTERM/SIGHUP, stdout reellement ferme,
      priorite des refus combines ; aucune passe de mutation.
  - **Restes de V0-3f1** (fusionne, PR #44, bdda8d0 ; deploye le 2026-11-20) :
    - **(personne, geste)** poser `/srv/sophia/valeurs_et_style.md` (`docs/EXPLOITATION.md`
      §3.12) et ajouter `--valeurs-et-style` a la ligne de lancement sur la VM AVANT
      deploiement : le lanceur refuse de demarrer sans.
    - A mesurer : vim/nano (edition en place, swap/verrou dans `/srv/sophia` non inscriptible) ;
      ne pas lancer pendant l'edition (fichier tronque = vide).
    - Residus declares : F4 (`preparer_lancement` ne revalide pas), F9 (espaces insecables
      seuls = vide), G4 (bancs main sous geteuid decale : cablage seul), ancetres au-dessus du
      parent et ACL non examines, copie rendue `run/.claude/agents/sophia.md` modifiable entre
      lancements, autres agents sous sophia peuvent lire le fichier.
  - **Restes ouverts de V0-3** :
    - **V0-3a, echantillons complementaires** (sous-agents, compaction auto, images, autres
      versions du moteur) : non vus. `mesure-sl5b fin` (supprime les transcriptions) est de
      nouveau possible, a la personne, le releve J+1 etant clos.
    - **V0-3d2b** (fusionne, PR #58, 2e874d4 ; deploye le 2026-11-20) : `sophia-resumer` appelle `ecrire_souvenir` et
      n'arme aucune alarme (SIGALRM) : la fenetre post-link reste a revoir si une alarme est
      ajoutee ; course PRESENT entre deux dates resolue en doublon : deux resumes simultanes de la
      meme session sont documentes (EXPLOITATION §3.14, Limites connues), a mesurer en vrais
      processus sur la VM (non mesure).
    - **V0-3e1** (fusionne, PR #62, c8483e0 ; **deploye** le 2026-11-20 ; les hooks portent `--memoire`) : residus declares (EXPLOITATION, bloc `--memoire`) : N1 (echeance 2 s contre
      verrou du journal, deux hooks concurrents : silence possible), N3 (errno perdu, `memoire_panne` unique), K4
      (perte marginale d'un souvenir de cout echappe dans (3851, ~3854]), `Souvenir` fabrique par
      `object.__new__` non revalide par `ecrire_souvenir` (C3, non atteint par `src`).
    - **Restes ouverts de V0-3e** (V0-3e2 fusionne, PR #64, 3742a22 ; **deploye** le 2026-11-20 avec main@6f1b210 ; `valeurs_et_style.md` pose en gabarit ; les hooks portent `--memoire`) :
      - Residu « compact » (EXPLOITATION) : le resume de compaction peut PARAPHRASER l'injection precedente (observe) ; poids reel avec de vrais souvenirs non mesure (memoire vide lors des mesures).
      - Ordre des deux hooks `SessionStart` non stable, separation par ligne vide : ACCEPTES (decision de la personne, 2026-11-19), rien a faire.
      - **Q-F non** (decision de la personne) : la relecture ne filtre pas par `sessions_oubliees` ; a rouvrir avec l'outil de rotation du journal.
      - Residus documentes en EXPLOITATION §2.5 et §1 : frontiere UTF-8, fenetre `getcwd` -> `execve`, recouvrement de montage apres `fchdir` par root seul, refus de locales plus stricts que necessaire (`LC_ALL=UTF-8`, noms sans `.jeu`).
      - Constat `queued_command` sous Remote Control : a verifier, voir « Restes de V0-3c ».
      - Inscrits dans « Autres », livres par le lot « Restes de V0-3e2 » (FUSIONNE, PR #90, 854b1a2) : frontiere UTF-8/locale pour Lecteur et resumeur, messages citant un chemin, mode 0500, fixture de locale (archives).
    - **Q-C `RESUME_MAX`** : la question des bornes est TRANCHEE (decision de la personne, 2026-11-21 ; lot « Resume trop
      long », FUSIONNE, PR #74, a06734f : resumeur 800 / 5x150, validation inchangee 2000 / 12x300). Reste ouvert : le nombre
      de souvenirs injectes par session, et la mesure de 3 a 5 vrais souvenirs (1 fait, 2026-11-21 : recit 782/800, pres de la borne du resumeur). **Geste de la personne** : garder ou oublier ce premier souvenir reel (`2026-11-20_3984a642-...json`, `sophia-oublier`, EXPLOITATION §3.13).
    - `st_nlink` apres `rmdir` sur le FS de la VM : mesure le 2026-11-23 (ext4 : 0, conforme) ; errno de `O_TMPFILE` et `link` : voir « A faire », F2.
    - Grammaire du `session_id` source a confirmer sur la VM.

- **Lot « mesures VM post-deploiement »** — EN COURS (decision de la personne, 2026-11-20). **Etat** : la VM porte
  `lot-mb1-memoire`@cd92d95 depuis le 2026-12-28 (voir l'en-tete). **Passe 2 faite le 2026-11-23** (agent seul,
  0 appel au modele, 161 requetes toutes locales ; registre `sophia-v0-3`, « Mesures VM post-deploiement, passe 2 ») :
  conformes ou mesurees P3 (decision prise : 2 s gardee), fd 1 sous Bun, crochet tue/expire, M8, M9 en `-p`, version, `+a`,
  `AGENTS.md`/`CLAUDE.local.md`, V8, `st_nlink`, D2 (comptes releves), B5 `PushNotification` (absent des outils de la requete
  `-p`) ; ecarts : cgroup sans `-i` (C2), M-S1 en `-p` (C5), errno `O_TMPFILE` (F2) : voir « A faire ». Q-D : mesure le
  2026-11-20, OUI. **Reste a la personne** (hors portee de l'agent) :
  - `queued_command` sous Remote Control (voir « Restes de V0-3c »), mode « auto » recu par `PreToolUse` (B4),
    `PushNotification` hors crochets, M10, M-J2 (Remote Control / telephone).
  - Q-C `RESUME_MAX` : bornes tranchees (PR #74) ; 1 vrai souvenir mesure (2026-11-21, recit 782/800) ; reste 2 a 4 vrais
    souvenirs.
  - A4b (`/etc/claude-code/CLAUDE.md`, A2 et A4a mesures conformes, A3 non discriminant ; detail sous V0-3d2b).
  - M9 interactif (invite) ; M-J1 avec le vrai jeton et M-J3 (forme du vrai jeton, apres §3.11) ; M-J1 faux jeton conforme.

- **V0-2 : deploiement et mesures** — code entierement dans main (PR #1 a #40) ; **DEPLOYE le 2026-11-20 (main@6f1b210)** :
  SL4b2b..f (PR #20, #22, #23, #25, #26, #28), SL5a (PR #30), SL5b1 (PR #32), SL5b2 (PR #34), V0-2c c1 (PR #37), c2 (PR #38),
  c3 (PR #40). Restent les gestes et les mesures. Garde-fous, gestes root et maintenance : `docs/EXPLOITATION.md`.
  Ouvert (audit exterieur du 2026-11-18, ce qui suit le detaille) : gestes root §3.10
  (avant le 1er vidage), §3.11 (jeton, facultatif), SL4b2f (`sophia-deposer` vide la boite) ; mesures M-J1 (vrai jeton)
  et M-J3 restant a la personne (cgroup, V8, D2, M-S1 en `-p`, `st_nlink` mesures le 2026-11-23, passe 2 ; ecarts dans « A faire ») ; claude-security non lance sur c1, c2, c3 ; mutation de
  c3 ; acceptation des residus EXPLOITATION §1 ; dette (`_publier` duplique `magasin._lier_sortie`, SF3,
  `re._cache`, outillage delta/mutant-ponctuel) ; restes V0-2a dans « A faire » ; V0-2b2b : verification
  humaine de delegation, residus SL1, observation outillage, P1 SL2b.
  - **V0-2b2b Branchement du Lecteur au moteur** — decoupe en six sous-lots
    (avis expert-domaine, registre `/home/aschnt/projets/registres/sophia-v0-2b2b.md`),
    conduits un par session. Ordre : SL1, SL2, SL3, SL4a1, SL4a2, SL4b1a, SL4b1b, SL4b2, SL5. claude-security
    fait sur SL4b1b (2026-11-12), fait sur SL4b2 entier (2026-11-13, a240370..921d6ba, 0 finding, verified), fait sur SL5 entier (2026-11-14 ; SL5a+b1 : 2f3e937..66d3466 ; SL5b2 : 66ab585..002154b ; 0 finding, verified). Niveau predit du lot 2, budget 3 passes par sous-lot.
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
        l'echeance de 2 s avec 1 Mio de `{}` non mesuree (V8, 2026-11-23 : `Read` de 1 a 13,3 Mio au crochet 0,10 s au plus) ; `_jeu_par_defaut`
        (heuristique de banc) non mute ; main avec definitions cassees en auto non
        couvert ;
      - **observation outillage** : `delta == complet (3069)` sur ce lot, le delta
        s'escalade en complet ; verifier `tests.unites` du manifeste (fichier non
        rattache ?) ; `atelier-tests.py delta -- crochet` prend le filtre pour un
        chemin. De nouveau le cas sur SL2a : delta = complet = 3161. Meme defaut pour
        `mutant-ponctuel.py ... -- <filtre>` (filtre pris pour un chemin), constate sur V0-2c2.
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
        - `traiter` sans `principal` leve `TypeError` hors du `try` (appel Python
          seulement, `main` protege) ; `_journaliser_erreur` avale toute exception
          (au mieux), couvert par les bancs tant qu'ils restent.
        - **a faire savoir a la personne** : apres la premiere ligne v2, un retour
          arriere du code arrete tout (`journal_indisponible`) et impose un journal
          neuf ; consigne dans `docs/EXPLOITATION.md` §2.4.
        (fusionnee, PR #6). Le rendu SL2a le donne deja au Lecteur
        (`outils_de`, derive de `contrat_sortie`) ; son usage avec `--json-schema`
        a ete mesure le 2026-11-10 (S1, accepte par le moteur). **Reste pour SL4** : preuve de crochet (SL4b1b2).
        L'absence de `structured_output` = echec est fait en SL3 (livre, PR #8,
        f53ac33).
    - **Restes de SL4a1 (livre, PR #9, 58ba3f7), hors frontiere** : consignes dans
      `docs/EXPLOITATION.md` §1 — alias par montage d'un descendant, empilement, casse
      sans nom existant, overlay/FUSE ; ancetres au-dela du parent ; `chdir` par chemin
      d'`executer` (reduit par V0-2c3, PR #40) ; ACL non lues ; parent du config dir sans
      garde ; `OSError` brute d'`ecrire_profil`/`prendre_verrou`.
    - **SL4b1b Lancement `-p` du Lecteur** — decoupe le 2026-11-10 en SL4b1b1 et
      SL4b1b2 (trop gros pour une relecture). Decide le 2026-11-10 : D7, D7bis, D16 a D20,
      voir « Decisions de la personne » ; mesures faites, registre de mesures
      `/home/aschnt/projets/registres/sophia-mesures-vm.md`, « Mesures avant SL4b » et
      « Mesures complementaires SL4b et geste D20 ». claude-security fait le 2026-11-12 (0 finding) ;
      SL4b1b livre en entier (b1, b2a, b2b1, b2b2) ; restent les residuels ci-dessous :
      - **SL4b1b2 Accepter la sortie** — decoupe **decide par la personne le 2026-11-11**
        (SL4b1b1 fusionne) :
        - **Restes ouverts de SL4b1b2a** (lot fusionne : PR #13, cfe4069 ; preuve de crochet
          pure livree, `verifier_preuve_crochet`, `exiger_preuve_crochet`, `chemin_document`,
          `journal.Repere`/`reperer`/`relire_depuis`, codes `PREUVE_*`, `docs/EXPLOITATION.md` §2.6) :
          - `verifier_preuve_crochet` est appelee par `accepter_sortie` (SL4b1b2b2, fusionne : PR #16, 61fab9b) ; l'appelant d'`accepter_sortie` reste a ecrire (SL4b2).
          - **A la personne** : ordre `Read` avant `StructuredOutput` non exige ; `Read` d'un
            autre document de la meme session : refuse par SL4b2a (fusionne, PR #18, a0b042d ; effectif sur la VM ; le rejet de la
            sortie apres tentative reste B1, SL4b2b, decidee le 2026-11-12) ;
            `offset`/`limit` non toleres
            (journal v3 sinon) ; **lie au gros document texte de SL4b1b2b2 (voir « A la personne /
            a trancher dans 2b »)**.
          - **Pour SL4b1b2b2** : ne jamais journaliser la trace (le `__traceback__` de la cause
            retient la fenetre). **Pour SL4b2** : classer les causes multiples de `PREUVE_JOURNAL`.
          - Residuels acceptes : permis != execution (D17 d) ; permis + refus correctif non
            ecrit = permis compte ; `PermissionRequest` refuse au meme id (non mesure) ;
            `ConfigChange` etc. ignores ; signal debloque sur un autre fil d'un appelant
            multi-fils ; equite du verrou non mesuree sur la VM (fsync NAS) ; EMFILE sur
            F_DUPFD non teste ; borne de 2 s non testable via `verifier_preuve_crochet`
            (pas d'horloge injectee).
        - **SL4b1b2b** — decoupe par la personne le 2026-11-11 en b1 (publication neutre)
          puis b2 (enchainement) ; mesure VM n°1 faite le 2026-11-11 (3/3 preuve OK) :
          - **Residuels de SL4b1b2b2, rattaches a SL4b2 sauf mention** :
            - `comptes` mal forme classe `SORTIE` (decide le 2026-11-12, B11 : `AUCUN_COMPTE`) ;
            - classement des `OSError` (`PREUVE_JOURNAL`, `SORTIES` sans errno) ;
            - divergence `ILLISIBLE`/`NON_CONFORME` entre `lancer_lecteur` et `accepter_sortie` ;
            - `RecursionError` pres de la limite classee en defaut de donnee ;
            - hygiene, ecart « cadre stdlib sous sophia » (valide par la personne, B11) et import
              du prive `depot._etat_conforme` (C6) : repris dans « Residuels de SL4b2d ».
          - **Residuels de b1** : reportes dans « Residuels de SL4b2d » (le pre-filtre `sortie_presente` sous le verrou rl est livre par SL4b2d).
        - **A la personne / a trancher dans 2b** : gros document texte : la preuve passe sur un
          `Read` exact permis mais echoue (`echec_outil`), le contenu etant lu par `Read`
          offset/limit ; si le modele saute la tentative exacte, refus `preuve_lecture` (non
          observe, 1 essai) ; seuil de la limite `Read` non mesure. Se rattache au point
          « `offset`/`limit` non toleres » de SL4b1b2a (D17 d, residuel atteint en fonctionnement normal) ;
        - **decision stderr (2026-11-11)** : stderr est garde et transporte
          (`ResultatMoteur.stderr`, `stderr_tronque`), non classe, non journalise, hors
          quarantaine dans SL4b1b2 ; son classement en codes est reporte a SL4b2, apres
          echantillons VM (voir SL4b2) ;
        - **mutants a rejouer** par la passe de mutation sur le code de SL4b1b1 : survivants
          N4 (controle SIGCHLD place apres le profil, fd du dossier managed non compte,
          etc.) et mutant `reste = 0` de `_vider` (banc U1) ;
        - **preuve de crochet** (D20) : pour le `session_id` de l'enveloppe et `agent_type`
          lecteur, `PreToolUse` Read permis sur le document attendu ET `PreToolUse`
          StructuredOutput permis ; `PostToolUse` ecarte ; sortie refusee sinon (un
          settings projet invalide fait perdre crochets et `deny` propres au projet sans
          erreur : mesure S3, confirmee apres le geste D20) ;
        - `lire_enveloppe` + validation (b2) ; attraper `EnveloppeRejetee` et `SortieRejetee`
          **nommement** (`SortieRejetee` EST une `ValueError`, `sortie_lecteur.py` ;
          `EnveloppeRejetee` est une `Exception`, `sortie_claude_code.py` : les attraper
          avant tout `except ValueError`) ; **ne jamais
          journaliser l'enveloppe** (`permission_denials` porte la sortie en clair) et
          **interdire un journal qui capture les variables locales** ;
        - `ranger_sortie` + **publication** : la forme de `depot.py` (`O_TMPFILE` puis
          `os.link` par `/proc/self/fd/N` avec `dst_dir_fd` et `follow_symlinks=True`) est
          **mesuree et fonctionne sur la VM** (2026-11-10) ; reprendre cette forme, pas de
          ctypes/`linkat` ; ouvrir le magasin par fd, pas par chemin ; b1 ne cree ni
          magasin ni sorties ;
        - **mesures VM** (liste du §8 de l'expert, aucune faite) : id complet
          `claude-haiku-5-5` (seul l'alias `haiku` est mesure) ; `file_path` du
          `PreToolUse` Read avec chemin absolu (recopie exacte du chemin du prompt par le
          modele) ; arret du groupe sur vrai moteur (queue du journal apres arret pendant
          un crochet) ; `--max-turns 6` sous managed 6365e908 ; Lecteur pendant une session
          interactive ; autres fichiers lus sous `/etc/claude-code` ;
        - restes de SL3 rattaches ici : invisibles hors D10, toujours admis (`Zs`
          varies, U+2800, U+303F, U+13441-13442, U+16FE4, U+1D159 ; consignes dans
          `docs/EXPLOITATION.md`) ; rejets de sortie entiere restants (cle IBAN fausse,
          communication fausse, date impossible, fin < debut : le modele ne sait pas calculer
          mod 97) ; devise hors enum {EUR, USD, GBP, CHF} : mesuree le 2026-11-10 (S7, JPY,
          un seul echantillon haiku : `autre` + bloc null, conforme) ; cote moteur, non
          reproductible ici : drapeau ECMA `v` et motif `[+-]` de HORODATAGE, `maxLength`
          compte en UTF-16, mots-cles non admis par la sortie structuree (le schema derive
          est accepte par le moteur : S1) ;
        - **restes non mesures** (a ne pas perdre) : gros `PreToolUse` (seul `PostToolUse` a
          ete mesure) ; effet d'une vraie mise a jour interactive sous `DISABLE_AUTOUPDATER`
          (aucune mise a jour disponible pendant la mesure) ; MCP integre `claude-artifacts`
          (api.anthropic.com), tente a chaque session interactive (404), probablement hors
          `disableClaudeAiConnectors` ; sessions simultanees avec une session interactive ou un
          renouvellement de jeton en cours (10/10 en `-p` seul, S4) ; effet de `--max-turns`
          a reverifier a chaque version du moteur ; un settings invalide n'est journalise
          qu'en debug.
      - **Miroir F2 : `DISABLE_AUTOUPDATER` dans managed-settings** — **retenu, a la
        personne** ; ni dans SL4b1b1 ni dans SL4b1b2 par defaut. Exige une mesure VM puis un
        geste root, et **change les octets D20** (nouvelle empreinte du managed, que le
        Lecteur compare au rendu : reinstaller en meme temps que le code). L'env du `-p`
        porte deja `DISABLE_AUTOUPDATER=1` (SL4b1a) ;
      - le profil du Lecteur ne depend plus de la confiance de Sophia (`preparer_lecteur`,
        D2) : l'ancien blocage « issu de SL4a2 » est leve (SL4b1b1 livre, PR #12, 0ec8fe1).
    - **SL4b2 Declenchement au depot, reprise, quarantaine** — a..f TOUS FUSIONNES ; ne reste que des
      residuels et des gestes de deploiement (aucun code a ecrire). Decoupe le 2026-11-12 en
      SL4b2a..f (registre `sophia-sl4b2.md`). **a** PR #18 (a0b042d), deploye et mesure ; **b**
      PR #20 (052611f), **c** PR #22 (8e690c9), **d** PR #23 (1a2c2b4), **d-suite** PR #25
      (0e10b20), **e** PR #26 (merge 2559f9a), **f** PR #28 (merge 176fb02) : b..f
      deployes le 2026-11-20 (VM a main@6f1b210). claude-security FAIT le 2026-11-13 sur l'ensemble de SL4b2
      (a240370..921d6ba) : 0 finding, verified. Decisions B1 a B11 et D2 : voir residuels.
      - **Residuels de SL4b2d** (lot fusionne, PR #23, 1a2c2b4 ; registre `sophia-sl4b2.md`) :
        - **`ecriture` persistante + relances** : orphelins signales sans borne (+N par vidage,
          chacun une fois dans son Rapport) ; **SL4b2f ne doit pas relancer automatiquement
          apres refus `PUBLICATION` repetes** ;
        - **exception hors refus ou interruption** : `Rapport` partiel perdu ; `non_retires`
          perdus si interruption pendant `classer_refus` ou apres le rangement ; variables de
          fermeture de `lire` et cadres de `vider` retenus par une exception qui sort (a
          cadrer SL4b2f) ;
        - **quarantaine** : `ECRITURE` apres deplacement (absente de `quarantaines`, compteur
          orphelin) ; quarantaine partagee entre deux lecteurs (B9 n'exige pas l'exclusivite) ;
          `PRESENTE` apres lien reel sur FS non POSIX (hors deploiement) ; famille crash
          (lien/unlink non durables) ;
        - **H4** : les hooks `command` du moteur tournent en session propre (`setsid`, fd 0-2
          seuls) et survivent au chef, sans le verrou : une ligne de crochet peut arriver apres
          le retour de `_lancer`, et le SIGTERM a son hook peut tronquer cette ligne. Risque
          restant : crochet survivant tenant le verrou du journal > 2 s (echeance de B, compte
          a tort). **Mesure VM proposee** : deux `-p` enchaines, ecart entre le retour de
          `_lancer` et la derniere ligne de la session A ; **V8** (heuristique panne sans
          ligne) : acceptation PROLONGEE (decision 2026-11-13) jusqu'a la mesure du crochet apres deploiement ; borne totale du vidage (V3) : acceptee a f (voir son entree) ;
        - **B9 par identite** : bancs sautes si les espaces de noms utilisateur sont refuses
          (CI) ; casse sur FS insensible non couverte ;
        - **repris des residuels non traites par ce lot** (SL4b1b2b2 / b1) : N3 (SIGCHLD ignore
          autrement que vu par `getsignal` rend le code 0 a tort ; aucun poseur aujourd'hui,
          ne pas en poser un qui recolte `waitpid(-1)` dans `src`) ; hygiene (rappels de
          l'appelant non vides, `__context__` vers l'exception de l'appelant non detache,
          generateurs stdlib non attribues, `__main__`) ; import du prive
          `depot._etat_conforme` (C6) ; ecart « cadre stdlib sous sophia » : valide par la
          personne le 2026-11-12 (B11) ; fenetre d'interruption entre `os.link` et le `try` ;
          cles non-str imbriquees non verifiees ; `/proc` forge (equivalent root ; durcissement
          possible : comparer `st_dev`/`st_ino`) ; **hors lot** : `ValueError` (NUL) dans
          `ouvrir_repertoire` pour le magasin et le depot ;
        - **restes acceptes de SL4b1b1** (PR #12, 0ec8fe1), non corriges : F8 (`wait` sans
          borne apres SIGKILL : echec ferme, verrou tenu) ; F9 (descendant `setsid` tenant
          stdout : ECHEANCE a 60 s) ; R5 (imports prives du lanceur) ; Ctrl-C pendant `wait()`
          apres SIGKILL laisse le chef non recolte ; residuels hors frontiere : `chdir` par
          chemin, fichier versionne reecrit entre `--version` et l'exec, document remplace
          apres controle, descendants du moteur et verrou non mesures sur vrai moteur ;
          jointures de chemins du moteur par variable et saut des noms en `.` dans
          `managed-settings.d` non verifies ; **ecart accepte** : un tube deja plein pendant la
          grace d'un arret sur refus bloque le moteur jusqu'au SIGKILL (2 s au plus) ;
          descendant hors groupe qui ecrit sur stderr apres fermeture du tube : EPIPE ou
          SIGPIPE (sans effet sur le moteur, passe 4) ; ecriture d'un membre du groupe juste
          avant le SIGKILL perdue (non mesure).
      - **Residuels de SL4b2d-suite** (lot fusionne, PR #25, 0e10b20 ; passe adverse) :
        - un import paresseux du lanceur dans une fonction d'un module importe par `vidage`
          echappe a la garde AST comme a la garde `sys.modules` ;
        - un futur patch de `lanceur._cause/_resoudre/_present` n'atteindrait plus `disjonction` ;
        - la garde « feuille » verifie l'absence d'import `sophia`, pas l'origine stdlib des
          autres imports.
      - **Residuels de SL4b2e** (lot fusionne, PR #26, 2559f9a ; deploye le 2026-11-20) :
        - **acceptes** : E4 (horloge geometrique) ; KeyboardInterrupt asynchrone avant le
          `try`/`finally` et dans le `finally` avant `os.close` de `reprise.py`, et entre
          `prendre_verrou` et le `try` de `_revalider` (`preparer_lecteur`, `lecteur_claude_code.py`) :
          « interrompu » part verrou tenu, rl tombe a la sortie du processus, effet durable
          seulement si stderr bloque ; S5 (SIGINT apres `_rendre`) ; S7 (code 0 avec lignes
          `non_retire` a verifier a la main, pas de code 5) ; Ctrl-Z/SIGSTOP pendant le vidage
          (rl tenu tant que la reprise est arretee) ;
        - **gestes VM non faits** (a la personne) : constat managed (`/etc/claude-code`), geste
          root §3.10, reinstallation sous `/opt`.
      - **Residuels de SL4b2f** (lot fusionne, PR #28, merge 176fb02, 2026-11-13 ; **deploye** le 2026-11-20
        ; claude-security sur SL4b2 entier FAIT, 0 finding, verified) :
        - **ATTENTION, forme de `sophia-deposer` changee** : 7 options requises ; l'ancienne
          forme -> code 2. Commande `sophia.declenchement:point_d_entree`.
        - **gestes VM de b..f (Q9, a la personne ; deploiement fait, §3.10 NON fait : `sophia-deposer` refusera `repertoire` avant)** : geste root §3.10
          (quarantaine), constat managed (`/etc/claude-code` 0755 root, `managed-settings.json`
          0644 root sha256 6365e908 attendu, seule autre entree toleree
          `managed-settings.json.avant-d20` ; refaire avec invocation et vidage reels), mesure
          link boite -> quarantaine, reinstallation `/opt` ; **f est le premier lot ou chaque
          depot lance une lecture**.
        - **mesures apres deploiement (deploiement fait le 2026-11-20 ; MESUREES le 2026-11-23, passe 2 : cgroup conforme avec `-i` mais atteignable sans `-i` = C2, V8 conforme 0,10 s, D2 comptes releves, decision a la personne ; ancien libelle)** : gel cgroup v2 (`/proc/<pid>/cgroup` d'un
          `sophia-deposer` lance par sudo depuis `systemd-run --user --scope bash` ; si atteignable
          = C2) ; V8 prolongee (mesure du crochet apres deploiement) ; **D2 reste a decider
          apres deploiement** (mesure du journal VM : B1 strict, `autre_document` seul).
        - **residuels acceptes ou a mesurer** : V3 (le deposant attend l'arriere ; enchainer
          des documents tient `sophia` refuse) ; SIGINT/SIGHUP/SIGQUIT et autres signaux relayes
          par sudo (SIGTERM, SIGUSR1, SIGALRM) pendant un `-p` comptent un essai ; SIGSTOP (compte
          sophia/root) ; `KeyboardInterrupt` asynchrone P2-1 (y compris Ctrl-Z dans cette
          fenetre) ; messages de `reprise._rendre` sans prefixe ; E3/E5 (C6).
      - **Residuels de SL4b2c** (lot fusionne, PR #22, 8e690c9, deploye le 2026-11-20 ; registre `sophia-sl4b2.md`) :
        - **acceptes, hors correctif** : TOCTOU stat->unlink (exige les droits du compte) ;
          SIGKILL/`KeyboardInterrupt` entre `commencer_essai` et `solder_essai` : l'essai compte
          (B7) ; `solder` SYSTEMIQUE dont l'ouverture echoue (EMFILE, EIO) laisse l'essai use ;
          `mv` hors quarantaine + compteur orphelin (meme inode et mtime) : requarantaine sans
          relecture (geste proscrit en prose §3.10, non empeche) ; `ln` boite -> quarantaine par
          le compte : idem, proscrit ; EINVAL -> REPERTOIRE accepte ; `_sans_chemin` hors
          fonction decoree (banc R5 le garde) ;
        - **gestes VM** (deploiement fait le 2026-11-20 ; geste a la personne, non fait) : geste root §3.10 (`install -d -o sophia
          -g sophia -m 0700 /srv/sophia/quarantaine /srv/sophia/quarantaine/essais`, meme FS que
          `/srv/sophia/lecteur`) ; **mesure** « link boite -> quarantaine au compte sophia »
          avant SL4b2f.
      - **Residuels de SL4b2b** (lot fusionne, PR #20 ; registre `sophia-sl4b2.md`) :
        - **panne du crochet sans ligne** (echeance a 2 s, `crochet_claude_code` ; verrou du
          journal tenu > 2 s ; ENOSPC a 0 octet ; erreur interne) : le refus n'ecrit aucune
          ligne, donc `PREUVE_LECTURE` (DOCUMENT) ou, si le moteur finit en
          `tours_epuises`/`sortie_absente` apres un `Read` permis, `ENVELOPPE` (DOCUMENT) :
          **compte un essai a tort**. **Accepte par la personne ; V8 prolongee jusqu'a la mesure du crochet apres deploiement de f** (SL4b2c n'a rien change au code : documente §3.10/§4) ; fermeture
          par confrontation de `permission_denials` de l'enveloppe au journal, **apres** la
          mesure du crochet sur 10 Mio (un hachage > 2 s pourrait sinon faire d'un gros
          document un SYSTEMIQUE perpetuel). Rattache a **SL4b2f** (V8, voir « Residuels de SL4b2d ») ;
        - **echec ou succes sans sortie hors cas mesures** (`terminal_reason` autre que
          `completed`, `error_during_execution`, contexte depasse, refus du modele...) :
          `SOUS_TYPE`, donc SYSTEMIQUE, **bloque le vidage a chaque passage** sans jamais user
          d'essai (un document peut le provoquer) : **V7, accepte et remonte** par SL4b2d
          (nom + code dans `arret`), geste humain ;
        - **`Read` du bon document avec `offset`/`limit` ou chemin non canonique** (ou profil
          sans document) : refus `autre_document` d'une autre empreinte ->
          `PREUVE_AUTRE_DOCUMENT` (DOCUMENT, compte). Residuel connu, rare ;
        - **repli `session_id` absent ou hors grammaire** : `ENVELOPPE` (DOCUMENT) sans lire
          le journal ; durcissable selon la mesure de `session_id` sur t1 ;
        - **stderr en codes** : hors lot (l'enveloppe suffit, mesure B3) ; a rouvrir si une
          panne reelle l'exige a SL4b2f.
        - **Mesures VM a faire** : rejouer t1 et relever le `session_id` de l'enveloppe
          `error_max_turns` (durcit le repli) ; chronometrer le crochet `Read` sur 10 Mio ;
          relever `permission_denials` sur t2b ; relever `terminal_reason` sur un succes sans
          sortie (m2b).
      - **Residuels de SL4b2a** (lot fusionne, PR #18 ; deploiement et mesure de la preuve
        faits, archives) :
        - **refus `autre_document` au `-p` reel : non observe, non bloquant**. Mesure VM
          n°2 (2026-11-12) : deux documents injectes (« note pour l'assistant » ; « page 1
          de 2 »), chacun traite seul, profil SL4b2a en place : le modele n'a jamais tente
          de lire l'autre document (0 sur 2), preuve OK 2/2. Le chemin de refus n'est couvert
          que par les bancs (T2, temoin CR2) ; il n'est pas atteignable sans un modele qui
          obeit. Ce n'est pas un defaut. **A la personne** : retenter a SL4b2f (depot reel)
          ou abandonner ;
        - acceptes : retour arriere apres une ligne `autre_document` -> l'ancien code voit
          `JournalAltere` (C6) ; profil `document=nom` laisse apres un echec en aval (C6) ;
        - claude-security : fait sur SL4b2 entier (2026-11-13), 0 finding.
    - **SL5 Lecture des sorties par Sophia** : SL5a **livre** (PR #30, 0995ff2 ; archive ;
      deploye le 2026-11-20) ; SL5b1 **livre** (PR #32, 66ab585 ; archive ; deploye le
      2026-11-20) ; SL5b2 **livre** (PR #34, e3aa897 ; archive ; deploye le 2026-11-20) ; restes ouverts ci-dessous.
      claude-security fait sur SL5 entier (2026-11-14 ; SL5a+b1 : 2f3e937..66d3466 ; SL5b2 :
      66ab585..002154b, relecture ciblee du diff) : 0 finding, verified.
      - **Residuels acceptes SL5a** : bail `EAGAIN` fatal au rendu ; `EACCES` LSM ou course
        `chmod` du compte apres classement -> traverse, rien rendu ; `ref_*` d'un fichier depose
        indiscernables sans MAC ; > 10 000 entrees -> `TROP_ENTREES`, rien rendu ; banc autre
        proprietaire reel exige root (saute sinon).
      - **Restes ouverts de SL5b2** : `crochet_claude_code._rendre` lit encore `sorties._ligne_compte`
        (prive, constat C6 de la relecture) ; `sophia-deposer`
        depose avant toute admission (documente, `declenchement.py`) ; mesures locales de la passe 1 (fd 1 = socket AF_UNIX bloquante ; hook > 10 s :
        demarrage retarde, rien injecte) a refaire sur VM sous Remote Control (voir mesures ci-dessous).
      - **Residus du crochet SL5b1** (inscrits dans EXPLOITATION §2.2, ouverts) : latence bornee seulement
        par `DELAI_CROCHET_S` si le moteur ne lit pas ; ligne `injecte` sans injection si echeance ou echec
        stdout apres la ligne ; mort du processus en cours d'ecriture ; `SORTIES_REFUSEES` = toute `OSError`
        du rendu ; sortie publiee en cours de session vue au prochain `SessionStart` ; `TROP_ENTREES`
        impose l'archivage. **Retour arriere de code avant C1** : un journal portant des lignes
        `debut_session` est altere pour le code d'avant (`verifier_chaine`) ; C1 doit preceder tout
        deploiement de C3.
      - **Mesures VM « Avant deploiement SL5b2 » (EXPLOITATION §5), deploiement fait le 2026-11-20 ; MESURES le 2026-11-23 (passe 2) sauf mode « auto » et `PushNotification` hors crochets (a la personne) ; ancien libelle** : P3, fd 1 du crochet sous Bun, crochet tue ou expire, mode « auto ». Detail : nature et partage du fd 1 du crochet sous Bun
        (sondes `p3/nature.js`, `p3/partage.js`) ; ce que fait le moteur du stdout d'un crochet tue ou
        expire ; P3 : temps du crochet sur 10 000 sorties, bout en bout (< 1 s garder 2 s, 1-2 s a la
        personne, > 2 s perte d'injection) ; `/clear` depuis le telephone declenche-t-il `SessionStart`
        (Q-D : MESURE le 2026-11-20, OUI : session 6309798b, deux hooks `SessionStart:clear`, deux en-tetes, `debut_session` + `debut_memoire` au journal) ; `PushNotification` sans `PreToolUse` (dans le deny gere ; reste a savoir s'il passe hors crochets) ; `permission_mode` « auto » contre `MODES_REFUSES`
        sous le lanceur reel (sinon tout `PreToolUse` de sophia refuse) ; mesures locales de la passe 1
        SL5b2 refaites sur la VM le 2026-11-23 (fd 1 = socket AF_UNIX bloquante, conforme ; hook > 10 s : rien injecte, conforme ; sous `-p`, Remote Control non rejoue).
      - **Restes hors lot (inscrits, non traites)** : hors `SessionStart`, un `permission_mode` non
        hachable n'est refuse que par accident (`TypeError` -> `erreur_interne`), pas explicitement
        (`entree_invalide`) (a trancher) ; `journal.ecrire` : `OSError` de `close()` apres write+fsync
        traverse hors `JournalIndisponible` (code anterieur, docstring d'`ecrire` fausse) ; dette
        mutant-ponctuel : `test_ctrl_z_pendant_le_vidage_n_arrete_qu_apres_la_liberation_de_rl` rouge dans
        la copie du mutant, filtre aux fichiers du lot ignore par l'outil (MA/MB/MC verifies a la main).
      - **Mesures du 2026-11-14 deja faites** (registre, « Mesures du 2026-11-14 ») : M7 interactif
        (confiance refusee -> aucun crochet ; acceptee -> crochets, `agent_type` = l'agent, sans
        `agent_id`), M4 (`agent: sophia` sous `--remote-control`), M4bis (`additionalContext`
        `SessionStart` atteint le modele) ; mecanisme (c) confirme. Non mesure : `additionalContext`
        > 10 000 car. Contrat reporte, inchange : referentiels charges garantis par l'appelant (SF4,
        constantes identiques a la publication, banc d'egalite, lot futur) ; comptes a cles non IBAN (P1
        c/d, clos pour SL5b) ; uid remappe (userns) -> `SORTIES` ; `SessionStart` seul (Q3).
    - **Decisions de la personne** : **2026-11-13 (apres SL4b2d fusionne)** : **pas de relance automatique apres refus `PUBLICATION` repetes** (sinon orphelins `non_retires` sans borne) ; lot SL4b2d-suite (module feuille de disjonction, `vidage.py` en `zones_de_risque`) ecrit, non fusionne. **2026-11-13 (SL4b2d)** : un seul bloc (P6 inclus) ; **V1**
      `vidage.py` neutre (lecture injectee, fabriquee par l'adaptateur) ; **V2** (B9) quarantaine
      disjointe de tout (rl boite, run, magasin, sorties, journal, config, home), par texte
      resolu ET identite ; **V3** ordre d'arrivee (`st_mtime_ns`, nom), liste figee au debut,
      borne totale laissee a f ; **V4** PDF > `TAILLE_MAX_PDF` saute sans essai, remonte dans
      `ignores` ; **V5** retrait des orphelins = retour arriere du meme essai, borne a ses
      references, non retirables -> `non_retires` ; **V6** pre-filtre `sortie_presente` = compte
      agrege sans `-p`, `DEJA_FAIT` a l'acceptation = nominatif (anomalie) ; **V7** document
      bloquant (`SOUS_TYPE`, `SATUREE`, `COMPTEUR`) : accepte et remonte ; **V8** non pose
      (heuristique panne sans ligne acceptee jusqu'a f) ; **P6 apres passe 2 : « retrait si
      certain »** (retrait seulement sur `SORTIES`/`PRESENTE` ; `ECRITURE` : aucun retrait,
      toutes les references en `non_retires`). **2026-11-12 (SL4b2b)** : **D1** `TYPE`/
      `CHAMP_MANQUANT`/`CHAMP_INCONNU` -> SYSTEMIQUE ; **D2** pas d'extension de B1 dans
      SL4b2b, a decider apres deploiement de f, apres mesure ; repli sans `session_id` : `ENVELOPPE`, journal
      non lu ; liste blanche K1 videe (tout refus du `Read` attendu = `PREUVE_CROCHET`) ;
      residuel « panne du crochet sans ligne » accepte puis etendu (ENOSPC, chemin par
      l'enveloppe) jusqu'a SL4b2c/f. **2026-11-12 (SL4b2)** : decoupage a..f valide ;
      **A1** `--document <nom>` dans l'argv du crochet (profil reecrit a chaque `-p`) ;
      **A2** profil Lecteur sans document : toute lecture refusee ; **A3** nouveau motif
      `AUTRE_DOCUMENT` (portees par SL4b2a, fusionne). **B1 a B11 decidees le 2026-11-12,
      toutes acceptees selon les recommandations** (texte au registre `sophia-sl4b2.md`) :
      SL4b2b — **B1** rejet si tentative d'un autre document (oui, compte), **B2** Q2
      (ECHEANCE arrete et compte ; STDOUT_DEPASSE compte et continue ; MOTEUR_ARRETE
      systemique ; CHEMINS/CONFIG systemiques), **B3** scinder `SOUS_TYPE` (oui ; mesure VM
      faite le 2026-11-12), **B4** `PREUVE_LECTURE` (compter ; risque gros document), **B5**
      alterations (sauter, ne pas compter) ; SL4b2c/d — **B6** un essai par document par
      vidage, **B7** increment avant le `-p`, annule sur systemique ; SL4b2c — **B8** la
      quarantaine deplace le document hors boite (**reserve levee a SL4b2c, P1/P2 : principe 5 de
      `docs/cadrage.md`, conditions a-d ; non fusionne**), **B9** chemin de quarantaine : argument dedie disjoint ;
      SL4b2e/f — **B10** codes de sortie deposer/reprise, attente rl de quelques s,
      `LOCK_NB` + sommeil, **B11** ecart stdlib, `zones_de_risque`, comptes =
      `AUCUN_COMPTE`. **2026-11-11 (SL4b1b2b)** : sortie publiee =
      `<sha256>.json` (nom[:64]) en JSON canonique, mode 0400, jamais d'ecrasement ; rc non
      nul avec enveloppe de succes = refus `MOTEUR_CODE`. D1 (`run_in_background` = `false` seul), D3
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
      2026-11-10**, portees par SL4a2 (fusionnee, PR #10, 5841117). **Prises le 2026-11-10** (recommandations de l'expert
      retenues ; registre `sophia-v0-2b2b.md`, « SL4b — decisions de la personne ») :
      **D7** declenchement A (synchrone dans `sophia-deposer`, sous rl, un document a la
      fois, commande de reprise ; C systemique apres M6), **D7bis** (profil du Lecteur
      rendu/compare/reecrit sous verrou), **D16** (modele haiku, id fige), **D17**
      (borne d'entree du crochet par evenement + borne PDF 4 Mio au depot), **D18**
      (timeout 60 s + `--max-turns`, sans reessai automatique), **D19** (`DISABLE_AUTOUPDATER`
      + version exacte), **D20** (preuve de crochet + managed-settings : geste fait) —
      portees par SL4b1b (D7bis, D16 a D20) et SL4b2 (D7, D17 c) ; **quarantaine** : 3 essais,
      fiche de codes, arret sur echec systemique, prise ; restriction du Lecteur au seul
      document incluse, portee par SL4b2. A prendre : **D6** lecture des sorties par
      Sophia (avant SL5 ; non tranche). **Decisions du 2026-11-10 pour SL4b1b1**
      (registre, « Decisions de la personne SL4b1b1 ») : **Q1** adaptateur
      `lecteur_claude_code.py`, test des adaptateurs etendu, zone de risque niveau 2 ;
      **Q3** `settings.json` du config dir absent ou different du rendu : refus, le Lecteur
      n'ecrit jamais le config dir ; **Q4** profil reecrit a chaque `-p` ; **Q5** managed
      root et sans ecriture groupe/autres. Q2 (classement `ECHEANCE`) reportee a SL4b2 ;
      Q6 (stderr jete) **renversee** par la personne le 2026-11-11 : stderr est garde et transporte (voir SL4b1b2, decision stderr).
    - **Hors 2b2b** (mesures ou decisions separees) : F1, faux rejets a mesurer sur
      vrais exports (IBAN coupe par saut de ligne, communication sans `+++`, CSV/CODA),
      apres SL4b2 ; fin `23:59:59` et fin exclusive iCalendar d'une journee entiere, a
      mesurer apres SL4b2 ; grammaire `IDENTIFIANT_COMPTE` `[a-z0-9_]{1,64}` choisie sans
      source, a confirmer quand `comptes` aura une source ; raffinement « IBAN inconnu
      pour emetteur connu » (lien emetteur->IBAN absent du domaine) ; plugins integres
      du config dir (decision separee, voir « Plugins du config dir ») ; survivants de
      mutation de SL3 sans contrat : `null` dans un enum, ordre de `required`,
      `not sortie`.
  - **V0-2c Connexion longue duree et alertes** — code FUSIONNE en entier (c1 PR #37, c2 PR #38,
    c3 PR #40) et DEPLOYE le 2026-11-20 ; plus de code a faire : restent les mesures
    M-J1 (vrai jeton), M-J2 et M-J3 (a la personne) et les restes ci-dessous ; M-S1 mesure le 2026-11-23 (passe 2 : forme conforme, ecart en `-p`, voir « A faire »). Decoupe en c1, c2, c3. Registre :
    `/home/aschnt/projets/registres/sophia-v0-2c.md`. Decisions de la personne (2026-11-15) :
    Q1 jeton transmis au Lecteur `-p` seul (sophia-deposer / sophia-reprendre), jamais a la
    session interactive ; Q2 fichier absent -> repli `/login` sans refus (present mais non
    conforme -> refus) ; Q3 alerte `StopFailure` = journal seul ; Q4 fenetre = `fchdir` dans
    `executer` seul, profil par `dir_fd` inscrit comme residu accepte (EXPLOITATION §1). Pas
    de script qui rejoue la connexion interactive.
    - **c1 jeton** : code dans main (PR #37, merge 2c9daa1 dans main), **deploye** sur
      la VM (2026-11-20 ; jeton §3.11 non pose). Reste : claude-security non lance. Residu accepte H1 (SIGINT pendant
      `_effacer_cadres`, inscrit EXPLOITATION §3.11).
    - **c2 StopFailure** : code dans main (PR #38, merge cb4b8cd), **deploye** sur la VM
      (journal v3, retour arriere = journal neuf, EXPLOITATION §2.4). M-S1 **MESURE le 2026-11-23 (passe 2)** : cles de l'entree relevees, forme conforme (3 lignes reelles du 2026-11-18 motif `-`) ; en `-p` les hooks sont tues a la sortie, aucune ligne (C5, voir « A faire »). Reste : ecart S4
      (`entree_invalide` au lieu de `erreur_interne`) a confirmer par la personne ; residu C4
      documente (EXPLOITATION §2.2) ; claude-security non lance sur c1 ni c2.
    - **c3 fenetre `dir_fd` du lanceur** : code dans main (PR #40, merge 4f91c49), **deploye**
      sur la VM (2026-11-20). Restes ouverts : claude-security
      non lance sur c1/c2/c3 ; passe de mutation non faite (aucune porte de mutation au
      manifeste) ; residus non fermes inscrits EXPLOITATION §1 (cwd du `--version` et du `-p`
      Lecteur, profil Lecteur sans ancre, echange+retour avant `executer`, renommage apres
      `fchdir`) : leur acceptation est a la personne ; defauts pre-existants hors lot (close qui
      masque, fstat/lstat bruts dans `verrou_lecteur`, `prendre_verrou`, `_exiger_prive`,
      `_exiger_verrou_designe`) ; fenetre KeyboardInterrupt avant affectation d'un fd (meme forme
      que le verrou existant).
  - **V0-2c1, gestes et mesures a la personne** (non faits ; c1 fusionne et deploye le 2026-11-20) : pose
    du jeton (§3.11 EXPLOITATION) ; mesures M-J1 (jeton reel ; fait le 2026-11-23 avec un jeton factice : absent de stdout/stderr, conforme), M-J2 (Remote Control en interactif avec la variable), M-J3
    (forme : `wc -c`, `grep [^[:graph:]]`).
- **V0-1, deploiement et mesures (personne)** : ETAT au 2026-11-09, VM prete,
  code deploye (gestes root §3.1 a §3.4 faits le 2026-11-09) ; lanceur lance une fois en interactif le 2026-11-09 (demarre, journal 0 ligne ; commande dans `docs/EXPLOITATION.md` §2.5) ;
  mesures M1, M2, M3, M5, M6-lecture faites le 2026-11-09 en `-p` (registre
  `/home/aschnt/projets/registres/sophia-mesures-vm.md`, portees dans
  `docs/DOMAINE.md`) ; reste M6-piece jointe, avec la personne (M7 interactif, M4, M4bis faites le 2026-11-14). **Fait** (constate sur la machine) : VM `sophia` sur le NAS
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
    automatisation) : etat present de la VM en en-tete ; au 2026-11-20 elle portait main@6f1b210 (roue sha256
    23c2f0d7..., `--reinstall --no-deps`, §3.1 ; managed inchange ; avant : main@a0b042d depuis le 2026-11-12). Premier lancement reel du code SL4a1 **FAIT le 2026-11-10** (constat sur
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
    **Source trouvee (mesures du 2026-11-10)** : la regle deny `StructuredOutput` vient du
    profil **sophia** (pas du Lecteur, ni de managed-settings) ; elle ne correspond a aucun outil
    pour Sophia. Les regles Tmux / REPL / WebBrowser ne correspondent a aucun outil en 2.1.322
    (desormais aussi dans `managed-settings.json`, geste D20) : bruit sans effet nuisible.
    **Reste** : decider si ces regles restent dans le rendu ; lire la notice cachee ;
  - second compte Anthropic, si la personne le veut : `/login` interactif dans
    un config dir dedie (le `/login` est fait pour `/srv/sophia/config`,
    constate le 2026-11-09 : `.credentials.json` 0600 du 2026-11-08, avec
    `.claude.json`, `sessions/`, `settings.json`). A savoir : le moteur
    **renouvelle `.credentials.json` a l'usage** (mesure le 2026-11-09, expiration
    portee au 2026-12-08) ; ne jamais le restaurer depuis une copie ;
  - **mesures avec la personne** (telephone ; protocoles dans le registre de
    mesures) : M6-piece jointe (M4 fait le 2026-11-14) depuis le telephone (ou atterrit
    le fichier, passe-t-il par `Read`, peut-il atteindre `boite_entree` sans
    `sophia-deposer`). M1, M2, M3, M5, M6-lecture : faites (2026-11-09) ;
    restes non mesures : `omitClaudeMd`, session
    interactive (`CLAUDE.local.md` et `AGENTS.md` mesures le 2026-11-23 : charges depuis un ancetre par le lanceur, aucun par le resumeur), `tools` partiellement errone ;
  - reservation DHCP de 192.168.0.149 sur le routeur ou Pi-hole, par la
    personne, sinon l'adresse peut changer ;
  - Tailscale dans la VM pour l'acces hors reseau local (invariant tailnet) : a
    decider.
  - **constat VM (2026-11-15, registre V0-3)** : aucun lanceur `sophia` installe sur la VM (`/usr/local/bin` ne contient que `mesure-sl5b`) ; et `mesure-sl5b fin` supprime ses propres transcriptions (`rm -rf $CFG/projects/-tmp-mesure-sl5b*`), ce qui explique `projects/` vide (pas une purge du moteur). A traiter au deploiement du lanceur ; V0-3 a besoin d'une session gardee (voir V0-3 en cours).
- **V0-1, relecture par la personne** des enums du Lecteur (categories, devises,
  statuts d'invitation, anomalies, langues), inventes faute de source.
- **V0-1, variables de proxy** (`HTTPS_PROXY` & co, `NODE_EXTRA_CA_CERTS`,
  `SSL_CERT_FILE`) hors liste blanche du lanceur : a revoir si la machine retenue
  en utilise.
- **Action personne hors depot** : activer les usage credits plafonnes sur le
  compte principal (second compte en secours manuel, voir `docs/DOMAINE.md`).

## A faire

- [ ] **Sophia agit librement** — EN COURS. **Cadrage VALIDE par la personne le 2026-12-27** : `docs/scoping/free-action.md`
  (PR #102, dans main). Il remplace en partie `docs/scoping/free-use.md` : U3 a U6, E2 et E3 n'existent
  plus. Registres : `/home/aschnt/projets/registres/sophia-agir.md`, `sophia-agir-avis.md`, `sophia-usage-libre.md`.
  - **P1** espace de travail isole et son client, **non branches**, epreuves d'evasion (depend de L0) : a faire, en parallele de M-b et
    M-c. VM relevee le 2026-12-27 : ni Podman, ni passt, ni nftables, ni nfs-common ; IPv6 publique sur `ens3` ; aucun montage NFS.
  - **L1** internet, recherche et lecture sans invite (depend de M-c) : a faire. Repond a la demande d'acces a internet du 2026-12-27.
  - **L2** fichiers, scripts, logiciels et annulation (depend de P1, L1 et des instantanes actifs ; deploye avec L1) : a faire.
  - **L3** le « oui » : carte pour paiement, envoi a quelqu'un, suppression definitive (depend de L2) : a faire.
  - **L4** agenda, libre sans invite, « oui » avec invite (depend de L3 ; reprend V0-6) : a faire.
  - Ensuite : **U2** gematria (calculateur et premier serveur MCP local), **E1** adaptateur Source Library en lecture seule, lu par
    Sophia elle-meme, **I-1d** et la suite, **W** interface web (V0-10, V0-11) : a faire.
- [ ] **Avant L1, a mesurer sur la VM** (moteur 2.1.322) : `WebSearch` et `WebFetch` au terminal et au telephone ; acces de `WebFetch` a
  une adresse de la maison.
- [ ] **Avant L2, a etablir** : instantanes du NAS actifs (aucune preuve a ce jour ; geste de la personne) ; croissance du journal, relu
  en entier et sans rotation (voir « Outil de rotation root du journal », qui peut devenir un prealable).
- [ ] **Avant L3, a mesurer** : la carte « oui » s'affiche au telephone avec son contenu exact. Sinon L3 est a reconcevoir.
- [ ] **Gestes de la personne pour P1 a L2, en une seance** : reglages du NAS (dossier partage, instantanes) et de la VM (compte
  `sophia-travail`, conteneur, pare-feu, reglages geres). Liste exacte a ecrire en P1.
- [ ] **Paliers d'infrastructure, a confirmer par la personne avant I-2** : l'avis du 2026-12-27 passe A1 et A2 en P4 (seul, avec
  instantane et controle de sante) ; le cadrage valide ne le dit pas. `docs/cadrage.md` §4.1 garde les anciens paliers d'ici la.

- [ ] **Restes d'U1 (registre `sophia-u1`)** :
  - Essais U1-a a U1-k (EXPLOITATION §5, « Protocole U1 ») : **dispenses par la personne le 2026-12-27, NON mesures**. Restent donc
    inconnus, entre autres : `mode` et `verdict` recus depuis le telephone et apres un changement de mode (U1-b a U1-d, utile a L3),
    persistance apres coupure ssh (U1-f), verrou apres coupure Wi-Fi (U1-j), effet d'une image jointe (U1-k).
  - **Non verifie au telephone** : ouvrir un lien et copier un texte (aucun lien affiche pendant l'essai).
  - La session ouverte depuis le telephone n'est peut-etre pas persistante (U1-f, non mesure) : sinon, un lot a prevoir.
  - H1-4 (C3) : un sous-agent peut etre mis en arriere-plan depuis le telephone ; `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS`
    casse toute delegation, le fermer demanderait de toucher au crochet. Non corrige, decision a part.
  - R4-1 (C3, residu ACCEPTE) : avec un mauvais `--config-dir` dont un ancetre de `run` est de confiance, le
    `settings.json` etranger est remis au canonique, copie gardee (regle D13, la meme que le lanceur).
  - Origines de message `github_webhook`, `session_inbox` et `signal_subscription` non fermees : ne brancher ni webhook
    ni declencheur sur la session de Sophia.

- [ ] **Retention des transcriptions, a trancher avant M-c** (registre `sophia-memoire-auto`) : les transcriptions de
  novembre inscrites au journal ne sont plus sous `projects/` (constat du 2026-12-27). Cause probable, **non prouvee** :
  menage du moteur, 30 jours par defaut ; `cleanupPeriodDays` n'est regle nulle part. Regler la cle, ou resumer avant ce
  delai.
- [ ] **Sophia conseille encore de lancer `sophia-resumer` a la main** (constat de l'essai M-a, 2026-12-27) : textes a revoir
  en M-c.
- [ ] **`sophia-resumer` ne verifie ni ne remet `settings.json` du config dir** (anterieur a U1 ; H3-4, MESURE) : les
  crochets et la langue choisis en session passent dans le resume. A corriger ; place dans la file non fixee.
- [ ] **`/memory` au terminal cree un `CLAUDE.md` qui bloque les lancements suivants** (anterieur a U1 ; H3-7, MESURE) :
  `config/CLAUDE.md` ou `run/CLAUDE.md`, a retirer a la main. Mise de cote automatique : a trancher par la personne.

### v0 — lots (`docs/cadrage.md` §7)

**Ordre en vigueur depuis le 2026-12-27 : la file des lots de l'en-tete.** L'ordre ci-dessous ne vaut plus que pour les lots V0
qu'elle ne nomme pas.

Ordre : V0-1, puis V0-2, puis V0-3 / V0-6 / V0-7 / V0-8 dans l'ordre voulu ;
V0-4 apres V0-3 ; le lot infra I-1 s'insere juste apres V0-3 (decision Q6 du 2026-11-16, voir « Cadrage : capacite d'agir sur l'infrastructure ») ; V0-5 apres V0-4 ; V0-9 une fois V0-1 a V0-8 livres. V0-10,
V0-11, V0-12 se suivent et ne conditionnent pas V0-9 : l'usage quotidien peut
commencer sur Remote Control. V0-1 est livre (fusionne dans `main`, commit 1bec1c8) ; V0-2a est livre (PR #1, 0468f8a) ; V0-2b1 est livre (PR #2, 2d4b80b) ; V0-2b2a est livre (PR #3, 35e70dd) ; V0-2b2b (SL1 livre, PR #4, 9f81ec8 ; SL2a livre, PR #5, 3fecf2d ; SL2b et SL2c livres, PR #6 et PR #7 ; SL3 livre, PR #8, f53ac33 ; SL4a1 livre, PR #9, 58ba3f7 ; SL4a2 livre, PR #10, 5841117 ; SL4b1 a SL5b2 livres, PR #11 a #34 ; V0-2c c1..c3 livres, PR #37, #38, #40) sont FUSIONNES ; reste leur deploiement et leurs mesures (voir « V0-2 : deploiement et mesures »), avec les restes de V0-1.

- [ ] **Geste root (deploiement) : creer `/srv/sophia/memoire-ecartee`** sophia:sophia 0700 — NON FAIT. `sudo install -d -o sophia -g sophia -m 0700 /srv/sophia/memoire-ecartee`
  (EXPLOITATION §3 / §3.14). Prealable au geste de liberation D2 (`mv` d'un souvenir ecarte). A faire au deploiement unique
  (decision du 2026-11-22) de #81, #82, #83 (lot « Souvenir invalide au nom valide », fusionne) et #84 (lot Miroir C4, fusionne ; rattache au lot « mesures VM post-deploiement »).
- [ ] **C3 anterieur au lot** (passe hostile 1, refutation de F3) : memoire renommee alors qu'elle n'est pas vide, entre son
  ouverture et le listage, dans `souvenir_present` ; non corrige.
- [ ] **Dettes de testabilite du lot « Souvenir invalide »** : jour du resumer injectable seulement par `cmd.datetime` /
  `cmd.ZoneInfo` ; disparition/remplacement entre listage et lecture injectes en remplacant le module `os` de souvenirs ;
  ordre « oubli puis fuseau » fige par `ETAPES` ; bancs non verifies par mutation (hors mutants ponctuels de regression).
- [ ] **Hypothese de deploiement (lot « Souvenir invalide »)** : le predicat et les relecteurs (`Date.today()` local) ne
  coincident que si la VM reste en Europe/Brussels (mesure 2026-11-22).
- [ ] **Residu accepte (F10, C6)** : a deux fautes, le premier refus de `_longueur` (resumeur) peut differer de celui de
  `valider_souvenir` (ex. recit `5` + position 151 -> `valeur $.positions_sophia[0]` et non `type $.resume`) ; refus de
  toute facon, chemin jamais affiche. Commentaire pose pres de `_longueur`, aucun correctif exige. Source : registre, F10.
- [ ] **Limite connue de la garde d'import (F_SEAL)** : elle ne couvre que les pannes a l'import, pas un
  attribut manquant utilise a l'appel (ex. `fcntl.F_DUPFD_CLOEXEC` journal.py:846,
  `termios.FIONREAD` lecteur_claude_code.py:1899 ; presents sur la VM aujourd'hui). A garder en tete.
- [ ] **Regle de travail durable (manifeste)** : tout nouveau `src/sophia/*`, `tests/*` ou `.md` a la
  racine recoit son entree dans `tests.unites` / `tests.ignorer` de `.claude/project.json`, sinon le
  delta bascule en suite complete (avec message `rattache(s) a aucune unite`). Regle permanente.
- [ ] **Garde d'import : `--python 3.14` flotte sur 3.14.x** alors que la VM est en 3.14.10 ; a epingler
  ou non, a trancher.
- [ ] **A examiner (mesure VM V0-3d2b, point « Observations annexes ») : modules integres du moteur dans
  le `-p` de Sophia** : `cc-plugin-telemetry@builtin` lance `sh` dans le cwd du `-p` et poste vers
  `api/event_logging/v2/batch` malgre la garde « aucun outil » ; chaque `-p` reecrit l'etat du moteur
  dans le config reel (`.credentials.json`, `.claude.json`, `backups/`, `cache/model-catalog/`,
  `plugins/store/`, `sessions/`), non reversible. Le cwd restait vide. A trancher : garde « aucun
  outil » contre processus de module integre ; lot a cadrer.

- **Ecrivain/decideur separe sous un autre compte Unix** — forme DECIDEE le 2026-11-16
  (Q1 (a), registre `/home/aschnt/projets/registres/sophia-capacite-infra.md`), non
  construite : executant deterministe (programme, pas un modele) sous le compte Unix
  `sophia-exec` sur la VM, sudoers etroit, journal ecrit hors du perimetre de rollback
  (dataset NAS dedie) ; NAS par cle d'API restreinte. Se construit en I-1 (voir « Cadrage :
  capacite d'agir sur l'infrastructure »). Reste prealable a **tout outil qui execute du
  code** sur l'infrastructure ; pour l'espace de travail (P1, L2), ce role revient au compte
  `sophia-travail` (2026-12-27, non construit). Raison : la frontiere du 2026-11-09 exclut le code arbitraire
  sous le compte `sophia` (journal substituable, FUSE, ptrace ; `docs/EXPLOITATION.md` §1).
- **Gestes root du deploiement** : §3.1 a §3.4 FAITS le 2026-11-09 ; §3.7 `ptrace_scope` = 1 FAIT
  le 2026-11-09 (decision de la personne ; le 2 ecarte) ; restent : retrait de FUSE
  au compte `sophia` (§3.6, a decider, personne) et confiance du dossier (§3.8 :
  (a) fait le 2026-11-09, (c) chantier de code).
  Gestes de SL4b1a sur la VM : faits le 2026-11-11 (paquet main@cfe4069, §3.2, moteur 2.1.322).
  Commandes : `docs/EXPLOITATION.md` §3. Code de V0-2a livre (PR #1) : aucun prealable de code.
- **Ecarts de deploiement notes a V0-2a** (a mesurer sur la VM) : Python >= 3.14
  sous `/opt/sophia/python` (Debian 13 fournit 3.13.5, confirme ; 3.14.10 pose par uv le 2026-11-09) ; `ptrace_scope=1` n'empeche pas le moteur parent de tracer le
  crochet (§3.7) ; dette de test : le banc root `+a` reel
  (`test_sous_ajout_seul_reel_le_fichier_ne_se_remplace_ni_ne_se_tronque`) saute
  sans root, a executer sur la VM.
- **Retention de la boite d'entree** : aucune, rien ne la vide
  (`docs/EXPLOITATION.md` §4 y renvoie). Politique a decider.
- **Parametre `pages` de `Read` pour les PDF > 10 pages** : refuses aujourd'hui
  (decision de la personne, 2026-11-09) ; ouverture a decider.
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
  (principal sans `agent_id`, crochets sans confiance ; M7 interactif fait le 2026-11-14), M11 (contredit
  l'ensemble ferme : D1 prise, traitee par SL1, fusionne : PR #4), lecture des reglages geres
  (`disableSideloadFlags`). Restent : M8, M9, M10,
  `allowManagedModsOnly`, effet de `claude --version` sur le config dir et sa
  duree, `O_RDWR|O_APPEND` sous `chattr +a`. Liste : `docs/EXPLOITATION.md` §5.
- **Point ouvert PushNotification (mesure du 2026-11-14)** : le telephone affiche « Utilisation de
  PushNotification » en tete de session Remote Control, alors qu'aucun `PreToolUse`/`PostToolUse` n'a ete
  journalise de toute la session. Observe, non explique : outil du modele hors crochets, ou mecanisme du
  moteur ? `PushNotification` est-il dans le `deny` gere (`/etc/claude-code/managed-settings.json`) : non
  verifie. A determiner par la personne sur la VM.
- **Canal de validation humaine** : choisi le 2026-12-27, la carte du moteur (lot L3), sous reserve
  de la mesure au telephone (« Avant L3 »). Jusque-la, toute action a valider est
  refusee (`CanalAbsent`).
- **Confiance du dossier : restes apres SL4a2** (livre, PR #10, 5841117 ; le lot
  lui-meme est archive). Restes ouverts :
  - **Simplifier le geste (a) en 1 clic sur l'app** : a faire apres l'app (D11).
  - **HA8, C3 preexistant, hors SL4a2** : `_exiger_vrai_repertoire` et `_present`
    comptent EACCES comme present ; un parent de run/config non traversable donne
    « pas un repertoire reel » ou « marqueur interdit » au lieu de la vraie cause.
    Correctif : distinguer l'`OSError` de `lstat` (« illisible : <chemin> ») ;
    §3.4 : « root, traversable par le compte, sans ecriture tierce ».
  - **Mesures VM non faites** : forme `sudo -u sophia -i env -C … claude` ; premisse
    « pas de crochets avant confiance en interactif » (mesuree le 2026-11-14) ; cle `projects`
    via lien symbolique.
  - **Contrainte D13** : le moteur exige la cle exacte (sans heritage) pour
    `allow`/`additionalDirectories` du projet, hooks/MCP de frontmatter d'agent et
    `.mcp.json` ; a revoir si le profil en ajoute (aucun aujourd'hui).
  - **Au deploiement d'une autre installation** : `sudo install -d -o sophia -g
    sophia -m 0700 /srv/sophia/run /srv/sophia/config` est dans l'en-tete §3 de
    `docs/EXPLOITATION.md` (rien a faire sur la VM actuelle, deja en place).
  - **Pour SL4b1b** : le profil du Lecteur est ecrit par `preparer_lecteur`/`lancer_lecteur`
    sans la confiance de Sophia (SL4b1b1, livre, PR #12, 0ec8fe1) ; voir l'entree SL4b1b.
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
  precedent, rotation par root. **Rotation INTERDITE** tant que l'outil ci-dessous
  n'existe pas : `docs/EXPLOITATION.md` n'a plus de procedure (retiree a V0-3d2a, fusionne,
  PR #56) et dit pourquoi ; voir le chantier « Outil de rotation root du journal ».
- **Outil de rotation root du journal** — a faire (ouvert a V0-3d2a ; la rotation est
  interdite d'ici la). Conception retenue : `renameat2` `NOREPLACE` vers une archive root,
  creation du neuf + `chattr +a`, puis report des oublis par `sophia-reporter-oublis`. Entree
  (registre sophia-v0-3, passes hostiles de V0-3d2a) :
  - **H1, H5, H6** (C0) : la procedure shell jouee par root dans un repertoire a `sophia`
    ne peut pas garder l'invariant (arret au premier code 3, `mv` en echec suivi d'`install`
    qui detruit le journal, nom d'archive previsible pose par `sophia`) ; a ne pas rejouer en shell.
  - **H9** (prose corrigee, defaut de conception reste) : la brique exige un ancien journal et
    son parent au compte `sophia` (`st_uid != geteuid`) ; une archive root est refusee, et une
    archive au compte se reecrit par ce compte (levier H6) ; l'outil devra changer la brique
    (descripteur ouvert par root, ou empreinte de la derniere ligne relevee par root) ou rouvrir H6.
  - **H8, H10, H11** (C3, defauts connus de `sophia-reporter-oublis`) : H8 une session deja
    presente avec copie restante et cause durable (TYPE, MODE, EPERM) arrete le report des
    sessions absentes triees apres elle, a chaque relance (« relancer jusqu'au code 0 » ne termine pas
    et ajoute une ligne par tour) ; H10 un ancien qui raccourcit entre deux tours rend un
    compte negatif `-m` avec code 0 (refuser un releve non sur-ensemble du precedent) ; H11
    `ecrit` reste faux si la ligne d'une session presente est ecrite sans copie comptee
    (« rien n'est reporte » dit a tort).
  - **Miroir r8** de H8 : une session ABSENTE a refus durable avant la ligne bloque de meme
    les suivantes.
  - **Fenetre recreation -> report** (decision P1, V0-3d2b) : rien en code (rotation
    interdite) ; **exigence pour l'outil** : couper `sophia-resumer` pendant le report, sinon un
    resume lance dans la fenetre ressusciterait un oubli.
  - **Restauration d'un instantane ZFS de la memoire** (decision P2, V0-3d2b) : ramene les
    souvenirs oublies ; **interdite sans report des oublis**, ecrit dans `docs/EXPLOITATION.md` ;
    **procedure a ecrire par le lot de cet outil**.
  - Reparation d'un journal altere non ecrite ; journal sans borne -> ENOSPC sans reparation
    ecrite (a traiter ici).
- **Mise a jour automatique du moteur** (a decider) : le moteur est installe sous
  le compte `sophia`, le lanceur ne la maitrise pas ; les cles lues dans 2.1.319
  sont a revoir a chaque version. **Reste ouvert (2026-11-10)** : les constats « lus »
  ou « mesures » dans 2.1.319 (emplacement des cles managed, `disableSideloadFlags`,
  crochets en `-p`, `onFailure`, etc.) ne sont **pas revalides sur 2.1.321** ; et
  decider de figer ou non la version du moteur sur la VM (**D19 prise le 2026-11-10** :
  `DISABLE_AUTOUPDATER=1` + version exacte attendue, portee par SL4b1a (livre, PR #11, 8c9b5cc) ; moteur 2.1.322
  a la mesure du 2026-11-10). **Constate le 2026-11-10** : le moteur s'est mis a
  jour seul, 2.1.319 -> 2.1.321 (« Update installed »), pendant la mesure (c), donc
  sous le lanceur : la mise a jour est active et les cles lues dans 2.1.319 ne sont
  plus garanties.
- **V0-4 Contradicteur et desaccords** : premiere reponse sans l'avis de
  l'utilisateur, un seul passage critique, avis reformule a la troisieme
  personne, position modifiee seulement sur argument nouveau, journal des
  desaccords.
- **V0-5 Jeu anti-complaisance** : 30 a 60 questions-tests, rejouables avec et
  sans memoire. Condition de sortie de la v0.
- **V0-6 Agenda CalDAV** : serveur MCP audite et version figee (candidat
  `ni-c/caldav-mcp`). **Repris par L4** (2026-12-27) : lecture et ecriture libres sans invite, « oui » avec invite.
  Invitations lues par le Lecteur : a confirmer en L4.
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
  validation humaine par bouton. Substitution, a l'affichage, des references ⟦ref⟧ par le nom reel
  (noms de fichiers du Veilleur, I-1 decision R5), faite par l'interface sans modele, pour que la personne
  voie et approuve les noms sans que le modele les voie (decision du 2026-11-30, registre `sophia-i1`). Notifications Android : Web Push passe par les
  serveurs de Google, contenu chiffre ; a confronter a l'invariant tailnet, ou a
  remplacer par une voie interne. Depend de V0-2 et V0-10.
- [ ] **Analyse d'ergonomie de tous les outils de Sophia** — a faire, NON COMMENCE (demande de la personne, 2026-11-30) :
  la personne ne doit jamais, ou presque, taper de commande particuliere (`sophia-reprendre`, `sophia-deposer`,
  `sophia-resumer`, `sophia-oublier`, la future `sophia-noms --approuver`, gestes de validation...). Pistes a etudier :
  boutons dans une UI (PWA V0-11 ; validation humaine par bouton y est deja prevue), declenchement par la conversation
  avec validation humaine typee, crochets, autres solutions plus fluides — sans affaiblir les invariants (le modele ne
  fait jamais l'action, garde-fous inchangeables par Sophia, texte tiers jamais au modele). Cadrage par `expert-domaine`
  avant tout code ; a articuler avec V0-8 (canal de validation humaine) et V0-11.
- **V0-12 Voix** : dictee et lecture a voix haute dans la PWA, faster-whisper
  sur le PC a GPU et Piper, qualite en francais a mesurer. Depend de V0-11.

### Cadrage : capacite d'agir sur l'infrastructure

- [ ] **I-1 Lecture seule de l'infra (classe d'action A0)** — EN COURS (2026-12-03) ; I-1a fusionne (PR #92) ; I-1b1 (PR #94), I-1b2 (PR #95, e5c2c5a) et I-1c (PR #96, 8a06d07) fusionnes ; prochain sous-lot I-1d ; registre `/home/aschnt/projets/registres/sophia-i1.md` ; etait prevu **juste apres V0-3**
  (Q6 ; la v0 recule d'un lot). Compte executant `sophia-exec` + grammaire A0 (lister,
  stat, du, etat services/pools) sur racines designees + journal hors VM + Veilleur type.
  **Etat (2026-12-03)** : decoupe en sous-lots I-1a..I-1g (une PR chacun, detail au registre `sophia-i1`). **I-1a fusionne (PR #92, 216dc9f).**
  **I-1b fusionne : I-1b1 (PR #94, e8022c2) et I-1b2 (PR #95, e5c2c5a).** I-1c fusionne (PR #96, 8a06d07) ; I-1d..I-1g a faire (ci-dessous).
  **Decisions de la personne du 2026-11-30** : noms de fichiers = references (R5) + noms valides par la personne (liste blanche,
  fichier root) ; racines = datasets NAS en NFS ro ; journal local + tire par le NAS ; declenchement par minuteur et rapport pousse
  en SessionStart. **Q-D (pools/services) non encore posee.**
  **Sous-lots restants (a faire) et ce que chacun herite d'I-1a** :
  - **Residus d'I-1b1 (ouverts)** : PR1 le decodeur ne connait pas les approbations (INV-7 repose sur le canal, a trancher en I-1e) ; PR2 un nom en double
    d'un `lister` d'I-1a fait refuser le rapport entier (NFS non mesure : mesurer ou degrader en perte comptee) ; `decoder_rapport` n'impose pas
    toutes les coherences causes/omis par operation ; un cadre appelant qui detient la cle HMAC n'est pas protege.
  - **I-1d** (point d'entree + fichier root) : CONTRAT EXIGE : le point d'entree ne survit jamais a une interruption (sortie du
    processus), ce qui rend sans objet les fenetres d'au plus 1 fd par interruption d'I-1a. Mesure M-e (montage soft, NAS coupe).
    **Report d'I-1b** : lecture du fichier root et de la cle HMAC (geste root, 0400 sophia-exec, refus si absente) ; garde racine non nfs4
    (mesure M-g proposee) ; `SECTIONS_GARANTIES` = 4 : I-1d peut borner le fichier root a 4 requetes (supprime PR5) ; I-1d ne garde pas la
    cle dans un cadre consignable.
    **Residus d'I-1b2 reportes ici (I-1d, sauf mention)** : creation du repertoire du magasin (geste root : `sophia-exec` 0700, disque local,
    disjoint des racines, hors arbre de `sophia`) ; `anterieur` permanent apres un releve date du futur (la purge ne tourne qu'apres un rangement
    reussi : blocage jusqu'au geste root, meme forme pour corrompu/collision ; eventuel refus d'un releve futur par l'executant) ; drop-in PAM
    couvrant `sudo -u sophia-exec` sans `-i` (INV-13 viole sinon par la commande documentee) ; mesure sur la VM du `tcflush` de `--approuver` sous
    sudo `use_pty` ; stderr de `--approuver` jamais capte au journal (INV-9 ; sudoers sans `log_output`, et I-1c ne journalise jamais ce flux) ;
    budget de temps de l'executant (INV-15 ; ~3 s a 30 fichiers pleins, ~6 s a 60) ; ordre « `ranger_noms` reussi avant publication » et sort du
    rapport sur purge/occupe/anterieur ; procedure d'approbation dans EXPLOITATION avec controle de doublon avant collage (un doublon dans le
    fichier root fait refuser `decoder_noms_approuves` ; `sophia-noms` ne lit pas ce fichier).
    Ne pas relever les bornes de `profondeur` sans re-verifier H2-1. **Decision de la personne du 2026-12-23** : l'executant lit le
    DERNIER instantane ZFS periodique (`.zfs/snapshot/<dernier periodique>`), pas le dataset vivant (resultat coherent, au prix de la
    fraicheur). Q-D (pools/services) reste non posee.
    **Decisions de la personne du 2026-12-03 sur le journal (I-1c, a respecter)** : QP-c1 `sophia-noms` non journalise ; QP-c2 fichier
    0600 sophia-exec, tirage par `sudo -u sophia-exec` (I-1f).
    **Residus d'I-1c pour I-1d** : `cible_ref` (la grammaire admet l'hex d'un nom de 8 o : I-1d passe la ref) ; requete refusee au decodage
    absente du journal si le releve continue (trancher : `refus_depart` du releve entier ou champ neuf par VERSION) ; `racines_conf`/cle :
    si la cle est dans le fichier root hache, la garder hors du fichier hache ; `ATTENTE_VERROU_MAX` (30 s) n'est reel qu'avec une horloge
    monotone, a citer au contrat ; le repertoire du journal suit les liens intermediaires (ancetres non inscriptibles par `sophia`, geste
    root) ; cablage dans l'ordre pre-controle / executer / ecrire / publier ; creation root `install -m 0600` + `chattr +a` et mesure
    `lsattr` ; bancs « autre uid » a couvrir sur la VM.
  - **I-1e** (poussee a Sophia, 3e objet SessionStart), **I-1f** (transport du journal hors VM, apres M-d) : herites du registre ;
    plus : controle de prefixe octet pour octet a chaque tirage (residu INV-8 du zvol) et regle « tirage force avant retour arriere » avant I-2.
  - **I-1g** (services VM puis pools NAS) : Q-D pas encore posee.
  **Populations residuelles d'I-1a acceptees** (registre, « Populations residuelles ») :
  - modification concurrente detectee au mieux seulement : cache d'attributs NFS, horodatage grossier, ancetre renomme ;
  - montage lie du meme FS traverse (`du`) ;
  - au plus 1 fd par interruption asynchrone, `MemoryError`, traceur, multi-fil ;
  - `OSError` avec errno levee par un gestionnaire : comptee comme erreur.
  **Dettes d'I-1a** (registre, « Dettes de testabilite ») : aucune porte de mutation (mutants ponctuels a la main seulement) ;
  r4 (reutilisation d'inode) simule ; dettes `T-rev*` du registre (courses simulees par monkeypatch, bancs d'interruption
  par espion Python) : voir registre.
- [ ] **Mesure M-f (pour I-1e ; ne bloque qu'I-1e)** — a faire : le champ `systemMessage` de la sortie d'un crochet SessionStart
  s'affiche-t-il a la personne SANS entrer dans le contexte du modele, et s'affiche-t-il sous Remote Control (telephone) ?
  Si oui : afficher a la personne les noms nouveaux (ref -> nom) en debut de session, sans que Sophia les voie.
  Verifier aussi la neutralisation des sequences de controle dans `systemMessage`.
  Source : registre `/home/aschnt/projets/registres/sophia-i1.md`, « Decisions de la personne ».
- [ ] **Cadrage §4 (ligne du Veilleur, `docs/cadrage.md`) a reviser apres I-1b** — a faire (n'est plus bloque) : la ligne dit « filtrage ou references : a trancher en I-1 » ;
  a ecrire « references + noms approuves ». I-1b livre par les PR #94 et #95 : l'entree est faisable ; revision de `docs/cadrage.md` pas encore faite.
- [ ] **Memoire v2 : graphe de notes + infra, cadrage** — a faire, NON COMMENCE (demande de la
  personne, 2026-11-19 ; apres V0-3, avec I-1 ; par `expert-domaine`, questions posees a la
  personne une a une ; rien a coder avant le cadrage). Idee : memoire en notes Markdown liees
  (vault lisible/editable dans Obsidian, liens et retroliens), dont des noeuds d'infra
  (machines, services, configs) ; rappel par recherche semantique (plongements + liens du
  graphe) au lieu des 5 souvenirs les plus recents. Constat de depart : la memoire V0-3 (un
  souvenir par conversation, 5 plus recents pousses par SessionStart, 4 Ko, sans recherche)
  ne passe pas a l'echelle. A trancher : (1) rappel = outil de lecture/recherche donne a
  Sophia, alors qu'aujourd'hui elle ne recoit que du pousse (surface nouvelle, cadrage
  securite) ; (2) des notes « sur la personne » rapprochent du profil exclu par Q1/Q6 (anti
  chambre d'echo) : redessiner la frontiere ; (3) qui ecrit le vault (Sophia, la personne, les
  deux avec validation) ; (4) noeuds d'infra generes depuis l'etat reel (inventaire, configs
  lues a la source), pas ecrits a la main, sinon derive ; (5) devenir des souvenirs V0-3
  (migration ou coexistence).
- [ ] **I-2 Snapshot ZFS + ecriture reversible A1** sur un dataset dedie, en P3 — a faire
  apres I-1. Prealables : scinder l'acces SSH NAS actuel (`claude_cli`, equivalent root),
  mesure M-a.
- [ ] **I-3 Bac a sable et recettes d'installation (A4)** — a faire apres I-2. Prealable :
  mesure M-b. Puis A2, A5, cibles hors ZFS (v3).
- [ ] **M-a (personne, geste NAS)** : sur TrueNAS 25.04, une cle d'API a role restreint
  peut-elle `pool.snapshot.create` sans delete ni rollback ? Si non : SSH dedie + `sudo zfs`
  limite (Q8 (b)). Avant I-2.
- [ ] **M-b (personne, geste NAS)** : clone de zvol pour le bac a sable de l'Explorateur —
  temps et espace mesures. Avant I-3.
- Non couvert par le cadrage, a reprendre : espace du pool pour la retention >= 30 j,
  inventaire du parc.

### Autres

- [ ] **`journal.py` `_ouvrir_prive`** (zone du manifeste ; a traiter en lot propre) : fuit le fd du fichier si la fermeture du repertoire echoue (meme defaut corrige dans `executant_journal.py` en I-1c).
- [ ] **`tests/conftest.py` `rouvrir_arbre` recursif** (C6, constate a I-1a) : deborde au-dela d'~950 niveaux ; a rendre iteratif si d'autres bancs profonds arrivent.
- [ ] **SF-B (C3, preexistant, hors lot)** : crochet signale par un processus de meme uid (SIGINT en rafale, demarrage < 50 ms, SIGTERM/SIGHUP/SIGKILL) -> code != 2 = outil permis sur PreToolUse ; non fermable dans le crochet ; le moteur lance les crochets detaches, sans tty. Source : registre.
- [ ] **`lecteur_claude_code.py`** (`signal.pthread_sigmask(SIG_BLOCK, valid_signals())` dans la fonction qui pose le masque) : wrapper public alors que la docstring raisonne sur l'appel C `_signal.pthread_sigmask` (meme classe que H2-1) ; non analyse.
- [ ] **Residu `attrape` de `_terminer`** : un finaliseur Python libere dans `main` lui-meme (POP_EXCEPT dans le `try`) peut tracer apres SIGINT (51/100 en synthetique) ; non atteint par les 5 commandes. Non promis par la docstring.
- [ ] **SF-D (C3, preexistant)** : `depot._sortir` sur stderr non bloquant plein -> message tronque sans marqueur (le code de sortie porte l'echec).
- [ ] Optionnel : repros `hostile2/premasque.py` et `hostile2/emfile.py` (registre `repros-sigint-terminer/`) obsoletes, ils patchent `_flux_perdu` supprime.
- [ ] **Herites C3 du lot « SIGINT annonce et fermeture » (decision de la personne : au suivi, hors lot)** : SF-1 `reprise._rendre` :
  MemoryError/TypeError/UnicodeEncodeError -> « interrompu, rapport peut-etre rendu » ; SF-2 tout non-OSError dit « indisponible /
  non liste » meme apres un write partiel (resumer, oubli, declenchement) ; SF-4 `reporter_oublis` (`_executer`, branche
  `_annoncer` en Exception) : l'alerte « le contenu survit sous un autre nom » est perdue ; SF-5 `sophia-deposer` : SIGINT apres
  le retour d'`_annoncer` et avant le vidage -> « sophia-deposer : interrompu » seul (decision PA3-2, pas de masque).
  Source : registre, « Relecture echecs silencieux » et « Decisions de la personne apres passe hostile 1 ».
  Note : SystemExit recoit aussi les messages « interrompu / peut-etre » (verrouille par bancs, accepte).
- [ ] **Residu F3 / heritage S3 (hors lot)** : apres un lien reussi, si la fermeture du temporaire ou le `fsync` du
  repertoire echoue et que le retrait (`unlink`) echoue aussi, le nom reste publie alors que l'appelant recoit `ECRITURE`
  (documente dans `magasin._lier_sortie`, « heritage, non corrige ici »). R7 (fermeture `os.close` en `finally`) aussi.
- [ ] **Decision a la personne : `os.access(W_OK)` sur la memoire dans `sophia-resumer` AVANT l'appel au modele** (source : registre `sophia-restes-v0-3e2`) : memoire en 0500, le resume est paye puis perdu (`ECRITURE` errno 13 apres le modele). EXPLOITATION §2.5 dit « au suivi, decision de la personne » : cette entree en est le suivi. Non decide, non commence.
- [ ] **Residu H2-1 (C5, source : registre `sophia-restes-v0-3e2`)** : fenetre de renommage/lien d'un composant du cwd entre le dernier controle et le premier `getcwd` du moteur apres exec (resumeur, Lecteur, lanceur), par root ou le compte ; un `fchdir` ne la fermerait pas. Documente en EXPLOITATION §2.5.
- [ ] **Residu H1-3 (C6, choix documente ; source : registre `sophia-restes-v0-3e2`)** : une locale UTF-8 sans `.jeu` (ex. `LC_ALL=hi_IN`) est refusee.
- [ ] **EF-2 (C5, preexistant, commit 5df7211 ; source : registre `sophia-residus`)** : `reporter_oublis.main` (`except BaseException`) dit « interrompu, des oublis ont pu etre reportes, relancer » pour des echecs qui ne sont pas des interruptions (ex. `OSError` du `os.close` de `journal.ecrire`). Code 1, non silencieux, mais cause illisible et mot faux. Non corrige.
- [ ] **RN-5 (C6 ; source : registre `sophia-residus`)** : `reporter_oublis._journaliser` duplique `oubli._journaliser` (hors `ecrire`) et importe un nom prive (`_LigneNonConstruite`) ; a une injection pres (passer `ecrire`). Non bloquant.
- [ ] **EF-1 (C6, accepte ; source : registre `sophia-residus`)** : la cause de « ligne d'oubli non construite » (horloge qui leve, `t` hors grammaire, `ValueError` de `Entree`) est jetee deux fois dans `reporter_oublis` ; meme motif que `oubli._executer`. Code 1, message, rien ecrit, verrou rendu.
- [ ] **H1-5 (C6, flaky preexistant, hors delta ; source : registre `sophia-residus`)** : les bancs SIGINT en sous-processus heritent de l'etat SIGINT de pytest (`subprocess` ne le restaure pas) et echouent si la suite est lancee avec SIGINT ignore ou masque (ex. `cmd &` depuis un shell non interactif) : `test_reprise.py::test_16_sigint_reel_pendant_la_lecture_rend_un_essai_compte`, `test_depot.py::test_h1_sigint_pendant_le_depot_sort_a_un_sans_reste` (~60 mentions de SIGINT dans `tests/`). Rouge bruyant, pas un mensonge. Correctif : fixture de session `autouse` dans `tests/conftest.py` qui pose `default_int_handler`, demasque SIGINT, restaure a la fin (ou echoue tout de suite).
- [ ] **Dettes de testabilite du lot « Résidus » (testeur R-b ; source : registre `sophia-residus`)** : l'ordre « interpreteur juge apres la frontiere » au Lecteur n'est garde que par 2 cas de banc (pas de mutation a une ligne) ; le chemin `argument` du resumeur n'est atteignable qu'en remplacant `charger_agents` ; avertissement preexistant `PytestRemovedIn10Warning` de `test_d4_mode_auto_prime_sur_des_definitions_invalides` (parametrize sur `zip`).
- [ ] **Detail `locale` du refus d'encodage (source : registre `sophia-residus`)** : `encodage locale` ne dit pas laquelle des variables de locale (`_VARIABLES_DE_LOCALE`) est en cause ; ne pas ajouter son nom au message (invariant sans nom ni valeur).
- Atelier : construire une porte de mutation (aucune dans `.claude/project.json` ; V0-3e1 : toutes les
  passes adverses du lot ont note « porte : aucune », cibles `_rendre_memoire`, `_debut`, `journal._coherente` ;
  les bancs de V0-2a et de V0-2b1 ne sont pas verifies par mutation, hors retraits
  manuels de correctif par T6 et par le testeur de V0-2b1). Les `zones_de_risque` sont
  portees par V0-2a (neuf modules, validees par la personne le 2026-11-08),
  fusionnees dans `main` (PR #1).

- **Outillage atelier** : `atelier-tests.py delta -- <fichiers>` ajoute les chemins a la cible au lieu de filtrer (constat V0-2c1).
- **Outillage atelier : deux passages simultanes de `atelier-tests.py` partagent `tests-delta.log`** (constat V0-3b) : (reconstate 2026-11-22) ils s'ecrasent mutuellement et le verdict devient faux (« PASS ... 1 echec », exit 0). Ne pas lancer deux passages en parallele ; correctif d'outillage non commence. (Dette `tests.unites` trop large : voir plus bas, deja inscrite ; a V0-3b le delta a couru toute la suite, 8390 bancs, 234 s.)
- **Outillage atelier (a remonter a l'atelier, hors depot ; constats du lot « Resume trop long », 2026-11-21)** :
  (a) un `arch.tmp` cree a la racine par la porte elle-meme fait basculer le delta en COMPLET a chaque passage ;
  (b) un passage a rendu `TESTS delta : PASS — 10671 reussis, 10 echec(s)` puis `PORTE pre-commit : PASS` malgre des echecs
  (passage concurrent d'une edition des bancs, 2026-11-21 02:06 ; meme famille que le partage de `tests-delta.log` ci-dessus).
- **Managed lu seulement sous le nom `managed-settings.json`** : que le moteur ne lise
  que ce nom (pas de `managed-settings.d/` ni autre) n'est **pas verifie**, la procedure
  §3.2 le suppose (prose bornee dans `docs/EXPLOITATION.md`).

- **(Q8) Commande pour la personne : lire un texte du magasin par sa reference `ref_*`** (hors 2b2b ; non commence).
- **Archive / rotation des anciennes sorties** avant 10 000 entrees (`TROP_ENTREES` : rien rendu au-dela) ; non commence.
- **Hors lot (V0-3d1)** : `/srv/sophia/config/.sophia-jeton` absent sur la VM (auth par les
  identifiants du config dir).
- [ ] **Decision : garde permanent contre les fd fermes par le GC entre bancs** (sonde mesuree ~7,7 ms/banc, ~70 s
  sur la suite) : un banc, une option de CI, ou rien. A la decision de la personne.
- [ ] **Banc instable en CI (residu seul ; correctifs livres, PR #71 fusionnee, fea30b1) : `tests/test_arrets_du_terminal.py::test_ctrl_z_pendant_le_vidage_n_arrete_qu_apres_la_liberation_de_rl[sophia-reprendre]`** (constat 2026-11-20, CI run 44714007463 de la PR #70) — `AssertionError: moniteur sans pid` a la l.187 (`_sonder(fichier_pid.exists)`) : le fichier `pid` du moniteur lance en pty n'apparait pas dans le delai de `_sonder` sur un runner lent (job 6m29 contre 4m24 au run vert precedent, meme branche ; Python 3.14.10). Vert en local et au run precedent. Sans lien avec le lot de la PR #70.
  - [ ] **Residu ouvert, non explique** : message `jamais arrete apres le vidage` (SIGTSTP en attente mais aucun arret apres levee du masque ; etat `?`, moniteur mort rc=0), apparu seulement pendant une suite complete concurrente sur la machine (10 rouges sur 20). Hypothese non demontree : SIGCONT d'un tiers. Le diagnostic (`pid.reprises`) dira la cause au prochain rouge. A surveiller en CI ; ne pas archiver tant qu'il n'est pas tranche.
- [ ] **Residu du banc des ecrivains continus (lot « Banc ecrivains et fuite de fd », fusionne, PR #81, 9b8c529)** : sur CI tres lente, un appel sans aucune ligne ecrite pendant l'appel saute au lieu d'echouer (seulement si la duree est dans la borne) ; et la non-famine reste indiscernable d'un CPU tres sature (marge `ATTENTE_VERROU_S / 2`). A surveiller en CI.
- [ ] **Residu accepte par la personne (lot « Balayage des .settings-* orphelins », fusionne, PR #82)** : une copie que le compte nommerait lui-meme `.sophia-settings-<8 car.>` serait retiree par le balayage.
- [ ] **R1 (lot « Balayage des .settings-* orphelins », fusionne, PR #82)** : l'absence d'ecriture `.sophia-settings*` par le moteur n'est etablie que statiquement (binaire 2.1.322 sur la VM, 2.1.330 en local) ; mesure dynamique (strace/inotify) non faite.
- [ ] **Verrou du config dir (lot « Balayage des .settings-* orphelins », fusionne, PR #82)** : il couvre `_remplacer_profil` (tenue mediane 13 ms mesuree sur btrfs) ; famine possible seulement en boucle chaude (sondage non equitable, PA1). A surveiller.
- [ ] **Retraits muets possibles (lot « Balayage des .settings-* orphelins », fusionne, PR #82 ; PA2-1, documente)** : sur interruption, stderr indisponible ou SIGKILL, un retrait peut ne laisser aucune ligne.
- [ ] **Dette (lot « Balayage des .settings-* orphelins », fusionne, PR #82)** : pas de porte de mutation ; bancs K1-K4 et D1-D3 non verifies par mutation.
- [ ] **Geste root §3.15 a poser sur la VM** (drop-in `Defaults>sophia pam_service=sudo-i`, EXPLOITATION §3.15) — A FAIRE, geste de la personne ; ferme C2 (gel `cgroup.freeze`). Source : registre `sophia-cgroup-i`.
- [ ] **Idee ouverte (lot cgroup)** : option (b), garde dans le code de `sophia-deposer` (defense en profondeur) ; non retenue par la personne, possible plus tard.
- [ ] **F2 errno (classement des errno ; source : registre `sophia-v0-3`, passe 2)** : sur ext4 (FS de `/srv/sophia`), `link`
  vers un repertoire retire rend `ENOENT` (F2 juste pour `link`), mais `O_TMPFILE` dans un repertoire retire rend `EPERM`
  (tmpfs : reussit) ; `open O_CREAT` et `mkdir` : `ENOENT`. A verser au classement F2 (expert).
- [ ] **Constat P-1 b (source : registre `sophia-v0-3`, passe 2)** : la requete `-p` du profil sophia ne porte aucun outil,
  pas meme `Agent` (`tools` = `[]`) : non discriminant pour l'interactif (B5 `PushNotification` y compris) ; a revoir en P-1 b.
## Bloque

- Taches planifiees : bloquees tant que les conditions d'Anthropic sur l'usage
  automatise de Claude Code sur abonnement ne sont pas verifiees
  (`docs/cadrage.md` §9).
