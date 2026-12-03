"""Journal de l'executant (I-1c) : schema ferme, INV-9, chaine, ouverture, verrou borne.

Ecrit depuis le contrat du registre sophia-i1 (« I-1c — Cadrage expert-domaine »
§3, §4, §5, §7, « I-1c — Decisions de la personne », « I-1c — contrat
(implementeur) » et ses pistes), pas depuis le code. Les lignes attendues sont
reconstruites ici par la stdlib (JSON ASCII sans espace, cles en ordre fixe,
`prec` = sha256 de la ligne precedente sans sa fin, comme `journal`).

Le banc ne peut pas poser `chattr +a` (root) : il injecte `lire_attributs`, comme
`tests/test_journal.py`. Les ecrivains simultanes et le detenteur du verrou sont
des processus separes, synchronises par leurs tubes (aucune temporisation) ; tout
ecrit dans `tmp_path`, rien d'autre.
"""

import errno as errnos
import fcntl
import gc
import hashlib
import io
import json
import os
import random
import re
import stat
import subprocess
import sys
import threading
import time
import traceback
from collections import OrderedDict
from datetime import UTC, datetime
from types import MappingProxyType

import pytest

import sophia.executant_journal as J
from sophia.executant_journal import (
    ABSENT,
    ATTENTE_VERROU_MAX,
    CAUSES_INACCESSIBLE,
    DUREE_MAX_MS,
    ERRNO_MAX,
    FICHIER,
    ISSUE_RANGEE,
    REQUETES_MAX,
    VERSION,
    CauseIndisponible,
    LigneRefusDepart,
    LigneReleve,
    MotifDepart,
    ResumeNoms,
    ResumeRequete,
    TypeLigne,
    controler,
    garde_ligne,
    ligne_refus_depart,
    ligne_releve,
    resumer,
    verifier_chaine_executant,
)
from sophia.executant_journal import ecrire as ecrire_reel
from sophia.executant_magasin_noms import CodeMagasinNoms
from sophia.executant_noms import NomsApprouves
from sophia.executant_parcours import (
    CauseTroncature,
    Enfants,
    Entree,
    EntreeNommee,
    ResultatDu,
    ResultatListe,
    ResultatStat,
    TypeEntree,
)
from sophia.executant_rapport import (
    CATEGORIES_RAPPORTEES,
    COMPTE_MAX,
    SECTIONS_MAX,
    Execution,
    projeter,
    serialiser,
)
from sophia.executant_reference import Cle, reference
from sophia.executant_requete import (
    CategorieErreur,
    Cible,
    OperationA0,
    Refus,
    Requete,
    RequeteRefusee,
)
from sophia.journal import (
    FS_APPEND_FL,
    LIGNE_MAX,
    PREC_INITIAL,
    JournalAltere,
    JournalIndisponible,
)
from sophia.sortie_lecteur import CodeRejet

CLE = Cle(bytes(range(32)))
RELEVE = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
H = "2026-12-03T10:00:00Z"
E1 = "a" * 64
E2 = "b" * 64
REF = "0123456789abcdef"

# Nom tiers hostile : ASCII reperable, octets non UTF-8. Toujours lu comme globale.
SECRET = b"secret-q8Zr41" + b"\xff\xfe"
_FORMES = (
    "secret-q8Zr41",
    SECRET.hex(),
    SECRET.hex().upper(),
    SECRET.decode("latin-1"),
    repr(SECRET),
)


def avec_append(descripteur):
    """Ce que la lecture reelle rendrait d'un journal pose par root (chattr +a)."""
    return FS_APPEND_FL


def sans_append(descripteur):
    return 0


def _echeance(s=30.0):
    return time.monotonic() + s


def ecrire(rep, ligne, *, echeance=None, lire_attributs=avec_append, **kw):
    if echeance is None:
        echeance = _echeance()
    return ecrire_reel(
        rep, ligne, echeance=echeance, lire_attributs=lire_attributs, **kw
    )


def controle(rep, *, echeance=None, lire_attributs=avec_append, **kw):
    if echeance is None:
        echeance = _echeance()
    return controler(rep, echeance=echeance, lire_attributs=lire_attributs, **kw)


def _creer_prive(repertoire):
    descripteur = os.open(
        repertoire / FICHIER, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
    )
    os.close(descripteur)
    os.chmod(repertoire / FICHIER, 0o600)


@pytest.fixture
def rep(tmp_path):
    """Le repertoire tel que root le laisse (I-1d) : 0700, `executant.jsonl` vide 0600."""
    r = tmp_path / "journal_exec"
    r.mkdir()
    r.chmod(0o700)
    _creer_prive(r)
    return r


def _lignes(rep):
    return (rep / FICHIER).read_bytes().splitlines(keepends=True)


def _poser(rep, contenu, mode=0o600):
    f = rep / FICHIER
    f.chmod(0o600)
    f.write_bytes(contenu)
    f.chmod(mode)
    return f


def _sha(octets):
    return hashlib.sha256(octets).hexdigest()


def _fds():
    # Ramasse d'abord : un objet d'un banc precedent (tube, fichier) ferme sinon son
    # descripteur au hasard d'un passage du ramasse-miettes, entre deux comptes.
    gc.collect()
    return len(os.listdir("/proc/self/fd"))


# --- fabriques ---------------------------------------------------------------


def _e(type_=TypeEntree.FICHIER, enfants=None):
    return Entree(type_, 1, 0, 0, 0, False, enfants)


def _rep_entree(n):
    return _e(TypeEntree.REPERTOIRE, Enfants(n, True))


def _requete(operation, *noms, racine="r"):
    return Requete(OperationA0(operation), racine, Cible(tuple(noms)))


def _stat(causes=(), erreurs=None):
    return ResultatStat(_e(), frozenset(causes), dict(erreurs or {}))


def _liste(entrees=(), omis=0, causes=(), erreurs=None):
    return ResultatListe(
        _rep_entree(len(entrees) + omis),
        tuple(entrees),
        omis,
        frozenset(causes),
        dict(erreurs or {}),
    )


def _du(omis=0, causes=(), erreurs=None):
    champs = dict.fromkeys(
        (
            "taille_apparente",
            "taille_disque",
            "repertoires",
            "fichiers",
            "liens",
            "autres",
            "doublons",
            "montages",
        ),
        0,
    )
    return ResultatDu(
        causes=frozenset(causes), erreurs=dict(erreurs or {}), omis=omis, **champs
    )


def _rapport():
    execution = Execution(_requete("stat", b"x"), _stat())
    return projeter(
        [execution], cle=CLE, approuves=NomsApprouves(()), releve=RELEVE
    ).rapport


def _rr(**kw):
    base = {
        "operation": OperationA0.STAT,
        "racine": "r",
        "cible": REF,
        "refus": None,
        "categorie": None,
        "rejet": None,
        "causes": frozenset(),
        "erreurs": 0,
        "rendues": 1,
        "omis": 0,
    }
    base.update(kw)
    return ResumeRequete(**base)


def _noms(**kw):
    base = {"issue": None, "errno": None, "refs": 0, "nouvelles": 0}
    base.update(kw)
    return ResumeNoms(**base)


def _releve(**kw):
    base = {
        "horodatage": H,
        "racines_conf": E1,
        "rapport": E2,
        "duree_ms": 12,
        "requetes": (_rr(),),
        "omis_requetes": 0,
        "noms": _noms(),
    }
    base.update(kw)
    return LigneReleve(**base)


def _refus_depart(motif=MotifDepart.CLE, rejet=None):
    return LigneRefusDepart(H, motif, rejet)


# --- oracle de serialisation (stdlib) -----------------------------------------


def _absent(v):
    return ABSENT_ATTENDU if v is None else str(v)


ABSENT_ATTENDU = "-"


def _attendu_requete(r):
    return {
        "operation": str(r.operation),
        "racine": r.racine,
        "cible": _absent(r.cible),
        "refus": _absent(r.refus),
        "categorie": _absent(r.categorie),
        "rejet": _absent(r.rejet),
        "causes": sorted(str(c) for c in r.causes),
        "erreurs": r.erreurs,
        "rendues": r.rendues,
        "omis": r.omis,
    }


def _attendu(ligne, prec):
    if type(ligne) is LigneReleve:
        n = ligne.noms
        d = {
            "version": 1,
            "type": "releve",
            "horodatage": ligne.horodatage,
            "racines_conf": ligne.racines_conf,
            "rapport": ligne.rapport,
            "duree_ms": ligne.duree_ms,
            "requetes": [_attendu_requete(r) for r in ligne.requetes],
            "omis_requetes": ligne.omis_requetes,
            "noms": {
                "issue": "range" if n.issue is None else str(n.issue),
                "errno": ABSENT_ATTENDU if n.errno is None else n.errno,
                "refs": n.refs,
                "nouvelles": n.nouvelles,
            },
            "prec": prec,
        }
    else:
        d = {
            "version": 1,
            "type": "refus_depart",
            "horodatage": ligne.horodatage,
            "motif": str(ligne.motif),
            "rejet": _absent(ligne.rejet),
            "prec": prec,
        }
    return (
        json.dumps(d, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
    )


# === constantes ================================================================


def test_constantes():
    assert FICHIER == "executant.jsonl"
    assert VERSION == 1
    assert REQUETES_MAX == SECTIONS_MAX == 8
    assert DUREE_MAX_MS == 10**7
    assert ERRNO_MAX == 4095
    assert ABSENT == "-"
    assert ISSUE_RANGEE == "range"
    assert {t.value for t in TypeLigne} == {"releve", "refus_depart"}
    assert {m.value for m in MotifDepart} == {
        "fichier_racines",
        "cle",
        "locale",
        "racine",
        "disjonction",
        "magasin",
    }


def test_absent_et_range_ne_sont_valeur_d_aucune_enumeration():
    # Sinon « - » ou « range » serait ambigu a la relecture.
    for enumeration in (Refus, CategorieErreur, CodeRejet, CodeMagasinNoms):
        assert "-" not in {m.value for m in enumeration}
    assert "range" not in {m.value for m in CodeMagasinNoms}


# === forme exacte d'une ligne ==================================================


def test_ligne_releve_nominale_octet_pour_octet(rep):
    ecrire(rep, _releve())
    attendu = (
        b'{"version":1,"type":"releve","horodatage":"2026-12-03T10:00:00Z",'
        b'"racines_conf":"' + E1.encode() + b'","rapport":"' + E2.encode() + b'",'
        b'"duree_ms":12,"requetes":[{"operation":"stat","racine":"r",'
        b'"cible":"0123456789abcdef","refus":"-","categorie":"-","rejet":"-",'
        b'"causes":[],"erreurs":0,"rendues":1,"omis":0}],"omis_requetes":0,'
        b'"noms":{"issue":"range","errno":"-","refs":0,"nouvelles":0},'
        b'"prec":"' + PREC_INITIAL.encode() + b'"}\n'
    )
    assert (rep / FICHIER).read_bytes() == attendu


def test_ligne_refus_depart_nominale_octet_pour_octet(rep):
    ecrire(rep, _refus_depart(MotifDepart.FICHIER_RACINES, CodeRejet.TAILLE))
    attendu = (
        b'{"version":1,"type":"refus_depart","horodatage":"2026-12-03T10:00:00Z",'
        b'"motif":"fichier_racines","rejet":"taille","prec":"'
        + PREC_INITIAL.encode()
        + b'"}\n'
    )
    assert (rep / FICHIER).read_bytes() == attendu


def _variete():
    return [
        _releve(),
        _refus_depart(),
        _releve(
            requetes=(
                _rr(
                    operation=OperationA0.LISTER,
                    causes=frozenset(CauseTroncature),
                    erreurs=7,
                    rendues=3,
                    omis=4,
                ),
                _rr(
                    cible=None,
                    refus=Refus.ILLISIBLE,
                    rejet=CodeRejet.CLE_DUPLIQUEE,
                    rendues=0,
                ),
                _rr(
                    refus=Refus.CIBLE_INACCESSIBLE,
                    categorie=CategorieErreur.ACCES,
                    rendues=0,
                ),
                _rr(operation=OperationA0.DU, rendues=0, omis=2),
            ),
            omis_requetes=5,
            noms=_noms(issue=CodeMagasinNoms.OCCUPE, errno=11, refs=4, nouvelles=2),
        ),
        _refus_depart(MotifDepart.MAGASIN, None),
        _releve(
            noms=_noms(issue=CodeMagasinNoms.CORROMPU, errno=None, refs=1, nouvelles=1)
        ),
    ]


def test_chaque_ligne_est_la_serialisation_attendue_et_chainee(rep):
    lignes = _variete()
    for ligne in lignes:
        ecrire(rep, ligne)
    lues = _lignes(rep)
    assert len(lues) == len(lignes)
    prec = PREC_INITIAL
    for ligne, lue in zip(lignes, lues, strict=True):
        assert lue == _attendu(ligne, prec)
        assert lue.isascii() and lue.endswith(b"\n") and b" " not in lue
        assert len(lue) <= LIGNE_MAX
        prec = _sha(lue[:-1])
    assert verifier_chaine_executant(rep / FICHIER) == len(lignes)


def test_causes_ecrites_triees_sans_doublon(rep):
    ecrire(rep, _releve(requetes=(_rr(causes=frozenset(CauseTroncature)),)))
    donnees = json.loads(_lignes(rep)[0])
    causes = donnees["requetes"][0]["causes"]
    assert causes == sorted(c.value for c in CauseTroncature)


def test_ecrire_exige_une_ligne_typee_avant_tout(tmp_path):
    # « avant tout » : ni l'echeance invalide ni le repertoire absent ne passent devant.
    for mauvaise in ("x", None, {"version": 1}, _rr(), _noms()):
        with pytest.raises(
            TypeError,
            match="^ligne : une LigneReleve ou une LigneRefusDepart attendue$",
        ):
            ecrire_reel(tmp_path / "absent", mauvaise, echeance=float("nan"))
    assert not (tmp_path / "absent").exists()


# === constructeurs : grammaire, types, coherence ===============================


@pytest.mark.parametrize(
    "champs",
    [
        {"operation": "stat"},
        {"refus": "illisible", "cible": None, "rendues": 0},
        {"categorie": "acces"},
        {"rejet": "json"},
        {"causes": {CauseTroncature.ERREUR}},
        {"causes": [CauseTroncature.ERREUR]},
        {"causes": frozenset({"erreur"})},
    ],
)
def test_resume_requete_mal_type(champs):
    with pytest.raises(TypeError, match="^resume de requete : champ mal type$"):
        _rr(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        {"racine": "R"},
        {"racine": ""},
        {"racine": "a" * 65},
        {"racine": "r/s"},
        {"cible": "0123456789ABCDEF"},
        {"cible": "0123"},
        {"cible": "-"},
        {"cible": ""},
        {"erreurs": -1},
        {"erreurs": COMPTE_MAX + 1},
        {"rendues": COMPTE_MAX + 1},
        {"omis": -1},
    ],
)
def test_resume_requete_hors_grammaire(champs):
    with pytest.raises(ValueError, match="^resume de requete : valeur hors grammaire$"):
        _rr(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        {"racine": b"r"},
        {"cible": b"0123456789abcdef"},
        {"erreurs": 1.0},
        {"rendues": "1"},
        {"omis": None},
    ],
)
def test_resume_requete_non_texte_ou_non_entier_refuse(champs):
    # Le contrat range ces ecarts sous ValueError (« sinon hors grammaire ») ; le banc
    # admet aussi TypeError (champ mal type) : il exige le refus, pas sa famille.
    with pytest.raises((TypeError, ValueError)):
        _rr(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        # sans refus : ni categorie ni rejet
        {"categorie": CategorieErreur.ACCES},
        {"rejet": CodeRejet.JSON},
        # avec refus : causes vides, compteurs nuls
        {
            "refus": Refus.CIBLE_PAS_REPERTOIRE,
            "rendues": 0,
            "causes": frozenset({CauseTroncature.ERREUR}),
        },
        {"refus": Refus.CIBLE_PAS_REPERTOIRE, "rendues": 1},
        {"refus": Refus.CIBLE_PAS_REPERTOIRE, "rendues": 0, "erreurs": 1},
        {"refus": Refus.CIBLE_PAS_REPERTOIRE, "rendues": 0, "omis": 1},
        # categorie ssi cible_inaccessible, jamais fatale
        {
            "refus": Refus.CIBLE_PAS_REPERTOIRE,
            "rendues": 0,
            "categorie": CategorieErreur.ACCES,
        },
        {"refus": Refus.CIBLE_INACCESSIBLE, "rendues": 0},
        {
            "refus": Refus.CIBLE_INACCESSIBLE,
            "rendues": 0,
            "categorie": CategorieErreur.RESSOURCE,
        },
        {
            "refus": Refus.CIBLE_INACCESSIBLE,
            "rendues": 0,
            "categorie": CategorieErreur.INTERNE,
        },
        # rejet seulement avec illisible
        {"refus": Refus.RACINE_INCONNUE, "rendues": 0, "rejet": CodeRejet.JSON},
        {
            "refus": Refus.CIBLE_INACCESSIBLE,
            "rendues": 0,
            "categorie": CategorieErreur.ACCES,
            "rejet": CodeRejet.JSON,
        },
    ],
)
def test_resume_requete_incoherent(champs):
    with pytest.raises(ValueError, match="^resume de requete : champs incoherents$"):
        _rr(**champs)


def test_resume_requete_bornes_admises():
    _rr(racine="a" * 64, erreurs=COMPTE_MAX, rendues=COMPTE_MAX, omis=COMPTE_MAX)
    _rr(cible=None)
    _rr(refus=Refus.ILLISIBLE, cible=None, rendues=0)  # E-1 : rejet facultatif
    _rr(refus=Refus.ILLISIBLE, cible=None, rendues=0, rejet=CodeRejet.TAILLE)
    _rr(refus=Refus.CIBLE_INACCESSIBLE, rendues=0, categorie=CategorieErreur.BOUCLE)


@pytest.mark.parametrize(
    "champs",
    [
        {"issue": "occupe", "errno": 11},
        {"issue": "range"},
    ],
)
def test_resume_noms_mal_type(champs):
    with pytest.raises(TypeError, match="^resume des noms : champ mal type$"):
        _noms(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        {"errno": 1.0, "issue": CodeMagasinNoms.OCCUPE},
        {"errno": "-", "issue": CodeMagasinNoms.OCCUPE},
        {"refs": "1"},
        {"nouvelles": None},
    ],
)
def test_resume_noms_non_entier_refuse(champs):
    with pytest.raises((TypeError, ValueError)):
        _noms(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        {"issue": CodeMagasinNoms.OCCUPE, "errno": ERRNO_MAX + 1},
        {"issue": CodeMagasinNoms.OCCUPE, "errno": -1},
        {"errno": 11},  # errno sans issue
        {"errno": 0},
        {"refs": -1},
        {"refs": COMPTE_MAX + 1},
        {"refs": 1, "nouvelles": 2},
        {"nouvelles": -1},
    ],
)
def test_resume_noms_hors_grammaire(champs):
    with pytest.raises(ValueError, match="^resume des noms : valeur hors grammaire$"):
        _noms(**champs)


def test_resume_noms_bornes_admises():
    _noms(
        issue=CodeMagasinNoms.ECRITURE,
        errno=ERRNO_MAX,
        refs=COMPTE_MAX,
        nouvelles=COMPTE_MAX,
    )
    _noms(issue=CodeMagasinNoms.ECRITURE, errno=0)
    _noms(issue=CodeMagasinNoms.TROP, errno=None)


@pytest.mark.parametrize(
    "champs",
    [
        {"requetes": [_rr()]},
        {"requetes": (object(),)},
        {"noms": None},
        {"noms": (None, None, 0, 0)},
    ],
)
def test_ligne_releve_mal_typee(champs):
    with pytest.raises(TypeError, match="^ligne de releve : champ mal type$"):
        _releve(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        {"horodatage": "2026-12-03 10:00:00"},
        {"horodatage": "2026-12-03T24:00:00Z"},
        {"horodatage": "2026-02-30T10:00:00Z"},
        {"racines_conf": "A" * 64},
        {"racines_conf": "a" * 63},
        {"rapport": "g" * 64},
        {"duree_ms": -1},
        {"duree_ms": DUREE_MAX_MS + 1},
        {"requetes": ()},
        {"requetes": (_rr(),) * (REQUETES_MAX + 1)},
        {"omis_requetes": -1},
        {"omis_requetes": COMPTE_MAX + 1},
    ],
)
def test_ligne_releve_hors_grammaire(champs):
    with pytest.raises(ValueError, match="^ligne de releve : valeur hors grammaire$"):
        _releve(**champs)


def test_ligne_refus_depart_controlee():
    with pytest.raises(TypeError, match="^ligne de refus de depart : champ mal type$"):
        LigneRefusDepart(H, "cle", None)
    with pytest.raises(TypeError, match="^ligne de refus de depart : champ mal type$"):
        LigneRefusDepart(H, MotifDepart.CLE, "json")
    with pytest.raises(
        ValueError, match="^ligne de refus de depart : valeur hors grammaire$"
    ):
        LigneRefusDepart("hier", MotifDepart.CLE, None)


def test_ligne_refus_depart_horodateur_injecte():
    ligne = ligne_refus_depart(MotifDepart.LOCALE, CodeRejet.JSON, horodateur=lambda: H)
    assert ligne == LigneRefusDepart(H, MotifDepart.LOCALE, CodeRejet.JSON)
    assert ligne_refus_depart(MotifDepart.CLE, horodateur=lambda: H).rejet is None


def test_ligne_refus_depart_horodateur_par_defaut_est_utc():
    ligne = ligne_refus_depart(MotifDepart.RACINE)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", ligne.horodatage)


# === ligne_releve =============================================================


def test_ligne_releve_empreintes_et_horodatage_du_rapport():
    rapport = _rapport()
    octets = b"racines root " + SECRET
    ligne = ligne_releve(rapport, octets, 42, [_rr()], _noms())
    assert ligne.horodatage == rapport.releve
    assert ligne.rapport == _sha(serialiser(rapport).encode("ascii"))
    assert ligne.racines_conf == _sha(b"racines root " + SECRET)
    assert ligne.duree_ms == 42
    assert ligne.requetes == (_rr(),)
    assert ligne.omis_requetes == 0
    assert ligne_releve(rapport, octets, 42, (_rr(),), _noms()) == ligne


@pytest.mark.parametrize("n", [1, REQUETES_MAX, REQUETES_MAX + 1, 30])
def test_ligne_releve_garde_les_huit_premieres(n):
    resumes = [_rr(rendues=i) for i in range(n)]
    ligne = ligne_releve(_rapport(), b"", 0, resumes, _noms())
    assert ligne.requetes == tuple(resumes[:REQUETES_MAX])
    assert ligne.omis_requetes == max(0, n - REQUETES_MAX)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("rapport", b""), "ligne de releve : un Rapport et des octets attendus"),
        ((None, b""), "ligne de releve : un Rapport et des octets attendus"),
        ((True, "texte"), "ligne de releve : un Rapport et des octets attendus"),
    ],
)
def test_ligne_releve_exige_rapport_et_octets(args, message):
    rapport, octets = args
    if rapport is True:
        rapport = _rapport()
    with pytest.raises(TypeError, match=f"^{re.escape(message)}$"):
        ligne_releve(rapport, octets, 0, [_rr()], _noms())


@pytest.mark.parametrize("requetes", [{_rr()}, iter([_rr()]), _rr(), None])
def test_ligne_releve_exige_tuple_ou_liste(requetes):
    with pytest.raises(
        TypeError, match="^ligne de releve : un tuple ou une liste de resumes attendu$"
    ):
        ligne_releve(_rapport(), b"", 0, requetes, _noms())


# === resumer ==================================================================


def test_resumer_stat():
    r = resumer(
        Execution(
            _requete("stat", b"a"),
            _stat(
                causes={CauseTroncature.MODIFIE},
                erreurs={CategorieErreur.ACCES: 2, CategorieErreur.IO: 3},
            ),
        ),
        REF,
    )
    assert r == ResumeRequete(
        OperationA0.STAT,
        "r",
        REF,
        None,
        None,
        None,
        frozenset({CauseTroncature.MODIFIE}),
        5,
        1,
        0,
    )


def test_resumer_lister():
    entrees = [EntreeNommee(b"a", _e()), EntreeNommee(b"b", _e())]
    r = resumer(Execution(_requete("lister"), _liste(entrees, omis=4)), None)
    assert (r.operation, r.cible, r.rendues, r.omis, r.erreurs) == (
        OperationA0.LISTER,
        None,
        2,
        4,
        0,
    )


def test_resumer_du():
    r = resumer(Execution(_requete("du", b"d"), _du(omis=9)), REF)
    assert (r.operation, r.rendues, r.omis) == (OperationA0.DU, 0, 9)


def test_resumer_erreurs_mapping_proxy_admis():
    issue = ResultatStat(
        _e(), frozenset(), MappingProxyType({CategorieErreur.AUTRE: 1})
    )
    assert resumer(Execution(_requete("stat"), issue), None).erreurs == 1


@pytest.mark.parametrize(
    ("refus", "attendu"),
    [
        (
            RequeteRefusee(Refus.CIBLE_INACCESSIBLE, CategorieErreur.ACCES),
            (Refus.CIBLE_INACCESSIBLE, CategorieErreur.ACCES, None),
        ),
        (
            RequeteRefusee(Refus.CIBLE_PAS_REPERTOIRE),
            (Refus.CIBLE_PAS_REPERTOIRE, None, None),
        ),
        (
            RequeteRefusee(Refus.RESSOURCE_EPUISEE),
            (Refus.RESSOURCE_EPUISEE, None, None),
        ),
        (
            RequeteRefusee(Refus.ILLISIBLE, None, CodeRejet.JSON),
            (Refus.ILLISIBLE, None, CodeRejet.JSON),
        ),
    ],
)
def test_resumer_refus(refus, attendu):
    r = resumer(Execution(_requete("lister", b"x"), refus), REF)
    assert (r.refus, r.categorie, r.rejet) == attendu
    assert (r.causes, r.erreurs, r.rendues, r.omis) == (frozenset(), 0, 0, 0)
    assert r.cible == REF


def test_resumer_exige_une_execution():
    for mauvaise in (None, "x", (_requete("stat"), _stat())):
        with pytest.raises(TypeError, match="^execution : une Execution attendue$"):
            resumer(mauvaise, None)


def test_resumer_exige_une_requete():
    with pytest.raises(TypeError, match="^execution : une Requete attendue$"):
        resumer(Execution("stat", _stat()), None)


def test_resumer_exige_un_resultat_ou_un_refus():
    for issue in (None, "x", ValueError("x")):
        with pytest.raises(
            TypeError, match="^execution : un resultat ou un refus attendu$"
        ):
            resumer(Execution(_requete("stat"), issue), None)


@pytest.mark.parametrize(
    ("operation", "issue"),
    [("stat", _liste()), ("stat", _du()), ("lister", _stat()), ("du", _liste())],
)
def test_resumer_resultat_d_une_autre_operation(operation, issue):
    with pytest.raises(
        ValueError, match="^execution : resultat d'une autre operation$"
    ):
        resumer(Execution(_requete(operation), issue), None)


@pytest.mark.parametrize(
    "cible", ["", "-", "XYZ", "0123456789ABCDEF", "0" * 15, "0" * 17]
)
def test_resumer_cible_hors_reference(cible):
    with pytest.raises(ValueError, match="^cible : une reference attendue$"):
        resumer(Execution(_requete("stat"), _stat()), cible)


def test_resumer_erreurs_mal_typees():
    for erreurs in (
        OrderedDict({CategorieErreur.ACCES: 1}),
        [(CategorieErreur.ACCES, 1)],
    ):
        issue = ResultatStat(_e(), frozenset(), erreurs)
        with pytest.raises(TypeError, match="^execution : erreurs mal typees$"):
            resumer(Execution(_requete("stat"), issue), None)


@pytest.mark.parametrize(
    "erreurs",
    [
        {CategorieErreur.ACCES: 0},
        {CategorieErreur.ACCES: COMPTE_MAX + 1},
        {CategorieErreur.ACCES: COMPTE_MAX, CategorieErreur.IO: 1},
    ],
)
def test_resumer_erreurs_hors_borne(erreurs):
    with pytest.raises(ValueError, match="^execution : erreurs hors borne$"):
        resumer(Execution(_requete("stat"), _stat(erreurs=erreurs)), None)


def test_resumer_erreurs_total_a_la_borne_admis():
    erreurs = {CategorieErreur.ACCES: COMPTE_MAX - 1, CategorieErreur.IO: 1}
    assert (
        resumer(Execution(_requete("stat"), _stat(erreurs=erreurs)), None).erreurs
        == COMPTE_MAX
    )


@pytest.mark.parametrize("fatale", [CategorieErreur.RESSOURCE, CategorieErreur.INTERNE])
def test_resumer_categorie_non_rapportee_refusee(fatale):
    assert fatale not in CATEGORIES_RAPPORTEES
    with pytest.raises((TypeError, ValueError)):
        resumer(Execution(_requete("stat"), _stat(erreurs={fatale: 1})), None)


# === INV-9 : aucun nom tiers dans la ligne ecrite (fuzz) ======================


def _nom_hostile(rnd):
    octets = [b for b in range(1, 256) if b != 0x2F]
    queue = bytes(rnd.choice(octets) for _ in range(rnd.randrange(0, 40)))
    return SECRET + queue


def _execution_hostile(rnd):
    operation = rnd.choice(["stat", "lister", "du"])
    noms = tuple(_nom_hostile(rnd) for _ in range(rnd.randrange(1, 4)))
    requete = _requete(operation, *noms)
    causes = frozenset(rnd.sample(list(CauseTroncature), rnd.randrange(0, 3)))
    erreurs = {rnd.choice(sorted(CATEGORIES_RAPPORTEES)): rnd.randrange(1, 9)}
    tirage = rnd.random()
    if tirage < 0.25:
        issue = rnd.choice(
            [
                RequeteRefusee(Refus.CIBLE_INACCESSIBLE, CategorieErreur.DISPARUE),
                RequeteRefusee(Refus.CIBLE_PAS_REPERTOIRE),
                RequeteRefusee(Refus.CIBLE_AUTRE_MONTAGE),
            ]
        )
    elif operation == "stat":
        issue = _stat(causes, erreurs)
    elif operation == "lister":
        entrees = sorted({_nom_hostile(rnd) for _ in range(rnd.randrange(0, 6))})
        issue = _liste(
            [EntreeNommee(n, _e()) for n in entrees],
            rnd.randrange(0, 5),
            causes,
            erreurs,
        )
    else:
        issue = _du(rnd.randrange(0, 5), causes, erreurs)
    return Execution(requete, issue), reference(CLE, "r", noms)


def _sans_fuite(octets):
    texte = octets.decode("latin-1")
    assert SECRET not in octets
    return [f for f in _FORMES if f in texte]


@pytest.mark.parametrize("graine", range(12))
def test_inv9_noms_hostiles_jamais_dans_la_ligne(rep, graine):
    rnd = random.Random(graine)
    executions = [_execution_hostile(rnd) for _ in range(rnd.randrange(1, 12))]
    resumes = [resumer(execution, ref) for execution, ref in executions]
    noms = _noms(issue=CodeMagasinNoms.COLLISION, errno=17, refs=3, nouvelles=1)
    ligne = ligne_releve(_rapport(), b"/srv/" + SECRET + b"\n", 5, resumes, noms)
    ecrire(rep, ligne)
    ecrire(rep, ligne_refus_depart(MotifDepart.DISJONCTION, CodeRejet.TYPE))
    contenu = (rep / FICHIER).read_bytes()
    assert _sans_fuite(contenu) == []
    assert str(rep).encode() not in contenu
    assert b"/srv/" not in contenu
    assert verifier_chaine_executant(rep / FICHIER) == 2
    # Ce qui est ecrit pour la cible est sa reference, rien d'autre.
    requetes = json.loads(contenu.splitlines()[0])["requetes"]
    assert [q["cible"] for q in requetes] == [ref for _, ref in executions][
        :REQUETES_MAX
    ]


# === A1 : aucune trace a locales ne restitue un nom tiers ======================


def _cadre_du_banc(cadre):
    return cadre.filename == __file__


def _fuites(e, ignorer=_cadre_du_banc):
    morceaux, vus, pile = [], set(), [e]
    while pile:
        x = pile.pop()
        if x is None or id(x) in vus:
            continue
        vus.add(id(x))
        morceaux += [repr(x), str(x), repr(x.args)]
        te = traceback.TracebackException.from_exception(x, capture_locals=True)
        morceaux += list(te.format_exception_only())
        for cadre in te.stack:
            if not ignorer(cadre):
                morceaux += [cadre.line or "", repr(cadre.locals)]
        pile += [x.__context__, x.__cause__]
    texte = "\n".join(morceaux)
    return [f for f in _FORMES if f in texte]


def _lever(appel, type_):
    with pytest.raises(type_) as info:
        appel()
    return info.value


def test_a1_le_detecteur_voit_une_locale_hors_banc():
    espace = {}
    exec(compile("def f(nom):\n    raise ValueError('x')\n", "<fuite>", "exec"), espace)  # noqa: S102
    e = _lever(lambda: espace["f"](SECRET), ValueError)
    assert _fuites(e) != []
    assert _fuites(e, ignorer=lambda c: True) == []


_REFUS_A1 = {
    "autre_operation": (
        lambda: resumer(
            Execution(
                _requete("stat", SECRET),
                _liste([EntreeNommee(SECRET + b"1", _e())]),
            ),
            None,
        ),
        ValueError,
    ),
    "cible_pas_une_ref": (
        lambda: resumer(
            Execution(_requete("stat", SECRET), _stat()), SECRET.decode("latin-1")
        ),
        ValueError,
    ),
    "erreurs_hors_borne": (
        lambda: resumer(
            Execution(
                _requete("lister", SECRET),
                _liste([EntreeNommee(SECRET, _e())], erreurs={CategorieErreur.IO: 0}),
            ),
            None,
        ),
        ValueError,
    ),
    "erreurs_mal_typees": (
        lambda: resumer(
            Execution(
                _requete("stat", SECRET),
                ResultatStat(_e(), frozenset(), OrderedDict({CategorieErreur.IO: 1})),
            ),
            None,
        ),
        TypeError,
    ),
    "issue_mal_typee": (
        lambda: resumer(Execution(_requete("stat", SECRET), SECRET), None),
        TypeError,
    ),
    "requete_mal_typee": (
        lambda: resumer(Execution(SECRET, _stat()), None),
        TypeError,
    ),
    "pas_une_execution": (lambda: resumer(SECRET, None), TypeError),
    "releve_duree": (
        lambda: ligne_releve(_rapport(), b"/srv/" + SECRET, -1, [_rr()], _noms()),
        ValueError,
    ),
    "releve_rapport": (
        lambda: ligne_releve(SECRET, b"/srv/" + SECRET, 1, [_rr()], _noms()),
        TypeError,
    ),
    "releve_octets_str": (
        lambda: ligne_releve(_rapport(), SECRET.decode("latin-1"), 1, [_rr()], _noms()),
        TypeError,
    ),
    "releve_requetes": (
        lambda: ligne_releve(_rapport(), b"/srv/" + SECRET, 1, {_rr()}, _noms()),
        TypeError,
    ),
    "releve_vide": (
        lambda: ligne_releve(_rapport(), b"/srv/" + SECRET, 1, [], _noms()),
        ValueError,
    ),
    "releve_noms": (
        lambda: ligne_releve(_rapport(), b"/srv/" + SECRET, 1, [_rr()], SECRET),
        TypeError,
    ),
}


@pytest.mark.parametrize("cas", sorted(_REFUS_A1))
def test_a1_aucune_locale_ne_restitue_le_nom(cas):
    appel, type_ = _REFUS_A1[cas]
    e = _lever(appel, type_)
    assert type(e) is type_
    assert _fuites(e) == []


# === garde du pire cas =========================================================


def _pire_valide():
    longue_issue = max(CodeMagasinNoms, key=lambda m: len(m.value))
    requete = _rr(
        operation=max(OperationA0, key=lambda o: len(o.value)),
        racine="a" * 64,
        causes=frozenset(CauseTroncature),
        erreurs=COMPTE_MAX,
        rendues=COMPTE_MAX,
        omis=COMPTE_MAX,
    )
    return _releve(
        duree_ms=DUREE_MAX_MS,
        requetes=(requete,) * REQUETES_MAX,
        omis_requetes=COMPTE_MAX,
        noms=_noms(
            issue=longue_issue, errno=ERRNO_MAX, refs=COMPTE_MAX, nouvelles=COMPTE_MAX
        ),
    )


def _pire_refus_valide():
    longue = max(Refus, key=lambda m: len(m.value))
    requete = _rr(
        racine="a" * 64,
        refus=Refus.ILLISIBLE if longue is Refus.ILLISIBLE else longue,
        categorie=(
            max(CATEGORIES_RAPPORTEES, key=lambda c: len(c.value))
            if longue is Refus.CIBLE_INACCESSIBLE
            else None
        ),
        rendues=0,
    )
    return _releve(requetes=(requete,) * REQUETES_MAX, omis_requetes=COMPTE_MAX)


def test_garde_ligne_borne_le_pire_cas_et_tient_dans_ligne_max(rep):
    borne = garde_ligne()
    assert type(borne) is int
    assert borne <= LIGNE_MAX
    for ligne in (_pire_valide(), _pire_refus_valide()):
        ecrire(rep, ligne)
    for lue in _lignes(rep):
        assert len(lue) - 1 <= borne
        assert len(lue) <= LIGNE_MAX
    assert verifier_chaine_executant(rep / FICHIER) == 2


def test_garde_ligne_refuse_si_ligne_max_trop_petite(monkeypatch):
    monkeypatch.setattr(J, "LIGNE_MAX", garde_ligne() - 1)
    with pytest.raises(AssertionError):
        garde_ligne()


GARDE_A_L_IMPORT = """
import sophia.executant_magasin_noms, sophia.executant_rapport, sophia.executant_requete
import sophia.journal as journal
journal.LIGNE_MAX = int(__import__("sys").argv[1])
try:
    import sophia.executant_journal
except AssertionError:
    print("garde")
else:
    print("importe")
"""


def test_garde_appelee_a_l_import():
    def importer(borne):
        sortie = subprocess.run(
            [sys.executable, "-c", GARDE_A_L_IMPORT, str(borne)],
            capture_output=True,
            timeout=120,
            check=True,
        )
        return sortie.stdout.strip()

    borne = garde_ligne()
    assert importer(borne - 1) == b"garde"
    assert importer(LIGNE_MAX) == b"importe"


# === chaine et verifier_chaine_executant =======================================


def _remplir(rep, n=4):
    for i in range(n):
        ecrire(rep, _releve(duree_ms=i) if i % 2 == 0 else _refus_depart())
    return _lignes(rep)


def _altere(rep, contenu):
    f = _poser(rep, contenu)
    with pytest.raises(JournalAltere) as info:
        verifier_chaine_executant(f)
    assert str(rep) not in str(info.value) + repr(info.value.args)
    return info.value.ligne


def _redump(donnees):
    return json.dumps(donnees, separators=(",", ":")).encode() + b"\n"


def test_fichier_vide_vaut_zero(rep):
    assert verifier_chaine_executant(rep / FICHIER) == 0


def test_chaine_intacte(rep):
    _remplir(rep, 5)
    assert verifier_chaine_executant(rep / FICHIER) == 5


def test_derniere_ligne_tronquee_ou_sans_fin(rep):
    contenu = b"".join(_remplir(rep, 3))
    assert _altere(rep, contenu[:-1]) == 3
    assert _altere(rep, contenu[:-30]) == 3


def test_ligne_supprimee_inseree_permutee(rep):
    lignes = _remplir(rep, 4)
    assert _altere(rep, b"".join(lignes[:1] + lignes[2:])) == 2
    assert _altere(rep, b"".join(lignes[1:])) == 1
    assert _altere(rep, b"".join(lignes[:2] + lignes[1:])) == 3
    assert _altere(rep, b"".join([lignes[0], lignes[2], lignes[1], lignes[3]])) == 2


def test_chaque_octet_modifie_est_detecte(rep):
    lignes = _remplir(rep, 2)
    premiere = lignes[0]
    for i in range(len(premiere) - 1):
        forgee = bytearray(premiere)
        forgee[i] ^= 0x01
        assert _altere(rep, bytes(forgee) + lignes[1]) in (1, 2), i


def test_ligne_forgee_bien_formee_au_milieu_detectee(rep):
    lignes = _remplir(rep, 3)
    donnees = json.loads(lignes[0])
    donnees["duree_ms"] = 999
    assert _altere(rep, _redump(donnees) + b"".join(lignes[1:])) in (1, 2)


def _une_ligne_releve_relue(rep, ligne=None):
    ecrire(
        rep,
        ligne
        or _releve(
            requetes=(
                _rr(
                    causes=frozenset({CauseTroncature.ERREUR, CauseTroncature.PARCOURS})
                ),
            )
        ),
    )
    contenu = (rep / FICHIER).read_bytes()
    return contenu, json.loads(contenu)


def _mutations():
    """(nom, mutation(contenu, donnees) -> octets) : chacune ne casse pas `prec` (ligne
    unique, prec initial) ; seule la conformite au schema ferme peut la refuser."""

    def remplace(cle, valeur):
        def f(_, d):
            d = dict(d)
            d[cle] = valeur
            return _redump(d)

        return f

    def requete(cle, valeur):
        def f(_, d):
            d = json.loads(json.dumps(d))
            d["requetes"][0][cle] = valeur
            return _redump(d)

        return f

    def noms(cle, valeur):
        def f(_, d):
            d = json.loads(json.dumps(d))
            d["noms"][cle] = valeur
            return _redump(d)

        return f

    def sans(cle):
        def f(_, d):
            d = dict(d)
            del d[cle]
            return _redump(d)

        return f

    def en_plus(_, d):
        d = dict(d)
        prec = d.pop("prec")
        d["x"] = 1
        d["prec"] = prec
        return _redump(d)

    def ordre(_, d):
        d = dict(d)
        return _redump({"type": d.pop("type"), **d})

    def prec_pas_en_dernier(_, d):
        d = dict(d)
        return _redump({"prec": d.pop("prec"), **d})

    def espaces(_, d):
        return json.dumps(d).encode() + b"\n"

    def echappement(contenu, _):
        return contenu.replace(b'"releve"', b'"\\u0072eleve"', 1)

    def doublon_de_cle(contenu, _):
        return contenu.replace(b'{"version":1,', b'{"version":1,"version":1,', 1)

    def causes_desordre(_, d):
        d = json.loads(json.dumps(d))
        d["requetes"][0]["causes"] = sorted(d["requetes"][0]["causes"], reverse=True)
        return _redump(d)

    def causes_doublon(_, d):
        d = json.loads(json.dumps(d))
        c = d["requetes"][0]["causes"]
        d["requetes"][0]["causes"] = [c[0], *c]
        return _redump(d)

    def cr_final(contenu, _):
        return contenu[:-1] + b"\r\n"

    return {
        "cle_en_plus": en_plus,
        "ordre": ordre,
        "prec_pas_en_dernier": prec_pas_en_dernier,
        "espaces": espaces,
        "echappement": echappement,
        "doublon_de_cle": doublon_de_cle,
        "causes_desordre": causes_desordre,
        "causes_doublon": causes_doublon,
        "version_true": remplace("version", True),
        "version_2": remplace("version", 2),
        "version_flottant": remplace("version", 1.0),
        "type_inconnu": remplace("type", "debut"),
        "type_refus_depart": remplace("type", "refus_depart"),
        "rejet_null": requete("rejet", None),
        "categorie_null": requete("categorie", None),
        "cible_vide": requete("cible", ""),
        "refus_vide": requete("refus", ""),
        "operation_majuscule": requete("operation", "STAT"),
        "compteur_negatif": requete("omis", -1),
        "compteur_chaine": requete("omis", "0"),
        "issue_range_avec_errno": noms("errno", 11),
        "issue_inconnue": noms("issue", "rangee"),
        "errno_hors_borne": noms("errno", 4096),
        "sans_noms": sans("noms"),
        "sans_rapport": sans("rapport"),
        "duree_hors_borne": remplace("duree_ms", DUREE_MAX_MS + 1),
        "horodatage_libre": remplace("horodatage", "maintenant"),
        "prec_autre": remplace("prec", "1" * 64),
        "cr_final": cr_final,
    }


@pytest.mark.parametrize("mutation", sorted(_mutations()))
def test_ligne_non_conforme_refusee_a_la_relecture(rep, mutation):
    contenu, donnees = _une_ligne_releve_relue(rep)
    forgee = _mutations()[mutation](contenu, donnees)
    assert forgee != contenu
    assert _altere(rep, forgee) == 1


def test_prec_majuscule_sur_la_deuxieme_ligne(rep):
    lignes = _remplir(rep, 2)
    donnees = json.loads(lignes[1])
    assert donnees["prec"] != donnees["prec"].upper()
    donnees["prec"] = donnees["prec"].upper()
    assert _altere(rep, lignes[0] + _redump(donnees)) == 2


@pytest.mark.parametrize(
    ("cle", "valeur"),
    [("motif", "inconnu"), ("rejet", None), ("rejet", "-x"), ("motif", "-")],
)
def test_refus_depart_non_conforme_refuse(rep, cle, valeur):
    ecrire(rep, _refus_depart())
    donnees = json.loads(_lignes(rep)[0])
    donnees[cle] = valeur
    assert _altere(rep, _redump(donnees)) == 1


def test_ligne_trop_longue_refusee(rep):
    assert _altere(rep, b"{" + b" " * LIGNE_MAX + b"}\n") == 1


@pytest.mark.parametrize("parasite", [b"\n", b"{}\n", b"null\n", b"\xff\n", b"[]\n"])
def test_ligne_parasite_refusee(rep, parasite):
    lignes = _remplir(rep, 2)
    assert _altere(rep, lignes[0] + parasite + lignes[1]) == 2


def test_verifier_refuse_lien(tmp_path, rep):
    _remplir(rep, 1)
    lien = tmp_path / "lien"
    lien.symlink_to(rep / FICHIER)
    with pytest.raises(OSError):
        verifier_chaine_executant(lien)


def test_verifier_fifo_vaut_ligne_zero_sans_bloquer(tmp_path):
    tube = tmp_path / "tube"
    os.mkfifo(tube, 0o600)
    issue = []

    def tenter():
        try:
            issue.append(verifier_chaine_executant(tube))
        except JournalAltere as e:
            issue.append(("altere", e.ligne))
        except BaseException as e:  # noqa: BLE001 - rapporte au banc
            issue.append(repr(e))

    fil = threading.Thread(target=tenter, daemon=True)
    fil.start()
    fil.join(timeout=30)
    assert issue == [("altere", 0)], "bloque sur une FIFO ou ne la refuse pas"


def test_verifier_repertoire_vaut_ligne_zero(tmp_path):
    # Contrat : « JournalAltere(n) (0 = non regulier) ; OSError a l'ouverture ». Un
    # repertoire s'ouvre (O_RDONLY) : il est non regulier, pas refuse a l'ouverture.
    repertoire = tmp_path / "rep"
    repertoire.mkdir()
    with pytest.raises(JournalAltere) as info:
        verifier_chaine_executant(repertoire)
    assert info.value.ligne == 0


# === ouverture refusee : rien ecrit, rien cree ==================================


# Grammaire fermee du message (contrat, revision 1) : `<etat> (<cause>)` ou
# `<etat> (<cause>, errno <n>)` ; cause dans `CauseIndisponible`, etat `inaccessible`
# ssi cause dans `CAUSES_INACCESSIBLE`, `n` entier decimal de 0 a `ERRNO_MAX`.
MESSAGE_INDISPONIBLE = re.compile(
    r"journal de l'executant (inaccessible|non ecrit) "
    r"\(([a-z_]+)(?:, errno (0|[1-9][0-9]*))?\)",
    re.ASCII,
)
C = CauseIndisponible
# Ce qu'une `OSError` injectee porte et que le message ne doit jamais restituer.
SECRET_OS = "strerror-secret-K3"
CHEMIN_OS = "/chemin/secret-K3"
UN_ERRNO = object()  # un errno attendu, de valeur non fixee par le banc
ERRNO_LIBRE = object()  # errno controle par l'appelant


def _erreur_os(numero):
    return OSError(numero, SECRET_OS, CHEMIN_OS)


def _lire_message(message):
    """`(cause, errno)` d'un message de `JournalIndisponible` hors `occupe` ; echoue
    hors de la grammaire fermee."""
    m = MESSAGE_INDISPONIBLE.fullmatch(message)
    assert m, message
    etat, valeur, numero = m.groups()
    assert valeur in {c.value for c in CauseIndisponible}, message
    cause = CauseIndisponible(valeur)
    assert (etat == "inaccessible") == (cause in CAUSES_INACCESSIBLE), message
    if numero is not None:
        numero = int(numero)
        assert numero <= ERRNO_MAX, message
    return cause, numero


def _sans_trace(erreur, chemin=None):
    """Ni chainage (leve hors `except`), ni texte de l'`OSError`, ni chemin."""
    assert erreur.__context__ is None
    assert erreur.__cause__ is None
    texte = str(erreur) + repr(erreur.args)
    assert SECRET_OS not in texte
    assert CHEMIN_OS not in texte
    if chemin is not None:
        assert str(chemin) not in texte


def _indisponible(appel, cause, errno=None, *, chemin=None):
    """`appel` leve `JournalIndisponible` : `cause` (une cause, un ensemble admis, ou
    le motif de `occupe`) et `errno` exact (`None` : sans errno ; `UN_ERRNO`)."""
    with pytest.raises(JournalIndisponible) as info:
        appel()
    e = info.value
    _sans_trace(e, chemin)
    if isinstance(cause, re.Pattern):
        assert cause.fullmatch(str(e)), str(e)
        return e
    lue, numero = _lire_message(str(e))
    admises = cause if isinstance(cause, (set, frozenset)) else {cause}
    assert lue in admises, str(e)
    if errno is UN_ERRNO:
        assert numero is not None, str(e)
    elif errno is not ERRNO_LIBRE:
        assert numero == errno, str(e)
    return e


def _refuse_ecrire_et_controler(rep, cause, errno=None, **kw):
    f = rep / FICHIER
    avant = None
    if f.is_file() and not f.is_symlink():
        mode = stat.S_IMODE(f.stat().st_mode)
        f.chmod(0o600)
        avant = f.read_bytes()
        f.chmod(mode)
    _indisponible(lambda: ecrire(rep, _releve(), **kw), cause, errno, chemin=rep)
    _indisponible(lambda: controle(rep, **kw), cause, errno, chemin=rep)
    if avant is not None:
        f.chmod(0o600)
        assert f.read_bytes() == avant


def test_repertoire_absent_refuse_et_non_cree(tmp_path):
    absent = tmp_path / "absent"
    _indisponible(lambda: ecrire(absent, _releve()), C.OUVERTURE, errnos.ENOENT)
    _indisponible(lambda: controle(absent), C.OUVERTURE, errnos.ENOENT)
    assert not absent.exists()


def test_fichier_absent_refuse_et_non_cree(rep):
    (rep / FICHIER).unlink()
    _refuse_ecrire_et_controler(rep, C.OUVERTURE, errnos.ENOENT)
    assert not (rep / FICHIER).exists()
    assert os.listdir(rep) == []


def test_repertoire_lien_refuse(tmp_path, rep):
    lien = tmp_path / "lien"
    lien.symlink_to(rep)
    # O_NOFOLLOW sur un lien : ELOOP (open(2)) ; avec O_DIRECTORY, Linux rend
    # ENOTDIR (mesure le 2026-12-04, Fedora 44). L'un ou l'autre, jamais sans errno.
    for appel in (lambda: ecrire(lien, _releve()), lambda: controle(lien)):
        e = _indisponible(appel, C.OUVERTURE, ERRNO_LIBRE, chemin=tmp_path)
        assert _lire_message(str(e))[1] in (errnos.ELOOP, errnos.ENOTDIR), str(e)
    assert (rep / FICHIER).read_bytes() == b""


def test_journal_lien_refuse(tmp_path, rep):
    ailleurs = tmp_path / "ailleurs.jsonl"
    ailleurs.write_bytes(b"")
    ailleurs.chmod(0o600)
    (rep / FICHIER).unlink()
    (rep / FICHIER).symlink_to(ailleurs)
    _refuse_ecrire_et_controler(rep, C.OUVERTURE, errnos.ELOOP)
    assert ailleurs.read_bytes() == b""


def test_journal_lien_pendant_refuse_sans_creer(tmp_path, rep):
    (rep / FICHIER).unlink()
    (rep / FICHIER).symlink_to(tmp_path / "cree_par_lien")
    _refuse_ecrire_et_controler(rep, C.OUVERTURE, errnos.ELOOP)
    assert not (tmp_path / "cree_par_lien").exists()


@pytest.mark.parametrize("fonction", ["ecrire", "controler"])
def test_journal_fifo_refuse_sans_bloquer(rep, fonction):
    (rep / FICHIER).unlink()
    os.mkfifo(rep / FICHIER, 0o600)
    issue = []
    appel = (
        (lambda: ecrire(rep, _releve()))
        if fonction == "ecrire"
        else (lambda: controle(rep))
    )

    def tenter():
        try:
            appel()
            issue.append("accepte")
        except JournalIndisponible as e:
            refus = _lire_message(str(e)) == (C.FICHIER, None)
            issue.append("refuse" if refus else str(e))
        except BaseException as e:  # noqa: BLE001 - rapporte au banc
            issue.append(repr(e))

    fil = threading.Thread(target=tenter, daemon=True)
    fil.start()
    fil.join(timeout=30)
    assert issue == ["refuse"], "bloque sur une FIFO ou l'accepte"


def test_journal_repertoire_refuse(rep):
    (rep / FICHIER).unlink()
    (rep / FICHIER).mkdir(mode=0o700)
    _refuse_ecrire_et_controler(rep, C.OUVERTURE, errnos.EISDIR)


# 0o400 / 0o200 : l'ouverture en lecture-ecriture echoue (EACCES) hors root ; root
# l'ouvre et le mode refuse le fichier.
_EACCES = (C.FICHIER, None) if os.geteuid() == 0 else (C.OUVERTURE, errnos.EACCES)


@pytest.mark.parametrize(
    ("mode", "attendu"),
    [
        (0o640, (C.FICHIER, None)),
        (0o644, (C.FICHIER, None)),
        (0o620, (C.FICHIER, None)),
        (0o602, (C.FICHIER, None)),
        (0o700, (C.FICHIER, None)),
        (0o400, _EACCES),
        (0o200, _EACCES),
        (0o4600, (C.FICHIER, None)),
    ],
)
def test_journal_mal_protege_refuse(rep, mode, attendu):
    _remplir(rep, 1)
    (rep / FICHIER).chmod(mode)
    _refuse_ecrire_et_controler(rep, *attendu)


def test_journal_a_plusieurs_liens_refuse(tmp_path, rep):
    _remplir(rep, 1)
    os.link(rep / FICHIER, tmp_path / "copie")
    _refuse_ecrire_et_controler(rep, C.FICHIER)


@pytest.mark.parametrize("mode", [0o750, 0o755, 0o711, 0o701, 0o770])
def test_repertoire_non_0700_refuse(rep, mode):
    rep.chmod(mode)
    try:
        _refuse_ecrire_et_controler(rep, C.REPERTOIRE)
    finally:
        rep.chmod(0o700)


def test_sans_append_refuse(rep):
    _refuse_ecrire_et_controler(rep, C.APPEND, lire_attributs=sans_append)


def test_lecture_reelle_des_attributs_sans_append_refuse(rep):
    # tmp_path ne porte pas +a : la lecture reelle (defaut) doit refuser, `append`
    # (sans errno) ou `attributs` (l'ioctl refuse par le systeme de fichiers : errno).
    for appel in (
        lambda: ecrire_reel(rep, _releve(), echeance=_echeance()),
        lambda: controler(rep, echeance=_echeance()),
    ):
        e = _indisponible(appel, {C.APPEND, C.ATTRIBUTS}, ERRNO_LIBRE)
        cause, numero = _lire_message(str(e))
        assert (numero is None) == (cause is C.APPEND), str(e)
    assert (rep / FICHIER).read_bytes() == b""


@pytest.mark.parametrize(
    ("erreur", "numero"), [(_erreur_os(25), 25), (ValueError(SECRET_OS), None)]
)
def test_lecture_des_attributs_en_echec_refuse(rep, erreur, numero):
    def lire(descripteur):
        raise erreur

    fds = _fds()
    _refuse_ecrire_et_controler(rep, C.ATTRIBUTS, numero, lire_attributs=lire)
    assert _fds() == fds


def test_autre_exception_de_lire_attributs_traverse_et_ferme(rep):
    class Panne(Exception):
        pass

    def lire(descripteur):
        raise Panne

    fds = _fds()
    with pytest.raises(Panne):
        ecrire(rep, _releve(), lire_attributs=lire)
    with pytest.raises(Panne):
        controle(rep, lire_attributs=lire)
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == b""


@pytest.mark.skipif(os.geteuid() != 0, reason="un autre uid ne se pose que par root")
def test_journal_a_un_autre_uid_refuse(rep):
    os.chown(rep / FICHIER, 65534, -1)
    _refuse_ecrire_et_controler(rep)


# === queue non conforme : rien ecrit ============================================


@pytest.mark.parametrize(
    "queue",
    [
        b"pas du json\n",
        b"{}\n",
        b'{"version":1}',
        b"\n",
    ],
)
def test_queue_non_conforme_rien_ecrit(rep, queue):
    lignes = _remplir(rep, 2)
    contenu = b"".join(lignes) + queue
    _poser(rep, contenu)
    _refuse_ecrire_et_controler(rep, C.QUEUE)
    assert (rep / FICHIER).read_bytes() == contenu


def test_queue_tronquee_rien_ecrit(rep):
    contenu = b"".join(_remplir(rep, 2))[:-5]
    _poser(rep, contenu)
    _refuse_ecrire_et_controler(rep, C.QUEUE)
    assert (rep / FICHIER).read_bytes() == contenu


def test_queue_forgee_bien_formee_mais_reserialisee_differemment(rep):
    lignes = _remplir(rep, 2)
    donnees = json.loads(lignes[1])
    forgee = json.dumps(donnees).encode() + b"\n"  # espaces
    contenu = lignes[0] + forgee
    _poser(rep, contenu)
    _refuse_ecrire_et_controler(rep, C.QUEUE)
    assert (rep / FICHIER).read_bytes() == contenu


def test_queue_trop_longue_rien_ecrit(rep):
    contenu = b"x" * (LIGNE_MAX + 10) + b"\n"
    _poser(rep, contenu)
    _refuse_ecrire_et_controler(rep, C.QUEUE)
    assert (rep / FICHIER).read_bytes() == contenu


def test_ecrire_prolonge_une_queue_valide_d_un_autre_ecrit(rep):
    # La queue relue fixe `prec` : un fichier deja ecrit se prolonge sans rupture.
    lignes = _remplir(rep, 3)
    ecrire(rep, _refus_depart())
    nouvelles = _lignes(rep)
    assert nouvelles[:3] == lignes
    assert json.loads(nouvelles[3])["prec"] == _sha(lignes[2][:-1])


# === controler : rien ecrit =====================================================


def test_controler_n_ecrit_rien(rep):
    controle(rep)
    assert (rep / FICHIER).read_bytes() == b""
    _remplir(rep, 3)
    avant = (rep / FICHIER).read_bytes()
    mtime = (rep / FICHIER).stat().st_mtime_ns
    assert controle(rep) is None
    assert (rep / FICHIER).read_bytes() == avant
    assert (rep / FICHIER).stat().st_mtime_ns == mtime
    assert sorted(os.listdir(rep)) == [FICHIER]


# === echeance ===================================================================


@pytest.mark.parametrize("echeance", ["1", None, b"1", [1], True, False])
def test_echeance_non_nombre(tmp_path, echeance):
    with pytest.raises(TypeError, match="^echeance : un nombre attendu$"):
        ecrire_reel(tmp_path / "absent", _releve(), echeance=echeance)
    with pytest.raises(TypeError, match="^echeance : un nombre attendu$"):
        controler(tmp_path / "absent", echeance=echeance)


@pytest.mark.parametrize(
    "echeance", [float("nan"), float("inf"), float("-inf"), 10**400, -(10**400)]
)
def test_echeance_non_finie_rien_ouvert(tmp_path, echeance):
    # Repertoire absent : si l'echeance n'etait pas controlee d'abord, ce serait
    # JournalIndisponible.
    with pytest.raises(ValueError, match="^echeance : un nombre fini attendu$"):
        ecrire_reel(tmp_path / "absent", _releve(), echeance=echeance)
    with pytest.raises(ValueError, match="^echeance : un nombre fini attendu$"):
        controler(tmp_path / "absent", echeance=echeance)


def test_echeance_entiere_admise(rep):
    ecrire_reel(
        rep, _releve(), echeance=int(time.monotonic()) + 60, lire_attributs=avec_append
    )
    assert verifier_chaine_executant(rep / FICHIER) == 1


def test_echeance_passee_un_essai_a_lieu(rep):
    ecrire(rep, _releve(), echeance=time.monotonic() - 100)
    controle(rep, echeance=time.monotonic() - 100)
    assert verifier_chaine_executant(rep / FICHIER) == 1


def test_horloge_nan_verrou_libre_un_essai_a_lieu(rep):
    ecrire(rep, _releve(), echeance=0.0, horloge=lambda: float("nan"))
    assert verifier_chaine_executant(rep / FICHIER) == 1


def test_horloge_en_panne_traverse_et_ferme(rep):
    class Panne(Exception):
        pass

    def horloge():
        raise Panne

    fds = _fds()
    tenu = _tenir_verrou(rep)
    try:
        with pytest.raises(Panne):
            ecrire(rep, _releve(), horloge=horloge)
    finally:
        os.close(tenu)
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == b""


# === verrou tenu : JournalIndisponible dans l'echeance ==========================

MESSAGE_OCCUPE = re.compile(r"journal de l'executant occupe")


def _tenir_verrou(rep):
    """Une autre description de fichier qui tient le flock (meme effet qu'un autre
    processus pour flock(2))."""
    descripteur = os.open(rep / FICHIER, os.O_RDONLY | os.O_CLOEXEC)
    fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return descripteur


class HorlogeFactice:
    """Avance d'un pas a chaque lecture ; refuse d'etre lue sans fin (garde du banc
    contre une attente qui ne se bornerait pas)."""

    def __init__(self, pas=1.0, limite=10_000, a_chaque=None):
        self.t = 0.0
        self.pas = pas
        self.lectures = 0
        self.limite = limite
        self.a_chaque = a_chaque

    def __call__(self):
        self.lectures += 1
        if self.lectures > self.limite:
            raise RuntimeError("attente sans borne")
        if self.a_chaque is not None:
            self.a_chaque(self.lectures)
        self.t += self.pas
        return self.t


@pytest.mark.parametrize("fonction", ["ecrire", "controler"])
def test_verrou_tenu_occupe_a_l_echeance_horloge_factice(rep, fonction):
    fds = _fds()
    tenu = _tenir_verrou(rep)
    horloge = HorlogeFactice(pas=1.0)
    try:
        if fonction == "ecrire":
            _indisponible(
                lambda: ecrire(rep, _releve(), echeance=5.0, horloge=horloge),
                MESSAGE_OCCUPE,
            )
        else:
            _indisponible(
                lambda: controle(rep, echeance=5.0, horloge=horloge), MESSAGE_OCCUPE
            )
    finally:
        os.close(tenu)
    assert 1 <= horloge.lectures <= 20
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == b""


def test_verrou_tenu_horloge_nan_occupe_sans_attente_infinie(rep):
    tenu = _tenir_verrou(rep)
    horloge = HorlogeFactice(pas=float("nan"))
    try:
        _indisponible(
            lambda: ecrire(rep, _releve(), echeance=5.0, horloge=horloge),
            MESSAGE_OCCUPE,
        )
    finally:
        os.close(tenu)
    assert horloge.lectures <= 20


def test_verrou_libere_pendant_l_attente_est_pris(rep):
    tenu = [_tenir_verrou(rep)]

    def liberer(lecture):
        if lecture == 3 and tenu:
            os.close(tenu.pop())

    horloge = HorlogeFactice(pas=0.0, limite=100_000, a_chaque=liberer)
    try:
        ecrire(rep, _releve(), echeance=1.0, horloge=horloge)
    finally:
        for d in tenu:
            os.close(d)
    assert verifier_chaine_executant(rep / FICHIER) == 1


def test_verrou_tenu_borne_reelle_mesuree(rep):
    # Horloge reelle : l'attente va jusqu'a l'echeance (pas d'abandon precoce) et
    # n'y reste pas (marge large pour une machine chargee).
    attente = 0.3
    tenu = _tenir_verrou(rep)
    try:
        debut = time.monotonic()
        _indisponible(
            lambda: ecrire(rep, _releve(), echeance=debut + attente), MESSAGE_OCCUPE
        )
        duree = time.monotonic() - debut
    finally:
        os.close(tenu)
    assert duree >= attente
    assert duree < attente + 10.0
    assert (rep / FICHIER).read_bytes() == b""


DETENTEUR = """
import fcntl, os, sys
d = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(d, fcntl.LOCK_EX)
sys.stdout.write("tenu\\n")
sys.stdout.flush()
sys.stdin.read()
"""


def test_verrou_tenu_par_un_autre_processus(rep):
    detenteur = subprocess.Popen(
        [sys.executable, "-c", DETENTEUR, str(rep / FICHIER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert detenteur.stdout.readline() == b"tenu\n"
        debut = time.monotonic()
        _indisponible(
            lambda: ecrire(rep, _releve(), echeance=debut + 0.2), MESSAGE_OCCUPE
        )
        _indisponible(
            lambda: controle(rep, echeance=time.monotonic() + 0.2), MESSAGE_OCCUPE
        )
        assert time.monotonic() - debut < 0.4 + 10.0
        assert (rep / FICHIER).read_bytes() == b""
        detenteur.stdin.close()
        assert detenteur.wait(timeout=60) == 0
    finally:
        if detenteur.poll() is None:
            detenteur.kill()
            detenteur.wait()
    ecrire(rep, _releve())
    assert verifier_chaine_executant(rep / FICHIER) == 1


# === pannes d'ecriture : non ecrit ==============================================


class _OsEnPanne:
    """`os` du module, sauf les appels remplaces (injection de panne)."""

    def __init__(self, **remplacements):
        self._remplacements = remplacements

    def __getattr__(self, nom):
        if nom in self._remplacements:
            return self._remplacements[nom]
        return getattr(os, nom)


def test_write_partiel_non_ecrit(rep, monkeypatch):
    def write(descripteur, donnees):
        return os.write(descripteur, bytes(donnees)[:10])

    monkeypatch.setattr(J, "os", _OsEnPanne(write=write))
    fds = _fds()
    _indisponible(lambda: ecrire(rep, _releve()), C.PARTIELLE)
    assert _fds() == fds


def test_fsync_en_echec_non_ecrit(rep, monkeypatch):
    def fsync(descripteur):
        raise _erreur_os(5)

    monkeypatch.setattr(J, "os", _OsEnPanne(fsync=fsync))
    fds = _fds()
    _indisponible(lambda: ecrire(rep, _releve()), C.FSYNC, 5)
    assert _fds() == fds


def test_write_en_echec_non_ecrit(rep, monkeypatch):
    def write(descripteur, donnees):
        raise _erreur_os(28)

    monkeypatch.setattr(J, "os", _OsEnPanne(write=write))
    _indisponible(lambda: ecrire(rep, _releve()), C.ECRITURE, 28)
    monkeypatch.undo()
    assert (rep / FICHIER).read_bytes() == b""


# === ecrivains simultanes (processus) ===========================================

ECRIVAINS = 12
PAR_ECRIVAIN = 5

ECRIVAIN = """
import sys, time
from pathlib import Path
from sophia.executant_journal import LigneReleve, ResumeNoms, ResumeRequete, ecrire
from sophia.executant_requete import OperationA0
from sophia.journal import FS_APPEND_FL

numero = int(sys.argv[2])
sys.stdout.write("pret\\n")
sys.stdout.flush()
sys.stdin.read()
for i in range(int(sys.argv[3])):
    ligne = LigneReleve(
        "2026-12-03T10:00:00Z", "a" * 64, "b" * 64, numero * 1000 + i,
        (ResumeRequete(OperationA0.STAT, "r", None, None, None, None, frozenset(), 0, 1, 0),),
        0, ResumeNoms(None, None, 0, 0),
    )
    ecrire(Path(sys.argv[1]), ligne, echeance=time.monotonic() + 120,
           lire_attributs=lambda descripteur: FS_APPEND_FL)
"""


def test_ecrivains_simultanes_en_processus(rep):
    # Chaque ecrivain se declare pret puis attend la fermeture de stdin : les
    # fermetures partent en rafale, les ecritures se chevauchent sans temporisation.
    processus = [
        subprocess.Popen(
            [sys.executable, "-c", ECRIVAIN, str(rep), str(n), str(PAR_ECRIVAIN)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n in range(ECRIVAINS)
    ]
    try:
        for p in processus:
            assert p.stdout.readline() == b"pret\n"
        for p in processus:
            p.stdin.close()
        for p in processus:
            _, erreur = p.communicate(timeout=180)
            assert p.returncode == 0, erreur.decode(errors="replace")[-400:]
    finally:
        for p in processus:
            if p.poll() is None:
                p.kill()
                p.wait()
    total = ECRIVAINS * PAR_ECRIVAIN
    assert verifier_chaine_executant(rep / FICHIER) == total
    vus = sorted(json.loads(ligne)["duree_ms"] for ligne in _lignes(rep))
    assert vus == sorted(
        n * 1000 + i for n in range(ECRIVAINS) for i in range(PAR_ECRIVAIN)
    )
    assert stat.S_IMODE((rep / FICHIER).stat().st_mode) == 0o600


# === revision 1 (K1-K6, causes fermees, _REFUS_DE_CONSTRUCTEUR, RN-5) ==========
#
# Ecrit depuis « I-1c — contrat, revision 1 (implementeur) » du registre. Les pannes
# sont choisies par la nature du descripteur (repertoire ou fichier regulier) et par
# la prise du verrou, pas par l'ordre des appels.


class _ModuleEnPanne:
    """Un module importe par le code sous test, sauf les noms remplaces."""

    def __init__(self, module, **remplacements):
        self._module = module
        self._remplacements = remplacements

    def __getattr__(self, nom):
        if nom in self._remplacements:
            return self._remplacements[nom]
        return getattr(self._module, nom)


def _mode(descripteur):
    return os.fstat(descripteur).st_mode


def test_causes_fermees_selon_le_contrat():
    assert {c.value for c in CauseIndisponible} == {
        "ouverture",
        "repertoire",
        "fichier",
        "attributs",
        "append",
        "verrou",
        "lecture",
        "queue",
        "ligne",
        "ecriture",
        "partielle",
        "fsync",
        "fermeture",
    }
    assert type(CAUSES_INACCESSIBLE) is frozenset
    assert CAUSES_INACCESSIBLE == {
        C.OUVERTURE,
        C.REPERTOIRE,
        C.FICHIER,
        C.ATTRIBUTS,
        C.APPEND,
    }


# --- K3 : chaque cause atteinte par injection ----------------------------------


class _Scene:
    """Installe une panne ; `verrou["pris"]` dit si le flock a ete obtenu."""

    def __init__(self, monkeypatch, rep):
        self.mp = monkeypatch
        self.rep = rep
        self.verrou = {"pris": False}
        self.os = {}
        self.fcntl = {}

    def installer(self):
        def flock(descripteur, operation):
            if "flock" in self.fcntl:
                return self.fcntl["flock"](descripteur, operation)
            fcntl.flock(descripteur, operation)
            if operation & fcntl.LOCK_EX:
                self.verrou["pris"] = True
            return None

        ouvrir = self.os.get("open", os.open)

        def open_(*a, **kw):
            # Un nouvel acces commence sans verrou (le precedent est ferme).
            self.verrou["pris"] = False
            return ouvrir(*a, **kw)

        self.mp.setattr(J, "fcntl", _ModuleEnPanne(fcntl, flock=flock))
        self.mp.setattr(J, "os", _ModuleEnPanne(os, **{**self.os, "open": open_}))


def _s_open_repertoire(sc):
    def open_(chemin, drapeaux, *a, **kw):
        if os.fspath(chemin) == os.fspath(sc.rep):
            raise _erreur_os(5)
        return os.open(chemin, drapeaux, *a, **kw)

    sc.os["open"] = open_
    return C.OUVERTURE, 5, True


def _s_open_fichier(sc):
    def open_(chemin, drapeaux, *a, **kw):
        if os.fspath(chemin).endswith(FICHIER):
            raise _erreur_os(13)
        return os.open(chemin, drapeaux, *a, **kw)

    sc.os["open"] = open_
    return C.OUVERTURE, 13, True


def _s_fstat(predicat, cause, numero):
    def scene(sc):
        def fstat(descripteur):
            if predicat(_mode(descripteur), sc.verrou["pris"]):
                raise _erreur_os(numero)
            return os.fstat(descripteur)

        sc.os["fstat"] = fstat
        return cause, numero, True

    return scene


def _s_close(predicat, cause, numero):
    def scene(sc):
        def close(descripteur):
            touche = predicat(_mode(descripteur))
            os.close(descripteur)  # ferme vraiment : aucune fuite due au banc
            if touche:
                raise _erreur_os(numero)

        sc.os["close"] = close
        return cause, numero, True

    return scene


def _s_repertoire(sc):
    sc.rep.chmod(0o750)
    return C.REPERTOIRE, None, True


def _s_fichier(sc):
    os.link(sc.rep / FICHIER, sc.rep.parent / "second_lien")
    return C.FICHIER, None, True


def _s_attributs(sc):
    def lire(descripteur):
        raise _erreur_os(25)

    sc.lire = lire
    return C.ATTRIBUTS, 25, True


def _s_append(sc):
    sc.lire = sans_append
    return C.APPEND, None, True


def _s_flock(sc):
    def flock(descripteur, operation):
        raise _erreur_os(errnos.ENOLCK)

    sc.fcntl["flock"] = flock
    return C.VERROU, errnos.ENOLCK, True


def _s_horloge(erreur, numero):
    def scene(sc):
        sc.tenu = _tenir_verrou(sc.rep)

        def horloge():
            raise erreur

        sc.horloge = horloge
        return C.VERROU, numero, True

    return scene


def _s_pread(sc):
    def pread(*a):
        raise _erreur_os(5)

    sc.os["pread"] = pread
    return C.LECTURE, 5, True


def _s_queue(sc):
    f = sc.rep / FICHIER
    _poser(sc.rep, f.read_bytes() + b'{"version":1}\n')
    return C.QUEUE, None, True


def _s_ligne(sc):
    # Inatteignable sous `garde_ligne` : la borne est abaissee, fichier vide (la
    # queue n'est alors pas relue).
    _poser(sc.rep, b"")
    sc.mp.setattr(J, "LIGNE_MAX", 100)
    return C.LIGNE, None, False


def _s_write(sc):
    def write(descripteur, donnees):
        raise _erreur_os(28)

    sc.os["write"] = write
    return C.ECRITURE, 28, False


def _s_partielle(sc):
    def write(descripteur, donnees):
        return os.write(descripteur, bytes(donnees)[:10])

    sc.os["write"] = write
    return C.PARTIELLE, None, False


def _s_fsync(sc):
    def fsync(descripteur):
        raise _erreur_os(5)

    sc.os["fsync"] = fsync
    return C.FSYNC, 5, False


_SCENES = {
    "ouverture-open-repertoire": _s_open_repertoire,
    "ouverture-open-fichier": _s_open_fichier,
    "ouverture-fstat-repertoire": _s_fstat(
        lambda mode, pris: stat.S_ISDIR(mode), C.OUVERTURE, 5
    ),
    "ouverture-fstat-fichier": _s_fstat(
        lambda mode, pris: stat.S_ISREG(mode) and not pris, C.OUVERTURE, 5
    ),
    "ouverture-close-repertoire": _s_close(stat.S_ISDIR, C.OUVERTURE, errnos.EBADF),
    "repertoire": _s_repertoire,
    "fichier": _s_fichier,
    "attributs": _s_attributs,
    "append": _s_append,
    "verrou-flock": _s_flock,
    "verrou-horloge-oserror": _s_horloge(_erreur_os(5), 5),
    "verrou-horloge-valueerror": _s_horloge(ValueError(SECRET_OS), None),
    "lecture-fstat": _s_fstat(
        lambda mode, pris: stat.S_ISREG(mode) and pris, C.LECTURE, 5
    ),
    "lecture-pread": _s_pread,
    "queue": _s_queue,
    "ligne": _s_ligne,
    "ecriture": _s_write,
    "partielle": _s_partielle,
    "fsync": _s_fsync,
    "fermeture": _s_close(stat.S_ISREG, C.FERMETURE, 5),
}


def test_chaque_cause_a_sa_scene():
    causes = set()
    for nom in _SCENES:
        causes.add(C(nom.split("-")[0]))
    assert causes == set(CauseIndisponible)


@pytest.mark.parametrize("nom", sorted(_SCENES))
def test_chaque_cause_atteinte_message_ferme_sans_fuite(rep, monkeypatch, nom):
    ecrire(rep, _releve())  # une queue a relire (lecture, pread)
    avant = (rep / FICHIER).read_bytes()
    fds = _fds()
    sc = _Scene(monkeypatch, rep)
    sc.lire = avec_append
    sc.horloge = None
    sc.tenu = None
    cause, numero, controlable = _SCENES[nom](sc)
    assert nom.split("-")[0] == cause.value
    avant = (rep / FICHIER).read_bytes() if nom in ("queue", "ligne") else avant
    kw = {"lire_attributs": sc.lire}
    if sc.horloge is not None:
        kw["horloge"] = sc.horloge
    sc.installer()
    try:
        _indisponible(lambda: ecrire(rep, _releve(), **kw), cause, numero, chemin=rep)
        if controlable:
            _indisponible(lambda: controle(rep, **kw), cause, numero, chemin=rep)
    finally:
        monkeypatch.undo()
        if sc.tenu is not None:
            os.close(sc.tenu)
        rep.chmod(0o700)
    assert _fds() == fds
    apres = (rep / FICHIER).read_bytes()
    if cause is C.PARTIELLE:
        assert apres.startswith(avant) and len(apres) == len(avant) + 10
    elif cause in (C.FSYNC, C.FERMETURE):
        # La ligne est ecrite entiere (contrat de `ecrire`).
        assert apres.startswith(avant) and apres != avant
        assert verifier_chaine_executant(rep / FICHIER) == 2
    else:
        assert apres == avant


@pytest.mark.parametrize(
    ("numero", "attendu"),
    [
        (0, 0),
        (1, 1),
        (ERRNO_MAX, ERRNO_MAX),
        (ERRNO_MAX + 1, None),
        (-1, None),
        (True, None),
        (None, None),
        ("5", None),
        (5.0, None),
    ],
)
def test_errno_entier_borne_seul_au_message(rep, numero, attendu):
    # Contrat : errno si l'`OSError` porte un `errno` `int` exact de 0 a ERRNO_MAX.
    erreur = _erreur_os(5)
    erreur.errno = numero

    def lire(descripteur):
        raise erreur

    _refuse_ecrire_et_controler(rep, C.ATTRIBUTS, attendu, lire_attributs=lire)


# --- K2 : close du fichier en echec ----------------------------------------------


def _close_en_panne(monkeypatch, numero=errnos.EBADF, **autres):
    def close(descripteur):
        fichier = stat.S_ISREG(_mode(descripteur))
        os.close(descripteur)
        if fichier:
            raise _erreur_os(numero)

    monkeypatch.setattr(J, "os", _ModuleEnPanne(os, close=close, **autres))


def test_k2_close_en_echec_seul_fait_fermeture_ligne_ecrite(rep, monkeypatch):
    fds = _fds()
    _close_en_panne(monkeypatch, 5)
    _indisponible(lambda: ecrire(rep, _releve()), C.FERMETURE, 5, chemin=rep)
    _indisponible(lambda: controle(rep), C.FERMETURE, 5, chemin=rep)
    monkeypatch.undo()
    assert _fds() == fds
    assert verifier_chaine_executant(rep / FICHIER) == 1


def test_k2_close_en_echec_n_ecrase_pas_la_cause_posee(rep, monkeypatch):
    def fsync(descripteur):
        raise _erreur_os(5)

    fds = _fds()
    _close_en_panne(monkeypatch, errnos.EBADF, fsync=fsync)
    _indisponible(lambda: ecrire(rep, _releve()), C.FSYNC, 5)
    monkeypatch.undo()
    assert _fds() == fds


def test_k2_close_en_echec_n_ecrase_pas_occupe(rep, monkeypatch):
    fds = _fds()
    tenu = _tenir_verrou(rep)
    try:
        _close_en_panne(monkeypatch)
        _indisponible(
            lambda: ecrire(rep, _releve(), echeance=3.0, horloge=HorlogeFactice()),
            MESSAGE_OCCUPE,
        )
        _indisponible(
            lambda: controle(rep, echeance=3.0, horloge=HorlogeFactice()),
            MESSAGE_OCCUPE,
        )
    finally:
        monkeypatch.undo()
        os.close(tenu)
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == b""


def test_k2_close_en_echec_ne_masque_pas_une_exception_en_vol(rep, monkeypatch):
    class Panne(Exception):
        pass

    def horloge():
        raise Panne

    fds = _fds()
    tenu = _tenir_verrou(rep)
    try:
        _close_en_panne(monkeypatch)
        with pytest.raises(Panne):
            ecrire(rep, _releve(), horloge=horloge)
        with pytest.raises(Panne):
            controle(rep, horloge=horloge)
    finally:
        monkeypatch.undo()
        os.close(tenu)
    assert _fds() == fds


def test_k2_close_en_echec_ne_masque_pas_un_defaut_interne(rep, monkeypatch):
    ecrire(rep, _releve())
    avant = (rep / FICHIER).read_bytes()
    ligne = _refus_depart()

    def defaut(self):
        raise TypeError("autre")

    fds = _fds()
    _close_en_panne(monkeypatch)
    monkeypatch.setattr(ResumeNoms, "__post_init__", defaut)
    with pytest.raises(TypeError) as info:
        ecrire(rep, ligne)
    assert info.value.args == ("autre",)
    monkeypatch.undo()
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == avant


# --- K6 : un defaut interne n'est pas une ligne alteree ------------------------


@pytest.mark.parametrize("type_", [TypeError, ValueError])
def test_k6_defaut_interne_traverse_verifier_ecrire_controler(rep, monkeypatch, type_):
    ecrire(rep, _releve())  # la queue est un releve : sa relecture fait ResumeNoms
    avant = (rep / FICHIER).read_bytes()
    ligne = _refus_depart()

    def defaut(self):
        raise type_("autre")

    fds = _fds()
    monkeypatch.setattr(ResumeNoms, "__post_init__", defaut)
    for appel in (
        lambda: verifier_chaine_executant(rep / FICHIER),
        lambda: ecrire(rep, ligne),
        lambda: controle(rep),
    ):
        with pytest.raises(type_) as info:
            appel()
        assert type(info.value) is type_
        assert info.value.args == ("autre",)
    monkeypatch.undo()
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == avant


def test_k6_refus_de_constructeur_de_type_derive_traverse(rep, monkeypatch):
    # Contrat : refus reconnus a leurs `args` exacts ET au type exact.
    class Derivee(TypeError):
        pass

    ecrire(rep, _releve())

    def defaut(self):
        raise Derivee("resume des noms : champ mal type")

    monkeypatch.setattr(ResumeNoms, "__post_init__", defaut)
    with pytest.raises(Derivee):
        verifier_chaine_executant(rep / FICHIER)
    with pytest.raises(Derivee):
        controle(rep)


def test_k6_refus_de_constructeur_exact_vaut_ligne_alteree(rep, monkeypatch):
    ecrire(rep, _releve())

    def refus(self):
        raise TypeError("resume des noms : champ mal type")

    monkeypatch.setattr(ResumeNoms, "__post_init__", refus)
    with pytest.raises(JournalAltere) as info:
        verifier_chaine_executant(rep / FICHIER)
    assert info.value.ligne == 1
    _indisponible(lambda: controle(rep), C.QUEUE)
    _indisponible(lambda: ecrire(rep, _refus_depart()), C.QUEUE)


# --- _REFUS_DE_CONSTRUCTEUR : la copie des messages des constructeurs -----------

_CONSTRUCTEURS = (ResumeRequete, ResumeNoms, LigneReleve, LigneRefusDepart)

# Un refus reel de chaque constructeur, pour chacune de ses natures.
_REFUS_REELS = {
    "requete-type": lambda: _rr(racine=5),
    "requete-grammaire": lambda: _rr(racine="R"),
    "requete-incoherent": lambda: _rr(refus=Refus.ILLISIBLE, cible=None, rendues=1),
    "noms-type": lambda: _noms(refs="1"),
    "noms-grammaire": lambda: _noms(refs=-1),
    "releve-type": lambda: _releve(requetes=[_rr()]),
    "releve-grammaire": lambda: _releve(duree_ms=-1),
    "refus-type": lambda: LigneRefusDepart(H, "cle", None),
    "refus-grammaire": lambda: LigneRefusDepart("x", MotifDepart.CLE, None),
}


@pytest.mark.parametrize("cas", sorted(_REFUS_REELS))
def test_refus_reel_d_un_constructeur_est_reconnu(cas):
    with pytest.raises((TypeError, ValueError)) as info:
        _REFUS_REELS[cas]()
    assert type(info.value) in (TypeError, ValueError)
    assert info.value.args in J._REFUS_DE_CONSTRUCTEUR, info.value.args


_RAISE = re.compile(r"raise\s+(TypeError|ValueError)\(\s*\"([^\"]*)\"\s*\)")


def test_chaque_message_leve_par_un_constructeur_est_recopie():
    # Lecture du source : un refus ajoute ou reformule la-haut sans etre recopie
    # ferait lever la relecture d'une ligne alteree au lieu de la refuser.
    import inspect

    vus = set()
    for classe in _CONSTRUCTEURS:
        source = inspect.getsource(classe)
        leves = _RAISE.findall(source)
        assert len(leves) == source.count("raise "), classe  # tous litteraux
        vus |= {message for _type, message in leves}
    assert len(vus) == len(_REFUS_REELS)
    assert {(m,) for m in vus} <= J._REFUS_DE_CONSTRUCTEUR


def _ligne_releve_json(rep):
    ecrire(rep, _releve(requetes=(_rr(),)))
    return json.loads(_lignes(rep)[0])


def _req(d, **kw):
    d["requetes"][0].update(kw)
    return d


def _nms(d, **kw):
    d["noms"].update(kw)
    return d


# Lignes alterees qui atteignent un refus de constructeur (et non `_HorsSchema`).
_ALTEREES = {
    "requete-type": lambda d: _req(d, racine=5),
    "requete-grammaire": lambda d: _req(d, racine="R"),
    "requete-incoherent": lambda d: _req(d, refus="illisible", cible="-", rendues=1),
    "noms-type": lambda d: _nms(d, refs="1"),
    "noms-grammaire": lambda d: _nms(d, refs=-1),
    "releve-grammaire": lambda d: {**d, "duree_ms": -1},
}


@pytest.mark.parametrize("cas", sorted(_ALTEREES))
def test_ligne_alteree_refusee_par_constructeur_vaut_altere_pas_exception(rep, cas):
    d = _ALTEREES[cas](_ligne_releve_json(rep))
    contenu = _redump(d)
    assert _altere(rep, contenu) == 1
    _indisponible(lambda: controle(rep), C.QUEUE)


def test_refus_depart_altere_par_constructeur_vaut_altere(rep):
    ecrire(rep, _refus_depart())
    d = json.loads(_lignes(rep)[0])
    d["horodatage"] = "x"
    assert _altere(rep, _redump(d)) == 1
    _indisponible(lambda: controle(rep), C.QUEUE)


# --- K1 : verifier sur un non regulier, descripteur ferme une fois --------------


def test_k1_verifier_repertoire_altere_zero_aucun_fd_fui(tmp_path):
    repertoire = tmp_path / "rep"
    repertoire.mkdir()
    fds = _fds()
    for _ in range(5):
        with pytest.raises(JournalAltere) as info:
            verifier_chaine_executant(repertoire)
        assert info.value.ligne == 0
    assert _fds() == fds


def test_k1_verifier_fifo_altere_zero_aucun_fd_fui(tmp_path):
    tube = tmp_path / "tube"
    os.mkfifo(tube, 0o600)
    fds = _fds()
    issue = []

    def tenter():
        for _ in range(5):
            try:
                verifier_chaine_executant(tube)
                issue.append("accepte")
            except JournalAltere as e:
                issue.append(e.ligne)
            except BaseException as e:  # noqa: BLE001 - rapporte au banc
                issue.append(repr(e))

    fil = threading.Thread(target=tenter, daemon=True)
    fil.start()
    fil.join(timeout=30)
    assert issue == [0] * 5, "bloque sur une FIFO ou ne la refuse pas"
    assert _fds() == fds


def _compter_close(monkeypatch, panne=None):
    fermes = []

    def close(descripteur):
        fermes.append(descripteur)
        os.close(descripteur)
        if panne is not None:
            raise panne

    monkeypatch.setattr(J, "os", _ModuleEnPanne(os, close=close))
    return fermes


@pytest.mark.parametrize("nature", ["fichier", "repertoire", "alteree"])
def test_k1_verifier_ferme_le_descripteur_exactement_une_fois(rep, monkeypatch, nature):
    _remplir(rep, 2)
    if nature == "repertoire":
        cible = rep
    else:
        cible = rep / FICHIER
        if nature == "alteree":
            _poser(rep, (rep / FICHIER).read_bytes() + b"{}\n")
    fds = _fds()
    fermes = _compter_close(monkeypatch)
    if nature == "fichier":
        assert verifier_chaine_executant(cible) == 2
    else:
        with pytest.raises(JournalAltere):
            verifier_chaine_executant(cible)
    monkeypatch.undo()
    assert len(fermes) == 1
    assert _fds() == fds


def test_k1_verifier_fstat_en_echec_leve_oserror_ferme(rep, monkeypatch):
    _remplir(rep, 1)
    fds = _fds()

    def fstat(descripteur):
        raise _erreur_os(5)

    monkeypatch.setattr(J, "os", _ModuleEnPanne(os, fstat=fstat))
    with pytest.raises(OSError):
        verifier_chaine_executant(rep / FICHIER)
    monkeypatch.undo()
    assert _fds() == fds


def test_k1_verifier_fermeture_en_echec_leve_oserror(rep, monkeypatch):
    _remplir(rep, 1)
    fds = _fds()
    _compter_close(monkeypatch, panne=_erreur_os(5))
    with pytest.raises(OSError):
        verifier_chaine_executant(rep / FICHIER)
    monkeypatch.undo()
    assert _fds() == fds


# --- K5 : OSError en lecture ----------------------------------------------------


def _lecture_en_panne(monkeypatch, a_l_appel):
    class Lecteur(io.BufferedReader):
        appels = 0

        def readline(self, *a):
            type(self).appels += 1
            if type(self).appels == a_l_appel:
                raise _erreur_os(5)
            return super().readline(*a)

    monkeypatch.setattr(J, "io", _ModuleEnPanne(io, BufferedReader=Lecteur))


@pytest.mark.parametrize("appel", [1, 2, 3, 4])
def test_k5_oserror_en_lecture_vaut_altere_ligne_suivante(rep, monkeypatch, appel):
    # 3 lignes saines ; la `appel`-ieme lecture echoue (la 4e est celle de la fin) :
    # `JournalAltere(lignes deja verifiees + 1)`.
    _remplir(rep, 3)
    fds = _fds()
    _lecture_en_panne(monkeypatch, appel)
    with pytest.raises(JournalAltere) as info:
        verifier_chaine_executant(rep / FICHIER)
    monkeypatch.undo()
    assert info.value.ligne == appel
    assert info.value.__context__ is None
    assert SECRET_OS not in str(info.value) + repr(info.value.args)
    assert _fds() == fds


# --- fermeture du repertoire en echec dans `_ouvrir_prive` ----------------------


def test_close_du_repertoire_en_echec_aucun_fd_fui(rep, monkeypatch):
    fds = _fds()

    def close(descripteur):
        repertoire = stat.S_ISDIR(_mode(descripteur))
        os.close(descripteur)
        if repertoire:
            raise _erreur_os(errnos.EBADF)

    monkeypatch.setattr(J, "os", _ModuleEnPanne(os, close=close))
    for _ in range(3):
        _indisponible(
            lambda: ecrire(rep, _releve()), C.OUVERTURE, errnos.EBADF, chemin=rep
        )
        _indisponible(lambda: controle(rep), C.OUVERTURE, errnos.EBADF, chemin=rep)
    monkeypatch.undo()
    assert _fds() == fds
    assert (rep / FICHIER).read_bytes() == b""


# --- K4 : attente du verrou plafonnee -------------------------------------------


class _HorlogeDepuis(HorlogeFactice):
    def __init__(self, depart, **kw):
        super().__init__(**kw)
        self.t = depart


def _attente_plafonnee(rep, monkeypatch, horloge, echeance):
    sommeils = []
    monkeypatch.setattr(
        J, "time", _ModuleEnPanne(time, sleep=lambda s: sommeils.append(s))
    )
    tenu = _tenir_verrou(rep)
    try:
        _indisponible(
            lambda: ecrire(rep, _releve(), echeance=echeance, horloge=horloge),
            MESSAGE_OCCUPE,
        )
    finally:
        monkeypatch.undo()
        os.close(tenu)
    assert (rep / FICHIER).read_bytes() == b""
    return horloge.lectures


@pytest.mark.parametrize(
    "echeance", [1e300, sys.float_info.max, 10**300, 10**6], ids=str
)
def test_k4_echeance_enorme_attente_plafonnee(rep, monkeypatch, echeance):
    # Horloge factice d'un pas de 1 s : le plafond de ATTENTE_VERROU_MAX secondes
    # se compte en lectures ; aucune vraie attente (sleep neutralise).
    horloge = HorlogeFactice(pas=1.0, limite=500)
    lectures = _attente_plafonnee(rep, monkeypatch, horloge, echeance)
    assert ATTENTE_VERROU_MAX <= lectures <= ATTENTE_VERROU_MAX + 2


def test_k4_plafond_compte_depuis_la_premiere_lecture(rep, monkeypatch):
    horloge = _HorlogeDepuis(1e6, pas=1.0, limite=500)
    lectures = _attente_plafonnee(rep, monkeypatch, horloge, 1e300)
    assert ATTENTE_VERROU_MAX <= lectures <= ATTENTE_VERROU_MAX + 2


def test_k4_plafond_suit_la_constante_du_module(rep, monkeypatch):
    monkeypatch.setattr(J, "ATTENTE_VERROU_MAX", 5.0)
    horloge = HorlogeFactice(pas=1.0, limite=500)
    sommeils = []
    tenu = _tenir_verrou(rep)
    try:
        monkeypatch.setattr(
            J, "time", _ModuleEnPanne(time, sleep=lambda s: sommeils.append(s))
        )
        _indisponible(
            lambda: ecrire(rep, _releve(), echeance=1e300, horloge=horloge),
            MESSAGE_OCCUPE,
        )
    finally:
        monkeypatch.undo()
        os.close(tenu)
    assert 5 <= horloge.lectures <= 7


def test_k4_echeance_plus_proche_que_le_plafond_l_emporte(rep, monkeypatch):
    horloge = HorlogeFactice(pas=1.0, limite=500)
    lectures = _attente_plafonnee(rep, monkeypatch, horloge, 4.0)
    assert lectures <= 5


def test_k4_plafond_public_et_fini():
    assert type(ATTENTE_VERROU_MAX) is float
    assert 0 < ATTENTE_VERROU_MAX < float("inf")


# --- RN-5 : garde du pire cas a l'egalite ---------------------------------------


def _plus_longue(valeurs):
    return max((str(v) for v in valeurs), key=len)


def _pire_ligne_a_la_main():
    """La plus longue ligne du schema, champ par champ, construite ici sans les
    constructeurs : chaque champ a sa valeur la plus longue, meme quand une ligne
    coherente ne les a pas ensemble (refus ET compteurs, issue rangee ET errno)."""
    requete = {
        "operation": _plus_longue(OperationA0),
        "racine": "a" * 64,
        "cible": "0" * len(REF),
        "refus": _plus_longue(Refus),
        "categorie": _plus_longue(CategorieErreur),
        "rejet": _plus_longue(CodeRejet),
        "causes": sorted(str(c) for c in CauseTroncature),
        "erreurs": COMPTE_MAX,
        "rendues": COMPTE_MAX,
        "omis": COMPTE_MAX,
    }
    releve = {
        "version": VERSION,
        "type": "releve",
        "horodatage": H,
        "racines_conf": E1,
        "rapport": E2,
        "duree_ms": DUREE_MAX_MS,
        "requetes": [requete] * REQUETES_MAX,
        "omis_requetes": COMPTE_MAX,
        "noms": {
            "issue": _plus_longue([ISSUE_RANGEE, *CodeMagasinNoms]),
            "errno": ERRNO_MAX,
            "refs": COMPTE_MAX,
            "nouvelles": COMPTE_MAX,
        },
        "prec": "0" * 64,
    }
    refus = {
        "version": VERSION,
        "type": "refus_depart",
        "horodatage": H,
        "motif": _plus_longue(MotifDepart),
        "rejet": _plus_longue(CodeRejet),
        "prec": "0" * 64,
    }
    return max(
        len(json.dumps(d, separators=(",", ":"), ensure_ascii=True)) + 1
        for d in (releve, refus)
    )


def test_rn5_garde_ligne_egale_la_plus_longue_ligne_du_schema():
    assert garde_ligne() == _pire_ligne_a_la_main()
