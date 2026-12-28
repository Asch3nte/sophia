# Sophia agit librement

Status: validated

Validé par la personne le 2026-12-27. Remplace, dans `free-use.md` : les décisions 1 (dossier seul), 2 (Étude séparée)
et 3 (toute action extérieure validée), la conception retenue pour les fichiers, la limite « ni web », et les lots U3 à
U6, E2 et E3. Avis complet de l'expert-domaine : registre `sophia-agir-avis` (hors dépôt).

## But

Sophia a les droits pour agir, sans confirmation, avec la fluidité de Claude Code. Les sécurités ne bloquent pas :
isolement, annulation, journal, plafonds.

## Décisions

1. **Internet** : recherche et lecture libres, sans invite.
2. **Espace de travail isolé** : Sophia y crée, modifie, supprime, lance des scripts et installe des logiciels librement.
   Il contient le dossier partagé avec la personne, et aucun secret.
3. **Le « oui »** de la personne n'est demandé que pour trois familles d'actions, par une carte que le programme
   déclenche, au terminal et au téléphone :
   - **paiement** : tout ce qui engage de l'argent ;
   - **envoi à quelqu'un** : tout contenu remis à un tiers ou publié au nom de la personne ;
   - **suppression définitive** : ce qu'aucun instantané d'au moins 30 jours ni aucune copie ne rend.
4. **Pas de « oui »** pour un message à soi-même, un rendez-vous sans invité ou un fichier récupérable.
5. **Les scripts ont tout internet.** Un envoi anonyme par un script échappe donc au « oui » : risque accepté.
6. **Pas de session Étude séparée** : Sophia lit elle-même Source Library, par un adaptateur en lecture seule.
7. **Ordre** : après les souvenirs automatiques (M-c), avant la gematria. L'espace de travail se construit en parallèle,
   non branché.

## Conception retenue

- **Espace** : conteneur sans root sous un compte `sophia-travail`, joint par SSH, avec un petit serveur MCP à nous
  (exécuter, lire, écrire, remplacer). Le moteur, le jeton, la mémoire, le journal et les réglages restent dehors.
  L'interface permet de passer plus tard à une VM dédiée sans rien changer pour Sophia.
- **Réseau de l'espace** : internet ouvert ; réseau de la maison, VM, IPv6 et ports d'envoi de mail fermés, depuis
  l'extérieur de l'espace.
- **Internet du moteur** : `WebSearch` et `WebFetch` natifs ; un appel qui contient un numéro reconnu par le masquage de
  M-b est refusé ; adresses privées refusées.
- **Carte « oui »** : outils marqués `anthropic/requiresUserInteraction`, en mode `default`, tout le reste étant
  pré-autorisé ; toute autre invite reste refusée. Les identifiants vivent dans l'adaptateur, sous un compte à part.
- **Annulation** : instantanés du NAS, version précédente gardée à chaque écriture, instantanés lisibles dans l'espace.

## Lots (une PR chacun)

| Lot | Contenu | Dépend de |
|---|---|---|
| L0 | Révision de `cadrage.md`, `DOMAINE.md` et des invariants | - |
| P1 | Espace de travail et son client, non branchés, épreuves d'évasion | L0 |
| L1 | Internet | M-c |
| L2 | Fichiers, scripts et logiciels ; annulation (déployé avec L1) | P1, L1, instantanés actifs |
| L3 | Le « oui » | L2 |
| L4 | Agenda | L3 |

Ensuite : gematria (U2), Source Library (E1), serveurs et NAS (I-1d et suite), interface web (W).

## Ce que cela implique

- **Coût** : cinq lots avant l'agenda ; une séance de réglages de la personne sur le NAS et la VM. Les recherches et les
  longs travaux consomment l'abonnement.
- **Risque principal** : une page piégée peut pousser Sophia à faire sortir ce qu'elle sait de la personne, par une
  recherche ou un script. Rien ne part au nom de la personne. Les numéros reconnus sont bloqués dans les recherches et
  les adresses, pas dans les scripts.
- **Mémoire** : une idée glissée par une page peut entrer dans un souvenir et revenir plus tard.
- **Annulation** : jusqu'à 5 minutes de travail peuvent être perdues ; les logiciels installés ne sont pas couverts.
- **Vie privée** : les fichiers lus passent par Anthropic. Ni mot de passe ni clé dans le dossier partagé.
- **Fichiers produits** : ouvrir ailleurs un programme écrit par Sophia l'exécute sans isolement.
- **Écartés** : outils natifs dans le bac à sable de Bash (le jeton reste à portée) ; service maison sans réseau (U4) ;
  sous-agent lecteur séparé (n'empêche pas la fuite) ; « oui » reconnu dans un message (ne dit pas à quelle action il
  répond).

## À mesurer avant de brancher

- Avant L1 : `WebSearch` et `WebFetch` au terminal et au téléphone, moteur 2.1.322 ; accès à une adresse de la maison.
- Avant L2 : instantanés du NAS actifs ; croissance du journal, relu en entier et sans rotation.
- Avant L3 : la carte s'affiche au téléphone avec son contenu exact. Sinon L3 est à reconcevoir.
