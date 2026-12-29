"""Journal des decisions, en ajout seul et chaine, sans rien du moteur.

Une ligne JSON par decision, cles en ordre fixe, ASCII, au plus `LIGNE_MAX` octets.
Aucune valeur n'y entre sans enumeration ni grammaire : il ne doit pas devenir un
canal d'injection vers qui le relira. Le fichier n'est jamais cree ici : son absence
est un refus.

Chaque ligne porte l'empreinte de la precedente (`prec`) : `verifier_chaine` detecte
une ligne modifiee, retiree ou inseree avant la derniere, tant que les empreintes
suivantes n'ont pas ete refaites. Elle ne detecte ni une coupure de la queue (les
lignes restantes se chainent encore), ni une reecriture qui refait les empreintes
(sha256 sans secret : qui peut ecrire le fichier les refait). Ce qui interdit les
deux est l'attribut append-only du systeme de fichiers (`chattr +a`) : le fichier ne
s'ouvre plus en ecriture qu'en ajout et ne se tronque plus, et seul root le pose ou
le retire (chattr(1), truncate(2) ; non mesure ici, faute de root). `ecrire` relit
l'attribut a chaque ecriture, sur le descripteur qu'il vient d'ouvrir, et refuse
sans lui : sur un systeme de fichiers ordinaire, un fichier mis a la place du vrai ne
le porte pas, et un `chattr -a` en cours de session se voit a l'ecriture suivante. Le
lanceur l'exige aussi avant la session, comme alerte precoce.

Ce qui reste, accepte par la personne (registre V0-2a, decisions sur H1 et P1) :
des lignes forgees et bien chainees, ajoutees par le compte ecrivain lui-meme (l'ajout
seul les permet, la chaine les accepte) ; le deplacement du repertoire du vrai journal
par un compte qui peut modifier l'un de ses ancetres : tant qu'il dure, chaque
ecriture trouve un fichier absent ou sans l'attribut et refuse (deni de service, pas
falsification) ; et, sur un fichier dont root a retire l'attribut, une coupure de la
queue que rien ne detecte.

Frontiere : ces garde-fous protegent contre le modele et contre les tiers ; ils ne
protegent pas contre du code arbitraire execute sous le compte de Sophia
(substitution du fichier, FUSE, ptrace) : c'est la frontiere. Le durcissement de
deploiement et un ecrivain separe sont hors de ce module.

Quatre valeurs de l'entree recue peuvent s'y recopier telles quelles, et seulement
si elles tiennent dans leur grammaire, courte et sans blanc : `tool_name` (`OUTIL`),
`tool_use_id` (`IDENTIFIANT`), `session_id` (`SESSION`) et `agent_type`
(`agents.NOM_AGENT`). Hors grammaire, elles s'ecrivent `h:<sha256>` (`borner`). Un
modele peut donc choisir ces quatre mots, dans ces limites. Rien d'autre de l'entree
n'est recopie : `tool_input` ne laisse que son empreinte, `permission_mode` une
valeur connue ou son empreinte, et ni prompt, ni sortie d'outil, ni chemin, ni texte
d'erreur n'y entre. Le type d'erreur d'un arret en erreur (`erreur`) est une valeur
de la liste fermee de l'adaptateur ou son marqueur fixe, dans la grammaire `ERREUR`,
jamais une empreinte.

Une ligne decide (`Verdict` de la politique) ou constate (`Constat`) : apres un
outil, rien ne se decide plus, et la ligne ne se fait pas passer pour un refus.

Chaque ligne de version `VERSION` nomme le principal attendu de la session qui l'a
ecrite (`principal`, dans `agents.PRINCIPAUX`) : il vient des arguments du crochet,
rendus par nous, pas de l'entree recue. `appelant` vaut `APPELANT_PRINCIPAL` pour
son fil principal. Les lignes de version `VERSION_SANS_PRINCIPAL`, d'avant cette
attribution (registre V0-2b2b, decision D8), se relisent et se chainent encore, dans
leur grammaire d'alors ; elles ne s'ecrivent plus, et aucune ne suit une ligne de
version `VERSION` (`verifier_chaine`).

Chaque ligne de version `VERSION` porte aussi `erreur` : le type d'erreur d'une
ligne `ARRET_EN_ERREUR`, `ABSENT` partout ailleurs (registre V0-2c, decision Q3).
Les lignes de version `VERSION_SANS_ERREUR`, d'avant cette cle, se relisent et se
chainent de meme, dans leur grammaire d'alors : elles ne s'ecrivent plus, et
aucune ne suit une ligne de version `VERSION`.

Une ligne `OUBLI` (`sophia-oublier`, V0-3f2) n'est ecrite par aucune session : elle
ne porte que la session dont le souvenir est oublie, en clair dans sa grammaire, et
`ABSENT` pour principal, appelant et tout le reste ; ni date, ni nom de fichier, ni
empreinte du souvenir. Elle n'existe qu'en `VERSION`.

Une ligne `DEBUT_MEMOIRE` (hook `SessionStart` qui porte `--memoire`, V0-3e) a la
forme d'une ligne `DEBUT_SESSION` : l'empreinte du texte injecte, ou le motif de
l'echec, rien des souvenirs. Elle n'existe qu'en `VERSION`, et ses motifs propres
(`_MOTIFS_MEMOIRE`) sur elle seule. Elle seule porte une cle de plus, `comptes`,
avant `prec` (`CLES_MEMOIRE`) : sur un succes, quatre entiers de 0 a `COMPTE_MAX`
(`Comptes` : souvenirs injectes, doublons, autres ecarts, omis), qui distinguent une
injection vide d'une injection pleine ; `ABSENT` sur un echec (registre
`sophia-v0-3`, correctifs de relecture V0-3e1, N2 et K1). Ni nom, ni date, ni
session d'un souvenir.

Une ligne `DEBUT_REPRISE` (hook `SessionStart` qui porte `--reprise`, registre
`sophia-memoire-auto`, M-a) a la meme forme, a ses motifs et a ses `comptes` pres
(`ComptesReprise`). Sa `session` est celle qui s'ouvre : ni la session dont vient
l'extrait, ni sa date, ni rien de son texte.

Deux lignes disent un etat de la memoire par leur seul `mode`, dans une liste fermee,
sans `comptes` (registre `sophia-memoire-auto`, contrat M-b, §1). `OUVERTURE` : une
session du moteur va s'ouvrir, avec ou sans memoire (`MODES_OUVERTURE`) ; elle ne porte
aucune session, son identifiant n'existant pas encore. `DEMANDE_MEMOIRE` : ce que la
personne a demande pour la session nommee (`MODES_DEMANDE_MEMOIRE`), intention revocable
la ou `OUBLI` est l'execution ; ni texte ni empreinte du message, une phrase courte se
devinant depuis son empreinte. Elles n'existent qu'en `VERSION`.
"""

import fcntl
import hashlib
import json
import os
import re
import signal
import stat
import struct
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from sophia.agents import AGENT_PRINCIPAL, NOM_AGENT, PRINCIPAUX
from sophia.politique import ClasseAction, Motif, Verdict
from sophia.sortie_lecteur import SortieRejetee, decoder_strict

FICHIER = "journal.jsonl"
VERSION = 3
VERSION_SANS_ERREUR = 2
VERSION_SANS_PRINCIPAL = 1
LIGNE_MAX = 4096
PREC_INITIAL = "0" * 64

# ioctl FS_IOC_GETFLAGS = _IOR('f', 1, long) et FS_APPEND_FL = 0x20 : lus dans
# /usr/include/linux/fs.h:321 et :369, et le codage de _IOR (sens 2 au bit 30, taille
# au bit 16, type au bit 8) dans /usr/include/asm-generic/ioctl.h, le 2026-11-08.
FS_IOC_GETFLAGS = (2 << 30) | (struct.calcsize("l") << 16) | (ord("f") << 8) | 1
FS_APPEND_FL = 0x20
# Valeur d'un champ absent de l'entree recue. Hors de chaque grammaire ci-dessous.
ABSENT = "-"
APPELANT_PRINCIPAL = "principal"

_EMPREINTE = re.compile(r"h:[0-9a-f]{64}", re.ASCII)
SESSION = re.compile(r"[0-9a-f][0-9a-f-]{0,63}", re.ASCII)
# Identifiant complet d'une session (UUID en minuscules). Existe pour l'oubli anticipe
# (decision Q3 du 2026-11-17) : le resumeur compare l'identifiant exact, un identifiant
# plus court n'oublierait rien. Doit accepter tout `UUID_MOTEUR` de l'adaptateur du
# moteur, sans l'importer (module neutre) ; l'accord est garde par un banc d'inclusion.
SESSION_COMPLETE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII
)
OUTIL = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}", re.ASCII)
IDENTIFIANT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}", re.ASCII)
MODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}", re.ASCII)
# Type d'erreur d'un arret en erreur : la liste fermee et le marqueur vivent dans
# l'adaptateur du moteur, le journal n'en tient que la grammaire, comme pour `MODE`.
ERREUR = re.compile(r"[a-z][a-z0-9_]{0,31}", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_HORODATAGE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

CLES = (
    "v",
    "t",
    "evenement",
    "session",
    "principal",
    "appelant",
    "outil",
    "classe",
    "verdict",
    "motif",
    "erreur",
    "mode",
    "empreinte_entree",
    "tool_use_id",
    "prec",
)
# Les cles d'une ligne `DEBUT_MEMOIRE` ou `DEBUT_REPRISE` de `VERSION` : `comptes` avant `prec`.
CLES_MEMOIRE = (*CLES[:-1], "comptes", CLES[-1])
# L'ordre des cles de `comptes`, celui des champs de `Comptes`.
CLES_COMPTES = ("injectes", "doublons", "ecartes", "omis")
# Borne de chaque compte d'une telle ligne : au moins `souvenirs.MAX_ENTREES`,
# qui borne chacun (relation tenue par un banc ; au-dela, la ligne est refusee).
COMPTE_MAX = 10_000
CLES_SANS_ERREUR = tuple(cle for cle in CLES if cle != "erreur")
CLES_SANS_PRINCIPAL = tuple(cle for cle in CLES_SANS_ERREUR if cle != "principal")
# Ce que la grammaire de `VERSION_SANS_PRINCIPAL` ne connaissait pas.
_CLASSES_APRES_V1 = frozenset({ClasseAction.SORTIE})


class Evenement(StrEnum):
    AVANT_OUTIL = "avant_outil"
    DEMANDE_PERMISSION = "demande_permission"
    APRES_OUTIL = "apres_outil"
    ECHEC_OUTIL = "echec_outil"
    CHANGEMENT_CONFIG = "changement_config"
    # Hook `SessionStart` du profil de Sophia : les sorties injectees, ou pourquoi
    # rien ne l'a ete (registre sophia-sl5, contrat SL5b C1).
    DEBUT_SESSION = "debut_session"
    # Hook `StopFailure` des deux profils : le tour s'est arrete sur une erreur de
    # l'API, avec son type (registre V0-2c, contrats S1 a S5, decision Q3).
    ARRET_EN_ERREUR = "arret_en_erreur"
    # `sophia-oublier` : la personne a fait oublier le souvenir d'une session ; ecrit
    # avant tout retrait, hors de toute session du moteur (registre `sophia-v0-3`,
    # V0-3f2, decision Q7b).
    OUBLI = "oubli"
    # Hook `SessionStart` du profil de Sophia qui porte `--memoire` : les souvenirs
    # injectes, ou pourquoi rien ne l'a ete (registre `sophia-v0-3`, V0-3e, C9).
    DEBUT_MEMOIRE = "debut_memoire"
    # Hook `SessionStart` du profil de Sophia qui porte `--reprise` : l'extrait de la
    # conversation precedente injecte, ou pourquoi rien ne l'a ete (registre
    # `sophia-memoire-auto`, contrat M-a, B5).
    DEBUT_REPRISE = "debut_reprise"
    # Le lancement d'une session de Sophia, avec ou sans memoire, hors de toute session
    # du moteur (registre `sophia-memoire-auto`, contrat M-b, §1).
    OUVERTURE = "ouverture"
    # Une demande de la personne sur la memoire de la session en cours (meme contrat).
    DEMANDE_MEMOIRE = "demande_memoire"


# Le `mode` d'une ligne `OUVERTURE`.
OUVERTURE_AVEC_MEMOIRE = "avec_memoire"
OUVERTURE_SANS_MEMOIRE = "sans_memoire"
MODES_OUVERTURE = frozenset({OUVERTURE_AVEC_MEMOIRE, OUVERTURE_SANS_MEMOIRE})
# Le `mode` d'une ligne `DEMANDE_MEMOIRE`.
DEMANDE_CONFIDENTIEL = "confidentiel"
DEMANDE_CONFIDENTIEL_ANNULE = "confidentiel_annule"
DEMANDE_OUBLI = "oubli"
DEMANDE_OUBLI_ANNULE = "oubli_annule"
MODES_DEMANDE_MEMOIRE = frozenset(
    {
        DEMANDE_CONFIDENTIEL,
        DEMANDE_CONFIDENTIEL_ANNULE,
        DEMANDE_OUBLI,
        DEMANDE_OUBLI_ANNULE,
    }
)


# Ce que le journal consigne hors de la politique. Aucune valeur ne recoupe celles de
# `Verdict`, `ClasseAction` ou `Motif` : la ligne relue se rattache a une seule.
class Constat(StrEnum):
    """Verdict d'un evenement qui ne decide rien : l'outil a deja tourne."""

    CONSTATE = "constate"


class SansObjet(StrEnum):
    """Classe d'un evenement qui n'est pas une action classable."""

    SANS_OBJET = "sans_objet"


class MotifInterne(StrEnum):
    """Motif que la politique ne donne pas.

    `REGLE_FIXE` : refus constant du crochet, sans decision (demande de permission,
    changement de configuration). `ERREUR_INTERNE` : la ligne attendue n'a pas pu se
    construire ; la ligne minimale ne porte alors aucune donnee de l'entree.
    `SORTIES_REFUSEES` et `TROP_ENTREES` : un debut de session dont les sorties n'ont
    pas pu se rendre : `SORTIES_REFUSEES` pour un repertoire refuse ou toute `OSError`
    traversante du rendu, listage du repertoire ou sortie classee lisible
    (descripteurs epuises, bail, module de securite, erreur d'entree-sortie),
    `TROP_ENTREES` pour un nombre d'entrees depassant la borne (`sorties.CodeIllisible`) ;
    sur ce seul evenement, et sur un debut de memoire pour `TROP_ENTREES`.
    `MEMOIRE_*` : un debut de memoire dont les souvenirs n'ont pas pu se relire
    (`souvenirs.CodeIllisible` : `MEMOIRE_ABSENTE`, `MEMOIRE` pour
    `MEMOIRE_REFUSEE`, `MEMOIRE_RETIREE`, `MEMOIRE_PANNE` aussi pour toute `OSError`
    traversante), sur ce seul evenement ; `TROP_ENTREES` y vaut plus de
    `souvenirs.MAX_ENTREES` entrees.
    `REPRISE_REFUSEE`, `REPRISE_PANNE`, `JOURNAL_ALTERE` : un debut de reprise dont la
    transcription est refusee par son lecteur, ou son repertoire absent ou non prive,
    ou toute `OSError` ; ou dont la liste d'oubli ne se lit pas, la chaine du journal
    etant rompue. Sur ce seul evenement.
    """

    REGLE_FIXE = "regle_fixe"
    ERREUR_INTERNE = "erreur_interne"
    SORTIES_REFUSEES = "sorties_refusees"
    TROP_ENTREES = "trop_entrees"
    MEMOIRE_ABSENTE = "memoire_absente"
    MEMOIRE_REFUSEE = "memoire_refusee"
    MEMOIRE_PANNE = "memoire_panne"
    MEMOIRE_RETIREE = "memoire_retiree"
    REPRISE_REFUSEE = "reprise_refusee"
    REPRISE_PANNE = "reprise_panne"
    JOURNAL_ALTERE = "journal_altere"


APRES_COUP = frozenset({Evenement.APRES_OUTIL, Evenement.ECHEC_OUTIL})
REFUS_FIXES = frozenset({Evenement.DEMANDE_PERMISSION, Evenement.CHANGEMENT_CONFIG})
# Les lignes qu'un hook `SessionStart` du profil de Sophia ecrit.
_DEBUTS = frozenset(
    {Evenement.DEBUT_SESSION, Evenement.DEBUT_MEMOIRE, Evenement.DEBUT_REPRISE}
)
# Motifs d'une ligne `DEBUT_SESSION`, `None` : sorties injectees.
MOTIFS_DEBUT_SESSION = frozenset(
    {
        None,
        Motif.ENTREE_INVALIDE,
        Motif.APPELANT_INCONNU,
        MotifInterne.ERREUR_INTERNE,
        MotifInterne.SORTIES_REFUSEES,
        MotifInterne.TROP_ENTREES,
    }
)
# Ce qu'aucun evenement autre qu'un debut ne porte : `SORTIES_REFUSEES` sur
# `DEBUT_SESSION` seul, `TROP_ENTREES` sur `DEBUT_SESSION` et `DEBUT_MEMOIRE`.
_MOTIFS_DES_DEBUTS = frozenset(
    {MotifInterne.SORTIES_REFUSEES, MotifInterne.TROP_ENTREES}
)
# Ce qu'aucun autre evenement que `DEBUT_MEMOIRE` ne porte.
_MOTIFS_MEMOIRE = frozenset(
    {
        MotifInterne.MEMOIRE_ABSENTE,
        MotifInterne.MEMOIRE_REFUSEE,
        MotifInterne.MEMOIRE_PANNE,
        MotifInterne.MEMOIRE_RETIREE,
    }
)
# Motifs d'une ligne `DEBUT_MEMOIRE`, `None` : souvenirs injectes.
MOTIFS_DEBUT_MEMOIRE = frozenset(
    {
        None,
        Motif.ENTREE_INVALIDE,
        Motif.APPELANT_INCONNU,
        MotifInterne.ERREUR_INTERNE,
        MotifInterne.TROP_ENTREES,
        *_MOTIFS_MEMOIRE,
    }
)
# Ce qu'aucun autre evenement que `DEBUT_REPRISE` ne porte.
_MOTIFS_REPRISE = frozenset(
    {
        MotifInterne.REPRISE_REFUSEE,
        MotifInterne.REPRISE_PANNE,
        MotifInterne.JOURNAL_ALTERE,
    }
)
# Motifs d'une ligne `DEBUT_REPRISE`, `None` : extrait injecte. `JOURNAL_INDISPONIBLE` :
# la relecture a echoue (verrou partage non obtenu), l'ecriture qui suit a pu aboutir.
MOTIFS_DEBUT_REPRISE = frozenset(
    {
        None,
        Motif.ENTREE_INVALIDE,
        Motif.APPELANT_INCONNU,
        Motif.JOURNAL_INDISPONIBLE,
        MotifInterne.ERREUR_INTERNE,
        *_MOTIFS_REPRISE,
    }
)
# Ce que la grammaire de `VERSION_SANS_PRINCIPAL` ne connaissait pas (evenement).
_EVENEMENTS_APRES_V1 = frozenset({Evenement.DEBUT_SESSION})
# Ce que la grammaire de `VERSION_SANS_ERREUR` ne connaissait pas (evenement). Une
# ligne v1 n'est pas plus typee qu'une v2 : `_relire` les y refuse aussi.
_EVENEMENTS_APRES_V2 = frozenset(
    {
        Evenement.ARRET_EN_ERREUR,
        Evenement.OUBLI,
        Evenement.DEBUT_MEMOIRE,
        Evenement.DEBUT_REPRISE,
        Evenement.OUVERTURE,
        Evenement.DEMANDE_MEMOIRE,
    }
)


class Comptes(NamedTuple):
    """Les comptes d'un debut de memoire reussi, chacun de 0 a `COMPTE_MAX` : les
    souvenirs injectes, les ecarts `DOUBLON`, les autres ecarts, les omis (valides non
    injectes et candidats non lus). Ordre des champs : `CLES_COMPTES`."""

    injectes: int
    doublons: int
    ecartes: int
    omis: int


class ComptesReprise(NamedTuple):
    """Les comptes d'un debut de reprise reussi, chacun de 0 a `COMPTE_MAX` : les tours
    injectes, ceux d'entre eux coupes, les tours omis, les lacunes de la transcription
    (les passages que son lecteur n'a pas su rendre), les sessions plus recentes
    passees faute de tour humain. `CLES_COMPTES` n'y vaut pas : ses cles sont ses champs."""

    tours: int
    coupes: int
    omis: int
    lacunes: int
    passees: int


# Les evenements dont un succes porte des `comptes`, et leur forme.
_COMPTES_DE: dict[Evenement, type[Comptes | ComptesReprise]] = {
    Evenement.DEBUT_MEMOIRE: Comptes,
    Evenement.DEBUT_REPRISE: ComptesReprise,
}


def _comptes_bornes(comptes: object) -> bool:
    return type(comptes) in (Comptes, ComptesReprise) and all(
        type(compte) is int and 0 <= compte <= COMPTE_MAX for compte in comptes
    )


class JournalIndisponible(Exception):
    """L'ecriture n'a pas eu lieu, ou pas entiere. Le message ne porte aucune entree."""


class JournalAltere(ValueError):
    """Chaine rompue a `ligne` (1 pour la premiere ; 0 : fichier inutilisable)."""

    def __init__(self, ligne: int) -> None:
        super().__init__(f"journal altere a la ligne {ligne}")
        self.ligne = ligne


def empreinte(valeur: object) -> str:
    """Empreinte d'une valeur JSON, sous forme canonique : cles triees, ASCII.

    `ValueError` ou `TypeError` sur ce que JSON ne represente pas ; `RecursionError`
    sur une imbrication trop profonde (mesure le 2026-11-09, Python 3.14 : 20 000
    objets imbriques passent, 52 000 levent). Une valeur issue de `decoder_strict`
    n'en a pas (`PROFONDEUR_MAX`).
    """
    canonique = json.dumps(
        valeur,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonique.encode("ascii")).hexdigest()


def borner(valeur: object, grammaire: re.Pattern[str]) -> str:
    """`valeur` si c'est une chaine conforme a `grammaire`, son empreinte sinon."""
    if type(valeur) is str and grammaire.fullmatch(valeur):
        return valeur
    return f"h:{empreinte(valeur)}"


def horodatage_courant() -> str:
    """L'instant present, a la seconde, en UTC : `%Y-%m-%dT%H:%M:%SZ`.

    L'horodatage `t` par defaut de `Entree` et des points d'entree qui en construisent
    (`Horodateur`).
    """
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# L'horodatage `t` d'une entree a construire : `horodatage_courant`, ou un autre pour
# les bancs. Rien a voir avec l'horloge monotone d'attente de verrou (`horloge`). Une
# valeur hors grammaire n'est pas corrigee par `Entree`, qui la refuse (`ValueError`) ;
# `horodatage_de_secours` la remplace par l'heure reelle, pour les lignes de
# recuperation seulement.
Horodateur = Callable[[], str]


def _borne(valeur: object, grammaire: re.Pattern[str]) -> bool:
    return type(valeur) is str and (
        valeur == ABSENT
        or grammaire.fullmatch(valeur) is not None
        or _EMPREINTE.fullmatch(valeur) is not None
    )


_CHAMPS_BORNES = (
    "session",
    "appelant",
    "outil",
    "mode",
    "empreinte_entree",
    "tool_use_id",
)


def _coherente(entree: Entree) -> bool:
    """Le verdict, la classe et le motif vont ensemble, selon l'evenement.

    Apres coup : `CONSTATE`, `SANS_OBJET`, motif absent sauf entree invalide ou erreur
    interne. Ailleurs : un `Verdict` ; motif present pour un refus et lui seul ;
    `REGLE_FIXE` seulement sur les refus fixes, et `SANS_OBJET` avec lui seul ; un
    refus fixe n'est jamais qu'un refus. `ERREUR_INTERNE` : tous les champs bornes
    `ABSENT`, sauf la `session` d'un debut (`_DEBUTS`), s'il l'a validee. Debut de session : `CONSTATE`, `SANS_OBJET`, un motif de
    `MOTIFS_DEBUT_SESSION`, et une empreinte d'entree (celle du texte injecte) si et
    seulement si le motif est absent ; ni outil ni identifiant d'appel ; le principal
    de Sophia, sauf sur `ERREUR_INTERNE`, que le crochet ecrit au principal recu
    (le crochet de l'adaptateur) ; `SORTIES_REFUSEES` et
    `TROP_ENTREES` sur lui seul. Arret en erreur : `CONSTATE`, `SANS_OBJET`, ni outil,
    ni identifiant d'appel, ni empreinte d'entree ; un type d'`erreur` si et
    seulement si le motif est absent, sinon `entree_invalide` ou `ERREUR_INTERNE`.
    Oubli : `CONSTATE`, `SANS_OBJET`, motif absent, `erreur` `ABSENT` (jamais `None`),
    une session de la grammaire `SESSION` (ni `ABSENT` ni empreinte), et tout le
    reste `ABSENT`, principal et appelant compris : la ligne n'est ecrite par aucune
    session du moteur et ne s'attribue a aucune.
    Debut de memoire, debut de reprise : comme un debut de session, a leurs motifs
    pres (`MOTIFS_DEBUT_MEMOIRE`, `MOTIFS_DEBUT_REPRISE`) ; `_MOTIFS_MEMOIRE` et
    `_MOTIFS_REPRISE` chacun sur le sien seul ; des `comptes` de leur forme
    (`_COMPTES_DE`) si et seulement si le motif est absent. Ouverture, demande sur la
    memoire : `CONSTATE`, `SANS_OBJET`, motif absent, `erreur` `ABSENT` (jamais `None`),
    le principal de Sophia, un `mode` de leur liste ; l'ouverture sans session ni
    appelant, la demande avec une `SESSION_COMPLETE` et l'appelant
    `APPELANT_PRINCIPAL` ; le reste `ABSENT`. Tout autre evenement :
    `comptes` `None`, et `erreur` `ABSENT` (ou `None`, ligne d'avant la cle).
    """
    forme = _COMPTES_DE.get(entree.evenement) if entree.motif is None else None
    if type(entree.comptes) is not (type(None) if forme is None else forme):
        return False
    if entree.motif is MotifInterne.ERREUR_INTERNE and any(
        getattr(entree, champ) != ABSENT
        for champ in _CHAMPS_BORNES
        if champ != "session" or entree.evenement not in _DEBUTS
    ):
        return False
    if entree.evenement is Evenement.OUBLI:
        return (
            entree.verdict is Constat.CONSTATE
            and entree.classe is SansObjet.SANS_OBJET
            and entree.motif is None
            and entree.erreur == ABSENT
            and SESSION.fullmatch(entree.session) is not None
            and entree.principal == ABSENT
            and entree.appelant == ABSENT
            and entree.outil == ABSENT
            and entree.mode == ABSENT
            and entree.empreinte_entree == ABSENT
            and entree.tool_use_id == ABSENT
        )
    if entree.evenement in (Evenement.OUVERTURE, Evenement.DEMANDE_MEMOIRE):
        if entree.evenement is Evenement.OUVERTURE:
            attribuee = (
                entree.session == ABSENT
                and entree.appelant == ABSENT
                and entree.mode in MODES_OUVERTURE
            )
        else:
            attribuee = (
                SESSION_COMPLETE.fullmatch(entree.session) is not None
                and entree.appelant == APPELANT_PRINCIPAL
                and entree.mode in MODES_DEMANDE_MEMOIRE
            )
        return (
            attribuee
            and entree.verdict is Constat.CONSTATE
            and entree.classe is SansObjet.SANS_OBJET
            and entree.motif is None
            and entree.erreur == ABSENT
            and entree.principal == AGENT_PRINCIPAL
            and entree.outil == ABSENT
            and entree.empreinte_entree == ABSENT
            and entree.tool_use_id == ABSENT
        )
    if entree.evenement is Evenement.ARRET_EN_ERREUR:
        return (
            entree.verdict is Constat.CONSTATE
            and entree.classe is SansObjet.SANS_OBJET
            and entree.motif
            in (None, Motif.ENTREE_INVALIDE, MotifInterne.ERREUR_INTERNE)
            and entree.erreur is not None
            and (entree.erreur != ABSENT) == (entree.motif is None)
            and entree.outil == ABSENT
            and entree.tool_use_id == ABSENT
            and entree.empreinte_entree == ABSENT
        )
    if entree.erreur not in (None, ABSENT):
        return False
    debut = {
        Evenement.DEBUT_SESSION: MOTIFS_DEBUT_SESSION,
        Evenement.DEBUT_MEMOIRE: MOTIFS_DEBUT_MEMOIRE,
        Evenement.DEBUT_REPRISE: MOTIFS_DEBUT_REPRISE,
    }.get(entree.evenement)
    if debut is not None:
        return (
            entree.verdict is Constat.CONSTATE
            and entree.classe is SansObjet.SANS_OBJET
            and entree.motif in debut
            and (entree.empreinte_entree != ABSENT) == (entree.motif is None)
            and entree.outil == ABSENT
            and entree.tool_use_id == ABSENT
            and (
                entree.principal == AGENT_PRINCIPAL
                or entree.motif is MotifInterne.ERREUR_INTERNE
            )
        )
    if (
        entree.motif in _MOTIFS_DES_DEBUTS
        or entree.motif in _MOTIFS_MEMOIRE
        or entree.motif in _MOTIFS_REPRISE
    ):
        return False
    if entree.evenement in APRES_COUP:
        return (
            entree.verdict is Constat.CONSTATE
            and entree.classe is SansObjet.SANS_OBJET
            and entree.motif
            in (None, Motif.ENTREE_INVALIDE, MotifInterne.ERREUR_INTERNE)
        )
    if not isinstance(entree.verdict, Verdict):
        return False
    if (entree.verdict is Verdict.REFUSE) == (entree.motif is None):
        return False
    regle_fixe = entree.motif is MotifInterne.REGLE_FIXE
    if regle_fixe != (entree.classe is SansObjet.SANS_OBJET):
        return False
    if entree.evenement in REFUS_FIXES:
        return entree.verdict is Verdict.REFUSE
    return not regle_fixe


def _horodatage(valeur: object) -> bool:
    if type(valeur) is not str or _HORODATAGE.fullmatch(valeur) is None:
        return False
    try:
        datetime.strptime(valeur, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def horodatage_de_secours(horodater: Horodateur) -> str:
    """`horodater()` s'il rend un `t` de la grammaire (`_horodatage`), sinon
    `horodatage_courant()` : pour une ligne qui dit qu'une autre manque ou la corrige,
    et ne doit pas manquer a son tour pour l'horloge qui vient d'echouer.

    Un seul appel a `horodater`. Ce qu'il leve en `Exception` est absorbe ; le reste
    (`KeyboardInterrupt`, une alarme d'echeance) traverse. `t` ne decide rien pour ces
    lignes (lu dans `src/` : hors de ce module, seul `demandes.demandes_du_journal` le
    lit, sur les lignes `DEMANDE_MEMOIRE`, qui n'en sont pas) : le substituer ne change
    que l'horodatage de la ligne.
    """
    try:
        valeur = horodater()
    except Exception:  # noqa: BLE001 - toute panne de l'horloge injectee : le repli.
        return horodatage_courant()
    return valeur if _horodatage(valeur) else horodatage_courant()


@dataclass(frozen=True)
class Entree:
    """Une decision a journaliser. Toute valeur hors grammaire leve `ValueError`.

    Les champs bornes valent `ABSENT`, une valeur de leur grammaire ou `h:<sha256>`
    (`borner`). `appelant` : `APPELANT_PRINCIPAL` ou un nom d'agent. `principal` :
    le principal attendu, dans `PRINCIPAUX` ; `ABSENT` seulement avec
    `ERREUR_INTERNE` (le crochet n'en avait pas de valide) et sur `OUBLI`, qui
    l'exige (aucune session ne l'ecrit) ; `None` pour une ligne
    relue de version `VERSION_SANS_PRINCIPAL`, qui ne s'ecrit plus (`ecrire`).
    `motif` est `None` hors refus et hors constat d'une entree en defaut ; il s'ecrit
    `ABSENT`. `erreur` : `ABSENT` ou un type de la grammaire `ERREUR` (sur un arret
    en erreur seulement) ; `None` pour une ligne relue de version
    `VERSION_SANS_ERREUR`, qui ne s'ecrit plus (`ecrire`). Une ligne sans `principal`
    (`VERSION_SANS_PRINCIPAL`) n'a pas non plus la cle `erreur` : elle s'y tient a
    `ABSENT`, et `_ligne` ne l'ecrit pas. `comptes` : `None`, ou des `Comptes` bornes
    sur un debut de memoire reussi, des `ComptesReprise` sur un debut de reprise
    reussi. Verdict, classe et motif vont ensemble
    selon l'evenement (`_coherente`). `t` : l'horodatage, `horodatage_courant` par
    defaut, dans la grammaire de `_horodatage` (date reelle, a la seconde, `Z`).
    """

    evenement: Evenement
    session: str
    principal: str | None
    appelant: str
    outil: str
    classe: ClasseAction | SansObjet
    verdict: Verdict | Constat
    motif: Motif | MotifInterne | None
    mode: str
    empreinte_entree: str
    tool_use_id: str
    erreur: str | None = ABSENT
    t: str = field(default_factory=horodatage_courant)
    comptes: Comptes | ComptesReprise | None = None

    def __post_init__(self) -> None:
        valide = (
            isinstance(self.evenement, Evenement)
            and isinstance(self.classe, (ClasseAction, SansObjet))
            and isinstance(self.verdict, (Verdict, Constat))
            and (self.motif is None or isinstance(self.motif, (Motif, MotifInterne)))
            and _horodatage(self.t)
            and _borne(self.session, SESSION)
            and (
                self.principal is None
                or (type(self.principal) is str and self.principal in PRINCIPAUX)
                or (
                    self.principal == ABSENT
                    and (
                        self.motif is MotifInterne.ERREUR_INTERNE
                        or self.evenement is Evenement.OUBLI
                    )
                )
            )
            and _borne(self.appelant, NOM_AGENT)
            and _borne(self.outil, OUTIL)
            and _borne(self.mode, MODE)
            and _borne(self.tool_use_id, IDENTIFIANT)
            and (
                (self.erreur is None and self.principal is not None)
                or (
                    type(self.erreur) is str
                    and (self.erreur == ABSENT or ERREUR.fullmatch(self.erreur))
                )
            )
            and (self.principal is not None or self.erreur == ABSENT)
            and type(self.empreinte_entree) is str
            and (
                self.empreinte_entree == ABSENT
                or _SHA256.fullmatch(self.empreinte_entree) is not None
            )
            and (self.comptes is None or _comptes_bornes(self.comptes))
            and _coherente(self)
        )
        if not valide:
            raise ValueError("entree de journal hors grammaire")


def _ligne(entree: Entree, prec: str) -> bytes:
    """La ligne de `entree`, fin de ligne comprise. ASCII par construction.

    Sans `principal`, la ligne de version `VERSION_SANS_PRINCIPAL`, sans `erreur`
    celle de `VERSION_SANS_ERREUR`, cles d'alors : servent a relire, `ecrire` ne les
    rend pas. Une ligne `DEBUT_MEMOIRE` ou `DEBUT_REPRISE` de `VERSION` a les cles de
    `CLES_MEMOIRE` : `comptes`, objet aux cles de sa forme (`CLES_COMPTES`, ou les
    champs de `ComptesReprise`), ou `ABSENT`.
    """
    if entree.principal is None:
        version = VERSION_SANS_PRINCIPAL
    elif entree.erreur is None:
        version = VERSION_SANS_ERREUR
    else:
        version = VERSION
    valeurs: dict[str, object] = {
        "v": version,
        "t": entree.t,
        "evenement": entree.evenement.value,
        "session": entree.session,
        "principal": entree.principal,
        "appelant": entree.appelant,
        "outil": entree.outil,
        "classe": entree.classe.value,
        "verdict": entree.verdict.value,
        "motif": ABSENT if entree.motif is None else entree.motif.value,
        "erreur": entree.erreur,
        "mode": entree.mode,
        "empreinte_entree": entree.empreinte_entree,
        "tool_use_id": entree.tool_use_id,
        "prec": prec,
    }
    if version != VERSION:
        del valeurs["erreur"]
    if version == VERSION_SANS_PRINCIPAL:
        del valeurs["principal"]
    if version == VERSION and entree.evenement in _COMPTES_DE:
        valeurs["comptes"] = (
            ABSENT if entree.comptes is None else entree.comptes._asdict()
        )
        valeurs["prec"] = valeurs.pop("prec")
    texte = json.dumps(valeurs, ensure_ascii=True, separators=(",", ":"))
    return texte.encode("ascii") + b"\n"


def _enumere(valeur: object, *enumerations: type[StrEnum]) -> StrEnum:
    """Le membre de la seule enumeration qui porte `valeur`, `ValueError` sinon."""
    for enumeration in enumerations:
        if type(valeur) is str and valeur in {membre.value for membre in enumeration}:
            return enumeration(valeur)
    raise ValueError("valeur hors enumeration")


_CLES_DE_VERSION = {
    VERSION: CLES,
    VERSION_SANS_ERREUR: CLES_SANS_ERREUR,
    VERSION_SANS_PRINCIPAL: CLES_SANS_PRINCIPAL,
}


def _comptes_relus(
    valeur: object, forme: type[Comptes | ComptesReprise]
) -> Comptes | ComptesReprise | None:
    """Les comptes de la cle `comptes`, `None` pour `ABSENT` ; `ValueError` sinon
    (ni objet aux cles de `forme`, ni `ABSENT`). Les bornes : `Entree`."""
    if valeur == ABSENT:
        return None
    if type(valeur) is not dict or tuple(valeur) != forme._fields:
        raise ValueError("comptes hors forme")
    return forme(*valeur.values())


def _relire(ligne: bytes) -> tuple[int, str, Entree] | None:
    """Version, `prec` et entree de `ligne` (sans sa fin), si elle est exactement ce
    que `_ligne` ecrit, dans l'une des trois versions.

    Rebatie puis comparee octet a octet : ordre des cles, blancs et valeurs compris.
    Une ligne de `VERSION_SANS_PRINCIPAL` n'a que sa grammaire d'alors : ni la cle
    `principal`, ni une valeur venue apres elle (`_CLASSES_APRES_V1`,
    `_EVENEMENTS_APRES_V1`, `_EVENEMENTS_APRES_V2`). Une ligne de
    `VERSION_SANS_ERREUR` n'a ni la cle `erreur`, ni un evenement venu apres elle
    (`_EVENEMENTS_APRES_V2` : `arret_en_erreur`, `oubli`, `debut_memoire`,
    `debut_reprise`, `ouverture`, `demande_memoire`). Une ligne `debut_memoire` ou `debut_reprise` de `VERSION` a les
    cles de `CLES_MEMOIRE`.
    """
    try:
        donnees = decoder_strict(ligne, LIGNE_MAX)
    except SortieRejetee:
        return None
    if type(donnees) is not dict:
        return None
    version = donnees.get("v")
    # `type is int` : `True == 1` ; la comparaison des octets le refuserait aussi.
    if type(version) is not int or version not in _CLES_DE_VERSION:
        return None
    attribuee = version != VERSION_SANS_PRINCIPAL
    typee = version == VERSION
    evenement = donnees.get("evenement")
    # `type` d'abord : une valeur non hachable leverait sur `get`.
    forme = _COMPTES_DE.get(evenement) if typee and type(evenement) is str else None
    if list(donnees) != list(
        _CLES_DE_VERSION[version] if forme is None else CLES_MEMOIRE
    ):
        return None
    prec = donnees["prec"]
    motif = donnees["motif"]
    # Sans la cle : `None` pour `VERSION_SANS_ERREUR`, `ABSENT` pour la v1 (`Entree`).
    if typee:
        erreur = donnees["erreur"]
    else:
        erreur = None if attribuee else ABSENT
    try:
        entree = Entree(
            evenement=Evenement(donnees["evenement"]),
            session=donnees["session"],
            principal=donnees["principal"] if attribuee else None,
            appelant=donnees["appelant"],
            outil=donnees["outil"],
            classe=_enumere(donnees["classe"], ClasseAction, SansObjet),
            verdict=_enumere(donnees["verdict"], Verdict, Constat),
            motif=None if motif == ABSENT else _enumere(motif, Motif, MotifInterne),
            mode=donnees["mode"],
            empreinte_entree=donnees["empreinte_entree"],
            tool_use_id=donnees["tool_use_id"],
            erreur=erreur,
            t=donnees["t"],
            comptes=(
                None if forme is None else _comptes_relus(donnees["comptes"], forme)
            ),
        )
    except ValueError, TypeError:
        return None
    if not attribuee and (
        entree.classe in _CLASSES_APRES_V1 or entree.evenement in _EVENEMENTS_APRES_V1
    ):
        return None
    if not typee and entree.evenement in _EVENEMENTS_APRES_V2:
        return None
    # Une ligne de `VERSION` porte une chaine : `None` ne vaut que pour les anciennes.
    if typee and entree.erreur is None:
        return None
    # Une ligne attribuee porte une chaine : `None` ne vaut que pour l'ancienne.
    if attribuee and entree.principal is None:
        return None
    if type(prec) is not str or _SHA256.fullmatch(prec) is None:
        return None
    if _ligne(entree, prec) != ligne + b"\n":
        return None
    return version, prec, entree


def _queue(descripteur: int, taille: int) -> str:
    """Empreinte de la derniere ligne, `PREC_INITIAL` pour un fichier vide.

    `ValueError` si la fin n'est pas une ligne entiere et conforme : derniere ecriture
    tronquee, ligne trop longue ou retouchee.
    """
    return _queue_versionnee(descripteur, taille)[1]


def _queue_versionnee(descripteur: int, taille: int) -> tuple[int, str]:
    """Version et empreinte de la derniere ligne ; `VERSION_SANS_ERREUR` et
    `PREC_INITIAL` pour un fichier vide. Memes `ValueError` que `_queue`."""
    if taille == 0:
        return VERSION_SANS_ERREUR, PREC_INITIAL
    lu = min(taille, LIGNE_MAX + 1)
    queue = os.pread(descripteur, lu, taille - lu)
    if len(queue) != lu or not queue.endswith(b"\n"):
        raise ValueError("queue du journal tronquee")
    debut = queue.rfind(b"\n", 0, len(queue) - 1)
    if debut == -1 and lu < taille:
        raise ValueError("derniere ligne trop longue")
    derniere = queue[debut + 1 : -1]
    relue = _relire(derniere)
    if relue is None:
        raise ValueError("derniere ligne non conforme")
    return relue[0], hashlib.sha256(derniere).hexdigest()


LireAttributs = Callable[[int], int]


def lire_attributs_fd(descripteur: int) -> int:
    """Drapeaux `FS_*_FL` du fichier ouvert sur `descripteur` (ioctl FS_IOC_GETFLAGS).

    Sur le descripteur, jamais sur un chemin : c'est l'objet deja ouvert qui est lu.
    `OSError` si l'ioctl echoue (systeme de fichiers sans attributs, par exemple).
    """
    tampon = bytearray(struct.calcsize("l"))
    fcntl.ioctl(descripteur, FS_IOC_GETFLAGS, tampon)
    return struct.unpack_from("=i", tampon)[0]


_ECRITURE = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_LECTURE = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


def _ouvrir_prive(repertoire: Path, nom: str, drapeaux: int) -> int:
    """Ouvre `nom` sous `repertoire`, et refuse ce qu'un tiers aurait pu poser.

    Le repertoire est ouvert sans suivre de lien et le fichier ouvert relativement a
    lui (`dir_fd`) : rien ne se substitue entre les deux. `O_NONBLOCK` (dans
    `_ECRITURE` et `_LECTURE`) : un FIFO ne bloque pas l'ouverture (`lecture.py`). Le
    repertoire doit etre a ce compte et ferme aux tiers ; le fichier regulier, a ce
    compte, en 0600, sans second lien dur. L'attribut append-only n'est pas lu ici
    (`_ouvrir`). `OSError` ou `ValueError`, descripteur ferme.
    """
    dossier = os.open(repertoire, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        etat = os.fstat(dossier)
        if etat.st_uid != os.geteuid() or stat.S_IMODE(etat.st_mode) & 0o077:
            raise ValueError("repertoire du journal ouvert aux tiers")
        descripteur = os.open(nom, drapeaux, 0o600, dir_fd=dossier)
    finally:
        os.close(dossier)
    try:
        etat = os.fstat(descripteur)
        if (
            not stat.S_ISREG(etat.st_mode)
            or etat.st_uid != os.geteuid()
            or stat.S_IMODE(etat.st_mode) != 0o600
            or etat.st_nlink != 1
        ):
            raise ValueError("journal qui n'est pas un fichier prive")
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


def _ouvrir(
    repertoire: Path, lire_attributs: LireAttributs, drapeaux: int = _ECRITURE
) -> int:
    """Ouvre le journal sous `repertoire`, avec les controles de `_ouvrir_prive`, et
    exige `FS_APPEND_FL`, lu par `lire_attributs` sur le descripteur ouvert.

    Par defaut lecture et ecriture, sans `O_CREAT` : la queue se relit sur le meme
    descripteur que celui qui ecrit ; `_LECTURE` pour qui ne fait que relire.
    """
    descripteur = _ouvrir_prive(repertoire, FICHIER, drapeaux)
    try:
        if not lire_attributs(descripteur) & FS_APPEND_FL:
            raise ValueError("journal sans l'attribut append-only")
    except BaseException:
        os.close(descripteur)
        raise
    return descripteur


def _verrouiller_exclusif(descripteur: int, attente: float | None) -> None:
    """Verrou exclusif sur `descripteur` : sans borne si `attente` est `None`, sinon
    `JournalIndisponible` apres `attente` secondes.

    Sous une borne, un essai sans attendre tous les `_PAS_VERROU_S` : des ecrivains qui
    se passent le verrou sans trou peuvent la consommer entiere, la ou une prise
    bloquante aurait sa place dans la file (`_verrouiller_partage`).
    """
    if attente is None:
        fcntl.flock(descripteur, fcntl.LOCK_EX)
        return
    echeance = time.monotonic() + attente
    while True:
        try:
            fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= echeance:
                raise JournalIndisponible("verrou du journal non obtenu") from None
            time.sleep(_PAS_VERROU_S)
        else:
            return


def ecrire(
    repertoire: Path,
    entree: Entree,
    *,
    lire_attributs: LireAttributs = lire_attributs_fd,
    attente: float | None = None,
) -> None:
    """Ajoute `entree` au journal de `repertoire`, chainee a la derniere ligne.

    A l'ouverture, le fichier doit porter l'attribut append-only, lu sur le
    descripteur ouvert par `lire_attributs` (`lire_attributs_fd` ; un autre ne sert
    qu'aux bancs) : absent ou illisible, `JournalIndisponible`. Puis, sous verrou
    exclusif : relire la queue, calculer `prec`, un seul `write`, `fsync`. Le verrou
    attend sans borne : l'echeance est celle de l'appelant, ou `attente` secondes si
    elle est donnee (un appelant sans echeance, `lanceur.executer`). Ni le repertoire ni le
    fichier ne sont crees : un fichier absent est `JournalIndisponible`.

    `JournalIndisponible` si quoi que ce soit manque. Ce qui est alors ecrit : rien
    avant le `write` ; apres un `write` partiel, une queue que l'ecriture suivante
    refusera ; apres un `write` entier et un `fsync` qui echoue, la ligne entiere,
    sans garantie qu'elle dure. Toute autre exception (l'alarme d'un appelant) traverse
    telle quelle, avant ou apres le `write` : la ligne peut alors etre ecrite.
    `TypeError`, sans rien ouvrir, sur une `entree` sans `principal` ou sans
    `erreur` : les versions `VERSION_SANS_PRINCIPAL` et `VERSION_SANS_ERREUR` se
    relisent, elles ne s'ecrivent plus.
    """
    if not isinstance(entree, Entree):
        raise TypeError("entree : Entree")
    if entree.principal is None:
        raise TypeError("entree sans principal : ancienne version, relue seulement")
    if entree.erreur is None:
        raise TypeError("entree sans erreur : ancienne version, relue seulement")
    probleme = None
    try:
        descripteur = _ouvrir(repertoire, lire_attributs)
    except (OSError, ValueError) as erreur:
        probleme = f"journal inaccessible ({type(erreur).__name__})"
    if probleme is not None:
        raise JournalIndisponible(probleme)
    try:
        _verrouiller_exclusif(descripteur, attente)
        prec = _queue(descripteur, os.fstat(descripteur).st_size)
        ligne = _ligne(entree, prec)
        if len(ligne) > LIGNE_MAX:
            raise ValueError("ligne trop longue")
        ecrit = os.write(descripteur, ligne)
        if ecrit != len(ligne):
            raise ValueError("ecriture partielle")
        os.fsync(descripteur)
    except (OSError, ValueError) as erreur:
        probleme = f"journal non ecrit ({type(erreur).__name__})"
    finally:
        os.close(descripteur)
    if probleme is not None:
        raise JournalIndisponible(probleme)


def _entrees_chainees(lignes: Iterable[bytes]) -> Iterator[Entree]:
    """Les entrees de `lignes`, lues depuis le debut d'un journal, dans l'ordre.

    Chaque element de `lignes` est une ligne lue comme par `readline(LIGNE_MAX + 1)` :
    sa fin de ligne comprise, au plus `LIGNE_MAX + 1` octets. Chaque ligne doit etre
    entiere, conforme et porter l'empreinte de la precedente, la premiere
    `PREC_INITIAL` ; une ligne d'une version apres une ligne d'une version plus
    recente est une alteration. `JournalAltere(numero)` sinon, `numero` comptant
    depuis 1 : les entrees deja rendues ne valent rien sans la fin du parcours. Ce que
    leve `lignes` traverse tel quel. Partage par `verifier_chaine` et
    `_parcourir`.
    """
    attendu = PREC_INITIAL
    version_min = VERSION_SANS_PRINCIPAL
    for numero, ligne in enumerate(lignes, start=1):
        if len(ligne) > LIGNE_MAX or not ligne.endswith(b"\n"):
            raise JournalAltere(numero)
        relue = _relire(ligne[:-1])
        if relue is None or relue[1] != attendu or relue[0] < version_min:
            raise JournalAltere(numero)
        version_min = relue[0]
        attendu = hashlib.sha256(ligne[:-1]).hexdigest()
        yield relue[2]


def verifier_chaine(fichier: Path) -> int:
    """Nombre de lignes de `fichier` si la chaine tient, `JournalAltere` sinon.

    Chaque ligne doit etre entiere, conforme et porter l'empreinte de la precedente.
    `OSError` si le fichier ne s'ouvre pas ; un fichier non regulier est altere a la
    ligne 0. Le message ne porte que le numero de ligne. Une queue coupee juste apres
    une ligne entiere ne se voit pas (docstring du module). La chaine traverse les
    passages de `VERSION_SANS_PRINCIPAL` a `VERSION_SANS_ERREUR` puis a `VERSION` ;
    une ligne d'une version apres une ligne d'une version plus recente est une
    alteration (`_entrees_chainees`).
    """
    descripteur = os.open(fichier, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descripteur, "rb") as entree:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise JournalAltere(0)
        numero = 0
        lignes = iter(lambda: entree.readline(LIGNE_MAX + 1), b"")
        for _ in _entrees_chainees(lignes):
            numero += 1
    return numero


# Attente du verrou partage d'une relecture, au total. Choisie, non mesuree (registre
# SL4b1b2a). Elle borne l'occupation de la file des ecrivains, pas une ecriture :
# des ecrivains qui se passent le verrou exclusif sans trou la consomment entiere
# (registre SL4b1b2a, passe adverse 1/3, famine.py).
ATTENTE_VERROU_S = 2
_PAS_VERROU_S = 0.01
# Prise bloquante du verrou partage, par un processus auxiliaire sur le descripteur
# herite (`_verrouiller_partage`).
_PRISE_PARTAGEE = "import fcntl, sys; fcntl.flock(int(sys.argv[1]), fcntl.LOCK_SH)"


@dataclass(frozen=True)
class Repere:
    """Le journal a un instant : identite du fichier (`dev`, `ino`) et `taille`, qui
    tombe juste apres le saut de ligne d'une ligne entiere et conforme, ou a 0
    (`reperer`)."""

    dev: int
    ino: int
    taille: int


def _essayer_partage(descripteur: int) -> bool:
    try:
        fcntl.flock(descripteur, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _verrouiller_partage(
    descripteur: int, horloge: Callable[[], float], attente: float | None = None
) -> None:
    """Verrou partage sur `descripteur` en au plus `attente` secondes de `horloge`
    (`ATTENTE_VERROU_S` par defaut) ; `JournalIndisponible` au-dela.

    Essaye d'abord sans attendre. Sinon l'attente bloquante a lieu dans un processus
    auxiliaire, qui recoit une copie du descripteur (`F_DUPFD_CLOEXEC`, numero >= 3 :
    un numero <= 2 serait ecrase par les redirections du lancement ; copie fermee ici
    sur tous les chemins, signaux masques pendant toute la phase) et y prend le verrou : un verrou `flock` appartient a la
    description de fichier ouverte, partagee par les descripteurs dupliques, et
    survit a la sortie de l'auxiliaire tant que notre descripteur reste
    ouvert (flock(2) ; mesure registre SL4b1b2a, correctifs V1). Une attente
    bloquante prend sa place parmi les demandes du noyau, la ou un sondage
    `LOCK_NB` ne passe que dans un trou entre deux ecrivains, et des ecrivains qui se
    passent le verrou n'en laissent pas (registre SL4b1b2a, passe adverse 1/3).
    Pendant l'attente, le verrou est aussi essaye sans attendre tous les
    `_PAS_VERROU_S` ; a l'echeance, l'auxiliaire est tue et attendu : un ecrivain
    arrete sous son verrou exclusif ne retient ni processus, ni fil, ni
    descripteur. Ni signal ni fil : l'echeance tient hors du fil principal.

    Tous les signaux bloquables sont masques de la copie du descripteur a la
    recolte de l'auxiliaire et a la fermeture de la copie, puis le masque d'avant
    est retabli (`finally`) : aucune exception asynchrone (gestionnaire qui leve,
    Ctrl-C) ne tombe entre la copie et le `try` qui la ferme, ni dans l'attente de
    l'auxiliaire. Un Ctrl-C, ou l'alarme d'un appelant sous echeance, est donc differe
    de `attente` secondes au plus, puis leve au demasquage. L'auxiliaire demarre avec le masque d'avant (retabli
    avant l'`exec`).

    SIGCHLD ignore : `JournalIndisponible` avant tout auxiliaire. Le noyau le
    recolterait seul, et le `kill` de l'echeance pourrait viser un pid reattribue
    (l'appelant qui lance le moteur, mesure du 2026-11-10 sur un chef).
    """
    if attente is None:
        attente = ATTENTE_VERROU_S
    debut = horloge()
    if _essayer_partage(descripteur):
        return
    if signal.getsignal(signal.SIGCHLD) is signal.SIG_IGN:
        raise JournalIndisponible("SIGCHLD ignore : attente du verrou impossible")
    if not sys.executable:
        raise JournalIndisponible("attente du verrou impossible (interpreteur inconnu)")
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, signal.valid_signals())
        try:
            copie = fcntl.fcntl(descripteur, fcntl.F_DUPFD_CLOEXEC, 3)
        except OSError as erreur:
            raise JournalIndisponible(
                f"attente du verrou impossible ({type(erreur).__name__})"
            ) from erreur
        try:
            try:
                auxiliaire = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-c", _PRISE_PARTAGEE, str(copie)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    pass_fds=(copie,),
                    env={},
                    preexec_fn=lambda: signal.pthread_sigmask(  # noqa: PLW1509
                        signal.SIG_SETMASK, masque
                    ),
                )
            except (OSError, ValueError, subprocess.SubprocessError) as erreur:
                raise JournalIndisponible(
                    f"attente du verrou impossible ({type(erreur).__name__})"
                ) from erreur
            try:
                while True:
                    try:
                        auxiliaire.wait(timeout=_PAS_VERROU_S)
                    except subprocess.TimeoutExpired:
                        pass
                    if _essayer_partage(descripteur):
                        return
                    if auxiliaire.returncode is not None:
                        raise JournalIndisponible("attente du verrou interrompue")
                    if horloge() - debut >= attente:
                        raise JournalIndisponible("verrou du journal non obtenu")
            finally:
                if auxiliaire.returncode is None:
                    auxiliaire.kill()
                auxiliaire.wait()
        finally:
            os.close(copie)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, masque)


def _ouvrir_relecture(repertoire: Path, lire_attributs: LireAttributs) -> int:
    """Le journal de `repertoire` ouvert en lecture seule (`_LECTURE`), avec les
    controles d'`ecrire` (`_ouvrir`) ; tout echec est `JournalIndisponible`."""
    try:
        return _ouvrir(repertoire, lire_attributs, _LECTURE)
    except (OSError, ValueError) as erreur:
        raise JournalIndisponible(
            f"journal inaccessible ({type(erreur).__name__})"
        ) from erreur


def _fermer_relecture(descripteur: int) -> None:
    """Ferme `descripteur` apres une relecture reussie ; un echec est
    `JournalIndisponible`, jamais une `OSError` brute."""
    try:
        os.close(descripteur)
    except OSError as erreur:
        raise JournalIndisponible(
            f"journal non ferme ({type(erreur).__name__})"
        ) from erreur


def reperer(
    repertoire: Path,
    *,
    lire_attributs: LireAttributs = lire_attributs_fd,
    horloge: Callable[[], float] = time.monotonic,
) -> Repere:
    """Identite et taille du journal de `repertoire`, pour `relire_depuis`.

    Ouvert en lecture seule avec les controles d'`ecrire` (`_ouvrir`), puis, sous
    verrou partage (`_verrouiller_partage`) : taille, et derniere ligne entiere et
    conforme (`_queue`). Le repere tombe donc entre deux lignes, sur un fichier sans
    ecriture en cours d'un ecrivain qui verrouille. `JournalIndisponible` si
    l'ouverture, un controle, le verrou ou une lecture echoue ; `JournalAltere(0)` si
    la queue n'est pas une ligne entiere et conforme.
    """
    descripteur = _ouvrir_relecture(repertoire, lire_attributs)
    try:
        try:
            _verrouiller_partage(descripteur, horloge)
            etat = os.fstat(descripteur)
            _queue(descripteur, etat.st_size)
        except OSError as erreur:
            raise JournalIndisponible(
                f"journal illisible ({type(erreur).__name__})"
            ) from erreur
        except ValueError as erreur:
            raise JournalAltere(0) from erreur
    except BaseException:
        # L'exception en vol reste celle qui sort, meme si la fermeture echoue.
        with suppress(OSError):
            os.close(descripteur)
        raise
    _fermer_relecture(descripteur)
    return Repere(etat.st_dev, etat.st_ino, etat.st_size)


def _lire_fenetre(
    descripteur: int, repere: Repere, maximum: int
) -> tuple[int, str, bytes]:
    """Version de la ligne avant `repere`, `prec` attendu de la premiere ligne apres,
    et les octets qui suivent `repere`, lus sous le verrou partage deja pris."""
    etat = os.fstat(descripteur)
    if (etat.st_dev, etat.st_ino) != (repere.dev, repere.ino):
        raise JournalAltere(0)
    if etat.st_size < repere.taille:
        raise JournalAltere(0)
    longueur = etat.st_size - repere.taille
    if longueur > maximum:
        raise JournalIndisponible("fenetre du journal au-dela de la borne")
    try:
        version, prec = _queue_versionnee(descripteur, repere.taille)
    except ValueError as erreur:
        raise JournalAltere(0) from erreur
    morceaux = []
    lu = 0
    while lu < longueur:
        morceau = os.pread(descripteur, longueur - lu, repere.taille + lu)
        if not morceau:
            raise JournalAltere(0)
        morceaux.append(morceau)
        lu += len(morceau)
    return version, prec, b"".join(morceaux)


def relire_depuis(
    repertoire: Path,
    repere: Repere,
    *,
    maximum: int,
    lire_attributs: LireAttributs = lire_attributs_fd,
    horloge: Callable[[], float] = time.monotonic,
    attente: float | None = None,
) -> tuple[Entree, ...]:
    """Les entrees ecrites au journal de `repertoire` apres `repere`, dans l'ordre.

    `attente` : celle du verrou partage (`_verrouiller_partage`). Meme ouverture et memes controles que `reperer`. Sous verrou partage : le fichier
    doit etre celui du repere (dev, ino) et pas plus court, la fenetre d'au plus
    `maximum` octets ; elle est lue, avec la ligne qui precede le repere. Le verrou
    est relache avant l'analyse : un ecrivain n'attend que la lecture. Puis la
    fenetre doit finir par une fin de ligne, et chaque ligne etre entiere, au plus
    `LIGNE_MAX` octets, conforme (`_relire`), de version `VERSION_SANS_ERREUR` ou
    `VERSION` sans revenir en arriere, la premiere comparee a la ligne avant le repere
    (une v2 apres une v3 est une alteration, repere compris ; une v1 en fenetre en est
    une toujours, meme apres un repere pose sur une v1 : le plancher est
    `max(version avant le repere, VERSION_SANS_ERREUR)`), et porter l'empreinte de la
    precedente, la premiere celle de la ligne avant le repere (`PREC_INITIAL` sur un repere a 0).

    `JournalIndisponible` : ouverture, controle, verrou, lecture, ou fenetre au-dela
    de `maximum`. `JournalAltere` : autre fichier, fichier plus court, ligne avant le
    repere ou fin de fenetre non conformes (ligne 0), ou ligne non conforme ou mal
    chainee (son rang dans la fenetre, 1 pour la premiere apres le repere). Une
    ligne arrivee apres la lecture n'est pas vue.
    """
    descripteur = _ouvrir_relecture(repertoire, lire_attributs)
    try:
        try:
            _verrouiller_partage(descripteur, horloge, attente)
            version_avant, prec, fenetre = _lire_fenetre(descripteur, repere, maximum)
        except OSError as erreur:
            raise JournalIndisponible(
                f"journal illisible ({type(erreur).__name__})"
            ) from erreur
    except BaseException:
        # L'exception en vol reste celle qui sort, meme si la fermeture echoue.
        with suppress(OSError):
            os.close(descripteur)
        raise
    # La fermeture relache le verrou, avant l'analyse.
    _fermer_relecture(descripteur)
    if fenetre and not fenetre.endswith(b"\n"):
        raise JournalAltere(0)
    version_min = max(version_avant, VERSION_SANS_ERREUR)
    entrees = []
    attendu = prec
    for numero, ligne in enumerate(fenetre.split(b"\n")[:-1], start=1):
        if len(ligne) + 1 > LIGNE_MAX:
            raise JournalAltere(numero)
        relue = _relire(ligne)
        if relue is None or relue[0] < version_min or relue[1] != attendu:
            raise JournalAltere(numero)
        version_min = relue[0]
        entrees.append(relue[2])
        attendu = hashlib.sha256(ligne).hexdigest()
    return tuple(entrees)


# Octets lus par `pread` a chaque pas de `_parcourir`. Choisi, non
# mesure : un multiple de `LIGNE_MAX`.
_MORCEAU_PARCOURS = 64 * LIGNE_MAX


def _lignes_jusqu_a(descripteur: int, taille: int) -> Iterator[bytes]:
    """Les lignes des `taille` premiers octets de `descripteur`, lues par `pread`,
    comme les rendrait `readline(LIGNE_MAX + 1)` : fin de ligne comprise, au plus
    `LIGNE_MAX + 1` octets, la derniere sans fin de ligne si le fichier n'en a pas.

    Le curseur du descripteur n'est pas touche. Un `pread` vide avant `taille` (le
    fichier a raccourci) : `JournalAltere(0)`, jamais une fin de parcours, qui rendrait
    une liste partielle. Une `OSError` traverse.
    """
    tampon = b""
    debut = 0
    lu = 0
    while True:
        fin = tampon.find(b"\n", debut, debut + LIGNE_MAX + 1)
        if fin != -1:
            yield tampon[debut : fin + 1]
            debut = fin + 1
            continue
        if len(tampon) - debut >= LIGNE_MAX + 1:
            # Ligne trop longue : rendue tronquee, le parcours la refuse.
            yield tampon[debut : debut + LIGNE_MAX + 1]
            return
        if lu >= taille:
            if debut < len(tampon):
                yield tampon[debut:]
            return
        morceau = os.pread(descripteur, min(_MORCEAU_PARCOURS, taille - lu), lu)
        if not morceau:
            raise JournalAltere(0)
        lu += len(morceau)
        tampon = tampon[debut:] + morceau
        debut = 0


def sessions_oubliees(
    repertoire: Path,
    *,
    lire_attributs: LireAttributs = lire_attributs_fd,
    horloge: Callable[[], float] = time.monotonic,
) -> tuple[frozenset[str], Repere]:
    """Les sessions qu'une ligne `oubli` du journal de `repertoire` designe, et le
    `Repere` jusqu'auquel le journal a ete lu.

    Le journal est la liste d'oubli : aucune autre n'existe (registre `sophia-v0-3`,
    decision Q-G). Meme ouverture et memes controles que `reperer` ; sous verrou
    partage : taille, et derniere ligne entiere et conforme (`_queue`) ; puis le
    verrou est relache (`LOCK_UN`) et les octets de 0 a cette taille sont relus par
    `pread`, sans verrou, ligne a ligne. Ils ne changent plus : le fichier porte
    l'attribut append-only, controle a l'ouverture (`_ouvrir`), qui n'admet que
    l'ajout (chattr(1), documente ; non mesure ici, faute de root) ; une ligne
    arrivee apres le releve de la taille n'est pas lue, `relire_depuis(repere)` la
    rendra. Toute la chaine est verifiee depuis le debut (`_entrees_chainees`, comme
    `verifier_chaine`) : la liste n'est rendue que si chaque ligne est entiere,
    conforme et chainee, jamais en partie, et jamais vide faute d'avoir pu lire.
    Aucune borne d'octets : le fichier est lu en entier, par morceaux.

    `JournalIndisponible` : ouverture, controle, verrou, lecture ou fermeture.
    `JournalAltere` : derniere ligne non conforme, fichier raccourci pendant la
    lecture (ligne 0), ou ligne non conforme ou mal chainee (son rang, depuis 1).

    Piege de la rotation : un fichier neuf dont la premiere ligne porterait comme
    `prec` la derniere empreinte du precedent (rotation chainee, `docs/EXPLOITATION.md`
    §3.5, non codee) serait refuse ici a la ligne 1, ce parcours partant de
    `PREC_INITIAL`. Et un fichier neuf ne porte pas les oublis du precedent : pas de
    rotation sans report des oublis (meme section, `sophia-reporter-oublis`).
    """
    return _oublis_du_descripteur(
        _ouvrir_relecture(repertoire, lire_attributs), horloge
    )


def sessions_sous_memoire(
    repertoire: Path,
    *,
    lire_attributs: LireAttributs = lire_attributs_fd,
    horloge: Callable[[], float] = time.monotonic,
    attente: float | None = None,
    voir_demande: Callable[[Entree], None] | None = None,
    voir_sans_memoire: Callable[[str], None] | None = None,
    voir_ouverture: Callable[[str], None] | None = None,
) -> tuple[tuple[str, ...], frozenset[str], Repere]:
    """Les sessions toujours ouvertes sous `--memoire`, la plus recemment ouverte
    d'abord, celles qu'une ligne `oubli` designe, et le `Repere` de cette lecture.

    Une epoque va d'une ligne `ouverture` a la suivante, dans l'ordre du journal, jamais
    celui des horodatages (registre `sophia-memoire-auto`, contrat M-b, §2.1). Une
    session est ecartee si une seule de ses lignes, au principal de Sophia, tombe dans
    une epoque `OUVERTURE_SANS_MEMOIRE` : rien ne dit quels textes en viennent. Dans une
    epoque `OUVERTURE_AVEC_MEMOIRE`, une ligne de debut quelconque (`_DEBUTS`) suffit a
    l'admettre : une `debut_memoire` manquante (hook tue, echeance) n'ecarte rien.

    Avant la premiere `ouverture`, et sur ces lignes seulement, le solde (H1) : une
    session n'est admise que par une ligne `debut_memoire`, et ecartee, pour la suite
    aussi, si elle y a plus de lignes `debut_session` que de lignes `debut_memoire`.
    Ses deux limites y restent (F1) : une `debut_memoire` manquante ecarte une session
    saine, une `debut_session` manquante peut masquer une ouverture `--sans-memoire`.

    Partout, une ligne n'admet que l'identifiant complet qu'elle porte
    (`SESSION_COMPLETE`), et jamais si l'appelant n'est pas Sophia
    (`APPELANT_INCONNU`) ; tout autre motif d'echec compte comme un succes.

    Residus : une session avec memoire, reprise sous `--sans-memoire` tous hooks tues,
    n'y laisse aucune ligne et reste admise. Une ouverture que rien n'a consignee tombe
    dans l'epoque precedente : `lanceur.executer` refuse de lancer `--sans-memoire` sans
    sa ligne, mais un lanceur d'avant ces lignes n'en ecrit pas.

    L'ordre est celui de la derniere ligne qui admet la session. Un seul parcours,
    memes controles et memes exceptions que `sessions_oubliees` ; `attente` : celle du
    verrou partage.

    `voir_demande`, s'il est donne, recoit dans l'ordre chaque ligne `demande_memoire`,
    intention revocable qui n'ecarte rien ici ; `voir_sans_memoire`, une fois le parcours
    fini, chaque session ecartee pour une epoque sans memoire ou par le solde ;
    `voir_ouverture`, a sa place parmi les demandes, le `mode` de chaque ligne `ouverture`.
    Ce qu'ils ont retenu ne vaut rien si cette fonction leve.
    """
    ouvertes: dict[str, None] = {}
    oubliees: set[str] = set()
    ecartees: set[str] = set()
    # Le `mode` de la derniere ligne `ouverture`, `None` avant la premiere.
    epoque: str | None = None
    # Lignes `debut_session` moins lignes `debut_memoire`, par session, avant la premiere
    # `ouverture`. Seul le total compte : les deux hooks d'une ouverture ecrivent dans un
    # ordre quelconque.
    sans_memoire: dict[str, int] = {}

    def voir(entree: Entree) -> None:
        nonlocal epoque
        if entree.evenement is Evenement.OUVERTURE:
            epoque = entree.mode
            if voir_ouverture is not None:
                voir_ouverture(entree.mode)
            return
        if entree.evenement is Evenement.OUBLI:
            oubliees.add(entree.session)
            return
        if entree.evenement is Evenement.DEMANDE_MEMOIRE and voir_demande is not None:
            voir_demande(entree)
        if epoque is None:
            if entree.evenement is Evenement.DEBUT_SESSION:
                sans_memoire[entree.session] = sans_memoire.get(entree.session, 0) + 1
            if entree.evenement is not Evenement.DEBUT_MEMOIRE:
                return
            sans_memoire[entree.session] = sans_memoire.get(entree.session, 0) - 1
        elif entree.principal != AGENT_PRINCIPAL:
            return
        elif epoque != OUVERTURE_AVEC_MEMOIRE:
            ecartees.add(entree.session)
            return
        elif entree.evenement not in _DEBUTS:
            return
        if (
            entree.motif is not Motif.APPELANT_INCONNU
            and SESSION_COMPLETE.fullmatch(entree.session) is not None
        ):
            # Retiree puis remise : une session reprise redevient la plus recente.
            ouvertes.pop(entree.session, None)
            ouvertes[entree.session] = None

    repere = _parcourir(
        _ouvrir_relecture(repertoire, lire_attributs), horloge, voir, attente
    )
    ecartees |= {s for s, solde in sans_memoire.items() if solde > 0}
    if voir_sans_memoire is not None:
        for session in ecartees:
            voir_sans_memoire(session)
    gardees = tuple(s for s in reversed(ouvertes) if s not in ecartees)
    return gardees, frozenset(oubliees), repere


def sessions_oubliees_archive(
    fichier: Path,
    *,
    horloge: Callable[[], float] = time.monotonic,
) -> tuple[frozenset[str], Repere]:
    """Comme `sessions_oubliees`, pour un journal archive par la rotation : le fichier
    `fichier` lui-meme, et non `FICHIER` sous un repertoire.

    Memes controles d'ouverture que le journal (`_ouvrir_prive` : repertoire parent a
    ce compte et ferme aux tiers, fichier regulier a ce compte, 0600, un seul lien),
    sauf l'attribut append-only, qui n'est pas exige (une archive n'a pas `+a` ;
    la rotation est interdite aujourd'hui, `docs/EXPLOITATION.md` §3.5). Sans lui, les octets deja lus
    peuvent changer sous ce compte ; la chaine, verifiee depuis `PREC_INITIAL`, le
    voit, sauf une troncature sur une limite de ligne (docstring du module). Memes
    exceptions que `sessions_oubliees`.
    """
    try:
        descripteur = _ouvrir_prive(fichier.parent, fichier.name, _LECTURE)
    except (OSError, ValueError) as erreur:
        raise JournalIndisponible(
            f"journal inaccessible ({type(erreur).__name__})"
        ) from erreur
    return _oublis_du_descripteur(descripteur, horloge)


def _oublis_du_descripteur(
    descripteur: int, horloge: Callable[[], float]
) -> tuple[frozenset[str], Repere]:
    """Le parcours de `sessions_oubliees` sur un journal deja ouvert en lecture, que
    cette fonction ferme sur tous les chemins."""
    oubliees: set[str] = set()

    def voir(entree: Entree) -> None:
        if entree.evenement is Evenement.OUBLI:
            oubliees.add(entree.session)

    repere = _parcourir(descripteur, horloge, voir)
    return frozenset(oubliees), repere


def _parcourir(
    descripteur: int,
    horloge: Callable[[], float],
    voir: Callable[[Entree], None],
    attente: float | None = None,
) -> Repere:
    """Passe a `voir` chaque entree d'un journal deja ouvert en lecture, dans l'ordre,
    toute la chaine verifiee, et rend le `Repere` de la fin ; ferme `descripteur` sur
    tous les chemins. Ce que `voir` a retenu ne vaut rien si cette fonction leve."""
    try:
        try:
            _verrouiller_partage(descripteur, horloge, attente)
            etat = os.fstat(descripteur)
            _queue(descripteur, etat.st_size)
            fcntl.flock(descripteur, fcntl.LOCK_UN)
        except OSError as erreur:
            raise JournalIndisponible(
                f"journal illisible ({type(erreur).__name__})"
            ) from erreur
        except ValueError as erreur:
            raise JournalAltere(0) from erreur
        try:
            for entree in _entrees_chainees(_lignes_jusqu_a(descripteur, etat.st_size)):
                voir(entree)
        except OSError as erreur:
            raise JournalIndisponible(
                f"journal illisible ({type(erreur).__name__})"
            ) from erreur
    except BaseException:
        # L'exception en vol reste celle qui sort, meme si la fermeture echoue.
        with suppress(OSError):
            os.close(descripteur)
        raise
    _fermer_relecture(descripteur)
    return Repere(etat.st_dev, etat.st_ino, etat.st_size)
