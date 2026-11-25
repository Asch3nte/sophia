"""Declenchement au depot `sophia-deposer` (SL4b2f) : depot, annonce, un vidage.

Contrat : registre sophia-sl4b2.md, « Cadrage SL4b2f » (contrat de tests en 24
points, sequence, codes, borne PDF, regle C2) et « Decisions de la personne
SL4b2f » (Q1-Q4 : `declenchement`, 7 options requises, nom puis rapport, annonce en
echec -> 1 sans vidage). La section de l'implementeur ne sert qu'aux points
d'injection et aux messages fixes.

Monde : celui de `test_reprise` (`Banc` : monde du Lecteur sous `tmp_path`, vrais
`preparer_lecteur` et `vider`, seule la lecture d'un document injectee). Le document
depose est une vraie source sous `m.sources`. Les codes reels et les flux bloques
passent par un sous-processus (`PILOTE`, celui de `test_reprise` reecrit pour
appeler `declenchement.point_d_entree`). Le detenteur d'un verrou est toujours un
vrai processus. L'attente du verrou est reduite par injection, jamais attendue.
"""

import errno
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

from sophia import declenchement, depot, document, reprise
from sophia.document import NOM_DOCUMENT, TAILLE_MAX_PDF
from sophia.essais import Issue
from sophia.lanceur import FICHIER_VERROU
from sophia.lecteur_claude_code import CodeLecture, LectureRefusee
from sophia.magasin import AUCUN_COMPTE
from sophia.vidage import LectureEchouee

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_reprise as tr
from test_lecteur_claude_code import _detenteur
from test_lecteur_claude_code import monde as _monde_du_lecteur

monde = _monde_du_lecteur

RACINE_DEPOT = Path(__file__).resolve().parents[1]
DELAI = 30.0  # plafond d'un sous-processus, jamais une attente
GUET_S = 10.0  # borne du guet, jamais atteinte quand le contrat tient

PREFIXE = "sophia-deposer : "
ARGUMENTS = PREFIXE + "arguments invalides\n"
DEPOSE = "document depose, "
OCCUPE = PREFIXE + DEPOSE + "repertoire du Lecteur occupe, relancer sophia-reprendre\n"
NOM_NON_RENDU = (
    PREFIXE + DEPOSE + "sortie standard indisponible, nom non rendu, boite non videe\n"
)
NOM_PEUT_ETRE_RENDU = (
    PREFIXE
    + DEPOSE
    + "sortie standard interrompue, nom peut-etre rendu, boite non videe\n"
)
PDF_TROP_GRAND = PREFIXE + "PDF trop grand (plus de 4 Mio)\n"
ARRETE = PREFIXE + "vidage arrete\n"
VIDAGE_INTERROMPU = PREFIXE + DEPOSE + "vidage interrompu, aucun rapport\n"
ERREUR_EIO = PREFIXE + DEPOSE + "erreur systeme EIO\n"
ORIGINE = "TEMOIN_origine_Wq4z8N"
DOC = b"releve du deposant, banc SL4b2f\n"


def _nom(contenu: bytes, extension: str = "txt") -> str:
    return f"{hashlib.sha256(contenu).hexdigest()}.{extension}"


def _pdf(taille: int) -> bytes:
    entete = b"%PDF-1.7\n"
    return entete + b"a" * (taille - len(entete))


@pytest.fixture
def banc(monde, monkeypatch):
    return tr.Banc(monde, monkeypatch)


def _source(b, contenu: bytes = DOC, extension: str = "pdf") -> Path:
    chemin = b.m.sources / f"{ORIGINE}.{extension}"
    chemin.write_bytes(contenu)
    return chemin


def _argv(b, source, **change) -> list[str]:
    return [*b.argv(**change), "--", str(source)]


def _deposer(b, capfd, argv) -> tuple[int, str, str]:
    capfd.readouterr()
    code = declenchement.main(argv)
    sortie = capfd.readouterr()
    return code, sortie.out, sortie.err


def _journal(b) -> bytes:
    return (b.m.journal / "journal.jsonl").read_bytes()


def _sans_fuite(b, err: str) -> None:
    """stderr : ASCII, une ligne prefixee, ni chemin, ni nom d'origine, ni trace."""
    assert err.isascii(), err
    assert err.startswith(PREFIXE) and err.count("\n") == 1, err
    for fragment in (str(b.m.racine), ORIGINE, "Traceback", "/"):
        assert fragment not in err, fragment


# --- 1-3 : borne PDF au depot, meme regle que le vidage ------------------------------


def test_1_pdf_de_4_mio_pile_est_depose_puis_vide(banc, capfd):
    contenu = _pdf(TAILLE_MAX_PDF)
    assert len(contenu) == 4 * 2**20
    nom = _nom(contenu, "pdf")
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc, contenu, "bin")))
    assert (code, out, err) == (0, f"{nom}\ntraite {nom}\ndeja_faits_avant 0\n", "")
    assert banc.lus == [nom]


@pytest.mark.parametrize("origine", ["pdf", "txt"])
def test_2_pdf_de_4_mio_plus_un_est_refuse_sans_vidage(banc, capfd, origine):
    contenu = _pdf(TAILLE_MAX_PDF + 1)
    avant = os.listdir(banc.m.boite)
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc, contenu, origine)))
    assert (code, out, err) == (1, "", PDF_TROP_GRAND)
    assert os.listdir(banc.m.boite) == avant
    assert banc.preparations == [] and banc.vidages == []
    assert not (banc.m.lecteur / FICHIER_VERROU).exists()


def test_2_la_borne_ne_vise_que_le_pdf(banc, capfd):
    # Un texte de plus de 4 Mio (sous la borne generale de 10 Mio) passe.
    contenu = b"a" * (TAILLE_MAX_PDF + 1)
    nom = _nom(contenu, "txt")
    code, out, _err = _deposer(banc, capfd, _argv(banc, _source(banc, contenu)))
    assert (code, out) == (0, f"{nom}\ntraite {nom}\ndeja_faits_avant 0\n")


def test_2_deposer_leve_le_refus_pdf_avant_d_ouvrir_la_boite(tmp_path):
    source = tmp_path / f"{ORIGINE}.pdf"
    source.write_bytes(_pdf(TAILLE_MAX_PDF + 1))
    # Repertoire d'execution absent : seul le refus PDF peut sortir.
    with pytest.raises(depot.DepotRefuse) as refus:
        depot.deposer(source, tmp_path / "absent")
    assert str(refus.value) == "PDF trop grand (plus de 4 Mio)"


@pytest.mark.parametrize(
    ("nom", "taille", "attendu"),
    [
        ("pdf", TAILLE_MAX_PDF, False),
        ("pdf", TAILLE_MAX_PDF + 1, True),
        ("pdf", 0, False),
        ("png", TAILLE_MAX_PDF + 1, False),
        ("txt", TAILLE_MAX_PDF + 1, False),
    ],
)
def test_3_predicat_partage_strict(nom, taille, attendu):
    assert document.pdf_trop_grand(f"{'0' * 64}.{nom}", taille) is attendu


@pytest.mark.parametrize("delta", [0, 1])
def test_3_depot_et_vidage_tranchent_le_meme_pdf_de_la_meme_facon(banc, capfd, delta):
    """Le meme PDF, deja en boite (pose d'avant la borne) : a 4 Mio pile le depot
    le dit fait et le vidage le lit ; a 4 Mio + 1 le depot le refuse et le vidage
    l'ignore en `pdf_trop_grand`."""
    contenu = _pdf(TAILLE_MAX_PDF + delta)
    nom = _nom(contenu, "pdf")
    (banc.m.boite / nom).write_bytes(contenu)
    (banc.m.boite / nom).chmod(0o400)
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc, contenu)))
    if delta == 0:
        assert (code, out, err) == (0, f"{nom}\ntraite {nom}\ndeja_faits_avant 0\n", "")
        assert banc.lus == [nom]
        return
    assert (code, out, err) == (1, "", PDF_TROP_GRAND)
    capfd.readouterr()
    code = reprise.main(banc.argv())
    out = capfd.readouterr().out
    assert (code, out) == (0, f"deja_faits_avant 0\nignore {nom} pdf_trop_grand\n")
    assert banc.lus == []
    assert os.listdir(banc.m.boite) == [nom]


# --- 4-5 : arguments -----------------------------------------------------------------


@pytest.mark.parametrize(("option", "forme"), tr._cas_d_arguments())
def test_4_arguments_invalides_sortent_a_deux_sans_rien_deposer(
    banc, capfd, option, forme
):
    source = _source(banc)
    avant = banc.m.arbre(banc.m.racine)
    argv = [*tr._argv_invalide(banc, option, forme), "--", str(source)]
    code, out, err = _deposer(banc, capfd, argv)
    assert (code, out, err) == (2, "", ARGUMENTS)
    assert tr.MARQUEUR_ARGV not in err
    assert banc.preparations == [] and banc.lus == []
    assert banc.m.arbre(banc.m.racine) == avant
    assert not (banc.m.lecteur / FICHIER_VERROU).exists()


@pytest.mark.parametrize("forme", ["sans_fichier", "tiret_seul", "deux_fichiers"])
def test_4_le_fichier_est_un_et_un_seul(banc, capfd, forme):
    source = _source(banc)
    argv = {
        "sans_fichier": banc.argv(),
        "tiret_seul": [*banc.argv(), "--"],
        "deux_fichiers": [*_argv(banc, source), str(source)],
    }[forme]
    avant = banc.m.arbre(banc.m.racine)
    assert _deposer(banc, capfd, argv) == (2, "", ARGUMENTS)
    assert banc.m.arbre(banc.m.racine) == avant
    assert banc.preparations == []


@pytest.mark.parametrize("cible", ["lecteur", "execution"])
def test_5_l_ancienne_forme_sort_a_deux_sans_rien_deposer(banc, capfd, cible):
    source = _source(banc)
    repertoire = banc.m.lecteur if cible == "lecteur" else banc.m.execution
    avant = banc.m.arbre(banc.m.racine)
    argv = ["--repertoire-execution", str(repertoire), "--", str(source)]
    assert _deposer(banc, capfd, argv) == (2, "", ARGUMENTS)
    assert banc.m.arbre(banc.m.racine) == avant
    assert banc.preparations == []


# --- 6-8 : codes 0, 1, 4 --------------------------------------------------------------


def test_6_fait_rend_zero_le_nom_puis_le_rapport(banc, capfd):
    a, b = banc.deposer(2)
    nom = _nom(DOC)
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc)))
    assert code == reprise.Sortie.FAIT == 0
    assert out == f"{nom}\ntraite {a}\ntraite {b}\ntraite {nom}\ndeja_faits_avant 0\n"
    assert err == ""
    assert banc.lus == [a, b, nom]
    # Le depot vise la boite du Lecteur ; l'attente est celle de sophia-reprendre.
    assert len(banc.preparations) == 1
    assert banc.preparations[0]["attente"] == reprise.ATTENTE_VERROU_LECTEUR_S == 5.0
    assert banc.fabriques == [{"comptes": AUCUN_COMPTE}]
    assert tr.verrou_libre(banc)


def test_6_document_deja_present_conforme_compte_comme_fait_et_vide(banc, capfd):
    nom = banc.m.deposer(DOC)
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc)))
    assert (code, out, err) == (0, f"{nom}\ntraite {nom}\ndeja_faits_avant 0\n", "")
    assert banc.lus == [nom]
    assert len(banc.vidages) == 1


def test_7_refus_du_depot_rend_un_sans_vidage(banc, capfd):
    (a,) = banc.deposer(1)
    source = _source(banc, b"\xff\xfe", "pdf")
    avant = banc.m.arbre(banc.m.racine)
    code, out, err = _deposer(banc, capfd, _argv(banc, source))
    assert (code, out) == (reprise.Sortie.REFUS, "")
    _sans_fuite(banc, err)
    assert banc.preparations == [] and banc.lus == []
    assert banc.m.arbre(banc.m.racine) == avant
    assert a in os.listdir(banc.m.boite)


@pytest.mark.parametrize("cas", ["panne_lecture", "preparation_refusee", "lire_eio"])
def test_7_panne_apres_depot_rend_un_et_le_nom_seul(banc, capfd, cas):
    nom = _nom(DOC)
    argv = _argv(banc, _source(banc))
    if cas == "panne_lecture":
        banc.script[nom] = RuntimeError(f"panne {banc.m.racine}")
        attendu = VIDAGE_INTERROMPU
    elif cas == "lire_eio":
        banc.script[nom] = OSError(errno.EIO, str(banc.m.racine), str(banc.m.racine))
        attendu = ERREUR_EIO
    else:
        argv = _argv(banc, _source(banc), config_dir=banc.m.depot / "config")
        attendu = PREFIXE + DEPOSE + "preparation refusee (chemins)\n"
    code, out, err = _deposer(banc, capfd, argv)
    assert (code, out, err) == (1, f"{nom}\n", attendu)
    _sans_fuite(banc, err)
    # Le depot est fait ; seul le vidage a echoue (le document reste en boite).
    assert nom in os.listdir(banc.m.boite)
    assert len(banc.preparations) == 1
    assert tr._rl_libre(banc)


def test_8_vidage_arrete_rend_quatre_et_le_rapport(banc, capfd):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    banc.script[a] = tr.systemique()
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc)))
    assert code == reprise.Sortie.ARRETE == 4
    assert out == (
        f"{nom}\ndeja_faits_avant 0\narret {a} systemique moteur_arrete -\n"
        f"non_traite {nom}\n"
    )
    assert err == ARRETE
    assert nom in os.listdir(banc.m.boite)


# --- 9 : verrou du Lecteur tenu par un autre processus ------------------------------


def test_9_verrou_tenu_rend_trois_borne_sans_essai_ni_moteur(banc, capfd, monkeypatch):
    attente = 0.3
    monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", attente)
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    journal_avant = _journal(banc)
    with _detenteur(banc.m.lecteur):
        debut = time.monotonic()
        code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc)))
        duree = time.monotonic() - debut
    assert code == reprise.Sortie.OCCUPE == 3
    assert attente <= duree <= attente + 2.0
    assert (out, err) == (f"{nom}\n", OCCUPE)
    assert [p["attente"] for p in banc.preparations] == [attente]
    assert banc.vidages == [] and banc.lus == []
    assert os.listdir(banc.essais) == []
    assert banc.m.lances() == []
    assert _journal(banc) == journal_avant
    assert sorted(os.listdir(banc.m.boite)) == sorted([a, nom])


# --- 13 : aucune ecriture sur fd 1/2 tant que rl est tenu (guet en processus) -------


@pytest.mark.parametrize(
    "issue",
    ["succes", "arret", "panne_lire", "panne_fabrique", "refus_preparation", "occupe"],
)
def test_13_toute_ecriture_part_verrou_du_lecteur_libre(banc, monkeypatch, issue):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    argv = _argv(banc, _source(banc))
    libre = None
    if issue == "arret":
        banc.script[a] = tr.systemique()
    elif issue == "panne_lire":
        banc.script[a] = RuntimeError("panne")
    elif issue == "panne_fabrique":

        def fabrique(preparation, **kw):
            raise OSError(errno.EIO, "panne")

        monkeypatch.setattr(reprise, "lecture_pour_vidage", fabrique)
    elif issue == "refus_preparation":
        argv = _argv(banc, _source(banc), config_dir=banc.m.depot / "config")
    attendu = {
        "succes": 0,
        "arret": 4,
        "panne_lire": 1,
        "panne_fabrique": 1,
        "refus_preparation": 1,
        "occupe": 3,
    }[issue]
    if issue == "occupe":
        monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", 0.2)
        with _detenteur(banc.m.lecteur):
            libre = lambda: tr._aucun_descripteur_sur_le_verrou(banc)
            vus = tr._guetter(banc, monkeypatch, libre=libre)
            code = declenchement.main(argv)
    else:
        vus = tr._guetter(banc, monkeypatch)
        code = declenchement.main(argv)
    assert code == attendu
    assert tr._texte(vus, "out").startswith(f"{nom}\n")
    assert (
        tr._texte(vus, "err")
        == {
            "succes": "",
            "arret": ARRETE,
            "panne_lire": VIDAGE_INTERROMPU,
            "panne_fabrique": ERREUR_EIO,
            "refus_preparation": PREFIXE + DEPOSE + "preparation refusee (chemins)\n",
            "occupe": OCCUPE,
        }[issue]
    )
    assert vus, "aucune ecriture vue : le guet ne prouverait rien"
    assert [lib for _, _, lib in vus] == [True] * len(vus), vus


# --- E2 : prefixe « document depose, » chez sophia-deposer seul ---------------------


def _refus(code):
    return LectureRefusee(code)


_PANNES_E2 = {
    "preparation_refusee": (
        "preparer_lecteur",
        lambda: _refus(CodeLecture.CHEMINS),
        "preparation refusee (chemins)",
    ),
    "compte_inutilisable": (
        "preparer_lecteur",
        lambda: declenchement_lancement_refuse(),
        "compte inutilisable",
    ),
    "erreur_systeme_preparation": (
        "preparer_lecteur",
        lambda: OSError(errno.EIO, "x"),
        "erreur systeme EIO",
    ),
    "refus": ("preparer_lecteur", lambda: ValueError("x"), "refus"),
    "vidage_refuse": (
        "vider",
        lambda: _refus(CodeLecture.MOTEUR_ARRETE),
        "vidage refuse (moteur_arrete)",
    ),
    "erreur_systeme_vidage": (
        "vider",
        lambda: OSError(errno.EIO, "x"),
        "erreur systeme EIO",
    ),
    "vidage_interrompu": (
        "vider",
        lambda: RuntimeError("x"),
        "vidage interrompu, aucun rapport",
    ),
}


def declenchement_lancement_refuse():
    from sophia.disjonction import LancementRefuse

    return LancementRefuse("x")


def _panne_e2(monkeypatch, cas):
    cible, fabrique, message = _PANNES_E2[cas]

    def lever(*a, **kw):
        raise fabrique()

    monkeypatch.setattr(reprise, cible, lever)
    return message


@pytest.mark.parametrize("cas", list(_PANNES_E2))
def test_e2_toute_panne_apres_depot_porte_le_prefixe_et_rl_est_libre(
    banc, monkeypatch, cas
):
    message = _panne_e2(monkeypatch, cas)
    nom = _nom(DOC)
    vus = tr._guetter(banc, monkeypatch)
    code = declenchement.main(_argv(banc, _source(banc)))
    assert code == 1
    assert tr._texte(vus, "out") == f"{nom}\n"
    assert tr._texte(vus, "err") == f"{PREFIXE}{DEPOSE}{message}\n"
    assert vus, "aucune ecriture vue"
    assert [lib for _, _, lib in vus] == [True] * len(vus), vus
    assert tr._rl_libre(banc)
    assert nom in os.listdir(banc.m.boite)


@pytest.mark.parametrize("cas", list(_PANNES_E2))
def test_e2_sophia_reprendre_ne_porte_jamais_le_prefixe(banc, capfd, monkeypatch, cas):
    message = _panne_e2(monkeypatch, cas)
    banc.deposer(1)
    code, out, err = banc.reprendre(capfd)
    assert (code, out) == (1, "")
    assert err == f"sophia-reprendre : {message}\n"
    assert "depose" not in err


@pytest.mark.parametrize("cas", list(_PANNES_E2))
def test_e2_meme_panne_les_deux_commandes_ne_different_que_par_le_prefixe(
    banc, capfd, monkeypatch, cas
):
    _panne_e2(monkeypatch, cas)
    banc.deposer(1)
    _c, _o, err_reprise = banc.reprendre(capfd)
    _c, _o, err_deposer = _deposer(banc, capfd, _argv(banc, _source(banc)))
    assert err_deposer == err_reprise.replace(
        "sophia-reprendre : ", f"{PREFIXE}{DEPOSE}", 1
    )


@pytest.mark.parametrize("ou", ["refus_de_depot", "argument_invalide"])
def test_e2_refus_avant_depot_et_arguments_invalides_sans_prefixe(banc, capfd, ou):
    if ou == "refus_de_depot":
        code, _out, err = _deposer(
            banc, capfd, _argv(banc, _source(banc, _pdf(TAILLE_MAX_PDF + 1), "pdf"))
        )
        assert code == 1 and err == PDF_TROP_GRAND
    else:
        code, _out, err = _deposer(banc, capfd, ["--inconnue"])
        assert code == 2
    assert DEPOSE not in err


# --- 14-15 : stderr / stdout bloquants en processus, rl libre pendant le blocage ----

PILOTE = tr.PILOTE.replace(
    'sys.argv[0] = "sophia-reprendre"\nreprise.point_d_entree()',
    "from sophia import declenchement\n"
    'sys.argv[0] = "sophia-deposer"\n'
    "declenchement.point_d_entree()",
).replace(
    '        publie = nom[:64] + ".json"',
    '        if action == "panne":\n'
    '            raise OSError(5, "panne")\n'
    '        if action == "remplir_stdout":\n'
    "            import fcntl\n"
    "            drapeaux = fcntl.fcntl(1, fcntl.F_GETFL)\n"
    "            fcntl.fcntl(1, fcntl.F_SETFL, drapeaux | os.O_NONBLOCK)\n"
    "            for taille in (4096, 1):\n"
    "                try:\n"
    "                    while True:\n"
    '                        os.write(1, b"x" * taille)\n'
    "                except BlockingIOError:\n"
    "                    pass\n"
    "            fcntl.fcntl(1, fcntl.F_SETFL, drapeaux)\n"
    '        publie = nom[:64] + ".json"',
)


def test_pilote_reecrit():
    assert "declenchement.point_d_entree()" in PILOTE
    assert "reprise.point_d_entree()" not in PILOTE
    assert "remplir_stdout" in PILOTE


def _cfg(b, actions=None, attente=None) -> dict:
    cfg = {
        "depot": str(b.m.depot),
        "home": str(b.m.home),
        "sorties": str(b.m.sorties),
        "lus": str(b.m.racine / "lus.txt"),
        "actions": actions or {},
    }
    if attente is not None:
        cfg["attente"] = attente
    return cfg


def _env(b, cfg) -> dict:
    return {
        "PATH": str(b.m.outils),
        "LANG": "C.UTF-8",
        "HOME": str(b.m.racine),
        "BANC_REPRISE": json.dumps(cfg),
    }


def _processus(
    b, argv, *, actions=None, attente=None, redirections="", stdout=None, stderr=None
):
    commande = [
        tr.SH,
        "-c",
        'exec "$@"' + redirections,
        "sh",
        sys.executable,
        "-I",
        "-c",
        PILOTE,
        *argv,
    ]
    return subprocess.run(
        commande,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if stdout is None else stdout,
        stderr=subprocess.PIPE if stderr is None else stderr,
        timeout=DELAI,
        cwd=b.m.racine,
        env=_env(b, _cfg(b, actions, attente)),
        check=False,
    )


def _lire_tout(r: int) -> bytes:
    """Lit `r` jusqu'a la fin (borne par DELAI)."""
    os.set_blocking(r, False)
    lu = b""
    limite = time.monotonic() + DELAI
    while time.monotonic() < limite:
        try:
            bloc = os.read(r, 65536)
        except BlockingIOError:
            time.sleep(0.01)
            continue
        if not bloc:
            break
        lu += bloc
    return lu


def _bloque_verrou_libre(b, a, *, flux, actions):
    """Lance sophia-deposer, `flux` ('stdout' ou 'stderr') sur un tube que le banc ne
    lit pas avant d'avoir vu, au plus GUET_S, le document `a` lu (rl pris) puis rl
    libre processus vivant. Rend (libre_pendant_le_blocage, rc, stdout, stderr)."""
    r, w = tr._tube_plein() if flux == "stderr" else os.pipe()
    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", PILOTE, *_argv(b, _source(b))],
            stdin=subprocess.DEVNULL,
            stdout=w if flux == "stdout" else subprocess.PIPE,
            stderr=w if flux == "stderr" else subprocess.PIPE,
            cwd=b.m.racine,
            env=_env(b, _cfg(b, actions)),
        )
        os.close(w)
        w = -1
        libre_pendant_le_blocage = False
        limite = time.monotonic() + GUET_S
        while time.monotonic() < limite:
            if a in tr._lus(b):
                if proc.poll() is not None:
                    break
                if tr.verrou_libre(b):
                    libre_pendant_le_blocage = proc.poll() is None
                    break
            time.sleep(0.02)
        bloque = _lire_tout(r)
        rc = proc.wait(DELAI)
        autre = (proc.stdout if flux == "stderr" else proc.stderr).read()
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait(DELAI)
            for f in (proc.stdout, proc.stderr):
                if f is not None:
                    f.close()
        os.close(r)
        if w >= 0:
            os.close(w)
    if flux == "stderr":
        return libre_pendant_le_blocage, rc, autre, bloque
    return libre_pendant_le_blocage, rc, bloque, autre


def test_14_stderr_plein_le_verrou_tombe_avant_le_message(banc):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    libre, rc, out, err = _bloque_verrou_libre(
        banc, a, flux="stderr", actions={a: "panne"}
    )
    assert libre, "rl tenu pendant l'ecriture bloquee sur stderr"
    assert rc == 1
    assert out == f"{nom}\n".encode()
    assert err.lstrip(b"x") == ERREUR_EIO.encode()
    tr._sans_trace(err)
    assert tr.verrou_libre(banc)


def test_15_stdout_plein_le_verrou_tombe_avant_le_rapport(banc):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    libre, rc, out, err = _bloque_verrou_libre(
        banc, a, flux="stdout", actions={a: "remplir_stdout"}
    )
    assert libre, "rl tenu pendant l'ecriture bloquee du rapport sur stdout"
    assert rc == 0, err
    assert err == b""
    tete, _, reste = out.partition(b"\n")
    assert tete == nom.encode()
    rapport = f"traite {a}\ntraite {nom}\ndeja_faits_avant 0\n".encode()
    # Le pilote a bien rempli stdout sous rl : sans quoi rien n'aurait bloque.
    assert reste.startswith(b"x")
    assert reste.lstrip(b"x") == rapport
    assert tr.verrou_libre(banc)


# --- 16 : annonce du nom en echec -> 1, sans preparer_lecteur -----------------------


_ECRIRE = os.write


@pytest.mark.parametrize(
    "panne",
    [
        BrokenPipeError(errno.EPIPE, "rompu"),
        BlockingIOError(errno.EAGAIN, "plein"),
        OSError(errno.EBADF, "ferme"),
    ],
    ids=["epipe", "eagain", "ebadf"],
)
def test_16_annonce_en_echec_rend_un_sans_preparer(banc, capfd, monkeypatch, panne):
    nom = _nom(DOC)
    argv = _argv(banc, _source(banc))

    def ecrire(fd, donnees):
        if fd == 1:
            raise panne
        return _ECRIRE(fd, donnees)

    monkeypatch.setattr(os, "write", ecrire)
    capfd.readouterr()
    code = declenchement.main(argv)
    monkeypatch.setattr(os, "write", _ECRIRE)
    out, err = capfd.readouterr()
    assert (code, out, err) == (1, "", NOM_NON_RENDU)
    assert banc.preparations == [] and banc.vidages == []
    assert not (banc.m.lecteur / FICHIER_VERROU).exists()
    assert nom in os.listdir(banc.m.boite)


@pytest.mark.parametrize("apres_ecriture", [False, True], ids=["pendant", "apres"])
def test_16_interruption_de_l_annonce_dit_peut_etre_rendu(
    banc, capfd, monkeypatch, apres_ecriture
):
    nom = _nom(DOC)
    argv = _argv(banc, _source(banc))

    def ecrire(fd, donnees):
        if fd != 1:
            return _ECRIRE(fd, donnees)
        if apres_ecriture:
            assert _ECRIRE(fd, donnees) == len(donnees)
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "write", ecrire)
    capfd.readouterr()
    code = declenchement.main(argv)
    monkeypatch.setattr(os, "write", _ECRIRE)
    out, err = capfd.readouterr()
    assert (code, err) == (1, NOM_PEUT_ETRE_RENDU)
    assert out == (f"{nom}\n" if apres_ecriture else "")
    assert banc.preparations == [] and banc.vidages == []
    assert nom in os.listdir(banc.m.boite)


def test_16_en_processus_stdout_ferme_rend_un_sans_prendre_le_verrou(banc):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    fini = _processus(banc, _argv(banc, _source(banc)), redirections=" >&-")
    assert fini.returncode == 1, fini.stderr
    assert fini.stderr.decode() == NOM_NON_RENDU
    tr._sans_trace(fini.stderr)
    assert tr._lus(banc) == []
    assert not (banc.m.lecteur / FICHIER_VERROU).exists()
    assert sorted(os.listdir(banc.m.boite)) == sorted([a, nom])


def test_16_le_nom_sort_avant_la_preparation_et_le_rapport_apres(
    banc, capfd, monkeypatch
):
    ordre = []
    annoncer_nom = declenchement._annoncer
    annoncer_rapport = reprise._annoncer
    preparer = reprise.preparer_lecteur

    def nom(texte):
        ordre.append(("nom", tr._rl_libre(banc)))
        return annoncer_nom(texte)

    def rapport(texte):
        ordre.append(("rapport", tr._rl_libre(banc)))
        return annoncer_rapport(texte)

    def preparation(*a, **kw):
        ordre.append(("preparer", True))
        return preparer(*a, **kw)

    monkeypatch.setattr(declenchement, "_annoncer", nom)
    monkeypatch.setattr(reprise, "_annoncer", rapport)
    monkeypatch.setattr(reprise, "preparer_lecteur", preparation)
    code, out, _err = _deposer(banc, capfd, _argv(banc, _source(banc)))
    assert code == 0
    assert ordre == [("nom", True), ("preparer", True), ("rapport", True)]
    assert out.startswith(f"{_nom(DOC)}\n")


# --- 17 : un seul preparer, un seul vider, sans relance ------------------------------


@pytest.mark.parametrize(
    "issue", ["fait", "arret_systemique", "arret_publication", "panne", "occupe"]
)
def test_17_un_seul_preparer_et_un_seul_vider(banc, capfd, monkeypatch, issue):
    a, b = banc.deposer(2)
    argv = _argv(banc, _source(banc))
    if issue == "arret_systemique":
        banc.script[a] = tr.systemique()
    elif issue == "arret_publication":
        banc.script[a] = LectureEchouee(Issue.SYSTEMIQUE, CodeLecture.PUBLICATION)
    elif issue == "panne":
        banc.script[b] = RuntimeError("panne")
    if issue == "occupe":
        monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", 0.05)
        with _detenteur(banc.m.lecteur):
            code = _deposer(banc, capfd, argv)[0]
        assert code == 3
        assert len(banc.preparations) == 1 and banc.vidages == []
        return
    code, out, _err = _deposer(banc, capfd, argv)
    attendu = {"fait": 0, "arret_systemique": 4, "arret_publication": 4, "panne": 1}
    assert code == attendu[issue]
    if issue == "arret_publication":
        assert f"arret {a} systemique publication -\n" in out
    assert len(banc.preparations) == 1
    assert len(banc.vidages) == 1
    assert len(banc.fabriques) == 1
    assert len(banc.lus) == len(set(banc.lus))


# --- 18 : N3, strictement sequentiel ---------------------------------------------------


def test_18_mono_fil_ni_fil_ni_fork_ni_signal(banc, capfd, monkeypatch):
    banc.deposer(2)
    demarres, forks, signaux = [], [], []
    reel_start = threading.Thread.start
    reel_signal = signal.signal

    def start(self, *x, **kw):
        demarres.append(self)
        return reel_start(self, *x, **kw)

    def fork(*x, **kw):
        forks.append(x)
        raise AssertionError("fork pendant sophia-deposer")

    def poser_signal(numero, gestionnaire):
        signaux.append(numero)
        return reel_signal(numero, gestionnaire)

    fils = []
    vrai_lire = banc.lire

    def lire(nom):
        fils.append(threading.get_ident())
        return vrai_lire(nom)

    monkeypatch.setattr(banc, "lire", lire)
    argv = _argv(banc, _source(banc))
    avant_sigint = signal.getsignal(signal.SIGINT)
    avant_masque = signal.pthread_sigmask(signal.SIG_BLOCK, set())
    avant_fils = set(threading.enumerate())
    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(os, "fork", fork)
    monkeypatch.setattr(signal, "signal", poser_signal)
    code = _deposer(banc, capfd, argv)[0]
    assert code == 0
    assert demarres == [] and forks == [] and signaux == []
    assert signal.getsignal(signal.SIGINT) is avant_sigint
    assert signal.pthread_sigmask(signal.SIG_BLOCK, set()) == avant_masque
    assert set(threading.enumerate()) == avant_fils
    assert len(fils) == 3 and set(fils) == {threading.get_ident()}


# --- 19 : stdout ASCII, sans '/', ligne du nom puis grammaire de reprise ------------


@pytest.mark.parametrize("issue", ["fait", "arret", "occupe", "panne"])
def test_19_stdout_ascii_sans_barre_et_de_forme_fermee(banc, capfd, monkeypatch, issue):
    a, _b = banc.deposer(2)
    if issue == "arret":
        banc.script[a] = tr.systemique()
    elif issue == "panne":
        banc.script[a] = RuntimeError(f"panne {banc.m.racine}")
    argv = _argv(banc, _source(banc))
    if issue == "occupe":
        monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", 0.05)
        with _detenteur(banc.m.lecteur):
            code, out, err = _deposer(banc, capfd, argv)
    else:
        code, out, err = _deposer(banc, capfd, argv)
    assert out.isascii() and "/" not in out
    for fragment in (ORIGINE, str(banc.m.racine)):
        assert fragment not in out
    tete, _, reste = out.partition("\n")
    assert NOM_DOCUMENT.fullmatch(tete)
    if issue in ("fait", "arret"):
        tr._exiger_forme(reste)
    else:
        assert reste == ""
    if code != 0:
        _sans_fuite(banc, err)


# --- 20 : depot reste bibliotheque, sans lanceur ni Lecteur -------------------------


def test_20_importer_depot_ne_charge_ni_lanceur_ni_lecteur():
    code = (
        "import json, sys, sophia.depot\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.startswith('sophia'))))"
    )
    fini = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        timeout=DELAI,
        check=False,
    )
    assert fini.returncode == 0, fini.stderr
    charges = set(json.loads(fini.stdout))
    assert "sophia.depot" in charges
    for interdit in (
        "sophia.lanceur",
        "sophia.lecteur_claude_code",
        "sophia.reprise",
        "sophia.vidage",
        "sophia.declenchement",
    ):
        assert interdit not in charges, interdit


# --- 21 : la roue, le module -------------------------------------------------------


def test_21_le_projet_expose_sophia_deposer_par_declenchement():
    from importlib.metadata import entry_points

    projet = tomllib.loads((RACINE_DEPOT / "pyproject.toml").read_text())
    assert projet["project"]["scripts"]["sophia-deposer"] == (
        "sophia.declenchement:point_d_entree"
    )
    (script,) = entry_points(group="console_scripts", name="sophia-deposer")
    assert script.load() is declenchement.point_d_entree


def test_21_le_module_se_lance_et_refuse_sans_argument(tmp_path):
    fini = subprocess.run(
        [sys.executable, "-I", "-m", "sophia.declenchement"],
        capture_output=True,
        timeout=DELAI,
        cwd=tmp_path,
        env={"PATH": "/nonexistent", "HOME": str(tmp_path), "LANG": "C.UTF-8"},
        check=False,
    )
    assert (fini.returncode, fini.stdout, fini.stderr) == (2, b"", ARGUMENTS.encode())


# --- Codes reels en processus (point_d_entree, _terminer) ---------------------------


def test_codes_reels_fait_zero(banc):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    fini = _processus(banc, _argv(banc, _source(banc)))
    assert fini.returncode == 0, fini.stderr
    assert (
        fini.stdout == f"{nom}\ntraite {a}\ntraite {nom}\ndeja_faits_avant 0\n".encode()
    )
    assert fini.stderr == b""
    assert tr.verrou_libre(banc)


def test_codes_reels_occupe_trois(banc):
    nom = _nom(DOC)
    with _detenteur(banc.m.lecteur):
        fini = _processus(banc, _argv(banc, _source(banc)), attente=0.2)
    assert fini.returncode == 3, fini.stderr
    assert fini.stdout == f"{nom}\n".encode()
    assert fini.stderr.decode() == OCCUPE
    assert tr._lus(banc) == []
    assert nom in os.listdir(banc.m.boite)


def test_codes_reels_arrete_quatre(banc):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    fini = _processus(banc, _argv(banc, _source(banc)), actions={a: "systemique"})
    assert fini.returncode == 4, fini.stderr
    assert (
        fini.stdout
        == (
            f"{nom}\ndeja_faits_avant 0\narret {a} systemique moteur_arrete -\n"
            f"non_traite {nom}\n"
        ).encode()
    )
    assert fini.stderr.decode() == ARRETE


@pytest.mark.parametrize("etat", ["ferme", "tube_rompu", "plein"])
@pytest.mark.parametrize("issue", ["fait", "arrete", "refus", "occupe"])
def test_codes_reels_stderr_indisponible_ne_change_pas_le_code(banc, issue, etat):
    (a,) = banc.deposer(1)
    nom = _nom(DOC)
    contenu = b"\xff\xfe" if issue == "refus" else DOC
    argv = _argv(banc, _source(banc, contenu))
    actions = {a: "systemique"} if issue == "arrete" else {}
    pile: list[int] = []
    try:
        erreur, redirections = tr._flux_casse(etat, pile)
        redirections = redirections.replace(">&-", "2>&-")
        if issue == "occupe":
            with _detenteur(banc.m.lecteur):
                fini = _processus(
                    banc, argv, attente=0.05, stderr=erreur, redirections=redirections
                )
        else:
            fini = _processus(
                banc, argv, actions=actions, stderr=erreur, redirections=redirections
            )
    finally:
        for descripteur in pile:
            os.close(descripteur)
    attendu = {"fait": 0, "arrete": 4, "refus": 1, "occupe": 3}[issue]
    assert fini.returncode == attendu
    sortie = {
        "fait": f"{nom}\ntraite {a}\ntraite {nom}\ndeja_faits_avant 0\n",
        "arrete": (
            f"{nom}\ndeja_faits_avant 0\narret {a} systemique moteur_arrete -\n"
            f"non_traite {nom}\n"
        ),
        "refus": "",
        "occupe": f"{nom}\n",
    }[issue]
    assert fini.stdout == sortie.encode()
    assert tr._rl_libre(banc)


# --- Frontiere UTF-8 (lot « restes V0-3e2 », bancs boite noire 3, 4) -----------------


# Contrat R-b (lot Residus, SF2) : `(encodage <detail>)`, `lanceur.DetailEncodage`,
# jamais la valeur ni le nom de la variable.
@pytest.mark.parametrize(
    ("variables", "detail"),
    [
        ({"LC_ALL": "C.UTF-8", "LC_TIME": "fr_BE"}, "locale"),
        ({"HOME": "/h\udcff"}, "valeur"),
        ({"LC_\udcff": "fr"}, "nom"),
    ],
    ids=["locale-sans-utf8", "home-octet-invalide", "nom-octet-invalide"],
)
def test_non_utf8_transmis_au_moteur_depose_puis_refuse_sans_moteur(
    banc, capfd, monkeypatch, variables, detail
):
    for cle, valeur in variables.items():
        monkeypatch.setenv(cle, valeur)
    nom = _nom(DOC)
    code, out, err = _deposer(banc, capfd, _argv(banc, _source(banc)))
    assert (code, out) == (1, f"{nom}\n")
    assert err == PREFIXE + DEPOSE + f"preparation refusee (encodage {detail})\n"
    assert nom in os.listdir(banc.m.boite)
    assert not list(banc.m.racine.rglob(FICHIER_VERROU))
    assert banc.m.appels() == []
    assert banc.lus == [] and banc.vidages == []


@pytest.mark.parametrize(
    "args", [[], ["--option-inconnue"]], ids=["sans-args", "invalides"]
)
def test_encodage_ascii_sans_locale_installee_ne_depose_rien_et_rend_un(banc, args):
    avant = banc.m.arbre(banc.m.racine)
    fini = tr._sous_locale_iso(
        banc.m.racine, "sophia.declenchement", args, tr.ENV_ENCODAGE_ASCII
    )
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert fini.stderr == b"sophia-deposer : encodage des fichiers non UTF-8 (locale)\n"
    assert banc.m.arbre(banc.m.racine) == avant


@pytest.mark.parametrize(
    "args", [[], ["--option-inconnue"]], ids=["sans-args", "invalides"]
)
def test_encodage_des_fichiers_non_utf8_ne_depose_rien_et_rend_un(banc, args):
    if not tr._locale_iso_presente():
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")
    avant = banc.m.arbre(banc.m.racine)
    fini = tr._sous_locale_iso(banc.m.racine, "sophia.declenchement", args)
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert fini.stderr == b"sophia-deposer : encodage des fichiers non UTF-8 (locale)\n"
    assert banc.m.arbre(banc.m.racine) == avant


def test_encodage_des_fichiers_non_utf8_avec_arguments_valides_ne_depose_rien(banc):
    if not tr._locale_iso_presente():
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")
    argv = _argv(banc, _source(banc))
    avant = banc.m.arbre(banc.m.racine)
    fini = tr._sous_locale_iso(banc.m.racine, "sophia.declenchement", argv)
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert fini.stderr == b"sophia-deposer : encodage des fichiers non UTF-8 (locale)\n"
    assert banc.m.arbre(banc.m.racine) == avant
