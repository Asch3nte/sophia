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

| Invariant | Statut | Origine |
|---|---|---|
| Aucune couche de valeur ne depend d'un fournisseur de modele : le moteur passe par un adaptateur | Documente | `docs/cadrage.md` §2.1 — le moteur est Claude aujourd'hui, un modele local demain |
| Les garde-fous sont dans le code, jamais seulement dans le prompt | Documente | `docs/cadrage.md` §2.3 — un prompt peut etre oublie a la compaction ou contourne par une injection |
| Regle de deux : aucun agent ne cumule contenu non fiable, donnees privees et action vers l'exterieur | Documente | `docs/cadrage.md` §2.4 et §4 |
| Le Lecteur ne renvoie que des champs types, jamais de texte libre | Documente | `docs/cadrage.md` §4 |
| Paiements : Sophia prepare, l'utilisateur signe avec itsme. Suppressions et envois : validation humaine, refus par defaut sans reponse | Documente | `docs/cadrage.md` §2.5 |
| Rien n'est expose sur Internet : tout passe par le tailnet (exception transitoire : Remote Control, connexion sortante via Anthropic, jusqu'a la PWA) | Documente | `docs/cadrage.md` §2.6, decision du 2026-11-07 |
| Un outil cree par Sophia n'est jamais publie automatiquement ; les MCP tiers sont audites et leur version est figee | Documente | `docs/cadrage.md` §6 — sinon un mail piege peut s'installer comme porte derobee permanente |
| Memoire de vie par resumes : pas d'extraction de faits sur l'utilisateur | Documente | `docs/cadrage.md` §5 — etude MIST et Jain et al. (CHI 2026) : la complaisance passe de 1,6 % a 40,2 % |

## Contraintes externes

## Pieges connus
