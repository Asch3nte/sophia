"""Reprise `sophia-reprendre` (V0-2b2b, SL4b2e) : un vidage, hors du modele.

Contrat : registre sophia-sl4b2.md, « Cadrage SL4b2e ... — contrat » (commande,
codes de sortie, stdout/stderr, « Contrat de tests » 10-22), « Decisions de la
personne (2026-11-13) » (Q1 table 0/1/2/3/4, Q2 attente 5 s) et « Orchestrateur
apres implementeur SL4b2e » (E5 : DISJONCTION -> rapport + 4). La section de
l'implementeur ne sert qu'aux noms, aux messages fixes et au format exact de stdout.

Monde : celui du Lecteur (`test_lecteur_claude_code.Monde`), tout sous `tmp_path`.
`preparer_lecteur` et `vider` sont les vrais ; seule la lecture d'un document est
injectee (`reprise.lecture_pour_vidage` remplace par un faux qui publie la sortie
ou leve), avec `_depot` et `_home` du monde : aucun moteur, aucun `/etc`, aucun
repertoire personnel. Les codes de sortie reels, SIGINT et les flux casses passent
par un sous-processus (`PILOTE`), qui pose les memes injections puis appelle
`reprise.point_d_entree`. Le detenteur d'un verrou est toujours un vrai processus.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import dataclasses
import enum
import errno
import gc
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

from sophia import reprise
from sophia.document import NOM_DOCUMENT
from sophia.essais import Issue
from sophia.lanceur import FICHIER_VERROU, LancementRefuse
from sophia.lecteur_claude_code import CodeLecture, LectureRefusee
from sophia.magasin import nouvelle_reference
from sophia.sortie_claude_code import CodeEnveloppe
from sophia.sortie_lecteur import REFERENCE
from sophia.vidage import CodeVidage, LectureEchouee, Rapport

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lecteur_claude_code import _detenteur, _libre
from test_lecteur_claude_code import monde as _monde_du_lecteur

# Le banc du Lecteur fournit le monde ; reexporte par affectation pour pytest.
monde = _monde_du_lecteur

RACINE_DEPOT = Path(__file__).resolve().parents[1]
DELAI = 30.0  # plafond d'un sous-processus, jamais une attente
BASE_NS = 1_700_000_000_000_000_000
SH = "/bin/sh"

PREFIXE = "sophia-reprendre : "
ARGUMENTS = PREFIXE + "arguments invalides\n"
OCCUPE = PREFIXE + "repertoire du Lecteur occupe, rien n'est fait\n"
INTERROMPU = PREFIXE + "interrompu\n"
VIDAGE_INTERROMPU = PREFIXE + "vidage interrompu, aucun rapport\n"
STDOUT_INDISPONIBLE = PREFIXE + "sortie standard indisponible, rapport non rendu\n"
INEXPRIMABLE = PREFIXE + "rapport inexprimable, non rendu\n"
ARRETE = PREFIXE + "vidage arrete\n"

OPTIONS = (
    "--repertoire-execution",
    "--config-dir",
    "--journal",
    "--repertoire-lecteur",
    "--magasin",
    "--sorties",
    "--quarantaine",
)


def _publier(sorties: Path, nom: str) -> str:
    publie = f"{nom[:64]}.json"
    fd = os.open(sorties / publie, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, b'{"banc":1}')
    finally:
        os.close(fd)
    return publie


class Banc:
    """Le monde du Lecteur pret pour une reprise, et ce que la reprise a appele."""

    def __init__(self, m, monkeypatch):
        self.m = m
        self.monkeypatch = monkeypatch
        self.quarantaine = m.racine / "quarantaine"
        self.quarantaine.mkdir(mode=0o700)
        self.essais = self.quarantaine / "essais"
        self.essais.mkdir(mode=0o700)
        m.magasin.mkdir(mode=0o700)
        m.sorties.mkdir(mode=0o700)
        self.script: dict[str, object] = {}
        self.lus: list[str] = []
        self.preparations: list[dict] = []
        self.vidages: list[dict] = []
        self.fabriques: list[dict] = []
        monkeypatch.setattr(reprise, "_depot", lambda: m.depot)
        monkeypatch.setattr(reprise, "_home", lambda: m.home)
        monkeypatch.setenv("PATH", str(m.outils))
        reel_preparer = reprise.preparer_lecteur
        reel_vider = reprise.vider

        def preparer(*a, **kw):
            self.preparations.append(kw)
            return reel_preparer(*a, **kw)

        def vider(*a, **kw):
            self.vidages.append(kw)
            return reel_vider(*a, **kw)

        def lecture_pour_vidage(preparation, **kw):
            self.fabriques.append(kw)
            return self.lire

        monkeypatch.setattr(reprise, "preparer_lecteur", preparer)
        monkeypatch.setattr(reprise, "vider", vider)
        monkeypatch.setattr(reprise, "lecture_pour_vidage", lecture_pour_vidage)

    # -- lecture injectee -----------------------------------------------------------
    def lire(self, nom):
        self.lus.append(nom)
        action = self.script.get(nom)
        if callable(action) and not isinstance(action, BaseException):
            action = action(nom)
        if isinstance(action, BaseException):
            raise action
        assert action is None, action
        return _publier(self.m.sorties, nom)

    # -- monde ----------------------------------------------------------------------
    def deposer(self, n: int, contenu: bytes = b"document du banc") -> list[str]:
        """`n` documents, du plus ancien au plus recent (dates fixees)."""
        noms = [self.m.deposer(contenu + b" %d\n" % i) for i in range(n)]
        for rang, nom in enumerate(noms):
            ns = BASE_NS + rang * 1_000_000_000
            os.utime(self.m.boite / nom, ns=(ns, ns), follow_symlinks=False)
        return noms

    def valeurs(self) -> dict[str, str]:
        m = self.m
        return {
            "--repertoire-execution": str(m.execution),
            "--config-dir": str(m.config),
            "--journal": str(m.journal),
            "--repertoire-lecteur": str(m.lecteur),
            "--magasin": str(m.magasin),
            "--sorties": str(m.sorties),
            "--quarantaine": str(self.quarantaine),
        }

    def argv(self, **change) -> list[str]:
        valeurs = self.valeurs()
        for cle, valeur in change.items():
            valeurs["--" + cle.replace("_", "-")] = str(valeur)
        return [x for option, valeur in valeurs.items() for x in (option, valeur)]

    def reprendre(self, capfd, argv=None) -> tuple[int, str, str]:
        capfd.readouterr()
        code = reprise.main(self.argv() if argv is None else argv)
        sortie = capfd.readouterr()
        return code, sortie.out, sortie.err

    def compteur(self, nom: str) -> Path:
        return self.essais / nom[:64]

    def rang(self, nom: str) -> int | None:
        if not os.path.lexists(self.compteur(nom)):
            return None
        return int(self.compteur(nom).read_bytes().split()[0])


@pytest.fixture
def banc(monde, monkeypatch):
    return Banc(monde, monkeypatch)


def fds_ouverts() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


def verrou_libre(b: Banc) -> bool:
    return _libre(b.m.lecteur)


def systemique(code=CodeLecture.MOTEUR_ARRETE, detail=None) -> LectureEchouee:
    return LectureEchouee(Issue.SYSTEMIQUE, code, detail)


# --- 10 : arguments -----------------------------------------------------------------


def _cas_d_arguments():
    cas = []
    for option in OPTIONS:
        cas += [
            pytest.param(option, "manquante", id=f"{option}-manquante"),
            pytest.param(option, "repetee", id=f"{option}-repetee"),
            pytest.param(option, "vide", id=f"{option}-vide"),
            pytest.param(option, "relative", id=f"{option}-relative"),
            pytest.param(option, "abregee", id=f"{option}-abregee"),
        ]
    for forme in ("-h", "--help", "positionnel", "inconnue", "aucun"):
        cas.append(pytest.param(None, forme, id=forme))
    return cas


MARQUEUR_ARGV = "marqueur-argv-5e1f"


def _argv_invalide(b: Banc, option, forme) -> list[str]:
    valeurs = b.valeurs()
    argv = [x for o, v in valeurs.items() for x in (o, v)]
    if forme == "manquante":
        i = argv.index(option)
        del argv[i : i + 2]
    elif forme == "repetee":
        argv += [option, valeurs[option]]
    elif forme == "vide":
        argv[argv.index(option) + 1] = ""
    elif forme == "relative":
        argv[argv.index(option) + 1] = f"relatif/{MARQUEUR_ARGV}"
    elif forme == "abregee":
        argv[argv.index(option)] = option[:-3]
    elif forme in ("-h", "--help"):
        argv.append(forme)
    elif forme == "positionnel":
        argv.append(f"/{MARQUEUR_ARGV}")
    elif forme == "inconnue":
        argv += ["--inconnue", f"/{MARQUEUR_ARGV}"]
    else:
        argv = []
    return argv


@pytest.mark.parametrize(("option", "forme"), _cas_d_arguments())
def test_10_arguments_invalides_sortent_a_deux_sans_rien_toucher(
    banc, capfd, option, forme
):
    (nom,) = banc.deposer(1)
    avant = banc.m.arbre(banc.m.racine)
    code, out, err = banc.reprendre(capfd, _argv_invalide(banc, option, forme))
    assert code == reprise.Sortie.ARGUMENTS == 2
    assert out == ""
    assert err == ARGUMENTS
    assert MARQUEUR_ARGV not in err
    assert banc.preparations == [] and banc.lus == []
    assert banc.m.arbre(banc.m.racine) == avant
    assert not (banc.m.lecteur / FICHIER_VERROU).exists()
    assert nom in os.listdir(banc.m.boite)


# --- 11, 12 : vidage au bout, vidage arrete ----------------------------------------


def test_11_boite_videe_rend_zero_et_les_noms_traites(banc, capfd):
    a, b = banc.deposer(2)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    code, out, err = banc.reprendre(capfd)
    assert code == reprise.Sortie.FAIT == 0
    assert out == f"traite {a}\ntraite {b}\ndeja_faits_avant 0\n"
    assert err == ""
    assert sorted(os.listdir(banc.m.sorties)) == sorted(
        [f"{a[:64]}.json", f"{b[:64]}.json"]
    )
    assert banc.lus == [a, b]
    assert os.listdir(banc.essais) == []
    assert verrou_libre(banc)
    assert fds_ouverts() == avant


def test_11_boite_vide_rend_zero_et_seulement_deja_faits_avant(banc, capfd):
    code, out, err = banc.reprendre(capfd)
    assert (code, out, err) == (0, "deja_faits_avant 0\n", "")
    assert verrou_libre(banc)


def test_11_seconde_reprise_compte_les_deja_faits_avant_sans_lire(banc, capfd):
    banc.deposer(2)
    assert banc.reprendre(capfd)[0] == 0
    banc.lus.clear()
    code, out, err = banc.reprendre(capfd)
    assert (code, out, err) == (0, "deja_faits_avant 2\n", "")
    assert banc.lus == []


@pytest.mark.parametrize("avec_detail", [False, True], ids=["sans_detail", "detail"])
def test_12_arret_injecte_rend_quatre_avec_arret_et_non_traites(
    banc, capfd, avec_detail
):
    a, b, c, d = banc.deposer(4)
    if avec_detail:
        refus = systemique(CodeLecture.ENVELOPPE, CodeEnveloppe.TOURS_EPUISES)
        ligne_arret = f"arret {b} systemique enveloppe {CodeEnveloppe.TOURS_EPUISES}"
    else:
        refus = systemique()
        ligne_arret = f"arret {b} systemique moteur_arrete -"
    banc.script[b] = refus
    code, out, err = banc.reprendre(capfd)
    assert code == reprise.Sortie.ARRETE == 4
    assert out == (
        f"traite {a}\ndeja_faits_avant 0\n{ligne_arret}\n"
        f"non_traite {c}\nnon_traite {d}\n"
    )
    assert err == ARRETE
    assert banc.lus == [a, b]
    assert verrou_libre(banc)


def test_12_e5_quarantaine_qui_recoupe_un_lieu_rend_quatre_disjonction(banc, capfd):
    """E5 fige : la disjonction est un arret du vidage, rapporte, code 4."""
    banc.deposer(1)
    argv = banc.argv(quarantaine=banc.m.sorties)
    code, out, err = banc.reprendre(capfd, argv)
    assert code == 4
    assert out == f"deja_faits_avant 0\narret - systemique {CodeVidage.DISJONCTION} -\n"
    assert err == ARRETE
    assert banc.lus == []
    assert verrou_libre(banc)


# --- 13 : verrou du Lecteur tenu tout du long ---------------------------------------


def test_13_l_attente_de_la_reprise_est_cinq_secondes():
    """Decision Q2 de la personne : 5 s, pas 0.1-0.25 s."""
    assert reprise.ATTENTE_VERROU_LECTEUR_S == 5.0


def test_13_verrou_tenu_tout_du_long_rend_trois_borne_sans_rien_faire(
    banc, capfd, monkeypatch
):
    # L'attente est reduite pour le banc ; la valeur de 5 s est gardee a part.
    attente = 0.3
    monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", attente)
    (nom,) = banc.deposer(1)
    journal = banc.m.journal / "journal.jsonl"
    journal_avant = journal.read_bytes()
    with _detenteur(banc.m.lecteur):
        gc.collect()  # voir le commentaire de tete
        avant = fds_ouverts()
        debut = time.monotonic()
        code, out, err = banc.reprendre(capfd)
        duree = time.monotonic() - debut
        assert fds_ouverts() == avant
    assert code == reprise.Sortie.OCCUPE == 3
    assert attente <= duree <= attente + 2.0
    assert (out, err) == ("", OCCUPE)
    assert banc.vidages == [] and banc.lus == []
    assert banc.rang(nom) is None and os.listdir(banc.essais) == []
    assert banc.m.lances() == []
    assert journal.read_bytes() == journal_avant
    assert os.listdir(banc.m.sorties) == []


# --- 14 : preparation refusee -------------------------------------------------------


def _refus_de_preparation(b: Banc, cas, monkeypatch) -> tuple[list[str], str]:
    argv = b.argv()
    if cas == "config_dans_le_depot":
        # Un config dir absent est admis (le lanceur le cree) ; un config dir dans
        # le depot ne l'est jamais (disjonction des chemins).
        argv = _argv_config_dans_le_depot(b)
        return argv, PREFIXE + "preparation refusee (chemins)\n"
    if cas == "moteur_absent":
        vide = b.m.racine / "path-vide"
        vide.mkdir()
        monkeypatch.setenv("PATH", str(vide))
        return argv, PREFIXE + "preparation refusee (moteur_non_lance)\n"
    if cas == "verrou_lien":
        (b.m.lecteur / FICHIER_VERROU).symlink_to(b.m.racine / "ailleurs")
        return argv, PREFIXE + "preparation refusee (verrou)\n"
    if cas == "compte":

        def home():
            raise LancementRefuse(f"home inutilisable : {b.m.racine}")

        monkeypatch.setattr(reprise, "_home", home)
        return argv, PREFIXE + "compte inutilisable\n"
    if cas == "oserror":

        def preparer(*a, **kw):
            raise OSError(errno.EACCES, f"refuse {b.m.racine}", str(b.m.racine))

        monkeypatch.setattr(reprise, "preparer_lecteur", preparer)
        return argv, PREFIXE + "erreur systeme EACCES\n"

    def preparer(*a, **kw):
        raise ValueError(f"valeur {b.m.racine}")

    monkeypatch.setattr(reprise, "preparer_lecteur", preparer)
    return argv, PREFIXE + "refus\n"


@pytest.mark.parametrize(
    "cas",
    [
        "config_dans_le_depot",
        "moteur_absent",
        "verrou_lien",
        "compte",
        "oserror",
        "valeur",
    ],
)
def test_14_preparation_refusee_rend_un_sans_chemin_ni_rapport(
    banc, capfd, monkeypatch, cas
):
    (nom,) = banc.deposer(1)
    argv, attendu = _refus_de_preparation(banc, cas, monkeypatch)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    code, out, err = banc.reprendre(capfd, argv)
    assert code == reprise.Sortie.REFUS == 1
    assert out == ""
    assert err == attendu
    assert str(banc.m.racine) not in err and "/" not in err
    assert banc.vidages == [] and banc.lus == []
    assert banc.rang(nom) is None
    assert fds_ouverts() == avant
    if (banc.m.lecteur / FICHIER_VERROU).is_file():
        assert verrou_libre(banc)


# --- 15 : exception hors refus pendant la lecture -----------------------------------

MARQUEUR_PANNE = "marqueur-panne-91c3"


@pytest.mark.parametrize("ou", ["lire", "fabrique"])
def test_15_exception_hors_refus_rend_un_sans_rapport_essai_annule(
    banc, capfd, monkeypatch, ou
):
    a, b = banc.deposer(2)
    if ou == "lire":
        banc.script[a] = RuntimeError(f"{MARQUEUR_PANNE} {banc.m.racine}")
    else:

        def fabrique(preparation, **kw):
            raise RuntimeError(f"{MARQUEUR_PANNE} {banc.m.racine}")

        monkeypatch.setattr(reprise, "lecture_pour_vidage", fabrique)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    code, out, err = banc.reprendre(capfd)
    assert code == 1
    assert out == ""
    assert err == VIDAGE_INTERROMPU
    assert MARQUEUR_PANNE not in err and "/" not in err
    # L'essai de `a` est annule ; `b` n'est pas touche.
    assert banc.rang(a) is None and banc.rang(b) is None
    assert os.listdir(banc.m.sorties) == []
    assert verrou_libre(banc)
    assert fds_ouverts() == avant


# --- 18 : forme de stdout -----------------------------------------------------------


class CodeBanc(enum.StrEnum):
    UN = "code_un"
    DEUX = "code_deux"


class CodeMajuscule(enum.Enum):
    X = "Code"


class CodeBlanc(enum.Enum):
    X = "a b"


class CodeEntier(enum.Enum):
    X = 7


class CodeSlash(enum.Enum):
    X = "a/b"


def _nom(i: int, extension: str = "pdf") -> str:
    return f"{i:064x}.{extension}"


def _rapport_complet() -> tuple[Rapport, list[str]]:
    n = [_nom(i, "pdf" if i % 2 else "txt") for i in range(1, 20)]
    r1, r2 = nouvelle_reference(), nouvelle_reference()
    rapport = Rapport(
        traites=(n[0], n[1]),
        quarantaines=((n[2], Issue.DOCUMENT), (n[3], None)),
        alterations=((n[4], CodeBanc.UN), (n[5], CodeVidage.DOCUMENT_ABSENT)),
        deja_faits=(n[6], n[7]),
        deja_faits_avant=12,
        ignores=((None, CodeVidage.HORS_GRAMMAIRE), (n[8], CodeVidage.PDF_TROP_GRAND)),
        arret=(
            n[9],
            Issue.SYSTEMIQUE,
            CodeLecture.ENVELOPPE,
            CodeEnveloppe.TOURS_EPUISES,
        ),
        non_traites=(n[10], n[11]),
        non_retires=((n[12], r1), (n[13], r2)),
    )
    lignes = [
        f"traite {n[0]}",
        f"traite {n[1]}",
        f"quarantaine {n[2]} document",
        f"quarantaine {n[3]} -",
        f"alteration {n[4]} code_un",
        f"alteration {n[5]} document_absent",
        f"deja_fait {n[6]}",
        f"deja_fait {n[7]}",
        "deja_faits_avant 12",
        "ignore - hors_grammaire",
        f"ignore {n[8]} pdf_trop_grand",
        f"arret {n[9]} systemique enveloppe {CodeEnveloppe.TOURS_EPUISES.value}",
        f"non_traite {n[10]}",
        f"non_traite {n[11]}",
        f"non_retire {n[12]} {r1}",
        f"non_retire {n[13]} {r2}",
    ]
    return rapport, lignes


def _rendre_rapport(banc, monkeypatch, rapport):
    monkeypatch.setattr(reprise, "vider", lambda *a, **kw: rapport)


def test_18_chaque_type_de_ligne_dans_l_ordre_exact(banc, capfd, monkeypatch):
    rapport, lignes = _rapport_complet()
    _rendre_rapport(banc, monkeypatch, rapport)
    code, out, err = banc.reprendre(capfd)
    assert code == 4  # le rapport porte un arret
    assert out == "\n".join(lignes) + "\n"
    assert err == ARRETE
    assert verrou_libre(banc)


def test_18_sans_arret_les_autres_lignes_rendent_zero(banc, capfd, monkeypatch):
    rapport, lignes = _rapport_complet()
    rapport = dataclasses.replace(rapport, arret=None)
    _rendre_rapport(banc, monkeypatch, rapport)
    code, out, err = banc.reprendre(capfd)
    assert code == 0
    assert out == "\n".join(x for x in lignes if not x.startswith("arret ")) + "\n"
    assert err == ""


_FORMES_DE_LIGNE = [
    re.compile(rf"traite {NOM_DOCUMENT.pattern}"),
    re.compile(rf"quarantaine {NOM_DOCUMENT.pattern} ([a-z0-9_]+|-)"),
    re.compile(rf"alteration {NOM_DOCUMENT.pattern} [a-z0-9_]+"),
    re.compile(rf"deja_fait {NOM_DOCUMENT.pattern}"),
    re.compile(r"deja_faits_avant (0|[1-9][0-9]*)"),
    re.compile(rf"ignore ({NOM_DOCUMENT.pattern}|-) [a-z0-9_]+"),
    re.compile(
        rf"arret ({NOM_DOCUMENT.pattern}|-) [a-z0-9_]+ [a-z0-9_]+ ([a-z0-9_]+|-)"
    ),
    re.compile(rf"non_traite {NOM_DOCUMENT.pattern}"),
    re.compile(rf"non_retire {NOM_DOCUMENT.pattern} {REFERENCE.motif.pattern}"),
]


def _exiger_forme(out: str) -> None:
    assert out.endswith("\n")
    assert out.isascii()
    assert "/" not in out
    lignes = out[:-1].split("\n")
    assert sum(x.startswith("deja_faits_avant ") for x in lignes) == 1
    for ligne in lignes:
        assert any(f.fullmatch(ligne) for f in _FORMES_DE_LIGNE), ligne


def test_18_toute_ligne_du_rapport_complet_est_de_forme_fermee(
    banc, capfd, monkeypatch
):
    rapport, _ = _rapport_complet()
    _rendre_rapport(banc, monkeypatch, rapport)
    _code, out, _err = banc.reprendre(capfd)
    _exiger_forme(out)


MARQUEUR_DOCUMENT = b"FUITE-DOCUMENT-3a7d"


def test_18_vidage_reel_ne_rend_jamais_les_octets_du_document(banc, capfd):
    a, b, c = banc.deposer(3, contenu=MARQUEUR_DOCUMENT)
    banc.script[b] = LectureEchouee(Issue.ALTERATION, CodeBanc.DEUX)
    code, out, err = banc.reprendre(capfd)
    assert code == 0
    _exiger_forme(out)
    assert MARQUEUR_DOCUMENT.decode() not in out + err
    assert out == (
        f"traite {a}\ntraite {c}\nalteration {b} code_deux\ndeja_faits_avant 0\n"
    )


def _inexprimables():
    bon = _nom(1)
    ref = "0" * 32
    return {
        "nom_chemin": Rapport(traites=("../" + bon,)),
        "nom_saut_de_ligne": Rapport(traites=(bon + "\n",)),
        "nom_majuscule": Rapport(traites=(bon.upper(),)),
        "nom_non_str": Rapport(deja_faits=(b"x",)),
        "code_non_enum": Rapport(alterations=((bon, "code_un"),)),
        "code_majuscule": Rapport(alterations=((bon, CodeMajuscule.X),)),
        "code_blanc": Rapport(ignores=((bon, CodeBlanc.X),)),
        "code_entier": Rapport(alterations=((bon, CodeEntier.X),)),
        "code_slash": Rapport(quarantaines=((bon, CodeSlash.X),)),
        "reference": Rapport(non_retires=((bon, ref + "/"),)),
        "reference_courte": Rapport(non_retires=((bon, "0" * 31),)),
        "deja_faits_avant_negatif": Rapport(deja_faits_avant=-1),
        "deja_faits_avant_non_entier": Rapport(deja_faits_avant=1.0),
        "arret_detail": Rapport(
            arret=(bon, Issue.SYSTEMIQUE, CodeBanc.UN, CodeBlanc.X)
        ),
        "arret_nom": Rapport(arret=("x/y", Issue.SYSTEMIQUE, CodeBanc.UN, None)),
        "non_traite": Rapport(
            arret=(bon, Issue.SYSTEMIQUE, CodeBanc.UN, None),
            non_traites=("../etc",),
        ),
    }


@pytest.mark.parametrize("cas", sorted(_inexprimables()))
def test_18_rapport_inexprimable_rien_sur_stdout_et_un(banc, capfd, monkeypatch, cas):
    _rendre_rapport(banc, monkeypatch, _inexprimables()[cas])
    code, out, err = banc.reprendre(capfd)
    assert code == 1
    assert out == ""
    assert err == INEXPRIMABLE
    assert verrou_libre(banc)


# --- 19 : un seul passage -----------------------------------------------------------


@pytest.mark.parametrize("issue", ["fait", "arret", "panne", "occupe"])
def test_19_un_seul_preparer_et_un_seul_vider_par_invocation(
    banc, capfd, monkeypatch, issue
):
    a, b, _c = banc.deposer(3)
    if issue == "arret":
        banc.script[a] = systemique()
    elif issue == "panne":
        banc.script[b] = RuntimeError("panne")
    if issue == "occupe":
        monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", 0.05)
        with _detenteur(banc.m.lecteur):
            code = banc.reprendre(capfd)[0]
        assert code == 3
        assert len(banc.preparations) == 1 and banc.vidages == []
        return
    code = banc.reprendre(capfd)[0]
    assert code == {"fait": 0, "arret": 4, "panne": 1}[issue]
    assert len(banc.preparations) == 1
    assert len(banc.vidages) == 1
    assert len(banc.fabriques) <= 1
    # Aucun document n'est lu deux fois.
    assert len(banc.lus) == len(set(banc.lus))


# --- 20 : mono-fil, N3 --------------------------------------------------------------


def test_20_mono_fil_ni_fil_ni_fork_ni_signal_pendant_main(banc, capfd, monkeypatch):
    _a, b, _c = banc.deposer(3)
    banc.script[b] = LectureEchouee(Issue.DOCUMENT, CodeBanc.UN)
    demarres, forks, signaux, attentes = [], [], [], []
    reel_start = threading.Thread.start
    reel_signal = signal.signal
    reel_waitpid = os.waitpid

    def start(self, *x, **kw):
        demarres.append(self)
        return reel_start(self, *x, **kw)

    def fork(*x, **kw):
        forks.append(x)
        raise AssertionError("fork pendant la reprise")

    def poser_signal(numero, gestionnaire):
        signaux.append(numero)
        return reel_signal(numero, gestionnaire)

    def waitpid(pid, options):
        attentes.append(pid)
        return reel_waitpid(pid, options)

    fils = []
    vrai_lire = banc.lire

    def lire(nom):
        fils.append(threading.get_ident())
        return vrai_lire(nom)

    monkeypatch.setattr(banc, "lire", lire)
    avant_sigchld = signal.getsignal(signal.SIGCHLD)
    avant_sigint = signal.getsignal(signal.SIGINT)
    avant_masque = signal.pthread_sigmask(signal.SIG_BLOCK, set())
    avant_fils = set(threading.enumerate())
    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(os, "fork", fork)
    monkeypatch.setattr(signal, "signal", poser_signal)
    monkeypatch.setattr(os, "waitpid", waitpid)
    code = banc.reprendre(capfd)[0]
    assert code == 0
    assert demarres == [] and forks == [] and signaux == []
    assert -1 not in attentes
    assert signal.getsignal(signal.SIGCHLD) is avant_sigchld
    assert signal.getsignal(signal.SIGINT) is avant_sigint
    assert signal.pthread_sigmask(signal.SIG_BLOCK, set()) == avant_masque
    assert set(threading.enumerate()) == avant_fils
    assert set(fils) == {threading.get_ident()}


# --- 21 : le verrou de Sophia n'empeche pas la reprise -----------------------------


def test_21_verrou_de_sophia_tenu_par_un_tiers_n_empeche_pas(banc, capfd):
    (a,) = banc.deposer(1)
    with _detenteur(banc.m.execution):
        code, out, err = banc.reprendre(capfd)
    assert (code, out, err) == (0, f"traite {a}\ndeja_faits_avant 0\n", "")


# --- 22 : le script ------------------------------------------------------------------


def test_22_le_projet_expose_sophia_reprendre_par_le_point_d_entree():
    from importlib.metadata import entry_points

    projet = tomllib.loads((RACINE_DEPOT / "pyproject.toml").read_text())
    assert projet["project"]["scripts"]["sophia-reprendre"] == (
        "sophia.reprise:point_d_entree"
    )
    (script,) = entry_points(group="console_scripts", name="sophia-reprendre")
    assert script.value == "sophia.reprise:point_d_entree"
    assert script.load() is reprise.point_d_entree


# --- En processus : codes reels, SIGINT, flux casses (11-17) -----------------------

# Memes injections que `Banc`, posees dans le processus avant `point_d_entree` :
# `_depot`, `_home`, l'attente (si donnee) et la lecture. La lecture consigne chaque
# nom lu, puis publie, leve un refus classe, ou s'envoie un vrai SIGINT.
PILOTE = r"""
import json, os, signal, sys, time
from pathlib import Path
from sophia import reprise
from sophia.essais import Issue
from sophia.lecteur_claude_code import CodeLecture
from sophia.vidage import LectureEchouee

cfg = json.loads(os.environ["BANC_REPRISE"])
reprise._depot = lambda: Path(cfg["depot"])
reprise._home = lambda: Path(cfg["home"])
if "attente" in cfg:
    reprise.ATTENTE_VERROU_LECTEUR_S = cfg["attente"]


def lecture_pour_vidage(preparation, **kw):
    def lire(nom):
        with open(cfg["lus"], "a") as f:
            f.write(nom + "\n")
        action = cfg["actions"].get(nom)
        if action == "sigint":
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(10)
            os._exit(99)  # le signal n'a rien interrompu : le banc le verra
        if action == "systemique":
            raise LectureEchouee(Issue.SYSTEMIQUE, CodeLecture.MOTEUR_ARRETE)
        publie = nom[:64] + ".json"
        fd = os.open(
            os.path.join(cfg["sorties"], publie),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        os.write(fd, b'{"banc":1}')
        os.close(fd)
        return publie

    return lire


reprise.lecture_pour_vidage = lecture_pour_vidage
sys.argv[0] = "sophia-reprendre"
reprise.point_d_entree()
"""


def _processus(
    b: Banc,
    argv=None,
    *,
    actions=None,
    attente=None,
    redirections="",
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
):
    cfg = {
        "depot": str(b.m.depot),
        "home": str(b.m.home),
        "sorties": str(b.m.sorties),
        "lus": str(b.m.racine / "lus.txt"),
        "actions": actions or {},
    }
    if attente is not None:
        cfg["attente"] = attente
    commande = [
        SH,
        "-c",
        'exec "$@"' + redirections,
        "sh",
        sys.executable,
        "-I",
        "-c",
        PILOTE,
        *(b.argv() if argv is None else argv),
    ]
    return subprocess.run(
        commande,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        timeout=DELAI,
        cwd=b.m.racine,
        env={
            "PATH": str(b.m.outils),
            "LANG": "C.UTF-8",
            "HOME": str(b.m.racine),
            "BANC_REPRISE": json.dumps(cfg),
        },
        check=False,
    )


def _argv_config_dans_le_depot(b: Banc) -> list[str]:
    return b.argv(config_dir=b.m.depot / "config")


def _lus(b: Banc) -> list[str]:
    fichier = b.m.racine / "lus.txt"
    return fichier.read_text().split() if fichier.exists() else []


def _sans_trace(err: bytes) -> None:
    for fragment in (b"Traceback", b"Exception ignored", b"KeyboardInterrupt"):
        assert fragment not in err, fragment


def test_codes_reels_fait_zero(banc):
    a, b = banc.deposer(2)
    fini = _processus(banc)
    assert fini.returncode == 0, fini.stderr
    assert fini.stdout == f"traite {a}\ntraite {b}\ndeja_faits_avant 0\n".encode()
    assert fini.stderr == b""
    assert verrou_libre(banc)


def test_codes_reels_arrete_quatre(banc):
    a, b = banc.deposer(2)
    fini = _processus(banc, actions={a: "systemique"})
    assert fini.returncode == 4, fini.stderr
    assert (
        fini.stdout
        == (
            f"deja_faits_avant 0\narret {a} systemique moteur_arrete -\nnon_traite {b}\n"
        ).encode()
    )
    assert fini.stderr.decode() == ARRETE


def test_codes_reels_arguments_deux(banc):
    fini = _processus(banc, [*banc.argv(), "en_trop"])
    assert (fini.returncode, fini.stdout, fini.stderr.decode()) == (2, b"", ARGUMENTS)


def test_codes_reels_refus_un(banc):
    fini = _processus(banc, _argv_config_dans_le_depot(banc))
    assert fini.returncode == 1
    assert fini.stdout == b""
    assert fini.stderr.decode() == PREFIXE + "preparation refusee (chemins)\n"


def test_13_en_processus_verrou_tenu_rend_trois(banc):
    (nom,) = banc.deposer(1)
    with _detenteur(banc.m.lecteur):
        fini = _processus(banc, attente=0.2)
    assert fini.returncode == 3, fini.stderr
    assert fini.stdout == b""
    assert fini.stderr.decode() == OCCUPE
    assert _lus(banc) == [] and banc.rang(nom) is None


def test_16_sigint_reel_pendant_la_lecture_rend_un_essai_compte(banc):
    a, b = banc.deposer(2)
    fini = _processus(banc, actions={a: "sigint"})
    assert fini.returncode == 1, (fini.returncode, fini.stderr)
    assert fini.stdout == b""
    assert fini.stderr.decode() == INTERROMPU
    _sans_trace(fini.stderr)
    # B7 : une interruption laisse l'essai compte, sans annulation.
    assert _lus(banc) == [a]
    assert banc.rang(a) == 1 and banc.rang(b) is None
    assert os.listdir(banc.m.sorties) == []
    assert verrou_libre(banc)


def _flux_casse(etat, pile):
    if etat == "tube_rompu":
        lecture, ecriture = os.pipe()
        os.close(lecture)
        pile.append(ecriture)
        return ecriture, ""
    if etat == "plein":
        if not os.path.exists("/dev/full"):
            pytest.skip("/dev/full absent")
        descripteur = os.open("/dev/full", os.O_WRONLY)
        pile.append(descripteur)
        return descripteur, ""
    return None, " >&-"


@pytest.mark.parametrize("etat", ["ferme", "tube_rompu", "plein"])
def test_17_stdout_indisponible_rend_un_message_fixe_jamais_120(banc, etat):
    (a,) = banc.deposer(1)
    pile: list[int] = []
    try:
        sortie, redirections = _flux_casse(etat, pile)
        fini = _processus(banc, stdout=sortie, redirections=redirections)
    finally:
        for descripteur in pile:
            os.close(descripteur)
    assert fini.returncode == 1, (fini.returncode, fini.stderr)
    assert fini.stderr.decode() == STDOUT_INDISPONIBLE
    _sans_trace(fini.stderr)
    # Le vidage est fait : seul le rapport n'est pas rendu.
    assert os.listdir(banc.m.sorties) == [f"{a[:64]}.json"]
    assert verrou_libre(banc)


@pytest.mark.parametrize("etat", ["ferme", "tube_rompu", "plein"])
@pytest.mark.parametrize("issue", ["fait", "arrete", "arguments", "refus", "occupe"])
def test_17_stderr_indisponible_ne_change_pas_le_code(banc, issue, etat):
    argv = banc.argv()
    attendu = {"fait": 0, "arrete": 4, "arguments": 2, "refus": 1, "occupe": 3}[issue]
    (nom,) = banc.deposer(1)
    actions = {nom: "systemique"} if issue == "arrete" else {}
    if issue == "arguments":
        argv = [*argv, "en_trop"]
    elif issue == "refus":
        argv = _argv_config_dans_le_depot(banc)
    pile: list[int] = []
    try:
        erreur, redirections = _flux_casse(etat, pile)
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
    assert fini.returncode == attendu
    rapport = {
        "fait": f"traite {nom}\ndeja_faits_avant 0\n",
        "arrete": f"deja_faits_avant 0\narret {nom} systemique moteur_arrete -\n",
    }
    assert fini.stdout == rapport.get(issue, "").encode()


# --- T6 (R3) : l'echange des deux --repertoire-execution -----------------------------
# `sophia-deposer --repertoire-execution` designe le repertoire du Lecteur ; ici
# `--repertoire-execution` est celui de Sophia. Un operateur qui transpose la
# convention de deposer echange les deux : le code est fige, jamais un vidage.


@pytest.mark.parametrize("boite", ["avec_boite_entree", "sans_boite_entree"])
def test_t6_echange_des_deux_repertoires_d_execution(banc, capfd, boite):
    (nom,) = banc.deposer(1)
    execution = banc.m.execution
    execution.mkdir(mode=0o700, exist_ok=True)
    if boite == "avec_boite_entree":
        (execution / "boite_entree").mkdir(mode=0o700, exist_ok=True)
    argv = banc.argv(repertoire_execution=banc.m.lecteur, repertoire_lecteur=execution)
    code, out, err = banc.reprendre(capfd, argv)
    assert code == reprise.Sortie.REFUS == 1
    assert out == ""
    assert err == PREFIXE + "preparation refusee (chemins)\n"
    assert str(banc.m.racine) not in err
    assert banc.vidages == [] and banc.lus == []
    assert banc.rang(nom) is None
    assert os.listdir(banc.m.sorties) == []


# --- T1 a T4 : correctifs K1 a K4 (relectures normales SL4b2e) ------------------------

ERREUR_SYSTEME_EIO = PREFIXE + "erreur systeme EIO\n"
INTERROMPU_RAPPORT = PREFIXE + "interrompu, rapport peut-etre rendu\n"


def _fermeture_qui_leve(banc, monkeypatch, errno_=errno.EIO):
    """`os.close` du verrou de la reprise : ferme pour de bon (aucune fuite), puis leve."""
    verrous: list[int] = []
    reel_close = os.close
    reel_preparer = reprise.preparer_lecteur

    def preparer(*a, **kw):
        preparation = reel_preparer(*a, **kw)
        verrous.append(preparation.verrou)
        return preparation

    def close(fd):
        reel_close(fd)
        if verrous and fd == verrous[0]:
            raise OSError(errno_, f"fermeture refusee {banc.m.racine}")

    monkeypatch.setattr(reprise, "preparer_lecteur", preparer)
    monkeypatch.setattr(os, "close", close)
    return verrous


@pytest.mark.parametrize("arret", [False, True], ids=["fait", "arret"])
def test_t1_fermeture_du_verrou_qui_leve_ne_perd_ni_le_rapport_ni_le_code(
    banc, capfd, monkeypatch, arret
):
    # K1 : l'echec de os.close(verrou) apres le vidage n'ecrase pas le code.
    a, b = banc.deposer(2)
    if arret:
        banc.script[a] = systemique()
    verrous = _fermeture_qui_leve(banc, monkeypatch)
    code, out, err = banc.reprendre(capfd)
    assert len(verrous) == 1
    if arret:
        assert code == 4
        assert (
            out
            == f"deja_faits_avant 0\narret {a} systemique moteur_arrete -\nnon_traite {b}\n"
        )
        assert err == ARRETE
    else:
        assert code == 0
        assert out == f"traite {a}\ntraite {b}\ndeja_faits_avant 0\n"
        assert err == ""
    assert str(banc.m.racine) not in err


def test_t2_keyboard_interrupt_pendant_l_ecriture_du_rapport_est_interrompu(
    banc, capfd, monkeypatch
):
    (a,) = banc.deposer(1)

    def annoncer(texte):
        raise KeyboardInterrupt

    monkeypatch.setattr(reprise, "_annoncer", annoncer)
    code, out, err = banc.reprendre(capfd)
    assert code == 1
    assert out == ""
    assert err == INTERROMPU_RAPPORT
    assert "sortie standard" not in err
    assert "non rendu" not in err
    # Le vidage est fait : seul le rapport n'est pas rendu.
    assert os.listdir(banc.m.sorties) == [f"{a[:64]}.json"]
    assert verrou_libre(banc)


def test_j_interruption_apres_ecriture_complete_du_rapport_dit_peut_etre_rendu(
    banc, capfd, monkeypatch
):
    banc.deposer(1)
    reel = os.write

    def ecrire(fd, donnees):
        n = reel(fd, donnees)
        if fd == 1:
            assert n == len(donnees)
            raise KeyboardInterrupt
        return n

    monkeypatch.setattr(os, "write", ecrire)
    code, out, err = banc.reprendre(capfd)
    monkeypatch.setattr(os, "write", reel)
    assert code == 1
    assert out.startswith("traite ")
    assert err == INTERROMPU_RAPPORT


def test_t2_system_exit_pendant_l_ecriture_du_rapport_est_interrompu(
    banc, capfd, monkeypatch
):
    banc.deposer(1)

    def annoncer(texte):
        raise SystemExit(0)

    monkeypatch.setattr(reprise, "_annoncer", annoncer)
    code, _out, err = banc.reprendre(capfd)
    assert code == 1
    assert err == INTERROMPU_RAPPORT


def test_t2_ecriture_courte_puis_epipe_rend_un_et_stdout_non_fiable(
    banc, capfd, monkeypatch
):
    (a,) = banc.deposer(1)
    reel_write = os.write
    appels: list[int] = []

    def ecrire(fd, donnees):
        if fd != 1:
            return reel_write(fd, donnees)
        appels.append(len(donnees))
        if len(appels) == 1:
            return reel_write(1, bytes(donnees)[:3])
        raise BrokenPipeError(errno.EPIPE, "tube rompu")

    monkeypatch.setattr(os, "write", ecrire)
    code, out, err = banc.reprendre(capfd)
    assert code == 1
    assert out == "tra"  # tronque : le code 1 dit de ne pas se fier a stdout
    assert err == STDOUT_INDISPONIBLE
    assert len(appels) == 2
    assert os.listdir(banc.m.sorties) == [f"{a[:64]}.json"]
    assert verrou_libre(banc)


def _pannes_du_vidage():
    return {
        "lecture_refusee": (
            lambda b: LectureRefusee(CodeLecture.MOTEUR_ARRETE),
            PREFIXE + "vidage refuse (moteur_arrete)\n",
        ),
        "oserror": (
            lambda b: OSError(errno.EIO, f"disque {b.m.racine}", str(b.m.racine)),
            ERREUR_SYSTEME_EIO,
        ),
        "oserror_sans_errno": (
            lambda b: OSError(f"texte {b.m.racine}"),
            PREFIXE + "erreur systeme ?\n",
        ),
        "autre": (
            lambda b: RuntimeError(f"{MARQUEUR_PANNE} {b.m.racine}"),
            VIDAGE_INTERROMPU,
        ),
    }


@pytest.mark.parametrize("ou", ["lire", "fabrique"])
@pytest.mark.parametrize("cas", sorted(_pannes_du_vidage()))
def test_t3_panne_pendant_le_vidage_libelle_par_nature_code_un_sans_chemin(
    banc, capfd, monkeypatch, cas, ou
):
    fabrique_erreur, attendu = _pannes_du_vidage()[cas]
    a, _b = banc.deposer(2)
    erreur = fabrique_erreur(banc)
    if ou == "lire":
        banc.script[a] = erreur
    else:

        def fabrique(preparation, **kw):
            raise erreur

        monkeypatch.setattr(reprise, "lecture_pour_vidage", fabrique)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    code, out, err = banc.reprendre(capfd)
    assert code == 1
    assert out == ""
    assert err == attendu
    assert str(banc.m.racine) not in err and MARQUEUR_PANNE not in err
    assert os.listdir(banc.m.sorties) == []
    assert verrou_libre(banc)
    assert fds_ouverts() == avant


@pytest.mark.parametrize(
    "erreur",
    [TypeError, KeyError, AttributeError, RuntimeError, ZeroDivisionError],
    ids=lambda e: e.__name__,
)
def test_t4_exception_inattendue_de_preparer_lecteur_est_un_seul_libelle_refus(
    banc, capfd, monkeypatch, erreur
):
    (nom,) = banc.deposer(1)

    def preparer(*a, **kw):
        raise erreur(f"{MARQUEUR_PANNE} {banc.m.racine}")

    monkeypatch.setattr(reprise, "preparer_lecteur", preparer)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    code, out, err = banc.reprendre(capfd)
    assert code == 1
    assert out == ""
    assert err == PREFIXE + "refus\n"
    assert MARQUEUR_PANNE not in err and str(banc.m.racine) not in err
    assert banc.vidages == [] and banc.lus == []
    assert banc.rang(nom) is None
    assert fds_ouverts() == avant


# --- A1 (passe adverse 1/3, P1-1) : aucune ecriture sur un flux herite verrou tenu (voies synchrones) ---
#
# Contrat : tant que la reprise tient le verrou du Lecteur (rl), rien ne part sur
# stdout ni stderr, sur les voies synchrones (succes, refus, pannes, exceptions levees
# par le vidage ou la lecture). Un flux qui bloque (terminal suspendu par Ctrl-S,
# tube plein) garderait sinon rl indefiniment, et `sophia` serait refuse.
# Residuel NON couvert, accepte (registre sophia-sl4b2, decision apres passe 2/3) :
# KeyboardInterrupt asynchrone avant le try ou dans le finally avant os.close
# (reprise.py:233-237), et entre prendre_verrou et le try de _revalider : 'interrompu'
# part alors verrou tenu, jusqu'a la sortie du processus.


class _Guet(io.TextIOBase):
    """Flux texte qui note, a chaque ecriture, si le verrou est libre a cet instant."""

    def __init__(self, canal, libre, vus):
        self._canal = canal
        self._libre = libre
        self._vus = vus

    def writable(self):
        return True

    def write(self, s):
        self._vus.append((self._canal, s, self._libre()))
        return len(s)

    def flush(self):
        pass


def _rl_libre(b: Banc) -> bool:
    """Le verrou du Lecteur peut etre pris par un autre : la question du contrat.

    Sans fichier verrou regulier (absent, ou lien refuse), personne ne le tient.
    """
    chemin = b.m.lecteur / FICHIER_VERROU
    if chemin.is_symlink() or not chemin.is_file():
        return True
    return _libre(b.m.lecteur)


def _aucun_descripteur_sur_le_verrou(b: Banc) -> bool:
    """Ce processus n'a aucun descripteur ouvert sur le fichier verrou (cas 3 : un
    tiers tient rl, `_rl_libre` serait faux sans rien dire de la reprise)."""
    cible = os.path.realpath(b.m.lecteur / FICHIER_VERROU)
    for fd in os.listdir("/proc/self/fd"):
        try:
            if os.readlink(f"/proc/self/fd/{fd}") == cible:
                return False
        except OSError:
            continue
    return True


def _guetter(b: Banc, monkeypatch, libre=None) -> list[tuple[str, str, bool]]:
    """stdout, stderr et `os.write` sur 1 et 2 remplaces par des guetteurs : chaque
    ecriture est notee (canal, texte, verrou libre au moment ou elle part)."""
    libre = libre or (lambda: _rl_libre(b))
    vus: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(sys, "stderr", _Guet("err", libre, vus))
    monkeypatch.setattr(sys, "stdout", _Guet("out", libre, vus))
    reel = os.write

    def ecrire(fd, donnees):
        if fd in (1, 2):
            canal = "out" if fd == 1 else "err"
            vus.append((canal, bytes(donnees).decode(), libre()))
            return len(donnees)
        return reel(fd, donnees)

    monkeypatch.setattr(os, "write", ecrire)
    return vus


def _texte(vus, canal) -> str:
    return "".join(s for c, s, _ in vus if c == canal)


def _issues_du_vidage_a1():
    pannes = _pannes_du_vidage()
    return {
        "lecture_refusee": pannes["lecture_refusee"],
        "oserror": pannes["oserror"],
        "autre": pannes["autre"],
        "keyboard_interrupt": (lambda b: KeyboardInterrupt(), INTERROMPU),
    }


@pytest.mark.parametrize("ou", ["lire", "fabrique"])
@pytest.mark.parametrize("cas", sorted(_issues_du_vidage_a1()))
def test_a1_panne_du_vidage_n_ecrit_qu_apres_avoir_relache_le_verrou(
    banc, monkeypatch, cas, ou
):
    fabrique_erreur, attendu = _issues_du_vidage_a1()[cas]
    a, _b = banc.deposer(2)
    erreur = fabrique_erreur(banc)
    if ou == "lire":
        banc.script[a] = erreur
    else:

        def fabrique(preparation, **kw):
            raise erreur

        monkeypatch.setattr(reprise, "lecture_pour_vidage", fabrique)
    vus = _guetter(banc, monkeypatch)
    code = reprise.main(banc.argv())
    assert code == 1
    assert _texte(vus, "err") == attendu
    assert _texte(vus, "out") == ""
    assert [libre for _, _, libre in vus] == [True] * len(vus), vus


@pytest.mark.parametrize("issue", ["succes", "arret"])
def test_a1_rapport_et_message_d_arret_partent_verrou_relache(banc, monkeypatch, issue):
    a, b = banc.deposer(2)
    if issue == "arret":
        banc.script[a] = systemique()
        attendu = (
            4,
            f"deja_faits_avant 0\narret {a} systemique moteur_arrete -\nnon_traite {b}\n",
            ARRETE,
        )
    else:
        attendu = (0, f"traite {a}\ntraite {b}\ndeja_faits_avant 0\n", "")
    vus = _guetter(banc, monkeypatch)
    code = reprise.main(banc.argv())
    assert (code, _texte(vus, "out"), _texte(vus, "err")) == attendu
    assert [libre for _, _, libre in vus] == [True] * len(vus), vus


@pytest.mark.parametrize(
    "cas",
    [
        "config_dans_le_depot",
        "moteur_absent",
        "verrou_lien",
        "compte",
        "oserror",
        "valeur",
    ],
)
def test_a1_refus_de_preparation_n_ecrit_pas_verrou_tenu(banc, monkeypatch, cas):
    banc.deposer(1)
    argv, attendu = _refus_de_preparation(banc, cas, monkeypatch)
    vus = _guetter(banc, monkeypatch)
    code = reprise.main(argv)
    assert code == 1
    assert _texte(vus, "err") == attendu
    assert [libre for _, _, libre in vus] == [True] * len(vus), vus


def test_a1_occupe_n_ecrit_sans_aucun_descripteur_sur_le_verrou(banc, monkeypatch):
    monkeypatch.setattr(reprise, "ATTENTE_VERROU_LECTEUR_S", 0.3)
    banc.deposer(1)
    with _detenteur(banc.m.lecteur):
        vus = _guetter(
            banc, monkeypatch, libre=lambda: _aucun_descripteur_sur_le_verrou(banc)
        )
        code = reprise.main(banc.argv())
    assert code == 3
    assert _texte(vus, "err") == OCCUPE
    assert [libre for _, _, libre in vus] == [True] * len(vus), vus


GUET_A1_S = 10.0  # borne du guet, jamais atteinte quand le contrat tient


def _tube_plein() -> tuple[int, int]:
    """Un tube dont l'extremite d'ecriture, rendue bloquante, est pleine."""
    r, w = os.pipe()
    os.set_blocking(w, False)
    for taille in (65536, 1):
        try:
            while True:
                os.write(w, b"x" * taille)
        except BlockingIOError:
            pass
    os.set_blocking(w, True)
    return r, w


def test_a1_stderr_plein_en_processus_le_verrou_tombe_avant_l_ecriture(banc):
    """Repro P1-1 (test_b du relecteur) : la reprise, bloquee sur un stderr plein
    apres un vidage en panne, ne tient plus rl ; tube vide, elle sort a 1."""
    (a,) = banc.deposer(1)
    pilote = PILOTE.replace(
        '        publie = nom[:64] + ".json"',
        '        if action == "panne":\n'
        '            raise OSError(5, "panne")\n'
        '        publie = nom[:64] + ".json"',
    )
    assert pilote != PILOTE
    cfg = {
        "depot": str(banc.m.depot),
        "home": str(banc.m.home),
        "sorties": str(banc.m.sorties),
        "lus": str(banc.m.racine / "lus.txt"),
        "actions": {a: "panne"},
    }
    r, w = _tube_plein()
    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", pilote, *banc.argv()],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=w,
            cwd=banc.m.racine,
            env={
                "PATH": str(banc.m.outils),
                "LANG": "C.UTF-8",
                "HOME": str(banc.m.racine),
                "BANC_REPRISE": json.dumps(cfg),
            },
        )
        os.close(w)
        w = -1
        # Guet borne : rl libre alors que la reprise, qui a lu `a` (rl pris), vit
        # encore, donc attend sur son stderr plein.
        libre_pendant_le_blocage = False
        limite = time.monotonic() + GUET_A1_S
        while time.monotonic() < limite:
            if a in _lus(banc):
                if proc.poll() is not None:
                    break
                if verrou_libre(banc):
                    libre_pendant_le_blocage = proc.poll() is None
                    break
            time.sleep(0.02)
        # Vider le tube : la reprise finit.
        os.set_blocking(r, False)
        fin_err = b""
        limite = time.monotonic() + DELAI
        while time.monotonic() < limite:
            try:
                bloc = os.read(r, 65536)
            except BlockingIOError:
                time.sleep(0.01)
                continue
            if not bloc:
                break
            fin_err = (fin_err + bloc)[-4096:]
        rc = proc.wait(DELAI)
        out = proc.stdout.read()
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait(DELAI)
            proc.stdout.close()
        os.close(r)
        if w >= 0:
            os.close(w)
    assert libre_pendant_le_blocage, "rl tenu pendant l'ecriture bloquee sur stderr"
    assert rc == 1
    assert out == b""
    assert fin_err.endswith(ERREUR_SYSTEME_EIO.encode()), fin_err[-200:]
    _sans_trace(fin_err)
    assert verrou_libre(banc)


# --- Frontiere UTF-8 (lot « restes V0-3e2 », bancs boite noire 1, 2, 4, 5) ----------


def _moteur_appele(b: Banc) -> bool:
    return b.m.appels() != []


# Contrat R-b (lot Residus, SF2) : le refus dit ce qui ne s'encode pas
# (`lanceur.DetailEncodage`), jamais la valeur ni le nom de la variable.
@pytest.mark.parametrize(
    ("variables", "detail"),
    [
        ({"LC_ALL": "C.UTF-8", "LC_TIME": "fr_BE"}, "locale"),
        ({"HOME": "/h\udcff"}, "valeur"),
        ({"LC_\udcff": "fr"}, "nom"),
    ],
    ids=["locale-sans-utf8", "home-octet-invalide", "nom-octet-invalide"],
)
def test_non_utf8_transmis_au_moteur_est_refuse_un_sans_verrou_ni_moteur(
    banc, capfd, monkeypatch, variables, detail
):
    (nom,) = banc.deposer(1)
    for cle, valeur in variables.items():
        monkeypatch.setenv(cle, valeur)
    code, out, err = banc.reprendre(capfd)
    attendu = PREFIXE + f"preparation refusee (encodage {detail})\n"
    assert (code, out, err) == (1, "", attendu)
    assert not list(banc.m.racine.rglob(FICHIER_VERROU))
    assert not _moteur_appele(banc)
    assert banc.vidages == [] and banc.lus == []
    assert banc.rang(nom) is None


def test_sf2_un_interpreteur_non_utf8_est_refuse_encodage_interpreteur_sans_verrou(
    banc, capfd, monkeypatch
):
    (nom,) = banc.deposer(1)
    monkeypatch.setattr(sys, "executable", "/opt/py\udcff/bin/python")
    code, out, err = banc.reprendre(capfd)
    attendu = PREFIXE + "preparation refusee (encodage interpreteur)\n"
    assert (code, out, err) == (1, "", attendu)
    assert not list(banc.m.racine.rglob(FICHIER_VERROU))
    assert not _moteur_appele(banc)
    assert banc.vidages == [] and banc.lus == []
    assert banc.rang(nom) is None


@pytest.mark.parametrize("locale", ["C", "POSIX", "", "fr_BE.UTF-8", "fr_BE.utf8"])
def test_les_locales_utf8_ou_neutres_ne_bloquent_pas_la_reprise(
    banc, capfd, monkeypatch, locale
):
    (nom,) = banc.deposer(1)
    monkeypatch.setenv("LC_ALL", locale)
    code, out, err = banc.reprendre(capfd)
    assert (code, err) == (0, "")
    assert f"traite {nom}\n" in out


def _sous_locale_iso(tmp_path, module: str, args: list, env_extra: dict | None = None):
    """Le module lance pour de vrai sous `LC_ALL=fr_BE.iso88591`. Sous-processus, car
    l'encodage des fichiers se decide au demarrage de l'interpreteur."""
    env = {"PATH": "/nonexistent", "HOME": str(tmp_path), "LC_ALL": "fr_BE.iso88591"}
    env.update(env_extra or {})
    # `-I` ignore PYTHON* (donc `PYTHONUTF8=0`) : avec `env_extra`, `-s -P` isole
    # autant (ni site utilisateur, ni repertoire courant sur le chemin) sans l'ignorer.
    isolement = ["-s", "-P"] if env_extra else ["-I"]
    return subprocess.run(
        [sys.executable, *isolement, "-m", module, *args],
        capture_output=True,
        timeout=DELAI,
        cwd=tmp_path,
        env=env,
        check=False,
    )


def _locale_iso_presente() -> bool:
    # Chemin absolu : le banc remplace PATH par le dossier du faux moteur.
    try:
        fini = subprocess.run(
            ["/usr/bin/locale", "-a"], capture_output=True, text=True, check=False
        )
    except OSError:
        return False
    return "fr_BE.iso88591" in fini.stdout.split()


# Sans aucune locale installee (CI ubuntu-latest) : encodage des fichiers ascii.
ENV_ENCODAGE_ASCII = {
    "LC_ALL": "C",
    "PYTHONUTF8": "0",
    "PYTHONCOERCECLOCALE": "0",
}


@pytest.mark.parametrize(
    "args", [[], ["--option-inconnue"]], ids=["sans-args", "invalides"]
)
def test_encodage_ascii_sans_locale_installee_est_refuse_un_par_reprendre(banc, args):
    avant = banc.m.arbre(banc.m.racine)
    fini = _sous_locale_iso(banc.m.racine, "sophia.reprise", args, ENV_ENCODAGE_ASCII)
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert (
        fini.stderr == b"sophia-reprendre : encodage des fichiers non UTF-8 (locale)\n"
    )
    assert banc.m.arbre(banc.m.racine) == avant


@pytest.mark.parametrize(
    "args", [[], ["--option-inconnue"]], ids=["sans-args", "invalides"]
)
def test_encodage_des_fichiers_non_utf8_est_refuse_un_et_non_deux(banc, args):
    if not _locale_iso_presente():
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")
    avant = banc.m.arbre(banc.m.racine)
    fini = _sous_locale_iso(banc.m.racine, "sophia.reprise", args)
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert (
        fini.stderr == b"sophia-reprendre : encodage des fichiers non UTF-8 (locale)\n"
    )
    assert banc.m.arbre(banc.m.racine) == avant


def test_encodage_des_fichiers_non_utf8_avec_arguments_valides_ne_lit_rien(banc):
    if not _locale_iso_presente():
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")
    banc.deposer(1)
    avant = banc.m.arbre(banc.m.racine)
    fini = _sous_locale_iso(banc.m.racine, "sophia.reprise", banc.argv())
    assert (fini.returncode, fini.stdout) == (1, b"")
    assert (
        fini.stderr == b"sophia-reprendre : encodage des fichiers non UTF-8 (locale)\n"
    )
    assert banc.m.arbre(banc.m.racine) == avant
    assert not list(banc.m.racine.rglob(FICHIER_VERROU))
