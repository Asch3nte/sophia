"""Effacement definitif d'une conversation que la personne a demande d'oublier.

IRREVERSIBLE : au moindre doute, rien n'est efface, la conversation reste ecartee
(`transcription_claude_code.Familles.ecart`). Deux appelants (registre
`sophia-memoire-auto`, contrat M-b §3.5, puis M-b2b, B1 a B12) : `lanceur.executer`, par
`faire_menage`, avant le moteur ; `sophia-oublier`, par `effacer_commandee`. Tous deux
tiennent le verrou d'execution : aucune Sophia de ce repertoire n'est ouverte.

Une seule autorisation, `_refus_d_effacer`, et un seul chemin vers un `unlink` :
`_effacer`, que n'appellent que `_traiter` et `effacer_commandee`, juste apres elle. Rien
n'y est retire avant que son `noter` ait mis au journal les annulations d'oubli que `S`
porte (`_noter_annulations`) : une annulation protege toutes les conversations, et la
transcription effacee peut etre seule a la montrer.
L'autre retrait, celui d'un souvenir ecarte (`_retirer_souvenirs`), ne sort pas du
repertoire de memoire (`souvenirs.oublier_souvenir`).

Ce qui est vise pour la session `S`, et rien d'autre :

- config dir : les lignes de `history.jsonl` dont `sessionId` est `S` ; les
  `paste-cache/<contentHash>.txt` que ces lignes citent et qu'aucune autre ne cite
  (`_citations`), une ligne illisible citant tout ce qu'elle contient ; les repertoires `S` de
  `REPERTOIRES_DE_SESSION` ; `debug/S.txt` ;
  `telemetry/1p_failed_events.S.<uuid>.json` ;
- `<temporaire>/claude-<uid>/<encodage>/S` ;
- `projects/<encodage>/` : `S/`, `S.orphaned-*.jsonl`, `S.jsonl.superseded-*`, et
  `S.jsonl` en dernier.

Tout s'ouvre et se retire relativement a un descripteur, sans suivre de lien. Un element a
son nom qui n'a pas la forme attendue (lien, autre compte, autre systeme de fichiers,
tube) est laisse et compte. Une panne, une borne ou une echeance arrete tout : `S.jsonl`
est encore la, et c'est elle qui autorise, l'ouverture suivante refait donc la meme
sequence et retire ce qui reste. La ligne `oubli` n'autorise rien a elle seule : elle a la
meme forme qu'elle vienne d'ici ou de `sophia-oublier` (`journal._coherente`, lu).

Ce qui reste a dire a la personne se retient d'une ouverture a l'autre dans
`ANNONCES_DUES`, au config dir : des rangs et un compte, aucun identifiant. Rien n'y
autorise ni n'empeche un effacement.

Residus : l'identifiant de session, sans texte, dans `.claude.json`, ses `backups/` et les
`mcp-logs-*` du moteur (mesure V1, registre) ; une ligne illisible de `history.jsonl`,
comptee si elle porte l'identifiant, inattribuable si elle est coupee avant lui ; l'extrait
qu'une conversation ouverte depuis en a recu, dans sa propre transcription ; une annulation
que ne porteraient que les fichiers voisins (`S.jsonl.superseded-*`...) ou `history.jsonl`,
que rien ne lit ; une annulation que le journal a manquee, tapee apres que l'horloge a
recule de plus que le temps ecoule depuis l'oubli : datee d'avant lui, elle ne le bloque
pas, et la conversation peut etre effacee (execute, registre, M-b2b, passe hostile 3 ;
l'annonce « non enregistree » demande de renvoyer la phrase) ;
instantanes, sauvegardes, Anthropic ; un programme qui ecrit dans `history.jsonl` sans le
verrou du moteur (`_verrou_du_moteur`) ; un moteur lance a la main dans le meme
repertoire, que le verrou d'execution n'exclut pas : seul le controle d'identite de
`S.jsonl` le voit.
"""

import json
import os
import re
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import BinaryIO, NamedTuple

from sophia.agents import AGENT_PRINCIPAL
from sophia.demandes import (
    EFFACEES,
    Demande,
    EtatMemoire,
    IssueOubli,
    seconde,
)
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    ATTENTE_VERROU_S,
    OUVERTURE_AVEC_MEMOIRE,
    SESSION_COMPLETE,
    Constat,
    Entree,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    LireAttributs,
    SansObjet,
    ecrire,
    horodatage_courant,
    lire_attributs_fd,
    sessions_sous_memoire,
)
from sophia.magasin import _fermer
from sophia.oubli import _entree
from sophia.repertoires import ECRITURE_TIERCE, ecrire_tout, ouvrir_repertoire
from sophia.souvenirs import (
    OubliRefuse,
    SouvenirIllisible,
    VerrouRefuse,
    oublier_souvenir,
    sessions_avec_souvenir,
    verrouiller_memoire,
)
from sophia.transcription_claude_code import (
    LIGNE_MAX,
    SUFFIXE_TRANSCRIPTION,
    UUID_MOTEUR,
    Ecart,
    Familles,
    TranscriptionIllisible,
    _decoder,
    _Refus,
)

# Suivi de l'encodage du repertoire d'execution, dont le verrou en exclut les ecrivains.
ANNONCES_DUES = "sophia-annonces-dues"
PROJETS = "projects"
HISTORIQUE = "history.jsonl"
# Copie en cours d'ecriture ; un reste d'une panne est retire au passage suivant.
HISTORIQUE_NEUF = "history.jsonl.sophia-menage"
# Repertoire que le moteur cree autour de chacun de ses ajouts, puis retire (mesure VM du
# 2026-12-29, moteur 2.1.322 ; 2.1.353 et 2.1.358 en local ; registre, M-b2b).
VERROU_HISTORIQUE = "history.jsonl.lock"
COLLAGES = "paste-cache"
TELEMETRIE = "telemetry"
TRACES = "debug"
# Chacun porte un repertoire au nom de la session (documentation du moteur ; `session-env`
# mesure, V1 du 2026-12-28 ; les autres a confirmer, V4).
REPERTOIRES_DE_SESSION = (
    "file-history",
    "session-env",
    "uploads",
    "image-cache",
    "dev-mods",
    "tasks",
)

_EMPREINTE_COLLAGE = re.compile(r"[0-9a-f]{8,64}", re.ASCII)
_SUITE = r"[0-9A-Za-z._-]{1,128}"
# Ou une ligne illisible peut citer un collage, et la plus longue empreinte.
_HEXADECIMAUX = re.compile(rb"[0-9a-f]{8,}")
_EMPREINTE_MAX = 64
# Collages cherches un par un dans une ligne ; au-dela, `_HEXADECIMAUX`, dont le cout ne
# depend pas de leur nombre (`_presents`). Choisi sur une mesure locale (registre, U2).
COLLAGES_DIRECTS = 32

# Conversations effacees au plus par ouverture ; les suivantes attendent (contrat, §3.5).
SESSIONS_MAX = 8
# Au-dela, plus aucune transcription n'est lue ni aucun effacement commence, sauf la
# premiere relecture a neuf du passage, qui a le sien (`_traiter`) : sinon une lecture de
# plus de la moitie n'en laisserait jamais. Reunir les copies relit tout le repertoire a
# chaque conversation effacee. N'est depense que si un oubli est demande. Choisi.
# Mesure locale du 2026-12-29 (registre, M-b2b, serie 3), une lecture : 200 Mio en 2,4 s
# (lignes de 100 ko), 227 Mio en 4,0 s (2,5 ko), 415 Mio en 7,4 s ; VM non mesuree.
LECTURE_MAX_S = 10.0
# Temps d'un effacement une fois autorise, a part : sinon une lecture longue ne lui en
# laisserait jamais. Choisi.
EFFACEMENT_MAX_S = 5.0
# Attente du verrou de la memoire (contrat, §3.5.2).
ATTENTE_MEMOIRE_S = 1.0
# Attente du verrou du moteur, qui ne le tient que le temps d'un ajout. Choisie.
ATTENTE_HISTORIQUE_S = 1.0
# Au-dela, l'ouverture suivante continue. Choisis.
ENTREES_MAX = 50_000
HISTORIQUE_MAX = 256 * 1024 * 1024
# Repertoires imbriques au plus sous celui de la session ; plus bas, laisse. Choisi.
PROFONDEUR_MAX = 16
# Demandes retenues au plus dans `ANNONCES_DUES`, les plus recentes, et sa taille fixe. Choisis.
DUES_MAX = 64
TAILLE_DUES = 1024
_DUES = re.compile(rb"([0-9]{1,4}):((?:[0-9]{1,9}(?:,[0-9]{1,9})*)?) *\n")


class Bilan(NamedTuple):
    """Ce que `faire_menage` a fait. `issues` : l'instant de chaque demande a dire a la
    personne et son issue. `souvenirs` : combien de conversations ecartees ont perdu leur
    souvenir. `incomplet` : un souvenir a retirer est reste. `echec` : le type de
    l'exception qui l'a interrompu apres ces `issues`. `a_redire` : pour
    `redire_plus_tard`, si `issues` n'arrive pas a la personne."""

    issues: tuple[tuple[datetime, IssueOubli], ...] = ()
    souvenirs: int = 0
    incomplet: bool = False
    echec: str | None = None
    a_redire: frozenset[int] = frozenset()


class _Inacheve(Exception):
    """Un effacement s'arrete ; ce qui reste attend un prochain passage."""


class _Occupe(_Inacheve):
    """Le verrou du moteur n'a pas ete obtenu : ce passage n'a rien efface."""


@dataclass
class _Lieux:
    """Ou effacer : descripteurs du config dir et de `projects/<encodage>`, et ce que
    l'effacement en cours a laisse. `occupe` : un verrou a ete refuse, plus aucun
    effacement ne commence, chacun l'attendrait a son tour. `relu` : la premiere relecture
    a neuf du passage est commencee."""

    config: int
    projet: int
    encodage: str
    temporaire: Path
    laisses: int = 0
    entrees: int = 0
    fin: float = 0.0
    occupe: bool = False
    relu: bool = False

    def presser(self) -> None:
        if time.monotonic() >= self.fin:
            raise _Inacheve

    def compter(self) -> None:
        self.entrees += 1
        if self.entrees > ENTREES_MAX:
            raise _Inacheve
        self.presser()


# --- L'autorisation --------------------------------------------------------------------


def _refus_d_effacer(
    familles: Familles, etat: EtatMemoire, session: str, *, commandee: bool
) -> IssueOubli | None:
    """LA SEULE AUTORISATION D'EFFACER : `None`. Tout le reste est un refus.

    Demandee dans la conversation : `Familles.empechement`, et lui seul ; une ligne
    `oubli` au journal n'y change rien. `commandee`, par `sophia-oublier` : son oubli est
    au journal, toutes les transcriptions ont ete lues, et chaque copie est elle aussi
    oubliee : effacer l'originale romprait le lien qui ecarte les autres."""
    if not commandee:
        empechement = familles.empechement(session)
        return None if empechement is None else IssueOubli(empechement.value)
    copies, toutes = familles.copies_presentes(session)
    if session not in etat.oubliees or not toutes:
        return IssueOubli.ILLISIBLE
    return None if copies <= etat.oubliees else IssueOubli.COPIE


# --- L'effacement ----------------------------------------------------------------------


def _etat(repertoire: int, nom: str) -> os.stat_result | None:
    """Le `stat` de `nom`, sans suivre de lien ; `None` s'il n'existe pas."""
    try:
        return os.stat(nom, dir_fd=repertoire, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _identite(etat: os.stat_result) -> tuple[int, int, int, int]:
    return etat.st_dev, etat.st_ino, etat.st_size, etat.st_mtime_ns


@contextmanager
def _sous_repertoire(lieux: _Lieux, parent: int, nom: str) -> Iterator[int | None]:
    """Descripteur du repertoire `nom` de `parent`, `None` s'il est absent, ou s'il n'a pas
    la forme attendue : il est alors laisse, et compte."""
    avant = _etat(parent, nom)
    if avant is None:
        yield None
        return
    if (
        not stat.S_ISDIR(avant.st_mode)
        or avant.st_uid != os.geteuid()
        or avant.st_dev != os.fstat(parent).st_dev
    ):
        lieux.laisses += 1
        yield None
        return
    descripteur = ouvrir_repertoire(nom, dir_fd=parent)
    try:
        ouvert = os.fstat(descripteur)
        if (ouvert.st_dev, ouvert.st_ino) != (avant.st_dev, avant.st_ino):
            raise _Inacheve
        yield descripteur
    finally:
        _fermer(descripteur)


def _retirer_fichier(
    lieux: _Lieux, repertoire: int, nom: str, *, lien: bool = False
) -> None:
    """Retire le fichier regulier `nom` ; avec `lien`, un lien symbolique aussi, jamais sa
    cible. Absent : rien. Autre chose : laisse, et compte. Le seul `unlink` du module."""
    lieux.compter()
    etat = _etat(repertoire, nom)
    if etat is None:
        return
    regulier = stat.S_ISREG(etat.st_mode) or (lien and stat.S_ISLNK(etat.st_mode))
    if not regulier or etat.st_uid != os.geteuid():
        lieux.laisses += 1
        return
    os.unlink(nom, dir_fd=repertoire)


def _retirer_repertoire(
    lieux: _Lieux, parent: int, nom: str, profondeur: int = 0
) -> None:
    """Vide le repertoire `nom` de `parent`, puis le retire s'il ne reste rien dedans."""
    lieux.compter()
    laisses = lieux.laisses
    with _sous_repertoire(lieux, parent, nom) as repertoire:
        if repertoire is None:
            return
        if profondeur >= PROFONDEUR_MAX:
            lieux.laisses += 1
            return
        with os.scandir(repertoire) as entrees:
            noms = [entree.name for entree in islice(entrees, ENTREES_MAX + 1)]
        for contenu in noms:
            etat = _etat(repertoire, contenu)
            if etat is not None and stat.S_ISDIR(etat.st_mode):
                _retirer_repertoire(lieux, repertoire, contenu, profondeur + 1)
            else:
                _retirer_fichier(lieux, repertoire, contenu, lien=True)
    if lieux.laisses == laisses:
        os.rmdir(nom, dir_fd=parent)


@contextmanager
def _verrou_du_moteur(lieux: _Lieux) -> Iterator[None]:
    """Tient `VERROU_HISTORIQUE`, comme le moteur : ce qu'il ajouterait a l'ancien fichier
    pendant le remplacement serait perdu. `_Occupe` si un autre le garde.

    Pris avant celui de la memoire, lui-meme pris avant celui du journal : le moteur ne
    prend que le premier, les autres programmes que les deux derniers, dans cet ordre
    (`souvenirs.verrouiller_memoire`), et chaque attente est bornee ici.

    Un verrou trouve la n'est jamais retire, si vieux soit-il. Celui que laisse ici un arret
    brutal, ou un Ctrl-C au retour du `mkdir` ou du `stat` de `_rendre_verrou`, attend donc
    que le moteur le reprenne, a son prochain ajout (mesure VM du 2026-12-29, moteur
    2.1.322 : tout de suite a 2 minutes d'age, vers 10 s s'il est recent ; registre, M-b2b) ;
    d'ici la, report. Residu : tenu plus de 10 s par nous (machine suspendue, disque tres
    lent ; attentes et echeance en font 8 au plus), le moteur peut le croire abandonne
    et ajouter une ligne que le remplacement perd."""
    fin = min(time.monotonic() + ATTENTE_HISTORIQUE_S, lieux.fin)
    while True:
        try:
            os.mkdir(VERROU_HISTORIQUE, 0o700, dir_fd=lieux.config)
            break
        except FileExistsError:
            if time.monotonic() >= fin:
                raise _Occupe from None
            time.sleep(0.005)
    pris = None
    try:
        pris = _etat(lieux.config, VERROU_HISTORIQUE)
        yield
    finally:
        _rendre_verrou(lieux, pris)


def _rendre_verrou(lieux: _Lieux, pris: os.stat_result | None) -> None:
    """Retire le verrou s'il est encore celui que decrit `pris` : tenu trop longtemps, le
    moteur a pu le croire abandonne et poser le sien. `None` : il vient d'etre cree. Un
    second essai apres une panne, sinon l'ouverture suivante le trouverait."""
    for _ in range(2):
        try:
            present = _etat(lieux.config, VERROU_HISTORIQUE)
            if present is not None and (
                pris is None or _identite(present) == _identite(pris)
            ):
                os.rmdir(VERROU_HISTORIQUE, dir_fd=lieux.config)
            return
        except OSError:
            continue


def _lignes(lieux: _Lieux, fichier: BinaryIO) -> Iterator[tuple[bytes, bytes, bool]]:
    """Chaque ligne d'`history.jsonl` : ses octets, ou y chercher, et vrai. Au-dela de
    `LIGNE_MAX` elle n'est pas chargee, et compte comme illisible : elle vient par
    morceaux, avec faux, chacun a chercher avec la fin du precedent."""
    fin_d_avant = b""
    while octets := fichier.readline(LIGNE_MAX + 1):
        lieux.presser()
        entiere = not fin_d_avant and len(octets) <= LIGNE_MAX
        texte = fin_d_avant + octets
        yield octets, texte, entiere
        fin_d_avant = b"" if octets.endswith(b"\n") else texte[-_EMPREINTE_MAX:]


def _decodee(ligne: bytes) -> dict | None:
    """`None` : illisible."""
    try:
        donnees = _decoder(ligne)
    except _Refus:
        return None
    return donnees if type(donnees) is dict else None


def _de_la_session(ligne: bytes, session: str) -> dict | None:
    """La ligne d'`history.jsonl` decodee si elle est de `session` ; `None` sinon, ou si
    elle ne se lit pas : elle est alors gardee."""
    if session.encode() not in ligne:
        return None
    donnees = _decodee(ligne)
    if donnees is None or donnees.get("sessionId") != session:
        return None
    return donnees


def _collages_de(donnees: dict) -> set[bytes]:
    """Les `contentHash` conformes d'une ligne d'`history.jsonl`."""
    colles = donnees.get("pastedContents")
    return {
        empreinte.encode()
        for colle in (colles.values() if type(colles) is dict else ())
        if type(colle) is dict
        and type(empreinte := colle.get("contentHash")) is str
        and _EMPREINTE_COLLAGE.fullmatch(empreinte) is not None
    }


def _citations(donnees: dict) -> bytes:
    """Une ligne lisible sans les textes qu'elle porte, `display` et le `content` de chaque
    collage : seul ce qui reste peut citer un collage, sous quelque forme que ce soit. Un
    texte est d'un tiers, il ne doit pas pouvoir en retenir un."""

    def sans_texte(colle: object) -> object:
        if type(colle) is not dict:
            return colle
        return {cle: valeur for cle, valeur in colle.items() if cle != "content"}

    reste = {cle: valeur for cle, valeur in donnees.items() if cle != "display"}
    colles = reste.get("pastedContents")
    if type(colles) is dict:
        reste["pastedContents"] = {n: sans_texte(c) for n, c in colles.items()}
    elif type(colles) is list:
        reste["pastedContents"] = [sans_texte(c) for c in colles]
    return json.dumps(reste).encode()


def _presents(
    lieux: _Lieux, texte: bytes, collages: set[bytes], longueurs: set[int]
) -> set[bytes]:
    """Ceux des `collages`, de ces `longueurs`, que `texte` contient, a n'importe quelle place."""
    if len(collages) <= COLLAGES_DIRECTS:
        return {collage for collage in collages if collage in texte}
    vus: set[bytes] = set()
    for suite in _HEXADECIMAUX.findall(texte):
        for n in longueurs:
            lieux.presser()
            vus |= collages.intersection(
                suite[i : i + n] for i in range(len(suite) - n + 1)
            )
    return vus


def _effacer_historique(lieux: _Lieux, session: str) -> None:
    """Les collages que `session` est seule a citer, puis ses lignes. Dans cet ordre : une
    panne entre les deux laisse les lignes qui nomment les collages. Une ligne illisible qui
    porte l'identifiant est gardee, et comptee. A appeler sous `_verrou_du_moteur`."""
    _retirer_fichier(lieux, lieux.config, HISTORIQUE_NEUF)
    avant = _etat(lieux.config, HISTORIQUE)
    if avant is None:
        return
    if not stat.S_ISREG(avant.st_mode) or avant.st_uid != os.geteuid():
        lieux.laisses += 1
        return
    if avant.st_size > HISTORIQUE_MAX:
        raise _Inacheve
    descripteur = os.open(
        HISTORIQUE,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        dir_fd=lieux.config,
    )
    with open(descripteur, "rb") as fichier:
        if _identite(os.fstat(descripteur)) != _identite(avant):
            raise _Inacheve
        siennes = 0
        collages: set[bytes] = set()
        for ligne, texte, entiere in _lignes(lieux, fichier):
            if session.encode() not in texte:
                continue
            donnees = _decodee(ligne) if entiere else None
            if donnees is None:
                lieux.laisses += 1
            elif donnees.get("sessionId") == session:
                siennes += 1
                collages |= _collages_de(donnees)
        if not siennes:
            return
        if collages:
            fichier.seek(0)
            longueurs = {len(collage) for collage in collages}
            for ligne, texte, entiere in _lignes(lieux, fichier):
                cites = _presents(lieux, texte, collages, longueurs)
                donnees = _decodee(ligne) if cites and entiere else None
                # Une ligne illisible est gardee : ce qu'elle contient l'est donc aussi.
                if donnees is not None:
                    if donnees.get("sessionId") == session:
                        continue
                    cites = _presents(lieux, _citations(donnees), collages, longueurs)
                collages -= cites
            _exiger_inchange(lieux, avant)
            with _sous_repertoire(lieux, lieux.config, COLLAGES) as cache:
                if cache is not None:
                    for collage in sorted(collages):
                        _retirer_fichier(lieux, cache, f"{collage.decode()}.txt")
                    os.fsync(cache)
        fichier.seek(0)
        _reecrire_historique(lieux, session, fichier, avant)


def _exiger_inchange(lieux: _Lieux, avant: os.stat_result) -> None:
    """`_Inacheve` si `history.jsonl` n'est plus le fichier lu, a l'octet pres."""
    present = _etat(lieux.config, HISTORIQUE)
    if present is None or _identite(present) != _identite(avant):
        raise _Inacheve


def _reecrire_historique(
    lieux: _Lieux, session: str, fichier: BinaryIO, avant: os.stat_result
) -> None:
    """Remplace `history.jsonl` par une copie sans les lignes de `session`, d'un seul
    `rename`. Un programme qui y ajoute sans `VERROU_HISTORIQUE` : change depuis la
    lecture, rien n'est remplace ; ce qui arrive encore dans l'ancien fichier autour du
    `rename` est recopie dans le neuf."""
    neuf = os.open(
        HISTORIQUE_NEUF,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | os.O_NOFOLLOW
        | os.O_CLOEXEC
        | os.O_APPEND,
        0o600,
        dir_fd=lieux.config,
    )
    try:
        lus = 0
        with open(neuf, "wb", closefd=False) as sortie:
            for ligne, _, entiere in _lignes(lieux, fichier):
                lus += len(ligne)
                if not entiere or _de_la_session(ligne, session) is None:
                    sortie.write(ligne)
        os.fchmod(neuf, stat.S_IMODE(avant.st_mode))
        os.fsync(neuf)
        if lus != avant.st_size:
            raise _Inacheve
        _exiger_inchange(lieux, avant)
        os.rename(
            HISTORIQUE_NEUF,
            HISTORIQUE,
            src_dir_fd=lieux.config,
            dst_dir_fd=lieux.config,
        )
        # L'ancien fichier, encore ouvert : sa fin, s'il en a gagne une. Sans echeance :
        # s'arreter ici perdrait ces lignes.
        for ligne in fichier:
            ecrire_tout(neuf, ligne)
        os.fsync(neuf)
        os.fsync(lieux.config)
    finally:
        _fermer(neuf)


def _effacer_temporaire(lieux: _Lieux, session: str) -> None:
    """`<temporaire>/claude-<uid>/<encodage>/<session>`."""
    try:
        racine = ouvrir_repertoire(lieux.temporaire)
    except FileNotFoundError:
        return
    try:
        nom = f"claude-{os.geteuid()}"
        with _sous_repertoire(lieux, racine, nom) as compte:
            if compte is None:
                return
            with _sous_repertoire(lieux, compte, lieux.encodage) as projet:
                if projet is not None:
                    _retirer_repertoire(lieux, projet, session)
    finally:
        _fermer(racine)


def _effacer(
    lieux: _Lieux,
    session: str,
    avant: os.stat_result,
    noter: Callable[[], IssueOubli | None],
) -> IssueOubli:
    """Efface tout ce que le module vise pour `session`, sa transcription en dernier, si
    elle est encore celle d'`avant`. A n'appeler qu'apres `_refus_d_effacer`. `_Inacheve`
    ou `OSError` : elle est encore la. `_Occupe` : rien n'est fait, `noter` compris.

    `noter`, sous le verrou du moteur et avant tout retrait : ecrit au journal ce que
    l'effacement suppose, `_noter_annulations` au moins ; une issue l'arrete la."""
    transcription = session + SUFFIXE_TRANSCRIPTION
    lieux.laisses = lieux.entrees = 0
    lieux.fin = time.monotonic() + EFFACEMENT_MAX_S

    def exiger_la_meme() -> None:
        present = _etat(lieux.projet, transcription)
        if present is None or _identite(present) != _identite(avant):
            raise _Inacheve

    with _verrou_du_moteur(lieux):
        refus = noter()
        if refus is not None:
            return refus
        lieux.fin = time.monotonic() + EFFACEMENT_MAX_S
        exiger_la_meme()
        _effacer_historique(lieux, session)
    for nom in REPERTOIRES_DE_SESSION:
        with _sous_repertoire(lieux, lieux.config, nom) as repertoire:
            if repertoire is not None:
                _retirer_repertoire(lieux, repertoire, session)
                os.fsync(repertoire)
    with _sous_repertoire(lieux, lieux.config, TRACES) as traces:
        if traces is not None:
            _retirer_fichier(lieux, traces, f"{session}.txt")
            os.fsync(traces)
    propre = re.escape(session)
    telemetrie = re.compile(
        rf"1p_failed_events\.{propre}\.{UUID_MOTEUR.pattern}\.json", re.ASCII
    )
    with _sous_repertoire(lieux, lieux.config, TELEMETRIE) as echecs:
        if echecs is not None:
            for nom in os.listdir(echecs):
                lieux.presser()
                if telemetrie.fullmatch(nom) is not None:
                    _retirer_fichier(lieux, echecs, nom)
            os.fsync(echecs)
    _effacer_temporaire(lieux, session)
    _retirer_repertoire(lieux, lieux.projet, session)
    voisin = re.compile(
        rf"{propre}(?:\.orphaned-{_SUITE}\.jsonl|\.jsonl\.superseded-{_SUITE})",
        re.ASCII,
    )
    for nom in os.listdir(lieux.projet):
        lieux.presser()
        if voisin.fullmatch(nom) is not None:
            _retirer_fichier(lieux, lieux.projet, nom)
    # Le reste d'abord sur le disque : la transcription est ce qui permet de reprendre.
    os.fsync(lieux.projet)
    exiger_la_meme()
    _retirer_fichier(lieux, lieux.projet, transcription)
    try:
        os.fsync(lieux.projet)
    except OSError:
        pass  # Au pire elle reparait apres une coupure, et l'effacement se refait.
    return IssueOubli.EFFACEE_RESTES if lieux.laisses else IssueOubli.EFFACEE


# --- Ce que dit le journal -------------------------------------------------------------


@dataclass(frozen=True)
class _Lu:
    """Le journal, et combien de demandes precedent chaque ouverture avec memoire."""

    etat: EtatMemoire
    ouvertures: tuple[int, ...]

    def nouvelles(self, manquees: int) -> int:
        """Le rang de la premiere demande dont la personne ne sait rien : arrivee depuis la
        derniere ouverture avec memoire, les `manquees` dernieres ne comptant pas."""
        if len(self.ouvertures) <= manquees:
            return 0
        return self.ouvertures[-1 - manquees]


def _lire_journal(journal: Path, lire_attributs: LireAttributs) -> _Lu:
    lignes: list[Entree] = []
    sans_memoire: set[str] = set()
    ouvertures: list[int] = []

    def voir_ouverture(mode: str) -> None:
        if mode == OUVERTURE_AVEC_MEMOIRE:
            ouvertures.append(len(lignes))

    _, oubliees, _ = sessions_sous_memoire(
        journal,
        lire_attributs=lire_attributs,
        attente=ATTENTE_VERROU_S,
        voir_demande=lignes.append,
        voir_sans_memoire=sans_memoire.add,
        voir_ouverture=voir_ouverture,
    )
    etat = EtatMemoire(tuple(lignes), oubliees, frozenset(sans_memoire))
    return _Lu(etat, tuple(ouvertures))


def _oublis_demandes(
    lignes: tuple[Entree, ...], familles: Familles
) -> list[tuple[int, Entree]]:
    """Les conversations dont la derniere demande d'oubli au journal n'est pas annulee, la
    plus recente d'abord : rang et ligne. Une ligne ecrite au nom d'une copie n'en est pas
    une (`crochet_claude_code._marquer_copies`) : l'oubli n'y a pas ete tape. Elle a les
    memes `mode` et `t` qu'une ligne anterieure d'une session que `familles` lui relie ;
    sans ce lien, ou au doute, c'est une autre demande de la meme seconde. Ce choix
    n'autorise rien. Les transcriptions ne sont lues que si deux lignes se ressemblent.

    Une annulation de date anterieure a l'oubli qu'elle suit est une recopie
    (`_noter_annulations`), ou l'horloge a recule : la conversation reste examinee, sans
    quoi un arret entre la recopie et l'oubli reecrit la laisserait ecartee sans un mot.
    L'oubli reecrit garde son premier rang, celui qu'`ANNONCES_DUES` retient."""

    def relie(une: str, autre: str) -> bool:
        try:
            return autre in familles.famille(une)
        except OSError:
            return False

    dernieres: dict[str, tuple[int, Entree] | None] = {}
    semblables: dict[tuple[str, str], list[str]] = {}
    for rang, ligne in enumerate(lignes):
        avant = semblables.setdefault((ligne.mode, ligne.t), [])
        if ligne.mode == Demande.OUBLI:
            if ligne.session in avant or not any(
                relie(ligne.session, autre) for autre in avant
            ):
                notee = dernieres.get(ligne.session)
                if notee is None or notee[1].t != ligne.t:
                    dernieres[ligne.session] = (rang, ligne)
        elif ligne.mode == Demande.OUBLI_ANNULE:
            notee = dernieres.get(ligne.session)
            if notee is None or ligne.t >= notee[1].t:
                dernieres[ligne.session] = None
        avant.append(ligne.session)
    return sorted(
        (notee for notee in dernieres.values() if notee is not None),
        key=lambda notee: notee[0],
        reverse=True,
    )


# --- Ce qui reste a dire ---------------------------------------------------------------


class _Dues(NamedTuple):
    """`manquees` : les dernieres ouvertures avec memoire dont le menage n'a pas abouti.
    `rangs` : les demandes, a leur rang parmi les lignes `demande_memoire` du journal, qui
    n'est jamais tronque, dont la prochaine issue est a dire quelle qu'elle soit."""

    manquees: int = 0
    rangs: frozenset[int] = frozenset()


def _ouvrir_dues(config: Path, encodage: str, *, creer: bool) -> int:
    """Descripteur d'`ANNONCES_DUES`, en lecture et ecriture ; `OSError` s'il n'est pas un
    fichier regulier au compte, a un seul nom."""
    racine = ouvrir_repertoire(config)
    try:
        descripteur = os.open(
            ANNONCES_DUES + encodage,
            os.O_RDWR
            | os.O_NOFOLLOW
            | os.O_NONBLOCK
            | os.O_CLOEXEC
            | (os.O_CREAT if creer else 0),
            0o600,
            dir_fd=racine,
        )
    finally:
        _fermer(racine)
    try:
        etat = os.fstat(descripteur)
        if (
            not stat.S_ISREG(etat.st_mode)
            or etat.st_uid != os.geteuid()
            or etat.st_nlink != 1
        ):
            raise PermissionError("annonces dues : forme inattendue")
    except BaseException:
        _fermer(descripteur)
        raise
    return descripteur


def _relire_dues(descripteur: int) -> _Dues | None:
    """`None` : ce contenu n'est pas le notre."""
    lu = os.pread(descripteur, TAILLE_DUES + 1, 0)
    if not lu:
        return _Dues()
    forme = _DUES.fullmatch(lu)
    if forme is None or len(lu) != TAILLE_DUES:
        return None
    return _Dues(int(forme[1]), frozenset(map(int, filter(None, forme[2].split(b",")))))


def _lire_dues(config: Path, encodage: str) -> _Dues:
    """Vide si le fichier est absent ou ne se lit pas : un refus deja dit ne se redit pas."""
    try:
        descripteur = _ouvrir_dues(config, encodage, creer=False)
        try:
            return _relire_dues(descripteur) or _Dues()
        finally:
            _fermer(descripteur)
    except OSError:
        return _Dues()


def _noter_dues(config: Path, encodage: str, dues: _Dues) -> None:
    """Au mieux. Taille fixe, une seule ecriture : ni troncature ni remplacement."""
    rangs = sorted(dues.rangs)[-DUES_MAX:]
    dues = _Dues(min(dues.manquees, 9999), frozenset(rangs))
    texte = f"{dues.manquees}:{','.join(map(str, rangs))}"
    try:
        descripteur = _ouvrir_dues(config, encodage, creer=dues != _Dues())
        try:
            if _relire_dues(descripteur) not in (None, dues):
                os.pwrite(descripteur, f"{texte:<{TAILLE_DUES - 1}}\n".encode(), 0)
                os.fsync(descripteur)
        finally:
            _fermer(descripteur)
    except OSError:
        pass


def redire_plus_tard(config: Path, encodage: str, rangs: frozenset[int]) -> None:
    """Les `issues` d'un `Bilan` ne sont pas arrivees a la personne : `rangs`, son
    `a_redire`. L'ouverture suivante les examine et les dit de nouveau, dans l'etat ou elle
    les trouve : une conversation effacee n'est plus qu'`ABSENTE`. Au mieux."""
    _noter_dues(config, encodage, _Dues(rangs=rangs))


# --- Le passage ------------------------------------------------------------------------


def _noter_annulations(
    lignes: tuple[Entree, ...],
    session: str,
    portees: tuple[datetime | None, ...],
    ajouter: Callable[[Entree], None],
) -> None:
    """Ecrit au journal, par `ajouter`, les annulations d'oubli que la transcription de
    `session` porte (`portees`) et que `lignes` n'ont pas, a leur date et a son nom, puis de
    nouveau sa demande d'oubli, si c'etait sa derniere : elle reste ainsi posterieure.

    Le journal a une annulation des qu'une ligne de `session` en note une de la meme
    seconde ou d'apres : elle empeche tout ce que l'autre empechait
    (`demandes.annulation_posterieure`). Une fois notees, un nouveau passage n'ajoute donc
    rien. Une date illisible ou a venir ne servirait qu'a tout bloquer, ou rien : celle du
    moment la remplace, sauf si une ligne de `session` suit deja tout oubli des autres.

    Prix : une annulation tapee pendant une reponse est datee plus tard dans la transcription
    qu'au journal. Elle passe pour manquee, et sa ligne, rangee en dernier, bloque un oubli
    encore en attente, meme tape apres elle, jusqu'a ce qu'il soit redit. Ne l'ecrire que si
    le journal porte l'oubli d'une autre session avant elle ne suffirait pas : il a pu
    manquer cet oubli, puis en noter un autre au nom de la meme conversation, tape dans une
    copie disparue depuis (execute, registre, M-b2b, retouche finale).

    Un arret entre les deux ecritures laisse l'annulation en dernier : la conversation
    n'est plus effacable jusqu'a ce que l'oubli soit redit, et l'ouverture suivante le dit."""
    siennes = [
        ligne
        for ligne in lignes
        if ligne.session == session
        and ligne.mode in (Demande.OUBLI, Demande.OUBLI_ANNULE)
    ]
    notees = [ligne.t for ligne in siennes if ligne.mode == Demande.OUBLI_ANNULE]
    derniere_suit = False
    for ligne in lignes:
        if ligne.mode == Demande.OUBLI_ANNULE and ligne.session == session:
            derniere_suit = True
        elif ligne.mode == Demande.OUBLI and ligne.session != session:
            derniere_suit = False
    maintenant = horodatage_courant()
    manquantes: set[str] = set()
    for portee in portees:
        t = None if portee is None else seconde(portee)
        if t is not None and any(notee >= t for notee in notees):
            continue
        if t is not None and t <= maintenant:
            manquantes.add(t)
        elif not derniere_suit:
            manquantes.add(maintenant)
    for t in sorted(manquantes):
        ajouter(
            Entree(
                evenement=Evenement.DEMANDE_MEMOIRE,
                session=session,
                principal=AGENT_PRINCIPAL,
                appelant=APPELANT_PRINCIPAL,
                outil=ABSENT,
                classe=SansObjet.SANS_OBJET,
                verdict=Constat.CONSTATE,
                motif=None,
                mode=Demande.OUBLI_ANNULE.value,
                empreinte_entree=ABSENT,
                tool_use_id=ABSENT,
                t=t,
            )
        )
    if manquantes and siennes and siennes[-1].mode == Demande.OUBLI:
        ajouter(siennes[-1])


def _au_journal(
    journal: Path, lire_attributs: LireAttributs
) -> Callable[[Entree], None]:
    """De quoi y ajouter plusieurs lignes : `ATTENTE_VERROU_S` d'attente en tout, le verrou
    du moteur etant tenu."""
    fin = time.monotonic() + ATTENTE_VERROU_S

    def ajouter(entree: Entree) -> None:
        ecrire(
            journal,
            entree,
            lire_attributs=lire_attributs,
            attente=max(0.0, fin - time.monotonic()),
        )

    return ajouter


def _oublier_au_journal(
    memoire: Path, session: str, journaliser: Callable[[], None]
) -> int:
    """Sous le verrou de la memoire : la ligne, puis le souvenir retire. Rend le nombre de
    copies du souvenir qui survivent sous un autre lien dur."""
    verrou = verrouiller_memoire(memoire, attente=ATTENTE_MEMOIRE_S)
    try:
        oubli = oublier_souvenir(
            memoire, session, journaliser=journaliser, anticipable=lambda _: True
        )
    finally:
        _fermer(verrou)
    return len(oubli.autres_liens)


def _traiter(
    lieux: _Lieux,
    session: str,
    memoire: Path,
    journal: Path,
    lire_attributs: LireAttributs,
    fin: float,
    *,
    lues: Familles,
    etat_lu: EtatMemoire,
    complet: bool,
) -> IssueOubli:
    """Autorise puis efface `session`, ou dit pourquoi non. `lues` et `etat_lu`, lus au
    debut du passage, ne servent qu'a refuser ; ce qu'ils admettent est redemande au journal
    et aux transcriptions, relus pour elle seule, juste avant d'effacer : la premiere fois
    du passage, `LECTURE_MAX_S` a elle ; ensuite, avant `fin`. `complet` : plus aucun
    effacement ne commence."""
    refus = None
    try:
        avant = _etat(lieux.projet, session + SUFFIXE_TRANSCRIPTION)
        if avant is None:
            return IssueOubli.ABSENTE
        if time.monotonic() >= fin:
            return IssueOubli.REPORTEE
        refus = _refus_d_effacer(lues, etat_lu, session, commandee=False)
        if refus is None:
            if complet:
                return IssueOubli.REPORTEE
            etat = _lire_journal(journal, lire_attributs).etat
            if not lieux.relu:
                lieux.relu = True
                fin = max(fin, time.monotonic() + LECTURE_MAX_S)
            familles = Familles(lieux.projet, etat, echeance=fin)
            refus = _refus_d_effacer(familles, etat, session, commandee=False)
    except OSError, JournalIndisponible, JournalAltere:
        return IssueOubli.REPORTEE
    if refus is not None:
        coupee = refus is IssueOubli.ILLISIBLE and time.monotonic() >= fin
        return IssueOubli.REPORTEE if coupee else refus

    survivants = 0

    def journaliser() -> None:
        ajouter = _au_journal(journal, lire_attributs)
        _noter_annulations(etat.lignes, session, familles.annulations(session), ajouter)
        if session not in etat.oubliees:
            ajouter(_entree(session))

    def noter() -> IssueOubli | None:
        nonlocal survivants
        try:
            survivants = _oublier_au_journal(memoire, session, journaliser)
        except OubliRefuse as refuse:
            # `oubli` absent : la ligne n'est pas ecrite (`souvenirs.OubliRefuse`).
            return IssueOubli.REPORTEE if refuse.oubli is None else IssueOubli.INACHEVEE
        except VerrouRefuse:
            lieux.occupe = True
            return IssueOubli.REPORTEE
        except JournalIndisponible, OSError:
            return IssueOubli.REPORTEE
        return None

    try:
        issue = _effacer(lieux, session, avant, noter)
    except _Occupe:
        lieux.occupe = True
        return IssueOubli.REPORTEE
    except _Inacheve, OSError:
        return IssueOubli.INACHEVEE
    if survivants and issue is IssueOubli.EFFACEE:
        return IssueOubli.EFFACEE_RESTES
    return issue


# Ce qui empeche d'effacer (`_refus_d_effacer`), et qu'attendre ne leve pas.
_REFUS = frozenset(
    {
        IssueOubli.SUITE,
        IssueOubli.COPIE,
        IssueOubli.ILLISIBLE,
        IssueOubli.ANNULATION,
        IssueOubli.ANNULATION_TENACE,
    }
)
# Une session sans memoire garde son souvenir, qui date d'avant : elle n'a rien demande.
_ECARTS_SANS_SOUVENIR = frozenset(
    {Ecart.OUBLIEE, Ecart.OUBLI_DEMANDE, Ecart.CONFIDENTIELLE}
)


def _retirer_souvenirs(
    projet: int | None, etat: EtatMemoire, memoire: Path, fin: float
) -> tuple[int, bool]:
    """Retire, sans ligne au journal, le souvenir de chaque session que `Familles.ecart`
    ecarte, que le journal la nomme ou non (une copie, une originale) : combien, et vrai
    s'il en reste. Rien n'est lu si le journal ne porte ni oubli ni demande active.

    Il se recalcule tant que la transcription est la ; absente, il est garde, sauf si la
    session est elle-meme oubliee. Garde ou non retire, il n'est pas injecte pour autant
    (`crochet_claude_code._souvenir_admis`). Un ecart douteux ne retire rien."""
    # La derniere demande de chaque session sur chaque axe : annulee au journal, elle ne
    # vaut pas la lecture de toutes les transcriptions a chaque ouverture.
    dernieres: dict[tuple[str, bool], str] = {}
    for ligne in etat.lignes:
        sur_oubli = ligne.mode in (Demande.OUBLI, Demande.OUBLI_ANNULE)
        dernieres[ligne.session, sur_oubli] = ligne.mode
    nommees = etat.oubliees | {
        session
        for (session, _), mode in dernieres.items()
        if mode in (Demande.OUBLI, Demande.CONFIDENTIEL)
    }
    if not nommees:
        return 0, False
    # Si le temps manque, celles que le journal nomme sont deja vues.
    a_voir = sorted(
        sessions_avec_souvenir(memoire),
        key=lambda s: (s not in etat.oubliees, s not in nommees, s),
    )
    a_retirer = []
    familles = Familles(projet, etat, echeance=fin)
    incomplet = False
    for session in a_voir:
        if session in etat.oubliees:
            a_retirer.append(session)
            continue
        if projet is None or SESSION_COMPLETE.fullmatch(session) is None:
            continue
        if time.monotonic() >= fin:
            incomplet = True
            break
        try:
            if (
                _etat(projet, session + SUFFIXE_TRANSCRIPTION) is not None
                and familles.ecart(session) in _ECARTS_SANS_SOUVENIR
            ):
                a_retirer.append(session)
        except TranscriptionIllisible, OSError:
            incomplet = True
    retires = 0
    # Un temps a part, comme un effacement : la lecture a pu user le sien.
    fin = time.monotonic() + EFFACEMENT_MAX_S
    for session in a_retirer:
        if time.monotonic() >= fin:
            incomplet = True
            break
        try:
            _oublier_au_journal(memoire, session, lambda: None)
            retires += 1
        except VerrouRefuse:
            # Tenu par un autre : l'attendre pour chacun ralentirait l'ouverture d'autant.
            incomplet = True
            break
        except OubliRefuse, OSError:
            incomplet = True
    return retires, incomplet


@contextmanager
def _ouvrir_lieux(
    config: Path, encodage: str, temporaire: Path
) -> Iterator[_Lieux | None]:
    """Les repertoires du moteur, `config` au compte et ferme aux tiers ; `None` si
    `projects/<encodage>` n'existe pas encore. `OSError` sinon."""
    racine = ouvrir_repertoire(config)
    projets = projet = None
    try:
        etat = os.fstat(racine)
        if etat.st_uid != os.geteuid() or etat.st_mode & ECRITURE_TIERCE:
            raise PermissionError("config dir non prive")
        try:
            projets = ouvrir_repertoire(PROJETS, dir_fd=racine)
            projet = ouvrir_repertoire(encodage, dir_fd=projets)
        except FileNotFoundError:
            yield None
            return
        etat = os.fstat(projet)
        if etat.st_uid != os.geteuid() or etat.st_mode & ECRITURE_TIERCE:
            raise PermissionError("repertoire des transcriptions non prive")
        yield _Lieux(racine, projet, encodage, temporaire)
    finally:
        for descripteur in (projet, projets, racine):
            if descripteur is not None:
                _fermer(descripteur)


def faire_menage(
    *,
    config: Path,
    encodage: str,
    memoire: Path,
    journal: Path,
    lire_attributs: LireAttributs = lire_attributs_fd,
    temporaire: Path,
) -> Bilan:
    """Efface les conversations dont l'oubli est demande et autorise, puis retire les
    souvenirs des conversations ecartees. L'appelant tient le verrou d'execution.
    `temporaire` : ou le moteur range `claude-<uid>` (`lanceur.TEMPORAIRE_MOTEUR`), sans
    defaut, comme tout chemin ici : rien n'est efface hors de ce que l'appelant nomme.

    Seul un oubli que le journal porte est examine : sans demande ni oubli au journal, il
    est seul lu. Une demande qu'il a manquee ecarte la conversation, sans l'effacer.

    Ce qui est rendu dans `issues` : un effacement, fait ou inacheve, toujours ; un report,
    tant qu'il dure ; un refus, une fois, au passage qui suit la demande, puis une fois
    encore si l'issue d'avant etait un report ou un effacement inacheve, ou si le passage
    d'avant n'a pas abouti sans qu'il ait deja ete dit (`_Dues`). Un report apres un refus deja dit ne se dit pas : il ne tient qu'au temps, et
    le refus reviendrait sans fin. Un refus alors que la ligne `oubli` est au journal
    est `PARTIELLE` : un effacement inacheve l'a ecrite, ou `sophia-oublier`, rien ne les
    distingue.

    Leve ce qui l'empeche (`JournalIndisponible`, `JournalAltere`, `OSError`...) tant
    qu'aucune issue n'est acquise ; ensuite, `Bilan.echec`.

    Duree : deux fois `LECTURE_MAX_S` au plus, la lecture de tete puis la premiere
    relecture a neuf ; l'effacement alors commence et le retrait des souvenirs,
    `EFFACEMENT_MAX_S` chacun ; et leurs attentes : `ATTENTE_VERROU_S` a chaque lecture du
    journal et pour les lignes d'un effacement, `ATTENTE_MEMOIRE_S`,
    `ATTENTE_HISTORIQUE_S`. Soit 39 s au plus, dont 9 d'attentes. L'heure se regarde entre
    deux lignes, deux fichiers ou deux gestes : s'y ajoutent la lecture du journal, qui
    n'est bornee que par sa taille, celle d'une transcription (`TAILLE_MAX`), le decodage
    d'une ligne (`LIGNE_MAX`), et ce qu'un programme sans verrou ajoute encore a l'ancien
    `history.jsonl` (`_reecrire_historique`)."""
    try:
        return _passer(config, encodage, memoire, journal, lire_attributs, temporaire)
    except Exception:
        dues = _lire_dues(config, encodage)
        _noter_dues(config, encodage, dues._replace(manquees=dues.manquees + 1))
        raise


def _passer(
    config: Path,
    encodage: str,
    memoire: Path,
    journal: Path,
    lire_attributs: LireAttributs,
    temporaire: Path,
) -> Bilan:
    lu = _lire_journal(journal, lire_attributs)
    if not lu.etat.lignes and not lu.etat.oubliees:
        return Bilan()
    dues = _lire_dues(config, encodage)
    nouvelles = lu.nouvelles(dues.manquees)
    fin = time.monotonic() + LECTURE_MAX_S
    issues: list[tuple[datetime, IssueOubli]] = []
    dites: set[int] = set()
    # Demandes dont la personne attend l'issue, et celles qui l'attendront encore.
    attendues: set[int] = set()
    restent: set[int] = set()
    commencees = souvenirs = 0
    incomplet = False
    echec = None
    try:
        with _ouvrir_lieux(config, encodage, temporaire) as lieux:
            projet = None if lieux is None else lieux.projet
            lues = Familles(projet, lu.etat, echeance=fin)
            demandes = _oublis_demandes(lu.etat.lignes, lues)
            attendues = {r for r, _ in demandes if r >= nouvelles or r in dues.rangs}
            restent = set(attendues)
            for rang, demande in demandes:
                if lieux is None:
                    issue = IssueOubli.ABSENTE
                else:
                    issue = _traiter(
                        lieux,
                        demande.session,
                        memoire,
                        journal,
                        lire_attributs,
                        fin,
                        lues=lues,
                        etat_lu=lu.etat,
                        complet=commencees >= SESSIONS_MAX or lieux.occupe,
                    )
                if issue in _REFUS and demande.session in lu.etat.oubliees:
                    issue = IssueOubli.PARTIELLE
                commence = issue in EFFACEES or issue is IssueOubli.INACHEVEE
                commencees += commence
                if commence or rang in attendues:
                    issues.append((datetime.fromisoformat(demande.t), issue))
                    dites.add(rang)
                    if issue in (IssueOubli.REPORTEE, IssueOubli.INACHEVEE):
                        restent.add(rang)
                    else:
                        restent.discard(rang)
            try:
                souvenirs, incomplet = _retirer_souvenirs(projet, lu.etat, memoire, fin)
            except SouvenirIllisible, OSError:
                incomplet = True
    except Exception as erreur:
        if not issues:
            raise
        echec = type(erreur).__name__
    _noter_dues(config, encodage, _Dues(rangs=frozenset(restent)))
    return Bilan(tuple(issues), souvenirs, incomplet, echec, frozenset(dites | restent))


def effacer_commandee(
    *,
    config: Path,
    encodage: str,
    session: str,
    journal: Path,
    lire_attributs: LireAttributs = lire_attributs_fd,
    temporaire: Path,
) -> tuple[IssueOubli, int]:
    """Efface `session`, dont `sophia-oublier` vient d'ecrire l'oubli et de retirer le
    souvenir : son issue, et combien de ses copies sont ecartees avec elle. L'appelant tient
    le verrou d'execution. Leve ce que levent la lecture du journal et `_ouvrir_lieux` ; rien
    n'est alors efface. `REPORTEE` : rien ne l'est non plus, le verrou du moteur ou l'ecriture
    au journal ayant manque."""
    with _ouvrir_lieux(config, encodage, temporaire) as lieux:
        if lieux is None:
            return IssueOubli.ABSENTE, 0
        avant = _etat(lieux.projet, session + SUFFIXE_TRANSCRIPTION)
        if avant is None:
            return IssueOubli.ABSENTE, 0
        etat = _lire_journal(journal, lire_attributs).etat
        familles = Familles(lieux.projet, etat)
        copies, _ = familles.copies_presentes(session)
        refus = _refus_d_effacer(familles, etat, session, commandee=True)
        if refus is not None:
            return refus, len(copies)

        def noter() -> IssueOubli | None:
            try:
                _noter_annulations(
                    etat.lignes,
                    session,
                    familles.annulations(session),
                    _au_journal(journal, lire_attributs),
                )
            except JournalIndisponible:
                return IssueOubli.REPORTEE
            return None

        try:
            return _effacer(lieux, session, avant, noter), len(copies)
        except _Occupe:
            return IssueOubli.REPORTEE, len(copies)
        except _Inacheve, OSError:
            return IssueOubli.INACHEVEE, len(copies)
