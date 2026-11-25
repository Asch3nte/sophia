"""V0-3f2 : oubli d'un souvenir (`souvenirs.oublier_souvenir`, `sophia-oublier`).

Contrat : registre sophia-v0-3, « Cadrage expert V0-3f2 », « Decisions personne
V0-3f2 » (O1 a O6) et « Implementation V0-3f2 / CONTRAT OBSERVABLE ». Les attendus
partent de ces textes, pas du code.

Tout s'ecrit sous `tmp_path`. Le journal est le vrai (`journal.ecrire`) ; seul
l'attribut append-only, que seul root pose, est injecte : par `lire_attributs` en
bibliotheque, et en commande en remplacant le nom `ecrire` que `sophia.oubli` appelle
(dette de testabilite : `main` n'a pas de point d'injection, voir le registre).
Les courses (copie ecrite apres le listage, retrait concurrent, repertoire retire)
sont posees de facon deterministe dans `journaliser` ou dans un espion de `os`,
jamais par une attente.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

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
import inspect
import json
import math
import os
import re
import socket
import stat
import subprocess
import sys
import time
import tomllib
import traceback
from datetime import date as Date
from pathlib import Path

import pytest

from sophia import oubli as commande
from sophia import souvenirs as mod
from sophia.journal import (
    FICHIER,
    FS_APPEND_FL,
    JournalIndisponible,
    sessions_oubliees,
    verifier_chaine,
)
from sophia.journal import ecrire as ecrire_journal
from sophia.souvenirs import (
    ATTENTE_MEMOIRE_S,
    MAX_ENTREES,
    PAS_VERROU_MEMOIRE_S,
    CodeOubli,
    CodeVerrou,
    Oubli,
    OubliRefuse,
    VerrouRefuse,
    canonique_souvenir,
    ecrire_souvenir,
    nom_souvenir,
    oublier_souvenir,
    relire_souvenirs,
    valider_souvenir,
    verrouiller_memoire,
)

RACINE_DEPOT = Path(__file__).resolve().parents[1]
PREFIXE = "sophia-oublier : "
ARGUMENTS = PREFIXE + "arguments invalides\n"
# V0-3d2a (decision Q1 du 2026-11-17) : sans copie, l'oubli est anticipe et journalise.
ABSENT_MSG = (
    PREFIXE
    + "aucun souvenir de cette session, oubli journalise : elle ne sera pas resumee\n"
)
INDISPONIBLE = (
    PREFIXE
    + "journal indisponible, rien n'est retire, la ligne d'oubli peut etre ecrite\n"
)
# ABSENT non anticipable (aucune copie, pas un identifiant du moteur), apres verrou.
ARGUMENTS_ABSENT = PREFIXE + "arguments invalides, rien n'est journalise\n"
# Interruption apres le verrou obtenu : la ligne a pu etre ecrite, des copies retirees.
INTERROMPU = (
    PREFIXE
    + "interrompu, l'oubli a pu etre journalise et des copies retirees, relancer\n"
)
# Interruption pendant l'attente du verrou : rien n'a ete fait.
INTERROMPU_AVANT = PREFIXE + "interrompu, rien n'est journalise ni retire, relancer\n"
AVERT = (
    PREFIXE + "attention, {} fichier(s) ont un autre lien dur : "
    "si l'oubli se poursuit, le contenu survit sous un autre nom\n"
)
LIEN = ", mais {} avai(en)t un autre lien dur : le contenu survit sous un autre nom"
RESUME = "Nous avons parle du jardin partage et de la recolte des courges."

S = "5e55a0-1c"
# V0-3d2a (decision Q3) : sans copie, seul un identifiant du moteur est admis.
U = "5e55a01c-0000-4000-8000-0000000000c1"
AUTRE = "5e55a0-1cd"  # S en est un prefixe : jamais touchee
DATE_1 = "2003-02-01"
DATE_2 = "2004-05-06"


def nom(date: str = DATE_1, session: str = S) -> str:
    return f"{date}_{session}.json"


def deposer(rep: Path, entree: str, octets: bytes = b"{}", mode: int = 0o400) -> Path:
    chemin = rep / entree
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, octets)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    return chemin


def poser_souvenir(rep: Path, session: str = S, date: str = DATE_1) -> str:
    """Un souvenir reel, ecrit par `ecrire_souvenir` (0400, canonique)."""
    from datetime import date as Date

    souvenir = valider_souvenir(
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
    if not any(n.endswith(f"_{session}.json") for n in os.listdir(rep)):
        return ecrire_souvenir(rep, souvenir, aujourd_hui=Date(2026, 12, 31))
    # Un DOUBLON (meme session, autre date) : `ecrire_souvenir` le refuse (PRESENT),
    # il se pose donc a la main, sous la forme qu'il aurait.
    deposer(rep, nom_souvenir(souvenir), canonique_souvenir(souvenir))
    return nom_souvenir(souvenir)


def instantane(rep: Path) -> dict:
    """Ce qui identifie chaque entree : octets (ou cible), mode, inode, liens."""
    sortie = {}
    for entree in sorted(os.listdir(rep)):
        etat = os.lstat(rep / entree)
        if stat.S_ISREG(etat.st_mode):
            octets = (rep / entree).read_bytes()
        elif stat.S_ISLNK(etat.st_mode):
            octets = os.readlink(rep / entree)
        else:
            octets = None
        sortie[entree] = (octets, etat.st_mode, etat.st_ino, etat.st_nlink)
    return sortie


def texte_exc(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc)) + str(exc) + repr(exc)


def voisins(rep: Path) -> set[str]:
    """Ce qui n'est pas une copie de S : autre session (dont S est un prefixe), noms
    hors grammaire, dont certains portent S."""
    poser_souvenir(rep, session=AUTRE)
    for entree in (
        "2026-11-01_ABC.json",
        "x",
        f"{S}.json",
        f"{DATE_1}_{S}.json.tmp",
        f"{DATE_1}_{S}",
        f"{DATE_1}-{S}.json",
    ):
        deposer(rep, entree)
    return set(os.listdir(rep))


def _rouvrir(chemin: Path) -> None:
    """Remet 0700 sur chaque repertoire de l'arbre, de haut en bas : un `rm -rf` ne
    vide pas un repertoire en 0500 ou 0300, et il resterait sous /tmp."""
    if chemin.is_symlink() or not chemin.is_dir():
        return
    chemin.chmod(0o700)
    for enfant in os.scandir(chemin):
        _rouvrir(Path(enfant.path))


@pytest.fixture(autouse=True)
def memoires_rouvertes(tmp_path):
    """Un banc qui retire le droit d'ecriture (ou de lecture) a la memoire la laisse
    sinon ainsi, meme quand son assertion echoue avant son `chmod(0o700)` final."""
    yield
    _rouvrir(tmp_path)


@pytest.fixture
def memoire(tmp_path):
    rep = tmp_path / "memoire"
    rep.mkdir()
    rep.chmod(0o700)
    return rep


class Journaliser:
    """`journaliser` espion : compte ses appels, garde l'etat de la memoire au moment
    de l'appel, puis execute `action` (une course posee de facon deterministe)."""

    def __init__(self, memoire: Path, action=None):
        self.memoire = memoire
        self.action = action
        self.appels = 0
        self.vu = None

    def __call__(self):
        self.appels += 1
        self.vu = set(os.listdir(self.memoire))
        if self.action is not None:
            self.action()


def oublier(memoire: Path, session: str = S, journaliser=None) -> Oubli:
    return oublier_souvenir(
        memoire, session, journaliser=journaliser or Journaliser(memoire)
    )


def refus(memoire: Path, session: str = S, journaliser=None) -> OubliRefuse:
    with pytest.raises(OubliRefuse) as info:
        oublier(memoire, session, journaliser)
    return info.value


class EspionOs:
    """Remplace `os` dans `sophia.souvenirs` ; delegue tout, sauf ce qu'on y pose."""

    def __getattr__(self, attribut):
        return getattr(os, attribut)


@pytest.fixture
def espion_os(monkeypatch):
    espion = EspionOs()
    monkeypatch.setattr(mod, "os", espion)
    return espion


# --- Bibliotheque : chemin nominal -----------------------------------------------------


def test_une_copie_est_retiree_apres_une_seule_journalisation(memoire):
    autour = voisins(memoire)
    avant = instantane(memoire)
    copie = poser_souvenir(memoire)
    assert copie == nom()
    j = Journaliser(memoire)
    resultat = oublier(memoire, journaliser=j)
    assert resultat == Oubli(retires=(copie,), autres_liens=())
    assert j.appels == 1
    assert copie in j.vu  # journalise AVANT de retirer
    assert set(os.listdir(memoire)) == autour
    assert instantane(memoire) == avant


def test_un_doublon_retire_toutes_les_copies_sous_une_seule_ligne(memoire):
    autour = voisins(memoire)
    copies = {poser_souvenir(memoire, date=DATE_1), nom(DATE_2), nom("2026-11-15")}
    deposer(memoire, nom(DATE_2), mode=0o000)
    deposer(memoire, nom("2026-11-15"), mode=0o644)
    j = Journaliser(memoire)
    resultat = oublier(memoire, journaliser=j)
    assert j.appels == 1
    assert copies <= j.vu
    assert sorted(resultat.retires) == sorted(copies)
    assert len(resultat.retires) == 3
    assert resultat.autres_liens == ()
    assert set(os.listdir(memoire)) == autour


# V0-3d2a (cadrage V0-3d2 §3, decision Q1) : la bibliotheque sans `anticipable`
# journalise l'oubli d'une session sans copie (oubli anticipe), une seule fois.
def test_aucune_copie_journalise_une_fois_et_rend_un_oubli_vide(memoire):
    voisins(memoire)
    avant = instantane(memoire)
    j = Journaliser(memoire)
    assert oublier(memoire, journaliser=j) == Oubli(retires=(), autres_liens=())
    assert j.appels == 1
    assert instantane(memoire) == avant


def test_une_memoire_vide_journalise_l_oubli_anticipe(memoire):
    j = Journaliser(memoire)
    assert oublier(memoire, journaliser=j) == Oubli(retires=(), autres_liens=())
    assert j.appels == 1
    assert os.listdir(memoire) == []


@pytest.mark.parametrize(
    "session",
    ["", "ABC", "5E55", "a_b", "a" * 65, "-ab", "5e55 a", "5e55\n", None, 5, b"5e55"],
    ids=repr,
)
def test_une_session_hors_grammaire_est_value_error_sans_rien_ouvrir(
    memoire, monkeypatch, session
):
    poser_souvenir(memoire)
    avant = instantane(memoire)
    ouvertures = []

    class Espion(EspionOs):
        def open(self, *a, **k):
            ouvertures.append(a[0] if a else None)
            return os.open(*a, **k)

    monkeypatch.setattr(mod, "os", Espion())
    j = Journaliser(memoire)
    with pytest.raises(ValueError) as info:
        oublier_souvenir(memoire, session, journaliser=j)
    assert not isinstance(info.value, OubliRefuse)
    assert j.appels == 0
    assert ouvertures == []
    if isinstance(session, str) and session:
        assert session not in str(info.value)
    assert instantane(memoire) == avant


def test_une_session_de_64_caracteres_est_oubliee(memoire):
    longue = "a" * 64
    copie = poser_souvenir(memoire, session=longue)
    assert oublier(memoire, longue).retires == (copie,)
    assert os.listdir(memoire) == []


# --- Liens -------------------------------------------------------------------------------


def test_un_lien_symbolique_est_retire_sans_toucher_sa_cible(memoire, tmp_path):
    cible = deposer(tmp_path, "cible.json", b"contenu de la cible", 0o600)
    (memoire / nom()).symlink_to(cible)
    resultat = oublier(memoire)
    assert resultat.retires == (nom(),)
    assert not os.path.lexists(memoire / nom())
    assert cible.read_bytes() == b"contenu de la cible"


def test_un_lien_symbolique_vers_la_copie_d_une_autre_session_ne_la_touche_pas(memoire):
    autre = poser_souvenir(memoire, session=AUTRE)
    avant = (memoire / autre).read_bytes()
    (memoire / nom()).symlink_to(autre)
    assert oublier(memoire).retires == (nom(),)
    assert os.listdir(memoire) == [autre]
    assert (memoire / autre).read_bytes() == avant


@pytest.mark.parametrize("cible", ["absente", "repertoire"])
def test_un_lien_pendant_ou_vers_un_repertoire_est_retire(memoire, tmp_path, cible):
    chemin = tmp_path / "cible"
    if cible == "repertoire":
        chemin.mkdir()
        deposer(chemin, "dedans")
    (memoire / nom()).symlink_to(chemin)
    assert oublier(memoire).retires == (nom(),)
    assert os.listdir(memoire) == []
    if cible == "repertoire":
        assert os.listdir(chemin) == ["dedans"]


def test_un_lien_dur_est_retire_et_signale_le_contenu_survit(memoire, tmp_path):
    copie = poser_souvenir(memoire)
    seconde = poser_souvenir(memoire, date=DATE_2)
    ailleurs = tmp_path / "ailleurs.json"
    os.link(memoire / copie, ailleurs)
    contenu = ailleurs.read_bytes()
    resultat = oublier(memoire)
    assert sorted(resultat.retires) == sorted([copie, seconde])
    assert resultat.autres_liens == (copie,)
    assert os.listdir(memoire) == []
    assert ailleurs.read_bytes() == contenu


# --- Types non retirables : refus avant toute ligne --------------------------------------


@pytest.mark.parametrize("genre", ["repertoire", "fifo", "socket"])
def test_une_copie_non_retirable_refuse_tout_sans_journaliser(
    memoire, monkeypatch, genre
):
    reguliere = poser_souvenir(memoire)
    etrange = nom(DATE_2)
    prises = []
    if genre == "repertoire":
        (memoire / etrange).mkdir()
    elif genre == "fifo":
        os.mkfifo(memoire / etrange)
    else:
        monkeypatch.chdir(memoire)  # chemin court : sun_path est borne
        prise = socket.socket(socket.AF_UNIX)
        prise.bind(etrange)
        prises.append(prise)
    try:
        avant = instantane(memoire)
        j = Journaliser(memoire)
        erreur = refus(memoire, journaliser=j)
        assert erreur.code is CodeOubli.TYPE
        assert erreur.oubli is None
        assert j.appels == 0
        assert instantane(memoire) == avant
        assert reguliere in os.listdir(memoire)
    finally:
        for prise in prises:
            prise.close()


# --- Repertoire de memoire -----------------------------------------------------------------


def test_une_memoire_absente_est_refusee_sans_journaliser(tmp_path):
    j = Journaliser(tmp_path)
    erreur = refus(tmp_path / "absente", journaliser=j)
    assert erreur.code is CodeOubli.MEMOIRE_ABSENTE
    assert erreur.oubli is None and j.appels == 0
    assert not (tmp_path / "absente").exists()


@pytest.mark.parametrize("mode", [0o750, 0o755, 0o707, 0o777])
def test_une_memoire_ouverte_aux_tiers_est_refusee_sans_rien_toucher(memoire, mode):
    copie = poser_souvenir(memoire)
    memoire.chmod(mode)
    j = Journaliser(memoire)
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.MEMOIRE
    assert erreur.oubli is None and j.appels == 0
    assert os.listdir(memoire) == [copie]


def test_une_memoire_qui_est_un_lien_est_refusee(memoire, tmp_path):
    copie = poser_souvenir(memoire)
    lien = tmp_path / "lien"
    lien.symlink_to(memoire)
    j = Journaliser(memoire)
    erreur = refus(lien, journaliser=j)
    assert erreur.code is CodeOubli.MEMOIRE
    assert erreur.oubli is None and j.appels == 0
    assert os.listdir(memoire) == [copie]


def _peupler(rep: Path, n: int) -> None:
    for i in range(n):
        os.close(os.open(rep / f"x{i}", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))


def test_une_memoire_a_la_borne_des_entrees_est_traitee(memoire):
    copie = poser_souvenir(memoire)
    _peupler(memoire, MAX_ENTREES - 1)
    assert oublier(memoire).retires == (copie,)


def test_une_memoire_au_dela_de_la_borne_est_trop_entrees_sans_journaliser(memoire):
    copie = poser_souvenir(memoire)
    _peupler(memoire, MAX_ENTREES)
    j = Journaliser(memoire)
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.TROP_ENTREES
    assert erreur.oubli is None and j.appels == 0
    assert (memoire / copie).exists()


# --- Journal : echec ferme -------------------------------------------------------------------


@pytest.mark.parametrize(
    "erreur",
    [JournalIndisponible(), RuntimeError("panne"), KeyboardInterrupt()],
    ids=lambda e: type(e).__name__,
)
def test_une_exception_du_journal_traverse_et_rien_n_est_retire(memoire, erreur):
    poser_souvenir(memoire)
    poser_souvenir(memoire, date=DATE_2)
    avant = instantane(memoire)

    def lever():
        raise erreur

    j = Journaliser(memoire, lever)
    with pytest.raises(BaseException) as info:
        oublier(memoire, journaliser=j)
    assert info.value is erreur
    assert j.appels == 1
    assert instantane(memoire) == avant


def test_le_journal_reel_indisponible_ne_retire_rien(memoire, tmp_path):
    """Journal sans attribut append-only (lecture reelle) : `ecrire` refuse."""
    copie = poser_souvenir(memoire)
    rep = tmp_path / "journal"
    rep.mkdir(mode=0o700)
    from conftest import creer_journal_prive

    creer_journal_prive(rep)
    with pytest.raises(JournalIndisponible):
        oublier_souvenir(
            memoire, S, journaliser=lambda: ecrire_journal(rep, commande._entree(S))
        )
    assert os.listdir(memoire) == [copie]
    assert (rep / FICHIER).read_bytes() == b""


# --- Apres la ligne : retrait inacheve, courses ------------------------------------------------


@pytest.mark.skipif(os.geteuid() == 0, reason="root passe outre les droits")
def test_un_retrait_en_echec_apres_la_ligne_est_non_retire(memoire):
    copie = poser_souvenir(memoire)
    j = Journaliser(memoire, lambda: memoire.chmod(0o500))
    try:
        erreur = refus(memoire, journaliser=j)
    finally:
        memoire.chmod(0o700)
    assert erreur.code is CodeOubli.NON_RETIRE
    assert erreur.errno == errno.EACCES
    assert erreur.oubli == Oubli(retires=(), autres_liens=())
    assert erreur.__cause__ is None and erreur.__context__ is None
    assert str(memoire) not in texte_exc(erreur)
    assert os.listdir(memoire) == [copie]
    # Relancer : une seconde journalisation, puis tout est retire.
    j2 = Journaliser(memoire)
    assert oublier(memoire, journaliser=j2).retires == (copie,)
    assert j2.appels == 1


def test_un_unlink_en_echec_n_arrete_pas_le_retrait_des_autres(memoire, espion_os):
    premiere = poser_souvenir(memoire, date=DATE_1)
    seconde = poser_souvenir(memoire, date=DATE_2)

    def unlink(chemin, *a, **k):
        if os.fspath(chemin).endswith(premiere):
            raise PermissionError(errno.EPERM, "Operation not permitted", premiere)
        return os.unlink(chemin, *a, **k)

    espion_os.unlink = unlink
    erreur = refus(memoire)
    assert erreur.code is CodeOubli.NON_RETIRE
    assert erreur.errno == errno.EPERM
    assert erreur.oubli.retires == (seconde,)
    assert os.listdir(memoire) == [premiere]
    assert erreur.__cause__ is None and erreur.__context__ is None
    assert "Operation not permitted" not in texte_exc(erreur)


def test_une_copie_devenue_repertoire_apres_la_ligne_est_non_retire(memoire):
    copie = poser_souvenir(memoire)

    def remplacer():
        os.unlink(memoire / copie)
        (memoire / copie).mkdir()

    erreur = refus(memoire, journaliser=Journaliser(memoire, remplacer))
    assert erreur.code is CodeOubli.NON_RETIRE
    assert erreur.oubli is not None
    assert erreur.oubli.retires == ()
    assert (memoire / copie).is_dir()


def test_une_copie_retiree_par_un_tiers_apres_la_ligne_n_est_ni_retiree_ni_refus(
    memoire,
):
    premiere = poser_souvenir(memoire, date=DATE_1)
    seconde = poser_souvenir(memoire, date=DATE_2)
    j = Journaliser(memoire, lambda: os.unlink(memoire / premiere))
    resultat = oublier(memoire, journaliser=j)
    assert resultat == Oubli(retires=(seconde,), autres_liens=())
    assert os.listdir(memoire) == []


def test_une_copie_ecrite_apres_le_listage_est_reapparu(memoire):
    copie = poser_souvenir(memoire, date=DATE_1)
    tardive = nom(DATE_2)
    j = Journaliser(memoire, lambda: deposer(memoire, tardive))
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.REAPPARU
    assert erreur.oubli == Oubli(retires=(copie,), autres_liens=())
    assert os.listdir(memoire) == [tardive]


def test_une_copie_recreee_juste_apres_son_retrait_est_reapparu(memoire, espion_os):
    copie = poser_souvenir(memoire)

    def unlink(chemin, *a, **k):
        os.unlink(chemin, *a, **k)
        deposer(memoire, copie)  # la meme, recreee par un ecrivain concurrent

    espion_os.unlink = unlink
    erreur = refus(memoire)
    assert erreur.code is CodeOubli.REAPPARU
    assert erreur.oubli.retires == (copie,)


def test_une_synchronisation_en_echec_est_synchronisation(memoire, espion_os):
    copie = poser_souvenir(memoire)
    journalise = []

    def fsync(fd):
        if journalise:
            raise OSError(errno.EIO, "Input/output error")
        return os.fsync(fd)

    espion_os.fsync = fsync
    erreur = refus(memoire, journaliser=lambda: journalise.append(1))
    assert erreur.code is CodeOubli.SYNCHRONISATION
    assert erreur.errno == errno.EIO
    assert erreur.oubli.retires == (copie,)
    assert "Input/output" not in texte_exc(erreur)


def test_une_memoire_renommee_pendant_l_oubli_est_memoire_retiree(memoire, tmp_path):
    poser_souvenir(memoire)
    ailleurs = tmp_path / "ailleurs"
    j = Journaliser(memoire, lambda: os.rename(memoire, ailleurs))
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.MEMOIRE_RETIREE
    assert erreur.oubli is not None
    assert str(tmp_path) not in texte_exc(erreur)


def test_une_memoire_remplacee_pendant_l_oubli_est_memoire_retiree(memoire, tmp_path):
    poser_souvenir(memoire)

    def remplacer():
        os.rename(memoire, tmp_path / "ailleurs")
        memoire.mkdir(mode=0o700)

    erreur = refus(memoire, journaliser=Journaliser(memoire, remplacer))
    assert erreur.code is CodeOubli.MEMOIRE_RETIREE
    assert erreur.oubli is not None
    assert os.listdir(memoire) == []


# --- Commande ---------------------------------------------------------------------------------


@pytest.fixture
def journal(tmp_path, journal_prive):
    rep = tmp_path / "journal"
    rep.mkdir(mode=0o700)
    journal_prive(rep)
    return rep


@pytest.fixture
def append_only(monkeypatch):
    """`sophia.oubli` ecrit au journal par le vrai `journal.ecrire`, l'attribut
    append-only seul injecte (seul root le pose)."""

    def ecrire(rep, entree):
        return ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)

    monkeypatch.setattr(commande, "ecrire", ecrire)
    return ecrire


def argv(memoire: Path, journal: Path, session: str = S) -> list[str]:
    return ["--memoire", str(memoire), "--journal", str(journal), "--", session]


def lancer(capfd, arguments, **options) -> tuple[int, str, str]:
    capfd.readouterr()
    code = commande.main(arguments, **options)
    sortie = capfd.readouterr()
    return code, sortie.out, sortie.err


def lignes(journal: Path) -> list[bytes]:
    return (journal / FICHIER).read_bytes().splitlines()


def propre(err: str, tmp_path: Path, session: str = S) -> None:
    """stderr : jamais un chemin, ni la session recue."""
    assert str(tmp_path) not in err
    assert "/" not in err
    assert session not in err


def test_commande_oublie_toutes_les_copies_code_zero(
    memoire, journal, append_only, capfd, tmp_path
):
    autour = voisins(memoire)
    copies = sorted(
        [poser_souvenir(memoire, date=DATE_2), poser_souvenir(memoire, date=DATE_1)]
    )
    code, out, err = lancer(
        capfd, argv(memoire, journal), horodater=lambda: "2001-02-03T04:05:06Z"
    )
    assert code == commande.Sortie.OUBLIE == 0
    assert out == "".join(f"oublie {c}\n" for c in copies)
    assert err == ""
    assert set(os.listdir(memoire)) == autour
    (ligne,) = lignes(journal)
    assert verifier_chaine(journal / FICHIER) == 1
    donnees = json.loads(ligne)
    assert donnees == {
        "v": 3,
        "t": "2001-02-03T04:05:06Z",
        "prec": "0" * 64,
        "evenement": "oubli",
        "session": S,
        "principal": "-",
        "appelant": "-",
        "outil": "-",
        "classe": "sans_objet",
        "verdict": "constate",
        "motif": "-",
        "erreur": "-",
        "mode": "-",
        "empreinte_entree": "-",
        "tool_use_id": "-",
    }
    # Ni contenu, ni date du souvenir, ni nom de fichier.
    texte = ligne.decode()
    for interdit in (DATE_1, DATE_2, ".json", "courges", "compost", "semis", "jardin"):
        assert interdit not in texte


def test_horloge_la_ligne_d_oubli_porte_la_valeur_de_horodater_et_le_defaut_la_grammaire(
    memoire, journal, append_only, capfd
):
    poser_souvenir(memoire)
    lancer(capfd, argv(memoire, journal), horodater=lambda: "2001-02-03T04:05:06Z")
    poser_souvenir(memoire)
    code, _, _ = lancer(capfd, argv(memoire, journal))
    assert code == 0
    premiere, seconde = (json.loads(x) for x in lignes(journal))
    assert premiere["t"] == "2001-02-03T04:05:06Z"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", seconde["t"])


LIGNE_NON_CONSTRUITE = "ligne d'oubli non construite, rien n'est journalise ni retire"


def _leve(erreur):
    def horodater():
        raise erreur

    return horodater


@pytest.mark.parametrize(
    "horloge",
    [
        lambda: "hier",
        lambda: "",
        lambda: "2001-02-03T04:05:06",
        lambda: "2001-02-03T04:05:06Z\n",
        lambda: 20010203040506,
        lambda: None,
        _leve(OSError(5, "horloge du banc")),
        _leve(ValueError("horloge")),
    ],
    ids=[
        "hors",
        "vide",
        "sans_z",
        "saut_de_ligne",
        "int",
        "none",
        "oserror",
        "valueerror",
    ],
)
def test_horloge_en_panne_ou_hors_grammaire_ligne_non_construite_rien_journalise_ni_retire(
    memoire, journal, append_only, capfd, horloge
):
    voisins(memoire)
    copies = poser_souvenir(memoire)
    avant = instantane(memoire)
    code, out, err = lancer(capfd, argv(memoire, journal), horodater=horloge)
    assert code == commande.Sortie.REFUS
    assert out == ""
    assert LIGNE_NON_CONSTRUITE in err
    assert "a pu" not in err
    assert instantane(memoire) == avant
    assert copies in os.listdir(memoire)
    assert (journal / FICHIER).read_bytes() == b""


def test_horloge_une_interruption_n_est_pas_la_ligne_non_construite(
    memoire, journal, append_only, capfd
):
    # Pas une `Exception` : elle traverse le message precis, le message generique
    # (l'oubli « a pu » etre journalise) reste celui des interruptions.
    voisins(memoire)
    poser_souvenir(memoire)
    code, out, err = lancer(
        capfd, argv(memoire, journal), horodater=_leve(KeyboardInterrupt())
    )
    assert code == commande.Sortie.REFUS
    assert out == ""
    assert LIGNE_NON_CONSTRUITE not in err
    assert "a pu" in err


# V0-3d2a (decisions Q1 et Q3) : sans copie, un identifiant du moteur est journalise
# (code 3), toute autre session est un argument invalide (2), rien journalise.
def test_commande_sans_copie_code_trois_et_une_ligne_d_oubli(
    memoire, journal, append_only, capfd, tmp_path
):
    voisins(memoire)
    avant = instantane(memoire)
    code, out, err = lancer(capfd, argv(memoire, journal, U))
    assert code == commande.Sortie.ABSENT == 3
    assert (out, err) == ("", ABSENT_MSG)
    (ligne,) = lignes(journal)
    donnees = json.loads(ligne)
    assert (donnees["evenement"], donnees["session"]) == ("oubli", U)
    assert verifier_chaine(journal / FICHIER) == 1
    assert instantane(memoire) == avant
    propre(err, tmp_path, U)


def test_commande_sans_copie_non_uuid_code_deux_rien_journalise(
    memoire, journal, append_only, capfd
):
    voisins(memoire)  # dont une copie d'AUTRE, dont S est un prefixe
    avant = instantane(memoire)
    assert lancer(capfd, argv(memoire, journal)) == (2, "", ARGUMENTS_ABSENT)
    assert (journal / FICHIER).read_bytes() == b""
    assert instantane(memoire) == avant


@pytest.mark.parametrize(
    ("session", "attendu"),
    [(U, (3, "", ABSENT_MSG)), (S, (2, "", ARGUMENTS_ABSENT))],
    ids=["uuid", "non-uuid"],
)
def test_commande_relancee_apres_succes(
    memoire, journal, append_only, capfd, session, attendu
):
    poser_souvenir(memoire, session=session)
    assert lancer(capfd, argv(memoire, journal, session))[0] == 0
    assert lancer(capfd, argv(memoire, journal, session)) == attendu
    # Un identifiant du moteur : une nouvelle ligne (oubli anticipe redit) ; sinon
    # rien de plus.
    assert len(lignes(journal)) == (2 if session == U else 1)


def test_commande_sans_double_tiret_accepte_la_session(
    memoire, journal, append_only, capfd
):
    copie = poser_souvenir(memoire)
    arguments = argv(memoire, journal)
    arguments.remove("--")
    assert lancer(capfd, arguments) == (0, f"oublie {copie}\n", "")


MARQUEUR = "marqueur-argv-0f2"


def _argv_invalides(memoire: Path, journal: Path) -> dict[str, list[str]]:
    base = argv(memoire, journal)
    valeurs = {"--memoire": str(memoire), "--journal": str(journal)}
    cas = {}
    for option, valeur in valeurs.items():
        i = base.index(option)
        cas[f"{option}-manquante"] = base[:i] + base[i + 2 :]
        cas[f"{option}-repetee"] = [option, valeur] + base
        vide = list(base)
        vide[i + 1] = ""
        cas[f"{option}-vide"] = vide
        relative = list(base)
        relative[i + 1] = f"relatif/{MARQUEUR}"
        cas[f"{option}-relative"] = relative
        abregee = list(base)
        abregee[i] = option[:-3]
        cas[f"{option}-abregee"] = abregee
    for forme in ("-h", "--help"):
        cas[forme] = [forme] + base
    cas["inconnue"] = ["--inconnue", f"/{MARQUEUR}"] + base
    cas["deux-sessions"] = base + [S]
    cas["sans-session"] = base[:-2]
    cas["aucun"] = []
    for nom_cas, session in {
        "majuscule": "5E55A0",
        "souligne": "5e55_a0",
        "trop-longue": "a" * 65,
        "vide": "",
        "tiret-initial": "-5e55",
        "marqueur": MARQUEUR,
        "chemin": "../5e55",
        "espace": "5e55 a0",
    }.items():
        cas[f"session-{nom_cas}"] = argv(memoire, journal, session)
    return cas


@pytest.mark.parametrize(
    "cas",
    sorted(_argv_invalides(Path("/m"), Path("/j"))),
)
def test_commande_arguments_invalides_code_deux_sans_rien_toucher(
    memoire, journal, append_only, capfd, tmp_path, cas
):
    poser_souvenir(memoire)
    avant = instantane(memoire)
    code, out, err = lancer(capfd, _argv_invalides(memoire, journal)[cas])
    assert code == commande.Sortie.ARGUMENTS == 2
    assert (out, err) == ("", ARGUMENTS)
    assert instantane(memoire) == avant
    assert (journal / FICHIER).read_bytes() == b""


def test_commande_lien_dur_code_un_et_message_dedie(
    memoire, journal, append_only, capfd, tmp_path
):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert code == 1
    assert out == f"oublie {copie}\n"
    assert err == AVERT.format(1) + (
        PREFIXE + "oubli journalise, 1 copie(s) retiree(s), mais 1 avai(en)t un "
        "autre lien dur : le contenu survit sous un autre nom\n"
    )
    assert os.listdir(memoire) == []
    assert (tmp_path / "ailleurs").exists()
    assert len(lignes(journal)) == 1


def test_commande_copie_non_retirable_code_un_rien_journalise_ni_retire(
    memoire, journal, append_only, capfd, tmp_path
):
    copie = poser_souvenir(memoire)
    (memoire / nom(DATE_2)).mkdir()
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "type, rien n'est journalise ni retire\n"
    assert copie in os.listdir(memoire)
    assert (journal / FICHIER).read_bytes() == b""


@pytest.mark.parametrize(
    ("etat", "attendu"),
    [("absente", "memoire_absente"), ("ouverte", "memoire"), ("lien", "memoire")],
)
def test_commande_memoire_refusee_code_un_rien_journalise(
    memoire, journal, append_only, capfd, tmp_path, etat, attendu
):
    poser_souvenir(memoire)
    cible = memoire
    if etat == "absente":
        cible = tmp_path / "absente"
    elif etat == "ouverte":
        memoire.chmod(0o755)
    else:
        cible = tmp_path / "lien"
        cible.symlink_to(memoire)
    code, out, err = lancer(capfd, argv(cible, journal))
    assert (code, out) == (1, "")
    assert err == PREFIXE + f"{attendu}, rien n'est journalise ni retire\n"
    assert (journal / FICHIER).read_bytes() == b""
    propre(err, tmp_path)


def test_commande_trop_d_entrees_code_un(
    memoire, journal, append_only, capfd, tmp_path
):
    poser_souvenir(memoire)
    _peupler(memoire, MAX_ENTREES)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "trop_entrees, rien n'est journalise ni retire\n"
    assert (journal / FICHIER).read_bytes() == b""


@pytest.mark.parametrize("panne", ["sans-append", "absent", "mode-0644", "rep-ouvert"])
def test_commande_journal_indisponible_ne_retire_rien(
    memoire, journal, capfd, tmp_path, panne, append_only, monkeypatch
):
    copies = {poser_souvenir(memoire), poser_souvenir(memoire, date=DATE_2)}
    if panne == "sans-append":
        # La lecture reelle de l'attribut : un fichier de banc ne le porte pas.
        monkeypatch.setattr(commande, "ecrire", ecrire_journal)
    elif panne == "absent":
        (journal / FICHIER).unlink()
    elif panne == "mode-0644":
        (journal / FICHIER).chmod(0o644)
    else:
        journal.chmod(0o755)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out, err) == (1, "", INDISPONIBLE)
    assert set(os.listdir(memoire)) == copies


@pytest.mark.skipif(os.geteuid() == 0, reason="root passe outre les droits")
def test_commande_retrait_en_echec_dit_journalise_non_retire_puis_relance(
    memoire, journal, capfd, tmp_path, monkeypatch
):
    copie = poser_souvenir(memoire)

    def ecrire_puis_fermer(rep, entree):
        ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)
        memoire.chmod(0o500)

    monkeypatch.setattr(commande, "ecrire", ecrire_puis_fermer)
    try:
        code, out, err = lancer(capfd, argv(memoire, journal))
    finally:
        memoire.chmod(0o700)
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE
        + "non_retire EACCES, oubli journalise, 0 copie(s) retiree(s), relancer\n"
    )
    assert "Permission denied" not in err
    propre(err, tmp_path)
    assert os.listdir(memoire) == [copie]
    assert len(lignes(journal)) == 1
    # Relancer : seconde ligne `oubli`, puis 0.
    monkeypatch.setattr(
        commande,
        "ecrire",
        lambda rep, entree: ecrire_journal(
            rep, entree, lire_attributs=lambda fd: FS_APPEND_FL
        ),
    )
    assert lancer(capfd, argv(memoire, journal)) == (0, f"oublie {copie}\n", "")
    assert len(lignes(journal)) == 2
    assert verifier_chaine(journal / FICHIER) == 2


def test_commande_retrait_partiel_liste_ce_qui_est_retire(
    memoire, journal, append_only, capfd, tmp_path, espion_os
):
    premiere = poser_souvenir(memoire, date=DATE_1)
    seconde = poser_souvenir(memoire, date=DATE_2)

    def unlink(chemin, *a, **k):
        if os.fspath(chemin).endswith(premiere):
            raise PermissionError(errno.EPERM, "Operation not permitted", premiere)
        return os.unlink(chemin, *a, **k)

    espion_os.unlink = unlink
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, f"oublie {seconde}\n")
    assert err == (
        PREFIXE
        + "non_retire EPERM, oubli journalise, 1 copie(s) retiree(s), relancer\n"
    )
    assert "not permitted" not in err


def test_commande_copie_reapparue(memoire, journal, capfd, tmp_path, monkeypatch):
    copie = poser_souvenir(memoire)

    def ecrire_puis_deposer(rep, entree):
        ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)
        deposer(memoire, nom(DATE_2))

    monkeypatch.setattr(commande, "ecrire", ecrire_puis_deposer)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, f"oublie {copie}\n")
    assert err == (
        PREFIXE + "reapparu, oubli journalise, 1 copie(s) retiree(s), relancer\n"
    )
    assert len(lignes(journal)) == 1


def test_commande_memoire_retiree(memoire, journal, capfd, tmp_path, monkeypatch):
    copie = poser_souvenir(memoire)

    def ecrire_puis_renommer(rep, entree):
        ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)
        os.rename(memoire, tmp_path / "ailleurs")

    monkeypatch.setattr(commande, "ecrire", ecrire_puis_renommer)
    code, out, err = lancer(capfd, argv(memoire, journal))
    # Le retrait se fait par le repertoire ouvert : la copie est retiree du
    # repertoire deplace, et la commande le dit, puis refuse.
    assert (code, out) == (1, f"oublie {copie}\n")
    assert err == (
        PREFIXE + "memoire_retiree, oubli journalise, 1 copie(s) retiree(s), relancer\n"
    )
    assert os.listdir(tmp_path / "ailleurs") == []
    propre(err, tmp_path)


def test_commande_synchronisation_en_echec(
    memoire, journal, append_only, capfd, tmp_path, espion_os
):
    copie = poser_souvenir(memoire)
    appels = []

    def fsync(fd):
        appels.append(fd)
        if (journal / FICHIER).stat().st_size:
            raise OSError(errno.EIO, "Input/output error")
        return os.fsync(fd)

    espion_os.fsync = fsync
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, f"oublie {copie}\n")
    assert err == (
        PREFIXE + "synchronisation EIO, oubli journalise, 1 copie(s) retiree(s), "
        "relancer\n"
    )


# --- Le script ------------------------------------------------------------------------------


def test_le_projet_expose_sophia_oublier_par_le_point_d_entree():
    from importlib.metadata import entry_points

    projet = tomllib.loads((RACINE_DEPOT / "pyproject.toml").read_text())
    assert projet["project"]["scripts"]["sophia-oublier"] == (
        "sophia.oubli:point_d_entree"
    )
    (script,) = entry_points(group="console_scripts", name="sophia-oublier")
    assert script.value == "sophia.oubli:point_d_entree"
    assert script.load() is commande.point_d_entree


def _processus(tmp_path, arguments):
    # Le point d'entree reel, dans un processus a part : codes de sortie du systeme.
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from sophia.oubli import point_d_entree; point_d_entree()",
            *arguments,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


# Le point d'entree reel, le nom `ecrire` remplace comme dans `append_only` : seul
# root pose l'attribut append-only, et le code 3 exige maintenant une ligne ecrite.
_AJOUT_SEUL = (
    "from sophia import oubli, journal; "
    "oubli.ecrire = lambda r, e: journal.ecrire("
    "r, e, lire_attributs=lambda fd: journal.FS_APPEND_FL); "
    "oubli.point_d_entree()"
)


def test_le_processus_rend_deux_trois_et_un_par_son_code_de_sortie(
    memoire, journal, tmp_path
):
    fini = _processus(tmp_path, argv(memoire, journal, "5E55"))
    assert (fini.returncode, fini.stdout, fini.stderr) == (2, "", ARGUMENTS)
    # Sans copie, pas un identifiant du moteur : 2 (decision Q3).
    fini = _processus(tmp_path, argv(memoire, journal))
    assert (fini.returncode, fini.stdout, fini.stderr) == (2, "", ARGUMENTS_ABSENT)
    assert (journal / FICHIER).read_bytes() == b""
    # Sans copie, identifiant du moteur : 3, une ligne (decision Q1).
    fini = subprocess.run(
        [sys.executable, "-c", _AJOUT_SEUL, *argv(memoire, journal, U)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (fini.returncode, fini.stdout, fini.stderr) == (3, "", ABSENT_MSG)
    assert len(lignes(journal)) == 1
    copie = poser_souvenir(memoire)
    # Journal reel sans attribut append-only : indisponible, rien retire.
    fini = _processus(tmp_path, argv(memoire, journal))
    assert (fini.returncode, fini.stdout, fini.stderr) == (1, "", INDISPONIBLE)
    assert os.listdir(memoire) == [copie]


# --- Correctifs V0-3f2 : alertes cumulees, liens entre copies, sortie, pannes --------


def _stdout_en_panne(monkeypatch, erreur):
    """`_annoncer` (ecriture sur le descripteur 1) leve `erreur` : couplage au nom
    importe dans `sophia.oubli`, comme `ecrire` ; fermer le vrai descripteur 1
    casserait la capture du banc."""

    def annoncer(texte):
        raise erreur

    monkeypatch.setattr(commande, "_annoncer", annoncer)


def _unlink_refuse(espion_os, nom_refuse):
    def unlink(chemin, *a, **k):
        if os.fspath(chemin).endswith(nom_refuse):
            raise PermissionError(errno.EPERM, "Operation not permitted", nom_refuse)
        return os.unlink(chemin, *a, **k)

    espion_os.unlink = unlink


def _lien_dur_et_refus(memoire, tmp_path, espion_os):
    """A (lien dur hors memoire) retiree, B refusee (EPERM) : refus apres la ligne."""
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.link(memoire / a, tmp_path / "ailleurs")
    _unlink_refuse(espion_os, b)
    return a, b


def test_s2_lib_refus_apres_la_ligne_garde_les_autres_liens(
    memoire, tmp_path, espion_os
):
    a, _ = _lien_dur_et_refus(memoire, tmp_path, espion_os)
    erreur = refus(memoire)
    assert erreur.code is CodeOubli.NON_RETIRE
    assert erreur.oubli.retires == (a,)
    assert erreur.oubli.autres_liens == (a,)


def test_s2_commande_refus_et_lien_dur_l_avertissement_est_dans_le_refus(
    memoire, journal, append_only, capfd, tmp_path, espion_os
):
    a, _ = _lien_dur_et_refus(memoire, tmp_path, espion_os)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, f"oublie {a}\n")
    assert err == AVERT.format(1) + (
        PREFIXE
        + "non_retire EPERM, oubli journalise, 1 copie(s) retiree(s)"
        + LIEN.format(1)
        + ", relancer\n"
    )
    propre(err, tmp_path)
    assert (tmp_path / "ailleurs").exists()


def test_s2_commande_stdout_rompu_et_lien_dur_disent_les_deux(
    memoire, journal, append_only, capfd, tmp_path, monkeypatch
):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")
    _stdout_en_panne(monkeypatch, OSError(errno.EBADF, "Bad file descriptor"))
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == AVERT.format(1) + (
        PREFIXE
        + "oubli journalise, 1 copie(s) retiree(s), "
        + "noms non listes : sortie standard indisponible"
        + LIEN.format(1)
        + "\n"
    )
    assert os.listdir(memoire) == []


def test_s2_commande_refus_et_lien_dur_et_stdout_rompu_cumulent_tout(
    memoire, journal, append_only, capfd, tmp_path, espion_os, monkeypatch
):
    _lien_dur_et_refus(memoire, tmp_path, espion_os)
    _stdout_en_panne(monkeypatch, OSError(errno.EBADF, "Bad file descriptor"))
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == AVERT.format(1) + (
        PREFIXE
        + "non_retire EPERM, oubli journalise, 1 copie(s) retiree(s), "
        + "noms non listes : sortie standard indisponible"
        + LIEN.format(1)
        + ", relancer\n"
    )


# S1 : messages exacts. Le texte complet est le contrat ; INDISPONIBLE est teste par
# les bancs de journal (sans +a, absent, 0644, repertoire ouvert, processus).


def test_s1_journal_indisponible_dit_que_la_ligne_peut_etre_ecrite(
    memoire, journal, capfd, monkeypatch
):
    copie = poser_souvenir(memoire)

    def indisponible(rep, entree):
        raise JournalIndisponible()

    monkeypatch.setattr(commande, "ecrire", indisponible)
    assert lancer(capfd, argv(memoire, journal)) == (1, "", INDISPONIBLE)
    assert os.listdir(memoire) == [copie]
    assert INDISPONIBLE.endswith("peut etre ecrite\n")


def test_s1_interruption_dit_que_des_copies_ont_pu_etre_retirees(
    memoire, journal, capfd, monkeypatch
):
    poser_souvenir(memoire)

    def interrompu(rep, entree):
        raise KeyboardInterrupt

    monkeypatch.setattr(commande, "ecrire", interrompu)
    assert lancer(capfd, argv(memoire, journal)) == (1, "", INTERROMPU)


def test_s5_interruption_apres_la_ligne_pendant_le_retrait_est_interrompu(
    memoire, journal, append_only, capfd, espion_os
):
    copie = poser_souvenir(memoire)

    def unlink(chemin, *a, **k):
        raise KeyboardInterrupt

    espion_os.unlink = unlink
    assert lancer(capfd, argv(memoire, journal)) == (1, "", INTERROMPU)
    assert len(lignes(journal)) == 1
    assert os.listdir(memoire) == [copie]


def test_s5_une_exception_imprevue_est_interrompu_sans_trace(
    memoire, journal, append_only, capfd, monkeypatch, tmp_path
):
    poser_souvenir(memoire)

    def imprevu(*a, **k):
        raise RuntimeError(str(tmp_path))

    monkeypatch.setattr(commande, "oublier_souvenir", imprevu)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out, err) == (1, "", INTERROMPU)
    propre(err, tmp_path)


# S3 : signal pendant l'ecriture stdout, distinct d'un echec d'ecriture.


def test_s3_signal_pendant_stdout_apres_succes_dit_interrompue(
    memoire, journal, append_only, capfd, monkeypatch
):
    copie = poser_souvenir(memoire)
    _stdout_en_panne(monkeypatch, KeyboardInterrupt())
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE
        + "oubli journalise, 1 copie(s) retiree(s), "
        + "noms peut-etre listes : sortie standard interrompue\n"
    )
    assert "indisponible" not in err
    assert copie not in os.listdir(memoire)


def test_s3_signal_pendant_stdout_apres_refus_dit_interrompue_et_relancer(
    memoire, journal, append_only, capfd, espion_os, monkeypatch
):
    poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    _unlink_refuse(espion_os, b)
    _stdout_en_panne(monkeypatch, KeyboardInterrupt())
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE
        + "non_retire EPERM, oubli journalise, 1 copie(s) retiree(s), "
        + "noms peut-etre listes : sortie standard interrompue, relancer\n"
    )


def _ecrire_puis_interrompre(monkeypatch):
    reel = os.write

    def ecrire(fd, donnees):
        n = reel(fd, donnees)
        if fd == 1:
            assert n == len(donnees)
            raise KeyboardInterrupt
        return n

    monkeypatch.setattr(os, "write", ecrire)


def test_j_interruption_apres_ecriture_complete_apres_succes_dit_peut_etre_listes(
    memoire, journal, append_only, capfd, monkeypatch
):
    copie = poser_souvenir(memoire)
    _ecrire_puis_interrompre(monkeypatch)
    code, out, err = lancer(capfd, argv(memoire, journal))
    monkeypatch.undo()
    assert code == 1
    assert out == f"oublie {copie}\n"  # le nom est bien sorti en entier
    assert err == (
        PREFIXE
        + "oubli journalise, 1 copie(s) retiree(s), "
        + "noms peut-etre listes : sortie standard interrompue\n"
    )


def test_j_interruption_apres_ecriture_complete_apres_refus_dit_peut_etre_listes(
    memoire, journal, append_only, capfd, espion_os, monkeypatch
):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    _unlink_refuse(espion_os, b)
    _ecrire_puis_interrompre(monkeypatch)
    code, out, err = lancer(capfd, argv(memoire, journal))
    monkeypatch.undo()
    assert code == 1
    assert out == f"oublie {a}\n"
    assert err == (
        PREFIXE
        + "non_retire EPERM, oubli journalise, 1 copie(s) retiree(s), "
        + "noms peut-etre listes : sortie standard interrompue, relancer\n"
    )


def test_s3_echec_d_ecriture_apres_refus_dit_indisponible_et_relancer(
    memoire, journal, append_only, capfd, espion_os, monkeypatch
):
    poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    _unlink_refuse(espion_os, b)
    _stdout_en_panne(monkeypatch, OSError(errno.EBADF, "Bad file descriptor"))
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE
        + "non_retire EPERM, oubli journalise, 1 copie(s) retiree(s), "
        + "noms non listes : sortie standard indisponible, relancer\n"
    )


@pytest.mark.parametrize(
    "erreur",
    [
        OSError(errno.EBADF, "Bad file descriptor"),
        BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable"),
        OSError(errno.EPIPE, "Broken pipe"),
    ],
    ids=["EBADF", "EAGAIN", "EPIPE"],
)
def test_s5_stdout_en_echec_est_indisponible_code_un(
    memoire, journal, append_only, capfd, monkeypatch, tmp_path, erreur
):
    poser_souvenir(memoire)
    _stdout_en_panne(monkeypatch, erreur)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE
        + "oubli journalise, 1 copie(s) retiree(s), "
        + "noms non listes : sortie standard indisponible\n"
    )
    propre(err, tmp_path)
    assert "unavailable" not in err and "Bad file" not in err
    assert os.listdir(memoire) == []
    assert len(lignes(journal)) == 1


# S4 : liens entre copies de la meme session.


def test_s4_deux_copies_liees_entre_elles_ne_sont_pas_un_autre_lien(memoire):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.unlink(memoire / b)
    os.link(memoire / a, memoire / b)
    assert os.stat(memoire / a).st_nlink == 2
    resultat = oublier(memoire)
    assert sorted(resultat.retires) == sorted([a, b])
    assert resultat.autres_liens == ()
    assert os.listdir(memoire) == []


def test_s4_commande_deux_copies_liees_code_zero_sans_alarme(
    memoire, journal, append_only, capfd, tmp_path
):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.unlink(memoire / b)
    os.link(memoire / a, memoire / b)
    assert lancer(capfd, argv(memoire, journal)) == (
        0,
        f"oublie {a}\noublie {b}\n",
        "",
    )


def test_s4_copie_liee_a_un_nom_hors_memoire_de_la_session_donne_l_alarme(memoire):
    a = poser_souvenir(memoire)
    voisin = f"{DATE_1}_{S}.json.tmp"  # nom hors grammaire : jamais touche
    os.link(memoire / a, memoire / voisin)
    resultat = oublier(memoire)
    assert resultat.retires == (a,)
    assert resultat.autres_liens == (a,)
    assert os.listdir(memoire) == [voisin]


def test_s4_deux_copies_liees_plus_un_lien_exterieur_donne_une_seule_entree(
    memoire, tmp_path
):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.unlink(memoire / b)
    os.link(memoire / a, memoire / b)
    os.link(memoire / a, tmp_path / "ailleurs")
    resultat = oublier(memoire)
    assert sorted(resultat.retires) == sorted([a, b])
    assert resultat.autres_liens == (min(a, b),)


def test_s4_deux_fichiers_distincts_a_lien_exterieur_donnent_deux_entrees(
    memoire, tmp_path
):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.link(memoire / a, tmp_path / "x")
    os.link(memoire / b, tmp_path / "y")
    resultat = oublier(memoire)
    assert sorted(resultat.autres_liens) == sorted([a, b])


def test_s4_commande_message_compte_les_fichiers_pas_les_noms(
    memoire, journal, append_only, capfd, tmp_path
):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.unlink(memoire / b)
    os.link(memoire / a, memoire / b)
    os.link(memoire / a, tmp_path / "ailleurs")
    code, _, err = lancer(capfd, argv(memoire, journal))
    assert code == 1
    assert (
        err
        == AVERT.format(1)
        + PREFIXE
        + "oubli journalise, 2 copie(s) retiree(s)"
        + LIEN.format(1)
        + "\n"
    )


# S5 : MEMOIRE_PANNE (listage), avant et apres la ligne.


def test_s5_listage_en_panne_avant_la_ligne_est_memoire_panne_sans_journaliser(
    memoire, espion_os
):
    poser_souvenir(memoire)

    def scandir(*a, **k):
        raise OSError(errno.EIO, "Input/output error")

    espion_os.scandir = scandir
    j = Journaliser(memoire)
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.MEMOIRE_PANNE
    assert erreur.errno == errno.EIO
    assert erreur.oubli is None
    assert j.appels == 0
    assert "Input/output" not in texte_exc(erreur)


def test_s5_stat_en_panne_avant_la_ligne_est_memoire_panne_sans_journaliser(
    memoire, espion_os
):
    poser_souvenir(memoire)

    def stat_(chemin, *a, **k):
        if "dir_fd" in k:
            raise PermissionError(errno.EACCES, "Permission denied")
        return os.stat(chemin, *a, **k)

    espion_os.stat = stat_
    j = Journaliser(memoire)
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.MEMOIRE_PANNE
    assert erreur.errno == errno.EACCES
    assert erreur.oubli is None
    assert j.appels == 0


def test_s5_listage_en_panne_apres_les_retraits_est_memoire_panne_avec_oubli(
    memoire, espion_os
):
    copie = poser_souvenir(memoire)
    journalise = []

    def scandir(*a, **k):
        if journalise:
            raise OSError(errno.EIO, "Input/output error")
        return os.scandir(*a, **k)

    espion_os.scandir = scandir
    erreur = refus(memoire, journaliser=lambda: journalise.append(1))
    assert erreur.code is CodeOubli.MEMOIRE_PANNE
    assert erreur.errno == errno.EIO
    assert erreur.oubli.retires == (copie,)
    assert os.listdir(memoire) == []


def test_s5_commande_listage_en_panne_apres_la_ligne(
    memoire, journal, capfd, tmp_path, monkeypatch, espion_os
):
    copie = poser_souvenir(memoire)

    def ecrire_et_casser(rep, entree):
        ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)

        def scandir(*a, **k):
            raise OSError(errno.EIO, "Input/output error")

        espion_os.scandir = scandir

    monkeypatch.setattr(commande, "ecrire", ecrire_et_casser)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, f"oublie {copie}\n")
    assert err == (
        PREFIXE
        + "memoire_panne EIO, oubli journalise, 1 copie(s) retiree(s), relancer\n"
    )
    propre(err, tmp_path)
    assert len(lignes(journal)) == 1


def test_s5_commande_listage_en_panne_avant_la_ligne_rien_journalise(
    memoire, journal, append_only, capfd, tmp_path, espion_os
):
    copie = poser_souvenir(memoire)

    def scandir(*a, **k):
        raise OSError(errno.EIO, "Input/output error")

    espion_os.scandir = scandir
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "memoire_panne EIO, rien n'est journalise ni retire\n"
    assert lignes(journal) == []
    assert os.listdir(memoire) == [copie]


# --- Correctifs hostile 1 : avertissement avant la ligne (H1), MODE (H2) ---------------------


def _appeler_avec_espion(memoire, *, prevenir_leve=None):
    """`prevenir` et `journaliser` espions sur un journal d'evenements commun :
    l'ordre des appels est l'observation."""
    evenements: list = []

    def prevenir(noms):
        evenements.append(("prevenir", tuple(noms), set(os.listdir(memoire))))
        if prevenir_leve is not None:
            raise prevenir_leve

    def journaliser():
        evenements.append(("journaliser",))

    return evenements, prevenir, journaliser


def test_h1_prevenir_est_appele_avant_journaliser_quand_un_autre_lien_dur_existe(
    memoire, tmp_path
):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")
    evenements, prevenir, journaliser = _appeler_avec_espion(memoire)
    resultat = oublier_souvenir(memoire, S, journaliser=journaliser, prevenir=prevenir)
    assert [e[0] for e in evenements] == ["prevenir", "journaliser"]
    assert evenements[0][1] == (copie,)
    assert evenements[0][2] == {copie}  # rien n'est encore retire
    assert resultat.autres_liens == (copie,)
    assert os.listdir(memoire) == []


def test_h1_prevenir_n_est_jamais_appele_sans_lien_dur_exterieur(memoire):
    poser_souvenir(memoire)
    poser_souvenir(memoire, date=DATE_2)
    evenements, prevenir, journaliser = _appeler_avec_espion(memoire)
    oublier_souvenir(memoire, S, journaliser=journaliser, prevenir=prevenir)
    assert evenements == [("journaliser",)]


def test_h1_deux_copies_de_la_session_liees_entre_elles_ne_previennent_pas(memoire):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.unlink(memoire / b)
    os.link(memoire / a, memoire / b)
    evenements, prevenir, journaliser = _appeler_avec_espion(memoire)
    resultat = oublier_souvenir(memoire, S, journaliser=journaliser, prevenir=prevenir)
    assert evenements == [("journaliser",)]
    assert resultat.autres_liens == ()


def test_h1_prevenir_est_facultatif(memoire, tmp_path):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")
    assert oublier(memoire).autres_liens == (copie,)


def test_h1_une_exception_de_prevenir_traverse_avant_la_ligne(memoire, tmp_path):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")
    evenements, prevenir, journaliser = _appeler_avec_espion(
        memoire, prevenir_leve=RuntimeError("panne")
    )
    with pytest.raises(RuntimeError):
        oublier_souvenir(memoire, S, journaliser=journaliser, prevenir=prevenir)
    assert [e[0] for e in evenements] == ["prevenir"]
    assert os.listdir(memoire) == [copie]


def test_h1_commande_avertissement_exact_puis_message_final(
    memoire, journal, append_only, capfd, tmp_path
):
    a = poser_souvenir(memoire, date=DATE_1)
    b = poser_souvenir(memoire, date=DATE_2)
    os.link(memoire / a, tmp_path / "x")
    os.link(memoire / b, tmp_path / "y")
    code, _, err = lancer(capfd, argv(memoire, journal))
    assert code == 1
    lignes_err = err.splitlines(keepends=True)
    assert len(lignes_err) == 2
    assert lignes_err[0] == (
        "sophia-oublier : attention, 2 fichier(s) ont un autre lien dur : "
        "si l'oubli se poursuit, le contenu survit sous un autre nom\n"
    )
    assert lignes_err[1].startswith(PREFIXE + "oubli journalise, 2 copie(s) retiree(s)")
    propre(err, tmp_path)


def test_h1_commande_sans_lien_dur_n_avertit_pas(
    memoire, journal, append_only, capfd, tmp_path
):
    poser_souvenir(memoire)
    code, _, err = lancer(capfd, argv(memoire, journal))
    assert (code, err) == (0, "")


def test_h1_commande_avertissement_deja_sorti_si_le_journal_est_indisponible(
    memoire, journal, capfd, tmp_path, monkeypatch
):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")
    monkeypatch.setattr(commande, "ecrire", ecrire_journal)  # sans +a : indisponible
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == AVERT.format(1) + INDISPONIBLE
    assert os.listdir(memoire) == [copie]


def test_h1_commande_avertissement_deja_sorti_si_interruption_dans_journaliser(
    memoire, journal, capfd, tmp_path, monkeypatch
):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")

    def interrompu(rep, entree):
        raise KeyboardInterrupt

    monkeypatch.setattr(commande, "ecrire", interrompu)
    assert lancer(capfd, argv(memoire, journal)) == (
        1,
        "",
        AVERT.format(1) + INTERROMPU,
    )
    assert os.listdir(memoire) == [copie]


def test_h1_commande_avertissement_survit_a_une_interruption_apres_la_ligne(
    memoire, journal, append_only, capfd, tmp_path, espion_os
):
    copie = poser_souvenir(memoire)
    os.link(memoire / copie, tmp_path / "ailleurs")

    def unlink(chemin, *a, **k):
        raise KeyboardInterrupt

    espion_os.unlink = unlink
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == AVERT.format(1) + INTERROMPU
    assert len(lignes(journal)) == 1
    assert (tmp_path / "ailleurs").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root passe outre les droits")
@pytest.mark.parametrize(
    ("mode", "attendu"),
    [
        (0o500, CodeOubli.MODE),
        (0o300, CodeOubli.MEMOIRE_PANNE),
    ],  # 0300 : listage EACCES
)
def test_h2_lib_memoire_sans_w_ou_x_est_refusee_sans_journaliser(
    memoire, mode, attendu
):
    copie = poser_souvenir(memoire)
    memoire.chmod(mode)
    try:
        j = Journaliser(memoire)
        erreur = refus(memoire, journaliser=j)
        assert erreur.code is attendu
        assert erreur.oubli is None and j.appels == 0
    finally:
        memoire.chmod(0o700)
    assert os.listdir(memoire) == [copie]


def test_h2_mode_est_un_code_enumere():
    assert CodeOubli.MODE.value == "mode"
    assert CodeOubli("mode") is CodeOubli.MODE


@pytest.mark.skipif(os.geteuid() == 0, reason="root passe outre les droits")
@pytest.mark.parametrize(
    ("mode", "cause"), [(0o500, "mode"), (0o300, "memoire_panne EACCES")]
)
def test_h2_commande_memoire_sans_w_ou_x_code_un_sans_ligne_souvenir_intact(
    memoire, journal, append_only, capfd, tmp_path, mode, cause
):
    copie = poser_souvenir(memoire)
    memoire.chmod(mode)
    try:
        code, out, err = lancer(capfd, argv(memoire, journal))
    finally:
        memoire.chmod(0o700)
    assert (code, out) == (1, "")
    assert err == PREFIXE + cause + ", rien n'est journalise ni retire\n"
    assert (journal / FICHIER).read_bytes() == b""
    assert os.listdir(memoire) == [copie]
    releve = relire_souvenirs(memoire, maximum=16, aujourd_hui=Date(2003, 2, 2))
    assert [x.session for x in releve.souvenirs] == [S]
    propre(err, tmp_path)


# --- V0-3d2a : verrou de la memoire (`verrouiller_memoire`) ----------------------------
#
# Contrat : registre sophia-v0-3, « Cadrage expert V0-3d2 » §4 et « Implementation
# V0-3d2a / Contrat observable ». Le temps est injecte (`horloge`, `sommeil`) : aucune
# vraie attente de 10 s. Les autres porteurs du verrou sont un second descripteur du
# meme processus ou un `python -c` qui n'ouvre que la memoire sous `tmp_path`.


def fds() -> set[str]:
    """Descripteurs ouverts, sans celui que le listage de /proc ouvre pour lui-meme."""

    def ouvert(fd: str) -> bool:
        try:
            os.fstat(int(fd))
        except OSError:
            return False
        return True

    return {fd for fd in os.listdir("/proc/self/fd") if ouvert(fd)}


class Temps:
    """Horloge et sommeil injectes : le sommeil avance l'horloge (sauf `fixe`), et
    `rappel(n)` est appele apres le n-ieme sommeil (une course deterministe)."""

    def __init__(self, rappel=None, *, fixe=False, recule=False):
        self.t = 1000.0
        self.sommeils: list[float] = []
        self.rappel = rappel
        self.fixe = fixe
        self.recule = recule

    def horloge(self) -> float:
        return self.t

    def sommeil(self, duree: float) -> None:
        self.sommeils.append(duree)
        if len(self.sommeils) > 100_000:
            raise AssertionError("attente sans borne")
        if self.recule:
            self.t -= 5.0
        elif not self.fixe:
            self.t += duree
        if self.rappel is not None:
            self.rappel(len(self.sommeils))


def jamais(_duree):
    raise AssertionError("sommeil inattendu")


def occupee_par_un_autre(memoire: Path) -> bool:
    """Vrai si une seconde ouverture du repertoire ne prend pas le verrou exclusif."""
    fd = os.open(memoire, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def refus_verrou(memoire, fermes=(), **kw) -> VerrouRefuse:
    """Le refus, sans descripteur laisse ouvert (`fermes` : ceux que la course du
    banc ferme elle-meme pendant l'appel)."""
    kw.setdefault("sommeil", jamais)
    avant = fds() - {str(fd) for fd in fermes}
    with pytest.raises(VerrouRefuse) as info:
        verrouiller_memoire(memoire, **kw)
    assert fds() == avant
    erreur = info.value
    assert erreur.__cause__ is None and erreur.__context__ is None
    return erreur


def test_verrou_valeurs_par_defaut():
    assert ATTENTE_MEMOIRE_S == 10.0
    parametres = inspect.signature(verrouiller_memoire).parameters
    assert parametres["attente"].default == ATTENTE_MEMOIRE_S
    assert parametres["horloge"].default is time.monotonic
    assert parametres["sommeil"].default is time.sleep
    assert 0 < PAS_VERROU_MEMOIRE_S <= ATTENTE_MEMOIRE_S


def test_verrou_rend_un_descripteur_du_repertoire_cloexec_qui_le_tient(memoire):
    fd = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        etat = os.fstat(fd)
        assert stat.S_ISDIR(etat.st_mode)
        assert (etat.st_dev, etat.st_ino) == (
            memoire.stat().st_dev,
            memoire.stat().st_ino,
        )
        assert fcntl.fcntl(fd, fcntl.F_GETFD) & fcntl.FD_CLOEXEC
        # L'objet verrouille est le repertoire meme : aucun fichier n'y entre.
        assert occupee_par_un_autre(memoire)
        assert os.listdir(memoire) == []
    finally:
        os.close(fd)
    assert not occupee_par_un_autre(memoire)


def test_verrou_exclut_un_second_descripteur_puis_la_fermeture_le_libere(memoire):
    premier = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        assert refus_verrou(memoire, attente=0).code is CodeVerrou.OCCUPEE
    finally:
        os.close(premier)
    second = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    os.close(second)


PORTEUR = """
import os, sys
from pathlib import Path
from sophia.souvenirs import verrouiller_memoire
fd = verrouiller_memoire(Path(sys.argv[1]), attente=0)
os.write(1, b"pret\\n")
sys.stdin.read()
"""

ESSAYEUR = """
import os, sys
from pathlib import Path
from sophia.souvenirs import VerrouRefuse, verrouiller_memoire
try:
    os.close(verrouiller_memoire(Path(sys.argv[1]), attente=0))
except VerrouRefuse as refus:
    print(refus.code.value)
else:
    print("pris")
"""


def test_verrou_exclut_un_autre_processus_et_sa_mort_le_libere(memoire):
    porteur = subprocess.Popen(
        [sys.executable, "-c", PORTEUR, str(memoire)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert porteur.stdout.readline() == b"pret\n"
        assert refus_verrou(memoire, attente=0).code is CodeVerrou.OCCUPEE
        porteur.kill()  # mort du porteur, sans fermeture explicite
        porteur.wait(timeout=30)
        os.close(verrouiller_memoire(memoire, attente=0, sommeil=jamais))
    finally:
        if porteur.poll() is None:
            porteur.kill()
            porteur.wait(timeout=30)
        porteur.stdin.close()
        porteur.stdout.close()


def test_verrou_tenu_ici_est_refuse_a_un_autre_processus(memoire):
    def essayer():
        return subprocess.run(
            [sys.executable, "-c", ESSAYEUR, str(memoire)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        ).stdout

    fd = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        assert essayer() == "occupee\n"
    finally:
        os.close(fd)
    assert essayer() == "pris\n"


@pytest.mark.parametrize("attente", [0.35, 2.0, ATTENTE_MEMOIRE_S])
def test_verrou_tenu_jusqu_a_l_echeance_est_occupee(memoire, attente):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    temps = Temps()
    debut = time.monotonic()
    try:
        erreur = refus_verrou(
            memoire, attente=attente, horloge=temps.horloge, sommeil=temps.sommeil
        )
    finally:
        os.close(porteur)
    assert erreur.code is CodeVerrou.OCCUPEE and erreur.errno is None
    # L'attente se mesure sur l'horloge injectee : ni abandon avant l'echeance, ni
    # sommeil au-dela ; chaque pas au plus `PAS_VERROU_MEMOIRE_S`.
    total = math.fsum(temps.sommeils)
    assert total <= attente + 1e-9
    assert total >= attente - PAS_VERROU_MEMOIRE_S - 1e-9
    assert all(0 < pas <= PAS_VERROU_MEMOIRE_S + 1e-9 for pas in temps.sommeils)
    assert time.monotonic() - debut < 5


@pytest.mark.parametrize("derive", ["fixe", "recule"])
def test_verrou_une_horloge_qui_n_avance_pas_ne_rend_pas_l_attente_infinie(
    memoire, derive
):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    temps = Temps(**{derive: True})
    try:
        erreur = refus_verrou(
            memoire, attente=1.0, horloge=temps.horloge, sommeil=temps.sommeil
        )
    finally:
        os.close(porteur)
    assert erreur.code is CodeVerrou.OCCUPEE
    assert math.fsum(temps.sommeils) <= 1.0 + 1e-9


def test_verrou_attente_nulle_un_seul_essai_sans_sommeil(memoire):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        assert refus_verrou(memoire, attente=0.0).code is CodeVerrou.OCCUPEE
    finally:
        os.close(porteur)


def test_verrou_libere_pendant_l_attente_est_pris(memoire):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)

    def rappel(n):
        if n == 3:
            os.close(porteur)

    temps = Temps(rappel)
    fd = verrouiller_memoire(
        memoire, attente=5.0, horloge=temps.horloge, sommeil=temps.sommeil
    )
    try:
        assert len(temps.sommeils) == 3
        assert occupee_par_un_autre(memoire)
    finally:
        os.close(fd)


@pytest.mark.parametrize("attente", ["1", None, True, [1], b"1", 1j], ids=repr)
def test_verrou_attente_non_numerique_type_error_avant_toute_ouverture(
    tmp_path, attente
):
    # Memoire absente : une ouverture tentee rendrait `VerrouRefuse`, pas TypeError.
    with pytest.raises(TypeError):
        verrouiller_memoire(tmp_path / "absente", attente=attente, sommeil=jamais)


@pytest.mark.parametrize(
    "attente", [-1, -0.001, math.nan, math.inf, -math.inf, 10**400], ids=repr
)
def test_verrou_attente_hors_plage_value_error_avant_toute_ouverture(tmp_path, attente):
    with pytest.raises(ValueError) as info:
        verrouiller_memoire(tmp_path / "absente", attente=attente, sommeil=jamais)
    assert not isinstance(info.value, VerrouRefuse)


def test_verrou_memoire_absente(tmp_path):
    erreur = refus_verrou(tmp_path / "absente")
    assert erreur.code is CodeVerrou.MEMOIRE_ABSENTE
    assert not (tmp_path / "absente").exists()
    assert str(tmp_path) not in texte_exc(erreur)


def test_verrou_memoire_en_lien_symbolique(memoire, tmp_path):
    lien = tmp_path / "lien"
    lien.symlink_to(memoire)
    assert refus_verrou(lien).code is CodeVerrou.MEMOIRE
    assert not occupee_par_un_autre(memoire)


@pytest.mark.parametrize("mode", [0o750, 0o755, 0o707, 0o777, 0o770])
def test_verrou_memoire_ouverte_aux_tiers(memoire, mode):
    memoire.chmod(mode)
    assert refus_verrou(memoire).code is CodeVerrou.MEMOIRE
    assert not occupee_par_un_autre(memoire)


def test_verrou_memoire_qui_est_un_fichier(tmp_path):
    fichier = deposer(tmp_path, "pas-un-repertoire", mode=0o600)
    assert refus_verrou(fichier).code in (CodeVerrou.MEMOIRE, CodeVerrou.MEMOIRE_PANNE)


class EspionFcntl:
    """Remplace `fcntl` dans `sophia.souvenirs` ; `flock` leve `erreur`."""

    def __init__(self, erreur):
        self.erreur = erreur
        self.flocks = 0

    def __getattr__(self, attribut):
        return getattr(fcntl, attribut)

    def flock(self, fd, operation):
        self.flocks += 1
        raise self.erreur


@pytest.mark.parametrize(
    "erreur",
    [
        OSError(errno.ENOLCK, "No locks available"),
        OSError(errno.EBADF, "Bad file descriptor"),
        InterruptedError(errno.EINTR, "Interrupted system call"),
        PermissionError(errno.EPERM, "Operation not permitted"),
    ],
    ids=lambda e: errno.errorcode[e.errno],
)
def test_verrou_seul_blocking_io_error_est_reessaye(memoire, monkeypatch, erreur):
    espion = EspionFcntl(erreur)
    monkeypatch.setattr(mod, "fcntl", espion)
    erreur_rendue = refus_verrou(memoire, attente=5.0)  # sommeil : `jamais`
    assert erreur_rendue.code is CodeVerrou.MEMOIRE_PANNE
    assert erreur_rendue.errno == erreur.errno
    assert espion.flocks == 1
    assert erreur.strerror not in texte_exc(erreur_rendue)


def test_verrou_memoire_renommee_pendant_l_attente_est_memoire_retiree(
    memoire, tmp_path
):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    ailleurs = tmp_path / "ailleurs"

    def rappel(n):
        if n == 2:
            os.rename(memoire, ailleurs)
            os.close(porteur)

    temps = Temps(rappel)
    erreur = refus_verrou(
        memoire,
        fermes=(porteur,),
        attente=5.0,
        horloge=temps.horloge,
        sommeil=temps.sommeil,
    )
    assert erreur.code is CodeVerrou.MEMOIRE_RETIREE
    # Aucun descripteur ne garde le verrou du repertoire deplace.
    assert not occupee_par_un_autre(ailleurs)


def test_verrou_memoire_remplacee_pendant_l_attente_est_memoire_retiree(
    memoire, tmp_path
):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)

    def rappel(n):
        if n == 2:
            os.rename(memoire, tmp_path / "ailleurs")
            memoire.mkdir(mode=0o700)  # meme chemin, autre repertoire, prive
            os.close(porteur)

    temps = Temps(rappel)
    erreur = refus_verrou(
        memoire,
        fermes=(porteur,),
        attente=5.0,
        horloge=temps.horloge,
        sommeil=temps.sommeil,
    )
    assert erreur.code is CodeVerrou.MEMOIRE_RETIREE
    assert not occupee_par_un_autre(memoire)
    assert not occupee_par_un_autre(tmp_path / "ailleurs")


def test_verrou_interruption_pendant_le_sommeil_traverse_descripteur_ferme(memoire):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)

    def interrompre(_duree):
        raise KeyboardInterrupt

    gc.collect()  # voir le commentaire de tete
    avant = fds()
    try:
        with pytest.raises(KeyboardInterrupt):
            verrouiller_memoire(memoire, attente=5.0, sommeil=interrompre)
        assert fds() == avant
    finally:
        os.close(porteur)
    assert not occupee_par_un_autre(memoire)


def test_verrou_codes_enumeres():
    assert {c.value for c in CodeVerrou} == {
        "memoire_absente",
        "memoire",
        "memoire_panne",
        "memoire_retiree",
        "occupee",
    }


# --- V0-3d2a : oubli anticipe, bibliotheque (cadrage V0-3d2 §3, decisions Q1 et Q3) ----


class Anticipable:
    def __init__(self, reponse):
        self.reponse = reponse
        self.recues: list[str] = []

    def __call__(self, session):
        self.recues.append(session)
        if isinstance(self.reponse, BaseException):
            raise self.reponse
        return self.reponse


def test_anticipable_vrai_sans_copie_journalise_une_fois(memoire):
    voisins(memoire)
    avant = instantane(memoire)
    j = Journaliser(memoire)
    a = Anticipable(True)
    resultat = oublier_souvenir(memoire, S, journaliser=j, anticipable=a)
    assert resultat == Oubli(retires=(), autres_liens=())
    assert j.appels == 1
    assert a.recues == [S]
    assert instantane(memoire) == avant


def test_anticipable_faux_sans_copie_est_absent_sans_journaliser(memoire):
    voisins(memoire)
    avant = instantane(memoire)
    j = Journaliser(memoire)
    a = Anticipable(False)
    with pytest.raises(OubliRefuse) as info:
        oublier_souvenir(memoire, S, journaliser=j, anticipable=a)
    assert info.value.code is CodeOubli.ABSENT
    assert info.value.oubli is None
    assert j.appels == 0
    assert a.recues == [S]
    assert instantane(memoire) == avant


def test_anticipable_faux_avec_copie_l_oubli_se_fait(memoire):
    """Q3 : la grammaire du moteur n'est exigee que sans copie ; avec une copie, un
    identifiant qui n'est pas du moteur (ancienne session) s'oublie."""
    copie = poser_souvenir(memoire)
    j = Journaliser(memoire)
    resultat = oublier_souvenir(
        memoire, S, journaliser=j, anticipable=Anticipable(False)
    )
    assert resultat.retires == (copie,)
    assert j.appels == 1
    assert os.listdir(memoire) == []


@pytest.mark.parametrize(
    "erreur",
    [RuntimeError("panne"), KeyboardInterrupt()],
    ids=lambda e: type(e).__name__,
)
def test_une_exception_d_anticipable_traverse_avant_la_ligne(memoire, erreur):
    voisins(memoire)
    avant = instantane(memoire)
    j = Journaliser(memoire)
    with pytest.raises(BaseException) as info:
        oublier_souvenir(memoire, S, journaliser=j, anticipable=Anticipable(erreur))
    assert info.value is erreur
    assert j.appels == 0
    assert instantane(memoire) == avant


@pytest.mark.parametrize("anticipable", [None, True], ids=["defaut", "vrai"])
def test_sans_copie_une_copie_apparue_apres_la_ligne_est_reapparu(memoire, anticipable):
    j = Journaliser(memoire, lambda: deposer(memoire, nom(DATE_2)))
    kw = {} if anticipable is None else {"anticipable": Anticipable(True)}
    with pytest.raises(OubliRefuse) as info:
        oublier_souvenir(memoire, S, journaliser=j, **kw)
    assert info.value.code is CodeOubli.REAPPARU
    assert info.value.oubli == Oubli(retires=(), autres_liens=())
    assert j.appels == 1


def test_sans_copie_memoire_renommee_apres_la_ligne_est_memoire_retiree(
    memoire, tmp_path
):
    j = Journaliser(memoire, lambda: os.rename(memoire, tmp_path / "ailleurs"))
    with pytest.raises(OubliRefuse) as info:
        oublier(memoire, journaliser=j)
    assert info.value.code is CodeOubli.MEMOIRE_RETIREE
    assert info.value.oubli == Oubli(retires=(), autres_liens=())
    assert j.appels == 1


def test_sans_copie_une_synchronisation_en_echec_garde_l_oubli(memoire, espion_os):
    """« oubli is None <=> journaliser non appele » : une fois la ligne ecrite, tout
    refus porte l'oubli (vide), jamais `None`."""

    def fsync(fd):
        raise OSError(errno.EIO, "Input/output error")

    espion_os.fsync = fsync
    j = Journaliser(memoire)
    try:
        resultat = oublier(memoire, journaliser=j)
    except OubliRefuse as refus_:
        assert refus_.code is CodeOubli.SYNCHRONISATION
        assert refus_.oubli == Oubli(retires=(), autres_liens=())
    else:
        assert resultat == Oubli(retires=(), autres_liens=())
    assert j.appels == 1


def _sans_copie_trop(memoire, monkeypatch):
    _peupler(memoire, MAX_ENTREES + 1)


def _sans_copie_type(memoire, monkeypatch):
    (memoire / nom()).mkdir()  # une entree de la session, non retirable


def _sans_copie_ouverte(memoire, monkeypatch):
    memoire.chmod(0o755)


def _sans_copie_panne(memoire, monkeypatch):
    espion = EspionOs()

    def scandir(*a, **k):
        raise OSError(errno.EIO, "Input/output error")

    espion.scandir = scandir
    monkeypatch.setattr(mod, "os", espion)


@pytest.mark.skipif(os.geteuid() == 0, reason="root passe outre les droits")
@pytest.mark.parametrize(
    ("poser", "attendu"),
    [
        (_sans_copie_trop, CodeOubli.TROP_ENTREES),
        (_sans_copie_type, CodeOubli.TYPE),
        (_sans_copie_ouverte, CodeOubli.MEMOIRE),
        (_sans_copie_panne, CodeOubli.MEMOIRE_PANNE),
    ],
    ids=lambda x: getattr(x, "__name__", str(x)),
)
@pytest.mark.parametrize("anticipable", [None, True], ids=["defaut", "vrai"])
def test_sans_copie_les_autres_refus_restent_sans_ligne(
    memoire, monkeypatch, poser, attendu, anticipable
):
    poser(memoire, monkeypatch)
    j = Journaliser(memoire)
    kw = {} if anticipable is None else {"anticipable": Anticipable(True)}
    try:
        with pytest.raises(OubliRefuse) as info:
            oublier_souvenir(memoire, S, journaliser=j, **kw)
    finally:
        memoire.chmod(0o700)
    assert info.value.code is attendu
    assert info.value.oubli is None and j.appels == 0


def test_sans_copie_memoire_absente_sans_ligne(tmp_path):
    j = Journaliser(tmp_path)
    with pytest.raises(OubliRefuse) as info:
        oublier_souvenir(tmp_path / "absente", U, journaliser=j)
    assert info.value.code is CodeOubli.MEMOIRE_ABSENTE
    assert info.value.oubli is None and j.appels == 0


# --- V0-3d2a : commande (decisions Q1-Q3, verrou §4) ----------------------------------

OCCUPEE_MSG = PREFIXE + "memoire occupee, rien n'est journalise, relancer\n"


def verrou_au_temps(monkeypatch, temps: Temps) -> None:
    """`sophia.oubli` prend le vrai verrou, avec son attente par defaut, mais sur le
    temps injecte (couplage au nom `verrouiller_memoire` : `main` n'a pas de point
    d'injection, dette de testabilite deja notee pour `ecrire`)."""
    monkeypatch.setattr(
        commande,
        "verrouiller_memoire",
        functools.partial(
            mod.verrouiller_memoire, horloge=temps.horloge, sommeil=temps.sommeil
        ),
    )


def oubliee(journal: Path) -> frozenset[str]:
    return sessions_oubliees(journal, lire_attributs=lambda fd: FS_APPEND_FL)[0]


def test_c_commande_oubli_anticipe_entre_dans_la_liste_d_oubli(
    memoire, journal, append_only, capfd
):
    """Banc (c) du cadrage §2 : oublier sans copie ecrit la ligne, et la session est
    alors dans la liste d'oubli que lira le resumeur."""
    assert oubliee(journal) == frozenset()
    assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
    assert oubliee(journal) == frozenset({U})


def test_commande_relance_sans_copie_ajoute_une_ligne_et_rend_trois(
    memoire, journal, append_only, capfd
):
    for n in (1, 2, 3):
        assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
        assert len(lignes(journal)) == n
    assert verifier_chaine(journal / FICHIER) == 3


@pytest.mark.parametrize(
    "session",
    [
        S,
        "5e55a01c",
        U[:23],
        U + "0",
        "0" + U,
        U.replace("-", ""),
        U.replace("-", "0", 1)[:36],
    ],
    ids=repr,
)
def test_commande_sans_copie_hors_grammaire_du_moteur_code_deux_rien_journalise(
    memoire, journal, append_only, capfd, tmp_path, session
):
    voisins(memoire)
    avant = instantane(memoire)
    assert lancer(capfd, argv(memoire, journal, session)) == (
        2,
        "",
        ARGUMENTS_ABSENT,
    )
    assert (journal / FICHIER).read_bytes() == b""
    assert instantane(memoire) == avant


def test_commande_un_prefixe_d_uuid_avec_copie_est_oublie(
    memoire, journal, append_only, capfd
):
    prefixe = U[:13]
    copie = poser_souvenir(memoire, session=prefixe)
    assert lancer(capfd, argv(memoire, journal, prefixe)) == (
        0,
        f"oublie {copie}\n",
        "",
    )
    assert oubliee(journal) == frozenset({prefixe})


@pytest.mark.parametrize(
    ("etat", "attendu"),
    [("absente", "memoire_absente"), ("ouverte", "memoire"), ("lien", "memoire")],
)
def test_commande_q2_memoire_refusee_sans_copie_code_un_rien_journalise(
    memoire, journal, append_only, capfd, tmp_path, etat, attendu
):
    cible = memoire
    if etat == "absente":
        cible = tmp_path / "absente"
    elif etat == "ouverte":
        memoire.chmod(0o755)
    else:
        cible = tmp_path / "lien"
        cible.symlink_to(memoire)
    code, out, err = lancer(capfd, argv(cible, journal, U))
    assert (code, out) == (1, "")
    assert err == PREFIXE + f"{attendu}, rien n'est journalise ni retire\n"
    assert (journal / FICHIER).read_bytes() == b""
    assert not (tmp_path / "absente").exists()
    propre(err, tmp_path, U)


@pytest.mark.parametrize("avec_copie", [True, False], ids=["copie", "sans-copie"])
def test_commande_memoire_occupee_attend_son_echeance_puis_rien_n_est_journalise(
    memoire, journal, append_only, capfd, tmp_path, monkeypatch, avec_copie
):
    session = S if avec_copie else U
    if avec_copie:
        poser_souvenir(memoire)
    avant = instantane(memoire)
    temps = Temps()
    verrou_au_temps(monkeypatch, temps)
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        code, out, err = lancer(capfd, argv(memoire, journal, session))
    finally:
        os.close(porteur)
    assert (code, out, err) == (1, "", OCCUPEE_MSG)
    assert (journal / FICHIER).read_bytes() == b""
    assert instantane(memoire) == avant
    # L'attente est celle du contrat, 10 s (sur le temps injecte).
    total = math.fsum(temps.sommeils)
    assert ATTENTE_MEMOIRE_S - PAS_VERROU_MEMOIRE_S - 1e-9 <= total
    assert total <= ATTENTE_MEMOIRE_S + 1e-9
    propre(err, tmp_path, session)
    # Relance, verrou rendu : l'oubli se fait.
    attendu = (0, f"oublie {nom()}\n", "") if avec_copie else (3, "", ABSENT_MSG)
    assert lancer(capfd, argv(memoire, journal, session)) == attendu
    assert len(lignes(journal)) == 1


def test_commande_memoire_occupee_par_un_autre_processus(
    memoire, journal, append_only, capfd, monkeypatch
):
    verrou_au_temps(monkeypatch, Temps())
    porteur = subprocess.Popen(
        [sys.executable, "-c", PORTEUR, str(memoire)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert porteur.stdout.readline() == b"pret\n"
        assert lancer(capfd, argv(memoire, journal, U)) == (1, "", OCCUPEE_MSG)
    finally:
        porteur.stdin.close()
        porteur.wait(timeout=30)
        porteur.stdout.close()
    assert (journal / FICHIER).read_bytes() == b""


def test_commande_verrou_en_panne_code_un_rien_journalise(
    memoire, journal, append_only, capfd, monkeypatch, tmp_path
):
    copie = poser_souvenir(memoire)
    monkeypatch.setattr(mod, "fcntl", EspionFcntl(OSError(errno.ENOLCK, "No locks")))
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "memoire_panne ENOLCK, rien n'est journalise ni retire\n"
    assert (journal / FICHIER).read_bytes() == b""
    assert os.listdir(memoire) == [copie]
    propre(err, tmp_path)


def test_commande_memoire_renommee_pendant_l_attente_rien_journalise(
    memoire, journal, append_only, capfd, monkeypatch, tmp_path
):
    poser_souvenir(memoire)
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)

    def rappel(n):
        if n == 2:
            os.rename(memoire, tmp_path / "ailleurs")
            os.close(porteur)

    verrou_au_temps(monkeypatch, Temps(rappel))
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "memoire_retiree, rien n'est journalise ni retire\n"
    assert (journal / FICHIER).read_bytes() == b""
    assert os.listdir(tmp_path / "ailleurs") == [nom()]


def _memoire_libre(memoire: Path) -> bool:
    return not occupee_par_un_autre(memoire)


@pytest.mark.parametrize("session", [S, U], ids=["copie", "sans-copie"])
def test_commande_la_ligne_s_ecrit_sous_le_verrou_de_la_memoire(
    memoire, journal, capfd, monkeypatch, session
):
    if session == S:
        poser_souvenir(memoire)
    vu = []

    def ecrire(rep, entree):
        vu.append(occupee_par_un_autre(memoire))
        return ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)

    monkeypatch.setattr(commande, "ecrire", ecrire)
    assert lancer(capfd, argv(memoire, journal, session))[0] in (0, 3)
    assert vu == [True]
    assert _memoire_libre(memoire)


def _journal_libre(journal: Path) -> bool:
    fd = os.open(journal / FICHIER, os.O_RDONLY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def test_commande_ordre_memoire_puis_journal_aucun_verrou_du_journal_pendant_l_attente(
    memoire, journal, append_only, capfd, monkeypatch
):
    """Ordre du §4 : pendant l'attente du verrou de la memoire, la commande ne tient
    pas celui du journal (un ecrivain du journal n'est jamais bloque par elle)."""
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    vu = []

    def rappel(n):
        vu.append(_journal_libre(journal))
        if n == 3:
            os.close(porteur)

    verrou_au_temps(monkeypatch, Temps(rappel))
    assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
    assert vu == [True, True, True]


TENANT_JOURNAL_BREF = """
import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_EX)
os.write(1, b"pret\\n")
time.sleep(0.3)
"""


def test_commande_un_ecrivain_du_journal_ne_l_interbloque_pas(
    memoire, journal, append_only, capfd
):
    """Un ecrivain du journal (crochet) ne demande pas le verrou de la memoire : la
    commande l'attend, puis journalise."""
    ecrivain = subprocess.Popen(
        [sys.executable, "-I", "-c", TENANT_JOURNAL_BREF, str(journal / FICHIER)],
        stdout=subprocess.PIPE,
    )
    try:
        assert ecrivain.stdout.readline() == b"pret\n"
        assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
    finally:
        ecrivain.wait(timeout=30)
        ecrivain.stdout.close()
    assert len(lignes(journal)) == 1


def test_un_ecrivain_du_journal_ne_demande_pas_le_verrou_de_la_memoire(
    memoire, journal
):
    from aide_echeance import echeance

    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        with echeance():
            ecrire_journal(
                journal, commande._entree(U), lire_attributs=lambda fd: FS_APPEND_FL
            )
    finally:
        os.close(porteur)
    assert len(lignes(journal)) == 1


def test_course_un_resume_ecrit_pendant_que_l_oubli_attend_est_retire(
    memoire, journal, append_only, capfd, monkeypatch
):
    """Course du §4 : le resumeur tient le verrou et publie le souvenir ; l'oubli,
    qui attendait, le trouve ensuite et le retire (pas de resurrection)."""
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    publie = []

    def rappel(n):
        if n == 2:
            publie.append(poser_souvenir(memoire, session=U))
            os.close(porteur)

    verrou_au_temps(monkeypatch, Temps(rappel))
    code, out, err = lancer(capfd, argv(memoire, journal, U))
    assert (code, out, err) == (0, f"oublie {publie[0]}\n", "")
    assert os.listdir(memoire) == []
    assert oubliee(journal) == frozenset({U})


def test_course_un_oubli_fait_pendant_que_le_resumeur_attend_est_vu_sous_verrou(
    memoire, journal, append_only, capfd
):
    """L'autre ordre : l'oubli passe d'abord (anticipe) ; le resumeur qui prend
    ensuite le verrou relit le journal et y trouve la session."""
    _, repere = sessions_oubliees(journal, lire_attributs=lambda fd: FS_APPEND_FL)
    assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
    fd = verrouiller_memoire(memoire, attente=0, sommeil=jamais)
    try:
        from sophia.journal import relire_depuis

        nouvelles = relire_depuis(
            journal, repere, maximum=2**20, lire_attributs=lambda fd: FS_APPEND_FL
        )
        assert [e.session for e in nouvelles] == [U]
    finally:
        os.close(fd)


@pytest.mark.parametrize(
    "issue", ["oublie", "anticipe", "indisponible", "interrompu", "refus"]
)
def test_commande_le_verrou_est_rendu_quelle_que_soit_l_issue(
    memoire, journal, capfd, monkeypatch, issue
):
    session = U if issue == "anticipe" else S
    if issue != "anticipe":
        poser_souvenir(memoire)
    if issue == "refus":
        _peupler(memoire, MAX_ENTREES)

    def ecrire(rep, entree):
        if issue == "indisponible":
            raise JournalIndisponible("banc")
        if issue == "interrompu":
            raise KeyboardInterrupt
        return ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)

    monkeypatch.setattr(commande, "ecrire", ecrire)
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    code = lancer(capfd, argv(memoire, journal, session))[0]
    assert code == {"oublie": 0, "anticipe": 3}.get(issue, 1)
    assert fds() == avant
    assert _memoire_libre(memoire)


def test_commande_le_verrou_est_rendu_avant_tout_message(
    memoire, journal, append_only, capfd, monkeypatch
):
    """Verrou ferme avant `_sortir` et `_annoncer` (couplage aux noms que
    `sophia.oubli` appelle : point d'observation faute d'injection)."""
    copie = poser_souvenir(memoire)
    vu = []
    sortir, annoncer = commande._sortir, commande._annoncer

    def sortir_(*a, **k):
        vu.append(("sortir", _memoire_libre(memoire)))
        return sortir(*a, **k)

    def annoncer_(*a, **k):
        vu.append(("annoncer", _memoire_libre(memoire)))
        return annoncer(*a, **k)

    monkeypatch.setattr(commande, "_sortir", sortir_)
    monkeypatch.setattr(commande, "_annoncer", annoncer_)
    assert lancer(capfd, argv(memoire, journal)) == (0, f"oublie {copie}\n", "")
    assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
    assert vu and all(libre for _, libre in vu)


def test_commande_interruption_pendant_l_attente_du_verrou_rien_journalise(
    memoire, journal, append_only, capfd, monkeypatch
):
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)

    def rappel(n):
        if n == 2:
            raise KeyboardInterrupt

    verrou_au_temps(monkeypatch, Temps(rappel))
    try:
        code, out, err = lancer(capfd, argv(memoire, journal, U))
    finally:
        os.close(porteur)
    assert (code, out) == (1, "")
    assert err == INTERROMPU_AVANT
    assert (journal / FICHIER).read_bytes() == b""
    assert _memoire_libre(memoire)


def test_commande_interruption_pendant_l_attente_du_verrou_ne_retire_rien(
    memoire, journal, append_only, capfd, monkeypatch
):
    copie = poser_souvenir(memoire)
    avant = instantane(memoire)
    porteur = verrouiller_memoire(memoire, attente=0, sommeil=jamais)

    def rappel(n):
        if n == 2:
            raise KeyboardInterrupt

    verrou_au_temps(monkeypatch, Temps(rappel))
    try:
        assert lancer(capfd, argv(memoire, journal)) == (1, "", INTERROMPU_AVANT)
    finally:
        os.close(porteur)
    assert (journal / FICHIER).read_bytes() == b""
    assert os.listdir(memoire).count(copie) == 1
    assert instantane(memoire) == avant


def test_commande_oserror_au_close_du_journal_apres_ecriture_dit_interrompu_apres_verrou(
    memoire, journal, capfd, monkeypatch
):
    """Write et fsync reussis, puis `close` leve OSError : la ligne est ecrite,
    aucune copie retiree, et le message ne pretend pas `rien n'est journalise`."""
    copie = poser_souvenir(memoire)
    from sophia import journal as mj

    class OsClose:
        def __init__(self):
            self.fd = None

        def __getattr__(self, nom):
            return getattr(os, nom)

        def fsync(self, fd):
            os.fsync(fd)
            self.fd = fd

        def close(self, fd):
            os.close(fd)
            if fd == self.fd:
                raise OSError(errno.EIO, "close")

    monkeypatch.setattr(mj, "os", OsClose())

    def ecrire(rep, entree):
        return ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)

    monkeypatch.setattr(commande, "ecrire", ecrire)
    assert lancer(capfd, argv(memoire, journal)) == (1, "", INTERROMPU)
    assert len(lignes(journal)) == 1
    assert os.listdir(memoire) == [copie]
    assert _memoire_libre(memoire)


def test_commande_sans_copie_refus_apres_la_ligne_dit_zero_copie_et_relancer(
    memoire, journal, capfd, monkeypatch, tmp_path
):
    def ecrire_puis_deposer(rep, entree):
        ecrire_journal(rep, entree, lire_attributs=lambda fd: FS_APPEND_FL)
        deposer(memoire, nom(DATE_2, U))

    monkeypatch.setattr(commande, "ecrire", ecrire_puis_deposer)
    code, out, err = lancer(capfd, argv(memoire, journal, U))
    assert (code, out) == (1, "")
    assert err == (
        PREFIXE + "reapparu, oubli journalise, 0 copie(s) retiree(s), relancer\n"
    )
    assert len(lignes(journal)) == 1
    propre(err, tmp_path, U)


def test_commande_sans_copie_memoire_en_0500_code_trois_une_ligne_memoire_inchangee(
    memoire, journal, append_only, capfd
):
    """Decision orchestrateur (C0) : sans copie, il n'y a rien a retirer, donc rien
    qui exige d'ecrire dans la memoire ; une memoire en 0500 n'empeche pas l'oubli
    anticipe."""
    voisins(memoire)
    memoire.chmod(0o500)
    avant = instantane(memoire)
    assert lancer(capfd, argv(memoire, journal, U)) == (3, "", ABSENT_MSG)
    assert len(lignes(journal)) == 1
    assert oubliee(journal) == frozenset({U})
    assert instantane(memoire) == avant
    assert stat.S_IMODE(memoire.stat().st_mode) == 0o500


def test_accord_des_grammaires_session_complete_accepte_tout_uuid_moteur():
    """`journal.SESSION_COMPLETE` (neutre, sans import de l'adaptateur) doit accepter
    tout `UUID_MOTEUR`, sinon `sophia-oublier` refuserait (code 2) une session de
    l'adaptateur. Propriete sur echantillon plutot qu'egalite des motifs : l'egalite
    interdirait d'elargir legitimement la grammaire neutre ; seule l'inclusion est le
    contrat."""
    import uuid

    from sophia.journal import SESSION_COMPLETE
    from sophia.transcription_claude_code import UUID_MOTEUR

    echantillon = [str(uuid.uuid4()) for _ in range(200)]
    echantillon += [
        "0" * 8 + "-0000-0000-0000-" + "0" * 12,
        "f" * 8 + "-ffff-ffff-ffff-" + "f" * 12,
        U,
    ]
    for ident in echantillon:
        assert UUID_MOTEUR.fullmatch(ident) is not None
        assert SESSION_COMPLETE.fullmatch(ident) is not None, ident
