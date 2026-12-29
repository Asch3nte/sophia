"""Aide de tests partagee : un monde a effacer (lot M-b2b), entierement sous `tmp_path`.

La conversation `A` est a oublier (la phrase tapee en dernier, la ligne au journal), `B`
ne demande rien. Chaque emplacement de la liste fermee du registre `sophia-memoire-auto`
(« M-b2b : code », contrat M-b §3.5 et §12) porte un element de `A`, et un de `B` ; `A` y
met `SECRET`. La liste est recopiee ici du registre, jamais lue dans `sophia.menage`.
"""

import fcntl
import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path

from test_demandes import ligne
from test_familles import OUBLIE, contenu, heure, sid, sophia, user

from sophia import journal as j
from sophia import menage
from sophia import souvenirs as sv
from sophia.demandes import IssueOubli
from sophia.journal import FS_APPEND_FL, Evenement

# Des lettres : la casse d'un nom doit pouvoir changer.
A, B, C, D = (sid(n) for n in (0xABCDEF, 0xBEEF, 0xCAFE, 0xDEAF))
ENCODAGE = "-srv-run"
SECRET = "le-secret-du-jardin"
COMPTE = f"claude-{os.geteuid()}"
DEMANDE = Evenement.DEMANDE_MEMOIRE
REPERTOIRES = (
    "file-history",
    "session-env",
    "uploads",
    "image-cache",
    "dev-mods",
    "tasks",
)
# Collages : cite par A seule ; par A et B ; par A et une ligne illisible.
SEUL, PARTAGE, DOUTEUX = "deadbeefcafe0001", "deadbeefcafe0002", "deadbeefcafe0003"
ECHANGES = [user("Bonjour"), sophia("Oui ?"), user("Une question"), sophia("Bien.")]
SECRETS = [user(f"Voici {SECRET}"), sophia(f"Je note {SECRET}"), *ECHANGES[2:]]
DEMANDEE = heure(4, 1)
# Le fichier d'etat des annonces (registre, « M-b2b : serie 1 codee »), et sa seule forme.
DUES = f"config/sophia-annonces-dues{ENCODAGE}"
FORME_DUES = re.compile(rb"([0-9]{1,4}):((?:[0-9]{1,9}(?:,[0-9]{1,9})*)?) *\n")


def append_factice(_fd):
    """Seul root pose l'attribut append-only : injecte."""
    return FS_APPEND_FL


def historique(session, texte="bonjour", *collages, **extra):
    """Une ligne d'`history.jsonl`, comme le moteur 2.1.322 l'ecrit (mesure V1)."""
    colles = {
        str(n): {"id": n, "type": "text", "contentHash": h}
        for n, h in enumerate(collages, 1)
    }
    ligne = {"display": texte, "pastedContents": colles, "timestamp": 1}
    ligne |= {"project": "/srv/run", "sessionId": session} | extra
    return json.dumps(ligne).encode() + b"\n"


def deposer(chemin: Path, octets: bytes = b"x", mode=0o600) -> Path:
    manquants = [p for p in chemin.parents if not p.exists()]
    for p in reversed(manquants):
        p.mkdir(mode=0o700)
    chemin.write_bytes(octets)
    chemin.chmod(mode)
    return chemin


def arbre(racine: Path) -> dict[str, tuple]:
    """Tout ce qui est sous `racine` : nature, mode, proprietaire, inode, contenu ou cible.
    Rien n'est suivi ; un tube n'est pas ouvert."""
    vus = {}
    for rep, dossiers, fichiers in os.walk(racine):
        for nom in dossiers + fichiers:
            chemin = os.path.join(rep, nom)
            etat = os.lstat(chemin)
            dedans = None
            if stat.S_ISREG(etat.st_mode):
                dedans = Path(chemin).read_bytes()
            elif stat.S_ISLNK(etat.st_mode):
                dedans = os.readlink(chemin)
            vus[os.path.relpath(chemin, racine)] = (
                etat.st_mode,
                etat.st_uid,
                etat.st_ino,
                dedans,
            )
    return vus


def ecrire_dues(manquees=0, rangs=()) -> bytes:
    """Un fichier d'etat conforme."""
    return f"{manquees}:{','.join(map(str, rangs))}".ljust(1023).encode() + b"\n"


def lire_dues(chemin: Path, demandes: int) -> tuple[int, set[int]] | None:
    """Les ouvertures manquees et les rangs retenus ; `None` : pas de fichier. Exige ce
    qu'il a le droit d'etre : prive, de taille fixe, des nombres seuls, chaque rang celui
    d'une des `demandes` lignes du journal. Donc ni identifiant, ni date, ni texte."""
    if not os.path.lexists(chemin):
        return None
    etat = os.lstat(chemin)
    assert stat.S_ISREG(etat.st_mode) and stat.S_IMODE(etat.st_mode) == 0o600
    assert (etat.st_uid, etat.st_nlink, etat.st_size) == (os.geteuid(), 1, 1024)
    forme = FORME_DUES.fullmatch(chemin.read_bytes())
    assert forme is not None, "annonces dues : autre chose que des nombres"
    rangs = [int(x) for x in forme[2].split(b",") if x]
    assert rangs == sorted(set(rangs)) and len(rangs) <= 64
    assert all(rang < demandes for rang in rangs)
    return int(forme[1]), set(rangs)


def sans_dues(vu: dict[str, tuple]) -> dict[str, tuple]:
    """Une arborescence sans le fichier d'etat, qui se juge par `lire_dues`."""
    return {nom: reste for nom, reste in vu.items() if nom != DUES}


class Monde:
    """`traces=False` : ni traces, ni historique, pour un banc de l'autorisation. `nommee` :
    une ligne d'`history.jsonl` que rien ne decode porte l'identifiant de `A` ; elle reste,
    et compte pour un reste (S4). Faux, elle porte celui de `B` : `A` part sans reste."""

    def __init__(self, racine: Path, *, traces=True, nommee=True):
        self.nommee = traces and nommee
        self.racine = racine
        self.config = racine / "config"
        self.projet = self.config / "projects" / ENCODAGE
        self.memoire = racine / "memoire"
        self.journal = racine / "journal"
        self.temporaire = racine / "tmp"
        self.historique = self.config / "history.jsonl"
        racine.mkdir(mode=0o700, exist_ok=True)
        for rep in (self.projet, self.memoire, self.journal, self.temporaire):
            rep.mkdir(mode=0o700, parents=True)
        for rep in (self.config, self.config / "projects"):
            rep.chmod(0o700)
        deposer(self.journal / "journal.jsonl", b"")
        self.poser(A, contenu(A, [*SECRETS, user(OUBLIE)]))
        self.poser(B, contenu(B, ECHANGES))
        if traces:
            for session, octets in ((A, SECRET.encode()), (B, b"a B")):
                for chemin in self.traces(session):
                    deposer(chemin, octets)
            self.poser_historique()
        for session, texte in ((A, SECRET), (B, "a B")):
            self.retenir(session, texte)
        self.noter(DEMANDE, "oubli", A, DEMANDEE)

    # --- poser ---

    def traces(self, session) -> list[Path]:
        """Un fichier par emplacement de la liste fermee, transcription, historique et
        collages exceptes."""
        c, p = self.config, self.projet
        return [
            *(c / nom / session / "sous" / "f.txt" for nom in REPERTOIRES),
            c / "debug" / f"{session}.txt",
            c / "telemetry" / f"1p_failed_events.{session}.{C}.json",
            self.temporaire / COMPTE / ENCODAGE / session / "scratchpad" / "i.png",
            p / session / "subagents" / "agent-1.jsonl",
            p / session / "tool-results" / "r.txt",
            p / f"{session}.orphaned-12.jsonl",
            p / f"{session}.jsonl.superseded-3",
        ]

    def poser_historique(self):
        """Lignes de `A` melees a d'autres ; `gardees` : ce qui doit rester, a l'octet."""
        for nom in (SEUL, PARTAGE, DOUTEUX):
            deposer(self.config / "paste-cache" / f"{nom}.txt", nom.encode())
        gardees = [
            historique(B, "b1", PARTAGE),
            f"illisible {DOUTEUX} {A if self.nommee else B}\n".encode(),
            historique(B, f"parle de {A}"),
        ]
        siennes = [
            historique(A, SECRET, PARTAGE),
            historique(A, SECRET, SEUL),
            historique(A, SECRET, DOUTEUX),
        ]
        self.gardees, self.siennes = b"".join(gardees), siennes
        melees = [x for paire in zip(siennes, gardees, strict=True) for x in paire]
        deposer(self.historique, b"".join(melees), 0o640)

    def poser(self, session, brut, mode=0o600) -> Path:
        return deposer(self.projet / f"{session}.jsonl", brut, mode)

    def retenir(self, session, texte="x", date="2026-12-27"):
        return sv.ecrire_souvenir(
            self.memoire,
            sv.Souvenir(
                session=session,
                date=date,
                resume=f"resume {texte}",
                positions_sophia=(),
                affirmations_utilisateur=(),
            ),
        )

    def noter(self, evenement, mode="-", session="-", t=DEMANDEE):
        if evenement in (Evenement.OUVERTURE, Evenement.DEBUT_SESSION):
            # Ces deux-la portent le profil ; `ligne` ne les construit pas.
            ouverture = evenement is Evenement.OUVERTURE
            entree = j.Entree(
                evenement=evenement,
                session=session,
                principal="sophia",
                appelant=j.ABSENT if ouverture else j.APPELANT_PRINCIPAL,
                outil=j.ABSENT,
                classe=j.SansObjet.SANS_OBJET,
                verdict=j.Constat.CONSTATE,
                motif=None,
                mode=mode,
                empreinte_entree=j.ABSENT if ouverture else "0" * 64,
                tool_use_id=j.ABSENT,
                t=t,
            )
        else:
            entree = ligne(evenement, mode, session=session, t=t)
        j.ecrire(self.journal, entree, lire_attributs=append_factice)

    # --- agir ---

    def menage(self):
        return menage.faire_menage(
            config=self.config,
            encodage=ENCODAGE,
            memoire=self.memoire,
            journal=self.journal,
            temporaire=self.temporaire,
            lire_attributs=append_factice,
        )

    def commander(self, session=A):
        return menage.effacer_commandee(
            config=self.config,
            encodage=ENCODAGE,
            session=session,
            journal=self.journal,
            temporaire=self.temporaire,
            lire_attributs=append_factice,
        )

    # --- voir ---

    @property
    def issue(self) -> IssueOubli:
        """Celle d'un effacement entier de ce monde, tel qu'il est pose."""
        return IssueOubli.EFFACEE_RESTES if self.nommee else IssueOubli.EFFACEE

    @property
    def dite(self) -> tuple:
        """Les `issues` du menage qui l'efface."""
        return ((datetime.fromisoformat(DEMANDEE), self.issue),)

    def transcription(self, session=A) -> Path:
        return self.projet / f"{session}.jsonl"

    def souvenir(self, session=A) -> Path:
        return self.memoire / f"2026-12-27_{session}.json"

    def arbre(self) -> dict[str, tuple]:
        return arbre(self.racine)

    def lignes(self) -> list[dict]:
        octets = (self.journal / "journal.jsonl").read_bytes()
        return [json.loads(x) for x in octets.splitlines()]

    def oublis(self) -> list[str]:
        """Les sessions des lignes `oubli` du journal, l'evenement, pas la demande."""
        return [
            x["session"]
            for x in self.lignes()
            if x["evenement"] == Evenement.OUBLI.value
        ]

    def dues(self) -> tuple[int, set[int]] | None:
        demandes = sum(x.get("evenement") == DEMANDE.value for x in self.lignes())
        nom = f"sophia-annonces-dues{self.projet.name}"
        return lire_dues(self.config / nom, demandes)

    def a_effacer(self) -> set[str]:
        """Les chemins que la liste fermee fait disparaitre pour `A`, repertoires compris."""
        partis = [
            self.transcription(),
            self.souvenir(),
            self.config / "paste-cache" / f"{SEUL}.txt",
            *self.traces(A),
        ]
        noms = {os.path.relpath(p, self.racine) for p in partis}
        for chemin in list(noms):
            tete, marque, _ = chemin.partition(f"/{A}/")
            if marque:
                # Le repertoire `A` et tout ce qu'il contient.
                fin = Path(chemin).parent
                while str(fin) != tete:
                    noms.add(str(fin))
                    fin = fin.parent
        return noms

    def exiger_verrous_libres(self):
        for chemin in (self.memoire, self.journal / "journal.jsonl"):
            fd = os.open(chemin, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
