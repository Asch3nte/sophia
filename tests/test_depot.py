"""Depot `sophia-deposer` : contrat V0-2b1 C2 et choix du depot (rapport implementeur).

`sophia-deposer <7 options> -- <fichier>` (SL4b2f, `declenchement`) : type deduit du
contenu, nom `<sha256>.<ext>`, mode 0400, publication sans ecrasement, boite verifiee
sous `--repertoire-lecteur`, nom d'origine nulle part. Les bancs appellent
`declenchement.main` en processus (stdout, stderr, code) ; ceux qui pourraient
bloquer, et ceux des codes d'argument, en sous-processus borne (`PILOTE`).

Ici le vidage qui suit un depot fait (`declenchement._vider_une_fois`) est remplace
par un faux qui consigne son appel et rend 0 : ce fichier garde le contrat du depot
et de l'annonce du nom ; la composition avec le vrai vidage est dans
`test_declenchement.py`. Les six autres options designent des chemins absolus jamais
crees : un vidage reel par erreur n'y trouverait rien.
"""

import errno
import hashlib
import os
import stat
import subprocess
import sys

import pytest

from sophia import declenchement, repertoires

MIO = 1024 * 1024
TAILLE_MAX = 10 * MIO  # decision de la personne du 2026-11-09, recopiee
ORIGINE = "TEMOIN_origine_Kx7v3Q"
DELAI_PROCESSUS = 20

PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
TXT = "relevé de compte\n".encode()


def _attendu(contenu, extension):
    return f"{hashlib.sha256(contenu).hexdigest()}.{extension}"


# --- Commande : 7 options requises (reprise._OPTIONS) puis `--` et le fichier --------


def _options(run):
    """Les sept options ; `run` est le repertoire du Lecteur, les six autres des
    chemins absolus voisins, jamais crees (le vidage est remplace)."""
    sophia = run.parent / "sophia"
    return [
        "--repertoire-execution",
        str(sophia / "run"),
        "--config-dir",
        str(sophia / "config"),
        "--journal",
        str(sophia / "journal"),
        "--repertoire-lecteur",
        str(run),
        "--magasin",
        str(sophia / "magasin"),
        "--sorties",
        str(sophia / "sorties"),
        "--quarantaine",
        str(sophia / "quarantaine"),
    ]


def _argv(run, *fin):
    return [*_options(run), "--", *map(str, fin)]


def _fichier_vidages(tmp_path):
    return tmp_path / "vidages.txt"


def _vidages(tmp_path):
    """Les appels du vidage factice (un `prog` par ligne), en processus ou non."""
    fichier = _fichier_vidages(tmp_path)
    return fichier.read_text().split() if fichier.exists() else []


@pytest.fixture(autouse=True)
def vidage_factice(tmp_path, monkeypatch):
    def vider_une_fois(prog, chemins, occupe, depose=""):
        with open(_fichier_vidages(tmp_path), "a") as journal:
            journal.write(prog + "\n")
        return 0

    monkeypatch.setattr(declenchement, "_vider_une_fois", vider_une_fois)


# Meme faux en sous-processus : `prelude` s'execute avant, puis `point_d_entree`.
_PILOTE = """
import os, signal, sys
from sophia import declenchement
{prelude}
def _vider_une_fois(prog, chemins, occupe, depose=""):
    with open(os.environ["BANC_VIDAGES"], "a") as journal:
        journal.write(prog + "\\n")
    return 0
declenchement._vider_une_fois = _vider_une_fois
sys.argv[0] = "sophia-deposer"
{fin}
"""


def _pilote(prelude="", fin="declenchement.point_d_entree()"):
    return _PILOTE.format(prelude=prelude, fin=fin)


PILOTE = _pilote()


def _env(tmp_path, path="/nonexistent"):
    return {
        "PATH": path,
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "BANC_VIDAGES": str(_fichier_vidages(tmp_path)),
    }


@pytest.fixture
def lieux(tmp_path):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    if not hasattr(os, "O_TMPFILE"):
        pytest.skip("O_TMPFILE absent de cette plateforme")
    try:
        os.close(os.open(run, os.O_TMPFILE | os.O_WRONLY, 0o600))
    except OSError as erreur:
        if erreur.errno in (errno.EOPNOTSUPP, errno.EISDIR, errno.EINVAL):
            pytest.skip(f"O_TMPFILE non pris en charge sous tmp_path ({erreur.errno})")
        raise
    boite = run / "boite_entree"
    boite.mkdir(mode=0o700)
    sources = tmp_path / "sources"
    sources.mkdir()
    return run, boite, sources


def _source(sources, contenu, extension="pdf"):
    chemin = sources / f"{ORIGINE}.{extension}"
    chemin.write_bytes(contenu)
    return chemin


def _main(run, source, capfd):
    code = declenchement.main(_argv(run, source))
    sortie = capfd.readouterr()
    return code, sortie.out, sortie.err


def _contenu_de(repertoire):
    return sorted(os.listdir(repertoire))


def _refus_propre(run, boite, source, code, out, err, *, boite_attendue=()):
    """Refus : code 1, rien sur stdout, message court sans chemin ni nom d'origine,
    aucun reste dans la boite ni dans le repertoire d'execution."""
    assert code == 1
    assert out == ""
    assert err.strip(), "refus sans message"
    assert len(err) < 200
    for fragment in (str(source), source.name, ORIGINE, str(run), "Traceback"):
        assert fragment not in err, fragment
    assert _contenu_de(run) == ["boite_entree"]
    if boite.is_dir() and not boite.is_symlink():
        assert _contenu_de(boite) == sorted(boite_attendue)
    # Refus : aucun vidage (contrat SL4b2f, refus -> 1 sans vidage).
    assert _vidages(run.parent) == []


# --- Types deduits du contenu ---------------------------------------------------------


@pytest.mark.parametrize(
    "contenu,extension",
    [(PDF, "pdf"), (PNG, "png"), (JPG, "jpg"), (TXT, "txt"), (b"", "txt")],
    ids=["pdf", "png", "jpg", "txt", "vide"],
)
def test_depose_sous_l_empreinte_avec_l_extension_du_contenu(
    lieux, capfd, contenu, extension
):
    run, boite, sources = lieux
    source = _source(sources, contenu, "bin")
    code, out, err = _main(run, source, capfd)
    nom = _attendu(contenu, extension)
    assert (code, out, err) == (0, nom + "\n", "")
    assert _contenu_de(boite) == [nom]
    assert _contenu_de(run) == ["boite_entree"]
    etat = os.lstat(boite / nom)
    assert stat.S_ISREG(etat.st_mode)
    assert stat.S_IMODE(etat.st_mode) == 0o400
    assert etat.st_nlink == 1
    assert (boite / nom).read_bytes() == contenu
    # La source n'est pas touchee.
    assert source.read_bytes() == contenu


@pytest.mark.parametrize(
    "contenu,origine,extension",
    [
        (PNG, "pdf", "png"),
        (PDF, "txt", "pdf"),
        (TXT, "jpg", "txt"),
        (JPG, "png", "jpg"),
    ],
)
def test_le_nom_d_origine_trompeur_ne_decide_pas_du_type(
    lieux, capfd, contenu, origine, extension
):
    run, boite, sources = lieux
    code, out, _ = _main(run, _source(sources, contenu, origine), capfd)
    assert (code, out) == (0, _attendu(contenu, extension) + "\n")
    assert _contenu_de(boite) == [_attendu(contenu, extension)]


@pytest.mark.parametrize(
    "contenu",
    [
        b"GIF89a\x01\x00\x01\x00\x80\xff\x00",
        b"releve\xff\n",
        b"\x89PNG\r\n",  # signature PNG tronquee : pas de l'UTF-8 non plus
        b"\xff\xd8",  # signature JPEG tronquee
        b"\xc0\xaf",  # UTF-8 surlong
        b"\xed\xa0\x80",  # demi-substitut code en UTF-8
        b"abc\xe2\x82",  # sequence coupee en fin
    ],
    ids=[
        "gif",
        "utf8_invalide",
        "png_tronque",
        "jpg_tronque",
        "surlong",
        "substitut",
        "coupe",
    ],
)
def test_un_contenu_hors_liste_est_refuse_sans_reste(lieux, capfd, contenu):
    run, boite, sources = lieux
    source = _source(sources, contenu)
    _refus_propre(run, boite, source, *_main(run, source, capfd))


# --- Taille ----------------------------------------------------------------------------


def test_taille_max_pile_deposee(lieux, capfd):
    run, boite, sources = lieux
    contenu = b"a" * TAILLE_MAX
    code, out, _ = _main(run, _source(sources, contenu, "txt"), capfd)
    assert (code, out) == (0, _attendu(contenu, "txt") + "\n")
    assert (boite / _attendu(contenu, "txt")).read_bytes() == contenu


def test_taille_max_plus_un_refusee_sans_reste(lieux, capfd):
    run, boite, sources = lieux
    source = _source(sources, b"a" * (TAILLE_MAX + 1), "txt")
    _refus_propre(run, boite, source, *_main(run, source, capfd))


# --- Depot repete ----------------------------------------------------------------------


def test_un_depot_repete_reussit_sans_reecrire(lieux, capfd):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    nom = _attendu(PDF, "pdf")
    assert _main(run, source, capfd)[:2] == (0, nom + "\n")
    avant = os.lstat(boite / nom)
    assert _main(run, source, capfd) == (0, nom + "\n", "")
    apres = os.lstat(boite / nom)
    assert (apres.st_ino, apres.st_mtime_ns, apres.st_ctime_ns, apres.st_nlink) == (
        avant.st_ino,
        avant.st_mtime_ns,
        avant.st_ctime_ns,
        1,
    )
    assert (boite / nom).read_bytes() == PDF
    assert _contenu_de(boite) == [nom]
    assert _contenu_de(run) == ["boite_entree"]


def test_un_nom_deja_present_n_est_jamais_ecrase(lieux, capfd):
    # Un fichier deja pose sous le nom (autre contenu) : jamais ecrase. Depuis R1 le
    # depot le refuse (code 1) ; le detail des ecarts est dans les bancs R1 plus bas.
    run, boite, sources = lieux
    nom = _attendu(PDF, "pdf")
    present = boite / nom
    present.write_bytes(b"autre")
    present.chmod(0o400)
    ino = os.lstat(present).st_ino
    _main(run, _source(sources, PDF), capfd)
    assert present.read_bytes() == b"autre"
    assert os.lstat(present).st_ino == ino
    assert _contenu_de(boite) == [nom]
    assert _contenu_de(run) == ["boite_entree"]


# --- Source non reguliere --------------------------------------------------------------


def _deposer_processus(tmp_path, *arguments):
    return subprocess.run(
        [sys.executable, "-I", "-c", PILOTE, *map(str, arguments)],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=tmp_path,
        env=_env(tmp_path),
        check=False,
    )


def test_une_source_fifo_est_refusee_sans_bloquer(lieux, tmp_path):
    run, boite, sources = lieux
    fifo = sources / f"{ORIGINE}.pdf"
    os.mkfifo(fifo, 0o600)
    # Un depot qui ouvre le FIFO sans O_NONBLOCK attend un ecrivain : TimeoutExpired.
    fini = _deposer_processus(tmp_path, *_argv(run, fifo))
    _refus_propre(
        run, boite, fifo, fini.returncode, fini.stdout.decode(), fini.stderr.decode()
    )


@pytest.mark.parametrize("maniere", ["repertoire", "absente"])
def test_une_source_non_reguliere_ou_absente_est_refusee(lieux, capfd, maniere):
    run, boite, sources = lieux
    source = sources / f"{ORIGINE}.pdf"
    if maniere == "repertoire":
        source.mkdir()
    _refus_propre(run, boite, source, *_main(run, source, capfd))


# --- Boite verifiee avant ecriture -----------------------------------------------------


def _boite_absente(run, boite, ailleurs):
    boite.rmdir()


def _boite_lien(run, boite, ailleurs):
    boite.rmdir()
    boite.symlink_to(ailleurs)


def _boite_fichier(run, boite, ailleurs):
    boite.rmdir()
    boite.write_bytes(b"")


def _boite_mode(mode):
    def fabrique(run, boite, ailleurs):
        boite.chmod(mode)

    return fabrique


MAUVAISES_BOITES = {
    "absente": _boite_absente,
    "lien": _boite_lien,
    "fichier": _boite_fichier,
    **{
        f"mode_{m:o}": _boite_mode(m)
        for m in (0o750, 0o770, 0o705, 0o701, 0o710, 0o777)
    },
}


@pytest.mark.parametrize("cas", MAUVAISES_BOITES)
def test_une_boite_non_conforme_est_refusee_sans_ecrire(lieux, tmp_path, capfd, cas):
    run, boite, sources = lieux
    ailleurs = tmp_path / "ailleurs"
    ailleurs.mkdir(mode=0o700)
    MAUVAISES_BOITES[cas](run, boite, ailleurs)
    source = _source(sources, PDF)
    code, out, err = _main(run, source, capfd)
    assert code == 1
    assert out == ""
    for fragment in (str(source), ORIGINE, str(run)):
        assert fragment not in err
    assert _contenu_de(ailleurs) == []
    assert _contenu_de(run) == (["boite_entree"] if cas != "absente" else [])
    if boite.is_dir() and not boite.is_symlink():
        assert _contenu_de(boite) == []


def test_une_boite_d_un_autre_compte_est_refusee(lieux, capfd):
    if os.geteuid() != 0:
        pytest.skip("donner la boite a un autre compte demande root")
    run, boite, sources = lieux
    os.chown(boite, 65534, 65534)
    source = _source(sources, PDF)
    _refus_propre(run, boite, source, *_main(run, source, capfd))


def test_un_repertoire_d_execution_absent_est_refuse(tmp_path, capfd):
    source = tmp_path / f"{ORIGINE}.pdf"
    source.write_bytes(PDF)
    code, out, err = _main(tmp_path / "absent", source, capfd)
    assert (code, out) == (1, "")
    assert ORIGINE not in err and str(tmp_path) not in err
    assert not (tmp_path / "absent").exists()


# --- Codes de sortie, en sous-processus -------------------------------------------------


def test_le_module_depose_et_sort_a_zero(lieux, tmp_path):
    run, boite, sources = lieux
    source = _source(sources, PNG, "pdf")
    fini = _deposer_processus(tmp_path, *_argv(run, source))
    nom = _attendu(PNG, "png")
    assert (fini.returncode, fini.stdout, fini.stderr) == (
        0,
        (nom + "\n").encode(),
        b"",
    )
    assert (boite / nom).read_bytes() == PNG
    # Depot fait, nom annonce : un seul vidage, par sophia-deposer.
    assert _vidages(tmp_path) == ["sophia-deposer"]


def test_le_module_refuse_a_un(lieux, tmp_path):
    run, boite, sources = lieux
    source = _source(sources, b"\xff\xfe")
    fini = _deposer_processus(tmp_path, *_argv(run, source))
    _refus_propre(
        run, boite, source, fini.returncode, fini.stdout.decode(), fini.stderr.decode()
    )


def _sans(options, option):
    i = options.index(option)
    return options[:i] + options[i + 2 :]


@pytest.mark.parametrize(
    "cas", ["aucun", "sans_fichier", "sans_lecteur", "sans_quarantaine", "ancienne"]
)
def test_un_argument_manquant_sort_a_deux(lieux, tmp_path, cas):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    arguments = {
        "aucun": (),
        "sans_fichier": (*_options(run), "--"),
        "sans_lecteur": (*_sans(_options(run), "--repertoire-lecteur"), "--", source),
        "sans_quarantaine": (*_sans(_options(run), "--quarantaine"), "--", source),
        # Ancienne forme : `--repertoire-execution <lecteur> -- <fichier>` seule.
        "ancienne": ("--repertoire-execution", run, "--", source),
    }[cas]
    fini = _deposer_processus(tmp_path, *arguments)
    assert fini.returncode == 2
    assert fini.stdout == b""
    assert fini.stderr == b"sophia-deposer : arguments invalides\n"
    assert _contenu_de(boite) == []
    assert _contenu_de(run) == ["boite_entree"]
    assert _vidages(tmp_path) == []


# --- R1 : un nom deja present est verifie, pas cru -----------------------------------


def test_r1_nom_present_conforme_est_un_succes_intact(lieux, capfd):
    run, boite, sources = lieux
    nom = _attendu(PDF, "pdf")
    (boite / nom).write_bytes(PDF)
    (boite / nom).chmod(0o400)
    avant = os.lstat(boite / nom)
    assert _main(run, _source(sources, PDF), capfd) == (0, nom + "\n", "")
    apres = os.lstat(boite / nom)
    assert (apres.st_ino, apres.st_mtime_ns, apres.st_nlink) == (
        avant.st_ino,
        avant.st_mtime_ns,
        1,
    )
    assert (boite / nom).read_bytes() == PDF
    assert _contenu_de(boite) == [nom]
    assert _contenu_de(run) == ["boite_entree"]


def _present_contenu_different(boite, nom, autre):
    (boite / nom).write_bytes(b"autre contenu")
    (boite / nom).chmod(0o400)


def _present_mode_0600(boite, nom, autre):
    (boite / nom).write_bytes(PDF)
    (boite / nom).chmod(0o600)


def _present_nlink_2(boite, nom, autre):
    (boite / nom).write_bytes(PDF)
    (boite / nom).chmod(0o400)
    os.link(boite / nom, boite / "second_nom")


def _present_lien_symbolique(boite, nom, autre):
    cible = autre / "cible"
    cible.write_bytes(PDF)
    cible.chmod(0o400)
    (boite / nom).symlink_to(cible)


def _present_repertoire(boite, nom, autre):
    (boite / nom).mkdir(mode=0o700)


ECARTS_PRESENT = {
    "contenu_different": _present_contenu_different,
    "mode_0600": _present_mode_0600,
    "nlink_2": _present_nlink_2,
    "lien_symbolique": _present_lien_symbolique,
    "repertoire": _present_repertoire,
}


@pytest.mark.parametrize("ecart", ECARTS_PRESENT)
def test_r1_nom_present_non_conforme_est_refuse_sans_rien_toucher(
    lieux, tmp_path, capfd, ecart
):
    run, boite, sources = lieux
    nom = _attendu(PDF, "pdf")
    autre = tmp_path / "autre"
    autre.mkdir()
    ECARTS_PRESENT[ecart](boite, nom, autre)
    avant_liste = _contenu_de(boite)
    avant = os.lstat(boite / nom)
    source = _source(sources, PDF)
    code, out, err = _main(run, source, capfd)
    _refus_propre(run, boite, source, code, out, err, boite_attendue=avant_liste)
    apres = os.lstat(boite / nom)
    assert (apres.st_ino, apres.st_mode, apres.st_nlink, apres.st_mtime_ns) == (
        avant.st_ino,
        avant.st_mode,
        avant.st_nlink,
        avant.st_mtime_ns,
    )
    if ecart == "contenu_different":
        assert (boite / nom).read_bytes() == b"autre contenu"
    if ecart == "lien_symbolique":
        assert (boite / nom).is_symlink()


# --- R2 : fsync de la boite en echec apres link --------------------------------------


def _fsync_boite_en_echec(monkeypatch, boite):
    ino = os.stat(boite).st_ino
    reel = os.fsync

    def fsync(descripteur):
        if os.fstat(descripteur).st_ino == ino and stat.S_ISDIR(
            os.fstat(descripteur).st_mode
        ):
            raise OSError(errno.EIO, "echec injecte")
        return reel(descripteur)

    monkeypatch.setattr(os, "fsync", fsync)


def test_r2_fsync_de_la_boite_en_echec_ne_laisse_aucun_nom(lieux, capfd, monkeypatch):
    run, boite, sources = lieux
    _fsync_boite_en_echec(monkeypatch, boite)
    source = _source(sources, PDF)
    code, out, err = _main(run, source, capfd)
    _refus_propre(run, boite, source, code, out, err, boite_attendue=())


def test_r2_retrait_en_echec_aussi_le_dit_sans_chemin(lieux, capfd, monkeypatch):
    run, boite, sources = lieux
    _fsync_boite_en_echec(monkeypatch, boite)
    reel = os.unlink

    def unlink(chemin, *, dir_fd=None):
        if dir_fd is not None:
            raise OSError(errno.EIO, "retrait injecte")
        return reel(chemin)

    monkeypatch.setattr(os, "unlink", unlink)
    source = _source(sources, PDF)
    code, out, err = _main(run, source, capfd)
    assert code == 1
    assert out == ""
    assert err.strip() and len(err) < 200
    for fragment in (str(source), ORIGINE, str(run), "Traceback"):
        assert fragment not in err, fragment
    # Le message dit que le retrait a echoue (le nom publie reste, c'est connu).
    assert "retrait" in err


# --- R3 : stdout indisponible apres un depot reussi ----------------------------------


_ECRIRE = os.write


def _fd1_injecte(monkeypatch, comportement):
    """Remplace `os.write` sur le seul descripteur 1 ; les autres passent au vrai.

    Le nom s'annonce par `os.write(1, ...)` (contrat H2) : c'est la que l'echec se
    simule. `comportement(reste)` rend le nombre d'octets ecrits ou leve.
    """

    def ecrire(descripteur, donnees):
        if descripteur != 1:
            return _ECRIRE(descripteur, donnees)
        return comportement(bytes(donnees))

    monkeypatch.setattr(os, "write", ecrire)


def _leve(erreur):
    def comportement(_donnees):
        raise erreur

    return comportement


def _courte_puis(erreur):
    """Ecrit un octet (vrai `os.write`), puis leve a l'appel suivant."""
    appels = []

    def comportement(donnees):
        appels.append(donnees)
        if len(appels) == 1:
            return _ECRIRE(1, donnees[:1])
        raise erreur

    return comportement


@pytest.mark.parametrize(
    "comportement",
    [
        _leve(BrokenPipeError(errno.EPIPE, "tube rompu")),
        _leve(OSError(errno.ENOSPC, "plein")),
        _leve(BlockingIOError(errno.EAGAIN, "non bloquant plein")),
        _leve(OSError(errno.EBADF, "ferme")),
        _courte_puis(BrokenPipeError(errno.EPIPE, "tube rompu")),
        _courte_puis(BlockingIOError(errno.EAGAIN, "non bloquant plein")),
        lambda _donnees: 0,
    ],
    ids=[
        "ecriture_epipe",
        "ecriture_enospc",
        "ecriture_eagain",
        "ferme_ebadf",
        "courte_puis_epipe",
        "courte_puis_eagain",
        "ecriture_nulle",
    ],
)
def test_r3_stdout_en_erreur_donne_un_code_non_nul_sans_chemin(
    lieux, capfd, monkeypatch, comportement
):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    _fd1_injecte(monkeypatch, comportement)
    code = declenchement.main(_argv(run, source))
    monkeypatch.undo()
    out, err = capfd.readouterr()
    # H2 : tout echec de l'annonce donne 1, depot fait, message seul sur stderr ;
    # SL4b2f : et pas de vidage.
    assert code == 1
    assert _vidages(run.parent) == []
    assert err == MESSAGE_FLUX
    assert _contenu_de(boite) == [_attendu(PDF, "pdf")]
    assert _contenu_de(run) == ["boite_entree"]
    for fragment in (str(source), ORIGINE, str(run), str(boite), "Traceback"):
        assert fragment not in err, fragment
    # Aucun octet au-dela de ce que l'injection a laisse passer.
    assert len(out) <= 1


def test_h2_ecriture_courte_est_reprise_jusqu_au_bout(lieux, capfd, monkeypatch):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    morceaux = []

    def un_octet(donnees):
        morceaux.append(len(donnees))
        return _ECRIRE(1, donnees[:1])

    _fd1_injecte(monkeypatch, un_octet)
    code = declenchement.main(_argv(run, source))
    monkeypatch.undo()
    out, err = capfd.readouterr()
    nom = _attendu(PDF, "pdf")
    assert (code, out, err) == (0, nom + "\n", "")
    # Chaque reprise porte le reste, et seulement le reste.
    assert morceaux == list(range(len(nom) + 1, 0, -1))
    assert _contenu_de(boite) == [nom]


MESSAGE_FLUX = "sophia-deposer : document depose, sortie standard indisponible, nom non rendu, boite non videe\n"


def _depot_sur_flux_casse(lieux, tmp_path, flux_sortie):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    fini = subprocess.run(
        [sys.executable, "-I", "-c", PILOTE, *_argv(run, source)],
        stdout=flux_sortie,
        stderr=subprocess.PIPE,
        timeout=DELAI_PROCESSUS,
        cwd=tmp_path,
        env=_env(tmp_path),
        check=False,
    )
    # Le depot est fait : seule l'annonce du nom a echoue ; pas de vidage.
    assert len(_contenu_de(boite)) == 1
    assert _vidages(tmp_path) == []
    return fini


def test_r3_stdout_plein_en_processus_sort_a_un_avec_le_message_seul(lieux, tmp_path):
    if not os.path.exists("/dev/full"):
        pytest.skip("/dev/full absent")
    with open("/dev/full", "wb") as plein:
        fini = _depot_sur_flux_casse(lieux, tmp_path, plein)
    assert fini.returncode == 1
    assert fini.stderr.decode() == MESSAGE_FLUX


def test_r3_tube_rompu_en_processus_sort_a_un_avec_le_message_seul(lieux, tmp_path):
    lecture, ecriture = os.pipe()
    os.close(lecture)  # plus aucun lecteur : toute ecriture donne EPIPE
    try:
        fini = _depot_sur_flux_casse(lieux, tmp_path, ecriture)
    finally:
        os.close(ecriture)
    assert fini.returncode == 1
    assert fini.stderr.decode() == MESSAGE_FLUX


def test_r3_stdout_ferme_en_processus_sort_a_un_avec_le_message_seul(lieux, tmp_path):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    fini = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            _pilote("os.close(1)", "sys.exit(declenchement.main(sys.argv[1:]))"),
            *_argv(run, source),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=DELAI_PROCESSUS,
        cwd=tmp_path,
        env=_env(tmp_path),
        check=False,
    )
    assert fini.returncode == 1
    assert fini.stderr.decode() == MESSAGE_FLUX
    assert len(_contenu_de(boite)) == 1
    assert _vidages(tmp_path) == []


# --- F1 : un nom d'origine choisi par un tiers n'est jamais une option ---------------


def _telechargements(tmp_path):
    dossier = tmp_path / "dl"
    dossier.mkdir()
    return dossier


@pytest.mark.parametrize("nom", ["-h", "--help", "-hello.pdf", "--r=."])
def test_f1_un_nom_en_tiret_sans_double_tiret_est_refuse_a_deux(lieux, tmp_path, nom):
    run, boite, _ = lieux
    dl = _telechargements(tmp_path)
    (dl / nom).write_bytes(PDF)
    (dl / "boite_entree").mkdir(mode=0o700)  # cible de l'abreviation --r=.
    fini = subprocess.run(
        [sys.executable, "-I", "-c", PILOTE, *_options(run), nom],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=dl,
        env=_env(tmp_path),
        check=False,
    )
    assert fini.returncode == 2
    assert fini.stdout == b""
    assert nom not in fini.stderr.decode()
    assert _contenu_de(boite) == []
    assert _contenu_de(dl / "boite_entree") == []
    assert _contenu_de(run) == ["boite_entree"]
    assert _vidages(tmp_path) == []


@pytest.mark.parametrize(
    "nom",
    ["-h", "--help", "-hello.pdf", "--r=.", "--repertoire-execution", "--quarantaine"],
)
def test_f1_avec_double_tiret_le_fichier_de_ce_nom_est_depose(lieux, tmp_path, nom):
    run, boite, _ = lieux
    dl = _telechargements(tmp_path)
    (dl / nom).write_bytes(PDF)
    (dl / "boite_entree").mkdir(mode=0o700)
    fini = subprocess.run(
        [sys.executable, "-I", "-c", PILOTE, *_argv(run, nom)],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=dl,
        env=_env(tmp_path),
        check=False,
    )
    assert fini.returncode == 0, fini.stderr
    depose = fini.stdout.decode().strip()
    assert depose == _attendu(PDF, "pdf")
    assert _contenu_de(boite) == [depose]
    assert _contenu_de(dl / "boite_entree") == []


def test_f1_option_repetee_est_refusee_a_deux_sans_rien_deposer(lieux, tmp_path):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    autre = tmp_path / "autre"
    (autre / "boite_entree").mkdir(parents=True, mode=0o700)
    fini = _deposer_processus(
        tmp_path, *_options(run), "--repertoire-lecteur", autre, "--", source
    )
    err = fini.stderr.decode()
    assert fini.returncode == 2
    assert fini.stdout == b""
    for fragment in (str(run), str(autre), ORIGINE):
        assert fragment not in err, fragment
    assert _contenu_de(boite) == []
    assert _contenu_de(autre / "boite_entree") == []


def test_f1_archive_tierce_avec_glob_ne_redirige_pas_le_depot(lieux, tmp_path):
    run, boite, _ = lieux
    dl = _telechargements(tmp_path)
    (dl / "facture.pdf").write_bytes(PDF)
    (dl / "--repertoire-lecteur").write_bytes(b"")
    (dl / "z" / "boite_entree").mkdir(parents=True, mode=0o700)
    # Ce que « * » developpe, dans l'ordre fr_FR de la reproduction.
    glob = ["facture.pdf", "--repertoire-lecteur", "z"]
    env = _env(tmp_path)
    commande = [sys.executable, "-I", "-c", PILOTE]
    fini = subprocess.run(
        [*commande, *_options(run), *glob],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=dl,
        env=env,
        check=False,
    )
    assert fini.returncode == 2
    assert fini.stdout == b""
    assert str(run) not in fini.stderr.decode()
    assert _contenu_de(boite) == []
    assert _contenu_de(dl / "z" / "boite_entree") == []
    # Le nom exact, derriere « -- », est un fichier comme un autre : vraie boite.
    fini = subprocess.run(
        [*commande, *_argv(run, "--repertoire-lecteur")],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=dl,
        env=env,
        check=False,
    )
    assert fini.returncode == 0, fini.stderr
    assert _contenu_de(boite) == [fini.stdout.decode().strip()]
    assert _contenu_de(dl / "z" / "boite_entree") == []


# --- R4 : l'analyse des arguments ne recopie aucune valeur ---------------------------

MARQUEUR = "SECRET_ORIGINE.pdf"


@pytest.mark.parametrize("cas", ["argument_en_trop", "option_inconnue", "sans_valeur"])
def test_r4_erreur_d_arguments_sort_a_deux_sans_recopier_les_valeurs(
    lieux, tmp_path, cas
):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    arguments = {
        "argument_en_trop": _argv(run, source, MARQUEUR),
        "option_inconnue": (*_options(run), f"--{MARQUEUR}=SECRET_VALEUR", source),
        "sans_valeur": (sources / MARQUEUR, *_options(run)[:-1]),
    }[cas]
    fini = _deposer_processus(tmp_path, *arguments)
    err = fini.stderr.decode()
    assert fini.returncode == 2
    assert fini.stdout == b""
    for fragment in (MARQUEUR, "SECRET", str(run), str(sources), ORIGINE):
        assert fragment not in err, fragment
    assert _contenu_de(boite) == []
    assert _contenu_de(run) == ["boite_entree"]
    assert _vidages(tmp_path) == []


# --- G1 : matrice issue x stdout x stderr, code exact (passe adverse 2, PA2-1/2) -----

NON_UTF8 = b"\xff\xfe\x00"  # ni signature ni UTF-8 : refus


def _flux_ouvert(etat, pile):
    """Rend (valeur `stdout=`/`stderr=` de subprocess, ferme_apres_lancement)."""
    if etat == "ok":
        return subprocess.PIPE
    if etat == "tube_rompu":
        lecture, ecriture = os.pipe()
        os.close(lecture)
        pile.append(ecriture)
        return ecriture
    if etat == "plein":
        if not os.path.exists("/dev/full"):
            pytest.skip("/dev/full absent")
        descripteur = os.open("/dev/full", os.O_WRONLY)
        pile.append(descripteur)
        return descripteur
    return None  # "ferme" : fermeture faite par le shell de lancement


@pytest.mark.parametrize("stderr", ["ok", "tube_rompu", "plein", "ferme"])
@pytest.mark.parametrize("stdout", ["ok", "tube_rompu", "plein", "ferme"])
@pytest.mark.parametrize("issue", ["depot", "refus", "argv_invalide"])
def test_g1_code_exact_quel_que_soit_l_etat_des_deux_flux(
    lieux, tmp_path, issue, stdout, stderr
):
    run, boite, sources = lieux
    if issue == "depot":
        source, code_attendu = _source(sources, PDF), 0
        nom = _attendu(PDF, "pdf")
    elif issue == "refus":
        source, code_attendu = _source(sources, NON_UTF8, "bin"), 1
        nom = None
    else:
        source, code_attendu = _source(sources, PDF), 2
        nom = None
    arguments = _argv(run, source)
    if issue == "argv_invalide":
        arguments.append("en_trop")
    if issue == "depot" and stdout != "ok":
        code_attendu = 1  # depot fait, nom non rendu
    redirections = ""
    if stdout == "ferme":
        redirections += " >&-"
    if stderr == "ferme":
        redirections += " 2>&-"
    commande = [
        "sh",
        "-c",
        'exec "$@"' + redirections,
        "sh",
        sys.executable,
        "-I",
        "-c",
        PILOTE,
        *arguments,
    ]
    pile: list[int] = []
    try:
        fini = subprocess.run(
            commande,
            stdout=_flux_ouvert(stdout, pile),
            stderr=_flux_ouvert(stderr, pile),
            timeout=DELAI_PROCESSUS,
            cwd=tmp_path,
            env=_env(tmp_path, "/usr/bin:/bin"),
            check=False,
        )
    finally:
        for descripteur in pile:
            os.close(descripteur)
    assert fini.returncode == code_attendu, (issue, stdout, stderr, fini.returncode)
    if stdout == "ok":
        attendu = f"{nom}\n".encode() if issue == "depot" else b""
        assert fini.stdout == attendu, fini.stdout
    if stderr == "ok":
        assert b"Traceback" not in fini.stderr
        assert b"Exception ignored" not in fini.stderr
        assert nom is None or nom.encode() not in fini.stderr
        if issue != "depot" or stdout != "ok":
            assert fini.stderr.strip(), "echec sans message"
        else:
            assert fini.stderr == b""
    assert _contenu_de(boite) == ([nom] if issue == "depot" else [])
    assert _contenu_de(run) == ["boite_entree"]
    # Vidage seulement apres un nom annonce (SL4b2f) : stdout rompu -> pas de vidage.
    vide = issue == "depot" and stdout == "ok"
    assert _vidages(tmp_path) == (["sophia-deposer"] if vide else [])


# --- G2 : repertoire du Lecteur vide ou relatif -> 2, rien depose -------------------------


@pytest.mark.parametrize("forme", ["egal_vide", "chaine_vide", "relatif_run"])
def test_g2_repertoire_vide_ou_relatif_sort_a_deux_sans_rien_deposer(
    lieux, tmp_path, forme
):
    _run, boite, sources = lieux
    source = _source(sources, PDF)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "run").mkdir(mode=0o700)
    (cwd / "boite_entree").mkdir(mode=0o700)  # leurre : `Path('')` == le cwd
    (cwd / "run" / "boite_entree").mkdir(mode=0o700)
    autres = _sans(_options(_run), "--repertoire-lecteur")
    arguments = {
        "egal_vide": [*autres, "--repertoire-lecteur=", "--", str(source)],
        "chaine_vide": [*autres, "--repertoire-lecteur", "", "--", str(source)],
        "relatif_run": [*autres, "--repertoire-lecteur", "run", "--", str(source)],
    }[forme]
    fini = subprocess.run(
        [sys.executable, "-I", "-c", PILOTE, *arguments],
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=cwd,
        env=_env(tmp_path),
        check=False,
    )
    assert fini.returncode == 2, (fini.returncode, fini.stdout, fini.stderr)
    assert fini.stdout == b""
    assert str(source).encode() not in fini.stderr
    assert _contenu_de(cwd / "boite_entree") == []
    assert _contenu_de(cwd / "run" / "boite_entree") == []
    assert _contenu_de(boite) == []
    assert _vidages(tmp_path) == []


# --- H1-H3 : un seul cadre, annonce sur le fd brut, detournement au seul point d'entree --

MESSAGE_INTERROMPU = "sophia-deposer : interrompu\n"
MESSAGE_ANNONCE_INTERROMPUE = "sophia-deposer : document depose, sortie standard interrompue, nom peut-etre rendu, boite non videe\n"
DELAI_SIGNAL = 10  # au-dela, le processus est tue et le banc echoue (PA3-2 : pendu)


def _tube_plein(*, non_bloquant):
    """Rend (lecture, ecriture) d'un tube dont le tampon est plein, lecteur muet."""
    import fcntl

    lecture, ecriture = os.pipe()
    drapeaux = fcntl.fcntl(ecriture, fcntl.F_GETFL)
    fcntl.fcntl(ecriture, fcntl.F_SETFL, drapeaux | os.O_NONBLOCK)
    try:
        while True:
            _ECRIRE(ecriture, b"x" * 4096)
    except BlockingIOError:
        pass
    try:
        while True:
            _ECRIRE(ecriture, b"x")
    except BlockingIOError:
        pass
    if not non_bloquant:
        fcntl.fcntl(ecriture, fcntl.F_SETFL, drapeaux)
    return lecture, ecriture


def _vider(lecture):
    import fcntl

    fcntl.fcntl(lecture, fcntl.F_SETFL, os.O_NONBLOCK)
    lu = b""
    try:
        while bloc := os.read(lecture, 65536):
            lu += bloc
    except BlockingIOError:
        pass
    return lu.lstrip(b"x")


@pytest.mark.parametrize("tampon", ["non_tamponne", "tamponne"])
def test_h2_tube_non_bloquant_plein_donne_un_meme_sans_tampon(lieux, tmp_path, tampon):
    """PA3-1 : sous `-u` (PYTHONUNBUFFERED), EAGAIN etait avale : rc 0 sans nom."""
    run, boite, sources = lieux
    source = _source(sources, PDF)
    lecture, ecriture = _tube_plein(non_bloquant=True)
    # `-I` ignore PYTHONUNBUFFERED : `-u` en est la forme equivalente, et la variable
    # est posee aussi pour le cas ou `-I` tomberait.
    options = ["-u"] if tampon == "non_tamponne" else []
    env = _env(tmp_path)
    if tampon == "non_tamponne":
        env["PYTHONUNBUFFERED"] = "1"
    try:
        fini = subprocess.run(
            [sys.executable, "-I", *options, "-c", PILOTE, *_argv(run, source)],
            stdin=subprocess.DEVNULL,
            stdout=ecriture,
            stderr=subprocess.PIPE,
            timeout=DELAI_PROCESSUS,
            cwd=tmp_path,
            env=env,
            check=False,
        )
    finally:
        os.close(ecriture)
    try:
        sorti = _vider(lecture)
    finally:
        os.close(lecture)
    assert fini.returncode == 1, (fini.returncode, fini.stderr)
    assert fini.stderr.decode() == MESSAGE_FLUX
    assert sorti == b""
    assert _contenu_de(boite) == [_attendu(PDF, "pdf")]
    assert _contenu_de(run) == ["boite_entree"]
    assert _vidages(tmp_path) == []


def _bloque_en_ecriture(processus, boite, echeance):
    """Attend (borne) que le depot soit publie et le processus bloque sur fd 1."""
    import time

    chemin = f"/proc/{processus.pid}/wchan"
    while time.monotonic() < echeance and processus.poll() is None:
        if os.listdir(boite):
            try:
                with open(chemin) as attente:
                    if "pipe_write" in attente.read():
                        return True
            except OSError:
                pass
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("signaux", [1, 2])
def test_h1_sigint_pendant_l_annonce_bloquee_sort_a_un_sans_pendre(
    lieux, tmp_path, signaux
):
    """PA3-2 : SIGINT sur l'annonce bloquee (tube plein, lecteur muet) : 1, borne."""
    import signal
    import time

    run, boite, sources = lieux
    source = _source(sources, PDF)
    lecture, ecriture = _tube_plein(non_bloquant=False)
    journal = tmp_path / "stderr"
    with open(journal, "wb") as erreurs:
        processus = subprocess.Popen(
            [sys.executable, "-I", "-c", PILOTE, *_argv(run, source)],
            stdin=subprocess.DEVNULL,
            stdout=ecriture,
            stderr=erreurs,
            cwd=tmp_path,
            env=_env(tmp_path),
        )
    os.close(ecriture)
    try:
        echeance = time.monotonic() + DELAI_SIGNAL
        bloque = _bloque_en_ecriture(processus, boite, echeance)
        assert bloque, "jamais vu bloque sur l'annonce (le banc ne prouverait rien)"
        for _ in range(signaux):
            processus.send_signal(signal.SIGINT)
            time.sleep(0.1)
        try:
            code = processus.wait(timeout=DELAI_SIGNAL)
        except subprocess.TimeoutExpired:
            processus.kill()
            processus.wait()
            pytest.fail(f"pendu plus de {DELAI_SIGNAL} s apres SIGINT (tue)")
    finally:
        if processus.poll() is None:
            processus.kill()
            processus.wait()
        os.close(lecture)
    err = journal.read_text()
    assert code == 1, (code, err)
    # Le SIGINT leve KeyboardInterrupt dans le `os.write` bloque : jamais l'OSError
    # de MESSAGE_FLUX. Le second SIGINT peut tomber hors de `_sortir` : MESSAGE_INTERROMPU.
    assert err in (MESSAGE_ANNONCE_INTERROMPUE, MESSAGE_INTERROMPU), err
    for fragment in ("Traceback", "Exception ignored", "KeyboardInterrupt", ORIGINE):
        assert fragment not in err, fragment
    assert _contenu_de(boite) == [_attendu(PDF, "pdf")]
    assert _contenu_de(run) == ["boite_entree"]
    assert _vidages(tmp_path) == []


# Le SIGINT est un vrai signal, emis par le processus sur lui-meme au premier fsync
# (celui du document, avant `link`) : l'instant est exact sans temporisation.
_SIGINT_AVANT_PUBLICATION = _pilote(
    """
vrai = os.fsync
def fsync(fd):
    os.fsync = vrai
    os.kill(os.getpid(), signal.SIGINT)
    return vrai(fd)
os.fsync = fsync
"""
)


def test_h1_sigint_pendant_le_depot_sort_a_un_sans_reste(lieux, tmp_path):
    run, boite, sources = lieux
    source = _source(sources, PDF)
    fini = subprocess.run(
        [sys.executable, "-I", "-c", _SIGINT_AVANT_PUBLICATION, *_argv(run, source)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=tmp_path,
        env=_env(tmp_path),
        check=False,
    )
    assert fini.returncode == 1, (fini.returncode, fini.stderr)
    assert fini.stdout == b""
    assert fini.stderr.decode() == MESSAGE_INTERROMPU
    assert _contenu_de(boite) == []
    assert _contenu_de(run) == ["boite_entree"]
    assert _vidages(tmp_path) == []


@pytest.mark.parametrize("exception", [KeyboardInterrupt, SystemExit])
def test_h1_base_exception_dans_le_depot_rend_un_en_processus(
    lieux, capfd, monkeypatch, exception
):
    run, boite, sources = lieux
    source = _source(sources, PDF)

    def interrompre(*_arguments):
        raise exception()

    monkeypatch.setattr(os, "fsync", interrompre)
    code = declenchement.main(_argv(run, source))
    monkeypatch.undo()
    out, err = capfd.readouterr()
    assert (code, out, err) == (1, "", MESSAGE_INTERROMPU)
    assert _contenu_de(boite) == []
    assert _contenu_de(run) == ["boite_entree"]


def _identite(descripteur):
    etat = os.fstat(descripteur)
    return etat.st_dev, etat.st_ino, etat.st_rdev


@pytest.mark.parametrize("issue", ["depot", "refus", "argv_invalide", "interruption"])
def test_h3_main_en_processus_laisse_les_fd_du_banc_utilisables(
    lieux, capfd, monkeypatch, issue
):
    """PA3-3 : `main` appele par un banc ne detourne ni fd 1 ni fd 2, ni les signaux."""
    import signal

    run, boite, sources = lieux
    contenu = NON_UTF8 if issue == "refus" else PDF
    source = _source(sources, contenu, "bin" if issue == "refus" else "pdf")
    arguments = _argv(run, source)
    if issue == "argv_invalide":
        arguments.append("en_trop")
    if issue == "interruption":

        def interrompre(*_arguments):
            raise KeyboardInterrupt

        monkeypatch.setattr(os, "fsync", interrompre)
    avant = (_identite(1), _identite(2))
    masque = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    code = declenchement.main(arguments)
    monkeypatch.undo()
    assert (_identite(1), _identite(2)) == avant
    assert signal.pthread_sigmask(signal.SIG_BLOCK, []) == masque
    _ECRIRE(1, b"temoin-1\n")
    _ECRIRE(2, b"temoin-2\n")
    out, err = capfd.readouterr()
    attendu = {
        "depot": (0, _attendu(PDF, "pdf") + "\n", ""),
        "refus": (1, "", None),
        "argv_invalide": (2, "", "sophia-deposer : arguments invalides\n"),
        "interruption": (1, "", MESSAGE_INTERROMPU),
    }[issue]
    assert code == attendu[0]
    assert out == attendu[1] + "temoin-1\n"
    assert err.endswith("temoin-2\n")
    message = err[: -len("temoin-2\n")]
    if attendu[2] is None:
        assert message.startswith("sophia-deposer : "), message
    else:
        assert message == attendu[2]
    assert _contenu_de(boite) == ([_attendu(PDF, "pdf")] if issue == "depot" else [])


def test_h3_le_script_console_passe_par_le_point_d_entree():
    from importlib.metadata import entry_points

    (script,) = entry_points(group="console_scripts", name="sophia-deposer")
    assert script.value == "sophia.declenchement:point_d_entree"
    assert script.load() is declenchement.point_d_entree


# --- F4 : ouvrir_repertoire ne suit pas de lien au dernier composant ---------


@pytest.mark.parametrize("suffixe", ["/", "/.", "//", "/./"])
def test_f4_ouvrir_repertoire_refuse_un_lien_donne_en_str(tmp_path, suffixe):
    cible = tmp_path / "cible"
    cible.mkdir()
    lien = tmp_path / "lien"
    lien.symlink_to(cible)
    with pytest.raises(OSError):
        repertoires.ouvrir_repertoire(str(lien) + suffixe)
    assert list(cible.iterdir()) == []


def test_f4_ouvrir_repertoire_accepte_un_repertoire_reel_sous_toutes_ses_formes(
    tmp_path,
):
    reel = tmp_path / "reel"
    reel.mkdir()
    for nom in (str(reel), str(reel) + "/", str(reel) + "/.", reel):
        fd = repertoires.ouvrir_repertoire(nom)
        os.close(fd)


@pytest.mark.parametrize("fin", ["/..", "/sous/..", "//.."])
def test_f4_un_dernier_composant_double_point_est_einval(tmp_path, fin):
    with pytest.raises(OSError) as info:
        repertoires.ouvrir_repertoire(str(tmp_path) + fin)
    assert info.value.errno == errno.EINVAL
    assert str(tmp_path) not in str(info.value)


@pytest.mark.parametrize("nom", [".", "..", "/", ""])
def test_f4_un_nom_sans_dernier_composant_est_einval(nom):
    with pytest.raises(OSError) as info:
        repertoires.ouvrir_repertoire(nom)
    assert info.value.errno == errno.EINVAL


def test_f4_une_boite_liee_est_refusee_par_le_depot(tmp_path):
    """La boite est un nom simple sous un descripteur : un lien y est refuse."""
    execution = tmp_path / "exec"
    execution.mkdir()
    ailleurs = tmp_path / "ailleurs"
    ailleurs.mkdir()
    (execution / repertoires.BOITE_ENTREE).symlink_to(ailleurs)
    fd = repertoires.ouvrir_repertoire(execution)
    try:
        with pytest.raises(OSError):
            repertoires.ouvrir_repertoire(repertoires.BOITE_ENTREE, dir_fd=fd)
        with pytest.raises(OSError):
            repertoires.ouvrir_repertoire(repertoires.BOITE_ENTREE + "/", dir_fd=fd)
    finally:
        os.close(fd)
    assert list(ailleurs.iterdir()) == []


# --- Fin de processus des cinq commandes (`depot._terminer`, lot « Fin de processus
# sous SIGINT ») ----------------------------------------------------------------------
#
# Contrat (registre sophia-sigint-terminer, « Contrat testeur », D1-D4) : apres le
# retour de `main`, sortie bornee en toute variante de flux (plein bloquant sans
# lecteur, rompu, ferme au lancement, EMFILE, EROFS, SIGINT en attente a la fin de
# `main`, rafale de SIGINT) ; code dans {code de `main`, 1}, jamais 120, 130 ni
# -2 ; pas de trace ; rien d'ecrit apres le retour de `main`. Non promis : livraison
# d'un message sur un flux indisponible, lequel des deux codes sous SIGINT, SIGINT
# pendant les imports, ecriture bloquee dans `main` sans Ctrl-C.
#
# Chaque commande est lancee par son vrai `point_d_entree`, dans un sous-processus
# `-I`, sur un argv invalide : son vrai `main` ecrit « <prog> : arguments invalides »
# par `_sortir` et rend 2 sans toucher au disque. Le pilote enveloppe `main` (global du
# module, relu par `point_d_entree`) : apres le retour du vrai `main`, il laisse
# TEMOIN_APRES dans les tampons de stdout et de stderr (sans saut de ligne, donc sans
# vidage de ligne). S'il atteint un flux, c'est qu'on a ecrit apres `main`.

CINQ_COMMANDES = {
    "declenchement": "sophia-deposer",
    "oubli": "sophia-oublier",
    "reprise": "sophia-reprendre",
    "resumer": "sophia-resumer",
    "reporter_oublis": "sophia-reporter-oublis",
}
TEMOIN_APRES = "TEMOIN_apres_main_Zq4w"
CODE_ARGUMENTS = 2
TRACES = (b"Traceback", b"Exception ignored", b"KeyboardInterrupt", b"BrokenPipe")

_PILOTE_FIN = """
import os, sys
from sophia import {module} as commande
vrai_main = commande.main
def main():
    code = vrai_main()
{apres}
    for flux in (sys.stdout, sys.stderr):
        if flux is not None:
            flux.write({temoin!r})
    return code
commande.main = main
sys.argv[1:] = ["--option-inconnue"]
commande.point_d_entree()
"""

# Table des descripteurs pleine apres `main` (RLIMIT_NOFILE doux abaisse, puis
# ouvertures jusqu'a EMFILE). Le marqueur part par `os.write` : precondition lisible
# sur stderr, apres le message du vrai `main`.
_APRES_EMFILE = """
    import errno, resource
    dur = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, dur))
    commande.gardes = []
    try:
        while True:
            commande.gardes.append(os.open("/", os.O_RDONLY))
    except OSError as erreur:
        if erreur.errno == errno.EMFILE:
            os.write(2, b"EMFILE_ATTEINT\\n")
"""

# /dev/null en lecture seule (montage lie dans un espace de noms) : precondition.
_APRES_EROFS = """
    import errno
    try:
        os.close(os.open(os.devnull, os.O_WRONLY))
    except OSError as erreur:
        if erreur.errno == errno.EROFS:
            os.write(2, b"EROFS_ATTEINT\\n")
"""


def _pilote_fin(module, apres=""):
    return _PILOTE_FIN.format(
        module=module, apres=apres or "    pass", temoin=TEMOIN_APRES
    )


def _message_arguments(module):
    return f"{CINQ_COMMANDES[module]} : arguments invalides\n".encode()


class _Flux:
    """Un flux de l'enfant : `lu` (fichier du banc), `plein` (tube plein bloquant,
    lecteur muet), `rompu` (tube sans lecteur), `ferme` (descripteur ferme au
    lancement). `contenu()` rend ce qui y est arrive (None si inobservable)."""

    def __init__(self, etat, chemin):
        self.etat, self.chemin = etat, chemin
        self.lecture = self.ecriture = None
        if etat == "lu":
            self.ecriture = os.open(
                chemin, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
        elif etat == "plein":
            self.lecture, self.ecriture = _tube_plein(non_bloquant=False)
        elif etat == "rompu":
            lecture, self.ecriture = os.pipe()
            os.close(lecture)

    def pour_enfant(self):
        return subprocess.DEVNULL if self.ecriture is None else self.ecriture

    def apres_lancement(self):
        if self.ecriture is not None:
            os.close(self.ecriture)
            self.ecriture = None

    def contenu(self):
        if self.etat == "lu":
            return self.chemin.read_bytes()
        if self.etat == "plein":
            return _vider(self.lecture)
        return None

    def fermer(self):
        for fd in (self.lecture, self.ecriture):
            if fd is not None:
                os.close(fd)
        self.lecture = self.ecriture = None


def _bloque_sur_un_tube(processus, echeance):
    """Attend (borne) que le processus soit bloque dans une ecriture de tube."""
    import time

    while time.monotonic() < echeance and processus.poll() is None:
        try:
            with open(f"/proc/{processus.pid}/wchan") as attente:
                if "pipe_write" in attente.read():
                    return True
        except OSError:
            pass
        time.sleep(0.02)
    return False


def _fin_de_processus(
    tmp_path,
    commande,
    etat_sortie,
    etat_erreur,
    *,
    interrompre=False,
    rafale=0.0,
    relances=0,
    preexec=None,
):
    """Lance `commande` ; rend (code, stdout, stderr, signaux envoyes).

    Sans `interrompre`, aucun SIGINT : la sortie doit venir seule (sinon echec,
    processus tue). Avec, le banc attend (borne) que l'enfant soit bloque sur un tube
    (jamais pendant ses imports, non promis), puis envoie un SIGINT (ou, si `rafale`,
    des `os.kill` en boucle pendant `rafale` s), puis au plus `relances` SIGINT
    espaces de 2 s ; au-dela, echec.
    """
    import signal
    import time

    sortie = _Flux(etat_sortie, tmp_path / "stdout")
    erreur = _Flux(etat_erreur, tmp_path / "stderr")
    fermes = [fd for fd, f in ((1, sortie), (2, erreur)) if f.etat == "ferme"]

    def preparer():
        for fd in fermes:
            os.close(fd)
        if preexec is not None:
            preexec()

    envoyes = 0
    try:
        processus = subprocess.Popen(
            commande,
            stdin=subprocess.DEVNULL,
            stdout=sortie.pour_enfant(),
            stderr=erreur.pour_enfant(),
            cwd=tmp_path,
            env=_env(tmp_path),
            preexec_fn=preparer,  # noqa: PLW1509 - banc sans fil
        )
        sortie.apres_lancement()
        erreur.apres_lancement()
        try:
            if interrompre:
                echeance = time.monotonic() + DELAI_SIGNAL
                assert _bloque_sur_un_tube(processus, echeance), (
                    "jamais vu bloque sur un tube (le banc ne prouverait rien)"
                )
                fin = time.monotonic() + rafale
                while True:
                    os.kill(processus.pid, signal.SIGINT)
                    envoyes += 1
                    if time.monotonic() >= fin or processus.poll() is not None:
                        break
            code = None
            while True:
                try:
                    code = processus.wait(timeout=2 if interrompre else DELAI_PROCESSUS)
                    break
                except subprocess.TimeoutExpired:
                    if relances == 0:
                        break
                    relances -= 1
                    processus.send_signal(signal.SIGINT)
                    envoyes += 1
            if code is None:
                processus.kill()
                processus.wait()
                pytest.fail(f"pendu apres {envoyes} SIGINT (tue)")
        finally:
            if processus.poll() is None:
                processus.kill()
                processus.wait()
        return code, sortie.contenu(), erreur.contenu(), envoyes
    finally:
        sortie.fermer()
        erreur.fermer()


def _sans_trace_ni_temoin(*contenus):
    for contenu in contenus:
        if contenu is None:
            continue
        assert TEMOIN_APRES.encode() not in contenu, contenu
        for trace in TRACES:
            assert trace not in contenu, contenu


def _commande_fin(module, apres=""):
    return [sys.executable, "-I", "-c", _pilote_fin(module, apres)]


# Flux qui n'exigent aucun SIGINT : `main` n'y bloque pas (stderr lisible, ou stderr
# rompu/ferme : `_sortir` echoue sans bloquer). La sortie doit venir seule, avec le
# code de `main` exactement (aucune exception ne lui echappe).
FLUX_SANS_SIGNAL = [
    ("lu", "lu"),
    ("plein", "lu"),
    ("rompu", "lu"),
    ("ferme", "lu"),
    ("lu", "rompu"),
    ("lu", "ferme"),
    ("rompu", "rompu"),
    ("ferme", "ferme"),
]


@pytest.mark.parametrize("module", sorted(CINQ_COMMANDES))
@pytest.mark.parametrize(
    ("etat_sortie", "etat_erreur"), FLUX_SANS_SIGNAL, ids=lambda e: e
)
def test_terminer_flux_indisponible_sort_seul_au_code_de_main_sans_ecrire_apres(
    tmp_path, module, etat_sortie, etat_erreur
):
    code, sortie, erreur, _ = _fin_de_processus(
        tmp_path, _commande_fin(module), etat_sortie, etat_erreur
    )
    assert code == CODE_ARGUMENTS, (code, sortie, erreur)
    _sans_trace_ni_temoin(sortie, erreur)
    if etat_sortie in ("lu", "plein"):
        assert sortie == b"", sortie
    if etat_erreur == "lu":
        # Le message de `main` est livre ; rien apres lui (ni temoin, ni trace).
        assert erreur == _message_arguments(module), erreur


@pytest.mark.parametrize("module", sorted(CINQ_COMMANDES))
@pytest.mark.parametrize(
    ("etat_sortie", "etat_erreur"), [("lu", "plein"), ("plein", "plein")]
)
def test_terminer_stderr_plein_bloque_main_un_sigint_suffit_code_de_main_ou_un(
    tmp_path, module, etat_sortie, etat_erreur
):
    # `main` bloque dans `_sortir` (stderr plein, lecteur muet) : non promis sans
    # Ctrl-C. Apres le premier SIGINT, plus rien ne doit bloquer.
    code, sortie, erreur, envoyes = _fin_de_processus(
        tmp_path, _commande_fin(module), etat_sortie, etat_erreur, interrompre=True
    )
    assert code in (CODE_ARGUMENTS, 1), (code, envoyes, sortie, erreur)
    _sans_trace_ni_temoin(sortie, erreur)
    if etat_sortie == "lu":
        assert sortie == b"", sortie
    assert erreur in (b"", _message_arguments(module)), erreur


@pytest.mark.parametrize("module", sorted(CINQ_COMMANDES))
@pytest.mark.parametrize("lancement", range(4))
def test_terminer_rafale_de_sigint_sort_toujours_jamais_tue_par_le_signal(
    tmp_path, module, lancement
):
    # 5 commandes x 4 lancements = 20 : os.kill(SIGINT) en boucle 0,5 s des que
    # `main` est bloque sur stderr plein, puis au plus 10 SIGINT espaces.
    code, sortie, erreur, envoyes = _fin_de_processus(
        tmp_path,
        _commande_fin(module),
        "lu",
        "plein",
        interrompre=True,
        rafale=0.5,
        relances=10,
    )
    assert code in (CODE_ARGUMENTS, 1), (code, envoyes, sortie, erreur)
    _sans_trace_ni_temoin(sortie, erreur)
    assert sortie == b"", sortie


@pytest.mark.parametrize("module", sorted(CINQ_COMMANDES))
def test_terminer_emfile_apres_main_tampons_non_vides_sort_au_code_de_main(
    tmp_path, module
):
    code, _sortie, erreur, _ = _fin_de_processus(
        tmp_path, _commande_fin(module, _APRES_EMFILE), "rompu", "lu"
    )
    assert code == CODE_ARGUMENTS, (code, erreur)
    _sans_trace_ni_temoin(erreur)
    assert erreur == _message_arguments(module) + b"EMFILE_ATTEINT\n", erreur


def _outils_erofs():
    """Chemins absolus d'unshare, sh et mount (l'enfant tourne sous PATH=/nonexistent)."""
    import shutil

    outils = [shutil.which(nom) for nom in ("unshare", "sh", "mount")]
    return None if None in outils else outils


def _script_erofs(mount, faux, suite=""):
    return (
        f"{mount} --bind {faux} /dev/null && "
        f"{mount} -o remount,bind,ro /dev/null{suite}"
    )


def _erofs_disponible(tmp_path, outils):
    if outils is None:
        return False
    unshare, sh, mount = outils
    faux = tmp_path / "faux_null_sonde"
    faux.touch()
    try:
        sonde = subprocess.run(
            [unshare, "-rm", sh, "-c", _script_erofs(mount, faux)],
            capture_output=True,
            timeout=DELAI_PROCESSUS,
            env=_env(tmp_path),
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return sonde.returncode == 0


@pytest.mark.parametrize("module", sorted(CINQ_COMMANDES))
def test_terminer_erofs_dev_null_en_lecture_seule_sort_au_code_de_main(
    tmp_path, module
):
    # /dev/null lie en lecture seule dans un espace de noms utilisateur et de montage
    # prives (`unshare -rm`) : rien hors du banc n'est touche.
    outils = _outils_erofs()
    if not _erofs_disponible(tmp_path, outils):
        pytest.skip("unshare -rm ou montage lie indisponible : EROFS non simulable")
    unshare, sh, mount = outils
    faux = tmp_path / "faux_null"
    faux.touch()
    script = _script_erofs(mount, faux, ' && exec "$0" -I -c "$1"')
    commande = [
        unshare,
        "-rm",
        sh,
        "-c",
        script,
        sys.executable,
        _pilote_fin(module, _APRES_EROFS),
    ]
    code, _sortie, erreur, _ = _fin_de_processus(tmp_path, commande, "rompu", "lu")
    assert code == CODE_ARGUMENTS, (code, erreur)
    _sans_trace_ni_temoin(erreur)
    assert erreur == _message_arguments(module) + b"EROFS_ATTEINT\n", erreur


# --- SIGINT en attente a la fin de `main` ------------------------------------------------
#
# `_thread.interrupt_main` met un SIGINT en attente comme le gestionnaire C
# (trip_signal), a un instant exact : depuis un `__del__`, sans controle de
# l'interpreteur entre lui et l'instruction suivante.

_PILOTE_SIGINT = """
import _thread, os, signal, sys
from sophia import depot
class Piege:
    __del__ = _thread.interrupt_main
{prelude}
def main():
    sys.stdout.write({temoin!r})
    sys.stderr.write({temoin!r})
{corps}
depot._terminer(main)
"""

CODE_MAIN_SIGINT = 3


def _lancer_sigint(tmp_path, corps, prelude=""):
    pilote = _PILOTE_SIGINT.format(prelude=prelude, corps=corps, temoin=TEMOIN_APRES)
    return _fin_de_processus(tmp_path, [sys.executable, "-I", "-c", pilote], "lu", "lu")


def test_terminer_sigint_en_attente_quand_main_leve_rend_un_sans_trace(tmp_path):
    # Premier Ctrl-C qui echappe a `main`, second en attente pendant son deroulement.
    # Ce SIGINT en attente est leve dans `main`, ou au plus tard par la pose du masque
    # en tete du `finally` de `_terminer` (D6) : toujours dans le `try`, code 1, sans
    # trace. (Sous D5, sans masque, il restait en attente jusqu'a `os._exit` : H2-4.)
    code, sortie, erreur, _ = _lancer_sigint(
        tmp_path, "    p = Piege(); del p\n    raise KeyboardInterrupt"
    )
    assert code == 1, (code, erreur)
    assert (sortie, erreur) == (b"", b"")


def test_terminer_sigint_en_attente_au_retour_de_main_code_de_main_ou_un(tmp_path):
    # Le piege meurt avec le cadre de `main`, apres le calcul de son code : le SIGINT
    # est en attente au plus pres de la fin de `main` (contrat : code de main ou 1).
    code, sortie, erreur, _ = _lancer_sigint(
        tmp_path, f"    p = Piege()\n    return {CODE_MAIN_SIGINT}"
    )
    assert code in (CODE_MAIN_SIGINT, 1), (code, erreur)
    assert (sortie, erreur) == (b"", b"")


# --- Finaliseur Python libere a la sortie de `_terminer` (H2-1, D6) ----------------------
#
# Quand une exception echappe a `main`, la sortie de l'`except` de `_terminer` libere sa
# trace, donc les cadres de `main` et ce qu'ils retiennent : un generateur suspendu dans
# un try/with (`close()`), un objet a `__del__` Python. Ce code s'execute apres `main`,
# avec ses propres points de controle : un SIGINT reel qui y tombe ne doit rien ecrire
# (pas de « Exception ignored »), ni bloquer sur un stderr plein. Vrais SIGINT envoyes
# par pidfd (pas de pid reattribue) ; toute attente est bornee.

_PILOTE_FINALISEUR = """
import os
from sophia import depot, quarantaine

def gen(n):
    try:
        yield
    finally:
        for _ in range(n):
            pass

class Lourd:
    def __del__(self):
        for _ in range(20000):
            pass

def main():
{retenu}
    os.write(1, b"P")
    while True:
        pass

depot._terminer(main)
"""

FINALISEURS = {
    "generateur": "    g = gen(20000); next(g)",
    # le vrai contextmanager de production, suspendu dans son `try`.
    "fermant": "    c = quarantaine._fermant(os.open('/', os.O_RDONLY)); c.__enter__()",
    "del": "    d = Lourd()",
}
# Mesure (passe hostile 2) : sans masque, 28 a 32 lancements sur 100 laissent une trace.
# 15 lancements par finaliseur : le mutant passe vert avec une probabilite < 1 %.
LANCEMENTS_FINALISEUR = 15
LANCEMENTS_DEUX_CTRL_C = 3


def _lancer_finaliseur(tmp_path, retenu, stderr):
    return subprocess.Popen(
        [sys.executable, "-I", "-c", _PILOTE_FINALISEUR.format(retenu=retenu)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
        cwd=tmp_path,
        env=_env(tmp_path),
    )


def _attendre_main(processus):
    """Attend (borne) l'octet que `main` ecrit avant de boucler."""
    import select

    prets, _, _ = select.select([processus.stdout], [], [], DELAI_SIGNAL)
    assert prets, "main jamais atteint (le banc ne prouverait rien)"
    assert os.read(processus.stdout.fileno(), 1) == b"P", "main jamais atteint"


def _rafale_pidfd(processus, duree):
    """SIGINT en boucle par pidfd jusqu'a la fin du processus (au plus `duree` s)."""
    import select
    import signal
    import time

    pidfd = os.pidfd_open(processus.pid)
    envoyes = 0
    fin = time.monotonic() + duree
    try:
        while time.monotonic() < fin:
            try:
                signal.pidfd_send_signal(pidfd, signal.SIGINT)
            except ProcessLookupError:
                break
            envoyes += 1
            if envoyes % 16 == 0 and select.select([pidfd], [], [], 0)[0]:
                break
    finally:
        os.close(pidfd)
    return envoyes


def _attendre_fin(processus):
    """Code de sortie, ou "pendu" (processus tue) au-dela de DELAI_SIGNAL."""
    try:
        return processus.wait(timeout=DELAI_SIGNAL)
    except subprocess.TimeoutExpired:
        processus.kill()
        processus.wait()
        return "pendu"


@pytest.mark.parametrize("finaliseur", sorted(FINALISEURS))
def test_terminer_finaliseur_libere_apres_main_sous_rafale_rien_ecrit_code_un(
    tmp_path, finaliseur
):
    fautifs = []
    for lancement in range(LANCEMENTS_FINALISEUR):
        chemin = tmp_path / f"stderr-{lancement}"
        with open(chemin, "wb") as erreur:
            processus = _lancer_finaliseur(tmp_path, FINALISEURS[finaliseur], erreur)
        try:
            _attendre_main(processus)
            envoyes = _rafale_pidfd(processus, 5.0)
            code = _attendre_fin(processus)
            reste = processus.stdout.read()
        finally:
            if processus.poll() is None:
                processus.kill()
                processus.wait()
            processus.stdout.close()
        bilan = (code, reste, chemin.read_bytes())
        if bilan != (1, b"", b""):
            fautifs.append((lancement, envoyes, *bilan))
    assert not fautifs, (
        f"{len(fautifs)}/{LANCEMENTS_FINALISEUR} lancements ecrivent ou pendent apres "
        f"main : {fautifs[0]!r}"
    )


def test_terminer_deux_ctrl_c_finaliseur_long_stderr_plein_sort_en_un_sans_pendre(
    tmp_path,
):
    # Premier SIGINT : `main` leve ; son generateur se ferme hors de `main` (environ 1 s
    # de travail). Second SIGINT 50 ms plus tard, pendant cette fermeture, stderr = tube
    # plein a lecteur muet : une trace y bloquerait (PA3-2). Attendu : 1, borne.
    import signal
    import time

    retenu = "    g = gen(30_000_000); next(g)"
    for lancement in range(LANCEMENTS_DEUX_CTRL_C):
        lecture, ecriture = _tube_plein(non_bloquant=False)
        try:
            processus = _lancer_finaliseur(tmp_path, retenu, ecriture)
            os.close(ecriture)
            ecriture = None
            try:
                _attendre_main(processus)
                pidfd = os.pidfd_open(processus.pid)
                try:
                    signal.pidfd_send_signal(pidfd, signal.SIGINT)
                    time.sleep(0.05)
                    try:
                        signal.pidfd_send_signal(pidfd, signal.SIGINT)
                    except ProcessLookupError:
                        pass
                finally:
                    os.close(pidfd)
                code = _attendre_fin(processus)
                reste = processus.stdout.read()
            finally:
                if processus.poll() is None:
                    processus.kill()
                    processus.wait()
                processus.stdout.close()
            assert (code, reste, _vider(lecture)) == (1, b"", b""), lancement
        finally:
            for fd in (lecture, ecriture):
                if fd is not None:
                    os.close(fd)
