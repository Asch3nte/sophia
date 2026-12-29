"""Lot M-b2b, serie 3, U1 et U3 : on ne detruit jamais la seule trace d'une annulation, et un
verrou refuse n'ecrit rien.

Contrat : registre `sophia-memoire-auto.md`, « M-b2b : CORRECTIFS, serie 3 » et arbitrages.
Le monde de R1 : `A` est a oublier ; `C` porte une annulation que le journal a manquee, puis
son propre oubli. `C` peut partir, `A` jamais, tant qu'elle n'est pas redite ; l'annulation
doit survivre a `C`. Les suites de gestes : `test_propriete_familles.py`. Le reste de
l'effacement : `test_menage.py`, dont ce fichier reprend les bancs.
"""

import fcntl
import json
import os
import shutil

import pytest
from aide_menage import (
    DEMANDE,
    ECHANGES,
    PARTAGE,
    SECRET,
    A,
    B,
    C,
    Monde,
    append_factice,
    deposer,
    historique,
    sans_dues,
)
from test_familles import OUBLIE, contenu, copier, heure, ouvertes, prolonger, user
from test_menage import (
    ANNULE,
    VERROU,
    Horloge,
    Pannes,
    noter_oubli,
    passer,
    poser_horloge,
    redire_l_oubli,
)

from sophia import crochet_claude_code as crochet
from sophia import menage as mod
from sophia.demandes import EtatMemoire, IssueOubli
from sophia.journal import JournalIndisponible

# Les lignes de `C` : quatre echanges, l'annulation a la minute 5, l'oubli a la minute 7.
ANNULEE, OUBLIEE = heure(5), heure(7)
DEMANDES = ("oubli", "oubli_annule")


def en_file(session, date=ANNULEE[:-1] + ".000Z"):
    """L'annulation mise en file pendant un tour, et retiree sans avoir ete envoyee."""
    file = {"type": "queue-operation", "sessionId": session, "timestamp": date}
    mise = {"operation": "enqueue", "content": ANNULE}
    return b"".join(
        json.dumps(file | quoi).encode() + b"\n"
        for quoi in (mise, {"operation": "remove"})
    )


def poser_c(m, forme="tapee", *, date=None):
    """`date` : celle de l'annulation, a la place de la sienne."""
    lignes = [*ECHANGES, user("Autre chose"), user(ANNULE), user("Bien"), user(OUBLIE)]
    if forme == "en file":
        lignes[5] = user("Encore")
    brut = contenu(C, lignes).splitlines(keepends=True)  # La premiere : pas un tour.
    if forme == "en file":
        brut.insert(6, en_file(C, *([] if date is None else [date])))
    elif date is not None:
        brut[6] = json.dumps(json.loads(brut[6]) | {"timestamp": date}).encode() + b"\n"
    m.poser(C, b"".join(brut))
    m.noter(DEMANDE, "oubli", C, OUBLIEE)


@pytest.fixture(params=["tapee", "en file"])
def trouee(request, tmp_path):
    """`A` a oublier, `C` qui porte seule l'annulation posterieure."""
    m = Monde(tmp_path / "m", traces=False)
    poser_c(m, request.param)
    m.retenir(C)
    return m


def demandes(m, session=C) -> list[tuple[str, str]]:
    """Les lignes de `session` qui parlent d'oubli, dans l'ordre : ce qu'elles disent."""
    return [
        (x["mode"] if x["mode"] in DEMANDES else x["evenement"], x["t"])
        for x in m.lignes()
        if x["session"] == session and x["evenement"] in ("oubli", DEMANDE.value)
    ]


# --- 1. Ce qui est ecrit, et quand (U1) ------------------------------------------------------


def test_l_annulation_manquee_passe_au_journal_avant_que_sa_transcription_parte(trouee):
    """Repro de R1 et K2 : `A` partait a la deuxieme ouverture, sans aucun geste."""
    assert passer(trouee) == ["effacee", "annulation"]
    assert not trouee.transcription(C).exists()
    vues = demandes(trouee)
    # A sa date et a son nom, puis de nouveau l'oubli, qui lui reste posterieur.
    assert vues[:3] == [
        ("oubli", OUBLIEE),
        ("oubli_annule", ANNULEE),
        ("oubli", OUBLIEE),
    ]
    assert [quoi for quoi, _ in vues[3:]] == ["oubli"]
    lignes = trouee.lignes()
    assert [passer(trouee) for _ in range(4)] == [[]] * 4
    assert trouee.transcription().exists()
    ajoutees = trouee.lignes()[len(lignes) :]
    assert {x["evenement"] for x in ajoutees} == {"ouverture"}
    # La sortie dite marche encore.
    redire_l_oubli(trouee)
    assert passer(trouee) == ["effacee"]


def test_par_la_commande_aussi(trouee):
    noter_oubli(trouee, C)
    assert trouee.commander(C) == (IssueOubli.EFFACEE, 0)
    assert ("oubli_annule", ANNULEE) in demandes(trouee)
    # `C`, qui avait aussi sa demande, n'est plus la ; `A` attend toujours.
    assert [passer(trouee), passer(trouee)] == [["absente", "annulation"], []]
    assert trouee.transcription().exists()


def test_une_annulation_au_milieu_d_une_conversation_choisie_a_la_main(tmp_path):
    """`sophia-oublier` ne demande pas que la conversation finisse par la phrase : sans
    demande d'oubli a elle, seule l'annulation est recopiee."""
    m = Monde(tmp_path / "m", traces=False)
    m.poser(C, contenu(C, [*ECHANGES, user("Autre chose"), user(ANNULE), user("Bien")]))
    noter_oubli(m, C)
    assert m.commander(C) == (IssueOubli.EFFACEE, 0)
    assert demandes(m)[1:] == [("oubli_annule", ANNULEE)]
    assert passer(m) == ["annulation"]


@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_toutes_celles_que_le_journal_n_a_pas_et_elles_seules(tmp_path, commandee):
    """Trois annulations dans `C`, le journal n'a que la premiere."""
    m = Monde(tmp_path / "m", traces=False)
    deposer(m.journal / "journal.jsonl", b"")
    phrases = [OUBLIE, ANNULE, OUBLIE, ANNULE, OUBLIE, ANNULE, OUBLIE]
    m.poser(C, contenu(C, [*ECHANGES, *map(user, phrases)]))
    m.noter(DEMANDE, "oubli", C, heure(4))
    m.noter(DEMANDE, "oubli_annule", C, heure(5))
    m.noter(DEMANDE, "oubli", C, heure(10))
    if commandee:
        noter_oubli(m, C)
        assert m.commander(C)[0] is IssueOubli.EFFACEE
    else:
        assert passer(m) == ["effacee"]
    annulees = [t for quoi, t in demandes(m) if quoi == "oubli_annule"]
    assert annulees == [heure(5), heure(7), heure(9)]


@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_rien_n_est_recopie_quand_le_journal_a_tout(tmp_path, commandee):
    m = Monde(tmp_path / "m", traces=False)
    deposer(m.journal / "journal.jsonl", b"")
    poser_c(m)
    m.noter(DEMANDE, "oubli_annule", C, ANNULEE)
    m.noter(DEMANDE, "oubli", C, OUBLIEE)
    if commandee:
        noter_oubli(m, C)
    avant = demandes(m)
    if commandee:
        m.commander(C)
        assert demandes(m) == avant
    else:
        m.menage()
        assert [quoi for quoi, _ in demandes(m)[len(avant) :]] == ["oubli"]
        assert len(m.oublis()) == 1
    assert not m.transcription(C).exists()


@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_l_ordre_des_verrous_puis_des_ecritures_puis_des_retraits(
    trouee, monkeypatch, commandee
):
    """U3 : le verrou du moteur, celui de la memoire, le journal. Et rien ne part avant que
    la derniere ligne soit ecrite."""
    if commandee:
        noter_oubli(trouee, C)
    faits, ecrire, prendre = [], mod.ecrire, mod.verrouiller_memoire
    reels = {nom: getattr(os, nom) for nom in ("mkdir", "unlink", "rmdir", "rename")}

    def noter_ligne(journal, entree, **k):
        assert (trouee.racine / VERROU).is_dir(), "une ligne sans le verrou du moteur"
        faits.append("ligne")
        return ecrire(journal, entree, **k)

    def verrou_memoire(*a, **k):
        faits.append("memoire")
        return prendre(*a, **k)

    def geste(nom):
        def appel(chemin, *a, **k):
            quoi = "moteur" if nom == "mkdir" else "retrait"
            if C in os.fspath(chemin) or nom == "mkdir":
                faits.append(quoi)
            return reels[nom](chemin, *a, **k)

        return appel

    monkeypatch.setattr(mod, "ecrire", noter_ligne)
    monkeypatch.setattr(mod, "verrouiller_memoire", verrou_memoire)
    for nom in reels:
        monkeypatch.setattr(os, nom, geste(nom))
    if commandee:
        trouee.commander(C)
        assert faits == ["moteur", "ligne", "ligne", "retrait"]
    else:
        trouee.menage()
        # Le souvenir, puis la transcription ; ensuite, `A`, ecartee, perd son souvenir.
        attendus = ["moteur", "memoire", *["ligne"] * 3, "retrait", "retrait"]
        assert faits[:7] == attendus
        assert "ligne" not in faits[7:] and "moteur" not in faits[7:]


@pytest.mark.parametrize("rang", [1, 2, 3])
@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_une_ligne_qui_ne_s_ecrit_pas_n_efface_rien(
    trouee, monkeypatch, commandee, rang
):
    """L'annulation, l'oubli redit, puis la ligne `oubli`, que la commande a deja ecrite."""
    if commandee and rang == 3:
        return
    if commandee:
        noter_oubli(trouee, C)
    ecrire, essais = mod.ecrire, []

    def refuser(*a, **k):
        essais.append(1)
        if len(essais) == rang:
            raise JournalIndisponible("panne du banc")
        return ecrire(*a, **k)

    transcription = trouee.transcription(C).read_bytes()
    with monkeypatch.context() as p:
        p.setattr(mod, "ecrire", refuser)
        if commandee:
            assert trouee.commander(C)[0] is IssueOubli.REPORTEE
        else:
            assert passer(trouee)[0] == "reportee"
    assert trouee.transcription(C).read_bytes() == transcription
    assert not (trouee.racine / VERROU).exists()
    if not commandee:
        assert trouee.oublis() == []
    finir(trouee)


# --- 2. Une panne a chaque appel systeme ------------------------------------------------------


def finir(m, contexte=None):
    """Aucun geste, trois ouvertures : `A` reste, l'annulation est quelque part, le journal
    ne grandit plus ; `C` est partie, ou le dit, et redire l'oubli la fait partir."""
    if (m.racine / VERROU).exists():
        (m.racine / VERROU).rmdir()  # Le moteur le reprend (mesure VM, registre).
    dites = []
    tailles = []
    for _ in range(3):
        dites += [i for t, i in m.menage().issues if t.isoformat()[14:16] == "07"]
        exiger_trace(m, contexte)
        tailles.append(len(m.lignes()))
    assert tailles[1] == tailles[2], (contexte, "le journal grandit")
    if m.transcription(C).exists():
        bloquees = {IssueOubli.ANNULATION, IssueOubli.PARTIELLE}
        assert set(dites) <= bloquees and dites, (contexte, dites)
        brut = [*ECHANGES, *map(user, ("Autre chose", ANNULE, "Bien", OUBLIE, "Non"))]
        m.poser(C, contenu(C, [*brut, user(OUBLIE)]))
        m.noter(DEMANDE, "oubli", C, heure(9))
        m.menage()
        exiger_trace(m, contexte)
        assert not m.transcription(C).exists(), (contexte, "redire ne debloque pas")
    redire_l_oubli(m)
    m.menage()
    assert not m.transcription().exists(), contexte


def exiger_trace(m, contexte):
    assert m.transcription().exists(), (contexte, "A effacee contre l'annulation")
    annulees = [t for quoi, t in demandes(m) if quoi == "oubli_annule"]
    assert m.transcription(C).exists() or annulees == [ANNULEE], (contexte, annulees)


@pytest.mark.parametrize("mode", ["erreur", "arret brutal"])
@pytest.mark.parametrize(
    "commandee, forme",
    [(False, "tapee"), (True, "tapee"), (False, "en file")],
    ids=["ouverture", "commande", "ouverture, en file"],
)
def test_une_panne_a_chaque_appel_ne_perd_pas_l_annulation(
    tmp_path, monkeypatch, forme, commandee, mode
):
    monkeypatch.setattr(mod, "ATTENTE_HISTORIQUE_S", 0)

    def preparer():
        m = Monde(tmp_path / "m", traces=False)
        poser_c(m, forme)
        m.retenir(C)
        # De quoi passer par la reecriture de l'historique et par un repertoire.
        deposer(m.historique, historique(C, SECRET) + historique(B, "b", PARTAGE))
        deposer(m.config / "uploads" / C / "f")
        if commandee:
            noter_oubli(m, C)
        return m

    def agir(m, pannes):
        with pannes:
            return m.commander(C) if commandee else m.menage()

    total, rang, parties = None, 0, 0
    while total is None or rang <= total:
        m, pannes = preparer(), Pannes()
        # Le premier tour ne casse rien : il compte.
        pannes.cible, pannes.mode = rang or None, mode
        if rang and mode == "arret brutal":
            enfant = os.fork()
            if enfant == 0:
                try:
                    agir(m, pannes)
                finally:
                    os._exit(0)
            _, etat = os.waitpid(enfant, 0)
            assert os.waitstatus_to_exitcode(etat) == 77, rang
        else:
            try:
                agir(m, pannes)
            except OSError, JournalIndisponible:
                assert rang
        total = pannes.n if total is None else total
        exiger_trace(m, (rang, pannes.touche))
        parties += not m.transcription(C).exists()
        if commandee and m.transcription(C).exists():
            # La sortie que la commande donne : relancer.
            if (m.racine / VERROU).exists():
                (m.racine / VERROU).rmdir()
            assert m.commander(C)[0] is IssueOubli.EFFACEE, rang
            exiger_trace(m, (rang, pannes.touche))
        elif C in m.oublis():
            # Commence : l'ouverture suivante finit, sans que rien soit redit.
            if (m.racine / VERROU).exists():
                (m.racine / VERROU).rmdir()
            m.menage()
            assert not m.transcription(C).exists(), (rang, pannes.touche)
        finir(m, (rang, pannes.touche))
        shutil.rmtree(m.racine)
        rang += 1
    assert total > 100 and 0 < parties < total


@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_un_effacement_qui_ne_finit_jamais_n_empile_pas_les_lignes(
    trouee, monkeypatch, commandee
):
    def panne(*_):
        raise OSError(5, "panne du banc")

    if commandee:
        noter_oubli(trouee, C)
    longueurs = []
    with monkeypatch.context() as p:
        p.setattr(mod, "_effacer_temporaire", panne)
        for _ in range(5):
            if commandee:
                assert trouee.commander(C)[0] is IssueOubli.INACHEVEE
            else:
                assert IssueOubli.INACHEVEE in [i for _, i in trouee.menage().issues]
            longueurs.append(len(trouee.lignes()))
    assert len(set(longueurs)) == 1, longueurs
    # La panne passee, l'effacement commence finit seul, malgre l'annulation recopiee.
    trouee.commander(C) if commandee else trouee.menage()
    exiger_trace(trouee, None)
    assert not trouee.transcription(C).exists()
    finir(trouee)


# --- 3. Une date qui ne se compare pas ---------------------------------------------------------

DATES = {"a venir": "2099-01-01T00:00:00.000Z", "illisible": "hier"}


@pytest.mark.parametrize("forme", ["tapee", "en file"])
@pytest.mark.parametrize("cas", DATES)
def test_une_annulation_sans_date_utile_survit_sans_tout_bloquer_pour_toujours(
    tmp_path, monkeypatch, cas, forme
):
    """Seule la commande peut effacer `C`. L'annulation est notee a l'instant de
    l'effacement : elle bloque ce qui la precede, et un oubli redit ensuite passe."""
    m = Monde(tmp_path / "m", traces=False)
    poser_c(m, forme, date=DATES[cas])
    assert passer(m) == ["annulation_tenace"] * 2
    noter_oubli(m, C)
    monkeypatch.setattr(mod, "horodatage_courant", lambda: heure(11))
    assert m.commander(C) == (IssueOubli.EFFACEE, 0)
    annulees = [t for quoi, t in demandes(m) if quoi == "oubli_annule"]
    assert annulees == [heure(11)]
    m.menage()
    assert m.transcription().exists(), "l'annulation ne protege plus"
    redire_l_oubli(m)
    m.menage()
    assert not m.transcription().exists()


# --- 4. Un verrou refuse (U3) --------------------------------------------------------------------


def ecart(m, session):
    lignes = tuple(mod._lire_journal(m.journal, lambda _: 0x20).etat.lignes)
    etat = EtatMemoire(lignes, frozenset(m.oublis()), frozenset())
    with ouvertes(m.projet, etat) as familles:
        return familles.ecart(session)


@pytest.mark.parametrize("quoi", ["moteur", "memoire", "moteur, annulation a recopier"])
def test_un_verrou_refuse_n_ecrit_rien_et_l_annulation_rend_la_conversation(
    tmp_path, monkeypatch, quoi
):
    """R3 : la ligne `oubli`, definitive, etait ecrite avant de demander le verrou."""
    m = Monde(tmp_path / "m", traces=False)
    cible = A
    if "recopier" in quoi:
        poser_c(m)
        cible = C
    poser_horloge(monkeypatch, Horloge())
    monkeypatch.setattr(mod, "ATTENTE_MEMOIRE_S", 0)
    journal = (m.journal / "journal.jsonl").read_bytes()
    tenu = None
    if quoi == "memoire":
        tenu = os.open(m.memoire, os.O_RDONLY)
        fcntl.flock(tenu, fcntl.LOCK_EX)
    else:
        (m.racine / VERROU).mkdir()
    dites = [i.value for _, i in m.menage().issues]
    assert dites[0] == "reportee"
    assert (m.journal / "journal.jsonl").read_bytes() == journal
    if tenu is None:
        (m.racine / VERROU).rmdir()
    else:
        os.close(tenu)
        assert not (m.racine / VERROU).exists(), "le verrou du moteur n'est pas rendu"
    # « annule l'oubli », tape dans la conversation reportee.
    lignes = [*ECHANGES, *[user("Mot")] * 3, user(OUBLIE), user(ANNULE)]
    m.poser(cible, contenu(cible, lignes))
    m.noter(DEMANDE, "oubli_annule", cible, heure(8))
    assert ecart(m, cible) is None
    m.menage()
    assert m.transcription(cible).exists()
    assert ecart(m, cible) is None and cible not in m.oublis()


def test_le_verrou_de_la_commande_refuse_ne_recopie_rien(trouee, monkeypatch):
    noter_oubli(trouee, C)
    (trouee.racine / VERROU).mkdir()
    monkeypatch.setattr(mod, "ATTENTE_HISTORIQUE_S", 0)
    avant = trouee.arbre()
    assert trouee.commander(C) == (IssueOubli.REPORTEE, 0)
    assert sans_dues(trouee.arbre()) == avant


def test_le_verrou_de_la_memoire_n_est_plus_tenu_pendant_les_retraits(
    trouee, monkeypatch
):
    """Il ne sert qu'au journal et au souvenir : resumer n'attend pas l'historique."""
    vrai, libres = mod._effacer_historique, []

    def verifier(*a):
        trouee.exiger_verrous_libres()
        libres.append(1)
        return vrai(*a)

    monkeypatch.setattr(mod, "_effacer_historique", verifier)
    trouee.menage()
    assert libres == [1]
    assert trouee.oublis() == [C]


def test_l_annulation_notee_d_une_autre_ne_dispense_pas_de_recopier(tmp_path):
    """Plus recente que celle de `C`, au nom de `B` : le journal ne dirait pas que `C` en
    portait une."""
    m = Monde(tmp_path / "m", traces=False)
    m.noter(DEMANDE, "oubli_annule", B, heure(6))
    poser_c(m)
    m.menage()
    assert not m.transcription(C).exists()
    assert ("oubli_annule", ANNULEE) in demandes(m)


# --- Ce qui a fait refuser W1, et le prix accepte a sa place (T1) ----------------------------


def monde_vide(racine) -> Monde:
    """`A` et `B` sans demande, et un journal vide."""
    m = Monde(racine, traces=False)
    deposer(m.journal / "journal.jsonl", b"")
    for session in (A, B):
        m.poser(session, contenu(session, ECHANGES))
    return m


def taper(m, session, texte, minute, *, date=None):
    """La ligne ajoutee a la transcription seule ; `date` : a la place de celle-ci."""
    brut = prolonger(m.transcription(session).read_bytes(), user(texte), minute=minute)
    if date is not None:
        *avant, derniere = brut.splitlines(keepends=True)
        ligne = json.loads(derniere) | {"timestamp": date}
        brut = b"".join([*avant, json.dumps(ligne).encode() + b"\n"])
    m.poser(session, brut)


def soumettre(m, session, texte, minute):
    """Par le vrai crochet, qui marque aussi les copies, puis dans la transcription."""
    entree = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": session,
        "prompt": texte,
        "agent_type": "sophia",
        "transcript_path": str(m.transcription(session)),
    }
    crochet._message_soumis(
        json.dumps(entree).encode(),
        m.journal,
        "sophia",
        append_factice,
        lambda: heure(minute),
    )
    taper(m, session, texte, minute)


@pytest.mark.parametrize("annulee", [True, False], ids=["annulee", "temoin"])
def test_la_trace_d_une_annulation_survit_a_qui_la_portait_meme_sans_oubli_note(
    tmp_path, annulee
):
    """Contre-exemple qui a fait refuser W1 (ne recopier que si un oubli d'une autre session,
    au journal, en depend). `A` a une copie `C` ; l'oubli de `A` et l'annulation tapee dans
    `B` manquent au journal ; `B` s'oublie et part. Puis `C` dit « oublie », note aussi au
    nom de `A`, et le fichier de `C` disparait : `A` reste. `temoin` : sans l'annulation, la
    meme suite l'efface, rien d'autre ne la retient."""
    m = monde_vide(tmp_path / "m")
    m.poser(C, copier(m.transcription().read_bytes(), C))
    taper(m, A, OUBLIE, 6)
    if annulee:
        taper(m, B, ANNULE, 8)
    soumettre(m, B, OUBLIE, 10)
    passer(m)
    assert not m.transcription(B).exists()
    soumettre(m, C, OUBLIE, 12)
    assert ("oubli", heure(12)) in demandes(m, A), "le montage : note au nom de A"
    passer(m)
    assert m.transcription().exists() and m.transcription(C).exists()
    m.transcription(C).unlink()  # Le moteur retire les vieilles conversations.
    passer(m)
    passer(m)
    assert m.transcription().exists() is annulee


@pytest.mark.parametrize("retard", [0, 1, 45])
def test_une_annulation_datee_plus_tard_qu_au_journal_bloque_jusqu_a_l_oubli_redit(
    tmp_path, retard
):
    """T1, prix accepte : tapee pendant une reponse, l'annulation de `B` est datee a l'envoi
    au journal et a la lecture dans la transcription. Elle passe pour manquee, est recopiee,
    et bloque l'oubli de `A`, pourtant posterieur. Le redire dans `A` l'efface."""
    m = monde_vide(tmp_path / "m")
    m.noter(DEMANDE, "oubli_annule", B, heure(5))
    taper(m, B, ANNULE, 5, date=heure(5, retard)[:-1] + ".050Z")
    soumettre(m, A, OUBLIE, 10)
    soumettre(m, B, OUBLIE, 14)
    if not retard:
        assert passer(m) == ["effacee", "effacee"]
        assert not m.transcription().exists()
        return
    assert passer(m) == ["effacee", "annulation"]
    assert passer(m) == []
    assert m.transcription().exists()
    soumettre(m, A, OUBLIE, 16)
    assert passer(m) == ["effacee"]
    assert not m.transcription().exists()
