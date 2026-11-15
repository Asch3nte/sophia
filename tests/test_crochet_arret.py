"""V0-2c2 : le crochet `StopFailure` (arret du tour sur une erreur de l'API).

Contrat : registre V0-2c, « Contrats V0-2c2 (StopFailure) » (S2, S3, S4), decision
Q3 (journal seul, nouvel evenement, type d'erreur en liste fermee, sinon marqueur
fixe) et note de l'orchestrateur (S4 : motif `entree_invalide`). La liste des douze
types et le marqueur sont recopies ici depuis le cadrage expert, pas lus dans le
code : le banc juge le code contre le cadrage.

- S2 : entree valide -> exactement une ligne `arret_en_erreur`, `erreur` = la valeur
  si elle est dans les douze, sinon `hors_liste` ; stdout vide ; code 0.
- S3 : `error_details`, `last_assistant_message` et toute cle inconnue n'entrent
  jamais au journal, ni en clair ni en empreinte, ni sur stdout/stderr.
- S4 : entree invalide -> une ligne, motif `entree_invalide`, rien de l'entree ;
  code 0 (StopFailure ne bloque rien).

`traiter` en processus ; `main` en sous-processus (`python -I`, comme le moteur)
par une amorce qui injecte l'attribut append-only. Tout s'ecrit sous `tmp_path` ;
aucun appareil, aucun port, rien sous le repertoire personnel.
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys

import pytest

from sophia import crochet_claude_code as cc
from sophia.journal import ABSENT, FICHIER, FS_APPEND_FL, empreinte, verifier_chaine

ARRET = "StopFailure"
SENTINELLE = "SENTINELLE_c2Zq9X"
SESSION_ID = "5e5510e0-0000-4000-8000-0000000002c2"
DELAI_PROCESSUS = 20

# Cadrage expert (registre V0-2c) : les douze valeurs fermees du champ `error`.
ERREURS_DU_CADRAGE = (
    "rate_limit",
    "overloaded",
    "authentication_failed",
    "oauth_org_not_allowed",
    "account_on_hold",
    "billing_error",
    "invalid_request",
    "model_not_found",
    "server_error",
    "max_output_tokens",
    "cloud_credential_error",
    "unknown",
)
HORS_LISTE = "hors_liste"

HORS_DE_LA_LISTE = [
    # Dans la grammaire du journal, mais pas dans les douze.
    "rate_limited",
    "server_error_2",
    "new_future_error",
    "stop",
    "a",
    "a" * 32,
    # Les mots du journal lui-meme : jamais recopies.
    "hors_liste",
    "erreur_interne",
    "entree_invalide",
    "-",
    "",
    # Proches des douze, hors grammaire du journal.
    "Rate_limit",
    "RATE_LIMIT",
    "rate-limit",
    "rate limit",
    " rate_limit",
    "rate_limit ",
    "rate_limit\n",
    "rate_limit\x00",
    "rate_limit|overloaded",
    "unknown|rate_limit",
    "a" * 33,
    "h:" + "0" * 64,
    # Unicode, dont des homoglyphes des douze.
    "rate_lımit",
    "rаte_limit",
    "échec",
    "日本",
    "\U0001f525",
    # Tres longues.
    "x" * 4096,
    "rate_limit" * 10_000,
    SENTINELLE,
]


def avec_append(descripteur):
    """Ce que la lecture reelle rendrait d'un journal pose par root (chattr +a)."""
    return FS_APPEND_FL


@pytest.fixture
def lieux(tmp_path, journal_prive):
    execution = tmp_path / "execution"
    execution.mkdir()
    journal = tmp_path / "journal"
    journal.mkdir(mode=0o700)
    journal_prive(journal)
    return {"execution": execution, "journal": journal}


def donnees(principal="sophia", **modif):
    """Une entree StopFailure du fil principal, textes libres semes de la sentinelle."""
    base = {
        "session_id": SESSION_ID,
        "transcript_path": f"/srv/{SENTINELLE}/transcript.jsonl",
        "cwd": "/srv/sophia/run",
        "hook_event_name": ARRET,
        "agent_type": principal,
        "permission_mode": "dontAsk",
        "error": "rate_limit",
        "error_details": f"429 Too Many Requests {SENTINELLE}",
        "last_assistant_message": f"Je lisais le document... {SENTINELLE}",
    }
    base.update(modif)
    return {k: v for k, v in base.items() if v is not _RETIRE}


_RETIRE = object()


def brut(objet) -> bytes:
    return json.dumps(objet, ensure_ascii=False).encode()


def arreter(lieux, entree, *, principal="sophia", lire_attributs=avec_append, **kw):
    if not isinstance(entree, bytes):
        entree = brut(entree)
    return cc.traiter(
        ARRET,
        entree,
        execution=lieux["execution"],
        journal=lieux["journal"],
        principal=principal,
        lire_attributs=lire_attributs,
        **kw,
    )


def octets_journal(lieux):
    f = lieux["journal"] / FICHIER
    return f.read_bytes() if f.exists() else b""


def lignes_journal(lieux):
    f = lieux["journal"] / FICHIER
    if not octets_journal(lieux):
        return []
    verifier_chaine(f)
    return [json.loads(x) for x in f.read_bytes().splitlines()]


def exiger_permis(issue):
    """S2 : stdout vide, code 0 ; rien sur stderr non plus."""
    assert (issue.code, issue.stdout, issue.stderr) == (0, "", "")


def exiger_arret(ligne, *, erreur, principal="sophia", mode="dontAsk"):
    """La ligne d'une entree valide du fil principal : constat sans objet, le type,
    ni outil, ni identifiant d'appel, ni empreinte d'entree."""
    assert ligne["v"] == 3
    assert ligne["evenement"] == "arret_en_erreur"
    assert ligne["erreur"] == erreur
    assert (ligne["verdict"], ligne["classe"], ligne["motif"]) == (
        "constate",
        "sans_objet",
        "-",
    )
    assert (ligne["outil"], ligne["tool_use_id"], ligne["empreinte_entree"]) == (
        "-",
        "-",
        "-",
    )
    assert (ligne["session"], ligne["principal"], ligne["appelant"]) == (
        SESSION_ID,
        principal,
        "principal",
    )
    assert ligne["mode"] == mode


def exiger_entree_invalide(ligne, *, principal="sophia"):
    """S4 : la ligne `entree_invalide`, sans rien de l'entree."""
    assert ligne["v"] == 3
    assert ligne["evenement"] == "arret_en_erreur"
    assert (ligne["verdict"], ligne["classe"], ligne["motif"], ligne["erreur"]) == (
        "constate",
        "sans_objet",
        "entree_invalide",
        "-",
    )
    assert ligne["principal"] == principal
    for champ in ("session", "appelant", "outil", "mode", "empreinte_entree"):
        assert ligne[champ] == ABSENT, champ
    assert ligne["tool_use_id"] == ABSENT


def traces_interdites(entree: bytes, objet=None):
    """Ce qui ne doit jamais parvenir au journal ni aux sorties (S3) : la sentinelle,
    en clair, en empreinte brute ou canonique ; l'empreinte de l'entree entiere et
    celle de chaque texte libre."""
    traces = {
        SENTINELLE,
        hashlib.sha256(SENTINELLE.encode()).hexdigest(),
        empreinte(SENTINELLE),
        hashlib.sha256(entree).hexdigest(),
    }
    if isinstance(objet, dict):
        traces.add(empreinte(objet))
        for cle in ("error_details", "last_assistant_message"):
            if cle in objet:
                traces.add(empreinte(objet[cle]))
                if isinstance(objet[cle], str):
                    traces.add(hashlib.sha256(objet[cle].encode()).hexdigest())
    return traces


def exiger_sans_trace(octets: bytes, entree: bytes, objet=None):
    texte = octets.decode("ascii")
    for trace in traces_interdites(entree, objet):
        assert trace not in texte, trace[:20]


# --- S2 : une ligne, le type en liste fermee ----------------------------------------


@pytest.mark.parametrize("principal", ["sophia", "lecteur"])
@pytest.mark.parametrize("erreur", ERREURS_DU_CADRAGE)
def test_c2_s2_chaque_type_du_cadrage_donne_une_ligne_a_ce_type(
    lieux, erreur, principal
):
    objet = donnees(principal, error=erreur)
    exiger_permis(arreter(lieux, objet, principal=principal))
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur=erreur, principal=principal)


@pytest.mark.parametrize("erreur", HORS_DE_LA_LISTE, ids=lambda v: ascii(v)[:40])
def test_c2_s2_un_type_hors_des_douze_donne_le_marqueur_fixe(lieux, erreur):
    objet = donnees(error=erreur)
    entree = brut(objet)
    exiger_permis(arreter(lieux, entree))
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur=HORS_LISTE)
    exiger_sans_trace(octets_journal(lieux), entree, objet)
    if erreur and erreur != "-":
        # Ni la valeur recue, ni son empreinte.
        assert empreinte(erreur) not in octets_journal(lieux).decode()


def test_c2_s2_les_douze_et_le_marqueur_tiennent_dans_le_journal_sans_empreinte(lieux):
    # Chaque ligne porte exactement le type, jamais une forme « h:<empreinte> ».
    for erreur in (*ERREURS_DU_CADRAGE, "inconnu_du_cadrage"):
        exiger_permis(arreter(lieux, donnees(error=erreur)))
    lignes = lignes_journal(lieux)
    assert [x["erreur"] for x in lignes] == [*ERREURS_DU_CADRAGE, HORS_LISTE]
    assert b"h:" not in octets_journal(lieux)


def test_c2_s2_chaque_appel_ajoute_exactement_une_ligne(lieux):
    for n, erreur in enumerate(["overloaded", "pas_dans_la_liste", "unknown"], 1):
        exiger_permis(arreter(lieux, donnees(error=erreur)))
        assert len(lignes_journal(lieux)) == n


def test_c2_s2_le_document_du_lecteur_ne_change_rien_a_la_ligne(lieux):
    nom = hashlib.sha256(b"x").hexdigest() + ".pdf"
    exiger_permis(
        arreter(
            lieux,
            donnees("lecteur", error="overloaded"),
            principal="lecteur",
            document=nom,
        )
    )
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur="overloaded", principal="lecteur")
    assert nom not in octets_journal(lieux).decode()


@pytest.mark.parametrize(
    "modif",
    [
        {"agent_type": "redacteur", "agent_id": "a1b2"},
        {"agent_type": _RETIRE},
        {"agent_type": "lecteur"},
    ],
    ids=["sous-agent", "sans-agent-type", "autre-principal"],
)
def test_c2_s2_un_appelant_hors_fil_principal_donne_une_ligne_qui_ne_le_dit_pas(
    lieux, modif
):
    exiger_permis(arreter(lieux, donnees(error="server_error", **modif)))
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "arret_en_erreur"
    assert ligne["erreur"] == "server_error"
    assert ligne["motif"] == "-"
    assert ligne["appelant"] != "principal"


def test_c2_s2_une_entree_minimale_suffit(lieux):
    # Sans textes libres, sans session, sans mode : valide, le type suffit.
    exiger_permis(arreter(lieux, {"hook_event_name": ARRET, "error": "unknown"}))
    (ligne,) = lignes_journal(lieux)
    assert (ligne["erreur"], ligne["motif"], ligne["session"], ligne["mode"]) == (
        "unknown",
        "-",
        "-",
        "-",
    )


# --- S3 : jamais les textes libres ---------------------------------------------------

LIBRES = [
    {},
    {"error_details": {"message": SENTINELLE, "code": [SENTINELLE, 429]}},
    {"last_assistant_message": [{"type": "text", "text": SENTINELLE}]},
    {"error_details": SENTINELLE * 1000, "last_assistant_message": SENTINELLE * 1000},
    {SENTINELLE: SENTINELLE, "inconnue": {"x": SENTINELLE}},
    {"inconnue": SENTINELLE, "autre": [SENTINELLE]},
    {"error_details": None, "last_assistant_message": 12, "z": SENTINELLE},
]


@pytest.mark.parametrize("libres", LIBRES, ids=range(len(LIBRES)))
@pytest.mark.parametrize("erreur", ["rate_limit", "pas_de_la_liste"])
def test_c2_s3_aucun_texte_libre_ni_son_empreinte_au_journal(lieux, libres, erreur):
    objet = {**donnees(error=erreur), **libres}
    entree = brut(objet)
    issue = arreter(lieux, entree)
    exiger_permis(issue)
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur=erreur if erreur in ERREURS_DU_CADRAGE else HORS_LISTE)
    exiger_sans_trace(octets_journal(lieux), entree, objet)
    # Aucune empreinte d'aucune sorte : session, mode et appelant y sont conformes.
    assert b"h:" not in octets_journal(lieux)


def test_c2_s3_la_ligne_ne_depend_pas_des_textes_libres(lieux, tmp_path, journal_prive):
    # Deux entrees qui ne different que par leurs textes libres : memes lignes, hors
    # horodatage et chainage.
    def ligne_de(objet, rep):
        rep.mkdir(mode=0o700)
        journal_prive(rep)
        arreter({**lieux, "journal": rep}, objet)
        (ligne,) = lignes_journal({"journal": rep})
        return {k: v for k, v in ligne.items() if k not in ("t", "prec")}

    a = ligne_de(donnees(error="overloaded"), tmp_path / "a")
    b = ligne_de(
        donnees(
            error="overloaded",
            error_details="autre",
            last_assistant_message=["x"],
            inconnue=1,
        ),
        tmp_path / "b",
    )
    assert a == b


# --- S4 : entree invalide -------------------------------------------------------------


def _au_dela_de_la_borne():
    objet = donnees(last_assistant_message="")
    taille = len(brut(objet))
    objet["last_assistant_message"] = SENTINELLE[0] * (
        cc.TAILLE_MAX_ENTREE + 1 - taille
    )
    entree = brut(objet)
    assert len(entree) == cc.TAILLE_MAX_ENTREE + 1
    return entree


INVALIDES = {
    "vide": b"",
    "json_casse": b'{"error": "rate_limit", "error_details": "' + SENTINELLE.encode(),
    "pas_du_json": SENTINELLE.encode(),
    "utf8_invalide": b'{"hook_event_name":"StopFailure","error":"\xff"}',
    "tableau": brut([donnees()]),
    "nul": b"null",
    "chaine": b'"rate_limit"',
    "nombre": b"42",
    "error_absent": brut(donnees(error=_RETIRE)),
    "error_nul": brut(donnees(error=None)),
    "error_nombre": brut(donnees(error=429)),
    "error_vrai": brut(donnees(error=True)),
    "error_flottant": brut(donnees(error=1.5)),
    "error_liste": brut(donnees(error=["rate_limit"])),
    "error_objet": brut(donnees(error={"type": "rate_limit", "d": SENTINELLE})),
    "error_objet_vide": brut(donnees(error={})),
    "evenement_absent": brut(donnees(hook_event_name=_RETIRE)),
    "autre_evenement": brut(donnees(hook_event_name="Stop")),
    "evenement_avant_outil": brut(donnees(hook_event_name="PreToolUse")),
}


@pytest.mark.parametrize("principal", ["sophia", "lecteur"])
@pytest.mark.parametrize("cas", [*INVALIDES, "au_dela_de_la_borne"])
def test_c2_s4_une_entree_invalide_donne_une_ligne_entree_invalide(
    lieux, cas, principal
):
    entree = _au_dela_de_la_borne() if cas == "au_dela_de_la_borne" else INVALIDES[cas]
    exiger_permis(arreter(lieux, entree, principal=principal))
    (ligne,) = lignes_journal(lieux)
    exiger_entree_invalide(ligne, principal=principal)
    exiger_sans_trace(octets_journal(lieux), entree)


def test_c2_s4_une_entree_a_la_borne_exacte_est_valide(lieux):
    objet = donnees(error="billing_error", last_assistant_message="")
    taille = len(brut(objet))
    objet["last_assistant_message"] = "x" * (cc.TAILLE_MAX_ENTREE - taille)
    entree = brut(objet)
    assert len(entree) == cc.TAILLE_MAX_ENTREE
    exiger_permis(arreter(lieux, entree))
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur="billing_error")


# --- Echecs : rien de l'entree, rien ne bloque ------------------------------------


def test_c2_journal_sans_ajout_seul_aucune_ligne_et_rien_ne_bloque(lieux):
    exiger_permis(arreter(lieux, donnees(), lire_attributs=lambda d: 0))
    assert octets_journal(lieux) == b""


def test_c2_une_panne_interne_donne_la_ligne_erreur_interne_sans_rien_de_l_entree(
    lieux, monkeypatch
):
    def panne(*_a, **_k):
        raise RuntimeError(SENTINELLE)

    monkeypatch.setattr(cc, "_mode_session", panne)
    entree = brut(donnees(error="overloaded"))
    exiger_permis(arreter(lieux, entree))
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "arret_en_erreur"
    assert (ligne["motif"], ligne["erreur"], ligne["verdict"]) == (
        "erreur_interne",
        "-",
        "constate",
    )
    exiger_sans_trace(octets_journal(lieux), entree)


# --- main en sous-processus : code, stdout, stderr -----------------------------------

AMORCE = """
import importlib
import sys
import time

from sophia import crochet_claude_code as cc
from sophia.journal import FS_APPEND_FL

point, sortie = sys.argv[1:3]


def panne(*_, **__):
    if sortie == "lent":
        time.sleep(60)
    if sortie == "un":
        raise SystemExit(1)
    if sortie == "interruption":
        raise KeyboardInterrupt("SENTINELLE_c2Zq9X")
    raise RuntimeError("SENTINELLE_c2Zq9X")


if point != "-":
    setattr(cc, point, panne)
sys.exit(cc.main(sys.argv[3:], lire_attributs=lambda d: FS_APPEND_FL))
"""


def _amorce(tmp_path):
    chemin = tmp_path / "amorce_c2.py"
    if not chemin.exists():
        chemin.write_text(AMORCE)
    return chemin


def argv_arret(lieux, principal="sophia"):
    return [
        ARRET,
        "--execution",
        str(lieux["execution"]),
        "--journal",
        str(lieux["journal"]),
        "--principal",
        principal,
    ]


def lancer(lieux, tmp_path, entree, *, argv=None, point="-", sortie="-"):
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(_amorce(tmp_path)),
            point,
            sortie,
            *(argv if argv is not None else argv_arret(lieux)),
        ],
        input=entree,
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=lieux["execution"],
        env={"PATH": "/nonexistent", "HOME": str(tmp_path / "home"), "LANG": "C.UTF-8"},
        check=False,
    )


def exiger_processus_muet(fini, entree):
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b""), fini
    for trace in traces_interdites(entree):
        assert trace.encode() not in fini.stdout + fini.stderr


@pytest.mark.parametrize("erreur", [*ERREURS_DU_CADRAGE, "nouveau_type", "é"])
def test_c2_main_une_entree_valide_rend_0_sans_rien_sur_stdout_ni_stderr(
    lieux, tmp_path, erreur
):
    entree = brut(donnees(error=erreur))
    fini = lancer(lieux, tmp_path, entree)
    exiger_processus_muet(fini, entree)
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur=erreur if erreur in ERREURS_DU_CADRAGE else HORS_LISTE)
    exiger_sans_trace(octets_journal(lieux), entree, donnees(error=erreur))


@pytest.mark.parametrize("cas", ["json_casse", "error_absent", "error_nombre"])
def test_c2_main_une_entree_invalide_rend_0_et_une_ligne_entree_invalide(
    lieux, tmp_path, cas
):
    entree = INVALIDES[cas]
    fini = lancer(lieux, tmp_path, entree)
    exiger_processus_muet(fini, entree)
    (ligne,) = lignes_journal(lieux)
    exiger_entree_invalide(ligne)


def test_c2_main_au_dela_de_la_borne_rend_0_et_une_ligne_entree_invalide(
    lieux, tmp_path
):
    entree = _au_dela_de_la_borne()
    fini = lancer(lieux, tmp_path, entree)
    exiger_processus_muet(fini, entree)
    (ligne,) = lignes_journal(lieux)
    exiger_entree_invalide(ligne)


def test_c2_main_a_la_borne_exacte_la_ligne_porte_le_type(lieux, tmp_path):
    objet = donnees(error="max_output_tokens", last_assistant_message="")
    objet["last_assistant_message"] = "x" * (cc.TAILLE_MAX_ENTREE - len(brut(objet)))
    entree = brut(objet)
    assert len(entree) == cc.TAILLE_MAX_ENTREE
    fini = lancer(lieux, tmp_path, entree)
    exiger_processus_muet(fini, entree)
    (ligne,) = lignes_journal(lieux)
    exiger_arret(ligne, erreur="max_output_tokens")


@pytest.mark.parametrize("sortie", ["exception", "un", "interruption"])
def test_c2_main_une_panne_rend_0_sans_trace(lieux, tmp_path, sortie):
    entree = brut(donnees())
    fini = lancer(lieux, tmp_path, entree, point="_arret_en_erreur", sortie=sortie)
    exiger_processus_muet(fini, entree)
    exiger_sans_trace(octets_journal(lieux), entree)


def test_c2_main_a_l_echeance_rend_0_sans_trace(lieux, tmp_path):
    entree = brut(donnees())
    fini = lancer(lieux, tmp_path, entree, point="_arret_en_erreur", sortie="lent")
    exiger_processus_muet(fini, entree)
    exiger_sans_trace(octets_journal(lieux), entree)


def test_c2_main_la_forme_d_avant_principal_n_ecrit_rien(lieux, tmp_path):
    # StopFailure n'a jamais ete rendu sans `--principal` : cinq elements ne nomment
    # aucun journal (comme SessionStart), rien ne s'ecrit, rien ne bloque.
    entree = brut(donnees())
    fini = lancer(lieux, tmp_path, entree, argv=argv_arret(lieux)[:5])
    exiger_processus_muet(fini, entree)
    assert octets_journal(lieux) == b""


# --- Sortie standard fermee, panne du journal (correctifs de relecture) ---------------


def _lancer_sortie_fermee(lieux, tmp_path, argv, entree):
    """fd 1 ferme avant l'exec : `sys.stdout` vaut `None` dans le processus."""

    def preparer():
        os.close(1)

    return subprocess.run(
        [sys.executable, "-I", str(_amorce(tmp_path)), "-", "-", *argv],
        input=entree,
        stdout=None,
        stderr=subprocess.PIPE,
        cwd=lieux["execution"],
        env={"PATH": "/nonexistent", "HOME": str(tmp_path / "home"), "LANG": "C.UTF-8"},
        timeout=DELAI_PROCESSUS,
        preexec_fn=preparer,
        check=False,
    )


def test_c2_main_stopfailure_sortie_standard_fermee_rend_0(lieux, tmp_path):
    entree = brut(donnees())
    fini = _lancer_sortie_fermee(lieux, tmp_path, argv_arret(lieux), entree)
    assert (fini.returncode, fini.stderr) == (0, b""), fini


def test_c2_main_pretooluse_sortie_standard_fermee_garde_le_code_2(lieux, tmp_path):
    # Pas d'elargissement : seul StopFailure (qui ne bloque rien) rend 0.
    argv = ["PreToolUse", *argv_arret(lieux)[1:]]
    fini = _lancer_sortie_fermee(lieux, tmp_path, argv, b"{}")
    assert fini.returncode == 2, fini


def _rien_ecrit_nulle_part(tmp_path):
    return sorted(
        (p.relative_to(tmp_path).as_posix(), p.stat().st_size)
        for p in tmp_path.rglob("*")
        if p.is_file() and p.name != "amorce_c2.py"
    )


@pytest.mark.parametrize("journal_absent", [False, True])
def test_c2_residu_panne_du_journal_rend_0_muet_et_n_ecrit_aucune_ligne(
    lieux, tmp_path, monkeypatch, capfd, journal_absent
):
    # RESIDU documente : sans ajout seul (ou journal absent) la panne n'est tracee
    # nulle part -- ni ligne `erreur_interne`, ni stdout, ni stderr. Fige l'etat.
    if journal_absent:
        shutil.rmtree(lieux["journal"])
    avant = _rien_ecrit_nulle_part(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(brut(donnees()))))
    code = cc.main(argv_arret(lieux), lire_attributs=lambda d: 0)
    sortie = capfd.readouterr()
    assert (code, sortie.out, sortie.err) == (0, "", "")
    assert _rien_ecrit_nulle_part(tmp_path) == avant
    assert octets_journal(lieux) == b""


# H2 (registre V0-2c2, passe adverse 1) : sur StopFailure le mode ne decide rien. Un
# `permission_mode` non conforme (non hachable, mauvais type, hors liste, absent) est
# lu de facon tolerante, comme sur SessionStart : la ligne reste `arret_en_erreur`,
# motif `-`, type d'erreur intact, jamais `erreur_interne`.
_MODES_NON_CONFORMES = [
    ["x"],
    [],
    {"a": 1},
    {},
    7,
    # Pas de flottant : `decoder_strict` refuse tout flottant a l'entree, la ligne
    # est alors `entree_invalide` avant toute lecture du mode (contrat S4, autre banc).
    True,
    None,
    "mode_inconnu",
    "",
    _RETIRE,
]


@pytest.mark.parametrize("principal", ["sophia", "lecteur"])
@pytest.mark.parametrize("mode", _MODES_NON_CONFORMES, ids=lambda v: ascii(v)[:30])
def test_c2_h2_un_mode_non_conforme_garde_la_ligne_et_le_type_d_erreur(
    lieux, mode, principal
):
    objet = donnees(principal, permission_mode=mode, error="overloaded")
    exiger_permis(arreter(lieux, objet, principal=principal))
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "arret_en_erreur"
    assert ligne["motif"] == "-"
    assert ligne["erreur"] == "overloaded"
    # Le mode attendu est ce que `_mode_session` rend : ABSENT si le champ manque,
    # l'empreinte de la valeur recue sinon (aucune valeur de la liste n'est un mode
    # de MODES). Jamais la valeur en clair, jamais `dontAsk` par defaut.
    attendu = ABSENT if mode is _RETIRE else f"h:{empreinte(mode)}"
    exiger_arret(ligne, erreur="overloaded", principal=principal, mode=attendu)
