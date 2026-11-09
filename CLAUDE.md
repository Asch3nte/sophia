# Sophia

Assistante de vie personnelle (Belgique) : administratif, agenda et, a terme,
parc informatique, joignable depuis tous les appareils et deleguant a des
sous-agents. Elle reflete les valeurs de l'utilisateur sans devenir une chambre
d'echo. Perimetre et principes : `docs/cadrage.md`.

- **Stack** : Python, gere par uv ; ruff et pytest.
- **Commandes** : `.claude/project.json`, seule source de verite.
- **Domaine et invariants** : `docs/DOMAINE.md`.
- **Suivi** : `RESTE_A_FAIRE.md`.
- **Exploitation et garde-fous** : `docs/EXPLOITATION.md`.

## L'atelier, par defaut

Ce projet utilise l'atelier. **C'est le mode de travail par defaut, pas une
option offerte** : tout travail de code y passe sans qu'on ait a le demander.

L'agent principal **orchestre et ne produit pas** :

- le code de production s'ecrit par `implementeur` ;
- les tests s'ecrivent par `testeur` — jamais par qui vient d'ecrire le code ;
- les portes s'executent par `qa-runner` ;
- les fichiers de suivi se tiennent par `scribe` ;
- tout code qui touche au reseau, a la concurrence, a un protocole, a une entree
  externe ou a des ressources limitees passe par `relecteur-hostile` avant
  d'etre fusionne.

Un lot complet se conduit par `/atelier-chantier`, une porte par
`/atelier-portes`. La skill `atelier` porte la convention et la regle de choix
du modele — a charger avant de deleguer.

**Faire soi-meme ce qui revient a un agent est une entorse, meme quand le
resultat est bon.** La separation des mandats ne protege pas de l'incompetence,
elle protege d'un angle mort : qui a ecrit un defaut ecrit spontanement un test
qui passe malgre lui. Un resultat correct obtenu hors mandat ne prouve rien —
il n'a simplement pas rencontre l'angle mort cette fois-ci.

Sauter une etape est un choix a **annoncer**, jamais un oubli a constater apres
coup.

### Ce qui coute, et que l'orchestrateur evite

Mesure sur un depot reel : un tiers de la facture venait d'agents **relances**
apres leur rapport, un autre tiers de l'orchestrateur lui-meme. D'ou quatre
regles, detaillees dans la skill `atelier` :

- **Un agent qui a rendu ne se relance pas**, sauf dans les cinq minutes, pour une
  suite courte du meme travail. Sinon, un agent neuf, cadre par le registre du
  lot.
- **L'orchestrateur ne lance ni tests ni portes** — `qa-runner` le fait, pour
  moins qu'un seul tour d'orchestrateur — et localise le code sans le lire.
- **Un agent n'attend pas.** Passe de mutation, suite complete hors porte,
  balayage : c'est l'orchestrateur qui les lance en arriere-plan, et un agent neuf
  qui en recoit le verdict. Un contrat qui change ne s'envoie pas a un agent en
  plein travail.
- **Une session par lot.** Lot fusionne : le suivi et le registre portent l'etat,
  la personne ouvre une session neuve (`/clear`) pour le suivant.

### La seule sortie

Une demande explicite **en debut de session** — par exemple « travail simple,
pas d'atelier ». Elle vaut pour la session et se rappelle dans le compte rendu.

Rien d'autre ne l'ouvre. Ni l'urgence, ni la petitesse du lot, ni une limite
d'usage qui vient de tomber, ni le fait qu'un agent ait echoue juste avant :
ce sont les raisons qu'on se donne, et elles se ressemblent toutes. Si l'une
d'elles parait decisive, elle se dit a la personne et c'est elle qui tranche —
ce n'est pas a l'agent d'escamoter la regle et de livrer.
