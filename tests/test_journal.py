"""Journal en ajout seul et chaine : grammaire, refus, alteration, ecrivains simultanes.

Les ecrivains simultanes sont des processus separes (le verrou est un flock) ; ils
ecrivent dans tmp_path, rien d'autre.
"""

import errno
import hashlib
import itertools
import json
import os
import stat
import subprocess
import sys
import threading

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
    Constat,
    Entree,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    MotifInterne,
    SansObjet,
    borner,
    empreinte,
    lire_attributs_fd,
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
        evenement=Evenement.AVANT_OUTIL, session="5e55-10",
        appelant="lecteur", outil="Read", classe=ClasseAction.LECTURE,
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


# --- Constat, sans objet, motif interne : la coherence des lignes -------------
#
# Le contrat (registre V0-2a, « Contrat du journal etendu »), ecrit ici comme un
# oracle independant du code :
#   - apres coup (apres_outil, echec_outil) : constate + sans_objet, motif absent,
#     entree_invalide ou erreur_interne ;
#   - ailleurs : un Verdict ; un motif ssi refuse ; regle_fixe <=> sans_objet ;
#     demande_permission et changement_config ne sont que des refus ;
#     regle_fixe seulement sur ces deux evenements ;
#   - erreur_interne : tous les champs bornes valent « - ».

APRES = {Evenement.APRES_OUTIL, Evenement.ECHEC_OUTIL}
FIXES = {Evenement.DEMANDE_PERMISSION, Evenement.CHANGEMENT_CONFIG}
CLASSES = [*ClasseAction, SansObjet.SANS_OBJET]
VERDICTS = [*Verdict, Constat.CONSTATE]
MOTIFS = [None, *Motif, *MotifInterne]
BORNES_ABSENTES = {
    "session": ABSENT,
    "appelant": ABSENT,
    "outil": ABSENT,
    "mode": ABSENT,
    "empreinte_entree": ABSENT,
    "tool_use_id": ABSENT,
}


def _attendue(evenement, classe, verdict, motif):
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


def _combinaisons():
    return list(itertools.product(Evenement, CLASSES, VERDICTS, MOTIFS))


def _champs(evenement, classe, verdict, motif):
    champs = {
        "evenement": evenement,
        "classe": classe,
        "verdict": verdict,
        "motif": motif,
    }
    if motif is MotifInterne.ERREUR_INTERNE:
        champs.update(BORNES_ABSENTES)
    return champs


def test_les_enumerations_du_journal_ne_recoupent_aucune_valeur_de_la_politique():
    politique = {m.value for e in (ClasseAction, Verdict, Motif) for m in e}
    propres = {m.value for e in (Constat, SansObjet, MotifInterne) for m in e}
    assert not politique & propres
    assert {m.value for m in Constat} == {"constate"}
    assert {m.value for m in SansObjet} == {"sans_objet"}
    assert {m.value for m in MotifInterne} == {"regle_fixe", "erreur_interne"}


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


def _forger(rep, **champs):
    """Ecrit une ligne valide puis en change les champs, prec inchange : la chaine
    ne tient que si la ligne forgee reste conforme."""
    ecrire(rep, _entree())
    donnees = json.loads(_lignes(rep)[0])
    donnees.update(champs)
    (rep / FICHIER).write_bytes(
        json.dumps(donnees, separators=(",", ":")).encode() + b"\n"
    )
    return rep / FICHIER


def test_toute_combinaison_incoherente_posee_a_la_main_est_alteree_a_la_relecture(
    rep, journal_prive
):
    ecarts = []
    for evenement, classe, verdict, motif in _combinaisons():
        champs = {
            "evenement": evenement.value,
            "classe": classe.value,
            "verdict": verdict.value,
            "motif": ABSENT if motif is None else motif.value,
        }
        if motif is MotifInterne.ERREUR_INTERNE:
            champs.update(BORNES_ABSENTES)
        fichier = _forger(rep, **champs)
        try:
            verifier_chaine(fichier)
            acceptee = True
        except JournalAltere as erreur:
            assert erreur.ligne == 1
            acceptee = False
        if acceptee != _attendue(evenement, classe, verdict, motif):
            ecarts.append(((evenement, classe, verdict, motif), acceptee))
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
