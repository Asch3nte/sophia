"""`essais` (SL4b2b, bancs E) : ce que vaut l'issue d'une lecture refusee.

Le tableau attendu est ecrit a la main d'apres le cadrage (registre sophia-sl4b2,
§1) : jamais lu dans la production.
"""

import ast
from pathlib import Path

import pytest

from sophia import essais
from sophia.essais import Issue, arrete_le_vidage, compte_un_essai

SRC = Path(__file__).resolve().parents[1] / "src" / "sophia"

# (issue, compte un essai, arrete le vidage)
TABLEAU = [
    ("SYSTEMIQUE", "systemique", False, True),
    ("DOCUMENT", "document", True, False),
    ("ALTERATION", "alteration", False, False),
    ("DEJA_FAIT", "deja_fait", False, False),
    ("ECHEANCE", "echeance", True, True),
]


def test_issue_a_exactement_cinq_membres_aux_valeurs_stables():
    assert {m.name: m.value for m in Issue} == {n: v for n, v, _, _ in TABLEAU}
    assert len(Issue) == 5


@pytest.mark.parametrize(("nom", "valeur", "compte", "arrete"), TABLEAU)
def test_le_tableau_compte_et_arrete(nom, valeur, compte, arrete):
    issue = Issue[nom]
    assert issue == valeur
    assert compte_un_essai(issue) is compte
    assert arrete_le_vidage(issue) is arrete


@pytest.mark.parametrize("fonction", [compte_un_essai, arrete_le_vidage])
@pytest.mark.parametrize(
    "intrus",
    [None, 1, True, "document", "systemique", "echeance", object(), ("document",)],
)
def test_une_non_issue_leve_type_error_meme_egale_a_une_valeur(fonction, intrus):
    # Une `str` egale a la valeur d'une issue ne doit pas trouver sa ligne.
    with pytest.raises(TypeError):
        fonction(intrus)


def test_essais_est_dans_les_neutres_du_lot():
    from test_definitions_neutres import NEUTRES_DU_LOT

    assert "essais.py" in NEUTRES_DU_LOT
    assert (SRC / "essais.py").is_file()


def test_essais_ne_connait_ni_le_moteur_ni_ses_codes():
    arbre = ast.parse((SRC / "essais.py").read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ImportFrom):
            modules = [noeud.module or ""] + [a.name for a in noeud.names]
        elif isinstance(noeud, ast.Import):
            modules = [a.name for a in noeud.names]
        else:
            continue
        for module in modules:
            assert "claude_code" not in module
            assert "lecteur" not in module
    texte = (SRC / "essais.py").read_text(encoding="utf-8").lower()
    assert "claude" not in texte
    assert "mcp__" not in texte
    assert "codelecture" not in texte
    assert essais.Issue is Issue
