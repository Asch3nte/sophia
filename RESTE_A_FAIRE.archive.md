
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
