"""Jeton longue duree transmis au Lecteur `-p` seul (V0-2c1, contrats J1..J8).

Bancs tires des contrats J1..J8 et des decisions Q1/Q2 du registre V0-2c (section
« Contrats V0-2c1 »), pas de l'implementation : seules les signatures publiques ont
ete lues (`jeton.lire_jeton`, `jeton.identite_repertoire`, `JetonRefuse`,
`lancer_lecteur(..., lecture_jeton=)`, `CodeLecture.JETON`).

Montage : le `monde` de `test_lecteur_claude_code` (faux moteur qui consigne chaque
appel, `--version` comme `-p`, dans un journal du banc ; rien hors de `tmp_path`).
Les codes fins de `CodeJeton` ne sont pas exiges : le contrat J4 dit « refus », cote
Lecteur `LectureRefusee` systemique ; le banc exige `JETON` et l'issue SYSTEMIQUE.

Proprietaire != compte : sans root, un fichier ne change pas de proprietaire. Le banc
reprend la simulation deja etablie du `monde` (uid 0 rendu par `os.fstat`/`os.stat`/
`os.lstat` pour les seuls inodes declares « a root ») : elle ne porte que sur l'inode
du jeton, tout le reste est inchange.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import collections.abc
import dataclasses
import errno
import gc
import logging
import os
import re
import sys
import threading
import traceback
from pathlib import Path

import pytest

from sophia import jeton as jeton_module
from sophia import lecteur_claude_code as lc
from sophia import reprise
from sophia.essais import Issue
from sophia.jeton import CodeJeton, JetonRefuse, identite_repertoire, lire_jeton
from sophia.vidage import LectureEchouee, Rapport

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lecteur_claude_code import (
    DELAI_COURT,
    DELAI_LONG,
    FS_APPEND_FL,
    VERSION_AUTRE,
    VERSION_OK,
    _porte_la_fuite,
    exiger_refus,
)
from test_lecteur_claude_code import monde as _monde_du_lecteur

monde = _monde_du_lecteur

Code = lc.CodeLecture
# Ecrits en clair : l'oracle n'emprunte pas les constantes du module.
NOM = ".sophia-jeton"
VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
SENTINELLE = "sk-ant-oat01-SENTINELLE-9f3c2a7e5b"
SENTINELLE_O = SENTINELLE.encode()
VARIABLES_AUTH = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)
RECUE = "RECUE-DE-L-ENVIRONNEMENT-77d1"
BORNE_FIFO_S = 5.0
REPERTOIRE_DES_BANCS = str(Path(__file__).resolve().parent)


def poser(config: Path, octets: bytes, mode: int = 0o600) -> Path:
    fichier = config / NOM
    descripteur = os.open(fichier, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(descripteur, octets)
    finally:
        os.close(descripteur)
    os.chmod(fichier, mode)
    return fichier


def base_hostile(monde) -> dict[str, str]:
    return {**monde.base, **{v: RECUE for v in VARIABLES_AUTH}}


def fuites(exception: BaseException, marque: bytes = SENTINELLE_O) -> list[str]:
    """Ou la chaine de `exception` (cause, contexte) porte `marque` : message, repr,
    args, locales des cadres hors bancs, et la trace formatee."""
    trouvees = []
    vues = set()
    a_voir = [exception]
    while a_voir:
        e = a_voir.pop()
        if e is None or id(e) in vues:
            continue
        vues.add(id(e))
        if (
            _porte_la_fuite(str(e), marque=marque)
            or _porte_la_fuite(repr(e), marque=marque)
            or _porte_la_fuite(list(e.args), marque=marque)
        ):
            trouvees.append(f"{type(e).__name__} : message ou args")
        tb = e.__traceback__
        while tb is not None:
            cadre = tb.tb_frame
            if not cadre.f_code.co_filename.startswith(REPERTOIRE_DES_BANCS):
                for nom, valeur in cadre.f_locals.items():
                    if _porte_la_fuite(valeur, marque=marque):
                        trouvees.append(f"{cadre.f_code.co_name}.{nom}")
            tb = tb.tb_next
        a_voir += [e.__cause__, e.__context__]
    if marque.decode() in "".join(traceback.format_exception(exception)):
        trouvees.append("trace formatee")
    return trouvees


def exiger_refus_jeton(monde, prep, nom):
    """J4 : `JETON`, systemique, avant tout appel du moteur (`--version` compris),
    profil non ecrit, verrou tenu ; J5 : rien du fichier dans la chaine."""
    refus = exiger_refus(monde, prep, nom, Code.JETON)
    assert monde.appels() == []
    assert lc.classer_refus(refus) is Issue.SYSTEMIQUE
    assert fuites(refus) == []
    return refus


def sans_blocage(appel, debloquer):
    """`appel()` dans un fil borne a BORNE_FIFO_S ; au-dela, `debloquer()` le libere
    et le banc echoue (un lecteur de FIFO bloque attend un ecrivain)."""
    issue = {}

    def corps():
        try:
            issue["valeur"] = appel()
        except BaseException as e:  # noqa: BLE001 - rendue au banc
            issue["erreur"] = e

    fil = threading.Thread(target=corps, daemon=True)
    fil.start()
    fil.join(BORNE_FIFO_S)
    if fil.is_alive():
        debloquer()
        fil.join(BORNE_FIFO_S)
        pytest.fail("la lecture du jeton bloque sur un FIFO")
    return issue


def ecrivain_fifo(fifo: Path):
    def debloquer():
        try:
            os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass

    return debloquer


# ---------------------------------------------------------------------------------
# Unite : lire_jeton
# ---------------------------------------------------------------------------------


@pytest.fixture
def config(tmp_path):
    d = tmp_path / "config"
    d.mkdir(mode=0o700)
    return d


def lire(config):
    return lire_jeton(config, identite_repertoire(config))


@pytest.mark.parametrize(
    "octets, attendu",
    [
        (SENTINELLE_O, SENTINELLE),
        (SENTINELLE_O + b"\n", SENTINELLE),
        (b"x", "x"),
        (b"\x21" * 1024, "!" * 1024),
        (b"\x7e" * 1024 + b"\n", "~" * 1024),
    ],
    ids=["sans_lf", "un_lf_final", "un_octet", "1024_exact", "1024_plus_lf"],
)
def test_jeton_conforme_rendu_sans_son_lf_final(config, octets, attendu):
    poser(config, octets)
    assert lire(config) == attendu


def test_jeton_absent_rend_none(config):
    assert lire(config) is None


INVALIDES = {
    "vide": b"",
    "lf_seul": b"\n",
    "1025": b"a" * 1025,
    "1025_plus_lf": b"a" * 1025 + b"\n",
    "non_ascii": SENTINELLE_O + "é".encode(),
    "octet_8bit": SENTINELLE_O + b"\xff",
    "cr": SENTINELLE_O + b"\r",
    "crlf": SENTINELLE_O + b"\r\n",
    "nul": SENTINELLE_O + b"\x00",
    "espace_interne": SENTINELLE_O[:10] + b" " + SENTINELLE_O[10:],
    "espace_final": SENTINELLE_O + b" ",
    "tabulation": SENTINELLE_O + b"\t",
    "del": SENTINELLE_O + b"\x7f",
    "deux_lignes": SENTINELLE_O + b"\n" + SENTINELLE_O,
    "deux_lignes_lf": SENTINELLE_O + b"\n" + SENTINELLE_O + b"\n",
    "deux_lf_finaux": SENTINELLE_O + b"\n\n",
    "lf_initial": b"\n" + SENTINELLE_O,
}


@pytest.mark.parametrize("cas", sorted(INVALIDES))
def test_jeton_contenu_non_conforme_refuse(config, cas):
    poser(config, INVALIDES[cas])
    with pytest.raises(JetonRefuse) as refus:
        lire(config)
    assert isinstance(refus.value.code, jeton_module.CodeJeton)
    assert fuites(refus.value) == []


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o400, 0o700, 0o604, 0o620])
def test_jeton_mode_autre_que_0600_refuse(config, mode):
    poser(config, SENTINELLE_O, mode)
    with pytest.raises(JetonRefuse):
        lire(config)


def test_jeton_lien_symbolique_vers_fichier_conforme_refuse(config, tmp_path):
    cible = poser(tmp_path, SENTINELLE_O)
    (config / NOM).symlink_to(cible)
    with pytest.raises(JetonRefuse):
        lire(config)


def test_jeton_lien_pendant_refuse_et_pas_absent(config, tmp_path):
    (config / NOM).symlink_to(tmp_path / "nulle-part")
    with pytest.raises(JetonRefuse):
        lire(config)


def test_jeton_repertoire_refuse(config):
    (config / NOM).mkdir(mode=0o700)
    with pytest.raises(JetonRefuse):
        lire(config)


def test_jeton_fifo_refuse_sans_bloquer(config):
    fifo = config / NOM
    os.mkfifo(fifo, 0o600)
    issue = sans_blocage(lambda: lire(config), ecrivain_fifo(fifo))
    assert isinstance(issue.get("erreur"), JetonRefuse), issue


def test_jeton_lien_dur_refuse(config, tmp_path):
    fichier = poser(config, SENTINELLE_O)
    os.link(fichier, tmp_path / "second-nom")
    with pytest.raises(JetonRefuse):
        lire(config)


def test_jeton_identite_d_un_autre_repertoire_refuse_meme_fichier_absent(
    config, tmp_path
):
    autre = tmp_path / "autre"
    autre.mkdir(mode=0o700)
    with pytest.raises(JetonRefuse):
        lire_jeton(config, identite_repertoire(autre))
    poser(config, SENTINELLE_O)
    with pytest.raises(JetonRefuse) as refus:
        lire_jeton(config, identite_repertoire(autre))
    assert fuites(refus.value) == []


def test_jeton_config_en_lien_symbolique_refuse(config, tmp_path):
    poser(config, SENTINELLE_O)
    lien = tmp_path / "lien-config"
    lien.symlink_to(config)
    with pytest.raises(JetonRefuse):
        lire_jeton(lien, identite_repertoire(config))


def test_jeton_refus_ne_porte_que_son_code(config):
    poser(config, SENTINELLE_O + b"\n\n")
    with pytest.raises(JetonRefuse) as refus:
        lire(config)
    e = refus.value
    assert e.args == (e.code,)
    assert str(e) == str(e.code)
    assert SENTINELLE not in repr(e)
    assert fuites(e) == []


# ---------------------------------------------------------------------------------
# Lecteur : J1, J2, J3, J6
# ---------------------------------------------------------------------------------


def test_jeton_conforme_transmis_au_version_et_au_p_avec_le_meme_env(monde):
    poser(monde.config, SENTINELLE_O + b"\n")
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (version,) = monde.versions_lues()
    (appel,) = monde.lances()
    attendu = {**dict(prep.environnement), VARIABLE: SENTINELLE}
    assert appel["env"] == attendu
    assert version["env"] == appel["env"]
    # La preparation n'en garde rien.
    assert VARIABLE not in prep.environnement


def test_jeton_version_injectee_recoit_le_meme_env_que_le_p(monde):
    vus = []

    def version(moteur, environnement, repertoire):
        vus.append(dict(environnement))
        return VERSION_OK

    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom, version_moteur=version)
    (env_version,) = vus
    (appel,) = monde.lances()
    assert env_version == appel["env"]
    assert env_version[VARIABLE] == SENTINELLE


def test_jeton_absent_aucune_variable_et_pas_de_refus(monde):
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (version,) = monde.versions_lues()
    (appel,) = monde.lances()
    assert appel["env"] == dict(prep.environnement)
    assert version["env"] == appel["env"]
    assert VARIABLE not in appel["env"]


@pytest.mark.parametrize("present", [True, False], ids=["fichier", "sans_fichier"])
def test_jeton_variables_d_auth_recues_jamais_transmises_au_lecteur(
    monde, monkeypatch, present
):
    for v in VARIABLES_AUTH:
        monkeypatch.setenv(v, RECUE)
    monde.base = base_hostile(monde)
    if present:
        poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (version,) = monde.versions_lues()
    (appel,) = monde.lances()
    for env in (version["env"], appel["env"], dict(prep.environnement)):
        assert RECUE not in env.values()
        assert not any(n.startswith("CLAUDE_CODE_USE_") for n in env)
        for v in VARIABLES_AUTH[1:]:
            assert v not in env
    # Le jeton recu ne remplace pas celui du fichier, ni ne s'y ajoute.
    if present:
        assert appel["env"][VARIABLE] == SENTINELLE
    else:
        assert VARIABLE not in appel["env"]


# ---------------------------------------------------------------------------------
# Lecteur : J4 (refus avant tout appel du moteur)
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("cas", sorted(INVALIDES))
def test_jeton_lecteur_contenu_non_conforme_refuse_avant_le_moteur(monde, cas):
    poser(monde.config, INVALIDES[cas])
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o400, 0o700])
def test_jeton_lecteur_mode_refuse_avant_le_moteur(monde, mode):
    poser(monde.config, SENTINELLE_O, mode)
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


def test_jeton_lecteur_lien_vers_fichier_conforme_refuse(monde):
    cible = poser(monde.racine, SENTINELLE_O)
    (monde.config / NOM).symlink_to(cible)
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


def test_jeton_lecteur_lien_pendant_refuse(monde):
    (monde.config / NOM).symlink_to(monde.racine / "nulle-part")
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


def test_jeton_lecteur_repertoire_refuse(monde):
    (monde.config / NOM).mkdir(mode=0o700)
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


def test_jeton_lecteur_fifo_refuse_sans_bloquer(monde):
    fifo = monde.config / NOM
    os.mkfifo(fifo, 0o600)
    nom = monde.deposer()
    prep = monde.preparer()
    issue = sans_blocage(lambda: monde.lancer(prep, nom), ecrivain_fifo(fifo))
    erreur = issue.get("erreur")
    assert isinstance(erreur, lc.LectureRefusee), issue
    assert erreur.code is Code.JETON
    assert monde.appels() == []


def test_jeton_lecteur_lien_dur_refuse(monde):
    fichier = poser(monde.config, SENTINELLE_O)
    os.link(fichier, monde.racine / "second-nom")
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


@pytest.mark.skipif(
    os.geteuid() == 0,
    reason="en root, l'uid 0 simule est le compte : la preuve passe par "
    "test_jeton_lecteur_proprietaire_euid_plus_un_refuse_detail",
)
def test_jeton_lecteur_proprietaire_autre_que_le_compte_refuse(monde):
    """Proprietaire simule (uid 0, inode du jeton seul) : voir l'en-tete."""
    fichier = poser(monde.config, SENTINELLE_O)
    monde.declarer_root(fichier)
    nom = monde.deposer()
    prep = monde.preparer()
    exiger_refus_jeton(monde, prep, nom)


@pytest.mark.parametrize(
    "octets",
    [b"!" * 1024, b"!" * 1024 + b"\n", SENTINELLE_O + b"\n"],
    ids=["1024", "1024_lf", "un_lf"],
)
def test_jeton_lecteur_frontieres_acceptees(monde, octets):
    poser(monde.config, octets)
    nom = monde.deposer()
    prep = monde.preparer()
    monde.lancer(prep, nom)
    (appel,) = monde.lances()
    assert appel["env"][VARIABLE] == octets.rstrip(b"\n").decode()


# ---------------------------------------------------------------------------------
# Lecteur : J5 (le jeton n'apparait nulle part)
# ---------------------------------------------------------------------------------


def test_jeton_absent_de_l_argv_du_repr_du_journal_et_des_sorties(monde, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    poser(monde.config, SENTINELLE_O + b"\n")
    nom = monde.deposer()
    prep = monde.preparer()
    resultat = monde.lancer(prep, nom)
    assert len(monde.versions_lues()) == 1
    (appel,) = monde.lances()
    assert appel["env"][VARIABLE] == SENTINELLE  # le banc voit bien le jeton passer
    assert SENTINELLE not in " ".join(appel["argv"])
    assert SENTINELLE not in " ".join(prep.commande)
    assert SENTINELLE not in repr(prep)
    assert SENTINELLE not in repr(resultat)
    assert SENTINELLE_O not in (monde.journal / "journal.jsonl").read_bytes()
    assert SENTINELLE not in repr(monde.profil_ecrit())
    assert SENTINELLE not in caplog.text
    sortie, erreur = capfd.readouterr()
    assert SENTINELLE not in sortie + erreur


def test_jeton_refus_apres_lecture_version_autre_sans_trace_du_jeton(monde):
    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.VERSION,
        profil_intact=False,
        version_moteur=lambda *a: VERSION_AUTRE,
    )
    assert fuites(refus) == []


def test_jeton_refus_apres_le_p_echeance_sans_trace_du_jeton(monde):
    poser(monde.config, SENTINELLE_O)
    monde.regler(sommeil=5)
    nom = monde.deposer()
    prep = monde.preparer()
    refus = exiger_refus(
        monde,
        prep,
        nom,
        Code.ECHEANCE,
        profil_intact=False,
        apres_p=True,
        delai_s=DELAI_COURT,
    )
    (appel,) = monde.lances()
    assert appel["env"][VARIABLE] == SENTINELLE
    assert fuites(refus) == []


def test_jeton_refus_jeton_message_sans_contenu_du_fichier(monde, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    poser(monde.config, SENTINELLE_O + b"\r\n")
    nom = monde.deposer()
    prep = monde.preparer()
    refus = exiger_refus_jeton(monde, prep, nom)
    assert str(refus) == str(Code.JETON)
    assert SENTINELLE not in repr(prep)
    assert SENTINELLE not in caplog.text
    sortie, erreur = capfd.readouterr()
    assert SENTINELLE not in sortie + erreur


# ---------------------------------------------------------------------------------
# Lecteur : J7 (config dir remplace entre revalidation et lecture), J8 (une ouverture)
# ---------------------------------------------------------------------------------


def remplacer_config(monde, *, avec_jeton: bool, en_lien: bool = False):
    """Le config dir deplace, un autre pose a sa place : meme settings, et un jeton
    conforme s'il le faut. `en_lien` : la place prise par un lien vers l'ancien."""
    ancien = monde.racine / "config-ancien"
    os.rename(monde.config, ancien)
    if en_lien:
        monde.config.symlink_to(ancien)
        return
    monde.config.mkdir(mode=0o700)
    (monde.config / "settings.json").write_bytes(
        (ancien / "settings.json").read_bytes()
    )
    if avec_jeton:
        poser(monde.config, SENTINELLE_O)


@pytest.mark.parametrize(
    "avec_jeton, en_lien",
    [(True, False), (False, False), (False, True)],
    ids=["autre_avec_jeton", "autre_sans_jeton", "lien_vers_l_ancien"],
)
def test_jeton_config_remplace_avant_la_lecture_refuse_jeton(
    monde, avec_jeton, en_lien
):
    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()
    lectures = []

    def lecture(config, identite):
        remplacer_config(monde, avec_jeton=avec_jeton, en_lien=en_lien)
        lectures.append(config)
        return lire_jeton(config, identite)

    refus = exiger_refus(monde, prep, nom, Code.JETON, lecture_jeton=lecture)
    assert len(lectures) == 1
    assert monde.appels() == []
    assert fuites(refus) == []


def test_jeton_config_remplace_les_p_suivants_restent_refuses(monde):
    """Comportement constate et rapporte (registre, « choix a confirmer ») : apres un
    remplacement, chaque `-p` suivant de la meme preparation est refuse JETON."""
    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()

    def lecture(config, identite):
        remplacer_config(monde, avec_jeton=True)
        return lire_jeton(config, identite)

    exiger_refus(monde, prep, nom, Code.JETON, lecture_jeton=lecture)
    for _ in range(2):
        with pytest.raises(lc.LectureRefusee) as refus:
            monde.lancer(prep, nom)
        assert refus.value.code is Code.JETON
    assert monde.appels() == []


def test_jeton_une_lecture_et_une_ouverture_par_p(monde, monkeypatch):
    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()
    lectures = []
    ouvertures = []
    reel_open = os.open

    def compter_open(chemin, *a, **kw):
        if os.fspath(chemin).endswith(NOM):
            ouvertures.append(chemin)
        return reel_open(chemin, *a, **kw)

    def lecture(config, identite):
        lectures.append(config)
        return lire_jeton(config, identite)

    monkeypatch.setattr(os, "open", compter_open)
    monde.lancer(prep, nom, lecture_jeton=lecture)
    assert (len(lectures), len(ouvertures)) == (1, 1)
    monde.lancer(prep, nom, lecture_jeton=lecture)
    assert (len(lectures), len(ouvertures)) == (2, 2)
    assert len(monde.lances()) == 2


def test_jeton_lecture_injectee_qui_leve_oserror_refuse_jeton(monde):
    nom = monde.deposer()
    prep = monde.preparer()

    def lecture(config, identite):
        raise OSError(errno.EIO, "disque")

    refus = exiger_refus(monde, prep, nom, Code.JETON, lecture_jeton=lecture)
    assert monde.appels() == []
    assert lc.classer_refus(refus) is Issue.SYSTEMIQUE


# ---------------------------------------------------------------------------------
# Correctifs de relecture V0-2c1 (registre : « echecs silencieux » F1, F2, F3 ;
# « relecture normale » C4 proprietaire). Codes fins ecrits en clair : l'oracle est
# la liste du contrat, pas l'enum du module.
# ---------------------------------------------------------------------------------

CODES_DU_CONTRAT = (
    "config",
    "lien",
    "type",
    "proprietaire",
    "mode",
    "liens_multiples",
    "illisible",
    "taille",
    "forme",
)
FORME_DE_CODE = re.compile(r"[a-z0-9_]+")


def descripteurs() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


class SuiviJeton:
    """Les descripteurs ouverts sur `NOM` : `fermeture` levee APRES la vraie fermeture
    (comme EIO sous Linux : le descripteur est libere), `lecture` levee a la place
    d'un `os.read` sur ce descripteur. `octets_lus` : combien d'octets reellement
    lus (jamais leur contenu)."""

    def __init__(self, monkeypatch, *, fermeture=None, lecture=None):
        self.ouverts: set[int] = set()
        self.octets_lus = 0
        reel_open, reel_close, reel_read = os.open, os.close, os.read

        def ouvrir(chemin, *a, **kw):
            fd = reel_open(chemin, *a, **kw)
            p = chemin if isinstance(chemin, int) else os.fspath(chemin)
            if isinstance(p, str) and p.endswith(NOM):
                self.ouverts.add(fd)
            return fd

        def fermer(fd):
            reel_close(fd)
            if fd in self.ouverts:
                self.ouverts.discard(fd)
                if fermeture is not None:
                    raise fermeture()

        def lire_fd(fd, n):
            if fd in self.ouverts:
                if lecture is not None:
                    raise lecture()
                morceau = reel_read(fd, n)
                self.octets_lus += len(morceau)
                return morceau
            return reel_read(fd, n)

        monkeypatch.setattr(os, "open", ouvrir)
        monkeypatch.setattr(os, "close", fermer)
        monkeypatch.setattr(os, "read", lire_fd)


def proprietaire_autre(monkeypatch, fichier: Path) -> None:
    """`os.fstat` (deja enveloppe par le `monde` s'il y en a un) rend, pour l'inode
    de `fichier` seul, `st_uid = euid + 1` : vrai en root comme hors root."""
    etat = os.lstat(fichier)
    cle = (etat.st_dev, etat.st_ino)
    reel = os.fstat

    def fstat(fd):
        r = reel(fd)
        if (r.st_dev, r.st_ino) != cle:
            return r
        champs = list(r)[:10]
        champs[4] = os.geteuid() + 1
        extras = {n: getattr(r, n) for n in ("st_mtime_ns", "st_ctime_ns", "st_rdev")}
        return os.stat_result(champs, extras)

    monkeypatch.setattr(os, "fstat", fstat)


def _cause_lien(config, monkeypatch):
    cible = config.parent / "jeton-cible"
    cible.write_bytes(SENTINELLE_O)
    cible.chmod(0o600)
    os.symlink(cible, config / NOM)


def _cause_type(config, monkeypatch):
    (config / NOM).mkdir(mode=0o700)


def _cause_proprietaire(config, monkeypatch):
    proprietaire_autre(monkeypatch, poser(config, SENTINELLE_O))


def _cause_mode(config, monkeypatch):
    poser(config, SENTINELLE_O, mode=0o644)


def _cause_liens_multiples(config, monkeypatch):
    os.link(poser(config, SENTINELLE_O), config.parent / "second-nom")


def _cause_illisible(config, monkeypatch):
    poser(config, SENTINELLE_O)
    SuiviJeton(monkeypatch, lecture=lambda: OSError(errno.EIO, "disque"))


def _cause_taille(config, monkeypatch):
    poser(config, b"a" * 1025)


def _cause_forme(config, monkeypatch):
    poser(config, SENTINELLE_O + b"\r\n")


CAUSES_FICHIER = {
    "lien": _cause_lien,
    "type": _cause_type,
    "proprietaire": _cause_proprietaire,
    "mode": _cause_mode,
    "liens_multiples": _cause_liens_multiples,
    "illisible": _cause_illisible,
    "taille": _cause_taille,
    "forme": _cause_forme,
}


def _preparer_cause(monde, monkeypatch, code):
    """Pose la cause `code` ; rend les options du lancement (config : remplace au
    moment de la lecture, comme J7)."""
    if code == "config":

        def lecture(config, identite):
            remplacer_config(monde, avec_jeton=True)
            return lire_jeton(config, identite)

        poser(monde.config, SENTINELLE_O)
        return {"lecture_jeton": lecture}
    CAUSES_FICHIER[code](monde.config, monkeypatch)
    return {}


# -- PROPRIETAIRE, unitaire, sans dependre de l'euid reel --------------------------


def test_jeton_proprietaire_euid_plus_un_refuse_proprietaire(config, monkeypatch):
    proprietaire_autre(monkeypatch, poser(config, SENTINELLE_O))
    with pytest.raises(JetonRefuse) as refus:
        lire(config)
    assert refus.value.code == "proprietaire"
    assert fuites(refus.value) == []


def test_jeton_lecteur_proprietaire_euid_plus_un_refuse_detail(monde, monkeypatch):
    proprietaire_autre(monkeypatch, poser(monde.config, SENTINELLE_O))
    nom = monde.deposer()
    prep = monde.preparer()
    refus = exiger_refus_jeton(monde, prep, nom)
    assert refus.detail == "proprietaire"


# -- F3 : chaque cause J4 a son code fin ------------------------------------------


def test_jeton_codes_du_module_sont_ceux_du_contrat():
    assert sorted(c.value for c in CodeJeton) == sorted(CODES_DU_CONTRAT)


@pytest.mark.parametrize("code", sorted(CAUSES_FICHIER))
def test_jeton_unite_chaque_cause_rend_son_code(config, monkeypatch, code):
    CAUSES_FICHIER[code](config, monkeypatch)
    with pytest.raises(JetonRefuse) as refus:
        lire(config)
    assert refus.value.code == code
    assert fuites(refus.value) == []


def test_jeton_unite_identite_autre_rend_config(config, tmp_path):
    poser(config, SENTINELLE_O)
    autre = tmp_path / "autre"
    autre.mkdir()
    with pytest.raises(JetonRefuse) as refus:
        lire_jeton(config, identite_repertoire(autre))
    assert refus.value.code == "config"


@pytest.mark.parametrize("code", CODES_DU_CONTRAT)
def test_jeton_lecteur_chaque_cause_porte_son_code_en_detail(monde, monkeypatch, code):
    kw = _preparer_cause(monde, monkeypatch, code)
    nom = monde.deposer()
    prep = monde.preparer()
    refus = exiger_refus(monde, prep, nom, Code.JETON, **kw)
    assert monde.appels() == []
    assert isinstance(refus.detail, CodeJeton)
    assert refus.detail == code
    assert FORME_DE_CODE.fullmatch(str(refus.detail))
    assert SENTINELLE not in str(refus.detail) + repr(refus.detail)
    assert lc.classer_refus(refus) is Issue.SYSTEMIQUE
    assert fuites(refus) == []


@pytest.mark.parametrize("code", CODES_DU_CONTRAT)
def test_jeton_detail_jusqu_a_la_ligne_arret_de_reprise(
    monde, monkeypatch, capfd, code
):
    """Lecteur -> `lecture_pour_vidage` (LectureEchouee) -> ligne `arret` du rapport
    de `sophia-reprendre` : `arret <nom> systemique jeton <code>`, sans jeton."""
    kw = _preparer_cause(monde, monkeypatch, code)
    nom = monde.deposer()
    prep = monde.preparer()
    lire_doc = lc.lecture_pour_vidage(
        prep,
        lire_attributs_journal=lambda descripteur: FS_APPEND_FL,
        managed=monde.managed,
        lire_attributs=lambda fichier: FS_APPEND_FL,
        parent_modifiable=lambda parent: False,
        delai_s=DELAI_LONG,
        **kw,
    )
    with pytest.raises(LectureEchouee) as echec:
        lire_doc(nom)
    e = echec.value
    assert (e.issue, e.verification, e.detail) == (Issue.SYSTEMIQUE, Code.JETON, code)
    capfd.readouterr()
    sortie = reprise._rendre(Rapport(arret=(nom, e.issue, e.verification, e.detail)))
    out, err = capfd.readouterr()
    assert sortie == reprise.Sortie.ARRETE
    (ligne,) = [x for x in out.splitlines() if x.startswith("arret ")]
    assert ligne == f"arret {nom} systemique jeton {code}"
    assert FORME_DE_CODE.fullmatch(ligne.split(" ")[-1])
    assert SENTINELLE not in out + err


# -- F1 : la fermeture du jeton leve APRES la lecture -------------------------------


@pytest.mark.parametrize(
    "fermeture",
    [lambda: OSError(errno.EIO, "fermeture"), KeyboardInterrupt],
    ids=["oserror", "interruption"],
)
def test_jeton_unite_fermeture_qui_leve_apres_lecture_sans_trace(
    config, monkeypatch, fermeture
):
    poser(config, SENTINELLE_O + b"\n")
    identite = identite_repertoire(config)
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    attendue = KeyboardInterrupt if fermeture is KeyboardInterrupt else Exception
    with monkeypatch.context() as m, pytest.raises(attendue) as erreur:
        suivi = SuiviJeton(m, fermeture=fermeture)
        lire_jeton(config, identite)
    # Lecture faite avant la fermeture : sans elle, le banc ne prouve rien.
    assert suivi.octets_lus >= len(SENTINELLE_O)
    if attendue is Exception:
        assert isinstance(erreur.value, (JetonRefuse, OSError))
    assert fuites(erreur.value) == []
    assert descripteurs() == avant


def test_jeton_lecteur_fermeture_oserror_apres_lecture_refuse_illisible_sans_trace(
    monde, monkeypatch
):
    poser(monde.config, SENTINELLE_O + b"\n")
    nom = monde.deposer()
    prep = monde.preparer()
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    suivi = SuiviJeton(monkeypatch, fermeture=lambda: OSError(errno.EIO, "fermeture"))
    refus = exiger_refus_jeton(monde, prep, nom)
    assert suivi.octets_lus >= len(SENTINELLE_O)
    assert refus.detail == "illisible"
    assert descripteurs() == avant


def test_jeton_lecteur_fermeture_interrompue_apres_lecture_sans_trace(
    monde, monkeypatch
):
    poser(monde.config, SENTINELLE_O + b"\n")
    nom = monde.deposer()
    prep = monde.preparer()
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    suivi = SuiviJeton(monkeypatch, fermeture=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt) as erreur:
        monde.lancer(prep, nom)
    assert suivi.octets_lus >= len(SENTINELLE_O)
    assert monde.appels() == []
    assert fuites(erreur.value) == []
    assert descripteurs() == avant


class EnvironnementPiege(collections.abc.Mapping):
    """L'environnement de la preparation, qui leve `MemoryError` des que le jeton a
    ete lu (`arme`) : la construction de l'env du Lecteur echoue apres la lecture."""

    def __init__(self, reel):
        self.reel = dict(reel)
        self.arme = False

    def _verifier(self):
        if self.arme:
            raise MemoryError

    def __getitem__(self, cle):
        self._verifier()
        return self.reel[cle]

    def __iter__(self):
        self._verifier()
        return iter(self.reel)

    def __len__(self):
        self._verifier()
        return len(self.reel)

    def keys(self):
        self._verifier()
        return self.reel.keys()


def test_jeton_lecteur_construction_env_memoryerror_apres_lecture_sans_trace(monde):
    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()
    piege = EnvironnementPiege(prep.environnement)
    prep = dataclasses.replace(prep, environnement=piege)
    lus = []

    def lecture(config, identite):
        resultat = lire_jeton(config, identite)
        lus.append(resultat is not None)
        piege.arme = True
        return resultat

    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(MemoryError) as erreur:
        monde.lancer(prep, nom, lecture_jeton=lecture)
    assert lus == [True]
    assert monde.appels() == []
    assert fuites(erreur.value) == []
    assert descripteurs() == avant


# -- F2 : le nettoyage des cadres qui leve ne remplace pas l'exception ----------------


@pytest.mark.parametrize("cas", ["jeton_mode", "version_autre"])
def test_jeton_nettoyage_qui_leve_laisse_remonter_l_exception_d_origine(
    monde, monkeypatch, cas
):
    appels = []

    def clear_frames_qui_leve(tb):
        appels.append(tb)
        raise ValueError("nettoyage injecte")

    if cas == "jeton_mode":
        poser(monde.config, SENTINELLE_O, mode=0o644)
        attendu, detail, kw = Code.JETON, "mode", {}
    else:
        poser(monde.config, SENTINELLE_O)
        attendu, detail, kw = (
            Code.VERSION,
            None,
            {"version_moteur": lambda *a: VERSION_AUTRE},
        )
    nom = monde.deposer()
    prep = monde.preparer()
    with monkeypatch.context() as m, pytest.raises(lc.LectureRefusee) as refus:
        m.setattr(traceback, "clear_frames", clear_frames_qui_leve)
        monde.lancer(prep, nom, **kw)
    assert type(refus.value) is lc.LectureRefusee
    assert refus.value.code == attendu
    assert refus.value.detail == detail
    # Le nettoyage a bien ete tente (sinon le banc ne prouve rien).
    assert appels


def _porteur(secret):
    raise ValueError("membre")


# Hors de REPERTOIRE_DES_BANCS : `fuites` lit les locales de ce cadre.
_porteur.__code__ = _porteur.__code__.replace(co_filename="<porteur-hors-bancs>")


def _membre():
    try:
        _porteur(SENTINELLE)
    except ValueError as e:
        return e
    raise AssertionError("porteur n'a pas leve")


def _membres(groupe):
    for e in groupe.exceptions:
        if isinstance(e, BaseExceptionGroup):
            yield from _membres(e)
        else:
            yield e


def test_jeton_groupe_d_exceptions_membres_nettoyes(monde):
    # Temoin : le detecteur voit bien la sentinelle dans un membre non nettoye.
    assert fuites(_membre()) != []
    poser(monde.config, SENTINELLE_O)
    nom = monde.deposer()
    prep = monde.preparer()

    def lecture(config, identite):
        raise ExceptionGroup(
            "groupe", [_membre(), ExceptionGroup("imbrique", [_membre()])]
        )

    with pytest.raises(ExceptionGroup) as groupe:
        monde.lancer(prep, nom, lecture_jeton=lecture)
    membres = list(_membres(groupe.value))
    assert len(membres) == 2
    assert [fuites(m) for m in membres] == [[], []]
    assert monde.appels() == []
