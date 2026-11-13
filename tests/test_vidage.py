"""Vidage de la boite d'entree (V0-2b2b, SL4b2d).

Contrat : registre sophia-sl4b2.md, « # SL4b2d Vidage » : resume du cadrage
expert-domaine (table issue -> solde, arret, remontee), decisions V1-V8 de la
personne, ecarts acceptes par l'orchestrateur (`arret` a quatre elements). La
section de l'implementeur ne sert qu'a savoir quoi appeler et ou injecter.

La lecture est injectee (`lire`) : un faux qui publie la sortie sur un succes et
leve `LectureEchouee` sur un refus classe. Tout vit sous `tmp_path` : le verrou est
celui du lanceur sur un repertoire jetable ; rien ne touche au repertoire personnel
ni au reseau. Le banc d'identite (B9 par montage) tourne dans un espace de noms
utilisateur jetable (`unshare -rm`), sous `tmp_path` lui aussi.
"""

import enum
import errno
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import FrozenInstanceError, dataclass, fields
from pathlib import Path

import pytest

from sophia import vidage as module_vidage
from sophia.document import NOM_DOCUMENT, TAILLE_MAX_PDF
from sophia.essais import Issue
from sophia.lanceur import prendre_verrou
from sophia.magasin import CodePublication, nouvelle_reference
from sophia.quarantaine import ESSAIS_MAX, CodeQuarantaine, Essai
from sophia.sortie_lecteur import REFERENCE
from sophia.vidage import CodeVidage, LectureEchouee, Rapport, vider

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_quarantaine import (
    CANARI,
    Injecteur,
    Monde,
    _creer,
    _interrompu_apres_lien,
    _prive,
    epuiser,
    horloge,
    identite,
    liberer,
    ligne,
    lire_fiche,
    photo,
    verifier_quarantaine_finale,
)

SRC = Path(__file__).resolve().parents[1] / "src"
LIEUX = ("lecteur", "execution", "magasin", "sorties", "journal", "config", "depot")
LIEUX += ("home",)
BASE_NS = 1_700_000_000_000_000_000


class CodeBanc(enum.StrEnum):
    """Codes fermes du banc : le vidage est neutre, il ne connait pas ceux du moteur."""

    REFUS = "refus_banc"
    SOUS_TYPE = "sous_type_banc"


# --- Montage -------------------------------------------------------------------


@dataclass
class MondeVidage(Monde):
    execution: Path | None = None
    magasin: Path | None = None
    sorties: Path | None = None
    journal: Path | None = None
    config: Path | None = None
    depot: Path | None = None
    home: Path | None = None

    def lieux(self) -> dict[str, Path]:
        return {
            "lecteur": self.lecteur,
            "quarantaine": self.quarantaine,
            "execution": self.execution,
            "magasin": self.magasin,
            "sorties": self.sorties,
            "journal": self.journal,
            "config": self.config,
            "depot": self.depot,
            "home": self.home,
        }

    def dater(self, nom: str, ns: int) -> None:
        os.utime(self.boite / nom, ns=(ns, ns), follow_symlinks=False)

    def deposer_dans_l_ordre(self, n: int) -> list[str]:
        """`n` documents, du plus ancien au plus recent (dates fixees)."""
        noms = [self.deposer() for _ in range(n)]
        for rang, nom in enumerate(noms):
            self.dater(nom, BASE_NS + rang * 1_000_000_000)
        return noms

    def rang(self, nom: str) -> int | None:
        chemin = self.compteur(nom)
        if not os.path.lexists(chemin):
            return None
        return int(chemin.read_bytes().split()[0])

    def publiee(self, nom: str) -> Path:
        return self.sorties / f"{nom[:64]}.json"


def fabriquer_vidage(racine: Path, *, verrou: bool = True) -> MondeVidage:
    racine.mkdir(parents=True, exist_ok=True)
    srv = racine / "srv"
    srv.mkdir()
    lecteur = srv / "lecteur"
    descripteur = prendre_verrou(lecteur) if verrou else -1
    if not verrou:
        _prive(lecteur)
    boite = _prive(lecteur / "boite_entree")
    quarantaine = _prive(racine / "quarantaine")
    essais = _prive(quarantaine / "essais")
    depot = racine / "depot"
    home = racine / "maison"
    depot.mkdir()
    home.mkdir()
    return MondeVidage(
        racine,
        lecteur,
        boite,
        quarantaine,
        essais,
        descripteur,
        execution=_prive(srv / "run"),
        magasin=_prive(srv / "magasin"),
        sorties=_prive(srv / "sorties"),
        journal=_prive(srv / "journal"),
        config=_prive(srv / "config"),
        depot=depot,
        home=home,
    )


@pytest.fixture
def vm(tmp_path):
    m = fabriquer_vidage(tmp_path / "v")
    yield m
    liberer(m)


class Lecture:
    """Lecture injectee. Par nom : `None` (succes, la sortie est publiee), une
    `Issue` (`LectureEchouee` avec `CodeBanc.REFUS`), une exception a lever, ou un
    appelable `(nom) -> action` joue d'abord (une course, un geste du banc)."""

    def __init__(self, m: MondeVidage, script=None, defaut=None):
        self.m = m
        self.script = dict(script or {})
        self.defaut = defaut
        self.appels: list[str] = []
        self.fils: list[int] = []

    def __call__(self, nom):
        self.appels.append(nom)
        self.fils.append(threading.get_ident())
        action = self.script.get(nom, self.defaut)
        while callable(action) and not isinstance(action, BaseException):
            action = action(nom)
        if isinstance(action, BaseException):
            raise action
        if isinstance(action, Issue):
            raise LectureEchouee(action, CodeBanc.REFUS)
        assert action is None, action
        _creer(self.m.publiee(nom), b'{"banc":1}')
        return self.m.publiee(nom).name


def vider_(m: MondeVidage, lire, **change) -> Rapport:
    lieux = m.lieux()
    lieux.update(change)
    return vider(m.verrou, lire=lire, maintenant=horloge, **lieux)


def espionner_annulation(monkeypatch) -> list[Essai]:
    vus: list[Essai] = []
    reel = module_vidage.annuler_essai

    def espion(verrou, lecteur, quarantaine, essai):
        vus.append(essai)
        return reel(verrou, lecteur, quarantaine, essai)

    monkeypatch.setattr(module_vidage, "annuler_essai", espion)
    return vus


def poser_rang(m: MondeVidage, nom: str, n: int) -> bytes:
    octets = ligne(n, *identite(m, nom))
    m.poser_compteur(nom, octets)
    return octets


def arret_systemique(nom, code):
    return (nom, Issue.SYSTEMIQUE, code, None)


# --- Table : succes ---------------------------------------------------------------


def test_succes_traite_retire_le_compteur_et_laisse_le_document(vm):
    (nom,) = vm.deposer_dans_l_ordre(1)
    avant = os.lstat(vm.boite / nom)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == [nom]
    assert rapport == Rapport(traites=(nom,))
    assert os.listdir(vm.essais) == []
    assert os.lstat(vm.boite / nom).st_ino == avant.st_ino


def test_succes_puis_vidage_suivant_le_pre_filtre_saute_sans_lire(vm):
    (nom,) = vm.deposer_dans_l_ordre(1)
    vider_(vm, Lecture(vm))
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport == Rapport(deja_faits_avant=1)
    assert vm.rang(nom) is None and (vm.boite / nom).exists()


# --- Table : DOCUMENT -------------------------------------------------------------


def test_document_compte_continue_et_met_en_quarantaine_au_troisieme_vidage(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    contenu = (vm.boite / a).read_bytes()
    inode = os.lstat(vm.boite / a).st_ino
    for n in range(1, ESSAIS_MAX):
        lire = Lecture(vm, {a: Issue.DOCUMENT, b: Issue.DOCUMENT})
        rapport = vider_(vm, lire)
        assert lire.appels == [a, b]
        assert rapport == Rapport()
        assert vm.rang(a) == n and vm.rang(b) == n
        assert (vm.boite / a).exists()
    # Au troisieme, b reussit : la quarantaine de a n'arrete pas le vidage.
    lire = Lecture(vm, {a: Issue.DOCUMENT})
    rapport = vider_(vm, lire)
    assert lire.appels == [a, b]
    assert rapport.quarantaines == ((a, Issue.DOCUMENT),)
    assert rapport.traites == (b,)
    assert rapport.arret is None and rapport.non_traites == ()
    verifier_quarantaine_finale(vm, a, inode, contenu)
    fiche = lire_fiche(vm.quarantaine / f"{a[:64]}.1.fiche")
    assert fiche["issue"] == "document"
    assert fiche["verification"] == CodeBanc.REFUS.value
    assert fiche["essais"] == ESSAIS_MAX


# --- Table : ECHEANCE -------------------------------------------------------------


def test_echeance_compte_et_arrete_les_suivants_restent_non_traites(vm):
    a, b, c = vm.deposer_dans_l_ordre(3)
    suivants = photo(vm.boite / b, vm.boite / c)
    lire = Lecture(vm, {a: Issue.ECHEANCE})
    rapport = vider_(vm, lire)
    assert lire.appels == [a]
    assert rapport.arret == (a, Issue.ECHEANCE, CodeBanc.REFUS, None)
    assert rapport.non_traites == (b, c)
    assert rapport.traites == () and rapport.quarantaines == ()
    assert vm.rang(a) == 1
    assert vm.rang(b) is None and vm.rang(c) is None
    assert photo(vm.boite / b, vm.boite / c) == suivants


def test_echeance_au_dernier_essai_met_en_quarantaine_et_arrete(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    poser_rang(vm, a, ESSAIS_MAX - 1)
    lire = Lecture(vm, {a: Issue.ECHEANCE})
    rapport = vider_(vm, lire)
    assert rapport.quarantaines == ((a, Issue.ECHEANCE),)
    assert rapport.arret == (a, Issue.ECHEANCE, CodeBanc.REFUS, None)
    assert rapport.non_traites == (b,)
    assert not os.path.lexists(vm.boite / a)


# --- Table : SYSTEMIQUE -----------------------------------------------------------


def test_systemique_annule_arrete_et_laisse_les_suivants_intacts_non_comptes(vm):
    a, b, c = vm.deposer_dans_l_ordre(3)
    suivants = photo(vm.boite / b, vm.boite / c)
    lire = Lecture(vm, {a: Issue.SYSTEMIQUE})
    rapport = vider_(vm, lire)
    assert lire.appels == [a]
    assert rapport.arret == (a, Issue.SYSTEMIQUE, CodeBanc.REFUS, None)
    assert rapport.non_traites == (b, c)
    assert rapport.quarantaines == () and rapport.traites == ()
    assert os.listdir(vm.essais) == []
    assert photo(vm.boite / b, vm.boite / c) == suivants


def test_systemique_rend_l_essai_un_compteur_anterieur_redescend(vm):
    (a,) = vm.deposer_dans_l_ordre(1)
    octets = poser_rang(vm, a, 1)
    rapport = vider_(vm, Lecture(vm, {a: Issue.SYSTEMIQUE}))
    assert rapport.arret[:2] == (a, Issue.SYSTEMIQUE)
    assert vm.compteur(a).read_bytes() == octets


def test_systemique_porte_le_detail_de_la_couche_refusante_v7(vm):
    (a,) = vm.deposer_dans_l_ordre(1)
    refus = LectureEchouee(Issue.SYSTEMIQUE, CodeBanc.REFUS, CodeBanc.SOUS_TYPE)
    rapport = vider_(vm, Lecture(vm, {a: refus}))
    assert rapport.arret == (a, Issue.SYSTEMIQUE, CodeBanc.REFUS, CodeBanc.SOUS_TYPE)


# --- Table : ALTERATION -----------------------------------------------------------


def test_alteration_annule_continue_et_remonte(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    octets = poser_rang(vm, a, 1)
    lire = Lecture(vm, {a: Issue.ALTERATION})
    rapport = vider_(vm, lire)
    assert lire.appels == [a, b]
    assert rapport.alterations == ((a, CodeBanc.REFUS),)
    assert rapport.traites == (b,)
    assert rapport.arret is None and rapport.quarantaines == ()
    assert vm.compteur(a).read_bytes() == octets


# --- Table : DEJA_FAIT ------------------------------------------------------------


def test_deja_fait_a_l_acceptation_est_nominatif_et_continue(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    lire = Lecture(vm, {a: Issue.DEJA_FAIT})
    rapport = vider_(vm, lire)
    assert lire.appels == [a, b]
    assert rapport.deja_faits == (a,)
    assert rapport.deja_faits_avant == 0
    assert rapport.traites == (b,) and rapport.arret is None
    assert rapport.quarantaines == ()
    assert vm.rang(a) is None


def test_deja_fait_au_pre_filtre_compte_agrege_sans_lecture_ni_essai(vm):
    a, b, c = vm.deposer_dans_l_ordre(3)
    _creer(vm.publiee(a), b'{"x":1}')
    _creer(vm.publiee(c), b'{"x":1}')
    # Un compteur deja au rang 2 : un essai le ferait monter (ou quarantainer).
    octets = poser_rang(vm, a, ESSAIS_MAX - 1)
    lire = Lecture(vm, defaut=Issue.DOCUMENT)
    rapport = vider_(vm, lire)
    assert lire.appels == [b]
    assert rapport.deja_faits_avant == 2
    assert rapport.deja_faits == () and rapport.quarantaines == ()
    assert vm.compteur(a).read_bytes() == octets
    assert vm.rang(c) is None
    assert (vm.boite / a).exists() and (vm.boite / c).exists()


def test_sorties_absent_au_pre_filtre_arrete_sans_reprocher_le_document(vm):
    (nom,) = vm.deposer_dans_l_ordre(1)
    os.rmdir(vm.sorties)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport.arret is not None
    assert rapport.arret[:2] == (nom, Issue.SYSTEMIQUE)
    assert isinstance(rapport.arret[2], CodePublication)
    assert rapport.non_traites == ()
    assert os.listdir(vm.essais) == []


# --- non_retires : jusqu'au Rapport ---------------------------------------------------


def test_non_retires_de_la_lecture_remontent_au_rapport_avec_le_nom(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    r1, r2 = nouvelle_reference(), nouvelle_reference()
    refus = LectureEchouee(Issue.DOCUMENT, CodeBanc.REFUS, non_retires=(r1, r2))
    rapport = vider_(vm, Lecture(vm, {a: refus}))
    assert rapport.non_retires == ((a, r1), (a, r2))
    assert rapport.traites == (b,)


# --- Voie Epuise et reprise --------------------------------------------------------


def test_epuise_mis_en_quarantaine_sans_lecture_ni_verdict(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    contenu = (vm.boite / a).read_bytes()
    essai = epuiser(vm, a)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == [b]
    assert rapport.quarantaines == ((a, None),)
    assert rapport.traites == (b,) and rapport.arret is None
    verifier_quarantaine_finale(vm, a, essai.inode, contenu)
    fiche = lire_fiche(vm.quarantaine / f"{a[:64]}.1.fiche")
    assert fiche["issue"] is None and fiche["verification"] is None
    assert fiche["essais"] == ESSAIS_MAX
    assert vm.rang(a) is None


def test_reprise_d_un_document_a_deux_liens_geste_interrompu(vm):
    (a,) = vm.deposer_dans_l_ordre(1)
    contenu = (vm.boite / a).read_bytes()
    essai = _interrompu_apres_lien(vm, a)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport.quarantaines == ((a, None),)
    assert rapport.arret is None
    verifier_quarantaine_finale(vm, a, essai.inode, contenu)


# --- QuarantaineRefusee -------------------------------------------------------------


def test_document_a_deux_liens_sans_jumeau_est_une_alteration_et_continue(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    os.link(vm.boite / a, vm.racine / "second-lien")
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == [b]
    assert rapport.alterations == ((a, CodeQuarantaine.DOCUMENT_ALTERE),)
    assert rapport.traites == (b,) and rapport.arret is None
    assert vm.rang(a) is None


def test_document_parti_entre_la_liste_et_l_essai_est_une_alteration(vm):
    a, b, c = vm.deposer_dans_l_ordre(3)

    def retirer_b(nom):
        os.unlink(vm.boite / b)

    lire = Lecture(vm, {a: retirer_b})
    rapport = vider_(vm, lire)
    assert lire.appels == [a, c]
    assert rapport.alterations == ((b, CodeQuarantaine.DOCUMENT_ABSENT),)
    assert rapport.traites == (a, c) and rapport.arret is None


def test_compteur_corrompu_arrete_en_nommant_le_document_v7(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    vm.poser_compteur(a, b"pas un compteur\n")
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport.arret == arret_systemique(a, CodeQuarantaine.COMPTEUR)
    assert rapport.non_traites == (b,)
    assert vm.compteur(a).read_bytes() == b"pas un compteur\n"


def test_verrou_qui_n_est_pas_celui_du_lecteur_arrete_avant_la_boite(vm, tmp_path):
    vm.deposer_dans_l_ordre(1)
    autre = os.open(tmp_path / "autre", os.O_RDONLY | os.O_CREAT, 0o600)
    try:
        lire = Lecture(vm)
        lieux = vm.lieux()
        rapport = vider(autre, lire=lire, maintenant=horloge, **lieux)
    finally:
        os.close(autre)
    assert lire.appels == []
    assert rapport == Rapport(
        arret=(None, Issue.SYSTEMIQUE, CodeQuarantaine.VERROU, None)
    )
    assert os.listdir(vm.essais) == []


# --- Jamais d'annulation apres un solde ou une quarantaine qui a leve ---------------------


def test_solde_refuse_apres_un_refus_classe_n_est_pas_annule(vm, monkeypatch):
    a, b = vm.deposer_dans_l_ordre(2)
    annulations = espionner_annulation(monkeypatch)
    etranger = ligne(ESSAIS_MAX, *identite(vm, a))

    def deplacer_le_compteur(nom):
        vm.poser_compteur(a, etranger)
        return Issue.SYSTEMIQUE

    rapport = vider_(vm, Lecture(vm, {a: deplacer_le_compteur}))
    assert annulations == []
    assert rapport.arret == arret_systemique(a, CodeQuarantaine.ETAT)
    assert rapport.non_traites == (b,)
    assert vm.compteur(a).read_bytes() == etranger


def test_solde_refuse_apres_un_succes_n_est_pas_annule(vm, monkeypatch):
    a, b = vm.deposer_dans_l_ordre(2)
    annulations = espionner_annulation(monkeypatch)

    def retirer_le_compteur(nom):
        os.unlink(vm.compteur(a))

    lire = Lecture(vm, {a: retirer_le_compteur})
    rapport = vider_(vm, lire)
    assert annulations == []
    assert rapport.arret == arret_systemique(a, CodeQuarantaine.ETAT)
    assert rapport.non_traites == (b,)
    assert lire.appels == [a]


def test_quarantaine_du_solde_en_panne_n_est_pas_annulee(vm, monkeypatch):
    a, b = vm.deposer_dans_l_ordre(2)
    contenu = (vm.boite / a).read_bytes()
    poser_rang(vm, a, ESSAIS_MAX - 1)
    annulations = espionner_annulation(monkeypatch)
    Injecteur(monkeypatch, panne=("link", 0, OSError(errno.EIO, "injecte")))
    lire = Lecture(vm, {a: Issue.DOCUMENT})
    rapport = vider_(vm, lire)
    assert lire.appels == [a]
    assert annulations == []
    assert rapport.arret == arret_systemique(a, CodeQuarantaine.ECRITURE)
    assert rapport.non_traites == (b,)
    assert (vm.boite / a).read_bytes() == contenu


def test_quarantaine_d_un_epuise_en_panne_n_est_pas_annulee(vm, monkeypatch):
    a, b = vm.deposer_dans_l_ordre(2)
    epuiser(vm, a)
    annulations = espionner_annulation(monkeypatch)
    Injecteur(monkeypatch, panne=("link", 0, OSError(errno.EIO, "injecte")))
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert annulations == []
    assert lire.appels == []
    assert rapport.arret == arret_systemique(a, CodeQuarantaine.ECRITURE)
    assert rapport.non_traites == (b,)
    assert vm.rang(a) == ESSAIS_MAX


def test_solde_qui_trouve_le_document_altere_est_une_alteration_sans_annulation(
    vm, monkeypatch
):
    a, b = vm.deposer_dans_l_ordre(2)
    poser_rang(vm, a, ESSAIS_MAX - 1)
    annulations = espionner_annulation(monkeypatch)

    def redeposer(nom):
        vm.redeposer(a)
        return Issue.DOCUMENT

    lire = Lecture(vm, {a: redeposer})
    rapport = vider_(vm, lire)
    assert annulations == []
    assert rapport.alterations == ((a, CodeQuarantaine.DOCUMENT_ALTERE),)
    assert lire.appels == [a, b]
    assert rapport.traites == (b,) and rapport.arret is None


# --- Exception hors refus, interruption ------------------------------------------------


def test_exception_hors_refus_annule_puis_releve_l_exception_d_origine(vm, monkeypatch):
    a, b = vm.deposer_dans_l_ordre(2)
    octets = poser_rang(vm, a, 1)
    annulations = espionner_annulation(monkeypatch)
    origine = RuntimeError("panne du banc")
    lire = Lecture(vm, {a: origine})
    with pytest.raises(RuntimeError) as info:
        vider_(vm, lire)
    assert info.value is origine
    assert [e.nom for e in annulations] == [a]
    assert vm.compteur(a).read_bytes() == octets
    assert lire.appels == [a]
    assert vm.rang(b) is None


def test_exception_hors_refus_sort_meme_si_l_annulation_echoue(vm, monkeypatch):
    (a,) = vm.deposer_dans_l_ordre(1)
    origine = ValueError("panne du banc")

    def retirer_puis_lever(nom):
        os.unlink(vm.compteur(a))
        return origine

    with pytest.raises(ValueError) as info:
        vider_(vm, Lecture(vm, {a: retirer_puis_lever}))
    assert info.value is origine


def test_interruption_clavier_laisse_l_essai_compte_sans_annulation(vm, monkeypatch):
    a, b = vm.deposer_dans_l_ordre(2)
    annulations = espionner_annulation(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        vider_(vm, Lecture(vm, {a: KeyboardInterrupt()}))
    assert annulations == []
    assert vm.rang(a) == 1
    assert vm.rang(b) is None


# --- V3 : ordre, liste figee, un essai par document ----------------------------------


def test_ordre_d_arrivee_puis_nom(vm):
    noms = [vm.deposer() for _ in range(4)]
    tries = sorted(noms)
    # Le plus grand nom est le plus ancien ; les trois autres a egalite, par nom.
    vm.dater(tries[3], BASE_NS)
    for nom in tries[:3]:
        vm.dater(nom, BASE_NS + 5)
    lire = Lecture(vm)
    vider_(vm, lire)
    assert lire.appels == [tries[3], tries[0], tries[1], tries[2]]


def test_liste_figee_un_document_depose_pendant_le_vidage_attend_le_suivant(vm):
    a, b = vm.deposer_dans_l_ordre(2)
    tardifs = []

    def deposer_un_autre(nom):
        tardif = vm.deposer()
        vm.dater(tardif, BASE_NS - 10)  # plus ancien que tous : il passerait premier
        tardifs.append(tardif)

    lire = Lecture(vm, {a: deposer_un_autre})
    rapport = vider_(vm, lire)
    assert lire.appels == [a, b]
    assert rapport.traites == (a, b)
    assert tardifs[0] not in repr(rapport)
    assert vm.rang(tardifs[0]) is None
    suivant = Lecture(vm)
    vider_(vm, suivant)
    assert suivant.appels == [tardifs[0]]


def test_un_seul_essai_par_document_et_par_vidage_b6(vm):
    noms = vm.deposer_dans_l_ordre(3)
    lire = Lecture(vm, defaut=Issue.DOCUMENT)
    rapport = vider_(vm, lire)
    assert lire.appels == noms
    assert [vm.rang(n) for n in noms] == [1, 1, 1]
    assert rapport == Rapport()


# --- Ignores : grammaire, taille, lien -----------------------------------------------


def _poser_hors_grammaire(m: MondeVidage) -> list[bytes]:
    empreinte = "a" * 64
    noms = [
        b"LISEZMOI",
        (empreinte.upper() + ".pdf").encode(),
        (empreinte[:63] + ".pdf").encode(),
        (empreinte + ".exe").encode(),
        (empreinte + ".pdf.tmp").encode(),
        b"\xff" + empreinte[1:].encode() + b".pdf",  # non decodable : surrogate
        b"CANARI-secret.txt",
    ]
    for nom in noms:
        fd = os.open(os.fsencode(m.boite) + b"/" + nom, os.O_WRONLY | os.O_CREAT, 0o400)
        os.write(fd, b"%PDF-1.4\n" + CANARI)
        os.close(fd)
    return noms


def test_noms_hors_grammaire_ignores_sans_nom_et_jamais_lus(vm):
    (a,) = vm.deposer_dans_l_ordre(1)
    poses = _poser_hors_grammaire(vm)
    avant = photo(vm.boite)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == [a]
    assert rapport.ignores == ((None, CodeVidage.HORS_GRAMMAIRE),) * len(poses)
    assert rapport.traites == (a,)
    assert os.listdir(vm.essais) == []
    apres = photo(vm.boite)
    del avant[str(vm.boite / a)], apres[str(vm.boite / a)]
    assert {k: v for k, v in apres.items() if k != str(vm.boite)} == {
        k: v for k, v in avant.items() if k != str(vm.boite)
    }


def test_nom_non_str_rendu_par_la_liste_est_ignore(vm, monkeypatch):
    """Robustesse : `os.listdir` sur un descripteur rend des `str` ; un nom d'un
    autre type est ignore, jamais passe a la quarantaine ni a la lecture."""
    reel = os.listdir

    def lister(chemin="."):
        if isinstance(chemin, int):
            return [("a" * 64 + ".pdf").encode()]
        return reel(chemin)

    monkeypatch.setattr(os, "listdir", lister)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport.ignores == ((None, CodeVidage.HORS_GRAMMAIRE),)
    assert rapport.arret is None


def _pdf_de_taille(m: MondeVidage, taille: int, graine: str) -> str:
    nom = graine * 64 + ".pdf"
    fd = os.open(m.boite / nom, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, b"%PDF-1.4\n")
        os.ftruncate(fd, taille)
        os.fchmod(fd, 0o400)
    finally:
        os.close(fd)
    return nom


def test_pdf_trop_grand_ignore_sans_essai_a_chaque_vidage_v4(vm):
    grand = _pdf_de_taille(vm, TAILLE_MAX_PDF + 1, "b")
    vm.dater(grand, BASE_NS - 1)
    (a,) = vm.deposer_dans_l_ordre(1)
    for _ in range(2):
        lire = Lecture(vm, defaut=Issue.DOCUMENT)
        rapport = vider_(vm, lire)
        assert lire.appels == [a]
        assert rapport.ignores == ((grand, CodeVidage.PDF_TROP_GRAND),)
        assert vm.rang(grand) is None
        assert (vm.boite / grand).exists()


def test_pdf_trop_grand_remonte_meme_si_le_vidage_s_arrete_avant_lui(vm):
    (a,) = vm.deposer_dans_l_ordre(1)
    grand = _pdf_de_taille(vm, TAILLE_MAX_PDF + 1, "c")
    vm.dater(grand, BASE_NS + 10**12)
    rapport = vider_(vm, Lecture(vm, {a: Issue.SYSTEMIQUE}))
    assert rapport.arret[:2] == (a, Issue.SYSTEMIQUE)
    assert (grand, CodeVidage.PDF_TROP_GRAND) in rapport.ignores


def test_pdf_a_la_taille_maximale_exacte_est_lu(vm):
    juste = _pdf_de_taille(vm, TAILLE_MAX_PDF, "d")
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == [juste]
    assert rapport.ignores == ()


def test_lien_symbolique_en_boite_n_est_pas_suivi(vm, tmp_path):
    cible = tmp_path / "cible.pdf"
    cible.write_bytes(b"%PDF-1.4\n" + CANARI + b"\x00" * (TAILLE_MAX_PDF + 1))
    cible.chmod(0o400)
    avant_cible = photo(cible)
    nom = "e" * 64 + ".pdf"
    os.symlink(cible, vm.boite / nom)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert (nom, CodeVidage.PDF_TROP_GRAND) not in rapport.ignores
    assert rapport.alterations == ((nom, CodeQuarantaine.DOCUMENT_ALTERE),)
    assert os.readlink(vm.boite / nom) == str(cible)
    assert photo(cible) == avant_cible
    assert sorted(os.listdir(vm.quarantaine)) == ["essais"]
    assert os.listdir(vm.essais) == []


def test_boite_non_listable_arrete_sans_nom(vm, monkeypatch):
    vm.deposer_dans_l_ordre(1)
    reel = os.listdir

    def lister(chemin="."):
        if isinstance(chemin, int):
            raise OSError(errno.EIO, "injecte")
        return reel(chemin)

    monkeypatch.setattr(os, "listdir", lister)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport.arret == (None, Issue.SYSTEMIQUE, CodeVidage.BOITE, None)
    assert os.listdir(vm.essais) == []


# --- B9 / V2 : quarantaine disjointe de tout ------------------------------------------


def _refus_disjonction(vm, lire, **change):
    avant = photo(vm.racine)
    rapport = vider_(vm, lire, **change)
    assert rapport == Rapport(
        arret=(None, Issue.SYSTEMIQUE, CodeVidage.DISJONCTION, None)
    )
    assert lire.appels == []
    assert photo(vm.racine) == avant


@pytest.mark.parametrize("lieu", LIEUX)
@pytest.mark.parametrize("relation", ["egale", "dedans", "contient"])
def test_b9_quarantaine_qui_recoupe_un_lieu_par_le_texte(vm, lieu, relation):
    vm.deposer_dans_l_ordre(1)
    cible = vm.lieux()[lieu]
    if relation == "egale":
        change = {"quarantaine": cible}
    elif relation == "dedans":
        change = {"quarantaine": cible / "quarantaine"}
    else:
        # Le lieu passe sous la quarantaine (vraie, qui existe).
        dedans = _prive(vm.quarantaine / f"sous-{lieu}")
        change = {lieu: dedans}
    _refus_disjonction(vm, Lecture(vm), **change)


def test_b9_quarantaine_dans_la_boite(vm):
    vm.deposer_dans_l_ordre(1)
    _refus_disjonction(vm, Lecture(vm), quarantaine=vm.boite)


@pytest.mark.parametrize("lieu", LIEUX)
def test_b9_quarantaine_alias_par_lien_symbolique_d_un_lieu(vm, lieu):
    vm.deposer_dans_l_ordre(1)
    alias = vm.racine / f"alias-{lieu}"
    alias.symlink_to(vm.lieux()[lieu], target_is_directory=True)
    _refus_disjonction(vm, Lecture(vm), quarantaine=alias)


@pytest.mark.parametrize("lieu", LIEUX)
def test_b9_lieu_alias_par_lien_symbolique_dans_la_quarantaine(vm, lieu):
    vm.deposer_dans_l_ordre(1)
    alias = vm.racine / f"alias-{lieu}"
    alias.symlink_to(vm.essais, target_is_directory=True)
    _refus_disjonction(vm, Lecture(vm), **{lieu: alias})


_SCRIPT_IDENTITE = """
import json, sys
from pathlib import Path
from sophia.lanceur import prendre_verrou
from sophia.vidage import vider
racine, quarantaine = Path(sys.argv[1]), Path(sys.argv[2])
srv = racine / "srv"
appels = []
verrou = prendre_verrou(srv / "lecteur")
rapport = vider(
    verrou,
    lecteur=srv / "lecteur",
    quarantaine=quarantaine,
    execution=srv / "run",
    magasin=srv / "magasin",
    sorties=srv / "sorties",
    journal=srv / "journal",
    config=srv / "config",
    depot=racine / "depot",
    home=racine / "maison",
    lire=appels.append,
)
arret = None if rapport.arret is None else [str(x) for x in rapport.arret[:3]]
print(json.dumps({"arret": arret, "appels": appels}))
"""


def _vider_sous_montage(m: MondeVidage, source: Path, quarantaine: Path) -> dict:
    """Monte `source` sur `racine/alias` (`mount --bind`) dans un espace de noms
    utilisateur et de montage jetable, puis vide avec `quarantaine`."""
    unshare, mount = shutil.which("unshare"), shutil.which("mount")
    if unshare is None or mount is None:
        pytest.skip("unshare ou mount absent : banc d'identite non jouable ici")
    essai = subprocess.run(
        [unshare, "-rm", "true"], capture_output=True, timeout=30, check=False
    )
    if essai.returncode != 0:
        pytest.skip("espace de noms utilisateur refuse : banc d'identite non jouable")
    alias = m.racine / "alias"
    alias.mkdir(mode=0o700, exist_ok=True)
    resultat = subprocess.run(
        [
            unshare,
            "-rm",
            "sh",
            "-c",
            'mount --bind "$1" "$2" && exec "$3" -c "$4" "$5" "$6"',
            "sh",
            str(source),
            str(alias),
            sys.executable,
            _SCRIPT_IDENTITE,
            str(m.racine),
            str(quarantaine),
        ],
        capture_output=True,
        timeout=60,
        check=False,
        env={"PYTHONPATH": str(SRC), "PATH": os.environ.get("PATH", "/usr/bin")},
    )
    assert resultat.returncode == 0, resultat.stderr.decode()[-2000:]
    return json.loads(resultat.stdout)


@pytest.fixture
def vm_libre(tmp_path):
    """Monde sans verrou tenu par ce processus : le sous-processus le prend."""
    return fabriquer_vidage(tmp_path / "v", verrou=False)


@pytest.mark.parametrize("lieu", ["magasin", "sorties", "home", "lecteur", "journal"])
def test_b9_quarantaine_alias_par_montage_vue_par_identite(vm_libre, lieu):
    m = vm_libre
    m.deposer()
    vu = _vider_sous_montage(m, m.lieux()[lieu], m.racine / "alias" / "q")
    assert vu == {
        "arret": [str(None), str(Issue.SYSTEMIQUE), str(CodeVidage.DISJONCTION)],
        "appels": [],
    }


def test_b9_montage_d_un_repertoire_etranger_ne_refuse_pas(vm_libre):
    """Temoin du banc precedent : le montage seul ne fait pas refuser."""
    m = vm_libre
    etranger = _prive(m.racine / "etranger")
    vu = _vider_sous_montage(m, etranger, m.quarantaine)
    assert vu == {"arret": None, "appels": []}


# --- Rapport ------------------------------------------------------------------------


def _chaines(valeur):
    if isinstance(valeur, str):
        yield valeur
    elif isinstance(valeur, tuple):
        for v in valeur:
            yield from _chaines(v)


def test_rapport_gele_sans_chemin_ni_texte_de_document(vm):
    a, b, c, d = vm.deposer_dans_l_ordre(4)
    poser_rang(vm, b, ESSAIS_MAX - 1)
    _poser_hors_grammaire(vm)
    grand = _pdf_de_taille(vm, TAILLE_MAX_PDF + 1, "f")
    ref = nouvelle_reference()
    refus = LectureEchouee(Issue.DOCUMENT, CodeBanc.REFUS, non_retires=(ref,))
    rapport = vider_(
        vm,
        Lecture(vm, {b: refus, c: Issue.ALTERATION, d: Issue.SYSTEMIQUE}),
    )
    assert rapport.traites == (a,) and rapport.quarantaines == ((b, Issue.DOCUMENT),)
    assert rapport.arret is not None
    with pytest.raises(FrozenInstanceError):
        rapport.traites = ()
    for champ in fields(rapport):
        valeur = getattr(rapport, champ.name)
        assert isinstance(valeur, (tuple, int)) or valeur is None, champ.name
    hash(rapport)
    for texte in _chaines(tuple(getattr(rapport, f.name) for f in fields(rapport))):
        assert "/" not in texte, texte
        assert (
            isinstance(texte, enum.Enum)
            or NOM_DOCUMENT.fullmatch(texte)
            or (REFERENCE.motif.fullmatch(texte))
        ), texte
    vue = repr(rapport)
    assert "/" not in vue
    assert CANARI.decode() not in vue and "CANARI" not in vue
    assert grand in vue


def test_rapport_de_disjonction_sans_chemin(vm):
    rapport = vider_(vm, Lecture(vm), quarantaine=vm.magasin)
    assert "/" not in repr(rapport)
    assert rapport.arret == (None, Issue.SYSTEMIQUE, CodeVidage.DISJONCTION, None)


# --- LectureEchouee ---------------------------------------------------------------------


def test_lecture_echouee_porte_l_issue_seule_en_args():
    refus = LectureEchouee(Issue.DOCUMENT, CodeBanc.REFUS, CodeBanc.SOUS_TYPE)
    assert refus.args == (Issue.DOCUMENT,)
    assert str(refus) == str(Issue.DOCUMENT)
    assert refus.non_retires == ()


@pytest.mark.parametrize(
    ("args", "kw"),
    [
        (("document", CodeBanc.REFUS), {}),
        ((Issue.DOCUMENT, "refus_banc"), {}),
        ((Issue.DOCUMENT, CodeBanc.REFUS, "sous"), {}),
        ((Issue.DOCUMENT, CodeBanc.REFUS), {"non_retires": ["a" * 32]}),
        ((Issue.DOCUMENT, CodeBanc.REFUS), {"non_retires": ("../x",)}),
        ((Issue.DOCUMENT, CodeBanc.REFUS), {"non_retires": (b"a" * 32,)}),
    ],
)
def test_lecture_echouee_refuse_les_types_inattendus(args, kw):
    with pytest.raises(TypeError):
        LectureEchouee(*args, **kw)


# --- Arguments ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change", [{"verrou": True}, {"verrou": "3"}, {"lire": None}, {"maintenant": 1}]
)
def test_arguments_invalides_type_error_avant_tout_acces(vm, change):
    vm.deposer_dans_l_ordre(1)
    avant = photo(vm.racine)
    args = {"verrou": vm.verrou, "lire": Lecture(vm), "maintenant": horloge}
    args.update(change)
    with pytest.raises(TypeError):
        vider(args.pop("verrou"), **args, **vm.lieux())
    assert photo(vm.racine) == avant


# --- Mono-fil, N3 -----------------------------------------------------------------------


def test_mono_fil_ni_fil_ni_fork_ni_gestionnaire_de_signal(vm, monkeypatch):
    noms = vm.deposer_dans_l_ordre(3)
    demarres, forks, signaux = [], [], []
    reel_start = threading.Thread.start
    reel_signal = signal.signal

    def start(self, *a, **kw):
        demarres.append(self)
        return reel_start(self, *a, **kw)

    def fork(*a, **kw):
        forks.append(a)
        raise AssertionError("fork pendant le vidage")

    def poser_signal(numero, gestionnaire):
        signaux.append(numero)
        return reel_signal(numero, gestionnaire)

    avant_sigchld = signal.getsignal(signal.SIGCHLD)
    avant_fils = set(threading.enumerate())
    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(os, "fork", fork)
    monkeypatch.setattr(signal, "signal", poser_signal)
    lire = Lecture(vm, {noms[1]: Issue.DOCUMENT, noms[2]: Issue.ALTERATION})
    vider_(vm, lire)
    assert demarres == [] and forks == [] and signaux == []
    assert signal.getsignal(signal.SIGCHLD) is avant_sigchld
    assert set(threading.enumerate()) == avant_fils
    assert set(lire.fils) == {threading.get_ident()}


# --- SL4b2d, correctifs K1-K3 des relectures normales ------------------------------------


def test_k1_sorties_absent_au_pre_filtre_nomme_le_document_courant(vm):
    a, b, c = vm.deposer_dans_l_ordre(3)
    os.rmdir(vm.sorties)
    lire = Lecture(vm)
    rapport = vider_(vm, lire)
    assert lire.appels == []
    assert rapport.arret is not None
    assert rapport.arret[0] == a
    assert rapport.arret[1] == Issue.SYSTEMIQUE
    assert isinstance(rapport.arret[2], CodePublication)
    assert rapport.arret[3] is None
    assert rapport.non_traites == (b, c)
    assert a not in rapport.non_traites
    assert rapport.traites == () and rapport.alterations == ()
    assert rapport.quarantaines == () and rapport.deja_faits == ()
    assert os.listdir(vm.essais) == []


@pytest.mark.parametrize("issue", [Issue.ALTERATION, Issue.DEJA_FAIT])
def test_k2_anomalie_de_lecture_non_perdue_quand_le_solde_leve_en_systemique(vm, issue):
    a, b = vm.deposer_dans_l_ordre(2)
    etranger = ligne(ESSAIS_MAX, *identite(vm, a))

    def deplacer_le_compteur(nom):
        vm.poser_compteur(a, etranger)
        return issue

    rapport = vider_(vm, Lecture(vm, {a: deplacer_le_compteur}))
    assert rapport.arret == arret_systemique(a, CodeQuarantaine.ETAT)
    assert rapport.non_traites == (b,)
    if issue == Issue.ALTERATION:
        assert rapport.alterations == ((a, CodeBanc.REFUS),)
        assert rapport.deja_faits == ()
    else:
        assert rapport.deja_faits == (a,)
        assert rapport.alterations == ()


def refuser_le_solde(monkeypatch, code, nom):
    """Le solde reel ne controle pas le document pour ces issues : le refus est
    force, c'est le traitement du refus par le vidage qui est garde."""
    from sophia.quarantaine import QuarantaineRefusee

    reel = module_vidage.solder_essai

    def refus(verrou, lecteur, quarantaine, essai, *args, **kwargs):
        if essai.nom == nom:
            raise QuarantaineRefusee(code)
        return reel(verrou, lecteur, quarantaine, essai, *args, **kwargs)

    monkeypatch.setattr(module_vidage, "solder_essai", refus)


def test_k3_alteration_de_lecture_puis_altere_au_solde_une_seule_fois(vm, monkeypatch):
    a, _b = vm.deposer_dans_l_ordre(2)
    refuser_le_solde(monkeypatch, CodeQuarantaine.DOCUMENT_ALTERE, a)
    rapport = vider_(vm, Lecture(vm, {a: Issue.ALTERATION}))
    assert [nom for nom, _ in rapport.alterations].count(a) == 1
    assert a not in rapport.traites


def test_k3_succes_puis_altere_au_solde_traite_et_une_seule_alteration(vm, monkeypatch):
    a, _b = vm.deposer_dans_l_ordre(2)
    refuser_le_solde(monkeypatch, CodeQuarantaine.DOCUMENT_ALTERE, a)
    rapport = vider_(vm, Lecture(vm))
    assert a in rapport.traites
    assert [nom for nom, _ in rapport.alterations].count(a) == 1
    assert rapport.alterations == ((a, CodeQuarantaine.DOCUMENT_ALTERE),)
    assert rapport.arret is None
