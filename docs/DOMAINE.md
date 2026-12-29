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

**Regles revisees le 2026-12-27** (decision de la personne, `docs/scoping/free-action.md`) : les lignes marquees
« Decide le 2026-12-27 » portent la regle, puis l'**etat du code**. Aucune n'est en service : le web, les fichiers et
les scripts restent fermes a Sophia (`rendu_claude_code._REFUS_EXPLICITES`), et toute action a valider est refusee
(`CanalAbsent`), jusqu'a L1 (internet), L2 (espace de travail) et L3 (le « oui »).

| Invariant | Statut | Origine |
|---|---|---|
| Aucune couche de valeur ne depend d'un fournisseur de modele : le moteur passe par un adaptateur | Documente | `docs/cadrage.md` §2.1 — le moteur est Claude aujourd'hui, un modele local demain |
| Les garde-fous sont dans le code, jamais seulement dans le prompt | Documente | `docs/cadrage.md` §2.3 — un prompt peut etre oublie a la compaction ou contourne par une injection |
| Regle de deux : aucun agent ne cumule contenu non fiable, donnees privees et action vers l'exterieur, **sauf Sophia**, exception nominative compensee par : aucun secret a sa portee, « oui » pour les trois familles, annulation, journal. Risque accepte : une page piegee peut lui faire sortir ce qu'elle sait, par une recherche ou un script. **Etat du code** : aucune exception, `verifier_definitions` applique la regle a Sophia aussi | Decide le 2026-12-27, pas en service (L1, L2) ; la regle sans exception s'applique d'ici la | `docs/cadrage.md` §2.4 et §4 ; `docs/scoping/free-action.md` |
| Espace de travail : Sophia y cree, modifie, supprime, lance des scripts (tout internet) et installe librement ; conteneur isole sous un compte distinct (`sophia-travail`), aucun secret dedans, reseau de la maison et VM fermes ; moteur, jeton, memoire, journal et reglages restent dehors. « Le modele ne fait jamais l'action » vaut pour l'infrastructure et les identites, pas pour cet espace. **Etat du code** : rien n'existe | Decide le 2026-12-27, pas en service (P1 non branche, puis L2) | `docs/cadrage.md` §4.1 ; frontiere du 2026-11-09 tenue : le code tourne sous un autre compte |
| Un droit implique sa capacite : `LIRE_DOCUMENTS` -> `CONTENU_NON_FIABLE`, `DELEGUER` -> `ACTION_EXTERIEURE` (`agents.CAPACITES_PAR_DROIT`, verifiee par `verifier_definitions` et lue par le rendu). La regle de deux s'applique a la fermeture de `delegue_a` quel que soit `contrat_sortie` : plus d'exemption, le Lecteur n'est dans aucun `delegue_a` | Fusionne (SL1, PR #4, 9f81ec8) | `docs/cadrage.md` §2.4 ; `agents.py` |
| Le Lecteur ne renvoie que des champs types, jamais de texte libre. Inchange pour lui ; ne couvrira pas ce que Sophia lira elle-meme sur le web (L1, pas en service) | Documente ; portee precisee le 2026-12-27 | `docs/cadrage.md` §4 |
| Le « oui » de la personne, par une carte que le programme declenche, pour trois familles seulement : paiement (Sophia prepare, l'utilisateur signe avec itsme), envoi a quelqu'un (contenu remis a un tiers ou publie au nom de la personne), suppression definitive (ce qu'aucun instantane d'au moins 30 jours ni aucune copie ne rend). Sans reponse, aucun effet. Pas de « oui » pour un message a soi-meme, un rendez-vous sans invite, un fichier recuperable. Limite acceptee : l'envoi anonyme par un script y echappe. **Etat du code** : pas de carte ; suppressions et envois sous validation humaine, donc refuses (`CanalAbsent`), sauf, a partir de L2, les suppressions recuperables dans l'espace de travail | Decide le 2026-12-27, pas en service (L3) ; affichage de la carte au telephone non mesure | `docs/cadrage.md` §2.5 ; `docs/scoping/free-action.md` |
| Rien n'est expose sur Internet : tout passe par le tailnet (exception transitoire : Remote Control, connexion sortante via Anthropic, jusqu'a la PWA) | Documente | `docs/cadrage.md` §2.6, decision du 2026-11-07 |
| Un outil cree par Sophia n'est jamais publie automatiquement ; les MCP tiers sont audites et leur version est figee. Vaut pour tout ce qui se branche au moteur ; installation libre dans l'espace de travail, d'ou rien ne sort vers le moteur (L2, pas en service) | Documente ; portee precisee le 2026-12-27 | `docs/cadrage.md` §6 — sinon un mail piege peut s'installer comme porte derobee permanente |
| Memoire de vie par resumes : pas d'extraction de faits sur l'utilisateur | Documente | `docs/cadrage.md` §5 — etude MIST et Jain et al. (CHI 2026) : la complaisance passe de 1,6 % a 40,2 % |
| Un souvenir (resume d'une conversation) a un schema ferme : `session`, `date`, `resume` (recit), `positions_sophia`, `affirmations_utilisateur` (`texte`, `date`), et depuis M-b1 `dernier_tour`, facultatif : l'horodatage UTC du dernier message couvert, pose par le code, hors du rendu ; aucun champ valeurs, style ou profil. Relu, il est un texte tiers : revalide (bornes, D10, dates), exige canonique, refuse en entier sinon, jamais tronque ; ni sa date ni celles de ses affirmations ne sont apres le jour de reference (date locale du jour, injectable) : refus a l'ecriture, ecart `FUTUR` a la relecture (`dernier_tour` futur, lui, n'ecarte rien : il ne compte pas pour le tri) ; son rendu (`rendre_souvenir`), echappe en ASCII, tient en `souvenirs.RENDU_MAX` (3851 octets, la place des souvenirs dans l'objet `SessionStart` de la memoire ; seule definition, le crochet verifie sa place contre elle) : un souvenir admis tient toujours seul dans l'objet, quelle que soit `RESUME_MAX`. Deux jeux de bornes (decision de la personne, 2026-11-21) : la validation (ecriture et relecture) garde 2000, 12 x 300 par liste (`RESUME_MAX`...), larges pour que tout souvenir ecrit par l'ancien code reste valide ; le resumeur (schema du modele, controle de sa sortie, prompt) est plus etroit, 800, 5 x 150 par liste (`souvenirs.RESUMEUR_*`), pour que le rendu tienne en `RENDU_MAX` : ~1,40 de cout dans le rendu par caractere et par texte (`"` et `\` y valent 4), calcule et non mesure, cadre fixe 610 pour une session de 64 car., seuil moyen 3241/2300 ; refus residuel `TROP_LONG` au-dela, `RENDU_MAX` restant la garde reelle ; plus long, il est invalide (`TROP_LONG`) : jamais ecrit (`sophia-resumer` : `resume souvenir trop_long`), ecarte `SCHEMA` a la relecture ; publie `<date>_<session>.json` 0400, une session = un souvenir : jamais ecrase par une premiere ecriture, mais remplace sous le meme nom quand la conversation a continue (M-b1, `remplacer_souvenir` : recalcul sur toute la transcription, temporaire puis `rename`, jamais un second nom, qui donnerait `DOUBLON`). L'ancien est garde si rien n'a change (code 3), si la transcription ne va plus jusqu'a lui (son `dernier_tour` en est absent ET celui de la transcription lui est anterieur) ou commence plus tot, si elle manque ou est refusee ; l'ordre entre horodatages seul n'en decide pas, l'horloge pouvant reculer (residus : `docs/EXPLOITATION.md` §3.14). Une entree au nom du souvenir d'une session mais que la relecture ecarterait bloque son resume avant tout appel au modele (`sophia-resumer`, code 1 `souvenir present mais ecarte <code>`, meme regle que la relecture) jusqu'a ce que la personne la deplace hors de la memoire (sauf `remplace` et `futur` d'un nom valide, transitoires : relancer ou attendre) ; `sophia-oublier` ne la libere pas, il la condamne s'il journalise (un repertoire, un FIFO ou une socket au nom du souvenir : refus `type` avant la ligne, ni libere ni condamne). Residu : deux ecritures simultanees d'une meme session a deux dates passent toutes deux (controle sans verrou) ; la relecture les ecarte alors toutes deux (`DOUBLON`) et le souvenir est perdu. Rendu : chaque ligne porte un libelle fixe (en-tete, `Recit :`, `Position de Sophia :`, affirmation dans un cadre a la troisieme personne, datee, « (non verifie) ») et chaque texte y est cite comme litteral de chaine JSON (`json.dumps`, `ensure_ascii=False` : le canal `SessionStart` echappe deja l'objet entier en ASCII) : aucun texte ne ferme sa citation ni n'ecrit hors guillemets un libelle du cadre (passe hostile 1 V0-3b, H1) ; rien de plus n'est refuse a la validation ; la personne grammaticale du texte n'est pas controlee. Residu semantique (Q1) : des sosies de guillemets et des homoglyphes non normalisables imitent une fermeture pour un lecteur inattentif ; le cadre se relit exactement. Oubli (`sophia-oublier -- <session>`, geste de la personne, qui vaut validation de la suppression ; aucun agent n'a la commande) : sous le verrou de la memoire, une ligne `oubli` au journal (la session seule, ni date, ni nom, ni empreinte du contenu) **puis** le retrait de toutes les copies de la session ; journal indisponible, rien n'est retire. Sans copie, la ligne s'ecrit quand meme (oubli anticipe, code 3), pour une session qui est un identifiant du moteur (sinon refus, rien journalise) : la session ne sera pas resumee (invariants ci-dessous). Promesse : le souvenir n'est plus relu ni rendu depuis la memoire, **pas** l'effacement (instantanes, transcription source, autre lien dur, sessions deja ouvertes le gardent). Injection (V0-3e) : premier canal par lequel du texte libre atteint Sophia ; les `SOUVENIRS_SESSION` (5) souvenirs valides les plus recents (M-b1 : par `dernier_tour`, a defaut ou s'il est futur la `date` a minuit, parmi les 32 dates les plus recentes), rendus tels quels par `rendre_souvenir`, sans tri par pertinence (pas d'extraction), dans un objet `SessionStart` dedie (ligne suivante) ; chaque souvenir entier ou omis, jamais coupe, arret au premier qui ne tient pas ; la relecture ne consulte pas la liste d'oubli (statu quo, Q-F) | Decisions Q1 et Q6 de la personne (2026-11-15) ; module `souvenirs` : V0-3b ; oubli : Q7b, O1 a O6 (2026-11-16), V0-3f2, fusionne (PR #46) ; oubli anticipe : Q1 a Q3 (2026-11-17), V0-3d2a, fusionne (PR #56) ; producteur : `sophia-resumer` (V0-3d2b, fusionne) ; injection : crochet V0-3e1, fusionne (PR #62) ; rendu et lanceur V0-3e2, fusionne (PR #64), deploye le 2026-11-20 (hook rendu sous `--memoire` seul, `--sans-memoire` : aucun), decisions Q-A, Q-B, Q-D, Q-E (2026-11-18) ; borne du rendu : decision K1 de la personne (2026-11-18) ; `dernier_tour`, remplacement et tri : M-b1, fusionne (PR #103), deploye le 2026-12-28 | registres `sophia-v0-3`, `sophia-memoire-auto` ; `docs/EXPLOITATION.md` §3.13 et §3.14 |
| La liste d'oubli est le journal : une session est oubliee si une ligne `oubli` du journal la designe (`journal.sessions_oubliees`, qui verifie toute la chaine et refuse plutot que de rendre une liste partielle ou vide faute d'avoir lu) ; aucune autre liste n'existe. Une ligne alteree bloque donc aussi les resumes. Une ligne `demande_memoire` (M-b1 : `confidentiel` ou `oubli`, et leur annulation) n'est qu'une intention revocable : active, elle fait abandonner a `sophia-resumer`, sous le verrou de la memoire, un resume en cours. M-b1 n'en ecrit aucune ; M-b2a les ecrit et les applique (invariants suivants) | Decision Q-G (2026-11-17) ; V0-3d2a fusionne (PR #56) ; lue par `sophia-resumer` avant le resume puis sous le verrou de la memoire (V0-3d2b, fusionne (PR #58)) ; `demande_memoire` : M-b1, fusionne (PR #103), deploye ; son ecriture : M-b2a, ni fusionne ni deploye | registre `sophia-v0-3`, cadrage expert V0-3d2 §2 ; registre `sophia-memoire-auto` |
| Pas de rotation du journal tant que l'outil de rotation root n'existe pas : un fichier neuf ne porte pas les lignes `oubli` du precedent, et une procedure manuelle dans le repertoire du journal, a `sophia`, n'a pas garde le report (passes hostiles V0-3d2a, H1, H5, H6). L'outil (lot a part) archivera sans ecrasement, recreera le journal `+a`, puis, avant tout resume sur le neuf, y oubliera de nouveau chaque session oubliee de l'ancien (oubli anticipe s'il n'y a plus de copie, copies restantes retirees aussi pour une session deja presente ; chaine de l'ancien verifiee, report verifie). La brique `sophia-reporter-oublis`, telle que livree, exige un ancien au compte `sophia` et son parent au compte `sophia` (elle refuse une archive root) : l'outil devra resoudre ce point sans rendre l'archive modifiable par `sophia` (registre `sophia-v0-3`, H9). Defauts connus de la brique (H8, H10, H11), a corriger avec l'outil : tant qu'ils y sont, aucune relance n'est promise d'atteindre le code 0 | Decision Q-G (2026-11-17), forme courte a valider par la personne ; outil plutot que boucle shell, decision de la personne du 2026-11-17 apres passe hostile 1 V0-3d2a ; rotation interdite, decision de la personne du 2026-11-17 apres passe hostile 2 V0-3d2a ; `sophia-reporter-oublis` : V0-3d2a, fusionne (PR #56) ; outil de rotation : a ouvrir | `docs/EXPLOITATION.md` §3.5, `src/sophia/reporter_oublis.py` |
| Oubli anticipe : `sophia-oublier` journalise l'oubli meme sans copie de la session, et un resume ne s'ecrit pas pour une session oubliee ; l'oubli et l'ecriture d'un souvenir s'excluent par le verrou du repertoire de memoire (`souvenirs.verrouiller_memoire`, attente bornee, 10 s par defaut), tenu le temps de l'oubli ou de l'ecriture, jamais pendant l'appel au modele. Ordre des verrous : memoire, puis journal, jamais l'inverse | Decisions Q-H, Q-I, Q1 a Q3 (2026-11-17) ; V0-3d2a fusionne (PR #56) ; cote resume : `sophia-resumer`, V0-3d2b, fusionne (PR #58) | registre `sophia-v0-3`, cadrage expert V0-3d2 §3 et §4 |
| Une transcription du moteur (`projects/<cwd>/<session>.jsonl`) n'est lue que par le module `transcription_claude_code`, en lecture seule (M-b2a, ni fusionne ni deploye : `demandes_humaines` et `Familles` en lisent aussi les demandes et les `uuid`, sans qu'aucun texte en sorte). De `lire_transcription` ne sortent que les tours tapes par l'utilisateur (message tape pendant un tour et suggestion acceptee compris) et le texte de Sophia (ni raisonnement, ni outil et resultat d'outil, ni piece jointe de crochet, ni commande locale, ni resume de compaction), dans l'ordre de la chaine `parentUuid` ; un message d'une forme non relevee, un bloc non texte (image, question a choix) ou une derniere ligne coupee est une **lacune**, comptee et dite, le reste est rendu ; un texte dont l'origine humaine n'est pas prouvee n'est jamais rendu comme humain (piece jointe en file : une lacune, meme hors de la chaine). Des echanges retires par un retour en arriere annonce en fin de fichier (`last-prompt` sur un ancetre, aucun message apres) ne sont pas rendus et ajoutent une lacune, leurs propres lacunes restant comptees ; non annonce, il ne se voit pas. Apres un retour en arriere, tout message ou commande locale (`/usage`) fait refuser la transcription (`ramification`). Refusent encore la transcription entiere : ramification (une ligne hors de la chaine qui porte un texte ou une lacune ; un appel d'outil parallele n'en est pas une) ou chaine rompue, sous-agent, autre session, ligne illisible ailleurs qu'a la fin, borne depassee, droits. Ce qui en sort reste un texte tiers | Decision Q1 C de la personne (2026-11-15) ; Q-P1 a Q-P3 (2026-11-16), levees par M7 pour les formes comptees en lacunes (2026-12-27, `docs/scoping/automatic-memory.md`) ; format releve sur un seul echantillon (moteur 2.1.322), non fige ; module : V0-3c, fusionne (PR #51) ; appelants : `sophia-resumer` (V0-3d2b, fusionne (PR #58)) et le crochet `SessionStart` sous `--reprise` (M-a, fusionne (PR #100)) | registres `sophia-v0-3`, `sophia-memoire-auto` |
| Valeurs et style de l'utilisateur : `/srv/sophia/valeurs_et_style.md`, ecrit par la personne seule (`aschnt:sophia` 0640, decision P5), aucun agent n'y ecrit ; hors paquet. « La personne seule » est tenu par le deploiement (parent `/srv/sophia` a root, `docs/EXPLOITATION.md` §3.4 ; fichier au compte de la personne, §3.12), pas par le code : il refuse seulement un fichier ou un parent direct a l'euid ou inscriptible groupe/autres, tout autre proprietaire passe. Lu par le lanceur `sophia` seul, une fois, avant tout verrou et toute ecriture (`--valeurs-et-style`, obligatoire, sans defaut) et ajoute au prompt du profil sophia ; `charger_agents` (crochet, Lecteur, depot, reprise) ne lit que le paquet. Refus du lancement (rien ecrit) : absent, lien, pas regulier, fichier de l'euid, inscriptible groupe/autres, parent direct a l'euid ou inscriptible groupe/autres, plus de 16384 octets, UTF-8 invalide, commentaire non ferme, `-->` hors commentaire (commentaire imbrique), caractere de controle hors `\n` `\t` ou invisible D10. Vide ou seulement commente : pas de section. Effet au relancement seulement. Residus : ancetres au-dessus du parent et ACL non examines ; la copie rendue `/srv/sophia/run/.claude/agents/sophia.md` reste modifiable par `sophia` entre deux lancements ; les autres agents du compte `sophia` peuvent lire le fichier | Decisions Q7a et P1-P5 de la personne (2026-11-15) ; V0-3f1, fusionne (PR #44) | registre `sophia-v0-3` ; `docs/EXPLOITATION.md` §3.12 |
| Une sortie publiee, relue puis revalidee contre `SCHEMA_SORTIE` et exigee canonique (`sorties.lire_sortie`), est une donnee structuree au sens de `docs/cadrage.md` §4 : Sophia peut la recevoir. Mecanisme retenu : poussee par hook `SessionStart` du seul profil sophia (`additionalContext`, objet borne a `PIPE_BUF`, 4096 octets, decision (A) du 2026-11-14 qui revise Q4) ; aucun outil de lecture n'est donne a Sophia. (A) revisee par V0-3e : les souvenirs passent par un **second** hook `SessionStart` (`--memoire`), un second processus et un **second objet**, borne lui aussi a 4096 octets ; ils ne partagent pas le budget des sorties. De meme l'extrait brut de la derniere conversation relisible, par un **troisieme** (`--reprise`, sous `--memoire` seulement, M-a) : jamais d'une session oubliee, ni d'une session ouverte ou reprise, ne serait-ce qu'une fois, sous `--sans-memoire`, ni d'avant un `/clear` reste sans message (l'objet le dit), rien si la liste d'oubli ne se lit pas. L'exclusion `--sans-memoire` (M-b1) vient des lignes `ouverture` que le lanceur ecrit avant chaque session (invariant suivant), plus du compte des lignes `debut_session` et `debut_memoire`, qui ne vaut plus qu'avant la premiere `ouverture` (ses deux limites F1 : `docs/EXPLOITATION.md` §2.2). Residuel accepte : la manipulation semantique dans les types (montant, date, categorie...), couverte par la validation humaine des actions | Decision de la personne (D6, 2026-11-13), pas une mesure ; relecture typee : SL5a ; crochet `SessionStart` : SL5b1, fusionne, inerte ; rendu du profil et lanceur : SL5b2, fusionne (PR #34) ; non deploye ; second objet (memoire) : cadrage expert V0-3e, Q5, crochet V0-3e1 fusionne (PR #62), rendu et lanceur V0-3e2 fusionne (PR #64) ; troisieme objet : M-a, fusionne (PR #100) | `docs/cadrage.md` §4 et §2.5 ; registres `sophia-sl5`, `sophia-memoire-auto` |
| Rien de ce qui est dit sous `--sans-memoire` n'est rendu a une autre session. Le lanceur ecrit au journal, avant le moteur, une ligne `ouverture` (`avec_memoire` ou `sans_memoire`) qui ouvre une **epoque** : une seule ligne d'une session dans une epoque `sans_memoire` l'ecarte pour toujours. C'est le lanceur, et non un crochet, qui l'ecrit : un crochet tue ne laisse pas de trace. Non ecrite, `--sans-memoire` refuse de lancer ; `--memoire` avertit et continue (au pire une session est ecartee a tort). D'ou **une seule Sophia par journal** : deux sessions simultanees melangeraient leurs epoques (verrou sur le repertoire du journal, tenu jusqu'a la fin du moteur). Residus acceptes : une session qui n'a laisse aucune ligne dans l'epoque `sans_memoire` (reprise avec tous ses crochets manques, ou nee la, son unique crochet manque, puis reprise avec memoire) reste ou devient admise | Contrat M-b §2.1 et correctif S1 (2026-12-27) ; M-b1, fusionne (PR #103), deploye le 2026-12-28 ; heritage du verrou mesure hors VM (moteur 2.1.358), a mesurer en 2.1.322 | registre `sophia-memoire-auto` ; `docs/EXPLOITATION.md` §2.2, §2.4, §2.5 |
| Un numero de registre national, d'IBAN ou de carte n'entre ni dans l'extrait de reprise, ni dans la demande de resume, ni dans un souvenir : une marque fixe le remplace (`masquage.masquer`), sur sa forme et sa cle de controle. Toujours **avant** une coupe : tronque, il n'a plus de cle juste et sortirait en clair. Un masquage a tort change un nombre en marque, il ne refuse rien. Au mieux, pas une garantie : residus listes dans `docs/EXPLOITATION.md` §3.14 ; la transcription brute et Anthropic gardent le texte en clair | Contrat M-b §2.2, correctif S7 (2026-12-27) ; M-b1, fusionne (PR #103), deploye le 2026-12-28 | registre `sophia-memoire-auto` |
| Sur la memoire d'une conversation : **proteger est facile, lever est strict, effacer le plus strict**. Une demande protege sans preuve (ligne du journal ou message, au doute) ; une annulation ne leve que tapee par la personne et non retiree (`DemandeDatee.prouvee`), et seulement si la conversation ou elle a ete envoyee a ete lue. Une demande est reconnue par le code (`demandes.reconnaitre`, formules fermees), jamais par le modele | Contrat M-b §3 et §12, serie 4 ; M-b2a, ni fusionne ni deploye | Une protection a tort coute un souvenir, une levee ou un effacement a tort ne se repare pas ; registre `sophia-memoire-auto` |
| `transcription_claude_code.Familles.effacable` est la **seule** autorisation d'effacer une conversation : l'oubli tape est son dernier geste (ni message, ni outil, ni piece jointe ensuite), elle n'a aucune copie, toutes les transcriptions se lisent, le journal ne la dement pas. Faux au moindre doute. **Le journal seul n'efface jamais.** `Familles.ecart`, lui, ne permet que d'ecarter. Le code qui efface est `menage.py` (lignes suivantes) | Decision de la personne du 2026-12-28 (« ne pas effacer » si elle a continue a parler) ; M-b2a, ni fusionne ni deploye | L'entree du crochet ne dit pas d'ou vient un message (mesure V2) : une ligne du journal n'est qu'une intention |
| Une conversation et ses copies (`/branch`) ont **un seul etat** : memes lignes (`uuid`) ou copie nommee. Une demande ou une annulation envoyee dans l'une vaut pour toutes ; un membre oublie ou ouvert sans memoire les ecarte toutes, sans annulation. Residu : la famille ne vit que dans les fichiers presents (`docs/EXPLOITATION.md` §2.7) | Contrat M-b, series 3 et 4 ; M-b2a, ni fusionne ni deploye | Une copie porte le meme contenu : proteger l'une seule laisserait sortir l'autre |
| `menage._refus_d_effacer` est la **seule** autorisation d'effacer, redemandee sur un journal et des transcriptions **relus juste avant**, reprise apres panne comprise. Toute annulation d'oubli posterieure (ou de la meme seconde), dans quelque conversation que ce soit, l'empeche | Contrat M-b §3.5 et M-b2b ; code, ni fusionne ni deploye | L'effacement ne se repare pas ; une autorisation ancienne a pu cesser d'etre vraie |
| **On ne detruit jamais la seule trace d'une annulation** : avant d'effacer une transcription, ses annulations que le journal n'a pas y sont ecrites ; ecriture impossible, rien n'est efface | Contrat M-b §3.5 et M-b2b ; code, ni fusionne ni deploye | Une annulation protege toutes les conversations ; la detruire en rendrait une autre effacable |
| Le menage n'efface que la **liste fermee** de chemins de `menage.py` (EXPLOITATION §2.5), sans suivre de lien ; la **transcription en dernier** ; jamais au controle a blanc (`preparer_lancement`) | Contrat M-b §3.5 et M-b2b ; code, ni fusionne ni deploye | Au doute on laisse ; la transcription porte l'autorisation et permet de reprendre apres une panne |
| **Le lancement continue toujours** : un menage qui echoue, depasse son temps ou trouve un verrou pris n'empeche pas Sophia de demarrer | Contrat M-b §3.5 et M-b2b ; code, ni fusionne ni deploye | La fluidite passe avant ; rien n'est perdu a reporter |
| **Ce qui n'est pas efface est dit** a la personne, avec une sortie qui marche ; « effacee » n'est jamais dit a tort pour ce que vise la liste. Limites ecrites : EXPLOITATION §2.7 | Contrat M-b §3.5 et M-b2b ; code, ni fusionne ni deploye | Croire efface ce qui ne l'est pas est pire que de le savoir garde |

## Contraintes externes

Faits de chargement du moteur (Claude Code). M1, M2, M3, M5 et M6 (lecture en
`-p`) sont mesures sur la VM le 2026-11-09, moteur 2.1.319, compte `sophia`,
environnement du lanceur reproduit a la main (le lanceur lui-meme n'a pas ete
lance) : registre `/home/aschnt/projets/registres/sophia-mesures-vm.md`. M7 interactif, M4 et M4bis : mesures le 2026-11-14 (moteur 2.1.322, haiku, agents de test, registre).
Seule la piece jointe depuis le telephone (M6) attend la personne.

- `CLAUDE.md` d'un ancetre du repertoire courant est charge. Statut : Mesure
  (2026-11-09, registre de mesures, M1 : marqueur aleatoire cite avec sa source).
  `CLAUDE.local.md` et `AGENTS.md` : non mesures ; `AGENTS.md` vraisemblablement
  lu (plugin integre `cc-plugin-agents-md` charge) — Suppose.
- Sous `CLAUDE_CONFIG_DIR`, c'est `$CLAUDE_CONFIG_DIR/CLAUDE.md` qui tient le role
  de memoire utilisateur (« CLAUDE.md global ») ; `~/.claude/CLAUDE.md` du compte
  **n'est pas lu**. Statut : Mesure (2026-11-09, registre de mesures, M1). Cas
  reel `/srv/sophia/run` : rien ne fuit hors du config dir. Session interactive
  (non `-p`) et `omitClaudeMd: true` du Lecteur : non mesures.
- Sous `/srv/sophia/config`, sans les reglages du lanceur, une session charge le
  connecteur claude.ai (« claude.ai Claude Docs »), 13 skills `anthropic-skills:*`
  synchronisees du compte et 5 plugins integres (`builtin`). `disableClaudeAiConnectors:
  true` (projet) retire le connecteur ; `syncClaudeAiSkills: false` (utilisateur)
  retire les skills (le moteur les deplace dans `<config>/skills/.trash/`) ; les
  plugins integres restent. Statut : Mesure (2026-11-09, registre de mesures, M2).
- Le moteur **ecrit** dans le config dir pendant une session `-p`, meme avec
  `--no-session-persistence` (`projects/`, `session-env/`, `shell-snapshots/`,
  `backups/`, `plugins/store|synced`, `skills/`, `cache/`) et **renouvelle
  `.credentials.json` a l'usage** (jeton remplace ; remettre l'ancien casserait la
  connexion). Le lanceur ne doit rien supposer d'immuable dans ce repertoire.
  Statut : Mesure (2026-11-09, registre de mesures, M2).
- `tools` d'un sous-agent : absent = heritage de tous les outils, **MCP compris** ;
  `tools: ""` = lance **sans aucun outil** (deduit de `tool_uses: 0` et de la
  taille du contexte, le moteur n'emet pas la liste) ; aucun nom reconnu =
  **lancement refuse** par le moteur (`would be spawned with zero tools —
  refusing`). Le Lecteur rendu par notre code n'a que `Read`. Statut : Mesure
  (2026-11-09, registre de mesures, M3). Le `disallowedTools` complet reste une
  ceinture. `tools` partiellement errone et `mcpServers` en frontmatter : non mesures.
- Schema de sortie : aucun pour un sous-agent interactif (Documente). En `-p`,
  `--json-schema` existe et rend `structured_output` dans l'unique objet de
  `--output-format json`, **a condition que l'outil `StructuredOutput` soit
  disponible a l'agent** ; sinon le schema est **ignore en silence** (`result` en
  texte libre, `subtype: success`, `is_error: false`). Le `tool_input` de
  `StructuredOutput` est la sortie elle-meme, en clair au crochet. Statut : Mesure
  (2026-11-09, registre de mesures, M5). La validation reste a notre charge
  (`valider_sortie`) ; sortie hors schema : non mesuree.
  Cote code (V0-2b2b SL3, `src/sophia/sortie_claude_code.py`, fusionne, PR #8, f53ac33) : le schema passe a `--json-schema` est **derive** de `SCHEMA_LECTEUR`
  (`schema_json_lecteur`), jamais ecrit a la main. L'enveloppe est lue par
  `lire_enveloppe` : succes si et seulement si `subtype` vaut `success`, `is_error`
  vaut `false` et `structured_output` est un objet (son absence est un echec) ;
  `result` n'est **jamais lu**. Statut : Decision (2026-11-09), non mesure en `-p`.
- **Signe des montants** : `montant_centimes` est un entier signe, **negatif = debit**
  (-12,50 EUR donne -1250). Statut : Decision de la personne (2026-11-09).
- `Read` de txt, png et pdf fonctionne en `-p` ; `tool_input` = `{file_path}` ;
  la `tool_response` du `PostToolUse` porte le texte, ou **l'image ou le PDF
  entier en base64**. Statut : Mesure (2026-11-09, registre de mesures, M6).
  Piece jointe depuis le telephone : non mesuree (attend la personne).
- L'auto memory (`memory` en frontmatter, `autoMemoryEnabled`) est contraire au
  §5 du cadrage (pas d'extraction de faits) : bannie. Statut : Documente.
- **Propriete du repertoire d'execution** : aucun ancetre ne porte `CLAUDE.md`,
  `CLAUDE.local.md`, `AGENTS.md` ni `.claude/`, et il est hors de `/home/aschnt`
  et du depot. Le lanceur refuse de demarrer sinon. Statut : decision de
  conception ; sa necessite est etablie par la mesure de la remontee des ancetres
  (M1, 2026-11-09) ; sa suffisance pour `CLAUDE.local.md` et `AGENTS.md` reste
  Suppose. Le refus `contexte interdit : <config>/CLAUDE.md` (`CONTEXTE_INTERDIT`)
  est justifie par la mesure M1.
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

### Garde-fous V0-2a (fusionnes, PR #1)

Gestes root, procedures et inventaire complet : `docs/EXPLOITATION.md`. Ici,
seulement ce qui oriente une decision de conception. « Lu » = lu dans le binaire
2.1.319 sans l'executer : pas une mesure. Mesures du 2026-11-09 (registre de
mesures, en `-p` seulement) : M7 en `-p`, M11, lecture des reglages geres ;
M8 a M10 restent a faire (`RESTE_A_FAIRE.md`). M7 interactif, M4, M4bis : 2026-11-14.

- **Frontiere de securite** (decision de la personne, 2026-11-09) : les
  garde-fous protegent contre le modele et contre les tiers, **pas** contre du
  code arbitraire execute sous le compte Unix `sophia` (substitution du journal,
  FUSE, ptrace du crochet). D'ou : aucun outil qui execute du code avant un
  ecrivain/decideur separe sous un autre compte. Statut : decision.
- **Ligne `oubli` du journal** (V0-3f2) : ecrite par `sophia-oublier` sous le compte
  `sophia`, hors de toute session, principal et appelant `-`. Elle n'est donc pas
  plus fiable que la frontiere ci-dessus : du code sous ce compte peut en forger une
  ou retirer un souvenir sans elle. Elle est aussi la liste d'oubli
  (`journal.sessions_oubliees`) : en forger une empeche un resume, en retirer une
  suppose de retirer l'attribut append-only, geste de root (docstring de
  `journal`). Statut : consequence de la
  frontiere (decision du 2026-11-09) ; V0-3f2 fusionne (PR #46), liste d'oubli :
  V0-3d2a fusionne (PR #56), lue par `sophia-resumer` (V0-3d2b, fusionne (PR #58)).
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
  emplacement des cles de parade : lu. Le moteur lit
  `/etc/claude-code/managed-settings.json` et y honore `disableSideloadFlags`
  (`--mcp-config` refuse avant tout appel ; `--json-schema` et `--agent` non
  bloques) : Mesure (2026-11-09, registre de mesures). `allowManagedModsOnly` :
  non mesure.
- **Confiance du dossier** : en `-p`, les hooks **s'executent sans confiance
  acceptee** (aucune entree `projects` pour le cwd, `hasTrustDialogAccepted`
  jamais pose, `-p` n'en ecrit pas). Statut : Mesure (2026-11-09, registre de
  mesures, M7). En interactif, les hooks ne s'executent pas tant que
  `hasTrustDialogAccepted` n'est pas pose : Mesure (2026-11-14, registre, M7 interactif : confiance refusee -> aucun crochet ;
  acceptee -> SessionStart, UserPromptSubmit, Stop, `additionalContext` cite par le modele). Le
  lanceur refuse la session interactive sans ce drapeau pour son repertoire
  d'execution ou l'un de ses ancetres (heritage du moteur : lu dans le binaire
  2.1.321, non mesure ; D13) (V0-2b2b SL4a2, PR #10, 5841117, fusionnee ; EXPLOITATION.md §3.8 c) :
  ceinture, sur cette premisse documentee ; le `-p` du Lecteur n'en depend pas.
- **Reglages invalides en `-p`** : « Settings files that fail validation are
  silently ignored in this mode » — un `.claude/settings.json` rejete ferait
  disparaitre `deny` et crochets sans erreur. Statut : lu dans `claude --help`
  2.1.319, non mesure.
- **Rechargement a chaud** des hooks et permissions. Statut : Documente.
- **Principal reconnu** a `agent_type` = nom de l'agent (reglage `agent` ou
  `--agent`), **jamais d'`agent_id`** ; sous-agents : `agent_type` + `agent_id`
  (17 hex) sur tous leurs evenements, y compris leurs `PreToolUse`/`PostToolUse`.
  Statut : Mesure en `-p` (2026-11-09, registre de mesures, M7) ; sous
  `--remote-control` : Mesure (2026-11-14, registre, M4 : `agent_type` « sophia », sans `agent_id` ; M4bis :
  `additionalContext` de SessionStart et UserPromptSubmit atteint le modele) ; interactif `agent: lecteur` : Mesure
  (2026-11-14, M7). `additionalContext` > 10 000 car. : non mesure.
- **Cles de `tool_input` d'`Agent`** : `{description, prompt, run_in_background,
  subagent_type}` ; `run_in_background` present 8 fois sur 8. Le crochet l'admet
  a `false` booleen seul (decision D1, 2026-11-09 ; code fusionne,
  PR #4, 9f81ec8). Sans
  `subagent_type`, le moteur lance `general-purpose` meme si un agent principal
  est regle ; `subagent_type: ""` donne `Agent type '' not found`. Statut :
  Mesure (2026-11-09, registre de mesures, M11, haiku).
- `PostToolUse` d'`Agent` voit le texte rendu par le sous-agent en clair
  (`tool_response.content`, avec `agentType`/`agentId`). Statut : Mesure
  (2026-11-09, registre de mesures, M5).

## Pieges connus

- Le bloc `env` du projet ne peut pas poser `CLAUDE_CONFIG_DIR` : seul le lanceur
  le fait. `--bare` et `--safe-mode` sont exclus. Statut : Documente.
- Le deny de permissions s'applique au principal **et** aux sous-agents.
  Statut : Documente.
- `$CLAUDE_CONFIG_DIR/CLAUDE.md` et tout `CLAUDE.md` d'ancetre (celui de
  l'atelier compris) fuient dans Sophia ; `~/.claude/CLAUDE.md` du compte, non.
  D'ou le refus `CONTEXTE_INTERDIT` et la propriete du repertoire d'execution.
  Statut : Mesure (2026-11-09, registre de mesures, M1).
- Sans `subagent_type`, `Agent` lance `general-purpose` : l'absence doit rester un
  refus (le `deny` `Agent(general-purpose)` le couvre aussi). Statut : Mesure
  (2026-11-09, M11).
