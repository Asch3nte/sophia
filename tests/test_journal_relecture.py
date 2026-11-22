"""Relecture bornee du journal : `reperer` puis `relire_depuis` (SL4b1b2a).

Bancs tires du contrat (registre sophia-sl4b1b2, « Expert-domaine SL4b1b2a »,
« Fenetre (bornes) » et « Branchement » ; ecarts 1, 5 et 6 acceptes par
l'orchestrateur) : meme ouverture et memes controles qu'`ecrire`, en lecture seule ;
verrou partage essaye sans attendre, borne a `ATTENTE_VERROU_S` ; sous verrou,
identite (dev, ino), taille, fenetre d'au plus `maximum` octets et ligne d'avant le
repere ; puis chaque ligne entiere, conforme, de version courante, chainee.
`JournalIndisponible` (ouverture, controles, verrou, borne) ou `JournalAltere`.

Vrais fichiers sous `tmp_path`. L'attribut append-only est injecte (root seul le
pose), comme dans `test_journal.py` ; l'uid du fichier se simule sur `os.fstat`.
Les autres processus (verrou tenu, ecrivains) sont des `python -c` qui n'ecrivent
que sous `tmp_path`.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import gc
import hashlib
import inspect
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_journal import JOURNAL_V1

from sophia import journal
from sophia.journal import (
    APPELANT_PRINCIPAL,
    ATTENTE_VERROU_S,
    FICHIER,
    FS_APPEND_FL,
    LIGNE_MAX,
    PREC_INITIAL,
    Constat,
    Entree,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    Repere,
    SansObjet,
    empreinte,
    relire_depuis,
    reperer,
    verifier_chaine,
)
from sophia.politique import ClasseAction, Motif, Verdict


def avec_append(descripteur):
    return FS_APPEND_FL


def _entree(i=0, **champs):
    base = {
        "evenement": Evenement.AVANT_OUTIL,
        "session": "5e55-10",
        "principal": "lecteur",
        "appelant": APPELANT_PRINCIPAL,
        "outil": "Read",
        "classe": ClasseAction.LECTURE,
        "verdict": Verdict.PERMIS,
        "motif": None,
        "mode": "dontAsk",
        "empreinte_entree": empreinte({"i": i}),
        "tool_use_id": f"toolu_{i:03d}",
    }
    base.update(champs)
    return Entree(**base)


def ecrire(rep, entree):
    journal.ecrire(rep, entree, lire_attributs=avec_append)


def remplir(rep, debut, fin):
    entrees = [_entree(i) for i in range(debut, fin)]
    for e in entrees:
        ecrire(rep, e)
    return entrees


def rep_(rep):
    return rep / FICHIER


def lire(rep, repere, maximum=2**20, **kw):
    kw.setdefault("lire_attributs", avec_append)
    return relire_depuis(rep, repere, maximum=maximum, **kw)


def repere_(rep, **kw):
    kw.setdefault("lire_attributs", avec_append)
    return reperer(rep, **kw)


def descripteurs():
    return set(os.listdir("/proc/self/fd"))


@pytest.fixture
def rep(tmp_path, journal_prive):
    r = tmp_path / "journal"
    r.mkdir(mode=0o700)
    journal_prive(r)
    return r


# --- Forme -----------------------------------------------------------------------


def test_relecture_constantes_et_valeurs_par_defaut():
    assert ATTENTE_VERROU_S == 2
    for fonction in (reperer, relire_depuis):
        parametres = inspect.signature(fonction).parameters
        assert parametres["lire_attributs"].default is journal.lire_attributs_fd
        assert parametres["horloge"].default is time.monotonic
    assert inspect.signature(relire_depuis).parameters["maximum"].kind is (
        inspect.Parameter.KEYWORD_ONLY
    )
    assert inspect.signature(relire_depuis).parameters["maximum"].default is (
        inspect.Parameter.empty
    )


def test_relecture_repere_est_immuable():
    r = Repere(1, 2, 3)
    with pytest.raises(AttributeError):
        r.taille = 4  # type: ignore[misc]


# --- Chemin nominal --------------------------------------------------------------


def test_relecture_journal_vide_repere_a_zero(rep):
    r = repere_(rep)
    etat = os.stat(rep_(rep))
    assert r == Repere(etat.st_dev, etat.st_ino, 0)
    assert lire(rep, r) == ()


def test_relecture_depuis_zero_la_premiere_ligne_chaine_a_prec_initial(rep):
    r = repere_(rep)
    entrees = remplir(rep, 0, 3)
    assert json.loads(rep_(rep).read_bytes().split(b"\n")[0])["prec"] == PREC_INITIAL
    assert lire(rep, r) == tuple(entrees)


def test_relecture_rend_les_seules_lignes_ecrites_apres_le_repere(rep):
    remplir(rep, 0, 3)
    r = repere_(rep)
    etat = os.stat(rep_(rep))
    assert r == Repere(etat.st_dev, etat.st_ino, etat.st_size)
    apres = remplir(rep, 3, 5)
    assert lire(rep, r) == tuple(apres)


def test_relecture_sans_ligne_nouvelle_rend_rien(rep):
    remplir(rep, 0, 2)
    r = repere_(rep)
    assert lire(rep, r) == ()


def test_relecture_ne_touche_pas_au_journal_et_laisse_ecrire(rep):
    remplir(rep, 0, 2)
    r = repere_(rep)
    remplir(rep, 2, 4)
    avant = rep_(rep).read_bytes()
    etat = os.stat(rep_(rep))
    lire(rep, r)
    assert rep_(rep).read_bytes() == avant
    assert os.stat(rep_(rep)).st_mtime_ns == etat.st_mtime_ns
    # Aucun verrou laisse : un ecrivain passe (il attendrait sans borne sinon).
    ecrire(rep, _entree(9))
    assert verifier_chaine(rep_(rep)) == 5


def test_relecture_l_ancienne_version_avant_le_repere_est_admise(rep):
    # Ecart 6 : la ligne avant le repere est relue comme la queue d'`ecrire` (v1 ou
    # v2) ; la chaine traverse le passage de version.
    v1 = Entree(**{**vars(_entree(0)), "principal": None})
    rep_(rep).write_bytes(journal._ligne(v1, PREC_INITIAL))
    r = repere_(rep)
    (nouvelle,) = remplir(rep, 1, 2)
    assert lire(rep, r) == (nouvelle,)


def test_relecture_la_fenetre_a_la_borne_exacte_passe(rep):
    r = repere_(rep)
    remplir(rep, 0, 2)
    taille = os.stat(rep_(rep)).st_size
    assert len(lire(rep, r, maximum=taille)) == 2


def test_relecture_fenetre_vide_et_borne_nulle(rep):
    remplir(rep, 0, 1)
    assert lire(rep, repere_(rep), maximum=0) == ()


def test_relecture_un_verrou_partage_d_un_autre_lecteur_ne_bloque_pas(rep, tmp_path):
    remplir(rep, 0, 1)
    r = repere_(rep)
    remplir(rep, 1, 2)
    appels = []

    def horloge():
        appels.append(None)
        if len(appels) > 50:
            raise AssertionError("un verrou partage a fait attendre la relecture")
        return 0.0

    with Tenant(rep_(rep), "LOCK_SH"):
        repere_(rep, horloge=horloge)
        assert len(lire(rep, r, horloge=horloge)) == 1


# --- Ouverture et controles : JournalIndisponible --------------------------------


def _deux(rep):
    """Un repere valide puis une ligne : chaque refus vaut pour les deux appels."""
    remplir(rep, 0, 1)
    r = repere_(rep)
    remplir(rep, 1, 2)
    return r


def _indisponible_aux_deux(rep, r, **kw):
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(JournalIndisponible):
        repere_(rep, **kw)
    with pytest.raises(JournalIndisponible):
        lire(rep, r, **kw)
    assert descripteurs() == avant


def test_relecture_journal_absent(rep):
    r = _deux(rep)
    rep_(rep).unlink()
    _indisponible_aux_deux(rep, r)
    assert not rep_(rep).exists()


def test_relecture_repertoire_absent(tmp_path):
    with pytest.raises(JournalIndisponible):
        repere_(tmp_path / "nulle-part")
    with pytest.raises(JournalIndisponible):
        lire(tmp_path / "nulle-part", Repere(0, 0, 0))
    assert not (tmp_path / "nulle-part").exists()


def test_relecture_journal_en_lien_symbolique(rep, tmp_path):
    r = _deux(rep)
    copie = tmp_path / "copie.jsonl"
    copie.write_bytes(rep_(rep).read_bytes())
    copie.chmod(0o600)
    rep_(rep).unlink()
    rep_(rep).symlink_to(copie)
    _indisponible_aux_deux(rep, r)


def test_relecture_repertoire_en_lien_symbolique(rep, tmp_path):
    r = _deux(rep)
    lien = tmp_path / "lien"
    lien.symlink_to(rep)
    _indisponible_aux_deux(lien, r)


def test_relecture_fifo_refusee_sans_bloquer(rep):
    r = _deux(rep)
    rep_(rep).unlink()
    os.mkfifo(rep_(rep), 0o600)
    issues = []

    def tenter(appel):
        try:
            appel()
            issues.append("admis")
        except JournalIndisponible:
            issues.append("refuse")
        except BaseException as exc:  # noqa: BLE001 - rapporte au banc
            issues.append(repr(exc))

    for appel in (lambda: repere_(rep), lambda: lire(rep, r)):
        fil = threading.Thread(target=tenter, args=(appel,), daemon=True)
        fil.start()
        fil.join(timeout=10)
    assert issues == ["refuse", "refuse"], "relecture bloquee ou FIFO acceptee"


def test_relecture_repertoire_au_nom_du_journal(rep):
    r = _deux(rep)
    rep_(rep).unlink()
    rep_(rep).mkdir(mode=0o700)
    _indisponible_aux_deux(rep, r)


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o620, 0o602, 0o700, 0o400])
def test_relecture_journal_au_mauvais_mode(rep, mode):
    r = _deux(rep)
    rep_(rep).chmod(mode)
    _indisponible_aux_deux(rep, r)


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o770])
def test_relecture_repertoire_ouvert_aux_tiers(rep, mode):
    r = _deux(rep)
    rep.chmod(mode)
    _indisponible_aux_deux(rep, r)


def test_relecture_journal_a_deux_liens(rep, tmp_path):
    r = _deux(rep)
    os.link(rep_(rep), tmp_path / "second")
    _indisponible_aux_deux(rep, r)


def test_relecture_journal_d_un_autre_compte(rep, monkeypatch):
    r = _deux(rep)
    cible = os.stat(rep_(rep))
    reel = os.fstat

    def fstat(fd):
        etat = reel(fd)
        if (etat.st_dev, etat.st_ino) != (cible.st_dev, cible.st_ino):
            return etat
        champs = list(etat)[:10]
        champs[4] = etat.st_uid + 1
        return os.stat_result(champs)

    monkeypatch.setattr(os, "fstat", fstat)
    _indisponible_aux_deux(rep, r)


@pytest.mark.parametrize(
    "lecture",
    [
        lambda fd: 0,
        lambda fd: ~FS_APPEND_FL & 0xFFFF,
        lambda fd: (_ for _ in ()).throw(OSError(25, "ioctl")),
    ],
    ids=["sans-ajout-seul", "autres-drapeaux", "ioctl-en-echec"],
)
def test_relecture_journal_sans_attribut_ajout_seul(rep, lecture):
    r = _deux(rep)
    _indisponible_aux_deux(rep, r, lire_attributs=lecture)


def test_relecture_l_attribut_est_lu_sur_le_descripteur_du_journal(rep):
    r = _deux(rep)
    cible = os.stat(rep_(rep))
    vus = []

    def lecture(fd):
        assert type(fd) is int
        etat = os.fstat(fd)
        vus.append((etat.st_dev, etat.st_ino))
        return FS_APPEND_FL

    repere_(rep, lire_attributs=lecture)
    lire(rep, r, lire_attributs=lecture)
    assert vus == [(cible.st_dev, cible.st_ino)] * 2


# --- Verrou : attente bornee -----------------------------------------------------

TENANT = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(fd, getattr(fcntl, sys.argv[2]))
sys.stdout.write("pret\\n")
sys.stdout.flush()
sys.stdin.read()
"""


class Tenant:
    """Un autre processus qui tient un flock sur `fichier` jusqu'a `liberer`."""

    def __init__(self, fichier, verrou):
        self.p = subprocess.Popen(
            [sys.executable, "-I", "-c", TENANT, str(fichier), verrou],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )

    def __enter__(self):
        assert self.p.stdout.readline() == b"pret\n"
        return self

    def liberer(self):
        if self.p.stdin and not self.p.stdin.closed:
            self.p.stdin.close()
        self.p.wait(timeout=30)

    def __exit__(self, *exc):
        try:
            self.liberer()
        finally:
            if self.p.poll() is None:
                self.p.kill()
        self.p.stdout.close()


class Horloge:
    """Horloge injectee : rend `valeurs` dans l'ordre, puis la derniere + 1 a chaque
    appel ; `rappel(n)` est appele avant le n-ieme rendu."""

    def __init__(self, valeurs, rappel=None):
        self.valeurs = list(valeurs)
        self.rendues = []
        self.rappel = rappel

    def __call__(self):
        if self.rappel:
            self.rappel(len(self.rendues))
        if self.valeurs:
            v = self.valeurs.pop(0)
        else:
            v = self.rendues[-1] + 1
        if len(self.rendues) > 1000:
            raise AssertionError("attente sans borne")
        self.rendues.append(v)
        return v


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_relecture_verrou_exclusif_tenu_attente_bornee_puis_indisponible(rep, appel):
    r = _deux(rep)
    horloge = Horloge([0.0, 0.5, 1.0, 1.5, 1.9, 1.99, 2.5])
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    debut = time.monotonic()
    with Tenant(rep_(rep), "LOCK_EX"), pytest.raises(JournalIndisponible):
        if appel == "reperer":
            repere_(rep, horloge=horloge)
        else:
            lire(rep, r, horloge=horloge)
    # L'attente se mesure sur l'horloge injectee, pas sur la vraie.
    assert time.monotonic() - debut < 1.5
    # Pas d'abandon avant 2 s de l'horloge, ni d'attente bien au-dela.
    assert max(horloge.rendues) >= ATTENTE_VERROU_S
    assert max(horloge.rendues) <= 3.5
    assert descripteurs() == avant


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_relecture_verrou_libere_pendant_l_attente_passe(rep, appel):
    r = _deux(rep)
    with Tenant(rep_(rep), "LOCK_EX") as tenant:

        def rappel(n):
            if n == 3:
                tenant.liberer()

        horloge = Horloge([0.0, 0.1, 0.2, 0.3, 0.4, 0.5], rappel)
        if appel == "reperer":
            assert repere_(rep, horloge=horloge).taille == os.stat(rep_(rep)).st_size
        else:
            assert len(lire(rep, r, horloge=horloge)) == 1
    assert max(horloge.rendues) < ATTENTE_VERROU_S


# --- Fenetre : JournalAltere et borne --------------------------------------------


def _altere(rep, r, ligne=None):
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(JournalAltere) as erreur:
        lire(rep, r)
    assert descripteurs() == avant
    if ligne is not None:
        assert erreur.value.ligne == ligne
    return erreur.value


def test_relecture_journal_remplace_par_un_autre_fichier(rep, tmp_path):
    r = _deux(rep)
    neuf = tmp_path / "neuf.jsonl"
    neuf.write_bytes(rep_(rep).read_bytes())
    neuf.chmod(0o600)
    os.replace(neuf, rep_(rep))
    assert os.stat(rep_(rep)).st_ino != r.ino
    _altere(rep, r, 0)


def test_relecture_repere_d_un_autre_peripherique(rep):
    r = _deux(rep)
    _altere(rep, Repere(r.dev + 1, r.ino, r.taille), 0)


def test_relecture_journal_raccourci(rep):
    r = _deux(rep)
    os.truncate(rep_(rep), r.taille - 1)
    _altere(rep, r, 0)


def test_relecture_journal_raccourci_a_une_frontiere_de_ligne(rep):
    remplir(rep, 0, 2)
    r = repere_(rep)
    premiere = rep_(rep).read_bytes().split(b"\n")[0] + b"\n"
    os.truncate(rep_(rep), len(premiere))
    _altere(rep, r, 0)


def test_relecture_fenetre_au_dela_de_la_borne_est_indisponible(rep):
    r = repere_(rep)
    remplir(rep, 0, 2)
    taille = os.stat(rep_(rep)).st_size
    with pytest.raises(JournalIndisponible):
        lire(rep, r, maximum=taille - 1)


def test_relecture_queue_sans_fin_de_ligne(rep):
    r = _deux(rep)
    with open(rep_(rep), "ab") as f:
        f.write(b'{"v":2')
    _altere(rep, r, 0)


def test_relecture_derniere_ligne_coupee_net_avant_sa_fin(rep):
    r = _deux(rep)
    contenu = rep_(rep).read_bytes()
    rep_(rep).write_bytes(contenu[:-1])  # meme inode, plus de `\n` final
    _altere(rep, r, 0)


def test_relecture_repere_au_milieu_d_une_ligne(rep):
    remplir(rep, 0, 2)
    premiere = len(rep_(rep).read_bytes().split(b"\n")[0]) + 1
    etat = os.stat(rep_(rep))
    _altere(rep, Repere(etat.st_dev, etat.st_ino, premiere + 10), 0)


def test_relecture_repere_au_dela_de_la_fin(rep):
    remplir(rep, 0, 1)
    etat = os.stat(rep_(rep))
    _altere(rep, Repere(etat.st_dev, etat.st_ino, etat.st_size + 1), 0)


def test_relecture_reperer_sur_une_queue_tronquee_est_altere(rep):
    remplir(rep, 0, 1)
    with open(rep_(rep), "ab") as f:
        f.write(b'{"v":2,"t":')
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(JournalAltere):
        repere_(rep)
    assert descripteurs() == avant


def test_relecture_reperer_sur_une_queue_non_conforme_est_altere(rep):
    rep_(rep).write_bytes(b'{"v":2}\n')
    with pytest.raises(JournalAltere):
        repere_(rep)


def _lignes(rep):
    return rep_(rep).read_bytes().split(b"\n")[:-1]


def _reecrire(rep, lignes):
    """Reecrit le journal sur place (meme inode) : seul un banc le peut, root ayant
    pose +a en exploitation."""
    rep_(rep).write_bytes(b"".join(ligne + b"\n" for ligne in lignes))


def test_relecture_ligne_de_la_fenetre_non_rebatissable(rep):
    r = _deux(rep)
    remplir(rep, 2, 3)
    lignes = _lignes(rep)
    lignes[2] = json.dumps(json.loads(lignes[2])).encode()  # blancs ajoutes
    _reecrire(rep, lignes)
    _altere(rep, r, 2)


def test_relecture_ligne_de_la_fenetre_aux_valeurs_retouchees(rep):
    r = _deux(rep)
    lignes = _lignes(rep)
    lignes[1] = lignes[1].replace(b'"verdict":"permis"', b'"verdict":"refuse"')
    _reecrire(rep, lignes)
    _altere(rep, r, 1)


def test_relecture_ligne_supprimee_dans_la_fenetre(rep):
    r = _deux(rep)
    remplir(rep, 2, 4)
    lignes = _lignes(rep)
    del lignes[2]
    _reecrire(rep, lignes)
    _altere(rep, r, 2)


def test_relecture_lignes_permutees_dans_la_fenetre(rep):
    r = _deux(rep)
    remplir(rep, 2, 3)
    lignes = _lignes(rep)
    lignes[1], lignes[2] = lignes[2], lignes[1]
    _reecrire(rep, lignes)
    _altere(rep, r, 1)


def test_relecture_ligne_d_avant_le_repere_retouchee_rompt_la_premiere(rep):
    # La premiere ligne de la fenetre chaine a la ligne qui precede le repere : une
    # retouche conforme de cette derniere (meme longueur) doit se voir.
    r = _deux(rep)
    lignes = _lignes(rep)
    retouchee = lignes[0].replace(b"toolu_000", b"toolu_999")
    assert retouchee != lignes[0] and len(retouchee) == len(lignes[0])
    lignes[0] = retouchee
    _reecrire(rep, lignes)
    _altere(rep, r, 1)


def test_relecture_premiere_ligne_hors_chaine_initiale(rep):
    r = repere_(rep)
    remplir(rep, 0, 2)
    lignes = _lignes(rep)
    _reecrire(rep, lignes[1:])
    _altere(rep, r, 1)


def test_relecture_ligne_vide_dans_la_fenetre(rep):
    r = _deux(rep)
    with open(rep_(rep), "ab") as f:
        f.write(b"\n")
    _altere(rep, r, 2)


def test_relecture_ligne_trop_longue_dans_la_fenetre(rep):
    r = _deux(rep)
    with open(rep_(rep), "ab") as f:
        f.write(b"x" * (LIGNE_MAX + 10) + b"\n")
    _altere(rep, r, 2)


def test_relecture_ligne_de_l_ancienne_version_dans_la_fenetre(rep):
    r = _deux(rep)
    derniere = _lignes(rep)[-1]
    v1 = Entree(**{**vars(_entree(5)), "principal": None})
    with open(rep_(rep), "ab") as f:
        f.write(journal._ligne(v1, hashlib.sha256(derniere).hexdigest()))
    # Conforme a l'ancienne grammaire et chainee : seule sa version la refuse.
    _altere(rep, r, 2)


def test_relecture_altere_ne_porte_aucune_valeur_du_journal(rep):
    r = _deux(rep)
    lignes = _lignes(rep)
    lignes[1] = lignes[1].replace(b'"verdict":"permis"', b'"verdict":"TEMOIN_q8Zr4"')
    _reecrire(rep, lignes)
    erreur = _altere(rep, r)
    assert "TEMOIN" not in str(erreur) and "TEMOIN" not in repr(erreur)
    assert "toolu" not in str(erreur)


# --- V0-2c2 : version 3 et `arret_en_erreur` (registre V0-2c, contrat S5) ---------
#
# La relecture lit une fenetre de lignes v2 (journal d'avant la cle `erreur`), puis v3,
# jamais une v2 apres une v3 ; une ligne `arret_en_erreur` se relit comme les autres.
# Les lignes v2 sont celles figees dans `donnees/journal_v2.jsonl` (ecrites par
# main@eb83f7e) ; la v3 s'ecrit par `journal.ecrire`.

JOURNAL_V2 = tuple(
    (Path(__file__).parent / "donnees" / "journal_v2.jsonl").read_bytes().splitlines()
)


def _sha(ligne):
    return hashlib.sha256(ligne).hexdigest()


def _rechainer(lignes, prec=PREC_INITIAL):
    """`lignes` (sans fin de ligne) dont chaque `prec` porte la precedente."""
    sorties = []
    for ligne in lignes:
        donnees = json.loads(ligne)
        donnees["prec"] = prec
        brut = json.dumps(donnees, separators=(",", ":")).encode()
        sorties.append(brut)
        prec = _sha(brut)
    return sorties


def _ajouter(rep, lignes):
    """Ajoute `lignes` (sans fin de ligne) rechainees sur la derniere du journal."""
    existantes = _lignes(rep)
    prec = _sha(existantes[-1]) if existantes else PREC_INITIAL
    with open(rep_(rep), "ab") as f:
        f.write(b"".join(x + b"\n" for x in _rechainer(lignes, prec)))


def _arret(**champs):
    base = {
        "evenement": Evenement.ARRET_EN_ERREUR,
        "outil": "-",
        "classe": SansObjet.SANS_OBJET,
        "verdict": Constat.CONSTATE,
        "empreinte_entree": "-",
        "tool_use_id": "-",
        "erreur": "server_error",
    }
    base.update(champs)
    return _entree(**base)


def test_c2_relecture_d_un_journal_v2_ancien_depuis_zero(rep):
    r = repere_(rep)
    assert r.taille == 0
    _ajouter(rep, JOURNAL_V2)
    assert _lignes(rep) == list(JOURNAL_V2)  # les octets figes, tels quels
    entrees = lire(rep, r)
    assert len(entrees) == len(JOURNAL_V2)
    assert [e.evenement.value for e in entrees] == [
        json.loads(x)["evenement"] for x in JOURNAL_V2
    ]
    # Une ligne relue d'avant la cle `erreur` n'en porte pas.
    assert all(e.erreur is None for e in entrees)


def test_c2_relecture_d_un_journal_v2_puis_v3_dans_la_fenetre(rep):
    r = repere_(rep)
    _ajouter(rep, JOURNAL_V2[:3])
    nouvelles = [_entree(7), _arret()]
    for e in nouvelles:
        ecrire(rep, e)
    entrees = lire(rep, r)
    assert len(entrees) == 5
    assert entrees[3:] == tuple(nouvelles)
    assert [e.erreur for e in entrees] == [None, None, None, "-", "server_error"]


def test_c2_relecture_repere_sur_une_v2_puis_fenetre_v3(rep):
    _ajouter(rep, JOURNAL_V2)
    r = repere_(rep)
    nouvelles = [_arret(), _entree(1)]
    for e in nouvelles:
        ecrire(rep, e)
    assert lire(rep, r) == tuple(nouvelles)


def test_c2_relecture_une_v2_apres_une_v3_dans_la_fenetre_est_alteree(rep):
    r = repere_(rep)
    ecrire(rep, _entree(0))
    _ajouter(rep, JOURNAL_V2[:1])
    _altere(rep, r, 2)
    # Temoin : la meme v2 avant la v3 se relit.
    rep_(rep).write_bytes(b"")
    r = repere_(rep)
    _ajouter(rep, JOURNAL_V2[:1])
    ecrire(rep, _entree(0))
    assert len(lire(rep, r)) == 2


def test_c2_relecture_une_v2_juste_apres_un_repere_pose_sur_une_v3_est_alteree(rep):
    # Contrat S5 : une v2 apres une v3 est refusee, que la v3 soit dans la fenetre ou
    # la ligne d'avant le repere (comme `verifier_chaine` le refuse).
    ecrire(rep, _entree(0))
    r = repere_(rep)
    _ajouter(rep, JOURNAL_V2[:1])
    with pytest.raises(JournalAltere):
        verifier_chaine(rep_(rep))
    _altere(rep, r)


def test_c2_relecture_une_v1_dans_la_fenetre_est_alteree(rep):
    r = repere_(rep)
    _ajouter(rep, JOURNAL_V1[:1])
    _altere(rep, r)


def test_c2_relecture_une_v1_juste_apres_un_repere_pose_sur_une_v1_est_alteree(rep):
    _ajouter(rep, JOURNAL_V1[:1])
    r = repere_(rep)
    _ajouter(rep, JOURNAL_V1[1:2])
    _altere(rep, r)


def test_c2_relecture_rend_les_arrets_en_erreur_entre_les_autres_lignes(rep):
    remplir(rep, 0, 1)
    r = repere_(rep)
    attendues = [
        _entree(1),
        _arret(),
        _arret(session="0dd-77", principal="sophia", erreur="hors_liste"),
        _arret(
            motif=Motif.ENTREE_INVALIDE,
            erreur="-",
            session="-",
            appelant="-",
            mode="-",
        ),
        _entree(2),
    ]
    for e in attendues:
        ecrire(rep, e)
    assert lire(rep, r) == tuple(attendues)


def test_c2_relecture_une_v2_forgee_en_arret_en_erreur_est_alteree(rep):
    r = repere_(rep)
    donnees = json.loads(JOURNAL_V2[0])
    donnees.update(
        evenement="arret_en_erreur",
        outil="-",
        classe="sans_objet",
        verdict="constate",
        empreinte_entree="-",
        tool_use_id="-",
    )
    _ajouter(rep, [json.dumps(donnees, separators=(",", ":")).encode()])
    _altere(rep, r, 1)


# --- Ecrivains concurrents -------------------------------------------------------

ECRIVAIN = """
import sys
from pathlib import Path
from sophia.journal import FS_APPEND_FL, Entree, Evenement, ecrire, empreinte
from sophia.politique import ClasseAction, Verdict

numero = int(sys.argv[2])
sys.stdout.write("pret\\n")
sys.stdout.flush()
sys.stdin.read()
for i in range(int(sys.argv[3])):
    ecrire(Path(sys.argv[1]), Entree(
        evenement=Evenement.AVANT_OUTIL, session="5e55-10", principal="lecteur",
        appelant="principal", outil="StructuredOutput", classe=ClasseAction.SORTIE,
        verdict=Verdict.PERMIS, motif=None, mode="dontAsk",
        empreinte_entree=empreinte([numero, i]),
        tool_use_id=f"toolu_{numero}_{i}",
    ), lire_attributs=lambda descripteur: FS_APPEND_FL)
"""
ECRIVAINS = 3
PAR_ECRIVAIN = 150


def test_relecture_pendant_des_ecritures_d_autres_processus(rep):
    remplir(rep, 0, 2)
    r = repere_(rep)
    processus = [
        subprocess.Popen(
            [sys.executable, "-c", ECRIVAIN, str(rep), str(n), str(PAR_ECRIVAIN)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n in range(ECRIVAINS)
    ]
    vues = []
    try:
        for p in processus:
            assert p.stdout.readline() == b"pret\n"
        for p in processus:
            p.stdin.close()
        while any(p.poll() is None for p in processus):
            vues.append(lire(rep, r))
            # Un repere pris pendant les ecritures tombe entre deux lignes.
            intermediaire = repere_(rep)
            lire(rep, intermediaire)
        for p in processus:
            _, erreur = p.communicate(timeout=60)
            assert p.returncode == 0, erreur.decode(errors="replace")[-400:]
    finally:
        for p in processus:
            if p.poll() is None:
                p.kill()
    finale = lire(rep, r)
    total = ECRIVAINS * PAR_ECRIVAIN
    assert len(finale) == total
    assert {e.tool_use_id for e in finale} == {
        f"toolu_{n}_{i}" for n in range(ECRIVAINS) for i in range(PAR_ECRIVAIN)
    }
    for vue in vues:
        assert finale[: len(vue)] == vue
    assert verifier_chaine(rep_(rep)) == total + 2


# V0-2c2 : un ecrivain d'arrets en erreur parmi les autres ; chaque arret se
# reconnait a sa session (ni identifiant d'appel ni empreinte).
ECRIVAIN_ARRET = """
import sys
from pathlib import Path
from sophia.journal import FS_APPEND_FL, Constat, Entree, Evenement, SansObjet, ecrire

numero = int(sys.argv[2])
sys.stdout.write("pret\\n")
sys.stdout.flush()
sys.stdin.read()
for i in range(int(sys.argv[3])):
    ecrire(Path(sys.argv[1]), Entree(
        evenement=Evenement.ARRET_EN_ERREUR, session=f"a{numero:03x}-{i:03x}",
        principal="lecteur", appelant="principal", outil="-",
        classe=SansObjet.SANS_OBJET, verdict=Constat.CONSTATE, motif=None,
        mode="dontAsk", empreinte_entree="-", tool_use_id="-", erreur="rate_limit",
    ), lire_attributs=lambda descripteur: FS_APPEND_FL)
"""


def test_c2_relecture_pendant_des_ecritures_meleees_d_arrets_en_erreur(rep):
    remplir(rep, 0, 2)
    r = repere_(rep)
    scripts = [ECRIVAIN, ECRIVAIN_ARRET, ECRIVAIN]
    processus = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(rep), str(n), str(PAR_ECRIVAIN)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n, script in enumerate(scripts)
    ]
    vues = []
    try:
        for p in processus:
            assert p.stdout.readline() == b"pret\n"
        for p in processus:
            p.stdin.close()
        while any(p.poll() is None for p in processus):
            vues.append(lire(rep, r))
            lire(rep, repere_(rep))
        for p in processus:
            _, erreur = p.communicate(timeout=60)
            assert p.returncode == 0, erreur.decode(errors="replace")[-400:]
    finally:
        for p in processus:
            if p.poll() is None:
                p.kill()
    finale = lire(rep, r)
    assert len(finale) == len(scripts) * PAR_ECRIVAIN
    arrets = [e for e in finale if e.evenement is Evenement.ARRET_EN_ERREUR]
    assert {e.session for e in arrets} == {
        f"a{1:03x}-{i:03x}" for i in range(PAR_ECRIVAIN)
    }
    assert all(e.erreur == "rate_limit" for e in arrets)
    assert {e.tool_use_id for e in finale if e not in arrets} == {
        f"toolu_{n}_{i}" for n in (0, 2) for i in range(PAR_ECRIVAIN)
    }
    for vue in vues:
        assert finale[: len(vue)] == vue
    assert verifier_chaine(rep_(rep)) == len(finale) + 2


# --- Correctifs V1 a V6 (registre sophia-sl4b1b2, passe adverse 1/3) -------------
#
# V1 : des ecrivains `LOCK_EX` qui se passent le verrou sans trou n'affament plus le
# verrou partage ; attente toujours bornee a `ATTENTE_VERROU_S`, hors du fil principal
# aussi ; le code de sortie de l'attente n'est jamais cru. V5 : une fermeture en
# echec ne remplace pas l'exception typee en vol, et sans exception en vol elle est
# `JournalIndisponible`. V6 : SIGCHLD ignore, l'attente est refusee. M27 : la
# relecture ouvre en lecture seule. Bancs reels bornes, aucun au-dela de ~5 s.

ECRIVAIN_CONTINU = """
import os, sys, time
from pathlib import Path
from sophia.journal import FS_APPEND_FL, Entree, Evenement, ecrire, empreinte
from sophia.politique import ClasseAction, Verdict

# fsync rallonge de 20 ms : chaque ecriture tient le verrou exclusif ~20 ms, et des
# ecrivains continus se le passent sans trou (famine.py, passe adverse 1/3).
reel = os.fsync
os.fsync = lambda fd: (time.sleep(0.02), reel(fd))[1]
numero = int(sys.argv[2])
fin = time.monotonic() + float(sys.argv[3])
i = 0
sys.stdout.write("pret\\n")
sys.stdout.flush()
while time.monotonic() < fin and not os.path.exists(sys.argv[4]):
    ecrire(Path(sys.argv[1]), Entree(
        evenement=Evenement.AVANT_OUTIL, session="5e55-10", principal="lecteur",
        appelant="principal", outil="StructuredOutput", classe=ClasseAction.SORTIE,
        verdict=Verdict.PERMIS, motif=None, mode="dontAsk",
        empreinte_entree=empreinte([numero, i]), tool_use_id=f"toolu_{numero}_{i}",
    ), lire_attributs=lambda descripteur: FS_APPEND_FL)
    i += 1
"""


def _enfants():
    """Les processus enfants de ce processus, tous fils confondus."""
    enfants = set()
    for tache in os.listdir("/proc/self/task"):
        with open(f"/proc/self/task/{tache}/children") as f:
            enfants.update(f.read().split())
    return enfants


def _lignes_au_journal(rep):
    return rep_(rep).read_bytes().count(b"\n")


# Echeance genereuse de la sonde de contention : un runner CI lent met des
# secondes a faire tourner la file d'ecrivains (vu 5 lignes seulement autour de
# l'appel, runs 45006605189 et 44750752990). Elle ne borne que la precondition
# d'AVANT l'appel, jamais l'appel mesure.
SONDE_CONTENTION_S = 15
# Contention reelle avant l'appel : plus de `SEUIL_CONTENTION` lignes ecrites
# depuis le depart des ecrivains, la file tourne.
SEUIL_CONTENTION = 5
# Pendant l'appel, la fenetre est l'appel lui-meme (30-80 ms en local, une ecriture
# tient le verrou ~20 ms) : au moins une ecriture achevee dedans prouve que les
# ecrivains se passaient le verrou exclusif pendant que le lecteur le cherchait.
# `SEUIL_CONTENTION` y est inatteignable par un lecteur correct (1 a 4 lignes vues).
SEUIL_PENDANT_APPEL = 0


def _ecrivains_vivants(processus):
    """Un ecrivain mort n'est pas de la lenteur : il fait echouer, il ne saute pas."""
    morts = [p.returncode for p in processus if p.poll() is not None]
    assert not morts, f"ecrivain sorti avant l'arret : {morts}"


def _contention_ou_saut(rep, plancher, processus):
    """AVANT l'appel seulement : attend, bornee, plus de `plancher + SEUIL_CONTENTION`
    lignes au journal ; sinon saute (la file d'ecrivains n'a jamais tourne).

    Jamais apres l'appel : une attente apres coup serait satisfaite par des lignes
    ecrites une fois l'appel fini, et un saut y masquerait la duree mesuree."""
    fin = time.monotonic() + SONDE_CONTENTION_S
    while _lignes_au_journal(rep) <= plancher + SEUIL_CONTENTION:
        _ecrivains_vivants(processus)
        if time.monotonic() >= fin:
            pytest.skip(
                f"pas de contention reelle en {SONDE_CONTENTION_S} s "
                f"(runner trop lent) : {_lignes_au_journal(rep)} lignes, "
                f"plancher {plancher}"
            )
        time.sleep(0.01)


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
@pytest.mark.parametrize("ecrivains", [2, 3, 4])
def test_v1_des_ecrivains_continus_n_affament_pas_le_verrou_partage(
    rep, tmp_path, ecrivains, appel
):
    r = _deux(rep)
    arret = tmp_path / "arret"
    processus = [
        subprocess.Popen(
            # Duree de vie de 60 s : simple filet, l'arret les arrete ; 4 s
            # epuisait la fenetre avant la contention sur runner lent.
            [
                sys.executable,
                "-c",
                ECRIVAIN_CONTINU,
                str(rep),
                str(n),
                "60",
                str(arret),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n in range(ecrivains)
    ]
    try:
        for p in processus:
            assert p.stdout.readline() == b"pret\n"
        # La file d'ecrivains est en marche avant l'appel (attente bornee)...
        _contention_ou_saut(rep, _lignes_au_journal(rep), processus)
        # ... puis l'appel, encadre par deux comptages sans attente.
        avant = _lignes_au_journal(rep)
        debut = time.monotonic()
        if appel == "reperer":
            repere_(rep)
        else:
            lire(rep, r)
        duree = time.monotonic() - debut
        apres = _lignes_au_journal(rep)
        _ecrivains_vivants(processus)
    finally:
        arret.touch()
        for p in processus:
            try:
                p.wait(timeout=10)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                p.stdout.close()
                p.stderr.close()
    # Le contrat garde, evalue AVANT tout saut : un lecteur qui tient le verrou
    # au-dela de la borne (ATTENTE_VERROU_S / 2) echoue ici, il ne saute jamais ;
    # un maintien plus court passe (mesure : 0,5 s sous verrou, 6/6 verts).
    # Avant V1 : `JournalIndisponible` a 2,00 s des 2 ecrivains. Bien avant la borne.
    assert duree < ATTENTE_VERROU_S / 2
    assert all(p.returncode == 0 for p in processus)
    # Duree dans la borne mais sans ecrivain actif pendant l'appel : le banc n'a
    # rien prouve, il saute (runner trop lent), il ne passe pas a vide.
    if apres <= avant + SEUIL_PENDANT_APPEL:
        pytest.skip(
            f"pas de contention pendant l'appel : {apres - avant} lignes en "
            f"{duree:.3f} s (seuil {SEUIL_PENDANT_APPEL})"
        )


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_v1_ecrivain_arrete_sous_verrou_hors_fil_principal_indisponible_a_2_s(
    rep, appel
):
    r = _deux(rep)
    with Tenant(rep_(rep), "LOCK_EX") as tenant:
        os.kill(tenant.p.pid, signal.SIGSTOP)
        try:
            gc.collect()  # voir le commentaire de tete
            avant_fd = descripteurs()
            avant_enfants = _enfants()
            vu = {}

            def appeler():
                debut = time.monotonic()
                try:
                    if appel == "reperer":
                        repere_(rep)
                    else:
                        lire(rep, r)
                except (JournalIndisponible, JournalAltere, OSError) as erreur:
                    vu["erreur"] = erreur
                vu["duree"] = time.monotonic() - debut

            fil = threading.Thread(target=appeler)
            fil.start()
            fil.join(timeout=4)
            assert not fil.is_alive(), "attente sans borne hors du fil principal"
            assert isinstance(vu.get("erreur"), JournalIndisponible)
            assert ATTENTE_VERROU_S * 0.95 <= vu["duree"] < ATTENTE_VERROU_S + 1
            assert descripteurs() == avant_fd
            assert _enfants() == avant_enfants
        finally:
            os.kill(tenant.p.pid, signal.SIGCONT)


def _attente_sous_verrou(rep, appel, r, panne):
    """`appel` pendant qu'un autre processus tient `LOCK_EX`, `panne()` posee une fois
    le tenant lance ; rend l'exception et la duree reelle."""
    gc.collect()  # voir le commentaire de tete
    avant_fd = descripteurs()
    avant_enfants = _enfants()
    with Tenant(rep_(rep), "LOCK_EX"):
        panne()
        debut = time.monotonic()
        with pytest.raises(JournalIndisponible) as erreur:
            if appel == "reperer":
                repere_(rep)
            else:
                lire(rep, r)
        duree = time.monotonic() - debut
    assert descripteurs() == avant_fd
    assert _enfants() == avant_enfants
    return erreur.value, duree


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
@pytest.mark.parametrize(
    "executable", ["", "/inexistant/python", "fichier-non-executable"]
)
def test_v1_attente_impossible_a_lancer_est_indisponible(
    rep, tmp_path, monkeypatch, appel, executable
):
    r = _deux(rep)
    if executable == "fichier-non-executable":
        cible = tmp_path / "python"
        cible.write_text("")
        cible.chmod(0o600)
        executable = str(cible)
    _, duree = _attente_sous_verrou(
        rep, appel, r, lambda: monkeypatch.setattr(sys, "executable", executable)
    )
    assert duree < ATTENTE_VERROU_S / 2


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
@pytest.mark.parametrize(
    "prise",
    ["pass", "import sys; sys.exit(0)", "import os; os._exit(0)"],
    ids=["rien", "exit-0", "_exit-0"],
)
def test_v1_attente_sortie_a_zero_sans_verrou_est_refusee(
    rep, monkeypatch, appel, prise
):
    # Le code de sortie de l'attente n'est jamais cru : sorti a 0 sans tenir le
    # verrou, le journal reste verrouille par un autre et rien n'est rendu.
    r = _deux(rep)
    _, duree = _attente_sous_verrou(
        rep, appel, r, lambda: monkeypatch.setattr(journal, "_PRISE_PARTAGEE", prise)
    )
    assert duree < ATTENTE_VERROU_S / 2


# --- V5 : fermeture en echec ------------------------------------------------------


class FermetureEnEchec:
    """`os.close` qui ferme vraiment, puis echoue, sur le seul descripteur du journal
    (celui que recoit `lire_attributs`)."""

    def __init__(self, monkeypatch):
        self.descripteurs = set()
        self.erreurs = []
        reelle = os.close

        def fermer(fd):
            reelle(fd)
            if fd in self.descripteurs:
                erreur = OSError(5, "fermeture simulee en echec")
                self.erreurs.append(erreur)
                raise erreur

        monkeypatch.setattr(journal.os, "close", fermer)

    def lire_attributs(self, fd):
        self.descripteurs.add(fd)
        return FS_APPEND_FL


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_v5_fermeture_en_echec_sans_exception_en_vol_est_indisponible(
    rep, monkeypatch, appel
):
    r = _deux(rep)
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    panne = FermetureEnEchec(monkeypatch)
    with pytest.raises(JournalIndisponible) as erreur:
        if appel == "reperer":
            repere_(rep, lire_attributs=panne.lire_attributs)
        else:
            lire(rep, r, lire_attributs=panne.lire_attributs)
    assert len(panne.erreurs) == 1
    assert erreur.value.__cause__ is panne.erreurs[0]
    assert descripteurs() == avant


def _queue_tronquee(rep):
    with open(rep_(rep), "ab") as f:
        f.write(b'{"v": 2')


@pytest.mark.parametrize(
    "cas",
    ["reperer-altere", "relire-remplace", "relire-raccourci", "relire-au-dela"],
)
def test_v5_fermeture_en_echec_ne_remplace_pas_l_exception_en_vol(
    rep, tmp_path, monkeypatch, cas
):
    r = _deux(rep)
    if cas == "reperer-altere":
        _queue_tronquee(rep)
        attendue = JournalAltere
    elif cas == "relire-remplace":
        r = Repere(r.dev, r.ino + 1, r.taille)
        attendue = JournalAltere
    elif cas == "relire-raccourci":
        r = Repere(r.dev, r.ino, os.stat(rep_(rep)).st_size + 1)
        attendue = JournalAltere
    else:
        attendue = JournalIndisponible
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    panne = FermetureEnEchec(monkeypatch)
    with pytest.raises(attendue) as erreur:
        if cas == "reperer-altere":
            repere_(rep, lire_attributs=panne.lire_attributs)
        else:
            lire(rep, r, maximum=1, lire_attributs=panne.lire_attributs)
    # La fermeture a bien echoue, et ce n'est pas elle qui sort.
    assert len(panne.erreurs) == 1
    assert erreur.value.__cause__ is not panne.erreurs[0]
    assert erreur.value.__context__ is not panne.erreurs[0]
    if attendue is JournalAltere:
        assert erreur.value.ligne == 0
    assert descripteurs() == avant


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_v5_fermeture_en_echec_apres_un_verrou_non_obtenu_laisse_sortir_le_refus(
    rep, monkeypatch, appel
):
    r = _deux(rep)
    panne = FermetureEnEchec(monkeypatch)
    horloge = Horloge([0.0, 0.5, 1.0, 2.5])
    with Tenant(rep_(rep), "LOCK_EX"), pytest.raises(JournalIndisponible) as erreur:
        if appel == "reperer":
            repere_(rep, horloge=horloge, lire_attributs=panne.lire_attributs)
        else:
            lire(rep, r, horloge=horloge, lire_attributs=panne.lire_attributs)
    assert len(panne.erreurs) == 1
    assert erreur.value.__cause__ is not panne.erreurs[0]
    assert erreur.value.__context__ is not panne.erreurs[0]


# --- V6 : SIGCHLD ignore ----------------------------------------------------------


@pytest.fixture
def sigchld_ignore():
    precedent = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGCHLD, precedent)


def test_v6_sigchld_ignore_journal_libre_passe(rep, sigchld_ignore):
    remplir(rep, 0, 1)
    r = repere_(rep)
    remplir(rep, 1, 3)
    assert len(lire(rep, r)) == 2
    assert repere_(rep).taille == os.stat(rep_(rep)).st_size


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_v6_sigchld_ignore_verrou_tenu_est_indisponible_sans_attendre(
    rep, monkeypatch, appel
):
    r = _deux(rep)
    gc.collect()  # voir le commentaire de tete
    avant_fd = descripteurs()
    with Tenant(rep_(rep), "LOCK_EX"):
        lances = []
        reel = subprocess.Popen

        def espion(*a, **kw):
            lances.append(a)
            return reel(*a, **kw)

        monkeypatch.setattr(journal.subprocess, "Popen", espion)
        precedent = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        try:
            debut = time.monotonic()
            with pytest.raises(JournalIndisponible):
                if appel == "reperer":
                    repere_(rep)
                else:
                    lire(rep, r)
            duree = time.monotonic() - debut
        finally:
            signal.signal(signal.SIGCHLD, precedent)
            monkeypatch.setattr(journal.subprocess, "Popen", reel)
    assert duree < ATTENTE_VERROU_S / 4
    assert lances == []
    assert descripteurs() == avant_fd


# --- M27 : la relecture est en lecture seule -------------------------------------


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_m27_la_relecture_ouvre_le_journal_en_lecture_seule(rep, appel):
    import errno
    import fcntl

    r = _deux(rep)
    vus = []

    def lecture(fd):
        acces = fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE
        try:
            os.write(fd, b"x")
        except OSError as erreur:
            ecrit = erreur.errno
        else:
            ecrit = None
        vus.append((acces, ecrit))
        return FS_APPEND_FL

    taille = os.stat(rep_(rep)).st_size
    if appel == "reperer":
        repere_(rep, lire_attributs=lecture)
    else:
        lire(rep, r, lire_attributs=lecture)
    assert vus == [(os.O_RDONLY, errno.EBADF)]
    assert os.stat(rep_(rep)).st_size == taille


# --- X1 : journal sur un descripteur <= 2 ; X2 : interpreteur inconnu ---------------
# X1 : l'auxiliaire du verrou recoit une copie du descripteur, de numero >= 3, fermee
# ici sur tous les chemins ; un journal ouvert sur 0, 1 ou 2 ne doit pas etre ecrase
# par les redirections du lancement (verrou pris sur /dev/null, refus immediat).
# X2 : `sys.executable` None ou vide -> `JournalIndisponible`, jamais une exception
# brute ; un echec de lancement (`SubprocessError` comprise) l'est aussi.

# Tenant bref : tient LOCK_EX 0,3 s apres avoir annonce `pret`, puis relache.
TENANT_BREF = """
import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_EX)
os.write(1, b"pret\\n")
time.sleep(0.3)
"""

# Appelant a stdin/stdout fermes (le processus de pytest garde les siens) : le journal
# s'ouvre sur 0 ou 1. Rend un JSON sur stderr (fd 2).
APPELANT_FD_BAS = """
import json, os, subprocess, sys, time
from pathlib import Path
from sophia import journal
from sophia.journal import FS_APPEND_FL, JournalIndisponible, Repere

rep, appel, mode, dev, ino, taille, tenant_src = sys.argv[1:8]
fichier = Path(rep) / journal.FICHIER
attente = float(os.environ["ATTENTE"])
journal.ATTENTE_VERROU_S = attente
tenant = subprocess.Popen(
    [sys.executable, "-I", "-c", tenant_src, str(fichier)], stdout=subprocess.PIPE
)
assert tenant.stdout.readline() == b"pret\\n"
os.close(0)
os.close(1)
vus = []
def attributs(fd):
    vus.append(fd)
    return FS_APPEND_FL
avant = set(os.listdir("/proc/self/fd"))
debut = time.monotonic()
try:
    if appel == "reperer":
        journal.reperer(Path(rep), lire_attributs=attributs)
    else:
        journal.relire_depuis(
            Path(rep), Repere(int(dev), int(ino), int(taille)),
            maximum=2**20, lire_attributs=attributs,
        )
    resultat = "obtenu"
except JournalIndisponible as e:
    resultat = "indisponible"
duree = time.monotonic() - debut
apres = set(os.listdir("/proc/self/fd"))
tenant.kill()
tenant.wait()
os.write(2, json.dumps({"module": journal.__file__, "vus": vus, "resultat": resultat, "duree": duree,
                        "fuite": sorted(apres - avant)}).encode())
"""


def _appelant_fd_bas(rep, appel, r, tenant_src, attente):
    """Lance `APPELANT_FD_BAS` (sans `-I`, qui ignorerait PYTHONPATH : le code teste
    est celui de `journal.__file__`) ; rend sa reponse JSON. Le journal doit s'y
    ouvrir sur un descripteur <= 2 (sinon le banc ne prouve rien)."""
    src = os.path.dirname(os.path.dirname(os.path.abspath(journal.__file__)))
    sortie = subprocess.run(
        [
            sys.executable,
            "-c",
            APPELANT_FD_BAS,
            str(rep),
            appel,
            "x",
            str(r.dev),
            str(r.ino),
            str(r.taille),
            tenant_src,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={"PYTHONPATH": src, "ATTENTE": str(attente)},
        timeout=20,
        check=False,
    )
    assert sortie.returncode == 0, sortie.stderr[-500:]
    reponse = json.loads(sortie.stderr)
    assert reponse["module"] == journal.__file__, "l'enfant teste un autre code"
    assert min(reponse["vus"]) <= 2, "le journal ne s'est pas ouvert sur un fd <= 2"
    return reponse


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_x1_journal_sur_un_fd_bas_obtient_le_verrou_relache_en_cours_d_attente(
    rep, appel
):
    r = _deux(rep)
    reponse = _appelant_fd_bas(rep, appel, r, TENANT_BREF, ATTENTE_VERROU_S)
    # Avant X1 : verrou pris sur /dev/null, refus immediat. Ici : obtenu apres le
    # relachement du tenant (~0,3 s), ni avant, ni a la borne.
    assert reponse["resultat"] == "obtenu"
    assert 0.1 <= reponse["duree"] < ATTENTE_VERROU_S
    assert reponse["fuite"] == []


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_x1_journal_sur_un_fd_bas_verrou_non_obtenu_refuse_sans_fuite(rep, appel):
    r = _deux(rep)
    tenant_long = TENANT_BREF.replace("time.sleep(0.3)", "time.sleep(30)")
    reponse = _appelant_fd_bas(rep, appel, r, tenant_long, 0.6)
    assert reponse["resultat"] == "indisponible"
    # Refus a l'echeance, pas immediat (verrou sur /dev/null) : le vrai verrou est
    # attendu jusqu'a la borne.
    assert reponse["duree"] >= 0.5
    assert reponse["fuite"] == []


class PopenEspion:
    """`subprocess.Popen` qui note `pass_fds`, puis lance vraiment ou echoue."""

    def __init__(self, monkeypatch, erreur=None):
        self.pass_fds = []
        reel = subprocess.Popen

        def popen(*args, **kw):
            # Seul l'auxiliaire du verrou (`-S`) compte ; les tenants du banc passent.
            auxiliaire = "-S" in args[0]
            if auxiliaire:
                self.pass_fds.extend(kw.get("pass_fds", ()))
            if auxiliaire and erreur is not None:
                raise erreur
            return reel(*args, **kw)

        monkeypatch.setattr(journal.subprocess, "Popen", popen)

    def fermes(self):
        import fcntl

        for fd in self.pass_fds:
            with pytest.raises(OSError):
                fcntl.fcntl(fd, fcntl.F_GETFD)
        return True


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
@pytest.mark.parametrize("issue", ["succes", "echeance", "lancement"])
def test_x1_la_copie_passee_a_l_auxiliaire_est_haute_et_fermee_partout(
    rep, monkeypatch, appel, issue
):
    r = _deux(rep)
    vus = []

    def attributs(fd):
        vus.append(fd)
        return FS_APPEND_FL

    espion = PopenEspion(
        monkeypatch, OSError(24, "lancement simule") if issue == "lancement" else None
    )
    if issue == "echeance":
        monkeypatch.setattr(journal, "ATTENTE_VERROU_S", 0.5)
    gc.collect()  # voir le commentaire de tete
    avant_fd = descripteurs()
    avant_enfants = _enfants()
    if issue == "succes":
        tenant = subprocess.Popen(
            [sys.executable, "-I", "-c", TENANT_BREF, str(rep_(rep))],
            stdout=subprocess.PIPE,
        )
        assert tenant.stdout.readline() == b"pret\n"
        try:
            if appel == "reperer":
                repere_(rep, lire_attributs=attributs)
            else:
                lire(rep, r, lire_attributs=attributs)
        finally:
            tenant.wait(timeout=10)
            tenant.stdout.close()
    else:
        with Tenant(rep_(rep), "LOCK_EX"), pytest.raises(JournalIndisponible):
            if appel == "reperer":
                repere_(rep, lire_attributs=attributs)
            else:
                lire(rep, r, lire_attributs=attributs)
    assert len(espion.pass_fds) == 1
    copie = espion.pass_fds[0]
    assert copie >= 3 and copie not in vus
    assert espion.fermes()
    assert descripteurs() == avant_fd
    assert _enfants() == avant_enfants


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
@pytest.mark.parametrize("executable", [None, ""], ids=["None", "vide"])
def test_x2_interpreteur_absent_est_indisponible_sans_fuite(
    rep, monkeypatch, appel, executable
):
    r = _deux(rep)
    espion = PopenEspion(monkeypatch)
    _, duree = _attente_sous_verrou(
        rep, appel, r, lambda: monkeypatch.setattr(sys, "executable", executable)
    )
    assert duree < ATTENTE_VERROU_S / 2
    assert espion.pass_fds == []  # rien n'est lance


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_x2_subprocess_error_au_lancement_est_indisponible(rep, monkeypatch, appel):
    r = _deux(rep)
    espion = PopenEspion(monkeypatch, subprocess.SubprocessError("lancement simule"))
    _, duree = _attente_sous_verrou(rep, appel, r, lambda: None)
    assert duree < ATTENTE_VERROU_S / 2
    assert espion.pass_fds and espion.fermes()


# --- X3 : signaux masques pendant toute la phase de l'auxiliaire ------------------
# Contrat (registre sophia-sl4b1b2, « Orchestrateur apres passe adverse 3/3 », X3) :
# de la copie du descripteur a la recolte de l'auxiliaire, tous les signaux
# bloquables sont masques sur le fil appelant, puis le masque d'avant est retabli ;
# l'auxiliaire demarre avec le masque d'avant. Une exception asynchrone (gestionnaire
# qui leve, Ctrl-C) sort apres la phase, sans fuite ni verrou tenu ni blocage.
#
# Chaque banc tourne dans un processus enfant mono-fil (sans `-I`, qui ignorerait
# PYTHONPATH) : les gestionnaires et masques du processus de pytest ne sont pas
# touches. L'enfant n'a aucun autre fil : un fil qui laisserait le signal debloque le
# recevrait a la place du fil appelant (artefact du script de la passe 3/3,
# « Implementeur X3 »). Les signaux viennent d'un autre processus (rafale) ou de
# l'enfant lui-meme (Ctrl-C), jamais d'un fil.

APPELANT_SIGNAUX = r"""
import fcntl, json, os, signal, subprocess, sys, time
from pathlib import Path
from sophia import journal
from sophia.journal import FS_APPEND_FL, Repere

scenario, appel, rep, dev, ino, taille, tenant_src = sys.argv[1:8]
fichier = Path(rep) / journal.FICHIER
journal.ATTENTE_VERROU_S = float(os.environ["ATTENTE"])
signal.signal(signal.SIGINT, signal.default_int_handler)
# Masque d'origine non vide : un retablissement a l'ensemble vide se verrait.
signal.pthread_sigmask(signal.SIG_SETMASK, {signal.SIGUSR2})

def masque():
    return sorted(int(s) for s in signal.pthread_sigmask(signal.SIG_BLOCK, ()))

def sigblk(pid):
    with open(f"/proc/{pid}/status") as f:
        for ligne in f:
            if ligne.startswith("SigBlk:"):
                return int(ligne.split()[1], 16)

def enfants():
    with open(f"/proc/self/task/{os.getpid()}/children") as f:
        return set(f.read().split())

def fds():
    return set(os.listdir("/proc/self/fd"))

auxiliaires = []
reel = subprocess.Popen
def popen(*args, **kw):
    if "-S" not in args[0]:
        return reel(*args, **kw)
    if scenario == "lancement":
        raise OSError(24, "lancement simule")
    p = reel(*args, **kw)
    auxiliaires.append(p.pid)
    return p
journal.subprocess.Popen = popen

class Leve(Exception):
    pass

code_vp = journal._verrouiller_partage.__code__
levees = []
def gestionnaire(numero, cadre):
    # Ne leve que pendant `_verrouiller_partage`, une fois l'auxiliaire lance.
    if not auxiliaires:
        return
    while cadre is not None:
        if cadre.f_code is code_vp:
            # Apres la phase : masque retabli et auxiliaire deja recolte.
            levees.append([masque(), str(auxiliaires[-1]) in enfants()])
            raise Leve()
        cadre = cadre.f_back

phase = {"masque": [], "aux": [], "sigint": None, "apres_sigint": 0}
def horloge():
    if auxiliaires:
        phase["masque"].append(sigblk(os.getpid()))
        phase["aux"].append(sigblk(auxiliaires[-1]))
        if scenario == "sigint":
            if phase["sigint"] is None:
                phase["sigint"] = time.monotonic()
                os.kill(os.getpid(), signal.SIGINT)
            else:
                phase["apres_sigint"] += 1
    return time.monotonic()

tenant = reel(
    [sys.executable, "-I", "-c", tenant_src, str(fichier), "LOCK_EX"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
)
assert tenant.stdout.readline() == b"pret\n"
envoyeur = None
if scenario == "rafale":
    signal.signal(signal.SIGUSR1, gestionnaire)
    envoyeur = reel([sys.executable, "-I", "-c", ENVOYEUR, str(os.getpid())],
                    stdout=subprocess.PIPE)
    assert envoyeur.stdout.readline() == b"pret\n"

avant_masque, avant_fds, avant_enfants = masque(), fds(), enfants()
debut = time.monotonic()
try:
    if appel == "reperer":
        journal.reperer(Path(rep), lire_attributs=lambda fd: FS_APPEND_FL,
                        horloge=horloge)
    else:
        journal.relire_depuis(
            Path(rep), Repere(int(dev), int(ino), int(taille)), maximum=2**20,
            lire_attributs=lambda fd: FS_APPEND_FL, horloge=horloge,
        )
    resultat = "obtenu"
except BaseException as e:
    resultat = type(e).__name__
fin = time.monotonic()
apres_masque, apres_fds = masque(), fds()
if envoyeur is not None:
    envoyeur.kill(); envoyeur.wait(); envoyeur.stdout.close()
tenant.stdin.close(); tenant.wait(); tenant.stdout.close()
# Plus aucun auxiliaire vivant ni verrou du processus sur le journal : une autre
# description obtient LOCK_EX sans attendre.
vivants = sorted(enfants() - avant_enfants)
fd = os.open(fichier, os.O_RDONLY)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    verrou_tenu = False
except BlockingIOError:
    verrou_tenu = True
os.close(fd)
print(json.dumps({
    "module": journal.__file__, "resultat": resultat, "duree": fin - debut,
    "fin": fin, "avant_masque": avant_masque, "apres_masque": apres_masque,
    "fuite": sorted(apres_fds - avant_fds), "vivants": vivants,
    "verrou_tenu": verrou_tenu, "auxiliaires": len(auxiliaires), "levees": levees,
    "phase": phase,
}))
"""

# Tenant qui tient LOCK_EX jusqu'a la fermeture de son stdin, ou au plus `duree`
# secondes (il ne survit pas a un enfant tue sur echeance).
TENANT_BORNE = """
import fcntl, os, select, sys
fd = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_EX)
os.write(1, b"pret\\n")
select.select([0], [], [], {duree})
"""

# Rafale de SIGUSR1 vers l'enfant, d'un autre processus ; s'arrete avec lui.
ENVOYEUR = """
import os, signal, sys, time
pid = int(sys.argv[1])
os.write(1, b"pret\\n")
try:
    while True:
        os.kill(pid, signal.SIGUSR1)
        time.sleep(0.0002)
except OSError:
    pass
"""

_MASQUE_ORIGINE = [int(signal.SIGUSR2)]
# Signaux standard bloquables : tous ceux de 1 a 31 sauf SIGKILL et SIGSTOP.
_BLOQUABLES = {
    s for s in range(1, 32) if s not in (int(signal.SIGKILL), int(signal.SIGSTOP))
}


def _bits(valeur):
    return {s for s in range(1, 65) if valeur >> (s - 1) & 1}


def _appelant_signaux(rep, scenario, appel, r, tenu_s, attente):
    """Lance `APPELANT_SIGNAUX` ; rend sa reponse JSON. Le tenant tient `tenu_s`
    secondes (ou jusqu'a la fin de l'appel)."""
    src = os.path.dirname(os.path.dirname(os.path.abspath(journal.__file__)))
    try:
        sortie = subprocess.run(
            [
                sys.executable,
                "-c",
                APPELANT_SIGNAUX.replace("ENVOYEUR", repr(ENVOYEUR)),
                scenario,
                appel,
                str(rep),
                str(r.dev),
                str(r.ino),
                str(r.taille),
                TENANT_BORNE.format(duree=tenu_s),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={"PYTHONPATH": src, "ATTENTE": str(attente)},
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{scenario} : appel bloque (enfant tue a 10 s)")
    assert sortie.returncode == 0, sortie.stderr[-800:]
    reponse = json.loads(sortie.stdout)
    assert reponse["module"] == journal.__file__, "l'enfant teste un autre code"
    return reponse


def _sans_reste(reponse):
    assert reponse["fuite"] == [], "descripteur fui"
    assert reponse["vivants"] == [], "auxiliaire survivant"
    assert not reponse["verrou_tenu"], "verrou tenu apres le retour"
    assert reponse["apres_masque"] == reponse["avant_masque"] == _MASQUE_ORIGINE


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_x3_rafale_d_un_gestionnaire_qui_leve_sort_apres_la_phase_sans_reste(
    rep, appel
):
    r = _deux(rep)
    reponse = _appelant_signaux(rep, "rafale", appel, r, 0.3, ATTENTE_VERROU_S)
    assert reponse["auxiliaires"] == 1, "pas de contention : phase non atteinte"
    _sans_reste(reponse)
    # Differee, pas perdue : la levee sort de l'appel, et chaque execution du
    # gestionnaire qui leve a eu lieu apres la phase (masque retabli, auxiliaire
    # recolte), jamais pendant l'attente. Une seconde levee pendant le deroulement
    # du meme cadre, apres la phase, est legitime (la rafale continue).
    assert reponse["resultat"] == "Leve"
    assert reponse["levees"]
    assert all(v == [_MASQUE_ORIGINE, False] for v in reponse["levees"])
    assert reponse["duree"] < ATTENTE_VERROU_S + 1


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
@pytest.mark.parametrize(
    ("issue", "tenu_s", "attendu"),
    [
        ("succes", 0.3, "obtenu"),
        ("echeance", 5, "JournalIndisponible"),
        ("lancement", 5, "JournalIndisponible"),
    ],
)
def test_x3_le_masque_du_fil_appelant_est_retabli(rep, appel, issue, tenu_s, attendu):
    r = _deux(rep)
    scenario = "lancement" if issue == "lancement" else "masque"
    reponse = _appelant_signaux(rep, scenario, appel, r, tenu_s, 0.5)
    assert reponse["resultat"] == attendu
    _sans_reste(reponse)
    if issue == "echeance":
        assert reponse["duree"] >= 0.45


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_x3_phase_masquee_et_auxiliaire_lance_avec_le_masque_d_origine(rep, appel):
    r = _deux(rep)
    reponse = _appelant_signaux(rep, "masque", appel, r, 5, 0.5)
    assert reponse["resultat"] == "JournalIndisponible"
    phase = reponse["phase"]
    assert phase["masque"], "horloge jamais appelee pendant l'attente"
    for valeur in phase["masque"]:
        assert _bits(valeur) >= _BLOQUABLES, "signaux non masques pendant la phase"
    # SigBlk de l'auxiliaire : le masque d'origine, pas le masque de la phase.
    assert {_bits(v) == set(_MASQUE_ORIGINE) for v in phase["aux"]} == {True}
    _sans_reste(reponse)


@pytest.mark.parametrize("appel", ["reperer", "relire_depuis"])
def test_x3_ctrl_c_pendant_l_attente_differe_au_plus_de_l_echeance(rep, appel):
    r = _deux(rep)
    reponse = _appelant_signaux(rep, "sigint", appel, r, 5, ATTENTE_VERROU_S)
    assert reponse["resultat"] == "KeyboardInterrupt"
    phase = reponse["phase"]
    assert phase["sigint"] is not None, "SIGINT jamais envoye pendant l'attente"
    # L'attente continue apres SIGINT (differe), et l'interruption sort au plus a
    # l'echeance (plus la mise a mort et la recolte de l'auxiliaire).
    assert phase["apres_sigint"] > 0, "Ctrl-C non differe"
    delai = reponse["fin"] - phase["sigint"]
    assert ATTENTE_VERROU_S * 0.9 <= delai < ATTENTE_VERROU_S + 0.5
    _sans_reste(reponse)
