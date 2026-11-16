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

import errno
import json
import os
import socket
import stat
import subprocess
import sys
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
    verifier_chaine,
)
from sophia.journal import ecrire as ecrire_journal
from sophia.souvenirs import (
    MAX_ENTREES,
    CodeOubli,
    Oubli,
    OubliRefuse,
    canonique_souvenir,
    ecrire_souvenir,
    nom_souvenir,
    oublier_souvenir,
    relire_souvenirs,
    valider_souvenir,
)

RACINE_DEPOT = Path(__file__).resolve().parents[1]
PREFIXE = "sophia-oublier : "
ARGUMENTS = PREFIXE + "arguments invalides\n"
ABSENT_MSG = PREFIXE + "aucun souvenir de cette session, rien n'est journalise\n"
INDISPONIBLE = (
    PREFIXE
    + "journal indisponible, rien n'est retire, la ligne d'oubli peut etre ecrite\n"
)
INTERROMPU = PREFIXE + "interrompu, des copies ont pu etre retirees, relancer\n"
AVERT = (
    PREFIXE + "attention, {} fichier(s) ont un autre lien dur : "
    "si l'oubli se poursuit, le contenu survit sous un autre nom\n"
)
LIEN = ", mais {} avai(en)t un autre lien dur : le contenu survit sous un autre nom"
RESUME = "Nous avons parle du jardin partage et de la recolte des courges."

S = "5e55a0-1c"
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


def test_aucune_copie_est_absent_sans_journaliser(memoire):
    voisins(memoire)
    avant = instantane(memoire)
    j = Journaliser(memoire)
    erreur = refus(memoire, journaliser=j)
    assert erreur.code is CodeOubli.ABSENT
    assert erreur.oubli is None
    assert j.appels == 0
    assert instantane(memoire) == avant


def test_une_memoire_vide_est_absent(memoire):
    j = Journaliser(memoire)
    assert refus(memoire, journaliser=j).code is CodeOubli.ABSENT
    assert j.appels == 0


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


def lancer(capfd, arguments) -> tuple[int, str, str]:
    capfd.readouterr()
    code = commande.main(arguments)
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
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert code == commande.Sortie.OUBLIE == 0
    assert out == "".join(f"oublie {c}\n" for c in copies)
    assert err == ""
    assert set(os.listdir(memoire)) == autour
    (ligne,) = lignes(journal)
    assert verifier_chaine(journal / FICHIER) == 1
    donnees = json.loads(ligne)
    assert {k: v for k, v in donnees.items() if k not in ("t", "prec")} == {
        "v": 3,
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


def test_commande_sans_copie_code_trois_rien_journalise(
    memoire, journal, append_only, capfd, tmp_path
):
    voisins(memoire)
    avant = instantane(memoire)
    code, out, err = lancer(capfd, argv(memoire, journal))
    assert code == commande.Sortie.ABSENT == 3
    assert (out, err) == ("", ABSENT_MSG)
    assert (journal / FICHIER).read_bytes() == b""
    assert instantane(memoire) == avant


def test_commande_relancee_apres_succes_rend_trois_sans_nouvelle_ligne(
    memoire, journal, append_only, capfd
):
    poser_souvenir(memoire)
    assert lancer(capfd, argv(memoire, journal))[0] == 0
    assert lancer(capfd, argv(memoire, journal)) == (3, "", ABSENT_MSG)
    assert len(lignes(journal)) == 1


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


def test_le_processus_rend_deux_trois_et_un_par_son_code_de_sortie(
    memoire, journal, tmp_path
):
    fini = _processus(tmp_path, argv(memoire, journal, "5E55"))
    assert (fini.returncode, fini.stdout, fini.stderr) == (2, "", ARGUMENTS)
    fini = _processus(tmp_path, argv(memoire, journal))
    assert (fini.returncode, fini.stdout, fini.stderr) == (3, "", ABSENT_MSG)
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
        + "noms non listes : sortie standard interrompue\n"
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
        + "noms non listes : sortie standard interrompue, relancer\n"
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
