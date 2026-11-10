"""Graphe d'imports de `repertoires` (V0-2b2b SL4a1 CR8) : feuille, sans reexport."""

import ast
import sys
from pathlib import Path

import pytest

from sophia import crochet_claude_code, depot, lanceur, magasin, repertoires

SRC = Path(repertoires.__file__).parent
SYMBOLES = (
    "ouvrir_repertoire",
    "exiger_repertoire_prive",
    "ecrire_tout",
    "ACCES_TIERS",
    "ECRITURE_TIERCE",
    "BOITE_ENTREE",
)


def modules_importes(chemin):
    """Noms de modules importes (absolus ou `from . import x`), tous niveaux."""
    importes = set()
    for noeud in ast.walk(ast.parse(chemin.read_text(encoding="utf-8"))):
        if isinstance(noeud, ast.Import):
            importes |= {a.name for a in noeud.names}
        elif isinstance(noeud, ast.ImportFrom):
            base = ("." * noeud.level) + (noeud.module or "")
            importes.add(base)
            importes |= {f"{base}.{a.name}".lstrip(".") for a in noeud.names}
            importes |= {f"sophia.{a.name}" for a in noeud.names if noeud.level}
    return importes


def test_repertoires_porte_les_six_symboles():
    for nom in SYMBOLES:
        assert hasattr(repertoires, nom), nom


def test_repertoires_est_une_feuille_stdlib_seule():
    importes = modules_importes(SRC / "repertoires.py")
    racines = {n.lstrip(".").split(".")[0] for n in importes}
    assert "sophia" not in racines and not any(n.startswith(".") for n in importes)
    assert {r for r in racines if r} <= set(sys.stdlib_module_names), racines


@pytest.mark.parametrize(
    "module, interdits",
    [
        ("depot", {"sophia.lanceur"}),
        ("crochet_claude_code", {"sophia.lanceur"}),
        ("magasin", {"sophia.depot"}),
    ],
)
def test_aretes_interdites(module, interdits):
    importes = modules_importes(SRC / f"{module}.py")
    assert not (importes & interdits), importes & interdits


MODULES_CONSOMMATEURS = ["magasin", "depot", "lanceur", "crochet_claude_code"]


@pytest.mark.parametrize("module", MODULES_CONSOMMATEURS)
def test_aucun_reexport_importe_seulement_ce_qui_sert(module):
    """Un nom importe de `repertoires` doit etre employe ; `__all__` n'en porte aucun.

    Importer pour employer n'est pas reexporter ; importer sans employer l'est.
    """
    arbre = ast.parse((SRC / f"{module}.py").read_text(encoding="utf-8"))
    importes = {
        (a.asname or a.name)
        for n in ast.walk(arbre)
        if isinstance(n, ast.ImportFrom) and n.module == "sophia.repertoires"
        for a in n.names
    }
    employes = {n.id for n in ast.walk(arbre) if isinstance(n, ast.Name)} | {
        n.value.id
        for n in ast.walk(arbre)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
    }
    assert importes <= employes, importes - employes
    for n in arbre.body:
        if isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets
        ):
            assert not (set(SYMBOLES) & set(ast.literal_eval(n.value)))


@pytest.mark.parametrize("module", [magasin, depot, lanceur, crochet_claude_code])
def test_les_symboles_ne_sont_plus_definis_ailleurs(module):
    """Une seule definition : celle de `repertoires` (pas de copie locale)."""
    arbre = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    definis = set()
    for n in arbre.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            definis.add(n.name)
        elif isinstance(n, ast.Assign):
            definis |= {t.id for t in n.targets if isinstance(t, ast.Name)}
    assert not (definis & set(SYMBOLES)), definis & set(SYMBOLES)
