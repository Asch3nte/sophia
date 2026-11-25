"""Adaptateur Claude Code du resumeur : une transcription lue devient un souvenir.

`resumer` prend une transcription deja lue (`transcription_claude_code`), lance une
fois le resumeur en `-p` et rend le `souvenirs.Souvenir` qu'il en tire, valide, ou
leve `ResumeRefuse`. Il n'ecrit pas le souvenir : l'appelant le publie
(`souvenirs.ecrire_souvenir`, commande de V0-3d2). Ce module n'ecrit rien sur
disque : l'entree du moteur est un fichier anonyme en memoire (`memfd_create`).

Memoire par resumes (`docs/DOMAINE.md`) : le schema du moteur ne porte que le
recit, les positions de Sophia et les affirmations de l'utilisateur, chacune
rattachee a l'index d'un tour. La session et les dates ne viennent jamais du
modele : la session est celle de la transcription source (jamais le `session_id`
de l'enveloppe, qui est celui de la session du resumeur), la date du souvenir est
le jour a Bruxelles du premier tour, celle d'une affirmation le jour a Bruxelles
de son tour.

Garde d'outils dans les drapeaux du lancement, pas dans le prompt (Q-A, decision
de la personne apres la mesure M1 du 2026-11-16, registre `sophia-v0-3`) :
`--tools StructuredOutput` restreint la liste des outils a la sortie structuree,
`--strict-mcp-config` sans configuration MCP n'en charge aucun, et le repertoire
courant est un repertoire dedie et vide. M1 (moteur 2.1.322) : `init.tools` vaut
`[StructuredOutput]` sous ce drapeau, et `Read` est appele sans lui. La version
du moteur est relue avant chaque lancement (`lanceur.verifier_version_moteur`) :
la garde n'est mesuree que sur cette version.

Ces drapeaux ne gardent pas tout le canal du prompt. Mesure VM V0-3d1 P1 (moteur
2.1.322, registre `sophia-v0-3`) : une mention `@chemin` dans le stdin du `-p`,
meme dans un texte cite, fait lire le fichier par le moteur sans aucun outil, et
`--tools` comme `--disallowedTools Read` le laissent faire ; d'ou
`ENVIRONNEMENT_RESUMEUR` et l'echappement de `@` dans `_citer`. Mesure Q1 : le
moteur charge les `CLAUDE.md` des repertoires ancetres du repertoire courant ;
d'ou `_exiger_ancetres`.

Rien de la conversation ni du moteur n'entre dans un message : `ResumeRefuse` ne
porte qu'un code ferme, le code de la couche qui refuse et, pour la forme de la
sortie et le souvenir, un chemin du vocabulaire du schema (`$.positions_sophia[2]`).
Chaque refus est leve hors de tout `except`, sans cause enchainee. Les textes de
la conversation, l'entree du moteur, sa sortie et le jeton vivent en variables
locales des cadres appeles par `resumer` : sur toute exception, ces cadres sont
effaces (`lecteur_claude_code._effacer_cadres`) avant qu'elle remonte ; le cadre
de `resumer` lui-meme ne tient que ses arguments.
"""

import enum
import fcntl
import json
import os
import signal
import stat
import unicodedata
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sophia.agents import NOM_RESUMEUR, DefinitionInvalide, charger_agents
from sophia.jeton import (
    VARIABLE_JETON,
    CodeJeton,
    Identite,
    JetonRefuse,
    identite_repertoire,
    lire_jeton,
)
from sophia.lanceur import (
    DetailEncodage,
    EncodageRefuse,
    LancementRefuse,
    _encodable,
    _exiger_transmis_utf8,
    construire_commande,
    construire_environnement,
    lire_version_moteur,
    verifier_version_moteur,
)
from sophia.lecteur_claude_code import (
    CodeLecture,
    LectureRefusee,
    _effacer_cadres,
    _lancer,
)
from sophia.magasin import _fermer
from sophia.repertoires import ecrire_tout, ouvrir_repertoire
from sophia.sortie_claude_code import (
    ENVELOPPE_MAX,
    CodeEnveloppe,
    EnveloppeRejetee,
    lire_enveloppe,
)
from sophia.sortie_lecteur import CodeRejet, SortieRejetee, decoder_strict
from sophia.souvenirs import (
    RESUMEUR_AFFIRMATION_MAX,
    RESUMEUR_AFFIRMATIONS_MAX,
    RESUMEUR_POSITION_MAX,
    RESUMEUR_POSITIONS_MAX,
    RESUMEUR_RESUME_MAX,
    CodeSouvenir,
    Souvenir,
    SouvenirInvalide,
    valider_souvenir,
)
from sophia.transcription_claude_code import (
    ROLE_SOPHIA,
    ROLE_UTILISATEUR,
    Tour,
    Transcription,
)

# Longueur, en caracteres, de l'entree reellement envoyee au moteur
# (`entree_resumeur` : delimiteurs, numeros, libelles et textes cites compris ;
# decision de la personne du 2026-11-17, cout mesure en M2 : ~3 USD/Mo au modele
# par defaut). La citation peut multiplier un texte par six (`\x01` -> `\u0001`,
# passe hostile 1 V0-3d1, H1) : borner les textes bruts ne bornait pas l'envoi.
# Au-dela, la transcription est refusee entiere (`TEXTE`), jamais tronquee. Ne
# borne pas le cout en jetons (emoji, CJK : plus de jetons par caractere), que rien
# ne mesure avant l'appel.
ENTREE_MAX = 100_000
# Mur, depuis `Popen`, `--version` non compris (proposition de l'expert, S) : les
# appels mesures en M4 ont dure 15 s au plus, 300 s n'a pas ete sollicite.
DELAI_RESUMEUR_S = 300
# 2 tours mesures (M1, M4) ; 3 est la valeur de la mesure M1.
MAX_TOURS_RESUMEUR = 3
# Decision de la personne du 2026-11-17, sur piece (M4).
MODELE_RESUMEUR = "claude-haiku-5-5"
# La seule valeur de `--tools` : la sortie structuree (M1).
OUTILS_RESUMEUR = "StructuredOutput"
# Posees dans l'environnement de `--version` et du `-p`, par-dessus la liste
# blanche (`lanceur.construire_environnement`).
# - `CLAUDE_CODE_DISABLE_FILE_MENTIONS` : mesure VM V0-3d1 P1 (moteur 2.1.322) :
#   avec elle, une mention `@chemin` du stdin n'est plus lue (marqueur absent des
#   quatre formes essayees) ; sans elle, elle l'est.
# - `CLAUDE_CODE_DISABLE_CLAUDE_MDS` : mesure VM V0-3d1 (mesure A, moteur 2.1.322),
#   efficace sur les `CLAUDE.md` des ancetres. Sur `config_dir/CLAUDE.md` et
#   `/etc/claude-code/CLAUDE.md` : lu dans le binaire, non mesure. Ceinture : la
#   garde reste `_exiger_ancetres`.
# - `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS` : lu dans le binaire 2.1.322, NON mesure
#   (passe hostile 2 V0-3d1, H2-1). Sans elle, le contexte systeme recoit l'etat du
#   depot git trouve en remontant depuis le repertoire courant (branche, commits
#   recents, nom d'utilisateur git) ; lue, elle prime sur le reglage. Ceinture :
#   `.git` figure dans `NOMS_INTERDITS_ANCETRES`.
# - `CLAUDE_CODE_DISABLE_WORKFLOWS` : lu dans le binaire 2.1.322, NON mesure (P3).
#   Le mot `ultracode` du prompt declencherait un attachement
#   `workflow_keyword_request` ; ceinture, `_citer` ne l'arrete pas.
ENVIRONNEMENT_RESUMEUR = {
    "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1",
    "CLAUDE_CODE_DISABLE_WORKFLOWS": "1",
}
# Ce qu'aucun repertoire, du repertoire courant a `/`, ne doit porter. Mesure VM
# V0-3d1 Q1 : un `CLAUDE.md` du parent est charge. `CLAUDE.local.md` et `.claude/`
# (`.claude/CLAUDE.md`, `.claude/rules`) : lus dans le binaire 2.1.322, non mesures.
# `.git` (repertoire, fichier `gitdir:` ou lien) : le moteur en tire l'etat du depot
# pour son contexte (H2-1, lu, non mesure).
NOMS_INTERDITS_ANCETRES = ("CLAUDE.md", "CLAUDE.local.md", ".claude", ".git")
# Jour d'un tour : base de fuseaux du systeme, sans le paquet `tzdata` (M3 : la VM
# n'a que la base systeme, et `ZoneInfo` y trouve Europe/Brussels).
FUSEAU = "Europe/Brussels"
DEBUT_CONVERSATION = "<<<CONVERSATION>>>"
FIN_CONVERSATION = "<<<FIN DE LA CONVERSATION>>>"
# Le libelle de chaque role dans l'entree, tel que le prompt le nomme.
LIBELLE_ROLE = {ROLE_UTILISATEUR: "utilisateur", ROLE_SOPHIA: "sophia"}
# Nom du fichier anonyme, visible seulement dans `/proc/<pid>/fd`.
NOM_ENTREE = "sophia-resumeur"
# Le schema du moteur : ces cles, a la racine et dans chaque element.
CHAMPS_SORTIE = frozenset({"resume", "positions_sophia", "affirmations_utilisateur"})
CHAMPS_ELEMENT = frozenset({"texte", "tour"})
# Caracteres que `json.dumps(ensure_ascii=False)` laisse tels quels et qui coupent
# ou imitent une ligne (`\x85`, U+2028, U+2029) : echappes dans l'entree.
_CATEGORIES_ECHAPPEES = frozenset({"Cc", "Zl", "Zp"})
# `@` ouvre une mention de fichier (mesure P1). Le moteur n'extrait de mention que
# d'un texte qui contient le caractere `@` lui-meme (binaire 2.1.322 de cette
# machine, lu : `mGn` commence par `if(!e.includes("@"))return r`) : `\u0040`
# n'en est pas une. Le moteur ne redecode pas l'echappement avant l'extraction :
# mesure VM V0-3d1 (B).
_CARACTERES_ECHAPPES = frozenset({"@"})
# Le `fcntl` de python-build-standalone (Python de la VM, 3.14.10) n'expose ni
# `F_SEAL_*` ni `F_ADD_SEALS` (mesure VM du 2026-11-18), ni `F_GET_SEALS` (non
# utilise ici) : repli sur les
# valeurs de <linux/fcntl.h> (ABI noyau). Quand `fcntl` les expose, ce sont les siennes.
_F_ADD_SEALS = getattr(fcntl, "F_ADD_SEALS", 1033)
_SCELLES = (
    getattr(fcntl, "F_SEAL_SEAL", 1)
    | getattr(fcntl, "F_SEAL_SHRINK", 2)
    | getattr(fcntl, "F_SEAL_GROW", 4)
    | getattr(fcntl, "F_SEAL_WRITE", 8)
)


class CodeResume(enum.Enum):
    """Pourquoi un resume est refuse : ensemble ferme, dans l'ordre des controles."""

    # `transcription` n'est pas une `Transcription` de `Tour` aux roles connus et
    # horodatages avec fuseau, un horodatage hors de la plage des dates une fois
    # ramene a `fuseau` (an 9999 ou an 1), ou un texte ne s'encode pas en UTF-8.
    ENTREE = "entree"
    # Aucun tour, ou aucun tour de l'utilisateur : rien a resumer, aucun appel.
    VIDE = "vide"
    # Entree citee (`entree_resumeur`) au-dela de `ENTREE_MAX` caracteres.
    TEXTE = "texte"
    # Fuseau introuvable ou invalide : jamais de repli sur UTC ni l'heure locale.
    FUSEAU = "fuseau"
    # Repertoire courant absent, lien, pas un repertoire, illisible ou non vide.
    REPERTOIRE = "repertoire"
    # Un repertoire du chemin du repertoire courant (lui compris, jusqu'a `/`) porte
    # un nom de `NOMS_INTERDITS_ANCETRES`, n'appartient ni a root ni a l'euid, est
    # inscriptible par le groupe ou les autres (`/tmp` compris, collant ou non), ou
    # ne se verifie pas.
    ANCETRES = "ancetres"
    # Definition ou prompt du resumeur illisible (`agents.charger_agents`).
    PROMPT = "prompt"
    # Fichier anonyme de l'entree non cree, non ecrit ou non scelle.
    ENTREE_MOTEUR = "entree_moteur"
    # Moteur introuvable dans le PATH, ou non lance (`_lancer`).
    MOTEUR_NON_LANCE = "moteur_non_lance"
    # Ce qui serait transmis au moteur ne s'encode pas en UTF-8 strict
    # (`lanceur._exiger_transmis_utf8` : `repertoire` tel que passe, environnement,
    # locale transmise, arguments du `-p` ; `_exiger_reel_encodable` : le chemin reel
    # de `repertoire`, que le moteur voit) ; avant `--version`, aucun moteur lance,
    # et une seconde fois juste avant le `-p`. `detail` : ce qui ne s'encode pas
    # (`lanceur.DetailEncodage` ; le chemin reel : `REPERTOIRE`).
    ENCODAGE = "encodage"
    # Config dir illisible a la prise de son identite.
    CONFIG = "config"
    # `detail` : le `CodeJeton`.
    JETON = "jeton"
    # Verification de la version du moteur refusee (`LancementRefuse` : moteur non
    # lance, delai, sortie, code non nul) ou version autre que l'attendue ; `detail`
    # reste `None` : `LancementRefuse` ne porte qu'un texte, jamais rendu.
    VERSION = "version"
    # L'appelant ignore SIGCHLD, controle avant la verification de version.
    SIGCHLD_IGNORE = "sigchld_ignore"
    MOTEUR_ARRETE = "moteur_arrete"
    ECHEANCE = "echeance"
    SORTIE_DEPASSEE = "sortie_depassee"
    # `detail` : le `CodeEnveloppe`.
    ENVELOPPE = "enveloppe"
    # Enveloppe de succes, code de sortie non nul.
    MOTEUR_CODE = "moteur_code"
    # `structured_output` refuse par `decoder_strict` ; `detail` : le `CodeRejet`.
    SORTIE = "sortie"
    # Hors du schema du moteur : cles, types de liste ou d'element, nombre
    # d'elements, `tour` qui n'est pas un entier.
    FORME = "forme"
    # `tour` hors des index de la transcription, ou d'un tour de l'autre role.
    TOUR = "tour"
    # `_longueur` (bornes `RESUMEUR_*`, `VALEUR` avec chemin) ou
    # `souvenirs.valider_souvenir` refuse ; `detail` : le `CodeSouvenir`.
    SOUVENIR = "souvenir"


# Les refus de `_lancer` (`lecteur_claude_code`), un a un. Un code que `_lancer`
# gagnerait et qui manque ici leve `KeyError` : jamais de repli sur un autre code.
_CODE_PAR_LECTURE = {
    CodeLecture.MOTEUR_NON_LANCE: CodeResume.MOTEUR_NON_LANCE,
    CodeLecture.SIGCHLD_IGNORE: CodeResume.SIGCHLD_IGNORE,
    CodeLecture.MOTEUR_ARRETE: CodeResume.MOTEUR_ARRETE,
    CodeLecture.ECHEANCE: CodeResume.ECHEANCE,
    CodeLecture.STDOUT_DEPASSE: CodeResume.SORTIE_DEPASSEE,
}


class ResumeRefuse(Exception):
    """Le resume est refuse. `args == (code,)`, `str()` rend la valeur de `code`.

    `detail` : le code ferme de la couche qui refuse (`CodeJeton`, `CodeEnveloppe`,
    `CodeRejet`, `CodeSouvenir`), ce qui ne s'encode pas pour `ENCODAGE`
    (`DetailEncodage`, pose, sauf pour un refus de frontiere qui n'est pas un refus
    d'encodage : `None`, inatteignable aujourd'hui), ou `None`. `chemin` : pour `FORME`, `TOUR`,
    `SORTIE` et `SOUVENIR`, un chemin du vocabulaire du schema, jamais un contenu ;
    `None` sinon. Aucune exception n'est enchainee."""

    def __init__(
        self,
        code: CodeResume,
        detail: (
            CodeJeton | CodeEnveloppe | CodeRejet | CodeSouvenir | DetailEncodage | None
        ) = None,
        chemin: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.chemin = chemin

    def __str__(self) -> str:
        return self.code.value


def schema_json_resumeur(tours: int) -> str:
    """Le schema JSON passe a `--json-schema` pour une transcription de `tours`
    tours (au moins un, sinon `ValueError`). Deterministe : cles triees, separateurs
    compacts.

    Bornes tirees de `souvenirs` (aucune recopiee) ; `tour` borne aux index de la
    transcription. Ni session ni date : notre code les pose. Ce schema n'est pas une
    garde : `resumer` refait chaque controle sur la sortie, et `valider_souvenir`
    ceux que JSON Schema n'exprime pas (categories Unicode, blancs seuls)."""
    if type(tours) is not int or tours < 1:
        raise ValueError("tours : entier positif attendu")

    def element(maximum: int) -> dict[str, object]:
        return {
            "type": "object",
            "properties": {
                "texte": {"type": "string", "minLength": 1, "maxLength": maximum},
                "tour": {"type": "integer", "minimum": 0, "maximum": tours - 1},
            },
            "required": sorted(CHAMPS_ELEMENT),
            "additionalProperties": False,
        }

    schema = {
        "type": "object",
        "properties": {
            "resume": {
                "type": "string",
                "minLength": 1,
                "maxLength": RESUMEUR_RESUME_MAX,
            },
            "positions_sophia": {
                "type": "array",
                "items": element(RESUMEUR_POSITION_MAX),
                "maxItems": RESUMEUR_POSITIONS_MAX,
            },
            "affirmations_utilisateur": {
                "type": "array",
                "items": element(RESUMEUR_AFFIRMATION_MAX),
                "maxItems": RESUMEUR_AFFIRMATIONS_MAX,
            },
        },
        "required": sorted(CHAMPS_SORTIE),
        "additionalProperties": False,
    }
    return json.dumps(schema, sort_keys=True, separators=(",", ":"))


def argv_resumeur(moteur: str, prompt: str, tours: int) -> tuple[str, ...]:
    """Les arguments du `-p`, et eux seuls. Le prompt suit `--` : aucune de ses
    lignes n'est lue comme une option."""
    return (
        moteur,
        "-p",
        "--output-format",
        "json",
        "--no-session-persistence",
        "--json-schema",
        schema_json_resumeur(tours),
        "--model",
        MODELE_RESUMEUR,
        "--max-turns",
        str(MAX_TOURS_RESUMEUR),
        "--tools",
        OUTILS_RESUMEUR,
        "--strict-mcp-config",
        "--",
        prompt,
    )


def _citer(texte: str) -> str:
    """`texte` en litteral de chaine JSON sur une seule ligne : guillemets, obliques
    et controles echappes par `json.dumps`, plus `_CATEGORIES_ECHAPPEES` et
    `_CARACTERES_ECHAPPES` en `\\uXXXX`. Aucun tour ne peut donc ecrire une ligne a
    lui, ni un faux tour, ni un faux delimiteur, ni une mention `@` ; le litteral
    se decode toujours en `texte` (`json.loads`)."""
    cite = json.dumps(texte, ensure_ascii=False)
    return "".join(
        f"\\u{ord(c):04x}"
        if c in _CARACTERES_ECHAPPES or unicodedata.category(c) in _CATEGORIES_ECHAPPEES
        else c
        for c in cite
    )


def entree_resumeur(tours: tuple[Tour, ...]) -> str:
    """L'entree du moteur : `DEBUT_CONVERSATION`, une ligne par tour
    `[n] <libelle>: <texte cite>` (`n` index du tour a partir de 0, libelle de
    `LIBELLE_ROLE`, `_citer`), `FIN_CONVERSATION`, chaque ligne terminee par `\\n`.
    Pure ; les roles doivent etre dans `LIBELLE_ROLE` (`KeyError` sinon)."""
    lignes = [DEBUT_CONVERSATION]
    lignes += (
        f"[{n}] {LIBELLE_ROLE[tour.role]}: {_citer(tour.texte)}"
        for n, tour in enumerate(tours)
    )
    lignes.append(FIN_CONVERSATION)
    return "\n".join(lignes) + "\n"


def resumer(
    transcription: Transcription,
    *,
    repertoire: Path,
    config_dir: Path,
    base: Mapping[str, str],
    lecture_jeton: Callable[[Path, Identite], str | None] = lire_jeton,
    version_moteur: Callable[[str, Mapping[str, str], Path], str] = (
        lire_version_moteur
    ),
    fuseau: str = FUSEAU,
    delai_s: float = DELAI_RESUMEUR_S,
    sortie_max: int = ENVELOPPE_MAX,
) -> Souvenir:
    """Le souvenir de `transcription`, tire d'un `-p` du resumeur ; `ResumeRefuse`
    sinon. N'ecrit aucun souvenir.

    Avant le moteur, dans l'ordre (le premier echec refuse, sans appel au modele) :
    `ENTREE`, `VIDE`, `TEXTE` (longueur de `entree_resumeur`, voir `CodeResume`) ;
    jour a `fuseau` de chaque tour (`FUSEAU`) ; `repertoire`, ouvert sans suivre de
    lien, doit etre un repertoire vide (`REPERTOIRE`) : le repertoire courant du
    moteur, jamais celui de Sophia ; chaque repertoire de son chemin jusqu'a `/`,
    lexical et reel, sain (`_exiger_ancetres` ; `ANCETRES`) ; prompt de la definition `resumeur` (`PROMPT`) ; entree ecrite dans un fichier
    anonyme scelle (`ENTREE_MOTEUR`) ; environnement en liste blanche de `base`
    avec `CLAUDE_CONFIG_DIR` = `config_dir` (`lanceur.construire_environnement`)
    et `ENVIRONNEMENT_RESUMEUR`, moteur trouve par son PATH (`MOTEUR_NON_LANCE`) ;
    `repertoire` tel que passe et son chemin reel, environnement et arguments du `-p`
    encodables en UTF-8 strict (`lanceur._exiger_transmis_utf8`,
    `_exiger_reel_encodable` ; `ENCODAGE`, l'encodage des fichiers etant exige par
    `sophia-resumer`, pas ici) ; identite de `config_dir`
    (`CONFIG`) ; SIGCHLD non ignore (`SIGCHLD_IGNORE`) ; version du moteur par
    `version_moteur` (`VERSION`, `detail` `None`), sur un environnement SANS le
    jeton ; puis le jeton, lu par `lecture_jeton` dans `config_dir` (`JETON`) et
    ajoute sous `VARIABLE_JETON` s'il est present ; enfin `repertoire` verifie vide
    une seconde fois (`REPERTOIRE`), puis ses ancetres (`ANCETRES`) et l'encodage de
    son chemin reel (`ENCODAGE`), apres la version, juste avant le `-p` : la version
    tourne dans `repertoire`.

    Puis un `-p` (`argv_resumeur`), stdin sur le fichier anonyme, dans
    `repertoire`, sous `delai_s` secondes et `sortie_max` octets de stdout
    (`lecteur_claude_code._lancer` : groupe tue a l'echeance et au retour, SIGKILL
    a la mort de l'appelant) : `MOTEUR_NON_LANCE`, `MOTEUR_ARRETE`, `ECHEANCE`,
    `SORTIE_DEPASSEE` (`SIGCHLD_IGNORE` n'y survient que si SIGCHLD change depuis
    le controle precedent). stderr n'est pas lu au-dela
    de `_lancer` et n'est jamais rendu.

    Puis la sortie : enveloppe (`lire_enveloppe` ; `ENVELOPPE`), code de sortie nul
    (`MOTEUR_CODE`), `structured_output` en JSON strict (`decoder_strict` ;
    `SORTIE`), forme du schema (`FORME`), chaque `tour` index d'un tour de
    l'utilisateur pour une affirmation et de Sophia pour une position (`TOUR`),
    souvenir (`_longueur`, bornes `RESUMEUR_*`, puis `valider_souvenir` ; `SOUVENIR`). Le souvenir rendu : `session` de
    `transcription`, `date` jour a `fuseau` du premier tour, positions et
    affirmations dans l'ordre de la sortie, chaque affirmation datee du jour de son
    tour.

    Toute autre exception traverse (`KeyboardInterrupt`, `MemoryError`,
    `TypeError` d'un argument de mauvais type), cadres effaces comme pour un refus.
    """
    try:
        return _resumer(
            transcription,
            repertoire,
            config_dir,
            base,
            lecture_jeton=lecture_jeton,
            version_moteur=version_moteur,
            fuseau=fuseau,
            delai_s=delai_s,
            sortie_max=sortie_max,
        )
    except BaseException as erreur:
        _effacer_cadres(erreur)
        raise


def _resumer(
    transcription: Transcription,
    repertoire: Path,
    config_dir: Path,
    base: Mapping[str, str],
    *,
    lecture_jeton: Callable[[Path, Identite], str | None],
    version_moteur: Callable[[str, Mapping[str, str], Path], str],
    fuseau: str,
    delai_s: float,
    sortie_max: int,
) -> Souvenir:
    tours = _exiger_tours(transcription)
    jours = _jours(tours, fuseau)
    _exiger_repertoire_vide(repertoire)
    _exiger_ancetres(repertoire)
    prompt = _prompt()
    entree = _entree_anonyme(tours)
    try:
        stdout, code = _lancer_resumeur(
            entree,
            prompt,
            len(tours),
            repertoire,
            config_dir,
            base,
            lecture_jeton=lecture_jeton,
            version_moteur=version_moteur,
            delai_s=delai_s,
            sortie_max=sortie_max,
        )
    finally:
        _fermer(entree)
    sortie = _sortie(stdout, code, sortie_max)
    return _souvenir(sortie, transcription.session, tours, jours)


def _exiger_tours(transcription: Transcription) -> tuple[Tour, ...]:
    """Les tours de `transcription`, controles : `ENTREE`, `VIDE`, `TEXTE` (sur
    l'entree citee, `entree_resumeur`, pas sur les textes bruts)."""
    if type(transcription) is not Transcription or type(transcription.tours) is not (
        tuple
    ):
        raise ResumeRefuse(CodeResume.ENTREE)
    tours = transcription.tours
    for tour in tours:
        if (
            type(tour) is not Tour
            or type(tour.role) is not str
            or tour.role not in LIBELLE_ROLE
            or type(tour.texte) is not str
            or type(tour.horodatage) is not datetime
            or tour.horodatage.utcoffset() is None
        ):
            raise ResumeRefuse(CodeResume.ENTREE)
    if not any(tour.role == ROLE_UTILISATEUR for tour in tours):
        raise ResumeRefuse(CodeResume.VIDE)
    if len(entree_resumeur(tours)) > ENTREE_MAX:
        raise ResumeRefuse(CodeResume.TEXTE)
    return tours


def _jours(tours: tuple[Tour, ...], fuseau: str) -> tuple[str, ...]:
    """Le jour AAAA-MM-JJ a `fuseau` de chaque tour ; `FUSEAU` si la zone n'est pas
    trouvee ou si son nom est invalide (`ZoneInfo` leve `ValueError` sur une cle
    hors grammaire, lu dans `zoneinfo/_tzpath.py`, CPython 3.14) ; `ENTREE` si un
    horodatage sort de la plage des dates une fois ramene a `fuseau`
    (`OverflowError`, ex. 9999-12-31T23:30Z a Bruxelles : constat de relecture,
    verifie a la main)."""
    zone = None
    try:
        zone = ZoneInfo(fuseau)
    except ZoneInfoNotFoundError, ValueError, OSError, TypeError:
        pass
    if zone is None:
        raise ResumeRefuse(CodeResume.FUSEAU)
    jours = []
    depasse = False
    try:
        for tour in tours:
            jours.append(tour.horodatage.astimezone(zone).date().isoformat())
    except OverflowError, ValueError:
        depasse = True
    if depasse:
        raise ResumeRefuse(CodeResume.ENTREE)
    return tuple(jours)


def _exiger_repertoire_vide(repertoire: Path) -> None:
    """`REPERTOIRE` si `repertoire` ne s'ouvre pas en repertoire sans suivre de lien
    au dernier composant (`repertoires.ouvrir_repertoire`), ou s'il a une entree.

    Vide : le repertoire courant n'apporte ni `CLAUDE.md`, ni `.claude/`, ni
    `.mcp.json`, et le repertoire d'execution de Sophia, qui porte `.claude/`, est
    refuse. Les repertoires parents : `_exiger_ancetres`. Controle sans verrou : une
    entree posee entre ce controle et le `-p` n'est pas vue (residu, au compte qui
    peut ecrire dans `repertoire` : `_exiger_ancetres` exige que ce soit root ou
    l'euid)."""
    vide = False
    try:
        descripteur = ouvrir_repertoire(repertoire)
        try:
            with os.scandir(descripteur) as entrees:
                vide = next(entrees, None) is None
        finally:
            _fermer(descripteur)
    except OSError, ValueError:
        vide = False
    if not vide:
        raise ResumeRefuse(CodeResume.REPERTOIRE)


def _ancetres(repertoire: Path) -> tuple[str, ...]:
    """`repertoire` et chacun de ses parents jusqu'a `/`, pour son chemin absolu
    lexical (`os.path.abspath`) puis pour son chemin reel (`os.path.realpath`), sans
    doublon. Les deux : le moteur lance par `chdir` voit le chemin reel par
    `getcwd`, mais un chemin lexical pourrait aussi etre lu (non verifie)."""
    chemins: list[str] = []
    for depart in (os.path.abspath(repertoire), os.path.realpath(repertoire)):
        chemin = depart
        while True:
            if chemin not in chemins:
                chemins.append(chemin)
            parent = os.path.dirname(chemin)
            if parent == chemin:
                break
            chemin = parent
    return tuple(chemins)


def _ancetre_sain(chemin: str) -> bool:
    """`chemin` (suivi s'il est un lien) est un repertoire de root ou de l'euid, que
    ni le groupe ni les autres ne peuvent ecrire, et ne porte aucun nom de
    `NOMS_INTERDITS_ANCETRES`, de quelque type que ce soit (lien casse compris).
    `OSError` si l'un de ces faits ne se lit pas : l'appelant refuse. Les ACL ne
    sont pas lues."""
    etat = os.stat(chemin)
    if (
        not stat.S_ISDIR(etat.st_mode)
        or etat.st_uid not in (0, os.geteuid())
        or etat.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        return False
    for nom in NOMS_INTERDITS_ANCETRES:
        try:
            os.lstat(os.path.join(chemin, nom))
        except FileNotFoundError:
            continue
        return False
    return True


def _exiger_ancetres(repertoire: Path) -> None:
    """`ANCETRES` si l'un des repertoires de `_ancetres(repertoire)` n'est pas sain
    (`_ancetre_sain`) ou ne se verifie pas.

    Mesure VM V0-3d1 Q1 (moteur 2.1.322) : un `CLAUDE.md` pose dans le parent du
    repertoire courant est charge ; un repertoire vide ne suffit donc pas. Un
    parent qu'un autre compte que root ou l'euid peut ecrire (`/tmp`, meme
    collant : on y cree son propre `CLAUDE.md`) laisserait ce compte en poser un
    entre ce controle et le `-p` : refuse aussi. Sans verrou, comme
    `_exiger_repertoire_vide`."""
    sains = False
    try:
        sains = all(_ancetre_sain(chemin) for chemin in _ancetres(repertoire))
    except OSError, ValueError:
        sains = False
    if not sains:
        raise ResumeRefuse(CodeResume.ANCETRES)


def _exiger_reel_encodable(repertoire: Path) -> None:
    """`ENCODAGE` si le chemin reel de `repertoire` (`os.path.realpath`) ne s'encode
    pas en UTF-8 strict. Leve hors de tout `except`, sans cause.

    `_exiger_transmis_utf8` juge `repertoire` tel que passe ; le moteur, lance par
    `chdir`, voit le chemin reel : un lien vers `x\\xff` y apparait en `x\\udcff`
    (H1-2, passe hostile 1, `test_h2.py` du relecteur, rejoue). Appele avant
    `--version`, puis juste avant le `-p` avec `_exiger_repertoire_vide` et
    `_exiger_ancetres` : sans verrou, un renommage ou un lien retourne d'un composant
    entre ce controle et le premier `getcwd` du moteur, apres son `exec`, n'est pas
    vu (residu, au compte qui peut ecrire un parent sain : root ou l'euid ; mesure
    de la passe hostile 2 : <= 0,05 s, moteur 2.1.331 ; un `fchdir` ne le fermerait
    pas). `ValueError` (octet nul) ne se leve pas ici : `_exiger_repertoire_vide`
    a deja refuse ce chemin (`ouvrir_repertoire`)."""
    if not _encodable(os.path.realpath(repertoire)):
        raise ResumeRefuse(CodeResume.ENCODAGE, DetailEncodage.REPERTOIRE)


def _prompt() -> str:
    """Le prompt de la definition `resumeur` (`agents.charger_agents`)."""
    prompt = None
    try:
        definitions = charger_agents()
    except DefinitionInvalide:
        definitions = ()
    for definition in definitions:
        if definition.nom == NOM_RESUMEUR:
            prompt = definition.prompt
    if prompt is None:
        raise ResumeRefuse(CodeResume.PROMPT)
    return prompt


def _entree_anonyme(tours: tuple[Tour, ...]) -> int:
    """Un fichier anonyme en memoire (`memfd_create`), ferme a l'`exec`, qui porte
    `entree_resumeur(tours)` en UTF-8, scelle contre toute ecriture et tout
    changement de taille (scellements `_SCELLES`), position a 0 ; l'appelant le ferme.

    Pas de tube : un tube se remplit et bloquerait l'ecriture avant que le moteur
    lise. Ni argv : `MAX_ARG_STRLEN` (128 Kio) borne un argument (cadrage expert
    V0-3d, non mesure ici). M2 a mesure un stdin fichier regulier par `<`, pas un
    `memfd` (non verifie sur le moteur). Texte non encodable : `ENTREE` ; `OSError`
    de la creation, de l'ecriture ou du scellement : `ENTREE_MOTEUR`."""
    octets = None
    try:
        octets = entree_resumeur(tours).encode("utf-8")
    except UnicodeEncodeError:
        pass
    if octets is None:
        raise ResumeRefuse(CodeResume.ENTREE)
    descripteur = None
    try:
        descripteur = os.memfd_create(NOM_ENTREE, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        ecrire_tout(descripteur, octets)
        fcntl.fcntl(descripteur, _F_ADD_SEALS, _SCELLES)
        os.lseek(descripteur, 0, os.SEEK_SET)
    except OSError:
        if descripteur is not None:
            _fermer(descripteur)
        descripteur = None
    except BaseException:
        if descripteur is not None:
            _fermer(descripteur)
        raise
    if descripteur is None:
        raise ResumeRefuse(CodeResume.ENTREE_MOTEUR)
    return descripteur


def _lancer_resumeur(
    entree: int,
    prompt: str,
    tours: int,
    repertoire: Path,
    config_dir: Path,
    base: Mapping[str, str],
    *,
    lecture_jeton: Callable[[Path, Identite], str | None],
    version_moteur: Callable[[str, Mapping[str, str], Path], str],
    delai_s: float,
    sortie_max: int,
) -> tuple[bytes, int]:
    """Environnement, frontiere UTF-8 (`ENCODAGE`), version (sans jeton), jeton,
    repertoire reverifie (vide, ancetres, chemin reel encodable), puis le `-p` ;
    rend stdout et le code de sortie. Le jeton ne vit que dans `environnement`,
    delie avant le retour ; `--version` ne le recoit jamais (comme le Lecteur, dont
    la preparation n'en porte pas : `lecteur_claude_code.preparer_lecteur`)."""
    environnement = {
        **construire_environnement(base, config_dir),
        **ENVIRONNEMENT_RESUMEUR,
    }
    moteur = None
    try:
        moteur = construire_commande(environnement)[0]
    except LancementRefuse:
        pass
    if moteur is None:
        raise ResumeRefuse(CodeResume.MOTEUR_NON_LANCE)
    # Le texte du refus n'est pas lu : un seul code, son `detail` ferme
    # (`DetailEncodage`), jamais la valeur refusee.
    refuse = None
    encodage_refuse = False
    try:
        _exiger_transmis_utf8(
            repertoire, argv_resumeur(moteur, prompt, tours), environnement
        )
    except LancementRefuse as erreur:
        # Un refus qui n'est pas `EncodageRefuse` n'a pas de `detail` : `None`.
        encodage_refuse = True
        if isinstance(erreur, EncodageRefuse):
            refuse = erreur.detail
    if encodage_refuse:
        raise ResumeRefuse(CodeResume.ENCODAGE, refuse)
    _exiger_reel_encodable(repertoire)
    identite = None
    try:
        identite = identite_repertoire(config_dir)
    except OSError, ValueError:
        pass
    if identite is None:
        raise ResumeRefuse(CodeResume.CONFIG)
    if signal.getsignal(signal.SIGCHLD) is signal.SIG_IGN:
        raise ResumeRefuse(CodeResume.SIGCHLD_IGNORE)
    version = False
    try:
        verifier_version_moteur(version_moteur(moteur, environnement, repertoire))
        version = True
    except LancementRefuse, OSError:
        pass
    if not version:
        raise ResumeRefuse(CodeResume.VERSION)
    jeton = None
    refus_jeton = None
    try:
        jeton = lecture_jeton(config_dir, identite)
    except JetonRefuse as erreur:
        refus_jeton = erreur.code
    except OSError:
        refus_jeton = CodeJeton.ILLISIBLE
    if refus_jeton is not None:
        raise ResumeRefuse(CodeResume.JETON, refus_jeton)
    try:
        if jeton is not None:
            environnement[VARIABLE_JETON] = jeton
        jeton = None
        # `--version` a tourne dans `repertoire` : ce qu'il y a pose serait lu par
        # le `-p`.
        _exiger_repertoire_vide(repertoire)
        _exiger_ancetres(repertoire)
        _exiger_reel_encodable(repertoire)
        refus = None
        code_lecture = None
        try:
            stdout, code, _, _ = _lancer(
                argv_resumeur(moteur, prompt, tours),
                environnement,
                repertoire,
                verrou=None,
                delai_s=delai_s,
                sortie_max=sortie_max,
                entree=entree,
            )
        except LectureRefusee as erreur:
            code_lecture = erreur.code
        if code_lecture is not None:
            refus = _CODE_PAR_LECTURE[code_lecture]
            raise ResumeRefuse(refus)
        return stdout, code
    finally:
        environnement = None
        jeton = None


def _sortie(stdout: bytes, code: int, sortie_max: int) -> object:
    """`structured_output` decode en JSON strict : `ENVELOPPE`, `MOTEUR_CODE`,
    `SORTIE`. Le `session_id` de l'enveloppe, celui de la session du resumeur, est
    jete."""
    rejet = None
    brute = None
    try:
        _, brute = lire_enveloppe(stdout, sortie_max)
    except EnveloppeRejetee as erreur:
        rejet = erreur.code
    if rejet is not None:
        raise ResumeRefuse(CodeResume.ENVELOPPE, rejet)
    if code != 0:
        raise ResumeRefuse(CodeResume.MOTEUR_CODE)
    rejet_sortie = None
    donnees = None
    try:
        donnees = decoder_strict(brute, sortie_max)
    except SortieRejetee as erreur:
        rejet_sortie = erreur.code
    if rejet_sortie is not None:
        raise ResumeRefuse(CodeResume.SORTIE, rejet_sortie, "$")
    return donnees


def _elements(
    sortie: dict[object, object],
    cle: str,
    maximum: int,
    role: str,
    tours: tuple[Tour, ...],
) -> list[tuple[object, int]]:
    """`(texte, tour)` de chaque element de la liste `cle` de `sortie` : `FORME`
    hors du schema du moteur, `TOUR` si `tour` n'est pas l'index d'un tour de
    `role`. Le texte n'est pas juge ici (`valider_souvenir`)."""
    liste = sortie[cle]
    if type(liste) is not list or len(liste) > maximum:
        raise ResumeRefuse(CodeResume.FORME, chemin=f"$.{cle}")
    elements = []
    for rang, element in enumerate(liste):
        chemin = f"$.{cle}[{rang}]"
        if type(element) is not dict or set(element) != CHAMPS_ELEMENT:
            raise ResumeRefuse(CodeResume.FORME, chemin=chemin)
        tour = element["tour"]
        # `bool` est un `int` : refuse par `type(...) is int`.
        if type(tour) is not int:
            raise ResumeRefuse(CodeResume.FORME, chemin=f"{chemin}.tour")
        if not 0 <= tour < len(tours) or tours[tour].role != role:
            raise ResumeRefuse(CodeResume.TOUR, chemin=f"{chemin}.tour")
        elements.append((element["texte"], tour))
    return elements


def _longueur(texte: object, maximum: int, chemin: str) -> None:
    """`SOUVENIR` / `VALEUR` si `texte` (une chaine) depasse `maximum` caracteres, la
    borne du resumeur. Un autre type est laisse a `valider_souvenir` (`TYPE`)."""
    # A deux fautes, le premier refus signale peut differer de celui de
    # `valider_souvenir` ; le resume est refuse de toute facon.
    if type(texte) is str and len(texte) > maximum:
        raise ResumeRefuse(CodeResume.SOUVENIR, CodeSouvenir.VALEUR, chemin)


def _souvenir(
    sortie: object, session: str, tours: tuple[Tour, ...], jours: tuple[str, ...]
) -> Souvenir:
    """Le souvenir que notre code batit de `sortie` : `FORME`, `TOUR`, `SOUVENIR`."""
    if type(sortie) is not dict or set(sortie) != CHAMPS_SORTIE:
        raise ResumeRefuse(CodeResume.FORME, chemin="$")
    # Bornes du resumeur, plus etroites que celles de `valider_souvenir` : celui-ci
    # admet l'ancien jeu (2000 / 12 x 300), le modele n'y a pas droit.
    positions = _elements(
        sortie, "positions_sophia", RESUMEUR_POSITIONS_MAX, ROLE_SOPHIA, tours
    )
    affirmations = _elements(
        sortie,
        "affirmations_utilisateur",
        RESUMEUR_AFFIRMATIONS_MAX,
        ROLE_UTILISATEUR,
        tours,
    )
    _longueur(sortie["resume"], RESUMEUR_RESUME_MAX, "$.resume")
    # Memes chemins que `valider_souvenir` (`$.positions_sophia[2]`,
    # `$.affirmations_utilisateur[0].texte`).
    for rang, (texte, _) in enumerate(positions):
        _longueur(texte, RESUMEUR_POSITION_MAX, f"$.positions_sophia[{rang}]")
    for rang, (texte, _) in enumerate(affirmations):
        chemin = f"$.affirmations_utilisateur[{rang}].texte"
        _longueur(texte, RESUMEUR_AFFIRMATION_MAX, chemin)
    donnees = {
        "session": session,
        "date": jours[0],
        "resume": sortie["resume"],
        "positions_sophia": [texte for texte, _ in positions],
        "affirmations_utilisateur": [
            {"texte": texte, "date": jours[tour]} for texte, tour in affirmations
        ],
    }
    invalide = None
    souvenir = None
    try:
        souvenir = valider_souvenir(donnees)
    except SouvenirInvalide as erreur:
        invalide = erreur.code, erreur.chemin
    if invalide is not None:
        raise ResumeRefuse(CodeResume.SOUVENIR, *invalide)
    return souvenir
