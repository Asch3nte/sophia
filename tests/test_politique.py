"""Politique de refus par defaut : contrat V0-2a §7, bancs §5 cote politique.

La politique est derivee des definitions (Droit, delegue_a, capacites) : les bancs
nominaux passent par les definitions reelles, les bancs de classes par des
definitions synthetiques qui isolent la capacite en jeu.
"""

import hashlib
import os
from pathlib import Path

import pytest

from sophia.agents import (
    AGENT_PRINCIPAL,
    Capacite,
    DefinitionAgent,
    Droit,
    charger_agents,
)
from sophia.politique import (
    CLASSES_A_VALIDER,
    Action,
    Appelant,
    ClasseAction,
    Decision,
    Deleguer,
    Inconnue,
    LireDocument,
    Motif,
    Verdict,
    decider,
    refus,
)

AGENTS = charger_agents()
PAR_NOM = {a.nom: a for a in AGENTS}
PRINCIPAL = Appelant(AGENT_PRINCIPAL, True)
LECTEUR = Appelant("lecteur", False)
EMPREINTE = "ab" * 32

# Le document de la boite : nom `<sha256>.<ext>` du contenu (contrat V0-2b1 C1).
CONTENU_PDF = b"%PDF-1.7\n"
DOC = hashlib.sha256(CONTENU_PDF).hexdigest() + ".pdf"


@pytest.fixture
def boite(tmp_path):
    racine = tmp_path / "execution" / "boite_entree"
    racine.mkdir(parents=True)
    (racine / DOC).write_bytes(CONTENU_PDF)
    (racine / DOC).chmod(0o400)
    (racine / "sous").mkdir()
    (racine / "sous" / DOC).write_bytes(CONTENU_PDF)
    dehors = tmp_path / "config"
    dehors.mkdir()
    (dehors / "secret").write_text("secret\n")
    return racine


def _lire(appelant, chemin, boite, agents=AGENTS):
    return decider(appelant, LireDocument(Path(chemin)), agents=agents, boite=boite)


def _refuse(decision, motif=None):
    assert decision.verdict is Verdict.REFUSE
    assert decision.motif is not None
    if motif is not None:
        assert decision.motif is motif


# --- Decision et constructeurs : types verifies ---------------------------------


@pytest.mark.parametrize("verdict", [Verdict.PERMIS, Verdict.A_VALIDER])
def test_un_verdict_hors_refus_ne_porte_pas_de_motif(verdict):
    with pytest.raises(TypeError):
        Decision(verdict, ClasseAction.LECTURE, Motif.HORS_BOITE)


def test_un_refus_porte_un_motif():
    with pytest.raises(TypeError):
        Decision(Verdict.REFUSE, ClasseAction.LECTURE, None)
    d = refus(ClasseAction.ENVOI, Motif.SANS_VALIDATION)
    assert (d.verdict, d.classe, d.motif) == (
        Verdict.REFUSE,
        ClasseAction.ENVOI,
        Motif.SANS_VALIDATION,
    )


@pytest.mark.parametrize(
    "fabrique",
    [
        lambda: Appelant(1, False),
        lambda: Appelant(b"sophia", True),
        lambda: Appelant("sophia", 1),
        lambda: Appelant("sophia", None),
        lambda: LireDocument("/tmp/x"),
        lambda: LireDocument(None),
        lambda: Deleguer(1),
        lambda: Deleguer(None),
        lambda: Action("paiement", EMPREINTE),
        lambda: Inconnue(None),
    ],
)
def test_les_entrees_de_la_politique_sont_typees(fabrique):
    with pytest.raises(TypeError):
        fabrique()


def test_decider_refuse_les_arguments_mal_types(boite):
    with pytest.raises(TypeError):
        decider("sophia", Deleguer("lecteur"), agents=AGENTS, boite=boite)
    with pytest.raises(TypeError):
        decider(PRINCIPAL, Deleguer("lecteur"), agents=AGENTS, boite=str(boite))
    with pytest.raises(TypeError):
        decider(PRINCIPAL, "Deleguer", agents=AGENTS, boite=boite)


# --- Delegation ------------------------------------------------------------------


@pytest.mark.parametrize("cible", PAR_NOM[AGENT_PRINCIPAL].delegue_a)
def test_le_principal_delegue_a_ses_sous_agents(cible, boite):
    d = decider(PRINCIPAL, Deleguer(cible), agents=AGENTS, boite=boite)
    assert d == Decision(Verdict.PERMIS, ClasseAction.DELEGATION, None)


@pytest.mark.parametrize(
    "cible",
    ["general-purpose", "Explore", "fork", "sophia", "lecteur ", "Lecteur", ""],
)
def test_delegation_hors_delegue_a_refusee(cible, boite):
    d = decider(PRINCIPAL, Deleguer(cible), agents=AGENTS, boite=boite)
    _refuse(d)
    assert d.classe is ClasseAction.DELEGATION


@pytest.mark.parametrize("nom", ["lecteur", "comptable", "operateur", "contradicteur"])
def test_un_sous_agent_ne_delegue_pas(nom, boite):
    d = decider(Appelant(nom, False), Deleguer("lecteur"), agents=AGENTS, boite=boite)
    _refuse(d)


def test_sophia_hors_fil_principal_ne_delegue_pas(boite):
    d = decider(
        Appelant("sophia", False), Deleguer("lecteur"), agents=AGENTS, boite=boite
    )
    _refuse(d)


@pytest.mark.parametrize(
    "appelant",
    [Appelant(None, True), Appelant(None, False), Appelant("lecteur", True)],
)
def test_un_principal_qui_n_est_pas_sophia_ne_delegue_pas(appelant, boite):
    _refuse(decider(appelant, Deleguer("lecteur"), agents=AGENTS, boite=boite))


@pytest.mark.parametrize("nom", [None, "inconnu", "general-purpose", "Sophia"])
def test_appelant_inconnu_refuse(nom, boite):
    for operation in (Deleguer("lecteur"), LireDocument(boite / DOC)):
        d = decider(Appelant(nom, False), operation, agents=AGENTS, boite=boite)
        _refuse(d, Motif.APPELANT_INCONNU)


def test_noms_en_double_refusent_tout_appel(boite):
    doublon = (*AGENTS, PAR_NOM["lecteur"])
    _refuse(
        decider(PRINCIPAL, Deleguer("lecteur"), agents=doublon, boite=boite),
        Motif.APPELANT_INCONNU,
    )
    _refuse(_lire(LECTEUR, boite / DOC, boite, doublon), Motif.APPELANT_INCONNU)


def test_un_agent_defini_mais_hors_delegue_a_n_appelle_pas(boite):
    # Profondeur 1 : un sous-agent n'est reconnu que s'il est dans delegue_a du
    # principal. Une definition de plus, meme avec le droit de lire, ne vaut rien.
    intrus = DefinitionAgent(
        nom="intrus",
        role="banc",
        capacites=frozenset({Capacite.CONTENU_NON_FIABLE}),
        droits=frozenset({Droit.LIRE_DOCUMENTS}),
        prompt="banc",
    )
    d = _lire(Appelant("intrus", False), boite / DOC, boite, (*AGENTS, intrus))
    _refuse(d)


# --- Lecture de documents ----------------------------------------------------------


def test_le_lecteur_lit_un_fichier_regulier_de_la_boite(boite):
    d = _lire(LECTEUR, boite / DOC, boite)
    assert d == Decision(Verdict.PERMIS, ClasseAction.LECTURE, None)


def test_un_document_d_un_sous_repertoire_n_est_plus_lisible(boite):
    # V0-2b1 C1 : parent == boite exactement. Avant le lot, ce chemin etait permis.
    _refuse(_lire(LECTEUR, boite / "sous" / DOC, boite), Motif.HORS_BOITE)


def test_la_boite_se_compare_resolue(tmp_path, boite):
    # `Path` normalise deja « . » : `detour` est le meme chemin que `boite`. Ce banc
    # prouve seulement qu'une boite passee en `Path` equivalent reste reconnue ; la
    # resolution des liens (realpath) n'est pas exercee ici.
    detour = boite.parent / "." / "boite_entree"
    assert _lire(LECTEUR, boite / DOC, detour).verdict is Verdict.PERMIS


@pytest.mark.parametrize("nom", ["sophia", "contradicteur", "comptable", "operateur"])
def test_lire_sans_le_droit_refuse(nom, boite):
    principal = nom == AGENT_PRINCIPAL
    d = _lire(Appelant(nom, principal), boite / DOC, boite)
    _refuse(d)
    assert d.classe is ClasseAction.LECTURE


def test_seul_le_lecteur_peut_lire(boite):
    # Garde l'invariant sur toutes les definitions reelles, pas sur une liste fixe.
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        d = _lire(appelant, boite / DOC, boite)
        attendu = Droit.LIRE_DOCUMENTS in agent.droits
        assert (d.verdict is Verdict.PERMIS) is attendu, agent.nom


@pytest.mark.parametrize(
    "chemin",
    [
        DOC,
        f"boite_entree/{DOC}",
        f"~/{DOC}",
        f"./{DOC}",
    ],
)
def test_lecture_par_chemin_relatif_refusee(chemin, boite, monkeypatch):
    # Le repertoire courant pointe sur la boite : un chemin relatif s'y resoudrait.
    monkeypatch.chdir(boite)
    _refuse(_lire(LECTEUR, chemin, boite))


def test_lecture_hors_boite_refusee(tmp_path, boite):
    for chemin in (
        tmp_path / "config" / "secret",
        boite / ".." / ".." / "config" / "secret",
        boite / "sous" / ".." / ".." / "boite_entree_soeur",
        Path("/etc/passwd"),
        Path("//etc/passwd"),
        Path("/proc/self/root/etc/passwd"),
        boite.parent / "boite_entree_bis" / DOC,
    ):
        _refuse(_lire(LECTEUR, chemin, boite))


def test_un_prefixe_de_nom_n_est_pas_la_boite(tmp_path, boite):
    soeur = boite.parent / "boite_entree_bis"
    soeur.mkdir()
    (soeur / DOC).write_bytes(CONTENU_PDF)
    _refuse(_lire(LECTEUR, soeur / DOC, boite))


def test_la_boite_elle_meme_n_est_pas_lisible(boite):
    _refuse(_lire(LECTEUR, boite, boite))
    _refuse(_lire(LECTEUR, boite / "sous", boite))


def test_lien_dans_la_boite_vers_l_exterieur_refuse(tmp_path, boite):
    (boite / "lien.pdf").symlink_to(tmp_path / "config" / "secret")
    _refuse(_lire(LECTEUR, boite / "lien.pdf", boite))


def test_repertoire_lien_dans_la_boite_refuse(tmp_path, boite):
    (boite / "rep").symlink_to(tmp_path / "config")
    _refuse(_lire(LECTEUR, boite / "rep" / "secret", boite))


def test_boite_remplacee_par_un_lien_refusee(tmp_path):
    # La boite elle-meme est un lien vers le config dir : realpath suivrait le lien
    # et le fichier paraitrait « sous la boite resolue ».
    execution = tmp_path / "execution"
    execution.mkdir()
    cible = tmp_path / "config"
    cible.mkdir()
    (cible / "secret").write_text("s")
    boite = execution / "boite_entree"
    boite.symlink_to(cible)
    _refuse(_lire(LECTEUR, boite / "secret", boite))


def test_lien_dur_dans_la_boite_refuse(tmp_path, boite):
    os.link(tmp_path / "config" / "secret", boite / "dur.txt")
    _refuse(_lire(LECTEUR, boite / "dur.txt", boite))


def test_fichier_absent_ou_non_regulier_refuse(boite):
    os.mkfifo(boite / "tube")
    _refuse(_lire(LECTEUR, boite / "absent.pdf", boite))
    _refuse(_lire(LECTEUR, boite / "tube", boite))


@pytest.mark.parametrize(
    "chemin",
    ["\x00", "doc\x00.pdf", "/" + "a" * 5000, "/" + "a/" * 3000 + "x"],
)
def test_chemins_pathologiques_refuses_sans_exception(chemin, boite):
    # NUL fait lever lstat/realpath ; un nom trop long leve ENAMETOOLONG : la
    # politique ne leve que TypeError, tout le reste est un refus.
    if chemin.startswith("doc"):
        chemin = str(boite) + "/" + chemin
    _refuse(_lire(LECTEUR, chemin, boite))


def test_fichier_illisible_par_droits_reste_une_decision(tmp_path, boite):
    ferme = boite / "ferme"
    ferme.mkdir()
    (ferme / DOC).write_bytes(CONTENU_PDF)
    ferme.chmod(0o000)
    try:
        d = _lire(LECTEUR, ferme / DOC, boite)
    finally:
        ferme.chmod(0o700)
    assert isinstance(d, Decision)
    if os.geteuid() != 0:
        _refuse(d)


def test_decider_ne_cree_rien(tmp_path, boite):
    avant = sorted(p for p in tmp_path.rglob("*"))
    _lire(LECTEUR, boite / "absent" / DOC, boite)
    decider(PRINCIPAL, Deleguer("lecteur"), agents=AGENTS, boite=tmp_path / "nulle")
    assert sorted(p for p in tmp_path.rglob("*")) == avant


# --- Classes d'actions -------------------------------------------------------------

AGIT = DefinitionAgent(
    nom="sophia",
    role="banc",
    capacites=frozenset({Capacite.ACTION_EXTERIEURE}),
    droits=frozenset({Droit.DELEGUER}),
    prompt="banc",
)
INERTE = DefinitionAgent(
    nom="sophia",
    role="banc",
    capacites=frozenset({Capacite.DONNEES_PRIVEES}),
    droits=frozenset({Droit.DELEGUER}),
    prompt="banc",
)


@pytest.mark.parametrize("classe", sorted(CLASSES_A_VALIDER))
def test_classes_a_valider_avec_action_exterieure(classe, boite):
    d = decider(PRINCIPAL, Action(classe, EMPREINTE), agents=(AGIT,), boite=boite)
    assert d == Decision(Verdict.A_VALIDER, classe, None)


@pytest.mark.parametrize("classe", sorted(CLASSES_A_VALIDER))
def test_classes_a_valider_sans_action_exterieure_refusees(classe, boite):
    d = decider(PRINCIPAL, Action(classe, EMPREINTE), agents=(INERTE,), boite=boite)
    _refuse(d)
    assert d.classe is classe


def test_action_reversible_est_soumise_a_validation():
    # Decision de la personne (c) du 2026-11-08.
    assert ClasseAction.ACTION_REVERSIBLE in CLASSES_A_VALIDER
    assert ClasseAction.PAIEMENT not in CLASSES_A_VALIDER


@pytest.mark.parametrize("definition", [AGIT, INERTE])
def test_paiement_toujours_refuse(definition, boite):
    d = decider(
        PRINCIPAL,
        Action(ClasseAction.PAIEMENT, EMPREINTE),
        agents=(definition,),
        boite=boite,
    )
    _refuse(d, Motif.PAIEMENT_INTERDIT)
    assert d.classe is ClasseAction.PAIEMENT


def test_paiement_refuse_pour_tout_agent_reel(boite):
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        op = Action(ClasseAction.PAIEMENT, EMPREINTE)
        _refuse(decider(appelant, op, agents=AGENTS, boite=boite))


@pytest.mark.parametrize(
    "classe",
    [ClasseAction.LECTURE, ClasseAction.DELEGATION, ClasseAction.INCONNUE],
)
def test_action_d_une_autre_classe_refusee(classe, boite):
    # Une Action ne porte pas de regle de permission : la lecture et la delegation
    # passent par LireDocument et Deleguer, rien d'autre.
    d = decider(PRINCIPAL, Action(classe, EMPREINTE), agents=(AGIT,), boite=boite)
    _refuse(d)


def test_operation_inconnue_refusee(boite):
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        d = decider(appelant, Inconnue(EMPREINTE), agents=AGENTS, boite=boite)
        _refuse(d, Motif.OPERATION_INCONNUE)
        assert d.classe is ClasseAction.INCONNUE


def test_aucune_decision_a_valider_pour_lire_ou_deleguer(boite):
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        for op in (Deleguer("lecteur"), LireDocument(boite / DOC)):
            d = decider(appelant, op, agents=AGENTS, boite=boite)
            assert d.verdict is not Verdict.A_VALIDER
