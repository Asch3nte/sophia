"""Definitions neutres des agents : tableau cadrage 4, regle de deux, coherence."""

from dataclasses import replace
from itertools import combinations

import pytest

from sophia.agents import (
    AGENTS,
    NOM_RESUMEUR,
    PRINCIPAUX,
    PROMPTS,
    Capacite,
    DefinitionAgent,
    DefinitionInvalide,
    Droit,
    RegleDeDeuxViolee,
    avec_valeurs_et_style,
    section_valeurs_et_style,
    verifier_definitions,
    verifier_fermeture,
    verifier_regle_de_deux,
)
from sophia.sortie_lecteur import SCHEMA_LECTEUR, Objet

CNF = Capacite.CONTENU_NON_FIABLE
DP = Capacite.DONNEES_PRIVEES
AE = Capacite.ACTION_EXTERIEURE

# Tableau cadrage 4, ecrit a la main (codage au pire cas du registre V0-1) :
# une capacite bornee compte comme detenue.
TABLEAU = {
    "sophia": frozenset({DP, AE}),
    "lecteur": frozenset({CNF}),
    "comptable": frozenset({DP}),
    "operateur": frozenset({DP, AE}),
    "contradicteur": frozenset({DP}),
    # V0-3d1 (cadrage V0-3d, agent resumeur) : lit une conversation (non fiable)
    # qui porte des donnees privees ; aucune action vers l'exterieur.
    "resumeur": frozenset({CNF, DP}),
}


def agent(nom="x", capacites=(), droits=(), delegue_a=(), **reste):
    return DefinitionAgent(
        nom=nom,
        role="role",
        capacites=frozenset(capacites),
        droits=frozenset(droits),
        prompt="prompt",
        delegue_a=tuple(delegue_a),
        **reste,
    )


def test_les_agents_de_la_v0_sont_exactement_ceux_du_registre():
    assert {a.nom for a in AGENTS} == set(TABLEAU)
    assert len(AGENTS) == len(TABLEAU)


@pytest.mark.parametrize("nom", sorted(TABLEAU))
def test_les_capacites_de_chaque_agent_suivent_le_tableau_4(nom):
    definition = next(a for a in AGENTS if a.nom == nom)
    assert definition.capacites == TABLEAU[nom]


def test_le_lecteur_n_a_ni_donnees_privees_ni_action_exterieure():
    lecteur = next(a for a in AGENTS if a.nom == "lecteur")
    assert lecteur.capacites == {CNF}


@pytest.mark.parametrize("nom", ["sophia", "comptable", "operateur", "contradicteur"])
def test_aucun_agent_hors_lecteur_ne_lit_du_contenu_non_fiable(nom):
    definition = next(a for a in AGENTS if a.nom == nom)
    assert CNF not in definition.capacites


def test_seul_sophia_delegue_et_a_tous_sauf_le_lecteur():
    # V0-2b2b SL1, contrat 1 : le Lecteur n'est plus dans aucun `delegue_a` (D3).
    for a in AGENTS:
        if a.nom == "sophia":
            assert a.droits == {Droit.DELEGUER}
            assert set(a.delegue_a) == {"comptable", "operateur", "contradicteur"}
            assert len(a.delegue_a) == 3
        else:
            assert Droit.DELEGUER not in a.droits
            assert a.delegue_a == ()


def test_seuls_le_lecteur_et_le_resumeur_lisent_du_contenu_non_fiable():
    # V0-3d1 : le resumeur lit une conversation (cadrage V0-3d, agent resumeur).
    assert {a.nom for a in AGENTS if CNF in a.capacites} == {"lecteur", "resumeur"}


def test_le_resumeur_est_hors_de_tout_profil_et_de_toute_delegation():
    """Cadrage V0-3d : nom `resumeur`, capacites {CNF, DP}, droits vides, contexte
    isole, dans aucun `delegue_a`, et pas un principal : il n'est lance que seul,
    hors profil, par `resumeur_claude_code`."""
    assert NOM_RESUMEUR == "resumeur"
    (resumeur,) = (a for a in AGENTS if a.nom == NOM_RESUMEUR)
    assert resumeur.capacites == {CNF, DP}
    assert resumeur.droits == frozenset()
    assert resumeur.contexte_isole is True
    assert resumeur.delegue_a == ()
    assert NOM_RESUMEUR not in PRINCIPAUX
    for a in AGENTS:
        assert NOM_RESUMEUR not in a.delegue_a, a.nom
    verifier_regle_de_deux(resumeur)


def test_le_contrat_de_sortie_du_resumeur_est_vide_decision_orchestrateur_v0_3d1():
    # Triage V0-3d1 : son contrat reel est `schema_json_resumeur` (listes d'objets
    # que `sortie_lecteur` n'exprime pas) ; `contrat_sortie` ne vaut que pour un
    # agent de profil. Si cela change, c'est une decision, pas un reflexe.
    (resumeur,) = (a for a in AGENTS if a.nom == NOM_RESUMEUR)
    assert resumeur.contrat_sortie is None


def test_le_prompt_du_resumeur_est_son_fichier_sans_valeurs_ni_style():
    """Le prompt du resumeur est le fichier livre, tel quel : aucune section de
    valeurs et style ajoutee (cadrage V0-3d : « jamais valeurs/style »)."""
    (resumeur,) = (a for a in AGENTS if a.nom == NOM_RESUMEUR)
    attendu = (PROMPTS / "resumeur.md").read_text(encoding="utf-8")
    assert resumeur.prompt == attendu


def test_seul_le_lecteur_lit_des_documents_et_seul_lui_a_le_droit():
    avec_droit = {a.nom for a in AGENTS if Droit.LIRE_DOCUMENTS in a.droits}
    assert avec_droit == {"lecteur"}


def test_lecteur_contradicteur_et_resumeur_ne_recoivent_aucun_contexte_de_projet():
    isoles = {a.nom for a in AGENTS if a.contexte_isole}
    assert isoles == {"lecteur", "contradicteur", "resumeur"}


def test_les_definitions_livrees_passent_la_verification():
    verifier_definitions(AGENTS)
    for a in AGENTS:
        verifier_regle_de_deux(a)


def test_aucun_agent_livre_ne_cumule_les_trois_capacites():
    for a in AGENTS:
        assert not set(Capacite) <= a.capacites


def test_chaque_agent_livre_a_un_prompt_non_vide_et_un_role():
    for a in AGENTS:
        assert a.prompt.strip()
        assert a.role.strip()


# --- regle de deux -------------------------------------------------------


def test_un_agent_fictif_aux_trois_capacites_est_rejete():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_regle_de_deux(agent(capacites=Capacite))


def test_l_agent_aux_trois_capacites_est_rejete_aussi_par_la_verification_d_ensemble():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions([agent(capacites=Capacite)])


def test_un_agent_aux_trois_capacites_parmi_de_bons_agents_fait_echouer_l_ensemble():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions([*AGENTS, agent(nom="triple", capacites=Capacite)])


@pytest.mark.parametrize("paire", list(combinations(Capacite, 2)))
def test_deux_capacites_sur_trois_sont_admises(paire):
    verifier_regle_de_deux(agent(capacites=paire))


@pytest.mark.parametrize("une", list(Capacite))
def test_une_capacite_seule_est_admise(une):
    verifier_regle_de_deux(agent(capacites=[une]))


def test_aucune_capacite_est_admise():
    verifier_regle_de_deux(agent())


def test_la_regle_de_deux_est_une_valeur_de_capacites_pas_un_nom():
    # Un agent nomme comme un agent sain reste juge sur ses capacites.
    with pytest.raises(RegleDeDeuxViolee):
        verifier_regle_de_deux(agent(nom="lecteur", capacites=Capacite))


# --- DefinitionInvalide --------------------------------------------------


def test_un_nom_en_double_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions([agent(nom="a"), agent(nom="a")])


def test_une_delegation_sans_le_droit_de_deleguer_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions([agent(nom="a", delegue_a=["b"]), agent(nom="b")])


def test_le_droit_de_deleguer_sans_delegation_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions([agent(nom="a", droits=[Droit.DELEGUER])])


def test_une_delegation_vers_un_agent_inconnu_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(
            [agent(nom="a", droits=[Droit.DELEGUER], delegue_a=["fantome"])]
        )


def test_une_delegation_partiellement_inconnue_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(
            [
                agent(nom="a", droits=[Droit.DELEGUER], delegue_a=["b", "fantome"]),
                agent(nom="b"),
            ]
        )


def test_l_auto_delegation_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions([agent(nom="a", droits=[Droit.DELEGUER], delegue_a=["a"])])


def test_l_auto_delegation_parmi_d_autres_delegations_est_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(
            [
                agent(nom="a", droits=[Droit.DELEGUER], delegue_a=["b", "a"]),
                agent(nom="b"),
            ]
        )


def test_une_delegation_bien_formee_est_admise():
    verifier_definitions(
        [
            agent(nom="a", capacites=[AE], droits=[Droit.DELEGUER], delegue_a=["b"]),
            agent(nom="b"),
        ]
    )


def test_un_ensemble_vide_est_admis():
    verifier_definitions([])


def test_la_verification_accepte_un_iterateur_a_usage_unique():
    verifier_definitions(iter([agent(nom="a"), agent(nom="b")]))
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(iter([agent(nom="a"), agent(nom="a")]))


def test_les_deux_erreurs_sont_distinctes():
    assert not issubclass(DefinitionInvalide, RegleDeDeuxViolee)
    assert not issubclass(RegleDeDeuxViolee, DefinitionInvalide)


# --- constat 5 : regle de deux fermee par delegation --------------------


def schema_voisin():
    """Meme contenu que le schema du Lecteur, autre objet : pas le contrat."""
    return Objet(dict(SCHEMA_LECTEUR.champs))


def relais():
    return (
        agent("relais", [CNF, AE], [Droit.DELEGUER], ["operateur"]),
        agent("operateur", [DP, AE]),
    )


def principal(*delegues):
    return agent("sophia", [DP, AE], [Droit.DELEGUER], delegues)


def test_un_relais_qui_commande_un_agent_a_donnees_est_refuse():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(relais())
    with pytest.raises(RegleDeDeuxViolee):
        verifier_fermeture(relais())


def test_un_fouilleur_sans_contrat_delegue_par_sophia_est_refuse():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (principal("fouilleur"), agent("fouilleur", [CNF], [Droit.LIRE_DOCUMENTS]))
        )


def test_le_lecteur_a_contrat_delegue_par_sophia_est_refuse():
    # V0-2b2b SL1 (D3) : le contrat de sortie n'exempte plus de la regle de deux.
    # Avant le lot, ce meme ensemble etait accepte.
    lecteur = agent("fouilleur", [CNF], contrat_sortie=SCHEMA_LECTEUR)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("fouilleur"), lecteur))
    with pytest.raises(RegleDeDeuxViolee):
        verifier_fermeture((principal("fouilleur"), lecteur))


def test_un_agent_sous_contrat_qui_delegue_reste_refuse():
    # DELEGUER exige AE (verifier_droits) : le Lecteur qui delegue porte [CNF, AE].
    lecteur = agent(
        "lecteur",
        [CNF, AE],
        [Droit.DELEGUER],
        ["aide"],
        contrat_sortie=SCHEMA_LECTEUR,
    )
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("lecteur"), lecteur, agent("aide")))


def test_la_fermeture_traverse_plusieurs_niveaux():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (
                principal("milieu"),
                agent("milieu", [AE], [Droit.DELEGUER], ["fond"]),
                agent("fond", [CNF]),
            )
        )


def test_un_delegant_cnf_ae_est_refuse_malgre_un_delegue_sous_contrat():
    """Le contrat de sortie ne change rien : le delegant [CNF, AE] reste refuse."""
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (
                agent("chef", [CNF, AE], [Droit.DELEGUER], ["aide"]),
                agent("aide", [DP], contrat_sortie=SCHEMA_LECTEUR),
            )
        )


def test_le_contenu_non_fiable_propre_au_delegant_compte_avec_un_delegue_ae():
    # Depuis F2, un delegant doit porter AE (verifier_droits) : par
    # `verifier_definitions`, le cas « delegant CNF + DP, delegue AE » n'est plus
    # atteignable avec DELEGUER ; la fermeture, elle, le juge toujours (propriete
    # gardee sur `verifier_fermeture`, qui ne regarde pas les droits).
    chef = agent("chef", [CNF, DP], [Droit.DELEGUER], ["aide"])
    aide = agent("aide", [AE], contrat_sortie=SCHEMA_LECTEUR)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_fermeture((chef, aide))
    # Et par la verification complete, le meme ensemble est refuse (droits).
    with pytest.raises(DefinitionInvalide):
        verifier_definitions((chef, aide))


def test_un_cycle_de_delegation_se_termine_et_est_juge():
    a = agent("a", [DP, AE], [Droit.DELEGUER], ["b"])
    verifier_definitions((a, agent("b", [DP, AE], [Droit.DELEGUER], ["a"])))
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (
                agent("a", [DP, AE], [Droit.DELEGUER], ["b"]),
                agent("b", [CNF, AE], [Droit.DELEGUER], ["a"]),
            )
        )


def test_un_delegue_inconnu_reste_une_definition_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions((principal("absent"),))


def test_les_six_agents_reels_passent_la_fermeture():
    assert len(AGENTS) == 6
    verifier_fermeture(AGENTS)
    verifier_definitions(AGENTS)


def test_le_lecteur_reel_porte_le_contrat_et_ne_delegue_pas():
    lecteur = next(a for a in AGENTS if a.nom == "lecteur")
    assert lecteur.contrat_sortie is SCHEMA_LECTEUR
    assert lecteur.delegue_a == ()


def test_le_contrat_de_sortie_ne_rend_pas_la_definition_inhachable():
    assert len(set(AGENTS)) == 6


# --- constat 16 : ce que la personne ecrit (V0-3f1 : lu par le lanceur, hors paquet) ---

TITRE = "## Valeurs et style de l'utilisateur"
LIRE_SOPHIA = """
from sophia.agents import charger_agents
print(next(a for a in charger_agents() if a.nom == "sophia").prompt, end="")
"""


@pytest.mark.parametrize(
    "contenu",
    [
        "",
        "\ufeff",
        "<!-- seul -->\n",
        "\ufeff<!-- seul -->\n",
        "\ufeff<!-- a --> \n<!-- b -->\n\n",
        " \n\t\n",
    ],
    ids=["vide", "bom", "commentaire", "bom_commentaire", "deux_commentaires", "blanc"],
)
def test_sans_texte_la_section_n_existe_pas(contenu):
    assert section_valeurs_et_style(contenu) == ""
    assert avec_valeurs_et_style(AGENTS, "") == tuple(AGENTS)


@pytest.mark.parametrize(
    "contenu",
    [
        "Je prefere le vrai.\n",
        "\ufeffJe prefere le vrai.\n",
        "<!-- gabarit -->\nJe prefere le vrai.\n",
        "\ufeff<!-- gabarit -->\nJe prefere le vrai.\n",
        "\n\n  Je prefere le vrai.  \n\n",
    ],
    ids=["seul", "bom", "gabarit", "bom_gabarit", "blancs"],
)
def test_le_texte_de_la_personne_forme_la_section_sans_bom(contenu):
    section = section_valeurs_et_style(contenu)
    assert section == "Je prefere le vrai."
    sophia = next(a for a in AGENTS if a.nom == "sophia")
    complete = next(
        a for a in avec_valeurs_et_style(AGENTS, section) if a.nom == "sophia"
    )
    assert complete.prompt == f"{sophia.prompt}\n{TITRE}\n\nJe prefere le vrai.\n"


def test_un_seul_bom_de_tete_est_retire():
    # Un second BOM est un caractere de format (Cf) : refuse, pas avale.
    with pytest.raises(DefinitionInvalide, match="ligne 1"):
        section_valeurs_et_style("\ufeff\ufeffTexte")


@pytest.mark.parametrize(
    "contenu",
    [
        "<!-- jamais ferme\n",
        "\ufeff<!-- jamais ferme\n",
        "<!-- ferme -->\nTexte\n<!-- jamais ferme\n",
        "<!--",
    ],
    ids=["seul", "bom", "second", "nu"],
)
def test_un_commentaire_non_ferme_est_refuse(contenu):
    with pytest.raises(DefinitionInvalide, match="commentaire non ferme"):
        section_valeurs_et_style(contenu)


def test_un_commentaire_multiligne_est_retire():
    assert section_valeurs_et_style("a\n<!-- x\ny\nz -->\nb") == "a\n\nb"


@pytest.mark.parametrize(
    "caractere",
    [
        "\r",
        "\u2028",
        "\u2029",
        "\x00",
        "\x1b",
        "\x7f",
        "\u200b",
        "\u202e",
        "\u0085",
        "\u034f",
        "\u3164",
        "\ufe0f",
        "\U000e0100",
    ],
    ids=lambda c: f"U+{ord(c):04X}",
)
def test_un_controle_ou_un_invisible_est_refuse_a_sa_ligne(caractere):
    with pytest.raises(DefinitionInvalide) as erreur:
        section_valeurs_et_style(f"a\nb\nc{caractere}d\n")
    assert f"a la ligne 3, colonne 2 (U+{ord(caractere):04X})" in str(erreur.value)


def test_une_fin_de_ligne_crlf_est_refusee():
    with pytest.raises(DefinitionInvalide, match="CRLF"):
        section_valeurs_et_style("a\r\nb\r\n")


def test_le_saut_de_ligne_et_la_tabulation_sont_admis():
    assert section_valeurs_et_style("a\tb\n\tc\n\n\nd") == "a\tb\n\tc\n\n\nd"


def test_le_controle_porte_aussi_sur_les_commentaires():
    with pytest.raises(DefinitionInvalide, match="ligne 2"):
        section_valeurs_et_style("a\n<!-- \u200b -->\n")


def test_le_message_ne_recopie_pas_le_contenu():
    secret = "SECRET-DE-LA-PERSONNE"
    for texte in (f"{secret}\u200b\n", f"{secret}\r\n", f"<!-- {secret}\n"):
        with pytest.raises(DefinitionInvalide) as erreur:
            section_valeurs_et_style(texte)
        assert secret not in str(erreur.value)


def test_avec_valeurs_et_style_ne_change_que_sophia():
    avant = tuple(AGENTS)
    apres = avec_valeurs_et_style(AGENTS, "Texte")
    assert [a.nom for a in apres] == [a.nom for a in avant]
    for ancien, nouveau in zip(avant, apres, strict=True):
        if ancien.nom == "sophia":
            assert nouveau.prompt == f"{ancien.prompt}\n{TITRE}\n\nTexte\n"
            assert replace(nouveau, prompt=ancien.prompt) == ancien
        else:
            assert nouveau == ancien


def test_charger_agents_ne_lit_ni_srv_ni_valeurs_et_style(copie):
    """Le prompt de sophia est exactement prompts/sophia.md ; le paquet ne porte plus
    de valeurs_et_style.md et charger_agents n'ouvre jamais le chemin de /srv."""
    assert not (copie.prompts / "valeurs_et_style.md").exists()
    code = LIRE_SOPHIA.replace(
        "from sophia.agents",
        "import builtins, os\n"
        "_o = os.open\n"
        "_b = builtins.open\n"
        "def _garde(f, *a, **k):\n"
        "    assert 'valeurs_et_style' not in str(f) and not str(f).startswith('/srv'), f\n"
        "builtins.open = lambda f, *a, **k: (_garde(f), _b(f, *a, **k))[1]\n"
        "os.open = lambda f, *a, **k: (_garde(f), _o(f, *a, **k))[1]\n"
        "from sophia.agents",
    )
    sortie = copie.lancer(code)
    assert sortie.returncode == 0, sortie.stderr
    livre = (copie.prompts / "sophia.md").read_text(encoding="utf-8")
    assert sortie.stdout == livre
    assert TITRE not in sortie.stdout


# --- un agent sous contrat, meme avec ACTION_EXTERIEURE, reste refuse ---


@pytest.mark.parametrize(
    "capacites",
    [[CNF, AE], [CNF, DP, AE]],
    ids=["cnf_ae", "cnf_dp_ae"],
)
def test_un_agent_sous_contrat_avec_action_exterieure_est_refuse_sous_sophia(
    capacites,
):
    lecteur = agent("lecteur", capacites, contrat_sortie=SCHEMA_LECTEUR)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("lecteur"), lecteur))


@pytest.mark.parametrize(
    "capacites", [[CNF], [CNF, DP]], ids=["contenu", "contenu_donnees"]
)
def test_un_agent_sous_contrat_sans_action_exterieure_est_refuse_sous_sophia(
    capacites,
):
    # V0-2b2b SL1 (D3) : sans action exterieure, le delegue sous contrat apporte
    # encore son contenu non fiable a un principal [DP, AE]. Avant : accepte.
    lecteur = agent("lecteur", capacites, contrat_sortie=SCHEMA_LECTEUR)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("lecteur"), lecteur))


# --- V0-2b2b SL1, contrat 2 : regle de deux sans exemption -------------------------

CONTRATS = {
    "schema_lecteur": SCHEMA_LECTEUR,
    "meme_contenu": schema_voisin(),
    "vide": Objet({}),
    "sans_contrat": None,
}


@pytest.mark.parametrize("contrat", CONTRATS)
@pytest.mark.parametrize(
    "capacites", [[CNF], [CNF, DP]], ids=["contenu", "contenu_donnees"]
)
@pytest.mark.parametrize("isole", [True, False], ids=["isole", "non_isole"])
def test_tout_delegue_non_fiable_d_un_agent_dp_ae_viole_la_regle_de_deux(
    contrat, capacites, isole
):
    delegue = agent(
        "lecteur",
        capacites,
        [Droit.LIRE_DOCUMENTS],
        contexte_isole=isole,
        contrat_sortie=CONTRATS[contrat],
    )
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("lecteur"), delegue))
    with pytest.raises(RegleDeDeuxViolee):
        verifier_fermeture((principal("lecteur"), delegue))


def test_un_delegant_dp_ae_qui_n_est_pas_le_principal_viole_aussi():
    # La regle tient sur les capacites, pas sur le nom du delegant.
    chef = agent("chef", [DP, AE], [Droit.DELEGUER], ["lecteur"])
    lecteur = agent("lecteur", [CNF], contrat_sortie=SCHEMA_LECTEUR)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_fermeture((chef, lecteur))


def test_le_lecteur_reel_remis_dans_le_delegue_a_de_sophia_leve():
    """Garde executable de l'invariant C0 : les definitions reelles, Lecteur rendu."""
    par_nom = {a.nom: a for a in AGENTS}
    sophia = par_nom["sophia"]
    assert "lecteur" not in sophia.delegue_a
    remis = replace(sophia, delegue_a=("lecteur", *sophia.delegue_a))
    agents = tuple(remis if a.nom == "sophia" else a for a in AGENTS)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(agents)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_fermeture(agents)


def test_le_lecteur_reel_sous_un_principal_sans_action_exterieure_est_accepte():
    # Temoin : la regle refuse le cumul des trois, pas la delegation au Lecteur.
    par_nom = {a.nom: a for a in AGENTS}
    sophia = replace(
        par_nom["sophia"],
        capacites=frozenset({AE}),
        droits=frozenset({Droit.DELEGUER}),
        delegue_a=("lecteur",),
    )
    verifier_definitions(tuple(sophia if a.nom == "sophia" else a for a in AGENTS))


# --- F2 : un droit exige la capacite que le rendu lui reconnait --------------------


def _reelles_avec(remplacement):
    """Les definitions reelles dont l'agent de meme nom est remplace."""
    return tuple(remplacement if a.nom == remplacement.nom else a for a in AGENTS)


def test_f2_les_definitions_reelles_passent_la_verification_complete():
    verifier_definitions(AGENTS)


def test_f2_sophia_avec_lire_documents_est_refuse():
    par_nom = {a.nom: a for a in AGENTS}
    sophia = replace(
        par_nom["sophia"],
        droits=frozenset({*par_nom["sophia"].droits, Droit.LIRE_DOCUMENTS}),
    )
    assert CNF not in sophia.capacites
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(_reelles_avec(sophia))


def test_f2_un_fouilleur_dp_lire_documents_delegue_par_sophia_est_refuse():
    par_nom = {a.nom: a for a in AGENTS}
    fouilleur = agent("fouilleur", [DP], [Droit.LIRE_DOCUMENTS])
    sophia = replace(
        par_nom["sophia"], delegue_a=(*par_nom["sophia"].delegue_a, "fouilleur")
    )
    with pytest.raises(DefinitionInvalide):
        verifier_definitions((*_reelles_avec(sophia), fouilleur))


def test_f2_le_lecteur_sans_capacites_remis_dans_delegue_a_est_refuse():
    par_nom = {a.nom: a for a in AGENTS}
    assert Droit.LIRE_DOCUMENTS in par_nom["lecteur"].droits
    nu = replace(par_nom["lecteur"], capacites=frozenset())
    sophia = replace(
        par_nom["sophia"], delegue_a=("lecteur", *par_nom["sophia"].delegue_a)
    )
    agents = tuple(
        nu if a.nom == "lecteur" else sophia if a.nom == "sophia" else a for a in AGENTS
    )
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(agents)


@pytest.mark.parametrize("capacites", [(), (DP,), (CNF,), (CNF, DP)])
def test_f2_deleguer_sans_action_exterieure_est_refuse(capacites):
    with pytest.raises(DefinitionInvalide):
        verifier_definitions(
            (
                agent("a", capacites, [Droit.DELEGUER], ["b"]),
                agent("b"),
            )
        )


def test_f2_temoins_les_droits_avec_leur_capacite_passent():
    verifier_definitions(
        (
            agent("a", [AE], [Droit.DELEGUER], ["b"]),
            agent("b", [CNF], [Droit.LIRE_DOCUMENTS]),
        )
    )


def test_f2_le_rendu_et_la_definition_lisent_la_meme_table():
    # Une seule regle : les capacites que le rendu attribue a Read et a Agent sont
    # celles que la definition exige pour LIRE_DOCUMENTS et DELEGUER.
    from sophia.agents import CAPACITES_PAR_DROIT
    from sophia.rendu_claude_code import CAPACITES_PAR_OUTIL

    assert CAPACITES_PAR_DROIT[Droit.LIRE_DOCUMENTS] == {CNF}
    assert CAPACITES_PAR_DROIT[Droit.DELEGUER] == {AE}
    assert CAPACITES_PAR_OUTIL["Read"] == {CNF}
    assert CAPACITES_PAR_OUTIL["Agent"] == {AE}


def test_capacites_par_droit_couvre_chaque_droit():
    """Un droit sans entree ferait lever KeyError au rendu : la table est totale."""
    from sophia.agents import CAPACITES_PAR_DROIT

    assert set(CAPACITES_PAR_DROIT) == set(Droit)


# --- correctifs V0-3f1 : colonne, point de code, `-->` orphelin, sans sophia ---


def _message_controle(texte):
    with pytest.raises(DefinitionInvalide) as erreur:
        section_valeurs_et_style(texte)
    return str(erreur.value)


@pytest.mark.parametrize(
    "texte, position, code",
    [
        ("a\r\nb\r\n", "ligne 1, colonne 2", "U+000D"),
        ("a\nb\nc\u200bd\n", "ligne 3, colonne 2", "U+200B"),
        ("\t\tx\u200b", "ligne 1, colonne 4", "U+200B"),
        ("a\n\tb\x1b", "ligne 2, colonne 3", "U+001B"),
        ("é✓\U000e0100", "ligne 1, colonne 3", "U+E0100"),
        ("😀\ufe0f", "ligne 1, colonne 2", "U+FE0F"),
        ("a\u200bb\x1bc\r", "ligne 1, colonne 2", "U+200B"),
        ("a\n<!-- \u200b -->\n", "ligne 2, colonne 6", "U+200B"),
        ("\u200b", "ligne 1, colonne 1", "U+200B"),
    ],
    ids=[
        "crlf",
        "ligne3",
        "tabs",
        "tab-ligne2",
        "hors-bmp",
        "emoji",
        "premier",
        "commentaire",
        "debut",
    ],
)
def test_le_message_dit_ligne_colonne_et_point_de_code(texte, position, code):
    message = _message_controle(texte)
    assert f"a la {position} ({code})" in message


def test_seul_le_premier_caractere_refuse_est_cite():
    message = _message_controle("a\u200bb\x1bc\u202e")
    assert "U+200B" in message
    assert "U+001B" not in message and "U+202E" not in message


@pytest.mark.parametrize(
    "texte",
    [
        "texte -->",
        "<!-- a <!-- b --> c -->",
        "<!-- x --> y -->",
        "--> debut",
    ],
    ids=["nu", "imbrique", "apres-commentaire", "debut"],
)
def test_une_fleche_de_fermeture_orpheline_est_refusee(texte):
    message = _message_controle(texte)
    assert "-->" in message and "hors commentaire" in message
    assert "ne s'imbrique pas" in message


def test_la_fleche_orpheline_est_jugee_avant_les_caracteres():
    assert "hors commentaire" in _message_controle("a\u200b -->")


def test_l_ouverture_restante_est_jugee_avant_la_fleche_orpheline():
    # `<!--` sans fermeture restant apres retrait, et un `-->` orphelin avant lui.
    message = _message_controle("x --> <!-- jamais ferme")
    assert "commentaire non ferme" in message


def test_une_fleche_orpheline_ne_recopie_pas_le_contenu():
    assert "SECRET" not in _message_controle("SECRET -->")


def test_un_commentaire_bien_forme_n_est_pas_une_fleche_orpheline():
    assert section_valeurs_et_style("a <!-- b --> c") == "a  c"


def test_valeurs_non_vides_sans_agent_sophia_sont_refusees():
    autres = tuple(a for a in AGENTS if a.nom != "sophia")
    assert autres and len(autres) < len(AGENTS)
    with pytest.raises(DefinitionInvalide) as erreur:
        avec_valeurs_et_style(autres, "Texte")
    assert str(erreur.value) == (
        "agent principal absent : sophia ; valeurs et style sans destinataire"
    )


def test_section_vide_sans_agent_sophia_laisse_les_agents_inchanges():
    autres = tuple(a for a in AGENTS if a.nom != "sophia")
    assert avec_valeurs_et_style(autres, "") == autres
    assert avec_valeurs_et_style((), "") == ()
