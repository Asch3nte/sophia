"""Enveloppe DOCUMENT jugee apres le predicat de panne du crochet (SL4b2b).

Contrat : registre sophia-sl4b2, « SL4b2b — contrat correctif passe 1 », C1 a C4.
Une enveloppe `TOURS_EPUISES` ou `SORTIE_ABSENTE` (DOCUMENT : compte un essai) ne se
croit qu'apres avoir relu le journal de la session et verifie que le crochet, son
profil et le journal ne sont pas en panne : sinon `PREUVE_ABSENTE`, `PREUVE_PRINCIPAL`
ou `PREUVE_CROCHET` (SYSTEMIQUE), `detail` = le `CodeEnveloppe`.
"""

import errno
import json
import os
import sys
import types
from pathlib import Path

import pytest

from sophia import crochet_claude_code as cc
from sophia import depot as depot_module
from sophia import journal as journal_module
from sophia import lecteur_claude_code as lc
from sophia import politique
from sophia.agents import charger_agents
from sophia.document import EXTENSIONS, SIGNATURES, TAILLE_MAX_DOCUMENT
from sophia.essais import Issue, arrete_le_vidage, compte_un_essai
from sophia.politique import Appelant, ClasseAction, LireDocument, Motif, Verdict
from sophia.sortie_claude_code import CodeEnveloppe, EnveloppeRejetee, lire_enveloppe

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lecteur_claude_code import (  # noqa: F401
    SESSION_P,
    _accepter_b2,
    _ajout_seul,
    _b2,
    _document_attendu,
    _ecrire_journal,
    _enveloppe_b2,
    _ligne_crochet,
    _lignes_de_preuve,
    _resultat_b2,
    exiger_refus,
)
from test_lecteur_claude_code import monde as _monde_du_lecteur

# Le banc du Lecteur fournit le monde ; reexporte par affectation pour pytest.
monde = _monde_du_lecteur

Code = lc.CodeLecture
AUTRE_SESSION = "0dd-77"
PRE = "PreToolUse"
CODES = [CodeEnveloppe.TOURS_EPUISES, CodeEnveloppe.SORTIE_ABSENTE]
PREUVES = {Code.PREUVE_ABSENTE, Code.PREUVE_PRINCIPAL, Code.PREUVE_CROCHET}


def _stdout(code, **champs):
    """L'enveloppe et le code de sortie du moteur qui produisent `code`."""
    if code is CodeEnveloppe.TOURS_EPUISES:
        base = {
            "subtype": "error_max_turns",
            "is_error": True,
            "terminal_reason": "max_turns",
            "structured_output": None,
        }
        rc = 1
    else:
        base = {"terminal_reason": "completed", "structured_output": None}
        rc = 0
    base.update(champs)
    return _enveloppe_b2(**base), rc


def _sans_session(code):
    stdout, rc = _stdout(code)
    donnees = json.loads(stdout)
    del donnees["session_id"]
    return json.dumps(donnees).encode(), rc


def _juger(monde, code, lignes=None, *, nom_prep=None, **kw):
    """Ce que leve `accepter_sortie` sur `code` et un journal portant `lignes`
    (fonction du chemin du document) ; rend l'erreur."""
    nom, prep, repere = nom_prep or _b2(monde, preuve=False)
    if lignes is not None:
        _ecrire_journal(monde, lignes(_document_attendu(monde, nom)))
    stdout, rc = kw.pop("stdout_rc", None) or _stdout(code)
    with pytest.raises(lc.LectureRefusee) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere, stdout, code=rc), **kw)
    return erreur.value


def _empreinte(chemin):
    return journal_module.empreinte({"file_path": chemin})


def _permis(chemin, **kw):
    return _ligne_crochet(empreinte_entree=_empreinte(chemin), **kw)


def _refus(chemin, motif, **kw):
    kw.setdefault("tool_use_id", "toolu_ref_1")
    return _ligne_crochet(
        verdict=Verdict.REFUSE, motif=motif, empreinte_entree=_empreinte(chemin), **kw
    )


# Table de journaux : (id, lignes(chemin), code leve si le crochet n'est pas sain,
# None sinon : l'enveloppe est crue). Les ecrits sont des PreToolUse de SESSION_P.
AUTRE = "/srv/sophia/lecteur/boite_entree/" + "b" * 64 + ".pdf"
TABLE = [
    (
        "journal_indisponible",
        lambda c: [
            _permis(c),
            _refus(c, Motif.JOURNAL_INDISPONIBLE, tool_use_id="toolu_j"),
        ],
        Code.PREUVE_CROCHET,
    ),
    (
        "autre_principal",
        lambda c: [
            _permis(c),
            _ligne_crochet(principal="sophia", outil="Agent", tool_use_id="toolu_x"),
        ],
        Code.PREUVE_PRINCIPAL,
    ),
    (
        "sous_agent",
        lambda c: [_permis(c), _permis(c, appelant="redacteur", tool_use_id="toolu_x")],
        Code.PREUVE_PRINCIPAL,
    ),
    (
        "aucune_ligne_de_la_session",
        lambda c: [_permis(c, session=AUTRE_SESSION)],
        Code.PREUVE_ABSENTE,
    ),
    (
        "read_refuse_hors_boite_autre_chemin",
        lambda c: [_permis(c), _refus(AUTRE, Motif.HORS_BOITE)],
        None,
    ),
    (
        "autre_document_autre_empreinte",
        lambda c: [_permis(c), _refus(AUTRE, Motif.AUTRE_DOCUMENT)],
        None,
    ),
    (
        "panne_dans_une_autre_session",
        lambda c: [
            _permis(c),
            _refus(c, Motif.JOURNAL_INDISPONIBLE, session=AUTRE_SESSION),
        ],
        None,
    ),
    ("read_permis_sans_sortie", lambda c: [_permis(c)], None),
    (
        "sortie_sans_read",
        lambda c: _lignes_de_preuve_sortie_seule(),
        None,
    ),
    (
        "preuve_complete",
        lambda c: [_permis(c), *_lignes_de_preuve_sortie_seule()],
        None,
    ),
]


def _lignes_de_preuve_sortie_seule():
    return [
        _ligne_crochet(
            outil="StructuredOutput",
            classe=ClasseAction.SORTIE,
            empreinte_entree=journal_module.empreinte({"champ": "valeur"}),
            tool_use_id="toolu_so_1",
        )
    ]


IDS = [ligne[0] for ligne in TABLE]


# --- Enveloppe : table de journaux x deux codes -----------------------------------


@pytest.mark.parametrize("code", CODES, ids=str)
@pytest.mark.parametrize(("_nom", "lignes", "attendu"), TABLE, ids=IDS)
def test_enveloppe_apres_panne_du_crochet_table(monde, code, _nom, lignes, attendu):
    erreur = _juger(monde, code, lignes)
    if attendu is None:
        assert erreur.code is Code.ENVELOPPE
        assert lc.classer_refus(erreur) == Issue.DOCUMENT
    else:
        assert erreur.code is attendu
        assert lc.classer_refus(erreur) == Issue.SYSTEMIQUE
    assert erreur.detail is code
    assert erreur.args == (erreur.code,)


def _crochet(monde, outil, entree, identifiant, *, document):
    donnees = json.dumps(
        {
            "session_id": SESSION_P,
            "transcript_path": "/tmp/t.jsonl",
            "cwd": "/tmp",
            "permission_mode": "dontAsk",
            "hook_event_name": PRE,
            "tool_name": outil,
            "tool_input": entree,
            "tool_use_id": identifiant,
            "agent_type": "lecteur",
        }
    ).encode()
    return cc.traiter(
        PRE,
        donnees,
        execution=monde.lecteur.resolve(),
        journal=monde.journal,
        principal="lecteur",
        document=document,
        lire_attributs=_ajout_seul,
    )


@pytest.mark.parametrize("code", CODES, ids=str)
def test_enveloppe_vrai_crochet_profil_sans_document_trois_read_refuses(monde, code):
    # Le profil sans document refuse tout Read du document attendu : le modele
    # reessaie puis epuise ses tours ou s'arrete sans sortie. La panne est celle du
    # crochet, pas du document : PREUVE_CROCHET, SYSTEMIQUE (arret).
    nom, prep, repere = _b2(monde, preuve=False)
    chemin = _document_attendu(monde, nom)
    for i, entree in enumerate(
        [
            {"file_path": chemin},
            {"file_path": chemin, "offset": 1, "limit": 200},
            {"file_path": chemin, "offset": 200, "limit": 200},
        ]
    ):
        issue = _crochet(monde, "Read", entree, f"toolu_r{i}", document=None)
        assert issue.code == 2
    stdout, rc = _stdout(code)
    with pytest.raises(lc.LectureRefusee) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere, stdout, code=rc))
    assert erreur.value.code is Code.PREUVE_CROCHET
    assert erreur.value.detail is code
    issue = lc.classer_refus(erreur.value)
    assert issue == Issue.SYSTEMIQUE
    assert not compte_un_essai(issue) and arrete_le_vidage(issue)


# --- Repli : session inexploitable, journal non lu ---------------------------------


class _Espion:
    def __init__(self):
        self.appels = 0

    def __call__(self, descripteur):
        self.appels += 1
        return _ajout_seul(descripteur)


def _journal_en_panne(chemin):
    return [_permis(chemin), _refus(chemin, Motif.JOURNAL_INDISPONIBLE)]


@pytest.mark.parametrize("code", CODES, ids=str)
def test_enveloppe_session_exploitable_lit_le_journal(monde, code):
    # Temoin du banc suivant : l'espion voit bien la lecture quand elle a lieu.
    espion = _Espion()
    erreur = _juger(monde, code, _journal_en_panne, lire_attributs_journal=espion)
    assert erreur.code is Code.PREUVE_CROCHET
    assert espion.appels > 0


@pytest.mark.parametrize("code", CODES, ids=str)
@pytest.mark.parametrize(
    "session",
    ["absent", "hors grammaire !", "ABC", "", 12, ["5e55a0-1c"], None, "a" * 65],
    ids=[
        "absent",
        "caracteres",
        "majuscules",
        "vide",
        "entier",
        "liste",
        "null",
        "trop_long",
    ],
)
def test_enveloppe_session_absente_ou_hors_grammaire_repli_sans_lire_le_journal(
    monde, code, session
):
    if session == "absent":
        stdout_rc = _sans_session(code)
    else:
        stdout, rc = _stdout(code, session_id=session)
        stdout_rc = (stdout, rc)
    espion = _Espion()
    erreur = _juger(
        monde,
        code,
        _journal_en_panne,
        stdout_rc=stdout_rc,
        lire_attributs_journal=espion,
    )
    assert erreur.code is Code.ENVELOPPE
    assert erreur.detail is code
    assert espion.appels == 0
    assert lc.classer_refus(erreur) == Issue.DOCUMENT


# --- Relecture du journal en erreur -> PREUVE_JOURNAL, cause chainee ---------------


def _absent(monde):
    (monde.journal / journal_module.FICHIER).unlink()


def _remplace(monde):
    fichier = monde.journal / journal_module.FICHIER
    neuf = monde.journal / "neuf"
    neuf.write_bytes(fichier.read_bytes())
    os.replace(neuf, fichier)


def _trop_long(monde):
    monkeypatch = monde.monkeypatch
    monkeypatch.setattr(lc, "FENETRE_MAX", 64)


@pytest.mark.parametrize("code", CODES, ids=str)
@pytest.mark.parametrize(
    "panne", [_absent, _remplace, _trop_long], ids=lambda f: f.__name__
)
def test_enveloppe_relecture_en_erreur_est_preuve_journal_cause_chainee(
    monde, monkeypatch, code, panne
):
    monde.monkeypatch = monkeypatch
    nom, prep, repere = _b2(monde, preuve=False)
    _ecrire_journal(monde, _journal_en_panne(_document_attendu(monde, nom)))
    panne(monde)
    stdout, rc = _stdout(code)
    with pytest.raises(lc.LectureRefusee) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere, stdout, code=rc))
    assert erreur.value.code is Code.PREUVE_JOURNAL
    assert erreur.value.__cause__ is not None
    assert lc.classer_refus(erreur.value) == Issue.SYSTEMIQUE


@pytest.mark.parametrize("code", CODES, ids=str)
def test_enveloppe_taille_avec_journal_en_panne_reste_taille(monde, code):
    # TAILLE n'a pas de session : jamais jugee sur le journal.
    taille = b"x" * (lc.ENVELOPPE_MAX + 1)
    espion = _Espion()
    erreur = _juger(
        monde,
        code,
        _journal_en_panne,
        stdout_rc=(taille, 1),
        lire_attributs_journal=espion,
    )
    assert erreur.code is Code.ENVELOPPE
    assert erreur.detail is CodeEnveloppe.TAILLE
    assert espion.appels == 0


# --- Equivalence avec exiger_preuve_crochet ----------------------------------------


@pytest.mark.parametrize("code", CODES, ids=str)
@pytest.mark.parametrize(("_nom", "lignes", "_attendu"), TABLE, ids=IDS)
def test_enveloppe_equivalence_avec_exiger_preuve_crochet(
    monde, code, _nom, lignes, _attendu
):
    nom, prep, repere = _b2(monde, preuve=False)
    chemin = _document_attendu(monde, nom)
    entrees = lignes(chemin)
    levee = None
    try:
        lc.exiger_preuve_crochet(entrees, session=SESSION_P, document=chemin)
    except lc.LectureRefusee as erreur:
        levee = erreur.code
    erreur = _juger(monde, code, lignes, nom_prep=(nom, prep, repere))
    # Memes etapes, meme ordre : les trois premieres, et elles seules.
    attendu = levee if levee in PREUVES else Code.ENVELOPPE
    assert erreur.code is attendu


# --- Canari : la session de l'enveloppe ne fuit pas ---------------------------------

CANARI = "c4a4217-beef"


def _fuites(erreur):
    vus, pile, fuites = set(), [erreur], []
    while pile:
        x = pile.pop()
        if x is None or id(x) in vus:
            continue
        vus.add(id(x))
        for texte in (str(x), repr(x), repr(x.args)):
            if CANARI in texte:
                fuites.append(type(x).__name__)
        pile += [x.__cause__, x.__context__]
    return fuites


@pytest.mark.parametrize("code", CODES, ids=str)
def test_enveloppe_canari_enveloppe_rejetee_porte_la_session_hors_args_str_repr(code):
    stdout, _ = _stdout(code, session_id=CANARI)
    with pytest.raises(EnveloppeRejetee) as erreur:
        lire_enveloppe(stdout, 1 << 20)
    assert erreur.value.code is code
    assert erreur.value.session == CANARI
    assert not _fuites(erreur.value)


@pytest.mark.parametrize("code", CODES, ids=str)
def test_enveloppe_canari_les_autres_codes_et_la_session_invalide_n_ont_pas_de_session(
    code,
):
    stdout, _ = _stdout(code, session_id="pas une session")
    with pytest.raises(EnveloppeRejetee) as erreur:
        lire_enveloppe(stdout, 1 << 20)
    assert erreur.value.session is None
    with pytest.raises(EnveloppeRejetee) as erreur:
        lire_enveloppe(b"x" * 10 + b"{", 1 << 20)
    assert erreur.value.session is None


@pytest.mark.parametrize("code", CODES, ids=str)
@pytest.mark.parametrize("panne", [True, False], ids=["preuve_crochet", "enveloppe"])
def test_enveloppe_canari_lecture_refusee_ne_porte_pas_la_session(monde, code, panne):
    stdout, rc = _stdout(code, session_id=CANARI, result=CANARI, errors=[CANARI])
    nom, prep, repere = _b2(monde, preuve=False)
    chemin = _document_attendu(monde, nom)
    lignes = [
        _permis(chemin, session=CANARI),
        *(
            [_refus(chemin, Motif.JOURNAL_INDISPONIBLE, session=CANARI)]
            if panne
            else []
        ),
    ]
    _ecrire_journal(monde, lignes)
    with pytest.raises(lc.LectureRefusee) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere, stdout, code=rc))
    assert erreur.value.code is (Code.PREUVE_CROCHET if panne else Code.ENVELOPPE)
    assert not _fuites(erreur.value)


# --- T : classer_refus ignore le detail des PREUVE_* --------------------------------


@pytest.mark.parametrize("detail", CODES, ids=str)
@pytest.mark.parametrize("code", sorted(PREUVES), ids=str)
def test_enveloppe_t_preuve_avec_detail_enveloppe_est_systemique(code, detail):
    issue = lc.classer_refus(lc.LectureRefusee(code, detail))
    assert issue == Issue.SYSTEMIQUE
    assert not compte_un_essai(issue) and arrete_le_vidage(issue)


# --- Liste blanche videe : cas de bout en bout --------------------------------------


def test_enveloppe_emfile_dans_le_crochet_est_preuve_crochet(monde, monkeypatch):
    # Profil correct, mais l'ouverture du document par le crochet echoue (fds
    # epuises) : le Read est refuse, le modele rend sa sortie. Panne du crochet.
    nom, prep, repere = _b2(monde, preuve=False)
    chemin = _document_attendu(monde, nom)
    reel_open = os.open

    def open_(p, *a, **kw):
        if os.fspath(p) == chemin:
            raise OSError(errno.EMFILE, "Too many open files")
        return reel_open(p, *a, **kw)

    faux_os = types.SimpleNamespace(
        **{k: getattr(os, k) for k in dir(os) if not k.startswith("__")}
    )
    faux_os.open = open_
    monkeypatch.setattr(politique, "os", faux_os)
    assert (
        _crochet(monde, "Read", {"file_path": chemin}, "toolu_r1", document=nom).code
        == 2
    )
    monkeypatch.setattr(politique, "os", os)
    assert (
        _crochet(monde, "StructuredOutput", {"champ": 1}, "toolu_s1", document=nom).code
        == 0
    )
    with pytest.raises(lc.LectureRefusee) as erreur:
        lc.verifier_preuve_crochet(
            prep, repere, session=SESSION_P, nom=nom, lire_attributs=_ajout_seul
        )
    assert erreur.value.code is Code.PREUVE_CROCHET
    assert lc.classer_refus(erreur.value) == Issue.SYSTEMIQUE


def test_enveloppe_document_retire_pendant_le_p_est_preuve_crochet_puis_alteration(
    monde,
):
    nom, prep, repere = _b2(monde, preuve=False)
    chemin = Path(_document_attendu(monde, nom))
    monde.chmod_temporaire(chemin.parent, 0o700)
    chemin.unlink()
    assert (
        _crochet(
            monde, "Read", {"file_path": str(chemin)}, "toolu_r1", document=nom
        ).code
        == 2
    )
    assert (
        _crochet(monde, "StructuredOutput", {"champ": 1}, "toolu_s1", document=nom).code
        == 0
    )
    with pytest.raises(lc.LectureRefusee) as erreur:
        _accepter_b2(prep, nom, _resultat_b2(repere, _enveloppe_b2()))
    assert erreur.value.code is Code.PREUVE_CROCHET
    assert lc.classer_refus(erreur.value) == Issue.SYSTEMIQUE
    # Une fois : au lancement suivant, le document absent est une alteration.
    refus = exiger_refus(monde, prep, nom, Code.DOCUMENT_ABSENT)
    assert lc.classer_refus(refus) == Issue.ALTERATION


# --- Non-divergence : document_conforme => permis par la politique ------------------

_PDF = SIGNATURES[0][0]
CONTENUS = [
    ("txt_vide", b""),
    ("txt_un_octet", b"a"),
    ("pdf_signature_seule", _PDF),
    ("png", SIGNATURES[1][0] + b"corps"),
    ("jpg", SIGNATURES[2][0] + b"corps"),
    ("pdf_taille_max", _PDF + b"x" * (TAILLE_MAX_DOCUMENT - len(_PDF))),
    ("txt_taille_max", b"a" * TAILLE_MAX_DOCUMENT),
]


@pytest.mark.parametrize(("_id", "contenu"), CONTENUS, ids=[c[0] for c in CONTENUS])
def test_enveloppe_non_divergence_document_conforme_est_permis_par_la_politique(
    tmp_path, _id, contenu
):
    import hashlib

    from sophia.document import extension_du_contenu

    extension = extension_du_contenu(contenu)
    assert extension in EXTENSIONS
    boite = tmp_path / "execution" / "boite_entree"
    boite.mkdir(parents=True)
    nom = f"{hashlib.sha256(contenu).hexdigest()}.{extension}"
    (boite / nom).write_bytes(contenu)
    (boite / nom).chmod(0o400)
    descripteur = os.open(boite, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert depot_module.document_conforme(descripteur, nom) is True
    finally:
        os.close(descripteur)
    decision = politique.decider(
        Appelant("lecteur", True),
        LireDocument(boite / nom),
        agents=charger_agents(),
        boite=boite,
        principal="lecteur",
        document=nom,
    )
    assert decision.verdict is Verdict.PERMIS, decision
