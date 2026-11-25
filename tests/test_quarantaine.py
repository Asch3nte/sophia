"""Essais d'un document et sa mise en quarantaine (V0-2b2b, SL4b2c).

Contrat : registre sophia-sl4b2.md, « SL4b2c — cadrage » §1, §2, §5 et ses 17 bancs
(§6), les decisions de la personne et les ecarts acceptes par l'orchestrateur. Les
bancs sont nommes `test_bN_...` d'apres le numero du contrat ; les courses, le reste
`.<sha>.nouveau` et les pannes injectees viennent de la liste de l'implementeur.

Invariant garde a chaque panne : le document existe toujours au moins une fois, sous
son inode, jamais copie, jamais ecrase, et aucune fiche partielle n'est visible.

Tout vit sous `tmp_path` : le verrou est celui du lanceur (`prendre_verrou`) sur un
repertoire d'execution jetable ; rien ne touche au repertoire personnel ni au reseau.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import ast
import enum
import errno
import gc
import inspect
import json
import os
import signal
import stat
import subprocess
import sys
import traceback
from dataclasses import FrozenInstanceError, dataclass
from hashlib import sha256
from pathlib import Path

import pytest

from sophia import quarantaine as module_quarantaine
from sophia.depot import document_conforme
from sophia.essais import Issue
from sophia.lanceur import prendre_verrou
from sophia.lecteur_claude_code import CodeLecture
from sophia.magasin import CodePublication
from sophia.quarantaine import (
    ESSAIS_MAX,
    QUARANTAINES_MAX,
    CodeQuarantaine,
    Epuise,
    Essai,
    QuarantaineRefusee,
    annuler_essai,
    commencer_essai,
    mettre_en_quarantaine,
    solder_essai,
)
from sophia.sortie_claude_code import CodeEnveloppe
from sophia.sortie_lecteur import CodeRejet

SRC = Path(__file__).resolve().parents[1] / "src" / "sophia"
CANARI = b"CANARI-CONTENU-QUARANTAINE-9d41"
# 2027-01-15T08:00:00Z, verifie par `date -u -d @1800000000` (pas par le module).
INSTANT = 1_800_000_000
DATE_ATTENDUE = "2027-01-15T08:00:00Z"
CLES_FICHE = {
    "version",
    "document",
    "issue",
    "verification",
    "detail",
    "essais",
    "date",
}
VERIFICATION = CodeLecture(next(iter(CodeLecture)).value)
DETAIL = CodeRejet(next(iter(CodeRejet)).value)


def horloge():
    return float(INSTANT)


# --- Montage -------------------------------------------------------------------


@dataclass
class Monde:
    racine: Path
    lecteur: Path
    boite: Path
    quarantaine: Path
    essais: Path
    verrou: int
    serie: int = 0

    def deposer(self, contenu: bytes | None = None, extension: str = "pdf") -> str:
        """Un document conforme en boite : 0400, nlink 1, nomme par son sha256."""
        if contenu is None:
            self.serie += 1
            contenu = b"%PDF-1.4\n" + CANARI + b"\n%d\n" % self.serie
        nom = f"{sha256(contenu).hexdigest()}.{extension}"
        _creer(self.boite / nom, contenu)
        return nom

    def redeposer(self, nom: str) -> int:
        """Meme contenu, nouvel inode (le nouveau est cree avant le retrait de
        l'ancien : l'inode ne peut pas etre reutilise)."""
        contenu = (self.boite / nom).read_bytes()
        neuf = self.racine / "redepot"
        _creer(neuf, contenu)
        os.unlink(self.boite / nom)
        os.rename(neuf, self.boite / nom)
        return os.lstat(self.boite / nom).st_ino

    def compteur(self, nom: str) -> Path:
        return self.essais / nom[:64]

    def poser_compteur(self, nom: str, octets: bytes, mode: int = 0o400) -> None:
        chemin = self.compteur(nom)
        if os.path.lexists(chemin):
            os.unlink(chemin)
        _creer(chemin, octets, mode)


def _creer(chemin: Path, contenu: bytes, mode: int = 0o400) -> None:
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, contenu)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def _prive(chemin: Path) -> Path:
    chemin.mkdir()
    chemin.chmod(0o700)
    return chemin


def fabriquer(racine: Path) -> Monde:
    racine.mkdir(parents=True, exist_ok=True)
    lecteur = racine / "lecteur"
    verrou = prendre_verrou(lecteur)
    boite = _prive(lecteur / "boite_entree")
    quarantaine = _prive(racine / "quarantaine")
    essais = _prive(quarantaine / "essais")
    return Monde(racine, lecteur, boite, quarantaine, essais, verrou)


def liberer(monde: Monde) -> None:
    if monde.verrou >= 0:
        try:
            os.close(monde.verrou)
        except OSError:
            pass
        monde.verrou = -1


@pytest.fixture
def monde(tmp_path):
    m = fabriquer(tmp_path / "monde")
    yield m
    liberer(m)


def photo(*racines: Path) -> dict:
    """Etat complet sans suivre de lien : inode, mode, liens, proprio, contenu."""
    vue = {}
    for racine in racines:
        if not os.path.lexists(racine):
            vue[str(racine)] = None
            continue
        chemins = [racine]
        if racine.is_dir() and not racine.is_symlink():
            for dossier, sous, fichiers in os.walk(racine, followlinks=False):
                chemins += [Path(dossier) / n for n in sorted(sous + fichiers)]
        for chemin in chemins:
            etat = os.lstat(chemin)
            contenu = None
            if stat.S_ISLNK(etat.st_mode):
                contenu = os.readlink(chemin)
            elif stat.S_ISREG(etat.st_mode) and etat.st_mode & 0o400:
                contenu = chemin.read_bytes()
            vue[str(chemin)] = (
                etat.st_ino,
                etat.st_mode,
                etat.st_nlink,
                etat.st_uid,
                contenu,
            )
    return vue


def tout(m: Monde) -> dict:
    return photo(m.racine)


def commencer(m, nom):
    return commencer_essai(m.verrou, m.lecteur, m.quarantaine, nom)


def solder(m, essai, issue, verification=None, detail=None):
    return solder_essai(
        m.verrou,
        m.lecteur,
        m.quarantaine,
        essai,
        issue,
        verification,
        detail,
        maintenant=horloge,
    )


def annuler(m, essai):
    return annuler_essai(m.verrou, m.lecteur, m.quarantaine, essai)


def quarantainer(m, nom, *, issue=None, verification=None, detail=None, essais=3):
    return mettre_en_quarantaine(
        m.verrou,
        m.lecteur,
        m.quarantaine,
        nom,
        issue=issue,
        verification=verification,
        detail=detail,
        essais=essais,
        maintenant=horloge,
    )


def epuiser(m, nom) -> Essai:
    for _ in range(ESSAIS_MAX):
        essai = commencer(m, nom)
    assert essai.rang == ESSAIS_MAX
    return essai


def refus(code, fonction, *args, **kwargs) -> QuarantaineRefusee:
    with pytest.raises(QuarantaineRefusee) as info:
        fonction(*args, **kwargs)
    assert info.value.code is code, info.value.code
    return info.value


def lire_fiche(chemin: Path) -> dict:
    brut = chemin.read_bytes()
    assert brut.endswith(b"\n") and brut.count(b"\n") == 1, brut
    texte = brut.decode("ascii")
    valeurs = json.loads(texte)
    assert set(valeurs) == CLES_FICHE, valeurs
    return valeurs


def descripteurs_ouverts() -> int:
    return len(os.listdir("/proc/self/fd"))


def identite(m: Monde, nom: str) -> tuple[int, int]:
    """(inode, `st_mtime_ns`) du document en boite : l'identite que compte un essai
    (K1)."""
    etat = os.lstat(m.boite / nom)
    return etat.st_ino, etat.st_mtime_ns


def ligne(n: int, inode: int, mtime_ns: int) -> bytes:
    """Forme exacte d'un compteur (K1) : "<n> <inode> <mtime_ns>\n"."""
    return f"{n} {inode} {mtime_ns}\n".encode("ascii")


# --- Injection d'appels systeme --------------------------------------------------

SURVEILLES = (
    "open",
    "read",
    "write",
    "fsync",
    "fchmod",
    "fstat",
    "stat",
    "link",
    "unlink",
    "rename",
)


class Injecteur:
    """Enrobe les appels de `os` faits depuis `sophia.*` (pytest n'est pas touche).

    `panne` = (fonction, rang de l'appel dans cette fonction, exception a lever).
    `avant` / `apres` : rappel (fonction, args, kwargs) autour de l'appel reel, pour
    les courses. `court` : chaque `write` n'ecrit qu'un octet."""

    def __init__(self, mp, *, panne=None, avant=None, apres=None, court=False):
        self.appels: list[tuple[str, int]] = []
        self.panne = panne
        self.avant = avant
        self.apres = apres
        self.court = court
        self.reels = {n: getattr(os, n) for n in SURVEILLES}
        for n in SURVEILLES:
            mp.setattr(os, n, self._enrober(n))

    def _enrober(self, nom):
        reel = self.reels[nom]

        def enrobe(*args, **kwargs):
            appelant = sys._getframe(1).f_globals.get("__name__", "")
            if not appelant.startswith("sophia."):
                return reel(*args, **kwargs)
            rang = sum(1 for f, _ in self.appels if f == nom)
            self.appels.append((nom, rang))
            if self.panne is not None and self.panne[:2] == (nom, rang):
                raise self.panne[2]
            if self.avant is not None:
                self.avant(nom, args, kwargs)
            if nom == "write" and self.court:
                resultat = reel(args[0], bytes(args[1])[:1])
            else:
                resultat = reel(*args, **kwargs)
            if self.apres is not None:
                self.apres(nom, args, kwargs)
            return resultat

        return enrobe


def pannes_pour(fonction: str):
    yield OSError(errno.ENOSPC, "injecte")
    yield OSError(errno.EIO, "injecte")
    yield KeyboardInterrupt()
    if fonction == "link":
        yield OSError(errno.EXDEV, "injecte")


def verifier_invariant(m: Monde, nom: str, inode: int, contenu: bytes) -> None:
    """Le document existe au moins une fois sous son inode, chaque nom qui le porte
    est en boite ou en quarantaine, pas de copie, pas de fiche partielle visible."""
    empreinte = nom[:64]
    noms_doc = []
    for repertoire in (m.boite, m.quarantaine):
        for entree in os.listdir(repertoire):
            chemin = repertoire / entree
            etat = os.lstat(chemin)
            if repertoire == m.quarantaine and entree == "essais":
                continue
            if repertoire == m.boite:
                assert entree == nom, f"entree inattendue en boite : {entree}"
            else:
                attendu = entree.startswith(empreinte + ".") and entree.endswith(
                    (".fiche", ".pdf")
                )
                assert attendu, f"entree inattendue en quarantaine : {entree}"
            if entree.endswith(".fiche"):
                assert stat.S_ISREG(etat.st_mode)
                assert stat.S_IMODE(etat.st_mode) == 0o400
                lire_fiche(chemin)
                continue
            if etat.st_ino == inode:
                noms_doc.append(chemin)
            elif stat.S_ISREG(etat.st_mode):
                assert chemin.read_bytes() != contenu, f"copie : {chemin}"
    assert noms_doc, "le document n'existe plus"
    assert os.lstat(noms_doc[0]).st_nlink == len(noms_doc), "lien hors boite/q"
    assert noms_doc[0].read_bytes() == contenu
    assert stat.S_IMODE(os.lstat(noms_doc[0]).st_mode) == 0o400


def verifier_compteur_sain(m: Monde, nom: str, valeurs: set) -> None:
    """Compteur absent ou d'une des valeurs admises, jamais partiel."""
    chemin = m.compteur(nom)
    if not os.path.lexists(chemin):
        assert None in valeurs, "compteur absent"
        return
    assert chemin.read_bytes() in valeurs, chemin.read_bytes()
    etat = os.lstat(chemin)
    assert stat.S_ISREG(etat.st_mode) and etat.st_nlink == 1
    assert stat.S_IMODE(etat.st_mode) == 0o400


def reprendre(m: Monde, nom: str) -> None:
    """Le vidage suivant, tel que SL4b2d le menera : commencer, et sur `Epuise`
    la voie de quarantaine (essai interrompu, null/null)."""
    try:
        resultat = commencer(m, nom)
    except QuarantaineRefusee as refuse:
        assert refuse.code is CodeQuarantaine.DOCUMENT_ABSENT, refuse.code
        return
    assert isinstance(resultat, Epuise), resultat
    quarantainer(m, nom)


def verifier_quarantaine_finale(m: Monde, nom: str, inode: int, contenu: bytes):
    """Document une seule fois, en quarantaine, avec sa fiche ; boite vide."""
    empreinte, extension = nom.split(".")
    assert not os.path.lexists(m.boite / nom)
    docs = [
        e
        for e in os.listdir(m.quarantaine)
        if e.startswith(empreinte + ".") and e.endswith("." + extension)
    ]
    assert len(docs) == 1, docs
    rang = docs[0].split(".")[1]
    chemin = m.quarantaine / docs[0]
    etat = os.lstat(chemin)
    assert etat.st_ino == inode and etat.st_nlink == 1
    assert chemin.read_bytes() == contenu
    assert sorted(os.listdir(m.quarantaine)) == sorted(
        ["essais", docs[0], f"{empreinte}.{rang}.fiche"]
    )
    fiche = lire_fiche(m.quarantaine / f"{empreinte}.{rang}.fiche")
    assert fiche["document"] == nom
    assert not [e for e in os.listdir(m.essais) if e.endswith(".nouveau")]
    return rang


# --- Contrat : constantes et forme publique ----------------------------------------


def test_constantes_et_codes_du_contrat():
    assert ESSAIS_MAX == 3
    assert QUARANTAINES_MAX == 9
    assert {c.name for c in CodeQuarantaine} == {
        "REPERTOIRE",
        "VERROU",
        "COMPTEUR",
        "ETAT",
        "DOCUMENT_ABSENT",
        "DOCUMENT_ALTERE",
        "AUTRE_SYSTEME",
        "SATUREE",
        "ECRITURE",
    }


# --- Banc 1 : rangs, forme exacte, 0400 ; 4e -> Epuise sans ecrire -------------------


def test_b1_rangs_un_deux_trois_forme_exacte_puis_epuise_sans_rien_ecrire(monde):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    for rang in (1, 2, 3):
        essai = commencer(monde, nom)
        assert essai == Essai(nom, inode, mtime, rang)
        chemin = monde.compteur(nom)
        etat = os.lstat(chemin)
        assert stat.S_ISREG(etat.st_mode)
        assert stat.S_IMODE(etat.st_mode) == 0o400
        assert etat.st_nlink == 1 and etat.st_uid == os.geteuid()
        assert chemin.read_bytes() == ligne(rang, inode, mtime)
        assert os.listdir(monde.essais) == [nom[:64]]
    with pytest.raises(FrozenInstanceError):
        essai.rang = 1
    avant = tout(monde)
    assert commencer(monde, nom) == Epuise(nom, inode)
    assert commencer(monde, nom) == Epuise(nom, inode)
    assert tout(monde) == avant


def test_b1_un_essai_ne_touche_ni_le_document_ni_la_quarantaine(monde):
    nom = monde.deposer()
    avant_boite = photo(monde.boite)
    commencer(monde, nom)
    assert photo(monde.boite) == avant_boite
    assert sorted(os.listdir(monde.quarantaine)) == ["essais"]


def test_b1_deux_documents_ont_deux_compteurs_independants(monde):
    a, b = monde.deposer(), monde.deposer()
    epuiser(monde, a)
    assert commencer(monde, b).rang == 1
    assert isinstance(commencer(monde, a), Epuise)


# --- Banc 2 : redepot (nouvel inode) -> rang 1 -------------------------------------


def test_b2_redepot_d_un_compteur_a_deux_repart_au_rang_un(monde):
    nom = monde.deposer()
    commencer(monde, nom)
    commencer(monde, nom)
    inode = monde.redeposer(nom)
    mtime = identite(monde, nom)[1]
    essai = commencer(monde, nom)
    assert essai == Essai(nom, inode, mtime, 1)
    assert monde.compteur(nom).read_bytes() == ligne(1, inode, mtime)


def test_b2_redepot_d_un_document_epuise_repart_au_rang_un(monde):
    nom = monde.deposer()
    epuiser(monde, nom)
    inode = monde.redeposer(nom)
    assert commencer(monde, nom) == Essai(nom, inode, identite(monde, nom)[1], 1)


def test_b2_p3_document_encore_en_boite_reste_epuise(monde):
    """P3 : sans nouvelle identite, rien ne remet le compteur a zero. Un changement
    de mode (ctime) ou un second lien ne changent pas `st_mtime_ns` (K1)."""
    nom = monde.deposer()
    epuiser(monde, nom)
    os.chmod(monde.boite / nom, 0o400)
    assert isinstance(commencer(monde, nom), Epuise)
    os.link(monde.boite / nom, monde.racine / "second")
    os.unlink(monde.racine / "second")
    assert isinstance(commencer(monde, nom), Epuise)


# --- Banc 3 : tableau de solder -------------------------------------------------------


@pytest.mark.parametrize("rang", [1, 2, 3])
@pytest.mark.parametrize("issue", [None, *Issue], ids=lambda i: str(i))
def test_b3_tableau_de_solder(monde, issue, rang):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    contenu = (monde.boite / nom).read_bytes()
    for _ in range(rang):
        essai = commencer(monde, nom)
    resultat = solder(monde, essai, issue, VERIFICATION, DETAIL)
    compteur = monde.compteur(nom)
    if issue is None or issue is Issue.DEJA_FAIT:
        assert resultat is False
        assert not os.path.lexists(compteur)
        assert os.lstat(monde.boite / nom).st_ino == inode
    elif issue in (Issue.SYSTEMIQUE, Issue.ALTERATION):
        assert resultat is False
        if rang == 1:
            assert not os.path.lexists(compteur)
        else:
            assert compteur.read_bytes() == ligne(rang - 1, inode, mtime)
        assert os.lstat(monde.boite / nom).st_ino == inode
    elif rang < ESSAIS_MAX:
        assert resultat is False
        assert compteur.read_bytes() == ligne(rang, inode, mtime)
        assert os.lstat(monde.boite / nom).st_ino == inode
    else:
        assert resultat is True
        verifier_quarantaine_finale(monde, nom, inode, contenu)
        assert not os.path.lexists(compteur)
        return
    assert sorted(os.listdir(monde.quarantaine)) == ["essais"]


class FausseIssue(enum.StrEnum):
    DOCUMENT = "document"


@pytest.mark.parametrize(
    "issue",
    ["document", Issue.DOCUMENT.value, 1, True, FausseIssue.DOCUMENT, None.__class__],
    ids=repr,
)
@pytest.mark.parametrize("rang", [1, 3])
def test_b3_issue_hors_issue_type_error_sans_rien_ecrire(monde, issue, rang):
    nom = monde.deposer()
    for _ in range(rang):
        essai = commencer(monde, nom)
    avant = tout(monde)
    with pytest.raises(TypeError):
        solder(monde, essai, issue, VERIFICATION)
    assert tout(monde) == avant


# --- Banc 4 : annulation, ETAT --------------------------------------------------------


def test_b4_annuler_au_rang_un_retire_le_compteur(monde):
    nom = monde.deposer()
    essai = commencer(monde, nom)
    assert annuler(monde, essai) is None
    assert not os.path.lexists(monde.compteur(nom))
    assert commencer(monde, nom).rang == 1


def test_b4_annuler_au_rang_deux_redescend_a_un(monde):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    commencer(monde, nom)
    essai = commencer(monde, nom)
    annuler(monde, essai)
    assert monde.compteur(nom).read_bytes() == ligne(1, inode, mtime)
    assert stat.S_IMODE(os.lstat(monde.compteur(nom)).st_mode) == 0o400


def _ecart_rang(m, nom, essai):
    m.poser_compteur(nom, ligne(essai.rang + 1, essai.inode, essai.mtime_ns))


def _ecart_absent(m, nom, essai):
    os.unlink(m.compteur(nom))


def _ecart_inode(m, nom, essai):
    m.poser_compteur(nom, ligne(essai.rang, essai.inode + 7, essai.mtime_ns))


def _ecart_mtime(m, nom, essai):
    """K1 : meme rang, meme inode, autre date : ce n'est plus l'essai."""
    m.poser_compteur(nom, ligne(essai.rang, essai.inode, essai.mtime_ns + 1))


def _ecart_rang_inferieur(m, nom, essai):
    m.poser_compteur(nom, ligne(essai.rang - 1, essai.inode, essai.mtime_ns))


ECARTS = [_ecart_rang, _ecart_absent, _ecart_inode, _ecart_mtime, _ecart_rang_inferieur]


@pytest.mark.parametrize("ecart", ECARTS, ids=lambda f: f.__name__)
def test_b4_annuler_sur_un_compteur_qui_ne_porte_plus_l_essai_etat(monde, ecart):
    nom = monde.deposer()
    commencer(monde, nom)
    essai = commencer(monde, nom)
    ecart(monde, nom, essai)
    avant = tout(monde)
    refus(CodeQuarantaine.ETAT, annuler, monde, essai)
    assert tout(monde) == avant


def test_b4_double_annulation_refusee(monde):
    nom = monde.deposer()
    commencer(monde, nom)
    essai = commencer(monde, nom)
    annuler(monde, essai)
    avant = tout(monde)
    refus(CodeQuarantaine.ETAT, annuler, monde, essai)
    assert tout(monde) == avant


# Au rang 3, `_ecart_rang` poserait "4 <inode>", forme corrompue (COMPTEUR, banc 5).
ECARTS_PAR_RANG = [(2, e) for e in ECARTS] + [
    (3, e) for e in ECARTS if e is not _ecart_rang
]


@pytest.mark.parametrize(
    ("rang", "ecart"), ECARTS_PAR_RANG, ids=lambda v: getattr(v, "__name__", str(v))
)
@pytest.mark.parametrize("issue", [None, *Issue], ids=lambda i: str(i))
def test_b4_solder_sur_un_compteur_qui_ne_porte_plus_l_essai_etat(
    monde, rang, ecart, issue
):
    """Ecart accepte : le CAS (rang, inode) vaut sur toutes les voies."""
    nom = monde.deposer()
    for _ in range(rang):
        essai = commencer(monde, nom)
    ecart(monde, nom, essai)
    avant = tout(monde)
    refus(CodeQuarantaine.ETAT, solder, monde, essai, issue, VERIFICATION)
    assert tout(monde) == avant


def test_b4_essai_forge_hors_bornes_refuse_avant_tout_acces(monde):
    nom = monde.deposer()
    commencer(monde, nom)
    avant = tout(monde)
    for essai in (
        Essai(nom, 1, 0, 0),
        Essai(nom, 1, 0, 4),
        Essai(nom, 0, 0, 1),
        Essai(nom, 1, 0, True),
        Essai(nom, 1, -1, 1),
        Essai(nom, 1, True, 1),
        Essai(nom, 1, 1.0, 1),
        Essai(nom, 1, None, 1),
    ):
        with pytest.raises(TypeError):
            annuler(monde, essai)
        with pytest.raises(TypeError):
            solder(monde, essai, Issue.DOCUMENT)
    assert tout(monde) == avant


# --- Banc 5 : compteur corrompu -> COMPTEUR, rien ecrit ---------------------------------


def _formes_corrompues(inode: int, mtime: int):
    """Formes refusees. Celles du troisieme champ (K1) portent la vraie identite du
    document : un lecteur laxiste (`int()`) y lirait un compteur valide et repris."""
    i = str(inode).encode()
    t = str(mtime).encode()
    it = i + b" " + t
    ligne_ = b"1 " + it + b"\n"
    return {
        "vide": b"",
        "zero": b"0 " + it + b"\n",
        "quatre": b"4 " + it + b"\n",
        "neuf": b"9 " + it + b"\n",
        "dix": b"10 " + it + b"\n",
        "negatif": b"-1 " + it + b"\n",
        "plus": b"+1 " + it + b"\n",
        "sans_fin_de_ligne": b"1 " + it,
        "crlf": b"1 " + it + b"\r\n",
        "deux_lignes": ligne_ + ligne_,
        "octet_en_trop": ligne_ + b"x",
        "espace_en_tete": b" " + ligne_,
        "double_espace": b"1  " + it + b"\n",
        "tabulation": b"1\t" + it + b"\n",
        "zero_en_tete_essais": b"01 " + it + b"\n",
        "zero_en_tete_inode": b"1 0" + it + b"\n",
        "inode_zero": b"1 0 " + t + b"\n",
        "inode_absent": b"1  " + t + b"\n",
        "essais_seuls": b"1\n",
        "non_ascii_chiffre_arabe": "\u0661 ".encode() + it + b"\n",
        "non_ascii_pleine_chasse": "\uff11 ".encode() + it + b"\n",
        "non_ascii_latin1": b"1 " + it + b"\xe9\n",
        "nul_en_fin": ligne_ + b"\x00",
        "nul_au_milieu": b"1\x00" + it + b"\n",
        "inode_21_chiffres": b"1 " + b"1" * 21 + b" " + t + b"\n",
        # K1 : le troisieme champ.
        "forme_sans_date": b"1 " + i + b"\n",
        "date_vide": b"1 " + i + b" \n",
        "date_negative": b"1 " + i + b" -" + t + b"\n",
        "date_plus": b"1 " + i + b" +" + t + b"\n",
        "date_zero_en_tete": b"1 " + i + b" 0" + t + b"\n",
        "date_double_zero": b"1 " + i + b" 00\n",
        "date_21_chiffres": b"1 " + i + b" " + b"1" * 21 + b"\n",
        "date_decimale": b"1 " + i + b" " + t + b".0\n",
        "date_soulignee": b"1 " + i + b" " + t[:1] + b"_" + t[1:] + b"\n",
        "date_hexa": b"1 " + i + b" 0x1f\n",
        "date_non_ascii": b"1 " + i + " \u0661".encode() + b"\n",
        "date_espace_final": b"1 " + it + b" \n",
        "date_espace_double": b"1 " + i + b"  " + t + b"\n",
        "date_tabulation": b"1 " + i + b"\t" + t + b"\n",
        "quatre_champs": b"1 " + it + b" 0\n",
        "nul_dans_la_date": b"1 " + i + b" " + t + b"\x00\n",
        # Lecture bornee a 44 octets (taille exacte du plus grand compteur).
        "quarante_cinq_octets": (ligne_ + b" " * 45)[:45],
        "ligne_puis_remplissage": ligne_ + b"#" * (45 - len(ligne_)),
        "maximum_plus_un": b"3 " + b"9" * 20 + b" " + b"9" * 20 + b"\n#",
        "grand": ligne_ * 100,
    }


FORMES = list(_formes_corrompues(1, 1))
QUARANTE_CINQ = {"quarante_cinq_octets", "ligne_puis_remplissage", "maximum_plus_un"}


@pytest.mark.parametrize("forme", FORMES)
def test_b5_contenu_corrompu_refuse_par_commencer(monde, forme):
    nom = monde.deposer()
    octets = _formes_corrompues(*identite(monde, nom))[forme]
    if forme in QUARANTE_CINQ:
        assert len(octets) == 45
    monde.poser_compteur(nom, octets)
    avant = tout(monde)
    refus(CodeQuarantaine.COMPTEUR, commencer, monde, nom)
    assert tout(monde) == avant


@pytest.mark.parametrize(
    "forme",
    [
        "vide",
        "zero",
        "quatre",
        "octet_en_trop",
        "forme_sans_date",
        "date_zero_en_tete",
        "date_plus",
        "date_espace_final",
    ],
)
def test_b5_contenu_corrompu_refuse_par_annuler_et_solder(monde, forme):
    nom = monde.deposer()
    essai = commencer(monde, nom)
    octets = _formes_corrompues(essai.inode, essai.mtime_ns)[forme]
    monde.poser_compteur(nom, octets)
    avant = tout(monde)
    refus(CodeQuarantaine.COMPTEUR, annuler, monde, essai)
    refus(CodeQuarantaine.COMPTEUR, solder, monde, essai, None)
    refus(CodeQuarantaine.COMPTEUR, solder, monde, essai, Issue.SYSTEMIQUE)
    assert tout(monde) == avant


def test_b5_inode_a_vingt_chiffres_est_une_forme_admise(monde):
    """Frontiere haute du motif : 20 chiffres se lisent (autre inode : zero)."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, b"3 " + b"9" * 20 + b" " + str(mtime).encode() + b"\n")
    assert commencer(monde, nom) == Essai(nom, inode, mtime, 1)
    assert monde.compteur(nom).read_bytes() == ligne(1, inode, mtime)


def test_k1_compteur_de_quarante_quatre_octets_est_une_forme_admise(monde):
    """Frontiere de la lecture bornee : le plus grand compteur (44 octets) se lit ;
    son identite n'est pas celle du document, il vaut zero et est reecrit."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    octets = b"3 " + b"9" * 20 + b" " + b"9" * 20 + b"\n"
    assert len(octets) == 44
    monde.poser_compteur(nom, octets)
    assert commencer(monde, nom) == Essai(nom, inode, mtime, 1)
    assert monde.compteur(nom).read_bytes() == ligne(1, inode, mtime)


def _comme_lien(m, nom, inode):
    ailleurs = m.racine / "compteur_ailleurs"
    _creer(ailleurs, ligne(1, *identite(m, nom)))
    os.symlink(ailleurs, m.compteur(nom))
    return [ailleurs]


def _comme_lien_casse(m, nom, inode):
    os.symlink(m.racine / "inexistant", m.compteur(nom))
    return []


def _comme_repertoire(m, nom, inode):
    m.compteur(nom).mkdir(0o700)
    return []


def _comme_fifo(m, nom, inode):
    os.mkfifo(m.compteur(nom), 0o400)
    return []


def _nlink_deux(m, nom, inode):
    m.poser_compteur(nom, ligne(1, *identite(m, nom)))
    os.link(m.compteur(nom), m.racine / "second_lien")
    return [m.racine / "second_lien"]


def _mode(mode):
    def poser(m, nom, inode):
        m.poser_compteur(nom, ligne(1, *identite(m, nom)), mode)
        return []

    poser.__name__ = f"_mode_{mode:04o}"
    return poser


ETATS_CORROMPUS = [
    _comme_lien,
    _comme_lien_casse,
    _comme_repertoire,
    _comme_fifo,
    _nlink_deux,
    _mode(0o600),
    _mode(0o444),
    _mode(0o404),
    _mode(0o000),
    _mode(0o4400),
]


@pytest.mark.parametrize("etat", ETATS_CORROMPUS, ids=lambda f: f.__name__)
def test_b5_compteur_d_un_autre_etat_refuse(monde, etat):
    nom = monde.deposer()
    inode = os.lstat(monde.boite / nom).st_ino
    etat(monde, nom, inode)
    avant = tout(monde)
    refus(CodeQuarantaine.COMPTEUR, commencer, monde, nom)
    assert tout(monde) == avant


def test_b5_lecture_courte_lue_entiere(monde, monkeypatch):
    """Un `read` qui rend un octet a la fois ne fait pas lire un autre compteur."""
    nom = monde.deposer()
    commencer(monde, nom)
    reel = os.read

    def un_octet(fd, n):
        if sys._getframe(1).f_globals.get("__name__", "").startswith("sophia."):
            return reel(fd, min(n, 1))
        return reel(fd, n)

    monkeypatch.setattr(os, "read", un_octet)
    assert commencer(monde, nom).rang == 2
    octets = _formes_corrompues(*identite(monde, nom))["ligne_puis_remplissage"]
    monde.poser_compteur(nom, octets)
    refus(CodeQuarantaine.COMPTEUR, commencer, monde, nom)


def test_b5_lecture_en_echec_refusee_jamais_lue_zero(monde, monkeypatch):
    """K4 : un `read` en EIO est une panne (ECRITURE), pas une forme ; ni zero ni
    epuise."""
    nom = monde.deposer()
    epuiser(monde, nom)
    avant = tout(monde)
    with pytest.MonkeyPatch.context() as mp:
        Injecteur(mp, panne=("read", 0, OSError(errno.EIO, "injecte")))
        refus(CodeQuarantaine.ECRITURE, commencer, monde, nom)
    assert tout(monde) == avant
    assert isinstance(commencer(monde, nom), Epuise)


# --- Reste `.<sha>.nouveau` ------------------------------------------------------------


@pytest.mark.parametrize("mode", [0o400, 0o600, 0o000])
def test_reste_nouveau_fichier_retire_au_coup_suivant(monde, mode):
    nom = monde.deposer()
    inode = os.lstat(monde.boite / nom).st_ino
    _creer(monde.essais / f".{nom[:64]}.nouveau", b"9 9 partiel", mode)
    assert commencer(monde, nom) == Essai(nom, inode, identite(monde, nom)[1], 1)
    assert os.listdir(monde.essais) == [nom[:64]]


def test_reste_nouveau_lien_retire_sans_toucher_sa_cible(monde):
    nom = monde.deposer()
    cible = monde.racine / "cible"
    _creer(cible, b"intact", 0o600)
    os.symlink(cible, monde.essais / f".{nom[:64]}.nouveau")
    assert commencer(monde, nom).rang == 1
    assert cible.read_bytes() == b"intact"
    assert os.listdir(monde.essais) == [nom[:64]]


def test_reste_nouveau_repertoire_refuse_sans_toucher_le_compteur(monde):
    nom = monde.deposer()
    commencer(monde, nom)
    (monde.essais / f".{nom[:64]}.nouveau").mkdir(0o700)
    avant = tout(monde)
    with pytest.raises(QuarantaineRefusee):
        commencer(monde, nom)
    assert tout(monde) == avant


# --- Banc 6 : etat apres quarantaine ---------------------------------------------------


def test_b6_apres_quarantaine_meme_inode_rien_d_autre(monde):
    nom = monde.deposer()
    autre = monde.deposer()
    commencer(monde, autre)
    empreinte = nom[:64]
    etat_initial = os.lstat(monde.boite / nom)
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    avant_lecteur = photo(monde.lecteur)
    avant_autre = photo(monde.compteur(autre))
    assert solder(monde, essai, Issue.DOCUMENT, VERIFICATION, DETAIL) is True
    assert not os.path.lexists(monde.boite / nom)
    attendu_lecteur = {
        k: v for k, v in avant_lecteur.items() if k != str(monde.boite / nom)
    }
    assert photo(monde.lecteur) == attendu_lecteur
    assert sorted(os.listdir(monde.quarantaine)) == sorted(
        ["essais", f"{empreinte}.1.pdf", f"{empreinte}.1.fiche"]
    )
    doc = os.lstat(monde.quarantaine / f"{empreinte}.1.pdf")
    assert doc.st_ino == etat_initial.st_ino and doc.st_dev == etat_initial.st_dev
    assert doc.st_nlink == 1 and stat.S_IMODE(doc.st_mode) == 0o400
    assert (monde.quarantaine / f"{empreinte}.1.pdf").read_bytes() == contenu
    fiche = os.lstat(monde.quarantaine / f"{empreinte}.1.fiche")
    assert stat.S_ISREG(fiche.st_mode) and stat.S_IMODE(fiche.st_mode) == 0o400
    assert fiche.st_nlink == 1 and fiche.st_uid == os.geteuid()
    assert os.listdir(monde.essais) == [autre[:64]]
    assert photo(monde.compteur(autre)) == avant_autre


# --- Banc 7 : fiche --------------------------------------------------------------------


def test_b7_fiche_cles_types_date_exacts_sans_contenu(monde):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    assert solder(monde, essai, Issue.ECHEANCE, VERIFICATION, DETAIL)
    chemin = monde.quarantaine / f"{nom[:64]}.1.fiche"
    brut = chemin.read_bytes()
    assert CANARI not in brut
    fiche = lire_fiche(chemin)
    assert list(json.loads(brut, object_pairs_hook=lambda p: [k for k, _ in p])) == (
        sorted(CLES_FICHE)
    )
    assert fiche == {
        "version": 1,
        "document": nom,
        "issue": "echeance",
        "verification": VERIFICATION.value,
        "detail": DETAIL.value,
        "essais": 3,
        "date": DATE_ATTENDUE,
    }
    assert type(fiche["version"]) is int and type(fiche["essais"]) is int


def test_b7_fiche_sans_verification_ni_detail(monde):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    assert solder(monde, essai, Issue.DOCUMENT, None, None)
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")
    assert fiche["issue"] == "document"
    assert fiche["verification"] is None and fiche["detail"] is None


def test_b7_p5_voie_epuise_fiche_null_null(monde):
    nom = monde.deposer()
    epuiser(monde, nom)
    assert isinstance(commencer(monde, nom), Epuise)
    quarantainer(monde, nom)
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")
    assert fiche["issue"] is None and fiche["verification"] is None
    assert fiche["essais"] == 3 and fiche["date"] == DATE_ATTENDUE
    assert "session_id" not in fiche


class HorsGrammaire(enum.Enum):
    MAJUSCULE = "Empreinte"
    TIRET = "a-b"
    VIDE = ""
    CHIFFRE_EN_TETE = "1abc"
    SOULIGNE_EN_TETE = "_abc"
    ACCENT = "résumé"
    TROP_LONG = "a" * 41
    ESPACE = "a b"
    FIN_DE_LIGNE = "abc\n"
    ENTIER = 1
    OCTETS = b"abc"


class Limite(enum.Enum):
    QUARANTE = "a" + "_" * 39
    UNE = "z"


class EntierEnum(enum.IntEnum):
    UN = 1


CODES_INVALIDES = [
    "empreinte",
    VERIFICATION.value,
    1,
    True,
    *HorsGrammaire,
    EntierEnum.UN,
    Issue,
]


@pytest.mark.parametrize("champ", ["verification", "detail"])
@pytest.mark.parametrize("code", CODES_INVALIDES, ids=repr)
def test_b7_code_hors_grammaire_type_error_sans_rien_ecrire(monde, code, champ):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    avant = tout(monde)
    codes = {"verification": None, "detail": None, champ: code}
    with pytest.raises(TypeError):
        solder(monde, essai, Issue.DOCUMENT, codes["verification"], codes["detail"])
    with pytest.raises(TypeError):
        quarantainer(monde, nom, issue=Issue.DOCUMENT, **codes)
    assert tout(monde) == avant


@pytest.mark.parametrize("code", list(Limite), ids=repr)
def test_b7_code_aux_frontieres_de_la_grammaire_admis(monde, code):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    assert solder(monde, essai, Issue.DOCUMENT, code, code)
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")
    assert fiche["verification"] == code.value == fiche["detail"]


def test_b7_tous_les_membres_des_codes_fermes_admis(monde):
    membres = [*CodeLecture, *CodeEnveloppe, *CodeRejet, *CodePublication]
    for membre in membres:
        nom = monde.deposer()
        quarantainer(
            monde, nom, issue=Issue.DOCUMENT, verification=membre, detail=membre
        )
        fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")
        assert fiche["verification"] == membre.value == fiche["detail"]


def test_b7_regression_t1_refus_encodage_ecrit_sa_fiche(monde):
    # Constat T1 : la quarantaine d'un refus CodeLecture.ENCODAGE levait TypeError.
    nom = monde.deposer()
    quarantainer(
        monde,
        nom,
        issue=Issue.DOCUMENT,
        verification=CodeLecture.ENCODAGE,
        detail=CodeLecture.ENCODAGE,
    )
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")
    assert fiche["verification"] == "encodage" == fiche["detail"]


@pytest.mark.parametrize("essais", [0, 4, -1, True, 3.0, "3", None])
def test_b7_essais_hors_bornes_refuse_sans_rien_ecrire(monde, essais):
    nom = monde.deposer()
    avant = tout(monde)
    with pytest.raises((TypeError, ValueError)):
        quarantainer(monde, nom, essais=essais)
    assert tout(monde) == avant


@pytest.mark.parametrize("issue", ["document", 1, FausseIssue.DOCUMENT], ids=repr)
def test_b7_quarantaine_issue_hors_issue_type_error(monde, issue):
    nom = monde.deposer()
    avant = tout(monde)
    with pytest.raises(TypeError):
        quarantainer(monde, nom, issue=issue)
    assert tout(monde) == avant


# --- Banc 8 : deuxieme quarantaine, saturation -------------------------------------------


def test_b8_deuxieme_quarantaine_meme_empreinte_rang_deux_sans_toucher_au_premier(
    monde,
):
    nom = monde.deposer()
    empreinte = nom[:64]
    assert solder(monde, epuiser(monde, nom), Issue.DOCUMENT, VERIFICATION)
    premier = photo(
        monde.quarantaine / f"{empreinte}.1.pdf",
        monde.quarantaine / f"{empreinte}.1.fiche",
    )
    contenu = (monde.quarantaine / f"{empreinte}.1.pdf").read_bytes()
    _creer(monde.boite / nom, contenu)
    inode = os.lstat(monde.boite / nom).st_ino
    assert solder(monde, epuiser(monde, nom), Issue.ECHEANCE, None)
    assert os.lstat(monde.quarantaine / f"{empreinte}.2.pdf").st_ino == inode
    assert lire_fiche(monde.quarantaine / f"{empreinte}.2.fiche")["issue"] == "echeance"
    assert (
        photo(
            monde.quarantaine / f"{empreinte}.1.pdf",
            monde.quarantaine / f"{empreinte}.1.fiche",
        )
        == premier
    )


def _occuper(m, empreinte, rangs, *, docs=True, fiches=True):
    for rang in rangs:
        if docs:
            _creer(m.quarantaine / f"{empreinte}.{rang}.pdf", b"occupe %d" % rang)
        if fiches:
            _creer(m.quarantaine / f"{empreinte}.{rang}.fiche", b"{}\n")


@pytest.mark.parametrize(
    "occupation",
    [
        {"docs": True, "fiches": True},
        {"docs": True, "fiches": False},
        {"docs": False, "fiches": True},
    ],
    ids=["docs_et_fiches", "docs_seuls", "fiches_seules"],
)
def test_b8_saturee_a_quarantaines_max_rien_ne_bouge(monde, occupation):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    _occuper(monde, nom[:64], range(1, QUARANTAINES_MAX + 1), **occupation)
    avant = tout(monde)
    refus(CodeQuarantaine.SATUREE, solder, monde, essai, Issue.DOCUMENT)
    assert tout(monde) == avant
    assert monde.compteur(nom).read_bytes() == ligne(3, essai.inode, essai.mtime_ns)
    assert os.lstat(monde.boite / nom).st_nlink == 1


def test_b8_dernier_rang_libre_pris(monde):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    _occuper(monde, nom[:64], range(1, QUARANTAINES_MAX))
    assert solder(monde, essai, Issue.DOCUMENT)
    neuvieme = monde.quarantaine / f"{nom[:64]}.{QUARANTAINES_MAX}.pdf"
    assert os.lstat(neuvieme).st_ino == essai.inode
    for rang in range(1, QUARANTAINES_MAX):
        assert (monde.quarantaine / f"{nom[:64]}.{rang}.pdf").read_bytes() == (
            b"occupe %d" % rang
        )


def test_b8_fiche_orpheline_d_un_autre_jamais_reprise(monde):
    """Une fiche sans document a un rang n'est ni ecrasee ni attribuee au document."""
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    etrangere = monde.quarantaine / f"{nom[:64]}.1.fiche"
    _creer(etrangere, b'{"etrangere":1}\n')
    assert solder(monde, essai, Issue.DOCUMENT, VERIFICATION)
    assert etrangere.read_bytes() == b'{"etrangere":1}\n'
    rang = verifier_quarantaine_finale_sauf(monde, nom, essai.inode, {etrangere.name})
    assert rang != "1"
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.{rang}.fiche")
    assert fiche["issue"] == "document"


def verifier_quarantaine_finale_sauf(m, nom, inode, en_plus):
    empreinte, extension = nom.split(".")
    docs = [
        e
        for e in os.listdir(m.quarantaine)
        if e.startswith(empreinte + ".") and e.endswith("." + extension)
    ]
    assert len(docs) == 1
    assert os.lstat(m.quarantaine / docs[0]).st_ino == inode
    rang = docs[0].split(".")[1]
    assert sorted(os.listdir(m.quarantaine)) == sorted(
        ["essais", docs[0], f"{empreinte}.{rang}.fiche", *en_plus]
    )
    return rang


# --- Banc 9 : reprises ---------------------------------------------------------------


def _interrompu_apres_lien(m, nom, rang=1):
    essai = epuiser(m, nom)
    os.link(m.boite / nom, m.quarantaine / f"{nom[:64]}.{rang}.pdf")
    return essai


def test_b9_lien_sans_fiche_le_lecteur_le_refuse_et_la_reprise_termine(monde):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = _interrompu_apres_lien(monde, nom)
    fd = os.open(monde.boite, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert document_conforme(fd, nom) is False
    finally:
        os.close(fd)
    assert commencer(monde, nom) == Epuise(nom, essai.inode)
    quarantainer(monde, nom)
    assert verifier_quarantaine_finale(monde, nom, essai.inode, contenu) == "1"
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")
    assert fiche["issue"] is None and fiche["verification"] is None
    assert not os.path.lexists(monde.compteur(nom))


def test_b9_fiche_sans_retrait_de_boite_fiche_gardee(monde):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = _interrompu_apres_lien(monde, nom)
    fiche = monde.quarantaine / f"{nom[:64]}.1.fiche"
    origine = (
        b'{"date":"x","detail":null,"document":"%s","essais":3,'
        b'"issue":"document","verification":null,"version":1}\n' % nom.encode()
    )
    _creer(fiche, origine)
    inode_fiche = os.lstat(fiche).st_ino
    reprendre(monde, nom)
    verifier_quarantaine_finale(monde, nom, essai.inode, contenu)
    assert fiche.read_bytes() == origine
    assert os.lstat(fiche).st_ino == inode_fiche
    assert not os.path.lexists(monde.compteur(nom))


def test_b9_jumeau_a_un_rang_superieur_repris_a_ce_rang(monde):
    nom = monde.deposer()
    _occuper(monde, nom[:64], [1])
    essai = _interrompu_apres_lien(monde, nom, rang=2)
    reprendre(monde, nom)
    assert os.lstat(monde.quarantaine / f"{nom[:64]}.2.pdf").st_ino == essai.inode
    assert os.lstat(monde.quarantaine / f"{nom[:64]}.2.pdf").st_nlink == 1
    assert (monde.quarantaine / f"{nom[:64]}.2.fiche").exists()
    assert not os.path.lexists(monde.quarantaine / f"{nom[:64]}.3.pdf")
    assert not os.path.lexists(monde.boite / nom)


def test_b9_apres_retrait_compteur_orphelin_neutralise_au_redepot(monde):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = _interrompu_apres_lien(monde, nom)
    _creer(monde.quarantaine / f"{nom[:64]}.1.fiche", b"{}\n")
    os.unlink(monde.boite / nom)
    refus(CodeQuarantaine.DOCUMENT_ABSENT, commencer, monde, nom)
    _creer(monde.boite / nom, contenu)
    inode, mtime = identite(monde, nom)
    assert inode != essai.inode
    assert commencer(monde, nom) == Essai(nom, inode, mtime, 1)


def test_b9_second_lien_sans_jumeau_en_quarantaine_altere(monde):
    """Un nlink 2 dont l'autre nom est hors quarantaine n'est pas une reprise."""
    nom = monde.deposer()
    epuiser(monde, nom)
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, quarantainer, monde, nom)
    assert tout(monde) == avant


def test_b9_jumeau_d_un_autre_inode_n_est_pas_une_reprise(monde):
    nom = monde.deposer()
    epuiser(monde, nom)
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    _creer(monde.quarantaine / f"{nom[:64]}.1.pdf", (monde.boite / nom).read_bytes())
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, quarantainer, monde, nom)
    assert tout(monde) == avant


# --- Banc 10 : pannes injectees a chaque appel du geste, puis reprise -------------------


def _preparer_geste(racine):
    m = fabriquer(racine)
    nom = m.deposer()
    contenu = (m.boite / nom).read_bytes()
    essai = epuiser(m, nom)
    return m, nom, contenu, essai


def _appels_du_geste(tmp_path):
    m, _, _, essai = _preparer_geste(tmp_path / "sec")
    try:
        with pytest.MonkeyPatch.context() as mp:
            injecteur = Injecteur(mp)
            assert solder(m, essai, Issue.DOCUMENT, VERIFICATION, DETAIL)
        return list(injecteur.appels)
    finally:
        liberer(m)


def test_b10_panne_a_chaque_appel_du_geste_puis_reprise(tmp_path):
    appels = _appels_du_geste(tmp_path)
    assert ("link", 0) in appels and ("unlink", 0) in appels
    fautes = []
    numero = 0
    for fonction, rang in appels:
        for panne in pannes_pour(fonction):
            numero += 1
            etiquette = f"{fonction}#{rang} {panne!r}"
            m, nom, contenu, essai = _preparer_geste(tmp_path / f"p{numero}")
            try:
                avant = tout(m)
                gc.collect()  # voir le commentaire de tete
                ouverts = descripteurs_ouverts()
                try:
                    with pytest.MonkeyPatch.context() as mp:
                        Injecteur(mp, panne=(fonction, rang, panne))
                        solder(m, essai, Issue.DOCUMENT, VERIFICATION, DETAIL)
                    fautes.append(f"{etiquette} : panne avalee")
                    continue
                except KeyboardInterrupt:
                    if not isinstance(panne, KeyboardInterrupt):
                        fautes.append(f"{etiquette} : KeyboardInterrupt inattendu")
                except QuarantaineRefusee as refuse:
                    if isinstance(panne, KeyboardInterrupt):
                        fautes.append(f"{etiquette} : interruption convertie")
                    exdev = isinstance(panne, OSError) and panne.errno == errno.EXDEV
                    if (fonction, rang) == ("link", 0) and exdev:
                        if refuse.code is not CodeQuarantaine.AUTRE_SYSTEME:
                            fautes.append(f"{etiquette} : {refuse.code}")
                        if tout(m) != avant:
                            fautes.append(f"{etiquette} : EXDEV a bouge quelque chose")
                except Exception as autre:  # noqa: BLE001 - le banc rapporte tout
                    fautes.append(f"{etiquette} : {type(autre).__name__} brut")
                if descripteurs_ouverts() != ouverts:
                    fautes.append(f"{etiquette} : descripteur fuit")
                try:
                    verifier_invariant(m, nom, essai.inode, contenu)
                    verifier_compteur_sain(
                        m, nom, {None, ligne(3, essai.inode, essai.mtime_ns)}
                    )
                    reprendre(m, nom)
                    verifier_quarantaine_finale(m, nom, essai.inode, contenu)
                    verifier_compteur_sain(
                        m, nom, {None, ligne(3, essai.inode, essai.mtime_ns)}
                    )
                except (AssertionError, QuarantaineRefusee) as echec:
                    fautes.append(f"{etiquette} : {type(echec).__name__} {echec}")
            finally:
                liberer(m)
    assert fautes == []


def test_b10_ordre_du_geste_lien_durable_avant_retrait_de_boite(monde, monkeypatch):
    """Condition (b) : une coupure de courant ne s'injecte pas, l'ordre se constate.
    Lien du document, puis fiche, puis `fsync` de q, puis retrait du nom de boite,
    `fsync` de la boite, et seulement alors le compteur et `fsync` d'essais/."""
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    lieux = {
        "q": os.lstat(monde.quarantaine),
        "boite": os.lstat(monde.boite),
        "essais": os.lstat(monde.essais),
    }
    journal = []

    def lieu(fd):
        etat = os.fstat(fd)
        return next((n for n, e in lieux.items() if os.path.samestat(e, etat)), "?")

    def apres(fonction, args, kwargs):
        if fonction == "fsync":
            journal.append(("fsync", lieu(args[0])))
        elif fonction == "link":
            journal.append(("link", str(args[1])))
        elif fonction == "unlink":
            journal.append(("unlink", lieu(kwargs["dir_fd"]), str(args[0])))

    Injecteur(monkeypatch, apres=apres)
    assert solder(monde, essai, Issue.DOCUMENT)
    monkeypatch.undo()
    empreinte = nom[:64]
    pas = [
        ("link", f"{empreinte}.1.pdf"),
        ("link", f"{empreinte}.1.fiche"),
        ("fsync", "q"),
        ("unlink", "boite", nom),
        ("fsync", "boite"),
        ("unlink", "essais", empreinte),
        ("fsync", "essais"),
    ]
    positions = [journal.index(p) for p in pas]
    assert positions == sorted(positions), journal


def test_b10_ordre_de_l_ecriture_du_compteur(monde, monkeypatch):
    """Compteur durable avant le retour (B7) : contenu `fsync`, renomme, puis
    `fsync` d'essais/ ; jamais d'ecriture sur place du compteur."""
    nom = monde.deposer()
    commencer(monde, nom)
    essais = os.lstat(monde.essais)
    journal = []

    def apres(fonction, args, kwargs):
        if fonction == "fsync":
            etat = os.fstat(args[0])
            journal.append(("fsync", os.path.samestat(etat, essais)))
        elif fonction == "rename":
            journal.append(("rename", str(args[0]), str(args[1])))
        elif fonction == "open" and os.O_WRONLY & args[1]:
            journal.append(("ecriture", str(args[0])))

    Injecteur(monkeypatch, apres=apres)
    assert commencer(monde, nom).rang == 2
    monkeypatch.undo()
    empreinte = nom[:64]
    assert ("ecriture", empreinte) not in journal
    pas = [
        ("ecriture", f".{empreinte}.nouveau"),
        ("fsync", False),
        ("rename", f".{empreinte}.nouveau", empreinte),
        ("fsync", True),
    ]
    positions = [journal.index(p) for p in pas]
    assert positions == sorted(positions), journal
    assert journal[-1] == ("fsync", True)


def test_b10_ecritures_courtes_de_la_fiche_et_du_compteur(monde, monkeypatch):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    Injecteur(monkeypatch, court=True)
    essai = epuiser(monde, nom)
    assert monde.compteur(nom).read_bytes() == ligne(3, essai.inode, essai.mtime_ns)
    assert solder(monde, essai, Issue.DOCUMENT, VERIFICATION, DETAIL)
    verifier_quarantaine_finale(monde, nom, essai.inode, contenu)


def test_b10_ecriture_courte_puis_panne_aucune_fiche_partielle(monde, monkeypatch):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    Injecteur(monkeypatch, court=True, panne=("write", 5, OSError(errno.ENOSPC, "x")))
    refus(CodeQuarantaine.ECRITURE, solder, monde, essai, Issue.DOCUMENT, VERIFICATION)
    monkeypatch.undo()
    verifier_invariant(monde, nom, essai.inode, contenu)
    assert not [e for e in os.listdir(monde.quarantaine) if e.endswith(".fiche")]


def test_b10_exdev_autre_systeme_sans_copie(monde, monkeypatch):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    avant = tout(monde)
    Injecteur(monkeypatch, panne=("link", 0, OSError(errno.EXDEV, "injecte")))
    refus(CodeQuarantaine.AUTRE_SYSTEME, solder, monde, essai, Issue.DOCUMENT)
    monkeypatch.undo()
    assert tout(monde) == avant


def _appels_de_commencer(tmp_path):
    m = fabriquer(tmp_path / "sec")
    try:
        nom = m.deposer()
        commencer(m, nom)
        with pytest.MonkeyPatch.context() as mp:
            injecteur = Injecteur(mp)
            commencer(m, nom)
        return list(injecteur.appels)
    finally:
        liberer(m)


def test_b10_panne_a_chaque_appel_de_commencer_compteur_jamais_partiel(tmp_path):
    appels = _appels_de_commencer(tmp_path)
    assert ("rename", 0) in appels
    fautes = []
    numero = 0
    for fonction, rang in appels:
        for panne in pannes_pour(fonction):
            numero += 1
            etiquette = f"{fonction}#{rang} {panne!r}"
            m = fabriquer(tmp_path / f"c{numero}")
            try:
                nom = m.deposer()
                inode, mtime = identite(m, nom)
                commencer(m, nom)
                gc.collect()  # voir le commentaire de tete
                ouverts = descripteurs_ouverts()
                try:
                    with pytest.MonkeyPatch.context() as mp:
                        Injecteur(mp, panne=(fonction, rang, panne))
                        commencer(m, nom)
                    fautes.append(f"{etiquette} : panne avalee")
                    continue
                except (KeyboardInterrupt, QuarantaineRefusee) as leve:
                    if isinstance(panne, KeyboardInterrupt) != isinstance(
                        leve, KeyboardInterrupt
                    ):
                        fautes.append(f"{etiquette} : {leve!r}")
                except Exception as autre:  # noqa: BLE001 - le banc rapporte tout
                    fautes.append(f"{etiquette} : {type(autre).__name__} brut")
                if descripteurs_ouverts() != ouverts:
                    fautes.append(f"{etiquette} : descripteur fuit")
                try:
                    un, deux = (ligne(n, inode, mtime) for n in (1, 2))
                    # K3 : une panne n'use pas d'essai, meme apres le renommage ;
                    # une interruption, si (B7).
                    interrompu = isinstance(panne, KeyboardInterrupt)
                    verifier_compteur_sain(m, nom, {un, deux} if interrompu else {un})
                    suivant = commencer(m, nom)
                    assert suivant.rang in ((2, 3) if interrompu else (2,)), suivant
                    assert os.listdir(m.essais) == [nom[:64]]
                except (AssertionError, QuarantaineRefusee) as echec:
                    fautes.append(f"{etiquette} : {type(echec).__name__} {echec}")
            finally:
                liberer(m)
    assert fautes == []


# --- Courses sous verrou ---------------------------------------------------------------


def test_course_nom_remplace_entre_examen_et_lien(monde, monkeypatch):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    original = monde.racine / "original"
    remplacant = {}

    def avant(fonction, args, kwargs):
        if fonction == "link" and not remplacant:
            os.rename(monde.boite / nom, original)
            _creer(monde.boite / nom, contenu)
            remplacant["inode"] = os.lstat(monde.boite / nom).st_ino

    Injecteur(monkeypatch, avant=avant)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, solder, monde, essai, Issue.DOCUMENT)
    monkeypatch.undo()
    assert remplacant
    etat = os.lstat(monde.boite / nom)
    assert etat.st_ino == remplacant["inode"] and etat.st_nlink == 1
    assert sorted(os.listdir(monde.quarantaine)) == ["essais"]
    assert os.lstat(original).st_ino == essai.inode
    assert monde.compteur(nom).read_bytes() == ligne(3, essai.inode, essai.mtime_ns)


def test_course_nom_remplace_entre_fsync_quarantaine_et_retrait(monde, monkeypatch):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    q = os.lstat(monde.quarantaine)
    remplacant = {}

    def apres(fonction, args, kwargs):
        if fonction != "fsync" or remplacant:
            return
        if os.path.samestat(os.fstat(args[0]), q):
            os.unlink(monde.boite / nom)
            _creer(monde.boite / nom, contenu + b"autre")
            remplacant["inode"] = os.lstat(monde.boite / nom).st_ino

    Injecteur(monkeypatch, apres=apres)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, solder, monde, essai, Issue.DOCUMENT)
    monkeypatch.undo()
    assert remplacant
    etat = os.lstat(monde.boite / nom)
    assert etat.st_ino == remplacant["inode"]
    assert (monde.boite / nom).read_bytes() == contenu + b"autre"
    doc = monde.quarantaine / f"{nom[:64]}.1.pdf"
    assert os.lstat(doc).st_ino == essai.inode and os.lstat(doc).st_nlink == 1
    assert doc.read_bytes() == contenu
    lire_fiche(monde.quarantaine / f"{nom[:64]}.1.fiche")


# --- Banc 11 : document altere ou absent ------------------------------------------------


def _alt_mode(m, nom):
    os.chmod(m.boite / nom, 0o600)


def _alt_mode_444(m, nom):
    os.chmod(m.boite / nom, 0o444)


def _alt_lien(m, nom):
    contenu = (m.boite / nom).read_bytes()
    os.rename(m.boite / nom, m.racine / "vrai")
    os.symlink(m.racine / "vrai", m.boite / nom)
    assert (m.racine / "vrai").read_bytes() == contenu


def _alt_nlink_deux(m, nom):
    os.link(m.boite / nom, m.racine / "second")


def _alt_sha(m, nom):
    os.unlink(m.boite / nom)
    _creer(m.boite / nom, b"%PDF-1.4\nautre contenu\n")


def _alt_repertoire(m, nom):
    os.unlink(m.boite / nom)
    (m.boite / nom).mkdir(0o700)


def _alt_fifo(m, nom):
    os.unlink(m.boite / nom)
    os.mkfifo(m.boite / nom, 0o400)


ALTERATIONS = [
    _alt_mode,
    _alt_mode_444,
    _alt_lien,
    _alt_nlink_deux,
    _alt_sha,
    _alt_repertoire,
    _alt_fifo,
]


@pytest.mark.parametrize("alteration", ALTERATIONS, ids=lambda f: f.__name__)
def test_b11_document_altere_rien_ne_bouge_quarantaine(monde, alteration):
    nom = monde.deposer()
    epuiser(monde, nom)
    alteration(monde, nom)
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, quarantainer, monde, nom)
    assert tout(monde) == avant


@pytest.mark.parametrize("alteration", ALTERATIONS, ids=lambda f: f.__name__)
def test_b11_document_altere_rien_ne_bouge_solder(monde, alteration):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    alteration(monde, nom)
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, solder, monde, essai, Issue.DOCUMENT)
    assert tout(monde) == avant


def test_b11_document_remplace_depuis_l_essai_altere(monde):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    monde.redeposer(nom)
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, solder, monde, essai, Issue.DOCUMENT)
    assert tout(monde) == avant


def test_b11_document_absent(monde):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    os.unlink(monde.boite / nom)
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ABSENT, quarantainer, monde, nom)
    refus(CodeQuarantaine.DOCUMENT_ABSENT, solder, monde, essai, Issue.DOCUMENT)
    refus(CodeQuarantaine.DOCUMENT_ABSENT, commencer, monde, nom)
    assert tout(monde) == avant


@pytest.mark.parametrize("alteration", [_alt_lien, _alt_repertoire, _alt_fifo])
def test_b11_commencer_refuse_un_nom_qui_n_est_pas_un_fichier(monde, alteration):
    nom = monde.deposer()
    alteration(monde, nom)
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, commencer, monde, nom)
    assert tout(monde) == avant


# --- Banc 12 : repertoires ----------------------------------------------------------------


def _vider_essais(m):
    for entree in os.listdir(m.essais):
        os.unlink(m.essais / entree)
    os.rmdir(m.essais)


def _q_absente(m):
    _vider_essais(m)
    os.rmdir(m.quarantaine)


def _q_lien(m):
    os.rename(m.quarantaine, m.racine / "q_reelle")
    os.symlink(m.racine / "q_reelle", m.quarantaine)


def _q_mode(mode):
    def changer(m):
        os.chmod(m.quarantaine, mode)

    changer.__name__ = f"_q_mode_{mode:04o}"
    return changer


def _q_fichier(m):
    _vider_essais(m)
    os.rmdir(m.quarantaine)
    _creer(m.quarantaine, b"", 0o600)


def _essais_absent(m):
    _vider_essais(m)


def _essais_lien(m):
    reel = _prive(m.racine / "essais_reel")
    _vider_essais(m)
    os.symlink(reel, m.essais)


def _essais_mode(m):
    os.chmod(m.essais, 0o750)


def _boite_mode(m):
    os.chmod(m.boite, 0o750)


def _lecteur_mode(m):
    os.chmod(m.lecteur, 0o705)


DERIVES = [
    _q_absente,
    _q_lien,
    _q_mode(0o750),
    _q_mode(0o701),
    _q_mode(0o702),
    _q_fichier,
    _essais_absent,
    _essais_lien,
    _essais_mode,
    _boite_mode,
    _lecteur_mode,
]


def _quatre_appels(m, nom, essai):
    return [
        lambda: commencer(m, nom),
        lambda: annuler(m, essai),
        lambda: solder(m, essai, Issue.DOCUMENT),
        lambda: quarantainer(m, nom),
    ]


@pytest.mark.parametrize("derive", DERIVES, ids=lambda f: f.__name__)
def test_b12_repertoire_non_conforme_refuse_rien_cree(monde, derive):
    nom = monde.deposer()
    essai = commencer(monde, nom)
    derive(monde)
    avant = tout(monde)
    for appel in _quatre_appels(monde, nom, essai):
        refus(CodeQuarantaine.REPERTOIRE, appel)
        assert tout(monde) == avant


@pytest.mark.parametrize("champ", ["lecteur", "quarantaine"])
def test_b12_nul_dans_un_chemin_refuse(monde, champ):
    nom = monde.deposer()
    essai = commencer(monde, nom)
    chemins = {"lecteur": monde.lecteur, "quarantaine": monde.quarantaine}
    chemins[champ] = Path(str(chemins[champ]) + "\x00x")
    avant = tout(monde)
    args = (monde.verrou, chemins["lecteur"], chemins["quarantaine"])
    for appel in (
        lambda: commencer_essai(*args, nom),
        lambda: annuler_essai(*args, essai),
        lambda: solder_essai(*args, essai, Issue.DOCUMENT, None),
        lambda: mettre_en_quarantaine(
            *args, nom, issue=None, verification=None, detail=None, essais=3
        ),
    ):
        refus(CodeQuarantaine.REPERTOIRE, appel)
    assert tout(monde) == avant


# --- Banc 13 : verrou --------------------------------------------------------------------


def _verrou_autre_fichier(m):
    autre = m.lecteur / "autre"
    _creer(autre, b"", 0o600)
    return os.open(autre, os.O_RDONLY)


def _verrou_autre_description(m):
    return os.open(m.lecteur / ".sophia-verrou", os.O_RDONLY)


def _verrou_d_un_autre_lecteur(m):
    ailleurs = m.racine / "autre_lecteur"
    return prendre_verrou(ailleurs)


def _verrou_remplace(m):
    neuf = m.lecteur / "neuf"
    _creer(neuf, b"", 0o600)
    os.rename(neuf, m.lecteur / ".sophia-verrou")
    return os.dup(m.verrou)


def _verrou_remplace_par_lien(m):
    os.rename(m.lecteur / ".sophia-verrou", m.lecteur / "ancien")
    os.symlink("ancien", m.lecteur / ".sophia-verrou")
    return os.dup(m.verrou)


def _verrou_absent(m):
    os.rename(m.lecteur / ".sophia-verrou", m.lecteur / "ancien")
    return os.dup(m.verrou)


def _verrou_ferme(m):
    fd = os.open(m.lecteur / ".sophia-verrou", os.O_RDONLY)
    os.close(fd)
    return fd


def _verrou_negatif(m):
    return -1


VERROUS = [
    _verrou_autre_fichier,
    _verrou_autre_description,
    _verrou_d_un_autre_lecteur,
    _verrou_remplace,
    _verrou_remplace_par_lien,
    _verrou_absent,
    _verrou_ferme,
    _verrou_negatif,
]


@pytest.mark.parametrize("fabrique", VERROUS, ids=lambda f: f.__name__)
def test_b13_verrou_invalide_refuse_avant_toute_ecriture(monde, fabrique):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    fd = fabrique(monde)
    avant = tout(monde)
    args = (fd, monde.lecteur, monde.quarantaine)
    try:
        for appel in (
            lambda: commencer_essai(*args, nom),
            lambda: annuler_essai(*args, essai),
            lambda: solder_essai(*args, essai, Issue.DOCUMENT, None),
            lambda: solder_essai(*args, essai, None, None),
            lambda: mettre_en_quarantaine(
                *args, nom, issue=None, verification=None, detail=None, essais=3
            ),
        ):
            refus(CodeQuarantaine.VERROU, appel)
            assert tout(monde) == avant
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def test_b13_verrou_tenu_par_un_autre_processus_refuse(monde, tmp_path):
    """Notre description ne tient pas le verrou, un autre processus le tient."""
    nom = monde.deposer()
    liberer(monde)
    script = (
        "import fcntl, os, sys\n"
        "fd = os.open(sys.argv[1], os.O_RDONLY)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('pris', flush=True)\n"
        "sys.stdin.read()\n"
    )
    detenteur = subprocess.Popen(
        [sys.executable, "-c", script, str(monde.lecteur / ".sophia-verrou")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert detenteur.stdout.readline().strip() == "pris"
        fd = os.open(monde.lecteur / ".sophia-verrou", os.O_RDONLY)
        try:
            avant = tout(monde)
            refus(
                CodeQuarantaine.VERROU,
                commencer_essai,
                fd,
                monde.lecteur,
                monde.quarantaine,
                nom,
            )
            assert tout(monde) == avant
        finally:
            os.close(fd)
    finally:
        detenteur.stdin.close()
        detenteur.wait(timeout=30)
        # Fermeture explicite : `refus` garde la trace de l'exception (pytest.raises),
        # donc ce cadre, `detenteur` et son tube dans un cycle. Laisse au ramasse-
        # miettes, ce tube se fermait au milieu d'un banc ulterieur et faussait son
        # instantane de descripteurs (vu en CI : tests/test_resumer.py).
        detenteur.stdout.close()


def test_b13_meme_description_dupliquee_admise(monde):
    nom = monde.deposer()
    fd = os.dup(monde.verrou)
    try:
        assert commencer_essai(fd, monde.lecteur, monde.quarantaine, nom).rang == 1
    finally:
        os.close(fd)


@pytest.mark.parametrize("verrou", [None, "3", 3.0], ids=repr)
def test_b13_verrou_qui_n_est_pas_un_descripteur(monde, verrou):
    nom = monde.deposer()
    avant = tout(monde)
    with pytest.raises((TypeError, QuarantaineRefusee)):
        commencer_essai(verrou, monde.lecteur, monde.quarantaine, nom)
    assert tout(monde) == avant


# --- Banc 14 : nom hors grammaire, avant tout acces ----------------------------------

H = "0123456789abcdef" * 4
NOMS_INVALIDES = [
    "",
    f"{H}",
    f"{H}.",
    f"{H}.exe",
    f"{H}.PDF",
    f"{H.upper()}.pdf",
    f"{H[:-1]}.pdf",
    f"{H}0.pdf",
    f"{H}.pdf\n",
    f"{H}.pdf/",
    f"../{H}.pdf",
    f"boite_entree/{H}.pdf",
    f"{H}.pdf\x00",
    f" {H}.pdf",
    f"{H}.pdf.pdf",
    f"{'g' * 64}.pdf",
    f"{H[:-1]}١.pdf",
    f"{H}.pd",
]
NOMS_NON_TEXTE = [None, f"{H}.pdf".encode(), Path(f"{H}.pdf"), 1]


class FilAPiege:
    def __init__(self, mp):
        self.touche = []
        for nom in SURVEILLES + ("lstat", "listdir", "scandir"):
            reel = getattr(os, nom)
            mp.setattr(os, nom, self._piege(nom, reel))

    def _piege(self, nom, reel):
        def piege(*args, **kwargs):
            if sys._getframe(1).f_globals.get("__name__", "").startswith("sophia."):
                self.touche.append(nom)
            return reel(*args, **kwargs)

        return piege


def _appels_par_nom(m, nom):
    essai = Essai(nom, 12345, 1, 1)
    return [
        ("commencer", lambda: commencer(m, nom)),
        ("quarantaine", lambda: quarantainer(m, nom)),
        ("annuler", lambda: annuler(m, essai)),
        ("solder", lambda: solder(m, essai, None)),
    ]


@pytest.mark.parametrize("nom", NOMS_INVALIDES, ids=repr)
def test_b14_nom_hors_grammaire_refuse_avant_tout_acces(monde, monkeypatch, nom):
    avant = tout(monde)
    piege = FilAPiege(monkeypatch)
    for libelle, appel in _appels_par_nom(monde, nom):
        with pytest.raises((ValueError, TypeError)) as info:
            appel()
        assert not isinstance(info.value, QuarantaineRefusee), libelle
        if libelle in ("commencer", "quarantaine"):
            assert type(info.value) is ValueError, libelle
    assert piege.touche == []
    monkeypatch.undo()
    assert tout(monde) == avant


@pytest.mark.parametrize("nom", NOMS_NON_TEXTE, ids=repr)
def test_b14_nom_qui_n_est_pas_une_chaine_type_error(monde, monkeypatch, nom):
    piege = FilAPiege(monkeypatch)
    for _, appel in _appels_par_nom(monde, nom):
        with pytest.raises(TypeError):
            appel()
    assert piege.touche == []


def test_b14_nom_invalide_meme_sans_lieux_valides(tmp_path):
    """Lieux inexistants et verrou invalide : un acces les aurait refuses autrement."""
    absent = tmp_path / "absent"
    with pytest.raises(ValueError):
        commencer_essai(-1, absent, absent, "../x")
    with pytest.raises(ValueError):
        mettre_en_quarantaine(
            -1,
            absent,
            absent,
            "x",
            issue=None,
            verification=None,
            detail=None,
            essais=3,
        )


# --- Banc 15 : messages sans chemin ni texte ----------------------------------------------


def _refus_collectes(m, tmp_path, monkeypatch):
    collecte = {}

    def garder(fonction, *args, **kwargs):
        try:
            fonction(*args, **kwargs)
        except QuarantaineRefusee as refuse:
            collecte.setdefault(refuse.code, refuse)
        else:
            raise AssertionError("refus attendu")

    nom = m.deposer()
    absent = m.deposer()
    os.unlink(m.boite / absent)
    garder(commencer, m, absent)
    essai = epuiser(m, nom)
    garder(annuler, m, Essai(nom, essai.inode, essai.mtime_ns, 1))
    garder(commencer_essai, -1, m.lecteur, m.quarantaine, nom)
    garder(commencer_essai, m.verrou, m.lecteur, tmp_path / "rien", nom)
    with pytest.MonkeyPatch.context() as mp:
        Injecteur(mp, panne=("link", 0, OSError(errno.EXDEV, "/chemin/secret")))
        garder(solder, m, essai, Issue.DOCUMENT)
    with pytest.MonkeyPatch.context() as mp:
        Injecteur(mp, panne=("link", 0, OSError(errno.EIO, "/chemin/secret")))
        garder(solder, m, essai, Issue.DOCUMENT)
    _occuper(m, nom[:64], range(1, QUARANTAINES_MAX + 1))
    garder(solder, m, essai, Issue.DOCUMENT)
    alt = m.deposer()
    os.chmod(m.boite / alt, 0o600)
    garder(quarantainer, m, alt)
    autre = m.deposer()
    commencer(m, autre)
    m.poser_compteur(autre, b"x")
    garder(commencer, m, autre)
    return collecte, [nom, absent, alt, autre]


def test_b15_refus_sans_chemin_ni_texte(monde, tmp_path, monkeypatch):
    collecte, noms = _refus_collectes(monde, tmp_path, monkeypatch)
    assert set(collecte) == set(CodeQuarantaine)
    for code, refuse in collecte.items():
        assert str(refuse) == code.value
        assert refuse.args == (code,)
        assert type(refuse.code) is CodeQuarantaine
        for texte in (str(refuse), repr(refuse), *map(str, refuse.args)):
            assert str(tmp_path) not in texte
            assert "/" not in texte and "secret" not in texte
            for nom in noms:
                assert nom[:16] not in texte


# --- Banc 16 : module neutre ---------------------------------------------------------------


def test_b16_imports_limites_au_contrat():
    arbre = ast.parse((SRC / "quarantaine.py").read_text(encoding="utf-8"))
    projet = {"sophia.repertoires", "sophia.document", "sophia.depot", "sophia.essais"}
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            for alias in noeud.names:
                racine = alias.name.split(".")[0]
                assert racine in sys.stdlib_module_names, alias.name
        elif isinstance(noeud, ast.ImportFrom):
            module = noeud.module or ""
            assert noeud.level == 0, module
            if module.startswith("sophia"):
                assert module in projet, module
                assert "claude_code" not in module
                if module == "sophia.depot":
                    assert [a.name for a in noeud.names] == ["document_conforme"]
            else:
                assert module.split(".")[0] in sys.stdlib_module_names, module
    neutres = ast.parse(
        (Path(__file__).parent / "test_definitions_neutres.py").read_text("utf-8")
    )
    listes = [
        n.value
        for n in ast.walk(neutres)
        if isinstance(n, ast.Assign)
        and any(getattr(c, "id", None) == "NEUTRES_DU_LOT" for c in n.targets)
    ]
    assert listes and "quarantaine.py" in ast.literal_eval(listes[0])


# --- Banc 17 : mort entre commencer et solder ------------------------------------------------

ENFANT = """
import os, signal, sys
from pathlib import Path
from sophia.lanceur import prendre_verrou
from sophia.quarantaine import commencer_essai
lecteur = Path(sys.argv[1])
fd = prendre_verrou(lecteur)
essai = commencer_essai(fd, lecteur, Path(sys.argv[2]), sys.argv[3])
print(essai.rang, flush=True)
os.kill(os.getpid(), signal.SIGKILL)
"""


def test_b17_sigkill_entre_commencer_et_solder_l_essai_compte(monde):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    liberer(monde)
    environnement = dict(os.environ)
    environnement["PYTHONPATH"] = str(SRC.parent)
    for attendu in (1, 2):
        fini = subprocess.run(
            [sys.executable, "-c", ENFANT, monde.lecteur, monde.quarantaine, nom],
            env=environnement,
            cwd=monde.racine,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert fini.returncode == -signal.SIGKILL, fini.stderr[-2000:]
        assert fini.stdout.strip() == str(attendu)
        assert monde.compteur(nom).read_bytes() == ligne(attendu, inode, mtime)
    monde.verrou = prendre_verrou(monde.lecteur)
    assert commencer(monde, nom) == Essai(nom, inode, mtime, 3)
    assert isinstance(commencer(monde, nom), Epuise)


def test_b17_interruption_entre_commencer_et_solder_l_essai_compte(monde):
    nom = monde.deposer()

    def lecture_interrompue():
        commencer(monde, nom)
        raise KeyboardInterrupt

    for _ in range(ESSAIS_MAX):
        with pytest.raises(KeyboardInterrupt):
            lecture_interrompue()
    assert isinstance(commencer(monde, nom), Epuise)


# --- Correctifs K1-K8 (registre, « Contrat correctif relectures normales SL4b2c ») ---


def _depuis(module: str, profondeur: int = 2) -> bool:
    """Vrai si l'appel enrobe vient de `module` (prefixe), pas de pytest ni du banc."""
    appelant = sys._getframe(profondeur).f_globals.get("__name__", "")
    return appelant.startswith(module)


def oserror(numero: int) -> OSError:
    """Une `OSError` qui porte deux chemins : K6 exige qu'aucun ne survive."""
    erreur = OSError(numero, os.strerror(numero), "/chemin/secret", None, "/secret2")
    assert erreur.filename and erreur.filename2
    return erreur


def _vers_rang(m: Monde, nom: str, rang: int) -> Essai:
    for _ in range(rang):
        essai = commencer(m, nom)
    assert essai.rang == rang
    return essai


# K1 : compteur lie a (inode, st_mtime_ns).


@pytest.mark.parametrize(
    ("ecart_inode", "ecart_date", "attendu"),
    [(0, 0, 3), (1, 0, 1), (0, 1, 1), (0, -1, 1), (1, 1, 1)],
    ids=["meme_identite", "autre_inode", "date_plus_un", "date_moins_un", "les_deux"],
)
def test_k1_chaque_champ_de_l_identite_compte(monde, ecart_inode, ecart_date, attendu):
    """Un compteur ne se reprend que sur (inode, st_mtime_ns) exacts ; un ecart sur
    l'un des deux vaut zero (inode libere puis reutilise par un redepot)."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(2, inode + ecart_inode, mtime + ecart_date))
    assert commencer(monde, nom) == Essai(nom, inode, mtime, attendu)
    assert monde.compteur(nom).read_bytes() == ligne(attendu, inode, mtime)


def test_k1_meme_inode_autre_date_repart_au_rang_un(monde):
    """Le document epuise est reecrit sur place (meme inode, autre date) : zero."""
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    nouvelle = essai.mtime_ns + 1
    os.utime(monde.boite / nom, ns=(nouvelle, nouvelle))
    assert identite(monde, nom) == (essai.inode, nouvelle)
    assert commencer(monde, nom) == Essai(nom, essai.inode, nouvelle, 1)
    assert monde.compteur(nom).read_bytes() == ligne(1, essai.inode, nouvelle)


def test_k1_meme_inode_meme_date_compteur_repris(monde):
    """Date changee puis remise a l'identique : seul ctime a bouge, le compteur est
    repris ; la reprise ne lit ni ctime ni atime."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    commencer(monde, nom)
    os.utime(monde.boite / nom, ns=(1, mtime + 5))
    os.utime(monde.boite / nom, ns=(7, mtime))
    assert commencer(monde, nom) == Essai(nom, inode, mtime, 2)
    assert monde.compteur(nom).read_bytes() == ligne(2, inode, mtime)


def test_k1_date_zero_s_ecrit_zero_et_se_reprend(monde):
    nom = monde.deposer()
    os.utime(monde.boite / nom, ns=(0, 0))
    inode = identite(monde, nom)[0]
    monde.poser_compteur(nom, ligne(2, inode, 0))
    assert commencer(monde, nom) == Essai(nom, inode, 0, 3)
    assert monde.compteur(nom).read_bytes() == b"3 %d 0\n" % inode


def test_k1_date_negative_document_altere_rien_ecrit(monde):
    """Ecart de l'implementeur (contrat : date >= 0, muet sur le reste)."""
    nom = monde.deposer()
    os.utime(monde.boite / nom, ns=(-1_000, -1_000))
    assert identite(monde, nom)[1] < 0
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, commencer, monde, nom)
    assert tout(monde) == avant


def test_k1_date_changee_depuis_l_essai_pas_de_quarantaine(monde):
    """L'essai a compte une identite ; au moment du geste le nom porte une autre
    date : ce n'est plus le document compte, rien ne bouge."""
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    os.utime(monde.boite / nom, ns=(essai.mtime_ns + 1, essai.mtime_ns + 1))
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, solder, monde, essai, Issue.DOCUMENT)
    assert tout(monde) == avant


# K2 : reecriture n -> n-1 en panne -> compteur retire.

ANNULATIONS = {
    "annuler": lambda m, essai: annuler(m, essai),
    "systemique": lambda m, essai: solder(m, essai, Issue.SYSTEMIQUE, VERIFICATION),
    "alteration": lambda m, essai: solder(m, essai, Issue.ALTERATION, VERIFICATION),
}


def _appels_de_l_annulation(tmp_path, voie, rang):
    m = fabriquer(tmp_path / "sec")
    try:
        nom = m.deposer()
        essai = _vers_rang(m, nom, rang)
        with pytest.MonkeyPatch.context() as mp:
            injecteur = Injecteur(mp)
            ANNULATIONS[voie](m, essai)
        assert m.compteur(nom).read_bytes() == ligne(
            rang - 1, essai.inode, essai.mtime_ns
        )
        return list(injecteur.appels)
    finally:
        liberer(m)


@pytest.mark.parametrize("rang", [2, 3])
@pytest.mark.parametrize("voie", list(ANNULATIONS))
def test_k2_reecriture_en_panne_le_compteur_est_retire(tmp_path, voie, rang):
    """A chaque appel de la reecriture (du retrait du reste `.nouveau` au `fsync`
    d'essais/), une panne retire le compteur : le document regagne ses essais, aucune
    quarantaine ne suit. Un refus, s'il remonte, est ECRITURE (le contrat ne dit pas
    s'il doit remonter quand le repli reussit)."""
    appels = _appels_de_l_annulation(tmp_path, voie, rang)
    reecriture = appels[appels.index(("unlink", 0)) :]
    assert ("rename", 0) in reecriture and reecriture[-1][0] == "fsync"
    fautes = []
    for numero, (fonction, k) in enumerate(reecriture):
        for panne in (errno.EIO, errno.ENOSPC):
            etiquette = f"{fonction}#{k} {errno.errorcode[panne]}"
            m = fabriquer(tmp_path / f"r{numero}-{panne}")
            try:
                nom = m.deposer()
                essai = _vers_rang(m, nom, rang)
                boite = photo(m.boite)
                gc.collect()  # voir le commentaire de tete
                ouverts = descripteurs_ouverts()
                try:
                    with pytest.MonkeyPatch.context() as mp:
                        Injecteur(mp, panne=(fonction, k, oserror(panne)))
                        ANNULATIONS[voie](m, essai)
                except QuarantaineRefusee as refuse:
                    if refuse.code is not CodeQuarantaine.ECRITURE:
                        fautes.append(f"{etiquette} : {refuse.code}")
                except Exception as autre:  # noqa: BLE001 - le banc rapporte tout
                    fautes.append(f"{etiquette} : {type(autre).__name__} brut")
                if descripteurs_ouverts() != ouverts:
                    fautes.append(f"{etiquette} : descripteur fuit")
                try:
                    assert os.listdir(m.essais) == [], os.listdir(m.essais)
                    assert photo(m.boite) == boite
                    assert sorted(os.listdir(m.quarantaine)) == ["essais"]
                    for attendu in range(1, ESSAIS_MAX + 1):
                        assert commencer(m, nom).rang == attendu
                except (AssertionError, QuarantaineRefusee) as echec:
                    fautes.append(f"{etiquette} : {type(echec).__name__} {echec}")
            finally:
                liberer(m)
    assert fautes == []


def _renommage_et_retrait_en_panne(mp, m, nom):
    reel_rename, reel_unlink = os.rename, os.unlink

    def rename(*args, **kwargs):
        if _depuis("sophia."):
            raise oserror(errno.EIO)
        return reel_rename(*args, **kwargs)

    def unlink(chemin, *args, **kwargs):
        if _depuis("sophia.") and str(chemin) == nom[:64]:
            raise oserror(errno.EIO)
        return reel_unlink(chemin, *args, **kwargs)

    mp.setattr(os, "rename", rename)
    mp.setattr(os, "unlink", unlink)


def _fsync_d_essais_en_panne(mp, m, nom):
    PanneFsyncEssais(mp, m)


@pytest.mark.parametrize(
    "pannes",
    [_renommage_et_retrait_en_panne, _fsync_d_essais_en_panne],
    ids=lambda f: f.__name__,
)
@pytest.mark.parametrize("voie", list(ANNULATIONS))
def test_k2_repli_en_panne_aussi_ecriture(monde, voie, pannes):
    """Reecriture ET retrait en echec : le refus remonte (ECRITURE), jamais avale ;
    aucun reste `.nouveau`, aucun compteur partiel."""
    nom = monde.deposer()
    essai = _vers_rang(monde, nom, 2)
    boite = photo(monde.boite)
    with pytest.MonkeyPatch.context() as mp:
        pannes(mp, monde, nom)
        refus(CodeQuarantaine.ECRITURE, ANNULATIONS[voie], monde, essai)
    verifier_compteur_sain(
        monde, nom, {None, *(ligne(n, essai.inode, essai.mtime_ns) for n in (1, 2))}
    )
    assert [e for e in os.listdir(monde.essais) if e != nom[:64]] == []
    assert photo(monde.boite) == boite
    assert sorted(os.listdir(monde.quarantaine)) == ["essais"]


# K3 : fsync d'essais/ en panne apres le renommage de commencer.


class PanneFsyncEssais:
    """Le `fsync` du repertoire essais/ echoue (`fois` fois, `None` : toujours)."""

    def __init__(self, mp, m: Monde, fois: int | None = None):
        self.essais = os.lstat(m.essais)
        self.reste = fois
        self.levees = 0
        reel = os.fsync

        def fsync(fd):
            vise = _depuis("sophia.") and os.path.samestat(os.fstat(fd), self.essais)
            if vise and (self.reste is None or self.reste > 0):
                if self.reste is not None:
                    self.reste -= 1
                self.levees += 1
                raise oserror(errno.EIO)
            return reel(fd)

        mp.setattr(os, "fsync", fsync)


@pytest.mark.parametrize("depart", [0, 1, 2])
def test_k3_fsync_d_essais_en_panne_une_fois_etat_d_avant_restaure(monde, depart):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    for _ in range(depart):
        commencer(monde, nom)
    boite = photo(monde.boite)
    with pytest.MonkeyPatch.context() as mp:
        panne = PanneFsyncEssais(mp, monde, fois=1)
        refus(CodeQuarantaine.ECRITURE, commencer, monde, nom)
    assert panne.levees == 1
    if depart:
        assert monde.compteur(nom).read_bytes() == ligne(depart, inode, mtime)
        assert os.listdir(monde.essais) == [nom[:64]]
    else:
        assert os.listdir(monde.essais) == []
    assert photo(monde.boite) == boite
    assert commencer(monde, nom).rang == depart + 1


@pytest.mark.parametrize("depart", [0, 1, 2])
def test_k3_fsync_d_essais_toujours_en_panne_compteur_retire(monde, depart):
    """La restauration echoue aussi : repli retrait, et le refus d'origine remonte."""
    nom = monde.deposer()
    for _ in range(depart):
        commencer(monde, nom)
    with pytest.MonkeyPatch.context() as mp:
        PanneFsyncEssais(mp, monde)
        refus(CodeQuarantaine.ECRITURE, commencer, monde, nom)
    assert os.listdir(monde.essais) == []
    assert commencer(monde, nom).rang == 1


def test_k3_vidages_en_panne_n_epuisent_jamais_le_document(monde):
    """Invariant : notre panne ne mene jamais a la quarantaine."""
    nom = monde.deposer()
    _vers_rang(monde, nom, 2)
    with pytest.MonkeyPatch.context() as mp:
        PanneFsyncEssais(mp, monde)
        for _ in range(2 * ESSAIS_MAX):
            refus(CodeQuarantaine.ECRITURE, commencer, monde, nom)
    assert isinstance(commencer(monde, nom), Essai)
    assert sorted(os.listdir(monde.quarantaine)) == ["essais"]


# K4 : classement des OSError (forme -> COMPTEUR / REPERTOIRE, panne -> ECRITURE).

FORMES_ERRNO_COMPTEUR = [
    errno.ELOOP,
    errno.ENXIO,
    errno.EACCES,
    errno.EISDIR,
    errno.ENOTDIR,
]
FORMES_ERRNO_REPERTOIRE = [errno.ELOOP, errno.ENOTDIR, errno.ENOENT, errno.EACCES]
PANNES_ERRNO = [errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EIO]


def _ouverture_en_panne(mp, vise, numero):
    reel = os.open

    def ouvrir(chemin, drapeaux, *args, **kwargs):
        if _depuis("sophia.") and vise(str(chemin), drapeaux):
            raise oserror(numero)
        return reel(chemin, drapeaux, *args, **kwargs)

    mp.setattr(os, "open", ouvrir)


VOIES_DU_COMPTEUR = {
    "commencer": lambda m, nom, essai: commencer(m, nom),
    "annuler": lambda m, nom, essai: annuler(m, essai),
    "solder": lambda m, nom, essai: solder(m, essai, Issue.SYSTEMIQUE),
}


@pytest.mark.parametrize(
    ("numero", "code"),
    [(n, CodeQuarantaine.COMPTEUR) for n in FORMES_ERRNO_COMPTEUR]
    + [(n, CodeQuarantaine.ECRITURE) for n in PANNES_ERRNO],
    ids=lambda v: errno.errorcode.get(v, str(v)) if isinstance(v, int) else v.name,
)
@pytest.mark.parametrize("voie", list(VOIES_DU_COMPTEUR))
def test_k4_ouverture_du_compteur_classee(monde, voie, numero, code):
    nom = monde.deposer()
    essai = commencer(monde, nom)
    avant = tout(monde)
    with pytest.MonkeyPatch.context() as mp:
        _ouverture_en_panne(
            mp, lambda c, d: c == nom[:64] and not d & os.O_WRONLY, numero
        )
        refus(code, VOIES_DU_COMPTEUR[voie], monde, nom, essai)
    assert tout(monde) == avant


@pytest.mark.parametrize("numero", PANNES_ERRNO, ids=errno.errorcode.get)
def test_k4_fstat_du_compteur_en_panne_ecriture(monde, numero):
    nom = monde.deposer()
    commencer(monde, nom)
    avant = tout(monde)
    reel = os.fstat

    def fstat(fd):
        if _depuis("sophia.quarantaine") and os.readlink(
            f"/proc/self/fd/{fd}"
        ).endswith("/" + nom[:64]):
            raise oserror(numero)
        return reel(fd)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "fstat", fstat)
        refus(CodeQuarantaine.ECRITURE, commencer, monde, nom)
    assert tout(monde) == avant


LIEUX = {
    "lecteur": lambda m: str(m.lecteur),
    "boite": lambda m: "boite_entree",
    "quarantaine": lambda m: str(m.quarantaine),
    "essais": lambda m: "essais",
}


@pytest.mark.parametrize(
    ("numero", "code"),
    [(n, CodeQuarantaine.REPERTOIRE) for n in FORMES_ERRNO_REPERTOIRE]
    + [(n, CodeQuarantaine.ECRITURE) for n in PANNES_ERRNO],
    ids=lambda v: errno.errorcode.get(v, str(v)) if isinstance(v, int) else v.name,
)
@pytest.mark.parametrize("lieu", list(LIEUX))
def test_k4_ouverture_d_un_repertoire_classee(monde, lieu, numero, code):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    cible = LIEUX[lieu](monde)
    avant = tout(monde)
    with pytest.MonkeyPatch.context() as mp:
        _ouverture_en_panne(mp, lambda c, d: c == cible, numero)
        for appel in _quatre_appels(monde, nom, essai):
            refus(code, appel)
    assert tout(monde) == avant


@pytest.mark.parametrize("rang", range(4), ids=lambda r: list(LIEUX)[r])
def test_k4_fstat_d_un_repertoire_en_panne_ecriture(monde, rang):
    """`fstat` d'un descripteur deja ouvert : une panne, jamais une forme."""
    nom = monde.deposer()
    avant = tout(monde)
    reel = os.fstat
    vus = []

    def fstat(fd):
        if _depuis("sophia.repertoires"):
            vus.append(fd)
            if len(vus) == rang + 1:
                raise oserror(errno.EIO)
        return reel(fd)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "fstat", fstat)
        refus(CodeQuarantaine.ECRITURE, commencer, monde, nom)
    assert len(vus) == rang + 1
    assert tout(monde) == avant


# K5 : fermetures protegees.


class FermetureEnPanne:
    """`os.close` appele par sophia.quarantaine ferme vraiment (Linux libere le
    descripteur meme en echec), puis echoue aux rangs `rangs` (`None` : tous)."""

    def __init__(self, mp, rangs=None):
        self.vues = 0
        reel = os.close

        def close(fd):
            if not _depuis("sophia.quarantaine"):
                return reel(fd)
            k = self.vues
            self.vues += 1
            reel(fd)
            if rangs is None or k in rangs:
                raise oserror(errno.EIO)

        mp.setattr(os, "close", close)


VOIES_FERMEES = {
    "commencer": lambda m, nom, essai: commencer(m, nom),
    "annuler": lambda m, nom, essai: annuler(m, essai),
    "solder_succes": lambda m, nom, essai: solder(m, essai, None),
    "solder_document": lambda m, nom, essai: solder(m, essai, Issue.DOCUMENT),
    "quarantaine": lambda m, nom, essai: quarantainer(m, nom),
}


@pytest.mark.parametrize("voie", list(VOIES_FERMEES))
def test_k5_fermeture_seule_en_echec_devient_ecriture(tmp_path, voie):
    """Chaque fermeture de la voie, une a une : ECRITURE, jamais d'OSError brute,
    aucun descripteur fui, et le document existe toujours une fois au moins."""
    sec = fabriquer(tmp_path / "sec")
    try:
        nom = sec.deposer()
        essai = epuiser(sec, nom)
        with pytest.MonkeyPatch.context() as mp:
            compte = FermetureEnPanne(mp, rangs=set())
            VOIES_FERMEES[voie](sec, nom, essai)
        total = compte.vues
    finally:
        liberer(sec)
    assert total >= 4
    fautes = []
    for k in range(total):
        m = fabriquer(tmp_path / f"f{k}")
        try:
            nom = m.deposer()
            contenu = (m.boite / nom).read_bytes()
            essai = epuiser(m, nom)
            gc.collect()  # voir le commentaire de tete
            ouverts = descripteurs_ouverts()
            try:
                with pytest.MonkeyPatch.context() as mp:
                    FermetureEnPanne(mp, rangs={k})
                    VOIES_FERMEES[voie](m, nom, essai)
                # K2 : une fermeture en echec pendant la reecriture n -> n-1 est
                # absorbee par le repli (compteur retire).
                if voie != "annuler" or os.path.lexists(m.compteur(nom)):
                    fautes.append(f"close#{k} : panne avalee")
            except QuarantaineRefusee as refuse:
                if refuse.code is not CodeQuarantaine.ECRITURE:
                    fautes.append(f"close#{k} : {refuse.code}")
            except Exception as autre:  # noqa: BLE001 - le banc rapporte tout
                fautes.append(f"close#{k} : {type(autre).__name__} brut")
            if descripteurs_ouverts() != ouverts:
                fautes.append(f"close#{k} : descripteur fuit")
            try:
                verifier_invariant(m, nom, essai.inode, contenu)
            except AssertionError as echec:
                fautes.append(f"close#{k} : {echec}")
        finally:
            liberer(m)
    assert fautes == []


def test_k5_fermeture_en_echec_dans_commencer_n_use_pas_d_essai(tmp_path):
    """Invariant central (et K3) : un commencer qui leve ECRITURE n'a pas use
    d'essai, sinon trois vidages en panne meneraient le document en quarantaine."""
    sec = fabriquer(tmp_path / "sec")
    try:
        nom = sec.deposer()
        commencer(sec, nom)
        with pytest.MonkeyPatch.context() as mp:
            compte = FermetureEnPanne(mp, rangs=set())
            commencer(sec, nom)
        total = compte.vues
    finally:
        liberer(sec)
    fautes = []
    for k in range(total):
        m = fabriquer(tmp_path / f"f{k}")
        try:
            nom = m.deposer()
            inode, mtime = identite(m, nom)
            commencer(m, nom)
            try:
                with pytest.MonkeyPatch.context() as mp:
                    FermetureEnPanne(mp, rangs={k})
                    commencer(m, nom)
                continue
            except QuarantaineRefusee:
                pass
            if os.path.lexists(m.compteur(nom)):
                lu = m.compteur(nom).read_bytes()
                if lu != ligne(1, inode, mtime):
                    fautes.append(f"close#{k} : ECRITURE leve, compteur {lu!r}")
        finally:
            liberer(m)
    assert fautes == []


def _refus_compteur(m, nom, essai):
    # Forme vue par `fstat`, donc refusee avant la fermeture. Un contenu corrompu se
    # juge apres la fermeture : celle-ci, en echec, n'a alors aucun refus a masquer.
    m.poser_compteur(nom, ligne(3, essai.inode, essai.mtime_ns), 0o600)
    return CodeQuarantaine.COMPTEUR, lambda: commencer(m, nom)


def _refus_etat(m, nom, essai):
    os.unlink(m.compteur(nom))
    return CodeQuarantaine.ETAT, lambda: annuler(m, essai)


def _refus_absent(m, nom, essai):
    os.unlink(m.boite / nom)
    return CodeQuarantaine.DOCUMENT_ABSENT, lambda: commencer(m, nom)


def _refus_altere(m, nom, essai):
    os.link(m.boite / nom, m.racine / "second")
    return CodeQuarantaine.DOCUMENT_ALTERE, lambda: quarantainer(m, nom)


def _refus_saturee(m, nom, essai):
    # Par la voie qui ne lit pas le compteur : la fermeture d'un compteur bien lu
    # echouerait seule, avant tout refus (ECRITURE, juste).
    _occuper(m, nom[:64], range(1, QUARANTAINES_MAX + 1))
    return CodeQuarantaine.SATUREE, lambda: quarantainer(m, nom)


def _refus_repertoire(m, nom, essai):
    _essais_absent(m)
    return CodeQuarantaine.REPERTOIRE, lambda: quarantainer(m, nom)


def _refus_verrou(m, nom, essai):
    return CodeQuarantaine.VERROU, lambda: commencer_essai(
        -1, m.lecteur, m.quarantaine, nom
    )


REFUS_EN_COURS = [
    _refus_compteur,
    _refus_etat,
    _refus_absent,
    _refus_altere,
    _refus_saturee,
    _refus_repertoire,
    _refus_verrou,
]


@pytest.mark.parametrize("scenario", REFUS_EN_COURS, ids=lambda f: f.__name__)
def test_k5_fermeture_en_echec_ne_masque_pas_un_refus(monde, scenario):
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    code, appel = scenario(monde, nom, essai)
    avant = tout(monde)
    gc.collect()  # voir le commentaire de tete
    ouverts = descripteurs_ouverts()
    with pytest.MonkeyPatch.context() as mp:
        fermetures = FermetureEnPanne(mp)
        refus(code, appel)
    assert fermetures.vues >= 1
    assert descripteurs_ouverts() == ouverts
    assert tout(monde) == avant


def test_k5_fermeture_en_echec_ne_masque_pas_une_interruption(monde):
    nom = monde.deposer()
    commencer(monde, nom)
    with pytest.MonkeyPatch.context() as mp:
        FermetureEnPanne(mp)
        Injecteur(mp, panne=("read", 0, KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            commencer(monde, nom)


# K6 : aucune cause chainee ne porte de chemin ni de nom.


def _chaine(erreur: BaseException) -> list[BaseException]:
    vues, pile, chaine = set(), [erreur], []
    while pile:
        courante = pile.pop()
        if courante is None or id(courante) in vues:
            continue
        vues.add(id(courante))
        chaine.append(courante)
        pile += [courante.__cause__, courante.__context__]
    return chaine


def _refus_chaines(m: Monde, tmp_path: Path) -> list[tuple[str, QuarantaineRefusee]]:
    """Un refus de chaque code, provoque autant que possible par une OSError reelle
    ou injectee qui porte un chemin ou un nom."""
    recueil = []

    def garder(etiquette, fonction, *args, **kwargs):
        try:
            fonction(*args, **kwargs)
        except QuarantaineRefusee as refuse:
            recueil.append((etiquette, refuse))
        else:
            raise AssertionError(f"{etiquette} : refus attendu")

    def avec(panne, etiquette, fonction, *args):
        with pytest.MonkeyPatch.context() as mp:
            Injecteur(mp, panne=panne)
            garder(etiquette, fonction, *args)

    nom = m.deposer()
    essai = epuiser(m, nom)
    # REPERTOIRE : ENOENT reel (filename = chemin absolu), NUL, ELOOP injecte.
    garder("q_absente", commencer_essai, m.verrou, m.lecteur, tmp_path / "rien", nom)
    garder("nul", commencer_essai, m.verrou, m.lecteur, Path("/q\x00x"), nom)
    with pytest.MonkeyPatch.context() as mp:
        _ouverture_en_panne(mp, lambda c, d: c == "essais", errno.ELOOP)
        garder("essais_eloop", commencer, m, nom)
    # VERROU : ENOENT reel sur le fichier de verrou.
    os.rename(m.lecteur / ".sophia-verrou", m.lecteur / "ancien")
    garder("verrou_absent", commencer, m, nom)
    os.rename(m.lecteur / "ancien", m.lecteur / ".sophia-verrou")
    # COMPTEUR : ELOOP reel, filename = l'empreinte.
    lie = m.deposer()
    os.symlink(m.racine / "ailleurs", m.compteur(lie))
    garder("compteur_lien", commencer, m, lie)
    os.unlink(m.compteur(lie))
    # ECRITURE : injectees, avec chemins.
    avec(("link", 0, oserror(errno.EIO)), "link_eio", solder, m, essai, Issue.DOCUMENT)
    avec(("read", 0, oserror(errno.EIO)), "read_eio", commencer, m, nom)
    autre = m.deposer()
    avec(("fsync", 0, oserror(errno.EIO)), "fsync_eio", quarantainer, m, autre)
    with pytest.MonkeyPatch.context() as mp:
        _ouverture_en_panne(mp, lambda c, d: c == nom[:64], errno.EMFILE)
        garder("compteur_emfile", commencer, m, nom)
    frais = m.deposer()
    with pytest.MonkeyPatch.context() as mp:
        PanneFsyncEssais(mp, m)
        garder("k3_fsync_essais", commencer, m, frais)
    with pytest.MonkeyPatch.context() as mp:
        FermetureEnPanne(mp, rangs={0})
        garder("k5_close", commencer, m, frais)
    os.unlink(m.boite / frais)
    # AUTRE_SYSTEME
    avec(("link", 0, oserror(errno.EXDEV)), "exdev", solder, m, essai, Issue.DOCUMENT)
    # DOCUMENT_ABSENT reel au link (filename = nom, filename2 = cible), K8.
    parti = m.racine / "parti"

    def partir(fonction, args, kwargs):
        if fonction == "link" and not os.path.lexists(parti):
            os.rename(m.boite / nom, parti)

    with pytest.MonkeyPatch.context() as mp:
        Injecteur(mp, avant=partir)
        garder("k8_absent", solder, m, essai, Issue.DOCUMENT)
    os.rename(parti, m.boite / nom)
    # SATUREE, DOCUMENT_ALTERE, ETAT : sans cause, verifies quand meme.
    garder("etat", annuler, m, Essai(nom, essai.inode, essai.mtime_ns, 1))
    _occuper(m, nom[:64], range(1, QUARANTAINES_MAX + 1))
    garder("saturee", solder, m, essai, Issue.DOCUMENT)
    os.link(m.boite / nom, m.racine / "second")
    garder("altere", quarantainer, m, nom)
    return recueil


def test_k6_aucun_chemin_ni_nom_dans_la_chaine_des_causes(monde, tmp_path):
    recueil = _refus_chaines(monde, tmp_path)
    assert {r.code for _, r in recueil} == set(CodeQuarantaine)
    noms = os.listdir(monde.boite) + os.listdir(monde.quarantaine)
    secrets = {str(tmp_path), "/chemin/secret", "/secret2", "\x00"}
    secrets |= {n[:16] for n in noms if len(n) > 16}
    fautes = []
    avec_cause = 0
    for etiquette, refuse in recueil:
        chaine = _chaine(refuse)
        avec_cause += len(chaine) > 1
        for maillon in chaine:
            if isinstance(maillon, OSError) and (
                maillon.filename is not None or maillon.filename2 is not None
            ):
                fautes.append(f"{etiquette} : {type(maillon).__name__} porte un chemin")
        textes = [
            "".join(traceback.format_exception(refuse)),
            *(repr(maillon.args) for maillon in chaine),
        ]
        for texte in textes:
            for secret in secrets:
                if secret in texte:
                    fautes.append(f"{etiquette} : {secret!r} dans la chaine")
    assert avec_cause >= 10, avec_cause
    assert fautes == []


# K7 : une issue qui ne compte pas n'entre pas en quarantaine.

COMPTENT = [Issue.DOCUMENT, Issue.ECHEANCE]
NE_COMPTENT_PAS = [Issue.SYSTEMIQUE, Issue.ALTERATION, Issue.DEJA_FAIT]


def test_k7_partition_des_issues_du_contrat():
    assert set(COMPTENT) | set(NE_COMPTENT_PAS) == set(Issue)
    assert not set(COMPTENT) & set(NE_COMPTENT_PAS)


@pytest.mark.parametrize("issue", NE_COMPTENT_PAS, ids=str)
def test_k7_issue_qui_ne_compte_pas_refusee_avant_tout_acces(
    monde, monkeypatch, tmp_path, issue
):
    nom = monde.deposer()
    epuiser(monde, nom)
    avant = tout(monde)
    piege = FilAPiege(monkeypatch)
    with pytest.raises(ValueError):
        quarantainer(monde, nom, issue=issue, verification=VERIFICATION)
    assert piege.touche == []
    monkeypatch.undo()
    assert tout(monde) == avant
    absent = tmp_path / "absent"
    with pytest.raises(ValueError):
        mettre_en_quarantaine(
            -1,
            absent,
            absent,
            nom,
            issue=issue,
            verification=None,
            detail=None,
            essais=3,
        )


@pytest.mark.parametrize("issue", COMPTENT, ids=str)
def test_k7_issue_qui_compte_admise(monde, issue):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    quarantainer(monde, nom, issue=issue, verification=VERIFICATION)
    rang = verifier_quarantaine_finale(monde, nom, essai.inode, contenu)
    fiche = lire_fiche(monde.quarantaine / f"{nom[:64]}.{rang}.fiche")
    assert fiche["issue"] == issue.value


# K8 : ENOENT au link.


def test_k8_nom_parti_avant_le_lien_document_absent(monde, monkeypatch):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    parti = monde.racine / "parti"

    def avant(fonction, args, kwargs):
        if fonction == "link" and not os.path.lexists(parti):
            os.rename(monde.boite / nom, parti)

    Injecteur(monkeypatch, avant=avant)
    refus(CodeQuarantaine.DOCUMENT_ABSENT, solder, monde, essai, Issue.DOCUMENT)
    monkeypatch.undo()
    etat = os.lstat(parti)
    assert etat.st_ino == essai.inode and etat.st_nlink == 1
    assert parti.read_bytes() == contenu
    assert sorted(os.listdir(monde.quarantaine)) == ["essais"]
    assert monde.compteur(nom).read_bytes() == ligne(3, essai.inode, essai.mtime_ns)


def test_k8_quarantaine_supprimee_avant_le_lien_ecriture(monde, monkeypatch):
    """ENOENT vient du repertoire cible : ce n'est pas une absence du document."""
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    essai = epuiser(monde, nom)
    boite = photo(monde.boite)
    q_partie = monde.racine / "q_partie"
    essais_gardes = monde.racine / "essais_gardes"

    def avant(fonction, args, kwargs):
        if fonction == "link" and not os.path.lexists(essais_gardes):
            os.rename(monde.quarantaine, q_partie)
            os.rename(q_partie / "essais", essais_gardes)
            os.rmdir(q_partie)

    Injecteur(monkeypatch, avant=avant)
    refus(CodeQuarantaine.ECRITURE, solder, monde, essai, Issue.DOCUMENT)
    monkeypatch.undo()
    assert photo(monde.boite) == boite
    assert os.lstat(monde.boite / nom).st_nlink == 1
    assert (monde.boite / nom).read_bytes() == contenu
    assert os.listdir(essais_gardes) == [nom[:64]]
    compteur = essais_gardes / nom[:64]
    assert compteur.read_bytes() == ligne(3, essai.inode, essai.mtime_ns)


# === Testeur correctifs Q1-Q4 SL4b2c ==================================================
# Q1 : un document a deux liens dont le jumeau est en quarantaine (geste interrompu
# apres le lien) est `Epuise` quel que soit le compteur ; aucune annulation ne le
# redescend. Q4 : `_sans_chemin` ne touche pas aux exceptions de l'appelant.

FORMES_COMPTEUR = ["absent", 1, 2, 3, "mal_forme"]


def _geste_interrompu(m, nom, forme, *, fiche):
    """Jumeau en quarantaine (rang 1), compteur de `forme`, fiche posee ou non."""
    inode, mtime = identite(m, nom)
    if forme == "absent":
        assert not os.path.lexists(m.compteur(nom))
    elif forme == "mal_forme":
        m.poser_compteur(nom, b"pas un compteur\n")
    else:
        m.poser_compteur(nom, ligne(forme, inode, mtime))
    os.link(m.boite / nom, m.quarantaine / f"{nom[:64]}.1.pdf")
    origine = None
    if fiche:
        origine = (
            b'{"date":"x","detail":null,"document":"%s","essais":3,'
            b'"issue":"document","verification":null,"version":1}\n' % nom.encode()
        )
        _creer(m.quarantaine / f"{nom[:64]}.1.fiche", origine)
    return inode, mtime, origine


def _vidage(m, nom, issue_si_conforme=Issue.DOCUMENT):
    """Ce que SL4b2d ferait pour un document : `commencer` ; `Epuise` -> quarantaine
    null/null ; sinon un Lecteur simule (non conforme -> ALTERATION)."""
    try:
        essai = commencer(m, nom)
    except QuarantaineRefusee as refuse:
        return f"refus {refuse.code.value}"
    if isinstance(essai, Epuise):
        quarantainer(m, nom, issue=None, verification=None, essais=ESSAIS_MAX)
        return "epuise"
    fd = os.open(m.boite, os.O_RDONLY | os.O_DIRECTORY)
    try:
        conforme = document_conforme(fd, nom)
    finally:
        os.close(fd)
    issue = issue_si_conforme if conforme else Issue.ALTERATION
    try:
        solder(m, essai, issue, VERIFICATION)
    except QuarantaineRefusee as refuse:
        return f"refus {refuse.code.value}"
    return f"rang {essai.rang} {issue.value}"


@pytest.mark.parametrize("fiche", [False, True], ids=["sans_fiche", "avec_fiche"])
@pytest.mark.parametrize("forme", FORMES_COMPTEUR, ids=str)
def test_q1_commencer_rend_epuise_sans_rien_ecrire_quel_que_soit_le_compteur(
    monde, forme, fiche
):
    nom = monde.deposer()
    inode, _, _ = _geste_interrompu(monde, nom, forme, fiche=fiche)
    avant = tout(monde)
    resultat = commencer(monde, nom)
    assert isinstance(resultat, Epuise)
    assert resultat.nom == nom and resultat.inode == inode
    assert tout(monde) == avant


@pytest.mark.parametrize("fiche", [False, True], ids=["sans_fiche", "avec_fiche"])
@pytest.mark.parametrize("forme", FORMES_COMPTEUR, ids=str)
def test_q1_achevement_par_mettre_en_quarantaine_converge(monde, forme, fiche):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    inode, _, origine = _geste_interrompu(monde, nom, forme, fiche=fiche)
    assert isinstance(commencer(monde, nom), Epuise)
    quarantainer(monde, nom, issue=None, verification=None, essais=ESSAIS_MAX)
    rang = verifier_quarantaine_finale(monde, nom, inode, contenu)
    assert rang == "1"
    assert os.listdir(monde.essais) == []
    chemin = monde.quarantaine / f"{nom[:64]}.1.fiche"
    if fiche:
        assert chemin.read_bytes() == origine
    else:
        valeurs = lire_fiche(chemin)
        assert valeurs["issue"] is None and valeurs["verification"] is None
        assert valeurs["essais"] == ESSAIS_MAX


@pytest.mark.parametrize("rang", [1, 2, 3])
@pytest.mark.parametrize("fiche", [False, True], ids=["sans_fiche", "avec_fiche"])
def test_q1_annuler_sur_document_a_jumeau_etat_compteur_intact(monde, rang, fiche):
    nom = monde.deposer()
    inode, mtime, _ = _geste_interrompu(monde, nom, rang, fiche=fiche)
    avant = tout(monde)
    octets = monde.compteur(nom).read_bytes()
    refus(CodeQuarantaine.ETAT, annuler, monde, Essai(nom, inode, mtime, rang))
    assert monde.compteur(nom).read_bytes() == octets == ligne(rang, inode, mtime)
    assert tout(monde) == avant


@pytest.mark.parametrize("rang", [1, 2, 3])
@pytest.mark.parametrize("issue", [Issue.SYSTEMIQUE, Issue.ALTERATION])
def test_q1_solder_non_comptant_sur_document_a_jumeau_etat_compteur_intact(
    monde, issue, rang
):
    nom = monde.deposer()
    inode, mtime, _ = _geste_interrompu(monde, nom, rang, fiche=False)
    avant = tout(monde)
    octets = monde.compteur(nom).read_bytes()
    refus(
        CodeQuarantaine.ETAT,
        solder,
        monde,
        Essai(nom, inode, mtime, rang),
        issue,
        VERIFICATION,
    )
    assert monde.compteur(nom).read_bytes() == octets
    assert tout(monde) == avant


def test_q1_r3_disque_plein_pendant_le_geste_puis_remise_a_zero_manuelle(
    monde, monkeypatch
):
    """Fiche en ENOSPC apres le lien ; l'operateur retire le compteur (§4) : le
    vidage suivant acheve quand meme, en au plus deux vidages."""
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    inode, _ = identite(monde, nom)
    assert _vidage(monde, nom).startswith("rang 1")
    assert _vidage(monde, nom).startswith("rang 2")
    reel = os.open

    def plein(chemin, drapeaux, *a, **k):
        if drapeaux & os.O_TMPFILE == os.O_TMPFILE:
            raise OSError(errno.ENOSPC, "injecte")
        return reel(chemin, drapeaux, *a, **k)

    monkeypatch.setattr(os, "open", plein)
    _vidage(monde, nom)  # 3e essai : lien pose, fiche en echec
    monkeypatch.undo()
    assert os.lstat(monde.boite / nom).st_nlink == 2
    os.unlink(monde.compteur(nom))
    for _ in range(2):
        if not os.path.lexists(monde.boite / nom):
            break
        _vidage(monde, nom)
    verifier_quarantaine_finale(monde, nom, inode, contenu)
    assert os.listdir(monde.essais) == []


def test_q1_r4b_solder_rang_trois_echoue_apres_lien_puis_annuler(monde, monkeypatch):
    nom = monde.deposer()
    contenu = (monde.boite / nom).read_bytes()
    assert _vidage(monde, nom).startswith("rang 1")
    assert _vidage(monde, nom).startswith("rang 2")
    essai = commencer(monde, nom)
    assert isinstance(essai, Essai) and essai.rang == 3
    reel = os.open

    def plein(chemin, drapeaux, *a, **k):
        if drapeaux & os.O_TMPFILE == os.O_TMPFILE:
            raise OSError(errno.ENOSPC, "injecte")
        return reel(chemin, drapeaux, *a, **k)

    monkeypatch.setattr(os, "open", plein)
    refus(CodeQuarantaine.ECRITURE, solder, monde, essai, Issue.DOCUMENT, VERIFICATION)
    monkeypatch.undo()
    assert os.lstat(monde.boite / nom).st_nlink == 2
    # L'appelant annule l'essai : refuse, le compteur reste a 3.
    refus(CodeQuarantaine.ETAT, annuler, monde, essai)
    assert monde.compteur(nom).read_bytes() == ligne(3, essai.inode, essai.mtime_ns)
    for _ in range(2):
        if not os.path.lexists(monde.boite / nom):
            break
        _vidage(monde, nom)
    verifier_quarantaine_finale(monde, nom, essai.inode, contenu)
    assert os.listdir(monde.essais) == []


def test_q1_deux_liens_sans_jumeau_commencer_altere_sans_rien_ecrire(monde):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(1, inode, mtime))
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    avant = tout(monde)
    refus(CodeQuarantaine.DOCUMENT_ALTERE, commencer, monde, nom)
    assert tout(monde) == avant


@pytest.mark.parametrize("rang", [2, 3])
def test_q1_deux_liens_sans_jumeau_le_compteur_redescend_comme_avant(monde, rang):
    """Pas de jumeau : `_decompter` reste ce qu'il etait (annuler redescend d'un rang,
    le rang un retire le compteur)."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(rang, inode, mtime))
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    annuler(monde, Essai(nom, inode, mtime, rang))
    assert monde.compteur(nom).read_bytes() == ligne(rang - 1, inode, mtime)


def test_q1_deux_liens_sans_jumeau_rang_un_retire_le_compteur(monde):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(1, inode, mtime))
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    annuler(monde, Essai(nom, inode, mtime, 1))
    assert not os.path.lexists(monde.compteur(nom))


# --- Q4 : `_sans_chemin` ne touche pas aux exceptions de l'appelant -------------------


def test_q4_exception_de_l_appelant_garde_son_filename(monde):
    nom = monde.deposer()
    absent = str(monde.racine / "absent-de-l-appelant")
    quarantaine_absente = monde.racine / "quarantaine-absente"
    try:
        os.stat(absent)
    except OSError as a_moi:
        with pytest.raises(QuarantaineRefusee):
            commencer_essai(monde.verrou, monde.lecteur, quarantaine_absente, nom)
        assert a_moi.filename == absent
        assert absent in str(a_moi)


def test_q4_exception_de_l_appelant_gardee_apres_un_refus_de_chaque_fonction(monde):
    nom = monde.deposer()
    essai = Essai(nom, 1, 1, 1)
    absente = monde.racine / "quarantaine-absente"
    secret = str(monde.racine / "chez-l-appelant")
    appels = [
        lambda: commencer_essai(monde.verrou, monde.lecteur, absente, nom),
        lambda: solder_essai(
            monde.verrou, monde.lecteur, absente, essai, Issue.SYSTEMIQUE, None
        ),
        lambda: annuler_essai(monde.verrou, monde.lecteur, absente, essai),
        lambda: mettre_en_quarantaine(
            monde.verrou,
            monde.lecteur,
            absente,
            nom,
            issue=None,
            verification=None,
            essais=ESSAIS_MAX,
            detail=None,
        ),
    ]
    for appel in appels:
        try:
            os.stat(secret)
        except OSError as a_moi:
            with pytest.raises(QuarantaineRefusee):
                appel()
            assert a_moi.filename == secret


def test_q4_oserror_interne_reste_sans_chemin_dans_toute_la_chaine(monde):
    nom = monde.deposer()
    try:
        os.stat(monde.racine / "chez-l-appelant")
    except OSError:
        with pytest.raises(QuarantaineRefusee) as info:
            commencer_essai(
                monde.verrou, monde.lecteur, monde.racine / "quarantaine-absente", nom
            )
    cause = info.value.__cause__
    assert isinstance(cause, OSError)
    assert cause.filename is None and cause.filename2 is None


def test_q4_oserror_venue_de_document_conforme_sans_chemin_dans_toute_la_chaine(
    monde, monkeypatch
):
    """L'`OSError` levee par `document_conforme`, y compris son `__context__`
    (une panne plus profonde, attrapee dans `document_conforme`), ne porte aucun
    chemin une fois remontee par le module."""
    nom = monde.deposer()
    essai = epuiser(monde, nom)
    secret = "/chemin/secret"

    def conforme_en_panne(boite, nom_):
        # Comme `document_conforme` : l'ouverture echoue (filename = le nom), puis
        # le `stat` du gestionnaire echoue a son tour ; l'ouverture devient son
        # `__context__`, levee et attrapee hors de ce module.
        try:
            raise OSError(errno.EACCES, "ouverture", secret)
        except OSError:
            raise OSError(errno.EIO, "stat", secret, None, secret + "2")

    monkeypatch.setattr("sophia.quarantaine.document_conforme", conforme_en_panne)
    with pytest.raises(QuarantaineRefusee) as info:
        solder(monde, essai, Issue.DOCUMENT, VERIFICATION)
    maillon = info.value
    chaine = []
    pile = [maillon]
    vus = set()
    while pile:
        e = pile.pop()
        if e is None or id(e) in vus:
            continue
        vus.add(id(e))
        chaine.append(e)
        pile += [e.__cause__, e.__context__]
    assert len(chaine) >= 2
    for e in chaine:
        if isinstance(e, OSError):
            assert e.filename is None and e.filename2 is None, e
    texte = "".join(traceback.format_exception(info.value))
    assert secret not in texte


# --- Passe 2 SL4b2c : lecture d'etat en panne dans `_decompter` (R1), disque plein
# au lien (R2), toute fonction publique bornee (R5) ------------------------------


def _stat_en_panne(monkeypatch, quand):
    """`os.stat(..., dir_fd=...)` leve EIO quand `quand(nom, compte)` est vrai ;
    `compte` = rang de l'appel a `stat` avec `dir_fd` depuis l'armement."""
    reel = os.stat
    compte = [0]

    def stat(chemin, *a, **k):
        if k.get("dir_fd") is not None:
            compte[0] += 1
            if quand(chemin, compte[0]):
                raise OSError(errno.EIO, "injecte")
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "stat", stat)


def test_p2_r1a_solder_systemique_rang_trois_stat_du_document_en_panne(
    monde, monkeypatch
):
    """Le `stat` du document echoue pendant la redescente : le compteur redescend
    quand meme (l'essai n'est pas use par notre panne), aucune quarantaine."""
    nom = monde.deposer()
    assert _vidage(monde, nom).startswith("rang 1")
    assert _vidage(monde, nom).startswith("rang 2")
    essai = commencer(monde, nom)
    assert essai.rang == 3
    _stat_en_panne(monkeypatch, lambda chemin, n: chemin == nom)
    # Une issue systemique ne compte pas l'essai : la panne du stat est absorbee.
    solder(monde, essai, Issue.SYSTEMIQUE, VERIFICATION)
    monkeypatch.undo()
    assert monde.compteur(nom).read_bytes() == ligne(2, essai.inode, essai.mtime_ns)
    assert os.listdir(monde.quarantaine) == ["essais"]
    assert _vidage(monde, nom).startswith("rang 3")


def test_p2_r1b_repli_de_commencer_stat_en_panne_ne_laisse_jamais_un_essai_use(
    monde, monkeypatch
):
    """`fsync` de essais/ en EIO (repli de `commencer_essai`), puis `stat` du document
    en EIO dans `_decompter` : le compteur est revenu a l'etat d'avant (absent) ou
    retire, jamais incremente."""
    nom = monde.deposer()
    essais_ino = os.stat(monde.essais).st_ino
    reel_fsync = os.fsync

    def fsync(fd):
        if os.fstat(fd).st_ino == essais_ino:
            raise OSError(errno.EIO, "injecte")
        return reel_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    # 1er stat : document en boite ; 2e : `_decompter` du repli.
    _stat_en_panne(monkeypatch, lambda chemin, n: chemin == nom and n == 2)
    with pytest.raises(QuarantaineRefusee) as info:
        commencer(monde, nom)
    assert info.value.code is CodeQuarantaine.ECRITURE
    monkeypatch.undo()
    assert not os.path.lexists(monde.compteur(nom))
    assert _vidage(monde, nom).startswith("rang 1")


def test_p2_r2_disque_plein_au_lien_un_seul_lien_annuler_accepte_document_relu(
    monde, monkeypatch
):
    """§3.10 : disque plein AU lien (avant lui) : nlink 1, l'appelant annule, le
    vidage suivant relit le document."""
    nom = monde.deposer()
    assert _vidage(monde, nom).startswith("rang 1")
    assert _vidage(monde, nom).startswith("rang 2")
    essai = commencer(monde, nom)
    assert essai.rang == 3
    reel = os.link

    def plein(src, dst, *a, **k):
        if not str(src).startswith("/proc"):
            raise OSError(errno.ENOSPC, "injecte")
        return reel(src, dst, *a, **k)

    monkeypatch.setattr(os, "link", plein)
    refus(CodeQuarantaine.ECRITURE, solder, monde, essai, Issue.DOCUMENT, VERIFICATION)
    monkeypatch.undo()
    assert os.lstat(monde.boite / nom).st_nlink == 1
    annuler(monde, essai)
    assert monde.compteur(nom).read_bytes() == ligne(2, essai.inode, essai.mtime_ns)
    assert _vidage(monde, nom).startswith("rang 3")


@pytest.mark.parametrize("rang", [2, 3])
@pytest.mark.parametrize("panne_au", [1, 2, QUARANTAINES_MAX])
def test_p2_r1_balayage_en_panne_sans_jumeau_confirme_la_redescente_suit(
    monde, monkeypatch, rang, panne_au
):
    """Deux liens venus d'ailleurs (aucun jumeau), `stat` du balayage en EIO au rang
    `panne_au` : pas de jumeau confirme, donc la redescente a lieu."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(rang, inode, mtime))
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    empreinte, extension = nom.split(".")
    _stat_en_panne(
        monkeypatch, lambda chemin, n: chemin == f"{empreinte}.{panne_au}.{extension}"
    )
    annuler(monde, Essai(nom, inode, mtime, rang))
    monkeypatch.undo()
    assert monde.compteur(nom).read_bytes() == ligne(rang - 1, inode, mtime)
    assert os.listdir(monde.quarantaine) == ["essais"]


def test_p2_r1_balayage_en_panne_rang_un_retire_le_compteur(monde, monkeypatch):
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(1, inode, mtime))
    os.link(monde.boite / nom, monde.racine / "ailleurs")
    empreinte, extension = nom.split(".")
    _stat_en_panne(
        monkeypatch, lambda chemin, n: chemin == f"{empreinte}.1.{extension}"
    )
    annuler(monde, Essai(nom, inode, mtime, 1))
    monkeypatch.undo()
    assert not os.path.lexists(monde.compteur(nom))


@pytest.mark.parametrize("rang_jumeau", [1, 3])
def test_p2_r1_jumeau_confirme_malgre_une_panne_plus_loin_etat_inchange(
    monde, monkeypatch, rang_jumeau
):
    """Le jumeau est trouve avant la panne du balayage : ETAT, rien n'est ecrit."""
    nom = monde.deposer()
    inode, mtime = identite(monde, nom)
    monde.poser_compteur(nom, ligne(3, inode, mtime))
    empreinte, extension = nom.split(".")
    os.link(
        monde.boite / nom, monde.quarantaine / f"{empreinte}.{rang_jumeau}.{extension}"
    )
    avant = tout(monde)
    _stat_en_panne(
        monkeypatch,
        lambda chemin, n: chemin == f"{empreinte}.{QUARANTAINES_MAX}.{extension}",
    )
    refus(CodeQuarantaine.ETAT, annuler, monde, Essai(nom, inode, mtime, 3))
    monkeypatch.undo()
    assert tout(monde) == avant


def _fonctions_publiques():
    return sorted(
        (nom, objet)
        for nom, objet in vars(module_quarantaine).items()
        if not nom.startswith("_")
        and inspect.isfunction(objet)
        and objet.__module__ == module_quarantaine.__name__
    )


def test_p2_r5_la_liste_des_fonctions_publiques_n_est_pas_vide():
    noms = {nom for nom, _ in _fonctions_publiques()}
    assert {
        "commencer_essai",
        "solder_essai",
        "annuler_essai",
        "mettre_en_quarantaine",
    } <= noms


def test_p2_r5_chaque_fonction_publique_est_enveloppee_par_borne_l_appelant():
    """Une fonction publique non bornee laisserait `_sans_chemin` toucher
    l'exception que l'appelant traite : chacune porte `_borne_l_appelant`."""
    for nom, objet in _fonctions_publiques():
        assert hasattr(objet, "__wrapped__"), nom
        assert objet.__code__.co_qualname.startswith("_borne_l_appelant."), nom
