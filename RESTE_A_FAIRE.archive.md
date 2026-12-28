
### En cours — archive le 2026-11-08

- ~~**V0-1 Socle du profil** : repertoire d'execution distinct du depot de dev, personnalite et ton, sous-agents declares avec leurs listes d'outils selon le tableau §4, dont le Lecteur (`src/sophia/` : `agents.py`, `lanceur.py`, `lecture.py`, `rendu_claude_code.py`, `sortie_lecteur.py`, `prompts/`). 1142 bancs, porte pre-commit verte, trois passes hostiles (derniere : classe C5, corrigee). Non prouve par le lot : aucune mesure sur le moteur reel (M1 a M6) ; exemption du Lecteur declarative tant que V0-2 n'a pas branche `valider_sortie` ; bancs non verifies par mutation.~~ ✅ **fait** (2026-11-08) — fusionne dans main, commit 1bec1c8 (decisions de cadrage : 37273f5).

### En cours — V0-2 — archive le 2026-11-09

- ~~**V0-2a Noyau des garde-fous** : politique de refus par defaut (`politique.py`), validation humaine a canal absent (`validation.py`), journal chaine en ajout seul (`journal.py`), crochet en echec ferme (`crochet_claude_code.py`), hooks rendus (`rendre_hooks`), reglages geres (`rendre_settings_managed`, rendu seul), lanceur (`--journal`, `exiger_journal_protege`, version moteur >= 2.1.295), `zones_de_risque` de `.claude/project.json`.~~ ✅ **fait** (2026-11-09) — PR #1 (`v0-2a-garde-fous`) fusionnee le 2026-11-09, commit de fusion 0468f8a (255713d + correctif du banc bc5a09d) ; CI verte au run 42552140010.

### En cours — archive le 2026-11-09

- ~~**V0-2b1 Boite d'entree** — noms par empreinte sha256 (`.pdf .png .jpg .txt`, type deduit du contenu), refus des liens et sous-repertoires, reverification de l'empreinte au crochet, 10 Mio, commande `sophia-deposer` (`src/sophia/depot.py`, `document.py`), residu TOCTOU inscrit `docs/EXPLOITATION.md` §1. Valide (passes adverses 1 a 3, budget epuise, cloture decidee par la personne). Restes nes du lot : inscrits dans « A faire ».~~ ✅ **fait** (2026-11-09) — PR #2, merge 2d4b80b, commit du lot c82137d

### En cours — archive le 2026-11-09

- ~~**V0-2b2a Deux schemas et magasin** — Architecture C decidee par la personne : Lecteur hors de la boucle de Sophia (session `-p` lancee par notre code). Schema d'entree a textes bornes (`SCHEMA_SORTIE` cote Sophia : references aleatoires `ref_*` attribuees par notre code, jamais de texte) ; magasin 0400 sans reecriture (`src/sophia/magasin.py`, `ranger_sortie`). IBAN connu → identifiant local, inconnu → reference + anomalie `iban_inconnu` ; confrontation des textes au `.txt` source ; horodatages UTC / date civile. 3 passes adverses (budget predit 2), plus grave C1 corrige.~~ ✅ **fait** (2026-11-09) — PR #3, commit cbb2da9, merge 35e70dd sur main

### En cours / V0-2 / V0-2b2b — archive le 2026-11-09

- ~~**SL1 Fermer la delegation au Lecteur** : `lecteur` retire de `delegue_a` de sophia ; `_sortie_contrainte` retiree (CR1) ; `run_in_background` admis au crochet a `false` booleen seul (D1) ; refus de `permission_mode == "auto"` (D4, motif `mode_refuse`) ; borne de profondeur 64 dans `decoder_strict` ; regle « un droit implique sa capacite » (`agents.CAPACITES_PAR_DROIT`, `verifier_droits`). Portes vertes, 3070 bancs, deux passes adverses sur trois, claude-security non lance (voulu).~~ ✅ **fait** (2026-11-09) — PR #4 fusionnee dans main (9f81ec8, contenu 5f851b7). Restes ouverts laisses au fichier actif (verification humaine, dettes -> SL2, residus, observation outillage).

### V0-2 / V0-2b2b / SL2 — archive le 2026-11-09

- ~~**SL2a Profils rendus** — fait sur la branche `v0-2b2b-sl2a`, PR #5 (dbd62dd), fusionnee (3fecf2d). Deux profils, `sophia` et `lecteur`, par principal de l'ensemble
        ferme `PRINCIPAUX` (`rendu_claude_code.agents_du_profil`, `rendre_profil`) ;
        profil sophia sans `lecteur.md`, `Read` et `StructuredOutput` refuses ; profil
        lecteur : `lecteur.md` seul, `StructuredOutput` dans `tools` hors
        `disallowedTools` (cause o4 levee) ; refus derive par profil
        (`refus_du_profil`), `REFUS_PROJET` et `_NON_REFUSES` supprimes ; le lanceur
        n'ecrit que le profil sophia. Portes vertes (delta 3161), relecture normale
        (max C4 corrigee), passe adverse 1/3 sans constat, close par la regle d'arret.~~ ✅ **fait** (2026-11-09) — PR #5, fusion 3fecf2d

### V0-2 / V0-2b2b / SL2 — archive le 2026-11-09

- ~~SL2b Reconnaissance du principal et StructuredOutput~~ ✅ **fait** (2026-11-09) — PR #6 fusionnee, merge 372d065 (commit 754f743). `--principal` rendu et exige au crochet ; `StructuredOutput` (classe `sortie`) permis au seul principal lecteur, derive de `contrat_sortie is not None` (decision personne 2026-11-09 : garde contrat_sortie, clos) ; D8 journal v2 (cle `principal`), v1 relues, v1 apres v2 et v1 de classe `sortie` = `JournalAltere`. Porte verte (3576), passe adverse 1/3 (classe max C5), mutations 6/6 tuees. Restes ouverts (P1, P2, P3, `traiter`, flaky test_f1, avis a faire savoir) gardes dans RESTE_A_FAIRE.md.
- ~~dettes SL1 recouvrees en SL2b~~ ✅ **fait** (2026-11-09) — PR #6, 372d065 : bancs `Read` de la boite prouves de bout en bout par `main` sous definitions reelles (`test_le_principal_lecteur_lit_personne_d_autre`) ; `tests/definitions_banc.py` supprime au profit du principal reel.

### En cours > V0-2b2b > SL2 — archive le 2026-11-09

- ~~**SL2c `--principal` absent : ligne `erreur_interne`** (decision personne 2026-11-09 : « ligne erreur_interne oui »). Passe adverse 1/3, classe max C5 (K2, doc), cout K2 accepte (« garder + consigne »), consigne dans `docs/EXPLOITATION.md` §2.2 et §2.4.~~ ✅ **fait** (2026-11-09) — PR #7, merge 708c2d8

### En cours / V0-2 / V0-2b2b — archive le 2026-11-10

- ~~**SL3 Contrat de sortie `-p`** : `src/sophia/sortie_claude_code.py` (schema `--json-schema` derive de `SCHEMA_LECTEUR` ; lecteur d'enveloppe `lire_enveloppe` : `subtype` success + `is_error` false + `structured_output` objet, `result` jamais lu) ; liste `INVISIBLES` etendue (D10) dans `sortie_lecteur` ; prompt du Lecteur (CR4) corrige (pays IBAN, null seulement si admis, une seule ligne) ; module ajoute a la zone de risque du manifeste. Les restes ouverts (invisibles hors D10, rejets de sortie entiere, devise hors enum, cote moteur ECMA, survivants de mutation, mesure VM avant SL4b) ne sont pas archives : ils restent dans le fichier actif, rattaches a SL4b et a « Hors 2b2b »~~ ✅ **fait** (2026-11-10) — PR #8, merge f53ac33

### V0-2 / V0-2b2b — archive le 2026-11-10

- ~~**SL4a1 Arborescence du lanceur et execution du Lecteur** — **FAIT sur la
      branche `v0-2b2b-sl4a1`, NON FUSIONNE** (PR a venir ; CR8 commite en 1c8b305,
      le reste non commite au 2026-11-10 ; a archiver a la fusion). Decisions D11 a D14
      prises le 2026-11-10 : D11 profil du Lecteur ecrit au lancement de Sophia sous
      verrou propre ; D12 trois arguments `--repertoire-lecteur`, `--magasin`,
      `--sorties` ; D13 sorties hors des deux cwd, disjointes du magasin ; D14
      `boite_entree` dans l'execution de Sophia = refus + consigne de migration.
      Livre : exec du Lecteur (boite chez lui, D5, contenu ferme par execution
      `CONTENU_EXECUTION_SOPHIA`/`_LECTEUR`) ; magasin et sorties hors cwd, crees
      0700 par le lanceur ; disjonctions textuelle et par identite ; garde du parent ;
      module neutre `repertoires.py` (CR8) ; garde CR2 (bancs). Trois passes adverses
      (classe max C3), budget epuise ; controle par `mountinfo` retire par decision.
      **Restes ouverts (hors frontiere, consignes dans `docs/EXPLOITATION.md` §1)** :
      alias par montage d'un descendant, empilement, casse sans nom existant,
      overlay/FUSE ; ancetres au-dela du parent ; `chdir` par chemin d'`executer`
      (fermable par `fchdir`) ; ACL non lues ; parent du config dir sans garde ;
      `OSError` brute d'`ecrire_profil`/`prendre_verrou`. **Avant de fusionner** :
      PR, merge, puis archivage de cette entree. Mesure (c) faite le 2026-11-10 (voir
      ci-dessous).
      - **(c) `<config>/skills/` vs `EXTENSIONS_INTERDITES`** : MESURE FAITE le
        2026-11-10 (registre `sophia-mesures-vm.md`, « Mesure (c) avant SL4a ») : deux
        lancements du lanceur, `/srv/sophia/config/skills` jamais cree, second
        lancement non refuse. La deduction de M2 ne tient donc pas sous les reglages du
        lanceur : sans objet sous le lanceur. Reste vrai qu'une session hors lanceur,
        synchro active, recreerait le repertoire (et le lancement suivant serait refuse).~~ ✅ **fait** (2026-11-10) — PR #9, fusionnee dans `main` (merge 58ba3f7 ; commits 1c8b305, 72ccfb3, b490c2a)

### V0-2 / V0-2b2b — archive le 2026-11-10

- ~~SL4a2 Confiance du dossier (§3.8 c), session interactive seule : FAIT SUR~~ ✅ **fait** (2026-11-10) — PR #10, merge 5841117. Livre : `verifier_confiance_dossier` appelee par `preparer_lancement` en 2 passes (apres `_verifier_chemins`, puis sous verrou apres `verifier_version_moteur`) ; heritage des ancetres (D13) ; refus « installation incomplete » renvoyant aux gestes root §3 (D15) ; geste (a) = `claude` a la main (D11).

### A faire / Confiance du dossier (§3.8 c ; SL4a2) — archive le 2026-11-10

- ~~Confiance du dossier (chantier §3.8 c ; SL4a2) : le lanceur lit en lecture seule `.claude.json` du config dir (`verifier_confiance_dossier`, `preparer_lancement`, 2 passes, D2 : interactif seul) ; accepte la confiance du repertoire ou d'un ancetre (D13) ; refuse « installation incomplete » (D15) ou nomme le geste (a) (D11)~~ ✅ **fait** (2026-11-10) — PR #10, merge 5841117. Les restes ouverts du lot restent dans le fichier actif.

### V0-2b2b, sous-lots — archive le 2026-11-10

- ~~  - **SL4b1a Prealables du lancement** — fusionne (porte pre-commit verte : 4494 reussis ; passes adverses 1 et
      2 faites, cloture sans passe 3 sur decision de la personne le 2026-11-10 ; a
      archiver une fois commite, valide et fusionne). Livre dans l'arbre de travail :
      `DISABLE_AUTOUPDATER=1` dans `lanceur.ENVIRONNEMENT_IMPOSE` (D19) et dans la commande
      du geste §3.8 (a) rendue par le refus de confiance ; version **exacte**
      `VERSION_MOTEUR_ATTENDUE = (2, 1, 322)` (`VERSION_MOTEUR_MIN` supprimee) ; moteur
      resolu par `realpath` une fois, meme chemin pour `--version` et l'exec
      (`construire_commande`) ; `rendre_settings_managed()` rend octet pour octet le fichier
      installe (sha256 6365e908…, 1258 o, donnee `tests/donnees/managed-settings.installe.json`),
      `permissions.deny` derive (`_refus_communs` : 49 regles) ; borne d'entree du crochet
      par evenement (`borne_entree` : 1 Mio, 8 Mio pour PostToolUse/PostToolUseFailure) ;
      `document.TAILLE_MAX_PDF` (4 Mio), **non branchee** (SL4b2) ; commentaire de
      `depot.py` mis a jour (mesure VM) ; `docs/EXPLOITATION.md` §3.2 (rendu dans un
      temporaire, `.new` puis `mv -f`, `python3 -I`), §3.8 (a), mise a jour du moteur.
      Restes a **ne pas** croire faits : la procedure §3.2 n'a **pas ete jouee sur la VM** ;
      « le moteur ne lit que `managed-settings.json` » est **non verifie** ; l'effet sur le
      moteur de `argv[0]` = fichier versionne (realpath) est **non mesure** (lu dans le
      binaire 2.1.322 : source Bun, repli seulement).~~ ✅ **fait** (2026-11-10) — PR #11, merge 8c9b5cc

### V0-2 / V0-2b2b / SL4b1b — archive le 2026-11-11

- ~~**SL4b1b1 Lancer le Lecteur et obtenir l'enveloppe** — **FAIT SUR LA BRANCHE
        `v0-2b2b-sl4b1b`, NON COMMITE, NON FUSIONNE** (porte pre-commit verte : delta 4673
        reussis, 0 echec, 6 ignores a la premiere porte ; apres S1, T1 a T3 et U1 a U3 :
        delta 4698 verts, 0 echec, 6 ignores ; format et lint verts ; PR a ouvrir) :
        - livre (verifie dans `src/sophia/lecteur_claude_code.py`) : adaptateur
          `preparer_lecteur` / `lancer_lecteur` (`ResultatMoteur` : stdout + code, rien
          interprete ; `LectureRefusee(CodeLecture)` nommee) ; verrou rl pris et tenu par
          le chef du `-p` (le chef herite du verrou, `PR_SET_PDEATHSIG` = SIGKILL : le
          chef ne tourne jamais sans verrou) ; **managed** compare octet pour octet au rendu,
          fichier root/0644 sans lien, dossier root sans ecriture tierce et sans voisines
          lues par le moteur (`VOISINS_MANAGED`, lues dans le binaire 2.1.322, non mesure) ;
          `settings.json` du config dir **exige** egal au rendu (jamais ecrit par le
          Lecteur) ; **profil reecrit a chaque `-p`** (Q4) ; **version relue a chaque `-p`**
          sur `commande[0]` ; argv fixe (15 elements : `--agent lecteur`, `--model
          claude-haiku-5-5` id fige, `--max-turns 6`, schema derive) ; env en liste
          blanche ; **60 s** mur puis arret du groupe (TERM, grace 2 s, KILL) ; stdout
          borne a `ENVELOPPE_MAX` ; masque de signaux rendu tel quel ; SIGCHLD ignore
          refuse (`SIGCHLD_IGNORE`, aussi cote Sophia dans `lire_version_moteur`) ; stderr
          **lu** dans un tube (selectors, jamais bloquant), borne `STDERR_MAX` 64 Kio, surplus
          lu et jete (`stderr_tronque`), rendu dans `ResultatMoteur`, jamais journalise,
          jamais une cause de refus (decision de la personne du 2026-11-11, qui remplace
          Q6 : le garder pour le traiter plus tard) ;
        - zone de risque `lecteur_claude_code.py` au manifeste (`.claude/project.json`,
          niveau 2) ; test des adaptateurs etendu ; `docs/EXPLOITATION.md` §2.6 ;
          `lanceur.py` (`_exiger_verrou_designe`, `_lire_jusqu_a_la_fin`) et `depot.py`
          (`document_conforme`) refactorises, comportement de Sophia et de
          `sophia-deposer` inchange ;
        - revue : code-reviewer et silent-failure-hunter (aucun C1/C2), correctifs K1-K10 et
          L1-L4 puis M1-M3 ; **passes adverses : 4** (3 au budget + 1 decidee par la personne),
          **cloture sur C4** (H4-1 a H4-3 corriges par U1 a U3, aucune passe de plus) ; classe
          max du lot C4 ; **ecart accepte** : un tube deja plein pendant la grace d'un arret
          sur refus bloque le moteur jusqu'au SIGKILL (2 s au plus) ; mutants survivants N4
          et mutant `reste = 0` de `_vider` (banc U1) a rejouer par la passe de mutation (controle SIGCHLD place apres le profil, fd du
          dossier managed non compte, etc.) ;
        - **reste pour fusionner** : commit, PR, validation par la personne ;
        - acceptes, non corriges : F8 (`wait` sans borne apres SIGKILL : echec ferme,
          verrou tenu) ; F9 (descendant `setsid` tenant stdout : ECHEANCE a 60 s) ; R5
          (imports prives du lanceur) ; Ctrl-C pendant `wait()` apres SIGKILL laisse le chef
          non recolte ; residuels hors frontiere : `chdir` par chemin, fichier versionne
          reecrit entre `--version` et l'exec, document remplace apres controle, descendants
          du moteur et verrou non mesures sur vrai moteur ; jointures de chemins du moteur
          par variable et saut des noms en `.` dans `managed-settings.d` non verifies ;
        - **a constater avant SL4b2** : la VM porte `/etc/claude-code` en 0755 root,
          `managed-settings.json` 0644 root sha256 6365e908 (= rendu), seule autre entree
          `managed-settings.json.avant-d20` tolerée : la garde passe (constat 2026-11-11, ssh
          lecture seule).

  ~~ ✅ **fait** (2026-11-11) — PR #12, merge 0ec8fe1. Sous-points encore ouverts deplaces dans SL4b1b2 et SL4b2 de RESTE_A_FAIRE.md.

### SL4b1b2 Accepter la sortie (V0-2b2b SL4b1b) — archive le 2026-11-11

- ~~**SL4b1b2a : preuve de crochet D20 seule — FAIT SUR LA BRANCHE
          `v0-2b2b-sl4b1b2`, commit et PR en cours, NON FUSIONNE** (derniere porte pre-commit
          apres X3 PASS le 2026-11-11 : format, lint, delta 4973 reussis, 0 echec, 6 ignores).
          Livre : preuve de crochet pure (`chemin_document`, `exiger_preuve_crochet`,
          `verifier_preuve_crochet`, `FENETRE_MAX`) + relecture bornee du journal depuis un
          repere pris avant le `-p` (`journal.Repere`, `reperer`, `relire_depuis`) ; regle 2
          restreinte aux `avant_outil` (decision orchestrateur) ; verrou partage par
          processus auxiliaire (`_verrouiller_partage`, anti-famine), copie fd >= 3, signaux
          masques pendant la phase ; SIGCHLD ignore refuse ; codes `PREUVE_ABSENTE`,
          `PREUVE_LECTURE`, `PREUVE_SORTIE`, `PREUVE_JOURNAL` ; `docs/EXPLOITATION.md` §2.6.
          **Rien n'appelle encore `verifier_preuve_crochet`** (2b l'enchaine).
          Revue : relectures normales (C5/C6), 3 passes adverses (budget 3, la 3e decidee
          par la personne) : max C3 (P1-1 famine, P2-1 fd <= 2, H1 `Popen._wait` sous
          signal), aucun faux succes, aucun C0-C2 ; cloture sur C4 (X3), sans passe apres X3.
          **A la personne** : ordre `Read` avant `StructuredOutput` non exige ; `Read` d'un
          autre document de la meme session non refuse ; `offset`/`limit` non toleres
          (journal v3 sinon).
          Residuels acceptes : permis != execution (D17 d) ; permis + refus correctif non
          ecrit = permis compte ; `PermissionRequest` refuse au meme id (non mesure) ;
          `ConfigChange` etc. ignores ; `__traceback__` de la cause retient la fenetre (2b :
          ne jamais journaliser la trace) ; `PREUVE_JOURNAL` multi-causes (classement SL4b2) ;
          signal debloque sur un autre fil d'un appelant multi-fils ; equite du verrou non
          mesuree sur la VM (fsync NAS) ; EMFILE sur F_DUPFD non teste ; borne de 2 s non
          testable via `verifier_preuve_crochet` (pas d'horloge injectee).~~ ✅ **fait** (2026-11-11) — PR #13, merge cfe4069 sur main. Les points restes ouverts (A la personne, appel de `verifier_preuve_crochet`, residuels vers 2b/SL4b2, mesure VM n°1) sont conserves dans RESTE_A_FAIRE.md.

### Gestes root du deploiement — archive le 2026-11-11

- ~~A faire sur la VM, SL4b1a etant fusionne (PR #11, 8c9b5cc) (personne) : (1) mettre le paquet a jour (VM main@58ba3f7 -> main@cfe4069)~~ ✅ **fait** (2026-11-11) — roue sha256 c339c794ff24fe88cfb200f6256a7716b96de0e7caa08d14e0f9f27425178f99, `--reinstall --no-deps`, 0 fichier g+w/o+w ; geste termine (registre sophia-mesures-vm.md)
- ~~(2) reinstaller managed-settings par la procedure §3.2 (temporaire, `.new`, `mv -f`), non jouee sur la VM~~ ✅ **fait** (2026-11-11) — rc 0, sha256 6365e908... (1258 o) inchange
- ~~(3) verifier que la VM porte le moteur 2.1.322~~ ✅ **fait** (2026-11-11) — `claude --version` = 2.1.322

### Restes ouverts de SL4b1b2a — archive le 2026-11-11

- ~~Avant SL4b1b2b, mesure VM n°1 (a faire) : un `-p` reel via `lancer_lecteur`, relecture des lignes du vrai crochet ; recopie exacte du chemin par haiku ; `Read` sans offset/limit sur gros documents~~ ✅ **fait** (2026-11-11) — 3/3 preuve OK, chemin recopie exactement, 18 lignes de journal ; residuel gros texte reporte sous SL4b1b2b

### Autres — archive le 2026-11-11

- ~~Banc instable `tests/test_crochet_claude_code.py::test_f1_la_ligne_est_celle_d_une_entree_invalide_ordinaire` (`[dontAsk]`, `[auto]`) : comparait une ligne de journal dont `t` (seconde) differait au changement de seconde. Corrige : lignes comparees hors `t` et `prec`, `t` verifie a part par sa grammaire ; mord (mutation temporaire)~~ ✅ **fait** (2026-11-11) — da21a7d, PR #14, merge 601f5e3 sur main
- ~~Second banc de la meme famille `tests/test_lecteur_claude_code.py::test_sl4b1b2a_le_repere_est_pris_avant_le_p_et_la_preuve_passe` : defaut du banc (reconstruisait les `Entree` attendues apres le `-p`). Corrige : garde les entrees ecrites et compare `relues == tuple(ecrites)` ; mord (mutant de `relire_depuis`)~~ ✅ **fait** (2026-11-11) — 8d65e9f, PR #14, merge 601f5e3 sur main
- ~~flaky `test_f1` (ligne de renvoi dans SL2b, « corrige sur la branche, non fusionne »)~~ ✅ **fait** (2026-11-11) — meme correctif, PR #14

### V0-2 / SL4b1b2b — archive le 2026-11-12

- ~~**SL4b1b2b1 Publication neutre** — `magasin.publier_sortie`, `sortie_presente`, `PublicationRefusee`, `CodePublication` (SORTIES, PRESENTE, ECRITURE) ; portes vertes, 2 passes adverses consommees. Fichiers : `src/sophia/magasin.py`, `tests/test_magasin.py` (bancs `test_pub_`).~~ ✅ **fait** (2026-11-12) — commite 9cd86dd, PR #15 fusionnee (merge 3bbfb79 sur main).

### V0-2b2b / SL4b1b2b2 — archive le 2026-11-12

- ~~SL4b1b2b2 Enchainement accepter_sortie dans lecteur_claude_code.py (entree telle qu elle etait, citee ci-dessous)~~ ✅ **fait** (2026-11-12) — PR #16 fusionnee, merge 61fab9b (commit 16e1dd6)

  >           - **SL4b1b2b2 Enchainement `accepter_sortie` dans `lecteur_claude_code.py` — fait sur la branche
  >             `v0-2b2b-sl4b1b2b2`, commite 16e1dd6, PR #16 ouverte, NON FUSIONNE** (archiver a la fusion).
  >             Livre : `accepter_sortie` / `_accepter` (nom/type -> `lire_enveloppe` -> rc non nul = refus
  >             `MOTEUR_CODE` -> `verifier_preuve_crochet` -> `sortie_presente` -> `_relire_document`/
  >             `_lire_conforme` par fd de la boite (`_dans_la_boite`) -> `ranger_sortie` -> `publier_sortie`),
  >             refus classes ENVELOPPE/MOTEUR_CODE/SORTIE/MAGASIN/SORTIES/SORTIE_PRESENTE/PUBLICATION ;
  >             hygiene des traces par `_vider_cadres` / `_cadre_de_sophia` (cadres du paquet `sophia`
  >             vides, verdict memorise par appel). Tests `-k sl4b1b2b2` 213 verts, lint et format verts
  >             (dernier delta du testeur P3). Budget adverse 3/3 consomme ; decision de la personne du
  >             2026-11-12 : corriger et clore SANS 4e passe adverse (porte sautee, annoncee). Le
  >             docstring du module et `docs/EXPLOITATION.md` §2.6 sont modifies (commites dans 16e1dd6).
  >             **L'appelant d'`accepter_sortie` reste a ecrire (SL4b2).** Puis claude-security sur SL4b1b
  >             (NON lance dans ce lot : toujours a faire).

- ~~claude-security sur l ensemble SL4b1b (en-tete, SL4b1b2a, SL4b1b2b2, liste du lot, section Autres)~~ ✅ **fait** (2026-11-12) — plage 8c9b5cc..3d067a5 (19 commits, 16 fichiers, 10 935 lignes), effort high, 4 chercheurs sur 4, 0 finding, statut verified ; rapport CLAUDE-SECURITY-20261112-134108/ (ignore par git) ; prisme memoire/unsafe ecarte (code Python). Textes retires :
  >           - claude-security : toujours prevu a la fin de SL4b1b2b2, sur l'ensemble SL4b1b ;
  >         - **claude-security sur l'ensemble SL4b1b**, a la fin de ce lot ;
  > - **claude-security sur l'ensemble SL4b1b** : toujours A FAIRE (non lance dans SL4b1b2b2).
### En cours / V0-2b2b / SL4b2 — archive le 2026-11-12

- ~~**SL4b2a Restriction du Lecteur au seul document** : `--document <nom>` dans l'argv du crochet (9 elements, Lecteur seul), `politique.decider(document)` refuse tout autre document ou `None` (motif `AUTRE_DOCUMENT`), profil reecrit a chaque `-p`, le lanceur pose un profil Lecteur sans document ; managed D20 inchange. Absorbe l'ancien item « restriction du Lecteur au seul document traite » (decision du 2026-11-10).~~ ✅ **fait** (2026-11-12) — PR #18 fusionnee (commit du lot 6c12a77, fusion a0b042d).
- ~~SL4b2a, residuel « deploiement : reinstaller `/opt` en une fois »~~ ✅ **fait** (2026-11-12) — roue construite depuis main@a0b042d, sha256 `fcfec654f42ab3ef235be0a2326da53b591ca62b60658c82c0d2c44c773af729`, `--reinstall --no-deps`, `chown -R root:root /opt/sophia && chmod -R go-w /opt/sophia` (0 fichier g+w/o+w) ; rendu `rendre_settings_managed()` 6365e908... = managed installe, rien a refaire en §3.2 ; moteur 2.1.322 ; la VM porte main@a0b042d.
- ~~SL4b2a, residuel « mesure » (volet : preuve valide pour le document traite)~~ ✅ **fait** (2026-11-12) — mesure VM n°2 (registre `sophia-mesures-vm.md`) : 2 documents injectes, chacun traite seul, au `-p` reel : preuve OK 2/2 (num_turns 3, un seul Read, denials vides). Le volet « refus `autre_document` au `-p` reel » reste ouvert (non atteint : le modele n'a jamais tente l'autre document, 0/2), voir le suivi actif.
- ~~SL4b2 : « Decisions ouvertes B1 a B11 »~~ ✅ **decidees** (2026-11-12, la personne) — toutes selon les recommandations du suivi et du registre `sophia-sl4b2.md`.
- ~~SL4b2 : mesure B3 avant SL4b2b (moteur 2.1.322 brut, config dir temporaire vide, sans cle API)~~ ✅ **fait** (2026-11-12) — rc 1, enveloppe JSON complete, `subtype` = success avec `is_error` = true, `terminal_reason` = api_error, `result` = « Not logged in · Please run /login » (texte non fiable) ; distingue d'un `error_max_turns` ; confirme la scission de `SOUS_TYPE`. Non mesure : erreur API reelle avec compte connecte (429, 5xx).

### V0-2 / V0-2b2b / SL4b2 Declenchement au depot, reprise, quarantaine — archive le 2026-11-12

- ~~SL4b2b Classement des refus~~ ✅ **fait** (2026-11-12) — PR #20, merge 052611f, commit du lot 3c56d27 ; non deploye sur la VM (reste a main@a0b042d). Bilan : porte pre-commit verte (5774 tests), relecture normale + 2 passes adverses sur 3 (la derniere ramenee a C5 par decision de la personne), claude-security reserve a SL4b2f. Texte de l entree au moment de la fusion :
    fusionne (porte pre-commit verte : 5774 tests ; relecture normale + 2 passes adverses
    sur 3, la derniere ramenee a C5 par decision de la personne ; claude-security reserve
    a SL4b2f). Livre dans l'arbre :
    - `src/sophia/essais.py` (module neutre) : `Issue` (SYSTEMIQUE/DOCUMENT/ALTERATION/
      DEJA_FAIT/ECHEANCE), `compte_un_essai`, `arrete_le_vidage` ;
    - `classer_refus(refus)` dans `lecteur_claude_code.py` : tables totales
      `CodeLecture`/`CodeEnveloppe`/`CodeRejet` -> `Issue`, `TypeError` hors contrat ;
    - `CodeEnveloppe.TOURS_EPUISES` (scission de `SOUS_TYPE`, `lire_enveloppe`) ;
      `CodeLecture.PREUVE_PRINCIPAL`, `PREUVE_CROCHET` (SYSTEMIQUE) et
      `PREUVE_AUTRE_DOCUMENT` (DOCUMENT, B1 strict) ; `_exiger_crochet_sain` (ABSENTE,
      PRINCIPAL, CROCHET) partage par `exiger_preuve_crochet` et la branche enveloppe ;
    - liste blanche K1 videe : tout refus d'un `Read` de l'empreinte attendue, ou tout
      `journal_indisponible`, donne `PREUVE_CROCHET` ;
    - enveloppe `TOURS_EPUISES`/`SORTIE_ABSENTE` (DOCUMENT) jugee **apres** le predicat de
      panne du crochet ; repli sans `session_id` valide : `ENVELOPPE`, journal non lu ;
    - l'enveloppe B3 (success + `is_error` + `api_error`, rc 1) tombe en
      `ENVELOPPE`/`SOUS_TYPE` (SYSTEMIQUE), pas en `MOTEUR_CODE` ; t1 rc 1 en
      `ENVELOPPE`/`TOURS_EPUISES` (DOCUMENT) ; `SORTIE_ABSENTE` exige
      `terminal_reason == "completed"` ; D1 : `TYPE`/`CHAMP_MANQUANT`/`CHAMP_INCONNU` ->
      SYSTEMIQUE ; `docs/EXPLOITATION.md` (§2.6, §4, §5) a jour.
    - **Restes d'ici la fusion** : commit, PR, fusion ; puis archiver cette entree.
    - **Residuels** (rattaches aux sous-lots, voir ci-dessous et « Residuels de SL4b2b ») ;
      decisions du 2026-11-12 : voir « Decisions de la personne ».

### V0-2b2b / SL4b2 — archive le 2026-11-13

- ~~**SL4b2c Essais et quarantaine** : `src/sophia/quarantaine.py` (module neutre ; `ESSAIS_MAX=3`, `commencer_essai`/`solder_essai`/`annuler_essai`/`mettre_en_quarantaine`, `CodeQuarantaine`), compteur par (inode, mtime) hors rl, fiche de codes, `docs/EXPLOITATION.md` §3.10 et §4, `tests/test_quarantaine.py` ; reserve B8 levee (P1) ; decisions P3 a P7, K2/K3, P2-1 ; passes adverses 1/3 et 2/3, mutant R1 tue~~ ✅ **fait** (2026-11-13) — PR #22, merge 8e690c9 (commit 193c9f4) ; **non deploye** sur la VM (main@a0b042d). Residuels acceptes et gestes VM reportes dans le fichier actif (« Residuels de SL4b2c »).

### V0-2 / V0-2b2b / SL4b2 — archive le 2026-11-13

- ~~**SL4b2d Vidage** : `src/sophia/vidage.py` (bibliotheque neutre, dans `NEUTRES_DU_LOT`, aucun appelant automatique avant SL4b2f : `vider`, `Rapport`, `Arret` a 4 elements, `LectureEchouee`, `CodeVidage`) ; `lecteur_claude_code.lecture_pour_vidage` et `lieux_du_vidage` ; `magasin.retirer` et `ranger_sortie(references=)` (retrait P6 « retrait si certain ») ; `lanceur.verifier_disjoint` et `quarantaine.verifier_lieux` (publics) ; `docs/EXPLOITATION.md` §2.6 et §3.10. Porte pre-commit PASS, 3 passes adverses sur 3. Decisions V1 a V8 et P6.~~ ✅ **fait** (2026-11-13) — PR #23, merge 1a2c2b4 (commit ddd0c13), **non deploye** (VM a main@a0b042d). Les residuels restent ouverts dans RESTE_A_FAIRE.md (« Residuels de SL4b2d »).

### V0-2 / V0-2b2b / SL4b2 — archive le 2026-11-13

- ~~**SL4b2d-suite** : module feuille `src/sophia/disjonction.py` (`verifier_disjoint`, `_exiger_disjoint`, `_exiger_disjoint_par_identite`, `LancementRefuse` reimportee par `lanceur`) ; `vidage.py` n'importe plus `lanceur.py` ; garde dans `tests/test_definitions_neutres.py` ; `vidage.py` et `disjonction.py` dans `zones_de_risque` (signaux `etat-externe`, `concurrence`, niveau 2). Relu (normale + 1 passe adverse sur 2, pire classe C5, corrige).~~ ✅ **fait** (2026-11-13) — PR #25, commit 3bba495, merge 0e10b20. Residuels connus reportes dans RESTE_A_FAIRE.md.

### V0-2b2b > SL4b2 — archive le 2026-11-13

- ~~**SL4b2e Commande soeur de reprise** : commande `sophia-reprendre` (manuelle) ; prise du verrou rl bornee a 5 s (`prendre_verrou(attente=...)` / `preparer_lecteur(attente=...)`) ; `VERROU_TENU` ; codes de sortie 0/1/2/3/4 (B10) ; module `reprise.py` en `zones_de_risque` ; doc `docs/EXPLOITATION.md` §3.10. Relectures : normale + echecs silencieux, 2 passes adverses sur 3 ; pire classe C3 ; P2-1 accepte par la personne.~~ ✅ **fait** (2026-11-13) — PR #26, commit 1a94fe1, merge 2559f9a ; non deploye. Residuels acceptes et gestes VM reportes dans « Residuels de SL4b2e » du fichier actif.

### V0-2b2b / SL4b2 / SL4b2f Declenchement au depot — archive le 2026-11-13

- ~~**SL4b2f Declenchement au depot** : `src/sophia/declenchement.py` (commande `sophia-deposer`, pyproject `sophia.declenchement:point_d_entree`), borne PDF 4 Mio au depot (D17 c), `zones_de_risque` (3), blocage de SIGTSTP/SIGTTIN/SIGTTOU sous rl (F1-1). Niveau predit 2 ; classe la plus grave C2 (F1-1) puis C5 : 2 passes adverses sur 3 ; porte pre-commit PASS (6804 reussis). Decisions de la personne 2026-11-13 : Q1-Q8 (module `declenchement.py`, 7 options requises, nom puis rapport, annonce en echec -> 1 sans vidage, V8 prolongee, V3 et Ctrl-C/SIGHUP et cadres acceptes, lot unique) ; F1-1 corrige ; SIGQUIT accepte. Declenchement D7 A : appel synchrone dans `sophia-deposer`, vide toute la boite sous le verrou rl, un document a la fois, pas de relance automatique apres refus `PUBLICATION` repetes, codes 3/4 reserves, aucune ecriture sur flux herite tant que rl est tenu. Decisions B10, B11 ; `depot.py`/`document.py` en `zones_de_risque`.~~ ✅ **fait** (2026-11-13) — commit 5e86148, PR #28, merge 176fb02 ; claude-security SL4b2 entier : 0 finding, verified. Residuels et gestes VM de deploiement restes ouverts dans RESTE_A_FAIRE.md.

### En cours > V0-2b2b > SL5 Lecture des sorties par Sophia — archive le 2026-11-14

- ~~**D6 tranchee** (personne, 2026-11-13) : poussee par hook `SessionStart`, aucun outil de lecture donne a Sophia ; une sortie revalidee + canonique est une donnee structuree (inscrite `docs/DOMAINE.md`, D6). Decoupage SL5a / SL5b.~~ ✅ **fait** (2026-11-14) — PR #30, merge 0995ff2
- ~~**SL5a** : `src/sophia/sorties.py` (`lire_sortie`, `lister_sorties`, `rendre_sorties`, avec `verifier_rebatie` de `sortie_lecteur.py`) ; `tests/test_sorties.py`, `tests/aide_echeance.py` ; zone dans `.claude/project.json` ; banc FIFO de `magasin.lire` (CR6). CR6 ramene a fait cote FIFO (orphelins portes par `magasin.retirer`).~~ ✅ **fait** (2026-11-14) — PR #30, merge 0995ff2, commit du lot 4e36a90 ; non deploye (pas de branchement moteur)

### V0-2b2b SL2b (residuels) — archive le 2026-11-14

- ~~**P3** : M7 non mesure sous `agent: lecteur` (`agent_type` du fil principal) ; une valeur autre ne donne que des refus.~~ ✅ **fait** (2026-11-14) — ferme par mesure (M7 interactif sur la VM, registre de mesures) : sous `agent: lecteur`, principal `agent_type` = « lecteur », sans `agent_id`. Mesure, pas fusion.

### V0-2 > V0-2b2b > SL5 — archive le 2026-11-14

- ~~claude-security SL5a + SL5b1~~ ✅ **fait** (2026-11-14) — 0 constat, `verified` (a lancer apres commit de SL5b1, decision Q-E).
- ~~SL5b1 : ECRIT, non commite, non fusionne (journal `debut_session` + crochet `SessionStart`)~~ ✅ **fait** (2026-11-14) — PR #32, merge 66ab585, commit du lot 66d3466 ; non deploye, inerte tant que le rendu du profil n'appelle pas le crochet (SL5b2). Corps de l'entree d'origine :
        Etat : code et tests ecrits dans l'arbre (`journal.py` : `Evenement.DEBUT_SESSION`,
        `MOTIFS_DEBUT_SESSION` ; `crochet_claude_code.py` : `DEBUT_SESSION`, `_debut_session` ;
        `tests/test_crochet_session.py` nouveau) ; 3 passes adverses (relecteur-hostile) closes, derniere
        classe C5 corrigee (KB1 a KB3), aucune passe de plus ; portes en cours ; en attente de commit/PR.
        **Inerte** tant que le rendu du profil n'appelle pas le crochet (SL5b2) : aucun effet au deploiement.
        Niveau predit 2 ; plus grave C3 (echelle C3, C3, C5, remontee a la personne apres la passe 2, decision A).

### V0-2b2b SL5 (SL5b2 et point RESERVE_COMPTE) — archive le 2026-11-14

- ~~SL5b2 : rendu `SessionStart --sorties` du profil sophia, lanceur `--sorties`, `sorties.RESERVE_COMPTE` public (point « `_RESERVE_COMPTE` a exposer »), refus de `$` a l admission, EXPLOITATION/DOMAINE (D6, Q4 revisee)~~ ✅ **fait** (2026-11-14) — PR #34, merge e3aa897, commit d62aeba ; non deploye

### V0-2b2b SL5 — Restes ouverts de SL5b2 — archive le 2026-11-14

- ~~**claude-security SL5b2 a lancer (non lance)**~~ ✅ **fait** (2026-11-14) — plage 66ab585..002154b, effort medium, 0 finding, `verified` (rapport CLAUDE-SECURITY-20261114-224007) ; SL5a+SL5b1 aussi fait (2f3e937..66d3466, 0 finding, `verified`).

### V0-2c Connexion longue duree et alertes (c1 code) — archive le 2026-11-15

- ~~**c1 Jeton** : fait sur la branche (077918a, `src/sophia/jeton.py`, Lecteur, EXPLOITATION §3.11) ; J7 strict garde (config dir remplace -> tous les `-p` suivants refuses `JETON`, repli Q2 inclus).~~ ✅ **fait** (2026-11-15) — PR #37 fusionnee, merge 2c9daa1

### V0-2c Connexion longue duree et alertes (c2) — archive le 2026-11-15

- ~~**c2 StopFailure** : code fait (hook `StopFailure` -> journal seul, nouvel evenement `arret_en_erreur` (cle `erreur`), journal v3 ; commit e1f00fa), relectures closes (passe adverse 1/3, C4 max), PR #38 fusionnee (merge cb4b8cd dans main).~~ ✅ **fait** (2026-11-15) — PR #38, cb4b8cd

### En cours / V0-2 / V0-2c — archive le 2026-11-15

- ~~**c3 fenetre `dir_fd` du lanceur** : code fusionne. Contrat F1 dans le registre. Fait (branche `v0-2c3-fchdir`) : `fchdir` sur une ancre (fd du repertoire d'execution) prise AVANT la revalidation sous verrou ; designation controlee apres la revalidation et dans `executer` ; refus `RepertoireRemplace` / « illisible » (autres OSError). Relectures normales + passe hostile 1 : plus grave C6, close. Porte pre-commit relancee apres tous les correctifs C6 : PASS, 7991 reussis, 0 echec, 15 ignores (234 s, 2026-11-15). Decision Q6 de la personne (2026-11-15) : reduire et documenter la fenetre revalidation -> ancrage ; residu = echange aller-retour pendant la revalidation (EXPLOITATION §1).~~ ✅ **fait** (2026-11-15) — PR #40, merge 4f91c49 (61ad41f) ; non deploye sur la VM.

### En cours / V0-3 — archive le 2026-11-15

- ~~V0-3b souvenirs (PR #42, e984777) : `src/sophia/souvenirs.py`, format et relecture validee des resumes ; passes hostiles 1 et 2 closes ; porte pre-commit finale : test:delta 8390 reussis, 0 echec~~ ✅ **fait** (2026-11-15) — PR #42 fusionnee, merge e984777

### En cours / V0-3 Memoire par resumes — archive le 2026-11-16

- ~~**V0-3f1 valeurs/style hors paquet** (branche `v0-3f1-valeurs-hors-paquet`). Code et tests faits ; relecture normale faite et corrigee ; passe hostile 1/3 sans constat ; claude-security non lance (fichier local ecrit par la personne, ni reseau ni secret). Decisions de la personne : absent/refuse = refus du lancement ; controles C0 hors `\n\t` et invisibles D10 refuses ; 16 Kio ; gabarit `docs/valeurs_et_style.exemple.md` ; fichier VM `aschnt:sophia` 0640.~~ ✅ **fait** (2026-11-16) — code fusionne, PR #44, bdda8d0 (commit du lot 7665b51) ; non deploye sur la VM ; restes ouverts conserves dans le fichier actif.

### En cours / V0-3 Memoire par resumes — archive le 2026-11-16

- ~~**V0-3f2** `sophia-oublier` (oubli d'un souvenir par la personne ; `oubli.py`, `tests/test_oubli.py`, `journal.py`, `souvenirs.py`, docs)~~ ✅ **fait** (2026-11-16) — PR #46, merge dfb32a3, commit 8fbe6c4 ; non deploye

### Cadrage : capacite d'agir sur l'infrastructure — archive le 2026-11-16

- ~~**Cadrage : capacite d'agir sur l'infrastructure** — decisions de la personne du 2026-11-16 (Q1..Q8, toutes en option recommandee) ; revision de `docs/cadrage.md` (§2, §4 et nouveau §4.1, §6, §7, §9). Aucun code. Registre : `/home/aschnt/projets/registres/sophia-capacite-infra.md`.~~ ✅ **fait** (2026-11-16) — PR #50 fusionnee, main@6e225ed

### En cours / V0-3 Memoire par resumes — archive le 2026-11-16

- ~~**V0-3c** `transcription_claude_code.py` : FAIT SUR BRANCHE `v0-3c-transcription` (code + `tests/test_transcription_claude_code.py`), NON FUSIONNE, PR a ouvrir. Detail au registre sophia-v0-3, section V0-3c.~~ ✅ **fait** (2026-11-16) — PR #51, main@40255f6

### En cours / V0-3 — archive le 2026-11-17

- ~~V0-3a releve VM : releve J+1 (2026-11-17 11:33 CET, VM) : echantillon `-tmp-mesure-sl5b-p/975e5469-...jsonl` present et inchange (sophia:sophia 0600, 125890 o, mtime 2026-11-16 14:31:41) ; aucune purge du moteur a J+1 ; releve de structure fait le 2026-11-16~~ ✅ **fait** (2026-11-17) — comparaison taille+mtime seulement (pas de sha256 initial)
- ~~V0-3d1 (agent resumeur + lancement : `agents.py`, `prompts/resumeur.md`, `resumeur_claude_code.py`, `_lancer` avec stdin, `souvenirs.souvenir_present`, `docs/EXPLOITATION.md`, bancs)~~ ✅ **fait** (2026-11-17) — PR #54, merge 6dcd585, commit 2881f8a ; non deploye ; claude-security non lance (reste dans l'actif)

### V0-3 Memoire par resumes / V0-3d — archive le 2026-11-17

- ~~**V0-3d2a** (oubli anticipe) : **ECRIT, TESTE, RELU, NON COMMITE, NON FUSIONNE** (branche
      `v0-3d2a-oubli-anticipe`, base main@86b7daa, PR a ouvrir). Relu : normale + 3 passes
      hostiles (C0 -> C0 -> C3, budget 3/3 consomme, pas de passe 4). Porte pre-commit :
      PASS apres `reporter_oublis` (9730 reussis, 0 echec) ; **porte pre-commit finale (apres la
      prose C5) : PASS** (9735 reussis, 0 echec, 2026-11-17). Contenu : liste d'oubli lue
      dans le journal (`journal.sessions_oubliees`), verrou de la memoire
      (`souvenirs.verrouiller_memoire`), `sophia-oublier` Q1-Q3 (oubli anticipe), brique
      `sophia-reporter-oublis` (`reporter_oublis.py`, script dans `pyproject.toml`),
      `docs/EXPLOITATION.md`, `docs/DOMAINE.md`, bancs. **Rotation du journal INTERDITE**
      (procedure retiree d'`docs/EXPLOITATION.md`, renvoi registre H1, H5, H6) ; la brique est
      gardee, appelee par aucune procedure. Les defauts C3 de la passe 3 et le reste sont au
      chantier « Outil de rotation root du journal » (section A faire). **A valider par la
      personne a la PR** (valeurs supposees, non posees) : attente du verrou de la memoire 10 s ;
      invariant court du manifeste (`.claude/project.json` dit encore « pas de rotation sans
      report des oublis » : a reformuler avec la rotation interdite).
~~ ✅ **fait** (2026-11-17) — PR #56, merge 638a955 (commit 5df7211), non deploye.

### En cours / V0-3 / V0-3d2b — archive le 2026-11-18

- ~~V0-3d2b : commande `sophia-resumer` (`src/sophia/resumer.py`, entree `pyproject.toml`, bancs `tests/test_resumer.py`, EXPLOITATION §3.14, DOMAINE)~~ ✅ **fait** (2026-11-18) — PR #58, merge 2e874d4 ; claude-security 0 finding `verified` ; trois passes hostiles. Non deploye (voir « Correctif F_SEAL »).
- ~~V0-3d2b (b) geste root `install -d -o sophia -g sophia -m 0700 /srv/sophia/resumeur`~~ ✅ **fait** (2026-11-18) — par la personne, verifie sophia:sophia 0700.
- ~~V0-3d2b (a) mesures VM : fuseau (`Europe/Brussels`), `/srv/sophia/memoire` absente (`memoire_absente`), `_exiger_ancetres` sur `/srv/sophia/resumeur`, verrou memoire avec fenetre 4 Mio (~0,5 s << 10 s, tmpfs et ext4), `flock -n` concurrents, origine des repertoires d1 (mesures VM de d1 sans `CLAUDE_CODE_DISABLE_AUTO_MEMORY`)~~ ✅ **fait** (2026-11-18) — registre sophia-v0-3, « Mesures VM V0-3d2b » ; les ancetres ne valent que sous la cale de mesure F_SEAL.
- ~~V0-3d2b (c) K1/K2, alternatives de code non retenues (presence avant borne)~~ ✅ **fait** (2026-11-18) — ferme par decision de la personne : comportement garde, documente.
- ~~V0-3d2b mutation de `resumer.py` non jouee~~ ✅ **fait** (2026-11-18) — mutants ponctuels main@2e874d4 : 8/8 tues.
- ~~V0-3d2b (e) invariant P4 du manifeste reformule~~ ✅ **fait** (2026-11-18) — PR #58 ; l'ouvert correspondant de d2a tombe.

### En cours / V0-2 — archive le 2026-11-18

- ~~**V0-2 Garde-fous et journal** — EN COURS, decoupe en trois lots~~ ✅ **faux/perime, retire** (2026-11-18) — audit exterieur : tout le code V0-2 est fusionne (PR #1 a #40) ; entree renommee « V0-2 : deploiement et mesures ».
- ~~chaine des livraisons PR #1 a #34 (V0-2a 0468f8a, V0-2b1 2d4b80b, V0-2b2a 35e70dd, V0-2b2b SL1..SL5b2 jusqu'a e3aa897, « reste V0-2c »)~~ ✅ **fait** (2026-11-18) — tout fusionne dans main ; la phrase « reste V0-2c » etait fausse (c1 PR #37 2c9daa1, c2 PR #38 cb4b8cd, c3 PR #40 4f91c49 fusionnes). Texte d'origine :
  >   - V0-2a Noyau des garde-fous : **livre** (PR #1, 0468f8a) ; restes
  >     ouverts dans « A faire ». V0-2b1 **livre**
  >     (PR #2, 2d4b80b) ; V0-2b2a **livre** (PR #3, 35e70dd) ; V0-2b2b SL1 **livre** (PR #4, 9f81ec8), SL2a **livre** (PR #5, 3fecf2d), SL2b **livre** (PR #6, 372d065), SL2c **livre** (PR #7, 708c2d8), SL3 **livre** (PR #8, f53ac33), SL4a1 **livre** (PR #9, 58ba3f7), SL4a2 **livre** (PR #10, 5841117) ; SL4b1a **livre** (PR #11, 8c9b5cc) ; SL4b1b1 **livre** (PR #12, 0ec8fe1) ; SL4b1b2a **livre** (PR #13, cfe4069) ; SL4b1b2b1 **livre** (PR #15, 3bbfb79) ; SL4b1b2b2 **livre** (PR #16, 61fab9b) ; SL4b2a **livre** (PR #18, a0b042d) ; SL4b2b **livre** (PR #20, 052611f) ; SL4b2c **livre** (PR #22, 8e690c9) ; SL4b2d **livre** (PR #23, 1a2c2b4) ; SL4b2d-suite **livre** (PR #25, 0e10b20) ; SL4b2e **livre** (PR #26, 2559f9a) ; SL4b2f **livre** (PR #28, 176fb02) ; SL5a **livre** (PR #30, 0995ff2) ; SL5b1 **livre** (PR #32, 66ab585) ; SL5b2 **livre** (PR #34, e3aa897 ; non deploye) ; reste V0-2c.
### A faire / v0 — lots — archivé le 2026-11-18

- ~~**Correctif F_SEAL (V0-3d)** : `/opt/sophia/venv` (3.14.10 python-build-standalone) n'expose ni `fcntl.F_SEAL_*` ni `fcntl.F_ADD_SEALS`, `import sophia.resumeur_claude_code` echouait. Repli sur les constantes de `<linux/fcntl.h>` (`_F_ADD_SEALS` 1033, `_SCELLES` 15), garde d'import sous python-build-standalone (`.github/importer_tout.py` + etape CI), unite de manifeste pour `tests/test_resumeur_claude_code.py`. Mesure VM 2026-11-18 sur copie : import, 29 modules, scellements 15, EPERM confirmes.~~ ✅ **fait** (2026-11-18) — PR #60, fusion 48f3827 (c86e489, 16b3b2c) ; CI verte sur main (run 44271656076), etape « Importer tous les modules sous python-build-standalone » jouee sur runner. Non deploye : le deploiement rejoint celui de V0-3d (suivi dans « En cours »).

### En cours / V0-3 Memoire par resumes, restes ouverts de V0-3 — archive le 2026-11-18

- ~~**V0-3e1** (crochet + journal + borne, **inerte**) : `crochet_claude_code.py` (`--memoire` en 8e element d'argv, `_rendre_memoire`, `_debut_memoire`, `SOUVENIRS_SESSION` = 5), `journal.py` (`debut_memoire`, motifs `memoire_*`, `Comptes`), `souvenirs.py` (`RENDU_MAX` = 3851, `TROP_LONG` : decision K1), DOMAINE/EXPLOITATION. Decisions : Q-A N = 5, Q-B s'arreter au premier souvenir qui ne tient pas, Q-D `--sans-memoire` = aucun hook, K1 par la borne.~~ ✅ **fait** (2026-11-18) — PR #62, c8483e0, merge 30c4901 ; non deploye ; residus N1, N3, K4, C3 et Q-C restent ouverts dans le fichier actif.

### A faire > Autres — archive le 2026-11-19

- ~~**Inodes de /tmp epuises par la suite complete** — remede `tmp_path_retention_policy = "failed"` dans `[tool.pytest.ini_options]` de `pyproject.toml` ; bancs `tests/test_config_pytest.py`. Mesure : +15 inodes par suite complete au lieu de ~220k-440k (constat d'origine 2026-11-16 ; ENOSPC au 3e passage, incident 2026-11-15).~~ ✅ **fait** (2026-11-19) — PR #65, merge `3453d0b` (commit `1b356e1`).

### v0 — lots — archive le 2026-11-20

- ~~**Manifeste : `tests.unites` trop large / unites manquantes** (branche `manifeste-unites-tests`, registre `registres/sophia-manifeste-unites.md` ; `.claude/project.json` affine : `tests.unites` par unite, `tests.ignorer` sans `*.md`)~~ ✅ **fait** (2026-11-19) — PR #67 fusionnee.

### Autres — archive le 2026-11-20

- ~~**`re._cache` retient le contenu du document** (decision de la personne, 2026-11-12) : `_iban_present` n'utilise plus `re` (recherche litterale bornee, `_occurrence_bornee` dans `src/sophia/sortie_lecteur.py`) ; bancs `tests/test_sortie_lecteur_cache.py`~~ ✅ **fait** (2026-11-19) — PR #68 fusionnee (branche `sortie-lecteur-re-cache`). Le volet interning reste ouvert, remonte en entree autonome.

### Autres — archive le 2026-11-20

- ~~**Horloge injectable pour `journal.Entree.t` / `ecrire`** (code de production, implementeur) : parametre `horodater` sur `crochet_claude_code.traiter`, `oubli.main`, `reporter_oublis.main` ; `journal.horodatage_courant` (ex-`_maintenant`) et `horodatage_de_secours` ; bancs `test_f1_la_ligne_est_celle_d_une_entree_invalide_ordinaire` et `test_commande_oublie_toutes_les_copies_code_zero` comparent la ligne entiere.~~ ✅ **fait** (2026-11-19) — PR #69 fusionnee dans main (branche `horloge-injectable-journal`) ; residus a..d restes ouverts dans RESTE_A_FAIRE.md

### Autres — archive le 2026-11-20

- ~~**Volet interning du banc de retention (`re._cache`)** : le volet interning (`interne_delta == 0` dans `_mesurer`) n'avait pas de garde positive ; temoin `sys.intern` ajoute (tests/test_sortie_lecteur_cache.py), banc rattache au manifeste. Le defaut `re._cache` lui-meme : PR #68.~~ ✅ **fait** (2026-11-20) — PR #70 fusionnee (merge abc99c5)

### En cours / V0-3 Memoire par resumes — archive le 2026-11-20

- ~~  - **Prealable de la mesure VM de V0-3e2** : FAIT le 2026-11-19. `/srv/sophia/memoire` et `/srv/sophia/resumeur`
      (2026-11-18), `/srv/sophia/valeurs_et_style.md` (gabarit, aschnt:sophia 0640) et roue de la branche (git archive
      05d2e67, `uv build --wheel`, dans `/opt/sophia/venv`) sont en place ; la VM porte donc V0-3e2 @05d2e67, NON fusionne.~~ ✅ **fait** (2026-11-20) — prealable de la mesure VM de V0-3e2, fait le 2026-11-19 ; PR #64 fusionnee (3742a22).
- ~~  - **V0-3e2, CI rouge puis verte (2026-11-19)** : les 2 premiers runs de la PR #64 ont echoue sur
      `tests/test_resumer.py::test_un_oubli_au_bout_d_une_fenetre_pleine_est_vu` (« descripteur laisse ouvert »).
      Cause : `tests/test_quarantaine.py::test_b13_verrou_tenu_par_un_autre_processus_refuse` ne fermait pas
      `detenteur.stdout` (Popen PIPE) ; le tube, retenu par un cycle `pytest.raises`/cadre, etait ferme par le GC
      au milieu d'un banc ulterieur ; les bancs ajoutes par V0-3e2 ont deplace le moment du GC. Correctif tests
      seuls, commite (05d2e67) : fermeture du tube, `gc.collect()` avant chaque instantane « avant » de
      `/proc/self/fd` (14 fichiers de tests), fixture `append_sur` a fermeture deterministe. Pas de `gc.collect()`
      avant « apres », volontairement (ne pas masquer une fuite de production). **CI relancee : VERTE sur 05d2e67 (SUCCESS, CLEAN, 2026-11-19)**, puis ec800fb pousse (pre-commit et pre-push verts, 10536/0).~~ ✅ **fait** (2026-11-20) — CI de la PR #64 verte, fusionnee (3742a22).
- ~~  - **V0-3e2** (rendu + lanceur) : **EN COURS, code ecrit, teste, relu et commite (24ca5d9, correctif de tests 05d2e67), NON fusionne** (branche
      `v0-3e2-rendu-lanceur`, base main@30c4901) ; **PR #64 prete a fusionner (sortie du brouillon le 2026-11-20), non fusionnee ; mesure VM COMPLETE**. **Mesure VM des deux hooks faite le 2026-11-19**
      (3 lancements `--memoire`, moteur 2.1.322, managed inchange) : deux hooks distincts (pas de fusion d'argv), deux contextes
      presents ; ordre NON stable (1 run memoire puis sorties, 2 runs l'inverse) ; separation par une ligne vide, chaque bloc garde
      son en-tete et sa ligne de comptes (la crainte de concatenation sans delimiteur ne se realise pas) ; memoire vide : en-tete
      et comptes injectes quand meme. **Mesure du 2026-11-20** (moteur 2.1.322, roue @05d2e67, lanceur reel `--memoire /srv/sophia/memoire`, memoire vide ; comptes seuls) :
      **`/compact`** (session 3984a642) : le `SessionStart` source `compact` relance les DEUX hooks (seconde paire `debut_session` +
      `debut_memoire` au journal, comptes `injectes 0`) ; le resume de compaction ne contient AUCUN des deux en-tetes et la premiere requete
      apres compaction porte chaque en-tete UNE fois : pas de reinjection verbatim en double. **Remote Control** (session 5d6ca613) : les deux
      hooks `SessionStart:startup` et les deux en-tetes atteignent le modele sous RC (requete du tour envoye du telephone). **`/clear` depuis
      le telephone** (session 6309798b) : declenche `SessionStart:clear`, deux hooks, deux en-tetes (Q-D de SL5b2 : mesuree). Residu
      (EXPLOITATION, residu « compact ») : le resume peut PARAPHRASER l'injection precedente (observe) ; poids reel avec de vrais souvenirs non mesure
      (memoire vide). **Separation par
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
      **Ce qui bloque la fusion** : plus rien cote mesure (mesure VM des deux hooks, `/compact`, RC : faites) ni cote prealable (valeurs_et_style pose, roue deployee, 2026-11-19) ; reste la fusion, a la personne. Residus documentes : EXPLOITATION §2.5 (frontiere UTF-8, fenetre
      `getcwd` -> `execve`, recouvrement de montage apres `fchdir` par root seul, refus de locales plus
      strictes que necessaire : `LC_ALL=UTF-8`, noms sans `.jeu`) et §1.
      **Incident passe 2** : session du moteur ouverte par erreur, reste efface sur accord de la personne.~~ ✅ **fait** (2026-11-20) — V0-3e2 (rendu + lanceur) FUSIONNE, PR #64, commit de fusion 3742a22 (2026-11-20) ; non deploye (la VM porte la branche @05d2e67, code identique). Restes ouverts reportes dans « Restes ouverts de V0-3e » du fichier actif.

### Autres — archive le 2026-11-20

- ~~Banc instable en CI `tests/test_arrets_du_terminal.py::test_ctrl_z_pendant_le_vidage_n_arrete_qu_apres_la_liberation_de_rl[sophia-reprendre]` : cause du rouge CI (EACCES de `os.setpgid` du parent apres exec du fils, tolere) et seconde course (SIGCONT avant `waitpid(WUNTRACED)`, garde `pid.arrets`, moniteur `WUNTRACED | WCONTINUED`, `pid.reprises`, diagnostic joint aux echecs)~~ ✅ **fait** (2026-11-20) — PR #71 fusionnee (fea30b1) ; residu « jamais arrete apres le vidage » reste ouvert dans le fichier actif.

### v0 — lots — archive le 2026-11-21

- ~~**Resume trop long** (lot de code)~~ ✅ **fait** (2026-11-21) — PR #74 fusionnee, commit de fusion a06734f (code 3729e3f, deploye sur la VM le 2026-11-21 02:45 ; A1 refait conforme : rc 0, relance rc 3). Defaut corrige : resume trop long refuse `TROP_LONG` apres l'appel paye ; bornes du resumeur 800 / 5x150, validation inchangee 2000 / 12x300, `RENDU_MAX` 3851. Source : registre `sophia-v0-3.md`.

### En cours > V0-3 Memoire par resumes — archive le 2026-11-21

- ~~Zone de risque `souvenirs.py` a declarer au manifeste~~ ✅ **fait** (2026-11-21) — deja declaree dans `.claude/project.json` ; entree perimee constatee par le lot « Dettes souvenirs.py ».

### En cours — archive le 2026-11-21

- ~~**Lot « Dettes souvenirs.py »** — commite (7409116), branche `dettes-souvenirs`, code et tests (694 verts sur test_resumer + test_souvenirs, regression [f]), passes adverses 3/3 closes~~ ✅ **fait** (2026-11-21) — PR #76, merge ebe014c ; non deploye (VM a main@a06734f)

### V0-3e (Restes ouverts) — archive le 2026-11-21

- ~~**Dettes `_publier` / `MEMOIRE_RETIREE`** : `_publier` duplique `magasin._lier_sortie` ; `ecrire_souvenir` sans controle `MEMOIRE_RETIREE`~~ ✅ **fait** (2026-11-21) — PR #76, merge ebe014c : `_publier` ne duplique plus `magasin._lier_sortie`, `ecrire_souvenir` controle `MEMOIRE_RETIREE`

### Autres — archive le 2026-11-21

- ~~**[j] [k] (ex-passe hostile 3 du lot « Dettes souvenirs.py »)** — CORRIGES sur la branche `sigint-annonce-fermeture`,~~
  commite f69a6b2, en PR #78, non fusionne (a archiver une fois fusionne). [j] messages prudents « peut-etre liste(s) / rendu »
  dans resumer, oubli, declenchement (`sophia-deposer`) et reprise ; `reporter_oublis` sans defaut, non touche. [k] prose
  seule de `magasin._lier_sortie` (fenetre post-lien, fermeture comprise : le nom est publie), code inchange.
  Source : registre `sophia-v0-3.md`, « Lot « SIGINT annonce et fermeture » [j] [k] ». ✅ **fait** (2026-11-21) — fusionne, PR #78 (merge 8beb335) ; NON deploye sur la VM.

### Autres — archive le 2026-11-22

- ~~**Lot dedie « Fin de processus sous SIGINT (`depot._terminer`) »** — correctif `os._exit` apres `main` + masque SIGINT par l'appel C (D6) ; `depot._flux_perdu` supprime ; crochet `__main__` en `os._exit(main())` (sans masque, D2). Registre : `sophia-sigint-terminer.md`.~~ ✅ **fait** (2026-11-22) — PR #79 fusionnee (merge 6ba5dac, commit du lot 6570d87) ; deploye sur la VM le 2026-11-22 (main@6ba5dac).

### En-tete / suivi — archive le 2026-11-22

- ~~Suivi : « main@6ba5dac deploye sur la VM, archivage du lot Fin de processus sous SIGINT » (PR #80, suivi seul)~~ ✅ **fait** (2026-11-22) — fusionnee, merge 9c2230d

### Autres — archive le 2026-11-22

- ~~Fuite de descripteur preexistante (V0-1) : `_ecrire_settings` (`src/sophia/lanceur.py`) : fd ouvert par `open(..., closefd=False)` et ferme une seule fois ; banc de regression sur `/proc/self/fd` dans `tests/test_lanceur.py`~~ ✅ **fait** (2026-11-22) — lot « Banc ecrivains et fuite de fd », PR #81, merge 9b8c529 (commit 54220e4). Non deploye a cette date.
- ~~Banc instable en CI : `tests/test_journal_relecture.py::test_v1_des_ecrivains_continus_n_affament_pas_le_verrou_partage[4-reperer]` : precondition en sonde bornee + `pytest.skip`, assertion du verrou intacte~~ ✅ **fait** (2026-11-22) — lot « Banc ecrivains et fuite de fd », PR #81, merge 9b8c529 (commit 54220e4).

### Autres — archive le 2026-11-22

- ~~**C3 preexistant : `_ecrire_settings` laisse des `.settings-*` orphelins**~~ ✅ **fait** (2026-11-22) — lot « Balayage des .settings-* orphelins », PR #82, merge 5eecd90 : verrou flock du config dir, temporaires `.sophia-settings-XXXXXXXX` (`PREFIXE_SETTINGS`), balayage au lancement suivant. Registre `/home/aschnt/projets/registres/sophia-balayage-settings.md`. Non deploye (VM sur 6ba5dac).

### A faire / v0 — lots — archive le 2026-11-22

- ~~**Souvenir invalide au nom valide : la session reste bloquee** — `souvenir_present` applique la regle de la relecture et rend `bool | CodeIllisible` ; `sophia-resumer` rend code 1 `souvenir present mais ecarte <code>, rien n'est resume` avant tout appel au modele. Decisions D1-D4 du 2026-11-22 ; passe hostile 1 : C5 (prose) corrigee ; geste de liberation : EXPLOITATION §3.14. Registre `/home/aschnt/projets/registres/sophia-souvenir-invalide.md`.~~ ✅ **fait** (2026-11-22) — fusionne (PR #83, commit c6d2886, merge 8b66686), NON deploye (deploiement avec le geste root `memoire-ecartee`, voir RESTE_A_FAIRE.md).

### Reste a faire (entrees ouvertes) — archive le 2026-11-22

- ~~**Miroir C4 sur `_verifier`** — EN COURS (2026-11-22, branche `miroir-c4-verifier`, non fusionne, bancs seuls, niveau 0 ; registre `/home/aschnt/projets/registres/sophia-miroir-c4.md`). (souvenirs.py, relecture d'un texte tiers ; hors lot, passe 3) : mutants
  `affirmations[:1]`, `positions[:2]`, `affirmations[:4]` survivent (1141 verts). A faire : bancs de revalidation avec
  l'element fautif au dernier rang, comme F8 cote resumeur. Source : registre, F8.~~ ✅ **fait** (2026-11-22) — PR #84, merge 7827f42 sur main (bancs seuls : `test_un_element_trop_long_est_refuse_a_tout_rang_et_la_borne_exacte_admise`, 4 mutants tues) ; registre `/home/aschnt/projets/registres/sophia-miroir-c4.md`

### En cours / Lot « mesures VM post-deploiement » — archive le 2026-11-23

- ~~Mesures « Avant deploiement SL5b2 » : P3, fd 1 du crochet sous Bun, crochet tue ou expire ; M-S1 (cles de l'entree) ; cgroup, V8, D2 (comptes), `st_nlink` apres `rmdir` ; Q-D~~ ✅ **fait** (2026-11-23, passe 2 ; Q-D 2026-11-20) — registre `sophia-v0-3`, « Mesures VM post-deploiement, passe 2 » ; ecarts reportes en « A faire » (P3, C2, C5, F2 errno, P-1 b).
- ~~Non mesure sur le FS de la VM : `st_nlink` d'un fd de repertoire apres `rmdir`~~ ✅ **fait** (2026-11-23) — ext4 : 0 apres `rmdir`, conforme.

### Autres — archive le 2026-11-23

- ~~**Decision personne P3 (classe C4 ; source : registre `sophia-v0-3`, passe 2, 2026-11-23)** : crochet `SessionStart`
  sur 10 000 sorties, bout en bout : chaud < 1 s, pire froid 1,28 s (bande 1-2 s : decision a la personne). Garder
  `ECHEANCE_S` = 2 s (marge 0,72 s) ? Un vrai froid (`drop_caches`, geste root) n'est pas mesure (la passe a evince les pages
  par `posix_fadvise`, inodes et dentries restent en cache).~~ ✅ **fait** (2026-11-23) — Decision : `ECHEANCE_S` = 2 s gardee (pire froid 1,28 s, marge 0,72 s), pas de mesure `drop_caches`.
- ~~**C5 M-S1 en `-p` (source : registre `sophia-v0-3`, passe 2)** : en `-p`, les hooks `StopFailure` sont lances puis tues
  a la sortie du moteur (8 cas sur 8) : aucune ligne `arret_en_erreur` pour le Lecteur ; EXPLOITATION §2.2 (ligne
  `StopFailure`) promet la ligne sur les deux profils. Corriger la prose, ou reclasser C3 si l'alerte du Lecteur est
  requise (a la personne). Perte d'alerte seule, non atteignable par un tiers.~~ ✅ **fait** (2026-11-23) — Decision : doc corrigee (EXPLOITATION §2.2), pas le code.

### Autres — archive le 2026-11-24

- ~~**Lot cgroup : fermer le gel `cgroup.freeze` sous `sudo -u sophia`** — **EN COURS, branche `lot-cgroup-exiger-i`, PR non encore ouverte** (non fusionne). « Exiger `-i` » par sudoers est IMPOSSIBLE (man sudo/sudoers.c + mesure M2 du 2026-11-23 : une regle limitee refuse `-i`). Decision de la personne (2026-11-23) : drop-in `Defaults>sophia pam_service=sudo-i` (mesure M3 : ferme le gel avec ou sans `-i`). Seul deposant : aschnt (admin) ; C2 theorique aujourd'hui. **Fait sur la branche** : EXPLOITATION §3.15 (geste) et corrections §4/§5. **Reste, apres fusion** : poser §3.15 sur la VM (geste root, A FAIRE). Source : registre `sophia-cgroup-i` ; origine : registre `sophia-v0-3`, passe 2 (C2) : sans `-i`, PAM `sudo` (sans `pam_systemd`) laisse le processus dans le scope du deposant, qui peut ecrire 1 dans `cgroup.freeze` verrou tenu (effet F1-1 ; mesure `frozen 1`).~~ ✅ **fait** (2026-11-23) — PR #88 fusionnee, 078521c (merge de 84f7c9b) : doc EXPLOITATION §3.15 ; le geste root reste a poser sur la VM (entree ouverte).

### Autres — archivé le 2026-11-25

- ~~**Banc de `tests/test_oubli.py` : memoire laissee en mode 0500 sous /tmp** (remise du mode au teardown pour ce fichier ; les onze autres fichiers : entree SF6)~~ ✅ **fait** (2026-11-24) — lot « Restes de V0-3e2 », PR #90 fusionnee (854b1a2)
- ~~**Frontiere UTF-8 et refus de locale non UTF-8 pour le Lecteur et le resumeur** : `lecteur_claude_code` et `resumeur_claude_code` appellent la garde ; residus a part (SF2, H1-3, H2-1)~~ ✅ **fait** (2026-11-24) — PR #90 fusionnee (854b1a2)
- ~~**Messages preexistants qui citent un chemin en clair** : resolu par le refus d'un `--config-dir` non UTF-8 et un PATH sans valeur ; textes de `verifier_confiance_dossier` / `verifier_config_dir` (D11/D15) gardes par decision ; voisin restant : `commande_crochet`~~ ✅ **fait** (2026-11-24) — PR #90 fusionnee (854b1a2)
- ~~**Mode 0500 non documente en EXPLOITATION §2.5** : comportement documente en §2.5 ; reste ouvert a part : controle `W_OK` avant l'appel au modele~~ ✅ **fait** (2026-11-24) — PR #90 fusionnee (854b1a2)
- ~~**Dette de testabilite : fixture autouse de locale**~~ ✅ **fait** (2026-11-24) — PR #90 fusionnee (854b1a2)


### Autres — archivé le 2026-11-30

- ~~**Voisin `lanceur.commande_crochet` : chemin en clair** : `commande_crochet` ne cite plus le chemin (`interpreteur : introuvable` / `chemin absolu attendu`), non UTF-8 = `EncodageRefuse` `interpreteur`. Enonce d'origine (source : registre `sophia-restes-v0-3e2`) : le message `interpreteur introuvable : {sys.executable!r}` cite un chemin en clair, comme ceux traites par le lot. Non traite.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Residu SF2 (C3 accepte, contrat ; source : registre `sophia-restes-v0-3e2`)** : `lanceur.DetailEncodage` (StrEnum, categorie fermee, sans nom ni valeur) et `EncodageRefuse.detail`, porte par le Lecteur (`LectureRefusee`), le resumeur (`ResumeRefuse`) et les rendus reprendre/deposer/resumer. Enonce d'origine : un seul code `encodage` ne dit pas quelle variable corriger. Piste : detail ferme (locale / valeur / nom).~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Residu SF6 (source : registre `sophia-restes-v0-3e2`)** : filet autouse `arbres_temporaires_rouverts` (`tests/conftest.py`, remet 0700 sur tout `tmp_path`, sans suivre les liens), prouve par `tests/test_conftest_arbres.py` ; inodes /tmp apres suite complete : 2 %. Enonce d'origine : onze autres fichiers de bancs posent des `chmod` 0o000/0o300/0o500 sans remise au teardown (memoire inodes /tmp : un `rm -rf` seul ne vide pas). Non traite.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Horloge (residu a)** : `main` et `_calculer` de `crochet_claude_code` exposent `horodater`, bancs a 3 arguments. Enonce d'origine : `crochet_claude_code.main`/`_calculer` n'exposent pas `horodater` (bancs `tests/test_crochet_session.py:1753,1768` a 2 arguments) ; les bancs en sous-processus, dont celui du lecteur (`tests/test_lecteur_claude_code.py` ~l.3017, deja immunise), restent sur l'horloge reelle.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Horloge (residu b)** : aucun changement de production (`tcs.session` transmet `**kw`) ; `horodater` fixe, regex retiree. Enonce d'origine : `tests/test_crochet_memoire.py:1198` normalise `t` par regex ; desserrable par `horodater=` (si `tcs.session` transmet `**kw`).~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Horloge (residu c)** : `reporter_oublis` construit la ligne avant d'ecrire ; refus dedie `ligne d'oubli non construite`, banc des horloges qui levent. Enonce d'origine : message vague « interrompu, des oublis ont pu etre reportes » de `reporter_oublis.main` quand l'horloge echoue ; aucun banc S3 cote report.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Horloge (residu d)** : prod juste (`horodatage_de_secours`), banc ajoute pour le `close` en `OSError` (SessionStart et PreToolUse). Enonce d'origine : chemin `close` en echec avec horloge a etat (la ligne primaire reussit puis `_journaliser_erreur` rappelle l'horloge) non couvert.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Banc fragile (temporisation)** : `pthread_kill` vers le fil courant et etat SIGINT pose par le banc ; cause de l'echec d'origine non reproduite (0/600). Enonce d'origine : `tests/test_souvenirs.py::test_une_interruption_juste_apres_le_lien_laisse_le_nom_publie_et_complet`
  a echoue une fois (« DID NOT RAISE KeyboardInterrupt ») sous charge (3 pytest concurrents) ; depend du moment
  d'arrivee du SIGINT auto-envoye. A faire.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)
- ~~**Delta de test escalade en suite complete par V0-3e2** : constat V0-3e2 perime (corrige par 3dc1962, la cle fourre-tout `src/sophia/` a ete retiree) ; `.gitignore` en `ignorer`, `.python-version` et `tests/conftest.py` en `tout_si`, `tests/test_conftest_arbres.py` rattache ; le delta n'escalade plus. Enonce d'origine (cible `tests/`, 22 fichiers ; lot fusionne, PR #64) :
  verifier `tests.unites` du manifeste `.claude/project.json` (voir aussi la dette « `tests.unites` trop large »). A faire.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)

### Autres (sous « Restes de V0-3c ») — archivé le 2026-11-30

- ~~**Dette d'outillage** : la cle fourre-tout `src/sophia/` est retiree (3dc1962), chaque module porte `tests/test_definitions_neutres.py`, aucun orphelin de `src/` et `tests/`. Enonce d'origine : la carte `tests.unites` ne rattache pas les gardes transversales (ex. `tests/test_definitions_neutres.py`, liste des adaptateurs) a un nouveau module : faux negatif du delta vu au pre-push de V0-3c.~~ ✅ **fait** (2026-11-25) — lot « Résidus », PR #91, merge 4a64a66 (commit 715a7a2)

### Cadrage : capacite d'agir sur l'infrastructure / I-1 Lecture seule de l'infra — sous-lot I-1a archive le 2026-12-01

- ~~**I-1a (noyau A0 pur : `src/sophia/executant_requete.py`, `src/sophia/executant_parcours.py`, bancs `tests/test_executant_requete.py` et `tests/test_executant_parcours.py`)** : 4 passes adverses (budget releve de 2 a 4 par la personne ; echelle C2, C3, C3, C3) ; forme finale « registre sans masque » decidee par la personne le 2026-12-01.~~ ✅ **fait** (2026-12-01) — PR #92 fusionnee dans main (merge 216dc9f), incluant 40065cd (test `test_du_liens_durs_comptes_une_fois` independant de la taille des repertoires, CI ext4). L'entree I-1 parente reste ouverte (I-1b..I-1g).

### Cadrage : capacite d'agir sur l'infrastructure — archive le 2026-12-03

- ~~**I-1b1** (pur ; references (HMAC), noms approuves, schema du rapport ; `executant_reference.py`, `executant_noms.py`, `executant_rapport.py` + bancs ; contrat revision 5, 4 passes adverses, C3 au plus). Hors modele de menace (decision de la personne, 2026-12-01) : appelant Python hostile du meme processus.~~ ✅ **fait** (2026-12-01) — PR #94, merge e8022c2 (commit d4ada13). Residus d'I-1b1 (PR1, PR2, coherences de `decoder_rapport`, cadre appelant detenteur de la cle) restes ouverts dans RESTE_A_FAIRE.md.

### I-1 Lecture seule de l'infra (sous-lot I-1b2) — archive le 2026-12-03

- ~~**I-1b2** (ECRIT sur `lot-i1b2-magasin-noms`, 2026-12-03 ; relectures faites : normale, echecs silencieux, 1 passe adverse (C5 au plus, regle d'arret) ; PR a ouvrir ; NON fusionne) : livre = magasin des noms en octets (`src/sophia/executant_magasin_noms.py`) + commande `sophia-noms` (`src/sophia/noms.py`, entree `sophia-noms` de `pyproject.toml` ; imprime la ligne a ajouter au fichier root). **Decisions de la personne du 2026-12-03** : Q-P1 rendu STRICT seul (`rendu_terminal` + hex), a rouvrir si l'usage est penible (repli visuel du terminal : composant parent <= 255 o, ligne `nom` repliee sous 68 colonnes) ; Q-P2 fichier corrompu = ECHEC FERME (le magasin refuse jusqu'au retrait root) ; Q-P3 `sudo -u sophia-exec`, sans groupe de lecture. Resolution ref -> `Cible` : SORTIE d'I-1b (C-1), au premier lot qui ouvrira un canal de requete. Residus d'I-1b2 : voir « Report d'I-1b » (I-1d).~~ ✅ **fait** (2026-12-03) — PR #95, merge e5c2c5a (commit 9cf3c08)

### I-1 Lecture seule de l'infra (sous-lot I-1c) — archive le 2026-12-23

- ~~**I-1c** (journal de l'executant) — ECRIT sur `lot-i1c-journal-executant` (2026-12-04), PR a ouvrir, **NON fusionne** : `src/sophia/executant_journal.py` + EF-7 (`rejet` sur `illisible`, `executant_requete.py`) + EXPLOITATION §3.16 ; relectures faites (normale, echecs silencieux, 1 passe adverse : aucun constat). Decisions de la personne du 2026-12-03 : QP-c1 `sophia-noms` non journalise ; QP-c2 fichier 0600 sophia-exec, tirage par `sudo -u sophia-exec` (I-1f). EF-7 n'est plus a trancher.~~ ✅ **fait** (2026-12-04) — PR #96, merge 8a06d07 (commit 08f12b1)

### Autres — archive le 2026-12-24

- ~~**Banc instable sous charge : `tests/test_executant_parcours.py::test_rev5_r16_attente_gestionnaire_en_pause_pendant_du_ne_fige_pas`** (banc d'I-1a ; constat 2026-12-03 a la porte pre-commit en suite complete : 12503 reussis, 1 echec, 442 s) — sous-processus tue par son propre SIGALRM (rc -14) : alarme interne du script `_SCRIPT_ATTENTE` (boucle de 3 s). Rejoue seul 5/5 vert (0,66 s). A rendre robuste a la charge (marge de l'alarme ou mesure par compteur plutot que par duree). Details : registre `sophia-i1`, « I-1b2 — Porte pre-commit au commit ».~~ ✅ **fait** (2026-12-24) — PR #98 fusionnee (396ba5e) : `SIG_IGN` sur SIGALRM apres la boucle de `_SCRIPT_ATTENTE`

### A faire — archive le 2026-12-27

- ~~**Redeploiement VM de main@8a06d07 (PR #90, #91, #92, #94, #95, #96)** — geste de la personne / deploiement : la VM porte main@7827f42 ; #90 (lot « Restes de V0-3e2 ») touche du code (Lecteur, resumeur, lanceur : garde UTF-8/locale, messages sans chemin en clair) ; #91 (lot « Résidus ») aussi (lanceur : `commande_crochet` et `DetailEncodage`, crochet `crochet_claude_code`, `reporter_oublis`, `reprise`, `resumer`) ; #92, #94, #95, #96 (I-1a, I-1b, I-1c) apportent du code non deploye (executant, journal de l'executant, `sophia-noms`), point d'entree en I-1d. Apres redeploiement : mettre ici l'etat reel de la VM.~~ ✅ **fait** (2026-12-26) — roue de `lot-u1-acces`@398b2a8 (contient main@396ba5e, donc #90 a #96) installee sur la VM, controles verts (registre `sophia-u1`)

### En cours / A faire (U1, M-a) — archive le 2026-12-27

- ~~**U1** acces a Sophia : `--remote-control` dans le lanceur, `disableAutoMode`, commande courte depuis le PC, `settings.json` du config dir toujours repare~~ ✅ **fait** (2026-12-27) — PR #99, merge 2713545 ; deploye sur la VM le 2026-12-26 (398b2a8). Essais U1-a a U1-k : **dispenses par la personne le 2026-12-27, NON mesures**. Constate le 2026-12-27 : essai au telephone par `ssh sophia-tel` (4 messages recus, 4 reponses), qui couvre U1-l ; `~/.ssh/config` du PC et compte Aschnt confirmes.
- ~~**V0-1, option du lanceur pour `--remote-control`**~~ ✅ **fait** (2026-12-27) — couverte par U1, PR #99, merge 2713545.
- ~~**M-a** reprise immediate de la conversation precedente~~ ✅ **fait** (2026-12-27) — PR #100, merge 2ad57df ; deployee le 2026-12-27 (953d44a) ; critere d'acceptation atteint par la personne le meme jour. Mesures VM restantes et restes pour M-b, M-c, M-e : gardes dans le suivi actif.

### A faire (Sophia agit librement) — archive le 2026-12-28

- ~~**L0** revision de `docs/cadrage.md`, `docs/DOMAINE.md` et des invariants du manifeste~~ ✅ **fait** (2026-12-28) — PR #102, fusionnee.

### En cours, Memoire automatique, M-b — archive le 2026-12-29

- ~~**M-b1** (epoques `ouverture`, une seule Sophia par journal, masquage, souvenir remplacable) : commit cd92d95 sur `lot-mb1-memoire`, deploye le 2026-12-28 (EXPLOITATION §3.1), relectures hostiles closes (3/3)~~ ✅ **fait** (2026-12-29) — PR #103, fusionnee (201720c) ; restes ouverts gardes au fichier actif
- ~~M-b1 (reste de M-a) : limites F1/D1 du solde `debut_session` / `debut_memoire` traitees par les epoques, en service ; l'ancien compte reste sur les lignes d'avant la premiere `ouverture` (EXPLOITATION §2.2)~~ ✅ **fait** (2026-12-29) — PR #103, fusionnee (201720c)
