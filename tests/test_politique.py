"""Politique de refus par defaut : contrat V0-2a §7, bancs §5 cote politique.

La politique est derivee des definitions (Droit, delegue_a, capacites) : les bancs
nominaux passent par les definitions reelles, les bancs de classes par des
definitions synthetiques qui isolent la capacite en jeu.
"""

import hashlib
import os
from dataclasses import replace
from pathlib import Path

import pytest

from sophia.agents import (
    AGENT_PRINCIPAL,
    PRINCIPAUX,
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
    RendreSortie,
    Verdict,
    refus,
)
from sophia.politique import decider as decider_reel

AGENTS = charger_agents()
PAR_NOM = {a.nom: a for a in AGENTS}
# V0-2b2b SL2b : le Lecteur est le fil principal de sa propre session (principal
# attendu « lecteur ») ; les regles de lecture de la boite (§2.2, inchangees) se
# prouvent sur les definitions reelles, dans cette session.
PRINCIPAL = Appelant(AGENT_PRINCIPAL, True)
LECTEUR = Appelant("lecteur", True)
LECTEUR_SOUS_AGENT = Appelant("lecteur", False)


def decider(
    appelant, operation, *, agents, boite, principal=AGENT_PRINCIPAL, document=None
):
    """`decider` dans la session sophia, sauf `principal` explicite. Les bancs du
    principal attendu lui-meme (obligatoire, type, ensemble) appellent `decider_reel`.
    `document` : le document que la session traite (SL4b2a) ; `_lire` nomme `DOC`."""
    return decider_reel(
        appelant,
        operation,
        agents=agents,
        boite=boite,
        principal=principal,
        document=document,
    )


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


def _lire(appelant, chemin, boite, agents=AGENTS, principal="lecteur", document=DOC):
    """Un Read, par defaut dans la session du Lecteur qui traite `DOC`. Depuis SL4b2a,
    la lecture n'est permise que sur le document nomme : les refus de ce fichier qui
    ne nomment pas de motif gardent ainsi leur cause d'avant, pas `autre_document`."""
    return decider(
        appelant,
        LireDocument(Path(chemin)),
        agents=agents,
        boite=boite,
        principal=principal,
        document=document,
    )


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
        decider("sophia", Deleguer("comptable"), agents=AGENTS, boite=boite)
    with pytest.raises(TypeError):
        decider(PRINCIPAL, Deleguer("comptable"), agents=AGENTS, boite=str(boite))
    with pytest.raises(TypeError):
        decider(PRINCIPAL, "Deleguer", agents=AGENTS, boite=boite)


@pytest.mark.parametrize("principal", [None, b"sophia", 1, ("sophia",), ["sophia"]])
def test_decider_refuse_un_principal_qui_n_est_pas_une_chaine(principal, boite):
    with pytest.raises(TypeError):
        decider_reel(
            PRINCIPAL,
            Deleguer("comptable"),
            agents=AGENTS,
            boite=boite,
            principal=principal,
        )


def test_le_principal_de_decider_est_obligatoire_et_nomme(boite):
    with pytest.raises(TypeError):
        decider_reel(PRINCIPAL, Deleguer("comptable"), agents=AGENTS, boite=boite)
    with pytest.raises(TypeError):
        decider_reel(PRINCIPAL, Deleguer("comptable"), AGENTS, boite, "sophia")


OPERATIONS = {
    "lire": lambda b: LireDocument(b / DOC),
    "deleguer": lambda b: Deleguer("comptable"),
    "sortie": lambda b: RendreSortie(),
    "inconnue": lambda b: Inconnue(EMPREINTE),
    "envoi": lambda b: Action(ClasseAction.ENVOI, EMPREINTE),
}


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize(
    "principal",
    ["", "Sophia", "LECTEUR", "lecteur ", "comptable", "operateur", "contradicteur",
     "principal", "-", "inconnu"],
    ids=repr,
)  # fmt: skip
def test_un_principal_hors_ensemble_ne_reconnait_personne(principal, operation, boite):
    """Contrat SL2 point 2 : hors `PRINCIPAUX`, tout appel est refuse appelant_inconnu,
    y compris le fil principal qui porte ce nom et existe dans les definitions
    (comptable) : il n'est pas un principal pour autant."""
    assert principal not in PRINCIPAUX
    op = OPERATIONS[operation](boite)
    appelants = [Appelant(principal, True), Appelant(principal, False)]
    appelants += [Appelant(p, True) for p in sorted(PRINCIPAUX)]
    appelants += [Appelant(a.nom, False) for a in AGENTS]
    for appelant in appelants:
        d = decider(appelant, op, agents=AGENTS, boite=boite, principal=principal)
        _refuse(d, Motif.APPELANT_INCONNU)


@pytest.mark.parametrize("principal", sorted(PRINCIPAUX))
def test_seul_le_principal_attendu_est_le_fil_principal(principal, boite):
    """L'autre principal de l'ensemble, annonce comme fil principal, est inconnu :
    la session ne reconnait que le sien (contrat SL2 point 2)."""
    (autre,) = PRINCIPAUX - {principal}
    for op in OPERATIONS.values():
        d = decider(
            Appelant(autre, True), op(boite), agents=AGENTS, boite=boite,
            principal=principal,
        )  # fmt: skip
        _refuse(d, Motif.APPELANT_INCONNU)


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


def test_deleguer_au_lecteur_est_interdit(boite):
    # V0-2b2b SL1, contrat 3 : le Lecteur n'est plus dans le `delegue_a` reel.
    d = decider(PRINCIPAL, Deleguer("lecteur"), agents=AGENTS, boite=boite)
    _refuse(d, Motif.DELEGATION_INTERDITE)
    assert d.classe is ClasseAction.DELEGATION


@pytest.mark.parametrize("cible", ["comptable", "operateur", "contradicteur"])
def test_les_delegues_reels_sont_exactement_trois(cible, boite):
    # Contrat 1 : la liste, recopiee ici, pas lue sur la definition.
    assert set(PAR_NOM[AGENT_PRINCIPAL].delegue_a) == {
        "comptable",
        "operateur",
        "contradicteur",
    }
    d = decider(PRINCIPAL, Deleguer(cible), agents=AGENTS, boite=boite)
    assert d == Decision(Verdict.PERMIS, ClasseAction.DELEGATION, None)


@pytest.mark.parametrize("principal", sorted(PRINCIPAUX))
@pytest.mark.parametrize("operation", OPERATIONS)
def test_le_lecteur_sous_agent_est_un_appelant_inconnu(operation, principal, boite):
    # Contrat 4 (SL1), etendu en SL2b : un sous-agent « lecteur » (avec agent_id)
    # n'a de principal qui le delegue ni chez sophia, ni chez le Lecteur lui-meme.
    op = OPERATIONS[operation](boite)
    d = decider(LECTEUR_SOUS_AGENT, op, agents=AGENTS, boite=boite, principal=principal)
    _refuse(d, Motif.APPELANT_INCONNU)


@pytest.mark.parametrize("nom", ["lecteur", "comptable", "operateur", "contradicteur"])
def test_un_sous_agent_ne_delegue_pas(nom, boite):
    # SL2b : le jeu de banc est retire, la variante porte sur la session. Session
    # sophia : un sous-agent hors de son `delegue_a` (le Lecteur) est inconnu, un
    # delegue reel qui delegue est une delegation interdite. Session lecteur : le
    # Lecteur ne delegue a personne, tout sous-agent y est inconnu.
    d = decider(Appelant(nom, False), Deleguer("comptable"), agents=AGENTS, boite=boite)
    _refuse(
        d,
        Motif.APPELANT_INCONNU if nom == "lecteur" else Motif.DELEGATION_INTERDITE,
    )
    d = decider(
        Appelant(nom, False),
        Deleguer("comptable"),
        agents=AGENTS,
        boite=boite,
        principal="lecteur",
    )
    _refuse(d, Motif.APPELANT_INCONNU)


@pytest.mark.parametrize(
    "cible", ["comptable", "operateur", "contradicteur", "lecteur", "sophia"]
)
def test_le_lecteur_principal_ne_delegue_pas(cible, boite):
    """Contrat SL2 point 2 : session lecteur + Agent -> refus (il n'a pas DELEGUER)."""
    d = decider(
        LECTEUR, Deleguer(cible), agents=AGENTS, boite=boite, principal="lecteur"
    )
    _refuse(d, Motif.DELEGATION_INTERDITE)
    assert d.classe is ClasseAction.DELEGATION


def test_sophia_hors_fil_principal_ne_delegue_pas(boite):
    d = decider(
        Appelant("sophia", False), Deleguer("comptable"), agents=AGENTS, boite=boite
    )
    _refuse(d)


@pytest.mark.parametrize(
    "appelant",
    [Appelant(None, True), Appelant(None, False), Appelant("lecteur", True)],
)
def test_un_principal_qui_n_est_pas_sophia_ne_delegue_pas(appelant, boite):
    _refuse(decider(appelant, Deleguer("comptable"), agents=AGENTS, boite=boite))


@pytest.mark.parametrize("nom", [None, "inconnu", "general-purpose", "Sophia"])
def test_appelant_inconnu_refuse(nom, boite):
    for operation in (Deleguer("comptable"), LireDocument(boite / DOC)):
        for principal in sorted(PRINCIPAUX):
            for est_principal in (True, False):
                d = decider(
                    Appelant(nom, est_principal),
                    operation,
                    agents=AGENTS,
                    boite=boite,
                    principal=principal,
                )
                _refuse(d, Motif.APPELANT_INCONNU)


def test_noms_en_double_refusent_tout_appel(boite):
    doublon = (*AGENTS, PAR_NOM["comptable"])
    _refuse(
        decider(PRINCIPAL, Deleguer("comptable"), agents=doublon, boite=boite),
        Motif.APPELANT_INCONNU,
    )
    # Temoin : sans le doublon, la meme lecture est permise.
    assert _lire(LECTEUR, boite / DOC, boite).verdict is Verdict.PERMIS
    lecture_doublon = (*AGENTS, PAR_NOM["lecteur"])
    _refuse(_lire(LECTEUR, boite / DOC, boite, lecture_doublon), Motif.APPELANT_INCONNU)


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
    for principal in sorted(PRINCIPAUX):
        d = _lire(
            Appelant("intrus", False), boite / DOC, boite, (*AGENTS, intrus), principal
        )
        _refuse(d, Motif.APPELANT_INCONNU)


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
    # Session sophia : chacun y est reconnu, aucun n'a LIRE_DOCUMENTS.
    principal = nom == AGENT_PRINCIPAL
    d = _lire(Appelant(nom, principal), boite / DOC, boite, AGENTS, "sophia")
    _refuse(d, Motif.DROIT_ABSENT)
    assert d.classe is ClasseAction.LECTURE


def test_le_principal_lecteur_lit_personne_d_autre(boite):
    # Contrat SL2 point 5 : garde l'invariant sur toutes les definitions reelles,
    # chaque session de l'ensemble, chaque forme d'appelant (fil principal ou
    # sous-agent) : un seul couple lit, le fil principal « lecteur » dans sa session.
    assert [a.nom for a in AGENTS if Droit.LIRE_DOCUMENTS in a.droits] == ["lecteur"]
    noms = [a.nom for a in AGENTS] + ["inconnu", "principal"]
    for principal in sorted(PRINCIPAUX):
        for nom in noms:
            for est_principal in (True, False):
                appelant = Appelant(nom, est_principal)
                d = _lire(appelant, boite / DOC, boite, AGENTS, principal)
                attendu = (principal, appelant) == ("lecteur", LECTEUR)
                assert (d.verdict is Verdict.PERMIS) is attendu, (principal, appelant)


def test_session_sophia_personne_ne_lit_la_boite(boite):
    # Contrat SL2 point 2 : session sophia + agent_type lecteur sans agent_id ->
    # appelant_inconnu, Read de la boite compris ; sophia et ses delegues n'ont pas
    # le droit. Temoin : le meme Read, session lecteur, est permis.
    assert _lire(LECTEUR, boite / DOC, boite).verdict is Verdict.PERMIS
    _refuse(
        _lire(LECTEUR, boite / DOC, boite, AGENTS, "sophia"), Motif.APPELANT_INCONNU
    )
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        _refuse(_lire(appelant, boite / DOC, boite, AGENTS, "sophia"))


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
    decider(PRINCIPAL, Deleguer("comptable"), agents=AGENTS, boite=tmp_path / "nulle")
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


@pytest.mark.parametrize("principal", sorted(PRINCIPAUX))
def test_operation_inconnue_refusee(boite, principal):
    attendu = PAR_NOM[principal]
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == principal)
        d = decider(
            appelant,
            Inconnue(EMPREINTE),
            agents=AGENTS,
            boite=boite,
            principal=principal,
        )
        atteint = appelant.principal or agent.nom in attendu.delegue_a
        _refuse(d, Motif.OPERATION_INCONNUE if atteint else Motif.APPELANT_INCONNU)
        assert d.classe is ClasseAction.INCONNUE


def test_aucune_decision_a_valider_pour_lire_deleguer_ou_rendre_sa_sortie(boite):
    for principal in sorted(PRINCIPAUX):
        for agent in AGENTS:
            appelant = Appelant(agent.nom, agent.nom == principal)
            for op in (
                Deleguer("comptable"),
                LireDocument(boite / DOC),
                RendreSortie(),
            ):
                d = decider(
                    appelant, op, agents=AGENTS, boite=boite, principal=principal
                )
                assert d.verdict is not Verdict.A_VALIDER


# --- StructuredOutput (contrat SL2 point 3) ---------------------------------------


def test_le_principal_lecteur_rend_sa_sortie(boite):
    d = decider(
        LECTEUR, RendreSortie(), agents=AGENTS, boite=boite, principal="lecteur"
    )
    assert d == Decision(Verdict.PERMIS, ClasseAction.SORTIE, None)


def test_sophia_reelle_n_a_pas_de_contrat_de_sortie_et_ne_rend_pas_de_sortie(boite):
    # Mordant « StructuredOutput permis a sophia -> rouge », sur les definitions
    # reelles (arbitrage SL2b : le droit derive de `contrat_sortie`).
    assert PAR_NOM["sophia"].contrat_sortie is None
    d = decider(PRINCIPAL, RendreSortie(), agents=AGENTS, boite=boite)
    _refuse(d, Motif.DROIT_ABSENT)
    assert d.classe is ClasseAction.SORTIE


@pytest.mark.parametrize("nom", ["comptable", "operateur", "contradicteur"])
def test_un_sous_agent_de_sophia_ne_rend_pas_de_sortie(nom, boite):
    d = decider(Appelant(nom, False), RendreSortie(), agents=AGENTS, boite=boite)
    _refuse(d, Motif.DROIT_ABSENT)
    assert d.classe is ClasseAction.SORTIE


@pytest.mark.parametrize("principal", sorted(PRINCIPAUX))
def test_le_lecteur_avec_agent_id_ne_rend_pas_de_sortie(principal, boite):
    d = decider(
        LECTEUR_SOUS_AGENT,
        RendreSortie(),
        agents=AGENTS,
        boite=boite,
        principal=principal,
    )
    _refuse(d, Motif.APPELANT_INCONNU)
    assert d.classe is ClasseAction.SORTIE


def test_le_lecteur_en_session_sophia_ne_rend_pas_de_sortie(boite):
    d = decider(LECTEUR, RendreSortie(), agents=AGENTS, boite=boite)
    _refuse(d, Motif.APPELANT_INCONNU)


def test_un_lecteur_sans_contrat_de_sortie_ne_rend_pas_de_sortie(boite):
    # Arbitrage SL2b : le droit vient du contrat de sortie, comme l'outil au rendu,
    # pas du nom. Retire, le meme fil principal est refuse.
    sans = tuple(
        replace(a, contrat_sortie=None) if a.nom == "lecteur" else a for a in AGENTS
    )
    assert PAR_NOM["lecteur"].contrat_sortie is not None
    d = decider(LECTEUR, RendreSortie(), agents=sans, boite=boite, principal="lecteur")
    _refuse(d, Motif.DROIT_ABSENT)


def test_un_sous_agent_qui_aurait_un_contrat_ne_rend_pas_sa_sortie_pour_autant(boite):
    # Seul le fil principal rend sa sortie (politique.py, case RendreSortie) : un
    # delegue atteint qui porterait un contrat de sortie est refuse. Definitions
    # synthetiques : aucun delegue reel n'a de contrat.
    lecteur = PAR_NOM["lecteur"]
    delegue = replace(lecteur, nom="extracteur")
    principal = replace(PAR_NOM["sophia"], delegue_a=("extracteur",))
    agents = (principal, delegue)
    temoin = decider(
        Appelant("extracteur", False), Deleguer("x"), agents=agents, boite=boite
    )
    _refuse(temoin, Motif.DELEGATION_INTERDITE)  # il est bien atteint
    d = decider(
        Appelant("extracteur", False), RendreSortie(), agents=agents, boite=boite
    )
    _refuse(d, Motif.DROIT_ABSENT)
    assert delegue.contrat_sortie is not None


# --- SL4b2a : la session ne lit que le document qu'elle traite ---------------------
#
# Contrat (registre SL4b2) : `LireDocument` garde l'ordre droit, `_sous_boite`, nom,
# empreinte. Le nom (`chemin.name == document`) est juge APRES `_sous_boite` ; `None`
# (profil sans document) refuse toute lecture ; un autre document est `AUTRE_DOCUMENT`.


@pytest.fixture
def boite_a_deux_documents(boite):
    autre_contenu = b"%PDF-1.7\nautre\n"
    autre = hashlib.sha256(autre_contenu).hexdigest() + ".pdf"
    (boite / autre).write_bytes(autre_contenu)
    (boite / autre).chmod(0o400)
    assert autre != DOC
    return boite, autre


def test_le_document_nomme_est_permis_et_l_autre_est_autre_document(
    boite_a_deux_documents,
):
    boite, autre = boite_a_deux_documents
    d = _lire(LECTEUR, boite / DOC, boite, document=DOC)
    assert d == Decision(Verdict.PERMIS, ClasseAction.LECTURE, None)
    d = _lire(LECTEUR, boite / autre, boite, document=DOC)
    assert d == Decision(Verdict.REFUSE, ClasseAction.LECTURE, Motif.AUTRE_DOCUMENT)
    # Symetrique : le contrat vise le nom, pas le premier document venu.
    assert _lire(LECTEUR, boite / autre, boite, document=autre).verdict is (
        Verdict.PERMIS
    )
    d = _lire(LECTEUR, boite / DOC, boite, document=autre)
    assert d.motif is Motif.AUTRE_DOCUMENT


def test_sans_document_toute_lecture_est_autre_document(boite_a_deux_documents):
    boite, autre = boite_a_deux_documents
    for nom in (DOC, autre):
        d = _lire(LECTEUR, boite / nom, boite, document=None)
        assert d == Decision(Verdict.REFUSE, ClasseAction.LECTURE, Motif.AUTRE_DOCUMENT)


@pytest.mark.parametrize(
    "document",
    ["", ".", "..", f"sous/{DOC}", f"/{DOC}", DOC.upper(), DOC + "\n", DOC[:-1]],
    ids=repr,
)
def test_un_nom_qui_n_est_pas_exactement_le_nom_du_chemin_ne_permet_pas(
    boite, document
):
    d = _lire(LECTEUR, boite / DOC, boite, document=document)
    _refuse(d, Motif.AUTRE_DOCUMENT)


def test_hors_boite_prime_sur_autre_document(tmp_path, boite):
    # Le nom serait le bon, mais le chemin n'est pas direct dans la boite.
    _refuse(_lire(LECTEUR, boite / "sous" / DOC, boite, document=DOC), Motif.HORS_BOITE)
    _refuse(
        _lire(LECTEUR, boite.parent / "boite_entree_bis" / DOC, boite, document=DOC),
        Motif.HORS_BOITE,
    )


def test_un_lien_au_nom_du_document_nomme_ne_contourne_pas_la_boite(boite):
    (boite / "lien.pdf").symlink_to(boite / DOC)
    _refuse(
        _lire(LECTEUR, boite / "lien.pdf", boite, document="lien.pdf"), Motif.HORS_BOITE
    )
    # Et le lien ne rend pas le document cible lisible sous un autre nom.
    _refuse(
        _lire(LECTEUR, boite / DOC, boite, document="lien.pdf"), Motif.AUTRE_DOCUMENT
    )


def test_l_ordre_est_sous_boite_puis_nom_puis_empreinte(boite_a_deux_documents):
    boite, autre = boite_a_deux_documents
    (boite / autre).chmod(0o600)
    (boite / autre).write_bytes(b"contenu altere")  # nom ne correspond plus
    (boite / autre).chmod(0o400)
    _refuse(_lire(LECTEUR, boite / autre, boite, document=DOC), Motif.AUTRE_DOCUMENT)
    _refuse(
        _lire(LECTEUR, boite / autre, boite, document=autre), Motif.DOCUMENT_INVALIDE
    )


@pytest.mark.parametrize("document", [DOC, None, "autre.pdf"], ids=repr)
def test_le_droit_prime_sur_le_nom_et_la_session_sophia_ne_lit_personne(
    boite, document
):
    for agent in AGENTS:
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        d = _lire(appelant, boite / DOC, boite, AGENTS, "sophia", document=document)
        _refuse(d)
        assert d.motif is not Motif.AUTRE_DOCUMENT, agent.nom
    # Session sophia, appelant « lecteur » principal : inconnu, jamais le nom.
    d = _lire(LECTEUR, boite / DOC, boite, AGENTS, "sophia", document=document)
    _refuse(d, Motif.APPELANT_INCONNU)
    d = _lire(
        LECTEUR_SOUS_AGENT, boite / DOC, boite, AGENTS, "lecteur", document=document
    )
    _refuse(d, Motif.APPELANT_INCONNU)


def test_seul_le_lecteur_principal_lit_et_seulement_le_document_nomme(boite):
    permis = []
    for principal in sorted(PRINCIPAUX):
        for nom in [a.nom for a in AGENTS]:
            for est_principal in (True, False):
                for document in (DOC, None, "autre.pdf"):
                    appelant = Appelant(nom, est_principal)
                    d = _lire(appelant, boite / DOC, boite, AGENTS, principal, document)
                    if d.verdict is Verdict.PERMIS:
                        permis.append((principal, appelant, document))
    assert permis == [("lecteur", LECTEUR, DOC)]


@pytest.mark.parametrize("document", [5, b"x", Path("x"), ["x"], True, 1.5])
def test_un_document_hors_str_ou_none_leve_type_error(boite, document):
    with pytest.raises(TypeError):
        _lire(LECTEUR, boite / DOC, boite, document=document)


@pytest.mark.parametrize("document", ["", "\x00", "../x", "é" * 300, DOC * 50])
def test_un_nom_de_document_etrange_ne_leve_rien(boite, document):
    # Aucune exception hors TypeError : un refus, pas un crash.
    d = _lire(LECTEUR, boite / DOC, boite, document=document)
    _refuse(d, Motif.AUTRE_DOCUMENT)
