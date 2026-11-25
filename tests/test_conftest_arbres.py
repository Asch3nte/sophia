"""Le filet commun `conftest.arbres_temporaires_rouverts` (SF6, lot Residus).

Contrat : un banc qui ferme un sous-arbre de son `tmp_path` (0o000, 0o300, 0o500)
puis echoue AVANT sa propre remise du mode laisse un arbre supprimable ; le filet
ne suit pas les liens. Le banc interne tourne dans un pytest separe (sous-processus,
`--basetemp` dans le `tmp_path` de ce banc) : son echec ne touche pas cette session,
et l'arbre se juge apres sa fin, teardown compris. Le conftest interne n'emprunte au
conftest du depot que la fixture jugee, par chemin.
"""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

CONFTEST = Path(__file__).resolve().parent / "conftest.py"
DELAI = 60.0

CONFTEST_INTERNE = f"""
import importlib.util

_spec = importlib.util.spec_from_file_location("conftest_du_depot", {str(CONFTEST)!r})
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
arbres_temporaires_rouverts = _mod.arbres_temporaires_rouverts
"""

BANCS_INTERNES = """
import os
from pathlib import Path

import pytest


def _arbre(racine):
    a = racine / "a"
    b = a / "b"
    b.mkdir(parents=True)
    (b / "f").write_text("x")
    return a, b


@pytest.mark.parametrize("bas,haut", [(0o000, 0o500), (0o300, 0o000), (0o500, 0o300)])
def test_ferme_puis_echoue(tmp_path, bas, haut):
    a, b = _arbre(tmp_path)
    b.chmod(bas)
    a.chmod(haut)
    raise AssertionError("echec avant la remise du mode")


def test_racine_fermee_puis_echoue(tmp_path):
    _arbre(tmp_path)
    tmp_path.chmod(0o000)
    raise AssertionError("echec avant la remise du mode")


@pytest.fixture
def memoire(tmp_path):
    return tmp_path


def test_tmp_path_par_une_autre_fixture(memoire):
    a, b = _arbre(memoire)
    b.chmod(0o000)
    a.chmod(0o500)
    raise AssertionError("echec avant la remise du mode")


def test_un_lien_n_est_pas_suivi(tmp_path):
    a, b = _arbre(tmp_path)
    (tmp_path / "lien").symlink_to(os.environ["EXTERIEUR"])
    b.chmod(0o000)
    raise AssertionError("echec avant la remise du mode")
"""

N_INTERNES = 6


BANC_CHMOD_REFUSE = """
import os


def test_chmod_refuse_a_la_reouverture(tmp_path):
    (tmp_path / "sous").mkdir()

    def refuse(*_a, **_k):
        raise PermissionError("chmod refuse")

    os.chmod = refuse  # sous-processus jetable : jamais restaure
"""


BANC_LSTAT_REFUSE = """
import os


def test_lstat_refuse_a_la_reouverture(tmp_path):
    (tmp_path / "sous").mkdir()
    vrai = os.lstat

    def refuse(chemin, *a, **k):
        if os.fspath(chemin).endswith("sous"):
            raise OSError(36, "File name too long")
        return vrai(chemin, *a, **k)

    os.lstat = refuse  # sous-processus jetable : jamais restaure
"""

BANC_QUI_PASSE = """
def test_ferme_puis_passe(tmp_path):
    a = tmp_path / "a"
    b = a / "b"
    b.mkdir(parents=True)
    (b / "f").write_text("x")
    b.chmod(0o000)
    a.chmod(0o500)
    # Le banc passe sans remettre le mode : le rmtree de `tmp_path` (politique
    # `failed`) ne doit pas echouer en silence sur le sous-arbre ferme.
"""


def _lancer(
    tmp_path: Path,
    exterieur: Path,
    bancs: str = BANCS_INTERNES,
    options: tuple[str, ...] = (),
    conftest: str = CONFTEST_INTERNE,
) -> subprocess.CompletedProcess:
    projet = tmp_path / "projet"
    projet.mkdir()
    (projet / "conftest.py").write_text(conftest)
    (projet / "test_interne.py").write_text(bancs)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env["EXTERIEUR"] = str(exterieur)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--basetemp={tmp_path / 'base'}",
            *options,
            "test_interne.py",
        ],
        cwd=projet,
        env=env,
        capture_output=True,
        text=True,
        timeout=DELAI,
        check=False,
    )


def _leve(erreur):
    raise erreur


def test_un_banc_qui_echoue_avant_sa_remise_laisse_un_arbre_supprimable(tmp_path):
    exterieur = tmp_path / "exterieur"
    exterieur.mkdir()
    exterieur.chmod(0o500)
    try:
        sortie = _lancer(tmp_path, exterieur)
        # Les bancs internes ont bien echoue avant leur remise, et seulement eux.
        assert sortie.returncode == 1, sortie.stdout[-2000:] + sortie.stderr[-2000:]
        assert f"{N_INTERNES} failed" in sortie.stdout, sortie.stdout[-2000:]
        assert "error" not in sortie.stdout.splitlines()[-1], sortie.stdout[-2000:]

        base = tmp_path / "base"
        fichiers = 0
        # `onerror` leve : un repertoire reste infranchissable fait rougir le banc.
        for racine, reps, noms in os.walk(base, onerror=_leve):
            mode = stat.S_IMODE(os.lstat(racine).st_mode)
            assert mode & 0o700 == 0o700, (racine, oct(mode))
            fichiers += noms.count("f")
        assert fichiers == N_INTERNES
        # Le lien n'est pas suivi : la cible exterieure garde son mode.
        assert stat.S_IMODE(os.lstat(exterieur).st_mode) == 0o500
        shutil.rmtree(base, onexc=lambda *a: _leve(a[2]))
        assert not base.exists()
    finally:
        exterieur.chmod(0o700)


def test_une_reouverture_qui_echoue_est_signalee_et_non_avalee(tmp_path):
    sortie = _lancer(tmp_path, tmp_path, BANC_CHMOD_REFUSE)
    texte = sortie.stdout + sortie.stderr
    # Le banc passe : l'echec de reouverture n'est qu'un avertissement, visible.
    assert sortie.returncode == 0, texte[-2000:]
    assert "rouvrir_arbre : arbre non rouvert (PermissionError)" in texte, texte[-2000:]
    # Le chemin relatif a tmp_path est donne, pas l'absolu.
    assert "(PermissionError) : ./." in texte
    assert f"{tmp_path}" not in texte.split("rouvrir_arbre :", 1)[1].splitlines()[0]


def test_lstat_qui_echoue_est_signale_et_non_saute(tmp_path):
    sortie = _lancer(tmp_path, tmp_path, BANC_LSTAT_REFUSE)
    texte = sortie.stdout + sortie.stderr
    assert sortie.returncode == 0, texte[-2000:]
    assert "rouvrir_arbre : arbre non rouvert (OSError) : ./sous" in texte, texte[
        -2000:
    ]


def _fichiers_restants(base: Path) -> list[str]:
    return [
        os.path.join(racine, nom)
        for racine, _reps, noms in os.walk(base, onerror=_leve)
        for nom in noms
    ]


def test_un_banc_qui_passe_ne_laisse_aucun_fichier_sous_la_politique_du_depot(tmp_path):
    # Politique du depot (pyproject) : `failed` supprime `tmp_path` au teardown des
    # bancs qui passent ; ce rmtree echoue en silence sur un sous-arbre ferme, sauf
    # si le filet a fini avant lui.
    sortie = _lancer(
        tmp_path,
        tmp_path,
        BANC_QUI_PASSE,
        options=("-o", "tmp_path_retention_policy=failed"),
    )
    texte = sortie.stdout + sortie.stderr
    assert sortie.returncode == 0, texte[-2000:]
    base = tmp_path / "base"
    assert _fichiers_restants(base) == [], texte[-2000:]
