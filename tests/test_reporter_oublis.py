"""Bancs de `sophia-reporter-oublis` (V0-3d2a, apres passe hostile 1).

Contrat : registre `sophia-v0-3`, « Orchestrateur apres passe hostile 1 V0-3d2a » et
« Implementation reporter_oublis V0-3d2a » (contrat observable) ; procedure
`docs/EXPLOITATION.md` §3.5. Invariant du manifeste garde ici : « Le journal est la
liste d'oubli : pas de rotation sans report des oublis ».

L'attribut append-only ne se pose que par root : comme `tests/test_oubli.py`
(`append_only`), les bancs remplacent `reporter_oublis.ecrire` et
`reporter_oublis.sessions_oubliees` par les vraies fonctions du journal, l'attribut
seul injecte. L'ancien fichier, lui, est lu par la vraie
`sessions_oubliees_archive`, qui n'exige pas l'attribut.
"""

import fcntl
import functools
import json
import os
from pathlib import Path

import pytest

from sophia import oubli as commande
from sophia import reporter_oublis as rep
from sophia import souvenirs
from sophia.journal import (
    FICHIER,
    FS_APPEND_FL,
    JournalIndisponible,
    sessions_oubliees,
    sessions_oubliees_archive,
    verifier_chaine,
)
from sophia.journal import ecrire as ecrire_journal
from sophia.souvenirs import (
    canonique_souvenir,
    ecrire_souvenir,
    nom_souvenir,
    valider_souvenir,
)

PREFIXE = "sophia-reporter-oublis : "
ARGUMENTS = PREFIXE + "arguments invalides\n"
INTERROMPU = PREFIXE + "interrompu, des oublis ont pu etre reportes, relancer\n"

U1 = "5e55a01c-0000-4000-8000-0000000000c1"
U2 = "5e55a01c-0000-4000-8000-0000000000c2"
U3 = "5e55a01c-0000-4000-8000-0000000000c3"
# Sessions de la seule grammaire `journal.SESSION` (prefixes, ecrites par f2 avant la
# decision Q3) : l'ancien journal peut les porter, elles se reportent telles quelles.
P1 = "5e55a0-1c"
P2 = "0a"
X = "5e55a01c-0000-4000-8000-0000000000ee"
DATE_1 = "2003-02-01"
DATE_2 = "2004-05-06"


def _attribut_a(_fd: int) -> int:
    return FS_APPEND_FL


def ecrire_ao(repertoire: Path, entree):
    return ecrire_journal(repertoire, entree, lire_attributs=_attribut_a)


def lire_ao(repertoire: Path, **options):
    return sessions_oubliees(repertoire, lire_attributs=_attribut_a, **options)


def oublis_dans(repertoire: Path, *sessions: str) -> None:
    """Ecrit au journal de `repertoire` la ligne d'oubli de chaque session, comme
    `sophia-oublier` (`oubli._entree`)."""
    for session in sessions:
        ecrire_ao(repertoire, commande._entree(session))


def liste_neuf(journal: Path) -> frozenset[str]:
    return lire_ao(journal)[0]


def sessions_des_lignes(journal: Path) -> list[str]:
    return [
        json.loads(ligne)["session"]
        for ligne in (journal / FICHIER).read_bytes().splitlines()
    ]


def poser_souvenir(memoire: Path, session: str, date: str = DATE_1) -> str:
    from datetime import date as Date

    souvenir = valider_souvenir(
        {
            "session": session,
            "date": date,
            "resume": "Nous avons parle du jardin partage.",
            "positions_sophia": ["Sophia a doute du calendrier des semis."],
            "affirmations_utilisateur": [
                {"texte": "les courges aiment le compost", "date": date}
            ],
        }
    )
    if not any(n.endswith(f"_{session}.json") for n in os.listdir(memoire)):
        return ecrire_souvenir(memoire, souvenir, aujourd_hui=Date(2026, 12, 31))
    nom = nom_souvenir(souvenir)
    fd = os.open(memoire / nom, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, canonique_souvenir(souvenir))
        os.fchmod(fd, 0o400)
    finally:
        os.close(fd)
    return nom


@pytest.fixture
def memoire(tmp_path):
    chemin = tmp_path / "memoire"
    chemin.mkdir()
    chemin.chmod(0o700)
    return chemin


@pytest.fixture
def journal(tmp_path, journal_prive):
    """Le repertoire du journal neuf, fichier vide recree comme en §3.3."""
    chemin = tmp_path / "journal"
    chemin.mkdir()
    chemin.chmod(0o700)
    journal_prive(chemin)
    return chemin


@pytest.fixture
def archive(tmp_path, journal_prive):
    """Repertoire de l'ancien fichier : `archive/journal.jsonl`, ecrit par le vrai
    `journal.ecrire` (un ecrivain ouvert avant le deplacement peut y ajouter)."""
    chemin = tmp_path / "archive"
    chemin.mkdir()
    chemin.chmod(0o700)
    journal_prive(chemin)
    return chemin


@pytest.fixture
def ajout_seul(monkeypatch):
    monkeypatch.setattr(rep, "ecrire", ecrire_ao)
    monkeypatch.setattr(rep, "sessions_oubliees", lire_ao)


def argv(ancien: Path, journal: Path, memoire: Path) -> list[str]:
    return [
        "--ancien",
        str(ancien),
        "--journal",
        str(journal),
        "--memoire",
        str(memoire),
    ]


def lancer(capfd, arguments, **options) -> tuple[int, str, str]:
    capfd.readouterr()
    code = rep.main(arguments, **options)
    sortie = capfd.readouterr()
    return code, sortie.out, sortie.err


def propre(err: str, tmp_path: Path, *sessions: str) -> None:
    """stderr : jamais un chemin, ni une session."""
    assert str(tmp_path) not in err
    assert "/" not in err
    for session in sessions:
        assert session not in err


def bilan(n: int, m: int, k: int) -> str:
    return f"reporte {n} oubli(s), {m} deja present(s), {k} copie(s) retiree(s)\n"


# --- Report nominal ------------------------------------------------------------------


def test_report_complet_uuid_et_prefixes_sortie_exacte_et_neuf_contient_l_ancien(
    archive, journal, memoire, ajout_seul, capfd
):
    oublis_dans(archive, U2, P1, U1, P2)
    avant = (archive / FICHIER).read_bytes()
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (rep.Sortie.REPORTE, bilan(4, 0, 0), "")
    assert code == 0
    anciens = sessions_oubliees_archive(archive / FICHIER)[0]
    assert anciens == {U1, U2, P1, P2}
    assert liste_neuf(journal) == anciens
    # Une ligne par session, dans l'ordre trie, chaine du neuf entiere.
    assert sessions_des_lignes(journal) == sorted(anciens)
    assert verifier_chaine(journal / FICHIER) == 4
    # L'ancien n'est jamais touche.
    assert (archive / FICHIER).read_bytes() == avant


def test_horloge_chaque_ligne_reportee_porte_une_valeur_de_horodater_dans_l_ordre(
    archive, journal, memoire, ajout_seul, capfd
):
    oublis_dans(archive, U2, P1, U1, P2)
    valeurs = iter([f"2001-02-03T04:05:0{n}Z" for n in range(9)])
    code, _, err = lancer(
        capfd,
        argv(archive / FICHIER, journal, memoire),
        horodater=lambda: next(valeurs),
    )
    assert (code, err) == (0, "")
    temps = [json.loads(x)["t"] for x in (journal / FICHIER).read_bytes().splitlines()]
    assert temps == [f"2001-02-03T04:05:0{n}Z" for n in range(4)]


# Contrat R-b5 (lot Residus, horloge c) : la ligne d'oubli se construit avant toute
# ecriture ; une horloge qui leve (en `Exception`) ou sort de la grammaire arrete le
# report sur `ligne d'oubli non construite`, avec le suffixe de tout arret. La session
# en cours n'a ni ligne ni retrait, le verrou de la memoire est rendu.
NON_CONSTRUITE = PREFIXE + "ligne d'oubli non construite"


def _horloge(*valeurs):
    """Rend `valeurs` dans l'ordre ; une valeur exception est levee."""
    suite = iter(valeurs)

    def horodater():
        valeur = next(suite)
        if isinstance(valeur, BaseException):
            raise valeur
        return valeur

    return horodater


HORLOGES_CASSEES = {
    "hier": "hier",
    "vide": "",
    "sans_z": "2001-02-03T04:05:06",
    "fin_de_ligne": "2001-02-03T04:05:06Z\n",
    "leve_oserror": OSError(5, "horloge du banc"),
    "leve_valueerror": ValueError("horloge du banc"),
    "leve_runtimeerror": RuntimeError("horloge du banc"),
}


@pytest.mark.parametrize("panne", HORLOGES_CASSEES)
def test_horloge_une_valeur_hors_grammaire_ne_reporte_rien_et_est_interrompue(
    archive, journal, memoire, ajout_seul, capfd, panne
):
    oublis_dans(archive, U1)
    poser_souvenir(memoire, U1)
    avant = os.listdir(memoire)
    code, out, err = lancer(
        capfd,
        argv(archive / FICHIER, journal, memoire),
        horodater=_horloge(HORLOGES_CASSEES[panne]),
    )
    assert (code, out, err) == (1, "", NON_CONSTRUITE + ", rien n'est reporte\n")
    assert code == rep.Sortie.REFUS
    assert os.listdir(memoire) == avant
    assert (journal / FICHIER).read_bytes() == b""
    assert _libre(memoire)


@pytest.mark.parametrize("panne", ["hier", "leve_oserror"])
def test_horloge_c_apres_une_session_reportee_le_compte_est_dit_et_relancer(
    archive, journal, memoire, ajout_seul, capfd, panne
):
    oublis_dans(archive, U1, U2)
    copie = poser_souvenir(memoire, U2)
    code, out, err = lancer(
        capfd,
        argv(archive / FICHIER, journal, memoire),
        horodater=_horloge("2001-02-03T04:05:06Z", HORLOGES_CASSEES[panne]),
    )
    attendu = NON_CONSTRUITE + ", 1 oubli(s) reporte(s), relancer\n"
    assert (code, out, err) == (1, "", attendu)
    # U1 reportee, U2 (en cours) sans ligne ni retrait.
    assert sessions_des_lignes(journal) == [U1]
    assert os.listdir(memoire) == [copie]
    assert _libre(memoire)


@pytest.mark.parametrize("panne", ["hier", "leve_oserror"])
def test_horloge_c_apres_la_seule_ligne_d_une_session_presente_relancer(
    archive, journal, memoire, ajout_seul, capfd, panne
):
    # U1 deja au neuf, une copie en memoire : sa ligne s'ecrit, la copie part, rien
    # n'est « reporte ». U2 ensuite : l'horloge casse.
    oublis_dans(archive, U1, U2)
    oublis_dans(journal, U1)
    poser_souvenir(memoire, U1)
    copie = poser_souvenir(memoire, U2)
    avant = sessions_des_lignes(journal)
    code, out, err = lancer(
        capfd,
        argv(archive / FICHIER, journal, memoire),
        horodater=_horloge("2001-02-03T04:05:06Z", HORLOGES_CASSEES[panne]),
    )
    assert (code, out, err) == (1, "", NON_CONSTRUITE + ", relancer\n")
    # La seule ligne ecrite par ce passage est celle de U1 (presente) ; U2 n'en a pas.
    assert sessions_des_lignes(journal) == [*avant, U1]
    assert os.listdir(memoire) == [copie]
    assert _libre(memoire)


def test_horloge_c_une_interruption_de_l_horloge_garde_le_message_d_interruption(
    archive, journal, memoire, ajout_seul, capfd
):
    oublis_dans(archive, U1)
    poser_souvenir(memoire, U1)
    code, out, err = lancer(
        capfd,
        argv(archive / FICHIER, journal, memoire),
        horodater=_horloge(KeyboardInterrupt()),
    )
    assert (code, out, err) == (1, "", INTERROMPU)


def test_ancien_sans_oubli_rend_zero_et_n_ecrit_rien(
    archive, journal, memoire, ajout_seul, capfd
):
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 0, 0), "")
    assert (journal / FICHIER).read_bytes() == b""


def test_relance_apres_succes_ne_reporte_rien_de_plus(
    archive, journal, memoire, ajout_seul, capfd
):
    oublis_dans(archive, U1, P1, U2)
    assert lancer(capfd, argv(archive / FICHIER, journal, memoire))[0] == 0
    neuf = (journal / FICHIER).read_bytes()
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 3, 0), "")
    assert (journal / FICHIER).read_bytes() == neuf


def test_report_partiel_seuls_les_manquants_sont_reportes(
    archive, journal, memoire, ajout_seul, capfd
):
    oublis_dans(archive, U1, P1, U2)
    # Le neuf porte deja U1, et une session que l'ancien ignore (oubliee apres la
    # rotation) : rien ne doit l'en retirer.
    oublis_dans(journal, U1, U3)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(2, 1, 0), "")
    assert sessions_des_lignes(journal) == [U1, U3, P1, U2]
    assert liste_neuf(journal) == {U1, U2, U3, P1}


def test_les_copies_d_une_session_reportee_sont_retirees(
    archive, journal, memoire, ajout_seul, capfd
):
    # Une copie restee (echec ancien de f2, restauration) : le report l'oublie.
    poser_souvenir(memoire, U1)
    poser_souvenir(memoire, P1, DATE_1)
    poser_souvenir(memoire, P1, DATE_2)
    temoin = poser_souvenir(memoire, U3)
    oublis_dans(archive, U1, P1)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(2, 0, 3), "")
    assert os.listdir(memoire) == [temoin]
    assert liste_neuf(journal) == {U1, P1}


def test_une_copie_a_autre_lien_dur_est_retiree_bilan_puis_code_un(
    archive, journal, memoire, ajout_seul, capfd, tmp_path
):
    copie = poser_souvenir(memoire, U1)
    os.link(memoire / copie, tmp_path / "ailleurs")
    oublis_dans(archive, U1, U2)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert code == 1
    assert out == bilan(2, 0, 1)
    assert err == (
        PREFIXE + "attention, 1 fichier(s) ont un autre lien dur : si l'oubli se "
        "poursuit, le contenu survit sous un autre nom\n"
        + PREFIXE
        + "1 copie(s) retiree(s) avai(en)t un autre lien dur : le contenu survit "
        "sous un autre nom\n"
    )
    assert os.listdir(memoire) == []
    assert (tmp_path / "ailleurs").exists()
    assert liste_neuf(journal) == {U1, U2}
    propre(err, tmp_path, U1, U2)


def test_une_copie_non_retirable_arrete_le_report_avant_sa_ligne(
    archive, journal, memoire, ajout_seul, capfd, tmp_path
):
    # U1 se reporte ; U2 a une « copie » qui est un repertoire : refus avant la ligne.
    (memoire / f"{DATE_1}_{U2}.json").mkdir()
    oublis_dans(archive, U1, U2)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "type, 1 oubli(s) reporte(s), relancer\n"
    assert liste_neuf(journal) == {U1}
    propre(err, tmp_path, U1, U2)


# --- Ancien refuse -------------------------------------------------------------------


def _modifier(fichier: Path, transformation) -> None:
    fichier.write_bytes(transformation(fichier.read_bytes()))


ALTERATIONS = {
    "octet_change": lambda d: d.replace(U2.encode(), U3.encode()),
    "tronque_en_milieu_de_ligne": lambda d: d[:-7],
    "premiere_ligne_retiree": lambda d: d.split(b"\n", 1)[1],
    "ligne_etrangere_ajoutee": lambda d: d + b'{"v":3}\n',
    "lignes_permutees": lambda d: (
        b"\n".join([d.splitlines()[1], d.splitlines()[0], *d.splitlines()[2:]]) + b"\n"
    ),
}


@pytest.mark.parametrize("alteration", sorted(ALTERATIONS))
def test_ancien_altere_code_un_rien_reporte_rien_retire(
    archive, journal, memoire, ajout_seul, capfd, tmp_path, alteration
):
    copie = poser_souvenir(memoire, U1)
    oublis_dans(archive, U1, U2, P1)
    _modifier(archive / FICHIER, ALTERATIONS[alteration])
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "ancien journal altere, rien n'est reporte\n"
    assert (journal / FICHIER).read_bytes() == b""
    assert os.listdir(memoire) == [copie]
    propre(err, tmp_path, U1, U2, P1)


def _absent(archive, tmp_path):
    return archive / "absent.jsonl"


def _mode_640(archive, tmp_path):
    (archive / FICHIER).chmod(0o640)
    return archive / FICHIER


def _mode_644(archive, tmp_path):
    (archive / FICHIER).chmod(0o644)
    return archive / FICHIER


def _parent_ouvert(archive, tmp_path):
    archive.chmod(0o750)
    return archive / FICHIER


def _lien_symbolique(archive, tmp_path):
    (archive / "lien.jsonl").symlink_to(archive / FICHIER)
    return archive / "lien.jsonl"


def _autre_lien_dur(archive, tmp_path):
    os.link(archive / FICHIER, tmp_path / "second")
    return archive / FICHIER


def _repertoire(archive, tmp_path):
    (archive / "rep.jsonl").mkdir(mode=0o700)
    return archive / "rep.jsonl"


@pytest.mark.parametrize(
    "preparer",
    [
        _absent,
        _mode_640,
        _mode_644,
        _parent_ouvert,
        _lien_symbolique,
        _autre_lien_dur,
        _repertoire,
    ],
    ids=lambda f: f.__name__.lstrip("_"),
)
def test_ancien_illisible_code_un_rien_reporte(
    archive, journal, memoire, ajout_seul, capfd, tmp_path, preparer
):
    oublis_dans(archive, U1)
    ancien = preparer(archive, tmp_path)
    code, out, err = lancer(capfd, argv(ancien, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "ancien journal illisible, rien n'est reporte\n"
    assert (journal / FICHIER).read_bytes() == b""
    propre(err, tmp_path, U1)


@pytest.mark.parametrize("forme", ["direct", "detour"])
def test_ancien_qui_est_le_journal_en_service_est_refuse(
    journal, memoire, ajout_seul, capfd, tmp_path, forme
):
    # Rotation non faite : `--ancien` designe le fichier en service. Sans ce refus,
    # l'outil dirait « tout present » sans qu'aucun report n'ait eu lieu.
    oublis_dans(journal, U1)
    avant = (journal / FICHIER).read_bytes()
    ancien = (
        journal / FICHIER
        if forme == "direct"
        else journal / "." / ".." / "journal" / FICHIER
    )
    code, out, err = lancer(capfd, argv(ancien, journal, memoire))
    assert (code, out) == (1, "")
    assert (
        err
        == PREFIXE + "l'ancien journal est le journal en service, rien n'est reporte\n"
    )
    assert (journal / FICHIER).read_bytes() == avant


def test_journal_neuf_altere_code_un_rien_reporte(
    archive, journal, memoire, ajout_seul, capfd, tmp_path
):
    oublis_dans(archive, U1)
    oublis_dans(journal, U3)
    _modifier(journal / FICHIER, lambda d: d[:-3])
    avant = (journal / FICHIER).read_bytes()
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "journal altere, rien n'est reporte\n"
    assert (journal / FICHIER).read_bytes() == avant


def test_journal_neuf_absent_code_un_relancer(
    archive, journal, memoire, ajout_seul, capfd, tmp_path
):
    oublis_dans(archive, U1)
    (journal / FICHIER).unlink()
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "journal indisponible, rien n'est reporte, relancer\n"
    propre(err, tmp_path, U1)


def test_sans_attribut_ajout_seul_le_journal_neuf_est_refuse(
    archive, journal, memoire, capfd, tmp_path
):
    # Sans injection : le neuf sans +a (chattr oublie a l'etape 3) n'est pas lu.
    oublis_dans(archive, U1)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "journal indisponible, rien n'est reporte, relancer\n"
    assert (journal / FICHIER).read_bytes() == b""


# --- Arguments -----------------------------------------------------------------------


def _argv_invalides(ancien: Path, journal: Path, memoire: Path) -> dict[str, list[str]]:
    a, j, m = str(ancien), str(journal), str(memoire)
    return {
        "ancien_relatif": [
            "--ancien",
            "archive/journal.jsonl",
            "--journal",
            j,
            "--memoire",
            m,
        ],
        "journal_relatif": ["--ancien", a, "--journal", "journal", "--memoire", m],
        "memoire_relative": ["--ancien", a, "--journal", j, "--memoire", "memoire"],
        "ancien_vide": ["--ancien", "", "--journal", j, "--memoire", m],
        "journal_vide": ["--ancien", a, "--journal", "", "--memoire", m],
        "sans_ancien": ["--journal", j, "--memoire", m],
        "sans_journal": ["--ancien", a, "--memoire", m],
        "sans_memoire": ["--ancien", a, "--journal", j],
        "rien": [],
        "ancien_repete": ["--ancien", a, "--ancien", a, "--journal", j, "--memoire", m],
        "memoire_repetee": [
            "--ancien",
            a,
            "--journal",
            j,
            "--memoire",
            m,
            "--memoire",
            m,
        ],
        "positionnel_en_trop": ["--ancien", a, "--journal", j, "--memoire", m, "x"],
        "abreviation": ["--anc", a, "--journal", j, "--memoire", m],
        "aide": ["-h"],
        "option_inconnue": ["--ancien", a, "--journal", j, "--memoire", m, "--force"],
    }


@pytest.mark.parametrize(
    "cas", sorted(_argv_invalides(Path("/a"), Path("/j"), Path("/m")))
)
def test_arguments_invalides_code_deux_rien_lu_ni_reporte(
    archive, journal, memoire, ajout_seul, capfd, tmp_path, monkeypatch, cas
):
    poser_souvenir(memoire, U1)
    oublis_dans(archive, U1)
    # Un chemin relatif ne doit pas etre resolu contre le repertoire courant.
    monkeypatch.chdir(tmp_path)
    avant = sorted(os.listdir(memoire))
    code, out, err = lancer(
        capfd, _argv_invalides(archive / FICHIER, journal, memoire)[cas]
    )
    assert (code, out, err) == (rep.Sortie.ARGUMENTS, "", ARGUMENTS)
    assert code == 2
    assert (journal / FICHIER).read_bytes() == b""
    assert sorted(os.listdir(memoire)) == avant


# --- H2 : l'ancien grandit pendant le report -----------------------------------------


def test_un_oubli_ajoute_a_l_ancien_pendant_le_report_est_rattrape(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch
):
    oublis_dans(archive, U1)
    appels = []

    def ecrire_puis_tardif(repertoire, entree):
        # Un ecrivain ouvert avant le deplacement ajoute a l'ancien pendant le report.
        if not appels:
            oublis_dans(archive, X)
        appels.append(entree)
        return ecrire_ao(repertoire, entree)

    monkeypatch.setattr(rep, "ecrire", ecrire_puis_tardif)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(2, 0, 0), "")
    assert liste_neuf(journal) == {U1, X}
    assert sessions_oubliees_archive(archive / FICHIER)[0] <= liste_neuf(journal)


def test_une_ligne_non_oubli_ajoutee_a_l_ancien_ne_reporte_rien_de_plus(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch
):
    # L'ancien change (un oubli deja present ajoute de nouveau) sans nouvelle session.
    oublis_dans(archive, U1)
    deja = []

    def ecrire_puis_doublon(repertoire, entree):
        if not deja:
            oublis_dans(archive, U1)
            deja.append(1)
        return ecrire_ao(repertoire, entree)

    monkeypatch.setattr(rep, "ecrire", ecrire_puis_doublon)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(1, 0, 0), "")
    assert sessions_des_lignes(journal) == [U1]


def _neuf_qui_fait_grandir_l_ancien(monkeypatch, archive, combien: int) -> list[str]:
    """A chacune des `combien` premieres lectures du neuf, un nouvel oubli arrive a
    l'ancien : chaque tour en trouve un de plus a reporter."""
    ajoutes: list[str] = []

    def lire(repertoire, **options):
        if len(ajoutes) < combien:
            session = f"5e55a01c-0000-4000-8000-{len(ajoutes):012x}"
            oublis_dans(archive, session)
            ajoutes.append(session)
        return lire_ao(repertoire, **options)

    monkeypatch.setattr(rep, "sessions_oubliees", lire)
    return ajoutes


def test_l_ancien_qui_change_au_plus_tours_max_moins_un_fois_est_reporte(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch
):
    oublis_dans(archive, U1)
    ajoutes = _neuf_qui_fait_grandir_l_ancien(monkeypatch, archive, rep.TOURS_MAX - 1)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(rep.TOURS_MAX, 0, 0), "")
    assert liste_neuf(journal) == {U1, *ajoutes}


def test_l_ancien_qui_change_a_chaque_tour_est_refuse_puis_la_relance_complete(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path
):
    assert rep.TOURS_MAX == 5
    oublis_dans(archive, U1)
    _neuf_qui_fait_grandir_l_ancien(monkeypatch, archive, 10**6)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    # Tour 1 : U1 ; tours 2 a 5 : l'ajout du tour precedent.
    assert err == (
        PREFIXE + f"l'ancien journal change encore, {rep.TOURS_MAX} oubli(s) "
        "reporte(s), relancer\n"
    )
    propre(err, tmp_path, U1)
    # L'ecrivain s'arrete : la relance reporte le dernier ajout et verifie l'inclusion.
    monkeypatch.setattr(rep, "sessions_oubliees", lire_ao)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(1, rep.TOURS_MAX, 0), "")
    assert sessions_oubliees_archive(archive / FICHIER)[0] == liste_neuf(journal)


# --- Pannes et interruption ----------------------------------------------------------


LIGNE_EN_COURS = "journal indisponible, la ligne d'oubli en cours peut etre ecrite, "


def _ecrire_en_panne(apres: int, erreur: BaseException):
    faits = []

    def ecrire(repertoire, entree):
        if len(faits) >= apres:
            raise erreur
        faits.append(entree)
        return ecrire_ao(repertoire, entree)

    return ecrire


@pytest.mark.parametrize(
    ("apres", "attendu"),
    [
        (0, LIGNE_EN_COURS + "relancer\n"),
        (1, LIGNE_EN_COURS + "1 oubli(s) reporte(s), relancer\n"),
        (2, LIGNE_EN_COURS + "2 oubli(s) reporte(s), relancer\n"),
    ],
)
def test_journal_indisponible_au_milieu_code_un_puis_relance_complete(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path, apres, attendu
):
    copie = poser_souvenir(memoire, U3)
    oublis_dans(archive, U1, U2, U3)
    monkeypatch.setattr(
        rep, "ecrire", _ecrire_en_panne(apres, JournalIndisponible("panne"))
    )
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + attendu
    assert "panne" not in err
    propre(err, tmp_path, U1, U2, U3)
    assert liste_neuf(journal) == frozenset(sorted([U1, U2, U3])[:apres])
    # La ligne de U3 n'est pas ecrite : sa copie n'est pas retiree.
    assert os.listdir(memoire) == [copie]
    monkeypatch.setattr(rep, "ecrire", ecrire_ao)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(3 - apres, apres, 1), "")
    assert liste_neuf(journal) == {U1, U2, U3}
    assert os.listdir(memoire) == []


@pytest.mark.parametrize(
    "erreur",
    [KeyboardInterrupt(), OSError(28, "plein"), RuntimeError("imprevu")],
    ids=["interruption", "oserror", "imprevu"],
)
def test_interruption_ou_imprevu_message_honnete_puis_relance_complete(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path, erreur
):
    oublis_dans(archive, U1, P1, U2)
    monkeypatch.setattr(rep, "ecrire", _ecrire_en_panne(1, erreur))
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (1, "", INTERROMPU)
    assert len(liste_neuf(journal)) == 1
    monkeypatch.setattr(rep, "ecrire", ecrire_ao)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(2, 1, 0), "")
    assert liste_neuf(journal) == {U1, P1, U2}


def test_une_ecriture_perdue_est_vue_par_la_verification_finale(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path
):
    # `ecrire` rend sans ecrire : seule l'inclusion finale le voit.
    oublis_dans(archive, U1, U2)
    monkeypatch.setattr(rep, "ecrire", lambda repertoire, entree: None)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out) == (1, "")
    assert err == PREFIXE + "report incomplet, 2 oubli(s) reporte(s), relancer\n"
    assert liste_neuf(journal) == frozenset()


# --- Panne apres la ligne : la relance retire les copies (H7) ------------------------


def _fsync_en_panne_sur_le_journal(monkeypatch, erreur: BaseException) -> None:
    """Le vrai `journal.ecrire` ecrit la ligne entiere, puis `fsync` du journal
    echoue une fois (les autres descripteurs gardent le vrai `fsync`)."""
    vrai = os.fsync
    pannes = []

    def fsync(fd):
        cible = os.readlink(f"/proc/self/fd/{fd}")
        if cible.endswith("/journal/" + FICHIER) and not pannes:
            pannes.append(fd)
            raise erreur
        return vrai(fd)

    monkeypatch.setattr(os, "fsync", fsync)


@pytest.mark.parametrize(
    ("erreur", "attendu"),
    [
        (OSError(5, "EIO"), PREFIXE + LIGNE_EN_COURS + "relancer\n"),
        (KeyboardInterrupt(), INTERROMPU),
    ],
    ids=["fsync_eio", "interruption"],
)
def test_relance_apres_panne_post_ligne_retire_la_copie_sans_perdre_de_ligne(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path, erreur, attendu
):
    oublis_dans(archive, P1)
    copie = poser_souvenir(memoire, P1)
    temoin = poser_souvenir(memoire, U3)
    _fsync_en_panne_sur_le_journal(monkeypatch, erreur)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (1, "", attendu)
    assert "rien n'est reporte" not in err
    propre(err, tmp_path, P1)
    # La ligne est ecrite, la copie reste : la liste du neuf ne l'attrape pas seule.
    assert liste_neuf(journal) == {P1}
    assert copie in os.listdir(memoire)
    # La relance retire la copie, code 0, une copie comptee a part.
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 1, 1), "")
    assert os.listdir(memoire) == [temoin]
    assert liste_neuf(journal) == {P1}
    assert set(sessions_des_lignes(journal)) == {P1}
    assert verifier_chaine(journal / FICHIER) == len(sessions_des_lignes(journal))
    # Un oubli de plus a retire la copie, pas davantage : la relance suivante est vide.
    lignes = (journal / FICHIER).read_bytes()
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 1, 0), "")
    assert (journal / FICHIER).read_bytes() == lignes


def test_session_presente_avec_plusieurs_copies_les_retire_toutes_et_les_compte(
    archive, journal, memoire, ajout_seul, capfd
):
    oublis_dans(archive, P1)
    oublis_dans(journal, P1)
    poser_souvenir(memoire, P1, DATE_1)
    poser_souvenir(memoire, P1, DATE_2)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 1, 2), "")
    assert os.listdir(memoire) == []
    assert liste_neuf(journal) == {P1}


def test_session_presente_sans_copie_n_ajoute_aucune_ligne(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch
):
    oublis_dans(archive, U1, U2)
    oublis_dans(journal, U1)
    temoin = poser_souvenir(memoire, U3)
    ecrites = []

    def ecrire(repertoire, entree):
        ecrites.append(entree)
        return ecrire_ao(repertoire, entree)

    monkeypatch.setattr(rep, "ecrire", ecrire)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(1, 1, 0), "")
    assert sessions_des_lignes(journal) == [U1, U2]
    assert len(ecrites) == 1
    assert os.listdir(memoire) == [temoin]
    neuf = (journal / FICHIER).read_bytes()
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 2, 0), "")
    assert (journal / FICHIER).read_bytes() == neuf
    assert len(ecrites) == 1


def test_refus_apres_la_ligne_d_une_reprise_dit_relancer_sans_rien_n_est_reporte(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path
):
    # La session est deja dans le neuf (reprise) ; sa copie ne peut pas etre retiree
    # une fois la ligne repetee (memoire fermee en ecriture par la ligne).
    oublis_dans(archive, P1)
    oublis_dans(journal, P1)
    poser_souvenir(memoire, P1)

    def ecrire(repertoire, entree):
        resultat = ecrire_ao(repertoire, entree)
        memoire.chmod(0o500)
        return resultat

    monkeypatch.setattr(rep, "ecrire", ecrire)
    try:
        code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    finally:
        memoire.chmod(0o700)
    assert (code, out) == (1, "")
    assert err.startswith(PREFIXE) and err.endswith(", relancer\n")
    assert "rien n'est reporte" not in err
    assert "oubli(s) reporte(s)" not in err
    propre(err, tmp_path, P1)
    assert len(sessions_des_lignes(journal)) == 2
    # La relance, memoire rouverte, retire la copie.
    monkeypatch.setattr(rep, "ecrire", ecrire_ao)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(0, 1, 1), "")
    assert os.listdir(memoire) == []


# --- Verrou de la memoire ------------------------------------------------------------


def _tenir_verrou(memoire: Path) -> int:
    fd = os.open(memoire, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def _libre(memoire: Path) -> bool:
    fd = os.open(memoire, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def test_memoire_occupee_code_un_relancer_rien_reporte_puis_relance(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch, tmp_path
):
    # Seule l'attente est raccourcie (10 s par defaut) : le vrai verrou est pris.
    monkeypatch.setattr(
        rep,
        "verrouiller_memoire",
        functools.partial(souvenirs.verrouiller_memoire, attente=0),
    )
    copie = poser_souvenir(memoire, U1)
    oublis_dans(archive, U1, U2)
    porteur = _tenir_verrou(memoire)
    try:
        code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    finally:
        os.close(porteur)
    assert (code, out) == (1, "")
    assert err == PREFIXE + "memoire occupee, rien n'est reporte, relancer\n"
    assert (journal / FICHIER).read_bytes() == b""
    assert os.listdir(memoire) == [copie]
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, memoire))
    assert (code, out, err) == (0, bilan(2, 0, 1), "")
    assert os.listdir(memoire) == []
    # Le verrou est rendu a la fin.
    assert _libre(memoire)


def test_le_verrou_est_tenu_pendant_l_ecriture_de_chaque_ligne(
    archive, journal, memoire, ajout_seul, capfd, monkeypatch
):
    # Exclusion oubli / ecriture de souvenir : chaque ligne s'ecrit verrou tenu.
    oublis_dans(archive, U1, P1)
    vus = []

    def ecrire(repertoire, entree):
        vus.append(_libre(memoire))
        return ecrire_ao(repertoire, entree)

    monkeypatch.setattr(rep, "ecrire", ecrire)
    assert lancer(capfd, argv(archive / FICHIER, journal, memoire))[0] == 0
    assert vus == [False, False]
    assert _libre(memoire)


def test_memoire_absente_code_un_sans_chemin(
    archive, journal, tmp_path, ajout_seul, capfd
):
    oublis_dans(archive, U1)
    code, out, err = lancer(capfd, argv(archive / FICHIER, journal, tmp_path / "rien"))
    assert (code, out) == (1, "")
    assert err.startswith(PREFIXE) and err.endswith(", rien n'est reporte\n")
    assert "occupee" not in err
    propre(err, tmp_path, U1)
    assert (journal / FICHIER).read_bytes() == b""


# --- Procedure §3.5 bout en bout -----------------------------------------------------


def test_procedure_de_rotation_bout_en_bout(
    tmp_path, memoire, journal_prive, capfd, monkeypatch
):
    """`docs/EXPLOITATION.md` §3.5 en local : journal reel ecrit par `sophia-oublier`,
    rotation par `mv` dans le meme repertoire, journal recree, report. Sans root :
    `chattr -a/+a` ne sont pas joues, l'attribut est injecte (`ecrire`,
    `sessions_oubliees`) ; `sudo -u sophia` non joue (un seul compte)."""
    repertoire = tmp_path / "srv-journal"
    repertoire.mkdir()
    repertoire.chmod(0o700)
    journal_prive(repertoire)
    monkeypatch.setattr(commande, "ecrire", ecrire_ao)
    monkeypatch.setattr(rep, "ecrire", ecrire_ao)
    monkeypatch.setattr(rep, "sessions_oubliees", lire_ao)

    def oublier(session: str) -> int:
        capfd.readouterr()
        code = commande.main(
            ["--memoire", str(memoire), "--journal", str(repertoire), "--", session]
        )
        capfd.readouterr()
        return code

    # f2 (sessions prefixes, avec copie), puis oublis anticipes d'identifiants.
    poser_souvenir(memoire, P1)
    assert oublier(P1) == 0
    assert oublier(U1) == 3
    poser_souvenir(memoire, U2)
    assert oublier(U2) == 0
    oublis = lire_ao(repertoire)[0]
    assert oublis == {P1, U1, U2}
    # 1. La chaine tient.
    assert verifier_chaine(repertoire / FICHIER) == 3
    # 2. Deplacer dans le meme repertoire ; 3. recreer le journal.
    ancien = repertoire / "journal-20261117.jsonl"
    os.rename(repertoire / FICHIER, ancien)
    journal_prive(repertoire)
    assert lire_ao(repertoire)[0] == frozenset()
    # 4. Reporter.
    code, out, err = lancer(capfd, argv(ancien, repertoire, memoire))
    assert (code, out, err) == (0, bilan(3, 0, 0), "")
    assert lire_ao(repertoire)[0] == sessions_oubliees_archive(ancien)[0] == oublis
    assert verifier_chaine(repertoire / FICHIER) == 3
    # Relancer jusqu'au code 0 est sur.
    assert lancer(capfd, argv(ancien, repertoire, memoire)) == (0, bilan(0, 3, 0), "")
    # Le journal neuf reste utilisable par `sophia-oublier`.
    assert oublier(U3) == 3
    assert lire_ao(repertoire)[0] == oublis | {U3}
