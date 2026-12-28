"""Lot M-b1 : un souvenir se remplace quand sa conversation continue.

Contrat : registre `sophia-memoire-auto-contrat-mb.md`, §2.3 (`dernier_tour`,
`remplacer_souvenir`, ordre des ecritures, table des pannes, recence), §2.2 point 6
(les tours masques avant le modele, le souvenir avant l'ecriture) et §4 (courses). Les
attendus partent de ces textes, pas du code.

Tout s'ecrit sous `tmp_path`. Les courses et les pannes sont injectees a un point
precis (remplacement d'une fonction de `os`, action pendant l'appel au faux modele),
jamais attendues. L'arret brutal est un vrai SIGKILL, dans un processus fils.
"""

# ruff: noqa: F811 - `memoire` et `monde`, fixtures importees, sont aussi des parametres.

import errno
import os
import random
import signal
import stat
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import date as Date

import pytest
from test_resumer import (
    DATE,
    DERNIER_TOUR,
    PREFIXE,
    _etat_memoire,
    _horloge,
    _modele_interdit,
    a_jour,
    monde,  # noqa: F401 - fixture partagee
    refus,
)
from test_resumer import souvenir as souvenir_resume
from test_souvenirs import (
    a_cout,
    brut,
    descripteurs,
    ecrire,
    memoire,  # noqa: F401 - fixture partagee
    relire,
    sess,
    souvenir,
)
from test_transcription_claude_code import SESSION, base, humain, sophia
from test_transcription_claude_code import ecrire as ecrire_transcription

from sophia import souvenirs as mod
from sophia.journal import ABSENT, Evenement
from sophia.oubli import _entree as ligne_oubli
from sophia.souvenirs import (
    LECTURES_MAX,
    RENDU_MAX,
    CodeEcriture,
    CodeIllisible,
    CodeSouvenir,
    Ecart,
    EcritureRefusee,
    SouvenirInvalide,
    canonique_souvenir,
    longueur_echappee,
    nom_souvenir,
    refus_de_remplacement,
    remplacer_souvenir,
    rendre_souvenir,
    valider_souvenir,
    verrouiller_memoire,
)

JOUR = Date(2026, 12, 31)
T1 = "2026-11-15T10:00:00.000Z"
T2 = "2026-11-15T10:00:00.001Z"  # une milliseconde apres : la plus petite avance
T3 = "2026-11-16T09:30:00.000Z"
FUTUR = "2027-03-01T08:00:00.000Z"  # apres JOUR
NOM = f"2026-11-15_{sess(1)}.json"
# Numeros fictifs aux cles justes, et leur marque (contrat §2.2).
RN = "85.07.30-033.28"
IBAN = "BE68 5390 0754 7034"
CARTE = "4111 1111 1111 1111"
AUTRE_SESSION = "5e55a01c-0000-4000-8000-0000000000c2"


def version(tour: str | None, texte: str = "version", **modif):
    """Un souvenir de la session 1, reconnaissable a son resume."""
    return replace(souvenir(1, resume=texte, **modif), dernier_tour=tour)


def remplacer(rep, s, apports=None) -> str:
    """Sans `apports` : une conversation dont l'horloge n'a jamais recule, donc tous les
    instants connus du banc jusqu'au dernier tour de `s`, et aucun au-dela."""
    if apports is None:
        tour = s.dernier_tour or T3
        apports = {t for t in (T1, T2, T3) if t < tour} | {tour}
    return remplacer_souvenir(rep, s, apports=frozenset(apports), aujourd_hui=JOUR)


def code_refus(rep, s, apports=None) -> CodeEcriture:
    fd = descripteurs()
    with pytest.raises(EcritureRefusee) as info:
        remplacer(rep, s, apports)
    assert descripteurs() == fd
    return info.value.code


# --- 1. Le champ `dernier_tour` ---------------------------------------------------


def test_un_souvenir_sans_dernier_tour_reste_canonique_octet_pour_octet(memoire):
    # Les octets d'avant le lot, ecrits a la main : le souvenir reel sur la VM.
    octets = (
        '{"affirmations_utilisateur":[{"date":"2026-11-15","texte":"l\'été compte"}],'
        '"date":"2026-11-15","positions_sophia":["Sophia a objecté."],'
        '"resume":"Nous avons parlé.",'
        f'"session":"{sess(1)}"}}'
    ).encode()
    chemin = memoire / NOM
    chemin.write_bytes(octets)
    chemin.chmod(0o400)
    releve = relire(memoire)
    assert releve.ecartes == ()
    (relu,) = releve.souvenirs
    assert relu.dernier_tour is None
    assert canonique_souvenir(relu) == octets
    # et il se remplace, sans changer de nom
    neuf = version(T1, "neuf")
    assert remplacer(memoire, neuf) == NOM
    assert os.listdir(memoire) == [NOM]
    assert relire(memoire).souvenirs == (neuf,)


def test_dernier_tour_s_ecrit_et_se_relit_a_l_identique(memoire):
    s = version(T3)
    assert f'"dernier_tour":"{T3}"'.encode() in canonique_souvenir(s)
    ecrire(memoire, s)
    assert relire(memoire).souvenirs == (s,)


@pytest.mark.parametrize(
    "valeur",
    [
        None,
        "",
        0,
        True,
        [T1],
        "2026-11-15",
        "2026-11-15T10:00:00Z",
        "2026-11-15T10:00:00.000",
        "2026-11-15T10:00:00.000+00:00",
        "2026-11-15t10:00:00.000z",
        "2026-11-15 10:00:00.000Z",
        "2026-11-15T10:00:00.000000Z",
        "2026-02-30T10:00:00.000Z",
        "2026-11-15T24:00:00.000Z",
        "2026-11-15T10:60:00.000Z",
        "2026-11-15T10:00:60.000Z",
        "٢026-11-15T10:00:00.000Z",
        T1 + "\n",
        " " + T1,
    ],
    ids=repr,
)
def test_un_dernier_tour_hors_grammaire_est_refuse(valeur):
    with pytest.raises(SouvenirInvalide) as info:
        valider_souvenir(brut(dernier_tour=valeur))
    assert info.value.code in (CodeSouvenir.TYPE, CodeSouvenir.DATE)
    assert info.value.args[1] == "$.dernier_tour"


def test_dernier_tour_n_entre_pas_dans_le_rendu_ni_dans_sa_borne(memoire):
    plein = valider_souvenir(a_cout(RENDU_MAX, positions=3, affirmations=3))
    date = replace(plein, dernier_tour=T3)
    assert rendre_souvenir(date) == rendre_souvenir(plein)
    assert longueur_echappee(rendre_souvenir(date)) == RENDU_MAX
    ecrire(memoire, date)
    assert relire(memoire).souvenirs == (date,)


# --- 2. Remplacer, ou refuser en gardant l'ancien ---------------------------------


@pytest.mark.parametrize("ancien_tour", [None, T1])
def test_un_dernier_tour_plus_recent_remplace_sous_le_meme_nom(
    memoire,
    ancien_tour,
):
    ecrire(memoire, version(ancien_tour, "ancien"))
    voisin = ecrire(memoire, souvenir(2))
    octets_voisin = (memoire / voisin).read_bytes()
    neuf = version(T2, "neuf")
    assert remplacer(memoire, neuf) == NOM
    assert sorted(os.listdir(memoire)) == sorted([NOM, voisin])
    assert (memoire / NOM).read_bytes() == canonique_souvenir(neuf)  # rien de l'ancien
    etat = os.lstat(memoire / NOM)
    assert stat.S_IMODE(etat.st_mode) == 0o400 and etat.st_nlink == 1
    assert (memoire / voisin).read_bytes() == octets_voisin


def test_la_date_de_l_ancien_est_gardee_si_la_nouvelle_est_posterieure(memoire):
    ecrire(memoire, version(T1, "ancien"))
    neuf = replace(souvenir(1, "2026-11-20"), dernier_tour="2026-11-20T08:00:00.000Z")
    assert remplacer(memoire, neuf) == NOM
    assert os.listdir(memoire) == [NOM]
    releve = relire(memoire)
    assert releve.ecartes == ()
    assert releve.souvenirs == (replace(neuf, date="2026-11-15"),)


def _deux_noms(rep):
    ecrire(rep, version(T1))
    double = version(T1, date="2026-11-14")
    chemin = rep / nom_souvenir(double)
    chemin.write_bytes(canonique_souvenir(double))
    chemin.chmod(0o400)


def _non_canonique(rep):
    chemin = rep / NOM
    chemin.write_bytes(canonique_souvenir(version(T1)) + b"\n")
    chemin.chmod(0o400)


def _mode_ouvert(rep):
    ecrire(rep, version(T1))
    (rep / NOM).chmod(0o600)


REFUS = {
    "meme_tour": (lambda r: ecrire(r, version(T1)), version(T1, "x"), "A_JOUR"),
    "couvre_moins": (
        lambda r: ecrire(r, version(T2)),
        version(T1, "x"),
        "COUVRE_MOINS",
    ),
    "date_anterieure": (
        lambda r: ecrire(r, version(T1)),
        version(T3, "x", date="2026-11-14"),
        "DATE_ANTERIEURE",
    ),
    "date_anterieure_ancien_sans_tour": (
        lambda r: ecrire(r, version(None)),
        version(T3, "x", date="2026-11-14"),
        "DATE_ANTERIEURE",
    ),
    # Le jour du souvenir, jamais celui de son dernier tour (S2).
    "date_future": (
        lambda r: ecrire(r, version(T1)),
        version(T3, "x", date="2027-01-01"),
        "FUTUR",
    ),
    "doublon": (_deux_noms, version(T3, "x"), "ECARTE"),
    "non_canonique": (_non_canonique, version(T3, "x"), "ECARTE"),
    "mode": (_mode_ouvert, version(T3, "x"), "ECARTE"),
    "absent": (lambda r: ecrire(r, souvenir(2)), version(T3, "x"), "ABSENT"),
}


@pytest.mark.parametrize("cas", sorted(REFUS))
def test_chaque_refus_garde_l_ancien_intact(memoire, cas):
    poser, neuf, code = REFUS[cas]
    poser(memoire)
    avant = _etat_memoire(memoire)
    assert code_refus(memoire, neuf) is CodeEcriture[code]
    assert _etat_memoire(memoire) == avant  # inode compris : rien n'est reecrit


def test_un_remplacant_sans_dernier_tour_est_refuse(memoire):
    ecrire(memoire, version(T1))
    avant = _etat_memoire(memoire)
    with pytest.raises(SouvenirInvalide):
        remplacer(memoire, version(None, "x"))
    assert _etat_memoire(memoire) == avant


@pytest.mark.parametrize(
    ("neuf", "admis"),
    [(T1, False), (T3, True)],
    ids=["plus_tot", "plus_tard"],
)
def test_couvrir_moins_exige_l_ancien_absent_et_le_nouveau_anterieur(
    memoire,
    neuf,
    admis,
):
    # S8. T2, l'ancien, absent des apports : seul un nouveau qui lui est anterieur est
    # refuse. Present, il ne refuse rien, quelle que soit l'heure du nouveau.
    ecrire(memoire, version(T2, "ancien"))
    remplacant = version(neuf, "neuf")
    if admis:
        assert remplacer(memoire, remplacant, {T1, neuf}) == NOM
    else:
        avant = _etat_memoire(memoire)
        code = code_refus(memoire, remplacant, {T1, neuf})
        assert code is CodeEcriture.COUVRE_MOINS
        assert _etat_memoire(memoire) == avant
        assert remplacer(memoire, remplacant, {T1, T2, neuf}) == NOM
    assert relire(memoire).souvenirs == (remplacant,)


@pytest.mark.parametrize(
    ("ancien", "date", "neuf", "apports", "attendu"),
    [
        (T2, "2026-11-15", T2, {T1, T2}, "A_JOUR"),
        (T2, "2026-11-14", T2, {T2}, "A_JOUR"),
        (T2, "2026-11-15", T3, {T1, T3}, None),
        (T2, "2026-11-14", T3, {T1, T3}, "DATE_ANTERIEURE"),
        (T2, "2026-11-15", T1, {T1}, "COUVRE_MOINS"),
        (T2, "2026-11-15", T3, {T1, T2, T3}, None),
        (T2, "2026-11-15", T1, {T1, T2}, None),
        (T2, "2026-11-14", T1, {T1, T2}, "DATE_ANTERIEURE"),
        (T2, "2026-11-16", T1, {T1, T2}, None),
        (None, "2026-11-15", T1, {T1}, None),
        (None, "2026-11-14", T1, {T1}, "DATE_ANTERIEURE"),
    ],
)
def test_la_decision_de_remplacement(ancien, date, neuf, apports, attendu):
    rendu = refus_de_remplacement(version(ancien), date, neuf, frozenset(apports))
    assert rendu is (None if attendu is None else CodeEcriture[attendu])


def test_un_dernier_tour_futur_s_ecrit_se_remplace_et_se_relit(memoire):
    futur = version(FUTUR, "futur")
    ecrire(memoire, version(T1, "ancien"))
    assert remplacer(memoire, futur) == NOM
    releve = relire(memoire)
    assert (releve.souvenirs, releve.ecartes) == ((futur,), ())
    # L'horloge est corrigee : la suite, plus tot, remplace a son tour.
    suite = version(T3, "suite")
    assert remplacer(memoire, suite, {T1, FUTUR, T3}) == NOM
    assert relire(memoire).souvenirs == (suite,)


# --- 3. Recence -------------------------------------------------------------------


def test_deux_sessions_du_meme_jour_se_classent_par_dernier_tour_pas_par_uuid(memoire):
    tot = replace(souvenir(9), dernier_tour="2026-11-15T08:00:00.000Z")
    tard = replace(souvenir(1), dernier_tour="2026-11-15T20:00:00.000Z")
    ecrire(memoire, tot)
    ecrire(memoire, tard)
    assert relire(memoire).souvenirs == (tard, tot)
    releve = relire(memoire, maximum=1)
    assert releve.souvenirs == (tard,) and releve.non_lus == 1


def test_sans_dernier_tour_un_souvenir_compte_a_minuit_de_sa_date(memoire):
    sans = souvenir(5, "2026-11-15")
    veille = replace(souvenir(6, "2026-11-14"), dernier_tour="2026-11-14T23:59:59.999Z")
    matin = replace(souvenir(1, "2026-11-15"), dernier_tour="2026-11-15T00:00:00.001Z")
    for s in (sans, veille, matin):
        ecrire(memoire, s)
    assert relire(memoire).souvenirs == (matin, sans, veille)


def test_une_ancienne_session_reprise_passe_devant_les_plus_recentes_par_date(memoire):
    reprise = replace(souvenir(1, "2026-10-01"), dernier_tour=T3)
    ecrire(memoire, reprise)
    for i in range(2, 5):
        ecrire(memoire, replace(souvenir(i), dernier_tour=T1))
    assert relire(memoire, maximum=1).souvenirs == (reprise,)


def test_le_dernier_tour_departage_jusqu_au_dernier_candidat_lu(memoire):
    # Le plus recent par `dernier_tour` est le dernier des LECTURES_MAX par le nom.
    for i in range(2, LECTURES_MAX + 1):
        ecrire(memoire, replace(souvenir(i), dernier_tour=T1))
    cible = replace(souvenir(1), dernier_tour=T2)
    ecrire(memoire, cible)
    assert relire(memoire, maximum=1).souvenirs == (cible,)


def test_un_dernier_tour_futur_compte_a_minuit_de_la_date_du_souvenir(memoire):
    lointain = replace(
        souvenir(1, "2026-10-01"), dernier_tour="9999-12-31T00:00:00.000Z"
    )
    # La premiere milliseconde apres le jour de lecture est deja future.
    proche = replace(souvenir(2, "2026-11-15"), dernier_tour="2027-01-01T00:00:00.000Z")
    sans = souvenir(3, "2026-12-01")
    # La derniere milliseconde du jour de lecture ne l'est pas.
    fin = replace(souvenir(4, "2026-09-01"), dernier_tour="2026-12-31T23:59:59.999Z")
    for s in (lointain, sans, fin, proche):
        ecrire(memoire, s)
    releve = relire(memoire)
    assert releve.ecartes == ()
    assert releve.souvenirs == (fin, sans, proche, lointain)
    # Le souvenir relu garde ce qui est ecrit : la regle ne sert qu'au tri.
    assert releve.souvenirs[3].dernier_tour == "9999-12-31T00:00:00.000Z"


@pytest.mark.parametrize("lecture", [Date(2026, 11, 20), JOUR])
def test_des_derniers_tours_de_2099_ne_masquent_jamais_un_plus_recent(memoire, lecture):
    anciens = [
        replace(souvenir(i, f"2026-10-0{i}"), dernier_tour="2099-01-01T00:00:00.000Z")
        for i in range(1, 6)
    ]
    recent = replace(souvenir(6, "2026-11-15"), dernier_tour=T1)
    for s in (*anciens, recent):
        ecrire(memoire, s)
    assert relire(memoire, maximum=1, aujourd_hui=lecture).souvenirs == (recent,)
    rendu = relire(memoire, aujourd_hui=lecture).souvenirs
    assert rendu == (recent, *reversed(anciens))[: len(rendu)]


def test_un_dernier_tour_du_jour_de_lecture_se_trie_a_son_heure(memoire):
    # Dates en ordre inverse des heures : seule l'heure du dernier tour les classe.
    soir = replace(souvenir(1, "2026-10-01"), dernier_tour="2026-12-31T20:00:00.000Z")
    matin = replace(souvenir(2, "2026-11-01"), dernier_tour="2026-12-31T08:00:00.000Z")
    sans = souvenir(3, "2026-12-31")
    for s in (sans, matin, soir):
        ecrire(memoire, s)
    assert relire(memoire).souvenirs == (soir, matin, sans)


def test_un_dernier_tour_cesse_d_etre_futur_quand_son_jour_arrive(memoire):
    demain = replace(souvenir(1), dernier_tour="2026-11-16T10:00:00.000Z")
    apres = replace(souvenir(2, "2026-11-14"), dernier_tour="2026-11-17T10:00:00.000Z")
    for s in (demain, apres):
        ecrire(memoire, s)
    jours = {15: (demain, apres), 16: (demain, apres), 17: (apres, demain)}
    for jour, attendu in jours.items():
        rendu = relire(memoire, aujourd_hui=Date(2026, 11, jour))
        assert rendu.souvenirs == attendu, jour


# --- 4. Ordre des ecritures et table des pannes -----------------------------------


def _intercepter(monkeypatch, etapes):
    """Appelle `etapes(nom, avant, args, kwargs)` avant et apres chaque ecriture de
    `os` ; `fsync` se nomme par ce qu'il synchronise. `rename` ou `replace` : un seul
    nom, le contrat ne choisit pas."""

    def poser(fonction, nommer):
        vraie = getattr(os, fonction)

        def fausse(*a, **k):
            nom = nommer(*a, **k)
            if nom is None:
                return vraie(*a, **k)
            etapes(nom, True, a, k)
            rendu = vraie(*a, **k)
            etapes(nom, False, a, k)
            return rendu

        monkeypatch.setattr(os, fonction, fausse)

    def sync(fd):
        repertoire = stat.S_ISDIR(os.fstat(fd).st_mode)
        return "fsync_repertoire" if repertoire else "fsync_fichier"

    poser("open", lambda c, f, *a, **k: "creation" if f & os.O_CREAT else None)
    poser("write", lambda *a: "ecriture")
    poser("fsync", sync)
    for fonction in ("rename", "replace"):
        poser(fonction, lambda *a, **k: "rename")


AVANT_RENAME = ["creation", "ecriture", "fsync_fichier", "rename"]


def test_l_ordre_est_temporaire_fsync_rename_fsync_du_repertoire(memoire, monkeypatch):
    ecrire(memoire, version(T1, "ancien"))
    neuf = version(T3, "neuf")
    vues = []

    def noter(nom, avant, a, k):
        if not avant:
            return
        vues.append(nom)
        presents = os.listdir(memoire)
        assert [n for n in presents if n.endswith(".json")] == [NOM]  # jamais un second
        if nom == "rename":
            # Meme repertoire, 0400 et entier avant de prendre le nom.
            assert k["src_dir_fd"] == k["dst_dir_fd"]
            assert os.fstat(k["src_dir_fd"]).st_ino == memoire.stat().st_ino
            etat = os.lstat(memoire / a[0])
            assert stat.S_IMODE(etat.st_mode) == 0o400
            assert (memoire / a[0]).read_bytes() == canonique_souvenir(neuf)

    with monkeypatch.context() as m:
        _intercepter(m, noter)
        remplacer(memoire, neuf)
    assert vues == [*AVANT_RENAME, "fsync_repertoire"]


@pytest.mark.parametrize("numero", [errno.ENOSPC, errno.EIO])
@pytest.mark.parametrize("etape", AVANT_RENAME)
def test_une_panne_avant_le_rename_garde_l_ancien_et_ne_laisse_rien(
    memoire,
    monkeypatch,
    etape,
    numero,
):
    ecrire(memoire, version(T1, "ancien"))
    avant = _etat_memoire(memoire)

    def casser(nom, debut, a, k):
        if debut and nom == etape:
            raise OSError(numero, os.strerror(numero))

    with monkeypatch.context() as m:
        _intercepter(m, casser)
        with pytest.raises(EcritureRefusee) as info:
            remplacer(memoire, version(T3, "neuf"))
    assert (info.value.code, info.value.errno) == (CodeEcriture.ECRITURE, numero)
    assert _etat_memoire(memoire) == avant


def test_une_ecriture_partielle_puis_disque_plein_garde_l_ancien(memoire, monkeypatch):
    ecrire(memoire, version(T1, "ancien"))
    avant = _etat_memoire(memoire)
    vraie = os.write
    appels = []

    def write(fd, octets):
        appels.append(1)
        if len(appels) == 1:
            return vraie(fd, bytes(octets)[:7])
        raise OSError(errno.ENOSPC, "plein")

    with monkeypatch.context() as m:
        m.setattr(os, "write", write)
        assert code_refus(memoire, version(T3, "neuf")) is CodeEcriture.ECRITURE
    assert len(appels) == 2
    assert _etat_memoire(memoire) == avant


def test_une_panne_du_fsync_du_repertoire_laisse_le_nouveau_entier(
    memoire,
    monkeypatch,
):
    ecrire(memoire, version(T1, "ancien"))
    neuf = version(T3, "neuf")

    def casser(nom, debut, a, k):
        if debut and nom == "fsync_repertoire":
            raise OSError(errno.EIO, "panne")

    with monkeypatch.context() as m:
        _intercepter(m, casser)
        with pytest.raises(EcritureRefusee) as info:
            remplacer(memoire, neuf)
    assert info.value.code is CodeEcriture.SYNCHRONISATION  # ni succes, ni « perdu »
    assert info.value.errno == errno.EIO
    assert os.listdir(memoire) == [NOM]
    assert relire(memoire).souvenirs == (neuf,)


@pytest.mark.parametrize(
    ("etape", "avant_etape", "reste"),
    [
        ("creation", True, "ancien"),
        ("creation", False, "ancien"),
        ("ecriture", False, "ancien"),
        ("fsync_fichier", False, "ancien"),
        ("rename", True, "ancien"),
        ("rename", False, "neuf"),
        ("fsync_repertoire", True, "neuf"),
        ("fsync_repertoire", False, "neuf"),
    ],
)
def test_un_arret_brutal_laisse_l_ancien_ou_le_nouveau_entier_et_se_rattrape(
    memoire,
    monkeypatch,
    etape,
    avant_etape,
    reste,
):
    versions = {"ancien": version(T1, "ancien"), "neuf": version(T2, "neuf")}
    ecrire(memoire, versions["ancien"])

    def tuer(nom, debut, a, k):
        if nom == etape and debut == avant_etape:
            os.kill(os.getpid(), signal.SIGKILL)

    fils = os.fork()
    if fils == 0:
        try:
            _intercepter(monkeypatch, tuer)
            remplacer(memoire, versions["neuf"])
        finally:
            os._exit(3)  # jamais atteint si l'arret a eu lieu
    _, statut = os.waitpid(fils, 0)
    assert os.WIFSIGNALED(statut) and os.WTERMSIG(statut) == signal.SIGKILL

    releve = relire(memoire)
    assert releve.souvenirs == (versions[reste],)
    # Au pire un temporaire, hors grammaire, compte `NOM`.
    residus = len(os.listdir(memoire)) - 1
    assert residus <= 1
    assert releve.ecartes == (Ecart(None, CodeIllisible.NOM),) * residus
    if reste == "neuf":
        assert residus == 0
    # Le remplacement suivant aboutit et ne laisse aucun reste.
    final = version(T3, "final")
    assert remplacer(memoire, final) == NOM
    assert os.listdir(memoire) == [NOM]
    assert relire(memoire).souvenirs == (final,)


def test_une_interruption_avant_le_rename_traverse_et_garde_l_ancien(
    memoire,
    monkeypatch,
):
    ecrire(memoire, version(T1, "ancien"))
    avant = _etat_memoire(memoire)

    def interrompre(nom, debut, a, k):
        if debut and nom == "rename":
            raise KeyboardInterrupt

    with monkeypatch.context() as m:
        _intercepter(m, interrompre)
        with pytest.raises(KeyboardInterrupt):
            remplacer(memoire, version(T3, "neuf"))
    assert _etat_memoire(memoire) == avant


# --- 5. Relecture concurrente, avec le vrai `remplacer_souvenir` ------------------


@pytest.mark.parametrize("moment", ["avant_ouverture", "apres_ouverture", "lecture"])
def test_une_relecture_pendant_un_remplacement_ne_manque_jamais_le_souvenir(
    memoire,
    monkeypatch,
    moment,
):
    ancien, neuf = version(T1, "ancien"), version(T3, "neuf")
    ecrire(memoire, ancien)
    voisin = souvenir(2)
    ecrire(memoire, voisin)
    vrai_open, vrai_read = os.open, os.read
    faits = []
    cible = []

    def une_fois():
        if not faits:
            faits.append(1)
            remplacer(memoire, neuf)

    def open_(chemin, *a, **k):
        if chemin != NOM or faits:
            return vrai_open(chemin, *a, **k)
        if moment == "avant_ouverture":
            une_fois()
        fd = vrai_open(chemin, *a, **k)
        if moment == "apres_ouverture":
            une_fois()
        elif moment == "lecture":
            cible.append(fd)
        return fd

    def read(fd, n):
        if fd in cible:
            cible.clear()
            une_fois()
        return vrai_read(fd, n)

    with monkeypatch.context() as m:
        m.setattr(os, "open", open_)
        m.setattr(os, "read", read)
        releve = relire(memoire)
    assert faits == [1]
    assert releve.ecartes == ()
    assert voisin in releve.souvenirs and len(releve.souvenirs) == 2
    rendu = next(s for s in releve.souvenirs if s.session == sess(1))
    assert rendu in (ancien, neuf)  # l'un ou l'autre, entier
    assert set(relire(memoire).souvenirs) == {neuf, voisin}


# --- 6. Deux remplacements concurrents --------------------------------------------


@pytest.mark.parametrize("premier", [T2, T3])
def test_deux_processus_concurrents_le_plus_recent_reste(memoire, premier):
    # Le pere tient le verrou ; le fils attend, puis compare a ce qui est sur disque.
    second = T3 if premier == T2 else T2
    ecrire(memoire, version(T1, "ancien"))
    lecture, ecriture = os.pipe()
    verrou = verrouiller_memoire(memoire)
    fils = os.fork()
    if fils == 0:
        code = 9
        try:
            os.close(verrou)  # la description reste tenue par le pere
            os.write(ecriture, b"x")
            tenu = verrouiller_memoire(memoire, attente=30.0)
            try:
                remplacer(memoire, version(second, second))
                code = 0
            except EcritureRefusee as refuse:
                code = 1 if refuse.code is CodeEcriture.COUVRE_MOINS else 2
            finally:
                os.close(tenu)
        finally:
            os._exit(code)
    try:
        assert os.read(lecture, 1) == b"x"
        remplacer(memoire, version(premier, premier))
    finally:
        os.close(verrou)
        os.close(lecture)
        os.close(ecriture)
        _, statut = os.waitpid(fils, 0)
    assert os.waitstatus_to_exitcode(statut) == (0 if second == T3 else 1)
    assert os.listdir(memoire) == [NOM]
    assert relire(memoire).souvenirs == (version(T3, T3),)


# --- 7. `sophia-resumer` : remplacer, deja a jour, refus ---------------------------


def _continuer(monde, *lignes) -> None:
    ecrire_transcription(monde.projet, [*base(), *lignes])


def _suite(minute: int = 30):
    """Un echange de plus, un quart d'heure au moins apres `base()`."""
    return [
        humain(4, 3, "Une derniere chose", f"2026-11-16T13:{minute}:00.000Z"),
        sophia(5, 4, "Bien sur", f"2026-11-16T13:{minute + 1}:00.000Z"),
    ]


NOM_RESUME = f"{DATE}_{SESSION}.json"


def _relu(monde):
    releve = relire(monde.memoire)
    assert releve.ecartes == ()
    (s,) = releve.souvenirs
    return s


def test_une_conversation_continuee_est_resumee_de_nouveau_et_remplacee(monde, capfd):
    assert monde.lancer(capfd)[0] == 0
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert len(monde.faux.appels) == 1
    _continuer(monde, *_suite())
    assert monde.lancer(capfd) == (0, f"ecrit {NOM_RESUME}\n", "")
    # Recalcule depuis toute la transcription, jamais « ancien + nouveau ».
    transcription, _ = monde.faux.appels[1]
    assert [t.texte for t in transcription.tours] == [
        "Bonjour",
        "Salut",
        "Une derniere chose",
        "Bien sur",
    ]
    assert monde.souvenirs() == [NOM_RESUME]
    assert _relu(monde).dernier_tour == "2026-11-16T13:31:00.000Z"
    assert monde.remplacement.verrou_libre == [False]  # sous le verrou
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert len(monde.faux.appels) == 2
    assert monde.octets() == monde.attendu


def test_un_ancien_souvenir_sans_dernier_tour_est_remplace(monde, capfd):
    mod.ecrire_souvenir(monde.memoire, souvenir_resume())
    assert monde.lancer(capfd) == (0, f"ecrit {NOM_RESUME}\n", "")
    assert _relu(monde) == a_jour()


def test_un_complement_de_sophia_fusionne_au_dernier_tour_rend_remplacable(
    monde,
    capfd,
):
    # Le complement, a moins de dix minutes, est fusionne au dernier tour, qui garde
    # l'horodatage de sa premiere ligne : c'est `dernier_apport` qui avance.
    assert monde.lancer(capfd)[0] == 0
    _continuer(monde, sophia(4, 3, "J'oubliais : jeudi", "2026-11-16T13:05:00.000Z"))
    assert monde.lancer(capfd) == (0, f"ecrit {NOM_RESUME}\n", "")
    transcription, _ = monde.faux.appels[1]
    assert "jeudi" in transcription.tours[-1].texte
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")  # et une seule fois
    assert len(monde.faux.appels) == 2


# --- 7 bis. L'horloge recule ou avance (constats hostiles 2 et 3, S2) --------------


def _instant(minutes: int) -> str:
    """`minutes` apres la fin de `base()`, 2026-11-16T13:03."""
    quand = datetime(2026, 11, 16, 13, 3, tzinfo=UTC) + timedelta(minutes=minutes)
    return quand.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _resumee(monde, capfd, lignes, appels: int) -> None:
    """`lignes` se resume une fois, au `appels`-ieme appel au modele, puis est a jour."""
    ecrire_transcription(monde.projet, lignes)
    assert monde.lancer(capfd) == (0, f"ecrit {NOM_RESUME}\n", "")
    assert len(monde.faux.appels) == appels
    assert _relu(monde).dernier_tour == lignes[-1]["timestamp"]
    refus(monde.lancer(capfd), 3, "souvenir deja a jour")
    assert len(monde.faux.appels) == appels


ECARTS_MINUTES = {
    "recul_d_une_minute": -1,
    "recul_de_deux_heures": -120,
    "recul_d_un_an": -525_600,
    "avance_d_une_minute": 1,
    "avance_d_un_jour": 1440,
    "futur": 200_000,
    "tres_futur": 1_000_000_000,
}


@pytest.mark.parametrize("role", [humain, sophia])
@pytest.mark.parametrize("ecart", ECARTS_MINUTES.values(), ids=ECARTS_MINUTES)
def test_un_apport_de_n_importe_quelle_heure_rend_remplacable_puis_a_jour(
    monde,
    capfd,
    ecart,
    role,
):
    _resumee(monde, capfd, base(), 1)
    lignes = [*base(), role(4, 3, "Un apport de plus", _instant(ecart))]
    _resumee(monde, capfd, lignes, 2)


@pytest.mark.parametrize("graine", range(12))
def test_propriete_chaque_apport_ajoute_se_resume_une_fois(monde, capfd, graine):
    alea = random.Random(graine)
    lignes = base()
    _resumee(monde, capfd, lignes, 1)
    for appels in range(2, 10):
        dernier = lignes[-1]["timestamp"]
        # Un instant deja vu est admis, sauf celui du dernier apport (residu ecrit).
        vus = [ligne["timestamp"] for ligne in lignes[1:]]
        tires = [
            _instant(alea.randint(-600_000, 600_000)),
            _instant(alea.randint(-30, 30)),
            alea.choice(vus),
        ]
        horo = alea.choice([t for t in tires if t != dernier] or [_instant(777_777)])
        n = len(lignes) + 1
        role = alea.choice([humain, sophia])
        lignes = [*lignes, role(n, n - 1, f"Apport {n}", horo)]
        _resumee(monde, capfd, lignes, appels)


def test_une_horloge_corrigee_de_deux_heures_ne_fige_pas_le_souvenir(monde, capfd):
    # Constat hostile 2 : echange en avance de deux heures, resume, horloge corrigee,
    # puis des echanges tous dates avant lui.
    lignes = [
        *base(),
        humain(4, 3, "Trop tot", "2026-11-16T15:10:00.000Z"),
        sophia(5, 4, "En avance", "2026-11-16T15:11:00.000Z"),
    ]
    _resumee(monde, capfd, lignes, 1)
    for tour in range(20):
        n = len(lignes) + 1
        lignes = [
            *lignes,
            humain(n, n - 1, f"Question {tour}", _instant(9 + 5 * tour)),
            sophia(n + 1, n, f"Reponse {tour}", _instant(10 + 5 * tour)),
        ]
        assert lignes[-1]["timestamp"] < "2026-11-16T15:10"
        _resumee(monde, capfd, lignes, tour + 2)


@pytest.mark.parametrize("suivie", [True, False], ids=["suite_a_l_heure", "derniere"])
def test_une_reponse_datee_du_futur_ne_perd_pas_le_resume_paye(
    monde,
    capfd,
    monkeypatch,
    suivie,
):
    # Constat hostile 3 : trois appels payes, trois resumes perdus.
    _horloge(monkeypatch)
    lignes = [*base(), sophia(4, 3, "Du futur", FUTUR)]
    if suivie:
        lignes += [
            humain(5, 4, "A l'heure", _instant(30)),
            sophia(6, 5, "Bien", _instant(31)),
        ]
    ecrire_transcription(monde.projet, lignes)
    codes = [monde.lancer(capfd)[0] for _ in range(3)]
    assert codes == [0, 3, 3]
    assert len(monde.faux.appels) == 1
    assert _relu(monde).dernier_tour == lignes[-1]["timestamp"]


def test_sous_verrou_un_apport_plus_tardif_mais_anterieur_se_remplace(monde, capfd):
    # Un autre resume, ecrit pendant l'appel, s'arretait a l'echange en avance.
    lignes = [
        *base(),
        sophia(4, 3, "En avance", _instant(120)),
        humain(5, 4, "A l'heure", _instant(15)),
    ]
    ecrire_transcription(monde.projet, lignes)
    autre = replace(souvenir_resume(), dernier_tour=_instant(120))
    monde.faux.action = lambda: mod.ecrire_souvenir(monde.memoire, autre)
    assert monde.lancer(capfd)[0] == 0
    assert _relu(monde).dernier_tour == _instant(15)


@pytest.mark.parametrize("ancien", [False, True], ids=["sans_ancien", "avec_ancien"])
@pytest.mark.parametrize(
    ("premier", "admis"),
    [
        ("2026-11-17T22:59:59.999Z", True),  # 23 h 59 le jour meme a Bruxelles
        ("2026-11-17T23:00:00.000Z", False),  # minuit, le lendemain a Bruxelles
        (FUTUR, False),
        ("9999-12-31T12:00:00.000Z", False),
    ],
)
def test_un_premier_message_futur_est_refuse_sans_appel_au_modele(
    monde,
    capfd,
    monkeypatch,
    premier,
    admis,
    ancien,
):
    _horloge(monkeypatch)  # le 2026-11-17
    if ancien:
        mod.ecrire_souvenir(monde.memoire, souvenir_resume())
    avant = _etat_memoire(monde.memoire)
    lignes = base()
    lignes[1] = humain(2, 1, "Bonjour", premier)
    ecrire_transcription(monde.projet, lignes)
    if admis:
        assert monde.lancer(capfd)[0] == 0
        assert len(monde.faux.appels) == 1
        return
    for _ in range(2):
        refus(monde.lancer(capfd), 1, "transcription futur, rien n'est resume")
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant


# --- 7 ter. Transcription perdue, autre resume, pannes ------------------------------


def _purgee(monde):
    (monde.projet / f"{SESSION}.jsonl").unlink()


def _projet_purge(monde):
    _purgee(monde)
    monde.projet.rmdir()


SANS_TRANSCRIPTION = {
    "purgee": _purgee,
    "projet_purge": _projet_purge,
    "vide": lambda m: ecrire_transcription(m.projet, b""),
    "corrompue": lambda m: ecrire_transcription(m.projet, b"{\n" * 3),
    "ecourtee": lambda m: ecrire_transcription(m.projet, base()[:2]),
}


@pytest.mark.parametrize("cas", sorted(SANS_TRANSCRIPTION))
def test_une_transcription_perdue_ne_perd_jamais_le_souvenir(monde, capfd, cas):
    assert monde.lancer(capfd)[0] == 0
    avant = _etat_memoire(monde.memoire)
    SANS_TRANSCRIPTION[cas](monde)
    _modele_interdit(monde)
    for _ in range(2):  # et une relance n'y change rien
        code, out, err = monde.lancer(capfd)
        assert (code, out) == (1, "")
        assert err.startswith(PREFIXE + "transcription ")
    assert len(monde.faux.appels) == 1  # celui du premier resume
    assert _etat_memoire(monde.memoire) == avant


def test_une_conversation_commencee_avant_l_ancien_est_refusee_avant_le_modele(
    monde,
    capfd,
    monkeypatch,
):
    # `base()` commence le 2026-11-16, l'ancien le lendemain.
    ancien = replace(
        souvenir_resume("2026-11-17"), dernier_tour="2026-11-16T12:00:00.000Z"
    )
    mod.ecrire_souvenir(monde.memoire, ancien, aujourd_hui=JOUR)
    _horloge(monkeypatch)  # le 2026-11-17 : l'ancien n'est pas futur
    avant = _etat_memoire(monde.memoire)
    code, out, _ = monde.lancer(capfd)
    assert (code, out) == (1, "")
    assert monde.faux.appels == []
    assert _etat_memoire(monde.memoire) == avant


def _resumee_puis_fin_perdue(monde, capfd):
    """Un souvenir dont le dernier tour, a `_instant(17)`, a disparu du fichier."""
    fin = humain(4, 3, "Fin perdue", _instant(17))
    _resumee(monde, capfd, [*base(), fin], 1)
    ecrire_transcription(monde.projet, base())


def test_une_fin_perdue_puis_une_suite_ne_fige_pas_le_souvenir(monde, capfd):
    # Passe 2, constat 1 : l'ancien dernier tour ne reviendra jamais.
    _resumee_puis_fin_perdue(monde, capfd)
    lignes = base()
    for tour in range(5):
        n = 5 + 2 * tour  # la ligne 4 est perdue, la suite repart de la 3
        lignes = [
            *lignes,
            humain(
                n, n - 2 if tour == 0 else n - 1, f"Q{tour}", _instant(57 + 3 * tour)
            ),
            sophia(n + 1, n, f"R{tour}", _instant(58 + 3 * tour)),
        ]
        _resumee(monde, capfd, lignes, tour + 2)  # code 0, puis a jour
    transcription, _ = monde.faux.appels[-1]
    textes = [t.texte for t in transcription.tours]
    assert textes[-2:] == ["Q4", "R4"]
    assert "Fin perdue" not in textes


def test_une_fin_perdue_sans_suite_garde_l_ancien_sans_appel(monde, capfd):
    _resumee_puis_fin_perdue(monde, capfd)
    avant = _etat_memoire(monde.memoire)
    _modele_interdit(monde)
    for _ in range(2):
        refus(
            monde.lancer(capfd),
            1,
            "transcription couvre_moins, souvenir garde, rien n'est resume",
        )
    assert len(monde.faux.appels) == 1
    assert _etat_memoire(monde.memoire) == avant


def test_residu_fin_perdue_et_horloge_reculee_refus_jusqu_a_l_ancienne_heure(
    monde,
    capfd,
):
    # Residu ecrit de S8, fixe tel quel : refus tant que l'heure n'a pas depasse
    # l'ancien dernier tour, puis remplacement.
    _resumee_puis_fin_perdue(monde, capfd)
    avant = _etat_memoire(monde.memoire)
    lignes = [*base(), humain(5, 3, "Recule", _instant(5))]
    for n, minute in ((6, 10), (7, 16)):
        ecrire_transcription(monde.projet, lignes)
        refus(
            monde.lancer(capfd),
            1,
            "transcription couvre_moins, souvenir garde, rien n'est resume",
        )
        lignes = [*lignes, sophia(n, n - 1, f"Encore {n}", _instant(minute))]
    ecrire_transcription(monde.projet, lignes)
    refus(
        monde.lancer(capfd),
        1,
        "transcription couvre_moins, souvenir garde, rien n'est resume",
    )
    assert len(monde.faux.appels) == 1
    assert _etat_memoire(monde.memoire) == avant
    lignes = [*lignes, humain(8, 7, "Rattrape", _instant(18))]
    _resumee(monde, capfd, lignes, 2)


@pytest.mark.parametrize(
    ("concurrent", "code", "garde"),
    [
        ("2026-11-16T13:02:00.002Z", 0, False),  # le message humain de `base()`
        (DERNIER_TOUR, 3, True),
        # Hors de la transcription resumee (S8) : avant sa fin, il se remplace ; apres,
        # elle couvre moins.
        ("2026-11-16T13:02:59.999Z", 0, False),
        ("2026-11-16T13:03:00.004Z", 1, True),
    ],
    ids=["apport_anterieur", "identique", "plus_ancien", "plus_recent"],
)
def test_un_autre_resume_ecrit_pendant_l_appel_est_compare_sous_verrou(
    monde,
    capfd,
    concurrent,
    code,
    garde,
):
    autre = replace(
        souvenir_resume(), resume="Ecrit par l'autre.", dernier_tour=concurrent
    )
    monde.faux.action = lambda: mod.ecrire_souvenir(monde.memoire, autre)
    assert monde.lancer(capfd)[0] == code
    assert len(monde.faux.appels) == 1
    assert _relu(monde) == (autre if garde else a_jour())


@pytest.mark.parametrize(
    ("etape", "message", "neuf"),
    [
        ("rename", "ecriture ecriture EIO, resume perdu", False),
        (
            "fsync_repertoire",
            "ecriture synchronisation EIO, souvenir remplace, resume a verifier",
            True,
        ),
    ],
)
def test_une_panne_du_remplacement_se_dit_et_laisse_un_souvenir_entier(
    monde,
    capfd,
    monkeypatch,
    etape,
    message,
    neuf,
):
    ancien = souvenir_resume()
    mod.ecrire_souvenir(monde.memoire, ancien)

    def casser(nom, debut, a, k):
        if debut and nom == etape:
            raise OSError(errno.EIO, "panne")

    def remplacer_en_panne(*a, **k):
        with monkeypatch.context() as m:
            _intercepter(m, casser)
            return mod.remplacer_souvenir(*a, **k)

    monde.remplacement.cible = remplacer_en_panne
    refus(monde.lancer(capfd), 1, message)
    assert _relu(monde) == (a_jour() if neuf else ancien)


# --- 8. Oubli et demandes arrives pendant le resume -------------------------------


def _demande(mode: str, session: str = SESSION):
    return replace(
        ligne_oubli(session),
        evenement=Evenement.DEMANDE_MEMOIRE,
        principal="sophia",
        appelant="principal",
        mode=mode,
        erreur=ABSENT,
    )


LIGNES = {
    "oubli": ([ligne_oubli(SESSION)], 4),
    "demande_oubli": ([_demande("oubli")], 4),
    # Code 5 depuis M-b2a (contrat §3.4.5) ; 1 en M-b1, faute de ce code.
    "confidentiel": ([_demande("confidentiel")], 5),
    "redemande": (
        [_demande("oubli"), _demande("oubli_annule"), _demande("oubli")],
        4,
    ),
    # Chaque axe a sa derniere demande : annuler l'un n'annule pas l'autre.
    "oubli_seul_annule": (
        [_demande("confidentiel"), _demande("oubli"), _demande("oubli_annule")],
        5,
    ),
    "confidentiel_seul_annule": (
        [_demande("oubli"), _demande("confidentiel"), _demande("confidentiel_annule")],
        4,
    ),
    # `oubli` est irrevocable : une annulation de la demande n'y revient pas.
    "oubli_execute_puis_annule": (
        [ligne_oubli(SESSION), _demande("oubli_annule")],
        4,
    ),
}


@pytest.mark.parametrize("ancien", [False, True], ids=["sans_ancien", "avec_ancien"])
@pytest.mark.parametrize("cas", sorted(LIGNES))
def test_une_demande_arrivee_pendant_le_resume_empeche_toute_ecriture(
    monde,
    capfd,
    cas,
    ancien,
):
    lignes, code = LIGNES[cas]
    if ancien:
        mod.ecrire_souvenir(monde.memoire, souvenir_resume())
    avant = _etat_memoire(monde.memoire)

    def demander():
        for ligne in lignes:
            monde.ecrire(ligne)

    monde.faux.action = demander
    rendu, out, err = monde.lancer(capfd)
    assert (rendu, out) == (code, "")
    assert err.endswith("resume perdu\n")
    assert len(monde.faux.appels) == 1
    assert _etat_memoire(monde.memoire) == avant
    assert monde.octets() == monde.attendu


@pytest.mark.parametrize(
    "lignes",
    [
        [_demande("oubli"), _demande("oubli_annule")],
        [_demande("confidentiel"), _demande("confidentiel_annule")],
        [_demande("oubli", AUTRE_SESSION), _demande("confidentiel", AUTRE_SESSION)],
    ],
    ids=["oubli_annule", "confidentiel_annule", "autre_session"],
)
def test_une_demande_annulee_ou_d_une_autre_session_n_empeche_rien(
    monde,
    capfd,
    lignes,
):
    def demander():
        for ligne in lignes:
            monde.ecrire(ligne)

    monde.faux.action = demander
    assert monde.lancer(capfd)[0] == 0
    assert _relu(monde) == a_jour()


# --- 9. Masque deux fois ----------------------------------------------------------


def _en_clair(texte: str) -> bool:
    return any(n in texte or n.replace(" ", "") in texte for n in (RN, IBAN, CARTE))


def test_le_modele_recoit_des_tours_masques(monde, capfd):
    ecrire_transcription(
        monde.projet,
        [
            *base()[:1],
            humain(2, 1, f"Mon numero est {RN}, mon compte {IBAN}."),
            sophia(3, 2, f"Note : carte {CARTE}."),
        ],
    )
    assert monde.lancer(capfd)[0] == 0
    ((transcription, _),) = monde.faux.appels
    assert [t.texte for t in transcription.tours] == [
        "Mon numero est [RN masque], mon compte [IBAN masque].",
        "Note : carte [CB masquee].",
    ]


@pytest.mark.parametrize("remplace", [False, True], ids=["cree", "remplace"])
def test_le_souvenir_ecrit_est_masque_dans_chaque_texte(
    monde,
    capfd,
    monkeypatch,
    remplace,
):
    # Le modele rend des numeros malgre les tours masques : le second masquage tient.
    if remplace:
        mod.ecrire_souvenir(monde.memoire, souvenir_resume())
    bavard = valider_souvenir(
        {
            "session": SESSION,
            "date": DATE,
            "resume": f"Son numero est {RN}.",
            "positions_sophia": ["Sophia hesite.", f"Sophia refuse {CARTE}."],
            "affirmations_utilisateur": [
                {"texte": "le jardin est grand", "date": DATE},
                {"texte": f"son compte est {IBAN}", "date": DATE},
            ],
        }
    )
    monkeypatch.setattr("sophia.resumer.resumer", lambda *a, **k: bavard)
    assert monde.lancer(capfd)[0] == 0
    ecrit = _relu(monde)
    assert ecrit.resume == "Son numero est [RN masque]."
    assert ecrit.positions_sophia == ("Sophia hesite.", "Sophia refuse [CB masquee].")
    assert [a.texte for a in ecrit.affirmations_utilisateur] == [
        "le jardin est grand",
        "son compte est [IBAN masque]",
    ]
    assert ecrit.dernier_tour == DERNIER_TOUR
    assert not _en_clair((monde.memoire / NOM_RESUME).read_text())
