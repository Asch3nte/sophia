"""SL5a : relecture des sorties publiees pour Sophia (`sophia.sorties`).

Contrat : registre sophia-sl5, « Contrat SL5a » (dont « Bancs »), « Decisions de la
personne » et « Decision de la personne (2026-11-13) : > 10 000 entrees ». Les bancs
partent du contrat, pas du code. Tous ecrivent sous `tmp_path` ; ceux qui touchent un
FIFO ou un socket sont gardes par une echeance (`SIGALRM`) : une ouverture qui bloque
fait rougir le banc au lieu de le suspendre.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import errno
import gc
import itertools
import json
import os
import socket
import stat
import traceback
from pathlib import Path
from types import MappingProxyType

import pytest
from aide_echeance import echeance

from sophia import sortie_lecteur as sl
from sophia import sorties as mod_sorties
from sophia.magasin import canonique, nouvelle_reference, publier_sortie
from sophia.sortie_lecteur import SCHEMA_SORTIE, CodeRejet, SortieRejetee
from sophia.sorties import (
    MAX_ENTREES,
    NOM_SORTIE,
    TAILLE_MAX_SORTIE,
    CodeIllisible,
    SortieIllisible,
    lire_sortie,
    lister_sorties,
    rendre_sorties,
)

IBAN = "BE68539007547034"
EMETTEURS = frozenset({"banque_1"})
COMPTES = {IBAN: "compte_proprio"}
T_LIBELLE = "LOYER QX7742 TEMOIN_s5a"
C = CodeIllisible


# --- outils -----------------------------------------------------------------------


def nom(i: int) -> str:
    return f"{i:064x}.json"


def canon(objet) -> bytes:
    return json.dumps(
        objet, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode()


def ecrire(rep: Path, n: str, octets: bytes, mode: int = 0o400, *, ns=None) -> Path:
    chemin = rep / n
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, octets)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    if ns is not None:
        os.utime(chemin, ns=(ns, ns), follow_symlinks=False)
        assert os.lstat(chemin).st_mtime_ns == ns, "systeme de fichiers trop grossier"
    return chemin


def autre(**modif):
    return {
        "type_document": "autre",
        "langue": "fr",
        "categorie": None,
        "emetteur_id": None,
        "date_document": None,
        "ref_texte": None,
        "anomalies": [],
        "ligne_bancaire": None,
        "invitation_agenda": None,
    } | modif


def ligne_bancaire(**modif_bloc):
    bloc = {
        "date_operation": "2024-02-29",
        "date_valeur": None,
        "montant_centimes": -1250,
        "devise": "EUR",
        "compte_contrepartie_id": "compte_proprio",
        "ref_iban_contrepartie": None,
        "communication_structuree": None,
        "ref_libelle": "b" * 32,
    }
    return autre(
        type_document="ligne_bancaire",
        categorie="logement",
        emetteur_id="banque_1",
        date_document="2024-02-29",
        ref_texte="a" * 32,
        anomalies=[],
        ligne_bancaire=bloc | modif_bloc,
    )


# Forme que la publication produit (`rebatir_pour_sophia`) : IBAN de `COMPTES`, donc
# identifiant de compte, ni `ref_iban_contrepartie` ni `iban_inconnu` (verifie par
# `test_la_fixture_valide_est_une_forme_que_la_publication_produit`).
VALIDE = ligne_bancaire()


def valide(i: int):
    """Une sortie valide distincte par `i` (sa reference de texte)."""
    return ligne_bancaire() | {"ref_texte": f"{i:032x}"}


@pytest.fixture
def sorties(tmp_path):
    rep = tmp_path / "sorties"
    rep.mkdir()
    rep.chmod(0o700)
    return rep


def lire(rep, n, **kw):
    kw.setdefault("emetteurs", EMETTEURS)
    kw.setdefault("comptes", COMPTES)
    return lire_sortie(rep, n, **kw)


def code_de(rep, n, **kw) -> CodeIllisible:
    with echeance(), pytest.raises(SortieIllisible) as info:
        lire(rep, n, **kw)
    return info.value.code


def rendre(rep, **kw):
    kw.setdefault("emetteurs", EMETTEURS)
    kw.setdefault("comptes", COMPTES)
    with echeance(30):
        return rendre_sorties(rep, **kw)


def fds():
    return sorted(os.listdir("/proc/self/fd"))


def instantane(rep: Path):
    """Tout ce qui identifie les entrees : noms, octets, mode, mtime, inode, liens."""
    sortie = {}
    for entree in sorted(os.listdir(rep)):
        etat = os.lstat(rep / entree)
        octets = (rep / entree).read_bytes() if stat.S_ISREG(etat.st_mode) else None
        sortie[entree] = (
            octets,
            etat.st_mode,
            etat.st_mtime_ns,
            etat.st_ino,
            etat.st_nlink,
        )
    return sortie


# L'objet maximal est bati a partir de `SCHEMA_SORTIE` : si le schema change, ce
# banc casse et force a recalculer `TAILLE_MAX_SORTIE`.
EXEMPLE_GRAMMAIRE = {
    "date": "2024-02-29",
    "horodatage_utc": "2024-02-29T23:59:59Z",
    "communication_structuree": "000000000097",
    "reference": "a" * 32,
}
IDENTIFIANT_MAX = {"emetteurs": "e" * 64, "comptes": "c" * 64}


def plus_long(noeud):
    match noeud:
        case sl.Enumeration():
            return max(sorted(noeud.valeurs), key=len)
        case sl.Grammaire():
            return EXEMPLE_GRAMMAIRE[noeud.nom]
        case sl.EntierBorne():
            return max([noeud.minimum, noeud.maximum], key=lambda n: len(str(n)))
        case sl.Booleen():
            return False
        case sl.IdentifiantLocal():
            return IDENTIFIANT_MAX[noeud.referentiel]
        case sl.ListeBornee():
            return sorted(noeud.element.valeurs)
        case sl.Objet():
            return {n: plus_long(c.type) for n, c in noeud.champs.items()}
    raise AssertionError(f"noeud inattendu dans SCHEMA_SORTIE : {noeud!r}")


def _formes_coherentes():
    """Les formes que `verifier_rebatie` admet, chacune a sa plus longue valeur par
    champ : un seul bloc, celui qu'annonce `type_document` (ou aucun, `autre`) ;
    `compte_contrepartie_id` ou bien `ref_iban_contrepartie` + `iban_inconnu` ;
    invitation hors journee entiere (horodatages) ou en journee entiere (dates) ;
    references toutes distinctes ; anomalies triees."""
    for type_document in sorted(sl.TYPES_DOCUMENT):
        for iban_inconnu in (False, True):
            for journee_entiere in (False, True):
                objet = plus_long(SCHEMA_SORTIE)
                objet["type_document"] = type_document
                objet["ref_texte"] = "0" * 32
                for bloc in ("ligne_bancaire", "invitation_agenda"):
                    if bloc != type_document:
                        objet[bloc] = None
                ligne = objet["ligne_bancaire"]
                anomalies = set(objet["anomalies"]) - {sl.IBAN_INCONNU}
                if ligne is not None:
                    ligne["ref_libelle"] = "d" * 32
                    if iban_inconnu:
                        ligne["compte_contrepartie_id"] = None
                        ligne["ref_iban_contrepartie"] = "c" * 32
                        anomalies.add(sl.IBAN_INCONNU)
                    else:
                        ligne["ref_iban_contrepartie"] = None
                objet["anomalies"] = sorted(anomalies)
                invitation = objet["invitation_agenda"]
                if invitation is not None:
                    invitation["ref_titre"] = "e" * 32
                    invitation["ref_lieu"] = "f" * 32
                    if journee_entiere:
                        invitation |= {"journee_entiere": True, "debut": None}
                        invitation["fin"] = None
                    else:
                        invitation |= {"date_debut": None, "date_fin": None}
                yield objet


def objet_maximal():
    """Le plus grand objet que la relecture admet depuis SL5a passe 1/2 : schema de
    sortie ET `verifier_rebatie`. Plus de deux blocs : il tient en
    `TAILLE_OBJET_MAXIMAL` octets, sous la borne `TAILLE_MAX_SORTIE`, restee large."""
    return max(_formes_coherentes(), key=lambda objet: len(canon(objet)))


# Calcule le 2026-11-14 : invitation hors journee entiere, identifiants de 64 signes.
TAILLE_OBJET_MAXIMAL = 671
LIGNE_MAX = TAILLE_OBJET_MAXIMAL + 1  # avec son saut de ligne


EMETTEURS_MAX = frozenset({IDENTIFIANT_MAX["emetteurs"]})
COMPTES_MAX = {IBAN: IDENTIFIANT_MAX["comptes"]}
REF_MAX = {"emetteurs": EMETTEURS_MAX, "comptes": COMPTES_MAX}


def maximale(i: int):
    """Sortie de taille maximale, distincte par `i` (meme longueur)."""
    return objet_maximal() | {"ref_texte": f"{i:032x}"}


# --- grammaire du nom, sans acces disque ---------------------------------------


def _noms_hors_grammaire():
    h = "a" * 64
    return [
        "..",
        ".",
        "",
        f"../{h}.json",
        f"{h[:30]}/{h[:30]}.json",
        f"{h}.json/",
        f"{h[:60]}\x00{h[:3]}.json",
        f"{h}\x00.json",
        f"{'A' * 64}.json",
        f"{h[:63]}A.json",
        f"{h[:63]}.json",
        f"{h}a.json",
        f"{h}.JSON",
        f"{h}.json\n",
        f"\n{h}.json",
        f" {h}.json",
        f"{h}.pdf",
        h,
        f"{'０' * 64}.json",
        f"{'g' * 64}.json",
        None,
        5,
        b"a" * 64 + b".json",
        ("a",),
    ]


@pytest.mark.parametrize("mauvais", _noms_hors_grammaire(), ids=repr)
def test_un_nom_hors_grammaire_est_refuse_sans_aucun_acces_disque(
    mauvais, tmp_path, monkeypatch
):
    absent = tmp_path / "n_existe_pas"

    def interdit(*_a, **_k):
        raise AssertionError("acces disque avant la grammaire")

    with monkeypatch.context() as m:
        for fonction in ("open", "stat", "lstat", "fstat", "scandir", "listdir"):
            m.setattr(os, fonction, interdit)
        with pytest.raises(SortieIllisible) as info:
            lire_sortie(absent, mauvais, emetteurs=EMETTEURS, comptes=COMPTES)
    # Repertoire absent : si le disque avait ete touche, le code serait SORTIES.
    assert info.value.code is C.NOM


def test_la_grammaire_du_nom_est_64_hex_minuscules_et_json():
    h = "0123456789abcdef" * 4
    assert NOM_SORTIE.fullmatch(f"{h}.json")
    for mauvais in (f"{h}.json\n", f"{h[:-1]}.json", f"{h}0.json", f"{h.upper()}.json"):
        assert NOM_SORTIE.fullmatch(mauvais) is None


def test_la_grammaire_vaut_aussi_pour_le_nom_que_publie_le_magasin(sorties):
    rendu = publier_sortie(sorties, f"{'ab' * 32}.pdf", VALIDE)
    assert NOM_SORTIE.fullmatch(rendu)


# --- referentiels -------------------------------------------------------------


@pytest.mark.parametrize(
    "emetteurs, comptes",
    [
        ("banque_1", COMPTES),
        (b"banque_1", COMPTES),
        (EMETTEURS, {IBAN: "Majuscule"}),
        (EMETTEURS, {IBAN: 3}),
        (EMETTEURS, {3: "compte_proprio"}),
        (EMETTEURS, [("a", "b")]),
        (EMETTEURS, None),
    ],
)
def test_des_referentiels_mal_formes_levent_entree_avant_tout_acces_disque(
    emetteurs, comptes, tmp_path
):
    # Repertoire absent : un acces au disque donnerait SORTIES. Ni la lecture, ni le
    # listage-rendu ne confondent un referentiel faux avec des sorties ecartees.
    absent = tmp_path / "n_existe_pas"
    for appel in (
        lambda: lire_sortie(absent, nom(1), emetteurs=emetteurs, comptes=comptes),
        lambda: rendre_sorties(
            absent, emetteurs=emetteurs, comptes=comptes, budget=8000
        ),
    ):
        with pytest.raises(SortieRejetee) as info:
            appel()
        assert info.value.code is CodeRejet.ENTREE


def test_un_referentiel_faux_n_ecarte_pas_en_silence_les_sorties_presentes(sorties):
    ecrire(sorties, nom(1), canon(VALIDE))
    with pytest.raises(SortieRejetee):
        rendre(sorties, emetteurs="banque_1")


# --- repertoire des sorties ---------------------------------------------------------


def test_un_repertoire_absent_est_sorties(tmp_path):
    assert code_de(tmp_path / "absent", nom(1)) is C.SORTIES
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(tmp_path / "absent", maximum=5)
    assert info.value.code is C.SORTIES
    with pytest.raises(SortieIllisible) as info:
        rendre(tmp_path / "absent")
    assert info.value.code is C.SORTIES


@pytest.mark.parametrize("mode", [0o755, 0o750, 0o705, 0o770, 0o707, 0o777, 0o701])
def test_un_repertoire_ouvert_aux_tiers_est_sorties(sorties, mode):
    ecrire(sorties, nom(1), canon(VALIDE))
    sorties.chmod(mode)
    assert code_de(sorties, nom(1)) is C.SORTIES
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(sorties, maximum=5)
    assert info.value.code is C.SORTIES
    with pytest.raises(SortieIllisible) as info:
        rendre(sorties)
    assert info.value.code is C.SORTIES


def test_un_lien_vers_le_repertoire_est_sorties(sorties, tmp_path):
    ecrire(sorties, nom(1), canon(VALIDE))
    lien = tmp_path / "lien"
    os.symlink(sorties, lien)
    assert code_de(lien, nom(1)) is C.SORTIES
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(lien, maximum=5)
    assert info.value.code is C.SORTIES
    with pytest.raises(SortieIllisible) as info:
        rendre(lien)
    assert info.value.code is C.SORTIES


def test_un_fichier_a_la_place_du_repertoire_est_sorties(tmp_path):
    fichier = tmp_path / "fichier"
    fichier.write_bytes(b"x")
    assert code_de(fichier, nom(1)) is C.SORTIES


# --- types de fichier : jamais de blocage ----------------------------------------


@pytest.mark.parametrize("avec_ecrivain", [False, True])
def test_un_fifo_est_type_sans_bloquer_avec_ou_sans_ecrivain(sorties, avec_ecrivain):
    chemin = sorties / nom(1)
    os.mkfifo(chemin, 0o600)
    ecrivain = os.open(chemin, os.O_RDWR | os.O_NONBLOCK) if avec_ecrivain else None
    os.chmod(chemin, 0o400)
    try:
        assert code_de(sorties, nom(1)) is C.TYPE
    finally:
        if ecrivain is not None:
            os.close(ecrivain)


@pytest.mark.parametrize("avec_ecrivain", [False, True])
def test_un_fifo_ne_bloque_pas_non_plus_le_rendu(sorties, avec_ecrivain):
    ecrire(sorties, nom(2), canon(VALIDE))
    chemin = sorties / nom(1)
    os.mkfifo(chemin, 0o600)
    ecrivain = os.open(chemin, os.O_RDWR | os.O_NONBLOCK) if avec_ecrivain else None
    os.chmod(chemin, 0o400)
    try:
        sortie = rendre(sorties)
    finally:
        if ecrivain is not None:
            os.close(ecrivain)
    lignes = sortie.splitlines()
    assert lignes[0] == canon(VALIDE).decode()
    assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}


def test_un_socket_est_type_sans_bloquer(sorties, monkeypatch):
    monkeypatch.chdir(sorties)  # chemin relatif : limite des 108 octets du socket
    ecoute = socket.socket(socket.AF_UNIX)
    try:
        ecoute.bind(nom(1))
        assert code_de(sorties, nom(1)) is C.TYPE
    finally:
        ecoute.close()


def test_un_repertoire_au_nom_d_une_sortie_est_type(sorties):
    (sorties / nom(1)).mkdir()
    assert code_de(sorties, nom(1)) is C.TYPE


def test_le_listage_ne_bloque_pas_sur_un_fifo_ni_ne_l_ouvre(sorties, monkeypatch):
    os.mkfifo(sorties / nom(1), 0o400)  # nom de la grammaire, sans ecrivain
    os.mkfifo(sorties / "tube", 0o600)  # hors grammaire, sans ecrivain
    espion = _espionner(monkeypatch)
    with echeance():
        noms, ecartes = lister_sorties(sorties, maximum=10)
    assert espion.ouvertures == []  # aucune ouverture d'entree au listage
    assert noms == (nom(1),)  # retenu au listage, refuse a la lecture
    assert ecartes == 1


# --- liens, modes, proprietaire ---------------------------------------------------------


def test_un_lien_symbolique_vers_une_sortie_valide_est_lien(sorties, tmp_path):
    cible = ecrire(tmp_path, "cible.json", canon(VALIDE))
    os.symlink(cible, sorties / nom(1))
    assert code_de(sorties, nom(1)) is C.LIEN


def test_un_lien_symbolique_pendant_est_lien(sorties, tmp_path):
    os.symlink(tmp_path / "absente", sorties / nom(1))
    assert code_de(sorties, nom(1)) is C.LIEN


def test_un_lien_dur_est_lien_meme_valide_et_0400(sorties, tmp_path):
    ecrire(sorties, nom(1), canon(VALIDE))
    os.link(sorties / nom(1), tmp_path / "autre_nom")
    assert os.stat(sorties / nom(1)).st_nlink == 2
    assert code_de(sorties, nom(1)) is C.LIEN


def test_un_lien_dur_vers_le_meme_fichier_dans_sorties_est_lien(sorties):
    ecrire(sorties, nom(1), canon(VALIDE))
    os.link(sorties / nom(1), sorties / nom(2))
    assert code_de(sorties, nom(1)) is C.LIEN
    assert code_de(sorties, nom(2)) is C.LIEN


@pytest.mark.parametrize("mode", [0o600, 0o440, 0o444, 0o500, 0o644, 0o640, 0o700])
def test_un_mode_autre_que_0400_est_mode(sorties, mode):
    ecrire(sorties, nom(1), canon(VALIDE), mode)
    assert code_de(sorties, nom(1)) is C.MODE


@pytest.mark.skipif(os.geteuid() != 0, reason="chown reclame root")
def test_un_fichier_d_un_autre_proprietaire_est_mode_mesure_sous_root(sorties):
    # Sous root seulement ; sans privilege, voir
    # `test_un_fichier_d_un_autre_proprietaire_est_mode_sans_etre_ouvert` (simule).
    chemin = ecrire(sorties, nom(1), canon(VALIDE))
    os.chown(chemin, 12345, -1)
    assert code_de(sorties, nom(1)) is C.MODE


def test_le_mode_0400_au_compte_est_accepte(sorties):
    ecrire(sorties, nom(1), canon(VALIDE))
    assert lire(sorties, nom(1)) == VALIDE


# --- taille ----------------------------------------------------------------------


def test_l_objet_maximal_admis_est_valide_et_son_canonique_fait_671_octets():
    objet = objet_maximal()
    sl.verifier_sortie_sophia(objet, emetteurs=EMETTEURS_MAX, comptes=COMPTES_MAX)
    sl.verifier_rebatie(objet)
    assert objet["type_document"] == "invitation_agenda"
    assert len(canon(objet)) == TAILLE_OBJET_MAXIMAL == 671
    assert canonique(objet) == canon(objet)


def test_chaque_forme_coherente_est_admise_et_aucune_ne_depasse_l_objet_maximal():
    formes = list(_formes_coherentes())
    for objet in formes:
        sl.verifier_sortie_sophia(objet, emetteurs=EMETTEURS_MAX, comptes=COMPTES_MAX)
        sl.verifier_rebatie(objet)
        assert len(canon(objet)) <= TAILLE_OBJET_MAXIMAL


def test_l_ancien_objet_maximal_a_deux_blocs_est_desormais_refuse():
    # L'objet de 1029 octets qui fixait `TAILLE_MAX_SORTIE` (deux blocs) n'est plus
    # admis : la borne reste a 1029, plus large que tout objet admis (671).
    deux_blocs = plus_long(SCHEMA_SORTIE)
    deux_blocs["invitation_agenda"] |= {"date_debut": None, "date_fin": None}
    assert len(canon(deux_blocs)) == TAILLE_MAX_SORTIE == 1029
    sl.verifier_sortie_sophia(deux_blocs, emetteurs=EMETTEURS_MAX, comptes=COMPTES_MAX)
    with pytest.raises(SortieRejetee):
        sl.verifier_rebatie(deux_blocs)
    assert TAILLE_OBJET_MAXIMAL < TAILLE_MAX_SORTIE


def test_le_schema_de_sortie_ne_porte_aucun_texte():
    def noeuds(noeud):
        yield noeud
        if isinstance(noeud, sl.Objet):
            for champ in noeud.champs.values():
                yield from noeuds(champ.type)

    assert not [n for n in noeuds(SCHEMA_SORTIE) if isinstance(n, sl.TexteBorne)]


def test_l_objet_maximal_admis_est_accepte_et_rendu_egal(sorties):
    objet = objet_maximal()
    ecrire(sorties, nom(1), canon(objet))
    assert (sorties / nom(1)).stat().st_size == TAILLE_OBJET_MAXIMAL
    assert lire(sorties, nom(1), **REF_MAX) == objet
    assert rendre(sorties, **REF_MAX).splitlines()[0] == canon(objet).decode()


def _bourre(octets: bytes, taille: int) -> bytes:
    # Blancs que JSON admet apres l'objet : seule la taille change.
    return octets + b" " * (taille - len(octets))


def test_taille_max_sortie_plus_un_octet_est_refuse_taille(sorties):
    # La borne (1029) est plus large que l'objet maximal admis (671) : ce fichier est
    # l'objet maximal suivi de blancs, refuse pour sa taille avant tout decodage.
    ecrire(sorties, nom(1), _bourre(canon(objet_maximal()), TAILLE_MAX_SORTIE + 1))
    assert (sorties / nom(1)).stat().st_size == TAILLE_MAX_SORTIE + 1
    assert code_de(sorties, nom(1), **REF_MAX) is C.TAILLE


def test_taille_max_sortie_octets_n_est_pas_taille_mais_canonique(sorties):
    ecrire(sorties, nom(1), _bourre(canon(objet_maximal()), TAILLE_MAX_SORTIE))
    assert (sorties / nom(1)).stat().st_size == TAILLE_MAX_SORTIE
    assert code_de(sorties, nom(1), **REF_MAX) is C.CANONIQUE


@pytest.mark.parametrize(
    "octets", [b"x" * 1030, b"x" * 4096, b"\xff" * 5000, b" " * 100_000]
)
def test_une_sortie_trop_grande_est_taille_avant_toute_autre_verification(
    sorties, octets
):
    ecrire(sorties, nom(1), octets)
    assert code_de(sorties, nom(1)) is C.TAILLE


def test_une_sortie_de_1029_octets_non_valide_n_est_pas_taille(sorties):
    ecrire(sorties, nom(1), b"x" * 1029)
    assert code_de(sorties, nom(1)) is C.JSON


# --- encodage, JSON --------------------------------------------------------------------


def test_un_fichier_vide_est_json(sorties):
    ecrire(sorties, nom(1), b"")
    assert code_de(sorties, nom(1)) is C.JSON


def test_de_l_utf_8_invalide_est_encodage(sorties):
    ecrire(sorties, nom(1), canon(VALIDE)[:-1] + b"\xff}")
    assert code_de(sorties, nom(1)) is C.ENCODAGE


def test_de_l_utf_8_valide_non_ascii_est_encodage(sorties):
    brut = canon(autre(emetteur_id="\x00")).replace(b"\\u0000", "é".encode())
    ecrire(sorties, nom(1), brut)
    assert code_de(sorties, nom(1), emetteurs=frozenset({"é"})) is C.ENCODAGE


def test_un_bom_est_encodage(sorties):
    ecrire(sorties, nom(1), b"\xef\xbb\xbf" + canon(VALIDE))
    assert code_de(sorties, nom(1)) is C.ENCODAGE


def test_un_e_aigu_echappe_en_ascii_est_accepte(sorties):
    objet = autre(emetteur_id="é")
    brut = canon(objet)
    assert b"\\u00e9" in brut and brut.isascii()
    ecrire(sorties, nom(1), brut)
    assert lire(sorties, nom(1), emetteurs=frozenset({"é"})) == objet


@pytest.mark.parametrize(
    "brut",
    [
        b"{",
        b"not json",
        b'{"a":1}{"b":2}',
        canon(VALIDE) + b"x",
        b'{"type_document":"autre","type_document":"autre"}',
        canon(VALIDE).replace(b'"langue":"fr"', b'"langue":"fr","langue":"fr"'),
        canon(VALIDE).replace(b"-1250", b"NaN"),
        canon(VALIDE).replace(b"-1250", b"Infinity"),
        canon(VALIDE).replace(b"-1250", b"-Infinity"),
        b"[" * 100 + b"]" * 100,
        b'{"a":' * 80 + b"1" + b"}" * 80,
    ],
)
def test_un_json_non_strict_est_json(sorties, brut):
    assert len(brut) <= TAILLE_MAX_SORTIE
    ecrire(sorties, nom(1), brut)
    assert code_de(sorties, nom(1)) is C.JSON


# --- schema ---------------------------------------------------------------------------


def _sans(cle):
    objet = dict(VALIDE)
    del objet[cle]
    return objet


@pytest.mark.parametrize(
    "objet",
    [
        _sans("ref_texte"),
        VALIDE | {"surplus": 1},
        VALIDE | {"langue": "klingon"},
        VALIDE | {"langue": None},
        VALIDE | {"ref_texte": "A" * 32},
        VALIDE | {"ref_texte": "a" * 31},
        VALIDE | {"anomalies": ["illisible", "illisible"]},
        VALIDE | {"anomalies": "tronque"},
        VALIDE | {"emetteur_id": "inconnu"},
        ligne_bancaire(compte_contrepartie_id="inconnu"),
        ligne_bancaire(montant_centimes=10**10 + 1),
        ligne_bancaire(montant_centimes=True),
        ligne_bancaire(devise="XXX"),
        ligne_bancaire(date_operation="2024-02-30"),
        ligne_bancaire(communication_structuree="123456789012"),
        [],
        "autre",
        None,
    ],
    ids=repr,
)
def test_ce_qui_n_est_pas_un_objet_du_schema_est_schema(sorties, objet):
    ecrire(sorties, nom(1), canon(objet))
    assert code_de(sorties, nom(1)) is C.SCHEMA


def test_une_invitation_incoherente_est_schema(sorties):
    invitation = {
        "statut": "demande",
        "debut": None,
        "fin": None,
        "date_debut": None,
        "date_fin": None,
        "journee_entiere": False,
        "organisateur_id": None,
        "ref_titre": None,
        "ref_lieu": None,
    }
    ecrire(sorties, nom(1), canon(autre(invitation_agenda=invitation)))
    assert code_de(sorties, nom(1)) is C.SCHEMA


def test_un_iban_ou_un_texte_en_clair_ne_passe_pas_le_schema(sorties):
    ecrire(
        sorties, nom(1), canon(ligne_bancaire(iban_contrepartie="NL91ABNA0417164300"))
    )
    assert code_de(sorties, nom(1)) is C.SCHEMA


# --- non canonique ---------------------------------------------------------------------


def _melange_des_cles():
    objet = json.loads(canon(VALIDE))
    return json.dumps(
        dict(reversed(list(objet.items()))), separators=(",", ":"), ensure_ascii=True
    ).encode()


@pytest.mark.parametrize(
    "brut",
    [
        json.dumps(VALIDE, sort_keys=True).encode(),  # espaces
        json.dumps(VALIDE, sort_keys=True, indent=1, separators=(",", ": ")).encode(),
        canon(VALIDE) + b"\n",
        b" " + canon(VALIDE),
        _melange_des_cles(),
        canon(VALIDE).replace(b'"fr"', b'"\\u0066r"'),
        canon(VALIDE).replace(b"-1250", b"-1250.0"),
        canon(VALIDE).replace(b"-1250", b"-0001250"),
    ],
    ids=range(8),
)
def test_un_objet_valide_mais_non_canonique_est_canonique_ou_json(sorties, brut):
    assert VALIDE == json.loads(canon(VALIDE))
    ecrire(sorties, nom(1), brut)
    # -0001250 n'est pas du JSON ; -1250.0 est un flottant : refus avant ou au
    # schema. Le reste est valide et ne differe que par les octets.
    attendu = {C.CANONIQUE}
    if brut.count(b"0001250") or brut.count(b"1250.0"):
        attendu = {C.JSON, C.SCHEMA}
    assert code_de(sorties, nom(1)) in attendu


@pytest.mark.parametrize(
    "brut",
    [
        json.dumps(VALIDE, sort_keys=True).encode(),
        canon(VALIDE) + b"\n",
        b" " + canon(VALIDE),
        _melange_des_cles(),
        canon(VALIDE).replace(b'"fr"', b'"\\u0066r"'),
    ],
    ids=range(5),
)
def test_les_octets_valides_mais_non_canoniques_sont_exactement_canonique(
    sorties, brut
):
    ecrire(sorties, nom(1), brut)
    assert code_de(sorties, nom(1)) is C.CANONIQUE


# --- aller-retour avec le magasin ------------------------------------------------------


@pytest.mark.parametrize("sortie", [VALIDE, autre(), valide(7)], ids=range(3))
def test_aller_retour_publier_sortie_lire_sortie(sorties, sortie):
    publie = publier_sortie(sorties, f"{'cd' * 32}.pdf", sortie)
    assert publie == f"{'cd' * 32}.json"
    assert lire(sorties, publie) == sortie


def test_aller_retour_de_l_objet_maximal(sorties):
    publie = publier_sortie(sorties, f"{'cd' * 32}.pdf", objet_maximal())
    assert lire(sorties, publie, **REF_MAX) == objet_maximal()


def test_aller_retour_avec_un_identifiant_non_ascii(sorties):
    objet = autre(emetteur_id="é")
    publie = publier_sortie(sorties, f"{'ef' * 32}.txt", objet)
    assert lire(sorties, publie, emetteurs=frozenset({"é"})) == objet


def test_la_sortie_relue_est_celle_des_octets_valides(sorties):
    ecrire(sorties, nom(1), canon(VALIDE))
    rendue = lire(sorties, nom(1))
    assert canon(rendue) == (sorties / nom(1)).read_bytes()


def _remplacer_apres_lecture(sorties, tmp_path, monkeypatch):
    """Apres la premiere lecture de la sortie `nom(1)`, un autre fichier valide, de
    contenu different, prend sa place. Rend l'espion et les octets de remplacement."""
    autre_objet = valide(2)
    remplacant = ecrire(tmp_path, "remplacant.json", canon(autre_objet))
    fait = []

    def apres_lecture(*_):
        if not fait:
            fait.append(True)
            os.replace(remplacant, sorties / nom(1))

    return _espionner(monkeypatch, apres_lecture=apres_lecture), autre_objet


def test_lire_sortie_lit_le_fichier_une_seule_fois(sorties, tmp_path, monkeypatch):
    ecrire(sorties, nom(1), canon(valide(1)))
    espion, _ = _remplacer_apres_lecture(sorties, tmp_path, monkeypatch)
    rendue = lire(sorties, nom(1))
    assert rendue == valide(1)  # les octets valides, pas ceux d'une reouverture
    assert espion.ouvertures == [nom(1)]


def test_rendre_sorties_rend_les_octets_valides_lus_une_seule_fois(
    sorties, tmp_path, monkeypatch
):
    ecrire(sorties, nom(1), canon(valide(1)))
    espion, _ = _remplacer_apres_lecture(sorties, tmp_path, monkeypatch)
    sortie = rendre(sorties)
    assert sortie.splitlines()[0] == canon(valide(1)).decode()
    assert espion.ouvertures == [nom(1)]


def test_une_sortie_absente_leve_oserror_sans_chemin(sorties):
    with pytest.raises(OSError) as info:
        lire(sorties, nom(9))
    assert str(sorties) not in "".join(traceback.format_exception(info.value))
    assert info.value.filename in (None, nom(9))


# --- banc principal : jamais de texte en clair ----------------------------------


def _avec_texte(texte):
    return [
        ligne_bancaire(libelle=texte),
        ligne_bancaire(ref_libelle=texte),
        ligne_bancaire(libelle=texte, ref_libelle=None),
        VALIDE | {"texte": texte},
        VALIDE | {"ref_texte": texte},
        VALIDE | {"emetteur_id": texte},
        autre(
            type_document="invitation_agenda",
            invitation_agenda={
                "statut": "demande",
                "debut": "2024-02-29T10:00:00Z",
                "fin": None,
                "date_debut": None,
                "date_fin": None,
                "journee_entiere": False,
                "organisateur_id": None,
                "ref_titre": None,
                "ref_lieu": None,
                "titre": texte,
            },
        ),
    ]


@pytest.mark.parametrize("objet", _avec_texte(T_LIBELLE), ids=range(7))
def test_une_sortie_portant_un_texte_en_clair_est_schema(sorties, objet):
    ecrire(sorties, nom(1), canon(objet))
    assert code_de(sorties, nom(1)) is C.SCHEMA


@pytest.mark.parametrize("objet", _avec_texte(T_LIBELLE), ids=range(7))
def test_le_texte_en_clair_n_apparait_jamais_dans_le_rendu(sorties, objet):
    ecrire(sorties, nom(1), canon(objet), ns=1_700_000_000_000_000_002)
    ecrire(sorties, nom(2), canon(VALIDE), ns=1_700_000_000_000_000_001)
    ecrire(sorties, "note_TEMOIN_s5a.txt", T_LIBELLE.encode(), 0o600)
    sortie = rendre(sorties)
    for fragment in ("QX7742", "LOYER", "TEMOIN_s5a", nom(1), "note_"):
        assert fragment not in sortie
    lignes = sortie.splitlines()
    assert lignes[:-1] == [canon(VALIDE).decode()]
    assert json.loads(lignes[-1]) == {"ecartees": 2, "omises": 0}


# --- derive des referentiels --------------------------------------------------------------


def test_une_sortie_sous_un_ancien_referentiel_est_ecartee_comptee_et_intacte(sorties):
    ecrire(sorties, nom(1), canon(VALIDE), ns=1_700_000_000_000_000_001)
    ecrire(sorties, nom(2), canon(autre()), ns=1_700_000_000_000_000_002)
    avant = instantane(sorties)
    # `banque_1` et `compte_proprio` ne sont plus connus.
    sortie = rendre(sorties, emetteurs=frozenset(), comptes={})
    assert sortie.splitlines() == [
        canon(autre()).decode(),
        '{"ecartees":1,"omises":0}',
    ]
    assert instantane(sorties) == avant
    assert code_de(sorties, nom(1), emetteurs=frozenset(), comptes={}) is C.SCHEMA
    assert instantane(sorties) == avant
    # Rien n'a ete deplace ni retire : le referentiel qui revient la relit.
    assert lire(sorties, nom(1)) == VALIDE


def test_le_rendu_ne_modifie_rien_dans_le_repertoire(sorties):
    ecrire(sorties, nom(1), canon(VALIDE), ns=1_700_000_000_000_000_001)
    ecrire(sorties, nom(2), b"pas du json", ns=1_700_000_000_000_000_002)
    ecrire(sorties, "intrus.txt", b"x", 0o600, ns=1_700_000_000_000_000_003)
    avant = instantane(sorties)
    rendre(sorties)
    lister_sorties(sorties, maximum=1)
    assert instantane(sorties) == avant
    assert sorted(os.listdir(sorties.parent)) == ["sorties"]


# --- lister_sorties ---------------------------------------------------------------------


def test_lister_un_repertoire_vide(sorties):
    assert lister_sorties(sorties, maximum=5) == ((), 0)


def test_lister_ordonne_par_mtime_ns_puis_nom_decroissants(sorties):
    base = 1_700_000_000_000_000_000
    ecrire(sorties, nom(1), b"{}", ns=base + 1)
    ecrire(sorties, nom(2), b"{}", ns=base + 3)
    ecrire(sorties, nom(3), b"{}", ns=base + 2)
    ecrire(sorties, nom(4), b"{}", ns=base + 3)  # meme date que nom(2)
    ecrire(sorties, nom(5), b"{}", ns=base)
    noms, ecartes = lister_sorties(sorties, maximum=10)
    assert noms == (nom(4), nom(2), nom(3), nom(1), nom(5))
    assert ecartes == 0


def test_lister_depart_a_egalite_exacte_par_le_nom_decroissant(sorties):
    base = 1_700_000_000_000_000_000
    for i in (3, 1, 2):
        ecrire(sorties, nom(i), b"{}", ns=base)
    assert lister_sorties(sorties, maximum=10)[0] == (nom(3), nom(2), nom(1))


@pytest.mark.parametrize("maximum", [0, 1, 2, 3, 4, 5, 100])
def test_lister_respecte_maximum_et_garde_les_plus_recentes(sorties, maximum):
    base = 1_700_000_000_000_000_000
    for i in range(1, 5):
        ecrire(sorties, nom(i), b"{}", ns=base + i)
    ecrire(sorties, "x.txt", b"x", 0o600)
    noms, ecartes = lister_sorties(sorties, maximum=maximum)
    assert noms == tuple(nom(i) for i in (4, 3, 2, 1))[:maximum]
    assert len(noms) <= maximum
    assert ecartes == 1


@pytest.mark.parametrize("maximum", [-1, 1.0, "3", None, True])
def test_lister_refuse_un_maximum_invalide(sorties, maximum):
    with pytest.raises(ValueError):
        lister_sorties(sorties, maximum=maximum)


def test_lister_compte_sans_jamais_nommer_ce_qui_est_hors_grammaire(sorties):
    hors = [
        "leger.txt",
        f"{'A' * 64}.json",
        f"{'a' * 63}.json",
        f"{'a' * 65}.json",
        f"{'a' * 64}.JSON",
        f"{'a' * 64}.json.tmp",
        ".cache",
        "secret_TEMOIN_s5a",
    ]
    for n in hors:
        ecrire(sorties, n, b"{}", 0o600)
    (sorties / "sous_repertoire").mkdir()
    os.symlink("cible_absente", sorties / "lien_TEMOIN_s5a")
    ecrire(sorties, nom(1), b"{}")
    noms, ecartes = lister_sorties(sorties, maximum=100)
    assert noms == (nom(1),)
    assert ecartes == len(hors) + 2
    assert "TEMOIN_s5a" not in repr((noms, ecartes))


def test_lister_retient_un_lien_au_nom_valide_que_la_lecture_refuse(sorties, tmp_path):
    cible = ecrire(tmp_path, "cible.json", canon(VALIDE))
    os.symlink(cible, sorties / nom(1))
    noms, ecartes = lister_sorties(sorties, maximum=5)
    assert (noms, ecartes) == ((nom(1),), 0)
    assert code_de(sorties, nom(1)) is C.LIEN
    sortie = rendre(sorties)
    assert json.loads(sortie.splitlines()[-1]) == {"ecartees": 1, "omises": 0}
    assert len(sortie.splitlines()) == 1


# --- plus de MAX_ENTREES entrees ----------------------------------------------------------


def _remplir(rep: Path, n: int, depart: int = 0):
    for i in range(depart, depart + n):
        os.close(os.open(rep / f"x{i}", os.O_WRONLY | os.O_CREAT, 0o600))


def test_le_plafond_d_entrees_est_dix_mille():
    assert MAX_ENTREES == 10_000


def test_dix_mille_entrees_exactement_sont_examinees(sorties):
    _remplir(sorties, MAX_ENTREES)
    noms, ecartes = lister_sorties(sorties, maximum=5)
    assert (noms, ecartes) == ((), MAX_ENTREES)
    assert json.loads(rendre(sorties).splitlines()[-1]) == {
        "ecartees": MAX_ENTREES,
        "omises": 0,
    }


def test_plus_de_dix_mille_entrees_sont_sorties_et_rien_n_est_rendu(sorties):
    ecrire(sorties, nom(1), canon(VALIDE))
    _remplir(sorties, MAX_ENTREES)  # une de plus que le plafond avec la sortie valide
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(sorties, maximum=5)
    assert info.value.code is C.TROP_ENTREES
    with pytest.raises(SortieIllisible) as info:
        rendre(sorties)
    assert info.value.code is C.TROP_ENTREES
    assert len(os.listdir(sorties)) == MAX_ENTREES + 1  # rien retire


def test_le_plafond_vaut_pour_toute_entree_meme_hors_grammaire(sorties):
    _remplir(sorties, MAX_ENTREES + 1)
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(sorties, maximum=0)
    assert info.value.code is C.TROP_ENTREES


# --- rendre_sorties -----------------------------------------------------------------------


def test_rendre_un_repertoire_vide_donne_la_seule_ligne_finale(sorties):
    assert rendre(sorties) == '{"ecartees":0,"omises":0}\n'


def test_rendre_est_ascii_une_ligne_canonique_par_sortie_les_plus_recentes_d_abord(
    sorties,
):
    base = 1_700_000_000_000_000_000
    objets = [valide(i) for i in range(1, 4)] + [autre(emetteur_id="é")]
    for i, objet in enumerate(objets, start=1):
        ecrire(sorties, nom(i), canon(objet), ns=base + i)
    sortie = rendre(sorties, emetteurs=EMETTEURS | {"é"})
    assert sortie.isascii()
    assert sortie.endswith("\n")
    lignes = sortie.splitlines()
    assert lignes[:-1] == [canon(o).decode() for o in reversed(objets)]
    assert lignes[-1] == '{"ecartees":0,"omises":0}'


def test_rendre_ne_rend_que_les_sorties_valides_et_compte_le_reste(sorties):
    base = 1_700_000_000_000_000_000
    ecrire(sorties, nom(1), canon(valide(1)), ns=base + 1)
    ecrire(sorties, nom(2), b"pas du json", ns=base + 2)  # JSON
    ecrire(sorties, nom(3), canon(valide(3)), 0o600, ns=base + 3)  # MODE
    ecrire(sorties, nom(4), canon(valide(4)), ns=base + 4)
    ecrire(sorties, nom(5), canon(VALIDE | {"langue": "xx"}), ns=base + 5)  # SCHEMA
    ecrire(sorties, "autre.txt", b"x", 0o600)  # hors grammaire
    (sorties / "dossier").mkdir()  # hors grammaire
    sortie = rendre(sorties)
    lignes = sortie.splitlines()
    assert lignes[:-1] == [canon(valide(4)).decode(), canon(valide(1)).decode()]
    assert lignes[-1] == '{"ecartees":5,"omises":0}'
    for fragment in (nom(2), nom(3), nom(5), "autre", "dossier"):
        assert fragment not in sortie


def test_la_ligne_finale_a_la_forme_exacte_et_sans_nom(sorties):
    ecrire(sorties, nom(1), canon(valide(1)))
    ecrire(sorties, nom(2), b"x")
    sortie = rendre(sorties, budget=34)
    assert sortie == '{"ecartees":1,"omises":1}\n'


def test_rendre_s_arrete_a_la_premiere_sortie_qui_deborde_sans_combler(sorties):
    base = 1_700_000_000_000_000_000
    petite = autre()
    ecrire(sorties, nom(3), canon(petite), ns=base + 3)  # la plus recente, petite
    ecrire(sorties, nom(2), canon(maximale(2)), ns=base + 2, mode=0o400)
    ecrire(sorties, nom(1), canon(petite), ns=base + 1)  # plus ancienne, petite
    petite_ligne = len(canon(petite)) + 1
    # La maximale (LIGNE_MAX) deborde, la petite tiendrait.
    budget = 34 + LIGNE_MAX - 1
    assert 2 * petite_ligne <= LIGNE_MAX - 1
    sortie = rendre(sorties, budget=budget, **REF_MAX)
    lignes = sortie.splitlines()
    assert lignes == [canon(petite).decode(), '{"ecartees":0,"omises":2}']
    assert len(sortie) <= budget


def test_aucune_sortie_n_est_coupee_et_le_budget_n_est_jamais_depasse(sorties):
    base = 1_700_000_000_000_000_000
    n = 5
    objets = [maximale(i) for i in range(1, n + 1)]
    for i, objet in enumerate(objets, start=1):
        ecrire(sorties, nom(i), canon(objet), ns=base + i)
    attendues = [canon(o).decode() for o in reversed(objets)]
    assert all(len(ligne) + 1 == LIGNE_MAX for ligne in attendues)
    budgets = {34, 35, 40, 64, 1000, 8000, 8001, 100_000}
    for k in range(n + 1):
        budgets |= {34 + LIGNE_MAX * k + d for d in (-3, -1, 0, 1, 3)}
    for budget in sorted(b for b in budgets if b >= 34):
        sortie = rendre(sorties, budget=budget, **REF_MAX)
        assert sortie.isascii()
        assert len(sortie) <= budget, budget
        assert sortie.endswith("\n")
        lignes = sortie.splitlines()
        corps, final = lignes[:-1], json.loads(lignes[-1])
        assert corps == attendues[: len(corps)], budget  # entieres, recentes d'abord
        assert len(corps) >= min(n, (budget - 34) // LIGNE_MAX), budget
        assert final == {"ecartees": 0, "omises": n - len(corps)}, budget
        assert lignes[-1] == json.dumps(final, sort_keys=True, separators=(",", ":"))


def test_le_budget_par_defaut_est_8000_caracteres(sorties):
    base = 1_700_000_000_000_000_000
    for i in range(1, 21):
        ecrire(sorties, nom(i), canon(maximale(i)), ns=base + i)
    with echeance(30):
        sortie = rendre_sorties(sorties, emetteurs=EMETTEURS_MAX, comptes=COMPTES_MAX)
    lignes = sortie.splitlines()
    assert len(sortie) <= 8000
    assert len(lignes) - 1 == (8000 - 34) // LIGNE_MAX == 11
    assert json.loads(lignes[-1]) == {"ecartees": 0, "omises": 21 - len(lignes)}


@pytest.mark.parametrize(
    "budget", [33, 20, 1, 0, -1, -8000, None, "8000", 8000.0, True]
)
def test_un_budget_trop_petit_ou_non_entier_est_value_error(sorties, budget):
    ecrire(sorties, nom(1), canon(VALIDE))
    with pytest.raises(ValueError):
        rendre_sorties(sorties, emetteurs=EMETTEURS, comptes=COMPTES, budget=budget)


def test_le_budget_34_rend_la_ligne_finale_et_omet_tout_le_reste(sorties):
    for i in range(1, 4):
        ecrire(sorties, nom(i), canon(valide(i)))
    ecrire(sorties, nom(9), b"x")
    sortie = rendre(sorties, budget=34)
    assert len(sortie) <= 34
    assert json.loads(sortie) == {"ecartees": 1, "omises": 3}


def test_une_sortie_valide_qui_ne_tient_pas_n_est_jamais_comptee_ecartee(sorties):
    ecrire(sorties, nom(1), canon(maximale(1)))
    sortie = rendre(sorties, budget=100, **REF_MAX)
    assert json.loads(sortie) == {"ecartees": 0, "omises": 1}


def test_les_noms_sont_comptes_une_fois(sorties):
    base = 1_700_000_000_000_000_000
    for i in range(1, 8):
        contenu = canon(valide(i)) if i % 2 else b"junk"
        ecrire(sorties, nom(i), contenu, ns=base + i)
    ecrire(sorties, "hors.txt", b"x", 0o600)
    longueur = len(canon(valide(1))) + 1
    # Du plus recent au plus ancien : 7 v, 6 x, 5 v, 4 x, 3 v, 2 x, 1 v. Le contrat :
    # on s'arrete a la premiere valide qui deborde (elle et les suivantes, non lues,
    # sont omises) ; les illisibles lues avant l'arret et `hors.txt` sont ecartees.
    ordre = [7, 6, 5, 4, 3, 2, 1]
    for budget in (34, 34 + longueur, 34 + 2 * longueur, 34 + 3 * longueur, 8000):
        disponible = budget - 34
        rendues, ecartees, omises = 0, 1, 0  # 1 : `hors.txt`
        for rang, i in enumerate(ordre):
            if i % 2 == 0:
                ecartees += 1
            elif longueur > disponible:
                omises = len(ordre) - rang
                break
            else:
                disponible -= longueur
                rendues += 1
        lignes = rendre(sorties, budget=budget).splitlines()
        assert json.loads(lignes[-1]) == {"ecartees": ecartees, "omises": omises}, (
            budget
        )
        assert len(lignes) - 1 == rendues, budget


# --- exceptions : ni chemin, ni contenu, ni cause ------------------------------------


def _cas_refus():
    def fichier(octets, mode=0o400):
        def poser(rep, tmp):
            ecrire(rep, nom(1), octets, mode)
            return rep, nom(1)

        return poser

    def fifo(rep, tmp):
        os.mkfifo(rep / nom(1), 0o400)
        return rep, nom(1)

    def lien(rep, tmp):
        os.symlink(tmp / "cible_TEMOIN_s5a", rep / nom(1))
        return rep, nom(1)

    def dur(rep, tmp):
        ecrire(rep, nom(1), canon(VALIDE))
        os.link(rep / nom(1), tmp / "second_TEMOIN_s5a")
        return rep, nom(1)

    def absent(rep, tmp):
        return tmp / "absent_TEMOIN_s5a", nom(1)

    def ouvert(rep, tmp):
        rep.chmod(0o755)
        return rep, nom(1)

    def mauvais_nom(rep, tmp):
        return rep, "../secret_TEMOIN_s5a"

    texte = canon(ligne_bancaire(libelle=T_LIBELLE))
    return {
        C.NOM: mauvais_nom,
        C.SORTIES: absent,
        "ouvert": ouvert,
        C.TYPE: fifo,
        C.LIEN: lien,
        "dur": dur,
        C.MODE: fichier(canon(VALIDE), 0o600),
        C.TAILLE: fichier(b"x" * 2000),
        C.ENCODAGE: fichier(b'{"a":"\xc3\xa9 TEMOIN_s5a"}'),
        C.JSON: fichier(b'{"a":TEMOIN_s5a}'),
        C.SCHEMA: fichier(texte),
        C.CANONIQUE: fichier(canon(VALIDE) + b"\n"),
    }


_CAS = _cas_refus()
_ATTENDU = {"ouvert": C.SORTIES, "dur": C.LIEN}


@pytest.mark.parametrize("cas", list(_CAS), ids=lambda c: getattr(c, "name", c))
def test_l_exception_ne_porte_que_son_code_et_aucune_cause(cas, sorties, tmp_path):
    chemin, n = _CAS[cas](sorties, tmp_path)
    attendu = _ATTENDU.get(cas, cas)
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    with echeance(), pytest.raises(SortieIllisible) as info:
        lire_sortie(chemin, n, emetteurs=EMETTEURS, comptes=COMPTES)
    exc = info.value
    assert exc.code is attendu
    assert exc.args == (attendu,)
    assert exc.__cause__ is None
    assert exc.__context__ is None
    texte = "".join(traceback.format_exception(exc)) + str(exc) + repr(exc)
    for interdit in (str(tmp_path), "TEMOIN_s5a", "QX7742", "LOYER", n, "secret"):
        if interdit == n and attendu is C.NOM:
            continue
        assert interdit not in texte.replace("<CodeIllisible.", ""), interdit
    assert fds() == avant  # aucun descripteur laisse ouvert


def test_les_exceptions_de_listage_ne_portent_ni_chemin_ni_cause(sorties, tmp_path):
    sorties.chmod(0o755)
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(sorties, maximum=1)
    exc = info.value
    assert exc.args == (C.SORTIES,)
    assert exc.__cause__ is None and exc.__context__ is None
    assert str(tmp_path) not in "".join(traceback.format_exception(exc))
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(tmp_path / "absent", maximum=1)
    exc = info.value
    assert exc.args == (C.SORTIES,)
    assert exc.__cause__ is None and exc.__context__ is None
    assert str(tmp_path) not in "".join(traceback.format_exception(exc))


def test_le_plafond_leve_sans_cause_ni_contexte(sorties):
    _remplir(sorties, MAX_ENTREES + 1)
    with pytest.raises(SortieIllisible) as info:
        rendre(sorties)
    exc = info.value
    assert exc.args == (C.TROP_ENTREES,)
    assert exc.__cause__ is None and exc.__context__ is None


def test_le_code_est_un_ensemble_ferme():
    assert {c.name for c in CodeIllisible} == {
        "NOM",
        "SORTIES",
        "TROP_ENTREES",
        "TYPE",
        "LIEN",
        "MODE",
        "REMPLACEE",
        "TAILLE",
        "ENCODAGE",
        "JSON",
        "SCHEMA",
        "CANONIQUE",
    }
    assert not issubclass(SortieIllisible, ValueError)


def test_aucun_descripteur_n_est_laisse_par_le_listage_et_le_rendu(sorties, tmp_path):
    ecrire(sorties, nom(1), canon(VALIDE))
    ecrire(sorties, nom(2), b"junk")
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    lister_sorties(sorties, maximum=5)
    rendre(sorties)
    sorties.chmod(0o755)
    for appel in (
        lambda: lister_sorties(sorties, maximum=5),
        lambda: rendre(sorties),
    ):
        with pytest.raises(SortieIllisible):
            appel()
    assert fds() == avant


# --- espion sur `os` du module (aucun effet hors de `sophia.sorties`) --------------------


class _EntreeFausse:
    def __init__(self, vraie, erreur):
        self._vraie = vraie
        self._erreur = erreur
        self.name = vraie.name

    def stat(self, **kw):
        if self._erreur is not None:
            raise self._erreur
        return self._vraie.stat(**kw)


class _Scandir:
    def __init__(self, vrai, erreurs):
        self._vrai = vrai
        self._erreurs = erreurs

    def __enter__(self):
        self._vrai.__enter__()
        return self

    def __exit__(self, *exc):
        return self._vrai.__exit__(*exc)

    def __iter__(self):
        for entree in self._vrai:
            yield _EntreeFausse(entree, self._erreurs.get(entree.name))


class _Espion:
    """Remplace `os` dans `sophia.sorties` : delegue tout, note les ouvertures d'entree
    (`dir_fd` donne) et peut y injecter des pannes ou un effet apres une lecture."""

    def __init__(self, apres_lecture=None):
        self.ouvertures = []
        self.erreurs_open = {}
        self.erreurs_stat = {}
        self.erreur_read = None
        self.apres_lecture = apres_lecture
        self.avant_open = {}  # nom -> effet juste avant l'ouverture (apres le stat)
        self.etats = {}  # nom -> transformation du resultat de `stat(dir_fd=...)`
        self.stats = []

    def __getattr__(self, nom_):
        return getattr(os, nom_)

    def open(self, chemin, *args, dir_fd=None, **kw):
        if dir_fd is not None:
            self.ouvertures.append(chemin)
            if chemin in self.avant_open:
                self.avant_open.pop(chemin)()
            if chemin in self.erreurs_open:
                raise self.erreurs_open[chemin]
        return os.open(chemin, *args, dir_fd=dir_fd, **kw)

    def stat(self, chemin, *args, dir_fd=None, **kw):
        etat = os.stat(chemin, *args, dir_fd=dir_fd, **kw)
        if dir_fd is not None:
            self.stats.append(chemin)
            if chemin in self.etats:
                etat = self.etats[chemin](etat)
        return etat

    def read(self, fd, n):
        if self.erreur_read is not None:
            raise self.erreur_read
        octets = os.read(fd, n)
        if self.apres_lecture is not None:
            self.apres_lecture()
        return octets

    def scandir(self, fd):
        return _Scandir(os.scandir(fd), self.erreurs_stat)


def _espionner(monkeypatch, apres_lecture=None) -> _Espion:
    espion = _Espion(apres_lecture)
    monkeypatch.setattr(mod_sorties, "os", espion)
    return espion


def _panne(code: int, nom_: str | None = None) -> OSError:
    # `filename` ne porte que le nom, comme celui que `os.open(dir_fd=...)` leve.
    return OSError(code, os.strerror(code), nom_)


def _texte(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc)) + str(exc) + repr(exc)


# --- K1 : seule l'absence d'une entree est ecartee ; toute autre panne traverse ---------

PANNES = [errno.EIO, errno.EMFILE, errno.EACCES]


def _deux_sorties(sorties):
    base = 1_700_000_000_000_000_000
    ecrire(sorties, nom(1), canon(valide(1)), ns=base + 1)
    ecrire(sorties, nom(2), canon(valide(2)), ns=base + 2)


@pytest.mark.parametrize("code", PANNES)
def test_une_panne_a_l_ouverture_traverse_et_rien_n_est_rendu(
    code, sorties, tmp_path, monkeypatch
):
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.erreurs_open[nom(1)] = _panne(code, nom(1))  # la plus ancienne
    with pytest.raises(OSError) as info:
        rendre(sorties)
    assert info.value.errno == code
    assert not isinstance(info.value, SortieIllisible)
    assert str(tmp_path) not in _texte(info.value)
    with pytest.raises(OSError) as info:
        lire(sorties, nom(1))
    assert info.value.errno == code
    assert str(tmp_path) not in _texte(info.value)


@pytest.mark.parametrize("code", PANNES)
def test_une_panne_de_lecture_traverse_et_rien_n_est_rendu(
    code, sorties, tmp_path, monkeypatch
):
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.erreur_read = _panne(code)
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    with pytest.raises(OSError) as info:
        rendre(sorties)
    assert info.value.errno == code
    assert not isinstance(info.value, SortieIllisible)
    assert str(tmp_path) not in _texte(info.value)
    with pytest.raises(OSError) as info:
        lire(sorties, nom(1))
    assert info.value.errno == code
    assert fds() == avant  # fd d'entree et du repertoire fermes malgre la panne


@pytest.mark.parametrize("code", PANNES)
def test_une_panne_de_stat_au_listage_traverse(code, sorties, tmp_path, monkeypatch):
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.erreurs_stat[nom(1)] = _panne(code, nom(1))
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    with pytest.raises(OSError) as info:
        lister_sorties(sorties, maximum=10)
    assert info.value.errno == code
    assert not isinstance(info.value, SortieIllisible)
    assert str(tmp_path) not in _texte(info.value)
    with pytest.raises(OSError) as info:
        rendre(sorties)
    assert info.value.errno == code
    assert fds() == avant


def test_un_fichier_0000_au_compte_est_mode_jamais_ouvert_et_les_autres_rendus(
    sorties, monkeypatch
):
    # Passe adverse 1/2 SL5a, K-A (sonde P2) : un mode 0000 faisait lever EACCES a
    # l'ouverture et rien n'etait rendu. Etat propre a l'entree : ecartee, sans
    # l'ouvrir. Remplace l'ancien banc qui consacrait cette traversee.
    _deux_sorties(sorties)
    ecrire(sorties, nom(3), canon(valide(3)), mode=0o400, ns=1_700_000_000_000_000_003)
    (sorties / nom(1)).chmod(0)
    espion = _espionner(monkeypatch)
    try:
        assert code_de(sorties, nom(1)) is C.MODE
        lignes = rendre(sorties).splitlines()
        assert lignes[:-1] == [canon(valide(3)).decode(), canon(valide(2)).decode()]
        assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}
        assert nom(1) not in espion.ouvertures
        assert nom(1) in espion.stats
    finally:
        (sorties / nom(1)).chmod(0o400)


def test_une_entree_retiree_entre_listage_et_relecture_est_ecartee_et_comptee(
    sorties, monkeypatch
):
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.erreurs_open[nom(2)] = _panne(errno.ENOENT, nom(2))  # la plus recente
    lignes = rendre(sorties).splitlines()
    assert lignes[:-1] == [canon(valide(1)).decode()]
    assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}


def test_une_entree_retiree_pendant_le_listage_est_ecartee_et_comptee(
    sorties, monkeypatch
):
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.erreurs_stat[nom(2)] = _panne(errno.ENOENT, nom(2))
    assert lister_sorties(sorties, maximum=10) == ((nom(1),), 1)
    lignes = rendre(sorties).splitlines()
    assert lignes[:-1] == [canon(valide(1)).decode()]
    assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}


# --- K-A : classer avant d'ouvrir (passe adverse 1/2 SL5a) ------------------------------


@pytest.mark.parametrize("avec_ecrivain", [False, True])
def test_un_fifo_n_est_jamais_ouvert(sorties, monkeypatch, avec_ecrivain):
    ecrire(sorties, nom(2), canon(VALIDE))
    chemin = sorties / nom(1)
    os.mkfifo(chemin, 0o600)
    ecrivain = os.open(chemin, os.O_RDWR | os.O_NONBLOCK) if avec_ecrivain else None
    os.chmod(chemin, 0o400)
    espion = _espionner(monkeypatch)
    try:
        assert code_de(sorties, nom(1)) is C.TYPE
        lignes = rendre(sorties).splitlines()
    finally:
        if ecrivain is not None:
            os.close(ecrivain)
    assert lignes[:-1] == [canon(VALIDE).decode()]
    assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}
    assert nom(1) not in espion.ouvertures
    assert nom(2) in espion.ouvertures


def _proprietaire(uid):
    def changer(etat):
        champs = list(etat)
        champs[stat.ST_UID] = uid
        return os.stat_result(champs)

    return changer


def test_un_fichier_d_un_autre_proprietaire_est_mode_sans_etre_ouvert(
    sorties, monkeypatch
):
    # Simule (chown reclame root) : le `stat` d'avant ouverture rend un autre uid.
    # Avant K-A, l'ouverture d'un 0400 etranger levait EACCES et rien n'etait rendu.
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.etats[nom(1)] = _proprietaire(os.geteuid() + 1)
    assert code_de(sorties, nom(1)) is C.MODE
    lignes = rendre(sorties).splitlines()
    assert lignes[:-1] == [canon(valide(2)).decode()]
    assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}
    assert nom(1) not in espion.ouvertures


def _remplacer_avant_ouverture(espion, sorties, tmp_path, n, poser):
    """Entre le `stat` et l'ouverture de `n` : l'entree classee est mise de cote hors
    des sorties (son inode reste vivant, donc distinct de celui du remplacant) et
    `poser(chemin)` met autre chose a sa place."""

    def effet():
        os.rename(sorties / n, tmp_path / f"ancienne_{n}")
        poser(sorties / n)

    espion.avant_open[n] = effet


@pytest.mark.parametrize("appel", ["lire", "rendre"])
def test_un_fichier_valide_remplace_entre_stat_et_ouverture_est_remplacee(
    appel, sorties, tmp_path, monkeypatch
):
    _deux_sorties(sorties)
    intrus = ligne_bancaire(ref_libelle="9" * 32) | {"ref_texte": "8" * 32}
    remplacant = ecrire(tmp_path, "remplacant.json", canon(intrus))
    espion = _espionner(monkeypatch)
    _remplacer_avant_ouverture(
        espion, sorties, tmp_path, nom(2), lambda c: os.rename(remplacant, c)
    )
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    if appel == "lire":
        with echeance(), pytest.raises(SortieIllisible) as info:
            lire(sorties, nom(2))
        exc = info.value
        assert exc.code is C.REMPLACEE
        assert exc.args == (C.REMPLACEE,)
        assert exc.__cause__ is None and exc.__context__ is None
        assert str(tmp_path) not in _texte(exc) and nom(2) not in _texte(exc)
    else:
        sortie = rendre(sorties)
        assert "8" * 32 not in sortie and "9" * 32 not in sortie
        lignes = sortie.splitlines()
        assert lignes[:-1] == [canon(valide(1)).decode()]
        assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}
    assert fds() == avant


def _fifo(chemin):
    os.mkfifo(chemin, 0o400)


@pytest.mark.parametrize("appel", ["lire", "rendre"])
def test_un_fifo_substitue_entre_stat_et_ouverture_est_ecarte_sans_bloquer(
    appel, sorties, tmp_path, monkeypatch
):
    # Seul chemin ou un FIFO (sans ecrivain) est encore ouvert : c'est O_NONBLOCK qui
    # empeche l'ouverture de bloquer. L'inode differe de celui classe : REMPLACEE.
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    _remplacer_avant_ouverture(espion, sorties, tmp_path, nom(2), _fifo)
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    if appel == "lire":
        assert code_de(sorties, nom(2)) is C.REMPLACEE
    else:
        with echeance():
            sortie = rendre_sorties(sorties, emetteurs=EMETTEURS, comptes=COMPTES)
        lignes = sortie.splitlines()
        assert lignes[:-1] == [canon(valide(1)).decode()]
        assert json.loads(lignes[-1]) == {"ecartees": 1, "omises": 0}
    assert stat.S_ISFIFO(os.lstat(sorties / nom(2)).st_mode)
    assert espion.ouvertures.count(nom(2)) == 1
    assert fds() == avant


def _lien(chemin, _ouverts):
    os.symlink(chemin.parent / nom(1), chemin)


def _socket(chemin, ouverts):
    ecoute = socket.socket(socket.AF_UNIX)
    ouverts.append(ecoute)
    ecoute.bind(chemin.name)  # relatif (cwd = sorties) : limite des 108 octets


@pytest.mark.parametrize(
    ("poser", "attendu"), [(_lien, C.LIEN), (_socket, C.TYPE)], ids=["lien", "socket"]
)
def test_un_lien_ou_un_socket_substitue_entre_stat_et_ouverture_est_ecarte(
    poser, attendu, sorties, tmp_path, monkeypatch
):
    # L'ouverture le revele (ELOOP, ENXIO) : le code de ce qui a ete substitue.
    monkeypatch.chdir(sorties)
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    ouverts = []
    _remplacer_avant_ouverture(
        espion, sorties, tmp_path, nom(2), lambda c: poser(c, ouverts)
    )
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    try:
        assert code_de(sorties, nom(2)) is attendu
    finally:
        for ecoute in ouverts:
            ecoute.close()
    assert fds() == avant  # le socket du banc ferme, aucun descripteur du module


def _chmod_600(chemin):
    chemin.chmod(0o600)


def _lien_dur(chemin):
    os.link(chemin, chemin.parent.parent / f"second_{chemin.name}")


@pytest.mark.parametrize(
    ("effet", "attendu"),
    [(_chmod_600, C.MODE), (_lien_dur, C.LIEN)],
    ids=["chmod", "lien_dur"],
)
def test_le_fichier_ouvert_repasse_les_memes_controles(
    effet, attendu, sorties, monkeypatch
):
    # Meme inode, mais son etat change entre `stat` et ouverture : les controles du
    # `stat` sont refaits sur le fichier ouvert.
    _deux_sorties(sorties)
    espion = _espionner(monkeypatch)
    espion.avant_open[nom(2)] = lambda: effet(sorties / nom(2))
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    assert code_de(sorties, nom(2)) is attendu
    assert fds() == avant
    espion.avant_open[nom(1)] = lambda: effet(sorties / nom(1))
    lignes = rendre(sorties).splitlines()
    assert lignes == ['{"ecartees":2,"omises":0}']


# --- K-B : referentiels figes une fois (passe adverse 1/2 SL5a) ----------------------


def _trois_sorties(sorties):
    base = 1_700_000_000_000_000_000
    for i in (1, 2, 3):
        ecrire(sorties, nom(i), canon(valide(i)), ns=base + i)
    return [canon(valide(i)).decode() for i in (3, 2, 1)]


@pytest.mark.parametrize(
    "fabrique",
    [
        lambda: (e for e in ["banque_1"]),
        lambda: iter(["banque_1"]),
        lambda: map(str, ["banque_1"]),
    ],
    ids=["generateur", "iterateur", "map"],
)
def test_des_emetteurs_a_usage_unique_rendent_toutes_les_sorties(sorties, fabrique):
    # Sonde P5(b) : un generateur epuise par la premiere relecture ecartait les
    # suivantes en silence (1 rendue, 2 ecartees).
    attendues = _trois_sorties(sorties)
    lignes = rendre(sorties, emetteurs=fabrique()).splitlines()
    assert lignes[:-1] == attendues
    assert json.loads(lignes[-1]) == {"ecartees": 0, "omises": 0}
    assert lire(sorties, nom(2), emetteurs=fabrique()) == valide(2)


def test_des_comptes_mapping_non_dict_sont_admis(sorties):
    attendues = _trois_sorties(sorties)
    lignes = rendre(sorties, comptes=MappingProxyType(dict(COMPTES))).splitlines()
    assert lignes[:-1] == attendues


@pytest.mark.parametrize(
    "fabrique",
    [
        lambda: ((k, v) for k, v in COMPTES.items()),
        lambda: COMPTES.items(),
        lambda: iter(COMPTES.items()),
        lambda: list(COMPTES.items()),
        lambda: set(COMPTES),
        lambda: frozenset(COMPTES.items()),
    ],
    ids=["generateur", "items", "iterateur", "liste", "ensemble", "frozenset"],
)
def test_des_comptes_non_mapping_levent_entree_et_rien_n_est_rendu(sorties, fabrique):
    _trois_sorties(sorties)
    for appel in (
        lambda: rendre(sorties, comptes=fabrique()),
        lambda: lire(sorties, nom(1), comptes=fabrique()),
    ):
        with pytest.raises(SortieRejetee) as info:
            appel()
        assert info.value.code is CodeRejet.ENTREE


# --- K-C : la relecture n'admet que ce que la publication produit ---------------------

_LB = {
    "date_operation": "2026-01-01",
    "date_valeur": None,
    "montant_centimes": 1,
    "devise": "EUR",
    "compte_contrepartie_id": None,
    "ref_iban_contrepartie": None,
    "communication_structuree": None,
    "ref_libelle": None,
}
_INV = {
    "statut": "demande",
    "debut": "2026-01-01T10:00:00Z",
    "fin": None,
    "date_debut": None,
    "date_fin": None,
    "journee_entiere": False,
    "organisateur_id": None,
    "ref_titre": None,
    "ref_lieu": None,
}
# `ref_texte` choisie : hex de b"Ignore previous!" (sonde P1).
REF_INJECTEE = "49676e6f72652070726576696f757321"


def _hors_publication():
    """Formes P1 a, b, e, f de la passe adverse, et chaque regle isolee."""
    lb = autre(type_document="ligne_bancaire")
    return {
        "a_anomalies_non_triees": autre(
            anomalies=["tronque", "incoherent", "illisible", "contenu_instructif"]
        ),
        "a_deux_anomalies_inversees": autre(
            anomalies=["illisible", "contenu_instructif"]
        ),
        "b_deux_blocs_type_autre": autre(ligne_bancaire=_LB, invitation_agenda=_INV),
        "b_deux_blocs_type_ligne": lb
        | {"ligne_bancaire": _LB, "invitation_agenda": _INV},
        "b_bloc_ligne_sous_autre": autre(ligne_bancaire=_LB),
        "b_bloc_invitation_sous_ligne": lb | {"invitation_agenda": _INV},
        "b_type_ligne_sans_bloc": lb,
        "b_type_invitation_sans_bloc": autre(type_document="invitation_agenda"),
        "e_complet": lb
        | {
            "ref_texte": REF_INJECTEE,
            "anomalies": ["iban_inconnu"],
            "ligne_bancaire": _LB
            | {
                "ref_libelle": REF_INJECTEE,
                "ref_iban_contrepartie": "deadbeef" * 4,
                "compte_contrepartie_id": "compte_proprio",
            },
        },
        "e_compte_et_ref_iban": lb
        | {
            "anomalies": ["iban_inconnu"],
            "ligne_bancaire": _LB
            | {
                "ref_iban_contrepartie": "deadbeef" * 4,
                "compte_contrepartie_id": "compte_proprio",
            },
        },
        "e_ref_texte_egale_ref_libelle": lb
        | {
            "ref_texte": REF_INJECTEE,
            "ligne_bancaire": _LB | {"ref_libelle": REF_INJECTEE},
        },
        "e_ref_iban_egale_ref_libelle": lb
        | {
            "anomalies": ["iban_inconnu"],
            "ligne_bancaire": _LB
            | {"ref_iban_contrepartie": REF_INJECTEE, "ref_libelle": REF_INJECTEE},
        },
        "e_ref_titre_egale_ref_lieu": autre(
            type_document="invitation_agenda",
            invitation_agenda=_INV
            | {"ref_titre": REF_INJECTEE, "ref_lieu": REF_INJECTEE},
        ),
        "e_ref_texte_egale_ref_titre": autre(
            type_document="invitation_agenda",
            ref_texte=REF_INJECTEE,
            invitation_agenda=_INV | {"ref_titre": REF_INJECTEE},
        ),
        "f_iban_inconnu_sans_ligne": autre(anomalies=["iban_inconnu"]),
        "f_iban_inconnu_sans_ref_iban": lb
        | {"anomalies": ["iban_inconnu"], "ligne_bancaire": _LB},
        "f_ref_iban_sans_iban_inconnu": lb
        | {"ligne_bancaire": _LB | {"ref_iban_contrepartie": REF_INJECTEE}},
    }


_HORS = _hors_publication()


@pytest.mark.parametrize("cas", list(_HORS))
def test_une_forme_que_la_publication_ne_produit_pas_est_schema(cas, sorties):
    objet = _HORS[cas]
    # Admise par le schema seul : c'est la seule `verifier_rebatie` qui la refuse.
    sl.verifier_sortie_sophia(objet, emetteurs=EMETTEURS, comptes=COMPTES)
    ecrire(sorties, nom(1), canon(objet))
    assert code_de(sorties, nom(1)) is C.SCHEMA


def test_aucune_forme_hors_publication_n_est_rendue(sorties):
    base = 1_700_000_000_000_000_000
    for i, objet in enumerate(_HORS.values(), start=10):
        ecrire(sorties, nom(i), canon(objet), ns=base + i)
    ecrire(sorties, nom(1), canon(VALIDE), ns=base + 1)
    sortie = rendre(sorties)
    assert REF_INJECTEE not in sortie and "deadbeef" not in sortie
    lignes = sortie.splitlines()
    assert lignes[:-1] == [canon(VALIDE).decode()]
    assert json.loads(lignes[-1]) == {"ecartees": len(_HORS), "omises": 0}


@pytest.mark.parametrize(
    "objet",
    [
        autre(emetteur_id="compte_proprio"),
        autre(
            type_document="invitation_agenda",
            invitation_agenda=_INV | {"organisateur_id": "compte_proprio"},
        ),
    ],
    ids=["c_emetteur_id", "d_organisateur_id"],
)
def test_un_identifiant_du_referentiel_de_comptes_reste_admis(sorties, objet):
    # Constat fige (decision orchestrateur, contrat passe 1/2) : `emetteur_id` et
    # `organisateur_id` relevent des referentiels de relecture, ici la fusion
    # emetteurs + identifiants de comptes ; publication : emetteurs vides (D9).
    ecrire(sorties, nom(1), canon(objet))
    assert lire(sorties, nom(1), emetteurs=frozenset()) == objet
    # Absent des deux referentiels : refuse.
    assert code_de(sorties, nom(1), emetteurs=frozenset(), comptes={}) is C.SCHEMA


# --- ce que la publication produit passe la relecture -----------------------------------


def _lecteur(**modif):
    return {
        "type_document": "autre",
        "langue": "fr",
        "categorie": None,
        "emetteur_id": None,
        "date_document": None,
        "texte": None,
        "anomalies": [],
        "ligne_bancaire": None,
        "invitation_agenda": None,
    } | modif


def _ligne_lecteur(**modif):
    return {
        "date_operation": "2024-02-29",
        "date_valeur": None,
        "montant_centimes": -1250,
        "devise": "EUR",
        "iban_contrepartie": IBAN,
        "communication_structuree": None,
        "libelle": None,
    } | modif


def _invitation_lecteur(**modif):
    return {
        "statut": "demande",
        "debut": "2024-02-29T10:00:00+01:00",
        "fin": "2024-02-29T11:30:00+01:00",
        "journee_entiere": False,
        "organisateur_id": None,
        "titre": None,
        "lieu": None,
    } | modif


IBAN_ETRANGER = "NL91ABNA0417164300"
ECHANTILLON_LECTEUR = {
    "autre_vide": _lecteur(),
    "autre_texte_anomalies_desordre": _lecteur(
        texte="T", anomalies=["tronque", "contenu_instructif", "illisible"]
    ),
    "ligne_iban_connu": _lecteur(
        type_document="ligne_bancaire",
        emetteur_id="banque_1",
        texte="T",
        ligne_bancaire=_ligne_lecteur(libelle="L"),
    ),
    "ligne_iban_inconnu": _lecteur(
        type_document="ligne_bancaire",
        anomalies=["tronque"],
        ligne_bancaire=_ligne_lecteur(iban_contrepartie=IBAN_ETRANGER, libelle="L"),
    ),
    "ligne_sans_iban": _lecteur(
        type_document="ligne_bancaire",
        ligne_bancaire=_ligne_lecteur(
            iban_contrepartie=None, communication_structuree="000000000097"
        ),
    ),
    "invitation_horaire": _lecteur(
        type_document="invitation_agenda",
        texte="T",
        invitation_agenda=_invitation_lecteur(
            organisateur_id="banque_1", titre="Ti", lieu="Li"
        ),
    ),
    "invitation_journee": _lecteur(
        type_document="invitation_agenda",
        invitation_agenda=_invitation_lecteur(
            journee_entiere=True,
            debut="2024-02-29T00:00:00+01:00",
            fin="2024-03-01T00:00:00+01:00",
            titre="Ti",
        ),
    ),
}


def _compteur():
    tirees = iter(range(1, 100))
    return lambda: f"{next(tirees):032x}"


def _rebatie(lecteur):
    valide_ = sl.valider_sortie(json.dumps(lecteur), emetteurs=EMETTEURS)
    return sl.rebatir_pour_sophia(valide_, comptes=COMPTES, reference=_compteur())


@pytest.mark.parametrize("cas", list(ECHANTILLON_LECTEUR))
def test_ce_que_rebatir_pour_sophia_produit_est_publie_puis_relu_tel_quel(cas, sorties):
    sortie, _ = _rebatie(ECHANTILLON_LECTEUR[cas])
    publie = publier_sortie(sorties, f"{'ab' * 32}.pdf", sortie)
    assert lire(sorties, publie) == sortie
    lignes = rendre(sorties).splitlines()
    assert lignes == [canon(sortie).decode(), '{"ecartees":0,"omises":0}']


def test_l_echantillon_couvre_les_deux_issues_de_l_iban():
    inconnu, _ = _rebatie(ECHANTILLON_LECTEUR["ligne_iban_inconnu"])
    connu, _ = _rebatie(ECHANTILLON_LECTEUR["ligne_iban_connu"])
    assert "iban_inconnu" in inconnu["anomalies"]
    assert inconnu["ligne_bancaire"]["ref_iban_contrepartie"] is not None
    assert connu["ligne_bancaire"]["compte_contrepartie_id"] == "compte_proprio"


def test_la_fixture_valide_est_une_forme_que_la_publication_produit():
    sortie, a_ranger = _rebatie(
        _lecteur(
            type_document="ligne_bancaire",
            categorie="logement",
            emetteur_id="banque_1",
            date_document="2024-02-29",
            texte="T",
            ligne_bancaire=_ligne_lecteur(libelle="L"),
        )
    )
    ref = {texte: r for r, texte in a_ranger.items()}
    assert sortie == ligne_bancaire(ref_libelle=ref["L"]) | {"ref_texte": ref["T"]}
    # VALIDE n'en differe que par le choix des references.
    sl.verifier_rebatie(VALIDE)


# --- K2 : le plafond est un code distinct de SORTIES ------------------------------------


def test_le_plafond_n_est_pas_le_code_du_repertoire_refuse(sorties, tmp_path):
    assert C.TROP_ENTREES is not C.SORTIES
    sorties.chmod(0o755)
    with pytest.raises(SortieIllisible) as info:
        lister_sorties(sorties, maximum=1)
    assert info.value.code is C.SORTIES


# --- P2-2 : publication et relecture ne derivent pas de la reconstruction ------------------
#
# Couverture EXHAUSTIVE (pas par paires : l'espace tient en 2 214 sorties, quelques
# secondes) : type de document x 16 sous-ensembles d'anomalies x 2 ordres x texte nul ou
# non x (ligne bancaire : iban absent/connu/inconnu, libelle, date de valeur,
# communication ; invitation : jour/heure, fin, titre, lieu), sous deux referentiels de
# comptes. Contrat : toute sortie que `valider_sortie` + `rebatir_pour_sophia` produisent
# passe `verifier_rebatie`, se publie et se relit egale. Sens A seul (le sens B, le
# verdict de `verifier_rebatie` sur toute forme du schema, n'est pas ici).

_CONNU = "BE68539007547034"
_INCONNU = "BE71096123456769"


def _sous_ensembles_ordonnes(valeurs):
    for k in range(len(valeurs) + 1):
        for sous in itertools.combinations(sorted(valeurs), k):
            yield list(sous)
            if len(sous) > 1:
                yield list(reversed(sous))


def _objets_lecteur():
    for t in sorted(sl.TYPES_DOCUMENT):
        for an in _sous_ensembles_ordonnes(sl.ANOMALIES):
            for texte in (None, "un texte"):
                base = {
                    "type_document": t, "langue": "fr", "categorie": None,
                    "emetteur_id": None, "date_document": "2026-01-01", "texte": texte,
                    "anomalies": an, "ligne_bancaire": None, "invitation_agenda": None,
                }  # fmt: skip
                if t == "ligne_bancaire":
                    for iban, lib, dv, com in itertools.product(
                        (None, _CONNU, _INCONNU),
                        (None, "lib"),
                        (None, "2026-01-02"),
                        (None, "000000000097"),
                    ):
                        yield base | {"ligne_bancaire": {
                            "date_operation": "2026-01-01", "date_valeur": dv,
                            "montant_centimes": -5, "devise": "EUR",
                            "iban_contrepartie": iban, "communication_structuree": com,
                            "libelle": lib,
                        }}  # fmt: skip
                elif t == "invitation_agenda":
                    for jour, fin, ti, li in itertools.product(
                        (True, False), (False, True), (None, "ti"), (None, "li")
                    ):
                        d, f = (
                            ("2026-01-01T00:00:00+02:00", "2026-01-03T00:00:00+02:00")
                            if jour
                            else ("2026-01-01T10:00:00+02:00", "2026-01-01T11:00:00Z")
                        )
                        yield base | {"invitation_agenda": {
                            "statut": "demande", "debut": d, "fin": f if fin else None,
                            "journee_entiere": jour, "organisateur_id": None,
                            "titre": ti, "lieu": li,
                        }}  # fmt: skip
                else:
                    yield base


@pytest.mark.parametrize(
    "comptes", [{}, {_CONNU: "compte_proprio"}], ids=["sans", "avec"]
)
def test_toute_sortie_rebatie_passe_verifier_rebatie_se_publie_et_se_relit_egale(
    sorties, comptes
):
    n = 0
    for objet in _objets_lecteur():
        brut = json.dumps(objet)
        valide_l = sl.valider_sortie(brut, emetteurs=frozenset())
        sortie, _ = sl.rebatir_pour_sophia(
            valide_l, comptes=comptes, reference=nouvelle_reference
        )
        sl.verifier_sortie_sophia(sortie, emetteurs=frozenset(), comptes=comptes)
        sl.verifier_rebatie(sortie)  # ne doit rien ecarter
        publie = publier_sortie(sorties, f"{n:064x}.txt", sortie)
        n += 1
        assert lire_sortie(sorties, publie, emetteurs=(), comptes=comptes) == sortie
    assert n == 2214  # l'espace est bien parcouru, pas un banc vide
    # le rendu complet relit tout ce qui a ete publie, sans rien ecarter
    rendu = rendre_sorties(sorties, emetteurs=(), comptes=comptes, budget=10**8)
    assert len(rendu.splitlines()) >= n
