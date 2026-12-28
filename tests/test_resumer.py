"""V0-3d2b : la commande `sophia-resumer` (`sophia.resumer`).

Contrat : registre sophia-v0-3, « Cadrage expert V0-3d2 » §1 (ordre 1-9, codes
0/1/2/3/4) et §4 (verrou court aux deux bouts, jamais pendant l'appel au modele),
« Implementation V0-3d2b / Contrat observable » (messages mot a mot) et
« Orchestrateur apres implementation V0-3d2b » (D1, D2). Les attendus partent de
ces textes, pas du code.

Tout vit sous `tmp_path` : vrai journal (`journal.ecrire`), vraie memoire
(`ecrire_souvenir`), vraie transcription (`lire_transcription`) sous
`<config>/projects/<encodage>/`. Ce qui est injecte, par remplacement de noms dans
`sophia.resumer` (la commande n'a aucun parametre : dette de testabilite, comme
`sophia.oubli`) :

- `resumer` : un faux, jamais le moteur ;
- `sessions_sous_memoire` et `relire_depuis` : les vrais, l'attribut append-only seul
  injecte (seul root le pose) ;
- `verrouiller_memoire`, `ecrire_souvenir` : les vrais, sous espion (etat du verrou
  a l'appel) ou remplaces pour poser un refus ;
- `datetime`, `ZoneInfo` : l'instant et le fuseau de la reference `aujourd_hui`.

Les courses sont posees dans le faux resumeur (pendant l'appel au modele) ou dans
l'espion de `relire_depuis` (sous verrou), avec un vrai processus `sophia-oublier`
quand le contrat le permet ; jamais par une attente arbitraire.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import errno
import fcntl
import functools
import gc
import os
import shutil
import signal
import stat
import subprocess
import sys
import tomllib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest
from aide_echeance import echeance
from test_journal_relecture import _ajouter, _entree, _lignes, _rechainer, avec_append
from test_transcription_claude_code import SESSION, base, humain, octets, user_str
from test_transcription_claude_code import ecrire as ecrire_transcription

from sophia import journal, souvenirs
from sophia import resumer as cmd
from sophia.journal import FICHIER
from sophia.oubli import _entree as ligne_oubli
from sophia.resumeur_claude_code import CodeResume, ResumeRefuse
from sophia.sortie_claude_code import CodeEnveloppe
from sophia.souvenirs import (
    MAX_ENTREES,
    CodeEcriture,
    CodeVerrou,
    EcritureRefusee,
    SouvenirIllisible,
    VerrouRefuse,
    canonique_souvenir,
    nom_souvenir,
    souvenir_present,
    valider_souvenir,
)
from sophia.transcription_claude_code import (
    TranscriptionIllisible,
    lire_transcription,
)

RACINE_DEPOT = Path(__file__).resolve().parents[1]
PREFIXE = "sophia-resumer : "
EXECUTION = "/srv/sophia/execution"
ENCODAGE = "-srv-sophia-execution"
DATE = "2003-02-01"  # date du premier tour, fixee par `resumer` (D2)
AUTRE = "5e55a01c-0000-4000-8000-0000000000c1"
SECRET = "SECRETXYZ-contenu-tiers"
RESUME = "Nous avons parle du jardin partage et de la recolte des courges."
# Dernier tour de `base()` (n3, seule ligne du tour de Sophia) : ce que `dernier_tour`
# doit porter une fois cette transcription resumee (contrat M-b §2.3).
DERNIER_TOUR = "2026-11-16T13:03:00.003Z"
OPTIONS = ("--config", "--execution", "--memoire", "--journal", "--resumeur")


def souvenir(date: str = DATE, session: str = SESSION):
    return valider_souvenir(
        {
            "session": session,
            "date": date,
            "resume": RESUME,
            "positions_sophia": ["Sophia a doute du calendrier des semis."],
            "affirmations_utilisateur": [
                {"texte": "les courges aiment le compost", "date": date}
            ],
        }
    )


def a_jour(date: str = DATE):
    """Le souvenir de SESSION qui couvre deja toute la transcription `base()`."""
    return replace(souvenir(date), dernier_tour=DERNIER_TOUR)


def libre(chemin: Path, repertoire: bool = True) -> bool | None:
    """Vrai si un verrou exclusif se prend sur `chemin` (descripteur a part, donc
    description de fichier a part : flock y voit tout autre porteur) ; `None` si
    `chemin` ne s'ouvre pas (absent, ferme)."""
    try:
        fd = os.open(chemin, os.O_RDONLY | (os.O_DIRECTORY if repertoire else 0))
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def descripteurs() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


class Espion:
    """Appelle `cible` ; garde les arguments et l'etat du verrou de la memoire a
    chaque appel ; `avant` (une course) s'execute juste avant `cible`."""

    def __init__(self, monde, cible):
        self.monde = monde
        self.cible = cible
        self.appels = []
        self.verrou_libre = []
        self.avant = None

    def __call__(self, *args, **kwargs):
        self.appels.append((args, kwargs))
        self.verrou_libre.append(libre(self.monde.memoire))
        if self.avant is not None:
            self.avant()
        return self.cible(*args, **kwargs)


class FauxResumeur:
    """`resumer` remplace : jamais le moteur. Garde l'appel, l'etat des verrous
    (memoire, journal) pendant l'appel ; `action` est ce qui arrive pendant que le
    modele resume ; rend un souvenir de date `date`, ou leve `refus`."""

    def __init__(self, monde):
        self.monde = monde
        self.appels = []
        self.memoire_libre = []
        self.journal_libre = []
        self.action = None
        self.refus = None
        self.date = DATE

    def __call__(self, transcription, **kwargs):
        self.appels.append((transcription, kwargs))
        self.memoire_libre.append(libre(self.monde.memoire))
        self.journal_libre.append(libre(self.monde.fichier_journal, repertoire=False))
        if self.action is not None:
            self.action()
        if self.refus is not None:
            raise self.refus
        return souvenir(self.date)


class Monde:
    def __init__(self, tmp: Path, journal_prive, monkeypatch):
        self.tmp = tmp
        self.memoire = tmp / "memoire"
        self.memoire.mkdir(mode=0o700)
        self.journal = tmp / "journal"
        self.journal.mkdir(mode=0o700)
        journal_prive(self.journal)
        self.fichier_journal = self.journal / FICHIER
        self.ecrire(_entree(0))
        self.ecrire(ligne_oubli(AUTRE))  # une autre session oubliee : sans effet
        self.config = tmp / "config"
        self.config.mkdir(mode=0o700)
        self.projet = self.config / "projects" / ENCODAGE
        self.projet.mkdir(parents=True)
        ecrire_transcription(self.projet, base())
        self.resumeur = tmp / "resumeur"
        self.faux = FauxResumeur(self)
        self.oubliees = Espion(
            self,
            functools.partial(
                journal.sessions_sous_memoire, lire_attributs=avec_append
            ),
        )
        self.relire = Espion(
            self, functools.partial(journal.relire_depuis, lire_attributs=avec_append)
        )
        self.verrou = Espion(self, souvenirs.verrouiller_memoire)
        self.ecriture = Espion(self, souvenirs.ecrire_souvenir)
        self.remplacement = Espion(self, souvenirs.remplacer_souvenir)
        monkeypatch.setattr(cmd, "resumer", self.faux)
        monkeypatch.setattr(cmd, "sessions_sous_memoire", self.oubliees)
        monkeypatch.setattr(cmd, "relire_depuis", self.relire)
        monkeypatch.setattr(cmd, "verrouiller_memoire", self.verrou)
        monkeypatch.setattr(cmd, "ecrire_souvenir", self.ecriture)
        monkeypatch.setattr(cmd, "remplacer_souvenir", self.remplacement)
        self.attendu = self.octets()

    # --- journal ---------------------------------------------------------------
    def ecrire(self, entree) -> None:
        journal.ecrire(self.journal, entree, lire_attributs=avec_append)
        self.attendu = self.octets()

    def oublier(self, session: str = SESSION) -> None:
        self.ecrire(ligne_oubli(session))

    def octets(self) -> bytes:
        return self.fichier_journal.read_bytes()

    def figer(self) -> None:
        """Ce que le banc vient d'ecrire au journal devient l'attendu."""
        self.attendu = self.octets()

    # --- commande --------------------------------------------------------------
    def argv(self, session: str = SESSION, **valeurs) -> list[str]:
        defaut = {
            "config": str(self.config),
            "execution": EXECUTION,
            "memoire": str(self.memoire),
            "journal": str(self.journal),
            "resumeur": str(self.resumeur),
        }
        defaut.update(valeurs)
        sortie = []
        for cle, valeur in defaut.items():
            sortie += [f"--{cle}", valeur]
        return [*sortie, "--", session]

    def lancer(
        self, capfd, arguments=None, *, fd=True, verrou=True
    ) -> tuple[int, str, str]:
        capfd.readouterr()
        gc.collect()  # voir le commentaire de tete
        avant = descripteurs()
        code = cmd.main(self.argv() if arguments is None else arguments)
        apres = descripteurs()
        sortie = capfd.readouterr()
        if fd:
            assert apres == avant, "descripteur laisse ouvert"
        propre(sortie.err, self.tmp)
        if verrou:
            assert libre(self.memoire) is not False, "verrou de la memoire laisse tenu"
        return code, sortie.out, sortie.err

    def souvenirs(self) -> list[str]:
        return sorted(os.listdir(self.memoire))


def propre(err: str, tmp: Path) -> None:
    """stderr : jamais un chemin, ni la session, ni un contenu, ni un texte d'OSError."""
    assert str(tmp) not in err
    assert "/" not in err
    assert SESSION not in err
    assert SECRET not in err
    assert "Errno" not in err and "No such file" not in err
    assert "Traceback" not in err


def refus(code_err: tuple[int, str, str], code: int, message: str) -> None:
    assert code_err == (code, "", PREFIXE + message + "\n")


@pytest.fixture
def monde(tmp_path, journal_prive, monkeypatch):
    return Monde(tmp_path, journal_prive, monkeypatch)


# --- Code 0 : chemin nominal ----------------------------------------------------


def test_nominal_ecrit_le_souvenir_et_annonce_son_nom_code_zero(monde, capfd):
    code, out, err = monde.lancer(capfd)
    attendu = a_jour()  # le code pose `dernier_tour`, pas le modele
    assert (code, out, err) == (0, f"ecrit {nom_souvenir(attendu)}\n", "")
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]
    assert (monde.memoire / nom_souvenir(attendu)).read_bytes() == (
        canonique_souvenir(attendu)
    )
    assert monde.octets() == monde.attendu  # aucune ligne de journal


def test_nominal_le_resumeur_recoit_la_transcription_et_les_repertoires(monde, capfd):
    fd = os.open(monde.projet, os.O_RDONLY | os.O_DIRECTORY)
    try:
        attendue = lire_transcription(fd, SESSION)
    finally:
        os.close(fd)
    assert monde.lancer(capfd)[0] == 0
    ((transcription, kwargs),) = monde.faux.appels
    assert transcription == attendue
    assert kwargs["repertoire"] == monde.resumeur
    assert kwargs["config_dir"] == monde.config
    assert kwargs["base"] is os.environ


def test_d2_la_date_du_souvenir_est_celle_du_resumeur_pas_celle_du_jour(
    monde, capfd, monkeypatch
):
    # D2 : la date du souvenir est celle du premier tour, fixee par `resumer` ;
    # l'instant a Bruxelles ne sert que de reference au refus FUTUR.
    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 17, 12, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(cmd, "datetime", Horloge)
    monde.faux.date = "2026-10-03"
    code, out, err = monde.lancer(capfd)
    assert (code, out, err) == (0, f"ecrit 2026-10-03_{SESSION}.json\n", "")
    assert monde.souvenirs() == [f"2026-10-03_{SESSION}.json"]


def test_la_reference_aujourd_hui_est_le_jour_a_bruxelles_de_l_instant(
    monde, capfd, monkeypatch
):
    # 23h30 UTC le 17 = 00h30 le 18 a Bruxelles : un souvenir du 18 n'est pas futur.
    zones = []

    def zone(nom):
        zones.append(nom)
        return ZoneInfo(nom)

    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 17, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(cmd, "datetime", Horloge)
    monkeypatch.setattr(cmd, "ZoneInfo", zone)
    monde.faux.date = "2026-11-18"
    code, out, _ = monde.lancer(capfd)
    assert (code, out) == (0, f"ecrit 2026-11-18_{SESSION}.json\n")
    assert zones and set(zones) == {"Europe/Brussels"}
    ((_, kwargs),) = monde.ecriture.appels
    assert str(kwargs["aujourd_hui"]) == "2026-11-18"


def test_un_souvenir_du_lendemain_a_bruxelles_est_futur(monde, capfd, monkeypatch):
    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 17, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(cmd, "datetime", Horloge)
    monde.faux.date = "2026-11-19"
    refus(monde.lancer(capfd), 1, "ecriture futur, resume perdu")
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


def test_un_souvenir_futur_sans_horloge_injectee_est_refuse(monde, capfd):
    monde.faux.date = "2999-01-01"
    refus(monde.lancer(capfd), 1, "ecriture futur, resume perdu")
    assert monde.souvenirs() == []


def test_un_souvenir_d_une_autre_session_dans_la_memoire_n_empeche_rien(monde, capfd):
    souvenirs.ecrire_souvenir(monde.memoire, souvenir(session=AUTRE))
    assert monde.lancer(capfd)[0] == 0
    assert monde.souvenirs() == sorted(
        [f"{DATE}_{AUTRE}.json", f"{DATE}_{SESSION}.json"]
    )


def test_l_ordre_des_options_est_libre(monde, capfd):
    arguments = monde.argv()
    fin = arguments.index("--")
    paires = [arguments[i : i + 2] for i in range(0, fin, 2)]
    melange = [x for paire in reversed(paires) for x in paire] + arguments[fin:]
    assert monde.lancer(capfd, melange)[0] == 0


def test_execution_est_encodee_par_remplacement_des_obliques(monde, capfd):
    projet = monde.config / "projects" / "-a-b-c9"
    projet.mkdir()
    ecrire_transcription(projet, base())
    (monde.projet / f"{SESSION}.jsonl").unlink()
    assert monde.lancer(capfd, monde.argv(execution="/a-b/c9"))[0] == 0


def test_execution_d_un_seul_segment_et_inexistante_est_admise(monde, capfd):
    projet = monde.config / "projects" / "-z"
    projet.mkdir()
    ecrire_transcription(projet, base())
    assert not Path("/z").exists()
    assert monde.lancer(capfd, monde.argv(execution="/z"))[0] == 0


def test_une_ligne_non_oubli_de_la_session_n_est_pas_un_oubli(monde, capfd):
    monde.ecrire(_entree(1, session=SESSION))
    monde.faux.action = lambda: monde.ecrire(_entree(2, session=SESSION))
    assert monde.lancer(capfd)[0] == 0


def test_un_oubli_d_un_prefixe_de_la_session_n_est_pas_un_oubli(monde, capfd):
    # egalite exacte : un prefixe (session courte d'avant UUID_MOTEUR) n'est pas elle
    monde.oublier(SESSION[:13])
    monde.faux.action = lambda: monde.oublier(SESSION[:8])
    assert monde.lancer(capfd)[0] == 0
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


def test_un_oubli_d_une_autre_session_pendant_le_resume_n_empeche_rien(monde, capfd):
    monde.faux.action = lambda: monde.oublier(AUTRE)
    assert monde.lancer(capfd)[0] == 0
    assert monde.octets() == monde.attendu


def test_config_lisible_par_le_groupe_et_les_autres_est_admise(monde, capfd):
    monde.config.chmod(0o755)
    assert monde.lancer(capfd)[0] == 0


# --- Code 2 : arguments ---------------------------------------------------------


def _invalides(monde) -> dict[str, list[str]]:
    a = monde.argv
    cas = {
        "rien": [],
        "session seule": ["--", SESSION],
        "sans session": a()[:-2],
        "deux sessions": [*a(), AUTRE],
        "session majuscule": a(SESSION.upper()),
        "session prefixe": a(SESSION[:8]),
        "session trop longue": a(SESSION + "0"),
        "session vide": a(""),
        "option inconnue": [*a()[:-2], "--autre", "/x", "--", SESSION],
        "aide courte": ["-h"],
        "aide longue": ["--help"],
        "abreviation": ["--conf" if x == "--config" else x for x in a()],
    }
    for option in OPTIONS:
        cle = option[2:]
        sans = a()
        i = sans.index(option)
        cas[f"{cle} absente"] = sans[:i] + sans[i + 2 :]
        cas[f"{cle} deux fois"] = [option, a()[i + 1], *a()]
        cas[f"{cle} vide"] = a(**{cle: ""})
        cas[f"{cle} relative"] = a(**{cle: "relatif/x"})
    for mauvaise in [
        "/",
        "/x/",
        "//x",
        "/a//b",
        "/X",
        "/a.b",
        "/a_b",
        "/a b",
        "x",
        "/é",
    ]:
        cas[f"execution {mauvaise!r}"] = a(execution=mauvaise)
    return cas


@pytest.mark.parametrize(
    "cas",
    [
        "rien",
        "session seule",
        "sans session",
        "deux sessions",
        "session majuscule",
        "session prefixe",
        "session trop longue",
        "session vide",
        "option inconnue",
        "aide courte",
        "aide longue",
        "abreviation",
        *[
            f"{o[2:]} {s}"
            for o in OPTIONS
            for s in ("absente", "deux fois", "vide", "relative")
        ],
        *[
            f"execution {m!r}"
            for m in [
                "/",
                "/x/",
                "//x",
                "/a//b",
                "/X",
                "/a.b",
                "/a_b",
                "/a b",
                "x",
                "/é",
            ]
        ],
    ],
)
def test_arguments_invalides_code_deux_sans_rien_lire(monde, capfd, cas):
    refus(monde.lancer(capfd, _invalides(monde)[cas]), 2, "arguments invalides")
    assert monde.oubliees.appels == []
    assert monde.faux.appels == []
    assert monde.verrou.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


# --- Etape 2 : liste d'oubli (premier passage) -----------------------------------


def test_session_deja_oubliee_code_quatre_sans_appel_au_modele(monde, capfd):
    monde.oublier()
    refus(monde.lancer(capfd), 4, "session oubliee")
    assert monde.faux.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


def test_oubli_en_premiere_ligne_du_journal_compte(monde, capfd, journal_prive):
    monde.fichier_journal.unlink()
    journal_prive(monde.journal)
    monde.oublier()
    monde.ecrire(_entree(5))
    refus(monde.lancer(capfd), 4, "session oubliee")


def test_journal_absent_code_un_jamais_liste_vide(monde, capfd):
    monde.fichier_journal.unlink()
    refus(monde.lancer(capfd), 1, "journal indisponible")
    assert monde.faux.appels == []
    assert monde.souvenirs() == []


def test_journal_sans_attribut_ajout_seul_est_indisponible(monde, capfd, monkeypatch):
    # Le vrai `sessions_sous_memoire` : sous tmp_path, aucun fichier ne porte +a.
    monkeypatch.setattr(cmd, "sessions_sous_memoire", journal.sessions_sous_memoire)
    refus(monde.lancer(capfd), 1, "journal indisponible")
    assert monde.faux.appels == []
    assert monde.octets() == monde.attendu


def test_journal_altere_code_un_et_jamais_liste_partielle(monde, capfd):
    # l'oubli de la session est lisible avant la ligne alteree : la liste n'est
    # pas rendue partielle, c'est l'alteration qui l'emporte
    monde.oublier()
    with open(monde.fichier_journal, "ab") as f:
        f.write(b'{"pas":"une ligne"}\n')
    monde.figer()
    refus(monde.lancer(capfd), 1, "journal altere")
    assert monde.faux.appels == []
    assert monde.octets() == monde.attendu


def test_journal_altere_en_tete_est_altere(monde, capfd):
    lignes = _lignes(monde.journal)
    lignes[0] = lignes[0].replace(b"Read", b"Edit", 1)
    monde.fichier_journal.write_bytes(b"".join(x + b"\n" for x in lignes))
    monde.figer()
    refus(monde.lancer(capfd), 1, "journal altere")
    assert monde.faux.appels == []


# --- Etape 3 : deja resumee -----------------------------------------------------


def test_session_deja_resumee_code_trois_sans_appel_au_modele(monde, capfd):
    souvenirs.ecrire_souvenir(monde.memoire, a_jour("2001-01-01"))
    avant = _etat_memoire(monde.memoire)
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant
    assert monde.octets() == monde.attendu


def test_memoire_absente_est_refusee_code_un(monde, capfd):
    monde.memoire.rmdir()
    refus(monde.lancer(capfd), 1, "memoire memoire_absente")
    assert monde.faux.appels == []


def _message_illisible(memoire: Path) -> str:
    with pytest.raises(SouvenirIllisible) as info:
        souvenir_present(memoire, SESSION)
    e = info.value
    suffixe = "" if e.errno is None else " " + errno.errorcode[e.errno]
    return f"memoire {e.code.value}{suffixe}"


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o300])
def test_memoire_illisible_rend_son_code_et_son_errno(monde, capfd, mode):
    if mode == 0o300 and os.geteuid() == 0:
        pytest.skip("root lit tout")
    monde.memoire.chmod(mode)
    try:
        attendu = _message_illisible(monde.memoire)
        refus(monde.lancer(capfd), 1, attendu)
    finally:
        monde.memoire.chmod(0o700)
    assert attendu.startswith("memoire memoire")
    if mode == 0o300:
        assert attendu == "memoire memoire_panne EACCES"
    assert monde.faux.appels == []


def test_memoire_au_dela_de_la_borne_est_trop_entrees(monde, capfd):
    for i in range(MAX_ENTREES + 1):
        os.close(os.open(monde.memoire / f"x{i}", os.O_WRONLY | os.O_CREAT, 0o600))
    refus(monde.lancer(capfd), 1, "memoire trop_entrees")
    assert monde.faux.appels == []


# --- Etape 3, lot « souvenir invalide au nom valide » (registre
# sophia-souvenir-invalide, option (b), D1-D4) : present mais ecarte -> code 1. ------

JOUR_BRUXELLES = "2026-11-17"  # jour de l'horloge fixee ci-dessous
VEILLE = "2026-11-16"
LENDEMAIN = "2026-11-18"


def _horloge(monkeypatch) -> None:
    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 17, 12, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(cmd, "datetime", Horloge)


def _poser(monde, nom: str, octets: bytes, mode: int = 0o400) -> None:
    fd = os.open(monde.memoire / nom, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, octets)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def _poser_valide(rep: Path, date: str = VEILLE) -> str:
    s = a_jour(date)
    fd = os.open(rep / nom_souvenir(s), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, canonique_souvenir(s))
        os.fchmod(fd, 0o400)
    finally:
        os.close(fd)
    return nom_souvenir(s)


def _etat_memoire(rep: Path) -> dict:
    """Nom, type, mode, inode, liens et octets (fichiers reguliers seulement : un
    FIFO n'est pas ouvert) de chaque entree."""
    sortie = {}
    for nom in sorted(os.listdir(rep)):
        etat = os.lstat(rep / nom)
        octets = (rep / nom).read_bytes() if stat.S_ISREG(etat.st_mode) else None
        sortie[nom] = (etat.st_mode, etat.st_ino, etat.st_nlink, octets)
    return sortie


def _ecart(monde, cas: str) -> None:
    """Pose dans la memoire un souvenir de SESSION au nom valide que la relecture
    ecarterait au JOUR_BRUXELLES avec le code `cas`."""
    nom = f"{VEILLE}_{SESSION}.json"
    valide = canonique_souvenir(souvenir(VEILLE))
    if cas == "json":
        _poser(monde, nom, valide[:-7])
    elif cas == "schema":
        _poser(monde, nom, b"{}")
    elif cas == "coherence":
        _poser(monde, f"2026-11-15_{SESSION}.json", valide)
    elif cas == "canonique":
        _poser(monde, nom, valide + b"\n")
    elif cas == "mode":
        _poser(monde, nom, valide, 0o600)
    elif cas == "lien":
        loin = monde.tmp / "loin"
        loin.mkdir(mode=0o700)
        os.symlink(loin / _poser_valide(loin), monde.memoire / nom)
    elif cas == "lien_dur":
        os.link(monde.memoire / _poser_valide(monde.memoire), monde.tmp / "copie")
    elif cas == "fifo":
        os.mkfifo(monde.memoire / nom, 0o400)
    elif cas == "repertoire":
        (monde.memoire / nom).mkdir()
    elif cas == "doublon":
        _poser_valide(monde.memoire, VEILLE)
        _poser_valide(monde.memoire, "2026-11-15")
    elif cas == "futur_nom":
        _poser_valide(monde.memoire, LENDEMAIN)
    elif cas == "futur_affirmation":
        s = valider_souvenir(
            {
                "session": SESSION,
                "date": VEILLE,
                "resume": RESUME,
                "positions_sophia": [],
                "affirmations_utilisateur": [
                    {"texte": "il pleuvra apres-demain", "date": LENDEMAIN}
                ],
            }
        )
        _poser(monde, nom_souvenir(s), canonique_souvenir(s))
    elif cas == "taille":
        _poser(monde, nom, b" " * (souvenirs.TAILLE_MAX_SOUVENIR + 1))
    else:
        raise AssertionError(cas)


# cas -> code d'ecart attendu dans le message (texte du contrat, ecrit en clair).
ECARTS = {
    "json": "json",
    "schema": "schema",
    "coherence": "coherence",
    "canonique": "canonique",
    "mode": "mode",
    "lien": "lien",
    "lien_dur": "lien",
    "fifo": "type",
    "repertoire": "type",
    "doublon": "doublon",
    "futur_nom": "futur",
    "futur_affirmation": "futur",
    "taille": "taille",
}


def _modele_interdit(monde) -> None:
    """Le resumeur echoue s'il est appele (le refus doit preceder l'appel paye)."""

    def interdit():
        raise AssertionError("le modele ne doit pas etre appele")

    monde.faux.action = interdit


@pytest.mark.parametrize("cas", sorted(ECARTS))
def test_souvenir_present_mais_ecarte_code_un_sans_appel_ni_ecriture(
    monde, capfd, monkeypatch, cas
):
    _horloge(monkeypatch)
    _ecart(monde, cas)
    _modele_interdit(monde)
    avant = _etat_memoire(monde.memoire)
    with echeance(30):
        resultat = monde.lancer(capfd)
    refus(
        resultat,
        1,
        f"souvenir present mais ecarte {ECARTS[cas]}, rien n'est resume",
    )
    assert monde.faux.appels == []
    assert monde.verrou.appels == []
    assert monde.ecriture.appels == []
    assert _etat_memoire(monde.memoire) == avant  # rien ecrit, rien retire
    assert monde.octets() == monde.attendu  # aucune ligne de journal
    err = resultat[2]
    for interdit in (SESSION, VEILLE, LENDEMAIN, JOUR_BRUXELLES, ".json", RESUME):
        assert interdit not in err


@pytest.mark.parametrize("date", ["2001-01-01", JOUR_BRUXELLES])
def test_un_souvenir_valide_jusqu_au_jour_meme_rend_trois_inchange(
    monde, capfd, monkeypatch, date
):
    _horloge(monkeypatch)
    _poser_valide(monde.memoire, date)
    _modele_interdit(monde)
    avant = _etat_memoire(monde.memoire)
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize("cas", ["schema", "fifo", "doublon", "futur_nom", "mode"])
def test_session_oubliee_avec_souvenir_ecarte_rend_quatre(
    monde, capfd, monkeypatch, cas
):
    # Contrat (c) : la liste d'oubli est lue avant la memoire ; un souvenir ecarte
    # ne change rien a la session oubliee.
    _horloge(monkeypatch)
    _ecart(monde, cas)
    monde.oublier()
    _modele_interdit(monde)
    avant = _etat_memoire(monde.memoire)
    with echeance(30):
        refus(monde.lancer(capfd), 4, "session oubliee")
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant
    assert monde.octets() == monde.attendu


class _OsRetirant:
    """Remplace `os` dans `sophia.souvenirs` : retire `memoire/nom` au premier
    `stat` ou `open` de `nom` (selon `moment`), puis delegue tout. Disparition
    injectee entre listage et lecture, sans course temporisee."""

    def __init__(self, memoire: Path, nom: str, moment: str):
        self.memoire = memoire
        self.nom = nom
        self.moment = moment
        self.retraits = 0

    def _peut_etre_retirer(self, nom):
        if nom == self.nom and self.retraits == 0:
            self.retraits += 1
            os.unlink(self.memoire / nom)

    def stat(self, nom, *a, **k):
        if self.moment == "stat":
            self._peut_etre_retirer(nom)
        return os.stat(nom, *a, **k)

    def open(self, nom, *a, **k):
        if self.moment == "open":
            self._peut_etre_retirer(nom)
        return os.open(nom, *a, **k)

    def __getattr__(self, nom):
        return getattr(os, nom)


@pytest.mark.parametrize("moment", ["stat", "open"])
def test_souvenir_retire_avant_sa_lecture_la_sequence_continue_jusqu_a_l_ecriture(
    monde, capfd, monkeypatch, moment
):
    # D4 : retire entre listage et lecture -> absent. Le fichier est invalide : lu,
    # il rendrait le refus `ecarte schema`.
    nom = f"{VEILLE}_{SESSION}.json"
    _poser(monde, nom, b"{}")
    faux_os = _OsRetirant(monde.memoire, nom, moment)
    monkeypatch.setattr(souvenirs, "os", faux_os)
    code, out, err = monde.lancer(capfd)
    assert (code, out, err) == (0, f"ecrit {DATE}_{SESSION}.json\n", "")
    assert faux_os.retraits == 1
    assert len(monde.faux.appels) == 1
    assert len(monde.ecriture.appels) == 1
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


# --- Correctifs apres passe hostile 1 (registre sophia-souvenir-invalide) --------


class _Hors:
    """Objet quelconque : ni bool, ni CodeIllisible."""


@pytest.mark.parametrize("valeur", [None, 0, 1, "x", "schema", _Hors()], ids=repr)
def test_f2_predicat_hors_contrat_est_refus_valeur_inattendue_sans_appel(
    monde, capfd, monkeypatch, valeur
):
    # F2 : `souvenir_present` ne rend que True, False ou un CodeIllisible. Toute
    # autre valeur (meme 0/1, egales a False/True) est un echec ferme explicite :
    # code 1, avant l'appel paye, jamais « interrompu, relancer ».
    _horloge(monkeypatch)
    appels = []

    def predicat(*a, **k):
        appels.append(1)
        return valeur

    monkeypatch.setattr(cmd, "souvenir_present", predicat)
    _modele_interdit(monde)
    avant = _etat_memoire(monde.memoire)
    with echeance(30):
        resultat = monde.lancer(capfd)
    refus(resultat, 1, "memoire valeur inattendue, rien n'est resume")
    assert appels == [1]
    assert monde.faux.appels == []
    assert monde.verrou.appels == []
    assert monde.ecriture.appels == []
    assert _etat_memoire(monde.memoire) == avant
    assert monde.octets() == monde.attendu


class _OsRemplacant:
    """Remplace `os` dans `sophia.souvenirs` : aux `fois` premiers `open` de `nom`,
    renomme une copie de `loin/nom` par-dessus `memoire/nom` (meme contenu valide, autre inode), puis
    delegue tout. Substitution entre stat et open, injectee sans course."""

    def __init__(self, memoire: Path, loin: Path, nom: str, fois: int):
        self.fois = fois
        self.memoire = memoire
        self.loin = loin
        self.nom = nom
        self.remplacements = 0

    def open(self, nom, *a, **k):
        if nom == self.nom and self.remplacements < self.fois:
            self.remplacements += 1
            copie = self.loin / "copie"
            shutil.copy2(self.loin / nom, copie)
            os.rename(copie, self.memoire / nom)
        return os.open(nom, *a, **k)

    def __getattr__(self, nom):
        return getattr(os, nom)


def test_souvenir_remplace_une_fois_pendant_son_ouverture_est_relu_et_rend_trois(
    monde, capfd, monkeypatch
):
    # Contrat M-b §2.3, table des pannes : `REMPLACE` se relit une fois.
    _horloge(monkeypatch)
    nom = _poser_valide(monde.memoire)
    loin = monde.tmp / "loin"
    loin.mkdir(mode=0o700)
    _poser_valide(loin)
    faux_os = _OsRemplacant(monde.memoire, loin, nom, fois=1)
    monkeypatch.setattr(souvenirs, "os", faux_os)
    _modele_interdit(monde)
    with echeance(30):
        refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert faux_os.remplacements == 1
    assert monde.faux.appels == []


def test_souvenir_remplace_deux_fois_pendant_son_ouverture_est_ecarte_puis_trois(
    monde, capfd, monkeypatch
):
    # H1 : `remplace` est transitoire. Remplace encore a la seconde lecture, le premier
    # passage refuse (code 1, sans appel ni ecriture) ; la relance, sans substitution,
    # voit le souvenir valide -> 3.
    _horloge(monkeypatch)
    nom = _poser_valide(monde.memoire)
    loin = monde.tmp / "loin"
    loin.mkdir(mode=0o700)
    assert _poser_valide(loin) == nom
    faux_os = _OsRemplacant(monde.memoire, loin, nom, fois=2)
    monkeypatch.setattr(souvenirs, "os", faux_os)
    _modele_interdit(monde)
    with echeance(30):
        resultat = monde.lancer(capfd)
    refus(resultat, 1, "souvenir present mais ecarte remplace, rien n'est resume")
    assert faux_os.remplacements == 2
    assert monde.faux.appels == []
    assert monde.verrou.appels == []
    assert monde.ecriture.appels == []
    assert monde.octets() == monde.attendu
    avant = _etat_memoire(monde.memoire)
    assert list(avant) == [nom]
    with echeance(30):
        refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert faux_os.remplacements == 2
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant


# --- Etape 4 : config dir -------------------------------------------------------


def _config_lien(monde):
    vrai = monde.tmp / "config-vrai"
    monde.config.rename(vrai)
    monde.config.symlink_to(vrai)


def _config_fichier(monde):
    vrai = monde.tmp / "config-vrai"
    monde.config.rename(vrai)
    monde.config.write_bytes(b"")


def _claude_md(genre):
    def poser(monde):
        cible = monde.config / "CLAUDE.md"
        if genre == "fichier":
            cible.write_text("instructions")
        elif genre == "repertoire":
            cible.mkdir()
        elif genre == "lien":
            cible.symlink_to(monde.tmp / "nulle-part")
        elif genre == "lien-vers-fichier":
            (monde.tmp / "vrai.md").write_text("x")
            cible.symlink_to(monde.tmp / "vrai.md")

    return poser


CONFIGS = {
    "absente": lambda m: m.config.rename(m.tmp / "ailleurs"),
    "lien": _config_lien,
    "fichier": _config_fichier,
    "g+w": lambda m: m.config.chmod(0o720),
    "o+w": lambda m: m.config.chmod(0o702),
    "claude.md fichier": _claude_md("fichier"),
    "claude.md repertoire": _claude_md("repertoire"),
    "claude.md lien pendant": _claude_md("lien"),
    "claude.md lien": _claude_md("lien-vers-fichier"),
}


@pytest.mark.parametrize("cas", list(CONFIGS))
def test_config_refusee_code_un_sans_errno_ni_appel(monde, capfd, cas):
    CONFIGS[cas](monde)
    refus(monde.lancer(capfd), 1, "config")
    assert monde.faux.appels == []
    assert monde.souvenirs() == []


def test_config_d_un_autre_proprietaire_est_refusee(monde, capfd, monkeypatch):
    # chown exige root : l'euid vu par la commande est decale (dette, voir registre).
    class Os:
        def __getattr__(self, nom):
            return getattr(os, nom)

        @staticmethod
        def geteuid():
            return os.geteuid() + 1

    monkeypatch.setattr(cmd, "os", Os())
    refus(monde.lancer(capfd), 1, "config")
    assert monde.faux.appels == []


def test_config_avec_nul_est_refusee_sans_exception(monde, capfd):
    refus(
        monde.lancer(capfd, monde.argv(config=str(monde.config) + "\0x")), 1, "config"
    )
    assert monde.faux.appels == []


def test_config_inaccessible_est_refusee_sans_errno(monde, capfd):
    if os.geteuid() == 0:
        pytest.skip("root traverse tout")
    parent = monde.tmp / "ferme"
    parent.mkdir()
    monde.config.rename(parent / "config")
    parent.chmod(0)
    try:
        arguments = monde.argv(config=str(parent / "config"))
        refus(monde.lancer(capfd, arguments), 1, "config")
    finally:
        parent.chmod(0o700)


# --- Etape 5 : transcription ----------------------------------------------------


def _projects_lien(monde):
    vrai = monde.tmp / "projects-vrai"
    (monde.config / "projects").rename(vrai)
    (monde.config / "projects").symlink_to(vrai)


def _projet_lien(monde):
    vrai = monde.tmp / "projet-vrai"
    monde.projet.rename(vrai)
    monde.projet.symlink_to(vrai)


def _projects_fichier(monde):
    (monde.config / "projects").rename(monde.tmp / "ailleurs")
    (monde.config / "projects").write_bytes(b"")


def _projects_ferme(monde):
    (monde.config / "projects").chmod(0)


TRANSCRIPTIONS = {
    "projects absent": (
        lambda m: (m.config / "projects").rename(m.tmp / "ailleurs"),
        "transcription absente",
    ),
    "projet absent": (
        lambda m: m.projet.rename(m.tmp / "ailleurs"),
        "transcription absente",
    ),
    "fichier absent": (
        lambda m: (m.projet / f"{SESSION}.jsonl").unlink(),
        "transcription absente",
    ),
    "projects lien": (_projects_lien, "transcription panne ENOTDIR"),
    "projet lien": (_projet_lien, "transcription panne ENOTDIR"),
    "projects fichier": (_projects_fichier, "transcription panne ENOTDIR"),
    "projects ferme": (_projects_ferme, "transcription panne EACCES"),
}


@pytest.mark.parametrize("cas", list(TRANSCRIPTIONS))
def test_transcription_introuvable_ou_en_panne_code_un(monde, capfd, cas):
    poser, message = TRANSCRIPTIONS[cas]
    if cas == "projects ferme" and os.geteuid() == 0:
        pytest.skip("root traverse tout")
    poser(monde)
    try:
        refus(monde.lancer(capfd), 1, message)
    finally:
        if (monde.config / "projects").is_dir():
            (monde.config / "projects").chmod(0o700)
    assert monde.faux.appels == []


def test_une_transcription_sous_un_autre_encodage_n_est_pas_lue(monde, capfd):
    autre = monde.config / "projects" / "-srv-sophia-autre"
    autre.mkdir()
    (monde.projet / f"{SESSION}.jsonl").rename(autre / f"{SESSION}.jsonl")
    refus(monde.lancer(capfd), 1, "transcription absente")
    assert monde.faux.appels == []


def _illisible(projet: Path) -> str:
    fd = os.open(projet, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(TranscriptionIllisible) as info:
            lire_transcription(fd, SESSION)
    finally:
        os.close(fd)
    return f"transcription {info.value.code.value}"


def _transcription_lien(monde):
    fichier = monde.projet / f"{SESSION}.jsonl"
    fichier.rename(monde.tmp / "vraie.jsonl")
    fichier.symlink_to(monde.tmp / "vraie.jsonl")


ILLISIBLES = {
    "mode 0644": lambda m: (m.projet / f"{SESSION}.jsonl").chmod(0o644),
    "lien": _transcription_lien,
    "json": lambda m: ecrire_transcription(m.projet, SECRET.encode() + b" {\n"),
}


@pytest.mark.parametrize("cas", list(ILLISIBLES))
def test_transcription_illisible_rend_son_code_sans_contenu(monde, capfd, cas):
    ILLISIBLES[cas](monde)
    attendu = _illisible(monde.projet)
    refus(monde.lancer(capfd), 1, attendu)
    assert monde.faux.appels == []


# --- Lacunes (registre sophia-memoire-auto, contrat M-a, A6) --------------------


def _a_lacunes(monde, coupee: bool = False) -> int:
    """Pose une transcription a lacunes ; rend leur nombre, compte a la main : un
    message sans origine prouvee et, si `coupee`, la derniere ligne."""
    inconnue = user_str(SECRET) | {"parentUuid": base()[2]["uuid"]}
    inconnue["uuid"] = inconnue["uuid"].replace("0", "a")
    donnees = octets([*base(), inconnue])
    if coupee:
        donnees += b'{"type":"user","x":"' + SECRET.encode()
    ecrire_transcription(monde.projet, donnees)
    return 1 + coupee


@pytest.mark.parametrize("coupee", [False, True], ids=["une", "deux"])
def test_lacunes_annoncees_sur_stderr_sans_contenu_et_le_resume_continue(
    monde, capfd, coupee
):
    n = _a_lacunes(monde, coupee)
    assert monde.lancer(capfd) == (
        0,
        f"ecrit {nom_souvenir(souvenir())}\n",
        f"{PREFIXE}transcription lacunes {n}\n",
    )
    ((transcription, _),) = monde.faux.appels
    assert transcription.lacunes == n
    assert [t.texte for t in transcription.tours] == ["Bonjour", "Salut"]
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


def test_lacunes_annoncees_avant_le_modele_et_gardees_si_le_resume_est_refuse(
    monde, capfd
):
    n = _a_lacunes(monde)
    pendant = []
    monde.faux.action = lambda: pendant.append(capfd.readouterr().err)
    monde.faux.refus = ResumeRefuse(CodeResume.ECHEANCE)
    refus(monde.lancer(capfd), 1, "resume echeance")
    assert pendant == [f"{PREFIXE}transcription lacunes {n}\n"]


def test_lacunes_stderr_rompu_n_empeche_pas_le_resume(monde, capfd, monkeypatch):
    _a_lacunes(monde)

    class Rompu:
        def write(self, texte):
            raise OSError(errno.EPIPE, "tube rompu")

        def flush(self):
            raise OSError(errno.EPIPE, "tube rompu")

    with monkeypatch.context() as m:
        m.setattr(sys, "stderr", Rompu())
        code, out, _ = monde.lancer(capfd)
    assert (code, out) == (0, f"ecrit {nom_souvenir(souvenir())}\n")


def test_transcription_reduite_a_une_ligne_coupee_reste_refusee(monde, capfd):
    ecrire_transcription(monde.projet, b'{"type":"user","x":"' + SECRET.encode())
    refus(monde.lancer(capfd), 1, "transcription en_cours")
    assert monde.faux.appels == []


# --- Etape 6 : le resumeur ------------------------------------------------------


@pytest.mark.parametrize(
    ("erreur", "message"),
    [
        (ResumeRefuse(CodeResume.REPERTOIRE), "resume repertoire"),
        (ResumeRefuse(CodeResume.ECHEANCE), "resume echeance"),
        (
            ResumeRefuse(CodeResume.ENVELOPPE, CodeEnveloppe.JSON),
            "resume enveloppe json",
        ),
        (
            ResumeRefuse(CodeResume.SOUVENIR, None, "/positions_sophia/0" + SECRET),
            "resume souvenir",
        ),
    ],
)
def test_resume_refuse_code_un_sans_chemin_ni_verrou(monde, capfd, erreur, message):
    monde.faux.refus = erreur
    refus(monde.lancer(capfd), 1, message)
    assert monde.verrou.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


def test_le_detail_jeton_suit_le_code(monde, capfd):
    from sophia.jeton import CodeJeton

    monde.faux.refus = ResumeRefuse(CodeResume.JETON, CodeJeton.MODE)
    refus(monde.lancer(capfd), 1, "resume jeton mode")


def test_aucun_verrou_n_est_tenu_pendant_l_appel_au_modele(monde, capfd):
    assert monde.lancer(capfd)[0] == 0
    assert monde.faux.memoire_libre == [True]
    assert monde.faux.journal_libre == [True]


# --- La course centrale : oubli pendant l'appel au modele ------------------------

OUBLIER = """
import sys
from sophia import journal, oubli
oubli.ecrire = lambda r, e: journal.ecrire(
    r, e, lire_attributs=lambda fd: journal.FS_APPEND_FL
)
sys.exit(oubli.main(["--memoire", sys.argv[1], "--journal", sys.argv[2], "--", sys.argv[3]]))
"""


def _oublier_processus(monde, **kw):
    # Un vrai `sophia-oublier`, dans un processus a part ; seul l'attribut
    # append-only, que root seul pose, est injecte (comme tests/test_oubli.py).
    return [
        sys.executable,
        "-c",
        OUBLIER,
        str(monde.memoire),
        str(monde.journal),
        SESSION,
    ]


def test_course_un_oubli_concurrent_pendant_le_resume_rend_quatre_sans_souvenir(
    monde, capfd
):
    fini = {}

    def oublier_pendant_le_resume():
        fini["p"] = subprocess.run(
            _oublier_processus(monde),
            cwd=monde.tmp,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        monde.figer()

    monde.faux.action = oublier_pendant_le_resume
    resultat = monde.lancer(capfd)
    # Le processus d'oubli a obtenu le verrou de la memoire pendant le resume (sinon
    # il aurait attendu puis rendu 1 « memoire occupee ») et journalise l'oubli.
    p = fini["p"]
    assert (p.returncode, p.stdout) == (3, ""), p.stderr
    refus(resultat, 4, "session oubliee, resume perdu")
    assert monde.souvenirs() == []
    assert monde.ecriture.appels == []
    assert monde.octets() == monde.attendu  # seule la ligne de l'oubli s'est ajoutee


def test_course_un_oubli_journalise_pendant_le_resume_rend_quatre(monde, capfd):
    monde.faux.action = monde.oublier
    refus(monde.lancer(capfd), 4, "session oubliee, resume perdu")
    assert monde.souvenirs() == []
    assert monde.ecriture.appels == []
    assert monde.octets() == monde.attendu


def test_course_un_oubli_lance_sous_le_verrou_attend_et_retire_le_souvenir(
    monde, capfd
):
    # L'oubli demarre pendant la relecture sous verrou : il ne peut journaliser
    # qu'apres la liberation, donc apres l'ecriture ; il retire alors la copie.
    processus = {}

    def lancer_oubli():
        processus["p"] = subprocess.Popen(
            _oublier_processus(monde),
            cwd=monde.tmp,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    monde.relire.avant = lancer_oubli
    try:
        code, out, err = monde.lancer(capfd, fd=False)
    finally:
        if "p" in processus:
            sortie, erreur = processus["p"].communicate(timeout=60)
    assert (code, out, err) == (0, f"ecrit {DATE}_{SESSION}.json\n", "")
    assert processus["p"].returncode == 0, erreur
    assert f"{DATE}_{SESSION}.json" in sortie
    assert monde.souvenirs() == []


# --- Etape 7 : verrou de la memoire ----------------------------------------------


def test_memoire_occupee_au_dela_de_l_attente_code_un_resume_perdu(
    monde, capfd, monkeypatch
):
    tenu = []

    def tenir():
        fd = os.open(monde.memoire, os.O_RDONLY | os.O_DIRECTORY)
        fcntl.flock(fd, fcntl.LOCK_EX)
        tenu.append(fd)

    monde.verrou.cible = functools.partial(souvenirs.verrouiller_memoire, attente=0.3)
    monde.faux.action = tenir
    try:
        # le banc tient lui-meme le verrou : le controle de liberation se fait apres
        resultat = monde.lancer(capfd, fd=False, verrou=False)
    finally:
        for fd in tenu:
            os.close(fd)
    assert libre(monde.memoire) is True
    refus(resultat, 1, "memoire occupee, resume perdu, relancer")
    assert len(monde.faux.appels) == 1
    assert monde.relire.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize(
    ("erreur", "message"),
    [
        (VerrouRefuse(CodeVerrou.OCCUPEE), "memoire occupee, resume perdu, relancer"),
        (
            VerrouRefuse(CodeVerrou.MEMOIRE_ABSENTE),
            "memoire memoire_absente, resume perdu",
        ),
        (VerrouRefuse(CodeVerrou.MEMOIRE), "memoire memoire, resume perdu"),
        (
            VerrouRefuse(CodeVerrou.MEMOIRE_PANNE, errno.EACCES),
            "memoire memoire_panne EACCES, resume perdu",
        ),
        (
            VerrouRefuse(CodeVerrou.MEMOIRE_PANNE, 99999),
            "memoire memoire_panne ?, resume perdu",
        ),
        (
            VerrouRefuse(CodeVerrou.MEMOIRE_RETIREE),
            "memoire memoire_retiree, resume perdu",
        ),
    ],
)
def test_verrou_refuse_rend_son_message_et_ne_relit_rien(monde, capfd, erreur, message):
    def refuser(*a, **k):
        raise erreur

    monde.verrou.cible = refuser
    refus(monde.lancer(capfd), 1, message)
    ((args, _),) = monde.verrou.appels
    assert args == (monde.memoire,)
    assert monde.relire.appels == []
    assert monde.ecriture.appels == []


def test_memoire_retiree_pendant_le_resume_est_refusee_au_verrou(monde, capfd):
    monde.faux.action = monde.memoire.rmdir
    refus(monde.lancer(capfd), 1, "memoire memoire_absente, resume perdu")
    assert monde.ecriture.appels == []


def test_memoire_ouverte_aux_tiers_pendant_le_resume_est_refusee(monde, capfd):
    monde.faux.action = lambda: monde.memoire.chmod(0o750)
    try:
        refus(monde.lancer(capfd), 1, "memoire memoire, resume perdu")
    finally:
        monde.memoire.chmod(0o700)
    assert monde.souvenirs() == []


# --- Etape 8 : sous verrou -------------------------------------------------------


def test_le_verrou_est_tenu_autour_de_la_relecture_et_de_l_ecriture(
    monde, capfd, monkeypatch
):
    zones = []

    def zone(nom):
        zones.append(libre(monde.memoire))
        return ZoneInfo(nom)

    annonces = []

    def annoncer(texte):
        annonces.append(libre(monde.memoire))
        os.write(1, f"{texte}\n".encode())

    monkeypatch.setattr(cmd, "ZoneInfo", zone)
    monkeypatch.setattr(cmd, "_annoncer", annoncer)
    assert monde.lancer(capfd)[0] == 0
    assert monde.oubliees.verrou_libre == [True]
    assert monde.verrou.verrou_libre == [True]
    assert monde.faux.memoire_libre == [True]
    assert monde.relire.verrou_libre == [False]
    # Lot souvenir-invalide : le jour se calcule a l'etape 3 (verrou libre, avant
    # le predicat) puis de nouveau sous le verrou (etape 8, l'appel peut passer
    # minuit). L'ancien banc exigeait le seul calcul sous verrou.
    assert zones == [True, False]
    assert monde.ecriture.verrou_libre == [False]
    assert annonces == [True]  # libere avant stdout


def test_la_relecture_part_du_repere_du_premier_passage_et_borne_la_fenetre(
    monde, capfd
):
    taille = monde.fichier_journal.stat().st_size
    assert monde.lancer(capfd)[0] == 0
    ((args, kwargs),) = monde.relire.appels
    assert args[0] == monde.journal
    repere = args[1] if len(args) > 1 else kwargs["repere"]
    assert repere.taille == taille
    assert repere.ino == monde.fichier_journal.stat().st_ino
    assert kwargs["maximum"] == cmd.FENETRE_OUBLI_MAX


def test_fenetre_oubli_max_est_de_quatre_mio():
    assert cmd.FENETRE_OUBLI_MAX == 4 * 1024 * 1024  # P3


def _remplir_fenetre(monde, lignes: int) -> None:
    modele = _lignes(monde.journal)[0]
    _ajouter(monde.journal, [modele] * lignes)


def _lignes_dans_la_fenetre(monde) -> int:
    modele = _lignes(monde.journal)[0]
    longueur = len(_rechainer([modele])[0]) + 1
    return cmd.FENETRE_OUBLI_MAX // longueur


def test_une_fenetre_a_la_borne_passe(monde, capfd):
    n = _lignes_dans_la_fenetre(monde)
    taille = monde.fichier_journal.stat().st_size

    def remplir():
        _remplir_fenetre(monde, n)
        assert monde.fichier_journal.stat().st_size - taille <= cmd.FENETRE_OUBLI_MAX

    monde.faux.action = remplir
    assert monde.lancer(capfd)[0] == 0


def test_une_fenetre_au_dela_de_la_borne_est_indisponible(monde, capfd):
    n = _lignes_dans_la_fenetre(monde) + 1
    taille = monde.fichier_journal.stat().st_size

    def remplir():
        _remplir_fenetre(monde, n)
        assert monde.fichier_journal.stat().st_size - taille > cmd.FENETRE_OUBLI_MAX
        monde.figer()

    monde.faux.action = remplir
    refus(monde.lancer(capfd), 1, "journal indisponible, resume perdu")
    assert monde.souvenirs() == []
    assert monde.ecriture.appels == []


def test_un_oubli_au_bout_d_une_fenetre_pleine_est_vu(monde, capfd):
    n = _lignes_dans_la_fenetre(monde) - 2

    def remplir():
        _remplir_fenetre(monde, n)
        monde.oublier()

    monde.faux.action = remplir
    refus(monde.lancer(capfd), 4, "session oubliee, resume perdu")
    assert monde.souvenirs() == []


def _rotation(monde, journal_prive, reporter: bool):
    def tourner():
        monde.fichier_journal.rename(monde.journal / "journal.1.jsonl")
        journal_prive(monde.journal)
        if reporter:
            monde.oublier()
        else:
            monde.ecrire(_entree(9))

    return tourner


@pytest.mark.parametrize("reporter", [False, True], ids=["sans-report", "report"])
def test_journal_tourne_pendant_le_resume_est_altere(
    monde, capfd, journal_prive, reporter
):
    # Banc (d) du cadrage §2 : la fenetre exige le meme inode ; une rotation, meme
    # avec l'oubli reporte dans le nouveau fichier, ne laisse jamais ecrire.
    monde.faux.action = _rotation(monde, journal_prive, reporter)
    refus(monde.lancer(capfd), 1, "journal altere, resume perdu")
    assert monde.souvenirs() == []
    assert monde.ecriture.appels == []
    assert monde.octets() == monde.attendu


def test_journal_raccourci_pendant_le_resume_est_altere(monde, capfd):
    def raccourcir():
        lignes = _lignes(monde.journal)
        monde.fichier_journal.write_bytes(lignes[0] + b"\n")
        monde.figer()

    monde.faux.action = raccourcir
    refus(monde.lancer(capfd), 1, "journal altere, resume perdu")
    assert monde.souvenirs() == []


def test_ligne_non_conforme_dans_la_fenetre_est_alteree(monde, capfd):
    def alterer():
        monde.oublier(AUTRE)
        with open(monde.fichier_journal, "ab") as f:
            f.write(b'{"oubli":"' + SESSION.encode() + b'"}\n')
        monde.figer()

    monde.faux.action = alterer
    refus(monde.lancer(capfd), 1, "journal altere, resume perdu")
    assert monde.souvenirs() == []


def test_journal_retire_pendant_le_resume_est_indisponible(monde, capfd):
    monde.faux.action = monde.fichier_journal.unlink
    refus(monde.lancer(capfd), 1, "journal indisponible, resume perdu")
    assert monde.souvenirs() == []


@pytest.mark.parametrize("geste", ["renommee", "remplacee", "retiree"])
def test_memoire_retiree_sous_verrou_est_refusee_rien_ecrit(monde, capfd, geste):
    ailleurs = monde.tmp / "memoire-ailleurs"

    def retirer():
        if geste == "retiree":
            monde.memoire.rmdir()
            return
        monde.memoire.rename(ailleurs)
        if geste == "remplacee":
            monde.memoire.mkdir(mode=0o700)

    monde.relire.avant = retirer
    refus(monde.lancer(capfd), 1, "memoire memoire_retiree, resume perdu")
    assert monde.ecriture.appels == []
    for rep in (monde.memoire, ailleurs):
        if rep.exists():
            assert os.listdir(rep) == []


def _zone_cassee(monkeypatch, erreur, appel: int) -> list[str]:
    """`ZoneInfo` leve `erreur` a partir de son `appel`-ieme appel (1 : le jour de
    l'etape 3 ; 2 : le jour sous verrou, etape 8) ; rend la liste des appels."""
    appels = []

    def zone(nom):
        appels.append(nom)
        if len(appels) >= appel:
            raise erreur
        return ZoneInfo(nom)

    monkeypatch.setattr(cmd, "ZoneInfo", zone)
    return appels


ERREURS_FUSEAU = [ZoneInfoNotFoundError("Europe/Brussels"), ValueError("fuseau")]


@pytest.mark.parametrize("erreur", ERREURS_FUSEAU)
def test_fuseau_introuvable_sous_verrou_est_refuse_resume_perdu_rien_ecrit(
    monde, capfd, monkeypatch, erreur
):
    # Lot souvenir-invalide : le jour est aussi calcule a l'etape 3 ; casser le
    # fuseau partout rendrait desormais le refus de l'etape 3. Ce banc garde le
    # refus de l'etape 8 en ne cassant que le second appel.
    _zone_cassee(monkeypatch, erreur, 2)
    refus(monde.lancer(capfd), 1, "fuseau, resume perdu")
    assert len(monde.faux.appels) == 1  # le resume etait paye
    assert monde.ecriture.appels == []
    assert monde.souvenirs() == []


@pytest.mark.parametrize("erreur", ERREURS_FUSEAU)
def test_fuseau_introuvable_a_l_etape_3_est_refuse_sans_appel_au_modele(
    monde, capfd, monkeypatch, erreur
):
    appels = _zone_cassee(monkeypatch, erreur, 1)
    refus(monde.lancer(capfd), 1, "fuseau")
    assert appels == ["Europe/Brussels"]
    assert monde.faux.appels == []
    assert monde.verrou.appels == []
    assert monde.ecriture.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize(
    ("erreur", "nom"),
    [
        (
            PermissionError(errno.EACCES, "tzdata", "/usr/share/zoneinfo/Europe"),
            "EACCES",
        ),
        (OSError(errno.EIO, "panne", "/usr/share/zoneinfo/Europe"), "EIO"),
        (IsADirectoryError(errno.EISDIR, "repertoire"), "EISDIR"),
        (OSError(f"sans errno {SECRET}"), "?"),
    ],
    ids=["eacces", "eio", "eisdir", "sans-errno"],
)
@pytest.mark.parametrize(
    ("appel", "suite"), [(1, ""), (2, ", resume perdu")], ids=["etape3", "etape8"]
)
def test_fuseau_illisible_est_refuse_rien_ecrit(
    monde, capfd, monkeypatch, erreur, nom, appel, suite
):
    # tzdata illisible (R1, C3) : refus nomme, pas `interrompu`. Lot
    # souvenir-invalide : au premier calcul (etape 3) sans `, resume perdu` et sans
    # appel au modele ; au second (sous verrou) le resume etait paye.
    _zone_cassee(monkeypatch, erreur, appel)
    # `lancer` exige aussi le verrou de la memoire libre et aucun fd laisse ouvert.
    refus(monde.lancer(capfd), 1, f"fuseau {nom}{suite}")
    assert len(monde.faux.appels) == appel - 1
    assert len(monde.verrou.appels) == appel - 1
    assert monde.ecriture.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize(
    ("erreur", "nom"),
    [
        (PermissionError(errno.EACCES, "liste", "/chemin/secret"), "EACCES"),
        (OSError(errno.ENOSPC, "plein", "/chemin/secret"), "ENOSPC"),
        (OSError(f"sans errno {SECRET} /chemin/secret"), "?"),
    ],
    ids=["eacces", "enospc", "sans-errno"],
)
def test_oserror_traversant_ecrire_souvenir_est_ecriture_panne_resume_perdu(
    monde, capfd, erreur, nom
):
    monde.ecriture.cible = _lever(erreur)
    refus(monde.lancer(capfd), 1, f"ecriture panne {nom}, resume perdu")
    assert len(monde.ecriture.appels) == 1
    assert monde.ecriture.verrou_libre == [False]  # appelee sous le verrou
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize("refus_vise", ["oubliee", "deja"])
def test_les_refus_3_et_4_disent_resume_perdu_seulement_apres_l_appel_paye(
    monde, capfd, refus_vise
):
    # Meme session, deux moments : avant l'appel au modele (etapes 2/3), le message
    # nu ; apres (etape 8), le meme suivi de `resume perdu` ; code inchange.
    code, message = {
        "oubliee": (4, "session oubliee"),
        "deja": (3, "souvenir deja a jour"),
    }[refus_vise]

    def provoquer():
        if refus_vise == "oubliee":
            monde.oublier()
        else:
            souvenirs.ecrire_souvenir(monde.memoire, a_jour("2003-01-31"))

    monde.faux.action = provoquer
    refus(monde.lancer(capfd), code, message + ", resume perdu")
    assert len(monde.faux.appels) == 1
    monde.figer()
    monde.faux.action = None
    refus(monde.lancer(capfd), code, message)
    assert len(monde.faux.appels) == 1  # second lancement : modele jamais appele
    assert monde.octets() == monde.attendu


def test_un_resume_concurrent_ecrit_avant_rend_trois(monde, capfd):
    # Deux resumes de la meme session : le second paie et rend 3 (residu declare).
    concurrent = a_jour("2003-01-31")

    def autre_resume():
        souvenirs.ecrire_souvenir(monde.memoire, concurrent)

    monde.faux.action = autre_resume
    refus(monde.lancer(capfd), 3, "souvenir deja a jour, resume perdu")
    nom = f"2003-01-31_{SESSION}.json"
    assert monde.souvenirs() == [nom]
    assert (monde.memoire / nom).read_bytes() == canonique_souvenir(concurrent)


@pytest.mark.parametrize(
    ("erreur", "code", "message"),
    [
        (EcritureRefusee(CodeEcriture.FUTUR), 1, "ecriture futur, resume perdu"),
        (
            EcritureRefusee(CodeEcriture.MEMOIRE_ABSENTE),
            1,
            "ecriture memoire_absente, resume perdu",
        ),
        (EcritureRefusee(CodeEcriture.MEMOIRE), 1, "ecriture memoire, resume perdu"),
        (
            EcritureRefusee(CodeEcriture.MEMOIRE_PANNE, errno.EIO),
            1,
            "ecriture memoire_panne EIO, resume perdu",
        ),
        (
            EcritureRefusee(CodeEcriture.TROP_ENTREES),
            1,
            "ecriture trop_entrees, resume perdu",
        ),
        (
            EcritureRefusee(CodeEcriture.ECRITURE, errno.ENOSPC),
            1,
            "ecriture ecriture ENOSPC, resume perdu",
        ),
        (
            EcritureRefusee(CodeEcriture.ECRITURE, 99999),
            1,
            "ecriture ecriture ?, resume perdu",
        ),
        (EcritureRefusee(CodeEcriture.ECRITURE), 1, "ecriture ecriture, resume perdu"),
        (
            EcritureRefusee(CodeEcriture.MEMOIRE_RETIREE),
            1,
            "ecriture memoire_retiree, memoire changee pendant l'ecriture, resume a verifier",
        ),
        (
            EcritureRefusee(CodeEcriture.CONTROLE_PANNE, errno.EIO),
            1,
            "ecriture controle_panne EIO, memoire incertaine apres publication, resume a verifier",
        ),
    ],
)
def test_ecriture_refusee_rend_son_message(monde, capfd, erreur, code, message):
    def refuser(*a, **k):
        assert libre(monde.memoire) is False
        raise erreur

    monde.ecriture.cible = refuser
    refus(monde.lancer(capfd), code, message)
    assert monde.octets() == monde.attendu


# --- Ordre des refus : le premier l'emporte --------------------------------------


def _casser(monde, monkeypatch, etape):
    if etape == "verrou":

        def refuser(*a, **k):
            raise VerrouRefuse(CodeVerrou.OCCUPEE)

        monde.verrou.cible = refuser
    elif etape == "resume":
        monde.faux.refus = ResumeRefuse(CodeResume.REPERTOIRE)
    elif etape == "transcription":
        (monde.projet / f"{SESSION}.jsonl").unlink()
    elif etape == "config":
        monde.config.chmod(0o722)
    elif etape == "deja":
        souvenirs.ecrire_souvenir(monde.memoire, a_jour("2001-01-01"))
    elif etape == "oubliee":
        monde.oublier()
    elif etape == "journal":
        monde.fichier_journal.unlink()
    elif etape == "fuseau":
        _zone_cassee(monkeypatch, ZoneInfoNotFoundError("Europe/Brussels"), 1)


ETAPES = [
    ("arguments", 2, "arguments invalides"),
    ("journal", 1, "journal indisponible"),
    ("oubliee", 4, "session oubliee"),
    # Lot souvenir-invalide : le jour precede le predicat (il en est l'argument) et
    # suit la liste d'oubli (4 garde la priorite, DOMAINE).
    ("fuseau", 1, "fuseau"),
    ("config", 1, "config"),
    ("transcription", 1, "transcription absente"),
    # Contrat M-b §2.3 point 3 : « deja a jour » compare le dernier tour, donc apres
    # la lecture de la transcription, et toujours avant le modele.
    ("deja", 3, "souvenir deja a jour"),
    ("resume", 1, "resume repertoire"),
    ("verrou", 1, "memoire occupee, resume perdu, relancer"),
]


@pytest.mark.parametrize("rang", range(len(ETAPES)), ids=[e[0] for e in ETAPES])
def test_un_refus_anterieur_l_emporte_sur_tous_les_posterieurs(
    monde, capfd, monkeypatch, rang
):
    # Toutes les etapes de `rang` a la fin sont cassees, des plus tardives aux plus
    # tot (l'oubli s'ecrit avant que le journal ne disparaisse).
    for nom, _, _ in reversed(ETAPES[rang:]):
        if nom != "arguments":
            _casser(monde, monkeypatch, nom)
    arguments = monde.argv(SESSION.upper()) if rang == 0 else monde.argv()
    _, code, message = ETAPES[rang]
    refus(monde.lancer(capfd, arguments), code, message)
    assert monde.ecriture.appels == []
    if rang < len(ETAPES) - 2:
        assert monde.faux.appels == []
    if monde.fichier_journal.exists():
        assert monde.octets() == monde.attendu


ETAPES_8 = [
    ("oubli", 4, "session oubliee, resume perdu"),
    ("retiree", 1, "memoire memoire_retiree, resume perdu"),
    ("fuseau", 1, "fuseau, resume perdu"),
    ("futur", 1, "ecriture futur, resume perdu"),
]


@pytest.mark.parametrize("rang", range(len(ETAPES_8)), ids=[e[0] for e in ETAPES_8])
def test_sous_verrou_l_ordre_est_oubli_memoire_fuseau_ecriture(
    monde, capfd, monkeypatch, rang
):
    casse = {e[0] for e in ETAPES_8[rang:]}
    ailleurs = monde.tmp / "memoire-ailleurs"

    def avant_relecture():
        if "oubli" in casse:
            monde.oublier()
        if "retiree" in casse:
            monde.memoire.rename(ailleurs)
            monde.memoire.mkdir(mode=0o700)

    monde.relire.avant = avant_relecture
    if "fuseau" in casse:
        # Lot souvenir-invalide : le second calcul seulement (etape 8) ; le premier,
        # a l'etape 3, refuserait avant l'appel au modele.
        _zone_cassee(monkeypatch, ZoneInfoNotFoundError("Europe/Brussels"), 2)
    if "futur" in casse:
        monde.faux.date = "2999-01-01"
    _, code, message = ETAPES_8[rang]
    refus(monde.lancer(capfd), code, message)
    # FUTUR est le refus d'`ecrire_souvenir` lui-meme : seul ce rang l'appelle.
    assert len(monde.ecriture.appels) == (1 if ETAPES_8[rang][0] == "futur" else 0)
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


# --- Etape 9 : sortie standard ---------------------------------------------------


def test_sortie_standard_indisponible_apres_ecriture_code_un(monde, capfd, monkeypatch):
    def annoncer(texte):
        raise OSError(errno.EPIPE, f"tube rompu {monde.tmp}")

    monkeypatch.setattr(cmd, "_annoncer", annoncer)
    refus(
        monde.lancer(capfd),
        1,
        "souvenir ecrit, nom non liste : sortie standard indisponible",
    )
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


PEUT_ETRE_LISTE = "souvenir ecrit, nom peut-etre liste : sortie standard interrompue"


def _ecrire_puis_interrompre(monkeypatch, erreur):
    """Le nom est ecrit en entier sur le descripteur 1, puis l'interruption tombe."""
    reel = os.write

    def ecrire(fd, donnees):
        n = reel(fd, donnees)
        if fd == 1:
            assert n == len(donnees)
            raise erreur
        return n

    monkeypatch.setattr(os, "write", ecrire)


@pytest.mark.parametrize(
    "erreur", [KeyboardInterrupt(), SystemExit(0)], ids=["sigint", "systemexit"]
)
def test_j_interruption_apres_ecriture_complete_du_nom_dit_peut_etre_liste(
    monde, capfd, monkeypatch, erreur
):
    _ecrire_puis_interrompre(monkeypatch, erreur)
    code, out, err = monde.lancer(capfd)
    monkeypatch.undo()
    assert (code, err) == (1, PREFIXE + PEUT_ETRE_LISTE + "\n")
    assert out == f"ecrit {nom_souvenir(souvenir())}\n"
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


def test_sortie_standard_interrompue_apres_ecriture_code_un(monde, capfd, monkeypatch):
    def annoncer(texte):
        raise KeyboardInterrupt

    monkeypatch.setattr(cmd, "_annoncer", annoncer)
    refus(
        monde.lancer(capfd),
        1,
        PEUT_ETRE_LISTE,
    )
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


# --- Cadre unique : toute autre exception ---------------------------------------


def _lever(erreur):
    def lever(*a, **k):
        raise erreur

    return lever


@pytest.mark.parametrize(
    "erreur",
    [
        KeyboardInterrupt(),
        RuntimeError(f"imprevu {SECRET} /chemin/secret"),
        MemoryError(),
        SystemExit(0),
        OSError(errno.EIO, "panne", "/chemin/secret"),
    ],
    ids=["sigint", "runtime", "memoire", "systemexit", "oserror"],
)
@pytest.mark.parametrize(
    "ou", ["sessions_sous_memoire", "resumer", "verrou", "relire", "ecriture"]
)
def test_toute_exception_imprevue_est_interrompu_verrou_libere(
    monde, capfd, erreur, ou
):
    cible = {
        "sessions_sous_memoire": monde.oubliees,
        "verrou": monde.verrou,
        "relire": monde.relire,
        "ecriture": monde.ecriture,
    }
    if ou == "resumer":
        monde.faux.refus = erreur
    else:
        cible[ou].cible = _lever(erreur)
    code, out, err = monde.lancer(capfd)  # verifie aussi verrou libre et fd fermes
    # L'OSError traversant `ecrire_souvenir` (son listage) est un refus nomme de
    # l'etape 8, pas une interruption (correctif R1, relecture V0-3d2b).
    if ou == "ecriture" and isinstance(erreur, OSError):
        attendu = "ecriture panne EIO, resume perdu"
    else:
        attendu = "interrompu, relancer"
    assert (code, out, err) == (1, "", PREFIXE + attendu + "\n")
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


# --- Point d'entree --------------------------------------------------------------


def test_le_projet_expose_sophia_resumer_par_le_point_d_entree():
    from importlib.metadata import entry_points

    projet = tomllib.loads((RACINE_DEPOT / "pyproject.toml").read_text())
    assert projet["project"]["scripts"]["sophia-resumer"] == (
        "sophia.resumer:point_d_entree"
    )
    (script,) = entry_points(group="console_scripts", name="sophia-resumer")
    assert script.load() is cmd.point_d_entree


def test_le_processus_rend_deux_puis_un_par_son_code_de_sortie(monde, tmp_path):
    # Le point d'entree reel dans un processus a part : le faux resumeur n'y est pas,
    # mais aucun des deux cas n'atteint l'etape 6 (journal sans +a : etape 2).
    def lancer(arguments):
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "from sophia.resumer import point_d_entree; point_d_entree()",
                *arguments,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    fini = lancer(monde.argv(SESSION.upper()))
    assert (fini.returncode, fini.stdout, fini.stderr) == (
        2,
        "",
        PREFIXE + "arguments invalides\n",
    )
    fini = lancer(monde.argv())
    assert (fini.returncode, fini.stdout, fini.stderr) == (
        1,
        "",
        PREFIXE + "journal indisponible\n",
    )
    assert monde.octets() == monde.attendu


# --- Tests correctifs hostile 1 V0-3d2b : memoire pleine (H1) -------------------


def _peupler_memoire(monde, n: int) -> None:
    for i in range(n):
        os.close(os.open(monde.memoire / f"x{i}", os.O_WRONLY | os.O_CREAT, 0o600))


def test_h1_resume_sur_memoire_a_max_entrees_est_refuse_avant_le_modele(monde, capfd):
    # H3 : la borne se juge a l'etape 3, des MAX_ENTREES entrees : pas de modele,
    # rien d'ecrit, verrou jamais pris.
    _peupler_memoire(monde, MAX_ENTREES)
    avant = monde.souvenirs()
    refus(monde.lancer(capfd), 1, "memoire trop_entrees")
    assert monde.faux.appels == []
    assert monde.verrou.appels == []
    assert monde.souvenirs() == avant
    assert len(avant) == MAX_ENTREES
    assert libre(monde.memoire) is True


def test_h3_a_max_entrees_moins_un_l_etape_3_passe_et_l_ecriture_aboutit(monde, capfd):
    _peupler_memoire(monde, MAX_ENTREES - 1)
    code, out, err = monde.lancer(capfd)
    assert (code, err) == (0, "")
    assert out.startswith("ecrit ")
    assert len(monde.faux.appels) == 1
    assert len(monde.souvenirs()) == MAX_ENTREES
    assert f"{DATE}_{SESSION}.json" in monde.souvenirs()


def test_h3_a_max_entrees_avec_la_session_deja_presente_c_est_trop_entrees(
    monde, capfd
):
    assert monde.lancer(capfd)[0] == 0  # la session a son souvenir
    appels = len(monde.faux.appels)
    _peupler_memoire(monde, MAX_ENTREES - 1)  # 1 souvenir + 9 999 = 10 000
    avant = monde.souvenirs()
    assert len(avant) == MAX_ENTREES
    refus(monde.lancer(capfd), 1, "memoire trop_entrees")  # pas 3
    assert len(monde.faux.appels) == appels
    assert monde.souvenirs() == avant


def test_h1_la_memoire_pleine_ne_bloque_pas_l_oubli_anticipe(monde, capfd):
    _peupler_memoire(monde, MAX_ENTREES)
    refus(monde.lancer(capfd), 1, "memoire trop_entrees")
    p = subprocess.run(
        _oublier_processus(monde),
        cwd=monde.tmp,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (p.returncode, p.stdout) == (3, ""), p.stderr
    monde.figer()
    # La session est desormais oubliee : un nouveau resume rend 4, sans modele.
    appels = len(monde.faux.appels)
    refus(monde.lancer(capfd), 4, "session oubliee")  # connue avant le modele
    assert len(monde.faux.appels) == appels


# --- V0-3e1 correctifs, decision K1 : resume trop long (contrat B7) -------------------
# Le resumeur rend `ResumeRefuse(SOUVENIR, TROP_LONG, "$")` sur une sortie dont le rendu
# depasse RENDU_MAX (test_resumeur_claude_code, test_v0_3e1k_b7_*) ; ici, la commande.


def test_v0_3e1k_b7_resume_trop_long_code_un_rien_ecrit_verrou_jamais_pris(
    monde, capfd
):
    monde.faux.refus = ResumeRefuse(
        CodeResume.SOUVENIR, souvenirs.CodeSouvenir.TROP_LONG, "$"
    )
    code, sortie, err = monde.lancer(capfd)
    assert (code, sortie, err) == (
        1,
        "",
        "sophia-resumer : resume souvenir trop_long\n",
    )
    assert len(monde.faux.appels) == 1  # le modele a ete appele (resume paye perdu)
    assert monde.verrou.appels == []
    assert monde.ecriture.appels == []
    assert monde.souvenirs() == []
    assert monde.octets() == monde.attendu


# --- Lot « Dettes souvenirs.py » D2, contrat 14 : memoire renommee pendant l'ecriture
# (registre sophia-v0-3, cadrage expert-domaine ; Q-D2a : le souvenir est laisse).


def test_dettes_memoire_renommee_pendant_l_ecriture_est_memoire_retiree_code_un(
    monde, capfd, monkeypatch
):
    ailleurs = monde.tmp / "memoire-ailleurs"
    vrai_link = os.link
    renommee = []

    def link(*a, **k):
        vrai_link(*a, **k)
        os.rename(monde.memoire, ailleurs)
        renommee.append(True)

    def ecrire_et_renommer(*a, **k):
        # `os.link` remplace pour cet appel seul : rien d'autre n'en voit l'effet.
        with monkeypatch.context() as m:
            m.setattr(os, "link", link)
            return souvenirs.ecrire_souvenir(*a, **k)

    monde.ecriture.cible = ecrire_et_renommer
    refus(
        monde.lancer(capfd),
        1,
        "ecriture memoire_retiree, memoire changee pendant l'ecriture, resume a verifier",
    )
    assert renommee
    assert len(monde.ecriture.appels) == 1
    assert monde.ecriture.verrou_libre == [False]  # appelee sous le verrou
    assert os.listdir(ailleurs) == [f"{DATE}_{SESSION}.json"]
    assert libre(ailleurs) is not False  # verrou rendu
    assert monde.octets() == monde.attendu


def test_h1_memoire_detruite_apres_le_lien_ne_dit_ni_ecrit_ni_perdu_ni_emplacement(
    monde, capfd, monkeypatch
):
    # Regression H1 : `rm -r memoire` juste apres le vrai lien. Le souvenir est
    # detruit avec le repertoire : le message ne doit rien affirmer sur sa survie.
    vrai_link = os.link

    def link(*a, **k):
        vrai_link(*a, **k)
        for nom in os.listdir(monde.memoire):
            os.unlink(monde.memoire / nom)
        os.rmdir(monde.memoire)

    def ecrire_et_detruire(*a, **k):
        with monkeypatch.context() as m:
            m.setattr(os, "link", link)
            return souvenirs.ecrire_souvenir(*a, **k)

    monde.ecriture.cible = ecrire_et_detruire
    code, out, err = monde.lancer(capfd)
    assert not monde.memoire.exists()
    assert list(monde.tmp.rglob(f"{DATE}_{SESSION}.json")) == []
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE
        + "ecriture memoire_retiree, memoire changee pendant l'ecriture, resume a verifier\n"
    )
    assert "ecrit" not in err.replace("ecriture", "")
    assert "perdu" not in err
    assert "hors" not in err and "dans" not in err  # aucun emplacement


# --- Correctif P2 : apres publication, aucun message n'affirme l'emplacement ------


def _apres_vrai_link(monde, monkeypatch, action, apres=None):
    vrai_link = os.link

    def link(*a, **k):
        vrai_link(*a, **k)
        action()

    def ecrire(*a, **k):
        try:
            with monkeypatch.context() as m:
                m.setattr(os, "link", link)
                return souvenirs.ecrire_souvenir(*a, **k)
        finally:
            if apres is not None:
                apres()

    monde.ecriture.cible = ecrire


def _nom_souvenir_ecrit() -> str:
    return f"{DATE}_{SESSION}.json"


def test_p2_memoire_reconstruite_avec_son_contenu_est_memoire_retiree_et_la_relance_rend_trois(
    monde, capfd, monkeypatch
):
    # Regression P2-1 : `cp -a ; rm -r ; mv` apres le lien. Le souvenir est bien
    # dans `memoire` : le message ne le dit pas « hors memoire ».
    def reconstruire():
        neuf = monde.tmp / "memoire.neuf"
        shutil.copytree(monde.memoire, neuf, copy_function=shutil.copy2)
        shutil.rmtree(monde.memoire)
        os.rename(neuf, monde.memoire)

    _apres_vrai_link(monde, monkeypatch, reconstruire)
    refus(
        monde.lancer(capfd),
        1,
        "ecriture memoire_retiree, memoire changee pendant l'ecriture, resume a verifier",
    )
    assert monde.souvenirs() == [_nom_souvenir_ecrit()]
    monde.ecriture.cible = souvenirs.ecrire_souvenir
    appels = len(monde.faux.appels)
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert len(monde.faux.appels) == appels  # pas de nouvel appel au modele


def test_p2_memoire_renommee_puis_parent_ferme_est_controle_panne_eacces(
    monde, capfd, monkeypatch
):
    # Regression P2-2 : le souvenir est dans `memoire.old`, pas dans `memoire`.
    def deplacer_fermer():
        os.rename(monde.memoire, monde.tmp / "memoire.old")
        os.chmod(monde.tmp, 0)

    _apres_vrai_link(
        monde,
        monkeypatch,
        deplacer_fermer,
        apres=lambda: os.chmod(monde.tmp, 0o700),
    )
    try:
        resultat = monde.lancer(capfd, verrou=False)
    finally:
        os.chmod(monde.tmp, 0o700)
    refus(
        resultat,
        1,
        "ecriture controle_panne EACCES, memoire incertaine apres publication, "
        "resume a verifier",
    )
    assert os.listdir(monde.tmp / "memoire.old") == [_nom_souvenir_ecrit()]


def test_p2_interruption_pendant_le_controle_final_publie_et_la_relance_rend_trois(
    monde, capfd, monkeypatch
):
    # Regression P2-3 : SIGINT apres le `fsync` du repertoire, pendant le controle
    # final (aucun retrait n'a lieu) : souvenir publie, `interrompu, relancer`.
    vrai_stat = os.stat

    def stat(chemin, *a, **k):
        if os.fspath(chemin) == os.fspath(monde.memoire) and (
            k.get("follow_symlinks") is False
        ):
            signal.raise_signal(signal.SIGINT)
        return vrai_stat(chemin, *a, **k)

    def ecrire(*a, **k):
        with monkeypatch.context() as m:
            m.setattr(os, "stat", stat)
            return souvenirs.ecrire_souvenir(*a, **k)

    monde.ecriture.cible = ecrire
    refus(monde.lancer(capfd), 1, "interrompu, relancer")
    assert monde.souvenirs() == [_nom_souvenir_ecrit()]
    monde.ecriture.cible = souvenirs.ecrire_souvenir
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")


# --- Correctif P3 : memoire renommee AVANT le lien (apres la reouverture) ---------


def test_p3_memoire_renommee_avant_le_lien_est_memoire_retiree_code_un(
    monde, capfd, monkeypatch
):
    ailleurs = monde.tmp / "memoire-ailleurs"
    vrai_fsync = os.fsync
    renommee = []

    def fsync(fd):
        vrai_fsync(fd)
        if not renommee:  # premier fsync : celui du temporaire, avant le lien
            os.rename(monde.memoire, ailleurs)
            renommee.append(True)

    def ecrire_et_renommer(*a, **k):
        with monkeypatch.context() as m:
            m.setattr(os, "fsync", fsync)
            return souvenirs.ecrire_souvenir(*a, **k)

    monde.ecriture.cible = ecrire_et_renommer
    refus(
        monde.lancer(capfd),
        1,
        "ecriture memoire_retiree, memoire changee pendant l'ecriture, resume a verifier",
    )
    assert renommee
    assert len(monde.ecriture.appels) == 1
    assert os.listdir(ailleurs) == [f"{DATE}_{SESSION}.json"]


# --- Frontiere UTF-8 (lot « restes V0-3e2 », bancs boite noire 4, 6) -----------------


def _moteur_reel(monde, monkeypatch, *, appels):
    """`resumer` reel (pas le faux) avec un `claude` qui note ses appels : le refus doit
    tomber avant, ni `--version` ni `-p`."""
    from sophia import resumeur_claude_code as rc

    outils = monde.tmp / "outils"
    outils.mkdir()
    claude = outils / "claude"
    claude.write_text(f'#!/bin/sh\necho appele >> "{appels}"\nexit 0\n')
    claude.chmod(0o755)
    monde.resumeur.mkdir(mode=0o700)
    monkeypatch.setattr(rc, "_ancetres", lambda r: (str(r),))
    monkeypatch.setattr(cmd, "resumer", rc.resumer)
    monkeypatch.setenv("PATH", str(outils))
    monkeypatch.setenv("HOME", str(monde.tmp))


def test_non_utf8_transmis_au_resumeur_refuse_avant_tout_appel(
    monde, capfd, monkeypatch
):
    appels = monde.tmp / "appels.txt"
    _moteur_reel(monde, monkeypatch, appels=appels)
    monkeypatch.setenv("LC_TIME", "fr_BE")
    avant = monde.souvenirs()
    refus(monde.lancer(capfd), 1, "resume encodage locale")
    assert not appels.exists()
    assert monde.souvenirs() == avant
    assert monde.octets() == monde.attendu


def test_une_config_non_utf8_est_refusee_resume_encodage(monde, capfd, monkeypatch):
    # Contrat R-b (SF2) : le detail dit l'option a corriger, jamais le chemin.
    appels = monde.tmp / "appels.txt"
    _moteur_reel(monde, monkeypatch, appels=appels)
    config = monde.tmp / "conf\udcff"
    monde.config.rename(config)
    avant = monde.souvenirs()
    refus(
        monde.lancer(capfd, monde.argv(config=str(config))),
        1,
        "resume encodage config_dir",
    )
    assert not appels.exists()
    assert monde.souvenirs() == avant


@pytest.mark.parametrize(
    ("nom", "valeur", "detail"),
    [("HOME", "/h\udcff", "valeur"), ("LC_\udcff", "fr", "nom")],
    ids=["valeur", "nom"],
)
def test_sf2_le_detail_d_encodage_est_rendu_sans_la_valeur_ni_le_nom(
    monde, capfd, monkeypatch, nom, valeur, detail
):
    appels = monde.tmp / "appels.txt"
    _moteur_reel(monde, monkeypatch, appels=appels)
    monkeypatch.setenv(nom, valeur)
    avant = monde.souvenirs()
    refus(monde.lancer(capfd), 1, f"resume encodage {detail}")
    assert not appels.exists()
    assert monde.souvenirs() == avant


def test_la_transcription_absente_precede_le_refus_encodage(monde, capfd, monkeypatch):
    appels = monde.tmp / "appels.txt"
    _moteur_reel(monde, monkeypatch, appels=appels)
    monkeypatch.setenv("LC_TIME", "fr_BE")
    (monde.projet / f"{SESSION}.jsonl").unlink()
    refus(monde.lancer(capfd), 1, "transcription absente")
    assert not appels.exists()


@pytest.mark.parametrize("locale", ["C", "POSIX", "", "fr_BE.UTF-8", "fr_BE.utf8"])
def test_les_locales_utf8_ou_neutres_ne_sont_pas_refusees_par_le_resumeur(
    monde, capfd, monkeypatch, locale
):
    appels = monde.tmp / "appels.txt"
    _moteur_reel(monde, monkeypatch, appels=appels)
    monkeypatch.setenv("LC_ALL", locale)
    _, _, err = monde.lancer(capfd)
    assert "encodage" not in err


@pytest.mark.parametrize(
    "valides", [False, True], ids=["args-invalides", "args-valides"]
)
def test_encodage_ascii_sans_locale_installee_est_refuse_un_par_le_resumeur(
    monde, valides
):
    import test_reprise as tr

    args = monde.argv() if valides else ["--option-inconnue"]
    avant = monde.octets()
    fini = tr._sous_locale_iso(monde.tmp, "sophia.resumer", args, tr.ENV_ENCODAGE_ASCII)
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert fini.stderr == b"sophia-resumer : encodage des fichiers non UTF-8 (locale)\n"
    assert monde.octets() == avant
    assert monde.souvenirs() == []


@pytest.mark.parametrize(
    "valides", [False, True], ids=["args-invalides", "args-valides"]
)
def test_encodage_des_fichiers_non_utf8_est_refuse_un_par_le_resumeur(monde, valides):
    import test_reprise as tr

    if not tr._locale_iso_presente():
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")
    args = monde.argv() if valides else ["--option-inconnue"]
    avant = monde.octets()
    fini = tr._sous_locale_iso(monde.tmp, "sophia.resumer", args)
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert fini.stderr == b"sophia-resumer : encodage des fichiers non UTF-8 (locale)\n"
    assert monde.octets() == avant
    assert monde.souvenirs() == []


# --- M-b2a : conversation confidentielle ou a oublier (contrat M-b, §3.3, §3.4.5) --------
#
# Code 5 (confidentielle) ou 4 (oubli demande), avant tout appel au modele ; sous verrou,
# la demande arrivee pendant le resume le perd et l'ancien souvenir reste
# (`test_remplacement_souvenir.py`, §8, pour les autres suites de demandes).

CONF, CONF_ANNULE = "mode confidentiel", "annule le mode confidentiel"
OUBLIE, OUBLI_ANNULE = "oublie cette conversation", "annule l'oubli"
PHRASE = {"confidentiel": CONF, "oubli": OUBLIE}
RETOUR = {"confidentiel": CONF_ANNULE, "oubli": OUBLI_ANNULE}
REFUS_DEMANDE = {
    "confidentiel": (5, "session confidentielle"),
    "oubli": (4, "oubli demande"),
}


def noter(monde, mode, session=SESSION, t="2026-11-16T13:04:00Z") -> None:
    """La ligne `demande_memoire` du crochet ; `t` : la minute de la ligne n4."""
    monde.ecrire(
        replace(
            ligne_oubli(session),
            evenement=journal.Evenement.DEMANDE_MEMOIRE,
            principal="sophia",
            appelant="principal",
            mode=mode,
            t=t,
        )
    )


def dire(monde, *textes) -> None:
    """`base()`, puis un tour humain par texte, a partir de 13:04, un par minute."""
    suite = [humain(n, n - 1, texte) for n, texte in enumerate(textes, 4)]
    ecrire_transcription(monde.projet, [*base(), *suite])


@pytest.mark.parametrize("ancien", ["aucun", "en_retard", "a_jour"])
@pytest.mark.parametrize("source", ["journal", "conversation", "les_deux"])
@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_conversation_ecartee_rend_son_code_avant_tout_appel(
    monde, capfd, mode, source, ancien
):
    if source != "journal":
        dire(monde, PHRASE[mode])
    if source != "conversation":
        noter(monde, mode)
    if ancien != "aucun":
        pose = souvenir()
        if ancien == "a_jour":
            tour = DERNIER_TOUR if source == "journal" else "2026-11-16T13:04:00.004Z"
            pose = replace(pose, dernier_tour=tour)
        souvenirs.ecrire_souvenir(monde.memoire, pose)
    avant = _etat_memoire(monde.memoire)
    refus(monde.lancer(capfd), *REFUS_DEMANDE[mode])
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_annulation_que_le_crochet_a_manquee_laisse_resumer(monde, capfd, mode):
    dire(monde, PHRASE[mode], RETOUR[mode])
    noter(monde, mode)
    assert monde.lancer(capfd)[0] == 0
    assert monde.souvenirs() == [f"{DATE}_{SESSION}.json"]


@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_annulation_au_journal_seul_ne_leve_pas_la_demande_dite(
    monde, capfd, mode
):
    dire(monde, PHRASE[mode])
    noter(monde, mode)
    noter(monde, f"{mode}_annule", t="2026-11-16T13:30:00Z")
    refus(monde.lancer(capfd), *REFUS_DEMANDE[mode])
    assert monde.faux.appels == []


@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_demande_annulee_ou_d_une_autre_session_laisse_resumer(
    monde, capfd, mode
):
    noter(monde, mode)
    noter(monde, f"{mode}_annule")
    noter(monde, mode, session=AUTRE)
    assert monde.lancer(capfd)[0] == 0


def test_mb2_les_deux_demandes_l_oubli_d_abord(monde, capfd):
    noter(monde, "oubli")
    noter(monde, "confidentiel")
    refus(monde.lancer(capfd), *REFUS_DEMANDE["oubli"])


@pytest.mark.parametrize("etat", ["absente", "ramifiee"])
@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_conversation_ecartee_le_reste_meme_illisible(monde, capfd, mode, etat):
    if etat == "absente":
        (monde.projet / f"{SESSION}.jsonl").unlink()
        noter(monde, mode)
    else:
        frere = humain(5, 3, "une autre branche")
        ecrire_transcription(monde.projet, [*base(), humain(4, 3, PHRASE[mode]), frere])
    refus(monde.lancer(capfd), *REFUS_DEMANDE[mode])
    assert monde.faux.appels == []


@pytest.mark.parametrize("ancien", [False, True], ids=["sans_ancien", "avec_ancien"])
@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_demande_redite_pendant_le_resume_le_perd(monde, capfd, mode, ancien):
    # Annulee avant, dans les deux sources ; redite pendant : la derniere gagne.
    dire(monde, PHRASE[mode], RETOUR[mode])
    noter(monde, mode)
    noter(monde, f"{mode}_annule", t="2026-11-16T13:05:00Z")
    if ancien:
        souvenirs.ecrire_souvenir(monde.memoire, souvenir())
    avant = _etat_memoire(monde.memoire)
    monde.faux.action = lambda: noter(monde, mode, t="2026-11-16T14:00:00Z")
    code, message = REFUS_DEMANDE[mode]
    refus(monde.lancer(capfd), code, f"{message}, resume perdu")
    assert len(monde.faux.appels) == 1
    assert _etat_memoire(monde.memoire) == avant
    assert monde.ecriture.appels == [] and monde.remplacement.appels == []


def test_mb2_une_demande_arrivee_sous_le_verrou_est_vue(monde, capfd):
    # L'instant d'avant la relecture, verrou de la memoire tenu.
    monde.relire.avant = lambda: noter(monde, "confidentiel")
    refus(monde.lancer(capfd), 5, "session confidentielle, resume perdu")
    assert monde.relire.verrou_libre == [False]
    assert monde.souvenirs() == []


@pytest.mark.parametrize("mode", PHRASE)
def test_mb2_une_annulation_pendant_le_resume_n_empeche_rien(monde, capfd, mode):
    # La demande annulee avant le resume n'est pas ressuscitee par la seconde lecture.
    dire(monde, PHRASE[mode], RETOUR[mode])
    noter(monde, mode)
    monde.faux.action = lambda: noter(monde, f"{mode}_annule", t="2026-11-16T14:00:00Z")
    assert monde.lancer(capfd)[0] == 0
