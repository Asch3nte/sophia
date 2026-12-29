"""Souvenirs : le resume d'une conversation, sa forme, son ecriture et sa relecture.

Un souvenir est le recit date d'une conversation, avec les positions qu'y a prises
Sophia et les affirmations de l'utilisateur, datees : jamais un profil, jamais un
enonce atomique sur l'utilisateur (`docs/DOMAINE.md`, memoire par resumes ;
decisions Q1 et Q6 de la personne, 2026-11-15, registre `sophia-v0-3`). Ecrit par un
agent qui a lu une conversation, il est relu comme un texte tiers : un souvenir n'est
rendu qu'apres revalidation de sa forme, et seulement si ses octets sont exactement
son JSON canonique. Le schema est ferme : un champ inconnu, une borne depassee, un
caractere refuse par `sortie_lecteur.texte_admis` (decision D10) font refuser le
souvenir entier, jamais le tronquer.

Le repertoire de memoire est fourni par l'appelant, existant et prive, jamais cree.
Un souvenir s'y publie sous `<date>_<session>.json`, 0400, sans ecrasement
(`ecrire_souvenir`) ; il se remplace sous le meme nom par un souvenir de la meme
session (`remplacer_souvenir`, si `refus_de_remplacement` ne s'y oppose pas), et s'en
retire par `oublier_souvenir` (`sophia-oublier`, geste de la personne), apres une
ligne de journal que l'appelant ecrit. Ce module n'appelle aucun modele, n'ouvre
aucun reseau et ne touche rien hors de ce repertoire ; le moyen de pousser un
souvenir a Sophia est hors de ce module.

Les exceptions propres a ce module (`SouvenirInvalide`, `EcritureRefusee`,
`SouvenirIllisible`, `OubliRefuse`) ne portent ni chemin ni contenu, et aucune n'en
enchaine une autre. Une `OSError` qui traverse la relecture (`stat` ou ouverture d'une
entree) porte dans son texte le nom de l'entree, `<date>_<session>.json` (mesure le
2026-11-15, Python 3.14.7 : `os.stat(nom, dir_fd=...)` leve `[Errno 2] ...: 'x'`) :
pas le chemin du repertoire, pas de contenu.

`dernier_tour`, facultatif, est l'horodatage du dernier apport que le souvenir couvre
(`Transcription.dernier_apport`, pas celui de la premiere ligne du dernier tour) :
pose par le code, jamais par le modele, absent des souvenirs d'avant le contrat M-b
(registre `sophia-memoire-auto`, §2.3), qui restent canoniques sans lui. Il n'entre pas
dans le rendu.

La date d'un souvenir et celles de ses affirmations ne sont jamais apres le jour de
reference (`aujourd_hui`, date locale du jour par defaut) : refus a l'ecriture,
ecart a la relecture (`FUTUR`). Sans cette borne, un souvenir date `9999-12-31`
resterait en tete du tri pour toujours (relecture normale V0-3b, R1). Un `dernier_tour`
futur (horloge en avance, puis corrigee) n'est pas refuse : pour le tri seul, il est
ignore tant qu'il est apres le jour de reference (`_recence`).

Le rendu d'un souvenir (`rendre_souvenir`), une fois echappe en ASCII, tient en
`RENDU_MAX` octets : la place de l'objet ou le crochet le pousse. Plus long, il est
invalide (`TROP_LONG`) : refuse a la construction, donc jamais ecrit, et ecarte a la
relecture (`SCHEMA`). Sans cette borne, le plus recent souvenir, s'il ne tenait pas,
arreterait toute injection (decision K1 de la personne, 2026-11-18). Ce module ne
lit pas le crochet : le crochet verifie sa place contre `RENDU_MAX`.
"""

import enum
import errno
import fcntl
import json
import math
import os
import re
import stat
import time
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from datetime import date as Date
from pathlib import Path
from typing import NamedTuple

from sophia.journal import SESSION
from sophia.magasin import (
    MODE_SORTIE,
    CodePublication,
    _fermer,
    _lier_sortie,
)
from sophia.repertoires import ecrire_tout, exiger_repertoire_prive, ouvrir_repertoire
from sophia.sortie_lecteur import SortieRejetee, decoder_strict, texte_admis

# Bornes de VALIDATION, en caracteres (decision de l'implementeur V0-3b, registre
# `sophia-v0-3`) : un recit qui tient en une page, et assez de positions et
# d'affirmations pour une longue conversation. Un souvenir qui en sort est refuse en
# entier. Elles restent larges pour que tout souvenir ecrit par l'ancien code reste
# valide a la relecture (passes adverses 1 et 2, F1 et F3, 2026-11-21) ; la garde
# reelle de la place est `RENDU_MAX`.
RESUME_MAX = 2000
POSITIONS_MAX = 12
POSITION_MAX = 300
AFFIRMATIONS_MAX = 12
AFFIRMATION_MAX = 300
# Bornes d'ECRITURE du modele (decision de la personne, 2026-11-21, qui remplace Q-C) :
# schema du resumeur, controle de sa sortie et prompt (`prompts/resumeur.md`, dont un
# banc verifie les chiffres contre ces constantes). Plus etroites que les bornes de
# validation, pour que le rendu tienne en `RENDU_MAX` : un souvenir aux bornes du
# resumeur y tient tant que chaque texte coute au plus ~1,40 dans le rendu, par
# caractere et par texte (`"` et `\` y valent 4) ; calcule, non mesure (cadre fixe 610
# pour une session de 64 car., seuil moyen 3241/2300). Un texte plus accentue ou charge
# de `"` peut encore depasser : refus residuel `TROP_LONG`, sans relance ni troncature.
RESUMEUR_RESUME_MAX = 800
RESUMEUR_POSITIONS_MAX = 5
RESUMEUR_POSITION_MAX = 150
RESUMEUR_AFFIRMATIONS_MAX = 5
RESUMEUR_AFFIRMATION_MAX = 150
assert (
    RESUMEUR_RESUME_MAX <= RESUME_MAX
    and RESUMEUR_POSITIONS_MAX <= POSITIONS_MAX
    and RESUMEUR_POSITION_MAX <= POSITION_MAX
    and RESUMEUR_AFFIRMATIONS_MAX <= AFFIRMATIONS_MAX
    and RESUMEUR_AFFIRMATION_MAX <= AFFIRMATION_MAX
), "bornes du resumeur : chacune au plus sa borne de validation"
# Borne du souvenir entier (decision K1 de la personne, registre `sophia-v0-3`,
# 2026-11-18) : son rendu (`rendre_souvenir`), mesure par `longueur_echappee`, en
# octets ASCII. C'est la place des souvenirs dans l'objet du debut de session sous
# `--memoire` : 4096 (`select.PIPE_BUF` sous Linux), moins l'objet de son en-tete
# seul (83 d'enveloppe et 107 d'en-tete echappe), moins la ligne de comptes a son
# maximum (55), mesure le 2026-11-18 sur `crochet_claude_code._rendre_memoire`. Seule
# definition : le crochet ne la recalcule pas, il refuse de rendre si sa place est
# plus petite (`_rendre_memoire`). Un souvenir admis tient donc toujours seul dans
# l'objet, quelle que soit `RESUME_MAX`.
RENDU_MAX = 3851
# Au plus ce nombre de souvenirs rendus par relecture, et au plus ce nombre de
# fichiers lus pour les trouver : des souvenirs invalides ne font pas lire tout le
# repertoire.
MAX_RENDUS = 16
LECTURES_MAX = 2 * MAX_RENDUS
# Au-dela, le repertoire est refuse en bloc (`TROP_ENTREES`), a l'ecriture comme a la
# relecture, plutot que lu dans un ordre que le repertoire choisit. Meme borne que
# `sorties.MAX_ENTREES`.
MAX_ENTREES = 10_000
MODE_SOUVENIR = MODE_SORTIE
# Attente par defaut du verrou de la memoire (`verrouiller_memoire`), et pas entre
# deux essais. Choisis, non mesures (registre `sophia-v0-3`, cadrage expert V0-3d2
# §4) : le verrou n'est tenu que le temps d'un oubli ou d'une ecriture, jamais
# pendant l'appel au modele.
ATTENTE_MEMOIRE_S = 10.0
PAS_VERROU_MEMOIRE_S = 0.1
SUFFIXE_SOUVENIR = ".json"
LIBELLE_MEMOIRE = "memoire"

CHAMPS = frozenset(
    {"session", "date", "resume", "positions_sophia", "affirmations_utilisateur"}
)
# Absent, sa cle n'est pas ecrite ; `null` est refuse.
CHAMP_DERNIER_TOUR = "dernier_tour"
CHAMPS_AFFIRMATION = frozenset({"texte", "date"})
# A appliquer par `fullmatch` : `$` laisserait passer un saut de ligne final.
DATE_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
# `AAAA-MM-JJTHH:MM:SS.mmmZ`, UTC : la grammaire des horodatages du moteur, redite ici
# parce que ce module n'importe aucun adaptateur (tests/test_definitions_neutres.py).
# Longueur fixe : l'ordre du texte est celui du temps. Il sert au tri (`_recence`) et, a un
# remplacement, seulement si l'ancien n'est plus parmi les apports (`refus_de_remplacement`).
HORODATAGE = re.compile(
    rf"{DATE_ISO.pattern}T[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}\.[0-9]{{3}}Z", re.ASCII
)
# `<date>_<session>.json` : `SESSION` n'a pas de `_`, le nom se coupe sans ambiguite.
NOM_SOUVENIR = re.compile(
    rf"({DATE_ISO.pattern})_({SESSION.pattern}){re.escape(SUFFIXE_SOUVENIR)}",
    re.ASCII,
)
# Le nouveau souvenir pendant `remplacer_souvenir`, sous le verrou de la memoire. Hors de
# `NOM_SOUVENIR` : laisse par un arret, il est compte `NOM`, jamais lu. Nom fixe : le
# remplacement suivant le retire, il n'en reste jamais deux.
NOM_TEMPORAIRE = ".remplacement.tmp"


class CodeSouvenir(enum.Enum):
    """Pourquoi un souvenir est invalide : ensemble ferme."""

    ENTREE = "entree"
    CHAMPS = "champs"
    TYPE = "type"
    VALEUR = "valeur"
    DATE = "date"
    NOMBRE = "nombre"
    COHERENCE = "coherence"
    # Chaque champ dans ses bornes, mais le rendu depasse `RENDU_MAX` ; chemin `$`.
    TROP_LONG = "trop_long"


class SouvenirInvalide(Exception):
    """Un souvenir ne tient pas dans son schema. `args == (code, chemin)` : `chemin`
    ne tient que du vocabulaire du schema (`$.positions_sophia[3]`), jamais de
    contenu. Ne derive pas de `ValueError`."""

    def __init__(self, code: CodeSouvenir, chemin: str) -> None:
        super().__init__(code, chemin)
        self.code = code
        self.chemin = chemin


class CodeEcriture(enum.Enum):
    """Pourquoi l'ecriture d'un souvenir est refusee : ensemble ferme.

    Les quatre codes du repertoire ont les memes valeurs que dans `CodeIllisible`.
    `MEMOIRE_PANNE` ne designe que la panne a l'ouverture (rien n'est ecrit) ;
    `CONTROLE_PANNE`, celle du controle final apres une publication reussie.
    Apres une publication (`MEMOIRE_RETIREE`, `CONTROLE_PANNE`), le souvenir a ete
    publie dans le repertoire ouvert, mais rien n'affirme s'il est dans `memoire`
    ni s'il a survecu : root peut avoir renomme, deplace ou detruit `memoire`.

    De `ABSENT` a `SYNCHRONISATION` : `remplacer_souvenir` seul. Tous laissent
    l'ancien souvenir intact, sauf `SYNCHRONISATION` : le nouveau est en place, sa
    survie a une coupure n'est pas acquise."""

    MEMOIRE_ABSENTE = "memoire_absente"
    MEMOIRE = "memoire"
    MEMOIRE_PANNE = "memoire_panne"
    MEMOIRE_RETIREE = "memoire_retiree"
    CONTROLE_PANNE = "controle_panne"
    FUTUR = "futur"
    TROP_ENTREES = "trop_entrees"
    PRESENT = "present"
    ECRITURE = "ecriture"
    ABSENT = "absent"
    ECARTE = "ecarte"
    A_JOUR = "a_jour"
    COUVRE_MOINS = "couvre_moins"
    DATE_ANTERIEURE = "date_anterieure"
    SYNCHRONISATION = "synchronisation"


class EcritureRefusee(Exception):
    """L'ecriture d'un souvenir est refusee. `args == (code,)` ; `errno` est le
    numero de l'`OSError` en cause pour `MEMOIRE_PANNE`, `CONTROLE_PANNE`, `ECRITURE` et
    `SYNCHRONISATION` (`None` si elle n'en porte pas), `None` pour les autres codes. Le numero ne porte pas de
    chemin ; l'`OSError` elle-meme n'est pas enchainee."""

    def __init__(self, code: CodeEcriture, cause: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.errno = cause


class CodeIllisible(enum.Enum):
    """Pourquoi un souvenir, ou le repertoire de memoire, n'est pas relu."""

    MEMOIRE_ABSENTE = "memoire_absente"
    MEMOIRE = "memoire"
    MEMOIRE_PANNE = "memoire_panne"
    MEMOIRE_RETIREE = "memoire_retiree"
    TROP_ENTREES = "trop_entrees"
    NOM = "nom"
    DOUBLON = "doublon"
    RETIRE = "retire"
    TYPE = "type"
    LIEN = "lien"
    MODE = "mode"
    REMPLACE = "remplace"
    TAILLE = "taille"
    JSON = "json"
    SCHEMA = "schema"
    COHERENCE = "coherence"
    CANONIQUE = "canonique"
    FUTUR = "futur"


class SouvenirIllisible(Exception):
    """Le repertoire de memoire est refuse a la relecture. `args == (code,)` ;
    `errno` est le numero de l'`OSError` en cause pour `MEMOIRE_PANNE`, `None`
    sinon."""

    def __init__(self, code: CodeIllisible, cause: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.errno = cause


class CodeOubli(enum.Enum):
    """Pourquoi l'oubli d'un souvenir est refuse ou inacheve : ensemble ferme.

    Les cinq codes du repertoire ont les memes valeurs que dans `CodeIllisible`."""

    MEMOIRE_ABSENTE = "memoire_absente"
    MEMOIRE = "memoire"
    MEMOIRE_PANNE = "memoire_panne"
    MEMOIRE_RETIREE = "memoire_retiree"
    TROP_ENTREES = "trop_entrees"
    ABSENT = "absent"
    TYPE = "type"
    MODE = "mode"
    NON_RETIRE = "non_retire"
    SYNCHRONISATION = "synchronisation"
    REAPPARU = "reapparu"


@dataclass(frozen=True)
class Oubli:
    """Ce que rend `oublier_souvenir` : les noms retires, dans l'ordre du retrait, et
    parmi eux, un nom par fichier (premiere copie retiree) dont les liens depassaient
    les copies retirees ici (`st_nlink` au premier `stat` contre copies de meme
    `(st_dev, st_ino)`) : son contenu survit sous un autre nom, hors de la memoire
    ou non. Deux copies liees entre elles seules ne comptent pas."""

    retires: tuple[str, ...]
    autres_liens: tuple[str, ...]


class OubliRefuse(Exception):
    """L'oubli d'un souvenir est refuse, ou inacheve. `args == (code,)` ; `errno` :
    le numero de l'`OSError` en cause, ou `None`. `oubli` : `None` si rien n'a ete
    journalise ni retire ; sinon la ligne d'oubli est ecrite et `oubli` porte ce
    qui a ete retire avant le refus (peut-etre rien). Ne porte ni chemin ni contenu ;
    aucune exception n'est enchainee."""

    def __init__(
        self, code: CodeOubli, cause: int | None = None, oubli: Oubli | None = None
    ) -> None:
        super().__init__(code)
        self.code = code
        self.errno = cause
        self.oubli = oubli


class CodeVerrou(enum.Enum):
    """Pourquoi le verrou de la memoire n'est pas pris : ensemble ferme.

    Les quatre codes du repertoire ont les memes valeurs que dans `CodeIllisible`."""

    MEMOIRE_ABSENTE = "memoire_absente"
    MEMOIRE = "memoire"
    MEMOIRE_PANNE = "memoire_panne"
    MEMOIRE_RETIREE = "memoire_retiree"
    OCCUPEE = "occupee"


class VerrouRefuse(Exception):
    """Le verrou de la memoire n'est pas pris (`verrouiller_memoire`) ; aucun
    descripteur ne reste ouvert. `args == (code,)` ; `errno` : le numero de
    l'`OSError` en cause, ou `None`. Ne porte ni chemin ni contenu ; aucune exception
    n'est enchainee."""

    def __init__(self, code: CodeVerrou, cause: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.errno = cause


class _MemoireNonPrivee(Exception):
    """Interne : `exiger_repertoire_prive` refuse le repertoire de memoire."""


@dataclass(frozen=True)
class _RefusMemoire:
    """Interne : pourquoi le repertoire de memoire n'est pas utilisable. `code` est
    la valeur commune a `CodeEcriture` et `CodeIllisible` ; `cause`, l'errno."""

    code: str
    cause: int | None = None


@dataclass(frozen=True)
class Affirmation:
    """Ce que l'utilisateur a affirme, et le jour ou il l'a affirme. Validee par le
    `Souvenir` qui la porte, pas seule."""

    texte: str
    date: str


@dataclass(frozen=True)
class Souvenir:
    """Un souvenir valide : la construction leve `SouvenirInvalide` sinon.

    `session` est l'identifiant de la conversation resumee (grammaire
    `journal.SESSION`), `date` le jour de la conversation (AAAA-MM-JJ). Chaque texte
    tient dans `texte_admis` a sa borne et n'est pas fait que de blancs ; une
    affirmation n'est pas datee d'avant la conversation ; le rendu
    (`rendre_souvenir`) tient en `RENDU_MAX` (`longueur_echappee`). `dernier_tour` :
    `HORODATAGE` du dernier apport couvert, `None` s'il n'est pas connu.
    """

    session: str
    date: str
    resume: str
    positions_sophia: tuple[str, ...]
    affirmations_utilisateur: tuple[Affirmation, ...]
    dernier_tour: str | None = None

    def __post_init__(self) -> None:
        _verifier(self)


@dataclass(frozen=True)
class Ecart:
    """Une entree du repertoire de memoire ecartee a la relecture. `nom` n'est rendu
    que s'il est dans la grammaire `NOM_SOUVENIR` (ASCII, sans blanc), sinon `None`."""

    nom: str | None
    code: CodeIllisible


@dataclass(frozen=True)
class Releve:
    """Ce que rend `relire_souvenirs` : les souvenirs valides, les plus recents
    d'abord ; les entrees ecartees ; `non_lus`, les candidats que la relecture n'a pas
    lus et les souvenirs valides lus au-dela de `maximum`."""

    souvenirs: tuple[Souvenir, ...]
    ecartes: tuple[Ecart, ...]
    non_lus: int


def _date_valide(valeur: object) -> bool:
    """Vrai si `valeur` est une date du calendrier ecrite AAAA-MM-JJ.

    La grammaire passe avant `date.fromisoformat`, qui admet aussi `20261115` et
    `2026-W46-7` (Python 3.11 et suivants, documentation de `datetime`)."""
    if type(valeur) is not str or DATE_ISO.fullmatch(valeur) is None:
        return False
    try:
        Date.fromisoformat(valeur)
    except ValueError:
        return False
    return True


def horodatage_de_tour(moment: datetime) -> str:
    """`moment`, muni d'un fuseau, dans la grammaire `HORODATAGE`."""
    utc = moment.astimezone(UTC).replace(tzinfo=None)
    return utc.isoformat(timespec="milliseconds") + "Z"


def _horodatage_valide(valeur: str) -> bool:
    """Vrai si `valeur` est un instant reel ecrit dans `HORODATAGE`. Reecrit, il doit
    etre le meme : `fromisoformat` pourrait admettre `24:00` pour le lendemain."""
    if HORODATAGE.fullmatch(valeur) is None:
        return False
    try:
        return horodatage_de_tour(datetime.fromisoformat(valeur)) == valeur
    except ValueError, OverflowError:
        return False


def _texte(valeur: object, maximum: int, chemin: str) -> None:
    if type(valeur) is not str:
        raise SouvenirInvalide(CodeSouvenir.TYPE, chemin)
    if not texte_admis(valeur, maximum) or not valeur.strip():
        raise SouvenirInvalide(CodeSouvenir.VALEUR, chemin)


def _date(valeur: object, chemin: str) -> None:
    if type(valeur) is not str:
        raise SouvenirInvalide(CodeSouvenir.TYPE, chemin)
    if not _date_valide(valeur):
        raise SouvenirInvalide(CodeSouvenir.DATE, chemin)


def _suite(valeur: object, maximum: int, chemin: str) -> tuple[object, ...]:
    if type(valeur) is not tuple:
        raise SouvenirInvalide(CodeSouvenir.TYPE, chemin)
    if len(valeur) > maximum:
        raise SouvenirInvalide(CodeSouvenir.NOMBRE, chemin)
    return valeur


def _verifier(souvenir: Souvenir) -> None:
    """La regle de `Souvenir`, champ par champ, dans l'ordre de declaration."""
    if type(souvenir.session) is not str:
        raise SouvenirInvalide(CodeSouvenir.TYPE, "$.session")
    if SESSION.fullmatch(souvenir.session) is None:
        raise SouvenirInvalide(CodeSouvenir.VALEUR, "$.session")
    _date(souvenir.date, "$.date")
    _texte(souvenir.resume, RESUME_MAX, "$.resume")
    positions = _suite(souvenir.positions_sophia, POSITIONS_MAX, "$.positions_sophia")
    for rang, position in enumerate(positions):
        _texte(position, POSITION_MAX, f"$.positions_sophia[{rang}]")
    affirmations = _suite(
        souvenir.affirmations_utilisateur,
        AFFIRMATIONS_MAX,
        "$.affirmations_utilisateur",
    )
    for rang, affirmation in enumerate(affirmations):
        chemin = f"$.affirmations_utilisateur[{rang}]"
        if type(affirmation) is not Affirmation:
            raise SouvenirInvalide(CodeSouvenir.TYPE, chemin)
        _texte(affirmation.texte, AFFIRMATION_MAX, f"{chemin}.texte")
        _date(affirmation.date, f"{chemin}.date")
        # Les deux dates sont AAAA-MM-JJ valides : l'ordre du texte est celui du
        # calendrier.
        if affirmation.date < souvenir.date:
            raise SouvenirInvalide(CodeSouvenir.COHERENCE, f"{chemin}.date")
    if souvenir.dernier_tour is not None:
        chemin = f"$.{CHAMP_DERNIER_TOUR}"
        if type(souvenir.dernier_tour) is not str:
            raise SouvenirInvalide(CodeSouvenir.TYPE, chemin)
        if not _horodatage_valide(souvenir.dernier_tour):
            raise SouvenirInvalide(CodeSouvenir.DATE, chemin)
    # En dernier : le rendu suppose chaque champ valide.
    if longueur_echappee(_rendu(souvenir)) > RENDU_MAX:
        raise SouvenirInvalide(CodeSouvenir.TROP_LONG, "$")


def longueur_echappee(texte: str) -> int:
    """La longueur de `texte` une fois dans une chaine JSON ASCII, guillemets exclus :
    l'unite de `RENDU_MAX`, et celle dont le crochet compte un souvenir rendu
    (`crochet_claude_code._rendre_memoire` l'appelle, plutot que sa propre
    `_echappee`, de meme formule)."""
    return len(json.dumps(texte, ensure_ascii=True)) - 2


def _liste(donnees: dict[object, object], cle: str, maximum: int) -> list[object]:
    valeur = donnees[cle]
    if type(valeur) is not list:
        raise SouvenirInvalide(CodeSouvenir.TYPE, f"$.{cle}")
    if len(valeur) > maximum:
        raise SouvenirInvalide(CodeSouvenir.NOMBRE, f"$.{cle}")
    return valeur


def valider_souvenir(donnees: object) -> Souvenir:
    """Le `Souvenir` que porte `donnees`, objet JSON decode. Leve `SouvenirInvalide`.

    `donnees` est un `dict` (`ENTREE`) aux cles exactement `CHAMPS`, `dernier_tour` en
    plus ou non (`CHAMPS`), mais jamais `null` (`TYPE`) ;
    `positions_sophia` et `affirmations_utilisateur` sont des listes (`TYPE`) d'au
    plus `POSITIONS_MAX` et `AFFIRMATIONS_MAX` elements (`NOMBRE`), chaque
    affirmation un `dict` aux cles exactement `CHAMPS_AFFIRMATION` ; puis la regle de
    `Souvenir`, `TROP_LONG` compris. Une sous-classe de `dict` ou de `list` est refusee (`ENTREE`,
    `TYPE`) : rien d'autre que ce que rend `json.loads` n'est parcouru.
    """
    if type(donnees) is not dict:
        raise SouvenirInvalide(CodeSouvenir.ENTREE, "$")
    if set(donnees) - {CHAMP_DERNIER_TOUR} != CHAMPS:
        raise SouvenirInvalide(CodeSouvenir.CHAMPS, "$")
    if CHAMP_DERNIER_TOUR in donnees and donnees[CHAMP_DERNIER_TOUR] is None:
        raise SouvenirInvalide(CodeSouvenir.TYPE, f"$.{CHAMP_DERNIER_TOUR}")
    positions = _liste(donnees, "positions_sophia", POSITIONS_MAX)
    brutes = _liste(donnees, "affirmations_utilisateur", AFFIRMATIONS_MAX)
    affirmations = []
    for rang, brute in enumerate(brutes):
        chemin = f"$.affirmations_utilisateur[{rang}]"
        if type(brute) is not dict:
            raise SouvenirInvalide(CodeSouvenir.TYPE, chemin)
        if set(brute) != CHAMPS_AFFIRMATION:
            raise SouvenirInvalide(CodeSouvenir.CHAMPS, chemin)
        affirmations.append(Affirmation(texte=brute["texte"], date=brute["date"]))
    return Souvenir(
        session=donnees["session"],
        date=donnees["date"],
        resume=donnees["resume"],
        positions_sophia=tuple(positions),
        affirmations_utilisateur=tuple(affirmations),
        dernier_tour=donnees.get(CHAMP_DERNIER_TOUR),
    )


def canonique_souvenir(souvenir: Souvenir) -> bytes:
    """JSON canonique de `souvenir` en UTF-8 : cles triees, sans espace, non-ASCII
    ecrit tel quel (Q6 : accents permis), listes dans l'ordre du souvenir ;
    `dernier_tour` absent, sans cle.

    Les caracteres que `json.dumps(ensure_ascii=False)` echappe (guillemet,
    oblique inverse, controles) : seuls les deux premiers peuvent figurer dans un
    souvenir valide, les controles sont refuses par `texte_admis`."""
    donnees = {
        "affirmations_utilisateur": [
            {"date": a.date, "texte": a.texte}
            for a in souvenir.affirmations_utilisateur
        ],
        "date": souvenir.date,
        "positions_sophia": list(souvenir.positions_sophia),
        "resume": souvenir.resume,
        "session": souvenir.session,
    }
    if souvenir.dernier_tour is not None:
        donnees[CHAMP_DERNIER_TOUR] = souvenir.dernier_tour
    return json.dumps(
        donnees,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _taille_max() -> int:
    """Octets du plus grand JSON canonique d'un souvenir admis.

    Calcule sur le souvenir qui prend chaque borne, chaque texte fait de U+1F600 :
    4 octets en UTF-8, le maximum d'un caractere, et un caractere admis echappe par
    `json.dumps` (guillemet, oblique inverse) n'en prend que 2. Construit sans
    validation (`object.__new__`) : la regle d'un souvenir n'est pas en cause ici,
    seule sa forme serialisee."""
    plein = "\U0001f600"
    souvenir = object.__new__(Souvenir)
    champs = {
        "session": "f" * 64,
        "date": "2026-11-15",
        "resume": plein * RESUME_MAX,
        "positions_sophia": (plein * POSITION_MAX,) * POSITIONS_MAX,
        "affirmations_utilisateur": (
            Affirmation(texte=plein * AFFIRMATION_MAX, date="2026-11-15"),
        )
        * AFFIRMATIONS_MAX,
        "dernier_tour": "2026-11-15T00:00:00.000Z",
    }
    for nom, valeur in champs.items():
        object.__setattr__(souvenir, nom, valeur)
    return len(canonique_souvenir(souvenir))


TAILLE_MAX_SOUVENIR = _taille_max()


def nom_souvenir(souvenir: Souvenir) -> str:
    """Le nom de fichier de `souvenir` : `<date>_<session>.json`."""
    return f"{souvenir.date}_{souvenir.session}{SUFFIXE_SOUVENIR}"


def _analyser_nom(nom: object) -> tuple[str, str] | None:
    """`(date, session)` d'un nom de souvenir, `None` hors grammaire ou date hors
    calendrier."""
    if type(nom) is not str:
        return None
    trouve = NOM_SOUVENIR.fullmatch(nom)
    if trouve is None or not _date_valide(trouve.group(1)):
        return None
    return trouve.group(1), trouve.group(2)


# errno de `ouvrir_repertoire(memoire)` qui disent un repertoire refuse, pas une
# panne : `ENOTDIR` pour un lien, un fichier ou un ancetre qui n'est pas un
# repertoire (mesure le 2026-11-15, Python 3.14.7, tmpfs : un lien vers un
# repertoire ouvert avec `O_DIRECTORY | O_NOFOLLOW` rend `ENOTDIR`, pas `ELOOP`),
# `ELOOP` pour une boucle de liens dans les ancetres, `EINVAL` pour un dernier
# composant sans nom (`repertoires.ouvrir_repertoire`).
_ERRNO_MEMOIRE_REFUSEE = frozenset({errno.ENOTDIR, errno.ELOOP, errno.EINVAL})


def _ouvrir_memoire(memoire: Path) -> int | _RefusMemoire:
    """Descripteur de `memoire`, existant et prive ; sinon son refus, fd ferme.

    `MEMOIRE_ABSENTE` : `ENOENT` (premiere execution, ou un ancetre absent).
    `MEMOIRE` : lien, pas un repertoire, pas au compte, ouvert au groupe ou aux
    autres, chemin invalide (`_ERRNO_MEMOIRE_REFUSEE`, `ValueError` : NUL).
    `MEMOIRE_PANNE` : toute autre `OSError` de l'ouverture ou du `fstat` (`EACCES`,
    `EMFILE`, `EIO`...), son errno conserve. Un `TypeError` (`memoire` de mauvais
    type) traverse. Chaque appelant leve son propre refus, hors de tout `except`.
    """
    try:
        descripteur = ouvrir_repertoire(memoire)
    except FileNotFoundError:
        return _RefusMemoire(CodeIllisible.MEMOIRE_ABSENTE.value)
    except OSError as erreur:
        if erreur.errno in _ERRNO_MEMOIRE_REFUSEE:
            return _RefusMemoire(CodeIllisible.MEMOIRE.value)
        return _RefusMemoire(CodeIllisible.MEMOIRE_PANNE.value, erreur.errno)
    except ValueError:
        return _RefusMemoire(CodeIllisible.MEMOIRE.value)
    refus = None
    try:
        exiger_repertoire_prive(descripteur, LIBELLE_MEMOIRE, _MemoireNonPrivee)
    except _MemoireNonPrivee:
        refus = _RefusMemoire(CodeIllisible.MEMOIRE.value)
    except OSError as erreur:
        refus = _RefusMemoire(CodeIllisible.MEMOIRE_PANNE.value, erreur.errno)
    except BaseException:
        _fermer(descripteur)
        raise
    if refus is not None:
        _fermer(descripteur)
        return refus
    return descripteur


def _memoire_retiree(memoire: Path, repertoire: int) -> _RefusMemoire | None:
    """Le refus a lever si le repertoire ouvert en `repertoire` n'est plus `memoire`.

    Retire : son `st_nlink` tombe a 0 (mesure le 2026-11-15, tmpfs : 2 avant, 2
    apres `rename`, 0 apres `rmdir` ; non mesure sur ext4 ni ZFS), et toute entree
    lue par lui rend alors `ENOENT`. Renomme ou remplace : `memoire`, relu sans
    suivre de lien, n'est plus absent ni le meme inode. Une autre `OSError` :
    `MEMOIRE_PANNE` et son errno, jamais l'`OSError`, dont le texte porterait le
    chemin."""
    try:
        ouvert = os.fstat(repertoire)
        if ouvert.st_nlink == 0:
            return _RefusMemoire(CodeIllisible.MEMOIRE_RETIREE.value)
        nomme = os.stat(Path(memoire), follow_symlinks=False)
    except FileNotFoundError, NotADirectoryError:
        return _RefusMemoire(CodeIllisible.MEMOIRE_RETIREE.value)
    except OSError as erreur:
        return _RefusMemoire(CodeIllisible.MEMOIRE_PANNE.value, erreur.errno)
    if (nomme.st_dev, nomme.st_ino) != (ouvert.st_dev, ouvert.st_ino):
        return _RefusMemoire(CodeIllisible.MEMOIRE_RETIREE.value)
    return None


def _exiger_attente(attente: float) -> float:
    """`attente` en secondes, nombre fini et positif ou nul ; sinon `TypeError` ou
    `ValueError`. Reproduit `lanceur._exiger_attente`, sans importer le lanceur."""
    if type(attente) not in (int, float):
        raise TypeError("attente : nombre de secondes attendu")
    try:
        fini = math.isfinite(attente)
    except OverflowError:  # un `int` hors de `float`, comme dans le lanceur.
        fini = False
    if not fini or attente < 0:
        raise ValueError("attente : nombre fini, positif ou nul, attendu")
    return float(attente)


def _prendre_verrou(
    repertoire: int,
    attente: float,
    horloge: Callable[[], float],
    sommeil: Callable[[float], object],
) -> VerrouRefuse | None:
    """`flock(LOCK_EX | LOCK_NB)` sur `repertoire`, reessaye tant que le verrou est
    tenu et que l'attente dure ; `None` une fois pris, le refus sinon (rendu, pas
    leve : l'appelant ferme d'abord). Boucle de `lanceur._verrouiller`, reproduite."""
    echeance = horloge() + attente
    dormi = 0.0
    while True:
        try:
            fcntl.flock(repertoire, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            maintenant = horloge()
            # `dormi` borne l'attente meme si `horloge` recule.
            if maintenant >= echeance or dormi >= attente:
                return VerrouRefuse(CodeVerrou.OCCUPEE)
            pas = min(PAS_VERROU_MEMOIRE_S, echeance - maintenant, attente - dormi)
            sommeil(pas)
            dormi += pas
            continue
        except OSError as erreur:
            return VerrouRefuse(CodeVerrou.MEMOIRE_PANNE, erreur.errno)
        return None


def verrouiller_memoire(
    memoire: Path,
    *,
    attente: float = ATTENTE_MEMOIRE_S,
    horloge: Callable[[], float] = time.monotonic,
    sommeil: Callable[[float], object] = time.sleep,
) -> int:
    """Prend le verrou exclusif de `memoire` et rend son descripteur ; `os.close` le
    libere.

    Il exclut l'un de l'autre l'oubli d'une session et l'ecriture de son souvenir :
    sans lui, un resumeur qui a lu le journal avant la ligne `oubli` publierait le
    souvenir que l'oubli vient de ne pas trouver (registre `sophia-v0-3`, cadrage
    expert V0-3d2 §4). Ni `oublier_souvenir` ni `ecrire_souvenir` ne le prennent :
    l'appelant le tient autour d'eux, et le moins longtemps possible. Ordre : le
    verrou de la memoire avant celui du journal, jamais l'inverse ; qui tient celui
    du journal ne demande pas celui-ci.

    L'objet verrouille est le repertoire lui-meme, ouvert comme partout ici
    (`_ouvrir_memoire` : `O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`,
    `repertoires.ouvrir_repertoire`, puis `exiger_repertoire_prive`) : aucun fichier
    de verrou n'entre dans la memoire, et ce n'est ni le verrou d'execution ni celui
    du journal. `flock` sur un descripteur de repertoire exclut une seconde
    ouverture du meme repertoire, et la fermeture le libere (mesure le 2026-11-17,
    tmpfs, Python 3.14.7 ; systeme de fichiers de `/srv/sophia` non mesure). La mort
    du porteur le libere aussi, ses descripteurs fermes (flock(2), documente).

    `attente` : secondes pendant lesquelles un verrou tenu est reessaye par `flock`
    non bloquant toutes les `PAS_VERROU_MEMOIRE_S` au plus ; `0`, un seul essai.
    L'echeance est `horloge()` + `attente`, lue une fois, et la somme des sommeils ne
    la depasse pas. Seul `BlockingIOError` est reessaye ; aucune issue ne rend un
    descripteur sans le verrou. Une fois pris, `memoire` doit designer encore le
    repertoire verrouille (`_memoire_retiree`) : un renommage pendant l'attente est
    refuse. Reste une fenetre entre ce controle et la reouverture de `memoire` par
    l'appelant (residu : `/srv/sophia` est a root, 0755, constate, et seul root y
    renomme la memoire, `docs/EXPLOITATION.md` §3.4).

    `attente` non numerique, non finie ou negative : `TypeError` ou `ValueError`,
    avant toute ouverture. Leve `VerrouRefuse` : `MEMOIRE_ABSENTE`, `MEMOIRE`,
    `MEMOIRE_PANNE` (voir `_ouvrir_memoire` ; aussi pour une autre `OSError` de
    `flock`, errno conserve), `OCCUPEE` (tenu jusqu'a l'echeance), `MEMOIRE_RETIREE`.
    Une autre exception (`KeyboardInterrupt` pendant le sommeil, `TypeError` si
    `memoire` est de mauvais type) traverse, descripteur ferme.
    """
    attente = _exiger_attente(attente)
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise VerrouRefuse(CodeVerrou(repertoire.code), repertoire.cause)
    try:
        refus = _prendre_verrou(repertoire, attente, horloge, sommeil)
        if refus is None:
            retrait = _memoire_retiree(memoire, repertoire)
            if retrait is not None:
                refus = VerrouRefuse(CodeVerrou(retrait.code), retrait.cause)
    except BaseException:
        _fermer(repertoire)
        raise
    if refus is not None:
        _fermer(repertoire)
        raise refus
    return repertoire


def _jour(aujourd_hui: Date | None) -> str:
    """Le jour de reference, AAAA-MM-JJ : `aujourd_hui`, ou la date locale du jour
    (`date.today()`) s'il vaut `None`. `TypeError` s'il n'est pas exactement une
    `datetime.date` (un `datetime`, sous-classe, est refuse)."""
    if aujourd_hui is None:
        aujourd_hui = Date.today()
    if type(aujourd_hui) is not Date:
        raise TypeError("aujourd_hui : datetime.date attendu")
    return aujourd_hui.isoformat()


def _futur(souvenir: Souvenir, jour: str) -> bool:
    """Vrai si `souvenir` ou l'une de ses affirmations est datee apres `jour`. Le dernier
    tour n'y entre pas (`_recence`).

    Dates AAAA-MM-JJ de l'an 1 a 9999 (`date.isoformat` les ecrit sur quatre
    chiffres) : l'ordre du texte est celui du calendrier."""
    return souvenir.date > jour or any(
        affirmation.date > jour for affirmation in souvenir.affirmations_utilisateur
    )


def _noms(repertoire: int) -> list[str] | None:
    """Les noms des entrees de `repertoire`, `None` au-dela de `MAX_ENTREES`."""
    noms = []
    # `scandir` sur un descripteur : le descripteur reste utilisable apres
    # (mesure le 2026-11-13, Python 3.14.7, rapportee en `sorties._lister`).
    with os.scandir(repertoire) as entrees:
        for entree in entrees:
            if len(noms) == MAX_ENTREES:
                return None
            noms.append(entree.name)
    return noms


def _refus_de_publication(
    publication: tuple[CodePublication, int | None] | None,
) -> tuple[CodeEcriture, int | None] | None:
    """Le refus d'ecriture que vaut le retour de `magasin._lier_sortie`.

    `PRESENTE` devient `PRESENT` sans errno, `ECRITURE` garde le sien. `SORTIES`
    n'est pas rendu par `_lier_sortie` (magasin.py, `_ouvrir_sorties` seul le
    leve) : le recevoir est un defaut de programmation, leve en `AssertionError`."""
    if publication is None:
        return None
    code, cause = publication
    if code is CodePublication.PRESENTE:
        return CodeEcriture.PRESENT, None
    if code is CodePublication.ECRITURE:
        return CodeEcriture.ECRITURE, cause
    raise AssertionError("_lier_sortie : code de publication inattendu")


def _refus_du_controle(
    memoire: Path, repertoire: int
) -> tuple[CodeEcriture, int | None] | None:
    """Le refus que vaut `_memoire_retiree` une fois le souvenir publie : la panne du
    controle n'est pas celle de l'ouverture (`MEMOIRE_PANNE`, rien d'ecrit)."""
    retrait = _memoire_retiree(memoire, repertoire)
    if retrait is None:
        return None
    if retrait.code == CodeIllisible.MEMOIRE_PANNE.value:
        return CodeEcriture.CONTROLE_PANNE, retrait.cause
    return CodeEcriture(retrait.code), retrait.cause


def ecrire_souvenir(
    memoire: Path, souvenir: Souvenir, *, aujourd_hui: Date | None = None
) -> str:
    """Publie `souvenir` dans `memoire` sous `nom_souvenir(souvenir)` ; rend ce nom.

    Contenu : `canonique_souvenir`, fichier 0400, publie par lien d'un temporaire
    (`magasin._lier_sortie`, sa reserve comprise : une interruption juste apres le
    lien laisse le nom publie) : jamais d'ecrasement, jamais de fichier partiel sous
    le nom.
    `memoire` doit exister, au compte, ferme aux tiers : jamais cree.
    `souvenir` d'un autre type que `Souvenir` : `SouvenirInvalide` `ENTREE` ;
    `aujourd_hui` (date locale du jour si `None`) d'un autre type que
    `datetime.date` : `TypeError`. Leve `EcritureRefusee` : `FUTUR` (la date du
    souvenir ou d'une affirmation est apres `aujourd_hui` ; controle avant toute
    ouverture), `MEMOIRE_ABSENTE`, `MEMOIRE`, `MEMOIRE_PANNE` (voir
    `_ouvrir_memoire` ; errno conserve pour la panne), `TROP_ENTREES` (deja
    `MAX_ENTREES` entrees ou plus : l'ecriture passerait au-dela), `PRESENT` (une entree du repertoire porte deja un nom
    de souvenir de la meme `session`, a toute date, lien compris : rien n'est
    touche), `ECRITURE` (`OSError` du temporaire, du lien, de la fermeture du
    temporaire apres lien, de la synchronisation ; errno conserve), puis, une fois
    le souvenir publie, `MEMOIRE_RETIREE` (le repertoire ouvert n'est plus `memoire` :
    retire, renomme ou remplace ; voir `_memoire_retiree`) ou `CONTROLE_PANNE` (son
    controle leve une `OSError`, errno conserve ; `MEMOIRE_PANNE` reste celui de
    l'ouverture, ou rien n'est ecrit) : le souvenir publie n'est jamais retire.
    Apres l'un ou l'autre, le souvenir a ete publie dans le repertoire ouvert, mais ni son
    emplacement ni sa survie ne sont affirmes : `memoire` a pu etre renomme,
    deplace, reconstruit ou detruit (le code ne distingue pas ces cas ; decision de
    la personne, 2026-11-21). Rien n'est cree hors du succes, sauf le residu de
    `magasin._lier_sortie` et ce souvenir publie.
    Le controle de `PRESENT` sur une autre date precede le lien, sans verrou pris
    ici : deux ecritures simultanees de la meme session a deux dates peuvent passer
    toutes deux, sauf si chacune tient `verrouiller_memoire` autour de l'appel ; la
    relecture ecarte alors les deux (`DOUBLON`). Sans ce verrou, l'ecriture peut
    aussi suivre un oubli de la meme session qui ne l'a pas vue. Une autre exception
    (`KeyboardInterrupt`, `MemoryError`, `TypeError` si `memoire` est de mauvais
    type, `OSError` du listage) traverse.
    """
    if type(souvenir) is not Souvenir:
        raise SouvenirInvalide(CodeSouvenir.ENTREE, "$")
    if _futur(souvenir, _jour(aujourd_hui)):
        raise EcritureRefusee(CodeEcriture.FUTUR)
    nom = nom_souvenir(souvenir)
    octets = canonique_souvenir(souvenir)
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise EcritureRefusee(CodeEcriture(repertoire.code), repertoire.cause)
    refus: tuple[CodeEcriture, int | None] | None = None
    try:
        noms = _noms(repertoire)
        # A `MAX_ENTREES` entrees, `_noms` ne rend pas encore `None` : la publication
        # porterait le repertoire a `MAX_ENTREES + 1`, que la relecture refuse.
        if noms is None or len(noms) >= MAX_ENTREES:
            refus = CodeEcriture.TROP_ENTREES, None
        elif any(
            (analyse := _analyser_nom(present)) is not None
            and analyse[1] == souvenir.session
            for present in noms
        ):
            refus = CodeEcriture.PRESENT, None
        else:
            refus = _refus_de_publication(_lier_sortie(repertoire, nom, octets))
            if refus is None:
                refus = _refus_du_controle(memoire, repertoire)
    finally:
        _fermer(repertoire)
    if refus is not None:
        raise EcritureRefusee(*refus)
    return nom


# errno de `os.open(O_NOFOLLOW | O_NONBLOCK)` sur une entree remplacee entre `stat`
# et ouverture par un lien (`ELOOP`) ou une socket (`ENXIO`) : mesures rapportees en
# `sorties._CODE_PAR_ERRNO` (2026-11-13), non remesurees ici.
_CODE_PAR_ERRNO = {errno.ELOOP: CodeIllisible.LIEN, errno.ENXIO: CodeIllisible.TYPE}


def _classer(etat: os.stat_result) -> CodeIllisible | None:
    """Le refus que vaut l'etat d'une entree, `None` si elle peut etre lue."""
    if stat.S_ISLNK(etat.st_mode):
        return CodeIllisible.LIEN
    if not stat.S_ISREG(etat.st_mode):
        return CodeIllisible.TYPE
    if etat.st_nlink != 1:
        return CodeIllisible.LIEN
    if stat.S_IMODE(etat.st_mode) != MODE_SOUVENIR or etat.st_uid != os.geteuid():
        return CodeIllisible.MODE
    return None


def _lire_borne(descripteur: int) -> bytes | None:
    """Ce que rend `descripteur` jusqu'a sa fin, `None` au-dela de
    `TAILLE_MAX_SOUVENIR` octets."""
    morceaux = []
    lus = 0
    while lus <= TAILLE_MAX_SOUVENIR:
        morceau = os.read(descripteur, TAILLE_MAX_SOUVENIR + 1 - lus)
        if not morceau:
            return b"".join(morceaux)
        lus += len(morceau)
        morceaux.append(morceau)
    return None


def _lire(repertoire: int, nom: str, date: str, session: str, jour: str) -> Souvenir:
    """Le souvenir `nom` de `repertoire`, dont le nom porte `date` et `session`,
    ni lui ni ses affirmations dates apres `jour` (`FUTUR`, dernier controle).

    Leve `SouvenirIllisible` hors de tout `except`. Sequence de `sorties._lire` :
    classement par `stat` sans suivre de lien avant toute ouverture (un FIFO n'est
    jamais ouvert a ce stade), ouverture sans suivre de lien ni bloquer, puis l'entree
    ouverte doit etre celle classee (`REMPLACE`). Ne pas retirer `O_NONBLOCK` : un
    FIFO substitue entre `stat` et `open` bloquerait sans lui ; et un bail
    `F_WRLCK` pose par un autre processus du compte sur le fichier rend aussitot
    `EAGAIN` avec lui, alors que sans lui l'ouverture attendrait la rupture du bail,
    jusqu'au rendu du bail (sans `O_NONBLOCK`, ouverture bloquee 3,00 s, mesure
    2026-11-15, p2/bail.py ; plafond `lease-break-time` 45 s non mesure). Une
    `OSError` autre que `ELOOP`/`ENXIO` a l'ouverture traverse, `FileNotFoundError` comprise. Le
    descripteur, en lecture seule, est ferme par `magasin._fermer`, qui ne leve pas :
    une fermeture en echec ne remplace ni l'exception qui remonte ni le souvenir lu
    (relecture normale V0-3b, S1).
    """
    avant = os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
    code = _classer(avant)
    if code is not None:
        raise SouvenirIllisible(code)
    try:
        descripteur = os.open(
            nom,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=repertoire,
        )
    except OSError as erreur:
        code = _CODE_PAR_ERRNO.get(erreur.errno)
        if code is None:
            raise
    if code is not None:
        raise SouvenirIllisible(code)
    octets = None
    try:
        etat = os.fstat(descripteur)
        if (
            (etat.st_dev, etat.st_ino) != (avant.st_dev, avant.st_ino)
            # Ouvert, puis remplace par `remplacer_souvenir` (ou retire) : l'inode lu
            # n'a plus de nom. Pas `LIEN`, que `_classer` rendrait.
            or etat.st_nlink == 0
        ):
            code = CodeIllisible.REMPLACE
        else:
            code = _classer(etat)
        if code is None:
            octets = _lire_borne(descripteur)
            if octets is None:
                code = CodeIllisible.TAILLE
    finally:
        _fermer(descripteur)
    if code is not None:
        raise SouvenirIllisible(code)
    donnees = None
    try:
        donnees = decoder_strict(octets, TAILLE_MAX_SOUVENIR)
    except SortieRejetee:
        code = CodeIllisible.JSON
    if code is not None:
        raise SouvenirIllisible(code)
    souvenir = None
    try:
        souvenir = valider_souvenir(donnees)
    except SouvenirInvalide:
        # `TROP_LONG` compris : `RENDU_MAX` est une borne du schema comme
        # `RESUME_MAX`, et l'ecart compte dans E comme les autres.
        code = CodeIllisible.SCHEMA
    if code is not None:
        raise SouvenirIllisible(code)
    if (souvenir.date, souvenir.session) != (date, session):
        raise SouvenirIllisible(CodeIllisible.COHERENCE)
    if canonique_souvenir(souvenir) != octets:
        raise SouvenirIllisible(CodeIllisible.CANONIQUE)
    if _futur(souvenir, jour):
        raise SouvenirIllisible(CodeIllisible.FUTUR)
    return souvenir


def _relire_remplace(
    repertoire: int, nom: str, date: str, session: str, jour: str
) -> Souvenir:
    """`_lire`, une seconde fois s'il rend `REMPLACE` : `remplacer_souvenir` a mis un
    nouveau fichier sous ce nom pendant la lecture. Un second `REMPLACE` traverse."""
    try:
        return _lire(repertoire, nom, date, session, jour)
    except SouvenirIllisible as refus:
        if refus.code is not CodeIllisible.REMPLACE:
            raise
    return _lire(repertoire, nom, date, session, jour)


def _recence(souvenir: Souvenir, jour: str) -> tuple[str, str, str]:
    """Cle de tri : le dernier tour, a defaut la date a minuit ; puis `(date,
    session)`, l'ordre des noms. Un dernier tour date apres `jour` vaut la date a
    minuit, comme absent : ramene a `jour`, il reviendrait en tete a chaque lecture
    (R1)."""
    dernier = souvenir.dernier_tour
    if dernier is None or dernier[: len(jour)] > jour:
        dernier = f"{souvenir.date}T00:00:00.000Z"
    return dernier, souvenir.date, souvenir.session


def _candidats(
    noms: list[str], jour: str
) -> tuple[list[tuple[str, str, str]], list[Ecart]]:
    """Les `(nom, date, session)` a lire, les plus recents d'abord, et les ecarts
    du listage : un `Ecart(None, NOM)` par nom hors grammaire, dans l'ordre du
    listage, puis un `Ecart(nom, DOUBLON)` par nom d'une session qui en porte
    plusieurs, puis un `Ecart(nom, FUTUR)` par nom date apres `jour` (session
    unique), chacun des deux groupes dans l'ordre des noms. Un nom `FUTUR` n'est
    jamais lu et ne compte pas dans `LECTURES_MAX`."""
    par_session: dict[str, list[tuple[str, str, str]]] = {}
    ecartes = []
    for nom in noms:
        analyse = _analyser_nom(nom)
        if analyse is None:
            ecartes.append(Ecart(None, CodeIllisible.NOM))
            continue
        date, session = analyse
        par_session.setdefault(session, []).append((nom, date, session))
    candidats = []
    doublons = []
    futurs = []
    for entrees in par_session.values():
        if len(entrees) > 1:
            doublons.extend(nom for nom, _, _ in entrees)
        elif entrees[0][1] > jour:
            futurs.append(entrees[0][0])
        else:
            candidats.extend(entrees)
    ecartes.extend(Ecart(nom, CodeIllisible.DOUBLON) for nom in sorted(doublons))
    ecartes.extend(Ecart(nom, CodeIllisible.FUTUR) for nom in sorted(futurs))
    candidats.sort(key=lambda candidat: (candidat[1], candidat[2]), reverse=True)
    return candidats, ecartes


def relire_souvenirs(
    memoire: Path, *, maximum: int, aujourd_hui: Date | None = None
) -> Releve:
    """Les `maximum` souvenirs valides les plus recents de `memoire`, et le releve
    de ce qui a ete ecarte.

    Lecture : par `(date, session)` decroissant, lus du nom de fichier ; le contenu
    doit porter les memes (`COHERENCE`). Rendu : par dernier tour decroissant ; la
    date a minuit s'il est absent ou date apres `aujourd_hui` (`_recence`) ; deux
    sessions du meme jour ne se classent donc pas par leur identifiant. `maximum` :
    entier de 0 a `MAX_RENDUS`, sinon `ValueError` ; a 0, aucun fichier n'est lu. `aujourd_hui` : jour de reference, date locale du jour si `None`,
    `TypeError` s'il n'est pas une `datetime.date` exacte. Au plus `LECTURES_MAX`
    fichiers lus, et tous ceux-la : l'ordre du rendu est dans leur contenu. Les
    candidats restants, jamais lus, et les souvenirs valides au-dela de `maximum`
    sont comptes dans `non_lus`. Une session ancienne reprise recemment, au-dela des
    `LECTURES_MAX` dates les plus recentes, n'est donc pas vue. Chaque ecart est un `Ecart` : nom hors
    grammaire (`NOM`, sans nom), session portee par plusieurs noms (`DOUBLON`, aucun
    d'eux lu), nom date apres `aujourd_hui` (`FUTUR`, non lu), retire entre listage
    et lecture (`RETIRE`), puis les refus de `_lire` (`LIEN`, `TYPE`, `MODE`,
    `REMPLACE`, apres une seconde lecture, `TAILLE`, `JSON`, `SCHEMA`, `COHERENCE`,
    `CANONIQUE`, `FUTUR` : affirmation datee apres `aujourd_hui`). Rien n'est deplace ni
    retire.

    Leve `SouvenirIllisible` : `MEMOIRE_ABSENTE`, `MEMOIRE`, `MEMOIRE_PANNE` (voir
    `_ouvrir_memoire`) ; `TROP_ENTREES` (plus de `MAX_ENTREES` entrees) ;
    `MEMOIRE_RETIREE` si, la relecture faite, le repertoire ouvert a ete retire, ou
    si `memoire` ne le designe plus (renomme, remplace) : rien n'est rendu, plutot
    qu'une suite de `RETIRE` ou les souvenirs d'un repertoire qui n'est plus la
    memoire (`_memoire_retiree` ; relecture normale V0-3b, S4).

    Echec ferme (decision de l'orchestrateur, V0-3b, S5) : toute `OSError` d'une
    entree autre que son absence (`EACCES` apres un `chmod` entre `stat` et
    ouverture, `EIO`, `EMFILE`...) traverse et abandonne toute la relecture, meme
    si les autres souvenirs sont valides ; rien n'est rendu. Un fichier illisible
    peut donc priver Sophia de tous ses souvenirs : c'est voulu, une relecture
    partielle presentee comme complete ne l'est pas. Un `TypeError` (`memoire` de
    mauvais type) traverse aussi. Le descripteur du repertoire est ferme par
    `magasin._fermer`, qui ne leve pas : ni l'exception qui remonte ni le releve ne
    sont remplaces par l'echec d'un `close` (S1).
    """
    if type(maximum) is not int or not 0 <= maximum <= MAX_RENDUS:
        raise ValueError("maximum : entier de 0 a MAX_RENDUS attendu")
    jour = _jour(aujourd_hui)
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise SouvenirIllisible(CodeIllisible(repertoire.code), repertoire.cause)
    souvenirs: list[Souvenir] = []
    non_lus = 0
    retrait: _RefusMemoire | None = None
    try:
        noms = _noms(repertoire)
        if noms is not None:
            candidats, ecartes = _candidats(noms, jour)
            a_lire = candidats[: LECTURES_MAX if maximum else 0]
            for nom, date, session in a_lire:
                try:
                    souvenirs.append(
                        _relire_remplace(repertoire, nom, date, session, jour)
                    )
                except SouvenirIllisible as refus:
                    ecartes.append(Ecart(nom, refus.code))
                except FileNotFoundError:
                    ecartes.append(Ecart(nom, CodeIllisible.RETIRE))
            souvenirs.sort(key=lambda lu: _recence(lu, jour), reverse=True)
            non_lus = len(candidats) - len(a_lire) + len(souvenirs[maximum:])
            del souvenirs[maximum:]
            retrait = _memoire_retiree(memoire, repertoire)
    finally:
        _fermer(repertoire)
    if noms is None:
        raise SouvenirIllisible(CodeIllisible.TROP_ENTREES)
    if retrait is not None:
        raise SouvenirIllisible(CodeIllisible(retrait.code), retrait.cause)
    return Releve(tuple(souvenirs), tuple(ecartes), non_lus)


def _copies(repertoire: int, session: str) -> list[str] | None:
    """Les noms de souvenir de `session` dans `repertoire`, tries ; `None` au-dela
    de `MAX_ENTREES` entrees. Un nom hors grammaire n'en est jamais un."""
    noms = _noms(repertoire)
    if noms is None:
        return None
    return sorted(
        nom
        for nom in noms
        if (analyse := _analyser_nom(nom)) is not None and analyse[1] == session
    )


def sessions_avec_souvenir(memoire: Path) -> frozenset[str]:
    """Les sessions dont un nom de souvenir est dans `memoire`, a toute date, sans ouvrir
    aucun fichier ni prendre de verrou.

    Leve `SouvenirIllisible` : les codes du repertoire (`_ouvrir_memoire`) et
    `TROP_ENTREES`. Une `OSError` du listage traverse."""
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise SouvenirIllisible(CodeIllisible(repertoire.code), repertoire.cause)
    try:
        noms = _noms(repertoire)
    finally:
        _fermer(repertoire)
    if noms is None:
        raise SouvenirIllisible(CodeIllisible.TROP_ENTREES)
    return frozenset(
        analyse[1] for nom in noms if (analyse := _analyser_nom(nom)) is not None
    )


def souvenir_present(
    memoire: Path, session: str, *, aujourd_hui: Date | None = None
) -> bool | CodeIllisible:
    """Ce que la relecture ferait du souvenir de `session` dans `memoire` : `False`
    si aucune entree ne porte un nom de souvenir de `session` ; `True` si la
    relecture au jour `aujourd_hui` le rendrait (`relire_souvenirs`, hors
    `LECTURES_MAX` et `maximum`) ; sinon le `CodeIllisible` de l'ecart qu'elle en
    ferait. Un code est vrai en contexte booleen : un appelant qui ne teste que la
    verite refuse aussi un souvenir ecarte. Sans rien ecrire ni retirer, sans verrou.

    Sert a savoir avant tout appel au modele si la session est deja resumee (V0-3d), et
    a distinguer d'elle une session dont le souvenir est present mais ecarte : la
    relecture ne la rendrait pas, et ni `ecrire_souvenir` (`PRESENT`, par le nom)
    ni `remplacer_souvenir` (`ECARTE`) n'ecriraient de nouveau souvenir. Meme regle que la relecture, par les memes
    fonctions : `_candidats` sur les noms de la session (plusieurs noms : `DOUBLON`,
    aucun lu ; un nom date apres `aujourd_hui` : `FUTUR`, non lu), puis `_lire`
    (`LIEN`, `TYPE`, `MODE` sans rien ouvrir ; `REMPLACE`, `TAILLE`, `JSON`,
    `SCHEMA`, `COHERENCE`, `CANONIQUE`, `FUTUR` d'une affirmation). Entree retiree
    entre listage et lecture : `False`, comme si elle n'avait pas ete listee (la
    relecture l'ecarte en `RETIRE`). Le controle est sans verrou : une ecriture de
    la meme session juste apres reste refusee par `ecrire_souvenir` (`PRESENT`, ou
    `TROP_ENTREES` si la memoire est alors a `MAX_ENTREES`), sauf a une autre date
    sous la course que decrit `ecrire_souvenir`.

    `session` hors de la grammaire `journal.SESSION` (ou pas une `str`) :
    `ValueError`, sans rien ouvrir, sans recopier la valeur. `aujourd_hui` : comme
    `relire_souvenirs` (date locale du jour si `None`, `TypeError` si ce n'est pas
    une `datetime.date` exacte), sans rien ouvrir. Leve `SouvenirIllisible` :
    `MEMOIRE_ABSENTE`, `MEMOIRE`, `MEMOIRE_PANNE` (voir `_ouvrir_memoire` ; aussi
    pour une `OSError` du listage ou de la lecture autre que l'absence, `EACCES`,
    `EAGAIN` d'un bail compris, errno conserve, sans chainage), `TROP_ENTREES`
    (`MAX_ENTREES` entrees ou plus, meme borne que le refus d'`ecrire_souvenir`, y
    compris si la session est presente ; rien n'est lu). Un `TypeError` (`memoire`
    de mauvais type) traverse. Les descripteurs sont fermes par `magasin._fermer`,
    qui ne leve pas. Aucun contenu, nom ni date ne sort : seul le code.
    """
    etat = souvenir_de_session(memoire, session, aujourd_hui=aujourd_hui)
    if etat is None:
        return False
    return etat if type(etat) is CodeIllisible else True


def souvenir_de_session(
    memoire: Path, session: str, *, aujourd_hui: Date | None = None
) -> Souvenir | CodeIllisible | None:
    """`souvenir_present`, qui rend le souvenir lui-meme la ou celui-ci rend `True`, et
    `None` la ou il rend `False` : memes regles, memes exceptions."""
    if type(session) is not str or SESSION.fullmatch(session) is None:
        raise ValueError("session hors grammaire")
    jour = _jour(aujourd_hui)
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise SouvenirIllisible(CodeIllisible(repertoire.code), repertoire.cause)
    copies: list[str] | None = None
    etat: Souvenir | CodeIllisible | None = None
    panne: int | None = None
    erreur_lecture = False
    try:
        try:
            noms = _noms(repertoire)
            # A `MAX_ENTREES` entrees, `_noms` ne rend pas encore `None` mais
            # `ecrire_souvenir` refuserait : le refus se prend ici, avant le modele.
            # Le controle est propre a cette fonction (`_noms` et `_copies` servent
            # aussi l'oubli, qui accepte `MAX_ENTREES` exactement).
            if noms is not None and len(noms) < MAX_ENTREES:
                copies = [
                    nom
                    for nom in noms
                    if (analyse := _analyser_nom(nom)) is not None
                    and analyse[1] == session
                ]
                # Les noms des autres sessions ne changent rien a la regle de
                # `_candidats` pour celle-ci : `DOUBLON` et `FUTUR` se decident par
                # session (souvenirs.py, `_candidats`, lu).
                candidats, ecartes = _candidats(copies, jour)
                if ecartes:
                    etat = ecartes[0].code
                elif candidats:
                    nom, date, _ = candidats[0]
                    try:
                        etat = _relire_remplace(repertoire, nom, date, session, jour)
                    except SouvenirIllisible as refus:
                        etat = refus.code
                    except FileNotFoundError:
                        etat = None
        except OSError as erreur:
            erreur_lecture = True
            panne = erreur.errno
    finally:
        _fermer(repertoire)
    # Hors de tout `except` : l'`OSError` du listage ou de la lecture n'est pas
    # enchainee.
    if erreur_lecture:
        raise SouvenirIllisible(CodeIllisible.MEMOIRE_PANNE, panne)
    if copies is None:
        raise SouvenirIllisible(CodeIllisible.TROP_ENTREES)
    return etat


def refus_de_remplacement(
    ancien: Souvenir, date: str, dernier_tour: str, apports: AbstractSet[str]
) -> CodeEcriture | None:
    """Pourquoi un souvenir dont la conversation commence le jour `date`, dont le dernier
    apport date de `dernier_tour` et dont `apports` sont les horodatages de tous les
    apports (`HORODATAGE`) ne remplacerait pas `ancien` ; `None` s'il le remplacerait.

    `A_JOUR` : meme `dernier_tour`. `COUVRE_MOINS` : celui d'`ancien` n'est pas dans
    `apports` ET `dernier_tour` lui est anterieur. L'un sans l'autre ne refuse rien :
    l'horloge peut reculer pendant une conversation (l'ancien est alors encore dans
    `apports`), et la fin d'une transcription peut se perdre avant que la conversation
    continue (l'ancien n'y revient jamais) (registre `sophia-memoire-auto`, S2, S8).
    Residus : fin perdue PUIS horloge reculee, refus jusqu'a ce que l'heure depasse
    l'ancien `dernier_tour` ; horloge reculee dans la partie deja resumee, PUIS fin
    perdue ou retour en arriere annonce, un souvenir complet peut etre remplace par
    son propre debut ; apres une fin perdue, le souvenir remplace perd ce que
    seule cette fin disait ; deux `sophia-resumer` simultanes avec horloge reculee, le
    moins complet peut passer le dernier, la relance suivante repare ; deux apports a la meme milliseconde se confondent. `DATE_ANTERIEURE` :
    `ancien` commence apres `date`, et une affirmation precederait la date du fichier.
    Un `ancien` sans `dernier_tour` se remplace.
    Pur : `sophia-resumer` l'appelle avant de payer le modele, `remplacer_souvenir`
    sous le verrou."""
    if ancien.dernier_tour is not None:
        if dernier_tour == ancien.dernier_tour:
            return CodeEcriture.A_JOUR
        if ancien.dernier_tour not in apports and dernier_tour < ancien.dernier_tour:
            return CodeEcriture.COUVRE_MOINS
    if date < ancien.date:
        return CodeEcriture.DATE_ANTERIEURE
    return None


def remplacer_souvenir(
    memoire: Path,
    souvenir: Souvenir,
    *,
    apports: AbstractSet[str],
    aujourd_hui: Date | None = None,
) -> str:
    """Remplace dans `memoire` le souvenir de la session de `souvenir`, sous le meme
    nom ; rend ce nom (registre `sophia-memoire-auto`, contrat M-b, §2.3).

    L'appelant tient `verrouiller_memoire` autour de l'appel, et a relu la liste
    d'oubli sous ce verrou ; il est l'ecrivain unique de `NOM_TEMPORAIRE`. Dans
    l'ordre : l'ancien relu (`_lire`) et compare (`refus_de_remplacement`) ; le
    nouveau ecrit dans `NOM_TEMPORAIRE`, 0400, synchronise ; `rename` sur le nom de
    l'ancien ; repertoire synchronise. Jamais un second nom de souvenir : un arret
    entre les deux donnerait `DOUBLON`, et les deux seraient perdus. A tout instant
    le nom porte l'ancien ou le nouveau, entier.

    `apports` : les horodatages de tous les apports que `souvenir` couvre
    (`refus_de_remplacement`), sans defaut : l'oublier ferait tout refuser, ou tout
    admettre. La date reste celle de l'ancien si la nouvelle est posterieure (premier
    message retire de la conversation) : le nom ne change jamais.

    `souvenir` d'un autre type que `Souvenir`, ou sans `dernier_tour` :
    `SouvenirInvalide` ; `aujourd_hui` : comme `ecrire_souvenir`. Leve
    `EcritureRefusee`, l'ancien intact : `FUTUR`, les codes du repertoire et
    `TROP_ENTREES` (plus de `MAX_ENTREES`), comme `ecrire_souvenir` ; `ABSENT` (aucun
    souvenir de la session) ; `ECARTE` (la relecture ecarte l'ancien, `DOUBLON`
    compris) ; ceux de `refus_de_remplacement` ; `ECRITURE` (`OSError` du temporaire
    ou du `rename`, errno conserve). Un temporaire deja la, reste d'un arret, est
    retire d'abord ; celui de cet appel l'est au mieux si le `rename` n'a pas eu lieu.
    Puis, le nouveau en place et jamais retire : `SYNCHRONISATION` (`fsync` du
    repertoire en echec, errno conserve : une coupure rendrait l'ancien ou le
    nouveau), `MEMOIRE_RETIREE` et `CONTROLE_PANNE` (`ecrire_souvenir`). Une autre
    exception (`KeyboardInterrupt`, `OSError` du listage ou de la lecture) traverse.
    """
    if type(souvenir) is not Souvenir:
        raise SouvenirInvalide(CodeSouvenir.ENTREE, "$")
    if souvenir.dernier_tour is None:
        raise SouvenirInvalide(CodeSouvenir.CHAMPS, f"$.{CHAMP_DERNIER_TOUR}")
    reference = _jour(aujourd_hui)
    if _futur(souvenir, reference):
        raise EcritureRefusee(CodeEcriture.FUTUR)
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise EcritureRefusee(CodeEcriture(repertoire.code), repertoire.cause)
    try:
        ancien = _ancien(repertoire, souvenir.session, reference)
        refus: tuple[CodeEcriture, int | None] | None = None
        if type(ancien) is CodeEcriture:
            refus = ancien, None
        else:
            code = refus_de_remplacement(
                ancien, souvenir.date, souvenir.dernier_tour, apports
            )
            if code is not None:
                refus = code, None
        if refus is None:
            nouveau = replace(souvenir, date=ancien.date)
            nom = nom_souvenir(nouveau)
            refus = _substituer(repertoire, nom, canonique_souvenir(nouveau))
        if refus is None:
            refus = _refus_du_controle(memoire, repertoire)
    finally:
        _fermer(repertoire)
    if refus is not None:
        raise EcritureRefusee(*refus)
    return nom


def _ancien(repertoire: int, session: str, jour: str) -> Souvenir | CodeEcriture:
    """Le souvenir de `session` que la relecture au jour `jour` rendrait, sinon
    `TROP_ENTREES`, `ABSENT` ou `ECARTE`. Une `OSError` autre que l'absence traverse."""
    copies = _copies(repertoire, session)
    if copies is None:
        return CodeEcriture.TROP_ENTREES
    candidats, ecartes = _candidats(copies, jour)
    if ecartes:
        return CodeEcriture.ECARTE
    if not candidats:
        return CodeEcriture.ABSENT
    try:
        return _lire(repertoire, *candidats[0], jour)
    except SouvenirIllisible:
        return CodeEcriture.ECARTE
    except FileNotFoundError:
        return CodeEcriture.ABSENT


def _substituer(
    repertoire: int, nom: str, octets: bytes
) -> tuple[CodeEcriture, int | None] | None:
    """Met `octets` sous `nom` par `rename` de `NOM_TEMPORAIRE` ; le refus d'une
    `OSError`, `ECRITURE` avant le `rename`, `SYNCHRONISATION` apres."""
    renomme = False
    cree = False
    try:
        _retirer_temporaire(repertoire)
        temporaire = os.open(
            NOM_TEMPORAIRE,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            MODE_SOUVENIR,
            dir_fd=repertoire,
        )
        cree = True
        try:
            ecrire_tout(temporaire, octets)
            os.fchmod(temporaire, MODE_SOUVENIR)
            os.fsync(temporaire)
        finally:
            _fermer(temporaire)
        os.rename(NOM_TEMPORAIRE, nom, src_dir_fd=repertoire, dst_dir_fd=repertoire)
        renomme = True
        os.fsync(repertoire)
    except OSError as erreur:
        code = CodeEcriture.SYNCHRONISATION if renomme else CodeEcriture.ECRITURE
        return code, erreur.errno
    finally:
        # Interruption comprise. Apres un `rename` fait mais non constate, le nom
        # temporaire n'existe plus : rien n'est retire.
        if cree and not renomme:
            try:
                _retirer_temporaire(repertoire)
            except OSError:
                pass
    return None


def _retirer_temporaire(repertoire: int) -> None:
    try:
        os.unlink(NOM_TEMPORAIRE, dir_fd=repertoire)
    except FileNotFoundError:
        pass


def _retirable(etat: os.stat_result) -> bool:
    """Un fichier regulier ou un lien symbolique : ce que l'oubli retire. Un
    repertoire, un FIFO, une socket ou un peripherique ne l'est jamais."""
    return stat.S_ISREG(etat.st_mode) or stat.S_ISLNK(etat.st_mode)


def _noter_lien(
    groupes: dict[tuple[int, int], list[int]], etat: os.stat_result, indice: int
) -> None:
    """Compte une copie reguliere dans son groupe `(st_dev, st_ino)` : `[liens au
    premier `stat`, copies du groupe, indice de la premiere copie]`."""
    groupe = groupes.setdefault((etat.st_dev, etat.st_ino), [etat.st_nlink, 0, indice])
    groupe[1] += 1


def _exterieurs(
    groupes: dict[tuple[int, int], list[int]], noms: Sequence[str]
) -> tuple[str, ...]:
    """Un nom par fichier dont les liens depassent ses copies de la session : un
    autre lien dur n'est signale que s'il n'est pas une copie retiree ici meme."""
    return tuple(
        noms[groupe[2]] for groupe in groupes.values() if groupe[0] > groupe[1]
    )


class _Presentes(NamedTuple):
    """Les copies retirables, et le nom (un par fichier) de celles qui ont un autre
    lien dur, tel qu'il se voit avant la ligne."""

    noms: list[str]
    autres_liens: tuple[str, ...]


def _presentes(repertoire: int, session: str) -> _Presentes | CodeOubli:
    """Les copies de `session` presentes et retirables, ou ce qui precede toute ligne
    de journal autrement : `TROP_ENTREES`, `ABSENT` (aucune copie, ou toutes disparues
    entre listage et `stat` ; l'oubli est alors anticipe), `TYPE` (une copie n'est pas retirable), `MODE` (le
    repertoire n'est pas inscriptible par l'euid : bits du mode, montage en lecture
    seule, attribut immuable ; aucun `unlink` ne peut aboutir. Sans `x`, le `stat`
    echoue d'abord : `EACCES`, donc `memoire_panne`).
    Une `OSError` du listage ou d'un `stat` traverse."""
    copies = _copies(repertoire, session)
    if copies is None:
        return CodeOubli.TROP_ENTREES
    presentes = []
    groupes: dict[tuple[int, int], list[int]] = {}
    for nom in copies:
        try:
            etat = os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if not _retirable(etat):
            return CodeOubli.TYPE
        if stat.S_ISREG(etat.st_mode):
            _noter_lien(groupes, etat, len(presentes))
        presentes.append(nom)
    if not presentes:
        return CodeOubli.ABSENT
    if not os.access(".", os.W_OK, dir_fd=repertoire, effective_ids=True):
        return CodeOubli.MODE
    return _Presentes(presentes, _exterieurs(groupes, presentes))


def _retirer(
    repertoire: int, noms: list[str]
) -> tuple[Oubli, tuple[CodeOubli, int | None] | None]:
    """Retire chaque nom de `noms` de `repertoire`, sans suivre de lien ; rend ce
    qui est retire et le premier refus (`NON_RETIRE`), `None` sans refus.

    Chaque nom est relu (`stat` sans suivre) juste avant son `unlink` : devenu non
    retirable, il n'est pas retire (`NON_RETIRE`, sans errno). Un nom disparu entre
    les deux n'est ni retire par nous ni un refus. Un fichier n'est dit « a autre lien
    dur » que si ses liens (`st_nlink` au premier `stat`) depassent le nombre de copies retirees de ce meme `(st_dev, st_ino)` ; le
    nom rendu est la premiere copie du groupe. Un echec ne fait pas sauter les
    noms suivants : chacun est essaye. Aucune `OSError` ne traverse."""
    retires = []
    groupes: dict[tuple[int, int], list[int]] = {}
    refus: tuple[CodeOubli, int | None] | None = None
    for nom in noms:
        try:
            etat = os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
            if not _retirable(etat):
                refus = refus or (CodeOubli.NON_RETIRE, None)
                continue
            os.unlink(nom, dir_fd=repertoire)
        except FileNotFoundError:
            continue
        except OSError as erreur:
            refus = refus or (CodeOubli.NON_RETIRE, erreur.errno)
            continue
        retires.append(nom)
        if stat.S_ISREG(etat.st_mode):
            _noter_lien(groupes, etat, len(retires) - 1)
    return Oubli(tuple(retires), _exterieurs(groupes, retires)), refus


def _constater(
    memoire: Path, repertoire: int, session: str
) -> tuple[CodeOubli, int | None] | None:
    """Apres les retraits : le repertoire synchronise, aucune copie de `session`
    relistee, et `memoire` designe toujours le repertoire ouvert ; sinon le premier
    refus (`SYNCHRONISATION`, `MEMOIRE_PANNE`, `TROP_ENTREES`, `REAPPARU`,
    `MEMOIRE_RETIREE`). Aucune `OSError` ne traverse."""
    try:
        os.fsync(repertoire)
    except OSError as erreur:
        return CodeOubli.SYNCHRONISATION, erreur.errno
    try:
        restantes = _copies(repertoire, session)
    except OSError as erreur:
        return CodeOubli.MEMOIRE_PANNE, erreur.errno
    if restantes is None:
        return CodeOubli.TROP_ENTREES, None
    if restantes:
        return CodeOubli.REAPPARU, None
    retrait = _memoire_retiree(memoire, repertoire)
    if retrait is not None:
        return CodeOubli(retrait.code), retrait.cause
    return None


def oublier_souvenir(
    memoire: Path,
    session: str,
    *,
    journaliser: Callable[[], None],
    prevenir: Callable[[tuple[str, ...]], None] | None = None,
    anticipable: Callable[[str], bool] | None = None,
) -> Oubli:
    """Retire de `memoire` toute copie du souvenir de `session`, apres `journaliser`.

    Ce qui est promis : le souvenir n'est plus relu ni rendu depuis `memoire`
    (decision O6 de la personne, registre `sophia-v0-3`, V0-3f2). Rien n'est
    efface : les blocs du disque, les instantanes du systeme de fichiers, la
    transcription source et un autre lien dur gardent le contenu (`Oubli.autres_liens`).

    `session` hors de la grammaire `journal.SESSION` (ou pas une `str`) :
    `ValueError`, sans rien ouvrir, sans recopier la valeur. Les copies sont les
    entrees dont le nom est dans `NOM_SOUVENIR` et porte `session`, a toute date :
    toutes sont retirees (un `DOUBLON` compris) ; un nom hors grammaire n'est jamais
    touche. Avant toute ligne, `OubliRefuse` avec `oubli` `None` : codes du
    repertoire (`_ouvrir_memoire`, errno conserve pour la panne, `MEMOIRE_PANNE`
    aussi pour une `OSError` du listage ou d'un `stat`), `TROP_ENTREES`, `ABSENT`
    (aucune copie, et `anticipable(session)` faux), `TYPE` (une copie est un
    repertoire, un FIFO, une socket... : rien n'est retire, pas meme les autres),
    `MODE` (le repertoire n'est pas inscriptible par l'euid : bits du mode, montage
    en lecture seule, attribut immuable ; sans `x`, `MEMOIRE_PANNE` `EACCES`).

    Oubli anticipe (registre `sophia-v0-3`, decisions Q-H et Q1 du 2026-11-17) :
    aucune copie, la ligne s'ecrit quand meme, pour qu'un resume a venir de la
    session la trouve au journal et ne la recree pas. `anticipable` decide, sur la
    session seule, si elle peut etre oubliee sans copie (`None` : toute session de
    la grammaire) ; il est appele apres le listage, une fois, et ce qu'il leve
    traverse avant la ligne. Puis `journaliser()` (sans `prevenir`), le repertoire
    synchronise, relu et compare comme apres des retraits ; rend `Oubli((), ())`, ou
    `OubliRefuse` avec cet `oubli` vide (`REAPPARU` : une copie est apparue
    pendant ; et les autres codes d'apres les retraits).

    Puis, si des copies ont un autre lien dur (tel qu'il se voit avant la ligne),
    `prevenir(noms)` une fois, avant `journaliser` : l'alerte survit a une
    interruption apres la ligne (SIGTERM, SIGHUP...). Un lien pose entre ce `stat` et
    le retrait n'y est pas ; `Oubli.autres_liens` le dit, si la fin est atteinte,
    sauf un lien pose dans l'instant entre la relecture et le `unlink` de la copie
    (residu, portee du seul compte sophia ou root).
    Toute exception de `prevenir` traverse, avant la ligne : rien n'est retire.

    Puis `journaliser()`, une fois : il doit rendre une fois la ligne ecrite ; toute
    exception qu'il leve traverse telle quelle, et rien n'est retire (echec ferme :
    jamais de retrait sans trace). Puis chaque copie, relue par `stat` sans suivre
    de lien, est retiree par `unlink` relatif au repertoire ouvert, quels que soient
    son mode et son proprietaire : un lien symbolique est retire, pas sa cible. Puis
    le repertoire est synchronise (`fsync`), relu, et `memoire` comparee au
    repertoire ouvert (`_memoire_retiree`). Apres la ligne, un refus est un
    `OubliRefuse` dont `oubli` porte ce qui est retire : `NON_RETIRE` (une copie
    non retiree : `unlink` en echec, errno conserve, ou devenue non retirable),
    `SYNCHRONISATION`, `MEMOIRE_PANNE` (relisting), `TROP_ENTREES`, `REAPPARU` (une
    copie de `session` relistee apres les retraits), `MEMOIRE_RETIREE`. Relancer
    ecrit une seconde ligne d'oubli et retire ce qui reste (oubli anticipe s'il ne
    reste rien : une ligne de plus, `Oubli((), ())`) ; il n'aboutit que si la cause etait passagere : un `NON_RETIRE` par
    `EPERM` (attribut `a` du repertoire, `i`/`a` de la copie, politique LSM) revient
    a chaque essai, avec une ligne de plus.

    Pas de verrou pris ici : l'appelant tient `verrouiller_memoire` autour de l'appel
    (`sophia-oublier` le fait). Sans lui, un souvenir ecrit pendant l'oubli peut
    etre retire ou rester (`REAPPARU` s'il est vu au relisting), et un resume qui a
    lu le journal avant la ligne peut publier apres elle le souvenir que l'oubli n'a
    pas trouve. Ordre : la memoire, puis le journal (`journaliser`). Une autre exception (`KeyboardInterrupt`,
    `TypeError` si `memoire` est de mauvais type) traverse ; apres la ligne, une
    partie des copies peut alors etre retiree. Le descripteur est ferme par
    `magasin._fermer`, qui ne leve pas.
    """
    if type(session) is not str or SESSION.fullmatch(session) is None:
        raise ValueError("session hors grammaire")
    repertoire = _ouvrir_memoire(memoire)
    if type(repertoire) is _RefusMemoire:
        raise OubliRefuse(CodeOubli(repertoire.code), repertoire.cause)
    refus: OubliRefuse | None = None
    try:
        try:
            presentes = _presentes(repertoire, session)
        except OSError as erreur:
            refus = OubliRefuse(CodeOubli.MEMOIRE_PANNE, erreur.errno)
        else:
            if presentes is CodeOubli.ABSENT and (
                anticipable is None or anticipable(session)
            ):
                presentes = _Presentes([], ())
            elif type(presentes) is CodeOubli:
                refus = OubliRefuse(presentes)
        if refus is None:
            if prevenir is not None and presentes.autres_liens:
                prevenir(presentes.autres_liens)
            journaliser()
            oubli, echec = _retirer(repertoire, presentes.noms)
            # Constate meme apres `NON_RETIRE` : les retraits faits sont synchronises.
            constat = _constater(memoire, repertoire, session)
            echec = echec or constat
            if echec is not None:
                refus = OubliRefuse(*echec, oubli=oubli)
    finally:
        _fermer(repertoire)
    if refus is not None:
        raise refus
    return oubli


def _citer(texte: str) -> str:
    """`texte` en litteral de chaine JSON, non-ASCII garde tel quel (rendu, H1),
    sauf U+FE68, U+FF02 et U+FF3C, echappes en `\\uXXXX` : une NFKC en aval les
    changerait en `"` ou `\\` et romprait le litteral. Le litteral reste un JSON
    valide, `raw_decode` rend le texte exact. Aucune normalisation mesuree sur
    Claude Code 2.1.325 : parade defensive (p2/parade_nfkc.py)."""
    citation = json.dumps(texte, ensure_ascii=False)
    for car in ("\ufe68", "\uff02", "\uff3c"):
        citation = citation.replace(car, f"\\u{ord(car):04x}")
    return citation


def rendre_souvenir(souvenir: Souvenir) -> str:
    """Le texte de `souvenir` pour Sophia, une ligne par element, chacune finie par
    un saut de ligne. `SouvenirInvalide` `ENTREE` si `souvenir` n'est pas un
    `Souvenir`.

    Chaque ligne commence par un libelle fixe : l'en-tete (recit ecrit par un agent,
    non verifie), `Recit : <texte>`, `Position de Sophia : <texte>` pour chaque
    position, et pour chaque affirmation un cadre a la troisieme personne, date :
    `le AAAA-MM-JJ, l'utilisateur a affirme que <texte> (non verifie)` (regle R3,
    decision Q6). Chaque `<texte>` est le litteral de chaine JSON du texte
    (`json.dumps`, `ensure_ascii=False`) : entre guillemets droits, guillemet
    droit et barre oblique inverse echappes, le reste tel quel. Pas d'echappement
    ASCII ici : le canal `SessionStart` echappe deja l'objet entier
    (`crochet_claude_code.injection`, `ensure_ascii=True`) ; echapper deux fois ferait
    lire au modele la sequence d'echappement au lieu du caractere. Un texte ne peut donc ni
    fermer sa citation ni ecrire, hors guillemets, un libelle du cadre ou un faux
    en-tete (passe hostile 1 V0-3b, H1, repros a1/a5) ; rien de plus n'est refuse a
    la validation. Seul le cadre est a la troisieme personne : la personne
    grammaticale du texte n'est pas controlee (`a affirme que "je ..."` passe) ;
    l'obtenir a la troisieme personne revient au resumeur. Aucun texte d'un souvenir
    valide ne porte de saut de ligne (`texte_admis` refuse les categories `C`, `Zl`
    et `Zp`), et le litteral n'en porte pas davantage : un souvenir ne fabrique pas
    de ligne. Sa longueur echappee tient en `RENDU_MAX` (regle de `Souvenir`) ; le
    budget de plusieurs souvenirs est a l'appelant.
    """
    if type(souvenir) is not Souvenir:
        raise SouvenirInvalide(CodeSouvenir.ENTREE, "$")
    return _rendu(souvenir)


def _rendu(souvenir: Souvenir) -> str:
    """Le corps de `rendre_souvenir`, sans controle de type : `_verifier` l'appelle
    pendant la construction, sous-classe comprise."""
    en_tete = (
        f"Souvenir {souvenir.session}, conversation du {souvenir.date}"
        " (resume ecrit par un agent, non verifie) :"
    )
    lignes = [
        en_tete,
        f"Recit : {_citer(souvenir.resume)}",
        *(f"Position de Sophia : {_citer(p)}" for p in souvenir.positions_sophia),
        *(
            f"le {a.date}, l'utilisateur a affirme que {_citer(a.texte)} (non verifie)"
            for a in souvenir.affirmations_utilisateur
        ),
    ]
    return "".join(f"{ligne}\n" for ligne in lignes)
