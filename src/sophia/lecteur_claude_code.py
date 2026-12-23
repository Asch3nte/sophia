"""Adaptateur Claude Code du lancement du Lecteur : un `-p` par document.

Deux temps (registre V0-2b2b, SL4b1b1). `preparer_lecteur` verifie les chemins comme
le lanceur, sans la confiance du dossier de Sophia (D2 ; `lancer_lecteur` ne l'exige
que pour remettre des reglages), et prend le verrou du
repertoire du Lecteur ; il le rend tenu dans `PreparationLecteur.verrou`, que
l'appelant libere par `os.close`. `lancer_lecteur` refait, a chaque document, les
lectures qui fondent le lancement (chemins et verrou, reglages geres, settings du
config dir, remis au rendu s'il en differe, journal, document), reecrit le profil du
Lecteur, relit la version du moteur, prend un repere du journal (`journal.reperer`), puis lance `-p` a arguments
fixes et rend les octets de stdout, ceux de stderr (bornes), le code de sortie et le
repere, sans les interpreter. `accepter_sortie` les interprete (SL4b1b2b2) : enveloppe
(`lire_enveloppe`), code de sortie, preuve de crochet, sortie deja publiee, octets du
document relus, puis `magasin.ranger_sortie` et `magasin.publier_sortie` ; il rend le
nom publie. `classer_refus` classe chaque `LectureRefusee` en `essais.Issue` ; stderr
n'est pas classe.

`verifier_preuve_crochet` relit le journal depuis ce repere et exige que les crochets
du Lecteur aient permis, pour la session de l'enveloppe, le `Read` du document
attendu et le `StructuredOutput` (D20, registre SL4b1b2a) : sans ces lignes, rien
ne montre que les crochets ont tourne, et la sortie ne vaut rien. L'inverse ne vaut
pas : un `Read` du document avec `offset` ou `limit` est permis par le crochet mais
ne compte pas, et donne `PREUVE_LECTURE` alors que les crochets ont tourne (passe
adverse 1/3 SL4b1b2a, vrai crochet). Une ligne `permis` ne prouve pas que l'outil a
tourne (`crochet_claude_code.traiter`).

Le chef du moteur herite du verrou et recoit SIGKILL a la mort de l'appelant
(`_lancer`) : aucun chef ne tourne sans que le verrou soit tenu. Ses crochets
`command`, eux, tournent dans leur propre session, sans le verrou, et peuvent lui
survivre (`_lancer`).

Rien du moteur ni du document n'entre dans un message : `LectureRefusee` ne porte
qu'un `CodeLecture`, `ResultatMoteur` cache stdout et stderr de son `repr` (stderr
peut recopier du document ou du modele : non fiable au meme titre). argv ne porte que des constantes, le chemin resolu du
Lecteur (ASCII restreint, verifie) et un nom de document qui a passe `NOM_DOCUMENT`.
Le jeton longue duree (`jeton`, V0-2c1) n'est jamais en argv : seulement dans
l'environnement du `--version` et du `-p`, jamais dans `PreparationLecteur` ni dans
un message.

Le module importe le lanceur, jamais l'inverse : le lanceur reste neutre, ce module
nomme l'outil de lecture dans son prompt.
"""

import array
import contextlib
import ctypes
import errno
import fcntl
import functools
import os
import re
import selectors
import signal
import stat
import subprocess
import sys
import termios
import time
import traceback
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import FrameType
from typing import Literal

from sophia.depot import _etat_conforme, document_conforme
from sophia.document import NOM_DOCUMENT, TAILLE_MAX_DOCUMENT, nom_document
from sophia.essais import Issue
from sophia.jeton import (
    VARIABLE_JETON,
    CodeJeton,
    Identite,
    JetonRefuse,
    identite_repertoire,
    lire_jeton,
)
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    SESSION,
    Entree,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    LireAttributs,
    Repere,
    empreinte,
    lire_attributs_fd,
    relire_depuis,
    reperer,
)
from sophia.lanceur import (
    PRINCIPAL_LECTEUR,
    SETTINGS_UTILISATEUR,
    DetailEncodage,
    EncodageRefuse,
    LancementRefuse,
    VerrouRemplace,
    VerrouTenu,
    _Chemins,
    _Depassement,
    _Echeance,
    _exiger_settings,
    _exiger_transmis_utf8,
    _exiger_utf8,
    _exiger_verrou_designe,
    _lire_settings,
    _revalider_sous_verrou,
    _verifier_chemins,
    commande_crochet,
    construire_commande,
    construire_environnement,
    ecrire_profil_lecteur,
    exiger_journal_protege,
    lire_attributs_fs,
    lire_version_moteur,
    modifiable_par_le_compte,
    prendre_verrou,
    remettre_settings,
    verifier_confiance_dossier,
    verifier_version_moteur,
)
from sophia.magasin import (
    AUCUN_COMPTE,
    CodePublication,
    MagasinRefuse,
    PublicationRefusee,
    publier_sortie,
    ranger_sortie,
    retirer,
    sortie_presente,
)
from sophia.politique import ClasseAction, Motif, Verdict
from sophia.rendu_claude_code import (
    rendre_profil,
    rendre_settings_managed,
    rendre_settings_utilisateur,
)
from sophia.repertoires import (
    BOITE_ENTREE,
    ECRITURE_TIERCE,
    exiger_repertoire_prive,
    ouvrir_repertoire,
)
from sophia.sortie_claude_code import (
    ENVELOPPE_MAX,
    CodeEnveloppe,
    EnveloppeRejetee,
    lire_enveloppe,
    schema_json_lecteur,
)
from sophia.sortie_lecteur import CodeRejet, SortieRejetee
from sophia.vidage import LectureEchouee

# Le seul fichier de reglages geres que le lanceur compare au rendu.
CHEMIN_MANAGED = Path("/etc/claude-code/managed-settings.json")
# Les autres entrees du dossier gere que le moteur lit : jointures litterales du
# dossier gere (`lw()`) dans le binaire 2.1.322, lues le 2026-11-10, non mesurees.
# Presentes, lien compris, elles refusent le lancement. A relire a chaque
# relevement de version (D19).
VOISINS_MANAGED = ("managed-settings.d", "managed-mcp.json", "CLAUDE.md", ".claude")
MANAGED_MAX = 64 * 2**10
# Proprietaire exige du fichier gere (Q5, decision de la personne). Lu a chaque
# appel : un banc sans root le remplace par son propre uid.
PROPRIETAIRE_MANAGED = 0
# Mur, depuis `Popen`, `--version` non compris : 5 a 9 s mesures (registre, S5).
DELAI_LECTEUR_S = 60
GRACE_ARRET_S = 2
# stderr garde (decision de la personne, Q6 renversee) : au-dela, lu et jete, jamais
# un refus. Aussi la taille de chaque lecture de stderr.
STDERR_MAX = 64 * 2**10
# 2 tours suffisent (mesure C2) ; jusqu'a 3 `StructuredOutput` (S2), +1 pour un PDF
# lu en deux fois, +1 de marge. A remesurer a chaque relevement de version.
MAX_TOURS_LECTEUR = 6
# Identifiant complet non mesure : seul l'alias `haiku` l'a ete (registre, §4).
MODELE_LECTEUR = "claude-haiku-5-5"
PROMPT = "Lis le document {chemin} avec Read et rends sa sortie."
# Octets du journal relus par la preuve apres le repere. Choisi, non mesure (registre
# SL4b1b2a) : au-dela, `PREUVE_JOURNAL`.
FENETRE_MAX = 2**20
# Ce que le chemin du Lecteur peut porter : il entre dans le prompt.
_CHEMIN_ADMIS = re.compile(r"[A-Za-z0-9/._-]+", re.ASCII)
# <linux/prctl.h>
_PR_SET_PDEATHSIG = 1
# Signaux d'arret du terminal : `reprise._vider_une_fois` les bloque tant que le
# verrou du Lecteur est tenu. Le `-p` ne recoit pas ce blocage (nouvelle session,
# masque soustrait) ; le `--version` (`lanceur.lire_version_moteur`, lanceur.py:810)
# et l'auxiliaire du journal (journal.py:649) l'heritent, et DOIVENT l'heriter : au
# premier plan du terminal, sans blocage un Ctrl-Z les arreterait -> echeance ->
# VERSION SYSTEMIQUE (chaine lue par la passe adverse 2/3, non executee de bout
# en bout ; heritage du `--version` mesure par elle).
ARRETS_DU_TERMINAL = frozenset({signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU})


class CodeLecture(StrEnum):
    CHEMINS = "chemins"
    CHEMIN_LECTEUR = "chemin_lecteur"
    VERROU = "verrou"
    # Le verrou du Lecteur est tenu par un autre jusqu'a l'echeance de l'attente
    # (`preparer_lecteur`, `attente`) : occupe, pas en panne.
    VERROU_TENU = "verrou_tenu"
    CONFIG = "config"
    JOURNAL = "journal"
    MANAGED_RENDU = "managed_rendu"
    MANAGED_ABSENT = "managed_absent"
    MANAGED_ILLISIBLE = "managed_illisible"
    MANAGED_DIFFERENT = "managed_different"
    PROFIL = "profil"
    # Fichier du jeton present mais non conforme, ou config dir remplace depuis la
    # preparation (`jeton.lire_jeton`). Absent, il n'est pas un refus.
    JETON = "jeton"
    VERSION = "version"
    MOTEUR_NON_LANCE = "moteur_non_lance"
    # Ce que la preparation transmettrait au moteur ne s'encode pas en UTF-8 strict
    # (`lanceur._exiger_transmis_utf8` : repertoire du Lecteur, environnement, locale
    # transmise, moteur ; et l'interpreteur du crochet). Avant le verrou, aucun
    # moteur lance. `detail` : ce qui ne s'encode pas (`lanceur.DetailEncodage`).
    ENCODAGE = "encodage"
    # L'appelant ignore SIGCHLD : le noyau recolterait le moteur seul et son code
    # de sortie serait perdu (`wait` en ECHILD rend 0). Systemique.
    SIGCHLD_IGNORE = "sigchld_ignore"
    # Le `-p` a ete lance, puis arrete sur un echec du suivi (pidfd, lecture de
    # stdout ou de stderr, selecteur...), pas du moteur.
    MOTEUR_ARRETE = "moteur_arrete"
    # Le document ne se lit pas (fd epuises, EIO, EACCES sur un etat conforme...) :
    # une panne, pas une alteration.
    DOCUMENT_ILLISIBLE = "document_illisible"
    # Alteration du document (`classer_refus`).
    DOCUMENT_NOM = "document_nom"
    DOCUMENT_ABSENT = "document_absent"
    DOCUMENT_NON_CONFORME = "document_non_conforme"
    ECHEANCE = "echeance"
    STDOUT_DEPASSE = "stdout_depasse"
    # Preuve de crochet (`exiger_preuve_crochet`), apres le `-p`, dans l'ordre de ses
    # controles.
    PREUVE_ABSENTE = "preuve_absente"
    # Un `PreToolUse` de la session d'un autre principal, ou d'un sous-agent.
    PREUVE_PRINCIPAL = "preuve_principal"
    # Un crochet de la session a refuse faute de journal (`journal_indisponible`), ou
    # a refuse un `Read` du document attendu lui-meme, quel que soit le motif (profil
    # sans document, OSError du crochet... : `_exiger_crochet_sain`).
    PREUVE_CROCHET = "preuve_crochet"
    # Un `Read` d'un autre document de la boite refuse `autre_document`.
    PREUVE_AUTRE_DOCUMENT = "preuve_autre_document"
    PREUVE_LECTURE = "preuve_lecture"
    PREUVE_SORTIE = "preuve_sortie"
    # Journal absent, illisible, remplace, altere ou au-dela de `FENETRE_MAX`, verrou
    # non obtenu (`_relire_journal`).
    PREUVE_JOURNAL = "preuve_journal"
    # Acceptation de la sortie (`accepter_sortie`), apres la preuve pour les cinq
    # derniers (SORTIE, MAGASIN, SORTIES, SORTIE_PRESENTE, PUBLICATION). `detail` :
    # le code de la couche refusante, quand il y en a un.
    # Enveloppe refusee par `lire_enveloppe` (`CodeEnveloppe`) ; TOURS_EPUISES et
    # SORTIE_ABSENTE seulement si la preuve du crochet n'a rien refuse
    # (`_exiger_crochet_sain`) : repli sans session, ou panne du crochet sans ligne
    # (echeance, verrou > 2 s, ENOSPC, erreur interne), qui arrivent ici et comptent
    # un essai au document.
    ENVELOPPE = "enveloppe"
    # Enveloppe de succes, code de sortie non nul (decision de la personne, 2026-11-11).
    MOTEUR_CODE = "moteur_code"
    # Sortie refusee par la validation ou le rebatissage (`CodeRejet`).
    SORTIE = "sortie"
    # `MagasinRefuse` ou `OSError` du rangement des textes.
    MAGASIN = "magasin"
    # Les trois suivants (SORTIES, SORTIE_PRESENTE, PUBLICATION) portent un
    # `CodePublication` en `detail`, sauf SORTIE_PRESENTE au pre-controle. `sorties`
    # absent, lien ou non prive.
    SORTIES = "sorties"
    # La sortie du document est deja publiee : rien n'est ecrase. `detail` None au
    # pre-controle (`sortie_presente` vrai), `CodePublication.PRESENTE` a la
    # publication.
    SORTIE_PRESENTE = "sortie_presente"
    # Toute autre panne de la publication (`ECRITURE`).
    PUBLICATION = "publication"


class LectureRefusee(Exception):
    """Le Lecteur n'a pas ete lance, ou son lancement a ete arrete, ou ce qu'il a
    rendu n'est pas accepte (preuve de crochet, `accepter_sortie`).

    Ne porte que `code`, `detail` et `non_retires` : `str()` rend `code`, `args` ne
    contient rien d'autre que lui. `detail`, pose par `accepter_sortie`, est le
    code ferme de la couche qui refuse (`CodeEnveloppe`, `CodeRejet`,
    `CodePublication`), jamais le chemin d'un `SortieRejetee` ni un texte ; pour
    `ENCODAGE`, pose par `preparer_lecteur`, ce qui ne s'encode pas
    (`DetailEncodage`).
    `non_retires`, pose par `accepter_sortie` seul : les references du magasin que
    cet essai a rangees et qui y restent (`MAGASIN`, et les refus de la
    publication). La cause, s'il y en a une, est chainee par `from`, jamais
    recopiee ; aucune ne vient de stdout ni de stderr du moteur."""

    def __init__(
        self,
        code: CodeLecture,
        detail: (
            CodeEnveloppe
            | CodeRejet
            | CodePublication
            | CodeJeton
            | DetailEncodage
            | None
        ) = None,
        *,
        non_retires: tuple[str, ...] = (),
    ) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.non_retires = non_retires

    def __str__(self) -> str:
        return str(self.code)


@dataclass(frozen=True)
class PreparationLecteur:
    """Ce que `preparer_lecteur` a verifie et pris : le verrou reste tenu.

    `environnement` ne porte jamais le jeton : `lancer_lecteur` le lit a chaque `-p`."""

    chemins: _Chemins
    environnement: Mapping[str, str]
    commande: tuple[str, ...]
    verrou: int
    # Pour la revalidation a chaque `-p` : `_verifier_chemins` les exige.
    depot: Path
    home: Path
    # `(st_dev, st_ino)` du config dir, pris a la preparation avant sa revalidation :
    # le jeton n'est lu que dans ce repertoire-la (`jeton.lire_jeton`).
    config_identite: Identite
    # Les reglages geres que `lancer_lecteur` compare, a defaut des siens.
    managed: Path = CHEMIN_MANAGED


@dataclass(frozen=True)
class ResultatMoteur:
    """stdout du moteur, octet pour octet, son code de sortie (negatif : tue par un
    signal que le lancement n'a pas envoye), et les `STDERR_MAX` premiers octets de
    stderr, `stderr_tronque` si plus en a ete lu (ce qui n'est pas lu ne compte pas :
    `_lancer`). Ni stdout ni stderr ne sont dans le `repr`. `repere` : le journal
    juste avant le `-p`, pour `verifier_preuve_crochet`."""

    stdout: bytes = field(repr=False)
    code: int
    stderr: bytes = field(repr=False)
    stderr_tronque: bool
    repere: Repere


@dataclass
class _Erreurs:
    """stderr du moteur en cours de lecture (`_suivre`)."""

    octets: bytearray = field(default_factory=bytearray, repr=False)
    tronque: bool = False

    def garder(self, morceau: bytes) -> None:
        """Ajoute `morceau` jusqu'a `STDERR_MAX` octets au total ; le surplus est jete
        (`tronque`)."""
        place = STDERR_MAX - len(self.octets)
        self.octets += morceau[:place]
        if len(morceau) > place:
            self.tronque = True


def preparer_lecteur(
    repertoire_execution: Path,
    config_dir: Path,
    repertoire_journal: Path,
    *,
    repertoire_lecteur: Path,
    magasin: Path,
    sorties: Path,
    depot: Path,
    home: Path,
    base: Mapping[str, str],
    managed: Path = CHEMIN_MANAGED,
    attente: float = 0.0,
) -> PreparationLecteur:
    """Verifie les six chemins, prend le verrou du Lecteur et revalide sous lui.

    Les verifications sont celles du lanceur (`_verifier_chemins`), sans la
    confiance du dossier de Sophia (D2) ; rien n'est cree hors du repertoire du
    Lecteur, que `prendre_verrou` cree s'il manque. Le verrou de Sophia n'est pas
    pris. Sur un echec, le verrou est ferme ; sur un succes, il est tenu par
    `PreparationLecteur.verrou` jusqu'a `os.close` par l'appelant. `managed` n'est
    pas lu ici : il est garde pour `lancer_lecteur`, qui le compare a chaque `-p`.
    `attente` va a `prendre_verrou` : un verrou encore tenu a son echeance est
    `VERROU_TENU`, un verrou inutilisable `VERROU`. Avant le verrou, le repertoire
    du Lecteur, `commande`, l'environnement (`_exiger_transmis_utf8`) et
    l'interpreteur du crochet (`sys.executable`) doivent s'encoder en UTF-8 strict,
    sinon `ENCODAGE`, ce qui ne s'encode pas en `detail` (`DetailEncodage`) ; le reste du profil
    s'encode parce que `lecture.lire_regulier` decode les prompts en UTF-8 strict (un decodage assoupli rouvrirait H1-1), le
    premier element de l'argv du `-p` (le moteur) passant par `commande`
    (voir `_exiger_transmis_utf8`) ; l'encodage des fichiers, lui, est exige par les
    commandes
    (`reprise`, `declenchement`), pas ici. L'identite du config dir est
    prise verrou tenu, avant la revalidation qui le reverifie (`config_identite`,
    illisible : `CHEMINS`) ; le jeton n'est pas lu ici.
    """
    try:
        chemins = _verifier_chemins(
            repertoire_execution,
            repertoire_lecteur,
            config_dir,
            repertoire_journal,
            magasin,
            sorties,
            depot=depot,
            home=home,
        )
    except (LancementRefuse, OSError, ValueError) as erreur:
        raise LectureRefusee(CodeLecture.CHEMINS) from erreur
    if not _CHEMIN_ADMIS.fullmatch(str(chemins.lecteur)):
        raise LectureRefusee(CodeLecture.CHEMIN_LECTEUR)
    environnement = construire_environnement(base, chemins.config)
    try:
        commande = construire_commande(environnement)
    except LancementRefuse as erreur:
        raise LectureRefusee(CodeLecture.MOTEUR_NON_LANCE) from erreur
    # Le `-p` et `--version` tournent dans `chemins.lecteur` (`lancer_lecteur`, lu) ;
    # le jeton, lu a chaque `-p`, n'est pas dans `environnement` ni controle ici.
    # L'interpreteur du crochet entre dans le profil de chaque document
    # (`commande_crochet`, appele sous verrou par `_lancer_lecteur_sous`, lu) : son
    # encodage se juge ici, avant le verrou ; ses autres refus (`$`, chemin
    # relatif) restent a `commande_crochet`, en `PROFIL` (H1-1, passe hostile 1).
    try:
        _exiger_transmis_utf8(chemins.lecteur, commande, environnement)
        _exiger_utf8("interpreteur", sys.executable, DetailEncodage.INTERPRETEUR)
    except LancementRefuse as erreur:
        # Un refus qui n'est pas `EncodageRefuse` n'a pas de `detail` : `None`.
        detail = erreur.detail if isinstance(erreur, EncodageRefuse) else None
        raise LectureRefusee(CodeLecture.ENCODAGE, detail) from erreur
    try:
        verrou = prendre_verrou(chemins.lecteur, attente=attente)
    except VerrouTenu as erreur:
        raise LectureRefusee(CodeLecture.VERROU_TENU) from erreur
    except (LancementRefuse, OSError) as erreur:
        raise LectureRefusee(CodeLecture.VERROU) from erreur
    try:
        preparation = PreparationLecteur(
            chemins,
            environnement,
            commande,
            verrou,
            depot,
            home,
            _identite_config(chemins.config),
            managed,
        )
        _revalider(preparation)
    except BaseException:
        os.close(verrou)
        raise
    return preparation


def lancer_lecteur(
    preparation: PreparationLecteur,
    nom: str,
    *,
    version_moteur: Callable[[str, Mapping[str, str], Path], str] = (
        lire_version_moteur
    ),
    lire_attributs: Callable[[Path], int] = lire_attributs_fs,
    parent_modifiable: Callable[[Path], bool] = modifiable_par_le_compte,
    lire_attributs_journal: LireAttributs = lire_attributs_fd,
    managed: Path | None = None,
    delai_s: float = DELAI_LECTEUR_S,
    sortie_max: int = ENVELOPPE_MAX,
    lecture_jeton: Callable[[Path, Identite], str | None] = lire_jeton,
) -> ResultatMoteur:
    """Lance le Lecteur sur le document `nom` de la boite d'entree, une fois.

    Le verrou de `preparation` est tenu par l'appelant et n'est jamais ferme ici ;
    le chef du moteur, seul, en herite (`_lancer`). Lectures d'abord, dans l'ordre du
    contrat : nom, chemins et verrou, reglages geres (egaux au rendu, a root, sans
    ecriture du groupe ni des autres), settings du config dir (present ; un contenu
    different du rendu est garde a cote puis remplace, `lanceur.remettre_settings`,
    sans rien sur stderr, si ce config dir porte la confiance du dossier de Sophia,
    sinon `CONFIG` sans rien ecrire ; puis egal octet pour octet, sinon `CONFIG`), jeton
    (`lecture_jeton`, ci-dessous), journal (`exiger_journal_protege`), document (conforme au depot). Puis le profil du
    Lecteur est reecrit pour `nom` seul (`--document` sur chaque crochet : toute
    lecture d'un autre document est refusee), et la version du moteur relue sur
    `preparation.commande[0]`, et enfin le repere du journal pris
    (`journal.reperer`, attributs lus sur le descripteur par
    `lire_attributs_journal`) : son echec est `JOURNAL`. settings.json est compare une
    derniere fois juste avant `_lancer` (`CONFIG`). Le premier echec leve
    `LectureRefusee`, sans lancer `-p` ; avant le profil, seuls
    settings.json et la copie de son ancien contenu ont pu etre ecrits.

    Le jeton (`jeton.lire_jeton` par defaut) est lu une fois par appel, dans le config
    dir de `preparation.config_identite` : `JetonRefuse` (ou `OSError`) est `JETON`,
    son `CodeJeton` en `detail` (`ILLISIBLE` pour une `OSError`), avant le profil,
    donc avant `--version`. Present, il est ajoute sous `VARIABLE_JETON` a
    `preparation.environnement`, que la liste blanche du lanceur a deja filtre
    (aucune variable d'authentification recue n'y est), et cet environnement-la sert
    au `--version` et au `-p` ; absent, rien n'est ajoute. `preparation` n'en garde
    rien. Sur toute exception, y compris celle de la lecture du jeton, les variables
    locales des cadres que la trace retient, et celles des causes chainees, sont
    effacees (`_effacer_cadres`) : le jeton n'y reste pas. `lecture_jeton` est le
    point d'injection d'un remplacement du config dir entre la revalidation et la
    lecture.

    Le `-p` a `delai_s` secondes et `sortie_max` octets de stdout : au-dela,
    `ECHEANCE` ou `STDOUT_DEPASSE`, aucun octet rendu, ni de stdout ni de stderr.
    stderr est lu avec stdout, sauf pendant la grace d'un arret sur refus
    (`GRACE_ARRET_S` au plus) ; a la fin de stdout, sa fin n'est pas attendue
    (`_lancer`). Au-dela de `STDERR_MAX` octets, le reste est lu et jete
    (`stderr_tronque`), sans refus. SIGCHLD ignore par l'appelant :
    `SIGCHLD_IGNORE`, avant le profil, sans `--version` ni `-p`. `managed` absent :
    celui de
    `preparation`, `CHEMIN_MANAGED` par defaut. Un code de sortie non nul n'est
    pas un refus. Au retour comme sur toute exception, le groupe du moteur a recu
    SIGKILL et son chef est recolte (`_lancer`).
    """
    if type(nom) is not str or not NOM_DOCUMENT.fullmatch(nom):
        raise LectureRefusee(CodeLecture.DOCUMENT_NOM)
    chemins = preparation.chemins
    settings = rendre_settings_utilisateur()
    _revalider(preparation)
    _exiger_managed(preparation.managed if managed is None else managed)
    try:
        # Remettre plutot que tolerer : `_argv` ne borne pas les sources de reglages du
        # `-p` (lu), ce fichier compte donc pour tout ce que ni l'argv ni le profil du
        # Lecteur ne fixent (modele et mode, eux, y sont fixes, lu).
        ancien = _lire_settings(chemins.config / SETTINGS_UTILISATEUR)
        if ancien not in (None, settings.encode()):
            # Un mauvais `--config-dir` designerait les reglages d'un autre usage. Exige
            # ici seulement : sans ecart, le Lecteur se passe de la confiance (D2).
            verifier_confiance_dossier(chemins.config, execution=chemins.execution)
            remettre_settings(chemins.config, settings)
        _exiger_settings(chemins.config, settings)
    except (LancementRefuse, OSError, ValueError, MemoryError) as erreur:
        raise LectureRefusee(CodeLecture.CONFIG) from erreur
    environnement = None
    try:
        environnement = _environnement_lecteur(preparation, lecture_jeton)
        return _lancer_lecteur_sous(
            preparation,
            nom,
            environnement,
            version_moteur=version_moteur,
            lire_attributs=lire_attributs,
            parent_modifiable=parent_modifiable,
            lire_attributs_journal=lire_attributs_journal,
            delai_s=delai_s,
            sortie_max=sortie_max,
        )
    except BaseException as erreur:
        _effacer_cadres(erreur)
        raise
    finally:
        environnement = None


def _environnement_lecteur(
    preparation: PreparationLecteur,
    lecture_jeton: Callable[[Path, Identite], str | None],
) -> dict[str, str]:
    """`preparation.environnement`, plus le jeton s'il est present. `LectureRefusee`
    `JETON` si `lecture_jeton` leve `JetonRefuse` ou `OSError` : la cause chainee ne
    porte qu'un code ou une `OSError` de la lecture, jamais le jeton."""
    try:
        jeton = lecture_jeton(preparation.chemins.config, preparation.config_identite)
    except (JetonRefuse, OSError) as erreur:
        code = erreur.code if isinstance(erreur, JetonRefuse) else CodeJeton.ILLISIBLE
        raise LectureRefusee(CodeLecture.JETON, code) from erreur
    environnement = dict(preparation.environnement)
    if jeton is not None:
        environnement[VARIABLE_JETON] = jeton
    return environnement


def _effacer_cadres(erreur: BaseException | None) -> None:
    """Efface les variables locales des cadres acheves de la trace de `erreur`, de ses
    causes et contextes chaines, et des membres d'un `ExceptionGroup`, chacun une
    fois. Le cadre en cours d'execution n'est pas efface (`traceback.clear_frames`
    ignore son `RuntimeError` : lu dans `traceback.py`, CPython 3.14) :
    `lancer_lecteur` delie lui-meme son `environnement`.

    Appelee depuis un `except BaseException`, elle ne doit pas remplacer l'exception
    d'origine : aucune `Exception` interne a l'effacement ne le fait (elle est
    ignoree, le cadre en cause garde alors ses variables). Un signal `BaseException`
    (`KeyboardInterrupt`) recu pendant l'effacement n'est pas retenu et peut
    l'interrompre : residu H1 accepte (EXPLOITATION §3.11)."""
    vues: set[int] = set()
    restantes = [erreur]
    while restantes:
        courante = restantes.pop()
        if courante is None or id(courante) in vues:
            continue
        vues.add(id(courante))
        with contextlib.suppress(Exception):
            traceback.clear_frames(courante.__traceback__)
        restantes.append(courante.__cause__)
        restantes.append(courante.__context__)
        if isinstance(courante, BaseExceptionGroup):
            restantes.extend(courante.exceptions)


def _lancer_lecteur_sous(
    preparation: PreparationLecteur,
    nom: str,
    environnement: Mapping[str, str],
    *,
    version_moteur: Callable[[str, Mapping[str, str], Path], str],
    lire_attributs: Callable[[Path], int],
    parent_modifiable: Callable[[Path], bool],
    lire_attributs_journal: LireAttributs,
    delai_s: float,
    sortie_max: int,
) -> ResultatMoteur:
    """La suite de `lancer_lecteur` apres le jeton, sous `environnement` : journal,
    document, profil, version, repere, comparaison de settings.json, `-p`."""
    chemins = preparation.chemins
    try:
        exiger_journal_protege(
            chemins.journal,
            lire_attributs=lire_attributs,
            parent_modifiable=parent_modifiable,
        )
    except (LancementRefuse, OSError) as erreur:
        raise LectureRefusee(CodeLecture.JOURNAL) from erreur
    _exiger_document(chemins.lecteur, nom)
    _exiger_sigchld_suivi()
    try:
        profil = rendre_profil(
            principal=PRINCIPAL_LECTEUR,
            commande_crochet=commande_crochet(),
            execution=chemins.lecteur,
            journal=chemins.journal,
            document=nom,
        )
        ecrire_profil_lecteur(chemins.lecteur, profil)
    # `ValueError` : `DefinitionInvalide` du rendu (dont sa garde de `$`, en filet
    # derriere `_verifier_chemins`), `UnicodeEncodeError` d'un chemin non UTF-8
    # (ecriture en utf-8 strict, `lanceur._remplacer_profil`, lu).
    except (LancementRefuse, OSError, ValueError) as erreur:
        raise LectureRefusee(CodeLecture.PROFIL) from erreur
    try:
        verifier_version_moteur(
            version_moteur(preparation.commande[0], environnement, chemins.lecteur)
        )
    except (LancementRefuse, OSError) as erreur:
        raise LectureRefusee(CodeLecture.VERSION) from erreur
    # Apres `--version` : les lignes d'autres sessions ecrites pendant sa duree restent
    # hors de la fenetre de la preuve.
    try:
        repere = reperer(chemins.journal, lire_attributs=lire_attributs_journal)
    except (JournalIndisponible, JournalAltere, OSError) as erreur:
        raise LectureRefusee(CodeLecture.JOURNAL) from erreur
    # `--version` a dure : settings.json a pu changer depuis la premiere comparaison.
    try:
        _exiger_settings(chemins.config, rendre_settings_utilisateur())
    except LancementRefuse as erreur:
        raise LectureRefusee(CodeLecture.CONFIG) from erreur
    stdout, code, stderr, stderr_tronque = _lancer(
        _argv(preparation.commande[0], chemins.lecteur, nom),
        environnement,
        chemins.lecteur,
        verrou=preparation.verrou,
        delai_s=delai_s,
        sortie_max=sortie_max,
    )
    return ResultatMoteur(stdout, code, stderr, stderr_tronque, repere)


def _identite_config(config: Path) -> Identite:
    """L'identite du config dir (`jeton.identite_repertoire`) ; `CHEMINS` si elle ne
    se lit pas."""
    try:
        return identite_repertoire(config)
    except (OSError, ValueError) as erreur:
        raise LectureRefusee(CodeLecture.CHEMINS) from erreur


def _revalider(preparation: PreparationLecteur) -> None:
    """`_revalider_sous_verrou` sur les chemins, puis le verrou du Lecteur a part : un
    verrou remplace ou supprime est `VERROU` ; tout autre ecart, ou une lecture en
    echec, `CHEMINS`. A part, parce que `_revalider_sous_verrou` laisse passer la
    `FileNotFoundError` d'un verrou supprime, qu'on ne distinguerait plus de celle
    d'un chemin."""
    try:
        _revalider_sous_verrou(
            (),
            preparation.chemins,
            depot=preparation.depot,
            home=preparation.home,
        )
    except (LancementRefuse, OSError, ValueError) as erreur:
        raise LectureRefusee(CodeLecture.CHEMINS) from erreur
    try:
        _exiger_verrou_designe(preparation.verrou, preparation.chemins.lecteur)
    except (VerrouRemplace, FileNotFoundError) as erreur:
        raise LectureRefusee(CodeLecture.VERROU) from erreur
    except OSError as erreur:
        raise LectureRefusee(CodeLecture.CHEMINS) from erreur


def _lire_sans_lien(
    fichier: Path | str, maximum: int, *, dir_fd: int | None = None
) -> tuple[os.stat_result, bytes]:
    """L'etat et les octets de `fichier` (relatif a `dir_fd` s'il est donne),
    regulier, d'au plus `maximum` octets, ouvert sans suivre de lien au dernier
    composant (`O_NOFOLLOW` ; les ancetres, si).

    `OSError` si l'ouverture ou une lecture echoue, `ValueError` s'il n'est pas
    regulier ou depasse `maximum`. `O_NONBLOCK` : un FIFO ne bloque pas l'ouverture
    (meme raison que `lecture.lire_octets_regulier`)."""
    descripteur = os.open(
        fichier,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        dir_fd=dir_fd,
    )
    try:
        etat = os.fstat(descripteur)
        if not stat.S_ISREG(etat.st_mode):
            raise ValueError("pas un fichier regulier")
        lu = bytearray()
        while len(lu) <= maximum:
            morceau = os.read(descripteur, maximum + 1 - len(lu))
            if not morceau:
                return etat, bytes(lu)
            lu += morceau
        raise ValueError("fichier trop grand")
    finally:
        os.close(descripteur)


def _exiger_managed(managed: Path) -> None:
    """Exige `managed` egal octet pour octet a `rendre_settings_managed()`, regulier,
    au proprietaire `PROPRIETAIRE_MANAGED`, sans ecriture du groupe ni des autres.

    Lien, non regulier, illisible, plus de `MANAGED_MAX` octets, autre proprietaire
    ou bit d'ecriture tiers : `MANAGED_ILLISIBLE`. Son dossier aussi : il doit etre
    un repertoire, pas un lien, au meme proprietaire et sans ecriture tierce, et ne
    porter aucune des `VOISINS_MANAGED` ; ses autres entrees sont tolerees. Rien
    n'est corrige : l'installer est un geste de root (docs/EXPLOITATION.md §3.2)."""
    try:
        rendu = rendre_settings_managed().encode()
    except Exception as erreur:
        raise LectureRefusee(CodeLecture.MANAGED_RENDU) from erreur
    try:
        etat, contenu = _lire_sans_lien(managed, MANAGED_MAX)
    except FileNotFoundError as erreur:
        raise LectureRefusee(CodeLecture.MANAGED_ABSENT) from erreur
    except (OSError, ValueError) as erreur:
        raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE) from erreur
    if etat.st_uid != PROPRIETAIRE_MANAGED or etat.st_mode & ECRITURE_TIERCE:
        raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE)
    _exiger_dossier_managed(managed.parent)
    if contenu != rendu:
        raise LectureRefusee(CodeLecture.MANAGED_DIFFERENT)


def _exiger_dossier_managed(dossier: Path) -> None:
    """`MANAGED_ILLISIBLE` si `dossier` est un lien, n'est pas un repertoire, n'est pas
    a `PROPRIETAIRE_MANAGED`, s'ecrit par le groupe ou les autres, ou porte l'une des
    `VOISINS_MANAGED` (sans suivre de lien) ; une lecture en echec aussi. Les
    voisines s'examinent dans le repertoire ouvert, celui dont l'etat est verifie.

    Ouvert en `O_PATH` : un dossier traversable (`x`) mais non listable (0711) laisse
    lancer, comme le moteur qui lit le fichier par son chemin ; non traversable, la
    voisine ne s'examine pas (`EACCES`, `MANAGED_ILLISIBLE`). Source : passe adverse
    2/3 (registre V0-2b2b, N2) ; `O_PATH` + `fstat` + `fstatat` mesures par elle."""
    try:
        if Path(dossier).name in ("", ".."):
            raise OSError(errno.EINVAL, "managed : dernier composant sans nom")
        descripteur = os.open(
            dossier,
            os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )
    except OSError as erreur:
        raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE) from erreur
    try:
        try:
            etat = os.fstat(descripteur)
        except OSError as erreur:
            raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE) from erreur
        if etat.st_uid != PROPRIETAIRE_MANAGED or etat.st_mode & ECRITURE_TIERCE:
            raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE)
        for nom in VOISINS_MANAGED:
            try:
                os.stat(nom, dir_fd=descripteur, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError as erreur:
                raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE) from erreur
            raise LectureRefusee(CodeLecture.MANAGED_ILLISIBLE)
    finally:
        os.close(descripteur)


def _exiger_document(lecteur: Path, nom: str) -> None:
    """Exige `nom` dans la boite d'entree de `lecteur`, conforme au depot
    (`document_conforme`), sans le garder. Codes de `_dans_la_boite`."""
    _dans_la_boite(lecteur, nom, document_conforme)


def _relire_document(lecteur: Path, nom: str) -> bytes:
    """Les octets du document `nom` de la boite d'entree de `lecteur`, conformes au
    depot : ce que `document_conforme` exige, sur les octets rendus (codes de
    `_dans_la_boite`).

    Ouvert par descripteur dans la boite, sans suivre de lien, `O_NONBLOCK`
    (`_lire_sans_lien`) ; regulier, un seul lien, 0400 (`depot._etat_conforme`), au
    plus `TAILLE_MAX_DOCUMENT` octets, et `nom_document` des octets egal a `nom` :
    l'empreinte et l'extension sont celles des octets lus, pas d'une lecture
    anterieure. Lus en entier en memoire (10 Mio au plus)."""
    return _dans_la_boite(lecteur, nom, _lire_conforme)


def _lire_conforme(boite: int, nom: str) -> bytes | Literal[False]:
    """Les octets de `nom` dans `boite`, ou `False` sur une alteration attestee.

    Comme `document_conforme` a l'ouverture : une ouverture en echec est une
    alteration si l'etat du nom, lu sans suivre de lien, n'est pas conforme ; sinon
    elle remonte (`FileNotFoundError` pour un nom absent). Contrairement a lui, un
    echec de `fstat` ou de lecture est juge de la meme facon (`False`, donc
    NON_CONFORME pour `accepter_sortie`) la ou `document_conforme` le laisse
    remonter (ILLISIBLE pour `lancer_lecteur`)."""
    try:
        etat, octets = _lire_sans_lien(nom, TAILLE_MAX_DOCUMENT, dir_fd=boite)
    except FileNotFoundError:
        raise
    except OSError:
        if not _etat_conforme(os.stat(nom, dir_fd=boite, follow_symlinks=False)):
            return False
        raise
    except ValueError:
        # Non regulier ou au-dela de `TAILLE_MAX_DOCUMENT` (`_lire_sans_lien`).
        return False
    if not _etat_conforme(etat) or nom_document(octets) != nom:
        return False
    return octets


def _dans_la_boite[T](
    lecteur: Path, nom: str, examiner: Callable[[int, str], T | Literal[False]]
) -> T:
    """Ouvre la boite d'entree de `lecteur` et rend `examiner(boite, nom)`.

    La boite s'ouvre par descripteur, sans suivre de lien. Boite absente ou document
    absent : `DOCUMENT_ABSENT` ; alteration attestee (`examiner` rend `False` : lien,
    non regulier, autre mode, plusieurs liens, trop grand, empreinte fausse) :
    `DOCUMENT_NON_CONFORME` ; document qui ne se lit pas autrement :
    `DOCUMENT_ILLISIBLE`, une panne. Une boite qui ne s'ouvre pas pour une autre
    raison, dont l'etat ne se lit pas ou qui n'est pas privee, est un ecart des
    chemins (`CHEMINS`), pas du document."""
    try:
        repertoire = ouvrir_repertoire(lecteur)
    except OSError as erreur:
        raise LectureRefusee(CodeLecture.CHEMINS) from erreur
    try:
        try:
            boite = ouvrir_repertoire(BOITE_ENTREE, dir_fd=repertoire)
        except FileNotFoundError as erreur:
            raise LectureRefusee(CodeLecture.DOCUMENT_ABSENT) from erreur
        except OSError as erreur:
            raise LectureRefusee(CodeLecture.CHEMINS) from erreur
        try:
            try:
                exiger_repertoire_prive(boite, "boite d'entree", LancementRefuse)
            except (LancementRefuse, OSError) as erreur:
                raise LectureRefusee(CodeLecture.CHEMINS) from erreur
            try:
                examine = examiner(boite, nom)
            except FileNotFoundError as erreur:
                raise LectureRefusee(CodeLecture.DOCUMENT_ABSENT) from erreur
            except OSError as erreur:
                raise LectureRefusee(CodeLecture.DOCUMENT_ILLISIBLE) from erreur
            if examine is False:
                raise LectureRefusee(CodeLecture.DOCUMENT_NON_CONFORME)
            return examine
        finally:
            os.close(boite)
    finally:
        os.close(repertoire)


def chemin_document(lecteur: Path, nom: str) -> str:
    """Le chemin du document `nom` tel que le prompt le donne au modele, et tel que
    la preuve l'attend dans `file_path`.

    Sans normalisation : le crochet n'admet qu'un chemin deja normal et la politique
    exige que son `realpath` lui soit egal (registre SL4b1b2a) ; normaliser ici ne
    pourrait qu'admettre plus. `lecteur` est le chemin resolu de `_verifier_chemins`."""
    return f"{lecteur}/{BOITE_ENTREE}/{nom}"


def _argv(moteur: str, lecteur: Path, nom: str) -> tuple[str, ...]:
    """Les arguments du `-p`, et eux seuls : aucune autre option (registre, §4)."""
    chemin = chemin_document(lecteur, nom)
    return (
        moteur,
        "-p",
        "--agent",
        PRINCIPAL_LECTEUR,
        "--output-format",
        "json",
        "--no-session-persistence",
        "--json-schema",
        schema_json_lecteur(),
        "--model",
        MODELE_LECTEUR,
        "--max-turns",
        str(MAX_TOURS_LECTEUR),
        "--",
        PROMPT.format(chemin=chemin),
    )


def _lancer(
    argv: tuple[str, ...],
    environnement: Mapping[str, str],
    repertoire: Path,
    *,
    verrou: int | None,
    delai_s: float,
    sortie_max: int,
    entree: int | None = None,
) -> tuple[bytes, int, bytes, bool]:
    """Lance `argv` dans son propre groupe, lit stdout et stderr bornes, arrete le
    groupe. Rend `(stdout, code, stderr, stderr_tronque)`, les champs de
    `ResultatMoteur` hors `repere`, que `_lancer_lecteur_sous` ajoute.

    Partage par le Lecteur et le resumeur (`resumeur_claude_code`, V0-3d) : le
    Lecteur passe son `verrou` et laisse `entree` a `None` (stdin sur `/dev/null`,
    comme avant le partage) ; le resumeur ne passe aucun verrou (`None` : aucun
    descripteur herite au-dela de 0 a 2) et donne en `entree` le descripteur dont
    le chef lit son stdin. `Popen` le duplique en 0 dans le fils ; le parent le
    garde ouvert et ne le ferme pas : il est a l'appelant. Ce qui est dit du verrou
    ci-dessous ne vaut que s'il est passe.

    `start_new_session` : le chef est seul de son groupe, de pgid son pid, des le
    retour de `Popen` (qui attend l'`exec` sur son tube d'erreur : lu dans
    `subprocess.Popen._execute_child`, CPython 3.14.7). Le chef n'est recolte
    qu'apres SIGKILL au groupe : tant qu'il ne l'est pas, son pid, donc le pgid, ne
    peut pas etre reattribue, a condition que SIGCHLD ne soit pas ignore (sinon le
    noyau le recolte seul, et `wait` rend 0 : mesure le 2026-11-10, d'ou le refus
    `SIGCHLD_IGNORE` avant tout lancement) ; sa fin s'observe par `pidfd`, sans
    `wait`. Sur un zombie, `pidfd_open` reussit et `killpg` atteint le groupe
    (mesure le 2026-11-10, Python 3.14.7, noyau local). Un descendant qui quitte le
    groupe (`setsid`) echappe a l'arret : c'est le cas de chaque crochet `command`
    du moteur (ci-dessous).

    Le chef herite de `verrou` (`pass_fds`) et recoit SIGKILL a la mort de
    l'appelant (`_mourir_avec_le_parent`) : si l'appelant meurt sans passer par
    l'arret du groupe, le verrou reste tenu tant qu'un membre qui en a herite vit,
    et Sophia comme un autre Lecteur sont refuses ; un moteur ne tourne jamais sous
    un profil reecrit par un autre lancement. Mesure le 2026-11-10 (Python 3.14.7,
    noyau local, faux chef) : sans PDEATHSIG, l'orphelin vit et tient le `flock` ;
    avec, il recoit SIGKILL et le verrou se libere ; dans le parent, le descripteur
    reste non heritable apres `Popen` (`os.get_inheritable`), il n'est ouvert que
    dans le fils. Le verrou n'est tenu que par le chef : un crochet `command` du
    moteur tourne dans sa propre session (pid = pgid = sid), avec les seuls fd 0 a 2
    (mesure le 2026-11-10, moteur 2.1.322, crochet SessionStart, hors reseau) ; il
    n'est donc ni atteint par `killpg` ni tenu par le verrou. Qu'il survive a la
    mort de l'appelant et du chef, et que le moteur lui envoie SIGTERM pendant la
    grace : mesure de la passe adverse 1/3 (registre V0-2b2b, H4), non refaite ici ;
    PreToolUse non mesure. Une ligne de crochet peut donc arriver au journal apres
    le retour (SL4b2).

    Signaux masques de l'appel de `Popen` a l'entree du `try` : un signal recu
    entre-temps attend le demasquage, qui le leve dans le `try` (mesure le
    2026-11-10 : SIGINT en attente, `KeyboardInterrupt` leve par l'appel de
    demasquage), jamais avec un chef lance sans arret garanti. Le masque d'avant est
    lu sans rien changer (`SIG_BLOCK` d'un ensemble vide), puis le blocage se fait
    dans le `try` dont le `finally` retablit ce masque lu : un gestionnaire qui leve
    pendant l'appel de blocage lui-meme ne laisse pas le fil tout bloque : l'appel C
    `_signal.pthread_sigmask` execute les gestionnaires en attente apres avoir change
    le masque (mesure de la passe adverse 2/3 : sous LD_PRELOAD qui leve SIGUSR1 juste
    avant le vrai appel, `_signal.pthread_sigmask` appele sans le `try` leve, masque
    deja bloque). Le blocage doit donc rester dans le `try`. Le fils retablit
    le masque avant l'`exec`, moins `ARRETS_DU_TERMINAL` : un appelant qui les bloque
    (`reprise._vider_une_fois`) ne transmet pas ce blocage au moteur, qui les recoit
    debloques quel que soit le masque de l'appelant ; le parent, lui, retrouve son
    masque entier dans le `finally`.

    stdout et stderr sont lus dans une seule boucle (`_suivre`), sans jamais cesser
    de lire l'un quand l'autre se tait, jusqu'a la fin du chef ; puis le groupe recoit
    SIGKILL, et stdout encore tenu (par un descendant, ou des octets encore dans le
    tube) est lu jusqu'a sa fin, sous la meme echeance, stderr avec lui. La fin de
    stderr, elle, n'est jamais attendue : a la fin de stdout, ce que son tube contient
    deja est lu sans attendre (`_vider`) et le tube ferme. Un descendant hors du
    groupe (`setsid`, `setpgid`), que `killpg` n'atteint pas, qui ne garde que stderr
    ne fait donc ni attendre ni refuser le `-p` ; ce qu'il ecrit ensuite est perdu
    (et il recoit EPIPE ou SIGPIPE : pipe(7), non mesure ici). Un descendant hors du
    groupe qui garde stdout fait attendre jusqu'a l'echeance (F9, SL4b2).

    Pendant la grace d'un arret sur refus, aucun tube n'est lu (`_arreter_groupe`) :
    un moteur qui ecrit sur un tube deja plein (un octet suffit apres un
    STDOUT_DEPASSE, ou pendant un flot de stderr ; mesure de la passe adverse 4,
    registre V0-2b2b : crochet vivant au retour) y reste bloque jusqu'au SIGKILL,
    `GRACE_ARRET_S` au plus, et peut ne pas finir son menage, dont l'arret de ses
    crochets (reproduction de la passe adverse 3/3, S1-5, registre V0-2b2b).

    Sur un refus ou une exception, ni stdout ni stderr ne sortent : les tampons sont
    vides, et les cadres appeles (`_suivre`), qui en gardent des morceaux en
    variables locales, sont effaces (`traceback.clear_frames`) avant que
    l'exception remonte. Une exception du suivi devient `MOTEUR_ARRETE` sans
    cause ; `KeyboardInterrupt` et `SystemExit` remontent tels quels, cadres
    effaces.
    """
    _exiger_sigchld_suivi()
    try:
        prctl = _prctl()
    except (OSError, AttributeError) as erreur:
        raise LectureRefusee(CodeLecture.MOTEUR_NON_LANCE) from erreur
    echeance = time.monotonic() + delai_s
    lu = bytearray()
    erreurs = _Erreurs()
    processus = None
    pidfd = None
    # Le chef est sorti de lui-meme : les restes du groupe sont tues sans grace.
    sorti = False
    refus = None
    cause = None
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        try:
            signal.pthread_sigmask(signal.SIG_BLOCK, signal.valid_signals())
            processus = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL if entree is None else entree,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=repertoire,
                env=dict(environnement),
                close_fds=True,
                pass_fds=() if verrou is None else (verrou,),
                start_new_session=True,
                preexec_fn=_mourir_avec_le_parent(  # noqa: PLW1509 - mono-fil.
                    os.getpid(), masque - ARRETS_DU_TERMINAL, prctl
                ),
            )
        except (OSError, ValueError, subprocess.SubprocessError) as erreur:
            refus, cause = CodeLecture.MOTEUR_NON_LANCE, erreur
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, masque)
        if processus is not None:
            try:
                pidfd = os.pidfd_open(processus.pid)
            except OSError as erreur:
                # Le moteur est lance : il est arrete ci-dessous, grace comprise.
                # Rien n'est encore lu des tubes, la cause peut etre chainee.
                refus, cause = CodeLecture.MOTEUR_ARRETE, erreur
        if pidfd is not None:
            sortie = processus.stdout.fileno()
            ouverts = {sortie, processus.stderr.fileno()}
            try:
                _suivre(ouverts, sortie, pidfd, lu, sortie_max, erreurs, echeance)
                sorti = True
                _signaler_groupe(processus.pid, signal.SIGKILL)
                if sortie in ouverts:
                    # Un descendant tenait stdout : il vient de recevoir SIGKILL, sauf
                    # hors du groupe (F9).
                    _suivre(ouverts, sortie, None, lu, sortie_max, erreurs, echeance)
                if ouverts:
                    # stderr seul encore tenu : jamais attendu (passe adverse 3/3, S1-1).
                    _vider(ouverts.pop(), erreurs)
            except _Echeance:
                refus = CodeLecture.ECHEANCE
            except _Depassement:
                refus = CodeLecture.STDOUT_DEPASSE
    except BaseException as erreur:
        lu.clear()
        erreurs.octets.clear()
        if processus is None:
            # Rien n'est lance ni lu : l'exception remonte telle quelle.
            raise
        traceback.clear_frames(erreur.__traceback__)
        if not isinstance(erreur, Exception):
            raise
        refus, cause = CodeLecture.MOTEUR_ARRETE, None
    finally:
        try:
            if processus is not None:
                try:
                    _arreter_groupe(processus, pidfd, 0 if sorti else GRACE_ARRET_S)
                finally:
                    if pidfd is not None:
                        os.close(pidfd)
                    try:
                        processus.stdout.close()
                    finally:
                        processus.stderr.close()
        except BaseException:
            lu.clear()
            erreurs.octets.clear()
            raise
    # Hors de tout `except` : ni `__context__` ni cadre ne garde stdout ou stderr.
    if refus is not None:
        lu.clear()
        erreurs.octets.clear()
        raise LectureRefusee(refus) from cause
    return bytes(lu), processus.returncode, bytes(erreurs.octets), erreurs.tronque


def _compte(entree: Entree, annules: frozenset[str]) -> bool:
    """`entree` est un `PreToolUse` permis, d'identifiant connu et non suivi d'un
    refus au meme identifiant (permis non journalise puis `journal_indisponible` :
    `crochet_claude_code._traiter` ; ce couple est classe `PREUVE_CROCHET` avant
    l'annulation, qui reste une defense). Ce refus correctif s'ecrit au mieux : s'il ne
    l'a pas ete, rien ne distingue le permis d'un autre, et il compte (meme classe
    que « permis ne prouve pas l'execution »)."""
    return (
        entree.evenement is Evenement.AVANT_OUTIL
        and entree.verdict is Verdict.PERMIS
        and entree.tool_use_id != ABSENT
        and entree.tool_use_id not in annules
    )


def _exiger_crochet_sain(
    entrees: Iterable[Entree], *, session: str, document: str
) -> tuple[Entree, ...]:
    """Les trois premieres etapes de `exiger_preuve_crochet`, dans son ordre : rend
    les lignes `PreToolUse` de `session`, ou leve `PREUVE_ABSENTE`,
    `PREUVE_PRINCIPAL` ou `PREUVE_CROCHET` (le crochet, son profil ou le journal
    est en panne). Seule definition de ces etapes : `exiger_preuve_crochet` et la
    branche enveloppe de `_accepter` l'appellent. Pure ; `entrees` n'est parcouru
    qu'une fois.

    `PREUVE_CROCHET` : un refus `journal_indisponible`, ou un refus de tout motif
    d'un `Read` de `tool_input` d'empreinte attendue (`{"file_path": document}`).
    Aucun motif n'y est imputable au document (decision de la personne, contrat
    correctif passe 1 SL4b2b, C2) : `depot.document_conforme`, controle avant le
    `-p`, exige du contenu ce qu'exige `politique._empreinte_conforme` et le mode
    0400 en plus (lu, `depot.py`, `document_conforme`) ; les controles de chemin de
    `politique._sous_boite` portent sur `chemin_document`, que notre code tire (non
    verifie au-dela). Et ces deux fonctions rendent le refus du document
    (`hors_boite`, `document_invalide`) sur une `OSError` du crochet lui-meme
    (lu, `politique.py`, leurs `except OSError, ValueError`). Un document altere
    pendant le `-p` donne donc `PREUVE_CROCHET` une fois, puis l'alteration au
    lancement suivant."""
    if type(session) is not str or not SESSION.fullmatch(session):
        raise LectureRefusee(CodeLecture.PREUVE_ABSENTE)
    lignes = tuple(
        entree
        for entree in entrees
        if entree.session == session and entree.evenement is Evenement.AVANT_OUTIL
    )
    if not lignes:
        raise LectureRefusee(CodeLecture.PREUVE_ABSENTE)
    if any(
        entree.principal != PRINCIPAL_LECTEUR or entree.appelant != APPELANT_PRINCIPAL
        for entree in lignes
    ):
        raise LectureRefusee(CodeLecture.PREUVE_PRINCIPAL)
    attendue = empreinte({"file_path": document})
    if any(
        entree.verdict is Verdict.REFUSE
        and (
            entree.motif is Motif.JOURNAL_INDISPONIBLE
            or (entree.outil == "Read" and entree.empreinte_entree == attendue)
        )
        for entree in lignes
    ):
        raise LectureRefusee(CodeLecture.PREUVE_CROCHET)
    return lignes


def exiger_preuve_crochet(
    entrees: Iterable[Entree], *, session: str, document: str
) -> None:
    """Exige, parmi `entrees`, la trace des crochets du Lecteur pour `session`.

    D'abord `_exiger_crochet_sain` : seules comptent les lignes `PreToolUse` de
    `session` (en dehors de sa grammaire : `PREUVE_ABSENTE`) ; aucune :
    `PREUVE_ABSENTE`. Chacune doit etre du principal du Lecteur, en fil principal :
    sinon `PREUVE_PRINCIPAL`. Puis aucun refus `journal_indisponible`, ni refus d'un
    `Read` de `tool_input` d'empreinte attendue, quel que soit son motif : sinon
    `PREUVE_CROCHET`, le crochet ou son profil est en panne. Puis aucun refus
    `autre_document` (d'une autre empreinte, ou d'un autre outil) : sinon
    `PREUVE_AUTRE_DOCUMENT`, le modele a voulu lire un autre document de la boite.
    Les refus d'autres motifs, hors `Read` d'empreinte attendue, ne refusent pas a
    eux seuls. Puis au moins
    un `Read` permis, classe lecture, sans motif, de `tool_input` exactement
    `{"file_path": document}` (son empreinte : le journal n'a pas de chemin), sinon
    `PREUVE_LECTURE` ; et au moins un `StructuredOutput` permis, classe sortie,
    sinon `PREUVE_SORTIE`. Un refus `PreToolUse` annule le permis de meme
    identifiant, s'il a ete ecrit (`_compte`) : le seul couple que le vrai crochet ecrit
    (`journal_indisponible`) est deja classe `PREUVE_CROCHET` avant cette annulation,
    qui reste une defense pour un couple que le crochet n'ecrit pas aujourd'hui. Les autres lignes de la session
    (apres coup, changement de config...) sont ignorees en entier, regle du
    principal comprise : un `PostToolUse` n'a pas d'`agent_type` et s'ecrit a
    appelant absent (passe adverse 1/3 SL4b1b2a, vrai crochet) ; un sous-agent reste
    pris par ses `PreToolUse`. Les autres sessions et `t` n'entrent pas dans la
    decision ; l'ordre des deux outils n'est pas exige. Rien n'est lu ni ecrit.

    Un refus du crochet sans ligne (echeance, erreur interne, crochet tue :
    `crochet_claude_code`, `_issue_en_echec`) n'est vu par aucune de ces etapes :
    sans autre `Read` permis du document, il donne `PREUVE_LECTURE` (residuel
    accepte, contrat correctif passe 1 SL4b2b, C3)."""
    lignes = _exiger_crochet_sain(entrees, session=session, document=document)
    refus = tuple(entree for entree in lignes if entree.verdict is Verdict.REFUSE)
    attendue = empreinte({"file_path": document})
    if any(entree.motif is Motif.AUTRE_DOCUMENT for entree in refus):
        raise LectureRefusee(CodeLecture.PREUVE_AUTRE_DOCUMENT)
    annules = frozenset(entree.tool_use_id for entree in refus)
    if not any(
        _compte(entree, annules)
        and entree.outil == "Read"
        and entree.classe is ClasseAction.LECTURE
        and entree.motif is None
        and entree.empreinte_entree == attendue
        for entree in lignes
    ):
        raise LectureRefusee(CodeLecture.PREUVE_LECTURE)
    if not any(
        _compte(entree, annules)
        and entree.outil == "StructuredOutput"
        and entree.classe is ClasseAction.SORTIE
        for entree in lignes
    ):
        raise LectureRefusee(CodeLecture.PREUVE_SORTIE)


def _relire_journal(
    preparation: PreparationLecteur,
    repere: Repere,
    *,
    lire_attributs: LireAttributs,
    maximum: int,
) -> tuple[Entree, ...]:
    """Les entrees du journal de `preparation` depuis `repere`, au plus `maximum`
    octets (`journal.relire_depuis`). SIGCHLD ignore : `SIGCHLD_IGNORE`, sans relire.
    Journal absent, illisible, remplace, altere ou trop long : `PREUVE_JOURNAL`,
    cause chainee. Seule lecture du journal pour la preuve : `verifier_preuve_crochet`
    et la branche enveloppe de `_accepter` l'appellent."""
    _exiger_sigchld_suivi()
    try:
        entrees = relire_depuis(
            preparation.chemins.journal,
            repere,
            maximum=maximum,
            lire_attributs=lire_attributs,
        )
    except (JournalIndisponible, JournalAltere, OSError) as erreur:
        raise LectureRefusee(CodeLecture.PREUVE_JOURNAL) from erreur
    return entrees


def verifier_preuve_crochet(
    preparation: PreparationLecteur,
    repere: Repere,
    *,
    session: str,
    nom: str,
    lire_attributs: LireAttributs = lire_attributs_fd,
    maximum: int = FENETRE_MAX,
) -> None:
    """Relit le journal de `preparation` depuis `repere` (`_relire_journal`, au plus
    `maximum` octets) et exige la preuve de crochet de `session` sur le document
    `nom` (`exiger_preuve_crochet`).

    Le journal est celui que les crochets recoivent (`rendre_profil`), jamais un
    autre. Nom hors `NOM_DOCUMENT` : `DOCUMENT_NOM`. Journal absent, illisible,
    remplace, altere ou trop long depuis le repere : `PREUVE_JOURNAL`, cause chainee.
    SIGCHLD ignore par l'appelant : `SIGCHLD_IGNORE`, sans relire le journal, comme
    `lancer_lecteur` (l'attente du verrou recolte un processus auxiliaire :
    `journal._verrouiller_partage`).
    """
    if type(nom) is not str or not NOM_DOCUMENT.fullmatch(nom):
        raise LectureRefusee(CodeLecture.DOCUMENT_NOM)
    entrees = _relire_journal(
        preparation, repere, lire_attributs=lire_attributs, maximum=maximum
    )
    exiger_preuve_crochet(
        entrees,
        session=session,
        document=chemin_document(preparation.chemins.lecteur, nom),
    )


# Le code de `accepter_sortie` pour chaque refus de la publication.
_CODES_PUBLICATION = {
    CodePublication.SORTIES: CodeLecture.SORTIES,
    CodePublication.PRESENTE: CodeLecture.SORTIE_PRESENTE,
    CodePublication.ECRITURE: CodeLecture.PUBLICATION,
}


def accepter_sortie(
    preparation: PreparationLecteur,
    nom: str,
    resultat: ResultatMoteur,
    *,
    comptes: Mapping[str, str] = AUCUN_COMPTE,
    lire_attributs_journal: LireAttributs = lire_attributs_fd,
) -> str:
    """Accepte ce que `lancer_lecteur` a rendu pour le document `nom` : range ses
    textes dans le magasin de `preparation`, publie la sortie rebatie dans ses
    sorties, et rend le nom publie (`magasin.publier_sortie`).

    Dans l'ordre, le premier echec levant `LectureRefusee` : `nom` hors
    `NOM_DOCUMENT` (`DOCUMENT_NOM`) ; `lire_enveloppe` sur stdout, au plus
    `ENVELOPPE_MAX` octets (`ENVELOPPE`, `detail` : le `CodeEnveloppe`), mais pour
    `TOURS_EPUISES` et `SORTIE_ABSENTE` d'une session de la grammaire du journal,
    d'abord le journal relu depuis `resultat.repere` (`PREUVE_JOURNAL`, ou
    `SIGCHLD_IGNORE`) et `_exiger_crochet_sain` sur cette session (`PREUVE_ABSENTE`,
    `PREUVE_PRINCIPAL` ou `PREUVE_CROCHET`, `detail` : le `CodeEnveloppe`) : une
    panne du crochet fait aussi epuiser les tours au modele, et n'incrimine pas le
    document ; sans telle session, `ENVELOPPE` sans lire le journal (decision de la
    personne, contrat correctif passe 1 SL4b2b) ; code de
    sortie non nul malgre une enveloppe de succes (`MOTEUR_CODE`) ; la preuve de
    crochet de la session de l'enveloppe depuis `resultat.repere`
    (`verifier_preuve_crochet`, ses codes), avant toute validation : une sortie
    rendue sans crochets n'incrimine pas le document ; la sortie deja publiee
    (`magasin.sortie_presente` : `SORTIE_PRESENTE`, ou `SORTIES`) ; les octets du
    document relus dans la boite d'entree (`_relire_document`, codes de
    `_dans_la_boite`) ; `magasin.ranger_sortie`, sans aucun emetteur connu (D9) et
    avec `comptes` (`SortieRejetee` : `SORTIE`, `detail` : son `CodeRejet` ;
    `MagasinRefuse` ou `OSError` : `MAGASIN`) ; enfin `magasin.publier_sortie`
    (`SORTIES`, `SORTIE_PRESENTE` ou `PUBLICATION`, `detail` : le
    `CodePublication`). Le verrou de `preparation` n'est ni repris ni relache, les
    chemins ne sont pas revalides ici (`lancer_lecteur` l'a fait).

    Orphelins : `sortie_presente` faux n'assure pas que la publication reussira
    (sorties 0500, disque plein, `EOPNOTSUPP`, course). Les textes sont alors deja
    ranges. Sur un refus `SORTIES` ou `SORTIE_PRESENTE` (course), celles que cet
    appel a rangees, et elles seules, sont retirees (`magasin.retirer`, retour
    arriere de l'essai, decision V5 SL4b2d). Un refus `ECRITURE` (0500, disque plein,
    `EOPNOTSUPP`/sans `O_TMPFILE` donnent tous `ECRITURE`) peut suivre un lien
    reussi : aucun retrait, toutes en `non_retires`, peut-etre designees par une
    sortie visible (`_retrait_sur_refus`) ; celles qui restent sont portees par
    `LectureRefusee.non_retires`, comme celles que `ranger` n'a pas pu retirer sur
    `MAGASIN`. Restent sans retrait ni signalement : une exception hors refus
    (`KeyboardInterrupt`, `MemoryError`) apres le rangement, et un arret brutal.

    Causes chainees : `PREUVE_JOURNAL` (`_relire_journal` : l'exception du
    journal, qui retient sa fenetre) ; `CHEMINS`, `DOCUMENT_ABSENT` et
    `DOCUMENT_ILLISIBLE` (`_dans_la_boite` : l'`OSError` du systeme de fichiers,
    dont le `filename` est le nom du document, jamais son contenu, ou le
    `LancementRefuse` des chemins). Ils sont leves `from erreur` dans leur `except` :
    la cause est aussi leur `__context__`. Les autres refus n'ont pas de cause et
    sont leves hors de tout `except` du module : leur `__context__` est `None`, ou
    l'exception que l'appelant traitait a l'appel (dans un `except`, un `finally`
    ou un `__exit__` en propagation : chainage de Python) ; pour un refus a cause,
    celle-ci est un cran plus loin, au `__context__` de la cause. Elle n'est pas
    detachee.

    Sur toute exception, les cadres du paquet `sophia` de tout le graphe de
    l'exception (causes, contextes, sous-exceptions d'un groupe, celles de
    l'appelant comprises) sont vides, et avec eux les cadres de la bibliotheque
    standard qu'ils appellent par une chaine de `f_back` (`_vider_cadres`,
    `_cadre_de_sophia`) ; un generateur de la bibliotheque standard n'a pas de
    `f_back` et reste non vide, comme tout cadre qui s'execute. Si la lecture du
    graphe leve (`MemoryError`, exception ou globales de l'appelant piegees), seuls
    les cadres deja choisis sont vides, et ce qui a leve est avale : l'exception
    d'origine sort quand meme, et une `KeyboardInterrupt` arrivee pendant le
    vidage est perdue. Le cadre de `accepter_sortie`, qui s'execute, delie ses
    arguments avant de relever, dans tous les cas. Restent a l'appelant, non
    vides : ses propres cadres, dont ceux de `lire_attributs_journal` ou de
    `comptes` executes pendant l'appel, qui peuvent retenir ce que le module leur
    passe ; et le contenu de son exception, chainee comme dit plus haut. Une
    `ValueError` qui n'est pas un `SortieRejetee` (`rebatir_pour_sophia`) est un
    defaut de notre code et remonte, comme `KeyboardInterrupt` et `MemoryError`.
    Rien n'est journalise.
    """
    try:
        return _accepter(
            preparation,
            nom,
            resultat,
            comptes=comptes,
            lire_attributs_journal=lire_attributs_journal,
        )
    except BaseException as erreur:
        try:
            _vider_cadres(erreur)
        except BaseException:  # noqa: BLE001, S110 - au mieux : l'origine sort.
            # Ce que leve `_vider_cadres`, apres avoir vide ce qu'il avait choisi,
            # y compris `KeyboardInterrupt`, est avale : l'exception d'origine
            # reste celle que releve le `raise` nu (mesure le 2026-11-12, Python
            # 3.14.7).
            pass
        finally:
            # Le cadre courant ne se vide pas (il s'execute) : on delie ses
            # arguments avant le `raise` nu, pour que la trace n'en retienne rien.
            del preparation, nom, resultat, comptes, lire_attributs_journal
        raise


def _retrait_sur_refus(
    chemins: _Chemins,
    nom: str,
    publication: CodePublication,
    references: Iterable[str],
) -> tuple[str, ...]:
    """Le retour arriere des textes ranges par cet appel, apres un refus de publier.

    Retrait (`magasin.retirer`) seulement quand le code prouve qu'aucun lien n'a eu
    lieu : `SORTIES` (leve par `_ouvrir_sorties`, avant tout lien) et `PRESENTE`
    (EEXIST de `os.link` : pas de lien). `ECRITURE` est le seul code qui peut suivre
    un `os.link` reussi (`magasin._lier_sortie` : fermeture ou `fsync(sorties)` en
    echec, puis `unlink` au mieux, lu magasin.py:448-459) : on ne sait alors pas si
    la sortie visible designe ces textes, ni si elle est la notre ; aucun retrait,
    aucune relecture de `sortie_presente` (decision de la personne, passe adverse
    2/3 SL4b2d : une sortie presente peut etre celle d'un autre), toutes les
    references rendues comme non retirees, a verifier contre
    `sorties/<empreinte>.json` avant tout retrait manuel. Residuel accepte :
    `PRESENTE` apres un lien reel, sur un systeme de fichiers non POSIX (hors
    deploiement, `sorties` local)."""
    references = tuple(references)
    if not references:
        return ()
    if publication is CodePublication.ECRITURE:
        return references
    return retirer(chemins.magasin, references)


def _accepter(
    preparation: PreparationLecteur,
    nom: str,
    resultat: ResultatMoteur,
    *,
    comptes: Mapping[str, str],
    lire_attributs_journal: LireAttributs,
) -> str:
    """Le corps de `accepter_sortie`. Chaque refus est decide dans son `except` et
    leve apres lui (motif `magasin._encoder`)."""
    if type(nom) is not str or not NOM_DOCUMENT.fullmatch(nom):
        raise LectureRefusee(CodeLecture.DOCUMENT_NOM)
    chemins = preparation.chemins
    enveloppe: CodeEnveloppe | None = None
    session_rejetee: str | None = None
    try:
        session, brut = lire_enveloppe(resultat.stdout, ENVELOPPE_MAX)
    except EnveloppeRejetee as erreur:
        enveloppe, session_rejetee = erreur.code, erreur.session
    if enveloppe is not None:
        if enveloppe in _ENVELOPPE_APRES_CROCHET and session_rejetee is not None:
            _exiger_crochet_sain_enveloppe(
                preparation,
                resultat.repere,
                enveloppe,
                session=session_rejetee,
                nom=nom,
                lire_attributs=lire_attributs_journal,
            )
        raise LectureRefusee(CodeLecture.ENVELOPPE, enveloppe)
    if resultat.code != 0:
        raise LectureRefusee(CodeLecture.MOTEUR_CODE)
    verifier_preuve_crochet(
        preparation,
        resultat.repere,
        session=session,
        nom=nom,
        lire_attributs=lire_attributs_journal,
    )
    publication: CodePublication | None = None
    try:
        presente = sortie_presente(chemins.sorties, nom)
    except PublicationRefusee as erreur:
        publication = erreur.code
    if publication is not None:
        raise LectureRefusee(_CODES_PUBLICATION[publication], publication)
    if presente:
        raise LectureRefusee(CodeLecture.SORTIE_PRESENTE)
    octets = _relire_document(chemins.lecteur, nom)
    refus: CodeLecture | None = None
    rejet: CodeRejet | None = None
    restes: tuple[str, ...] = ()
    references: list[str] = []
    try:
        sortie = ranger_sortie(
            brut,
            magasin=chemins.magasin,
            document=octets,
            emetteurs=frozenset(),
            comptes=comptes,
            references=references,
        )
    except SortieRejetee as erreur:
        # Avant tout `except ValueError` : `SortieRejetee` en est une.
        refus, rejet = CodeLecture.SORTIE, erreur.code
    except (MagasinRefuse, OSError) as erreur:
        refus = CodeLecture.MAGASIN
        # Pose par `ranger` sur l'exception qui le traverse (magasin.py:139-147),
        # absent si l'echec precede toute creation.
        restes = tuple(getattr(erreur, "non_retires", ()))
    if refus is not None:
        raise LectureRefusee(refus, rejet, non_retires=restes)
    try:
        publie = publier_sortie(chemins.sorties, nom, sortie)
    except PublicationRefusee as erreur:
        publication = erreur.code
    if publication is not None:
        restes = _retrait_sur_refus(chemins, nom, publication, references)
        raise LectureRefusee(
            _CODES_PUBLICATION[publication], publication, non_retires=restes
        )
    return publie


# Enveloppes classees DOCUMENT qu'une panne du crochet provoque aussi : le modele
# reessaie un `Read` refuse jusqu'a `MAX_TOURS_LECTEUR` (passe adverse 1/3 SL4b2b,
# constat 1, repro R1). Jugees apres `_exiger_crochet_sain` (contrat correctif
# passe 1 SL4b2b, C1).
_ENVELOPPE_APRES_CROCHET = frozenset(
    {CodeEnveloppe.TOURS_EPUISES, CodeEnveloppe.SORTIE_ABSENTE}
)


def _exiger_crochet_sain_enveloppe(
    preparation: PreparationLecteur,
    repere: Repere,
    enveloppe: CodeEnveloppe,
    *,
    session: str,
    nom: str,
    lire_attributs: LireAttributs,
) -> None:
    """Avant de croire `enveloppe` : relit le journal de `preparation` depuis
    `repere` (`_relire_journal`, au plus `FENETRE_MAX` octets : `PREUVE_JOURNAL`,
    cause chainee) et y exige `_exiger_crochet_sain` pour `session` sur le document
    `nom`. S'il refuse : `LectureRefusee` de son code (`PREUVE_ABSENTE`,
    `PREUVE_PRINCIPAL` ou `PREUVE_CROCHET`), `detail` : `enveloppe`, levee hors de
    tout `except`. Sinon ne rend rien, l'appelant leve `ENVELOPPE`."""
    entrees = _relire_journal(
        preparation, repere, lire_attributs=lire_attributs, maximum=FENETRE_MAX
    )
    refus: CodeLecture | None = None
    try:
        _exiger_crochet_sain(
            entrees,
            session=session,
            document=chemin_document(preparation.chemins.lecteur, nom),
        )
    except LectureRefusee as erreur:
        refus = erreur.code
    if refus is not None:
        raise LectureRefusee(refus, enveloppe)


# L'issue de chaque `CodeLecture`, sauf ENVELOPPE et SORTIE, classes par leur
# `detail`. Valeur inconnue du moteur, a version figee : derive du moteur, donc
# SYSTEMIQUE dans le doute (registre V0-2b2b, SL4b2b).
_ISSUES: dict[CodeLecture, Issue] = {
    # Avant le `-p`.
    CodeLecture.CHEMINS: Issue.SYSTEMIQUE,
    CodeLecture.CHEMIN_LECTEUR: Issue.SYSTEMIQUE,
    CodeLecture.VERROU: Issue.SYSTEMIQUE,
    CodeLecture.VERROU_TENU: Issue.SYSTEMIQUE,
    CodeLecture.CONFIG: Issue.SYSTEMIQUE,
    CodeLecture.JOURNAL: Issue.SYSTEMIQUE,
    CodeLecture.MANAGED_RENDU: Issue.SYSTEMIQUE,
    CodeLecture.MANAGED_ABSENT: Issue.SYSTEMIQUE,
    CodeLecture.MANAGED_ILLISIBLE: Issue.SYSTEMIQUE,
    CodeLecture.MANAGED_DIFFERENT: Issue.SYSTEMIQUE,
    CodeLecture.PROFIL: Issue.SYSTEMIQUE,
    CodeLecture.JETON: Issue.SYSTEMIQUE,
    CodeLecture.VERSION: Issue.SYSTEMIQUE,
    CodeLecture.MOTEUR_NON_LANCE: Issue.SYSTEMIQUE,
    CodeLecture.ENCODAGE: Issue.SYSTEMIQUE,
    CodeLecture.SIGCHLD_IGNORE: Issue.SYSTEMIQUE,
    CodeLecture.MOTEUR_ARRETE: Issue.SYSTEMIQUE,
    CodeLecture.DOCUMENT_ILLISIBLE: Issue.SYSTEMIQUE,
    CodeLecture.DOCUMENT_NOM: Issue.ALTERATION,
    CodeLecture.DOCUMENT_ABSENT: Issue.ALTERATION,
    CodeLecture.DOCUMENT_NON_CONFORME: Issue.ALTERATION,
    CodeLecture.ECHEANCE: Issue.ECHEANCE,
    CodeLecture.STDOUT_DEPASSE: Issue.DOCUMENT,
    # Preuve de crochet. PREUVE_SORTIE : suppose systemique, non mesure.
    CodeLecture.PREUVE_ABSENTE: Issue.SYSTEMIQUE,
    CodeLecture.PREUVE_PRINCIPAL: Issue.SYSTEMIQUE,
    CodeLecture.PREUVE_CROCHET: Issue.SYSTEMIQUE,
    CodeLecture.PREUVE_AUTRE_DOCUMENT: Issue.DOCUMENT,
    CodeLecture.PREUVE_LECTURE: Issue.DOCUMENT,
    CodeLecture.PREUVE_SORTIE: Issue.SYSTEMIQUE,
    CodeLecture.PREUVE_JOURNAL: Issue.SYSTEMIQUE,
    # Acceptation, independamment du `detail`.
    CodeLecture.MOTEUR_CODE: Issue.SYSTEMIQUE,
    CodeLecture.MAGASIN: Issue.SYSTEMIQUE,
    CodeLecture.SORTIES: Issue.SYSTEMIQUE,
    CodeLecture.SORTIE_PRESENTE: Issue.DEJA_FAIT,
    CodeLecture.PUBLICATION: Issue.SYSTEMIQUE,
}

# ENVELOPPE, par `CodeEnveloppe`. SORTIE_ABSENTE : suppose document, non mesure.
# TOURS_EPUISES et SORTIE_ABSENTE n'arrivent ici qu'apres `_exiger_crochet_sain`,
# ou sans session lisible (repli, `_accepter`).
_ISSUES_ENVELOPPE: dict[CodeEnveloppe, Issue] = {
    CodeEnveloppe.TAILLE: Issue.DOCUMENT,
    CodeEnveloppe.ENCODAGE: Issue.SYSTEMIQUE,
    CodeEnveloppe.JSON: Issue.SYSTEMIQUE,
    CodeEnveloppe.FORME: Issue.SYSTEMIQUE,
    CodeEnveloppe.SOUS_TYPE: Issue.SYSTEMIQUE,
    CodeEnveloppe.TOURS_EPUISES: Issue.DOCUMENT,
    CodeEnveloppe.SORTIE_ABSENTE: Issue.DOCUMENT,
    CodeEnveloppe.NOMBRE_INTERDIT: Issue.SYSTEMIQUE,
    CodeEnveloppe.SESSION: Issue.SYSTEMIQUE,
}

# SORTIE, par `CodeRejet`. TYPE, CHAMP_MANQUANT, CHAMP_INCONNU : le schema est
# impose au moteur par `--json-schema`, s'en ecarter est une derive du moteur
# (decision de la personne D1, SL4b2b).
_ISSUES_SORTIE: dict[CodeRejet, Issue] = {
    CodeRejet.ENTREE: Issue.SYSTEMIQUE,
    CodeRejet.TAILLE: Issue.DOCUMENT,
    CodeRejet.ENCODAGE: Issue.SYSTEMIQUE,
    CodeRejet.JSON: Issue.SYSTEMIQUE,
    CodeRejet.CLE_DUPLIQUEE: Issue.SYSTEMIQUE,
    CodeRejet.NOMBRE_INTERDIT: Issue.SYSTEMIQUE,
    CodeRejet.TYPE: Issue.SYSTEMIQUE,
    CodeRejet.CHAMP_MANQUANT: Issue.SYSTEMIQUE,
    CodeRejet.CHAMP_INCONNU: Issue.SYSTEMIQUE,
    CodeRejet.VALEUR: Issue.DOCUMENT,
    CodeRejet.LISTE: Issue.DOCUMENT,
    CodeRejet.COHERENCE: Issue.DOCUMENT,
    CodeRejet.SOURCE: Issue.DOCUMENT,
}


def classer_refus(refus: LectureRefusee) -> Issue:
    """L'issue de `refus` pour le vidage (`essais.compte_un_essai`,
    `essais.arrete_le_vidage`). Pure.

    ENVELOPPE se classe par son `detail` (`CodeEnveloppe`), SORTIE par le sien
    (`CodeRejet`) ; les autres codes par leur seul code, `detail` ignore (SORTIES,
    SORTIE_PRESENTE et PUBLICATION, quel que soit leur `CodePublication` ou `None`).
    Autre chose qu'une `LectureRefusee`, un `code` hors `CodeLecture`, ENVELOPPE sans
    `CodeEnveloppe` ou SORTIE sans `CodeRejet` en `detail` : `TypeError`. Un code
    absent des tables leve `KeyError` : aucun code n'a d'issue par defaut.

    En l'etat, voulu :
    - un echec de `fstat` ou de lecture du document ouvert est DOCUMENT_ILLISIBLE
      (SYSTEMIQUE : arret) avant le `-p`, `document_conforme` le laissant remonter
      (`depot.py`, hors de son `except OSError`), mais DOCUMENT_NON_CONFORME
      (ALTERATION : sans arret) a l'acceptation si l'etat du nom, relu sans suivre de
      lien, n'est pas conforme (`_lire_conforme`, sa branche `OSError`) ; la bascule
      est entre arreter et sauter le document, jamais compter un essai ;
    - CHEMINS et CONFIG sont tous deux SYSTEMIQUE ;
    - aucun code leve sur une `OSError` de Sophia ne donne DOCUMENT ni ECHEANCE :
      ECHEANCE et STDOUT_DEPASSE viennent de `_Echeance` et `_Depassement`
      (`_lancer`), les codes de preuve DOCUMENT de `exiger_preuve_crochet`, pure,
      ENVELOPPE de `lire_enveloppe`, pure, et SORTIE de `SortieRejetee`, l'`OSError`
      du rangement donnant MAGASIN (`_accepter`) et celle de la relecture
      PREUVE_JOURNAL (`_relire_journal`) ; DOCUMENT_ABSENT (`FileNotFoundError`) est
      une ALTERATION. L'`OSError` du crochet, ecrite comme refus d'un `Read` du
      document attendu, donne PREUVE_CROCHET (`_exiger_crochet_sain`) ;
    - exception nommee : une panne du crochet sans ligne (echeance de 2 s, verrou
      du journal tenu > 2 s, ENOSPC pendant le `-p`, erreur interne, crochet tue)
      donne PREUVE_LECTURE, ou ENVELOPPE (DOCUMENT) si le moteur finit en
      `tours_epuises` / `sortie_absente` : dans les deux cas elle compte un essai
      (residuel decide, passe 2 SL4b2b). Fermeture prevue : confronter
      `permission_denials` de l'enveloppe aux refus du journal, apres la mesure du
      crochet Read sur 10 Mio ;
    - PREUVE_ABSENTE, PREUVE_PRINCIPAL et PREUVE_CROCHET portant un `CodeEnveloppe`
      en `detail` (branche enveloppe de `_accepter`) restent SYSTEMIQUE : le
      `detail` est ignore.
    """
    if not isinstance(refus, LectureRefusee):
        raise TypeError("LectureRefusee attendue")
    code, detail = refus.code, refus.detail
    if type(code) is not CodeLecture:
        # Une `str` egale a une valeur trouverait sa ligne : `StrEnum` hache comme `str`.
        raise TypeError("CodeLecture attendu")
    if code is CodeLecture.ENVELOPPE:
        if not isinstance(detail, CodeEnveloppe):
            raise TypeError("ENVELOPPE sans CodeEnveloppe")
        return _ISSUES_ENVELOPPE[detail]
    if code is CodeLecture.SORTIE:
        if not isinstance(detail, CodeRejet):
            raise TypeError("SORTIE sans CodeRejet")
        return _ISSUES_SORTIE[detail]
    return _ISSUES[code]


def lecture_pour_vidage(
    preparation: PreparationLecteur,
    *,
    comptes: Mapping[str, str] = AUCUN_COMPTE,
    lire_attributs_journal: LireAttributs = lire_attributs_fd,
    **lancement: object,
) -> Callable[[str], str]:
    """La lecture que `vidage.vider` recoit : pour un nom, `lancer_lecteur` puis
    `accepter_sortie` sur `preparation`, et le nom publie.

    Une `LectureRefusee` devient `vidage.LectureEchouee` : son issue
    (`classer_refus`), son code en `verification`, son `detail` et ses
    `non_retires`. Elle est levee hors de l'`except`, `resultat` (stdout du
    moteur) et la `LectureRefusee` deliés avant de lever : ni cause ni contexte, la
    trace n'en retient rien (A2 ; mesure : test_sl4b2d_a2_*). Y reste le cadre de
    `lire` avec ses variables de fermeture (`comptes`, `preparation`, `lancement`),
    residuel accepte (SL4b2f). Ce que leve `classer_refus` (`KeyError`,
    `TypeError`) et toute autre exception remontent telles quelles ; alors les
    `non_retires` de la `LectureRefusee` sont perdus sans signal (accepte ; atteignable par une
    interruption pendant `classer_refus`, cf. EXPLOITATION §2.6). `lancement` va
    a `lancer_lecteur` (ses options nommees), `lire_attributs_journal` aux deux.
    Aucun appelant automatique."""

    def lire(nom: str) -> str:
        refus: LectureRefusee | None = None
        resultat = None
        try:
            resultat = lancer_lecteur(
                preparation,
                nom,
                lire_attributs_journal=lire_attributs_journal,
                **lancement,  # type: ignore[arg-type]
            )
            return accepter_sortie(
                preparation,
                nom,
                resultat,
                comptes=comptes,
                lire_attributs_journal=lire_attributs_journal,
            )
        except LectureRefusee as erreur:
            refus = erreur
        except BaseException:
            # Une exception hors refus : le cadre ne retient plus le stdout du
            # moteur (A2, meme discipline qu'`accepter_sortie`).
            del resultat
            raise
        # Hors de l'`except` : ni cause ni contexte. `resultat` est delie des la
        # sortie du `try`, avant `classer_refus` (passe adverse 2/3 SL4b2d, B3) ;
        # `refus` l'est des que ses valeurs sont copiees.
        del resultat
        try:
            issue = classer_refus(refus)
            detail = (refus.code, refus.detail, refus.non_retires)
        finally:
            del refus
        raise LectureEchouee(issue, detail[0], detail[1], non_retires=detail[2])

    return lire


def lieux_du_vidage(preparation: PreparationLecteur) -> dict[str, Path]:
    """Les chemins de `preparation`, resolus et verifies par `preparer_lecteur`,
    sous les noms des arguments de `vidage.vider` (sauf `quarantaine`)."""
    chemins = preparation.chemins
    return {
        "lecteur": chemins.lecteur,
        "execution": chemins.execution,
        "magasin": chemins.magasin,
        "sorties": chemins.sorties,
        "journal": chemins.journal,
        "config": chemins.config,
        "depot": preparation.depot,
        "home": preparation.home,
    }


# Descripteurs de base du graphe d'une exception : une sous-classe peut redefinir
# `__cause__`, `__context__`, `__traceback__`, `exceptions` ou `__class__` par une
# propriete, pas ces descripteurs, qui lisent le champ C de l'objet (mesure le
# 2026-11-12, Python 3.14.7 : propriete qui leve contournee).
_CAUSE = BaseException.__dict__["__cause__"].__get__
_CONTEXTE = BaseException.__dict__["__context__"].__get__
_TRACE = BaseException.__dict__["__traceback__"].__get__
_SOUS_EXCEPTIONS = BaseExceptionGroup.__dict__["exceptions"].__get__


def _vider_cadres(erreur: BaseException) -> None:
    """Vide, dans tout le graphe de `erreur` (`__cause__`, `__context__`,
    sous-exceptions d'un `BaseExceptionGroup`, chaque noeud une fois), les cadres
    de trace que `_cadre_de_sophia` attribue au paquet ; les autres sont laisses
    tels quels : ceux de l'appelant, et ceux de la bibliotheque standard que
    `_cadre_de_sophia` n'attribue pas (generateur, dont le `f_back` vaut `None`).
    Le critere est le code du cadre, pas l'exception qui le porte : il ne depend
    pas de savoir quelles exceptions precedent l'appel. Un cadre qui s'execute ou
    suspendu (generateur) leve `RuntimeError` a `clear` et reste tel quel (mesure,
    Python 3.14.7).

    Le graphe se lit par les descripteurs de base (`_CAUSE`, `_CONTEXTE`, `_TRACE`,
    `_SOUS_EXCEPTIONS`, `type` plutot que `__class__`) : les proprietes d'une
    exception de l'appelant ne sont pas appelees. Les cadres sont tous choisis
    avant d'en vider aucun : le choix remonte les `f_back`, qu'un cadre vide garde
    (mesure, Python 3.14.7), sans en dependre. Si le choix leve (`MemoryError`,
    globales piegees), ce qui est deja choisi est vide (`finally`), puis
    l'exception sort : `accepter_sortie` l'avale."""
    a_vider: list[FrameType] = []
    try:
        vues: set[int] = set()
        verdicts: dict[FrameType, bool] = {}
        restantes: list[BaseException | None] = [erreur]
        while restantes:
            courante = restantes.pop()
            if courante is None or id(courante) in vues:
                continue
            vues.add(id(courante))
            trace = _TRACE(courante)
            while trace is not None:
                if _cadre_de_sophia(trace.tb_frame, verdicts):
                    a_vider.append(trace.tb_frame)
                trace = trace.tb_next
            restantes += (_CAUSE(courante), _CONTEXTE(courante))
            if issubclass(type(courante), BaseExceptionGroup):
                restantes += _SOUS_EXCEPTIONS(courante)
    finally:
        for cadre in a_vider:
            try:
                cadre.clear()
            except RuntimeError:
                pass


def _cadre_de_sophia(
    cadre: FrameType | None, verdicts: dict[FrameType, bool] | None = None
) -> bool:
    """Vrai si `cadre` execute du code du paquet `sophia` (`__name__` de ses
    globales : `sophia` ou `sophia.*`), ou de la bibliotheque standard appelee,
    par ses `f_back`, depuis un tel cadre : `json.decoder.raw_decode` tient en
    local le texte que `json.loads` recoit d'un module `sophia.*` (mesure, Python
    3.14.7), ce que fait `sortie_claude_code._decoder` avec stdout. Le premier cadre
    remonte qui n'est ni l'un ni l'autre (appelant, rappel, `__main__`, globales
    sans `__name__` texte) tranche : faux. Le `f_back` d'une fonction terminee
    reste lisible ; celui d'un generateur, termine ou suspendu, vaut `None` (mesure
    le 2026-11-12, Python 3.14.7) : un generateur de la bibliotheque standard
    appele sous `sophia` n'est pas attribue, faux.

    `verdicts` memorise, pour la duree d'un appel de `_vider_cadres`, le verdict de
    chaque cadre remonte : tous les cadres d'une meme remontee ont le verdict du
    cadre qui tranche, et une remontee s'arrete au premier cadre deja tranche. La
    remontee de toute une trace est ainsi lineaire. Les cles sont les cadres eux-
    memes (`FrameType` n'est pas sous-classable et hache par identite), qui restent
    donc vivants tant que `verdicts` l'est. `__name__` se lit par `dict.get`, pas
    par le `get` d'une sous-classe de `dict`."""
    if verdicts is None:
        verdicts = {}
    remontes: list[FrameType] = []
    verdict = False
    while cadre is not None:
        connu = verdicts.get(cadre)
        if connu is not None:
            verdict = connu
            break
        remontes.append(cadre)
        module = dict.get(cadre.f_globals, "__name__")
        if type(module) is not str:
            break
        if module == "sophia" or module.startswith("sophia."):
            verdict = True
            break
        if module.partition(".")[0] not in sys.stdlib_module_names:
            break
        cadre = cadre.f_back
    for remonte in remontes:
        verdicts[remonte] = verdict
    return verdict


def _exiger_sigchld_suivi() -> None:
    """`SIGCHLD_IGNORE` si l'appelant ignore SIGCHLD. `getsignal` voit aussi un
    SIG_IGN herite a l'`exec` (mesure le 2026-11-10, Python 3.14.7), pas un SIG_IGN
    pose en C apres le demarrage de l'interpreteur (non verifie)."""
    if signal.getsignal(signal.SIGCHLD) is signal.SIG_IGN:
        raise LectureRefusee(CodeLecture.SIGCHLD_IGNORE)


@functools.cache
def _prctl() -> Callable[..., int]:
    """`prctl(2)` de la libc, resolu dans le parent : le fils n'a qu'a l'appeler."""
    fonction = ctypes.CDLL(None, use_errno=True).prctl
    fonction.argtypes = (ctypes.c_int,) + (ctypes.c_ulong,) * 4
    fonction.restype = ctypes.c_int
    return fonction


def _mourir_avec_le_parent(
    parent: int, masque: set[signal.Signals], prctl: Callable[..., int]
) -> Callable[[], None]:
    """Ce que le fils fait avant l'`exec` : PDEATHSIG a SIGKILL, puis son masque.

    Une exception ici fait echouer `Popen` (`SubprocessError`, mesure le
    2026-11-10), sans `exec`. PR_SET_PDEATHSIG se conserve a l'`exec` d'un binaire
    sans setuid ni capacites, et part a la mort du *fil* qui a cree le fils ; un
    parent deja mort au moment de `prctl` n'envoie rien, d'ou `getppid`
    (PR_SET_PDEATHSIG(2const), lu). Le processus est mono-fil (aucun fil dans
    `src/sophia`, verifie le 2026-11-10) : `preexec_fn` n'est sur qu'ainsi
    (documentation de `subprocess`, non relue ici), et le fil createur est le
    processus. La bibliotheque standard n'a pas de forme plus sure : ni `Popen` ni
    `os.posix_spawn` n'ont d'option de mort du parent (signatures lues, Python
    3.14.7).
    """

    def avant_exec() -> None:
        if prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG)")
        if os.getppid() != parent:
            raise OSError("parent mort avant prctl")
        signal.pthread_sigmask(signal.SIG_SETMASK, masque)

    return avant_exec


def _suivre(
    ouverts: set[int],
    sortie: int,
    pidfd: int | None,
    lu: bytearray,
    maximum: int,
    erreurs: _Erreurs,
    echeance: float,
) -> None:
    """Verse les tubes `ouverts` : `sortie` (stdout) dans `lu`, l'autre (stderr) dans
    `erreurs` ; un tube a sa fin quitte `ouverts`.

    Avec `pidfd`, rend a la fin du chef (`pidfd` lisible), des tubes encore ouverts ou
    non ; une fin des tubes avant celle du chef fait attendre le chef. Sans `pidfd`,
    rend a la fin de stdout, stderr laisse dans `ouverts` s'il n'est pas a sa fin :
    il n'est jamais attendu seul. Chaque tour lit tous les tubes prets : aucun
    n'attend que l'autre se vide. `_Echeance` passe `echeance`, `_Depassement`
    au-dela de `maximum` octets de stdout ; jamais plus de `maximum + 1` octets de
    stdout demandes, ni plus de `STDERR_MAX` octets de stderr par lecture, dont ce qui
    depasse `STDERR_MAX` au total est jete (`erreurs.tronque`)."""
    with selectors.DefaultSelector() as selecteur:
        for tube in ouverts:
            selecteur.register(tube, selectors.EVENT_READ)
        if pidfd is not None:
            selecteur.register(pidfd, selectors.EVENT_READ)
        while pidfd is not None or sortie in ouverts:
            reste = echeance - time.monotonic()
            if reste <= 0:
                raise _Echeance
            prets = {cle.fd for cle, _ in selecteur.select(reste)}
            for tube in prets & ouverts:
                if tube == sortie:
                    morceau = os.read(sortie, maximum + 1 - len(lu))
                    lu += morceau
                    if len(lu) > maximum:
                        raise _Depassement
                else:
                    morceau = os.read(tube, STDERR_MAX)
                    erreurs.garder(morceau)
                if not morceau:
                    ouverts.discard(tube)
                    selecteur.unregister(tube)
            if pidfd is not None and pidfd in prets:
                return


def _vider(tube: int, erreurs: _Erreurs) -> None:
    """Verse dans `erreurs` ce que le tube de stderr contient deja, sans attendre sa
    fin : la taille en attente (`FIONREAD`), lue par morceaux d'au plus `STDERR_MAX`.

    Le tube est mis en lecture non bloquante : un autre lecteur du meme compte peut
    rouvrir le bout lecteur par /proc/<pid>/fd/N et vider le tube entre la mesure et
    la lecture (passe adverse 4, H4-3, mesure : lecture bloquee jusqu'a la sortie de
    l'ecrivain). `BlockingIOError` vaut donc rien de plus a lire. Mesure le
    2026-11-11 (Python 3.14.7, noyau local) : `FIONREAD` sur un tube tenu par un
    `setsid sleep` rend 3, la lecture de 3 octets revient aussitot, puis `FIONREAD`
    rend 0. Ce qui arrive apres la mesure n'est pas lu."""
    os.set_blocking(tube, False)
    taille = array.array("i", [0])
    fcntl.ioctl(tube, termios.FIONREAD, taille)
    reste = taille[0]
    while reste > 0:
        try:
            morceau = os.read(tube, min(reste, STDERR_MAX))
        except BlockingIOError:
            return
        if not morceau:
            return
        erreurs.garder(morceau)
        reste -= len(morceau)


def _signaler_groupe(groupe: int, signal_: int) -> None:
    """`killpg`, un groupe deja vide ignore."""
    try:
        os.killpg(groupe, signal_)
    except ProcessLookupError:
        pass


def _arreter_groupe(
    processus: subprocess.Popen, pidfd: int | None, grace: float
) -> None:
    """SIGTERM au groupe et `grace` secondes pour le chef, puis SIGKILL au groupe et
    recolte du chef ; sans grace, SIGKILL direct.

    La grace prend fin a la sortie du chef (`pidfd`), pas a celle des autres
    membres : ils recoivent SIGKILL quoi qu'il arrive. SIGKILL et la recolte sont
    dans un `finally` : une exception pendant la grace ne les saute pas."""
    try:
        if grace > 0:
            _signaler_groupe(processus.pid, signal.SIGTERM)
            if pidfd is None:
                time.sleep(grace)
            else:
                with selectors.DefaultSelector() as selecteur:
                    selecteur.register(pidfd, selectors.EVENT_READ)
                    selecteur.select(grace)
    finally:
        _signaler_groupe(processus.pid, signal.SIGKILL)
        processus.wait()
