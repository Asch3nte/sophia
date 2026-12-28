"""V0-3d2a : la liste d'oubli, `journal.sessions_oubliees`.

Contrat : registre sophia-v0-3, « Cadrage expert V0-3d2 » §2 (liste d'oubli, bancs
(a) et (b)), et « Implementation V0-3d2a / Contrat observable ». Les attendus partent
de ces textes, pas du code :

- le journal EST la liste d'oubli : les sessions de chaque ligne `oubli`, rien d'autre ;
- `Repere` = (dev, ino, taille relevee sous verrou) ; une ligne ajoutee apres n'est
  pas lue, `relire_depuis(repere)` la rendra ;
- toute la chaine est verifiee depuis le debut : une ligne alteree n'importe ou est
  `JournalAltere`, jamais une liste partielle ; raccourci pendant la lecture :
  `JournalAltere(0)` ;
- ouverture, controles, verrou, lecture : `JournalIndisponible`, jamais une liste
  vide faute d'avoir pu lire ;
- aucune borne d'octets.

Vrais fichiers sous `tmp_path`, ecrits par le vrai `journal.ecrire` ; seul
l'attribut append-only (root seul le pose) est injecte, comme dans
`test_journal_relecture.py`, dont les aides sont reprises. La ligne `oubli` est
celle que produit `sophia-oublier` (`oubli._entree`). Les courses (ecriture,
troncature pendant la lecture) sont posees de facon deterministe dans un espion de
`os.pread`, jamais par une attente.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import fcntl
import gc
import json
import os
import time
from dataclasses import replace

import pytest
from test_journal import JOURNAL_V1
from test_journal_relecture import (
    JOURNAL_V2,
    Horloge,
    Tenant,
    _ajouter,
    _entree,
    _lignes,
    _rechainer,
    _reecrire,
    avec_append,
    descripteurs,
    ecrire,
    lire,
    rep_,
)

from sophia import journal
from sophia.journal import (
    ATTENTE_VERROU_S,
    LIGNE_MAX,
    PREC_INITIAL,
    Evenement,
    JournalAltere,
    JournalIndisponible,
    Repere,
    sessions_oubliees,
    sessions_sous_memoire,
    verifier_chaine,
)
from sophia.oubli import _entree as ligne_oubli

A = "5e55a0a0-0000-4000-8000-00000000000a"
B = "5e55b0b0-0000-4000-8000-00000000000b"
C = "5e55c0c0-0000-4000-8000-00000000000c"
COURTE = "5e55a0-1c"  # grammaire du journal, pas un UUID : une ancienne session


@pytest.fixture
def rep(tmp_path, journal_prive):
    r = tmp_path / "journal"
    r.mkdir(mode=0o700)
    journal_prive(r)
    return r


def oublier(rep, session):
    ecrire(rep, ligne_oubli(session))


def liste(rep, **kw):
    kw.setdefault("lire_attributs", avec_append)
    return sessions_oubliees(rep, **kw)


def repere_attendu(rep):
    etat = os.stat(rep_(rep))
    return Repere(etat.st_dev, etat.st_ino, etat.st_size)


def altere(rep, ligne=None, **kw):
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(JournalAltere) as erreur:
        liste(rep, **kw)
    assert descripteurs() == avant
    if ligne is not None:
        assert erreur.value.ligne == ligne
    return erreur.value


def indisponible(rep, **kw):
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(JournalIndisponible):
        liste(rep, **kw)
    assert descripteurs() == avant


# --- Forme ---------------------------------------------------------------------------


def test_sessions_oubliees_valeurs_par_defaut():
    import inspect

    parametres = inspect.signature(sessions_oubliees).parameters
    assert parametres["lire_attributs"].default is journal.lire_attributs_fd
    assert parametres["horloge"].default is time.monotonic
    assert parametres["lire_attributs"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parametres["horloge"].kind is inspect.Parameter.KEYWORD_ONLY


# --- (a) Ce que la liste porte -------------------------------------------------------


def test_journal_vide_liste_vide_et_repere_a_zero(rep):
    oubliees, repere = liste(rep)
    assert oubliees == frozenset()
    assert type(oubliees) is frozenset
    assert repere == repere_attendu(rep)
    assert repere.taille == 0


def test_journal_sans_oubli_liste_vide(rep):
    for i in range(3):
        ecrire(rep, _entree(i, session=A))
    oubliees, repere = liste(rep)
    assert oubliees == frozenset()
    assert repere == repere_attendu(rep)


def test_oubli_en_premiere_ligne(rep):
    oublier(rep, A)
    for i in range(3):
        ecrire(rep, _entree(i, session=B))
    assert liste(rep) == (frozenset({A}), repere_attendu(rep))


def test_oubli_en_derniere_ligne(rep):
    for i in range(3):
        ecrire(rep, _entree(i, session=B))
    oublier(rep, A)
    assert liste(rep) == (frozenset({A}), repere_attendu(rep))


def test_oubli_seul_dans_le_journal(rep):
    oublier(rep, A)
    assert liste(rep) == (frozenset({A}), repere_attendu(rep))


def test_oubli_repete_ne_compte_qu_une_fois(rep):
    oublier(rep, A)
    ecrire(rep, _entree(0, session=B))
    oublier(rep, A)
    oublier(rep, A)
    oubliees, _ = liste(rep)
    assert oubliees == frozenset({A})


def test_plusieurs_oublis_meles_aux_autres_lignes(rep):
    oublier(rep, A)
    ecrire(rep, _entree(0, session=C))  # C a des lignes, pas d'oubli
    oublier(rep, COURTE)
    ecrire(rep, _entree(1, session=A))  # une ligne apres l'oubli ne l'annule pas
    oublier(rep, B)
    assert liste(rep)[0] == frozenset({A, B, COURTE})


def test_seules_les_lignes_oubli_comptent_pas_la_session_des_autres(rep):
    # Une ligne d'un autre evenement porte une session : elle n'est pas un oubli.
    for i, s in enumerate((A, B, C)):
        ecrire(rep, _entree(i, session=s))
    oublier(rep, B)
    assert liste(rep)[0] == frozenset({B})


def test_oubli_apres_des_lignes_v1_puis_v2(rep):
    rep_(rep).write_bytes(b"".join(JOURNAL_V1))
    _ajouter(rep, JOURNAL_V2)
    oublier(rep, A)
    ecrire(rep, _entree(0))
    oublier(rep, B)
    nombre = len(JOURNAL_V1) + len(JOURNAL_V2) + 3
    assert verifier_chaine(rep_(rep)) == nombre  # garde du montage
    assert liste(rep) == (frozenset({A, B}), repere_attendu(rep))


def test_journal_v1_et_v2_sans_oubli_liste_vide(rep):
    rep_(rep).write_bytes(b"".join(JOURNAL_V1))
    _ajouter(rep, JOURNAL_V2)
    assert liste(rep) == (frozenset(), repere_attendu(rep))


def test_une_ligne_v2_apres_un_oubli_v3_est_alteree(rep):
    oublier(rep, A)
    _ajouter(rep, JOURNAL_V2[:1])
    # La v2 est la derniere ligne : refusee (par la queue ou la chaine), jamais {A}.
    altere(rep)


def test_un_grand_journal_est_lu_en_entier_sans_borne(rep):
    """Plus d'un Mio (plusieurs morceaux de lecture, plus que toute fenetre) : les
    oublis du debut, de rangs quelconques (donc de frontieres de morceau
    quelconques) et de la toute fin sont tous rendus."""
    oublier(rep, A)
    ecrire(rep, _entree(0))
    modele_oubli, modele_autre = (json.loads(x) for x in _lignes(rep))
    lignes = []
    attendues = set()
    for i in range(4000):
        session = f"{i:08x}-0000-4000-8000-000000000000"
        oubli = i % 397 == 0 or i == 3999
        donnees = dict(modele_oubli if oubli else modele_autre, session=session)
        if oubli:
            attendues.add(session)
        lignes.append(json.dumps(donnees, separators=(",", ":")).encode())
    _reecrire(rep, _rechainer(lignes))
    assert os.stat(rep_(rep)).st_size > 2**20
    assert verifier_chaine(rep_(rep)) == len(lignes)  # garde du montage
    assert liste(rep) == (frozenset(attendues), repere_attendu(rep))


# --- Repere ----------------------------------------------------------------------------


def test_le_repere_est_l_identite_et_la_taille_et_relire_depuis_part_de_la(rep):
    oublier(rep, A)
    ecrire(rep, _entree(0))
    _, repere = liste(rep)
    assert repere == repere_attendu(rep)
    assert lire(rep, repere) == ()
    oublier(rep, B)
    nouvelles = lire(rep, repere)
    assert [e.session for e in nouvelles] == [B]


def _journal_libre(rep):
    """Vrai si un ecrivain obtiendrait le verrou exclusif sans attendre."""
    fd = os.open(rep_(rep), os.O_RDONLY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


class EspionPread:
    """Remplace `os` dans `sophia.journal` ; au premier `pread` fait alors que le
    journal n'est plus verrouille (la taille est relevee, le verrou rendu), execute
    `action` (une course posee de facon deterministe), puis delegue."""

    def __init__(self, rep, action):
        self.rep = rep
        self.action = action
        self.fait = False

    def __getattr__(self, attribut):
        return getattr(os, attribut)

    def pread(self, *a, **k):
        if not self.fait and _journal_libre(self.rep):
            self.fait = True
            self.action()
        return os.pread(*a, **k)


def test_une_ligne_ecrite_pendant_la_lecture_n_est_pas_lue_relire_depuis_la_rend(
    rep, monkeypatch
):
    oublier(rep, A)
    ecrire(rep, _entree(0))
    avant = repere_attendu(rep)

    # L'ecrivain passe apres le releve de la taille (verrou partage relache) : il
    # obtient son verrou exclusif sans attendre.
    espion = EspionPread(rep, lambda: oublier(rep, B))
    monkeypatch.setattr(journal, "os", espion)
    oubliees, repere = liste(rep)
    monkeypatch.undo()
    # La lecture se fait sans verrou : l'ecrivain a pu passer pendant elle.
    assert espion.fait
    assert oubliees == frozenset({A})
    assert repere == avant
    assert os.stat(rep_(rep)).st_size > repere.taille
    assert [e.session for e in lire(rep, repere)] == [B]


@pytest.mark.parametrize("reste", [0, "moitie", "une_ligne_de_moins"])
def test_un_journal_raccourci_pendant_la_lecture_est_altere_zero(
    rep, monkeypatch, reste
):
    oublier(rep, A)
    for i in range(3):
        ecrire(rep, _entree(i))
    oublier(rep, B)
    taille = os.stat(rep_(rep)).st_size
    if reste == "moitie":
        cible = taille // 2
    elif reste == "une_ligne_de_moins":
        cible = taille - len(_lignes(rep)[-1]) - 1
    else:
        cible = 0
    monkeypatch.setattr(
        journal, "os", EspionPread(rep, lambda: os.truncate(rep_(rep), cible))
    )
    altere(rep, 0)
    assert journal.os.fait


# --- (b) Une ligne alteree n'importe ou : JournalAltere, jamais partiel -------------------


def _journal_de_cinq(rep):
    """Cinq lignes, oublis en 1re, 3e et 5e : une liste partielle se verrait."""
    oublier(rep, A)
    ecrire(rep, _entree(0))
    oublier(rep, B)
    ecrire(rep, _entree(1))
    oublier(rep, C)
    return _lignes(rep)


def _retoucher(ligne):
    donnees = json.loads(ligne)
    donnees["t"] = "2001-01-01T00:00:00Z"
    return json.dumps(donnees, separators=(",", ":")).encode()


ALTERATIONS = {
    "valeur_retouchee": _retoucher,  # ligne conforme, mais la suivante ne chaine plus
    "non_json": lambda ligne: b"{pas du json",
    "vide": lambda ligne: b"",
    "blancs": lambda ligne: json.dumps(json.loads(ligne)).encode(),
    "trop_longue": lambda ligne: ligne[:-1] + b" " * LIGNE_MAX + b"}",
}


@pytest.mark.parametrize("alteration", sorted(ALTERATIONS))
@pytest.mark.parametrize("index", [0, 1, 2, 3])
def test_une_ligne_alteree_avant_la_fin_est_alteree_a_son_rang(rep, alteration, index):
    lignes = _journal_de_cinq(rep)
    lignes[index] = ALTERATIONS[alteration](lignes[index])
    _reecrire(rep, lignes)
    rang = index + 1
    if alteration == "valeur_retouchee":
        rang = index + 2  # la ligne retouchee reste conforme : la suivante rompt
    erreur = altere(rep, rang)
    # Meme rang que `verifier_chaine` (boucle partagee, contrat inchange) : jamais 0
    # ni une liste.
    with pytest.raises(JournalAltere) as attendu:
        verifier_chaine(rep_(rep))
    assert erreur.ligne == attendu.value.ligne


# Une derniere ligne retouchee mais conforme, de `prec` juste, n'est pas detectable :
# aucune ligne ne chaine apres elle (limite d'une chaine d'empreintes, pas un defaut).
@pytest.mark.parametrize("alteration", sorted(set(ALTERATIONS) - {"valeur_retouchee"}))
def test_la_derniere_ligne_alteree_est_alteree(rep, alteration):
    lignes = _journal_de_cinq(rep)
    lignes[-1] = ALTERATIONS[alteration](lignes[-1])
    _reecrire(rep, lignes)
    altere(rep)


def test_une_ligne_supprimee_au_milieu_est_alteree(rep):
    lignes = _journal_de_cinq(rep)
    del lignes[1]
    _reecrire(rep, lignes)
    altere(rep, 2)


def test_deux_lignes_permutees_sont_alterees(rep):
    lignes = _journal_de_cinq(rep)
    lignes[1], lignes[2] = lignes[2], lignes[1]
    _reecrire(rep, lignes)
    altere(rep, 2)


def test_une_premiere_ligne_qui_ne_part_pas_de_prec_initial_est_alteree(rep):
    """Piege de la rotation chainee (docstring) : un fichier neuf dont la premiere
    ligne porterait l'empreinte du precedent est refuse a la ligne 1."""
    lignes = _journal_de_cinq(rep)
    _reecrire(rep, _rechainer(lignes, prec="a" * 64))
    assert PREC_INITIAL != "a" * 64
    altere(rep, 1)


def test_queue_tronquee_sans_fin_de_ligne_est_alteree(rep):
    _journal_de_cinq(rep)
    with open(rep_(rep), "ab") as f:
        f.write(b'{"v":3,"evenement":"oubli"')
    altere(rep, 0)


def test_derniere_ligne_coupee_avant_sa_fin_est_alteree(rep):
    _journal_de_cinq(rep)
    contenu = rep_(rep).read_bytes()
    rep_(rep).write_bytes(contenu[:-1])  # meme inode, plus de `\n` final
    altere(rep, 0)


def test_l_alteration_ne_porte_aucune_session_du_journal(rep):
    lignes = _journal_de_cinq(rep)
    lignes[2] = b"{pas du json"
    _reecrire(rep, lignes)
    erreur = altere(rep)
    texte = str(erreur) + repr(erreur) + repr(erreur.args)
    for s in (A, B, C):
        assert s not in texte


# --- Indisponible : jamais une liste vide faute d'avoir pu lire ---------------------------


def test_journal_absent_est_indisponible(rep):
    rep_(rep).unlink()
    indisponible(rep)


def test_repertoire_absent_est_indisponible(tmp_path):
    indisponible(tmp_path / "absent")


def test_journal_sans_attribut_ajout_seul_est_indisponible(rep):
    oublier(rep, A)
    indisponible(rep, lire_attributs=lambda fd: 0)


def test_journal_attribut_par_defaut_lu_reellement_est_indisponible(rep):
    # Lecture reelle de l'attribut : un fichier de banc ne le porte pas.
    oublier(rep, A)
    gc.collect()  # voir le commentaire de tete
    avant = descripteurs()
    with pytest.raises(JournalIndisponible):
        sessions_oubliees(rep)
    assert descripteurs() == avant


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o602, 0o700, 0o400])
def test_journal_au_mauvais_mode_est_indisponible(rep, mode):
    oublier(rep, A)
    rep_(rep).chmod(mode)
    indisponible(rep)


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o770])
def test_repertoire_ouvert_aux_tiers_est_indisponible(rep, mode):
    oublier(rep, A)
    rep.chmod(mode)
    indisponible(rep)


def test_journal_en_lien_symbolique_est_indisponible(rep, tmp_path):
    oublier(rep, A)
    vrai = tmp_path / "vrai.jsonl"
    os.rename(rep_(rep), vrai)
    rep_(rep).symlink_to(vrai)
    indisponible(rep)


def test_journal_a_deux_liens_est_indisponible(rep, tmp_path):
    oublier(rep, A)
    os.link(rep_(rep), tmp_path / "second")
    indisponible(rep)


def test_journal_d_un_autre_compte_est_indisponible(rep, monkeypatch):
    oublier(rep, A)
    cible = os.stat(rep_(rep))
    reel = os.fstat

    def fstat(fd):
        etat = reel(fd)
        if (etat.st_dev, etat.st_ino) != (cible.st_dev, cible.st_ino):
            return etat
        champs = list(etat)
        champs[4] = os.geteuid() + 1  # st_uid
        return os.stat_result(champs)

    monkeypatch.setattr(os, "fstat", fstat)
    indisponible(rep)


def test_une_panne_de_lecture_est_indisponible_jamais_une_liste(rep, monkeypatch):
    oublier(rep, A)

    def lever():
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(journal, "os", EspionPread(rep, lever))
    indisponible(rep)


def test_verrou_exclusif_tenu_attente_bornee_puis_indisponible(rep):
    oublier(rep, A)
    horloge = Horloge([0.0, 0.5, 1.0, 1.5, 1.9, 1.99, 2.5])
    debut = time.monotonic()
    with Tenant(rep_(rep), "LOCK_EX"):
        indisponible(rep, horloge=horloge)
    assert time.monotonic() - debut < 1.5
    assert max(horloge.rendues) >= ATTENTE_VERROU_S


def test_verrou_partage_d_un_autre_lecteur_ne_bloque_pas(rep):
    oublier(rep, A)
    horloge = Horloge([0.0])
    with Tenant(rep_(rep), "LOCK_SH"):
        assert liste(rep, horloge=horloge)[0] == frozenset({A})


# --- M-b2a : `voir_demande`, les demandes du meme parcours ------------------------------


def _demande(mode, session=A):
    return replace(
        ligne_oubli(session),
        evenement=Evenement.DEMANDE_MEMOIRE,
        principal="sophia",
        appelant="principal",
        mode=mode,
    )


def test_mb2_voir_demande_recoit_chaque_demande_dans_l_ordre(rep):
    ecrire(rep, _demande("confidentiel"))
    oublier(rep, B)
    ecrire(rep, _demande("oubli", C))
    ecrire(rep, _entree())
    ecrire(rep, _demande("confidentiel_annule"))
    vues = []
    rendu = sessions_sous_memoire(
        rep, lire_attributs=avec_append, voir_demande=vues.append
    )
    assert [(e.session, e.mode) for e in vues] == [
        (A, "confidentiel"),
        (C, "oubli"),
        (A, "confidentiel_annule"),
    ]
    # Une intention n'est pas un oubli : les listes ne changent pas.
    assert rendu == sessions_sous_memoire(rep, lire_attributs=avec_append)
    assert rendu[-2] == frozenset({B})
