"""Neutralite : les definitions et prompts ignorent le moteur ; un seul module
connait les noms d'outils."""

import ast
import re
from pathlib import Path

import pytest

from sophia.agents import AGENTS

SRC = Path(__file__).resolve().parents[1] / "src" / "sophia"
PROMPTS = sorted((SRC / "prompts").glob("*.md"))

# Liste ecrite a la main, independante du code.
OUTILS = [
    "Agent", "AskUserQuestion", "Bash", "CronCreate", "CronDelete", "CronList",
    "Edit", "EnterPlanMode", "EnterWorktree", "ExitPlanMode", "ExitWorktree",
    "Glob", "Grep", "LSP", "ListMcpResourcesTool", "Monitor", "NotebookEdit",
    "PowerShell", "PushNotification", "Read", "ReadMcpResourceTool",
    "SendMessage", "Skill", "TaskCreate", "TaskGet", "TaskList", "TaskOutput",
    "TaskStop", "TaskUpdate", "TeamCreate", "TeamDelete", "TodoWrite",
    "ToolSearch", "WebFetch", "WebSearch", "Workflow", "Write",
    "ListAgents", "REPL", "ReadMcpResourceDirTool", "RemoteTrigger",
    "ScheduleWakeup", "SendUserMessage", "StructuredOutput", "Tmux", "WebBrowser",
]  # fmt: skip
MOTIF_OUTIL = re.compile(r"\b(?:" + "|".join(OUTILS) + r")\b")


# Le texte de la personne est libre : il peut dire `Read` ou `Claude` sans rien
# coupler au moteur. Ce qui se livre reste garde : le prompt sans la section de la
# personne, et, dans valeurs_et_style.md, le gabarit, qui est son premier commentaire.
SECTION_DE_LA_PERSONNE = "\n## Valeurs et style de l'utilisateur\n"
GABARIT = re.compile(r"\s*<!--.*?-->", re.DOTALL)


def livre_du_prompt(prompt: str) -> str:
    return prompt.partition(SECTION_DE_LA_PERSONNE)[0]


def gabarit_de(texte: str) -> str:
    trouve = GABARIT.match(texte.removeprefix("\ufeff"))
    return trouve.group() if trouve else ""


def textes_de_definition(a):
    return {
        f"{a.nom}.nom": a.nom,
        f"{a.nom}.role": a.role,
        f"{a.nom}.prompt": livre_du_prompt(a.prompt),
        f"{a.nom}.delegue_a": " ".join(a.delegue_a),
    }


def tous_les_textes():
    for a in AGENTS:
        yield from textes_de_definition(a).items()
    for p in PROMPTS:
        texte = p.read_text(encoding="utf-8")
        yield p.name, gabarit_de(texte) if p.stem == "valeurs_et_style" else texte


def test_les_fichiers_de_prompts_existent():
    assert {p.stem for p in PROMPTS} >= {a.nom for a in AGENTS}


@pytest.mark.parametrize("nom,texte", list(tous_les_textes()))
def test_aucun_nom_d_outil_dans_les_definitions_et_prompts(nom, texte):
    assert MOTIF_OUTIL.search(texte) is None, nom


@pytest.mark.parametrize("nom,texte", list(tous_les_textes()))
def test_aucun_mcp_dans_les_definitions_et_prompts(nom, texte):
    assert "mcp__" not in texte.lower(), nom


@pytest.mark.parametrize("nom,texte", list(tous_les_textes()))
def test_le_mot_claude_est_absent_des_definitions_et_prompts(nom, texte):
    assert "claude" not in texte.lower(), nom


def test_le_gabarit_livre_reste_sous_la_garde():
    fichier = next(p for p in PROMPTS if p.stem == "valeurs_et_style")
    assert "<!--" in gabarit_de(fichier.read_text(encoding="utf-8"))
    assert MOTIF_OUTIL.search(gabarit_de("<!-- Read -->\nlibre"))
    assert "claude" in gabarit_de("<!-- Claude -->").lower()


def test_le_texte_de_la_personne_echappe_a_la_garde():
    texte = "<!-- gabarit -->\nJ'ecris Read et Claude.\n<!-- note Bash -->"
    assert MOTIF_OUTIL.search(gabarit_de(texte)) is None
    assert "claude" not in gabarit_de(texte).lower()
    prompt = f"livre{SECTION_DE_LA_PERSONNE}\nRead et Claude\n"
    assert livre_du_prompt(prompt) == "livre"


def constantes_chaine(source: Path):
    arbre = ast.parse(source.read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
            yield noeud.value


def nomme_un_outil(texte: str) -> bool:
    return texte.partition("(")[0] in OUTILS or "mcp__" in texte


def test_le_rendu_connait_bien_les_noms_d_outils_sinon_la_garde_ne_garde_rien():
    assert any(
        nomme_un_outil(c) for c in constantes_chaine(SRC / "rendu_claude_code.py")
    )


# Decision de la personne (g) : tout module `*_claude_code.py` est un adaptateur et
# peut nommer les outils ; aucun autre. La liste des neutres est ecrite a la main.
ADAPTATEURS = sorted(SRC.glob("*_claude_code.py"))
NEUTRES = [p for p in sorted(SRC.glob("*.py")) if p not in ADAPTATEURS]
NEUTRES_DU_LOT = [
    "politique.py",
    "validation.py",
    "journal.py",
    "repertoires.py",
    "essais.py",
    "quarantaine.py",
    "vidage.py",
]


def test_les_adaptateurs_sont_exactement_le_rendu_le_crochet_la_sortie_et_le_lecteur():
    # Decision de la personne (V0-2b2b SL3) : `sortie_claude_code.py` est un adaptateur.
    # Decision de la personne (V0-2b2b SL4b1b1, Q1) : `lecteur_claude_code.py` aussi.
    assert [p.name for p in ADAPTATEURS] == [
        "crochet_claude_code.py",
        "lecteur_claude_code.py",
        "rendu_claude_code.py",
        "sortie_claude_code.py",
    ]


def test_le_crochet_connait_bien_les_noms_d_outils_sinon_l_exemption_est_vaine():
    assert any(
        nomme_un_outil(c) for c in constantes_chaine(SRC / "crochet_claude_code.py")
    )


@pytest.mark.parametrize("module", NEUTRES, ids=lambda p: p.name)
def test_aucun_autre_module_ne_nomme_un_outil(module):
    fautifs = [c for c in constantes_chaine(module) if nomme_un_outil(c)]
    assert fautifs == []


@pytest.mark.parametrize("nom", NEUTRES_DU_LOT)
def test_les_modules_neutres_du_lot_sont_couverts_par_la_garde(nom):
    assert SRC / nom in NEUTRES


@pytest.mark.parametrize("nom", NEUTRES_DU_LOT)
def test_politique_validation_journal_sans_outil_ni_mcp_ni_moteur(nom):
    """Meme les commentaires et docstrings : ces modules ne savent pas quel moteur
    les appelle."""
    texte = (SRC / nom).read_text(encoding="utf-8")
    assert MOTIF_OUTIL.search(texte) is None, nom
    assert "mcp__" not in texte.lower(), nom
    assert "claude" not in texte.lower(), nom


@pytest.mark.parametrize("module", NEUTRES, ids=lambda p: p.name)
def test_un_module_neutre_n_importe_aucun_adaptateur(module):
    arbre = ast.parse(module.read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        noms = []
        if isinstance(noeud, ast.ImportFrom):
            noms = [noeud.module or ""]
        elif isinstance(noeud, ast.Import):
            noms = [a.name for a in noeud.names]
        for nom in noms:
            if module.name == "lanceur.py":  # le lanceur compose le rendu (V0-1)
                continue
            assert "_claude_code" not in nom, (module.name, nom)


def test_les_definitions_neutres_n_importent_pas_le_rendu():
    arbre = ast.parse((SRC / "agents.py").read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ImportFrom):
            assert "rendu" not in (noeud.module or "")
        if isinstance(noeud, ast.Import):
            assert all("rendu" not in a.name for a in noeud.names)
