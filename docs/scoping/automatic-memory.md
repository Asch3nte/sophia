# Mémoire automatique de Sophia

Status: validated

Validé par la personne le 2026-12-27. Remplace la décision Q2 du 2026-11-15 (résumé par commande explicite).
Passe avant la gematria (lot U2 de `free-use.md`).

## Demande
Une mémoire fluide : aucune commande à lancer pour que Sophia se souvienne.
Critère de réussite : un mot donné à Sophia, `/exit`, réouverture immédiate, elle le connaît.

## Décisions
- M1 : toutes les conversations sont mémorisées automatiquement, même terminal fermé brutalement.
- M2 : le souvenir d'une conversation longue se complète en cours de route.
- M3 : à l'ouverture, Sophia reçoit les derniers échanges de la conversation précédente, dans un objet
  dédié et borné, sans évincer les souvenirs.
- M4 : « retiens ça » est gardé mot pour mot.
- M5 : l'oubli couvre souvenirs, extraits et éléments retenus.
- M7 : un passage illisible est signalé comme une lacune ; il ne fait plus refuser toute la conversation.
- M8 : après `/clear`, pas d'extrait des derniers échanges ; les souvenirs restent.
- M9 : `sophia-oublier` efface aussi la transcription brute de la VM (définitif, hors sauvegardes).
- M10 : registre national, IBAN et cartes bancaires sont masqués par notre code avant d'entrer en mémoire,
  extrait compris ; un « retiens » explicite l'emporte pour un IBAN, jamais pour une carte ni un mot de passe reconnu.
- M11 : un mode confidentiel, sans souvenir ni extrait.

## Lots
1. **M-a** reprise immédiate : lecteur tolérant aux formes ordinaires, extrait à l'ouverture, filtre d'oubli.
   Passe le critère de réussite.
2. **M-b** souvenir remplaçable, masquage, mode confidentiel, oubli de la transcription.
3. **M-c** résumés automatiques par un timer de la VM, seuils, plafond, alertes.
4. **M-d** « retiens ça ».
5. **M-e** conversations de plus de 100 000 caractères.

## Ce que ça implique
- Chaque résumé automatique consomme l'abonnement.
- L'extrait est borné : un mot dit au début d'une longue conversation dépend du résumé, qui peut l'omettre.
- L'extrait est du texte tiers : un texte collé revient brut à la session suivante.
- Une session qui a reçu un extrait peut en reparler ; l'oubli de la première ne corrige pas la seconde.
- Un mot de passe n'a pas de forme sûre : le masquage peut le rater.
- Écartés : crochet Stop/SessionEnd (échec ouvert, délai court), résumé dans le lanceur (retarde l'ouverture).

## Avant M-c
Conditions d'usage automatisé de l'abonnement à vérifier ; jeton d'un an à poser par la personne ;
jeu anti-complaisance V0-5 à trancher.
