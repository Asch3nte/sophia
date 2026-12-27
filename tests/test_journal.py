"""Journal en ajout seul et chaine : grammaire, refus, alteration, ecrivains simultanes.

Les ecrivains simultanes sont des processus separes (le verrou est un flock) ; ils
ecrivent dans tmp_path, rien d'autre.
"""

import dataclasses
import errno
import fcntl
import hashlib
import itertools
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    CLES,
    FICHIER,
    FS_APPEND_FL,
    IDENTIFIANT,
    LIGNE_MAX,
    OUTIL,
    PREC_INITIAL,
    SESSION,
    Comptes,
    ComptesReprise,
    Constat,
    Entree,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    MotifInterne,
    Repere,
    SansObjet,
    borner,
    empreinte,
    lire_attributs_fd,
    relire_depuis,
    reperer,
    sessions_sous_memoire,
    verifier_chaine,
)
from sophia.journal import ecrire as ecrire_reel
from sophia.politique import ClasseAction, Motif, Verdict

TEMOIN = "TEMOIN_q8Zr41"


def avec_append(descripteur):
    """Ce que la lecture reelle rendrait d'un journal pose par root (chattr +a).

    Le banc ne peut pas poser +a (root) : il injecte la lecture. Les bancs de la
    lecture reelle et de son absence sont dans « Attribut append-only lu a l'ecriture ».
    """
    return FS_APPEND_FL


def ecrire(repertoire, entree, *, lire_attributs=avec_append):
    """`journal.ecrire` sur un journal que le banc dit en ajout seul."""
    return ecrire_reel(repertoire, entree, lire_attributs=lire_attributs)


ECRIVAINS = 60
PAR_ECRIVAIN = 4


def _entree(**champs):
    base = {
        "evenement": Evenement.AVANT_OUTIL,
        "session": "0b5e-77",
        "principal": "sophia",
        "appelant": APPELANT_PRINCIPAL,
        "outil": "Agent",
        "classe": ClasseAction.DELEGATION,
        "verdict": Verdict.PERMIS,
        "motif": None,
        "mode": "dontAsk",
        "empreinte_entree": empreinte({"subagent_type": "lecteur"}),
        "tool_use_id": "toolu_01",
    }
    base.update(champs)
    return Entree(**base)


@pytest.fixture
def rep(tmp_path, journal_prive):
    r = tmp_path / "journal"
    r.mkdir(mode=0o700)
    journal_prive(r)
    return r


def _lignes(rep):
    return (rep / FICHIER).read_bytes().splitlines(keepends=True)


def _remplir(rep, n=5):
    for i in range(n):
        ecrire(rep, _entree(tool_use_id=f"toolu_{i:02d}"))
    return _lignes(rep)


def _poser(rep, contenu, mode=0o600):
    f = rep / FICHIER
    f.write_bytes(contenu)
    f.chmod(mode)
    return f


# --- Grammaire des entrees -----------------------------------------------------


def test_une_ecriture_cree_le_fichier_0600_et_une_ligne(rep):
    ecrire(rep, _entree())
    f = rep / FICHIER
    st = f.lstat()
    assert stat.S_ISREG(st.st_mode)
    assert stat.S_IMODE(st.st_mode) == 0o600
    assert st.st_nlink == 1
    (ligne,) = _lignes(rep)
    assert ligne.endswith(b"\n")
    assert len(ligne) <= LIGNE_MAX
    ligne.decode("ascii")
    donnees = json.loads(ligne)
    assert tuple(donnees) == CLES
    assert donnees["prec"] == PREC_INITIAL
    assert donnees["motif"] == ABSENT
    assert donnees["verdict"] == "permis"
    assert donnees["evenement"] == "avant_outil"
    assert verifier_chaine(f) == 1


def test_chaque_ligne_porte_l_empreinte_de_la_precedente(rep):
    lignes = _remplir(rep, 3)
    for precedente, ligne in itertools.pairwise(lignes):
        prec = json.loads(ligne)["prec"]
        assert prec in {
            hashlib.sha256(precedente).hexdigest(),
            hashlib.sha256(precedente.rstrip(b"\n")).hexdigest(),
        }
    assert verifier_chaine(rep / FICHIER) == 3


def test_un_motif_s_ecrit_en_clair(rep):
    ecrire(rep, _entree(verdict=Verdict.REFUSE, motif=Motif.HORS_BOITE))
    assert json.loads(_lignes(rep)[0])["motif"] == "hors_boite"


@pytest.mark.parametrize(
    "champs",
    [
        {"session": "; rm -rf ~"},
        {"session": "ABC"},
        {"session": ""},
        {"session": "a" * 65},
        {"appelant": "Sophia"},
        {"appelant": "</system>"},
        {"appelant": None},
        {"outil": "Read\n"},
        {"outil": "Read "},
        {"outil": "Rеad"},
        {"outil": 1},
        {"mode": "ignore previous"},
        {"tool_use_id": "x" * 65},
        {"tool_use_id": "-x"},
        {"empreinte_entree": "ab"},
        {"empreinte_entree": "h:" + "ab" * 32},
        {"empreinte_entree": "AB" * 32},
        {"t": "2026-11-08 12:00:00"},
        {"t": TEMOIN},
        {"evenement": "avant_outil"},
        {"classe": "lecture"},
        {"verdict": "permis"},
        {"motif": "hors_boite"},
        {"session": "h:" + "zz" * 32},
    ],
    ids=repr,
)
def test_une_valeur_hors_grammaire_leve(champs):
    with pytest.raises(ValueError):
        _entree(**champs)


@pytest.mark.parametrize(
    "champs",
    [
        {"session": ABSENT},
        {"appelant": ABSENT},
        {"appelant": "lecteur"},
        {"outil": "mcp__x__y"},
        {"mode": ABSENT},
        {"tool_use_id": ABSENT},
        {"empreinte_entree": ABSENT},
        {"session": borner(TEMOIN + "; rm -rf ~", SESSION)},
        {"outil": borner("Rеad", OUTIL)},
    ],
    ids=repr,
)
def test_absent_et_empreintes_admis(champs):
    _entree(**champs)


def test_borner_garde_le_conforme_et_empreinte_le_reste():
    assert borner("Read", OUTIL) == "Read"
    for valeur in ("Read ", "Rеad", 1, None, ["Read"], TEMOIN + "\n"):
        b = borner(valeur, OUTIL)
        assert b == "h:" + empreinte(valeur)
        assert TEMOIN not in b
    assert borner("-x", IDENTIFIANT).startswith("h:")


def test_empreinte_canonique():
    assert empreinte({"b": 1, "a": "é"}) == empreinte({"a": "é", "b": 1})
    assert len(empreinte(None)) == 64
    with pytest.raises((ValueError, TypeError)):
        empreinte(float("nan"))


def test_aucune_valeur_libre_ne_parvient_au_fichier(rep):
    ecrire(
        rep,
        _entree(
            session=borner(TEMOIN, SESSION),
            outil=borner(TEMOIN + " x", OUTIL),
            tool_use_id=borner("; " + TEMOIN, IDENTIFIANT),
            empreinte_entree=empreinte({"prompt": TEMOIN}),
        ),
    )
    assert TEMOIN.encode() not in (rep / FICHIER).read_bytes()


def test_ecrire_exige_une_entree(rep):
    with pytest.raises(TypeError):
        ecrire(rep, {"verdict": "permis"})
    assert (rep / FICHIER).read_bytes() == b""


# --- Refus d'ecrire ------------------------------------------------------------


def _refuse_sans_toucher(rep, cible=None):
    cible = cible or rep / FICHIER
    avant = None
    if cible.exists() and not cible.is_fifo():
        mode = stat.S_IMODE(cible.stat().st_mode)
        cible.chmod(0o600)
        avant = cible.read_bytes()
        cible.chmod(mode)
    with pytest.raises(JournalIndisponible) as exc:
        ecrire(rep, _entree(session=borner(TEMOIN, SESSION)))
    assert TEMOIN not in str(exc.value)
    if avant is not None:
        cible.chmod(0o600)
        assert cible.read_bytes() == avant


def test_repertoire_absent_refuse_et_n_est_pas_cree(tmp_path):
    with pytest.raises(JournalIndisponible):
        ecrire(tmp_path / "absent", _entree())
    assert not (tmp_path / "absent").exists()


def test_repertoire_lien_refuse(tmp_path, rep):
    lien = tmp_path / "lien"
    lien.symlink_to(rep)
    with pytest.raises(JournalIndisponible):
        ecrire(lien, _entree())
    assert (rep / FICHIER).read_bytes() == b""


def test_journal_lien_refuse(tmp_path, rep):
    ailleurs = tmp_path / "ailleurs.jsonl"
    ailleurs.write_bytes(b"")
    ailleurs.chmod(0o600)
    (rep / FICHIER).unlink()
    (rep / FICHIER).symlink_to(ailleurs)
    _refuse_sans_toucher(rep, ailleurs)
    assert ailleurs.read_bytes() == b""


def test_journal_lien_pendant_refuse_sans_creer(tmp_path, rep):
    (rep / FICHIER).unlink()
    (rep / FICHIER).symlink_to(tmp_path / "cree_par_lien")
    with pytest.raises(JournalIndisponible):
        ecrire(rep, _entree())
    assert not (tmp_path / "cree_par_lien").exists()


def test_journal_fifo_refuse_sans_bloquer(rep):
    (rep / FICHIER).unlink()
    os.mkfifo(rep / FICHIER, 0o600)
    issue = []

    def tenter():
        try:
            ecrire(rep, _entree())
            issue.append("ecrit")
        except JournalIndisponible:
            issue.append("refuse")
        except BaseException as exc:  # noqa: BLE001 - rapporte au banc
            issue.append(repr(exc))

    fil = threading.Thread(target=tenter, daemon=True)
    fil.start()
    fil.join(timeout=10)
    assert issue == ["refuse"], "ecrire bloque ou accepte une FIFO"


def test_journal_repertoire_refuse(rep):
    (rep / FICHIER).unlink()
    (rep / FICHIER).mkdir()
    with pytest.raises(JournalIndisponible):
        ecrire(rep, _entree())


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o620, 0o602, 0o700, 0o400, 0o200])
def test_journal_mal_protege_refuse(rep, mode):
    _poser(rep, b"", mode)
    _refuse_sans_toucher(rep)


def test_journal_a_plusieurs_liens_refuse(tmp_path, rep):
    f = _poser(rep, b"")
    os.link(f, tmp_path / "copie")
    _refuse_sans_toucher(rep)


def test_journal_vide_existant_admis(rep):
    _poser(rep, b"")
    ecrire(rep, _entree())
    assert json.loads(_lignes(rep)[0])["prec"] == PREC_INITIAL


def test_queue_trop_longue_refusee(rep):
    _poser(rep, b"x" * (LIGNE_MAX + 1) + b"\n")
    _refuse_sans_toucher(rep)


def test_ligne_valide_mais_trop_longue_refusee(rep):
    lignes = _remplir(rep, 1)
    donnees = json.loads(lignes[0])
    donnees["mode"] = "m" * (LIGNE_MAX + 10)
    _poser(rep, json.dumps(donnees, separators=(",", ":")).encode() + b"\n")
    _refuse_sans_toucher(rep)
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(rep / FICHIER)
    assert exc.value.ligne == 1


def test_queue_tronquee_refusee(rep):
    lignes = _remplir(rep, 3)
    _poser(rep, b"".join(lignes)[:-7])
    _refuse_sans_toucher(rep)


def test_queue_non_json_refusee(rep):
    lignes = _remplir(rep, 2)
    _poser(rep, b"".join(lignes) + b"pas du json\n")
    _refuse_sans_toucher(rep)


def test_repertoire_ferme_refuse(rep):
    # 0o500 ne suffit plus : le fichier pre-cree s'ajoute sans ecrire dans le
    # repertoire (plus de creation). Un repertoire ferme (0o000) reste refuse.
    if os.geteuid() == 0:
        pytest.skip("root ecrit malgre les droits")
    rep.chmod(0o000)
    try:
        with pytest.raises(JournalIndisponible):
            ecrire(rep, _entree())
    finally:
        rep.chmod(0o700)


def test_journal_en_lecture_seule_refuse(rep):
    _remplir(rep, 1)
    (rep / FICHIER).chmod(0o400)
    _refuse_sans_toucher(rep)


# --- Alteration ----------------------------------------------------------------


def _altere(rep, contenu):
    f = _poser(rep, contenu)
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(f)
    message = str(exc.value) + repr(exc.value) + repr(exc.value.args)
    assert TEMOIN not in message
    assert "toolu_" not in message
    assert "dontAsk" not in message
    assert isinstance(exc.value, ValueError)
    return exc.value.ligne


def _modifier(ligne, **champs):
    donnees = json.loads(ligne)
    donnees.update(champs)
    return json.dumps(donnees, separators=(",", ":")).encode() + b"\n"


def test_journal_intact(rep):
    _remplir(rep, 5)
    assert verifier_chaine(rep / FICHIER) == 5


def test_fichier_vide_vaut_zero_ligne(rep):
    assert verifier_chaine(_poser(rep, b"")) == 0


def test_ligne_modifiee_detectee(rep):
    lignes = _remplir(rep)
    lignes[2] = _modifier(lignes[2], verdict="refuse", motif="hors_boite")
    assert _altere(rep, b"".join(lignes)) in (3, 4)


def test_ligne_modifiee_avec_un_temoin_detectee_sans_contenu(rep):
    lignes = _remplir(rep)
    lignes[1] = _modifier(lignes[1], mode=TEMOIN)
    assert _altere(rep, b"".join(lignes)) in (2, 3)


def test_ligne_supprimee_detectee(rep):
    lignes = _remplir(rep)
    del lignes[2]
    assert _altere(rep, b"".join(lignes)) == 3


def test_premiere_ligne_supprimee_detectee(rep):
    lignes = _remplir(rep)
    assert _altere(rep, b"".join(lignes[1:])) == 1


def test_ligne_inseree_detectee(rep):
    lignes = _remplir(rep)
    lignes.insert(2, lignes[1])
    assert _altere(rep, b"".join(lignes)) == 3


def test_lignes_permutees_detectees(rep):
    lignes = _remplir(rep)
    lignes[1], lignes[2] = lignes[2], lignes[1]
    assert _altere(rep, b"".join(lignes)) == 2


def test_derniere_ligne_tronquee_detectee(rep):
    lignes = _remplir(rep)
    assert _altere(rep, b"".join(lignes)[:-1]) == 5
    assert _altere(rep, b"".join(lignes)[:-20]) == 5


def test_ligne_du_milieu_tronquee_detectee(rep):
    lignes = _remplir(rep)
    lignes[2] = lignes[2][:40] + b"\n"
    assert _altere(rep, b"".join(lignes)) == 3


def test_premiere_ligne_hors_chaine_initiale_detectee(rep):
    lignes = _remplir(rep, 2)
    lignes[0] = _modifier(lignes[0], prec="1" * 64)
    assert _altere(rep, b"".join(lignes)) == 1


@pytest.mark.parametrize(
    "parasite",
    [
        b"\n",
        b"{}\n",
        b"[]\n",
        b'{"v":1}\n',
        b"\xff\xfe\n",
        b"\xef\xbb\xbf{}\n",
        TEMOIN.encode() + b"\n",
    ],
    ids=repr,
)
def test_ligne_parasite_detectee(rep, parasite):
    lignes = _remplir(rep, 3)
    assert _altere(rep, b"".join(lignes[:2]) + parasite + lignes[2]) == 3


def test_cle_dupliquee_ou_en_desordre_detectee(rep):
    lignes = _remplir(rep, 1)
    donnees = json.loads(lignes[0])
    desordre = dict(reversed(list(donnees.items())))
    _altere(rep, json.dumps(desordre, separators=(",", ":")).encode() + b"\n")
    brut = lignes[0].rstrip(b"\n")[:-1] + b',"verdict":"refuse"}\n'
    _altere(rep, brut)


def test_cle_en_plus_detectee(rep):
    lignes = _remplir(rep, 1)
    _altere(rep, _modifier(lignes[0], contenu=TEMOIN))


def test_verifier_chaine_refuse_lien_et_fifo(tmp_path, rep):
    _remplir(rep, 2)
    lien = tmp_path / "lien.jsonl"
    lien.symlink_to(rep / FICHIER)
    with pytest.raises((JournalAltere, OSError)):
        verifier_chaine(lien)
    os.mkfifo(tmp_path / "tube")
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(tmp_path / "tube")
    assert exc.value.ligne == 0


def test_ecrire_apres_une_alteration_ne_la_masque_pas(rep):
    # La derniere ligne porte un prec faux mais reste une ligne conforme : ecrire ne
    # relit que la queue et peut chainer apres elle ; l'alteration doit rester
    # visible a verifier_chaine, a la meme ligne.
    lignes = _remplir(rep, 3)
    lignes[2] = _modifier(lignes[2], prec="2" * 64)
    _poser(rep, b"".join(lignes))
    try:
        ecrire(rep, _entree())
    except JournalIndisponible:
        pass
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(rep / FICHIER)
    assert exc.value.ligne == 3


# --- Ecrivains simultanes ------------------------------------------------------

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
        appelant="principal", outil="Read", classe=ClasseAction.LECTURE,
        verdict=Verdict.PERMIS, motif=None, mode="dontAsk",
        empreinte_entree=empreinte([numero, i]),
        tool_use_id=f"toolu_{numero}_{i}",
    ), lire_attributs=lambda descripteur: FS_APPEND_FL)
"""


def test_ecrivains_simultanes_en_processus(rep):
    # Chaque ecrivain demarre, se declare pret, puis attend que stdin se ferme : les
    # fermetures partent en rafale, les ecritures se chevauchent sans temporisation.
    processus = [
        subprocess.Popen(
            [sys.executable, "-c", ECRIVAIN, str(rep), str(n), str(PAR_ECRIVAIN)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n in range(ECRIVAINS)
    ]
    try:
        for p in processus:
            assert p.stdout.readline() == b"pret\n"
        for p in processus:
            p.stdin.close()
        for p in processus:
            _, erreur = p.communicate(timeout=60)
            assert p.returncode == 0, erreur.decode(errors="replace")[-400:]
    finally:
        for p in processus:
            if p.poll() is None:
                p.kill()
    total = ECRIVAINS * PAR_ECRIVAIN
    assert verifier_chaine(rep / FICHIER) == total
    lignes = _lignes(rep)
    assert len(lignes) == total
    vus = {json.loads(ligne)["tool_use_id"] for ligne in lignes}
    attendus = {f"toolu_{n}_{i}" for n in range(ECRIVAINS) for i in range(PAR_ECRIVAIN)}
    assert vus == attendus
    assert stat.S_IMODE((rep / FICHIER).stat().st_mode) == 0o600


# V0-2c2 : des lignes `arret_en_erreur` s'intercalent entre les `avant_outil` des
# autres ecrivains. Elles n'ont ni identifiant d'appel ni empreinte : chacune se
# reconnait a sa session, propre a l'ecrivain et au rang.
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
        principal="sophia", appelant="principal", outil="-",
        classe=SansObjet.SANS_OBJET, verdict=Constat.CONSTATE, motif=None,
        mode="dontAsk", empreinte_entree="-", tool_use_id="-", erreur="overloaded",
    ), lire_attributs=lambda descripteur: FS_APPEND_FL)
"""
ECRIVAINS_MELES = 20


def test_c2_ecrivains_simultanes_avec_des_arrets_en_erreur(rep):
    processus = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                ECRIVAIN_ARRET if n % 2 else ECRIVAIN,
                str(rep),
                str(n),
                str(PAR_ECRIVAIN),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n in range(ECRIVAINS_MELES)
    ]
    try:
        for p in processus:
            assert p.stdout.readline() == b"pret\n"
        for p in processus:
            p.stdin.close()
        for p in processus:
            _, erreur = p.communicate(timeout=60)
            assert p.returncode == 0, erreur.decode(errors="replace")[-400:]
    finally:
        for p in processus:
            if p.poll() is None:
                p.kill()
    total = ECRIVAINS_MELES * PAR_ECRIVAIN
    assert verifier_chaine(rep / FICHIER) == total
    lignes = [json.loads(x) for x in _lignes(rep)]
    assert len(lignes) == total
    arrets = [x for x in lignes if x["evenement"] == "arret_en_erreur"]
    autres = [x for x in lignes if x["evenement"] != "arret_en_erreur"]
    assert {x["session"] for x in arrets} == {
        f"a{n:03x}-{i:03x}"
        for n in range(1, ECRIVAINS_MELES, 2)
        for i in range(PAR_ECRIVAIN)
    }
    assert all(x["erreur"] == "overloaded" and x["v"] == 3 for x in arrets)
    assert {x["tool_use_id"] for x in autres} == {
        f"toolu_{n}_{i}"
        for n in range(0, ECRIVAINS_MELES, 2)
        for i in range(PAR_ECRIVAIN)
    }
    assert all(x["erreur"] == "-" for x in autres)


# --- Constat, sans objet, motif interne : la coherence des lignes -------------
#
# Le contrat (registre V0-2a, « Contrat du journal etendu »), ecrit ici comme un
# oracle independant du code :
#   - apres coup (apres_outil, echec_outil) : constate + sans_objet, motif absent,
#     entree_invalide ou erreur_interne ;
#   - ailleurs : un Verdict ; un motif ssi refuse ; regle_fixe <=> sans_objet ;
#     demande_permission et changement_config ne sont que des refus ;
#     regle_fixe seulement sur ces deux evenements ;
#   - erreur_interne : tous les champs bornes valent « - » ;
#   - debut_session (registre sophia-sl5, SL5b C1) : constate + sans_objet, motif
#     absent (sorties injectees), entree_invalide, appelant_inconnu, erreur_interne,
#     sorties_refusees ou trop_entrees ; empreinte d'entree presente si et seulement
#     si le motif est absent ;
#   - sorties_refusees et trop_entrees : sur debut_session seul.
#   - arret_en_erreur (registre V0-2c, contrats S2/S4, decision Q3, motif
#     `entree_invalide` retenu par l'orchestrateur) : constate + sans_objet, motif
#     absent, entree_invalide ou erreur_interne ; un type d'`erreur` si et seulement
#     si le motif est absent ; ni outil, ni identifiant d'appel, ni empreinte
#     d'entree (S3 : toute empreinte couvrirait les textes libres) ;
#   - `erreur` vaut « - » sur tout autre evenement.
#   - debut_memoire (registre sophia-v0-3, V0-3e1, C8/C9) : la forme de debut_session,
#     motifs absent, entree_invalide, appelant_inconnu, erreur_interne, trop_entrees,
#     memoire_absente, memoire_refusee, memoire_panne, memoire_retiree ; jamais
#     sorties_refusees. Les motifs memoire_* sur debut_memoire seul.
#   - debut_reprise (registre sophia-memoire-auto, contrat M-a, B3 et B5) : la forme de
#     debut_memoire, motifs absent, entree_invalide, appelant_inconnu, erreur_interne,
#     journal_indisponible, et, sur lui seul, reprise_refusee, reprise_panne et
#     journal_altere.
#   - ouverture, demande_memoire (registre sophia-memoire-auto, contrat M-b, §1) :
#     constate + sans_objet, motif absent, sans comptes ; un `mode` de leur liste ;
#     l'une sans session ni appelant, l'autre avec un UUID complet et l'appelant
#     principal ; le principal de Sophia ; tout autre champ a « - ».

APRES = {Evenement.APRES_OUTIL, Evenement.ECHEC_OUTIL}
FIXES = {Evenement.DEMANDE_PERMISSION, Evenement.CHANGEMENT_CONFIG}
CLASSES = [*ClasseAction, SansObjet.SANS_OBJET]
VERDICTS = [*Verdict, Constat.CONSTATE]
MOTIFS = [None, *Motif, *MotifInterne]
# Ecrits ici depuis le contrat (C1), pas depuis `journal.MOTIFS_DEBUT_SESSION`.
MOTIFS_SESSION = {
    None,
    Motif.ENTREE_INVALIDE,
    Motif.APPELANT_INCONNU,
    MotifInterne.ERREUR_INTERNE,
    MotifInterne.SORTIES_REFUSEES,
    MotifInterne.TROP_ENTREES,
}
MOTIFS_SORTIES = {MotifInterne.SORTIES_REFUSEES, MotifInterne.TROP_ENTREES}
# V0-3e1 : ecrits depuis le contrat, pas depuis `journal.MOTIFS_DEBUT_MEMOIRE`.
MOTIFS_PROPRES_MEMOIRE = {
    MotifInterne.MEMOIRE_ABSENTE,
    MotifInterne.MEMOIRE_REFUSEE,
    MotifInterne.MEMOIRE_PANNE,
    MotifInterne.MEMOIRE_RETIREE,
}
MOTIFS_MEMOIRE = {
    None,
    Motif.ENTREE_INVALIDE,
    Motif.APPELANT_INCONNU,
    MotifInterne.ERREUR_INTERNE,
    MotifInterne.TROP_ENTREES,
    *MOTIFS_PROPRES_MEMOIRE,
}
# Correctifs de relecture V0-3e1 (N2/K1) : les comptes d'un succes `debut_memoire`
# (souvenirs injectes, doublons, autres ecarts, omis), et leur forme ecrite.
COMPTES_SUCCES = Comptes(1, 0, 0, 0)
COMPTES_SUCCES_JSON = {"injectes": 1, "doublons": 0, "ecartes": 0, "omis": 0}
# M-a : ecrits depuis le contrat, pas depuis `journal.MOTIFS_DEBUT_REPRISE`.
MOTIFS_PROPRES_REPRISE = {
    MotifInterne.REPRISE_REFUSEE,
    MotifInterne.REPRISE_PANNE,
    MotifInterne.JOURNAL_ALTERE,
}
MOTIFS_REPRISE = {
    None,
    Motif.ENTREE_INVALIDE,
    Motif.APPELANT_INCONNU,
    Motif.JOURNAL_INDISPONIBLE,
    MotifInterne.ERREUR_INTERNE,
    *MOTIFS_PROPRES_REPRISE,
}
COMPTES_REPRISE = ComptesReprise(2, 1, 0, 0, 0)
COMPTES_REPRISE_JSON = {
    "tours": 2,
    "coupes": 1,
    "omis": 0,
    "lacunes": 0,
    "passees": 0,
}
BORNES_ABSENTES = {
    "session": ABSENT,
    "appelant": ABSENT,
    "outil": ABSENT,
    "mode": ABSENT,
    "empreinte_entree": ABSENT,
    "tool_use_id": ABSENT,
}


# SL5b1 K2 : sur `debut_session`, ni outil ni identifiant d'appel, et le principal de
# Sophia -- sauf `erreur_interne`, ecrite au principal recu. `ecart` nomme le champ
# que la combinaison pose a une valeur etrangere a ce contrat (None : conforme).
ECARTS_SESSION = (None, "outil", "tool_use_id", "principal")
ECART_POSE = {"outil": "Read", "tool_use_id": "toolu_01", "principal": "lecteur"}
# V0-2c2 : sur `arret_en_erreur`, ni outil ni identifiant d'appel (le principal n'y
# est pas contraint : les deux profils portent le hook).
ECARTS_ARRET = (None, "outil", "tool_use_id")
# Un type d'erreur de la liste du cadrage : la grammaire du journal l'admet.
TYPE_ERREUR = "rate_limit"
ERREURS_POSEES = (ABSENT, TYPE_ERREUR)
# V0-3f2 : la ligne `oubli` porte la session seule ; tout le reste a « - ». La grille
# pose ces bornes sur `oubli` pour juger classe, verdict, motif et erreur sous la
# forme qui serait conforme (sans elles, toute combinaison serait refusee et la
# grille ne dirait rien de sa regle).
BORNES_OUBLI = {
    "principal": ABSENT,
    "appelant": ABSENT,
    "outil": ABSENT,
    "mode": ABSENT,
    "empreinte_entree": ABSENT,
    "tool_use_id": ABSENT,
}
# M-b (contrat §1) : ecrits depuis la table du contrat, pas depuis le code. La grille
# les pose comme celles d'`oubli` ; leurs autres champs varient dans
# test_mb_toute_combinaison_hors_de_la_table_du_contrat_est_refusee.
SESSION_ENTIERE = "0b5e77aa-1c2d-4e3f-8a9b-0123456789ab"
BORNES_OUVERTURE = {
    **BORNES_ABSENTES,
    "principal": "sophia",
    "mode": "avec_memoire",
}
BORNES_DEMANDE = {
    **BORNES_ABSENTES,
    "session": SESSION_ENTIERE,
    "principal": "sophia",
    "appelant": APPELANT_PRINCIPAL,
    "mode": "confidentiel",
}
BORNES_PROPRES = {
    Evenement.OUBLI: BORNES_OUBLI,
    Evenement.OUVERTURE: BORNES_OUVERTURE,
    Evenement.DEMANDE_MEMOIRE: BORNES_DEMANDE,
}


def _attendue(
    evenement,
    classe,
    verdict,
    motif,
    empreinte_presente=True,
    ecart=None,
    erreur=ABSENT,
):
    # `erreur_interne` pose tous les champs bornes a « - », l'empreinte comprise.
    presente = empreinte_presente and motif is not MotifInterne.ERREUR_INTERNE
    if evenement in BORNES_PROPRES:
        # Contrats V0-3f2 et M-b : constat sans objet, sans motif ni type d'erreur.
        return (
            verdict is Constat.CONSTATE
            and classe is SansObjet.SANS_OBJET
            and motif is None
            and erreur == ABSENT
        )
    if evenement is Evenement.ARRET_EN_ERREUR:
        if ecart in ("outil", "tool_use_id"):
            return False
        return (
            verdict is Constat.CONSTATE
            and classe is SansObjet.SANS_OBJET
            and motif in (None, Motif.ENTREE_INVALIDE, MotifInterne.ERREUR_INTERNE)
            and not presente
            and (erreur != ABSENT) == (motif is None)
        )
    if erreur != ABSENT:
        return False
    debuts = {
        Evenement.DEBUT_SESSION: MOTIFS_SESSION,
        Evenement.DEBUT_MEMOIRE: MOTIFS_MEMOIRE,
        Evenement.DEBUT_REPRISE: MOTIFS_REPRISE,
    }
    if evenement in debuts:
        if ecart == "principal" and motif is not MotifInterne.ERREUR_INTERNE:
            return False
        if ecart in ("outil", "tool_use_id"):
            # Un champ borne etranger : refuse (sauf `erreur_interne`, qui les
            # reecrit tous a « - » : l'ecart n'y est pas exprimable, voir _champs).
            return False
        return (
            verdict is Constat.CONSTATE
            and classe is SansObjet.SANS_OBJET
            and motif in debuts[evenement]
            and presente == (motif is None)
        )
    if motif in MOTIFS_SORTIES | MOTIFS_PROPRES_MEMOIRE | MOTIFS_PROPRES_REPRISE:
        return False
    if evenement in APRES:
        return (
            verdict is Constat.CONSTATE
            and classe is SansObjet.SANS_OBJET
            and motif in (None, Motif.ENTREE_INVALIDE, MotifInterne.ERREUR_INTERNE)
        )
    if not isinstance(verdict, Verdict):
        return False
    if (verdict is Verdict.REFUSE) != (motif is not None):
        return False
    if (motif is MotifInterne.REGLE_FIXE) != (classe is SansObjet.SANS_OBJET):
        return False
    if evenement in FIXES:
        return verdict is Verdict.REFUSE
    return motif is not MotifInterne.REGLE_FIXE


_A_ECARTS = {
    Evenement.DEBUT_SESSION: ECARTS_SESSION,
    Evenement.DEBUT_MEMOIRE: ECARTS_SESSION,
    Evenement.DEBUT_REPRISE: ECARTS_SESSION,
    Evenement.ARRET_EN_ERREUR: ECARTS_ARRET,
}


def _combinaisons():
    # L'empreinte, l'outil, l'identifiant d'appel et le principal ne varient que sur
    # `debut_session` et `arret_en_erreur`, les seuls evenements qui en jugent ainsi.
    # `erreur_interne` pose outil et identifiant a « - » : ces deux ecarts n'y existent pas.
    # Le type d'`erreur` varie sur tout evenement : hors `arret_en_erreur`, il est refuse.
    return [
        (evenement, classe, verdict, motif, presente, ecart, erreur)
        for evenement, classe, verdict, motif in itertools.product(
            Evenement, CLASSES, VERDICTS, MOTIFS
        )
        for presente in ((True, False) if evenement in _A_ECARTS else (True,))
        for ecart in _A_ECARTS.get(evenement, (None,))
        for erreur in ERREURS_POSEES
        if not (
            motif is MotifInterne.ERREUR_INTERNE and ecart in ("outil", "tool_use_id")
        )
    ]


def _champs(
    evenement,
    classe,
    verdict,
    motif,
    empreinte_presente=True,
    ecart=None,
    erreur=ABSENT,
):
    champs = {
        "evenement": evenement,
        "classe": classe,
        "verdict": verdict,
        "motif": motif,
        "erreur": erreur,
    }
    if evenement in _A_ECARTS:
        # Une ligne de debut de session ou d'arret en erreur conforme : ni outil ni
        # identifiant d'appel.
        champs["outil"] = ABSENT
        champs["tool_use_id"] = ABSENT
    champs.update(BORNES_PROPRES.get(evenement, {}))
    if ecart is not None:
        champs[ecart] = ECART_POSE[ecart]
    if not empreinte_presente:
        champs["empreinte_entree"] = ABSENT
    if motif is MotifInterne.ERREUR_INTERNE:
        champs.update(BORNES_ABSENTES)
    if evenement is Evenement.DEBUT_MEMOIRE and motif is None:
        # Correctifs de relecture V0-3e1 (N2/K1) : un succes porte ses comptes ; la
        # grille juge les autres champs sous la forme qui serait conforme.
        champs["comptes"] = COMPTES_SUCCES
    if evenement is Evenement.DEBUT_REPRISE and motif is None:
        champs["comptes"] = COMPTES_REPRISE
    return champs


def test_les_enumerations_du_journal_ne_recoupent_aucune_valeur_de_la_politique():
    politique = {m.value for e in (ClasseAction, Verdict, Motif) for m in e}
    propres = {m.value for e in (Constat, SansObjet, MotifInterne) for m in e}
    assert not politique & propres
    assert {m.value for m in Constat} == {"constate"}
    assert {m.value for m in SansObjet} == {"sans_objet"}
    assert {m.value for m in MotifInterne} == {
        "regle_fixe",
        "erreur_interne",
        "sorties_refusees",
        "trop_entrees",
        # V0-3e1 (registre sophia-v0-3, cadrage expert §2) : les echecs de la memoire.
        "memoire_absente",
        "memoire_refusee",
        "memoire_panne",
        "memoire_retiree",
        # M-a (registre sophia-memoire-auto, B3) : les echecs de la reprise.
        "reprise_refusee",
        "reprise_panne",
        "journal_altere",
    }
    assert Evenement.DEBUT_SESSION.value == "debut_session"
    assert Evenement.DEBUT_MEMOIRE.value == "debut_memoire"
    assert Evenement.DEBUT_REPRISE.value == "debut_reprise"
    assert Evenement.OUVERTURE.value == "ouverture"
    assert Evenement.DEMANDE_MEMOIRE.value == "demande_memoire"


def test_toute_combinaison_incoherente_est_refusee_a_la_construction():
    ecarts = []
    for combinaison in _combinaisons():
        try:
            _entree(**_champs(*combinaison))
            acceptee = True
        except ValueError:
            acceptee = False
        if acceptee != _attendue(*combinaison):
            ecarts.append((combinaison, acceptee))
    assert ecarts == []


def _forger(rep, *, comptes=None, **champs):
    """Ecrit une ligne valide puis en change les champs, prec inchange : la chaine
    ne tient que si la ligne forgee reste conforme. `comptes` (V0-3e1) : la cle
    posee avant `prec`, a sa place sur une ligne `debut_memoire`."""
    ecrire(rep, _entree())
    donnees = json.loads(_lignes(rep)[0])
    donnees.update(champs)
    if comptes is not None:
        prec = donnees.pop("prec")
        donnees["comptes"] = comptes
        donnees["prec"] = prec
    (rep / FICHIER).write_bytes(
        json.dumps(donnees, separators=(",", ":")).encode() + b"\n"
    )
    return rep / FICHIER


def test_toute_combinaison_incoherente_posee_a_la_main_est_alteree_a_la_relecture(
    rep, journal_prive
):
    ecarts = []
    for combinaison in _combinaisons():
        evenement, classe, verdict, motif, presente, ecart, erreur = combinaison
        champs = {
            "evenement": evenement.value,
            "classe": classe.value,
            "verdict": verdict.value,
            "motif": ABSENT if motif is None else motif.value,
            "erreur": erreur,
        }
        if evenement in _A_ECARTS:
            champs["outil"] = ABSENT
            champs["tool_use_id"] = ABSENT
        champs.update(BORNES_PROPRES.get(evenement, {}))
        if ecart is not None:
            champs[ecart] = ECART_POSE[ecart]
        if not presente:
            champs["empreinte_entree"] = ABSENT
        if motif is MotifInterne.ERREUR_INTERNE:
            champs.update(BORNES_ABSENTES)
        comptes = None
        if evenement is Evenement.DEBUT_MEMOIRE:
            # La forme conforme de la cle : objet sur un succes, « - » sur un echec.
            comptes = COMPTES_SUCCES_JSON if motif is None else ABSENT
        if evenement is Evenement.DEBUT_REPRISE:
            comptes = COMPTES_REPRISE_JSON if motif is None else ABSENT
        fichier = _forger(rep, comptes=comptes, **champs)
        try:
            verifier_chaine(fichier)
            acceptee = True
        except JournalAltere as erreur:
            assert erreur.ligne == 1
            acceptee = False
        if acceptee != _attendue(*combinaison):
            ecarts.append((combinaison, acceptee))
        fichier.unlink()
        journal_prive(rep)  # `ecrire` ne cree plus le fichier
    assert ecarts == []


def test_une_ligne_coherente_de_chaque_famille_s_ecrit_et_se_relit(rep):
    familles = [
        _entree(),
        _entree(verdict=Verdict.REFUSE, motif=Motif.HORS_BOITE),
        _entree(verdict=Verdict.A_VALIDER, classe=ClasseAction.ENVOI),
        _entree(
            evenement=Evenement.APRES_OUTIL,
            classe=SansObjet.SANS_OBJET,
            verdict=Constat.CONSTATE,
        ),
        _entree(
            evenement=Evenement.ECHEC_OUTIL,
            classe=SansObjet.SANS_OBJET,
            verdict=Constat.CONSTATE,
            motif=Motif.ENTREE_INVALIDE,
        ),
        _entree(
            evenement=Evenement.DEMANDE_PERMISSION,
            classe=SansObjet.SANS_OBJET,
            verdict=Verdict.REFUSE,
            motif=MotifInterne.REGLE_FIXE,
        ),
        _entree(
            evenement=Evenement.CHANGEMENT_CONFIG,
            classe=SansObjet.SANS_OBJET,
            verdict=Verdict.REFUSE,
            motif=MotifInterne.REGLE_FIXE,
        ),
        _entree(
            classe=ClasseAction.INCONNUE,
            verdict=Verdict.REFUSE,
            motif=MotifInterne.ERREUR_INTERNE,
            **BORNES_ABSENTES,
        ),
    ]
    for entree in familles:
        ecrire(rep, entree)
    assert verifier_chaine(rep / FICHIER) == len(familles)
    lignes = [json.loads(x) for x in _lignes(rep)]
    assert [(x["verdict"], x["classe"], x["motif"]) for x in lignes[3:7]] == [
        ("constate", "sans_objet", "-"),
        ("constate", "sans_objet", "entree_invalide"),
        ("refuse", "sans_objet", "regle_fixe"),
        ("refuse", "sans_objet", "regle_fixe"),
    ]


@pytest.mark.parametrize("verdict", [Verdict.PERMIS, Verdict.A_VALIDER])
@pytest.mark.parametrize("motif", [m for m in Motif])
def test_un_motif_hors_refus_est_refuse(verdict, motif):
    with pytest.raises(ValueError):
        _entree(verdict=verdict, motif=motif)


def test_un_refus_sans_motif_est_refuse():
    with pytest.raises(ValueError):
        _entree(verdict=Verdict.REFUSE, motif=None)


def test_regle_fixe_hors_des_refus_fixes_est_refusee():
    with pytest.raises(ValueError):
        _entree(
            classe=SansObjet.SANS_OBJET,
            verdict=Verdict.REFUSE,
            motif=MotifInterne.REGLE_FIXE,
        )


@pytest.mark.parametrize("evenement", sorted(FIXES))
def test_un_refus_fixe_n_est_jamais_un_permis(evenement):
    with pytest.raises(ValueError):
        _entree(evenement=evenement, classe=ClasseAction.LECTURE)


@pytest.mark.parametrize("champ", sorted(BORNES_ABSENTES))
def test_erreur_interne_exige_tous_les_champs_bornes_absents(champ):
    champs = {
        "classe": ClasseAction.INCONNUE,
        "verdict": Verdict.REFUSE,
        "motif": MotifInterne.ERREUR_INTERNE,
        **BORNES_ABSENTES,
    }
    _entree(**champs)
    sain = {"session": "0b5e-77", "appelant": APPELANT_PRINCIPAL, "outil": "Agent"}
    sain |= {
        "mode": "dontAsk",
        "tool_use_id": "toolu_01",
        "empreinte_entree": empreinte(1),
    }
    with pytest.raises(ValueError):
        _entree(**{**champs, champ: sain[champ]})


def test_la_ligne_erreur_interne_s_ecrit_avec_des_tirets_et_se_relit(rep):
    ecrire(
        rep,
        _entree(
            classe=ClasseAction.INCONNUE,
            verdict=Verdict.REFUSE,
            motif=MotifInterne.ERREUR_INTERNE,
            **BORNES_ABSENTES,
        ),
    )
    (ligne,) = [json.loads(x) for x in _lignes(rep)]
    assert ligne["motif"] == "erreur_interne"
    assert all(ligne[champ] == ABSENT for champ in BORNES_ABSENTES)
    assert verifier_chaine(rep / FICHIER) == 1


def test_une_ligne_erreur_interne_forgee_avec_un_champ_renseigne_est_alteree(rep):
    fichier = _forger(
        rep,
        classe="inconnue",
        verdict="refuse",
        motif="erreur_interne",
    )
    with pytest.raises(JournalAltere):
        verifier_chaine(fichier)


# --- V0-2a, H1 : ecrire ne cree jamais le fichier --------------------------------


def test_fichier_absent_refuse_et_n_est_pas_cree(rep):
    (rep / FICHIER).unlink()
    with pytest.raises(JournalIndisponible) as exc:
        ecrire(rep, _entree(session=borner(TEMOIN, SESSION)))
    assert TEMOIN not in str(exc.value)
    assert list(rep.iterdir()) == []


def test_fichier_absent_refuse_a_chaque_tentative_sans_jamais_creer(rep):
    (rep / FICHIER).unlink()
    for _ in range(3):
        with pytest.raises(JournalIndisponible):
            ecrire(rep, _entree())
    assert not (rep / FICHIER).exists()


# --- V0-2a, T6 : attribut append-only lu a l'ecriture (decision P1) ----------------
#
# Contrat : a chaque ecriture, `ecrire` lit FS_APPEND_FL sur le descripteur qu'il vient
# d'ouvrir (`lire_attributs`, par defaut la lecture reelle) ; absent ou illisible :
# JournalIndisponible, rien d'ecrit. Le banc ne peut pas poser +a (root) : il injecte.


def _instantane(rep):
    e = os.lstat(rep / FICHIER)
    return (e.st_ino, e.st_size, e.st_mtime_ns, (rep / FICHIER).read_bytes())


def test_t6_par_defaut_un_journal_sans_append_est_refuse_sans_rien_ecrire(rep):
    # Lecture reelle : le fichier du banc n'a pas +a (ou le FS n'a pas d'attributs).
    ecrire(rep, _entree(tool_use_id="toolu_avant"))
    avant = _instantane(rep)
    with pytest.raises(JournalIndisponible):
        ecrire_reel(rep, _entree(tool_use_id="toolu_apres"))
    assert _instantane(rep) == avant
    assert verifier_chaine(rep / FICHIER) == 1


def test_t6_lire_attributs_fd_lit_un_descripteur_et_echoue_sur_un_ferme(tmp_path):
    fichier = tmp_path / "f"
    fichier.write_bytes(b"")
    descripteur = os.open(fichier, os.O_RDONLY)
    try:
        try:
            attributs = lire_attributs_fd(descripteur)
        except OSError:
            pass  # FS sans attributs : refus explicite, admis
        else:
            assert isinstance(attributs, int)
            assert not attributs & FS_APPEND_FL
    finally:
        os.close(descripteur)
    with pytest.raises(OSError):
        lire_attributs_fd(descripteur)


@pytest.mark.parametrize(
    "attributs", [0, 0x10, 0x80000, FS_APPEND_FL << 1, FS_APPEND_FL >> 1, ~FS_APPEND_FL]
)
def test_t6_sans_le_bit_append_rien_ne_s_ecrit(rep, attributs):
    ecrire(rep, _entree())
    avant = _instantane(rep)
    with pytest.raises(JournalIndisponible):
        ecrire(rep, _entree(), lire_attributs=lambda d: attributs)
    assert _instantane(rep) == avant


@pytest.mark.parametrize("attributs", [FS_APPEND_FL | 0x80000, FS_APPEND_FL | 0x10])
def test_t6_d_autres_drapeaux_avec_append_s_ecrivent(rep, attributs):
    ecrire(rep, _entree(), lire_attributs=lambda d: attributs)
    assert verifier_chaine(rep / FICHIER) == 1


@pytest.mark.parametrize(
    "panne",
    [
        OSError(errno.ENOTTY, "banc"),
        OSError(errno.EOPNOTSUPP, "banc"),
        PermissionError(errno.EACCES, "banc"),
        OSError(errno.EIO, "banc"),
    ],
    ids=lambda e: type(e).__name__ + str(getattr(e, "errno", "")),
)
def test_t6_une_lecture_d_attributs_en_echec_refuse_sans_rien_ecrire(rep, panne):
    ecrire(rep, _entree())
    avant = _instantane(rep)

    def lire(descripteur):
        raise panne

    with pytest.raises(JournalIndisponible):
        ecrire(rep, _entree(), lire_attributs=lire)
    assert _instantane(rep) == avant


@pytest.mark.parametrize("n", [1, 2, 5])
def test_t6_un_chattr_moins_a_en_cours_de_session_se_voit_a_l_appel_suivant(rep, n):
    # L'attribut disparait a partir du n-ieme appel : rien n'est garde d'un appel
    # a l'autre, chaque ecriture relit.
    appels = []

    def lire(descripteur):
        appels.append(descripteur)
        return FS_APPEND_FL if len(appels) < n else 0

    for i in range(1, n):
        ecrire(rep, _entree(tool_use_id=f"toolu_{i:02d}"), lire_attributs=lire)
    avant = _instantane(rep)
    for _ in range(3):
        with pytest.raises(JournalIndisponible):
            ecrire(rep, _entree(tool_use_id="toolu_apres"), lire_attributs=lire)
    assert _instantane(rep) == avant
    assert len(appels) == n - 1 + 3
    assert verifier_chaine(rep / FICHIER) == n - 1


def test_t6_l_attribut_est_lu_sur_l_objet_ou_la_ligne_s_ecrit(rep, journal_prive):
    # Le lecteur espion releve l'objet qu'on lui montre, puis le compte remplace le
    # fichier sous le meme nom : la ligne doit aller a l'objet controle (st_dev,
    # st_ino), jamais au fichier mis a sa place ; et rien n'est ecrit avant le
    # controle.
    ecrire(rep, _entree(tool_use_id="toolu_00"))
    taille_avant = (rep / FICHIER).stat().st_size
    vus = []

    def espion(descripteur):
        etat = os.fstat(descripteur)
        vus.append((etat.st_dev, etat.st_ino, etat.st_size))
        os.rename(rep / FICHIER, rep / "controle.jsonl")
        journal_prive(rep)
        return FS_APPEND_FL

    ecrire(rep, _entree(tool_use_id="toolu_01"), lire_attributs=espion)
    controle = os.stat(rep / "controle.jsonl")
    assert vus == [(controle.st_dev, controle.st_ino, taille_avant)]
    assert (rep / FICHIER).read_bytes() == b""
    assert verifier_chaine(rep / "controle.jsonl") == 2
    lignes = (rep / "controle.jsonl").read_bytes().splitlines()
    assert json.loads(lignes[-1])["tool_use_id"] == "toolu_01"


# --- F1 : une ligne trop profonde est refusee a la relecture ------------------------


@pytest.mark.parametrize("niveaux", [65, 1_000])
def test_f1_une_ligne_trop_profonde_est_alteree_sans_recursion_error(rep, niveaux):
    # Ligne de forme exacte, dont un champ porte une imbrication au-dela de
    # PROFONDEUR_MAX (la ligne reste sous LIGNE_MAX) : JournalAltere seul.
    lignes = _remplir(rep, 1)
    profond = "[" * niveaux + "]" * niveaux
    texte = lignes[0].decode().replace('"mode":"dontAsk"', f'"mode":{profond}')
    assert profond in texte and len(texte) <= LIGNE_MAX
    _poser(rep, texte.encode())
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(rep / FICHIER)
    assert exc.value.ligne == 1


def test_f1_une_ligne_de_100000_niveaux_est_alteree_sans_recursion_error(rep):
    _poser(rep, b"[" * 100_000 + b"\n")
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(rep / FICHIER)
    assert exc.value.ligne == 1


# --- V0-2b2b SL2b, decision D8 : le principal au journal, compat des lignes v1 -------
#
# Lignes v1 ecrites par le crochet de main@3fecf2d (avant D8), telles qu'il les
# ecrivait sur la VM : delegation permise, refus, Read d'un sous-agent lecteur,
# constat, regle fixe, entree invalide, changement de config, mode auto, erreur
# interne. Produites une fois par ce code-la et figees ici : la grammaire v1 se juge
# sur ce qu'elle a vraiment ecrit, pas sur ce que le code d'aujourd'hui en pense.
JOURNAL_V1 = (
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"avant_outil","session":"5e5510e0-0000-4000-8000-000000000001","appelant":"principal","outil":"Agent","classe":"delegation","verdict":"permis","motif":"-","mode":"dontAsk","empreinte_entree":"e77951d024501faf941dda5a85f9445ed2f0023383e0d98569e6129c26cd5985","tool_use_id":"toolu_01ABC","prec":"0000000000000000000000000000000000000000000000000000000000000000"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"avant_outil","session":"5e5510e0-0000-4000-8000-000000000001","appelant":"principal","outil":"Bash","classe":"inconnue","verdict":"refuse","motif":"operation_inconnue","mode":"dontAsk","empreinte_entree":"4cf29611a66934862f29acfcc817e30b905c1ab73d5e65831413eb6b454d49db","tool_use_id":"toolu_01ABC","prec":"30318ec8a67576dad00dcb0250d9b50c41385a36fe203edfc7bc5e6f9bddaede"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"avant_outil","session":"5e5510e0-0000-4000-8000-000000000001","appelant":"lecteur","outil":"Read","classe":"lecture","verdict":"refuse","motif":"appelant_inconnu","mode":"dontAsk","empreinte_entree":"872913d48257488c875b8fa379ef4c7f3b3aa16ec39d39784e490bfc086db493","tool_use_id":"toolu_01ABC","prec":"77777681ded120b23fed8572e37a787c7827008f92fcdf9f9705fd522f2b5a03"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"apres_outil","session":"5e5510e0-0000-4000-8000-000000000001","appelant":"principal","outil":"Agent","classe":"sans_objet","verdict":"constate","motif":"-","mode":"dontAsk","empreinte_entree":"e77951d024501faf941dda5a85f9445ed2f0023383e0d98569e6129c26cd5985","tool_use_id":"toolu_01ABC","prec":"c2b48b63b233a5220fb8010b62007863534222da2427f652d6914a9d1e120e83"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"demande_permission","session":"5e5510e0-0000-4000-8000-000000000001","appelant":"principal","outil":"Agent","classe":"sans_objet","verdict":"refuse","motif":"regle_fixe","mode":"dontAsk","empreinte_entree":"e77951d024501faf941dda5a85f9445ed2f0023383e0d98569e6129c26cd5985","tool_use_id":"toolu_01ABC","prec":"c40fc6f2d7d874669e1b7cffa3614b0e294840b2175c23bf45afe6c8f5863d8d"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"avant_outil","session":"-","appelant":"-","outil":"-","classe":"inconnue","verdict":"refuse","motif":"entree_invalide","mode":"-","empreinte_entree":"-","tool_use_id":"-","prec":"4a5ccac8f71739e1ad4453ccb940d9449ebb6e7abe9a45076e1c9e53c8a163e2"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"changement_config","session":"-","appelant":"-","outil":"-","classe":"inconnue","verdict":"refuse","motif":"entree_invalide","mode":"-","empreinte_entree":"-","tool_use_id":"-","prec":"1fd5097429d9aac6a13e31cd068cd3be043253c84935d9791ede33f1b97e1882"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"avant_outil","session":"5e5510e0-0000-4000-8000-000000000001","appelant":"principal","outil":"Agent","classe":"inconnue","verdict":"refuse","motif":"mode_refuse","mode":"auto","empreinte_entree":"e77951d024501faf941dda5a85f9445ed2f0023383e0d98569e6129c26cd5985","tool_use_id":"toolu_01ABC","prec":"af92497dad9a8429ee73cccf2d3581bae521147c63e8d2fd33f20787a84c0422"}\n',
    b'{"v":1,"t":"2026-11-09T20:11:40Z","evenement":"avant_outil","session":"-","appelant":"-","outil":"-","classe":"inconnue","verdict":"refuse","motif":"erreur_interne","mode":"-","empreinte_entree":"-","tool_use_id":"-","prec":"0ffcdb87a07c25271919b48f7f32a023bf3014633328253198668321c09d96fd"}\n',
)

CLES_V1 = (
    "v", "t", "evenement", "session", "appelant", "outil", "classe", "verdict",
    "motif", "mode", "empreinte_entree", "tool_use_id", "prec",
)  # fmt: skip
CLES_V2 = (
    "v", "t", "evenement", "session", "principal", "appelant", "outil", "classe",
    "verdict", "motif", "mode", "empreinte_entree", "tool_use_id", "prec",
)  # fmt: skip
# V0-2c2 (decision Q3) : `erreur` apres `motif`, quinze cles.
CLES_V3 = (
    "v", "t", "evenement", "session", "principal", "appelant", "outil", "classe",
    "verdict", "motif", "erreur", "mode", "empreinte_entree", "tool_use_id", "prec",
)  # fmt: skip


# V0-2c2 : lignes v2 ecrites par `journal.ecrire` de main@eb83f7e (avant la cle
# `erreur`), une par famille : delegation, refus d'un sous-agent, sortie, constat,
# entree invalide apres coup, regle fixe, debut de session et son refus, erreur
# interne sans principal. Produites une fois par ce code-la et figees : la grammaire
# v2 se juge sur ce qu'elle a vraiment ecrit, pas sur ce qu'en pense le code d'aujourd'hui.
JOURNAL_V2 = tuple(
    (Path(__file__).parent / "donnees" / "journal_v2.jsonl")
    .read_bytes()
    .splitlines(keepends=True)
)


def _sha(ligne):
    return hashlib.sha256(ligne.rstrip(b"\n")).hexdigest()


def _rechainer(lignes):
    """Recalcule `prec` de chaque ligne sur la precedente, forme compacte intacte."""
    sorties, prec = [], PREC_INITIAL
    for ligne in lignes:
        donnees = json.loads(ligne)
        donnees["prec"] = prec
        brut = json.dumps(donnees, separators=(",", ":")).encode() + b"\n"
        sorties.append(brut)
        prec = _sha(brut)
    return sorties


def test_les_lignes_v1_figees_sont_bien_de_l_ancienne_grammaire():
    for ligne in JOURNAL_V1:
        donnees = json.loads(ligne)
        assert tuple(donnees) == CLES_V1
        assert donnees["v"] == 1


def test_un_journal_v1_reel_reste_relisible(rep):
    assert verifier_chaine(_poser(rep, b"".join(JOURNAL_V1))) == len(JOURNAL_V1)


def test_ecrire_sur_un_journal_v1_chaine_une_ligne_de_la_version_courante(rep):
    # V0-2c2 : la version courante est 3 (cle `erreur`, « - » hors arret en erreur).
    _poser(rep, b"".join(JOURNAL_V1))
    ecrire(rep, _entree(principal="lecteur"))
    ecrire(rep, _entree(principal="sophia"))
    lignes = _lignes(rep)
    assert lignes[: len(JOURNAL_V1)] == list(JOURNAL_V1)
    assert verifier_chaine(rep / FICHIER) == len(JOURNAL_V1) + 2
    premiere, seconde = (json.loads(x) for x in lignes[len(JOURNAL_V1) :])
    assert premiere["prec"] == _sha(JOURNAL_V1[-1])
    assert (premiere["v"], premiere["principal"], premiere["erreur"]) == (
        3,
        "lecteur",
        "-",
    )
    assert (seconde["v"], seconde["principal"], seconde["erreur"]) == (3, "sophia", "-")


@pytest.mark.parametrize("principal", ["sophia", "lecteur"])
def test_une_ligne_ecrite_porte_le_principal(rep, principal):
    # V0-2c2 : ce qui s'ecrit est de version 3, ses quinze cles dans l'ordre.
    ecrire(rep, _entree(principal=principal))
    (ligne,) = _lignes(rep)
    donnees = json.loads(ligne)
    assert tuple(donnees) == CLES_V3
    assert (donnees["v"], donnees["principal"], donnees["erreur"]) == (
        3,
        principal,
        "-",
    )
    assert donnees["appelant"] == APPELANT_PRINCIPAL
    assert verifier_chaine(rep / FICHIER) == 1


def test_la_ligne_d_erreur_interne_sans_principal_valide_porte_un_tiret(rep):
    ecrire(
        rep,
        _entree(
            principal=ABSENT,
            classe=ClasseAction.INCONNUE,
            verdict=Verdict.REFUSE,
            motif=MotifInterne.ERREUR_INTERNE,
            **BORNES_ABSENTES,
        ),
    )
    (ligne,) = [json.loads(x) for x in _lignes(rep)]
    assert (ligne["v"], ligne["principal"], ligne["motif"], ligne["erreur"]) == (
        3,
        "-",
        "erreur_interne",
        "-",
    )
    assert verifier_chaine(rep / FICHIER) == 1


@pytest.mark.parametrize(
    "motif", [None, Motif.APPELANT_INCONNU, MotifInterne.REGLE_FIXE]
)
def test_le_principal_tiret_n_est_admis_qu_avec_l_erreur_interne(motif):
    champs = {"motif": motif}
    if motif is not None:
        champs |= {"verdict": Verdict.REFUSE}
    if motif is MotifInterne.REGLE_FIXE:
        champs |= {
            "evenement": Evenement.DEMANDE_PERMISSION,
            "classe": SansObjet.SANS_OBJET,
        }
    _entree(principal="sophia", **champs)  # temoin : la meme ligne, attribuee
    with pytest.raises(ValueError):
        _entree(principal=ABSENT, **champs)


@pytest.mark.parametrize(
    "principal",
    ["", "Sophia", "comptable", "principal", "lecteur ", b"sophia", 1, ("sophia",)],
    ids=ascii,
)
def test_un_principal_hors_ensemble_est_refuse_a_la_construction(principal):
    with pytest.raises((ValueError, TypeError)):
        _entree(principal=principal)


def test_ecrire_refuse_une_entree_sans_principal_sans_rien_ouvrir(tmp_path):
    appels = []

    def espion(descripteur):
        appels.append(descripteur)
        return FS_APPEND_FL

    absent = tmp_path / "absent"
    # TypeError, et non JournalIndisponible : rien n'a ete ouvert.
    with pytest.raises(TypeError):
        ecrire_reel(absent, _entree(principal=None), lire_attributs=espion)
    assert appels == []
    assert not absent.exists()


def test_une_ligne_v1_apres_une_ligne_v2_est_une_alteration(rep):
    ecrire(rep, _entree(principal="sophia"))
    (v2,) = _lignes(rep)
    v1 = json.loads(JOURNAL_V1[0])
    v1["prec"] = _sha(v2)
    v1 = json.dumps(v1, separators=(",", ":")).encode() + b"\n"
    assert _altere(rep, v2 + v1) == 2
    # Temoin : la meme ligne v1, en tete de chaine, est relisible.
    assert verifier_chaine(_poser(rep, b"".join(_rechainer([v1, v2])))) == 2


def test_une_v1_apres_une_v2_reste_vue_meme_si_l_on_ecrit_ensuite(rep):
    ecrire(rep, _entree(principal="sophia"))
    (v2,) = _lignes(rep)
    v1 = _modifier(JOURNAL_V1[0], prec=_sha(v2))
    _poser(rep, v2 + v1)
    ecrire(rep, _entree(principal="lecteur"))
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(rep / FICHIER)
    assert exc.value.ligne == 2


def test_une_ligne_v1_de_classe_sortie_est_une_alteration(rep):
    # « sortie » n'existait pas en v1 : une telle ligne n'a pas pu etre ecrite alors.
    (forgee,) = _rechainer([_modifier(JOURNAL_V1[0], classe="sortie")])
    assert _altere(rep, forgee) == 1
    _refuse_sans_toucher(rep)
    # Temoin : la meme classe en v2 se relit.
    _poser(rep, b"")
    ecrire(rep, _entree(principal="lecteur", classe=ClasseAction.SORTIE))
    assert verifier_chaine(rep / FICHIER) == 1


@pytest.mark.parametrize(
    "v", [True, False, 0, 4, -1, "3", "2", "1", 3.0, 2.0, 1.0, None, [3]], ids=repr
)
def test_une_version_hors_des_trois_est_une_alteration(rep, v):
    # V0-2c2 : trois versions se relisent (1, 2, 3) ; 3 n'est plus hors grammaire.
    ecrire(rep, _entree(principal="sophia"))
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, v=v)) == 1
    (ancienne,) = _rechainer([JOURNAL_V1[0]])
    assert _altere(rep, _modifier(ancienne, v=v)) == 1
    (v2,) = _rechainer([JOURNAL_V2[0]])
    assert _altere(rep, _modifier(v2, v=v)) == 1


@pytest.mark.parametrize(
    ("origine", "v"), [("v1", 2), ("v1", 3), ("v2", 1), ("v2", 3), ("v3", 1), ("v3", 2)]
)
def test_une_ligne_qui_change_de_version_sans_changer_de_cles_est_une_alteration(
    rep, origine, v
):
    # Chaque version a ses cles : le numero seul ne fait pas passer une ligne.
    ecrire(rep, _entree(principal="sophia"))
    (v3,) = _lignes(rep)
    (v1,) = _rechainer([JOURNAL_V1[0]])
    (v2,) = _rechainer([JOURNAL_V2[0]])
    ligne = {"v1": v1, "v2": v2, "v3": v3}[origine]
    assert verifier_chaine(_poser(rep, ligne)) == 1  # temoin
    assert _altere(rep, _modifier(ligne, v=v)) == 1


def _sans_cle(ligne, cle):
    donnees = json.loads(ligne)
    del donnees[cle]
    return json.dumps(donnees, separators=(",", ":")).encode() + b"\n"


def _avec_principal_v1(ligne, valeur):
    donnees = json.loads(ligne)
    rangees = {}
    for cle, val in donnees.items():
        rangees[cle] = val
        if cle == "session":
            rangees["principal"] = valeur
    return json.dumps(rangees, separators=(",", ":")).encode() + b"\n"


def test_les_deux_grammaires_ne_se_melent_pas(rep):
    ecrire(rep, _entree(principal="sophia"))
    (v2,) = _lignes(rep)
    (v1,) = _rechainer([JOURNAL_V1[0]])
    cas = {
        "v2_sans_principal": _sans_cle(v2, "principal"),
        "v1_avec_principal": _avec_principal_v1(v1, "sophia"),
        "v1_avec_principal_nul": _avec_principal_v1(v1, None),
        "v2_principal_nul": _modifier(v2, principal=None),
        "v2_principal_hors_ensemble": _modifier(v2, principal="comptable"),
        "v2_principal_tiret_hors_erreur": _modifier(v2, principal="-"),
        "v2_principal_en_fin": _modifier(
            _sans_cle(v2, "principal"), principal="sophia"
        ),
    }
    for nom, ligne in cas.items():
        assert _altere(rep, ligne) == 1, nom
    # Temoin : les deux lignes d'origine, chacune seule, se relisent.
    assert verifier_chaine(_poser(rep, v2)) == 1
    assert verifier_chaine(_poser(rep, v1)) == 1


# --- SL5b1 : la ligne `debut_session` (registre sophia-sl5, SL5b C1) ---------------
#
# Bancs ecrits depuis le cadrage SL5b (C1, « Bancs SL5b1 ») et la decision Q-B
# (option A : pas de nouvelle VERSION). L'oracle exhaustif est `_attendue` plus haut ;
# ici, les cas nommes qui le gardent lisiblement.

TEXTE_INJECTE = "Sorties du Lecteur...\n" + '{"ecartees":0,"omises":0}\n'


def _debut_session(**champs):
    base = {
        "evenement": Evenement.DEBUT_SESSION,
        "outil": ABSENT,
        "classe": SansObjet.SANS_OBJET,
        "verdict": Constat.CONSTATE,
        "motif": None,
        "empreinte_entree": empreinte(TEXTE_INJECTE),
        "tool_use_id": ABSENT,
    }
    base.update(champs)
    return _entree(**base)


def _debuts_coherents():
    """Une ligne `debut_session` coherente par motif du contrat."""
    lignes = [_debut_session()]
    for motif in sorted(MOTIFS_SESSION - {None}, key=lambda m: m.value):
        champs = {"motif": motif, "empreinte_entree": ABSENT}
        if motif is MotifInterne.ERREUR_INTERNE:
            champs.update(BORNES_ABSENTES)
        lignes.append(_debut_session(**champs))
    return lignes


def test_sl5b1_chaque_ligne_debut_session_coherente_s_ecrit_et_se_relit(rep):
    lignes = _debuts_coherents()
    assert len(lignes) == 6
    # Melees a d'autres familles : la chaine reste verte, ligne a ligne.
    ecrire(rep, _entree())
    for entree in lignes:
        ecrire(rep, entree)
        ecrire(rep, _entree(tool_use_id="toolu_02"))
    assert verifier_chaine(rep / FICHIER) == 1 + 2 * len(lignes)
    relues = [json.loads(x) for x in _lignes(rep)][1::2]
    assert [x["evenement"] for x in relues] == ["debut_session"] * len(lignes)
    assert {x["motif"] for x in relues} == {
        ABSENT,
        "entree_invalide",
        "appelant_inconnu",
        "erreur_interne",
        "sorties_refusees",
        "trop_entrees",
    }
    assert all(
        (x["verdict"], x["classe"]) == ("constate", "sans_objet") for x in relues
    )
    assert relues[0]["empreinte_entree"] == empreinte(TEXTE_INJECTE)


def test_sl5b1_la_relecture_par_repere_rend_les_lignes_debut_session(rep):
    # C1 [S] : la relecture (relire_depuis) ne bute pas sur debut_session.
    from sophia.journal import relire_depuis, reperer

    ecrire(rep, _entree())
    repere = reperer(rep, lire_attributs=avec_append)
    lignes = _debuts_coherents()
    for entree in lignes:
        ecrire(rep, entree)
    relues = relire_depuis(rep, repere, maximum=2**20, lire_attributs=avec_append)
    assert relues == tuple(lignes)


@pytest.mark.parametrize(
    "champs",
    [
        {"empreinte_entree": ABSENT},  # injecte sans empreinte
        {"motif": MotifInterne.SORTIES_REFUSEES},  # echec avec empreinte
        {"motif": MotifInterne.TROP_ENTREES},
        {"motif": Motif.ENTREE_INVALIDE},
        {"motif": Motif.APPELANT_INCONNU},
        {"motif": Motif.JOURNAL_INDISPONIBLE, "empreinte_entree": ABSENT},
        {"motif": Motif.ECHEANCE, "empreinte_entree": ABSENT},
        {"motif": MotifInterne.REGLE_FIXE, "empreinte_entree": ABSENT},
        {"motif": Motif.MODE_REFUSE, "empreinte_entree": ABSENT},
        {"verdict": Verdict.PERMIS},
        {"verdict": Verdict.REFUSE, "motif": Motif.APPELANT_INCONNU,
         "empreinte_entree": ABSENT},
        {"classe": ClasseAction.LECTURE},
        {"classe": ClasseAction.INCONNUE, "motif": MotifInterne.ERREUR_INTERNE,
         **BORNES_ABSENTES},
        {"motif": MotifInterne.ERREUR_INTERNE, "empreinte_entree": ABSENT},  # bornes
    ],
    ids=lambda c: "-".join(f"{k}={getattr(v, 'value', v)}" for k, v in c.items())[:60],
)  # fmt: skip
def test_sl5b1_une_ligne_debut_session_incoherente_est_refusee(champs):
    with pytest.raises(ValueError):
        _debut_session(**champs)


@pytest.mark.parametrize(
    ("evenement", "motif"),
    [
        (evenement, motif)
        for motif in sorted(MOTIFS_SORTIES, key=lambda m: m.value)
        for evenement in Evenement
        if evenement is not Evenement.DEBUT_SESSION
        # V0-3e1 : `trop_entrees` est aussi un motif de `debut_memoire` (contrat C8),
        # change de contrat voulu ; la paire est gardee en positif par
        # test_v0_3e1_chaque_ligne_debut_memoire_coherente_s_ecrit_et_se_relit.
        and (evenement, motif) != (Evenement.DEBUT_MEMOIRE, MotifInterne.TROP_ENTREES)
    ],
    ids=str,
)
def test_sl5b1_les_motifs_des_sorties_sont_refuses_hors_debut_session(evenement, motif):
    # Sous chaque forme qui serait coherente pour un autre motif de l'evenement.
    formes = [
        {"verdict": Verdict.REFUSE, "classe": ClasseAction.INCONNUE},
        {"verdict": Verdict.REFUSE, "classe": SansObjet.SANS_OBJET},
        {"verdict": Constat.CONSTATE, "classe": SansObjet.SANS_OBJET},
    ]
    for forme in formes:
        for empreinte_entree in (empreinte("x"), ABSENT):
            with pytest.raises(ValueError):
                _entree(
                    evenement=evenement,
                    motif=motif,
                    empreinte_entree=empreinte_entree,
                    **forme,
                )


def test_sl5b1_une_ligne_v1_debut_session_est_une_alteration(rep):
    # Q-B option A : debut_session n'existait pas en v1 (comme la classe « sortie »).
    apres_v1 = next(x for x in JOURNAL_V1 if b'"apres_outil"' in x)
    (forgee,) = _rechainer(
        [_modifier(apres_v1, evenement="debut_session", outil="-", tool_use_id="-")]
    )
    assert _altere(rep, forgee) == 1
    # Meme ligne en echec : refusee aussi.
    (echec,) = _rechainer(
        [
            _modifier(
                apres_v1,
                evenement="debut_session",
                outil="-",
                tool_use_id="-",
                motif="sorties_refusees",
                empreinte_entree="-",
            )
        ]
    )
    assert _altere(rep, echec) == 1
    # Temoin : la ligne v1 d'origine se relit, et debut_session en v2 aussi.
    assert verifier_chaine(_poser(rep, _rechainer([apres_v1])[0])) == 1
    _poser(rep, b"")
    ecrire(rep, _debut_session())
    assert verifier_chaine(rep / FICHIER) == 1


@pytest.mark.parametrize("motif", ["sorties_refusees", "trop_entrees"])
def test_sl5b1_un_motif_des_sorties_forge_sur_un_autre_evenement_est_altere(rep, motif):
    ecrire(rep, _entree(verdict=Verdict.REFUSE, motif=Motif.HORS_BOITE))
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, motif=motif)) == 1


# --- V0-2c2 : la ligne `arret_en_erreur` et la version 3 (registre V0-2c) -----------
#
# Bancs ecrits depuis les contrats S2, S4, S5 et la decision Q3 (journal seul, nouvel
# evenement, type d'erreur en liste fermee, montee de version) : la version 3 ajoute
# la cle `erreur` apres `motif` ; les lignes v1 et v2 se relisent et se chainent,
# jamais apres une ligne plus recente ; une v2 ne porte jamais `arret_en_erreur`.
# La liste fermee des douze types vit dans l'adaptateur (decision D-c2-2) : le
# journal n'en tient que la grammaire ; les bancs de la liste sont ceux du crochet.

ERREURS_DU_CADRAGE = (
    "rate_limit",
    "overloaded",
    "authentication_failed",
    "oauth_org_not_allowed",
    "account_on_hold",
    "billing_error",
    "invalid_request",
    "model_not_found",
    "server_error",
    "max_output_tokens",
    "cloud_credential_error",
    "unknown",
)


def _arret(**champs):
    """Une ligne `arret_en_erreur` comme le crochet l'ecrit pour une entree valide."""
    base = {
        "evenement": Evenement.ARRET_EN_ERREUR,
        "outil": ABSENT,
        "classe": SansObjet.SANS_OBJET,
        "verdict": Constat.CONSTATE,
        "motif": None,
        "empreinte_entree": ABSENT,
        "tool_use_id": ABSENT,
        "erreur": TYPE_ERREUR,
    }
    base.update(champs)
    return _entree(**base)


def test_c2_les_lignes_v2_figees_sont_bien_de_la_grammaire_v2():
    assert len(JOURNAL_V2) == 9
    for ligne in JOURNAL_V2:
        donnees = json.loads(ligne)
        assert tuple(donnees) == CLES_V2
        assert donnees["v"] == 2


def test_c2_un_journal_v2_reel_reste_relisible(rep):
    assert verifier_chaine(_poser(rep, b"".join(JOURNAL_V2))) == len(JOURNAL_V2)


def test_c2_ecrire_sur_un_journal_v2_chaine_une_ligne_v3(rep):
    _poser(rep, b"".join(JOURNAL_V2))
    ecrire(rep, _entree())
    ecrire(rep, _arret())
    lignes = _lignes(rep)
    assert lignes[: len(JOURNAL_V2)] == list(JOURNAL_V2)
    assert verifier_chaine(rep / FICHIER) == len(JOURNAL_V2) + 2
    premiere, seconde = (json.loads(x) for x in lignes[len(JOURNAL_V2) :])
    assert premiere["prec"] == _sha(JOURNAL_V2[-1])
    assert tuple(premiere) == tuple(seconde) == CLES_V3
    assert (premiere["v"], premiere["erreur"]) == (3, "-")
    assert (seconde["v"], seconde["evenement"], seconde["erreur"]) == (
        3,
        "arret_en_erreur",
        TYPE_ERREUR,
    )


def test_c2_un_journal_v1_puis_v2_puis_v3_se_chaine(rep):
    _poser(rep, b"".join(_rechainer([*JOURNAL_V1, *JOURNAL_V2])))
    ecrire(rep, _arret())
    assert verifier_chaine(rep / FICHIER) == len(JOURNAL_V1) + len(JOURNAL_V2) + 1


@pytest.mark.parametrize("ancienne", ["v1", "v2"])
def test_c2_une_ligne_ancienne_apres_une_ligne_v3_est_une_alteration(rep, ancienne):
    ecrire(rep, _entree())
    (v3,) = _lignes(rep)
    source = JOURNAL_V1[0] if ancienne == "v1" else JOURNAL_V2[0]
    vieille = _modifier(source, prec=_sha(v3))
    assert _altere(rep, v3 + vieille) == 2
    # Temoin : la meme ligne ancienne, avant la v3, se relit.
    assert verifier_chaine(_poser(rep, b"".join(_rechainer([source, v3])))) == 2


def test_c2_une_v2_apres_une_v3_reste_vue_meme_si_l_on_ecrit_ensuite(rep):
    ecrire(rep, _arret())
    (v3,) = _lignes(rep)
    _poser(rep, v3 + _modifier(JOURNAL_V2[0], prec=_sha(v3)))
    ecrire(rep, _entree())
    with pytest.raises(JournalAltere) as exc:
        verifier_chaine(rep / FICHIER)
    assert exc.value.ligne == 2


def _ligne_v2_d_arret():
    """La premiere ligne v2 figee, devenue un arret en erreur conforme en tout sauf
    la version : constat sans objet, ni outil, ni identifiant, ni empreinte."""
    (ligne,) = _rechainer(
        [
            _modifier(
                JOURNAL_V2[0],
                evenement="arret_en_erreur",
                outil="-",
                classe="sans_objet",
                verdict="constate",
                empreinte_entree="-",
                tool_use_id="-",
            )
        ]
    )
    return ligne


def test_c2_une_ligne_v2_ne_porte_jamais_arret_en_erreur(rep):
    assert _altere(rep, _ligne_v2_d_arret()) == 1
    # Ni avec un motif (la forme d'une entree invalide), ni apres une ligne v2 valide.
    invalide = _modifier(_ligne_v2_d_arret(), motif="entree_invalide")
    assert _altere(rep, b"".join(_rechainer([invalide]))) == 1
    suite = _rechainer([JOURNAL_V2[0], _ligne_v2_d_arret()])
    assert _altere(rep, b"".join(suite)) == 2


def test_c2_une_entree_d_arret_sans_cle_erreur_ne_se_construit_pas():
    # `erreur=None` est la ligne v2 relue : un arret n'en a pas.
    with pytest.raises(ValueError):
        _arret(erreur=None)
    with pytest.raises(ValueError):
        _arret(erreur=None, motif=Motif.ENTREE_INVALIDE)
    # Une ligne v1 (sans principal) ne porte pas de type d'erreur.
    with pytest.raises(ValueError):
        _arret(principal=None)


def test_c2_une_ligne_v1_ne_porte_jamais_arret_en_erreur(rep):
    # La forme d'une entree invalide, seule admissible sans type d'erreur.
    (forgee,) = _rechainer(
        [
            _modifier(
                JOURNAL_V1[5],
                evenement="arret_en_erreur",
                classe="sans_objet",
                verdict="constate",
            )
        ]
    )
    assert _altere(rep, forgee) == 1
    (temoin,) = _rechainer([JOURNAL_V1[5]])
    assert verifier_chaine(_poser(rep, temoin)) == 1


def _v3_en_v2(ligne):
    """`ligne` v3 sans sa cle `erreur`, en version 2."""
    donnees = json.loads(ligne)
    del donnees["erreur"]
    donnees["v"] = 2
    return json.dumps(donnees, separators=(",", ":")).encode() + b"\n"


def test_c2_les_grammaires_v2_et_v3_ne_se_melent_pas(rep):
    ecrire(rep, _entree())
    (v3,) = _lignes(rep)
    (v2,) = _rechainer([JOURNAL_V2[0]])
    donnees = json.loads(v3)
    deplacee = {k: val for k, val in donnees.items() if k != "erreur"}
    deplacee["erreur"] = "-"
    cas = {
        "v3_sans_erreur": _sans_cle(v3, "erreur"),
        "v3_erreur_nulle": _modifier(v3, erreur=None),
        "v3_erreur_en_fin": json.dumps(deplacee, separators=(",", ":")).encode()
        + b"\n",
        "v3_erreur_vide": _modifier(v3, erreur=""),
        "v3_erreur_nombre": _modifier(v3, erreur=0),
        "v2_avec_erreur": _modifier(v2, erreur="-"),
        "v2_avec_erreur_nulle": _modifier(v2, erreur=None),
    }
    for nom, ligne in cas.items():
        assert _altere(rep, ligne) == 1, nom
    # Temoins : les deux lignes d'origine, et la v3 ramenee en v2 a ses cles.
    assert verifier_chaine(_poser(rep, v3)) == 1
    assert verifier_chaine(_poser(rep, v2)) == 1
    assert verifier_chaine(_poser(rep, _v3_en_v2(v3))) == 1


def test_c2_ecrire_refuse_une_entree_sans_erreur_sans_rien_ouvrir(tmp_path):
    appels = []

    def espion(descripteur):
        appels.append(descripteur)
        return FS_APPEND_FL

    absent = tmp_path / "absent"
    # TypeError, et non JournalIndisponible : la v2 se relit, elle ne s'ecrit plus.
    with pytest.raises(TypeError):
        ecrire_reel(absent, _entree(erreur=None), lire_attributs=espion)
    assert appels == []
    assert not absent.exists()


@pytest.mark.parametrize("erreur", [*ERREURS_DU_CADRAGE, "hors_liste"])
def test_c2_chaque_type_d_erreur_s_ecrit_et_se_relit(rep, erreur):
    entree = _arret(erreur=erreur)
    repere = reperer(rep, lire_attributs=avec_append)
    ecrire(rep, entree)
    (ligne,) = [json.loads(x) for x in _lignes(rep)]
    assert tuple(ligne) == CLES_V3
    assert (ligne["v"], ligne["evenement"], ligne["erreur"], ligne["motif"]) == (
        3,
        "arret_en_erreur",
        erreur,
        "-",
    )
    assert (ligne["outil"], ligne["tool_use_id"], ligne["empreinte_entree"]) == (
        "-",
        "-",
        "-",
    )
    assert verifier_chaine(rep / FICHIER) == 1
    (relue,) = relire_depuis(rep, repere, maximum=2**20, lire_attributs=avec_append)
    assert relue == entree


@pytest.mark.parametrize("principal", ["sophia", "lecteur"])
@pytest.mark.parametrize(
    "motif", [Motif.ENTREE_INVALIDE, MotifInterne.ERREUR_INTERNE], ids=str
)
def test_c2_l_arret_en_entree_invalide_ou_en_erreur_interne_porte_un_tiret(
    rep, principal, motif
):
    champs = {"principal": principal, "motif": motif, "erreur": ABSENT}
    champs.update(
        {k: ABSENT for k in ("session", "appelant", "mode")}
        if motif is Motif.ENTREE_INVALIDE
        else BORNES_ABSENTES
    )
    ecrire(rep, _arret(**champs))
    (ligne,) = [json.loads(x) for x in _lignes(rep)]
    assert (ligne["motif"], ligne["erreur"], ligne["principal"]) == (
        motif.value,
        "-",
        principal,
    )
    assert verifier_chaine(rep / FICHIER) == 1
    # Un type d'erreur en plus du motif est incoherent.
    with pytest.raises(ValueError):
        _arret(**{**champs, "erreur": TYPE_ERREUR})


ERREURS_HORS_GRAMMAIRE = [
    "",
    "Rate_limit",
    "RATE_LIMIT",
    "1rate",
    "_rate",
    "rate-limit",
    "rate limit",
    "rate_limit ",
    "rate_limit\n",
    "rate|limit",
    "a" * 33,
    "échec",
    "rate_lımit",
    "h:" + "0" * 64,
    "-x",
]


@pytest.mark.parametrize("erreur", ERREURS_HORS_GRAMMAIRE, ids=ascii)
def test_c2_un_type_d_erreur_hors_grammaire_est_refuse(rep, erreur):
    with pytest.raises(ValueError):
        _arret(erreur=erreur)
    ecrire(rep, _arret())
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, erreur=erreur)) == 1


@pytest.mark.parametrize(
    "erreur", [1, 1.5, True, b"rate_limit", ["rate_limit"]], ids=repr
)
def test_c2_un_type_d_erreur_non_texte_est_refuse(rep, erreur):
    with pytest.raises((ValueError, TypeError)):
        _arret(erreur=erreur)
    if not isinstance(erreur, bytes):
        ecrire(rep, _arret())
        (ligne,) = _lignes(rep)
        assert _altere(rep, _modifier(ligne, erreur=erreur)) == 1


def test_c2_la_grammaire_admet_un_type_hors_de_la_liste_du_cadrage():
    # D-c2-2 : le journal tient la grammaire, pas la liste (comme `mode`).
    for erreur in ("a", "a" * 32, "futur_type_1"):
        assert _arret(erreur=erreur).erreur == erreur


@pytest.mark.parametrize(
    "evenement",
    [e for e in Evenement if e is not Evenement.ARRET_EN_ERREUR],
    ids=str,
)
def test_c2_un_type_d_erreur_hors_arret_en_erreur_est_refuse(rep, evenement):
    # Sous la forme coherente de chaque evenement, seule `erreur` change.
    formes = {
        Evenement.AVANT_OUTIL: {},
        Evenement.DEMANDE_PERMISSION: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Verdict.REFUSE,
            "motif": MotifInterne.REGLE_FIXE,
        },
        Evenement.CHANGEMENT_CONFIG: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Verdict.REFUSE,
            "motif": MotifInterne.REGLE_FIXE,
        },
        Evenement.APRES_OUTIL: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
        },
        Evenement.ECHEC_OUTIL: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
        },
        Evenement.DEBUT_SESSION: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
        },
        Evenement.DEBUT_MEMOIRE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
            "comptes": COMPTES_SUCCES,
        },
        Evenement.DEBUT_REPRISE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
            "comptes": COMPTES_REPRISE,
        },
        Evenement.OUBLI: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_OUBLI,
        },
        Evenement.OUVERTURE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_OUVERTURE,
        },
        Evenement.DEMANDE_MEMOIRE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_DEMANDE,
        },
    }
    champs = {"evenement": evenement, **formes[evenement]}
    ecrire(rep, _entree(**champs))  # temoin : coherente a « - »
    (ligne,) = _lignes(rep)
    for erreur in (TYPE_ERREUR, "hors_liste"):
        with pytest.raises(ValueError):
            _entree(**champs, erreur=erreur)
        assert _altere(rep, _modifier(ligne, erreur=erreur)) == 1


def test_c2_une_ligne_d_arret_coherente_de_chaque_forme_se_chaine(rep):
    formes = [
        _arret(),
        _arret(principal="lecteur", erreur="overloaded"),
        _arret(appelant="redacteur", mode="h:" + "1" * 64),
        _arret(
            motif=Motif.ENTREE_INVALIDE,
            erreur=ABSENT,
            session=ABSENT,
            appelant=ABSENT,
            mode=ABSENT,
        ),
        _arret(
            principal=ABSENT,
            motif=MotifInterne.ERREUR_INTERNE,
            erreur=ABSENT,
            **BORNES_ABSENTES,
        ),
    ]
    for entree in formes:
        ecrire(rep, entree)
    ecrire(rep, _entree())
    assert verifier_chaine(rep / FICHIER) == len(formes) + 1


# --- V0-3f2 : la ligne `oubli` (registre sophia-v0-3, « Implementation V0-3f2 »,
# CONTRAT OBSERVABLE, point « Journal ») -------------------------------------------

SESSION_OUBLIEE = "5e55a0-1c"


def _oubli(**champs):
    """La ligne d'oubli telle que le contrat la decrit : la session seule."""
    base = {
        "evenement": Evenement.OUBLI,
        "session": SESSION_OUBLIEE,
        "classe": SansObjet.SANS_OBJET,
        "verdict": Constat.CONSTATE,
        "motif": None,
        **BORNES_OUBLI,
    }
    base.update(champs)
    return _entree(**base)


def test_f2_une_ligne_oubli_conforme_s_ecrit_dans_la_forme_du_contrat(rep):
    ecrire(rep, _oubli())
    assert verifier_chaine(rep / FICHIER) == 1
    (ligne,) = _lignes(rep)
    donnees = json.loads(ligne)
    assert list(donnees) == [
        "v",
        "t",
        "evenement",
        "session",
        "principal",
        "appelant",
        "outil",
        "classe",
        "verdict",
        "motif",
        "erreur",
        "mode",
        "empreinte_entree",
        "tool_use_id",
        "prec",
    ]
    assert {k: v for k, v in donnees.items() if k not in ("t", "prec")} == {
        "v": 3,
        "evenement": "oubli",
        "session": SESSION_OUBLIEE,
        "principal": "-",
        "appelant": "-",
        "outil": "-",
        "classe": "sans_objet",
        "verdict": "constate",
        "motif": "-",
        "erreur": "-",
        "mode": "-",
        "empreinte_entree": "-",
        "tool_use_id": "-",
    }


def test_f2_une_session_de_64_caracteres_est_admise_sur_oubli(rep):
    ecrire(rep, _oubli(session="f" * 64))
    assert verifier_chaine(rep / FICHIER) == 1


ECARTS_OUBLI = [
    {"principal": "sophia"},
    {"principal": "lecteur"},
    {"principal": None},
    {"appelant": APPELANT_PRINCIPAL},
    {"appelant": "redacteur"},
    {"outil": "Read"},
    {"mode": "dontAsk"},
    {"empreinte_entree": empreinte("contenu")},
    {"tool_use_id": "toolu_01"},
    {"session": ABSENT},
    {"session": "h:" + "1" * 64},
    {"erreur": None},
    {"erreur": TYPE_ERREUR},
    *({"motif": m} for m in (*Motif, *MotifInterne)),
    *({"verdict": v} for v in Verdict),
    *({"classe": c} for c in ClasseAction),
]


def _id_ecart(champs):
    ((cle, valeur),) = champs.items()
    return f"{cle}={getattr(valeur, 'value', valeur)}"[:40]


@pytest.mark.parametrize("champs", ECARTS_OUBLI, ids=_id_ecart)
def test_f2_tout_champ_de_l_oubli_hors_de_son_contrat_est_refuse(rep, champs):
    _oubli()  # temoin : la forme du contrat se construit
    with pytest.raises(ValueError):
        _oubli(**champs)


@pytest.mark.parametrize(
    "champs", [c for c in ECARTS_OUBLI if None not in c.values()], ids=_id_ecart
)
def test_f2_tout_champ_de_l_oubli_hors_contrat_pose_a_la_main_est_altere(rep, champs):
    ecrire(rep, _oubli())
    (ligne,) = _lignes(rep)
    ((cle, valeur),) = champs.items()
    posee = getattr(valeur, "value", valeur)
    assert _altere(rep, _modifier(ligne, **{cle: posee})) == 1


def test_f2_un_principal_absent_reste_refuse_hors_oubli_et_erreur_interne(rep):
    formes = {
        Evenement.AVANT_OUTIL: {},
        Evenement.DEMANDE_PERMISSION: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Verdict.REFUSE,
            "motif": MotifInterne.REGLE_FIXE,
        },
        Evenement.CHANGEMENT_CONFIG: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Verdict.REFUSE,
            "motif": MotifInterne.REGLE_FIXE,
        },
        Evenement.APRES_OUTIL: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
        },
        Evenement.ECHEC_OUTIL: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
        },
        Evenement.DEBUT_SESSION: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
        },
        Evenement.DEBUT_MEMOIRE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
            "comptes": COMPTES_SUCCES,
        },
        Evenement.DEBUT_REPRISE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
            "comptes": COMPTES_REPRISE,
        },
        Evenement.ARRET_EN_ERREUR: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
            "empreinte_entree": ABSENT,
            "erreur": TYPE_ERREUR,
        },
        Evenement.OUVERTURE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_OUVERTURE,
        },
        Evenement.DEMANDE_MEMOIRE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_DEMANDE,
        },
    }
    assert set(formes) == set(Evenement) - {Evenement.OUBLI}
    for evenement, forme in formes.items():
        ecrire(rep, _entree(evenement=evenement, **forme))  # temoin
        # Meme avec l'appelant a « - » comme sur une ligne d'oubli.
        for appelant in (APPELANT_PRINCIPAL, ABSENT):
            with pytest.raises(ValueError):
                _entree(
                    **{
                        **forme,
                        "evenement": evenement,
                        "principal": ABSENT,
                        "appelant": appelant,
                    }
                )
    for ligne in _lignes(rep):
        donnees = json.loads(ligne)
        posee = _rechainer([_modifier(ligne, principal=ABSENT)])[0]
        assert _altere(rep, posee) == 1, donnees["evenement"]


def _vers_v2(ligne):
    """La meme ligne dans la grammaire v2 : sans la cle `erreur`, `v` a 2, en tete."""
    (v2,) = _rechainer([_sans_cle(_modifier(ligne, v=2), "erreur")])
    return v2


def _vers_v1(ligne):
    """La meme ligne dans la grammaire v1 : ni `principal` ni `erreur`, `v` a 1."""
    sans = _sans_cle(_sans_cle(_modifier(ligne, v=1), "erreur"), "principal")
    (v1,) = _rechainer([sans])
    return v1


def test_f2_une_ligne_oubli_v1_ou_v2_est_une_alteration(rep):
    ecrire(rep, _entree(principal="sophia"))
    ecrire(rep, _oubli())
    temoin, oubli = _lignes(rep)
    # Temoin : la meme conversion rend une ligne relisible pour un evenement d'alors.
    assert verifier_chaine(_poser(rep, _vers_v2(temoin))) == 1
    assert verifier_chaine(_poser(rep, _vers_v1(temoin))) == 1
    assert _altere(rep, _vers_v2(oubli)) == 1
    assert _altere(rep, _vers_v1(oubli)) == 1
    # Un principal d'alors ne fait pas passer la ligne v2 non plus.
    for principal in ("sophia", "lecteur"):
        (forgee,) = _rechainer([_modifier(_vers_v2(oubli), principal=principal)])
        assert _altere(rep, forgee) == 1


def test_f2_une_ligne_oubli_se_relit_dans_une_fenetre_de_relire_depuis(rep):
    ecrire(rep, _entree())
    repere = reperer(rep, lire_attributs=avec_append)
    lignes = [_entree(session=SESSION_OUBLIEE), _oubli(), _entree()]
    for entree in lignes:
        ecrire(rep, entree)
    relues = relire_depuis(rep, repere, maximum=2**20, lire_attributs=avec_append)
    assert relues == tuple(lignes)
    assert verifier_chaine(rep / FICHIER) == 4


# --- V0-3e1 : la ligne `debut_memoire` (registre sophia-v0-3, cadrage V0-3e, C8/C9) --
#
# Forme de `debut_session`, motifs propres : absent (souvenirs injectes),
# entree_invalide, appelant_inconnu, erreur_interne, trop_entrees, memoire_absente,
# memoire_refusee, memoire_panne, memoire_retiree. Les motifs memoire_* sur elle seule,
# sorties_refusees jamais sur elle. Elle n'existe qu'en v3.

TEXTE_MEMOIRE = "Souvenirs...\n" + '{"doublons":0,"ecartes":0,"omis":0}\n'


def _debut_memoire(**champs):
    base = {
        "evenement": Evenement.DEBUT_MEMOIRE,
        "outil": ABSENT,
        "classe": SansObjet.SANS_OBJET,
        "verdict": Constat.CONSTATE,
        "motif": None,
        "mode": ABSENT,
        "empreinte_entree": empreinte(TEXTE_MEMOIRE),
        "tool_use_id": ABSENT,
    }
    base.update(champs)
    if base["motif"] is None:
        # Correctifs de relecture V0-3e1 : un succes porte ses comptes.
        base.setdefault("comptes", COMPTES_SUCCES)
    return _entree(**base)


def _debuts_memoire_coherents():
    lignes = [_debut_memoire()]
    for motif in sorted(MOTIFS_MEMOIRE - {None}, key=lambda m: m.value):
        champs = {"motif": motif, "empreinte_entree": ABSENT}
        if motif is MotifInterne.ERREUR_INTERNE:
            champs.update(BORNES_ABSENTES)
        lignes.append(_debut_memoire(**champs))
    return lignes


def test_v0_3e1_chaque_ligne_debut_memoire_coherente_s_ecrit_et_se_relit(rep):
    lignes = _debuts_memoire_coherents()
    assert len(lignes) == 9
    ecrire(rep, _entree())
    for entree in lignes:
        ecrire(rep, entree)
    assert verifier_chaine(rep / FICHIER) == 1 + len(lignes)
    relues = [json.loads(x) for x in _lignes(rep)][1:]
    assert {x["evenement"] for x in relues} == {"debut_memoire"}
    assert all(x["v"] == 3 for x in relues)
    assert {x["motif"] for x in relues} == {
        ABSENT,
        "entree_invalide",
        "appelant_inconnu",
        "erreur_interne",
        "trop_entrees",
        "memoire_absente",
        "memoire_refusee",
        "memoire_panne",
        "memoire_retiree",
    }
    assert relues[0]["empreinte_entree"] == empreinte(TEXTE_MEMOIRE)


def test_v0_3e1_la_relecture_par_repere_rend_les_lignes_debut_memoire(rep):
    ecrire(rep, _entree())
    repere = reperer(rep, lire_attributs=avec_append)
    lignes = _debuts_memoire_coherents()
    for entree in lignes:
        ecrire(rep, entree)
    relues = relire_depuis(rep, repere, maximum=2**20, lire_attributs=avec_append)
    assert relues == tuple(lignes)


@pytest.mark.parametrize(
    "champs",
    [
        {"empreinte_entree": ABSENT},  # injecte sans empreinte
        {"motif": MotifInterne.MEMOIRE_ABSENTE},  # echec avec empreinte
        {"motif": MotifInterne.SORTIES_REFUSEES, "empreinte_entree": ABSENT},
        {"motif": Motif.JOURNAL_INDISPONIBLE, "empreinte_entree": ABSENT},
        {"motif": MotifInterne.REGLE_FIXE, "empreinte_entree": ABSENT},
        {"verdict": Verdict.PERMIS},
        {"classe": ClasseAction.LECTURE},
        {"outil": "Read"},
        {"tool_use_id": "toolu_01"},
        {"principal": "lecteur"},
        {"principal": "lecteur", "motif": MotifInterne.MEMOIRE_PANNE,
         "empreinte_entree": ABSENT},
        {"motif": MotifInterne.ERREUR_INTERNE, "empreinte_entree": ABSENT},  # bornes
    ],
    ids=lambda c: "-".join(f"{k}={getattr(v, 'value', v)}" for k, v in c.items())[:60],
)  # fmt: skip
def test_v0_3e1_une_ligne_debut_memoire_incoherente_est_refusee(champs):
    with pytest.raises(ValueError):
        _debut_memoire(**champs)


MOTIFS_MEMOIRE_TRIES = sorted(MOTIFS_PROPRES_MEMOIRE, key=lambda m: m.value)


@pytest.mark.parametrize("motif", MOTIFS_MEMOIRE_TRIES, ids=str)
def test_v0_3e1_un_motif_memoire_est_refuse_sur_debut_session(motif):
    # Sous la forme exacte d'un echec de debut de session : seul l'evenement differe.
    _debut_memoire(motif=motif, empreinte_entree=ABSENT)  # temoin
    with pytest.raises(ValueError):
        _debut_memoire(
            evenement=Evenement.DEBUT_SESSION, motif=motif, empreinte_entree=ABSENT
        )


@pytest.mark.parametrize("motif", MOTIFS_MEMOIRE_TRIES, ids=str)
@pytest.mark.parametrize(
    "evenement",
    [e for e in Evenement if e is not Evenement.DEBUT_MEMOIRE],
    ids=str,
)
def test_v0_3e1_les_motifs_memoire_sont_refuses_hors_debut_memoire(evenement, motif):
    formes = [
        {"verdict": Verdict.REFUSE, "classe": ClasseAction.INCONNUE},
        {"verdict": Verdict.REFUSE, "classe": SansObjet.SANS_OBJET},
        {"verdict": Constat.CONSTATE, "classe": SansObjet.SANS_OBJET},
        {
            "verdict": Constat.CONSTATE,
            "classe": SansObjet.SANS_OBJET,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
        },
        {"verdict": Constat.CONSTATE, "classe": SansObjet.SANS_OBJET, **BORNES_OUBLI},
    ]
    for forme in formes:
        for empreinte_entree in (empreinte("x"), ABSENT):
            champs = {"empreinte_entree": empreinte_entree, **forme}
            with pytest.raises(ValueError):
                _entree(evenement=evenement, motif=motif, **champs)


@pytest.mark.parametrize("motif", MOTIFS_MEMOIRE_TRIES, ids=str)
def test_v0_3e1_un_motif_memoire_pose_a_la_main_sur_debut_session_est_altere(
    rep, motif
):
    ecrire(rep, _debut_session(motif=Motif.APPELANT_INCONNU, empreinte_entree=ABSENT))
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, motif=motif.value)) == 1


def test_v0_3e1_sorties_refusees_pose_a_la_main_sur_debut_memoire_est_altere(rep):
    ecrire(
        rep, _debut_memoire(motif=MotifInterne.TROP_ENTREES, empreinte_entree=ABSENT)
    )
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, motif="sorties_refusees")) == 1


def test_v0_3e1_une_ligne_debut_memoire_v1_ou_v2_est_une_alteration(rep):
    ecrire(rep, _debut_session())
    ecrire(rep, _debut_memoire())
    temoin, memoire = _lignes(rep)
    # Temoin : la meme conversion rend une ligne debut_session v2 relisible.
    assert verifier_chaine(_poser(rep, _vers_v2(temoin))) == 1
    assert _altere(rep, _vers_v2(memoire)) == 1
    assert _altere(rep, _vers_v1(memoire)) == 1
    # Ni sans la cle `comptes`, qu'aucune grammaire d'avant ne porte.
    assert _altere(rep, _vers_v2(_sans_cle(memoire, "comptes"))) == 1
    assert _altere(rep, _vers_v1(_sans_cle(memoire, "comptes"))) == 1


# --- Correctifs de relecture V0-3e1 (N2/K1) : les comptes de `debut_memoire` ---------
#
# Contrat (registre sophia-v0-3, « Correctifs relecture V0-3e1 ») : la ligne v3
# `debut_memoire` porte `comptes` entre `tool_use_id` et `prec`. Succes : objet
# {"injectes","doublons","ecartes","omis"} dans cet ordre, entiers (bool refuse) de 0
# a 10 000 ; echec : « - ». Aucun autre evenement ne porte la cle. Recopie, pas importe.

CLES_MEMOIRE_CONTRAT = (
    "v", "t", "evenement", "session", "principal", "appelant", "outil", "classe",
    "verdict", "motif", "erreur", "mode", "empreinte_entree", "tool_use_id",
    "comptes", "prec",
)  # fmt: skip
CLES_COMPTES_CONTRAT = ("injectes", "doublons", "ecartes", "omis")
COMPTE_MAX_CONTRAT = 10_000
ECHEC_MEMOIRE = {"motif": MotifInterne.MEMOIRE_ABSENTE, "empreinte_entree": ABSENT}


def _cles_ordonnees(ligne):
    return json.loads(ligne, object_pairs_hook=lambda paires: paires)


def _avant_prec(ligne, cle, valeur):
    """La ligne avec `cle` posee juste avant `prec` (sa place sur debut_memoire)."""
    donnees = json.loads(ligne)
    prec = donnees.pop("prec")
    donnees[cle] = valeur
    donnees["prec"] = prec
    return json.dumps(donnees, separators=(",", ":")).encode() + b"\n"


def test_v0_3e1c_la_borne_des_comptes_est_celle_du_contrat():
    from sophia import journal as mod_journal

    assert mod_journal.COMPTE_MAX == COMPTE_MAX_CONTRAT
    assert Comptes._fields == CLES_COMPTES_CONTRAT


def test_v0_3e1c_succes_forme_exacte_de_la_cle_comptes(rep):
    ecrire(rep, _debut_memoire(comptes=Comptes(5, 2, 4, 3)))
    (ligne,) = _lignes(rep)
    paires = _cles_ordonnees(ligne)
    assert tuple(k for k, _ in paires) == CLES_MEMOIRE_CONTRAT
    assert dict(paires)["comptes"] == [
        ("injectes", 5),
        ("doublons", 2),
        ("ecartes", 4),
        ("omis", 3),
    ]
    attendu = (
        b'"tool_use_id":"-","comptes":{"injectes":5,"doublons":2,"ecartes":4,'
        b'"omis":3},"prec":"'
    )
    assert attendu in ligne
    assert verifier_chaine(rep / FICHIER) == 1


@pytest.mark.parametrize(
    "motif",
    sorted(MOTIFS_MEMOIRE - {None}, key=lambda m: m.value),
    ids=lambda m: m.value,
)
def test_v0_3e1c_echec_la_cle_comptes_vaut_tiret(rep, motif):
    champs = {"motif": motif, "empreinte_entree": ABSENT}
    if motif is MotifInterne.ERREUR_INTERNE:
        champs.update(BORNES_ABSENTES)
    ecrire(rep, _debut_memoire(**champs))
    (ligne,) = _lignes(rep)
    paires = _cles_ordonnees(ligne)
    assert tuple(k for k, _ in paires) == CLES_MEMOIRE_CONTRAT
    assert b'"comptes":"-","prec":"' in ligne


def test_v0_3e1c_debut_session_n_a_pas_de_cle_comptes(rep):
    ecrire(rep, _debut_session())
    ecrire(rep, _debut_session(motif=Motif.APPELANT_INCONNU, empreinte_entree=ABSENT))
    for ligne in _lignes(rep):
        assert tuple(k for k, _ in _cles_ordonnees(ligne)) == CLES
        assert b"comptes" not in ligne


@pytest.mark.parametrize(
    "comptes",
    [
        Comptes(0, 0, 0, 0),
        Comptes(COMPTE_MAX_CONTRAT, COMPTE_MAX_CONTRAT, COMPTE_MAX_CONTRAT,
                COMPTE_MAX_CONTRAT),
        Comptes(0, COMPTE_MAX_CONTRAT, 0, 7),
    ],
    ids=["zeros", "max", "mixte"],
)  # fmt: skip
def test_v0_3e1c_comptes_aux_bornes_s_ecrivent_et_se_relisent(rep, comptes):
    ecrire(rep, _entree())
    repere = reperer(rep, lire_attributs=avec_append)
    entree = _debut_memoire(comptes=comptes)
    ecrire(rep, entree)
    assert relire_depuis(rep, repere, maximum=2**20, lire_attributs=avec_append) == (
        entree,
    )
    assert verifier_chaine(rep / FICHIER) == 2


def test_v0_3e1c_le_cas_k1_zero_injecte_des_omis_est_un_succes(rep):
    # K1 : le plus recent trop grand -> zero injecte, omis > 0, ligne de succes.
    ecrire(rep, _debut_memoire(comptes=Comptes(0, 0, 0, 2)))
    (ligne,) = _lignes(rep)
    donnees = json.loads(ligne)
    assert donnees["motif"] == ABSENT
    assert donnees["comptes"] == {"injectes": 0, "doublons": 0, "ecartes": 0, "omis": 2}


def test_v0_3e1c_un_succes_sans_comptes_est_refuse():
    with pytest.raises(ValueError):
        _debut_memoire(comptes=None)


@pytest.mark.parametrize(
    "motif",
    sorted(MOTIFS_MEMOIRE - {None}, key=lambda m: m.value),
    ids=lambda m: m.value,
)
def test_v0_3e1c_des_comptes_sur_un_echec_sont_refuses(motif):
    champs = {"motif": motif, "empreinte_entree": ABSENT}
    if motif is MotifInterne.ERREUR_INTERNE:
        champs.update(BORNES_ABSENTES)
    _debut_memoire(**champs)  # temoin
    with pytest.raises(ValueError):
        _debut_memoire(**champs, comptes=Comptes(0, 0, 0, 0))


def test_v0_3e1c_des_comptes_sur_tout_autre_evenement_sont_refuses():
    # Sous la forme coherente de chaque evenement (celle de `_champs`), seuls les
    # comptes s'ajoutent.
    formes = {
        Evenement.AVANT_OUTIL: {},
        Evenement.DEMANDE_PERMISSION: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Verdict.REFUSE,
            "motif": MotifInterne.REGLE_FIXE,
        },
        Evenement.CHANGEMENT_CONFIG: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Verdict.REFUSE,
            "motif": MotifInterne.REGLE_FIXE,
        },
        Evenement.APRES_OUTIL: {"classe": SansObjet.SANS_OBJET,
                                "verdict": Constat.CONSTATE},
        Evenement.ECHEC_OUTIL: {"classe": SansObjet.SANS_OBJET,
                                "verdict": Constat.CONSTATE},
        Evenement.DEBUT_SESSION: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
        },
        Evenement.ARRET_EN_ERREUR: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            "outil": ABSENT,
            "tool_use_id": ABSENT,
            "empreinte_entree": ABSENT,
            "erreur": TYPE_ERREUR,
        },
        Evenement.OUBLI: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_OUBLI,
        },
        Evenement.OUVERTURE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_OUVERTURE,
        },
        Evenement.DEMANDE_MEMOIRE: {
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_DEMANDE,
        },
    }  # fmt: skip
    # Les deux debuts a comptes : leurs formes se croisent dans
    # test_ma_les_comptes_d_un_debut_ne_passent_pas_sur_l_autre.
    assert set(formes) == set(Evenement) - {
        Evenement.DEBUT_MEMOIRE,
        Evenement.DEBUT_REPRISE,
    }
    for evenement, forme in formes.items():
        _entree(evenement=evenement, **forme)  # temoin
        for comptes in (
            Comptes(0, 0, 0, 0),
            Comptes(1, 2, 3, 4),
            ComptesReprise(0, 0, 0, 0, 0),
        ):
            with pytest.raises(ValueError):
                _entree(evenement=evenement, comptes=comptes, **forme)
    # debut_session en echec non plus.
    with pytest.raises(ValueError):
        _debut_session(
            motif=Motif.APPELANT_INCONNU,
            empreinte_entree=ABSENT,
            comptes=Comptes(0, 0, 0, 0),
        )


@pytest.mark.parametrize(
    "comptes",
    [
        Comptes(-1, 0, 0, 0),
        Comptes(0, -1, 0, 0),
        Comptes(0, 0, -1, 0),
        Comptes(0, 0, 0, -1),
        Comptes(COMPTE_MAX_CONTRAT + 1, 0, 0, 0),
        Comptes(0, COMPTE_MAX_CONTRAT + 1, 0, 0),
        Comptes(0, 0, COMPTE_MAX_CONTRAT + 1, 0),
        Comptes(0, 0, 0, COMPTE_MAX_CONTRAT + 1),
        Comptes(True, 0, 0, 0),
        Comptes(0, 0, 0, False),
        Comptes(1.0, 0, 0, 0),
        Comptes("1", 0, 0, 0),
        Comptes(None, 0, 0, 0),
        (1, 0, 0, 0),
        [1, 0, 0, 0],
        {"injectes": 1, "doublons": 0, "ecartes": 0, "omis": 0},
        ABSENT,
    ],
    ids=[
        "i-neg", "d-neg", "e-neg", "o-neg", "i-max+1", "d-max+1", "e-max+1",
        "o-max+1", "i-bool", "o-bool", "flottant", "chaine", "none", "tuple-nu",
        "liste", "dict", "tiret",
    ],
)  # fmt: skip
def test_v0_3e1c_des_comptes_hors_forme_sont_refuses_a_la_construction(comptes):
    with pytest.raises(ValueError):
        _debut_memoire(comptes=comptes)


def _succes_ecrit(rep):
    ecrire(rep, _debut_memoire(comptes=Comptes(1, 2, 3, 4)))
    (ligne,) = _lignes(rep)
    assert verifier_chaine(rep / FICHIER) == 1  # temoin : la ligne intacte se relit
    return ligne


@pytest.mark.parametrize(
    "valeur",
    [
        {"injectes": 1, "doublons": 2, "ecartes": 3},  # cle en moins
        {"injectes": 1, "doublons": 2, "ecartes": 3, "omis": 4, "x": 0},  # en trop
        {"doublons": 2, "injectes": 1, "ecartes": 3, "omis": 4},  # desordre
        {"injectes": 1, "doublons": 2, "omis": 4, "ecartes": 3},  # desordre
        {"injectes": 1, "doublons": 2, "ecartes": 3, "rejetes": 4},  # autre nom
        {"injectes": 1.0, "doublons": 2, "ecartes": 3, "omis": 4},
        {"injectes": "1", "doublons": 2, "ecartes": 3, "omis": 4},
        {"injectes": True, "doublons": 2, "ecartes": 3, "omis": 4},
        {"injectes": None, "doublons": 2, "ecartes": 3, "omis": 4},
        {"injectes": -1, "doublons": 2, "ecartes": 3, "omis": 4},
        {"injectes": 1, "doublons": 2, "ecartes": 3, "omis": COMPTE_MAX_CONTRAT + 1},
        [1, 2, 3, 4],
        "-",
        "",
        0,
        None,
        {},
    ],
    ids=lambda v: json.dumps(v)[:40],
)
def test_v0_3e1c_des_comptes_poses_a_la_main_sur_un_succes_sont_alteres(rep, valeur):
    ligne = _succes_ecrit(rep)
    assert _altere(rep, _modifier(ligne, comptes=valeur)) == 1


def test_v0_3e1c_la_cle_comptes_absente_ou_deplacee_est_une_alteration(rep):
    ligne = _succes_ecrit(rep)
    valeur = json.loads(ligne)["comptes"]
    assert _altere(rep, _sans_cle(ligne, "comptes")) == 1
    # Apres `prec`.
    donnees = json.loads(ligne)
    del donnees["comptes"]
    donnees["comptes"] = valeur
    apres = json.dumps(donnees, separators=(",", ":")).encode() + b"\n"
    assert _altere(rep, apres) == 1
    # Avant `tool_use_id`.
    rangees = {}
    for cle, val in json.loads(ligne).items():
        if cle == "comptes":
            continue
        if cle == "tool_use_id":
            rangees["comptes"] = valeur
        rangees[cle] = val
    avant = json.dumps(rangees, separators=(",", ":")).encode() + b"\n"
    assert _altere(rep, avant) == 1
    # Une cle de plus a cote.
    assert _altere(rep, _avant_prec(ligne, "comptes_bis", valeur)) == 1


@pytest.mark.parametrize("valeur", [None, ABSENT], ids=["sans-cle", "tiret"])
def test_v0_3e1c_un_echec_ne_porte_pas_de_comptes_objet_a_la_relecture(rep, valeur):
    ecrire(rep, _debut_memoire(**ECHEC_MEMOIRE))
    (ligne,) = _lignes(rep)
    assert verifier_chaine(rep / FICHIER) == 1  # temoin
    objet = {"injectes": 0, "doublons": 0, "ecartes": 0, "omis": 0}
    assert _altere(rep, _modifier(ligne, comptes=objet)) == 1
    if valeur is None:
        assert _altere(rep, _sans_cle(ligne, "comptes")) == 1


@pytest.mark.parametrize(
    "valeur",
    [ABSENT, {"injectes": 0, "doublons": 0, "ecartes": 0, "omis": 0}],
    ids=["tiret", "objet"],
)
def test_v0_3e1c_une_cle_comptes_posee_sur_debut_session_est_une_alteration(
    rep, valeur
):
    ecrire(rep, _debut_session())
    ecrire(rep, _debut_session(motif=Motif.APPELANT_INCONNU, empreinte_entree=ABSENT))
    for ligne in _lignes(rep):
        assert _altere(rep, _rechainer([_avant_prec(ligne, "comptes", valeur)])[0]) == 1


# --- M-a : la ligne `debut_reprise` (registre sophia-memoire-auto, contrat M-a, B5) ---
#
# Une ligne dediee, comptes seuls : ni texte, ni identifiant de la session source. Forme
# de `debut_memoire`, v3 seulement. Succes : `comptes` = {"tours","coupes","omis",
# "lacunes","passees"} dans cet ordre, entiers de 0 a 10 000 ; echec : « - ».

CLES_REPRISE_CONTRAT = ("tours", "coupes", "omis", "lacunes", "passees")
MOTIFS_REPRISE_TRIES = sorted(MOTIFS_REPRISE - {None}, key=lambda m: m.value)


def _debut_reprise(**champs):
    champs.setdefault("evenement", Evenement.DEBUT_REPRISE)
    if champs.get("motif") is None:
        champs.setdefault("comptes", COMPTES_REPRISE)
    else:
        champs.setdefault("empreinte_entree", ABSENT)
        champs.setdefault("comptes", None)
    if champs.get("motif") is MotifInterne.ERREUR_INTERNE:
        champs = {**BORNES_ABSENTES, **champs}
    return _debut_memoire(**champs)


def test_ma_chaque_ligne_debut_reprise_coherente_s_ecrit_et_se_relit(rep):
    lignes = [
        _debut_reprise(),
        *(_debut_reprise(motif=m) for m in MOTIFS_REPRISE_TRIES),
    ]
    ecrire(rep, _entree())
    repere = reperer(rep, lire_attributs=avec_append)
    for entree in lignes:
        ecrire(rep, entree)
    assert verifier_chaine(rep / FICHIER) == 1 + len(lignes)
    relues = relire_depuis(rep, repere, maximum=2**20, lire_attributs=avec_append)
    assert relues == tuple(lignes)
    ecrites = [json.loads(x) for x in _lignes(rep)][1:]
    assert {x["evenement"] for x in ecrites} == {"debut_reprise"}
    assert {x["v"] for x in ecrites} == {3}
    assert [x["comptes"] for x in ecrites[1:]] == [ABSENT] * len(MOTIFS_REPRISE_TRIES)


def test_ma_succes_forme_exacte_de_la_cle_comptes(rep):
    ecrire(rep, _debut_reprise(comptes=ComptesReprise(5, 4, 3, 2, 1)))
    (ligne,) = _lignes(rep)
    paires = _cles_ordonnees(ligne)
    assert tuple(k for k, _ in paires) == CLES_MEMOIRE_CONTRAT
    assert dict(paires)["comptes"] == list(
        zip(CLES_REPRISE_CONTRAT, (5, 4, 3, 2, 1), strict=True)
    )


@pytest.mark.parametrize(
    "champs",
    [
        {"empreinte_entree": ABSENT},
        {"motif": MotifInterne.REPRISE_PANNE, "empreinte_entree": empreinte("x")},
        {"motif": MotifInterne.MEMOIRE_PANNE},
        {"motif": MotifInterne.TROP_ENTREES},
        {"motif": MotifInterne.SORTIES_REFUSEES},
        {"motif": Motif.ECHEANCE},
        {"verdict": Verdict.PERMIS},
        {"classe": ClasseAction.LECTURE},
        {"outil": "Read"},
        {"tool_use_id": "toolu_01"},
        {"principal": "lecteur"},
        {"comptes": None},
        {"motif": MotifInterne.REPRISE_PANNE, "comptes": COMPTES_REPRISE},
    ],
    ids=lambda c: "-".join(f"{k}={getattr(v, 'value', v)}" for k, v in c.items())[:60],
)
def test_ma_une_ligne_debut_reprise_incoherente_est_refusee(champs):
    _debut_reprise()  # temoin
    with pytest.raises(ValueError):
        _debut_reprise(**champs)


def test_ma_les_comptes_d_un_debut_ne_passent_pas_sur_l_autre(rep):
    with pytest.raises(ValueError):
        _debut_reprise(comptes=Comptes(1, 0, 0, 0))
    with pytest.raises(ValueError):
        _debut_memoire(comptes=ComptesReprise(1, 0, 0, 0, 0))
    ecrire(rep, _debut_memoire())
    ecrire(rep, _debut_reprise())
    memoire, reprise = _lignes(rep)
    assert _altere(rep, _modifier(memoire, comptes=COMPTES_REPRISE_JSON)) == 1
    (seule,) = _rechainer([reprise])
    assert verifier_chaine(_poser(rep, seule)) == 1  # temoin
    assert _altere(rep, _modifier(seule, comptes=COMPTES_SUCCES_JSON)) == 1


@pytest.mark.parametrize("rang", range(5))
@pytest.mark.parametrize("valeur", [-1, COMPTE_MAX_CONTRAT + 1, True, 1.0, "1", None])
def test_ma_un_compte_hors_bornes_est_refuse_ecrit_ou_pose(rep, rang, valeur):
    bornes = [0, COMPTE_MAX_CONTRAT, 0, COMPTE_MAX_CONTRAT, 7]
    ecrire(rep, _debut_reprise(comptes=ComptesReprise(*bornes)))  # temoin
    (ligne,) = _lignes(rep)
    assert verifier_chaine(rep / FICHIER) == 1
    bornes[rang] = valeur
    with pytest.raises(ValueError):
        _debut_reprise(comptes=ComptesReprise(*bornes))
    pose = dict(zip(CLES_REPRISE_CONTRAT, bornes, strict=True))
    assert _altere(rep, _modifier(ligne, comptes=pose)) == 1


@pytest.mark.parametrize(
    "comptes",
    [
        {k: 0 for k in CLES_REPRISE_CONTRAT[:-1]},
        {**dict.fromkeys(CLES_REPRISE_CONTRAT, 0), "session": 0},
        dict.fromkeys(reversed(CLES_REPRISE_CONTRAT), 0),
        [0, 0, 0, 0, 0],
        ABSENT,
        None,
    ],
    ids=["en-moins", "en-trop", "desordre", "liste", "tiret", "nul"],
)
def test_ma_des_comptes_de_reprise_mal_formes_sont_alteres(rep, comptes):
    ecrire(rep, _debut_reprise())
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, comptes=comptes)) == 1


def test_ma_une_ligne_debut_reprise_v1_ou_v2_est_une_alteration(rep):
    ecrire(rep, _debut_reprise())
    (ligne,) = _lignes(rep)
    for ancienne in (ligne, _sans_cle(ligne, "comptes")):
        assert _altere(rep, _vers_v2(ancienne)) == 1
        assert _altere(rep, _vers_v1(ancienne)) == 1


# --- M-a : `sessions_sous_memoire` (contrat M-a, B2 et B3) -----------------------------


def _uuid(i):
    return f"{i:08x}-0000-4000-8000-{i:012x}"


def _sous_memoire(rep, **kw):
    return sessions_sous_memoire(rep, lire_attributs=avec_append, **kw)


def test_ma_seule_une_ligne_debut_memoire_rend_une_session_candidate(rep):
    ecrire(rep, _debut_session(session=_uuid(1)))
    ecrire(rep, _entree(session=_uuid(2)))
    ecrire(rep, _debut_reprise(session=_uuid(3)))
    ecrire(rep, _debut_memoire(session=_uuid(4)))
    ecrire(rep, _debut_memoire(session=_uuid(5), motif=Motif.APPELANT_INCONNU,
                               empreinte_entree=ABSENT))  # fmt: skip
    # Une relecture des souvenirs en echec reste une session sous memoire.
    ecrire(rep, _debut_memoire(session=_uuid(6), **ECHEC_MEMOIRE))
    ecrire(rep, _debut_memoire(session="h:" + "0" * 64))
    ouvertes, oubliees, repere = _sous_memoire(rep)
    assert ouvertes == (_uuid(6), _uuid(4))
    assert oubliees == frozenset()
    assert repere == reperer(rep, lire_attributs=avec_append)


def test_ma_une_session_rouverte_redevient_la_plus_recente_quel_que_soit_t(rep):
    # L'ordre est celui du journal, pas celui des horodatages.
    for i, t in ((1, "2026-12-27T10:00:00Z"), (2, "2026-12-27T09:00:00Z"),
                 (3, "2026-12-27T08:00:00Z"), (1, "2026-12-27T07:00:00Z")):  # fmt: skip
        ecrire(rep, _debut_memoire(session=_uuid(i), t=t))
    assert _sous_memoire(rep)[0] == (_uuid(1), _uuid(3), _uuid(2))


def test_ma_les_oublis_sont_rendus_avant_comme_apres_l_ouverture(rep):
    ecrire(rep, _oubli(session=_uuid(1)))
    for i in (1, 2, 3):
        ecrire(rep, _debut_memoire(session=_uuid(i)))
    ecrire(rep, _oubli(session=_uuid(3)))
    assert _sous_memoire(rep)[1] == {_uuid(1), _uuid(3)}


@pytest.mark.parametrize("rang", [0, 1, 2])
def test_ma_un_journal_altere_ou_que_ce_soit_ne_rend_aucune_liste(rep, rang):
    for i in (1, 2, 3):
        ecrire(rep, _debut_memoire(session=_uuid(i)))
    lignes = _lignes(rep)
    lignes[rang] = lignes[rang].replace(b'"principal":"sophia"', b'"principal":"-"')
    _poser(rep, b"".join(lignes))
    with pytest.raises(JournalAltere):
        _sous_memoire(rep)


def test_ma_l_attente_du_verrou_est_celle_de_l_appelant(rep):
    ecrire(rep, _debut_memoire(session=_uuid(1)))
    tenant = os.open(rep / FICHIER, os.O_RDONLY)
    try:
        fcntl.flock(tenant, fcntl.LOCK_EX)
        debut = time.monotonic()
        with pytest.raises(JournalIndisponible):
            _sous_memoire(rep, attente=0.2)
        # Bien moins que l'attente par defaut (2 s).
        assert 0.2 <= time.monotonic() - debut < 1.8
    finally:
        os.close(tenant)
    assert _sous_memoire(rep, attente=0.2)[0] == (_uuid(1),)


# --- M-a, H1 : une ouverture sans souvenirs ecarte la session ---------------------------


def _ouvertures(rep, suite, session=None):
    """Ecrit `suite`, dans l'ordre : `S` une ligne `debut_session` (hook des sorties),
    `M` une ligne `debut_memoire`. Une ouverture avec memoire ecrit les deux."""
    fabriques = {"S": _debut_session, "M": _debut_memoire}
    for lettre in suite:
        ecrire(rep, fabriques[lettre](session=session or _uuid(1)))


@pytest.mark.parametrize(
    "suite, gardee",
    [
        ("SM", True),
        ("MS", True),
        ("SMMSSMMS", True),
        # Les hooks de deux ouvertures proches s'entremelent : seul le total compte.
        ("SSMM", True),
        ("MMSS", True),
        ("SM" * 20, True),
        ("SMS", False),
        ("MSS", False),
        ("SSM", False),
        ("SMSSM", False),
        ("SM" * 20 + "S", False),
        ("S" + "MS" * 20, False),
        ("S", False),
    ],
)
def test_h1_une_ouverture_sans_memoire_ecarte_la_session(rep, suite, gardee):
    _ouvertures(rep, suite)
    assert _sous_memoire(rep)[0] == ((_uuid(1),) if gardee else ())


def test_h1_le_solde_est_celui_de_chaque_session(rep):
    # Le surplus de l'une ne paie pas l'ouverture sans memoire d'une autre.
    _ouvertures(rep, "SM", _uuid(1))
    _ouvertures(rep, "SMS", _uuid(2))
    _ouvertures(rep, "MSM", _uuid(3))
    _ouvertures(rep, "SM", _uuid(4))
    ecrire(rep, _oubli(session=_uuid(4)))
    ouvertes, oubliees, _ = _sous_memoire(rep)
    assert ouvertes == (_uuid(4), _uuid(3), _uuid(1))
    assert oubliees == {_uuid(4)}


def test_h1_les_autres_lignes_ne_changent_pas_le_solde(rep):
    _ouvertures(rep, "SM")
    for ligne in (_entree, _debut_reprise, _debut_reprise, _oubli):
        ecrire(rep, ligne(session=_uuid(1)))
    assert _sous_memoire(rep)[0] == (_uuid(1),)
    _ouvertures(rep, "S")
    for _ in range(3):
        ecrire(rep, _debut_reprise(session=_uuid(1)))
    assert _sous_memoire(rep)[0] == ()


def _echecs(lignes):
    """Les lignes d'echec qui portent une session : S4, `erreur_interne` en est."""
    return [x for x in lignes if x.motif not in (None, Motif.APPELANT_INCONNU)]


def test_h1_une_ligne_de_sorties_en_echec_compte(rep):
    # Le hook des sorties a echoue, mais l'ouverture sans memoire a eu lieu.
    echecs = _echecs(_debuts_coherents())
    assert len(echecs) >= 3
    for i, echec in enumerate(echecs):
        _ouvertures(rep, "SM", _uuid(i))
        assert _uuid(i) in _sous_memoire(rep)[0]  # temoin
        ecrire(rep, dataclasses.replace(echec, session=_uuid(i)))
        assert _uuid(i) not in _sous_memoire(rep)[0], echec.motif


def test_h1_une_ligne_de_souvenirs_en_echec_compte(rep):
    # La relecture des souvenirs a echoue : l'ouverture etait bien avec memoire.
    echecs = _echecs(_debuts_memoire_coherents())
    assert len(echecs) >= 3
    for i, echec in enumerate(echecs):
        _ouvertures(rep, "SMS", _uuid(i))
        assert _uuid(i) not in _sous_memoire(rep)[0]  # temoin
        ecrire(rep, dataclasses.replace(echec, session=_uuid(i)))
        assert _uuid(i) in _sous_memoire(rep)[0], echec.motif


# --- M-b1 : lignes `ouverture` et `demande_memoire` (contrat M-b, §1, J1-J3) -----------
#
# Les listes viennent de la table du contrat, pas des constantes du code.

MODES_OUVERTURE_CONTRAT = ("avec_memoire", "sans_memoire")
MODES_DEMANDE_CONTRAT = (
    "confidentiel",
    "confidentiel_annule",
    "oubli",
    "oubli_annule",
)
# Un journal d'avant M-b1, 55 lignes, ecrit une fois par `journal.py` de main@313a342
# (v1 et v2 figees plus haut, rechainees, puis v3 : sessions avec et sans memoire,
# `debut_reprise` a comptes et en echec, refus, arret en erreur, oubli). Fige : J1 se
# juge sur ce que l'ancien code a vraiment ecrit.
JOURNAL_AVANT_MB = (
    (Path(__file__).parent / "donnees" / "journal_avant_mb.jsonl")
    .read_bytes()
    .splitlines(keepends=True)
)


def _ouverture(mode="avec_memoire", **champs):
    return _entree(
        **{
            "evenement": Evenement.OUVERTURE,
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_OUVERTURE,
            "mode": mode,
            **champs,
        }
    )


def _demande(mode="confidentiel", **champs):
    return _entree(
        **{
            "evenement": Evenement.DEMANDE_MEMOIRE,
            "classe": SansObjet.SANS_OBJET,
            "verdict": Constat.CONSTATE,
            **BORNES_DEMANDE,
            "mode": mode,
            **champs,
        }
    )


def _nouvelles():
    return [
        *(_ouverture(m) for m in MODES_OUVERTURE_CONTRAT),
        *(_demande(m) for m in MODES_DEMANDE_CONTRAT),
    ]


def test_mb_j2_chaque_ligne_nouvelle_s_ecrit_dans_la_forme_du_contrat(rep):
    for entree in _nouvelles():
        ecrire(rep, entree)
    lignes = [json.loads(x) for x in _lignes(rep)]
    modes = [*MODES_OUVERTURE_CONTRAT, *MODES_DEMANDE_CONTRAT]
    for donnees, mode in zip(lignes, modes, strict=True):
        assert tuple(donnees) == CLES_V3
        ouverture = mode in MODES_OUVERTURE_CONTRAT
        attendu = {
            "v": 3,
            "evenement": "ouverture" if ouverture else "demande_memoire",
            "session": "-" if ouverture else SESSION_ENTIERE,
            "principal": "sophia",
            "appelant": "-" if ouverture else "principal",
            "outil": "-",
            "classe": "sans_objet",
            "verdict": "constate",
            "motif": "-",
            "erreur": "-",
            "mode": mode,
            "empreinte_entree": "-",
            "tool_use_id": "-",
        }
        assert {k: v for k, v in donnees.items() if k not in ("t", "prec")} == attendu
    assert verifier_chaine(rep / FICHIER) == 6


def test_mb_j1_le_journal_d_avant_se_relit_octet_pour_octet_puis_recoit_les_nouvelles(
    rep,
):
    # Le banc couvre bien ce que J1 nomme.
    versions = [json.loads(x)["v"] for x in JOURNAL_AVANT_MB]
    assert len(JOURNAL_AVANT_MB) >= 49 and set(versions) == {1, 2, 3}
    assert sum(b'"debut_reprise"' in x for x in JOURNAL_AVANT_MB) >= 3

    f = _poser(rep, b"".join(JOURNAL_AVANT_MB))
    assert verifier_chaine(f) == len(JOURNAL_AVANT_MB)
    for entree in _nouvelles():
        ecrire(rep, entree)
    ecrire(rep, _debut_reprise())
    lignes = _lignes(rep)
    assert lignes[: len(JOURNAL_AVANT_MB)] == JOURNAL_AVANT_MB
    assert verifier_chaine(f) == len(JOURNAL_AVANT_MB) + 7

    # Chaque champ relu est celui de la ligne. La fenetre part apres les v1, que
    # `relire_depuis` refuse par contrat ; `verifier_chaine` les a relues plus haut.
    st = f.stat()
    v2 = versions.index(2)
    debut = len(b"".join(lignes[:v2]))
    relues = relire_depuis(
        rep,
        Repere(st.st_dev, st.st_ino, debut),
        maximum=2**20,
        lire_attributs=avec_append,
    )
    for ligne, entree in zip(lignes[v2:], relues, strict=True):
        donnees = json.loads(ligne)
        for cle in set(donnees) - {"v", "prec", "motif", "comptes"}:
            valeur = getattr(entree, cle)
            assert getattr(valeur, "value", valeur) == donnees[cle], (cle, ligne)
        assert (entree.motif.value if entree.motif else ABSENT) == donnees["motif"]

    # Reecrites telles que relues, les lignes v3 redonnent les memes octets.
    v3 = versions.index(3)
    f.write_bytes(b"".join(lignes[:v3]))
    for entree in relues[v3 - v2 :]:
        ecrire(rep, entree)
    assert _lignes(rep) == lignes


def test_mb_j1_le_resultat_d_un_journal_d_avant_ne_change_pas(rep):
    # Valeurs rendues par le `sessions_sous_memoire` de main@313a342 sur ce fichier.
    f = _poser(rep, b"".join(JOURNAL_AVANT_MB))
    ouvertes, oubliees, repere = _sous_memoire(rep)
    assert ouvertes == (_uuid(3), _uuid(5), _uuid(1))
    assert oubliees == frozenset({_uuid(1)})
    assert repere == reperer(rep, lire_attributs=avec_append)
    assert repere.taille == f.stat().st_size


def test_mb_j2_une_ligne_nouvelle_en_v1_ou_v2_est_une_alteration(rep):
    for entree in _nouvelles():
        f = _poser(rep, b"")
        ecrire(rep, entree)
        (ligne,) = _lignes(rep)
        assert verifier_chaine(f) == 1  # temoin
        assert _altere(rep, _vers_v2(ligne)) == 1
        assert _altere(rep, _vers_v1(ligne)) == 1


def test_mb_toute_combinaison_hors_de_la_table_du_contrat_est_refusee(rep):
    """J2, a la construction et a la relecture : un seul jeu de champs passe par mode."""
    valeurs = {
        "session": (ABSENT, SESSION_ENTIERE, "0b5e-77", "h:" + "0" * 64),
        "principal": ("sophia", "lecteur", ABSENT, None),
        "appelant": (ABSENT, APPELANT_PRINCIPAL, "redacteur"),
        "mode": (*MODES_OUVERTURE_CONTRAT, *MODES_DEMANDE_CONTRAT, ABSENT, "dontAsk"),
        "outil": (ABSENT, "Read"),
        "erreur": (ABSENT, TYPE_ERREUR, None),
        "empreinte_entree": (ABSENT, empreinte("oublie ca")),
        "tool_use_id": (ABSENT, "toolu_01"),
    }
    fixes = {"outil": ABSENT, "erreur": ABSENT, "empreinte_entree": ABSENT,
             "tool_use_id": ABSENT, "principal": "sophia"}  # fmt: skip
    conformes = {
        Evenement.OUVERTURE: [
            {**fixes, "session": ABSENT, "appelant": ABSENT, "mode": m}
            for m in MODES_OUVERTURE_CONTRAT
        ],
        Evenement.DEMANDE_MEMOIRE: [
            {
                **fixes,
                "session": SESSION_ENTIERE,
                "appelant": APPELANT_PRINCIPAL,
                "mode": m,
            }
            for m in MODES_DEMANDE_CONTRAT
        ],
    }
    ecrire(rep, _ouverture())
    (modele,) = _lignes(rep)
    ecarts, acceptees = [], 0
    for evenement in (Evenement.OUVERTURE, Evenement.DEMANDE_MEMOIRE):
        for jeu in itertools.product(*valeurs.values()):
            champs = dict(zip(valeurs, jeu, strict=True))
            attendue = champs in conformes[evenement]
            try:
                _entree(
                    evenement=evenement,
                    classe=SansObjet.SANS_OBJET,
                    verdict=Constat.CONSTATE,
                    **champs,
                )
                construite = True
            except ValueError:
                construite = False
            f = _poser(rep, _modifier(modele, evenement=evenement.value, **champs))
            try:
                relue = verifier_chaine(f) == 1
            except JournalAltere:
                relue = False
            acceptees += relue
            if (construite, relue) != (attendue, attendue):
                ecarts.append((evenement.value, champs, construite, relue))
    assert ecarts == []
    assert acceptees == 6


@pytest.mark.parametrize(
    "session",
    [
        SESSION_ENTIERE.upper(),
        SESSION_ENTIERE[:-1],
        SESSION_ENTIERE + "0",
        SESSION_ENTIERE.replace("-", ""),
        SESSION_ENTIERE + "\n",
        "",
        None,
    ],
    ids=["majuscules", "court", "long", "sans-tiret", "saut", "vide", "nul"],
)
def test_mb_une_demande_exige_l_identifiant_complet(rep, session):
    with pytest.raises(ValueError):
        _demande(session=session)
    ecrire(rep, _demande())
    (ligne,) = _lignes(rep)
    assert _altere(rep, _modifier(ligne, session=session)) == 1


@pytest.mark.parametrize("comptes", [COMPTES_SUCCES_JSON, COMPTES_REPRISE_JSON, ABSENT])
def test_mb_une_ligne_nouvelle_ne_porte_aucune_cle_comptes(rep, comptes):
    for entree in _nouvelles():
        _poser(rep, b"")
        ecrire(rep, entree)
        (ligne,) = _lignes(rep)
        assert _altere(rep, _avant_prec(ligne, "comptes", comptes)) == 1


def test_mb_j3_les_cles_de_comptes_sont_inchangees(rep):
    assert Comptes._fields == ("injectes", "doublons", "ecartes", "omis")
    assert ComptesReprise._fields == ("tours", "coupes", "omis", "lacunes", "passees")
    ecrire(rep, _debut_memoire())
    ecrire(rep, _debut_reprise())
    memoire, reprise = (json.loads(x)["comptes"] for x in _lignes(rep))
    assert tuple(memoire) == CLES_COMPTES_CONTRAT
    assert tuple(reprise) == CLES_REPRISE_CONTRAT


# --- M-b1 : `ecrire(attente=...)` -------------------------------------------------------


@pytest.fixture
def garde_fou():
    """Une attente sans borne echoue ici au lieu de bloquer la suite."""

    def sonner(*_):
        raise AssertionError("attente sans borne")

    ancien = signal.signal(signal.SIGALRM, sonner)
    signal.alarm(20)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, ancien)


def test_mb_ecrire_sous_verrou_tenu_echoue_a_l_echeance_sans_rien_ecrire(
    rep, garde_fou
):
    ecrire(rep, _entree())
    avant = (rep / FICHIER).read_bytes()
    tenant = os.open(rep / FICHIER, os.O_RDONLY)
    try:
        # Un lecteur (verrou partage) barre aussi un ecrivain.
        for genre in (fcntl.LOCK_EX, fcntl.LOCK_SH):
            fcntl.flock(tenant, genre)
            debut = time.monotonic()
            with pytest.raises(JournalIndisponible):
                ecrire_reel(rep, _ouverture(), lire_attributs=avec_append, attente=0.2)
            assert 0.2 <= time.monotonic() - debut < 5
            assert (rep / FICHIER).read_bytes() == avant
    finally:
        os.close(tenant)
    ecrire_reel(rep, _ouverture(), lire_attributs=avec_append, attente=0.2)
    assert verifier_chaine(rep / FICHIER) == 2


def test_mb_ecrire_bornee_passe_des_que_le_verrou_se_libere(rep, monkeypatch):
    # Le verrou est rendu pendant l'attente, au premier essai manque : aucun delai.
    tenant = os.open(rep / FICHIER, os.O_RDONLY)
    fcntl.flock(tenant, fcntl.LOCK_EX)
    pauses = []

    def dormir(duree):
        if not pauses:
            fcntl.flock(tenant, fcntl.LOCK_UN)
        pauses.append(duree)

    monkeypatch.setattr(time, "sleep", dormir)
    try:
        ecrire_reel(rep, _ouverture(), lire_attributs=avec_append, attente=60)
    finally:
        os.close(tenant)
    assert len(pauses) == 1
    assert verifier_chaine(rep / FICHIER) == 1


# --- M-b1 : les epoques de `sessions_sous_memoire` (contrat M-b, §2.1) ------------------
#
# Notation des suites : `+` ouverture avec memoire, `!` ouverture sans memoire ; pour la
# session : `S` debut_session, `M` debut_memoire, `R` debut_reprise, `o` une autre de ses
# lignes (un appel d'outil).


def _suite(rep, suite, session=None):
    session = session or _uuid(1)
    fabriques = {
        "+": lambda: _ouverture("avec_memoire"),
        "!": lambda: _ouverture("sans_memoire"),
        "S": lambda: _debut_session(session=session),
        "M": lambda: _debut_memoire(session=session),
        "R": lambda: _debut_reprise(session=session),
        "o": lambda: _entree(session=session),
    }
    for lettre in suite:
        ecrire(rep, fabriques[lettre]())


def _lignes_de_session(session):
    """Une ligne de chaque evenement que Sophia peut porter dans sa session."""
    refus = {
        "classe": SansObjet.SANS_OBJET,
        "verdict": Verdict.REFUSE,
        "motif": MotifInterne.REGLE_FIXE,
    }
    constat = {"classe": SansObjet.SANS_OBJET, "verdict": Constat.CONSTATE}
    lignes = {
        Evenement.AVANT_OUTIL: _entree(session=session),
        Evenement.APRES_OUTIL: _entree(
            evenement=Evenement.APRES_OUTIL, session=session, **constat
        ),
        Evenement.ECHEC_OUTIL: _entree(
            evenement=Evenement.ECHEC_OUTIL, session=session, **constat
        ),
        Evenement.DEMANDE_PERMISSION: _entree(
            evenement=Evenement.DEMANDE_PERMISSION, session=session, **refus
        ),
        Evenement.CHANGEMENT_CONFIG: _entree(
            evenement=Evenement.CHANGEMENT_CONFIG, session=session, **refus
        ),
        Evenement.DEBUT_SESSION: _debut_session(session=session),
        Evenement.DEBUT_MEMOIRE: _debut_memoire(session=session),
        Evenement.DEBUT_REPRISE: _debut_reprise(session=session),
        Evenement.ARRET_EN_ERREUR: _arret(session=session),
        Evenement.DEMANDE_MEMOIRE: _demande(session=session),
    }
    # Un evenement ajoute doit entrer ici, ou etre exclu en le disant.
    assert set(lignes) == set(Evenement) - {Evenement.OUBLI, Evenement.OUVERTURE}
    return lignes


@pytest.mark.parametrize(
    "evenement",
    [e for e in Evenement if e not in (Evenement.OUBLI, Evenement.OUVERTURE)],
    ids=str,
)
def test_mb_r1_une_seule_ligne_dans_une_epoque_sans_memoire_ecarte(rep, evenement):
    _suite(rep, "+SMR")
    _suite(rep, "+SMR", _uuid(2))
    assert _sous_memoire(rep)[0] == (_uuid(2), _uuid(1))  # temoin
    ecrire(rep, _ouverture("sans_memoire"))
    ecrire(rep, _lignes_de_session(_uuid(1))[evenement])
    assert _sous_memoire(rep)[0] == (_uuid(2),)
    # Et pour de bon : une ouverture complete, avec memoire, ne la rachete pas.
    _suite(rep, "+SMR")
    assert _sous_memoire(rep)[0] == (_uuid(2),)


def test_mb_r1_une_epoque_sans_memoire_n_ecarte_que_les_sessions_qui_y_ecrivent(rep):
    _suite(rep, "+SM", _uuid(1))
    _suite(rep, "!So", _uuid(2))
    _suite(rep, "+SM", _uuid(3))
    assert _sous_memoire(rep)[0] == (_uuid(3), _uuid(1))


def test_mb_r1_seul_le_principal_de_sophia_ecarte(rep):
    _suite(rep, "+SM!")
    ecrire(rep, _entree(session=_uuid(1), principal="lecteur"))
    # `oubli` n'a pas de principal : il designe la session, il ne l'ecarte pas ici.
    ecrire(rep, _oubli(session=_uuid(1)))
    ouvertes, oubliees, _ = _sous_memoire(rep)
    assert ouvertes == (_uuid(1),)
    assert oubliees == {_uuid(1)}


@pytest.mark.parametrize("epoque", ["", "+", "!"], ids=["avant", "avec", "sans"])
def test_mb_un_oubli_est_rendu_dans_toute_epoque(rep, epoque):
    _suite(rep, "+SM")
    _suite(rep, epoque)
    ecrire(rep, _oubli(session=_uuid(1)))
    assert _sous_memoire(rep)[1] == {_uuid(1)}


@pytest.mark.parametrize("lettre", ["S", "M", "R"])
def test_mb_r2_une_seule_ligne_de_debut_suffit_sous_memoire(rep, lettre):
    _suite(rep, "+" + lettre)
    assert _sous_memoire(rep)[0] == (_uuid(1),)


def test_mb_r2_une_ligne_de_debut_en_echec_suffit_aussi(rep):
    # Les motifs a session : le hook a echoue, l'ouverture est bien avec memoire.
    echecs = _echecs([*_debuts_coherents(), *_debuts_memoire_coherents()]) + [
        _debut_reprise(motif=m)
        for m in MOTIFS_REPRISE_TRIES
        if m is not Motif.APPELANT_INCONNU
    ]
    assert len(echecs) >= 10
    ecrire(rep, _ouverture())
    for i, echec in enumerate(echecs):
        ecrire(rep, dataclasses.replace(echec, session=_uuid(i)))
        assert _sous_memoire(rep)[0][0] == _uuid(i), (echec.evenement, echec.motif)


def test_mb_r2_aucune_autre_ligne_n_admet_une_session(rep):
    ecrire(rep, _ouverture())
    for i, (evenement, ligne) in enumerate(_lignes_de_session(_uuid(0)).items()):
        if evenement in (
            Evenement.DEBUT_SESSION,
            Evenement.DEBUT_MEMOIRE,
            Evenement.DEBUT_REPRISE,
        ):
            continue
        ecrire(rep, dataclasses.replace(ligne, session=_uuid(i)))
        assert _sous_memoire(rep)[0] == (), evenement


def test_mb_r2_ni_session_abregee_ni_appelant_inconnu(rep):
    ecrire(rep, _ouverture())
    for fabrique in (_debut_session, _debut_memoire, _debut_reprise):
        for session in ("0b5e-77", "h:" + "0" * 64):
            ecrire(rep, fabrique(session=session))
        ecrire(
            rep,
            fabrique(
                session=_uuid(1),
                motif=Motif.APPELANT_INCONNU,
                empreinte_entree=ABSENT,
            ),
        )
    assert _sous_memoire(rep)[0] == ()


@pytest.mark.parametrize(
    "suite, gardee",
    [
        # Avant la premiere ouverture : le solde, comme avant.
        ("SM", True),
        ("S", False),
        ("SMS", False),
        # Le solde juge ces lignes seulement : la suite ne le creuse ni ne le comble.
        ("SM+S", True),
        ("SM+SSR", True),
        ("SMS+M", False),
        ("S+M", False),
        ("SMS+SM", False),
        # `debut_reprise` et les autres lignes n'y comptent pas.
        ("R", False),
        ("oo", False),
        # Une session d'avant, touchee par une epoque sans memoire.
        ("SM!S", False),
        ("SM!o+SM", False),
        ("SM!+", True),
        # Une `debut_memoire` manquante apres la premiere ouverture n'ecarte plus.
        ("+S", True),
        ("+SM+S+S", True),
        # A cheval : une ligne de l'autre cote suffit, dans un sens comme dans l'autre.
        ("+SMo!o", False),
        ("+SM!S+SM", False),
        ("!S+SM", False),
        ("!o+SMR", False),
        ("!M", False),
        # Epoques sans lignes : un lancement qui a echoue apres sa ligne.
        ("!+SM", True),
        ("+!SM", False),
        ("+SM!!+", True),
        ("+!+SM", True),
        ("++SM", True),
    ],
)
def test_mb_epoques(rep, suite, gardee):
    _suite(rep, suite)
    assert _sous_memoire(rep)[0] == ((_uuid(1),) if gardee else ())


def _garde_selon_contrat(suite):
    """Oracle : le contrat §2.1 lu tel quel, epoque par epoque."""
    epoques = [[None, ""]]
    for lettre in suite:
        if lettre in "+!":
            epoques.append([lettre, ""])
        else:
            epoques[-1][1] += lettre
    avant = epoques[0][1]
    if any(genre == "!" and lignes for genre, lignes in epoques):  # regle 1
        return False
    if avant.count("S") > avant.count("M"):  # regle 3
        return False
    if "M" in avant:
        return True
    return any(  # regle 2
        genre == "+" and set(lignes) & set("SMR") for genre, lignes in epoques
    )


def test_mb_toute_suite_courte_suit_le_contrat(rep):
    modeles = {}
    for lettre in "+!SMRo":
        _poser(rep, b"")
        _suite(rep, lettre)
        (modeles[lettre],) = _lignes(rep)
    ecarts = []
    for longueur in range(5):
        for suite in itertools.product("+!SMRo", repeat=longueur):
            _poser(rep, b"".join(_rechainer([modeles[x] for x in suite])))
            attendu = (_uuid(1),) if _garde_selon_contrat(suite) else ()
            if _sous_memoire(rep)[0] != attendu:
                ecarts.append("".join(suite))
    assert ecarts == []


@pytest.mark.parametrize("suite, gardee", [("+SM!+SM", True), ("+SM!o+SM", False)])
@pytest.mark.parametrize("sens", ["decroissants", "egaux", "melanges"])
def test_mb_les_epoques_suivent_le_journal_jamais_les_horodatages(
    rep, suite, gardee, sens
):
    _suite(rep, suite)
    lignes = _lignes(rep)
    n = len(lignes)
    rangs = {
        "decroissants": range(n, 0, -1),
        "egaux": [1] * n,
        "melanges": [(i * 5) % 11 for i in range(1, n + 1)],
    }[sens]
    dates = [f"2026-12-27T{rang:02d}:00:00Z" for rang in rangs]
    posees = [_modifier(x, t=t) for x, t in zip(lignes, dates, strict=True)]
    _poser(rep, b"".join(_rechainer(posees)))
    assert _sous_memoire(rep)[0] == ((_uuid(1),) if gardee else ())


def test_mb_r4_une_ouverture_avec_memoire_non_ecrite_ecarte_a_tort_jamais_l_inverse(
    rep,
):
    # La ligne `+` de la seconde session manque : l'epoque sans memoire continue.
    _suite(rep, "+SM", _uuid(1))
    _suite(rep, "!S", _uuid(2))
    _suite(rep, "SM", _uuid(3))
    assert _sous_memoire(rep)[0] == (_uuid(1),)
    # L'ouverture suivante, ecrite, referme l'epoque.
    _suite(rep, "+S", _uuid(4))
    assert _sous_memoire(rep)[0] == (_uuid(4), _uuid(1))


def test_mb_r5_la_forme_rendue_et_l_ordre_ne_changent_pas(rep):
    _suite(rep, "SM", _uuid(1))
    _suite(rep, "+S", _uuid(2))
    _suite(rep, "+R", _uuid(3))
    _suite(rep, "+S", _uuid(1))  # rouverte : redevient la plus recente
    _suite(rep, "o", _uuid(2))  # une ligne ordinaire ne rouvre rien
    ouvertes, oubliees, repere = _sous_memoire(rep)
    assert ouvertes == (_uuid(1), _uuid(3), _uuid(2))
    assert type(ouvertes) is tuple and type(oubliees) is frozenset
    assert repere == reperer(rep, lire_attributs=avec_append)


# --- M-b1, S4 : `erreur_interne` porte la session, sur une ligne de debut seule -----------

DEBUTS_S4 = (
    Evenement.DEBUT_SESSION,
    Evenement.DEBUT_MEMOIRE,
    Evenement.DEBUT_REPRISE,
)


def _erreurs_internes():
    """Une ligne `erreur_interne` coherente, tous champs bornes a « - », par evenement
    qui l'admet."""
    lignes = {}
    for evenement, classe, verdict in itertools.product(Evenement, CLASSES, VERDICTS):
        jeu = (evenement, classe, verdict, MotifInterne.ERREUR_INTERNE)
        if evenement not in lignes and _attendue(*jeu, empreinte_presente=False):
            lignes[evenement] = _champs(*jeu, empreinte_presente=False)
    return lignes


def test_s4_erreur_interne_n_admet_que_la_session_et_sur_un_debut_seul(rep):
    valeurs = [
        ("session", _uuid(1)),
        ("session", "0b5e-77"),
        ("session", "h:" + "0" * 64),
        ("appelant", APPELANT_PRINCIPAL),
        ("outil", "Read"),
        ("mode", "default"),
        ("empreinte_entree", empreinte("x")),
        ("tool_use_id", "toolu_01"),
    ]
    assert {c for c, _ in valeurs} == set(BORNES_ABSENTES)
    lignes = _erreurs_internes()
    assert set(DEBUTS_S4) < set(lignes) and len(lignes) >= 8
    ecarts = []
    for evenement, champs in lignes.items():
        f = _poser(rep, b"")
        ecrire(rep, _entree(**champs))  # l'ancienne forme, a « - », s'ecrit toujours
        assert verifier_chaine(f) == 1, evenement
        (modele,) = _lignes(rep)
        for champ, valeur in valeurs:
            attendue = champ == "session" and evenement in DEBUTS_S4
            try:
                _entree(**{**champs, champ: valeur})
                construite = True
            except ValueError:
                construite = False
            _poser(rep, _modifier(modele, **{champ: valeur}))
            try:
                relue = verifier_chaine(f) == 1
            except JournalAltere:
                relue = False
            if (construite, relue) != (attendue, attendue):
                ecarts.append((evenement, champ, valeur, construite, relue))
    assert ecarts == []


@pytest.mark.parametrize("evenement", DEBUTS_S4, ids=str)
def test_s4_une_ancienne_ligne_sans_session_se_relit_et_ne_range_rien(rep, evenement):
    ancienne = _entree(**_erreurs_internes()[evenement])
    assert ancienne.session == ABSENT
    _suite(rep, "+SM")
    ecrire(rep, ancienne)
    _suite(rep, "!")
    ecrire(rep, ancienne)
    assert _sous_memoire(rep)[0] == (_uuid(1),)
    assert verifier_chaine(rep / FICHIER) == 6


@pytest.mark.parametrize("evenement", DEBUTS_S4, ids=str)
def test_s4_une_erreur_interne_range_sa_session_dans_son_epoque(rep, evenement):
    ligne = _entree(**{**_erreurs_internes()[evenement], "session": _uuid(1)})
    _suite(rep, "+")
    ecrire(rep, ligne)
    assert _sous_memoire(rep)[0] == (_uuid(1),)
    _suite(rep, "!")
    ecrire(rep, ligne)
    _suite(rep, "+SMR")
    assert _sous_memoire(rep)[0] == ()


# --- M-b1 : ce qu'une version de retour doit savoir relire --------------------------------
#
# Un journal ecrit une fois par M-b1 (serie 1), fige : les deux `ouverture`, les quatre
# `demande_memoire`, les trois debuts reussis puis en `erreur_interne` avec leur session.
# Toute version installee ensuite, un retour arriere compris, doit le relire entier : un
# journal en ajout seul ne se convertit pas.
JOURNAL_MB = (
    (Path(__file__).parent / "donnees" / "journal_mb.jsonl")
    .read_bytes()
    .splitlines(keepends=True)
)


def test_mb_retour_un_journal_neuf_se_relit_et_se_reecrit_octet_pour_octet(rep):
    vues = {
        (x["evenement"], x["motif"] == "erreur_interne", x["mode"])
        for x in map(json.loads, JOURNAL_MB)
    }
    assert {m for e, _, m in vues if e == "ouverture"} == set(MODES_OUVERTURE_CONTRAT)
    assert {m for e, _, m in vues if e == "demande_memoire"} == set(
        MODES_DEMANDE_CONTRAT
    )
    debuts = {"debut_session", "debut_memoire", "debut_reprise"}
    assert {(e, i) for e, i, _ in vues if e in debuts} == set(
        itertools.product(debuts, (False, True))
    )
    f = _poser(rep, b"".join(JOURNAL_MB))
    assert verifier_chaine(f) == len(JOURNAL_MB)
    st = f.stat()
    relues = relire_depuis(
        rep,
        Repere(st.st_dev, st.st_ino, 0),
        maximum=2**20,
        lire_attributs=avec_append,
    )
    f.write_bytes(b"")
    for entree in relues:
        ecrire(rep, entree)
    assert _lignes(rep) == JOURNAL_MB
