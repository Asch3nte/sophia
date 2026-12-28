"""SL5b1 : le crochet `SessionStart` du profil sophia (injection des sorties).

Contrat : registre sophia-sl5, section « SL5b » : « Cadrage SL5b » (C1-C5, « Bancs
SL5b1 »), « Decisions de la personne (2026-11-14) » (Q-A constante fermee en echec,
Q-C en-tete compte dans le budget) et « Contrat Q-A precise ». Les bancs partent de ce
contrat, pas du code : l'oracle de la sortie (`_contexte`), les constantes
(`CONSTANTES`) et les motifs sont ecrits ici depuis le registre.

`traiter` en processus pour les issues et le journal ; `main` en sous-processus
(`python -I`, comme le moteur) pour argv, stdout/stderr/code, les pannes non
`Exception` et l'echeance reelle. Tout s'ecrit sous `tmp_path` ; aucun appareil,
aucun port, rien sous le repertoire personnel (HOME pointe dans `tmp_path`).
"""

import datetime
import errno
import io
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from aide_echeance import echeance

from sophia import crochet_claude_code as cc
from sophia import magasin
from sophia import sorties as mod_sorties
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    FICHIER,
    FS_APPEND_FL,
    empreinte,
    verifier_chaine,
)
from sophia.sortie_lecteur import CodeRejet, SortieRejetee
from sophia.sorties import CodeIllisible, SortieIllisible

DEBUT = "SessionStart"
TEMOIN = "TEMOIN_s5b1Qz"
SESSION_ID = "5e5510e0-0000-4000-8000-0000000005b1"
# C4 revise (decision (A) de la personne, 2026-11-14) : l'objet stdout entier, `\n`
# compris, tient en PIPE_BUF octets. PLACE = ce qui reste a `additionalContext` apres
# l'objet de l'en-tete seul (bornes derivees de PIPE_BUF et de l'enveloppe, jamais 8000).
PLACE = select.PIPE_BUF - len(cc.injection(cc.EN_TETE))
DELAI_PROCESSUS = 20

# Q-A precise : une ligne JSON canonique fermee, une par code ; meme enveloppe C4.
CODES_ECHEC = (
    "sorties_refusees",
    "trop_entrees",
    "erreur_interne",
    "journal_indisponible",
)
CONSTANTES = {
    code: json.dumps(
        {"code": code, "sorties": "indisponibles"},
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    + "\n"
    for code in CODES_ECHEC
}
COMPTE = re.compile(r'\{"ecartees":[0-9]+,"omises":[0-9]+\}\n')


def avec_append(descripteur):
    """Ce que la lecture reelle rendrait d'un journal pose par root (chattr +a)."""
    return FS_APPEND_FL


def sans_append(descripteur):
    return 0


# --- sorties posees par le banc ---------------------------------------------------


def canon(objet) -> bytes:
    return json.dumps(
        objet, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode()


def autre(**modif):
    """Une sortie `autre` que la publication produit sous des referentiels vides."""
    return {
        "type_document": "autre",
        "langue": "fr",
        "categorie": None,
        "emetteur_id": None,
        "date_document": None,
        "ref_texte": None,
        "anomalies": [],
        "ligne_bancaire": None,
        "invitation_agenda": None,
    } | modif


def valide(i: int):
    return autre(ref_texte=f"{i:032x}")


def nom(i: int) -> str:
    return f"{i:064x}.json"


def poser(rep, n, octets, mode=0o400, ns=None):
    chemin = rep / n
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, octets)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    if ns is not None:
        os.utime(chemin, ns=(ns, ns), follow_symlinks=False)
    return chemin


def poser_valides(rep, n, debut=0):
    """`n` sorties valides ; rend leurs lignes canoniques (avec `\\n`)."""
    lignes = set()
    for i in range(debut, debut + n):
        octets = canon(valide(i))
        poser(rep, nom(i), octets, ns=1_700_000_000_000_000_000 + i * 10**9)
        lignes.add(octets.decode() + "\n")
    return lignes


# --- entrees -----------------------------------------------------------------------

_SANS = object()


def donnees(**modif):
    """Un SessionStart du fil principal de Sophia (mesures M4/M7 : agent_type, sans
    agent_id, sans permission_mode). `_SANS` retire la cle."""
    base = {
        "session_id": SESSION_ID,
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": "/tmp",
        "hook_event_name": DEBUT,
        "source": "startup",
        "agent_type": "sophia",
    }
    base.update(modif)
    return {k: v for k, v in base.items() if v is not _SANS}


def brut(objet) -> bytes:
    return json.dumps(objet).encode()


@pytest.fixture
def lieux(tmp_path, journal_prive):
    execution = tmp_path / "execution"
    execution.mkdir()
    journal = tmp_path / "journal"
    journal.mkdir(mode=0o700)
    journal_prive(journal)
    sorties = tmp_path / "sorties"
    sorties.mkdir()
    sorties.chmod(0o700)
    return {"execution": execution, "journal": journal, "sorties": sorties}


def session(lieux, entree=None, *, lire_attributs=avec_append, **kw):
    if entree is None:
        entree = donnees()
    if not isinstance(entree, bytes):
        entree = brut(entree)
    kw.setdefault("principal", "sophia")
    kw.setdefault("sorties", lieux["sorties"])
    return cc.traiter(
        DEBUT,
        entree,
        execution=lieux["execution"],
        journal=lieux["journal"],
        lire_attributs=lire_attributs,
        **kw,
    )


def octets_journal(lieux):
    f = lieux["journal"] / FICHIER
    return f.read_bytes() if f.exists() else b""


def lignes_journal(lieux):
    f = lieux["journal"] / FICHIER
    if not f.exists() or not f.read_bytes():
        return []
    verifier_chaine(f)
    return [json.loads(x) for x in f.read_bytes().splitlines()]


def _contexte(stdout: str):
    """C4 : stdout vide, ou exactement une ligne, l'objet a la seule cle
    `hookSpecificOutput` {hookEventName, additionalContext}, en `json.dumps(...,
    ensure_ascii=True) + "\\n"`. Rend `additionalContext`, `None` si stdout est vide.
    """
    if stdout == "":
        return None
    assert stdout.isascii()
    assert len(stdout.encode("ascii")) <= select.PIPE_BUF
    assert stdout.endswith("\n") and stdout.count("\n") == 1
    objet = json.loads(stdout)
    assert list(objet) == ["hookSpecificOutput"]
    specifique = objet["hookSpecificOutput"]
    assert set(specifique) == {"hookEventName", "additionalContext"}
    assert specifique["hookEventName"] == DEBUT
    texte = specifique["additionalContext"]
    assert type(texte) is str
    assert len(texte) <= select.PIPE_BUF - len(cc.injection(""))
    attendu = {
        "hookSpecificOutput": {"hookEventName": DEBUT, "additionalContext": texte}
    }
    assert stdout == json.dumps(attendu, ensure_ascii=True) + "\n"
    return texte


def contexte(issue):
    """Toute issue SessionStart : code 0, stderr vide, stdout conforme a C4."""
    assert (issue.code, issue.stderr) == (0, "")
    return _contexte(issue.stdout)


def exiger_sans_texte_libre(texte, valides):
    """Propriete « jamais de texte libre » : `texte` est une constante fermee, ou
    l'en-tete fixe puis des sorties acceptees canoniques puis la ligne de comptes."""
    if texte in CONSTANTES.values():
        return
    assert texte.startswith(cc.EN_TETE), texte[:120]
    lignes = texte[len(cc.EN_TETE) :].splitlines(keepends=True)
    assert lignes and COMPTE.fullmatch(lignes[-1]), lignes[-1:]
    for ligne in lignes[:-1]:
        assert ligne in valides, ligne[:120]


class Espion:
    """Remplace `sorties.rendre_sorties` (attribut du module) : note chaque appel."""

    def __init__(self, effet=None):
        self.appels = []
        self.effet = effet

    def __call__(self, sorties, **kw):
        self.appels.append((sorties, kw))
        if self.effet is not None:
            return self.effet(sorties, **kw)
        return VRAI_RENDRE(sorties, **kw)


VRAI_RENDRE = mod_sorties.rendre_sorties


@pytest.fixture
def espion(monkeypatch):
    e = Espion()
    monkeypatch.setattr(mod_sorties, "rendre_sorties", e)
    return e


def lever(erreur):
    def effet(*_, **__):
        raise erreur

    return effet


# --- nominal -------------------------------------------------------------------------


def test_sl5b1_nominal_injecte_en_tete_sorties_et_comptes(lieux):
    valides = poser_valides(lieux["sorties"], 3)
    texte = contexte(session(lieux))
    assert texte is not None
    exiger_sans_texte_libre(texte, valides)
    corps = texte[len(cc.EN_TETE) :].splitlines(keepends=True)
    assert set(corps[:-1]) == valides and len(corps) == 4
    assert corps[-1] == '{"ecartees":0,"omises":0}\n'


def test_sl5b1_repertoire_vide_injecte_l_en_tete_et_les_comptes_seuls(lieux):
    texte = contexte(session(lieux))
    assert texte == cc.EN_TETE + '{"ecartees":0,"omises":0}\n'


def test_sl5b1_l_en_tete_est_une_ligne_ascii_fixe(lieux):
    # Q-C : en-tete fixe, compte dans le budget ; une ligne, rien de recu.
    assert type(cc.EN_TETE) is str and cc.EN_TETE.isascii()
    assert cc.EN_TETE.endswith("\n") and cc.EN_TETE.count("\n") == 1
    assert TEMOIN not in cc.EN_TETE
    premier = contexte(session(lieux))
    second = contexte(session(lieux, donnees(session_id="0" * 8)))
    assert premier == second


def test_sl5b1_nominal_journalise_une_ligne_debut_session_a_l_empreinte_du_texte(
    lieux,
):
    poser_valides(lieux["sorties"], 2)
    texte = contexte(session(lieux))
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "debut_session"
    assert (ligne["verdict"], ligne["classe"], ligne["motif"]) == (
        "constate",
        "sans_objet",
        ABSENT,
    )
    assert ligne["principal"] == "sophia"
    assert ligne["appelant"] == APPELANT_PRINCIPAL
    assert ligne["session"] == SESSION_ID
    assert (ligne["outil"], ligne["tool_use_id"]) == (ABSENT, ABSENT)
    assert ligne["mode"] == ABSENT  # SessionStart n'a pas de permission_mode
    assert ligne["empreinte_entree"] == empreinte(texte)


def test_sl5b1_aucun_octet_des_sorties_ni_de_l_en_tete_n_entre_au_journal(lieux):
    poser_valides(lieux["sorties"], 3, debut=0x7E57_0000)
    texte = contexte(session(lieux))
    brut_journal = octets_journal(lieux)
    for i in range(0x7E57_0000, 0x7E57_0003):
        assert f"{i:032x}".encode() not in brut_journal
    assert b"autre" not in brut_journal and b"ecartees" not in brut_journal
    assert cc.EN_TETE.strip().encode()[:40] not in brut_journal
    assert texte.encode() not in brut_journal


def test_sl5b1_permission_mode_ne_change_rien_au_debut_de_session(lieux):
    # C3 n'examine pas le mode : « auto » (MODES_REFUSES ailleurs) n'empeche rien.
    poser_valides(lieux["sorties"], 1)
    attendu = contexte(session(lieux))
    for mode in ("auto", "default", TEMOIN):
        assert contexte(session(lieux, donnees(permission_mode=mode))) == attendu
    assert [x["motif"] for x in lignes_journal(lieux)] == [ABSENT] * 4


# SL5b1 K1 : sur SessionStart le mode ne decide rien, quelle que soit sa forme.
MODES_ETRANGERS = {
    "liste_vide": [],
    "objet_vide": {},
    "liste": [1, "auto"],
    "objet": {"a": 1},
    "nul": None,
    "entier": 3,
    "chaine_inconnue": "x",
}


@pytest.mark.parametrize("cas", MODES_ETRANGERS)
def test_sl5b1_k1_un_mode_etranger_n_empeche_ni_les_sorties_ni_le_motif(lieux, cas):
    mode = MODES_ETRANGERS[cas]
    valides = poser_valides(lieux["sorties"], 2)
    temoin = contexte(session(lieux))
    issue = session(lieux, donnees(permission_mode=mode))
    texte = contexte(issue)
    assert texte == temoin  # les memes sorties : rien n'est perdu
    exiger_sans_texte_libre(texte, valides)
    assert texte not in CONSTANTES.values()
    temoin_ligne, ligne = lignes_journal(lieux)
    assert ligne["motif"] == ABSENT == temoin_ligne["motif"]
    assert ligne["empreinte_entree"] == temoin_ligne["empreinte_entree"] != ABSENT
    assert ligne["mode"] == "h:" + empreinte(mode)  # journalise sous forme hachee


@pytest.mark.parametrize("cas", MODES_ETRANGERS)
def test_sl5b1_k1_un_appelant_inconnu_a_mode_etranger_reste_appelant_inconnu(
    lieux, espion, cas
):
    poser_valides(lieux["sorties"], 1)
    issue = session(
        lieux, donnees(agent_type="lecteur", permission_mode=MODES_ETRANGERS[cas])
    )
    assert contexte(issue) is None
    assert espion.appels == []
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] == "appelant_inconnu"


# --- hors profil sophia : rien ---------------------------------------------------------


APPELANTS_AUTRES = {
    "lecteur": {"agent_type": "lecteur"},
    "comptable": {"agent_type": "comptable"},
    "absent": {"agent_type": _SANS},
    "nul": {"agent_type": None},
    "entier": {"agent_type": 1},
    "liste": {"agent_type": ["sophia"]},
    "majuscule": {"agent_type": "Sophia"},
    "blanc_final": {"agent_type": "sophia "},
    "blanc_initial": {"agent_type": " sophia"},
    "temoin": {"agent_type": TEMOIN},
    "agent_id": {"agent_id": "a1b2c3"},
    "agent_id_vide": {"agent_id": ""},
    "agent_id_nul": {"agent_id": None},
    "agent_id_temoin": {"agent_id": TEMOIN},
}


@pytest.mark.parametrize("cas", APPELANTS_AUTRES)
def test_sl5b1_hors_fil_principal_de_sophia_rien_et_appelant_inconnu(
    lieux, espion, cas
):
    poser_valides(lieux["sorties"], 2)
    issue = session(lieux, donnees(**APPELANTS_AUTRES[cas]))
    assert contexte(issue) is None
    assert espion.appels == []  # les sorties ne sont meme pas lues
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "debut_session"
    assert ligne["motif"] == "appelant_inconnu"
    assert ligne["empreinte_entree"] == ABSENT
    assert TEMOIN.encode() not in octets_journal(lieux)


ENTREES_INVALIDES = {
    "vide": b"",
    "tronquee": b'{"hook_event_name": "SessionStart"',
    "liste": b"[]",
    "chaine": b'"SessionStart"',
    "non_utf8": b'{"a":"\xff"}',
    "autre_evenement": brut(donnees(hook_event_name="PreToolUse")),
    "sans_evenement": brut(donnees(hook_event_name=_SANS)),
    "evenement_casse": brut(donnees(hook_event_name="sessionstart")),
    "cle_de_controle": brut({**donnees(), "a\x07": TEMOIN}),
    "cle_dupliquee": b'{"hook_event_name":"SessionStart","agent_type":"lecteur",'
    b'"agent_type":"sophia"}',
    "trop_longue": brut(donnees(cwd="/" + "a" * cc.TAILLE_MAX_ENTREE)),
}


@pytest.mark.parametrize("cas", ENTREES_INVALIDES)
def test_sl5b1_entree_invalide_rien_et_entree_invalide_au_journal(lieux, espion, cas):
    poser_valides(lieux["sorties"], 1)
    assert contexte(session(lieux, ENTREES_INVALIDES[cas])) is None
    assert espion.appels == []
    (ligne,) = lignes_journal(lieux)
    assert (ligne["evenement"], ligne["motif"]) == ("debut_session", "entree_invalide")
    assert ligne["empreinte_entree"] == ABSENT
    assert TEMOIN.encode() not in octets_journal(lieux)


@pytest.mark.parametrize(
    "kw",
    [
        {"principal": "lecteur"},
        {"principal": "lecteur", "document": "a" * 64 + ".pdf"},
        {"sorties": None},
        {"sorties": Path("relatif/sorties")},
    ],
    ids=["lecteur", "lecteur_document", "sans_sorties", "relatif"],
)
def test_sl5b1_traiter_hors_forme_de_sophia_n_injecte_rien(lieux, espion, kw):
    poser_valides(lieux["sorties"], 1)
    assert contexte(session(lieux, **kw)) is None
    assert espion.appels == []


# --- argv (C2) : une seule forme, sinon rien et aucune ligne ---------------------------

AMORCE = """
import errno
import importlib
import sys
import time

from sophia import crochet_claude_code as cc
from sophia.journal import FS_APPEND_FL

module, point, sortie, attributs = sys.argv[1:5]


def panne(*_, **__):
    if sortie == "zero":
        raise SystemExit(0)
    if sortie == "texte":
        raise SystemExit("TEMOIN_s5b1Qz")
    if sortie == "un":
        raise SystemExit(1)
    if sortie == "interruption":
        raise KeyboardInterrupt("TEMOIN_s5b1Qz")
    if sortie == "exception":
        raise RuntimeError("TEMOIN_s5b1Qz")
    if sortie == "oserror":
        raise OSError(errno.EIO, "TEMOIN_s5b1Qz")
    if sortie == "lent":
        time.sleep(60)
    raise AssertionError(sortie)


if point != "-":
    setattr(importlib.import_module(module), point, panne)
lire = (lambda d: FS_APPEND_FL) if attributs == "append" else (lambda d: 0)
sys.exit(cc.main(sys.argv[5:], lire_attributs=lire))
"""


def _amorce(tmp_path):
    dossier = tmp_path / "amorce_s5b1"
    dossier.mkdir(exist_ok=True)
    chemin = dossier / "amorce.py"
    if not chemin.exists():
        chemin.write_text(AMORCE)
    return chemin


def _environnement(tmp_path):
    return {"PATH": "/nonexistent", "HOME": str(tmp_path / "home"), "LANG": "C.UTF-8"}


def argv_session(lieux, **kw):
    """L'argv C2 : SessionStart --execution --journal --principal sophia --sorties."""
    return [
        DEBUT,
        "--execution",
        str(lieux["execution"]),
        "--journal",
        str(lieux["journal"]),
        "--principal",
        kw.get("principal", "sophia"),
        "--sorties",
        str(kw.get("sorties", lieux["sorties"])),
    ]


def lancer(
    lieux,
    tmp_path,
    argv,
    entree,
    *,
    point=("-", "-"),
    sortie="-",
    attributs="append",
    **options,
):
    commande = [
        sys.executable,
        "-I",
        str(_amorce(tmp_path)),
        point[0],
        point[1],
        sortie,
        attributs,
        *argv,
    ]
    return subprocess.run(
        commande,
        input=entree,
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=lieux["execution"],
        env=_environnement(tmp_path),
        check=False,
        **options,
    )


def _contexte_processus(fini):
    assert fini.returncode == 0
    assert fini.stderr == b""
    return _contexte(fini.stdout.decode("ascii"))


def test_sl5b1_l_argv_du_contrat_est_admis_par_l_amorce(lieux, tmp_path):
    # Temoin des bancs d'argv ci-dessous : la forme exacte injecte.
    valides = poser_valides(lieux["sorties"], 1)
    fini = lancer(lieux, tmp_path, argv_session(lieux), brut(donnees()))
    texte = _contexte_processus(fini)
    exiger_sans_texte_libre(texte, valides)
    assert texte.startswith(cc.EN_TETE)
    assert len(lignes_journal(lieux)) == 1


def _argv_malformes(lieux):
    base = argv_session(lieux)
    s = str(lieux["sorties"])
    doc = "a" * 64 + ".pdf"
    return {
        "lecteur": argv_session(lieux, principal="lecteur"),
        "comptable": argv_session(lieux, principal="comptable"),
        "sans_sorties": base[:7],
        "relatif": argv_session(lieux, sorties="sorties"),
        "point": argv_session(lieux, sorties="./sorties"),
        "vide": argv_session(lieux, sorties=""),
        "repete": [*base, "--sorties", s],
        "mal_place": [*base[:5], "--sorties", s, "--principal", "sophia"],
        "avant_execution": [DEBUT, "--sorties", s, *base[1:7]],
        "option_voisine": [*base[:7], "--sortie", s],
        "document_sophia": [*base[:7], "--document", doc],
        "document_lecteur": [
            *argv_session(lieux, principal="lecteur")[:7],
            "--document",
            doc,
        ],
        "document_et_sorties": [*base, "--document", doc],
        "cinq": base[:5],
        "evenement_casse": ["sessionstart", *base[1:]],
    }


def test_sl5b1_argv_hors_forme_rien_sur_stdout_et_aucune_ligne(lieux, tmp_path):
    poser_valides(lieux["sorties"], 1)
    entree = brut(donnees(agent_type="sophia"))
    for cas, argv in _argv_malformes(lieux).items():
        fini = lancer(lieux, tmp_path, argv, entree)
        if cas == "evenement_casse":
            # Evenement inconnu : refus du crochet (hors SessionStart), sans injection.
            assert fini.stdout == b"", cas
        else:
            assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b""), cas
        assert octets_journal(lieux) == b"", cas


AUTRES = [
    "PreToolUse",
    "PermissionRequest",
    "PostToolUse",
    "PostToolUseFailure",
    "ConfigChange",
    # V0-2c2 : StopFailure ne bloque rien ; `--sorties` le rend malforme.
    "StopFailure",
]


@pytest.mark.parametrize("evenement", AUTRES)
def test_sl5b1_sorties_sur_un_autre_evenement_refuse_comme_un_argv_malforme(
    lieux, tmp_path, evenement
):
    poser_valides(lieux["sorties"], 1)
    entree = brut(
        donnees(
            hook_event_name=evenement,
            tool_name="Read",
            tool_input={"file_path": "/x"},
            tool_use_id="toolu_1",
        )
    )
    for principal in ("sophia", "lecteur"):
        argv = [evenement, *argv_session(lieux, principal=principal)[1:]]
        fini = lancer(lieux, tmp_path, argv, entree)
        assert b"Traceback" not in fini.stderr
        assert octets_journal(lieux) == b"", principal
        if evenement == "PermissionRequest":
            assert (fini.returncode, fini.stdout.decode()) == (0, cc.REFUS_PERMISSION)
            assert fini.stderr == b""
        elif evenement in ("PostToolUse", "PostToolUseFailure", "StopFailure"):
            assert (fini.returncode, fini.stdout) == (0, b"")
        else:
            # --sorties sur PreToolUse (et ConfigChange) : code 2, le refus.
            assert (fini.returncode, fini.stdout) == (2, b"")
            assert fini.stderr.decode().startswith("sophia: refus")


# --- jamais de texte libre --------------------------------------------------------------


def _semer(rep, dehors):
    """Seme `rep` d'entrees a refuser ; chacune porte une marque unique, rendue."""
    marques = []

    def marque(k):
        m = f"{0xBAD0_0000 + k:032x}"
        marques.append(m)
        return m

    # Libelles en clair (hors grammaire du schema).
    poser(rep, nom(100), canon(autre(ref_texte=f"LOYER {TEMOIN}")))
    marques.append(f"LOYER {TEMOIN}")
    poser(rep, nom(101), canon(autre(categorie=TEMOIN)))
    poser(rep, nom(102), canon(autre(anomalies=[TEMOIN])))
    poser(rep, nom(103), canon(autre(langue=TEMOIN)))
    # Non canoniques : contenu valide, forme differente.
    objet = autre(ref_texte=marque(4))
    poser(rep, nom(104), json.dumps(objet, sort_keys=True, indent=1).encode())
    objet = autre(ref_texte=marque(5))
    poser(rep, nom(105), json.dumps(dict(reversed(objet.items()))).encode())
    poser(rep, nom(106), canon(autre(ref_texte=marque(6))) + b"\n")
    poser(rep, nom(107), b" " + canon(autre(ref_texte=marque(7))))
    # Cle en plus, valeur hors type, non ASCII.
    poser(rep, nom(108), canon(autre(ref_texte=marque(8), note=TEMOIN)))
    poser(rep, nom(109), canon(autre(ref_texte=marque(9), langue="fré")))
    poser(
        rep,
        nom(110),
        json.dumps(
            autre(ref_texte=marque(10), categorie="été"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode(),
    )
    # Emetteur non nul : ecarte sous emetteurs=frozenset().
    poser(rep, nom(111), canon(autre(ref_texte=marque(11), emetteur_id="banque_1")))
    # Liens : symbolique vers une sortie valide hors du repertoire, dur.
    cible = poser(dehors, nom(112), canon(autre(ref_texte=marque(12))))
    os.symlink(cible, rep / nom(112))
    dure = poser(dehors, nom(113), canon(autre(ref_texte=marque(13))))
    os.link(dure, rep / nom(113))
    # FIFO et repertoire sous un nom valide.
    os.mkfifo(rep / nom(114), 0o600)
    (rep / nom(115)).mkdir(mode=0o700)
    (rep / nom(115) / nom(0)).write_bytes(canon(autre(ref_texte=marque(15))))
    # Mode et taille.
    poser(rep, nom(116), canon(autre(ref_texte=marque(16))), mode=0o644)
    poser(rep, nom(117), canon(autre(ref_texte=marque(17), anomalies=["x" * 2000])))
    # Hors grammaire de nom, contenu valide.
    for k, n in enumerate(
        [
            f"{TEMOIN}.json",
            nom(118).upper(),
            nom(119)[:-5],
            "." + nom(120),
            nom(121) + ".tmp",
            "a" * 63 + ".json",
        ]
    ):
        poser(rep, n, canon(autre(ref_texte=marque(30 + k))))
    # Pas du JSON.
    poser(rep, nom(122), f"{TEMOIN} texte libre\n".encode())
    poser(rep, nom(123), b"")
    return marques


def test_sl5b1_un_repertoire_seme_ne_laisse_passer_aucun_de_ses_octets(lieux, tmp_path):
    dehors = tmp_path / "dehors"
    dehors.mkdir(mode=0o700)
    valides = poser_valides(lieux["sorties"], 3)
    marques = _semer(lieux["sorties"], dehors)
    with echeance():
        issue = session(lieux)
    texte = contexte(issue)
    assert texte is not None and texte not in CONSTANTES.values()
    exiger_sans_texte_libre(texte, valides)
    corps = texte[len(cc.EN_TETE) :].splitlines(keepends=True)
    assert set(corps[:-1]) == valides
    assert json.loads(corps[-1])["ecartees"] >= 1
    for m in marques:
        assert m not in issue.stdout, m
    assert TEMOIN not in issue.stdout
    assert TEMOIN.encode() not in octets_journal(lieux)


@pytest.mark.parametrize("n", [0, 1, 7])
def test_sl5b1_propriete_chaque_ligne_est_une_sortie_acceptee_ou_les_comptes(
    lieux, tmp_path, n
):
    valides = poser_valides(lieux["sorties"], n)
    dehors = tmp_path / "dehors"
    dehors.mkdir(mode=0o700)
    _semer(lieux["sorties"], dehors)
    with echeance():
        texte = contexte(session(lieux))
    exiger_sans_texte_libre(texte, valides)


def test_sl5b1_une_sortie_a_emetteur_non_nul_est_ecartee(lieux):
    valides = poser_valides(lieux["sorties"], 1)
    poser(
        lieux["sorties"],
        nom(50),
        canon(autre(ref_texte="e" * 32, emetteur_id="banque_1")),
    )
    texte = contexte(session(lieux))
    exiger_sans_texte_libre(texte, valides)
    assert "e" * 32 not in texte and "banque_1" not in texte
    assert texte.endswith('{"ecartees":1,"omises":0}\n')


# --- budget (C4, Q4, Q-C) ----------------------------------------------------------------


def test_sl5b1_budget_tenu_en_tete_compris_avec_beaucoup_de_sorties(lieux):
    valides = poser_valides(lieux["sorties"], 80)
    texte = contexte(session(lieux))
    assert len(texte) <= select.PIPE_BUF - len(cc.injection(""))
    exiger_sans_texte_libre(texte, valides)
    comptes = json.loads(texte.splitlines()[-1])
    assert comptes["omises"] > 0


def test_sl5b1_un_rendu_dont_l_objet_fait_exactement_pipe_buf_est_injecte_en_un_rendu(
    lieux, monkeypatch
):
    # Frontiere KA1/KA2 : l'objet ENCODE (le `\n` final du rendu vaut deux octets) fait
    # exactement PIPE_BUF ; il est injecte tel quel, au premier rendu.
    espion = Espion(lambda sorties, *, budget, **_: "x" * (budget - 2) + "\n")
    monkeypatch.setattr(mod_sorties, "rendre_sorties", espion)
    issue = session(lieux)
    assert len(issue.stdout.encode()) == select.PIPE_BUF
    texte = contexte(issue)
    assert texte.startswith(cc.EN_TETE) and texte.endswith("x\n")
    assert [kw["budget"] for _, kw in espion.appels] == [PLACE]


def test_sl5b1_un_octet_de_plus_que_pipe_buf_n_est_jamais_ecrit_tel_quel(
    lieux, monkeypatch
):
    # Un octet au-dela : l'objet du premier rendu ne part pas ; un second rendu, plus
    # petit, le remplace, et l'objet tient.
    espion = Espion(lambda sorties, *, budget, **_: "x" * (budget - 1) + "\n")
    monkeypatch.setattr(mod_sorties, "rendre_sorties", espion)
    issue = session(lieux)
    assert len(issue.stdout.encode()) <= select.PIPE_BUF
    texte = contexte(issue)
    assert texte.startswith(cc.EN_TETE)
    assert "x" * (PLACE - 1) not in texte
    assert len(espion.appels) == 2
    assert espion.appels[0][1]["budget"] == PLACE
    assert espion.appels[1][1]["budget"] < PLACE


@pytest.mark.parametrize("de_trop", [1, 50, 10**5])
def test_sl5b1_un_rendu_qui_deborde_n_est_jamais_injecte(lieux, monkeypatch, de_trop):
    # Un rendu hors contrat ne passe pas : jamais plus de PIPE_BUF octets sur stdout.
    def deborde(sorties, *, budget, **_):
        return "y" * (budget - 1 + de_trop) + "\n"

    monkeypatch.setattr(mod_sorties, "rendre_sorties", deborde)
    texte = contexte(session(lieux))
    assert texte in (None, CONSTANTES["erreur_interne"])
    assert "yyyy" not in (texte or "")


# --- referentiels (SF4) -----------------------------------------------------------------


def test_sl5b1_referentiels_constantes_identiques_a_la_publication():
    assert cc.COMPTES_SESSION is magasin.AUCUN_COMPTE
    assert type(cc.EMETTEURS_SESSION) is frozenset
    assert cc.EMETTEURS_SESSION == frozenset()


def test_sl5b1_espion_les_arguments_passes_a_rendre_sorties(lieux, espion):
    poser_valides(lieux["sorties"], 1)
    contexte(session(lieux))
    ((sorties, kw),) = espion.appels
    assert sorties == lieux["sorties"]
    assert set(kw) == {"emetteurs", "comptes", "budget"}
    assert kw["emetteurs"] == frozenset() and len(kw["emetteurs"]) == 0
    assert kw["comptes"] is magasin.AUCUN_COMPTE
    # Le premier rendu prend toute la place que laisse l'objet de l'en-tete seul.
    assert kw["budget"] == select.PIPE_BUF - len(cc.injection(cc.EN_TETE))
    assert kw["budget"] == PLACE < mod_sorties.BUDGET_SORTIES


# --- Q-A et C5 : une ligne par cas, la constante du motif --------------------------------


def _ligne_seule(lieux):
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "debut_session"
    assert (ligne["verdict"], ligne["classe"]) == ("constate", "sans_objet")
    assert ligne["empreinte_entree"] == ABSENT  # Q-A : ABSENT pour un motif non nul
    assert ligne["principal"] == "sophia"
    return ligne


def test_sl5b1_les_constantes_d_echec_sont_exactement_celles_du_contrat():
    assert set(cc.ECHECS_SESSION.values()) == set(CONSTANTES.values())
    assert len(cc.ECHECS_SESSION) == len(CONSTANTES)
    for texte in CONSTANTES.values():
        assert json.loads(texte)["sorties"] == "indisponibles"


ERREURS_RENDU = {
    "sorties": (SortieIllisible(CodeIllisible.SORTIES), "sorties_refusees"),
    "oserror_eio": (OSError(errno.EIO, TEMOIN), "sorties_refusees"),
    "permission": (PermissionError(errno.EACCES, TEMOIN), "sorties_refusees"),
    "absent": (FileNotFoundError(errno.ENOENT, TEMOIN), "sorties_refusees"),
    "emfile": (OSError(errno.EMFILE, TEMOIN), "sorties_refusees"),
    "trop_entrees": (SortieIllisible(CodeIllisible.TROP_ENTREES), "trop_entrees"),
    "illisible_lien": (SortieIllisible(CodeIllisible.LIEN), "erreur_interne"),
    "illisible_schema": (SortieIllisible(CodeIllisible.SCHEMA), "erreur_interne"),
    "runtime": (RuntimeError(TEMOIN), "erreur_interne"),
    "valeur": (ValueError(TEMOIN), "erreur_interne"),
    "type": (TypeError(TEMOIN), "erreur_interne"),
    "rejet": (SortieRejetee(CodeRejet.ENTREE, "emetteurs"), "erreur_interne"),
    "recursion": (RecursionError(TEMOIN), "erreur_interne"),
    "memoire": (MemoryError(TEMOIN), "erreur_interne"),
}


@pytest.mark.parametrize("cas", ERREURS_RENDU)
def test_sl5b1_rendu_en_echec_injecte_la_constante_et_journalise_le_motif(
    lieux, monkeypatch, cas
):
    erreur, code = ERREURS_RENDU[cas]
    monkeypatch.setattr(mod_sorties, "rendre_sorties", lever(erreur))
    issue = session(lieux)
    assert contexte(issue) == CONSTANTES[code]
    assert TEMOIN not in issue.stdout
    ligne = _ligne_seule(lieux)
    assert ligne["motif"] == code
    assert TEMOIN.encode() not in octets_journal(lieux)


def _sorties_casse(lieux, tmp_path, maniere):
    rep = lieux["sorties"]
    if maniere == "absent":
        rep.rmdir()
    elif maniere == "0755":
        rep.chmod(0o755)
    elif maniere == "0750":
        rep.chmod(0o750)
    elif maniere == "fichier":
        rep.rmdir()
        rep.write_bytes(b"")
        rep.chmod(0o600)
    elif maniere == "lien":
        vrai = tmp_path / "vraies_sorties"
        vrai.mkdir(mode=0o700)
        poser_valides(vrai, 1)
        rep.rmdir()
        os.symlink(vrai, rep)
    elif maniere == "fifo":
        rep.rmdir()
        os.mkfifo(rep, 0o600)
    return rep


@pytest.mark.parametrize(
    "maniere", ["absent", "0755", "0750", "fichier", "lien", "fifo"]
)
def test_sl5b1_repertoire_des_sorties_refuse_donne_sorties_refusees(
    lieux, tmp_path, maniere
):
    _sorties_casse(lieux, tmp_path, maniere)
    with echeance():
        issue = session(lieux)
    assert contexte(issue) == CONSTANTES["sorties_refusees"]
    assert _ligne_seule(lieux)["motif"] == "sorties_refusees"


def test_sl5b1_trop_d_entrees_reel_donne_trop_entrees(lieux, monkeypatch):
    # MAX_ENTREES abaisse : le meme chemin que 10 001 entrees, sans les creer.
    monkeypatch.setattr(mod_sorties, "MAX_ENTREES", 3)
    poser_valides(lieux["sorties"], 4)
    assert contexte(session(lieux)) == CONSTANTES["trop_entrees"]
    assert _ligne_seule(lieux)["motif"] == "trop_entrees"


def test_sl5b1_trop_d_entrees_temoin_a_la_borne_exacte_injecte(lieux, monkeypatch):
    monkeypatch.setattr(mod_sorties, "MAX_ENTREES", 3)
    valides = poser_valides(lieux["sorties"], 3)
    exiger_sans_texte_libre(contexte(session(lieux)), valides)


def test_sl5b1_erreur_interne_journalisee_avec_la_session_et_aucun_autre_champ_borne(
    lieux, monkeypatch
):
    # S4 : la session, seule, pour que la ligne dise quelle conversation a commence.
    monkeypatch.setattr(mod_sorties, "rendre_sorties", lever(RuntimeError(TEMOIN)))
    session(lieux)
    ligne = _ligne_seule(lieux)
    assert ligne["motif"] == "erreur_interne"
    assert ligne["session"] == SESSION_ID
    for champ in ("appelant", "outil", "mode", "empreinte_entree", "tool_use_id"):
        assert ligne[champ] == ABSENT, champ


def test_sl5b1_un_module_sorties_qui_ne_s_importe_pas_donne_erreur_interne(
    lieux, monkeypatch
):
    # Import paresseux (C3) : la panne du module reste une erreur de ce debut.
    monkeypatch.setitem(sys.modules, "sophia.sorties", None)
    monkeypatch.delattr("sophia.sorties", raising=False)
    issue = session(lieux)
    assert contexte(issue) == CONSTANTES["erreur_interne"]
    assert _ligne_seule(lieux)["motif"] == "erreur_interne"


# --- journal indisponible -----------------------------------------------------------------


def _journal_casse(lieux, maniere):
    f = lieux["journal"] / FICHIER
    if maniere == "absent":
        f.unlink()
    elif maniere == "0644":
        f.chmod(0o644)
    elif maniere == "repertoire_absent":
        f.unlink()
        lieux["journal"].rmdir()
    elif maniere == "altere":
        f.write_bytes(b'{"v":2}\n')


@pytest.mark.parametrize(
    "maniere", ["sans_append", "absent", "0644", "repertoire_absent", "altere"]
)
def test_sl5b1_journal_indisponible_constante_sans_ligne(lieux, maniere):
    valides = poser_valides(lieux["sorties"], 2)
    _journal_casse(lieux, maniere)
    avant = octets_journal(lieux)
    attributs = sans_append if maniere == "sans_append" else avec_append
    issue = session(lieux, lire_attributs=attributs)
    texte = contexte(issue)
    assert texte == CONSTANTES["journal_indisponible"]
    for ligne in valides:
        assert ligne.strip() not in issue.stdout
    assert octets_journal(lieux) == avant  # aucune ligne, rien de cree
    if maniere in ("absent", "repertoire_absent"):
        assert not (lieux["journal"] / FICHIER).exists()


@pytest.mark.parametrize("cas", ["sorties", "trop_entrees", "runtime"])
def test_sl5b1_journal_indisponible_et_rendu_en_echec_n_injecte_qu_une_constante(
    lieux, monkeypatch, cas
):
    # D-b (orchestrateur, 2026-11-14) : le rendu a echoue, et le journal ne prend pas
    # la ligne du motif : c'est la constante du motif de rendu qui sort, pas
    # `journal_indisponible` (le journal n'a pas refuse une ligne de succes).
    erreur, code = ERREURS_RENDU[cas]
    monkeypatch.setattr(mod_sorties, "rendre_sorties", lever(erreur))
    texte = contexte(session(lieux, lire_attributs=sans_append))
    assert texte == CONSTANTES[code]
    assert texte != CONSTANTES["journal_indisponible"]
    assert octets_journal(lieux) == b""


def _ecrire_qui_echoue_sur(monkeypatch, motif, erreur):
    """`ecrire` du crochet, sauf sur la ligne de `motif` : elle leve `erreur`.
    Rend la liste des motifs des lignes que le crochet a tente d'ecrire."""
    reel = cc.ecrire
    tentees = []

    def ecrire(journal, entree, **kw):
        tentees.append(entree.motif)
        if entree.motif is motif:
            raise erreur
        return reel(journal, entree, **kw)

    monkeypatch.setattr(cc, "ecrire", ecrire)
    return tentees


def test_sl5b1_f4a_la_ligne_du_motif_d_echec_est_ecrite_et_se_relit(lieux, monkeypatch):
    # Le rendu echoue : la ligne du motif existe dans le fichier, une seule, chainee.
    monkeypatch.setattr(
        mod_sorties,
        "rendre_sorties",
        lever(SortieIllisible(CodeIllisible.SORTIES)),
    )
    issue = session(lieux)
    assert contexte(issue) == CONSTANTES["sorties_refusees"]
    brut_ligne = octets_journal(lieux)
    assert brut_ligne.endswith(b"\n") and brut_ligne.count(b"\n") == 1
    ligne = json.loads(brut_ligne)
    assert (ligne["evenement"], ligne["motif"]) == ("debut_session", "sorties_refusees")
    assert ligne["empreinte_entree"] == ABSENT
    assert ligne == _ligne_seule(lieux)


def test_sl5b1_f4a_une_ligne_de_motif_avalee_ne_laisse_aucune_trace_mais_la_constante(
    lieux, monkeypatch
):
    # Contraste : meme echec de rendu, mais le journal refuse la ligne du motif.
    # La constante sort quand meme ; le fichier reste vide (la ligne n'a pas ete
    # ecrite : le banc precedent ne se contente donc pas de lire la constante).
    monkeypatch.setattr(
        mod_sorties,
        "rendre_sorties",
        lever(SortieIllisible(CodeIllisible.SORTIES)),
    )
    tentees = _ecrire_qui_echoue_sur(
        monkeypatch, cc.MotifInterne.SORTIES_REFUSEES, cc.JournalIndisponible("x")
    )
    assert contexte(session(lieux)) == CONSTANTES["sorties_refusees"]
    assert tentees == [cc.MotifInterne.SORTIES_REFUSEES]  # tentee, une fois
    assert octets_journal(lieux) == b""


@pytest.mark.parametrize("erreur", [TypeError(TEMOIN), RuntimeError(TEMOIN)])
def test_sl5b1_k3_une_exception_a_l_ecriture_de_la_ligne_de_succes_donne_erreur_interne(
    lieux, monkeypatch, erreur
):
    # Une exception qui n'est pas `JournalIndisponible` en ecrivant la ligne du texte
    # injecte : echec ferme, la constante `erreur_interne`, code 0, jamais le texte.
    valides = poser_valides(lieux["sorties"], 2)
    tentees = _ecrire_qui_echoue_sur(monkeypatch, None, erreur)
    issue = session(lieux)
    assert contexte(issue) == CONSTANTES["erreur_interne"]
    assert TEMOIN not in issue.stdout
    for ligne in valides:
        assert ligne.strip() not in issue.stdout
    assert tentees == [None, cc.MotifInterne.ERREUR_INTERNE]
    ligne = _ligne_seule(lieux)
    assert ligne["motif"] == "erreur_interne"
    assert TEMOIN.encode() not in octets_journal(lieux)


@pytest.mark.parametrize("erreur", [TypeError(TEMOIN), RuntimeError(TEMOIN)])
def test_sl5b1_k3_une_exception_a_l_ecriture_de_la_ligne_de_motif_ne_sort_que_la_constante(
    lieux, monkeypatch, erreur
):
    # Rendu en echec, puis une exception etrangere en ecrivant la ligne du motif :
    # code 0, stderr vide, une constante fermee seule, rien de ce qui a ete recu.
    # Observe : la constante du motif de rendu (l'ecriture de cette ligne est « au
    # mieux » ; docstring de `_debut_session`).
    monkeypatch.setattr(
        mod_sorties,
        "rendre_sorties",
        lever(SortieIllisible(CodeIllisible.SORTIES)),
    )
    _ecrire_qui_echoue_sur(monkeypatch, cc.MotifInterne.SORTIES_REFUSEES, erreur)
    issue = session(lieux)
    assert contexte(issue) == CONSTANTES["sorties_refusees"]
    assert TEMOIN not in issue.stdout
    assert TEMOIN.encode() not in octets_journal(lieux)


@pytest.mark.parametrize("texte", ["\u00e9" * 5, TEMOIN + "\u00e9", "\U0001f600"])
def test_sl5b1_ma_un_rendu_non_ascii_sous_le_budget_donne_erreur_interne(
    lieux, monkeypatch, texte
):
    # La borne de C4 ne depend pas du seul contrat de `rendre_sorties` : un texte sous
    # le budget mais non ASCII n'est jamais injecte, sous aucune forme.
    assert len(texte) < PLACE and not texte.isascii()
    espion = Espion(lambda sorties, **kw: texte)
    monkeypatch.setattr(mod_sorties, "rendre_sorties", espion)
    issue = session(lieux)
    assert contexte(issue) == CONSTANTES["erreur_interne"]
    assert len(espion.appels) == 1
    assert texte.encode() not in issue.stdout.encode()
    assert TEMOIN not in issue.stdout
    assert "\\u" not in issue.stdout and "\\U" not in issue.stdout
    assert _ligne_seule(lieux)["motif"] == "erreur_interne"
    assert texte.encode() not in octets_journal(lieux)


@pytest.mark.parametrize("cas", ["appelant", "entree"])
def test_sl5b1_journal_indisponible_avant_reconnaissance_rien(lieux, cas):
    # Q-A : jamais de constante sur ENTREE_INVALIDE / APPELANT_INCONNU.
    entree = donnees(agent_type="lecteur") if cas == "appelant" else b"{"
    assert contexte(session(lieux, entree, lire_attributs=sans_append)) is None


# --- echeance -----------------------------------------------------------------------------


def _main_en_processus(monkeypatch, capfd, argv, entree):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(entree)))
    debut = time.monotonic()
    code = cc.main(argv, lire_attributs=avec_append)
    duree = time.monotonic() - debut
    capture = capfd.readouterr()
    return code, capture.out, capture.err, duree


def test_sl5b1_rendu_au_dela_de_l_echeance_rien_code_0_et_borne(
    lieux, monkeypatch, capfd
):
    monkeypatch.setattr(cc, "ECHEANCE_S", 0.3)
    monkeypatch.setattr(mod_sorties, "rendre_sorties", lambda *a, **k: time.sleep(30))
    poser_valides(lieux["sorties"], 1)
    code, out, err, duree = _main_en_processus(
        monkeypatch, capfd, argv_session(lieux), brut(donnees())
    )
    assert (code, out, err) == (0, "", "")
    assert duree < 10  # 0,3 s d'echeance ; borne large, le sommeil en durait 30
    assert octets_journal(lieux) == b""  # echeance : aucune ligne, aucune constante


def test_sl5b1_temoin_rendu_sous_l_echeance_injecte(lieux, monkeypatch, capfd):
    monkeypatch.setattr(cc, "ECHEANCE_S", 5.0)
    valides = poser_valides(lieux["sorties"], 1)
    code, out, err, _ = _main_en_processus(
        monkeypatch, capfd, argv_session(lieux), brut(donnees())
    )
    assert (code, err) == (0, "")
    exiger_sans_texte_libre(_contexte(out), valides)


def test_sl5b1_echeance_reelle_rendu_lent_sort_vide_en_moins_de_2_s_plus_marge(
    lieux, tmp_path
):
    assert cc.ECHEANCE_S == 2.0
    poser_valides(lieux["sorties"], 1)
    debut = time.monotonic()
    fini = lancer(
        lieux,
        tmp_path,
        argv_session(lieux),
        brut(donnees()),
        point=("sophia.sorties", "rendre_sorties"),
        sortie="lent",
    )
    duree = time.monotonic() - debut
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b"")
    assert duree < cc.ECHEANCE_S + 6  # demarrage de l'interpreteur compris, large
    assert octets_journal(lieux) == b""


# --- toute issue : stderr vide, code 0 -----------------------------------------------------

POINTS = [
    ("sophia.crochet_claude_code", "decoder_strict"),
    ("sophia.crochet_claude_code", "_appelant"),
    ("sophia.crochet_claude_code", "ecrire"),
    ("sophia.crochet_claude_code", "empreinte"),
    ("sophia.crochet_claude_code", "injection"),
    ("sophia.crochet_claude_code", "_entree_session"),
    ("sophia.crochet_claude_code", "_rendre"),
    ("sophia.crochet_claude_code", "_journaliser"),
    ("sophia.sorties", "rendre_sorties"),
]
SORTIES_PANNE = ["zero", "texte", "un", "interruption", "exception", "oserror"]
INJECTIONS_ADMISES = {
    (
        json.dumps(
            {"hookSpecificOutput": {"hookEventName": DEBUT, "additionalContext": c}},
            ensure_ascii=True,
        )
        + "\n"
    ).encode()
    for c in CONSTANTES.values()
}


@pytest.mark.parametrize("sortie", SORTIES_PANNE)
@pytest.mark.parametrize("point", POINTS, ids=lambda p: p[1])
def test_sl5b1_une_panne_partout_rend_0_stderr_vide_et_jamais_de_texte_recu(
    lieux, tmp_path, point, sortie
):
    poser_valides(lieux["sorties"], 2)
    fini = lancer(
        lieux,
        tmp_path,
        argv_session(lieux),
        brut(donnees()),
        point=point,
        sortie=sortie,
    )
    assert (fini.returncode, fini.stderr) == (0, b""), fini.stderr[-300:]
    assert TEMOIN.encode() not in fini.stdout
    if sortie in ("zero", "texte", "un", "interruption"):
        # SystemExit et KeyboardInterrupt : rien d'injecte.
        assert fini.stdout == b""
    else:
        assert fini.stdout == b"" or fini.stdout in INJECTIONS_ADMISES
    if point == ("sophia.sorties", "rendre_sorties") and sortie == "exception":
        assert fini.stdout.decode() == cc.injection(CONSTANTES["erreur_interne"])
    if point == ("sophia.sorties", "rendre_sorties") and sortie == "oserror":
        assert fini.stdout.decode() == cc.injection(CONSTANTES["sorties_refusees"])


def _lancer_ferme(lieux, tmp_path, fermes, entree):
    sortie, erreur = tmp_path / "so", tmp_path / "se"
    with sortie.open("wb") as so, erreur.open("wb") as se:

        def preparer():
            for d in fermes:
                os.close(d)

        fini = subprocess.run(
            [
                sys.executable,
                "-I",
                str(_amorce(tmp_path)),
                "-",
                "-",
                "-",
                "append",
                *argv_session(lieux),
            ],
            input=entree,
            stdout=so,
            stderr=se,
            cwd=lieux["execution"],
            env=_environnement(tmp_path),
            timeout=DELAI_PROCESSUS,
            preexec_fn=preparer,
            check=False,
        )
    return fini.returncode, erreur.read_bytes()


@pytest.mark.parametrize("fermes", [(1,), (2,), (1, 2)])
def test_sl5b1_descripteur_de_sortie_ferme_rend_0(lieux, tmp_path, fermes):
    poser_valides(lieux["sorties"], 1)
    code, erreur = _lancer_ferme(lieux, tmp_path, fermes, brut(donnees()))
    assert code == 0
    assert erreur == b""


# --- source : ni examinee ni journalisee ---------------------------------------------------

SOURCES = [
    "startup",
    "resume",
    "clear",
    "compact",
    "fork",
    "inconnue",
    TEMOIN,
    _SANS,
    None,
    7,
    ["startup"],
]


def test_horloge_session_start_porte_la_valeur_de_horodater(lieux):
    poser_valides(lieux["sorties"], 2)
    session(lieux, horodater=lambda: "2001-02-03T04:05:06Z")
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "debut_session"
    assert ligne["t"] == "2001-02-03T04:05:06Z"


def test_horloge_session_start_une_valeur_par_ligne_dans_l_ordre(lieux):
    poser_valides(lieux["sorties"], 2)
    valeurs = iter([f"2001-02-03T04:05:0{n}Z" for n in range(5)])
    for _ in range(3):
        session(lieux, horodater=lambda: next(valeurs))
    assert [x["t"] for x in lignes_journal(lieux)] == [
        "2001-02-03T04:05:00Z",
        "2001-02-03T04:05:01Z",
        "2001-02-03T04:05:02Z",
    ]


T_FIXE = "2001-02-03T04:05:06Z"
HORS_GRAMMAIRE = [
    "hier",
    "",
    "2001-02-03 04:05:06Z",
    "2001-02-03T04:05:06",
    "2001-02-03T04:05:06Z\n",
]


def _heure_reelle():
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _panne_oserror():
    raise OSError(5, "horloge du banc")


PANNES = {
    "leve_oserror": _panne_oserror,
    "rend_non_str": lambda: 20010203040506,
    "rend_none": lambda: None,
    "hors_grammaire": lambda: "hier",
}


def debut_mode(lieux, mode, entree=None, *, casse=False, **kw):
    """SessionStart sous `--sorties` (une sortie valide) ou `--memoire` (vide).

    `casse` : le repertoire des sorties / de la memoire est absent, le rendu echoue
    sur un motif non interne (`sorties_refusees` / `memoire_absente`)."""
    if entree is None:
        entree = donnees()
    if not isinstance(entree, bytes):
        entree = brut(entree)
    if mode == "sorties":
        if casse:
            lieux["sorties"].rmdir()
        else:
            poser_valides(lieux["sorties"], 1)
        kw.setdefault("sorties", lieux["sorties"])
    else:
        memoire = lieux["execution"].parent / "memoire"
        if not casse:
            memoire.mkdir()
            memoire.chmod(0o700)
        kw.setdefault("memoire", memoire)
    return cc.traiter(
        DEBUT,
        entree,
        execution=lieux["execution"],
        journal=lieux["journal"],
        lire_attributs=avec_append,
        principal="sophia",
        **kw,
    )


def constante_erreur_interne(mode):
    """La constante `erreur_interne` du mode, ecrite ici (contrat), pas lue du code."""
    objet = "sorties" if mode == "sorties" else "souvenirs"
    return (
        json.dumps(
            {"code": "erreur_interne", objet: "indisponibles"},
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    )


MOTIF_CASSE = {"sorties": "sorties_refusees", "memoire": "memoire_absente"}


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
def test_horloge_session_start_succes_porte_la_valeur_de_horodater(lieux, mode):
    debut_mode(lieux, mode, horodater=lambda: T_FIXE)
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == (
        "debut_session" if mode == "sorties" else "debut_memoire"
    )
    assert ligne["motif"] == "-"
    assert ligne["t"] == T_FIXE


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
@pytest.mark.parametrize(
    "entree",
    [b"[", {"hook_event_name": DEBUT, "agent_type": "autre", "session_id": SESSION_ID}],
    ids=["entree_invalide", "appelant_inconnu"],
)
def test_horloge_session_start_entree_invalide_et_appelant_inconnu_portent_la_valeur_de_horodater(
    lieux, mode, entree
):
    debut_mode(lieux, mode, entree, horodater=lambda: T_FIXE)
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] in ("entree_invalide", "appelant_inconnu")
    assert ligne["t"] == T_FIXE


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
def test_horloge_session_start_echec_non_interne_porte_la_valeur_de_horodater(
    lieux, mode
):
    motif = MOTIF_CASSE[mode]
    issue = debut_mode(lieux, mode, casse=True, horodater=lambda: T_FIXE)
    assert contexte(issue) is not None
    assert contexte(issue) != constante_erreur_interne(mode)
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] == motif
    assert ligne["t"] == T_FIXE


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
@pytest.mark.parametrize("panne", PANNES)
def test_horloge_session_start_echec_non_interne_et_horloge_en_panne_ligne_a_l_heure_reelle(
    lieux, mode, panne
):
    # B : la ligne du motif non interne n'est pas perdue pour l'horloge.
    motif = MOTIF_CASSE[mode]
    avant = _heure_reelle()
    issue = debut_mode(lieux, mode, casse=True, horodater=PANNES[panne])
    apres = _heure_reelle()
    assert contexte(issue) is not None
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] == motif
    assert avant <= ligne["t"] <= apres


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
@pytest.mark.parametrize("panne", PANNES)
def test_horloge_session_start_rendu_et_horloge_en_panne_erreur_interne_sans_injection(
    lieux, mode, panne
):
    # A + S1 : la ligne primaire n'est pas ecrite, l'issue est la constante
    # ERREUR_INTERNE (jamais memoire_panne / sorties_refusees), la ligne de
    # recuperation `erreur_interne` est a l'heure reelle.
    avant = _heure_reelle()
    issue = debut_mode(lieux, mode, horodater=PANNES[panne])
    apres = _heure_reelle()
    assert contexte(issue) == constante_erreur_interne(mode)
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == (
        "debut_session" if mode == "sorties" else "debut_memoire"
    )
    assert ligne["motif"] == "erreur_interne"
    assert avant <= ligne["t"] <= apres


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
def test_horloge_session_start_premier_appel_en_panne_puis_bonne_valeur_la_ligne_d_erreur_la_porte(
    lieux, mode
):
    # S1, horloge a etat : echec au premier appel (ligne primaire), valeur valide au
    # second (ligne de recuperation) -> `erreur_interne` a cette valeur, jamais le
    # motif du rendu ni une perte de ligne.
    appels = []

    def horodater():
        appels.append(1)
        if len(appels) == 1:
            raise OSError(5, "horloge du banc")
        return T_FIXE

    issue = debut_mode(lieux, mode, horodater=horodater)
    assert contexte(issue) == constante_erreur_interne(mode)
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] == "erreur_interne"
    assert ligne["t"] == T_FIXE


@pytest.mark.parametrize("panne", PANNES)
@pytest.mark.parametrize(
    "entree",
    [b"[", {"hook_event_name": DEBUT, "agent_type": "autre", "session_id": SESSION_ID}],
    ids=["entree_invalide", "appelant_inconnu"],
)
def test_horloge_session_start_entree_invalide_et_horloge_en_panne_erreur_interne_a_l_heure_reelle(
    lieux, entree, panne
):
    avant = _heure_reelle()
    issue = debut_mode(lieux, "sorties", entree, horodater=PANNES[panne])
    apres = _heure_reelle()
    assert (issue.code, issue.stderr) == (0, "")
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] == "erreur_interne"
    assert avant <= ligne["t"] <= apres


def test_sl5b1_indifference_a_source(lieux):
    poser_valides(lieux["sorties"], 2)
    issues = [session(lieux, donnees(source=s)) for s in SOURCES]
    attendu = contexte(issues[0])
    assert attendu is not None and attendu not in CONSTANTES.values()
    for s, issue in zip(SOURCES, issues, strict=True):
        assert contexte(issue) == attendu, s
    lignes = lignes_journal(lieux)
    assert len(lignes) == len(SOURCES)
    sans_temps = [
        {k: v for k, v in x.items() if k not in ("t", "prec")} for x in lignes
    ]
    assert all(x == sans_temps[0] for x in sans_temps)
    assert TEMOIN.encode() not in octets_journal(lieux)
    assert b"startup" not in octets_journal(lieux)


# --- de bout en bout par le CLI reel (python -I -m) -----------------------------------------


def _cli(lieux, tmp_path, argv, entree):
    return subprocess.run(
        [sys.executable, "-I", "-m", "sophia.crochet_claude_code", *argv],
        input=entree,
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=lieux["execution"],
        env=_environnement(tmp_path),
        check=False,
    )


def test_sl5b1_cli_reel_journal_sans_append_injecte_journal_indisponible(
    lieux, tmp_path
):
    # Lecture reelle de l'attribut : le banc ne peut poser +a (root), le journal est
    # donc indisponible pour le vrai crochet ; la constante passe, aucune ligne.
    poser_valides(lieux["sorties"], 2)
    fini = _cli(lieux, tmp_path, argv_session(lieux), brut(donnees()))
    assert _contexte_processus(fini) == CONSTANTES["journal_indisponible"]
    assert octets_journal(lieux) == b""


def test_sl5b1_cli_reel_hors_profil_et_argv_malforme_rien(lieux, tmp_path):
    poser_valides(lieux["sorties"], 1)
    for argv, entree in [
        (argv_session(lieux), brut(donnees(agent_type="lecteur"))),
        (argv_session(lieux), b"{"),
        (argv_session(lieux, principal="lecteur"), brut(donnees())),
        (argv_session(lieux)[:7], brut(donnees())),
    ]:
        fini = _cli(lieux, tmp_path, argv, entree)
        assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b"")


def test_sl5b1_bout_en_bout_amorce_injecte_et_journalise_l_empreinte(lieux, tmp_path):
    valides = poser_valides(lieux["sorties"], 3)
    fini = lancer(lieux, tmp_path, argv_session(lieux), brut(donnees()))
    texte = _contexte_processus(fini)
    exiger_sans_texte_libre(texte, valides)
    (ligne,) = lignes_journal(lieux)
    assert ligne["motif"] == ABSENT
    assert ligne["empreinte_entree"] == empreinte(texte)


def test_sl5b1_stdin_jamais_ferme_sort_vide_a_l_echeance(lieux, tmp_path):
    # L'echeance couvre aussi la lecture de stdin : rien, code 0, aucune ligne.
    poser_valides(lieux["sorties"], 1)
    sortie, erreur = tmp_path / "so", tmp_path / "se"
    commande = [sys.executable, "-I", str(_amorce(tmp_path)), "-", "-", "-", "append"]
    with sortie.open("wb") as so, erreur.open("wb") as se:
        p = subprocess.Popen(
            [*commande, *argv_session(lieux)],
            stdin=subprocess.PIPE,
            stdout=so,
            stderr=se,
            cwd=lieux["execution"],
            env=_environnement(tmp_path),
        )
        try:
            p.stdin.write(brut(donnees())[:-1])
            p.stdin.flush()
            code = p.wait(timeout=DELAI_PROCESSUS)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdin.close()
    assert (code, sortie.read_bytes(), erreur.read_bytes()) == (0, b"", b"")
    assert octets_journal(lieux) == b""


def test_sl5b1_le_crochet_n_importe_pas_les_sorties_hors_session(tmp_path):
    # C3 : import paresseux de sophia.sorties, seul SessionStart le charge.
    fini = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import sys, sophia.crochet_claude_code; "
                "print('sophia.sorties' in sys.modules)"
            ),
        ],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=tmp_path,
        env=_environnement(tmp_path),
        check=False,
    )
    assert (fini.returncode, fini.stdout) == (0, b"False\n"), fini.stderr[-300:]


# --- KA1 : un seul os.write d'au plus PIPE_BUF octets, sur un tube pre-rempli ----------

F_SETPIPE_SZ = (
    1031  # fcntl.F_SETPIPE_SZ n'existe pas avant Python 3.10 sur toutes les plateformes
)
PREREMPLI = (
    2000  # octets deja dans le tube : l'objet (> 2096 o) n'y tient plus d'un coup
)


def _tube_prerempli():
    """Tube d'une page, deja plein de `PREREMPLI` octets `P`, bout d'ecriture `O_NONBLOCK`
    (ce que `set_blocking` du crochet doit corriger) ; saute si le noyau refuse."""
    import fcntl

    lecture, ecriture = os.pipe()
    try:
        fcntl.fcntl(ecriture, F_SETPIPE_SZ, 4096)
    except OSError as erreur:  # pas Linux, ou limite de pages du noyau
        os.close(lecture)
        os.close(ecriture)
        pytest.skip(f"F_SETPIPE_SZ refuse : {erreur}")
    os.write(ecriture, b"P" * PREREMPLI)
    drapeaux = fcntl.fcntl(ecriture, fcntl.F_GETFL)
    fcntl.fcntl(ecriture, fcntl.F_SETFL, drapeaux | os.O_NONBLOCK)
    return lecture, ecriture


def _en_attente(lecture):
    """Octets que le tube retient sans qu'on les ait lus (FIONREAD)."""
    import fcntl
    import struct
    import termios

    return struct.unpack("i", fcntl.ioctl(lecture, termios.FIONREAD, b"\0\0\0\0"))[0]


def _attendre_bloque(fils):
    """Rend la main quand `fils` dort dans l'ecriture du tube (wchan, Linux) ; echoue
    s'il finit sans bloquer, saute si le noyau ne dit pas ou il dort."""
    fin = time.monotonic() + 15
    while time.monotonic() < fin:
        if fils.poll() is not None:
            pytest.fail(
                f"le crochet a fini (code {fils.returncode}) sans bloquer sur le tube"
            )
        try:
            ou = Path(f"/proc/{fils.pid}/wchan").read_text()
        except OSError:
            if fils.poll() is None:
                pytest.skip("/proc/<pid>/wchan illisible")
            continue
        if "pipe_write" in ou or "pipe_wait" in ou:
            return
        time.sleep(0.01)
    pytest.fail("le crochet n'a jamais bloque sur l'ecriture du tube")


def _vider(lecture):
    recu = b""
    while morceau := os.read(lecture, 65536):
        recu += morceau
    return recu


def _lancer_sur_tube(lieux, tmp_path, ecriture):
    entree = tmp_path / "entree_ka"
    entree.write_bytes(brut(donnees()))
    commande = [
        sys.executable,
        "-I",
        str(_amorce(tmp_path)),
        "-",
        "-",
        "-",
        "append",
        *argv_session(lieux),
    ]
    with entree.open("rb") as flux:
        return subprocess.Popen(
            commande,
            stdin=flux,
            stdout=ecriture,
            stderr=subprocess.PIPE,
            cwd=lieux["execution"],
            env=_environnement(tmp_path),
        )


def _nettoyer(fils, *descripteurs):
    for d in descripteurs:
        try:
            os.close(d)
        except OSError:
            pass
    if fils.poll() is None:
        fils.kill()
        fils.wait()
    fils.stderr.close()


def test_sl5b1_kh1_tube_prerempli_le_crochet_bloque_puis_lecteur_lent_objet_entier(
    lieux, tmp_path
):
    # Tube d'une page, non bloquant, pre-rempli : l'objet ne tient pas d'un coup. Le
    # crochet bloque SANS ecrire un octet (aucun prefixe), puis, le lecteur lent ayant
    # libere la page, l'objet C4 arrive entier.
    poser_valides(lieux["sorties"], 200)
    lecture, ecriture = _tube_prerempli()
    try:
        fils = _lancer_sur_tube(lieux, tmp_path, ecriture)
    finally:
        os.close(ecriture)
    recu = b""
    try:
        _attendre_bloque(fils)
        assert _en_attente(lecture) == PREREMPLI, "un prefixe d'objet est deja parti"
        debut = time.monotonic()
        while morceau := os.read(lecture, 512):
            recu += morceau
            time.sleep(0.002)
            assert time.monotonic() - debut < 60
        code = fils.wait(timeout=DELAI_PROCESSUS)
        erreur = fils.stderr.read()
    finally:
        _nettoyer(fils, lecture)
    assert recu[:PREREMPLI] == b"P" * PREREMPLI
    objet = recu[PREREMPLI:]
    assert select.PIPE_BUF - PREREMPLI < len(objet) <= select.PIPE_BUF
    assert (code, erreur) == (0, b"")
    assert _contexte(objet.decode("ascii")).startswith(cc.EN_TETE)


def test_sl5b1_kh1_lecteur_absent_le_crochet_bloque_sans_prefixe_puis_rien_ne_fuit(
    lieux, tmp_path
):
    # Tant que personne ne lit, le crochet dort dans l'ecriture et le tube ne porte que
    # son pre-remplissage : jamais un prefixe. Le lecteur qui ferme ensuite n'obtient
    # ni hang ni erreur (EPIPE avale, code 0, stderr vide).
    poser_valides(lieux["sorties"], 200)
    lecture, ecriture = _tube_prerempli()
    try:
        fils = _lancer_sur_tube(lieux, tmp_path, ecriture)
    finally:
        os.close(ecriture)
    try:
        _attendre_bloque(fils)
        time.sleep(0.3)  # un prefixe, s'il devait partir, serait deja la
        assert fils.poll() is None
        assert _en_attente(lecture) == PREREMPLI
        os.close(lecture)
        lecture = -1
        code = fils.wait(timeout=DELAI_PROCESSUS)
        erreur = fils.stderr.read()
    finally:
        _nettoyer(fils, lecture)
    assert (code, erreur) == (0, b"")


@pytest.mark.parametrize(
    "signal_", [signal.SIGINT, signal.SIGALRM, signal.SIGTERM], ids=lambda s: s.name
)
def test_sl5b1_ka1_signal_pendant_l_ecriture_bloquee_zero_octet_ou_objet_entier(
    lieux, tmp_path, signal_
):
    # Le correctif de fond de la passe 2/3 : sur un tube, l'ecriture d'au plus PIPE_BUF
    # octets est atomique. Un signal qui leve (SIGINT, SIGALRM) ou qui tue (SIGTERM)
    # pendant l'attente laisse zero octet de l'objet, ou l'objet entier, jamais un
    # prefixe.
    poser_valides(lieux["sorties"], 200)
    lecture, ecriture = _tube_prerempli()
    try:
        fils = _lancer_sur_tube(lieux, tmp_path, ecriture)
    finally:
        os.close(ecriture)
    try:
        _attendre_bloque(fils)
        fils.send_signal(signal_)
        fils.wait(timeout=DELAI_PROCESSUS)
        recu = _vider(lecture)
    finally:
        _nettoyer(fils, lecture)
    assert recu[:PREREMPLI] == b"P" * PREREMPLI
    objet = recu[PREREMPLI:]
    if objet:
        assert _contexte(objet.decode("ascii")).startswith(cc.EN_TETE)
    assert fils.returncode in (0, -signal_)


# --- KA1 : l'unique os.write, observe dans le processus ---------------------------------


class _EcrituresFd1:
    """Remplace `os.write` : note chaque appel ; sur le fd 1, ecrit `ecrit` octets au
    plus (simulation d'une ecriture partielle), ou leve `erreur`, ou laisse faire."""

    def __init__(self, vrai, *, ecrit=None, erreur=None, reel=True):
        self.vrai, self.ecrit, self.erreur, self.reel = vrai, ecrit, erreur, reel
        self.appels = []

    def __call__(self, fd, donnees_):
        donnees_ = bytes(donnees_)
        if fd != 1:
            return self.vrai(fd, donnees_)
        self.appels.append(donnees_)
        if (
            len(self.appels) > 1
        ):  # jamais de seconde ecriture ; l'echec borne une boucle
            raise OSError(errno.EIO, "seconde ecriture sur le fd 1")
        if self.erreur is not None:
            raise self.erreur
        if self.ecrit is None:
            return self.vrai(fd, donnees_)
        k = min(self.ecrit, len(donnees_))
        return self.vrai(fd, donnees_[:k]) if self.reel else k


class _FluxMuet:
    """Un stdout/stderr factice : note ce qui s'y ecrit, sans descripteur."""

    def __init__(self):
        self.ecrit = []

    def write(self, texte):
        self.ecrit.append(texte)
        return len(texte)

    def flush(self):
        pass

    def fileno(self):
        raise OSError("pas de descripteur")


def test_sl5b1_ka1_un_seul_os_write_sur_le_fd_1_pour_un_debut_de_session_qui_injecte(
    lieux, monkeypatch, capfd
):
    ecritures = _EcrituresFd1(os.write)
    monkeypatch.setattr(os, "write", ecritures)
    valides = poser_valides(lieux["sorties"], 200)
    code, out, err, _ = _main_en_processus(
        monkeypatch, capfd, argv_session(lieux), brut(donnees())
    )
    assert (code, err) == (0, "")
    (octets,) = ecritures.appels
    assert len(octets) <= select.PIPE_BUF
    assert octets.decode("ascii") == out
    exiger_sans_texte_libre(_contexte(out), valides)


def test_sl5b1_ka1_un_seul_os_write_aussi_pour_la_constante_d_echec(
    lieux, monkeypatch, capfd
):
    ecritures = _EcrituresFd1(os.write)
    monkeypatch.setattr(os, "write", ecritures)
    monkeypatch.setattr(
        mod_sorties, "rendre_sorties", lever(OSError(errno.EIO, "TEMOIN"))
    )
    code, out, err, _ = _main_en_processus(
        monkeypatch, capfd, argv_session(lieux), brut(donnees())
    )
    assert (code, err) == (0, "")
    (octets,) = ecritures.appels
    assert octets.decode("ascii") == out
    assert _contexte(out) == CONSTANTES["sorties_refusees"]


@pytest.mark.parametrize("cas", ["appelant", "entree"])
def test_sl5b1_ka1_stdout_vide_aucun_octet_sur_le_fd_1(lieux, monkeypatch, capfd, cas):
    ecritures = _EcrituresFd1(os.write)
    monkeypatch.setattr(os, "write", ecritures)
    entree = donnees(agent_type="lecteur") if cas == "appelant" else b"{"
    brute = entree if isinstance(entree, bytes) else brut(entree)
    code, out, err, _ = _main_en_processus(
        monkeypatch, capfd, argv_session(lieux), brute
    )
    assert (code, out, err) == (0, "", "")
    assert b"".join(ecritures.appels) == b""


@pytest.mark.parametrize("rendu", ["zero", "un", "moitie", "tout_sauf_un"])
def test_sl5b1_ka1_os_write_qui_rend_moins_rien_d_autre_n_est_ecrit_code_0(
    lieux, monkeypatch, rendu
):
    # Ecriture partielle simulee : un seul appel, pas de seconde ecriture (ni os.write,
    # ni sys.stdout), pas de complement sur stderr, code 0.
    poser_valides(lieux["sorties"], 200)
    longueur = len(cc.injection(cc._rendre(lieux["sorties"])))
    ecrit = {"zero": 0, "un": 1, "moitie": longueur // 2, "tout_sauf_un": longueur - 1}[
        rendu
    ]
    ecritures = _EcrituresFd1(os.write, ecrit=ecrit, reel=False)
    monkeypatch.setattr(os, "write", ecritures)
    flux_out, flux_err = _FluxMuet(), _FluxMuet()
    monkeypatch.setattr(sys, "stdout", flux_out)
    monkeypatch.setattr(sys, "stderr", flux_err)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(brut(donnees()))))
    code = cc.main(argv_session(lieux), lire_attributs=avec_append)
    assert code == 0
    assert len(ecritures.appels) == 1 and len(ecritures.appels[0]) == longueur
    assert flux_out.ecrit == [] and flux_err.ecrit == []


@pytest.mark.parametrize(
    "erreur", [OSError(errno.EPIPE, "tube ferme"), OSError(errno.EIO, "io")]
)
def test_sl5b1_ka1_os_write_qui_leve_rien_d_autre_n_est_ecrit_code_0(
    lieux, monkeypatch, erreur
):
    poser_valides(lieux["sorties"], 3)
    ecritures = _EcrituresFd1(os.write, erreur=erreur)
    monkeypatch.setattr(os, "write", ecritures)
    flux_out, flux_err = _FluxMuet(), _FluxMuet()
    monkeypatch.setattr(sys, "stdout", flux_out)
    monkeypatch.setattr(sys, "stderr", flux_err)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(brut(donnees()))))
    assert cc.main(argv_session(lieux), lire_attributs=avec_append) == 0
    assert len(ecritures.appels) == 1
    assert flux_out.ecrit == [] and flux_err.ecrit == []


def _calcul_qui_rend(monkeypatch, issue):
    """Remplace `_calculer` par un calcul qui rend `issue`, quelle que soit sa
    signature (contrat R-b3 : `horodater` s'y ajoute) ; rend la liste des argv recus."""
    recus = []

    def calculer(argv, *_args, **_kw):
        recus.append(list(argv))
        return issue

    monkeypatch.setattr(cc, "_calculer", calculer)
    return recus


@pytest.mark.parametrize("longueur", [select.PIPE_BUF + 1, 2 * select.PIPE_BUF, 10**5])
def test_sl5b1_ka1_une_issue_hors_borne_n_ecrit_aucun_octet_code_0(
    lieux, monkeypatch, capfd, longueur
):
    # La borne vaut a l'ecriture, pas seulement au calcul : meme si le calcul laissait
    # passer un objet trop long, rien ne part sur le fd 1.
    ecritures = _EcrituresFd1(os.write)
    monkeypatch.setattr(os, "write", ecritures)
    calcul = _calcul_qui_rend(monkeypatch, cc.Issue(0, "a" * longueur, ""))
    flux_err = _FluxMuet()
    monkeypatch.setattr(sys, "stdout", _FluxMuet())
    monkeypatch.setattr(sys, "stderr", flux_err)
    assert cc.main(argv_session(lieux), lire_attributs=avec_append) == 0
    # Le faux calcul a bien rendu son issue : sinon `main` serait passe par l'issue
    # XX
    assert calcul == [argv_session(lieux)]
    assert b"".join(ecritures.appels) == b""


def test_sl5b1_ka1_une_issue_de_pipe_buf_octets_exactement_part_en_un_write(
    lieux, monkeypatch, capfd
):
    ecritures = _EcrituresFd1(os.write)
    monkeypatch.setattr(os, "write", ecritures)
    plein = "a" * (select.PIPE_BUF - 1) + "\n"
    _calcul_qui_rend(monkeypatch, cc.Issue(0, plein, ""))
    assert cc.main(argv_session(lieux), lire_attributs=avec_append) == 0
    assert ecritures.appels == [plein.encode()]
    assert capfd.readouterr().out == plein


def test_sl5b1_ka1_une_issue_non_ascii_n_ecrit_aucun_octet_code_0(lieux, monkeypatch):
    ecritures = _EcrituresFd1(os.write)
    monkeypatch.setattr(os, "write", ecritures)
    calcul = _calcul_qui_rend(monkeypatch, cc.Issue(0, "caf\u00e9\n", ""))
    monkeypatch.setattr(sys, "stdout", _FluxMuet())
    monkeypatch.setattr(sys, "stderr", _FluxMuet())
    assert cc.main(argv_session(lieux), lire_attributs=avec_append) == 0
    assert calcul == [argv_session(lieux)]  # voir le banc hors borne
    assert b"".join(ecritures.appels) == b""


# --- KA2 : l'objet encode tient sous PIPE_BUF, repertoires pathologiques -----------------


def _poser_objets(rep, objets, debut=0):
    lignes = set()
    for i, objet in enumerate(objets, debut):
        octets = canon(objet)
        poser(rep, nom(i), octets, ns=1_700_000_000_000_000_000 + i * 10**9)
        lignes.add(octets.decode() + "\n")
    return lignes


def _referentiels_maximaux(monkeypatch):
    from test_sorties import REF_MAX

    monkeypatch.setattr(cc, "EMETTEURS_SESSION", REF_MAX["emetteurs"])
    monkeypatch.setattr(cc, "COMPTES_SESSION", REF_MAX["comptes"])


def _typiques(n):
    return [valide(i) for i in range(n)]


def _maximales(n):
    from test_sorties import maximale

    return [maximale(i) for i in range(n)]


@pytest.mark.parametrize(
    ("maximales", "typiques"),
    [
        (
            50,
            0,
        ),  # sorties maximales (TAILLE_OBJET_MAXIMAL) : le cas qui deborde le plus vite
        (6, 0),  # une de plus que ce qui tient
        (20, 500),  # melange
        (0, 3000),  # nombreuses
        (0, 1),  # une seule
    ],
)
def test_sl5b1_ka2_l_objet_stdout_tient_sous_pipe_buf_et_porte_des_sorties(
    lieux, monkeypatch, maximales, typiques
):
    if maximales:
        _referentiels_maximaux(monkeypatch)
    objets = _maximales(maximales) + [valide(1000 + i) for i in range(typiques)]
    valides = _poser_objets(lieux["sorties"], objets)
    issue = session(lieux)
    assert len(issue.stdout.encode("ascii")) <= select.PIPE_BUF
    texte = contexte(issue)
    assert texte != CONSTANTES["erreur_interne"]
    exiger_sans_texte_libre(texte, valides)
    lignes = texte[len(cc.EN_TETE) :].splitlines()
    assert len(lignes) >= 2, "des sorties valides existent : l'injection n'est pas vide"
    comptes = json.loads(lignes[-1])
    assert comptes["ecartees"] == 0
    assert comptes["omises"] == len(objets) - (len(lignes) - 1)
    # La borne ne vaut que si l'objet deborderait vraiment : le cas pathologique l'est.
    if len(objets) > 20:
        assert comptes["omises"] > 0


def _ligne_pathologique(motif, longueur):
    return (motif * longueur)[:longueur] + "\n"


@pytest.mark.parametrize(
    "motif",
    ['"', "\\", "\x01", "\x7f", '"\\\x01\x7f', "a"],
    ids=["guillemet", "antislash", "controle", "del", "melange", "neutre"],
)
def test_sl5b1_ka2_des_lignes_riches_en_caracteres_echappes_tiennent_sous_pipe_buf(
    lieux, monkeypatch, motif
):
    # Un rendu dont chaque caractere vaut jusqu'a six octets une fois encode : la borne
    # porte sur l'objet encode, pas sur le compte de caracteres du rendu.
    ligne = _ligne_pathologique(motif, 299)
    compte = '{"ecartees":0,"omises":0}\n'

    def faux(sorties, *, budget, **_):
        n = max(0, (budget - mod_sorties.RESERVE_COMPTE) // len(ligne))
        return ligne * n + compte

    monkeypatch.setattr(mod_sorties, "rendre_sorties", faux)
    issue = session(lieux)
    assert len(issue.stdout.encode("ascii")) <= select.PIPE_BUF
    texte = contexte(issue)
    corps = texte[len(cc.EN_TETE) :]
    assert corps.endswith(compte) and corps.count(ligne) >= 1
    assert corps == ligne * corps.count(ligne) + compte


@pytest.mark.parametrize("motif", ['"', "\x01"])
def test_sl5b1_ka2_une_ligne_qui_ne_tient_pas_encodee_ne_depasse_jamais_pipe_buf(
    lieux, monkeypatch, motif
):
    ligne = _ligne_pathologique(motif, 700)
    compte = '{"ecartees":0,"omises":0}\n'

    def faux(sorties, *, budget, **_):
        n = max(0, (budget - mod_sorties.RESERVE_COMPTE) // len(ligne))
        return ligne * n + compte

    monkeypatch.setattr(mod_sorties, "rendre_sorties", faux)
    issue = session(lieux)
    assert len(issue.stdout.encode("ascii")) <= select.PIPE_BUF
    contexte(issue)


# --- KA2 : la relation avec sorties.RESERVE_COMPTE --------------------------------------


def test_sl5b1_ka2_la_reserve_couvre_la_plus_longue_ligne_de_comptes():
    # Le second rendu compte sur cette reserve : si la ligne de comptes pouvait la
    # depasser, le budget derive serait faux.
    plus_longue = (
        json.dumps(
            {"ecartees": mod_sorties.MAX_ENTREES, "omises": mod_sorties.MAX_ENTREES},
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    )
    assert len(plus_longue) <= mod_sorties.RESERVE_COMPTE


@pytest.mark.parametrize("facteur", [1, 2, 5])
def test_sl5b1_ka2_si_la_reserve_change_le_second_rendu_tient_toujours_sous_pipe_buf(
    lieux, monkeypatch, facteur
):
    monkeypatch.setattr(
        mod_sorties, "RESERVE_COMPTE", facteur * mod_sorties.RESERVE_COMPTE
    )
    _referentiels_maximaux(monkeypatch)
    objets = _maximales(40)
    valides = _poser_objets(lieux["sorties"], objets)
    issue = session(lieux)
    assert len(issue.stdout.encode("ascii")) <= select.PIPE_BUF
    texte = contexte(issue)
    assert texte != CONSTANTES["erreur_interne"]
    exiger_sans_texte_libre(texte, valides)
    assert len(texte[len(cc.EN_TETE) :].splitlines()) >= 2


def test_sl5b1_ka2_aucune_reference_au_budget_de_8000_dans_le_crochet():
    source = Path(cc.__file__).read_text()
    assert not re.search(r"\b8000\b", source)
    assert "BUDGET_SORTIES" not in source
    assert not hasattr(cc, "BUDGET_SORTIES")


# --- KB2 : le second rendu borne sa reserve par la ligne de comptes maximale --------------


def _objet_aleatoire(hasard, formes):
    """Sortie valide tiree des formes coherentes de test_sorties (graine fixe)."""
    import copy

    from test_sorties import REF_MAX

    from sophia.sortie_lecteur import verifier_rebatie, verifier_sortie_sophia

    def valable(o):
        try:
            verifier_sortie_sophia(
                o, emetteurs=REF_MAX["emetteurs"], comptes=REF_MAX["comptes"]
            )
            verifier_rebatie(o)
        except SortieRejetee:
            return False
        return True

    while True:
        o = copy.deepcopy(hasard.choice(formes))
        o["ref_texte"] = f"{hasard.getrandbits(128):032x}"
        for cle in ("categorie", "emetteur_id", "date_document"):
            if hasard.random() < 0.5:
                o[cle] = None
        if hasard.random() < 0.5:
            o["anomalies"] = sorted(
                hasard.sample(o["anomalies"], hasard.randint(0, len(o["anomalies"])))
            )
        for bloc in ("ligne_bancaire", "invitation_agenda"):
            if o[bloc]:
                for k in list(o[bloc]):
                    if hasard.random() < 0.3:
                        t = copy.deepcopy(o)
                        t[bloc][k] = None
                        if valable(t):
                            o = t
        if valable(o):
            return o


def _repertoire_aleatoire(rep, graine, n):
    import random

    from test_sorties import _formes_coherentes

    hasard = random.Random(graine)
    objets = [_objet_aleatoire(hasard, list(_formes_coherentes())) for _ in range(n)]
    _poser_objets(rep, objets)
    # Les plus recentes d'abord : l'ordre dans lequel le rendu les retient.
    return [canon(o).decode() + "\n" for o in reversed(objets)]


def _optimum_et_injectees(rep, lignes, monkeypatch):
    """(plus grand prefixe dont l'objet tient sous PIPE_BUF, nombre injecte par _rendre).

    L'optimum est calcule hors du code teste : on rend le prefixe `k` avec un budget
    exact (les k lignes plus la reserve des comptes) et on mesure l'objet reel."""
    _referentiels_maximaux(monkeypatch)
    texte = cc._rendre(rep)
    injectees = len(texte[len(cc.EN_TETE) :].splitlines()) - 1
    optimum = 0
    for k in range(1, len(lignes) + 1):
        essai = cc.EN_TETE + mod_sorties.rendre_sorties(
            rep,
            emetteurs=cc.EMETTEURS_SESSION,
            comptes=cc.COMPTES_SESSION,
            budget=mod_sorties.RESERVE_COMPTE + sum(map(len, lignes[:k])),
        )
        if len(cc.injection(essai)) > select.PIPE_BUF:
            break
        optimum = k
    assert len(cc.injection(texte)) <= select.PIPE_BUF
    assert texte[len(cc.EN_TETE) :].splitlines()[:-1] == [
        ligne.rstrip("\n") for ligne in lignes[:injectees]
    ]
    return optimum, injectees


# --- KB1 : fd 1 = socket AF_UNIX (ce que le moteur donne a un crochet sous Node) ------------


def _enfant_sur_socket(lieux, tmp_path, *, deja_ecrit=0, sndbuf=None):
    """Lance main en sous-processus avec, pour fd 1, un bout de socketpair AF_UNIX
    SOCK_STREAM. Rend (processus, bout du parent). `deja_ecrit` octets non lus sont
    poses par ce bout avant le lancement ; `sndbuf` reduit son SO_SNDBUF."""
    import socket

    parent, enfant = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    if sndbuf is not None:
        enfant.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, sndbuf)
    if deja_ecrit:
        enfant.sendall(b"P" * deja_ecrit)
    entree = tmp_path / "entree.json"
    entree.write_bytes(brut(donnees()))
    try:
        with entree.open("rb") as stdin:
            processus = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    str(_amorce(tmp_path)),
                    "-",
                    "-",
                    "-",
                    "append",
                    *argv_session(lieux),
                ],
                stdin=stdin,
                stdout=enfant.fileno(),
                stderr=subprocess.PIPE,
                cwd=lieux["execution"],
                env=_environnement(tmp_path),
            )
    finally:
        enfant.close()
    return processus, parent


def _tout_lire(bout):
    bout.settimeout(DELAI_PROCESSUS)
    recu = b""
    while morceau := bout.recv(65536):
        recu += morceau
    return recu


def test_sl5b1_kb1_sur_un_bout_de_socket_neuf_l_objet_arrive_entier(lieux, tmp_path):
    # Le chemin du moteur : une seule ecriture d'au plus PIPE_BUF sur un bout neuf
    # ne bloque pas, l'objet arrive entier et le code est 0.
    poser_valides(lieux["sorties"], 25)
    attendu = cc.injection(cc._rendre(lieux["sorties"])).encode("ascii")
    assert 0 < len(attendu) <= select.PIPE_BUF
    processus, parent = _enfant_sur_socket(lieux, tmp_path)
    with parent:
        recu = _tout_lire(parent)
    assert processus.wait(DELAI_PROCESSUS) == 0
    assert processus.stderr.read() == b""
    processus.stderr.close()
    assert recu == attendu
    assert json.loads(recu)  # un objet JSON entier


def _enfant_bloque(processus):
    """Vrai quand l'enfant dort dans l'ecriture sur la socket (Linux, /proc)."""
    fin = time.monotonic() + 10
    while time.monotonic() < fin and processus.poll() is None:
        try:
            attente = Path(f"/proc/{processus.pid}/wchan").read_text()
        except OSError:
            return False
        if any(m in attente for m in ("sock", "unix", "wmem")):
            return True
        time.sleep(0.01)
    return False


@pytest.mark.parametrize("signal_recu", [signal.SIGTERM, signal.SIGKILL])
def test_sl5b1_kb1_residu_documente_bout_precharge_et_signal_pendant_le_blocage(
    lieux, tmp_path, signal_recu
):
    # RESIDU CONSTATE, pas une garantie : sur un bout deja charge dont le tampon
    # d'envoi est reduit, l'ecriture unique de <= PIPE_BUF PEUT bloquer et un signal
    # qui l'interrompt laisse un PREFIXE de l'objet sur le fil (ici observe : environ
    # la moitie, non vide, pas du JSON). Ce n'est donc PAS « entier ou rien » sur une
    # socket. Le moteur ne charge pas le bout avant le crochet (mesure Node), d'ou
    # l'acceptation du residu. Le banc fige : prefixe de l'objet attendu, jamais
    # d'octet etranger, jamais d'objet partiel presente comme entier.
    poser_valides(lieux["sorties"], 25)
    attendu = cc.injection(cc._rendre(lieux["sorties"])).encode("ascii")
    pre = 2000
    processus, parent = _enfant_sur_socket(lieux, tmp_path, deja_ecrit=pre, sndbuf=1024)
    try:
        if not _enfant_bloque(processus):
            processus.kill()
            pytest.skip("l'ecriture n'a pas bloque sur ce noyau : residu inatteignable")
        processus.send_signal(signal_recu)
        recu = _tout_lire(parent)
        processus.wait(DELAI_PROCESSUS)
    finally:
        parent.close()
        processus.stderr.close()
    assert recu[:pre] == b"P" * pre
    reste = recu[pre:]
    assert attendu.startswith(reste)  # prefixe : aucun octet etranger
    assert processus.returncode == -signal_recu
    if reste != attendu:
        # Le residu : un objet partiel, que le moteur ne peut pas lire comme entier.
        with pytest.raises(ValueError):
            json.loads(reste)


# --- KB2 : cas « 60 sorties -> 7 tiennent » et balayage borne -----------------------------

GRAINE_60_SORTIES = (
    30  # optimum 7 ; la reserve `place - 2 * RESERVE_COMPTE` n'en rend que 6
)


def test_sl5b1_kb2_soixante_sorties_sept_tiennent_et_sept_sont_injectees(
    lieux, monkeypatch
):
    lignes = _repertoire_aleatoire(lieux["sorties"], GRAINE_60_SORTIES, 60)
    optimum, injectees = _optimum_et_injectees(lieux["sorties"], lignes, monkeypatch)
    assert optimum == 7
    assert injectees == 7


def test_sl5b1_kb2_balayage_borne_optimum_ou_optimum_moins_un_jamais_de_viol(
    tmp_path, monkeypatch
):
    import random
    import shutil

    hasard = random.Random(20261114)
    manques = 0
    for cas in range(24):
        rep = tmp_path / f"cas{cas}"
        rep.mkdir(mode=0o700)
        n = hasard.choice([1, 3, 6, 10, 15, 20, 30, 60])
        lignes = _repertoire_aleatoire(rep, hasard.getrandbits(32), n)
        # _optimum_et_injectees exige deja objet <= PIPE_BUF et prefixe exact.
        optimum, injectees = _optimum_et_injectees(rep, lignes, monkeypatch)
        assert optimum - 1 <= injectees <= optimum, (cas, n, optimum, injectees)
        manques += optimum - injectees
        shutil.rmtree(rep)
    assert manques <= 24 // 4  # un cas sur quatre au plus perd une sortie


# --- Lot Residus, contrat R-b3 (horloge a) : `main` transmet `horodater` -------------


def test_r_b3_main_session_start_porte_la_valeur_de_horodater(
    lieux, monkeypatch, capfd
):
    poser_valides(lieux["sorties"], 2)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(brut(donnees()))))
    code = cc.main(
        argv_session(lieux), lire_attributs=avec_append, horodater=lambda: T_FIXE
    )
    assert code == 0
    (ligne,) = lignes_journal(lieux)
    assert ligne["evenement"] == "debut_session"
    assert ligne["t"] == T_FIXE
    assert _contexte(capfd.readouterr().out) is not None


# --- Lot Residus, contrat R-b6 (horloge d) : `close` du journal en echec -------------
# `journal.ecrire` ferme par `finally: os.close` : un `close` en `OSError` apres
# `write` + `fsync` traverse hors `JournalIndisponible`. La ligne primaire est ecrite ;
# l'issue est l'erreur interne, et sa ligne s'ajoute (heure de secours si l'horloge
# tombe au second appel).


def close_du_journal_en_echec(monkeypatch, fois=1):
    """`os.close` du journal ferme vraiment le descripteur, puis leve `OSError`, les
    `fois` premieres fois ; tout autre descripteur garde le vrai `close`."""
    vrai = os.close
    pannes = []

    def close(fd):
        try:
            cible = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            cible = ""
        vrai(fd)
        if cible.endswith("/" + FICHIER) and len(pannes) < fois:
            pannes.append(fd)
            raise OSError(errno.EIO, "close du banc")

    monkeypatch.setattr(os, "close", close)
    return pannes


def horloge_bonne_puis(suite):
    appels = []

    def horodater():
        appels.append(1)
        if len(appels) == 1:
            return T_FIXE
        return suite()

    return horodater


@pytest.mark.parametrize("mode", ["sorties", "memoire"])
@pytest.mark.parametrize("second", ["bon", *PANNES])
def test_r_b6_close_du_journal_en_echec_deux_lignes_la_seconde_erreur_interne(
    lieux, monkeypatch, mode, second
):
    pannes = close_du_journal_en_echec(monkeypatch)
    suite = (lambda: "2001-02-03T04:05:07Z") if second == "bon" else PANNES[second]
    avant = _heure_reelle()
    issue = debut_mode(lieux, mode, horodater=horloge_bonne_puis(suite))
    apres = _heure_reelle()
    assert len(pannes) == 1
    assert issue.code == 0
    assert contexte(issue) == constante_erreur_interne(mode)
    primaire, secours = lignes_journal(lieux)
    evenement = "debut_session" if mode == "sorties" else "debut_memoire"
    assert (primaire["evenement"], primaire["motif"], primaire["t"]) == (
        evenement,
        "-",
        T_FIXE,
    )
    assert (secours["evenement"], secours["motif"]) == (evenement, "erreur_interne")
    if second == "bon":
        assert secours["t"] == "2001-02-03T04:05:07Z"
    else:
        assert avant <= secours["t"] <= apres
