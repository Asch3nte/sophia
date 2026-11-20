"""Arrets du terminal sous le verrou du Lecteur (F1-1, passe 1/3 SL4b2f).

Contrat : registre sophia-sl4b2.md, « Contrat correctifs passe 1/3 SL4b2f » (F1-1).
SIGTSTP, SIGTTIN et SIGTTOU sont bloques avant la prise de rl et le masque d'origine
est retabli apres sa fermeture, sur tous les chemins, pour `sophia-reprendre` comme
pour `sophia-deposer` ; un Ctrl-Z tape pendant le vidage ne prend effet qu'une fois
rl libre ; le moteur (-p) ne recoit jamais ce blocage.

Monde : `Banc` de `test_reprise` (lecture injectee). Le Ctrl-Z reel passe par un
pty : un moniteur (topologie d'un shell a controle de travaux ou de `sudo use_pty`)
ouvre une session sur l'esclave et met la commande au premier plan dans son propre
groupe ; le banc ecrit l'octet 0x1a au maitre (technique de la passe adverse 1/3).
Toute attente est un sondage borne a GUET_S, jamais un sommeil a duree fixe.
"""

import contextlib
import errno
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sophia import declenchement, reprise
from sophia.lecteur_claude_code import CodeLecture, LectureRefusee

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_declenchement as td
import test_reprise as tr
from test_lecteur_claude_code import (
    MASQUE_DU_BANC,
    _detenteur,
    en_bits,
    masque_courant,
    masque_pose,
)
from test_lecteur_claude_code import monde as _monde_du_lecteur

monde = _monde_du_lecteur

GUET_S = 10.0  # borne de chaque sondage, jamais atteinte quand le contrat tient
DELAI = 30.0
# Le trio du contrat, ecrit en clair (pas la constante du code : c'est l'oracle).
TRIO = frozenset({signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU})
BIT_TSTP = 1 << (signal.SIGTSTP - 1)


@pytest.fixture
def banc(monde, monkeypatch):
    return tr.Banc(monde, monkeypatch)


# --- 1. Ctrl-Z reel pendant `lire`, sous pty -----------------------------------------

# Session sur l'esclave, commande dans son groupe au premier plan ; ecrit le pid de la
# commande dans argv[2], chaque arret dans argv[2].arrets et chaque reprise dans
# argv[2].reprises (diagnostic) ; ne reprend jamais un fils arrete ; rend le code
# du fils. Le setpgid est fait des deux cotes (fils et
# parent), comme dans un shell : le groupe existe quel que soit l'ordonnancement.
MONITEUR = r"""
import os, signal, sys
esclave, fichier_pid, *commande = sys.argv[1:]
os.setsid()
fd = os.open(esclave, os.O_RDWR)
pid = os.fork()
if pid == 0:
    os.setpgid(0, 0)
    for i in (0, 1, 2):
        os.dup2(fd, i)
    os.execvpe(commande[0], commande, os.environ)
try:
    os.setpgid(pid, pid)
except PermissionError:
    # EACCES : le fils a deja fait son execve, donc deja son setpgid(0, 0). Course
    # d'un parent deschedule apres le fork (runner charge) ; les shells l'ignorent.
    pass
signal.signal(signal.SIGTTOU, signal.SIG_IGN)
os.tcsetpgrp(fd, pid)
with open(fichier_pid + ".tmp", "w") as f:
    f.write(str(pid))
os.rename(fichier_pid + ".tmp", fichier_pid)
while True:
    _, statut = os.waitpid(pid, os.WUNTRACED | os.WCONTINUED)
    if os.WIFSTOPPED(statut):
        with open(fichier_pid + ".arrets", "a") as f:
            f.write(f"{os.WSTOPSIG(statut)}\n")
        continue
    if os.WIFCONTINUED(statut):  # diagnostic seul : qui a repris, et quand
        with open(fichier_pid + ".reprises", "a") as f:
            f.write("SIGCONT\n")
        continue
    break
c = os.waitstatus_to_exitcode(statut)
os._exit(c if c >= 0 else 128 - c)
"""

# `lire` du document vise attend le feu du banc (borne GUET_S) : rl reste tenu tant
# que le banc n'a pas fini d'observer.
_ATTENDRE = (
    '        if action == "attendre":\n'
    "            limite = time.monotonic() + 10\n"
    '            while not os.path.exists(cfg["feu"]) and time.monotonic() < limite:\n'
    "                time.sleep(0.01)\n"
    '        publie = nom[:64] + ".json"'
)
_ANCRE = '        publie = nom[:64] + ".json"'
PILOTES = {
    "sophia-reprendre": tr.PILOTE.replace(_ANCRE, _ATTENDRE),
    "sophia-deposer": td.PILOTE.replace(_ANCRE, _ATTENDRE),
}


def test_pilotes_reecrits():
    for pilote in PILOTES.values():
        assert pilote.count('action == "attendre"') == 1
    assert "declenchement.point_d_entree()" in PILOTES["sophia-deposer"]
    assert "reprise.point_d_entree()" in PILOTES["sophia-reprendre"]


def _status(pid: int) -> dict[str, str]:
    try:
        lignes = Path(f"/proc/{pid}/status").read_text().splitlines()
    except FileNotFoundError:
        return {}
    return dict(ligne.split(":\t", 1) for ligne in lignes if ":\t" in ligne)


def _etat(pid: int) -> str:
    return _status(pid).get("State", "?").split()[0]


def _en_attente(pid: int) -> int:
    s = _status(pid)
    return int(s.get("SigPnd", "0"), 16) | int(s.get("ShdPnd", "0"), 16)


def _sonder(predicat) -> bool:
    limite = time.monotonic() + GUET_S
    while time.monotonic() < limite:
        if predicat():
            return True
        time.sleep(0.01)
    return predicat()


def _lire_maitre(maitre: int) -> bytes:
    """Ce qui est deja arrive au maitre, sans attendre."""
    lu = b""
    os.set_blocking(maitre, False)
    while True:
        try:
            bloc = os.read(maitre, 65536)
        except BlockingIOError, OSError:  # OSError : EIO, esclave ferme
            break
        if not bloc:
            break
        lu += bloc
    return lu


def _texte_du_terminal(brut: bytes) -> str:
    # Le pty traduit \n en \r\n et fait l'echo de la touche (« ^Z », ECHOCTL).
    return brut.replace(b"^Z", b"").replace(b"\r\n", b"\n").decode()


@pytest.mark.parametrize("commande", list(PILOTES))
def test_ctrl_z_pendant_le_vidage_n_arrete_qu_apres_la_liberation_de_rl(
    banc, tmp_path, commande
):
    (a,) = banc.deposer(1)
    feu = tmp_path / "feu"
    cfg = td._cfg(banc, {a: "attendre"})
    cfg["feu"] = str(feu)
    env = td._env(banc, cfg)
    argv = banc.argv()
    attendu = f"traite {a}\ndeja_faits_avant 0\n"
    if commande == "sophia-deposer":
        argv = td._argv(banc, td._source(banc))
        nom = td._nom(td.DOC)
        attendu = f"{nom}\ntraite {a}\ntraite {nom}\ndeja_faits_avant 0\n"
    maitre, esclave = os.openpty()
    fichier_pid = tmp_path / "pid"
    erreurs = tmp_path / "moniteur.stderr"
    with erreurs.open("wb") as sortie_erreurs:
        moniteur = subprocess.Popen(
            [sys.executable, "-I", "-c", MONITEUR, os.ttyname(esclave)]
            + [str(fichier_pid), sys.executable, "-I", "-c", PILOTES[commande], *argv],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=sortie_erreurs,
            cwd=banc.m.racine,
            env=env,
        )
    os.close(esclave)
    pid = None

    def diagnostic() -> str:
        # Ce que le moniteur a dit en mourant, et ce que le terminal affiche.
        rc = moniteur.poll()
        arrets, reprises = tmp_path / "pid.arrets", tmp_path / "pid.reprises"
        return (
            f"moniteur {'vivant' if rc is None else f'mort rc={rc}'} ; "
            f"stderr {erreurs.read_bytes()[-2000:]!r} ; "
            f"arrets {arrets.read_text() if arrets.exists() else None!r} ; "
            f"reprises {reprises.read_text() if reprises.exists() else None!r} ; "
            f"terminal {_lire_maitre(maitre)[-2000:]!r}"
        )

    try:
        assert _sonder(fichier_pid.exists), f"moniteur sans pid : {diagnostic()}"
        pid = int(fichier_pid.read_text())
        assert _sonder(lambda: a in tr._lus(banc)), "vidage non commence"
        assert not tr.verrou_libre(banc), "rl doit etre tenu pendant lire"
        # Pendant `lire`, verrou tenu : le trio est bloque.
        sigblk = int(_status(pid)["SigBlk"], 16)
        assert sigblk & en_bits(TRIO) == en_bits(TRIO), hex(sigblk)

        os.write(maitre, b"\x1a")  # le deposant tape Ctrl-Z
        assert _sonder(lambda: _en_attente(pid) & BIT_TSTP or _etat(pid) == "T"), (
            "Ctrl-Z jamais recu"
        )
        assert _etat(pid) != "T", "processus arrete verrou du Lecteur tenu"
        assert _en_attente(pid) & BIT_TSTP, "SIGTSTP ni en attente ni livre"
        assert not tr.verrou_libre(banc), "rl relache avant la fin du vidage"
        assert not (tmp_path / "pid.arrets").exists()

        feu.touch()  # le vidage finit : rl tombe, l'arret prend effet
        assert _sonder(lambda: _etat(pid) == "T"), (
            f"jamais arrete apres le vidage : etat {_etat(pid)} ; {diagnostic()}"
        )
        assert tr.verrou_libre(banc), "arrete verrou du Lecteur tenu"
        avant_fg = _texte_du_terminal(_lire_maitre(maitre))
        assert "traite" not in avant_fg, "rapport parti avant la reprise (fg)"
        if commande == "sophia-deposer":
            assert avant_fg == f"{nom}\n"
        else:
            assert avant_fg == ""

        # Le moniteur doit avoir recolte l'arret avant le `fg` : un SIGCONT envoye
        # avant son waitpid(WUNTRACED) efface l'arret non rapporte (runner charge).
        assert _sonder((tmp_path / "pid.arrets").exists), (
            f"arret jamais vu du moniteur : {diagnostic()}"
        )
        os.kill(pid, signal.SIGCONT)  # le deposant tape `fg`
        rc = moniteur.wait(DELAI)
        sortie = avant_fg + _texte_du_terminal(_lire_maitre(maitre))
        assert rc == 0, sortie
        assert sortie == attendu
        assert (tmp_path / "pid.arrets").read_text() == f"{int(signal.SIGTSTP)}\n"
        assert tr.verrou_libre(banc)
    finally:
        feu.touch()
        if moniteur.poll() is None:
            if pid is not None:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            moniteur.kill()
            moniteur.wait(DELAI)
        os.close(maitre)


# --- 2. Masque du parent identique avant/apres, trio bloque sous rl ------------------

ISSUES = {
    "succes": 0,
    "arret": 4,
    "occupe": 3,
    "refus_preparation": 1,
    "refus_vidage": 1,
    "oserror": 1,
    "exception": 1,
    "keyboard_interrupt": 1,
}
_LEVEES = {
    "refus_vidage": lambda: LectureRefusee(CodeLecture.MOTEUR_ARRETE),
    "oserror": lambda: OSError(errno.EIO, "panne du banc"),
    "exception": lambda: RuntimeError("panne du banc"),
    "keyboard_interrupt": lambda: KeyboardInterrupt(),
}


@pytest.mark.parametrize("issue", list(ISSUES))
@pytest.mark.parametrize("commande", ["sophia-reprendre", "sophia-deposer"])
def test_le_masque_du_parent_est_rendu_tel_qu_avant_sur_tout_chemin(
    banc, monkeypatch, commande, issue
):
    (a,) = banc.deposer(1)
    if commande == "sophia-deposer":
        change = {}
        if issue == "refus_preparation":
            change = {"config_dir": banc.m.depot / "config"}
        argv = td._argv(banc, td._source(banc), **change)
        main = declenchement.main
    else:
        argv = banc.argv()
        if issue == "refus_preparation":
            argv = banc.argv(config_dir=banc.m.depot / "config")
        main = reprise.main
    a_la_preparation: list[set] = []
    sous_rl: list[set] = []
    preparer = reprise.preparer_lecteur
    vider = reprise.vider

    def preparer_guette(*x, **kw):
        a_la_preparation.append(masque_courant())
        return preparer(*x, **kw)

    def vider_guette(*x, **kw):
        sous_rl.append(masque_courant())
        if issue in _LEVEES:
            raise _LEVEES[issue]()
        return vider(*x, **kw)

    def lire_guette(nom):
        sous_rl.append(masque_courant())
        return tr.systemique() if issue == "arret" else None

    monkeypatch.setattr(reprise, "preparer_lecteur", preparer_guette)
    monkeypatch.setattr(reprise, "vider", vider_guette)
    banc.script[a] = lire_guette
    with masque_pose() as avant:
        vus = tr._guetter(banc, monkeypatch, libre=lambda: masque_courant() == avant)
        if issue == "occupe":
            monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", 0.2)
            with _detenteur(banc.m.lecteur):
                code = main(argv)
        else:
            code = main(argv)
        apres = masque_courant()
    assert apres == avant == set(MASQUE_DU_BANC)
    assert code == ISSUES[issue]
    # Le blocage precede la prise de rl, et ajoute le trio au masque de l'appelant.
    assert a_la_preparation == [avant | TRIO]
    attendu_sous_rl = {
        "succes": 2,  # vider puis lire
        "arret": 2,
        "occupe": 0,
        "refus_preparation": 0,
    }.get(issue, 1)
    assert sous_rl == [avant | TRIO] * attendu_sous_rl
    # Toute ecriture part masque retabli.
    assert vus, "aucune ecriture vue : le guet ne prouverait rien"
    assert [ok for _, _, ok in vus] == [True] * len(vus), vus
    if issue != "refus_preparation":  # refus avant la creation du fichier verrou
        assert tr.verrou_libre(banc)


# --- 3. Le moteur n'herite pas du trio -----------------------------------------------


def test_le_p_ne_recoit_pas_les_arrets_du_terminal_bloques(monde):
    """Lance sous MASQUE_DU_BANC + trio (le masque de `_vider_une_fois`) : le -p
    demarre avec MASQUE_DU_BANC seul, le parent retrouve son masque entier."""
    nom = monde.deposer()
    prep = monde.preparer()
    with masque_pose(MASQUE_DU_BANC | TRIO) as avant:
        assert monde.lancer(prep, nom).code == 0
        assert masque_courant() == avant
    (appel,) = monde.lances()
    assert appel["sigblk"] & 0x380000 == 0, hex(appel["sigblk"])
    assert appel["sigblk"] == en_bits(MASQUE_DU_BANC)


def test_le_version_herite_du_blocage_du_trio_sous_vider_une_fois(monde, monkeypatch):
    """Heritage VOULU : le `--version` (lanceur.lire_version_moteur, appele par
    `lancer_lecteur`) reste au premier plan du terminal ; sans blocage, un Ctrl-Z
    l'arreterait. Sous le vrai `reprise._vider_une_fois`, il voit le trio bloque,
    alors que le -p du meme lancement ne le voit pas."""
    # Le faux moteur ne note pas son masque a la ligne `version` : on l'y ajoute,
    # ici seulement (le fichier du moteur est celui de ce banc).
    ancre = '"cwd": os.getcwd(), "pid": os.getpid()})\n    print(VERSION)'
    script = monde.moteur_versionne.read_text()
    assert ancre in script
    monde.moteur_versionne.write_text(
        script.replace(
            ancre, ancre.replace("os.getpid()}", 'os.getpid(), "sigblk": SIGBLK}')
        )
    )
    nom = monde.deposer()
    vu = {}

    def sous_verrou(chemins):
        prep = monde.preparer()
        try:
            vu["code"] = monde.lancer(prep, nom).code
        finally:
            os.close(prep.verrou)
        return "fin du banc"

    monkeypatch.setattr(reprise, "_vider_sous_verrou", sous_verrou)
    avant = masque_courant()
    reprise._vider_une_fois("banc", {}, "occupe")
    assert masque_courant() == avant
    assert vu["code"] == 0
    (v,) = monde.versions_lues()
    (p,) = monde.lances()
    assert v["sigblk"] & 0x380000 == 0x380000, hex(v["sigblk"])
    assert p["sigblk"] & 0x380000 == 0, hex(p["sigblk"])
