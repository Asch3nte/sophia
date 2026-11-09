"""Definitions neutres des agents : tableau cadrage 4, regle de deux, coherence."""

import os
from itertools import combinations

import pytest

from sophia.agents import (
    AGENTS,
    Capacite,
    DefinitionAgent,
    DefinitionInvalide,
    Droit,
    RegleDeDeuxViolee,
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


def test_seul_sophia_delegue_et_a_les_quatre_autres():
    for a in AGENTS:
        if a.nom == "sophia":
            assert a.droits == {Droit.DELEGUER}
            assert set(a.delegue_a) == {
                "lecteur",
                "comptable",
                "operateur",
                "contradicteur",
            }
        else:
            assert Droit.DELEGUER not in a.droits
            assert a.delegue_a == ()


def test_seul_le_lecteur_lit_des_documents_et_seul_lui_a_le_droit():
    avec_droit = {a.nom for a in AGENTS if Droit.LIRE_DOCUMENTS in a.droits}
    assert avec_droit == {"lecteur"}


def test_lecteur_et_contradicteur_ne_recoivent_aucun_contexte_de_projet():
    isoles = {a.nom for a in AGENTS if a.contexte_isole}
    assert isoles == {"lecteur", "contradicteur"}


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
        [agent(nom="a", droits=[Droit.DELEGUER], delegue_a=["b"]), agent(nom="b")]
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


def test_le_lecteur_a_contrat_delegue_par_sophia_est_accepte():
    lecteur = agent("fouilleur", [CNF], contrat_sortie=SCHEMA_LECTEUR)
    verifier_definitions((principal("fouilleur"), lecteur))


def test_l_exemption_ne_vient_pas_du_nom():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("lecteur"), agent("lecteur", [CNF])))


@pytest.mark.parametrize(
    "schema", [schema_voisin(), Objet({})], ids=["meme_contenu", "autre"]
)
def test_l_exemption_ne_vient_pas_d_un_autre_schema(schema):
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (principal("lecteur"), agent("lecteur", [CNF], contrat_sortie=schema))
        )


def test_l_exemption_tombe_si_l_agent_delegue():
    lecteur = agent(
        "lecteur",
        [CNF],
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
                agent("milieu", (), [Droit.DELEGUER], ["fond"]),
                agent("fond", [CNF]),
            )
        )


def test_l_exemption_ne_coupe_que_le_contenu_non_fiable():
    """Le contrat borne ce que rend le delegue, pas ce qu'on peut lui faire faire."""
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (
                agent("chef", [CNF, AE], [Droit.DELEGUER], ["aide"]),
                agent("aide", [DP], contrat_sortie=SCHEMA_LECTEUR),
            )
        )


def test_le_contenu_non_fiable_propre_au_delegant_compte_malgre_l_exemption():
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (
                agent("chef", [CNF, DP], [Droit.DELEGUER], ["aide"]),
                agent("aide", [AE], contrat_sortie=SCHEMA_LECTEUR),
            )
        )


def test_un_cycle_de_delegation_se_termine_et_est_juge():
    a = agent("a", [DP], [Droit.DELEGUER], ["b"])
    verifier_definitions((a, agent("b", [DP], [Droit.DELEGUER], ["a"])))
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions(
            (
                agent("a", [DP, AE], [Droit.DELEGUER], ["b"]),
                agent("b", [CNF], [Droit.DELEGUER], ["a"]),
            )
        )


def test_un_delegue_inconnu_reste_une_definition_invalide():
    with pytest.raises(DefinitionInvalide):
        verifier_definitions((principal("absent"),))


def test_les_cinq_agents_reels_passent_la_fermeture():
    assert len(AGENTS) == 5
    verifier_fermeture(AGENTS)
    verifier_definitions(AGENTS)


def test_le_lecteur_reel_porte_le_contrat_et_ne_delegue_pas():
    lecteur = next(a for a in AGENTS if a.nom == "lecteur")
    assert lecteur.contrat_sortie is SCHEMA_LECTEUR
    assert lecteur.delegue_a == ()


def test_le_contrat_de_sortie_ne_rend_pas_la_definition_inhachable():
    assert len(set(AGENTS)) == 5


# --- constat 16 : ce que la personne ecrit ------------------------------

TITRE = "## Valeurs et style de l'utilisateur"
LIRE_SOPHIA = """
from sophia.agents import charger_agents
print(next(a for a in charger_agents() if a.nom == "sophia").prompt, end="")
"""


def prompt_de_sophia(copie, contenu: bytes):
    (copie.prompts / "valeurs_et_style.md").write_bytes(contenu)
    return copie.lancer(LIRE_SOPHIA)


@pytest.mark.parametrize(
    "contenu",
    [
        b"",
        b"\xef\xbb\xbf",
        b"<!-- seul -->\n",
        b"\xef\xbb\xbf<!-- seul -->\n",
        b"\xef\xbb\xbf<!-- a --> \n<!-- b -->\n\n",
    ],
    ids=["vide", "bom", "commentaire", "bom_commentaire", "bom_deux_commentaires"],
)
def test_sans_texte_la_section_n_existe_pas(copie, contenu):
    livre = (copie.prompts / "sophia.md").read_text(encoding="utf-8")
    sortie = prompt_de_sophia(copie, contenu)
    assert sortie.returncode == 0, sortie.stderr
    assert sortie.stdout == livre


@pytest.mark.parametrize(
    "contenu",
    [
        "Je prefere le vrai.\n",
        "﻿Je prefere le vrai.\n",
        "<!-- gabarit -->\nJe prefere le vrai.\n",
        "﻿<!-- gabarit -->\nJe prefere le vrai.\n",
    ],
    ids=["seul", "bom", "gabarit", "bom_gabarit"],
)
def test_le_texte_de_la_personne_forme_la_section_sans_bom(copie, contenu):
    livre = (copie.prompts / "sophia.md").read_text(encoding="utf-8")
    sortie = prompt_de_sophia(copie, contenu.encode("utf-8"))
    assert sortie.returncode == 0, sortie.stderr
    assert sortie.stdout == f"{livre}\n{TITRE}\n\nJe prefere le vrai.\n"


@pytest.mark.parametrize(
    "contenu",
    [
        b"<!-- jamais ferme\n",
        b"\xef\xbb\xbf<!-- jamais ferme\n",
        b"<!-- ferme -->\nTexte\n<!-- jamais ferme\n",
    ],
    ids=["seul", "bom", "second"],
)
def test_un_commentaire_non_ferme_est_refuse(copie, contenu):
    sortie = prompt_de_sophia(copie, contenu)
    assert sortie.returncode != 0
    assert "DefinitionInvalide" in sortie.stderr
    assert sortie.stdout == ""


# --- correctif c : l'exemption du contrat exige l'absence d'ACTION_EXTERIEURE ---


@pytest.mark.parametrize(
    "capacites",
    [[CNF, AE], [CNF, DP, AE]],
    ids=["cnf_ae", "cnf_dp_ae"],
)
def test_un_agent_sous_contrat_avec_action_exterieure_est_refuse(capacites):
    lecteur = agent("lecteur", capacites, contrat_sortie=SCHEMA_LECTEUR)
    with pytest.raises(RegleDeDeuxViolee):
        verifier_definitions((principal("lecteur"), lecteur))


@pytest.mark.parametrize(
    "capacites", [[CNF], [CNF, DP]], ids=["contenu", "contenu_donnees"]
)
def test_un_agent_sous_contrat_sans_action_exterieure_est_accepte(capacites):
    lecteur = agent("lecteur", capacites, contrat_sortie=SCHEMA_LECTEUR)
    verifier_definitions((principal("lecteur"), lecteur))


# --- correctif d : lecture bornee des prompts ---------------------------------

CODE_MAIN = """
import sys
from sophia.lanceur import main
sys.exit(main(["--repertoire-execution", sys.argv[2], "--config-dir", sys.argv[3], "--journal", sys.argv[4]]))
"""
DELAI_PROMPT = 10.0


def lancer_main(copie, tmp_path):
    return copie.lancer(
        CODE_MAIN,
        tmp_path / "exec",
        tmp_path / "config",
        tmp_path / "journal",
        chemin=str(tmp_path / "bin"),
    )


def remplacer_valeurs(copie, forme):
    fichier = copie.prompts / "valeurs_et_style.md"
    fichier.unlink()
    if forme == "fifo":
        os.mkfifo(fichier)
    else:
        fichier.symlink_to("/dev/zero")


@pytest.mark.parametrize("forme", ["fifo", "lien_dev_zero"])
def test_un_prompt_fifo_ou_sans_fin_donne_un_refus_net_sans_blocage(
    copie, tmp_path, forme
):
    remplacer_valeurs(copie, forme)
    sortie = lancer_main(copie, tmp_path)
    assert sortie.returncode == 1, sortie.stderr
    assert sortie.stderr.startswith("sophia : "), sortie.stderr
    assert "Traceback" not in sortie.stderr
    assert "prompt illisible : valeurs_et_style.md" in sortie.stderr, sortie.stderr
