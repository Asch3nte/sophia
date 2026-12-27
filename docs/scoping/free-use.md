# Usage libre et fluide de Sophia

Status: validated

**Remplacé en partie le 2026-12-27 par `free-action.md`** : décisions 1 à 3, « ni web », lots U3 à U6, E2 et E3.

Demandé et validé par la personne le 2026-12-23. Avis complet de l'expert-domaine et historique des tours : registre
`sophia-usage-libre` (hors dépôt).

## But

Discuter et travailler sur des fichiers avec Sophia aussi librement qu'avec Claude Code, depuis le PC, le téléphone et
plus tard une interface web ; étudier des textes de Source Library et faire de la gematria.

## Décisions

1. **Fichiers** : un dossier partagé dédié. Sophia y lit, crée, modifie, supprime et lance des scripts sans
   confirmation. Elle n'a accès à aucun autre fichier.
2. **Étude** : une session séparée, sans mémoire ni données privées, avec Source Library en lecture seule. Sophia lit
   ensuite les notes d'étude.
3. **Action extérieure** : Sophia lit désormais du contenu tiers, elle n'agit donc plus seule vers l'extérieur. Agenda,
   envois et infrastructure passent par une demande typée, validée par la personne.
4. **Accès** : terminal du PC, app Claude par Remote Control, puis interface web.
5. **Ordre** : ces lots passent avant I-1d, qui n'est préalable à aucun d'eux.

## Conception retenue

- Les gestes sur les fichiers passent par un service local sous un compte Unix distinct (ni `sophia`, ni
  `sophia-exec`), sans réseau. Les outils `Bash`, `Edit` et `Write` du moteur restent fermés.
- Annulation : instantanés périodiques du NAS (toutes les 5 minutes, quotidiens gardés au moins 30 jours), restaurés
  par recopie.
- Source Library est joint par un adaptateur local à nous : hôte en dur, liste blanche de lecture, descriptions
  d'outils écrites par nous, réponses bornées et traitées comme texte tiers.
- **Sens unique** : l'Étude ne lit jamais ce que Sophia peut écrire. Les notes d'étude sont en lecture seule pour
  Sophia, qui peut les copier.
- Gematria : programme déterministe, méthode toujours nommée, caractère inconnu refusé.

## Lots (une PR chacun)

| Lot | Contenu | Dépend de |
|---|---|---|
| U1 | Accès : `--remote-control` dans le lanceur, `disableAutoMode`, commande courte depuis le PC | - |
| U2 | Gematria : calculateur et premier serveur MCP local | U1 |
| U3 | Révision du cadrage, du domaine et des capacités des agents | - |
| U4 | Service de fichiers isolé, non branché | - |
| U5 | Fichiers ouverts à Sophia | U2, U3, U4, instantanés actifs |
| U6 | Annulation dans la conversation | U5 |
| E1 | Adaptateur Source Library | U2 |
| E2 | Profil Étude | E1, U4 |
| E3 | Notes d'étude lisibles par Sophia | E2, U5 |
| W | Interface web (V0-10, V0-11) | U5 |

## Ce que cela implique

- **Coût** : neuf lots avant l'interface web, plus des gestes root et NAS de la personne.
- **Limites** : ni web ni installation de paquets pour Sophia. Elle ne peut pas interroger l'Étude elle-même. Jusqu'à
  5 minutes de modifications peuvent être perdues, ainsi qu'un fichier créé puis détruit entre deux instantanés. Le
  contenu des fichiers ouverts passe par Anthropic et y est stocké avec la transcription sous Remote Control : ni mot
  de passe ni clé dans ce dossier.
- **Risques résiduels** : un texte piégé peut influencer Sophia et sa mémoire ; un fichier qu'elle produit peut être
  piégé et ne doit pas être exécuté sans relecture.
- **Invariants à réviser en U3** : attribution de la règle de deux à Sophia, sorties typées de l'Étude, suppressions
  dans le dossier, MCP distant non figeable. D'ici U3, les invariants actuels s'appliquent.
- **Écartés** : tout dans une seule conversation (sortie de données privées par les recherches) ; `Bash` du moteur sous
  le compte `sophia` (accès à la mémoire, au journal et au jeton) ; serveur distant branché en direct.
