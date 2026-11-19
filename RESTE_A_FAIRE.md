# Reste a faire — sophia

> Mis a jour le 2026-11-19 (main@fd7043f). **Etat present** : V0-3 EN COURS ; V0-3b, c, d1, d2a, d2b, e1, f1, f2
> fusionnes, **aucun deploye** ; V0-3a clos. V0-3d deployable (correctif F_SEAL fusionne, PR #60), rien n'est
> deploye. **Lot en cours : V0-3e2** (rendu + lanceur ; code ecrit, teste, relu, commite (24ca5d9), **NON fusionne** ;
> branche `v0-3e2-rendu-lanceur` ; **PR #64 brouillon jusqu'a `/compact` et Remote Control** ; CI de la PR #64 VERTE sur 05d2e67 apres 2 runs rouges (correctif de tests seuls, SUCCESS, CLEAN, 2026-11-19), puis ec800fb pousse, pre-commit et pre-push verts 10536/0).
> **Mesure VM faite le 2026-11-19** (presence, ordre, argv, separation : EXPLOITATION §3.12/hook `--memoire`) ; **la VM porte la
> branche V0-3e2 @05d2e67 (non fusionnee)**, `valeurs_et_style.md` pose (gabarit). **Il bloque encore la fusion** : `/compact`
> et Remote Control, non mesures (quota hebdomadaire epuise, remise a zero vendredi 2026-11-20 18:59 Europe/Brussels).
> Separation des deux contextes (ligne vide, ordre variable) : ACCEPTEE, decision de la personne 2026-11-19. Chantier
> « Outil de rotation root du journal » ouvert : rotation du journal INTERDITE d'ici la. V0-2 : code
> entierement fusionne (PR #1 a #40), non deploye pour SL4b2b..f, SL5a, SL5b1, SL5b2, c1..c3 ; **la VM est a
> main@a0b042d** (moteur 2.1.322 ; managed inchange, 6365e908...). Miroir F2 (`DISABLE_AUTOUPDATER` dans
> managed) : a la personne. Reste aussi `re._cache` (lot a part).
>
> Convention : ce fichier ne porte **que l'ouvert**. Une entree terminee,
> **validee et fusionnee** part dans `RESTE_A_FAIRE.archive.md`, par ajout en
> fin de fichier (`cat >>`), rayee `~~texte~~ ✅ **fait** (AAAA-MM-JJ)` — et
> sort d'ici dans le meme geste. L'archive ne se relit pas par defaut.
> Une entree ne doit jamais decrire un etat faux. Verifier dans le code
> avant d'ecrire ici — ce fichier peut etre perime.

## En cours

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
  - **V0-3d** resumeur + `sophia-resumer`, decoupe en d1 / d2a / d2b (b, c, d1, d2a et d2b fusionnes, non deployes). **V0-3e**
    reinjection, **decoupee en e1 (fusionne, PR #62, non deploye) / e2** (voir « Restes ouverts de V0-3 »). **V0-3f** : f1 (valeurs/style hors paquet) et f2 (`sophia-oublier`)
    fusionnes.
    - **V0-3d2a** (oubli anticipe) : PR #56 (638a955, 2026-11-17) integree a main, **non deploye** ; entree
      archivee. L'attente du verrou memoire (10 s) a ete mesuree sur la VM le 2026-11-18 : ~0,5 s
      avec une fenetre de 4 Mio (voir d2b). Rotation du journal INTERDITE : voir le chantier « Outil de
      rotation root du journal » (section A faire), inchange.
    - **V0-3d2b** (commande `sophia-resumer`) : PR #58 (2e874d4, 2026-11-18) integree a main, **NON DEPLOYE** ;
      entree archivee. **Le code ne s'importait pas sur le Python de la VM : correctif F_SEAL
      fusionne (PR #60, 48f3827), non deploye ; son deploiement rejoint celui de V0-3d.** Reste ouvert :
      - **(a) Mesures VM restantes**, a relancer apres le deploiement de V0-3d (correctif F_SEAL inclus) **et** apres le
        2026-11-20 19:00 (limite hebdomadaire du compte sophia : 429, 0 jeton) : bout en bout `sophia-resumer`
        code 0 avec souvenir ecrit ; depot git a marqueur en ancetre du cwd avec/sans
        `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS` (la detection du depot est mesuree, la presence du
        gitStatus dans le prompt ne s'observe que par la reponse du modele) ; `ultracode` dans un
        tour (init identique avec/sans, effet sur le tour non mesure). **`CLAUDE_MDS` : geste de la
        personne** (poser un marqueur dans `/srv/sophia/config/CLAUDE.md`, puis separement
        `/etc/claude-code/CLAUDE.md`, un agent de mesure lance un `-p` avec/sans la variable, la
        personne retire les fichiers ; procedure au registre sophia-v0-3, « Mesures VM V0-3d2b »,
        « Gestes proposes a la personne » ; `_ouvrir_config` refuse deja un `config_dir/CLAUDE.md`,
        la mesure ne vaut que pour la ceinture).
      - **(b) Nettoyage par la personne** des deux repertoires vides (0775) de d1 sous
        `/srv/sophia/config/projects/` (origine etablie : mesures VM de d1 sans
        `CLAUDE_CODE_DISABLE_AUTO_MEMORY` ; `sophia-resumer` n'en cree pas) :
        `sudo -u sophia rmdir /srv/sophia/config/projects/-tmp-tmp-2m7GQTf50N-cwd/memory
        /srv/sophia/config/projects/-tmp-tmp-2m7GQTf50N-cwd
        /srv/sophia/config/projects/-tmp-mesL12-EJzE1J-cwd/memory
        /srv/sophia/config/projects/-tmp-mesL12-EJzE1J-cwd`.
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
  - **Restes de V0-3c** (V0-3c fusionne, PR #51, main@40255f6 ; non deploye) :
    - **Dette d'outillage** : la carte `tests.unites` ne rattache pas les gardes transversales (ex. `tests/test_definitions_neutres.py`, liste des adaptateurs) a un nouveau module : faux negatif du delta vu au pre-push de V0-3c.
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
  - **Restes de V0-3f2** (fusionne, PR #46, dfb32a3 ; non deploye) :
    - **O1** : la liste d'oubli (journal) et l'oubli anticipe sont fusionnes en V0-3d2a (PR #56, non
      deploye) ; la consultation par le resumeur date de d2b (PR #58, non deploye ; residu de
      resurrection : un souvenir oublie peut etre recree par un resumeur ancien tant que d2b n'est pas deploye).
    - **(personne, geste)** effacement reel : snapshots du NAS a purger (`docs/EXPLOITATION.md`
      §3.13) ; l'oubli du code ne retire pas les copies de snapshot.
    - Residus declares : lien pose entre `stat` et `unlink` non signale ; avertissement emis
      meme si le journal echoue ensuite ; attribut `a`, i/a de copie, LSM -> `non_retire` apres
      la ligne ; un `relire_souvenirs` deja ouvert peut rendre la copie apres code 0 ;
      `ecrire_souvenir` concurrent apres la derniere relecture non detecte.
    - Non prouve : copie d'un autre proprietaire, vrais SIGTERM/SIGHUP, stdout reellement ferme,
      priorite des refus combines ; aucune passe de mutation.
  - **Restes de V0-3f1** (fusionne, PR #44, bdda8d0 ; non deploye) :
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
    - **Prealable de la mesure VM de V0-3e2** : FAIT le 2026-11-19. `/srv/sophia/memoire` et `/srv/sophia/resumeur`
      (2026-11-18), `/srv/sophia/valeurs_et_style.md` (gabarit, aschnt:sophia 0640) et roue de la branche (git archive
      05d2e67, `uv build --wheel`, dans `/opt/sophia/venv`) sont en place ; la VM porte donc V0-3e2 @05d2e67, NON fusionne.
    - **V0-3d2b** (commande `sophia-resumer`) : PR #58 (2e874d4, 2026-11-18) integree a main, **NON DEPLOYE** ;
      entree archivee. **Le code ne s'importait pas sur le Python de la VM : correctif F_SEAL
      fusionne (PR #60, 48f3827), non deploye ; son deploiement rejoint celui de V0-3d.** Reste ouvert :
      - **(a) Mesures VM restantes**, a relancer apres le deploiement de V0-3d (correctif F_SEAL inclus) **et** apres le
        2026-11-20 19:00 (limite hebdomadaire du compte sophia : 429, 0 jeton) : bout en bout `sophia-resumer`
        code 0 avec souvenir ecrit ; depot git a marqueur en ancetre du cwd avec/sans
        `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS` (la detection du depot est mesuree, la presence du
        gitStatus dans le prompt ne s'observe que par la reponse du modele) ; `ultracode` dans un
        tour (init identique avec/sans, effet sur le tour non mesure). **`CLAUDE_MDS` : geste de la
        personne** (poser un marqueur dans `/srv/sophia/config/CLAUDE.md`, puis separement
        `/etc/claude-code/CLAUDE.md`, un agent de mesure lance un `-p` avec/sans la variable, la
        personne retire les fichiers ; procedure au registre sophia-v0-3, « Mesures VM V0-3d2b »,
        « Gestes proposes a la personne » ; `_ouvrir_config` refuse deja un `config_dir/CLAUDE.md`,
        la mesure ne vaut que pour la ceinture).
      - **(b) Nettoyage par la personne** des deux repertoires vides (0775) de d1 sous
        `/srv/sophia/config/projects/` (origine etablie : mesures VM de d1 sans
        `CLAUDE_CODE_DISABLE_AUTO_MEMORY` ; `sophia-resumer` n'en cree pas) :
        `sudo -u sophia rmdir /srv/sophia/config/projects/-tmp-tmp-2m7GQTf50N-cwd/memory
        /srv/sophia/config/projects/-tmp-tmp-2m7GQTf50N-cwd
        /srv/sophia/config/projects/-tmp-mesL12-EJzE1J-cwd/memory
        /srv/sophia/config/projects/-tmp-mesL12-EJzE1J-cwd`.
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
  - **Restes de V0-3c** (V0-3c fusionne, PR #51, main@40255f6 ; non deploye) :
    - **Dette d'outillage** : la carte `tests.unites` ne rattache pas les gardes transversales (ex. `tests/test_definitions_neutres.py`, liste des adaptateurs) a un nouveau module : faux negatif du delta vu au pre-push de V0-3c.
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
  - **Restes de V0-3f2** (fusionne, PR #46, dfb32a3 ; non deploye) :
    - **O1** : la liste d'oubli (journal) et l'oubli anticipe sont fusionnes en V0-3d2a (PR #56, non
      deploye) ; la consultation par le resumeur date de d2b (PR #58, non deploye ; residu de
      resurrection : un souvenir oublie peut etre recree par un resumeur ancien tant que d2b n'est pas deploye).
    - **(personne, geste)** effacement reel : snapshots du NAS a purger (`docs/EXPLOITATION.md`
      §3.13) ; l'oubli du code ne retire pas les copies de snapshot.
    - Residus declares : lien pose entre `stat` et `unlink` non signale ; avertissement emis
      meme si le journal echoue ensuite ; attribut `a`, i/a de copie, LSM -> `non_retire` apres
      la ligne ; un `relire_souvenirs` deja ouvert peut rendre la copie apres code 0 ;
      `ecrire_souvenir` concurrent apres la derniere relecture non detecte.
    - Non prouve : copie d'un autre proprietaire, vrais SIGTERM/SIGHUP, stdout reellement ferme,
      priorite des refus combines ; aucune passe de mutation.
  - **Restes de V0-3f1** (fusionne, PR #44, bdda8d0 ; non deploye) :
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
    - **Prealable de la mesure VM de V0-3e2** (constate le 2026-11-19) : les gestes root « creer `/srv/sophia/memoire` » et
      « creer `/srv/sophia/resumeur` » (§3.14) sont FAITS le 2026-11-18 (sophia:sophia 0700, vides). Reste, dans l'ordre :
      (1) poser `/srv/sophia/valeurs_et_style.md` (§3.12, non fait), (2) deployer la roue de la branche sur la VM
      (elle porte main@a0b042d, sans les points d'entree `sophia-oublier`/`sophia-resumer`), (3) la mesure des deux hooks.
    - **V0-3d2b** (fusionne, PR #58, 2e874d4 ; non deploye) : `sophia-resumer` appelle `ecrire_souvenir` et
      n'arme aucune alarme (SIGALRM) : la fenetre post-link reste a revoir si une alarme est
      ajoutee ; course PRESENT entre deux dates resolue en doublon : deux resumes simultanes de la
      meme session sont documentes (EXPLOITATION §3.14, Limites connues), a mesurer en vrais
      processus sur la VM (non mesure).
    - **V0-3e1** (fusionne, PR #62, c8483e0 ; **non deploye**, son deploiement rejoint celui de V0-3d ; aucun hook
      ne porte encore `--memoire`) : residus declares (EXPLOITATION, bloc `--memoire`) : N1 (echeance 2 s contre
      verrou du journal, deux hooks concurrents : silence possible), N3 (errno perdu, `memoire_panne` unique), K4
      (perte marginale d'un souvenir de cout echappe dans (3851, ~3854]), `Souvenir` fabrique par
      `object.__new__` non revalide par `ecrire_souvenir` (C3, non atteint par `src`).
    - **V0-3e2, CI rouge puis verte (2026-11-19)** : les 2 premiers runs de la PR #64 ont echoue sur
      `tests/test_resumer.py::test_un_oubli_au_bout_d_une_fenetre_pleine_est_vu` (« descripteur laisse ouvert »).
      Cause : `tests/test_quarantaine.py::test_b13_verrou_tenu_par_un_autre_processus_refuse` ne fermait pas
      `detenteur.stdout` (Popen PIPE) ; le tube, retenu par un cycle `pytest.raises`/cadre, etait ferme par le GC
      au milieu d'un banc ulterieur ; les bancs ajoutes par V0-3e2 ont deplace le moment du GC. Correctif tests
      seuls, commite (05d2e67) : fermeture du tube, `gc.collect()` avant chaque instantane « avant » de
      `/proc/self/fd` (14 fichiers de tests), fixture `append_sur` a fermeture deterministe. Pas de `gc.collect()`
      avant « apres », volontairement (ne pas masquer une fuite de production). **CI relancee : VERTE sur 05d2e67 (SUCCESS, CLEAN, 2026-11-19)**, puis ec800fb pousse (pre-commit et pre-push verts, 10536/0).
    - **V0-3e2** (rendu + lanceur) : **EN COURS, code ecrit, teste, relu et commite (24ca5d9, correctif de tests 05d2e67), NON fusionne** (branche
      `v0-3e2-rendu-lanceur`, base main@30c4901) ; **PR #64 BROUILLON**. **Mesure VM des deux hooks faite le 2026-11-19**
      (3 lancements `--memoire`, moteur 2.1.322, managed inchange) : deux hooks distincts (pas de fusion d'argv), deux contextes
      presents ; ordre NON stable (1 run memoire puis sorties, 2 runs l'inverse) ; separation par une ligne vide, chaque bloc garde
      son en-tete et sa ligne de comptes (la crainte de concatenation sans delimiteur ne se realise pas) ; memoire vide : en-tete
      et comptes injectes quand meme. **Reste, avant de sortir du brouillon** : `/compact` (reinjection `SessionStart compact`,
      poids double) et Remote Control, a mesurer apres le 2026-11-20 18:59 (quota). **Separation par
      ligne vide + ordre variable : ACCEPTEE telle quelle, decision de la personne 2026-11-19** (chaque bloc est autoporte ; aucun separateur a ajouter ; l'ordre des souvenirs dans le bloc memoire reste celui du code, plus recents d'abord). Quatre passes hostiles (budget 3 annonce, depassement accepte par la
      personne ; echelle C3, C3, C2, C5 : declin, clos). Porte pre-commit : 10536 verts, 0 rouge.
      **Livre sur la branche** : `rendre_hooks(memoire=...)` (second hook `SessionStart`, apres celui des
      sorties, argv `--memoire`), propage par `rendre_settings_projet` et `rendre_profil` ; lanceur :
      `--memoire PATH` | `--sans-memoire`, exactement un requis (`--sans-memoire` = aucun hook) ; `sonder_memoire`
      avec gardes B9 (disjonction de huit interdits, par le texte puis par l'identite) et `_exiger_parent_sur`
      (parent non remplacable) ; refus `$` ; avertissement stderr sur `DOUBLON` seul (Q-E) ; frontiere UTF-8
      unique de ce qui atteint le moteur (argv, environnement, fichiers rendus) ; refus d'encodage des
      fichiers non UTF-8 (`_exiger_encodage_utf8`) et d'une locale transmise non UTF-8 ; controle du cwd
      apres `fchdir` (`_exiger_courant_designe`) ; descripteurs 0/1/2 rouverts sur `/dev/null` s'ils sont
      fermes ; refus habituel (echec ferme) de PermissionRequest/PreToolUse/ConfigChange sous `--memoire`.
      Decisions de la personne : **Q-E oui** (DOUBLON seul, code de sortie inchange, aucun nom/date/session
      dans le message) ; **Q-F non** (la relecture ne filtre pas par `sessions_oubliees`, a rouvrir avec l'outil
      de rotation).
      **Ce qui bloque la fusion** : (1) mesure VM des deux hooks SessionStart : presence des deux, ordre (3
      essais), fusion d'argv, `/compact`, RC, (separation des deux `additionalContext` : mesuree et acceptee) ; (2) prealable de la personne : (a) poser
      `/srv/sophia/valeurs_et_style.md` (§3.12), (b) deployer la roue de la branche (`/srv/sophia/memoire` existe deja). Residus documentes : EXPLOITATION §2.5 (frontiere UTF-8, fenetre
      `getcwd` -> `execve`, recouvrement de montage apres `fchdir` par root seul, refus de locales plus
      strictes que necessaire : `LC_ALL=UTF-8`, noms sans `.jeu`) et §1.
      **Incident passe 2** : session du moteur ouverte par erreur, reste efface sur accord de la personne.
    - **Q-C `RESUME_MAX`** (2000 aujourd'hui) : **en attente** d'une mesure de 3 a 5 vrais souvenirs sur la
      VM (apres 2026-11-20 19:00 et deploiement F_SEAL) ; decision avant le premier souvenir reel deploye.
      Elle ne regle plus K1 (ferme par `RENDU_MAX`) mais le nombre de souvenirs injectes (rec. 800 ; garder
      2000 defendable si mediane <= 1300 o). Effet connu a traiter avec elle : un resume trop long (~620
      car. accentues + positions) est refuse `TROP_LONG` **apres** l'appel paye au modele, le schema du
      resumeur ignorant la borne totale.
    - **Dette** : `_publier` (souvenirs.py) duplique `magasin._lier_sortie` (~45 lignes) pour
      garder l'errno ; a factoriser (faire rendre l'errno par `magasin`).
    - **Non mesure** : `st_nlink` apres `rmdir` sur le systeme de fichiers de la VM
      (mesure sur tmpfs seulement ; le `lstat` du chemin couvre le cas absent).
    - Zone de risque `souvenirs.py` a declarer au manifeste ; grammaire du `session_id` source
      a confirmer sur la VM ; `ecrire_souvenir` sans controle `MEMOIRE_RETIREE`.

- **V0-2 : deploiement et mesures** — code entierement dans main (PR #1 a #40), reste le deploiement, les
  gestes et les mesures. Garde-fous, gestes root et maintenance : `docs/EXPLOITATION.md`.
  Dans main, **NON deployes** : SL4b2b..f (PR #20, #22, #23, #25, #26, #28), SL5a (PR #30), SL5b1 (PR #32),
  SL5b2 (PR #34), V0-2c c1 (PR #37), c2 (PR #38), c3 (PR #40) ; la VM reste a main@a0b042d (en-tete).
  Ouvert (audit exterieur du 2026-11-18, ce qui suit le detaille) : deploiement groupe ; gestes root §3.10
  (avant le 1er vidage), §3.11 (jeton, facultatif), SL4b2f (`sophia-deposer` vide la boite) ; mesures cgroup,
  V8, D2, M-J1..M-J3, M-S1, `st_nlink` apres `rmdir` ; claude-security non lance sur c1, c2, c3 ; mutation de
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
        l'echeance de 2 s avec 1 Mio de `{}` non mesuree sur la VM ; `_jeu_par_defaut`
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
      (0e10b20), **e** PR #26 (merge 2559f9a), **f** PR #28 (merge 176fb02) : b..f non
      deployes (VM a main@a0b042d). claude-security FAIT le 2026-11-13 sur l'ensemble de SL4b2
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
      - **Residuels de SL4b2e** (lot fusionne, PR #26, 2559f9a ; non deploye) :
        - **acceptes** : E4 (horloge geometrique) ; KeyboardInterrupt asynchrone avant le
          `try`/`finally` et dans le `finally` avant `os.close` de `reprise.py`, et entre
          `prendre_verrou` et le `try` de `_revalider` (`preparer_lecteur`, `lecteur_claude_code.py`) :
          « interrompu » part verrou tenu, rl tombe a la sortie du processus, effet durable
          seulement si stderr bloque ; S5 (SIGINT apres `_rendre`) ; S7 (code 0 avec lignes
          `non_retire` a verifier a la main, pas de code 5) ; Ctrl-Z/SIGSTOP pendant le vidage
          (rl tenu tant que la reprise est arretee) ;
        - **gestes VM non faits** (a la personne) : constat managed (`/etc/claude-code`), geste
          root §3.10, reinstallation sous `/opt`.
      - **Residuels de SL4b2f** (lot fusionne, PR #28, merge 176fb02, 2026-11-13 ; **non deploye**
        ; claude-security sur SL4b2 entier FAIT, 0 finding, verified) :
        - **ATTENTION, forme de `sophia-deposer` changee** : 7 options requises ; l'ancienne
          forme -> code 2. Commande `sophia.declenchement:point_d_entree`.
        - **gestes VM avant deploiement de b..f (Q9, a la personne)** : geste root §3.10
          (quarantaine), constat managed (`/etc/claude-code` 0755 root, `managed-settings.json`
          0644 root sha256 6365e908 attendu, seule autre entree toleree
          `managed-settings.json.avant-d20` ; refaire avec invocation et vidage reels), mesure
          link boite -> quarantaine, reinstallation `/opt` ; **f est le premier lot ou chaque
          depot lance une lecture**.
        - **mesures apres deploiement** : gel cgroup v2 (`/proc/<pid>/cgroup` d'un
          `sophia-deposer` lance par sudo depuis `systemd-run --user --scope bash` ; si atteignable
          = C2) ; V8 prolongee (mesure du crochet apres deploiement) ; **D2 reste a decider
          apres deploiement** (mesure du journal VM : B1 strict, `autre_document` seul).
        - **residuels acceptes ou a mesurer** : V3 (le deposant attend l'arriere ; enchainer
          des documents tient `sophia` refuse) ; SIGINT/SIGHUP/SIGQUIT et autres signaux relayes
          par sudo (SIGTERM, SIGUSR1, SIGALRM) pendant un `-p` comptent un essai ; SIGSTOP (compte
          sophia/root) ; `KeyboardInterrupt` asynchrone P2-1 (y compris Ctrl-Z dans cette
          fenetre) ; messages de `reprise._rendre` sans prefixe ; E3/E5 (C6).
      - **Residuels de SL4b2c** (lot fusionne, PR #22, 8e690c9, non deploye ; registre `sophia-sl4b2.md`) :
        - **acceptes, hors correctif** : TOCTOU stat->unlink (exige les droits du compte) ;
          SIGKILL/`KeyboardInterrupt` entre `commencer_essai` et `solder_essai` : l'essai compte
          (B7) ; `solder` SYSTEMIQUE dont l'ouverture echoue (EMFILE, EIO) laisse l'essai use ;
          `mv` hors quarantaine + compteur orphelin (meme inode et mtime) : requarantaine sans
          relecture (geste proscrit en prose §3.10, non empeche) ; `ln` boite -> quarantaine par
          le compte : idem, proscrit ; EINVAL -> REPERTOIRE accepte ; `_sans_chemin` hors
          fonction decoree (banc R5 le garde) ;
        - **gestes VM** (au deploiement, a la personne) : geste root §3.10 (`install -d -o sophia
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
    - **SL5 Lecture des sorties par Sophia** : SL5a **livre** (PR #30, 0995ff2 ; archive ; non
      deploye, pas de branchement moteur) ; SL5b1 **livre** (PR #32, 66ab585 ; archive ; non deploye,
      inerte) ; SL5b2 **livre** (PR #34, e3aa897 ; archive ; non deploye) ; restes ouverts ci-dessous.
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
      - **Mesures VM a faire avant deploiement SL5b2** : nature et partage du fd 1 du crochet sous Bun
        (sondes `p3/nature.js`, `p3/partage.js`) ; ce que fait le moteur du stdout d'un crochet tue ou
        expire ; P3 : temps du crochet sur 10 000 sorties, bout en bout (< 1 s garder 2 s, 1-2 s a la
        personne, > 2 s perte d'injection) ; `/clear` depuis le telephone declenche-t-il `SessionStart`
        (Q-D) ; `PushNotification` sans `PreToolUse` ; `permission_mode` « auto » contre `MODES_REFUSES`
        sous le lanceur reel (sinon tout `PreToolUse` de sophia refuse) ; mesures locales de la passe 1
        SL5b2 a refaire sur VM sous Remote Control (fd 1 = socket AF_UNIX bloquante ; hook > 10 s).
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
    c3 PR #40), AUCUN deploye ; plus de code a faire : restent le deploiement, les mesures
    M-J1..M-J3 et M-S1 (a la personne) et les restes ci-dessous. Decoupe en c1, c2, c3. Registre :
    `/home/aschnt/projets/registres/sophia-v0-2c.md`. Decisions de la personne (2026-11-15) :
    Q1 jeton transmis au Lecteur `-p` seul (sophia-deposer / sophia-reprendre), jamais a la
    session interactive ; Q2 fichier absent -> repli `/login` sans refus (present mais non
    conforme -> refus) ; Q3 alerte `StopFailure` = journal seul ; Q4 fenetre = `fchdir` dans
    `executer` seul, profil par `dir_fd` inscrit comme residu accepte (EXPLOITATION §1). Pas
    de script qui rejoue la connexion interactive.
    - **c1 jeton** : code dans main (PR #37, merge 2c9daa1 dans main), **non deploye** sur
      la VM. Reste : claude-security non lance. Residu accepte H1 (SIGINT pendant
      `_effacer_cadres`, inscrit EXPLOITATION §3.11).
    - **c2 StopFailure** : code dans main (PR #38, merge cb4b8cd), **non deploye** sur la VM
      (deploiement = journal v3, retour arriere = journal neuf, EXPLOITATION §2.4). Reste : M-S1 a la
      personne (declencher StopFailure sur la VM, lire le motif de la ligne) ; ecart S4
      (`entree_invalide` au lieu de `erreur_interne`) a confirmer par la personne ; residu C4
      documente (EXPLOITATION §2.2) ; claude-security non lance sur c1 ni c2.
    - **c3 fenetre `dir_fd` du lanceur** : code dans main (PR #40, merge 4f91c49), **non
      deploye** sur la VM (deploiement c1+c2+c3 a la personne). Restes ouverts : claude-security
      non lance sur c1/c2/c3 ; passe de mutation non faite (aucune porte de mutation au
      manifeste) ; residus non fermes inscrits EXPLOITATION §1 (cwd du `--version` et du `-p`
      Lecteur, profil Lecteur sans ancre, echange+retour avant `executer`, renommage apres
      `fchdir`) : leur acceptation est a la personne ; defauts pre-existants hors lot (close qui
      masque, fstat/lstat bruts dans `verrou_lecteur`, `prendre_verrou`, `_exiger_prive`,
      `_exiger_verrou_designe`) ; fenetre KeyboardInterrupt avant affectation d'un fd (meme forme
      que le verrou existant).
  - **V0-2c1, gestes et mesures a la personne** (non faits ; c1 fusionne, non deploye) : pose
    du jeton (§3.11 EXPLOITATION) ; mesures M-J1 (`-p` jeton valide / invalide, chercher le
    jeton dans stdout et stderr), M-J2 (Remote Control en interactif avec la variable), M-J3
    (forme : `wc -c`, `grep [^[:graph:]]`) ; pour c2, M-S1 (voir c2).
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
    automatisation) : la VM porte main@a0b042d depuis le 2026-11-12 (roue sha256
    fcfec654..., `--reinstall --no-deps`, §3.1 ; managed inchange). Premier lancement reel du code SL4a1 **FAIT le 2026-11-10** (constat sur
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
    restes non mesures : `CLAUDE.local.md`, `AGENTS.md`, `omitClaudeMd`, session
    interactive, `tools` partiellement errone ;
  - reservation DHCP de 192.168.0.149 sur le routeur ou Pi-hole, par la
    personne, sinon l'adresse peut changer ;
  - Tailscale dans la VM pour l'acces hors reseau local (invariant tailnet) : a
    decider.
  - **constat VM (2026-11-15, registre V0-3)** : aucun lanceur `sophia` installe sur la VM (`/usr/local/bin` ne contient que `mesure-sl5b`) ; et `mesure-sl5b fin` supprime ses propres transcriptions (`rm -rf $CFG/projects/-tmp-mesure-sl5b*`), ce qui explique `projects/` vide (pas une purge du moteur). A traiter au deploiement du lanceur ; V0-3 a besoin d'une session gardee (voir V0-3 en cours).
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
V0-4 apres V0-3 ; le lot infra I-1 s'insere juste apres V0-3 (decision Q6 du 2026-11-16, voir « Cadrage : capacite d'agir sur l'infrastructure ») ; V0-5 apres V0-4 ; V0-9 une fois V0-1 a V0-8 livres. V0-10,
V0-11, V0-12 se suivent et ne conditionnent pas V0-9 : l'usage quotidien peut
commencer sur Remote Control. V0-1 est livre (fusionne dans `main`, commit 1bec1c8) ; V0-2a est livre (PR #1, 0468f8a) ; V0-2b1 est livre (PR #2, 2d4b80b) ; V0-2b2a est livre (PR #3, 35e70dd) ; V0-2b2b (SL1 livre, PR #4, 9f81ec8 ; SL2a livre, PR #5, 3fecf2d ; SL2b et SL2c livres, PR #6 et PR #7 ; SL3 livre, PR #8, f53ac33 ; SL4a1 livre, PR #9, 58ba3f7 ; SL4a2 livre, PR #10, 5841117 ; SL4b1 a SL5b2 livres, PR #11 a #34 ; V0-2c c1..c3 livres, PR #37, #38, #40) sont FUSIONNES ; reste leur deploiement et leurs mesures (voir « V0-2 : deploiement et mesures »), avec les restes de V0-1.

- [ ] **Limite connue de la garde d'import (F_SEAL)** : elle ne couvre que les pannes a l'import, pas un
  attribut manquant utilise a l'appel (ex. `fcntl.F_DUPFD_CLOEXEC` journal.py:846,
  `termios.FIONREAD` lecteur_claude_code.py:1899 ; presents sur la VM aujourd'hui). A garder en tete.
- [ ] **Manifeste : unites de tests manquantes** : une trentaine de `tests/test_*.py` n'ont pas d'unite
  propre dans `tests.unites` ; en toucher un fait du delta la suite entiere. A traiter par un lot
  manifeste.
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
  code** (Bash, scripts). Raison : la frontiere du 2026-11-09 exclut le code arbitraire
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
- **Canal de validation humaine** : a choisir en V0-8 (invite moteur, canal a
  nous, elicitation MCP ; mesure M10). Jusque-la, toute action a valider est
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

### Cadrage : capacite d'agir sur l'infrastructure

- [ ] **I-1 Lecture seule de l'infra (classe d'action A0)** — a faire, **juste apres V0-3**
  (Q6 ; la v0 recule d'un lot). Compte executant `sophia-exec` + grammaire A0 (lister,
  stat, du, etat services/pools) sur racines designees + journal hors VM + Veilleur type.
  A trancher dans le lot : noms de fichiers = texte tiers (filtre D10 ou references, R5).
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

- [ ] Inodes de /tmp epuises par la suite complete — a faire. Constat 2026-11-16 : chaque
  passage complet laisse ~220k a 440k inodes dans /tmp/pytest-of-aschnt (pytest garde les 3
  derniers passages ; bancs a 10 000+ entrees, TROP_ENTREES de souvenirs.py) ; /tmp tmpfs a
  1 048 576 inodes : au 3e passage ENOSPC, porte rouge massive et harnais bloque. Remede
  durable : `tmp_path_retention_policy = "failed"` dans la config pytest (pyproject.toml,
  [tool.pytest.ini_options]) ; a faire par implementeur, porte complete ensuite. En
  attendant : `rm -rf /tmp/pytest-of-aschnt` avant un push si `df -i /tmp` depasse ~50 %.
- **`re._cache` retient le contenu du document** (decision de la personne, 2026-11-12, hors
  lot) : apres une acceptation, le cache de `re` garde 2 motifs compiles portant l'IBAN du
  document (`src/sophia/sortie_lecteur.py`, `_iban_present`) ; contenu du document retenu au
  niveau du module. A traiter dans un lot a part.
- Atelier : construire une porte de mutation (aucune dans `.claude/project.json` ; V0-3e1 : toutes les
  passes adverses du lot ont note « porte : aucune », cibles `_rendre_memoire`, `_debut`, `journal._coherente` ;
  les bancs de V0-2a et de V0-2b1 ne sont pas verifies par mutation, hors retraits
  manuels de correctif par T6 et par le testeur de V0-2b1). Les `zones_de_risque` sont
  portees par V0-2a (neuf modules, validees par la personne le 2026-11-08),
  fusionnees dans `main` (PR #1).

- **Config pytest `tmp_path_retention_policy = "failed"`** (a proposer comme petit lot) : chaque passage
  de suite laisse ~169k fichiers dans `/tmp` (tmpfs) ; `/tmp` plein le 2026-11-15 (registre
  `/home/aschnt/projets/registres/sophia-v0-3.md`, « Incident /tmp »). Non commence.
- **Outillage atelier** : `atelier-tests.py delta -- <fichiers>` ajoute les chemins a la cible au lieu de filtrer (constat V0-2c1).
- **Outillage atelier : deux passages simultanes de `atelier-tests.py` partagent `tests-delta.log`** (constat V0-3b) : ils s'ecrasent mutuellement et le verdict devient faux (« PASS ... 1 echec », exit 0). Ne pas lancer deux passages en parallele ; correctif d'outillage non commence. (Dette `tests.unites` trop large : voir plus bas, deja inscrite ; a V0-3b le delta a couru toute la suite, 8390 bancs, 234 s.)
- **Managed lu seulement sous le nom `managed-settings.json`** : que le moteur ne lise
  que ce nom (pas de `managed-settings.d/` ni autre) n'est **pas verifie**, la procedure
  §3.2 le suppose (prose bornee dans `docs/EXPLOITATION.md`).
- **Horloge injectable pour `journal.Entree.t` / `ecrire`** (code de production, implementeur) : `t` vient de `_maintenant` (`default_factory`) sans horloge injectable ; en injecter une supprimerait la famille des bancs dependants du changement de seconde (test_f1 et le banc du lecteur). Non commence.

- **(Q8) Commande pour la personne : lire un texte du magasin par sa reference `ref_*`** (hors 2b2b ; non commence).
- **Archive / rotation des anciennes sorties** avant 10 000 entrees (`TROP_ENTREES` : rien rendu au-dela) ; non commence.
- **Hors lot (V0-3d1)** : `/srv/sophia/config/.sophia-jeton` absent sur la VM (auth par les
  identifiants du config dir).
- [ ] **Frontiere UTF-8 et refus de locale non UTF-8 pour le Lecteur et le resumeur** (hors lot V0-3e2, lot a part) : seul le lanceur de Sophia
  les porte (`lanceur._exiger_encodage_utf8`, `_exiger_transmis_utf8`) ; `lecteur_claude_code` et `resumeur_claude_code` ne les appellent pas. Non commence.
- [ ] **Messages preexistants qui citent un chemin en clair** (hors lot V0-3e2) : `verifier_confiance_dossier`, `verifier_config_dir`, `construire_commande` (PATH en `repr`). Non commence.
- [ ] **Mode 0500 non documente en EXPLOITATION §2.5** (hors lot V0-3e2) : le comportement du repertoire de memoire en 0500 n'est pas decrit. Non commence.
- [ ] **Dette de testabilite : fixture autouse de locale** pour les `main` lances en processus (hors lot V0-3e2) : le refus de locale non UTF-8 depend de l'environnement du test. Non commence.
- [ ] **Fuite de descripteur preexistante (V0-1)** : `_ecrire_settings` (`src/sophia/lanceur.py`) — si `os.fdopen`
  leve apres `mkstemp`, le fd brut n'est jamais ferme (le temporaire, lui, est supprime). Exerce par
  `tests/test_lanceur.py::test_a_chaque_etape_le_profil_est_entier_et_le_lancement_suivant_repare` (injection EIO
  sur l'evenement `open`). Correctif : fermer le fd si `fdopen` echoue + banc de regression sur `/proc/self/fd`. A faire.
- [ ] **Banc fragile (temporisation)** : `tests/test_souvenirs.py::test_une_interruption_juste_apres_le_lien_laisse_le_nom_publie_et_complet`
  a echoue une fois (« DID NOT RAISE KeyboardInterrupt ») sous charge (3 pytest concurrents) ; depend du moment
  d'arrivee du SIGINT auto-envoye. A faire.
- [ ] **Decision : garde permanent contre les fd fermes par le GC entre bancs** (sonde mesuree ~7,7 ms/banc, ~70 s
  sur la suite) : un banc, une option de CI, ou rien. A la decision de la personne.
- [ ] **Delta de test escalade en suite complete sur la branche V0-3e2** (cible `tests/`, 22 fichiers depuis main) :
  verifier `tests.unites` du manifeste `.claude/project.json` (voir aussi la dette « `tests.unites` trop large »). A faire.
- **Dette : `tests.unites` du manifeste trop large** (V0-3e1 : delta = quasi toute la suite, 10 084 bancs ; a completer pour crochet/journal ; `atelier-tests.py delta -- <fichier>` relance tout `tests/` ; `claude-security` non lance sur V0-3e1) : `{"src/sophia/": "tests/"}` rattache
  tout `src/sophia/` a tout `tests/` ; le delta vaut donc toujours la suite complete
  (147 s mesures a SL4b2a ; ~150 s encore a SL4b2c). Outillage : carte `tests.unites` a affiner (~180 s a SL5a ; le delta de c3 a couru ~7990 bancs, 232 s, soit quasi toute la suite). Hors lot ; a la decision de la personne (manifeste) ; reste ouverte.

## Bloque

- Taches planifiees : bloquees tant que les conditions d'Anthropic sur l'usage
  automatise de Claude Code sur abonnement ne sont pas verifiees
  (`docs/cadrage.md` §9).
