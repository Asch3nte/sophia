"""`sophia-noms` (I-1b2) : resoudre une reference, l'approuver sous terminal.

Ecrit depuis le contrat du registre sophia-i1 (« I-1b2 — Cadrage expert-domaine »
§2, §5, §6 ; « Decisions de la personne » Q-P1 ; « contrat (implementeur) » E-7..E-9),
pas depuis le code. `main` s'appelle en processus (flux captures en octets) ; ce qui
exige un terminal ou un flux rompu passe par un sous-processus, stdin sur un
pseudo-terminal (`pty`) ou un tube. Rien n'est touche hors de `tmp_path`.
"""

import json
import os
import pty
import select
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

from sophia import noms as commande
from sophia.executant_magasin_noms import nom_fichier, ranger_noms
from sophia.executant_noms import decoder_noms_approuves, rendu_terminal
from sophia.executant_rapport import Projection, Rapport

R1 = "2026-12-01T10:00:00Z"
R2 = "2026-12-02T10:00:00Z"
A = "0123456789abcdef"  # nom approuvable
B = "fedcba9876543210"  # la racine elle-meme
H = "00000000000000ff"  # nom tiers hostile, non approuvable
M = "1111111111111111"  # nom approuvable sous un chemin hostile
INCONNUE = "2222222222222222"

NOM_A = "été 2026.pdf".encode()
HOSTILE = b"\x1b]0;titre\x07\x1b[2J\r\x9b\xff\xfe\xc3"
INTERMEDIAIRE = b"\x1b[31mrouge\r\\x41"
NOMS = {
    A: ("docs", (b"dossier", NOM_A)),
    B: ("docs", ()),
    H: ("docs", (b"a", HOSTILE)),
    M: ("docs", (INTERMEDIAIRE, b"propre")),
}
FRAGMENTS_HOSTILES = [
    b"\x1b",
    b"\r",
    b"\x07",
    b"\x9b",
    b"\xff",
    b"\xc3",
    HOSTILE,
    INTERMEDIAIRE,
    "été".encode(),
]
DELAI = 30.0
DELAI_PTY = 10.0  # borne d'une lecture sur le terminal ; un banc sain en prend < 1 s
QUESTION = (
    "ce nom s'affichera dans le rapport partout ou il apparait, sous toute racine\n"
    "approuver ? taper oui puis Entree : "
)


# --- Montage --------------------------------------------------------------------


@pytest.fixture
def magasin(tmp_path) -> Path:
    repertoire = tmp_path / "noms"
    repertoire.mkdir(mode=0o700)
    repertoire.chmod(0o700)
    rapport = Rapport(version=1, releve=R1, sections=(), omis_sections=0, noms_omis=0)
    ranger_noms(repertoire, Projection(rapport=rapport, noms=NOMS))
    return repertoire


def argv(magasin: Path, ref: str, *, approuver: bool = False) -> list[str]:
    return ["--noms", str(magasin), *(["--approuver"] if approuver else []), "--", ref]


def lancer(capfdbinary, arguments) -> tuple[int, bytes, bytes]:
    capfdbinary.readouterr()
    code = commande.main(arguments)
    sortie = capfdbinary.readouterr()
    return code, sortie.out, sortie.err


def processus(
    arguments, *, stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, tmp_path: Path
):
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from sophia.noms import point_d_entree; point_d_entree()",
            *arguments,
        ],
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        cwd=tmp_path,
        env={
            "PATH": "/nonexistent",
            "HOME": str(tmp_path),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )


def _terminal_brut(esclave: int) -> None:
    """Ni echo ni traduction des fins de ligne : ce que l'on lit sur le maitre est
    exactement ce que le processus a ecrit. Le mode canonique reste (^D = EOF)."""
    attributs = termios.tcgetattr(esclave)
    attributs[1] &= ~termios.OPOST  # oflag
    attributs[3] &= ~termios.ECHO  # lflag
    termios.tcsetattr(esclave, termios.TCSANOW, attributs)


def _lire_maitre(maitre: int, accumule: bytearray, marqueur: bytes | None) -> bool:
    """Lit le maitre jusqu'a `marqueur` (True) ou jusqu'a la fin du processus (False).
    Bornee par `DELAI_PTY` : un processus fige fait echouer le banc, pas l'attendre."""
    limite = time.monotonic() + DELAI_PTY
    while marqueur is None or marqueur not in accumule:
        reste = limite - time.monotonic()
        if reste <= 0:
            raise TimeoutError("processus fige")
        if not select.select([maitre], [], [], reste)[0]:
            continue
        try:
            morceau = os.read(maitre, 4096)
        except OSError:  # EIO : l'esclave est ferme partout, le processus a fini.
            return False
        if not morceau:
            return False
        accumule += morceau
    return True


def approuver(
    magasin: Path,
    ref: str,
    reponse: bytes | None,
    tmp_path: Path,
    *,
    avant: bytes = b"",
    stdout_rompu: bool = False,
):
    """`sophia-noms --approuver` : stdin ET stderr sur un meme pseudo-terminal.

    `avant` est tape AVANT le lancement donc avant la question (tcflush doit le
    jeter). `reponse` n'est ecrite qu'APRES avoir lu la question sur le terminal :
    c'est ce que fait une personne, et ce qu'un tcflush ne jette pas. Rend le code,
    stdout (tube) et tout ce que le processus a ecrit sur son terminal (stderr)."""
    maitre, esclave = pty.openpty()
    lecture = ecriture = -1
    try:
        _terminal_brut(esclave)
        if avant:
            os.write(maitre, avant)
        stdout = subprocess.PIPE
        if stdout_rompu:
            lecture, ecriture = os.pipe()
            os.close(lecture)
            lecture = -1
            stdout = ecriture
        proc = processus(
            argv(magasin, ref, approuver=True),
            stdin=esclave,
            stdout=stdout,
            stderr=esclave,
            tmp_path=tmp_path,
        )
        os.close(esclave)
        esclave = -1
        if ecriture >= 0:
            os.close(ecriture)
            ecriture = -1
        vu = bytearray()
        try:
            if _lire_maitre(maitre, vu, b"Entree : ") and reponse is not None:
                os.write(maitre, reponse)
            _lire_maitre(maitre, vu, None)
            out, _ = proc.communicate(timeout=DELAI)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
    finally:
        for fd in (esclave, lecture, ecriture):
            if fd >= 0:
                os.close(fd)
        os.close(maitre)
    return proc.returncode, out or b"", bytes(vu)


def ascii_imprimable(octets: bytes) -> None:
    """P-3 : seuls `\\n` et l'ASCII imprimable atteignent le terminal."""
    hors = sorted({o for o in octets if not (o == 0x0A or 0x20 <= o <= 0x7E)})
    assert hors == [], hors
    for fragment in FRAGMENTS_HOSTILES:
        assert fragment not in octets


def message_propre(err: bytes, tmp_path: Path, ref: str) -> None:
    """stderr d'un refus : une ligne fixe, sans chemin, sans ref, ASCII."""
    ascii_imprimable(err)
    texte = err.decode("ascii")
    assert texte.startswith("sophia-noms : ")
    assert texte.endswith("\n")
    assert texte.count("\n") == 1
    assert str(tmp_path) not in texte
    assert "/" not in texte
    assert ref not in texte
    assert "Traceback" not in texte


def lignes(ref: str, racine: str, releve: str, composants: tuple[bytes, ...]) -> bytes:
    """L'affichage attendu, ecrit depuis le contrat §2."""
    texte = [f"ref {ref}", f"racine {racine}", f"releve {releve}"]
    if not composants:
        texte.append("chemin .")
    else:
        nom = composants[-1]
        texte += [
            "chemin " + "/".join(rendu_terminal(c) for c in composants),
            f"nom {rendu_terminal(nom)}",
            f"hex {nom.hex()}",
        ]
    return ("\n".join(texte) + "\n").encode("ascii")


# --- Codes de sortie --------------------------------------------------------------


def test_codes_de_sortie():
    assert {s.name: int(s) for s in commande.Sortie} == {
        "AFFICHE": 0,
        "REFUS": 1,
        "ARGUMENTS": 2,
        "INCONNUE": 3,
        "NON_APPROUVABLE": 4,
        "ABANDON": 5,
    }


# --- Affichage (0) --------------------------------------------------------------


def test_affichage_nom_approuvable(magasin, capfdbinary):
    code, out, err = lancer(capfdbinary, argv(magasin, A))
    assert code == 0
    attendu = lignes(A, "docs", R1, (b"dossier", NOM_A)) + b"approuvable oui\n"
    assert out == attendu
    assert b"nom \\xc3\\xa9t\\xc3\\xa9 2026.pdf\n" in out
    assert err == b""


def test_affichage_racine(magasin, capfdbinary):
    code, out, err = lancer(capfdbinary, argv(magasin, B))
    assert code == 0
    assert out == (f"ref {B}\nracine docs\nreleve {R1}\nchemin .\n".encode())
    assert err == b""


def test_affichage_hostile_p3(magasin, capfdbinary):
    code, out, err = lancer(capfdbinary, argv(magasin, H))
    assert code == 0
    assert out == lignes(H, "docs", R1, (b"a", HOSTILE)) + b"approuvable non\n"
    ascii_imprimable(out)
    assert err == b""


def test_affichage_chemin_hostile_p3(magasin, capfdbinary):
    code, out, err = lancer(capfdbinary, argv(magasin, M))
    assert code == 0
    assert out == lignes(M, "docs", R1, (INTERMEDIAIRE, b"propre")) + (
        b"approuvable oui\n"
    )
    assert b"chemin \\x1b[31mrouge\\x0d\\x5cx41/propre\n" in out
    ascii_imprimable(out)
    assert err == b""


def test_affichage_le_plus_recent(magasin, capfdbinary):
    rapport = Rapport(version=1, releve=R2, sections=(), omis_sections=0, noms_omis=0)
    ranger_noms(magasin, Projection(rapport=rapport, noms={A: NOMS[A]}))
    code, out, _ = lancer(capfdbinary, argv(magasin, A))
    assert code == 0
    assert f"releve {R2}\n".encode() in out


def test_sans_double_tiret(magasin, capfdbinary):
    """E-7 : argparse accepte la ref sans `--` (forme d'oubli)."""
    code, out, _ = lancer(capfdbinary, ["--noms", str(magasin), A])
    assert code == 0
    assert out.startswith(f"ref {A}\n".encode())


# --- Arguments (2) : avant tout acces ------------------------------------------


@pytest.mark.parametrize(
    "ref",
    [
        A + "\n",
        "\n" + A,
        A.upper(),
        A[:-1],
        A + "0",
        "été-0123456789ab",
        "０123456789abcdef",
        A[:-1] + "\udcff",
        "\udcff" * 16,
        "\x1b[2J" + A[4:],
        "",
        " " + A,
    ],
)
def test_ref_hors_grammaire(tmp_path, capfdbinary, ref):
    """P-2 : la ref est le premier controle. Magasin inexistant (sinon `absent`, 1)
    et `--approuver` sans terminal (sinon 1) : seul le code 2 dit qu'elle l'a ete."""
    inexistant = tmp_path / "inexistant"
    for arguments in (
        argv(inexistant, ref),
        argv(inexistant, ref, approuver=True),
    ):
        code, out, err = lancer(capfdbinary, arguments)
        assert code == 2
        assert out == b""
        message_propre(err, tmp_path, A)
        for morceau in ("\udcff", "été", "\x1b"):
            assert morceau.encode("utf-8", "surrogatepass") not in err
    assert not inexistant.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--", A],
        ["--noms", "noms", "--", A],
        ["--noms", "", "--", A],
        ["--noms", "/x", "--noms", "/x", "--", A],
        ["--noms", "/x", "--approuver", "--approuver", "--", A],
        ["--noms", "/x", "--", A, B],
        ["--noms", "/x"],
        ["--noms", "/x", "-h"],
        ["--noms", "/x", "--help"],
        ["--nom", "/x", "--", A],
        ["--noms", "/x", "--approuv", "--", A],
        ["--noms", "/x", "--inconnu", "--", A],
        ["--noms"],
    ],
)
def test_arguments_invalides(capfdbinary, tmp_path, arguments):
    code, out, err = lancer(capfdbinary, arguments)
    assert code == 2
    assert out == b""
    message_propre(err, tmp_path, A)


# --- Refus (1) et inconnue (3) -----------------------------------------------------


def test_inconnue(magasin, capfdbinary, tmp_path):
    code, out, err = lancer(capfdbinary, argv(magasin, INCONNUE))
    assert code == 3
    assert out == b""
    message_propre(err, tmp_path, INCONNUE)


def test_magasin_absent(tmp_path, capfdbinary):
    code, out, err = lancer(capfdbinary, argv(tmp_path / "inexistant", A))
    assert code == 1
    assert out == b""
    message_propre(err, tmp_path, A)
    assert b"magasin absent" in err


def test_magasin_corrompu(magasin, capfdbinary, tmp_path):
    """Un fichier corrompu porteur de noms hostiles : le refus n'en dit rien."""
    fichier = magasin / nom_fichier(R1)
    contenu = fichier.read_bytes()
    fichier.chmod(0o600)
    fichier.write_bytes(contenu + b" ")
    fichier.chmod(0o400)
    for ref in (A, H, INCONNUE):
        code, out, err = lancer(capfdbinary, argv(magasin, ref))
        assert code == 1
        assert out == b""
        message_propre(err, tmp_path, ref)
        assert b"corrompu" in err


def test_magasin_collision(magasin, capfdbinary, tmp_path):
    rapport = Rapport(version=1, releve=R2, sections=(), omis_sections=0, noms_omis=0)
    fichier = magasin / nom_fichier(R2)
    donnees = {
        "noms": {H: {"composants": [(HOSTILE + b"2").hex()], "racine": "docs"}},
        "releve": rapport.releve,
        "version": 1,
    }
    fichier.write_bytes(
        json.dumps(donnees, sort_keys=True, separators=(",", ":")).encode()
    )
    fichier.chmod(0o400)
    code, out, err = lancer(capfdbinary, argv(magasin, H))
    assert code == 1
    assert out == b""
    message_propre(err, tmp_path, H)
    assert b"collision" in err


def test_magasin_lecture_errno(magasin, capfdbinary, tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root lit un fichier 0000")
    (magasin / nom_fichier(R1)).chmod(0o000)
    code, out, err = lancer(capfdbinary, argv(magasin, A))
    assert code == 1
    assert out == b""
    message_propre(err, tmp_path, A)
    assert b"lecture EACCES" in err


def test_magasin_ouvert_aux_tiers(magasin, capfdbinary, tmp_path):
    magasin.chmod(0o755)
    code, out, err = lancer(capfdbinary, argv(magasin, A))
    assert code == 1
    assert out == b""
    message_propre(err, tmp_path, A)
    assert b"repertoire" in err


@pytest.mark.parametrize(
    "exception",
    [
        KeyboardInterrupt(),
        RuntimeError(HOSTILE.decode("latin-1")),
        OSError(5, HOSTILE.decode("latin-1"), "/chemin/secret"),
        SystemExit(HOSTILE.decode("latin-1")),
    ],
    ids=["interruption", "imprevu", "oserror", "systemexit"],
)
def test_imprevu_sans_trace(magasin, capfdbinary, tmp_path, monkeypatch, exception):
    """Interruption ou imprevu pendant la resolution : 1, rien sur stdout, et le texte
    de l'exception (ici un nom tiers) n'atteint pas stderr."""

    def lever(*args, **kwargs):
        raise exception

    monkeypatch.setattr(commande, "resoudre", lever)
    code, out, err = lancer(capfdbinary, argv(magasin, A))
    assert code == 1
    assert out == b""
    message_propre(err, tmp_path, A)
    assert b"secret" not in err


# --- Approbation : terminal exige -----------------------------------------------


def test_approuver_sans_terminal(magasin, tmp_path):
    """stdin en tube : refus avant tout affichage du nom, meme si `oui` y attend."""
    proc = processus(
        argv(magasin, A, approuver=True), stdin=subprocess.PIPE, tmp_path=tmp_path
    )
    out, err = proc.communicate(b"oui\n", timeout=DELAI)
    assert proc.returncode == 1
    assert out == b""
    assert err == b"sophia-noms : confirmation impossible sans terminal (ssh -t)\n"


def test_approuver_sans_terminal_nom_hostile(magasin, tmp_path):
    proc = processus(
        argv(magasin, H, approuver=True), stdin=subprocess.DEVNULL, tmp_path=tmp_path
    )
    out, err = proc.communicate(timeout=DELAI)
    assert proc.returncode == 1
    assert out == b""
    assert err == b"sophia-noms : confirmation impossible sans terminal (ssh -t)\n"


# --- Approbation sous pseudo-terminal ---------------------------------------


@pytest.mark.parametrize(
    "reponse", [b"oui\n", b"oui\x04"], ids=["oui-entree", "oui-eof"]
)
def test_approuver_oui(magasin, tmp_path, reponse):
    code, out, err = approuver(magasin, A, reponse, tmp_path)
    assert code == 0
    assert out == b'"' + NOM_A.hex().encode() + b'"\n'
    # L'element se colle tel quel dans la liste du fichier root.
    approuves = decoder_noms_approuves(json.loads("[" + out.decode("ascii") + "]"))
    assert NOM_A in approuves
    assert len(approuves) == 1
    # Le nom a ete montre sur stderr avant la question.
    attendu = lignes(A, "docs", R1, (b"dossier", NOM_A)) + b"approuvable oui\n"
    assert err.startswith(attendu + QUESTION.encode())
    ascii_imprimable(err)


def test_approuver_element_s_ajoute_a_une_liste(magasin, tmp_path):
    code, out, _ = approuver(magasin, M, b"oui\n", tmp_path)
    assert code == 0
    liste = '["' + NOM_A.hex() + '",' + out.decode("ascii").strip() + "]"
    approuves = decoder_noms_approuves(json.loads(liste))
    assert b"propre" in approuves
    assert NOM_A in approuves


@pytest.mark.parametrize(
    "reponse",
    [
        b"ouii\n",
        b"OUI\n",
        b"Oui\n",
        b"non\n",
        b"o\n",
        b"\n",
        b" oui\n",
        b"oui \n",
        b"yes\n",
        b"\x04",
        b"oui" + b"i" * 20 + b"\n",
        b"oui\n".rjust(17, b" "),
    ],
    ids=[
        "ouii",
        "OUI",
        "Oui",
        "non",
        "o",
        "vide",
        "espace-avant",
        "espace-apres",
        "yes",
        "eof-vide",
        "plus-de-16",
        "17-octets",
    ],
)
def test_approuver_abandon(magasin, tmp_path, reponse):
    code, out, err = approuver(magasin, A, reponse, tmp_path)
    assert code == 5
    assert out == b""
    ascii_imprimable(err)
    assert err.endswith(b"\n")
    assert QUESTION.encode() in err


def test_approuver_racine_sans_question(magasin, tmp_path):
    code, out, err = approuver(magasin, B, b"oui\n", tmp_path)
    assert code == 4
    assert out == b""
    assert err.startswith(f"ref {B}\nracine docs\nreleve {R1}\nchemin .\n".encode())
    assert b"approuver ?" not in err
    ascii_imprimable(err)


def test_approuver_non_approuvable_p3(magasin, tmp_path):
    """P-3 sur stderr, dans le refus `non_approuvable` compris : apres l'affichage,
    sans question."""
    code, out, err = approuver(magasin, H, b"oui\n", tmp_path)
    assert code == 4
    assert out == b""
    attendu = lignes(H, "docs", R1, (b"a", HOSTILE)) + b"approuvable non\n"
    assert err.startswith(attendu)
    assert b"approuver ?" not in err
    ascii_imprimable(err)


def test_approuver_chemin_hostile_p3(magasin, tmp_path):
    code, out, err = approuver(magasin, M, b"non\n", tmp_path)
    assert code == 5
    assert out == b""
    ascii_imprimable(err)
    assert b"chemin \\x1b[31mrouge\\x0d\\x5cx41/propre\n" in err


def test_approuver_inconnue(magasin, tmp_path):
    code, out, err = approuver(magasin, INCONNUE, b"oui\n", tmp_path)
    assert code == 3
    assert out == b""
    message_propre(err, tmp_path, INCONNUE)


def test_approuver_ref_hors_grammaire(magasin, tmp_path):
    code, out, err = approuver(magasin, A + "\n", b"oui\n", tmp_path)
    assert code == 2
    assert out == b""
    message_propre(err, tmp_path, A)


# --- Flux rompus ----------------------------------------------------------------


def test_affichage_stdout_rompu(magasin, tmp_path):
    lecture, ecriture = os.pipe()
    os.close(lecture)
    try:
        proc = processus(
            argv(magasin, A),
            stdin=subprocess.DEVNULL,
            stdout=ecriture,
            tmp_path=tmp_path,
        )
    finally:
        os.close(ecriture)
    _, err = proc.communicate(timeout=DELAI)
    assert proc.returncode == 1
    message_propre(err, tmp_path, A)


def test_approbation_stdout_rompu(magasin, tmp_path):
    """L'element approuve ne s'imprime pas : 1, et stderr dit de ne pas coller."""
    code, out, err = approuver(magasin, A, b"oui\n", tmp_path, stdout_rompu=True)
    assert code == 1
    assert out == b""
    fin = err.split(QUESTION.encode())[1]
    ascii_imprimable(fin)
    assert fin.endswith(b"\n")
    assert b"ne pas le coller" in fin.splitlines()[-1]


# --- RN-2 : stderr doit etre un terminal aussi -----------------------------------

REFUS_TERMINAL = b"sophia-noms : confirmation impossible sans terminal (ssh -t)\n"


@pytest.mark.parametrize("ref", [A, H, B], ids=["approuvable", "hostile", "racine"])
def test_approuver_stderr_en_tube_refus_avant_tout_affichage(magasin, tmp_path, ref):
    """stdin est un terminal, stderr un tube (question et nom invisibles) : 1, et
    le nom n'est affiche nulle part -- stderr n'est que le message fixe."""
    maitre, esclave = pty.openpty()
    try:
        proc = processus(
            argv(magasin, ref, approuver=True), stdin=esclave, tmp_path=tmp_path
        )
        os.close(esclave)
        esclave = -1
        os.write(maitre, b"oui\n")  # tape d'avance : ne doit rien approuver
        out, err = proc.communicate(timeout=DELAI)
    finally:
        if esclave >= 0:
            os.close(esclave)
        os.close(maitre)
    assert proc.returncode == 1
    assert out == b""
    assert err == REFUS_TERMINAL


def test_approuver_stdout_seul_tube_ne_suffit_pas_stdin_tube(magasin, tmp_path):
    """stdin en tube, stderr en terminal : 1 aussi (la reponse viendrait d'un tube)."""
    maitre, esclave = pty.openpty()
    try:
        _terminal_brut(esclave)
        proc = processus(
            argv(magasin, A, approuver=True),
            stdin=subprocess.PIPE,
            stderr=esclave,
            tmp_path=tmp_path,
        )
        os.close(esclave)
        esclave = -1
        out, _ = proc.communicate(b"oui\n", timeout=DELAI)
        vu = bytearray()
        _lire_maitre(maitre, vu, None)
    finally:
        if esclave >= 0:
            os.close(esclave)
        os.close(maitre)
    assert proc.returncode == 1
    assert out == b""
    assert bytes(vu) == REFUS_TERMINAL


# --- RN-1 : ce qui est tape avant la question est jete ---------------------------


def test_approuver_saisie_anticipee_jetee_puis_oui(magasin, tmp_path):
    """`oui` tape avant la question est jete ; le `oui` tape apres la question, lui,
    approuve : la lecture attend la reponse d'apres."""
    code, out, _ = approuver(magasin, A, b"oui\n", tmp_path, avant=b"oui\n")
    assert code == 0
    assert out == b'"' + NOM_A.hex().encode() + b'"\n'


def test_approuver_saisie_anticipee_n_approuve_pas(magasin, tmp_path):
    """`oui` tape d'avance, puis seulement EOF apres la question : si la saisie
    anticipee avait ete lue, ce serait 0 ; jetee, la lecture voit EOF -> 5."""
    code, out, err = approuver(magasin, A, b"\x04", tmp_path, avant=b"oui\n")
    assert code == 5
    assert out == b""
    assert QUESTION.encode() in err


def test_approuver_saisie_anticipee_puis_autre_reponse(magasin, tmp_path):
    code, out, _ = approuver(magasin, A, b"non\n", tmp_path, avant=b"oui\n")
    assert code == 5
    assert out == b""


# --- tcflush : appel, ordre, echec ------------------------------------------------


def _en_terminal(monkeypatch, reponse: bytes, evenements: list):
    """Rend `main` approuvable en processus : isatty vrai, tcflush et lecture de
    stdin espionnes (la lecture rend `reponse` sans toucher au vrai stdin)."""
    vrai_read = os.read
    monkeypatch.setattr(os, "isatty", lambda fd: True)
    monkeypatch.setattr(
        termios, "tcflush", lambda fd, file: evenements.append(("flush", fd, file))
    )

    def lire(fd, taille):
        if fd == 0:
            evenements.append(("read", fd))
            return reponse
        return vrai_read(fd, taille)

    monkeypatch.setattr(os, "read", lire)


def test_tcflush_avant_la_lecture_de_la_reponse(magasin, capfdbinary, monkeypatch):
    evenements: list = []
    _en_terminal(monkeypatch, b"oui\n", evenements)
    code, out, _ = lancer(capfdbinary, argv(magasin, A, approuver=True))
    assert code == 0
    assert out == b'"' + NOM_A.hex().encode() + b'"\n'
    assert evenements == [("flush", 0, termios.TCIFLUSH), ("read", 0)]


def test_tcflush_en_echec_reponse_illisible(magasin, capfdbinary, monkeypatch):
    evenements: list = []
    _en_terminal(monkeypatch, b"oui\n", evenements)

    def echec(fd, file):
        raise termios.error(25, "pas un terminal")

    monkeypatch.setattr(termios, "tcflush", echec)
    code, out, err = lancer(capfdbinary, argv(magasin, A, approuver=True))
    assert code == 1
    assert out == b""  # la reponse n'est jamais lue : rien n'est imprime
    assert evenements == []
    assert err.endswith(b"sophia-noms : reponse illisible, rien n'est imprime\n")
    assert b"pas un terminal" not in err
    assert b"Traceback" not in err


# --- SF-1 : interruption apres l'ecriture complete --------------------------------


def _interrompre_apres_ecriture(monkeypatch):
    vrai = commande._annoncer

    def annoncer(texte):
        vrai(texte)
        raise KeyboardInterrupt

    monkeypatch.setattr(commande, "_annoncer", annoncer)


def test_interruption_apres_ecriture_affichage(magasin, capfdbinary, monkeypatch):
    _interrompre_apres_ecriture(monkeypatch)
    code, out, err = lancer(capfdbinary, argv(magasin, A))
    assert code == 1
    assert out.startswith(b"ref " + A.encode())  # stdout complet, et le dit
    assert err == b"sophia-noms : interrompu, affichage peut-etre incomplet\n"
    assert b"rien n'est imprime" not in err


def test_interruption_apres_ecriture_approbation(magasin, capfdbinary, monkeypatch):
    _en_terminal(monkeypatch, b"oui\n", [])
    _interrompre_apres_ecriture(monkeypatch)
    code, out, err = lancer(capfdbinary, argv(magasin, A, approuver=True))
    assert code == 1
    assert out == b'"' + NOM_A.hex().encode() + b'"\n'
    assert err.endswith(
        b"sophia-noms : interrompu, l'element imprime peut etre incomplet : "
        b"ne pas le coller\n"
    )
    assert b"rien n'est imprime" not in err
