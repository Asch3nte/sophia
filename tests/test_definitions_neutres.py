"""Neutralite : les definitions et prompts ignorent le moteur ; un seul module
connait les noms d'outils."""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from sophia.agents import AGENTS, section_valeurs_et_style

SRC = Path(__file__).resolve().parents[1] / "src" / "sophia"
PROMPTS = sorted((SRC / "prompts").glob("*.md"))
# V0-3f1 : le gabarit de la personne vit dans docs/ (le fichier reel est hors depot).
# Il reste sous la garde : c'est un texte livre que la personne copie, et son premier
# commentaire n'entre jamais dans un prompt.
EXEMPLE = SRC.parents[1] / "docs" / "valeurs_et_style.exemple.md"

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
# personne, et, dans l'exemple de docs/, le gabarit, qui est son premier commentaire.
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
        yield p.name, texte
    yield EXEMPLE.name, gabarit_de(EXEMPLE.read_text(encoding="utf-8"))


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


def test_le_paquet_ne_porte_plus_de_valeurs_et_style():
    assert not [p for p in PROMPTS if p.stem == "valeurs_et_style"]


def test_le_gabarit_livre_reste_sous_la_garde():
    texte = EXEMPLE.read_text(encoding="utf-8")
    assert "<!--" in gabarit_de(texte)
    # Le gabarit couvre tout ce que le fichier livre contient : copie telle quelle,
    # il ne donne aucune section.
    assert section_valeurs_et_style(texte) == ""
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
    "disjonction.py",
]


def test_les_adaptateurs_sont_exactement_le_rendu_le_crochet_la_sortie_le_lecteur_la_transcription_et_le_resumeur():
    # Decision de la personne (V0-2b2b SL3) : `sortie_claude_code.py` est un adaptateur.
    # Decision de la personne (V0-2b2b SL4b1b1, Q1) : `lecteur_claude_code.py` aussi.
    # Decision de la personne (V0-3c, 2026-11-16) : `transcription_claude_code.py` aussi.
    # Cadrage V0-3d (2026-11-16, decoupage d1) : `resumeur_claude_code.py` aussi.
    assert [p.name for p in ADAPTATEURS] == [
        "crochet_claude_code.py",
        "lecteur_claude_code.py",
        "rendu_claude_code.py",
        "resumeur_claude_code.py",
        "sortie_claude_code.py",
        "transcription_claude_code.py",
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


# Les compositeurs assemblent les adaptateurs : le lanceur compose le rendu (V0-1),
# la reprise compose le Lecteur (SL4b2e, E1 tranche par l'orchestrateur le
# 2026-11-13), sophia-resumer compose transcription et resumeur (V0-3d2b, decision
# D1 de la personne le 2026-11-17), l'effacement lit les transcriptions pour s'autoriser
# (`menage`, registre `sophia-memoire-auto`, M-b2b, arbitrages). Liste fermee, ecrite a la
# main : un cinquieme est une decision.
COMPOSITEURS = ("lanceur.py", "menage.py", "reprise.py", "resumer.py")


def _adaptateurs_importes(module: Path) -> list[str]:
    arbre = ast.parse(module.read_text(encoding="utf-8"))
    importes = []
    for noeud in ast.walk(arbre):
        noms = []
        if isinstance(noeud, ast.ImportFrom):
            noms = [noeud.module or ""]
            # `from sophia import lecteur_claude_code` : le module est le nom importe.
            noms += [f"{noeud.module}.{a.name}" for a in noeud.names]
        elif isinstance(noeud, ast.Import):
            noms = [a.name for a in noeud.names]
        importes += [nom for nom in noms if "_claude_code" in nom]
    return importes


@pytest.mark.parametrize("module", NEUTRES, ids=lambda p: p.name)
def test_un_module_neutre_n_importe_aucun_adaptateur(module):
    if module.name in COMPOSITEURS:
        return
    assert _adaptateurs_importes(module) == [], module.name


def test_les_compositeurs_existent_et_composent_bien_un_adaptateur():
    """L'exemption ne couvre que des modules reels qui en ont besoin : un nom perime
    ou superflu dans `COMPOSITEURS` y laisserait un trou."""
    for nom in COMPOSITEURS:
        assert SRC / nom in NEUTRES, nom
        assert _adaptateurs_importes(SRC / nom) != [], nom


def test_la_garde_des_neutres_mord_encore_hors_des_compositeurs(tmp_path):
    fautif = tmp_path / "neutre.py"
    fautif.write_text("from sophia import lecteur_claude_code\n", encoding="utf-8")
    assert _adaptateurs_importes(fautif) != []
    fautif.write_text("from sophia.rendu_claude_code import x\n", encoding="utf-8")
    assert _adaptateurs_importes(fautif) != []


def test_les_definitions_neutres_n_importent_pas_le_rendu():
    arbre = ast.parse((SRC / "agents.py").read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ImportFrom):
            assert "rendu" not in (noeud.module or "")
        if isinstance(noeud, ast.Import):
            assert all("rendu" not in a.name for a in noeud.names)


# SL4b2d-suite : la garde B9 vit dans un module feuille, pour que le vidage ne tire
# plus le moteur (decision de la personne du 2026-11-13).
def modules_sophia_importes(source: str) -> set[str]:
    """Les modules `sophia.*` que `source` importe, `from sophia import x` compris
    (lu comme `sophia.x`)."""
    importes: set[str] = set()
    for noeud in ast.walk(ast.parse(source)):
        if isinstance(noeud, ast.Import):
            importes |= {a.name for a in noeud.names}
        elif isinstance(noeud, ast.ImportFrom) and noeud.level == 0:
            base = noeud.module or ""
            if base == "sophia":
                importes |= {f"sophia.{a.name}" for a in noeud.names}
            else:
                importes.add(base)
    return {m for m in importes if m == "sophia" or m.startswith("sophia.")}


def importe_le_lanceur(source: str) -> bool:
    return any(
        m == "sophia.lanceur" or m.startswith("sophia.lanceur.")
        for m in modules_sophia_importes(source)
    )


def test_disjonction_est_un_module_feuille():
    source = (SRC / "disjonction.py").read_text(encoding="utf-8")
    assert modules_sophia_importes(source) == set()


def test_la_garde_de_feuille_voit_un_import_de_sophia():
    for source in (
        "import sophia.journal",
        "from sophia.journal import FICHIER",
        "from sophia import journal",
        "def f():\n    from sophia.lanceur import LancementRefuse",
    ):
        assert modules_sophia_importes(source), source
    assert modules_sophia_importes("import os\nfrom pathlib import Path") == set()


def test_vidage_n_importe_pas_le_lanceur():
    source = (SRC / "vidage.py").read_text(encoding="utf-8")
    assert not importe_le_lanceur(source)
    assert "sophia.disjonction" in modules_sophia_importes(source)


@pytest.mark.parametrize(
    "source",
    [
        "from sophia import lanceur",
        "from sophia.lanceur import LancementRefuse",
        "import sophia.lanceur",
        "import sophia.lanceur as l",
        "def f():\n    from sophia import lanceur",
    ],
)
def test_la_garde_du_lanceur_mord_sur_un_import_du_lanceur(source):
    assert importe_le_lanceur(source)


@pytest.mark.parametrize(
    "source",
    [
        "from sophia.disjonction import LancementRefuse",
        "from sophia import disjonction",
        "import sophia.lanceur_autre",
    ],
)
def test_la_garde_du_lanceur_laisse_passer_les_autres_imports(source):
    assert not importe_le_lanceur(source)


def test_l_exception_garde_son_identite():
    from sophia import disjonction, lanceur, vidage

    assert lanceur.LancementRefuse is disjonction.LancementRefuse
    assert vidage.LancementRefuse is disjonction.LancementRefuse
    assert disjonction.LancementRefuse.__module__ == "sophia.disjonction"
    assert issubclass(disjonction.LancementRefuse, Exception)


def sophia_charges_apres_import(module):
    """Modules `sophia*` presents dans sys.modules apres `import module`, dans
    un interpreteur neuf (la transitivite ne se voit pas dans la source)."""
    code = (
        "import sys, json; import " + module + "; "
        "print(json.dumps(sorted(m for m in sys.modules "
        "if m == 'sophia' or m.startswith('sophia.'))))"
    )
    sortie = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    return set(json.loads(sortie.stdout))


def test_vidage_ne_charge_pas_le_lanceur_meme_indirectement():
    assert "sophia.lanceur" not in sophia_charges_apres_import("sophia.vidage")


def test_disjonction_ne_charge_aucun_autre_module_sophia():
    assert sophia_charges_apres_import("sophia.disjonction") <= {
        "sophia",
        "sophia.disjonction",
    }


def test_garde_transitive_peut_echouer():
    # Cas negatif : ce module importe reellement le lanceur.
    assert "sophia.lanceur" in sophia_charges_apres_import("sophia.lecteur_claude_code")
