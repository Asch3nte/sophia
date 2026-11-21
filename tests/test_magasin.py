"""Magasin des textes du Lecteur (contrat V0-2b2a, C3 et C6) et `ranger_sortie`.

Tout se passe sous `tmp_path` : aucun banc ne touche le repertoire personnel.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import ast
import errno
import gc
import json
import os
import stat
import traceback
from collections.abc import Mapping
from pathlib import Path

import pytest
from aide_echeance import echeance

from sophia import magasin as mg
from sophia import sortie_lecteur as sl
from sophia.magasin import MagasinRefuse, lire, nouvelle_reference, ranger
from sophia.sortie_lecteur import SortieRejetee

TEMOIN = "TEMOIN_m4G9qz"
IBAN = "BE68539007547034"
IBAN_INCONNU = "NL91ABNA0417164300"
EMETTEURS = frozenset({"banque_1"})
COMPTES = {IBAN: "compte_proprio"}
T_TEXTE = "Facture QX7741 du fournisseur"
T_LIBELLE = "LOYER QX7742"
DOCUMENT_TXT = f"Releve\n{T_TEXTE}\n{T_LIBELLE} {IBAN_INCONNU}\n".encode()
PDF = b"%PDF-1.4\n" + b"\x00" * 16
REFUS = (MagasinRefuse, OSError)


def ligne(**modif):
    bloc = {
        "date_operation": "2024-02-29",
        "date_valeur": None,
        "montant_centimes": -1250,
        "devise": "EUR",
        "iban_contrepartie": IBAN_INCONNU,
        "communication_structuree": None,
        "libelle": T_LIBELLE,
    }
    return {
        "type_document": "ligne_bancaire",
        "langue": "fr",
        "categorie": None,
        "emetteur_id": None,
        "date_document": None,
        "texte": T_TEXTE,
        "anomalies": [],
        "ligne_bancaire": {**bloc, **modif},
        "invitation_agenda": None,
    }


def j(d):
    return json.dumps(d)


def contenu(repertoire: Path) -> set[str]:
    return set(os.listdir(repertoire))


def sans_temoin(exc: BaseException, *temoins: str) -> None:
    """Ni l'exception ni sa chaine ne citent un temoin."""
    texte = "".join(traceback.format_exception(exc))
    courant, vus = exc, set()
    while courant is not None and id(courant) not in vus:
        vus.add(id(courant))
        texte += str(courant) + repr(courant) + repr(courant.args)
        courant = courant.__cause__ or courant.__context__
    for temoin in temoins:
        assert temoin not in texte


@pytest.fixture
def mag(tmp_path):
    repertoire = tmp_path / "magasin"
    repertoire.mkdir()
    repertoire.chmod(0o700)
    return repertoire


def refs(n):
    return [nouvelle_reference() for _ in range(n)]


# --- references -------------------------------------------------------------


def test_une_reference_neuve_suit_la_grammaire_et_ne_se_repete_pas():
    tirees = refs(2000)
    assert len(set(tirees)) == len(tirees)
    for ref in tirees:
        assert sl.REFERENCE.motif.fullmatch(ref), ref


# --- C3 : ranger et lire ----------------------------------------------------


def test_un_texte_range_se_relit_a_l_identique(mag):
    textes = dict(zip(refs(4), ["a", "Réunion à Liège", "Fête 😀", "x" * sl.TEXTE_MAX]))
    ranger(mag, textes)
    assert contenu(mag) == set(textes)
    for ref, texte in textes.items():
        assert lire(mag, ref) == texte


def test_ranger_rien_n_ecrit_rien(mag):
    ranger(mag, {})
    assert contenu(mag) == set()


def test_chaque_fichier_est_regulier_en_0400_au_compte_courant(mag):
    textes = dict(zip(refs(3), ["un", "deux", "trois"]))
    ranger(mag, textes)
    for ref in textes:
        etat = os.lstat(mag / ref)
        assert stat.S_ISREG(etat.st_mode), ref
        assert stat.S_IMODE(etat.st_mode) == 0o400, oct(etat.st_mode)
        assert etat.st_uid == os.geteuid()
        assert etat.st_nlink == 1


def test_un_texte_est_ecrit_en_utf8(mag):
    (ref,) = refs(1)
    ranger(mag, {ref: "Réunion"})
    assert (mag / ref).read_bytes() == "Réunion".encode()


def test_une_collision_de_reference_est_refusee_sans_ecraser(mag):
    (ref,) = refs(1)
    ranger(mag, {ref: "premier"})
    with pytest.raises(MagasinRefuse) as info:
        ranger(mag, {ref: TEMOIN})
    assert lire(mag, ref) == "premier"
    assert (mag / ref).read_bytes() == b"premier"
    sans_temoin(info.value, TEMOIN, str(mag))


def test_une_collision_avec_un_fichier_etranger_le_laisse_intact(mag):
    (ref,) = refs(1)
    etranger = mag / ref
    etranger.write_bytes(b"etranger")
    etranger.chmod(0o600)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {ref: "nouveau"})
    assert etranger.read_bytes() == b"etranger"
    assert stat.S_IMODE(etranger.stat().st_mode) == 0o600


def test_une_collision_avec_un_lien_ne_suit_pas_le_lien(mag, tmp_path):
    cible = tmp_path / "cible"
    cible.write_bytes(b"cible")
    (ref,) = refs(1)
    (mag / ref).symlink_to(cible)
    with pytest.raises(REFUS):
        ranger(mag, {ref: "nouveau"})
    assert cible.read_bytes() == b"cible"
    assert (mag / ref).is_symlink()


def test_une_collision_au_deuxieme_texte_leve_et_preserve_l_existant(mag):
    premier, second, troisieme = refs(3)
    (mag / second).write_bytes(b"existant")
    with pytest.raises(MagasinRefuse):
        ranger(mag, {premier: "a", second: "b", troisieme: "c"})
    assert (mag / second).read_bytes() == b"existant"


NOMS_HORS_GRAMMAIRE = {
    "parent": "../x",
    "parent_profond": "../" * 4 + "etc/passwd",
    "absolu": "/etc/passwd",
    "majuscules": "AB" * 16,
    "court": "ab" * 15,
    "long": "ab" * 17,
    "empreinte_64": "ab" * 32,
    "saut_final": "ab" * 16 + "\n",
    "point": ".",
    "vide": "",
    "chiffres_unicode": "٠" * 32,
    "separateur": "ab" * 8 + "/" + "ab" * 7 + "a",
}


@pytest.mark.parametrize("nom", list(NOMS_HORS_GRAMMAIRE.values()),
                         ids=list(NOMS_HORS_GRAMMAIRE))  # fmt: skip
def test_ranger_refuse_un_nom_hors_grammaire_avant_toute_ecriture(mag, nom):
    (bonne,) = refs(1)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {bonne: "a", nom: "b"})
    assert contenu(mag) == set()
    assert contenu(mag.parent) == {"magasin"}


@pytest.mark.parametrize("cle", [5, None, b"ab" * 16], ids=["int", "none", "bytes"])
def test_ranger_refuse_une_cle_non_texte_avant_toute_ecriture(mag, cle):
    (bonne,) = refs(1)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {bonne: "a", cle: "b"})
    assert contenu(mag) == set()


@pytest.mark.parametrize(
    "texte",
    [5, None, b"octets", "\ud800", "a" * (mg.TAILLE_MAX_TEXTE + 1)],
    ids=["int", "none", "bytes", "substitut", "trop_long"],
)
def test_ranger_refuse_un_texte_inadmissible_avant_toute_ecriture(mag, texte):
    (bonne, autre) = refs(2)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {bonne: "a", autre: texte})
    assert contenu(mag) == set()


def test_un_texte_a_la_borne_du_magasin_est_range(mag):
    (ref,) = refs(1)
    ranger(mag, {ref: "a" * sl.TEXTE_MAX})
    assert lire(mag, ref) == "a" * sl.TEXTE_MAX


def test_un_texte_au_dela_de_la_borne_de_texte_borne_est_refuse(mag):
    (ref,) = refs(1)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {ref: "a" * (sl.TEXTE_MAX + 1)})
    assert contenu(mag) == set()


# R3 : meme refus que le schema (TexteBorne), rien n'est ecrit.
TEXTES_REFUSES = {
    "vide": "",
    "nul": "a\x00b",
    "saut_de_ligne": "a\nb",
    "tabulation": "a\tb",
    "del": "a\x7fb",
    "c1": "a\x85b",
    "zl": "a\u2028b",
    "zp": "a\u2029b",
}


@pytest.mark.parametrize("texte", list(TEXTES_REFUSES.values()),
                         ids=list(TEXTES_REFUSES))  # fmt: skip
def test_ranger_refuse_comme_le_schema_texte_vide_controle_zl_zp(mag, texte):
    (bonne, autre) = refs(2)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {bonne: "a", autre: texte})
    assert contenu(mag) == set()


@pytest.mark.parametrize("texte", list(TEXTES_REFUSES.values()),
                         ids=list(TEXTES_REFUSES))  # fmt: skip
def test_le_schema_refuse_aussi_ce_que_ranger_refuse(texte):
    d = ligne()
    d["texte"] = texte
    with pytest.raises(SortieRejetee):
        sl.valider_sortie(j(d))


@pytest.mark.parametrize("textes", [[("ab" * 16, "a")], "texte", None, 5])
def test_ranger_refuse_ce_qui_n_est_pas_une_table(mag, textes):
    with pytest.raises(MagasinRefuse):
        ranger(mag, textes)
    assert contenu(mag) == set()


@pytest.mark.parametrize("nom", list(NOMS_HORS_GRAMMAIRE.values()),
                         ids=list(NOMS_HORS_GRAMMAIRE))  # fmt: skip
def test_lire_refuse_un_nom_hors_grammaire_avant_tout_acces(mag, monkeypatch, nom):
    def interdit(*args, **kwargs):
        raise AssertionError("acces au systeme de fichiers avant la grammaire")

    # Le leurre ne vit que le temps de l'appel : pytest lui-meme se sert de `os`.
    with monkeypatch.context() as leurre:
        for appel in ("open", "stat", "lstat", "listdir", "scandir", "access"):
            leurre.setattr(os, appel, interdit)
        try:
            lire(mag, nom)
        except MagasinRefuse:
            refuse = True
        else:
            refuse = False
    assert refuse


@pytest.mark.parametrize("nom", [5, None, b"ab" * 16], ids=["int", "none", "bytes"])
def test_lire_refuse_une_reference_non_texte(mag, nom):
    with pytest.raises(MagasinRefuse):
        lire(mag, nom)


def test_lire_ne_sort_pas_du_magasin_par_un_nom_relatif(tmp_path, mag):
    (tmp_path / "x").write_text(TEMOIN)
    with pytest.raises(MagasinRefuse) as info:
        lire(mag, "../x")
    sans_temoin(info.value, TEMOIN)


def test_lire_refuse_un_lien_pose_a_la_place_d_un_fichier(mag, tmp_path):
    cible = tmp_path / "cible"
    cible.write_text(TEMOIN)
    cible.chmod(0o400)
    (ref,) = refs(1)
    (mag / ref).symlink_to(cible)
    with pytest.raises(REFUS) as info:
        lire(mag, ref)
    sans_temoin(info.value, TEMOIN)


def test_lire_refuse_un_lien_vers_un_autre_texte_du_magasin(mag):
    vrai, faux = refs(2)
    ranger(mag, {vrai: TEMOIN})
    (mag / faux).symlink_to(vrai)
    with pytest.raises(REFUS):
        lire(mag, faux)


def test_lire_refuse_un_repertoire_a_la_place_d_un_fichier(mag):
    (ref,) = refs(1)
    (mag / ref).mkdir()
    with pytest.raises(REFUS):
        lire(mag, ref)


def test_lire_une_reference_absente_leve(mag):
    (ref,) = refs(1)
    with pytest.raises(REFUS):
        lire(mag, ref)


def test_lire_refuse_un_fichier_au_dela_de_la_borne(mag):
    juste, trop = refs(2)
    (mag / juste).write_bytes(b"a" * mg.TAILLE_MAX_TEXTE)
    (mag / trop).write_bytes(b"a" * (mg.TAILLE_MAX_TEXTE + 1))
    assert lire(mag, juste) == "a" * mg.TAILLE_MAX_TEXTE
    with pytest.raises(MagasinRefuse):
        lire(mag, trop)


def test_lire_refuse_un_fichier_qui_n_est_pas_de_l_utf8(mag):
    (ref,) = refs(1)
    (mag / ref).write_bytes(b"abc\xff")
    with pytest.raises(MagasinRefuse):
        lire(mag, ref)


# --- C3 : le repertoire du magasin ------------------------------------------


def _lien(mag, ailleurs):
    mag.rmdir()
    mag.symlink_to(ailleurs)


def _absent(mag, ailleurs):
    mag.rmdir()


def _fichier(mag, ailleurs):
    mag.rmdir()
    mag.write_bytes(b"")


def _mode(mode):
    def fabrique(mag, ailleurs):
        mag.chmod(mode)

    return fabrique


MAUVAIS_MAGASINS = {
    "lien": _lien,
    "absent": _absent,
    "fichier": _fichier,
    **{
        f"mode_{m:o}": _mode(m)
        for m in (0o750, 0o770, 0o705, 0o701, 0o710, 0o777, 0o755, 0o702, 0o720)
    },
}


@pytest.fixture
def ailleurs(tmp_path):
    repertoire = tmp_path / "ailleurs"
    repertoire.mkdir()
    repertoire.chmod(0o700)
    return repertoire


@pytest.mark.parametrize("cas", MAUVAIS_MAGASINS)
def test_ranger_refuse_un_magasin_non_conforme_sans_rien_ecrire(mag, ailleurs, cas):
    MAUVAIS_MAGASINS[cas](mag, ailleurs)
    (ref,) = refs(1)
    with pytest.raises(REFUS):
        ranger(mag, {ref: TEMOIN})
    assert contenu(ailleurs) == set()
    if mag.is_dir() and not mag.is_symlink():
        assert contenu(mag) == set()


@pytest.mark.parametrize("cas", MAUVAIS_MAGASINS)
def test_lire_refuse_un_magasin_non_conforme(mag, ailleurs, cas):
    (ref,) = refs(1)
    (ailleurs / ref).write_text(TEMOIN)
    MAUVAIS_MAGASINS[cas](mag, ailleurs)
    if cas.startswith("mode_"):
        mag.chmod(0o700)
        (mag / ref).write_text(TEMOIN)
        MAUVAIS_MAGASINS[cas](mag, ailleurs)
    with pytest.raises(REFUS) as info:
        lire(mag, ref)
    sans_temoin(info.value, TEMOIN)


def test_un_magasin_d_un_autre_compte_est_refuse(mag, monkeypatch):
    """Le proprietaire se juge contre le compte courant ; on deplace le compte."""
    (ref,) = refs(1)
    ranger(mag, {ref: "a"})
    autre = os.geteuid() + 1
    monkeypatch.setattr(os, "geteuid", lambda: autre)
    (neuve,) = refs(1)
    with pytest.raises(MagasinRefuse):
        ranger(mag, {neuve: "b"})
    with pytest.raises(MagasinRefuse):
        lire(mag, ref)
    monkeypatch.undo()
    assert contenu(mag) == {ref}


def test_un_refus_du_magasin_ne_porte_ni_texte_ni_chemin(tmp_path):
    mag = tmp_path / f"magasin_{TEMOIN}"
    mag.mkdir()
    mag.chmod(0o755)
    (ref,) = refs(1)
    secret = "secret " + "QX9"  # en deux morceaux : la trace cite la source
    with pytest.raises(MagasinRefuse) as info:
        ranger(mag, {ref: secret})
    sans_temoin(info.value, TEMOIN, secret)


# --- C3 : durabilite --------------------------------------------------------


def _tracer_fsync(monkeypatch, echec_au=None):
    vus = []
    vrai = os.fsync

    def fsync(descripteur):
        vus.append(stat.S_IFMT(os.fstat(descripteur).st_mode))
        if echec_au is not None and len(vus) == echec_au:
            raise OSError(5, "fsync simule")
        return vrai(descripteur)

    monkeypatch.setattr(os, "fsync", fsync)
    return vus


def test_chaque_fichier_puis_le_repertoire_sont_rendus_durables(mag, monkeypatch):
    vus = _tracer_fsync(monkeypatch)
    ranger(mag, dict(zip(refs(2), ["a", "b"])))
    assert vus.count(stat.S_IFREG) >= 2
    assert vus[-1] == stat.S_IFDIR


def test_un_fsync_en_echec_remonte(mag, monkeypatch):
    _tracer_fsync(monkeypatch, echec_au=2)
    with pytest.raises(OSError):
        ranger(mag, dict(zip(refs(3), ["a", "b", "c"])))


# --- R1 : orphelins signales -------------------------------------------------


def test_un_retrait_en_echec_designe_les_orphelins_sans_texte(mag, monkeypatch):
    premier, second = refs(2)
    _tracer_fsync(monkeypatch, echec_au=3)  # 2 fichiers, puis le repertoire
    vrai = os.unlink

    def unlink(chemin, *a, **kw):
        if chemin == premier:
            raise OSError(13, "retrait simule")
        return vrai(chemin, *a, **kw)

    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(OSError) as info:
        ranger(mag, {premier: TEMOIN + " un", second: TEMOIN + " deux"})
    assert tuple(info.value.non_retires) == (premier,)
    assert contenu(mag) == {premier}
    sans_temoin(info.value, TEMOIN)


def test_un_echec_au_deuxieme_texte_dont_le_retrait_reussit_ne_laisse_rien(
    mag, monkeypatch
):
    premier, second, troisieme = refs(3)
    (mag / second).write_bytes(b"existant")
    with pytest.raises(MagasinRefuse) as info:
        ranger(mag, {premier: TEMOIN, second: "b", troisieme: "c"})
    assert tuple(info.value.non_retires) == ()
    assert contenu(mag) == {second}
    sans_temoin(info.value, TEMOIN)


def test_un_echec_de_fsync_dont_le_retrait_reussit_vide_le_repertoire(mag, monkeypatch):
    _tracer_fsync(monkeypatch, echec_au=3)
    with pytest.raises(OSError) as info:
        ranger(mag, dict(zip(refs(2), ["a", "b"])))
    assert tuple(info.value.non_retires) == ()
    assert contenu(mag) == set()


# --- C3 : le texte n'entre jamais au journal --------------------------------


def test_le_magasin_n_importe_pas_le_journal_directement():
    arbre = ast.parse(Path(mg.__file__).read_text(encoding="utf-8"))
    importes = set()
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            importes |= {alias.name for alias in noeud.names}
        elif isinstance(noeud, ast.ImportFrom):
            importes.add(noeud.module or "")
            importes |= {f"{noeud.module}.{alias.name}" for alias in noeud.names}
    assert not any("journal" in nom for nom in importes), importes


# --- C6, C7 : ranger_sortie -------------------------------------------------


def ranger_sortie(brut, mag, **kw):
    kw.setdefault("document", DOCUMENT_TXT)
    kw.setdefault("emetteurs", EMETTEURS)
    kw.setdefault("comptes", COMPTES)
    return mg.ranger_sortie(brut, magasin=mag, **kw)


def references(sortie):
    trouvees = []
    for nom, valeur in sortie.items():
        if isinstance(valeur, dict):
            trouvees += references(valeur)
        elif nom.startswith("ref_") and valeur is not None:
            trouvees.append(valeur)
    return trouvees


def test_ranger_sortie_range_chaque_texte_sous_sa_reference(mag):
    sortie = ranger_sortie(j(ligne()), mag)
    bloc = sortie["ligne_bancaire"]
    assert lire(mag, sortie["ref_texte"]) == T_TEXTE
    assert lire(mag, bloc["ref_libelle"]) == T_LIBELLE
    assert lire(mag, bloc["ref_iban_contrepartie"]) == IBAN_INCONNU
    assert bloc["compte_contrepartie_id"] is None
    assert sl.IBAN_INCONNU in sortie["anomalies"]
    assert contenu(mag) == set(references(sortie))


def test_ranger_sortie_ne_rend_aucun_texte_d_entree(mag):
    sortie = ranger_sortie(j(ligne()), mag)
    for serialise in (json.dumps(sortie, ensure_ascii=False), repr(sortie)):
        for texte in (T_TEXTE, T_LIBELLE, IBAN_INCONNU):
            assert texte not in serialise


def test_ranger_sortie_iban_connu_rend_l_identifiant_et_ne_range_pas_l_iban(mag):
    document = DOCUMENT_TXT + IBAN.encode()
    sortie = ranger_sortie(j(ligne(iban_contrepartie=IBAN)), mag, document=document)
    assert sortie["ligne_bancaire"]["compte_contrepartie_id"] == "compte_proprio"
    assert sortie["ligne_bancaire"]["ref_iban_contrepartie"] is None
    assert sl.IBAN_INCONNU not in sortie["anomalies"]
    for ref in contenu(mag):
        assert lire(mag, ref) != IBAN


def test_ranger_sortie_deux_fois_tire_des_references_neuves(mag):
    premier = ranger_sortie(j(ligne()), mag)
    second = ranger_sortie(j(ligne()), mag)
    assert not set(references(premier)) & set(references(second))
    assert len(contenu(mag)) == 6


def test_ranger_sortie_accepte_un_pdf_sans_confrontation(mag):
    d = ligne(libelle=f"{TEMOIN} absent")
    sortie = ranger_sortie(j(d), mag, document=PDF)
    assert lire(mag, sortie["ligne_bancaire"]["ref_libelle"]) == f"{TEMOIN} absent"


REJETS = {
    "schema": (lambda: j({**ligne(), "ref_texte": "ab" * 16}), {}),
    "texte_controle": (lambda: j(ligne(libelle=T_LIBELLE + "\n")), {}),
    "source": (lambda: j(ligne(libelle=f"{TEMOIN} absent")), {}),
    "emetteur_inconnu": (lambda: j({**ligne(), "emetteur_id": "inconnu"}), {}),
    "iban_inconnu_emis": (lambda: j({**ligne(), "anomalies": ["iban_inconnu"]}), {}),
    "comptes_str": (lambda: j(ligne()), {"comptes": IBAN_INCONNU}),
    "comptes_valeur": (lambda: j(ligne()), {"comptes": {IBAN: 1}}),
    "document_none": (lambda: j(ligne()), {"document": None}),
    "document_str": (lambda: j(ligne()), {"document": DOCUMENT_TXT.decode()}),
    "prose": (lambda: f"{TEMOIN} " + j(ligne()), {}),
}


@pytest.mark.parametrize("cas", REJETS)
def test_un_rejet_n_ecrit_rien_au_magasin(mag, cas):
    fabrique, kw = REJETS[cas]
    with pytest.raises(SortieRejetee) as info:
        ranger_sortie(fabrique(), mag, **kw)
    assert contenu(mag) == set()
    assert contenu(mag.parent) == {"magasin"}
    sans_temoin(info.value, TEMOIN, T_TEXTE, T_LIBELLE, IBAN_INCONNU)


def test_un_magasin_non_conforme_ne_rend_aucune_sortie(mag):
    mag.chmod(0o755)
    with pytest.raises(REFUS):
        ranger_sortie(j(ligne()), mag)
    assert contenu(mag) == set()


def test_une_collision_en_cours_de_route_leve_sans_rendre_de_sortie(mag, monkeypatch):
    tirees = refs(3)
    suite = iter(tirees)
    monkeypatch.setattr(mg, "nouvelle_reference", lambda: next(suite))
    for ref in tirees[1:]:
        (mag / ref).write_bytes(b"existant")
    with pytest.raises(MagasinRefuse):
        ranger_sortie(j(ligne()), mag)
    for ref in tirees[1:]:
        assert (mag / ref).read_bytes() == b"existant"


def test_un_fsync_en_echec_en_cours_de_route_leve_sans_rendre_de_sortie(
    mag, monkeypatch
):
    _tracer_fsync(monkeypatch, echec_au=2)
    with pytest.raises(OSError):
        ranger_sortie(j(ligne()), mag)


def test_un_rejet_source_de_ranger_sortie_ne_porte_aucun_texte(mag):
    document = f"{TEMOIN} dans le document".encode()
    with pytest.raises(SortieRejetee) as info:
        ranger_sortie(j(ligne(libelle=TEMOIN + " hors")), mag, document=document)
    assert info.value.code == sl.CodeRejet.SOURCE
    sans_temoin(info.value, TEMOIN, "dans le document", T_TEXTE)
    assert contenu(mag) == set()


# --- R2 : comptes valide contre la grammaire avant toute ecriture ----------

COMPTES_REFUSES = {
    "vide": {IBAN: ""},
    "majuscule": {IBAN: "Compte_proprio"},
    "tiret": {IBAN: "compte-proprio"},
    "65_caracteres": {IBAN: "a" * 65},
    "entier": {IBAN: 5},
    "none": {IBAN: None},
    "octets": {IBAN: b"compte"},
}


@pytest.mark.parametrize("comptes", list(COMPTES_REFUSES.values()),
                         ids=list(COMPTES_REFUSES))  # fmt: skip
def test_ranger_sortie_refuse_un_identifiant_de_compte_invalide_sans_ecrire(
    mag, comptes
):
    with pytest.raises(SortieRejetee):
        ranger_sortie(j(ligne()), mag, comptes=comptes)
    assert contenu(mag) == set()
    assert contenu(mag.parent) == {"magasin"}


@pytest.mark.parametrize("comptes", list(COMPTES_REFUSES.values()),
                         ids=list(COMPTES_REFUSES))  # fmt: skip
def test_rebatir_pour_sophia_refuse_un_identifiant_de_compte_invalide(comptes):
    valide = sl.valider_sortie(j(ligne()), document=DOCUMENT_TXT, emetteurs=EMETTEURS)
    with pytest.raises(SortieRejetee):
        sl.rebatir_pour_sophia(valide, comptes=comptes, reference=nouvelle_reference)


@pytest.mark.parametrize("identifiant", ["a", "compte_proprio", "a" * 64, "0_9"])
def test_ranger_sortie_accepte_un_identifiant_de_compte_valide(mag, identifiant):
    document = DOCUMENT_TXT + IBAN.encode()
    sortie = ranger_sortie(
        j(ligne(iban_contrepartie=IBAN)),
        mag,
        document=document,
        comptes={IBAN: identifiant},
    )
    assert sortie["ligne_bancaire"]["compte_contrepartie_id"] == identifiant


# --- F1, F3 : rejets de source, rien au magasin -----------------------------

COMM = "+++090/9337/55493+++"


def _document(iban, comm):
    return f"Releve\n{T_TEXTE}\n{T_LIBELLE} {iban} {comm}\n".encode()


@pytest.mark.parametrize(
    "iban_doc,comm_doc,champ",
    [
        ("sans iban", COMM, "iban_contrepartie"),
        ("be68539007547034", COMM, "iban_contrepartie"),
        (IBAN, "090/9337/55493", "communication_structuree"),
        (IBAN, "absente", "communication_structuree"),
    ],
)
@pytest.mark.parametrize("iban_ligne", [IBAN, IBAN_INCONNU], ids=["connu", "inconnu"])
def test_f1_un_iban_ou_une_communication_hors_txt_ne_range_rien(
    mag, iban_ligne, iban_doc, comm_doc, champ
):
    if iban_doc == IBAN:  # cas de la communication : l'IBAN de la ligne est present
        iban_doc = iban_ligne
    d = ligne(iban_contrepartie=iban_ligne, communication_structuree="090933755493")
    with pytest.raises(SortieRejetee) as info:
        ranger_sortie(j(d), mag, document=_document(iban_doc, comm_doc))
    assert info.value.code == sl.CodeRejet.SOURCE
    assert info.value.chemin == f"$.ligne_bancaire.{champ}"
    assert contenu(mag) == set()


@pytest.mark.parametrize("iban_ligne", [IBAN, IBAN_INCONNU])
def test_f1_un_iban_et_une_communication_presents_sont_ranges(mag, iban_ligne):
    d = ligne(iban_contrepartie=iban_ligne, communication_structuree="090933755493")
    sortie = ranger_sortie(j(d), mag, document=_document(iban_ligne, COMM))
    assert contenu(mag) == set(references(sortie))


@pytest.mark.parametrize(
    "document",
    [b"Releve\xff", b"\xff", bytes(range(256))],
    ids=["txt_ff", "ff", "binaire"],
)
def test_f3_un_document_sans_type_admis_ne_range_rien(mag, document):
    with pytest.raises(SortieRejetee) as info:
        ranger_sortie(j(ligne()), mag, document=document)
    assert info.value.code == sl.CodeRejet.ENTREE
    assert info.value.chemin == "$"
    assert contenu(mag) == set()


# --- F4 : un repertoire donne en str ne suit pas de lien au dernier composant


@pytest.fixture
def lien_vers_magasin(tmp_path, mag):
    lien = tmp_path / "lien"
    lien.symlink_to(mag)
    return lien


@pytest.mark.parametrize("suffixe", ["/", "/.", "//", "/./"])
def test_f4_ranger_refuse_un_lien_donne_en_str_et_n_ecrit_rien_dans_la_cible(
    lien_vers_magasin, mag, suffixe
):
    with pytest.raises(REFUS):
        ranger(str(lien_vers_magasin) + suffixe, dict.fromkeys(refs(2), "texte"))
    assert contenu(mag) == set()


@pytest.mark.parametrize("suffixe", ["/", "/."])
def test_f4_ranger_sortie_refuse_un_lien_donne_en_str_et_n_ecrit_rien(
    lien_vers_magasin, mag, suffixe
):
    d = ligne()
    with pytest.raises(REFUS):
        mg.ranger_sortie(
            j(d), magasin=str(lien_vers_magasin) + suffixe, document=DOCUMENT_TXT,
            emetteurs=EMETTEURS, comptes=COMPTES,
        )  # fmt: skip
    assert contenu(mag) == set()


@pytest.mark.parametrize("suffixe", ["/", "/."])
def test_f4_lire_refuse_un_lien_donne_en_str(lien_vers_magasin, mag, suffixe):
    reference = nouvelle_reference()
    ranger(mag, {reference: "secret"})
    with pytest.raises(REFUS):
        lire(str(lien_vers_magasin) + suffixe, reference)


@pytest.mark.parametrize("fin", ["/..", "/sous/..", "//.."])
def test_f4_un_dernier_composant_double_point_est_einval(mag, fin):
    with pytest.raises(OSError) as info:
        ranger(str(mag) + fin, dict.fromkeys(refs(1), "t"))
    assert info.value.errno == errno.EINVAL
    assert str(mag) not in str(info.value)
    assert contenu(mag) == set()


@pytest.mark.parametrize("nom", [".", "..", "/", ""])
def test_f4_un_nom_sans_dernier_composant_est_einval(nom):
    with pytest.raises(OSError) as info:
        ranger(nom, dict.fromkeys(refs(1), "t"))
    assert info.value.errno == errno.EINVAL


# --- SL4b1b2b1 : publication neutre de la sortie du Lecteur ------------------
# Contrat : registre sophia-sl4b1b2, « Decisions de la personne (SL4b1b2b) » et
# « Contrat b1 ». Les bancs n'ecrivent que sous tmp_path.

import errno as _errno
import hashlib

from sophia.magasin import (
    CodePublication,
    PublicationRefusee,
    publier_sortie,
    sortie_presente,
)

EMPREINTE_PUB = hashlib.sha256(b"doc").hexdigest()
NOM_PUB = f"{EMPREINTE_PUB}.pdf"
NOM_PUBLIE = f"{EMPREINTE_PUB}.json"
SORTIE_PUB = {"zeta": 1, "alpha": "é☃ TEMOIN_pub", "m": [True, None, 2.5]}
OCTETS_PUB = json.dumps(
    SORTIE_PUB, ensure_ascii=True, sort_keys=True, separators=(",", ":")
).encode()


@pytest.fixture
def sorties(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    repertoire = parent / "sorties"
    repertoire.mkdir()
    repertoire.chmod(0o700)
    return repertoire


def fds_ouverts():
    return sorted(os.listdir("/proc/self/fd"))


def noms_pub(rep):
    return sorted(p.name for p in rep.iterdir())


def refus_de(appel, *args):
    with pytest.raises(PublicationRefusee) as info:
        appel(*args)
    return info.value


def est_repertoire(fd):
    return stat.S_ISDIR(os.fstat(fd).st_mode)


def test_pub_succes_contenu_nom_mode_et_rien_d_autre(sorties):
    rendu = publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    assert rendu == NOM_PUBLIE
    fichier = sorties / NOM_PUBLIE
    assert fichier.read_bytes() == OCTETS_PUB
    assert stat.S_IMODE(fichier.stat().st_mode) == 0o400
    assert noms_pub(sorties) == [NOM_PUBLIE]
    assert noms_pub(sorties.parent) == ["sorties"]
    assert not fichier.is_symlink()


@pytest.mark.parametrize("extension", ["pdf", "txt"])
def test_pub_le_nom_rendu_derive_de_l_empreinte_quelle_que_soit_l_extension(
    sorties, extension
):
    assert publier_sortie(sorties, f"{EMPREINTE_PUB}.{extension}", {}) == NOM_PUBLIE


def test_pub_une_sortie_vide_est_publiee(sorties):
    publier_sortie(sorties, NOM_PUB, {})
    assert (sorties / NOM_PUBLIE).read_bytes() == b"{}"


def test_pub_un_mapping_non_dict_est_accepte(sorties):
    from types import MappingProxyType

    publier_sortie(sorties, NOM_PUB, MappingProxyType({"b": 1, "a": 2}))
    assert (sorties / NOM_PUBLIE).read_bytes() == b'{"a":2,"b":1}'


def test_pub_le_contenu_est_ascii_pur(sorties):
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    brut = (sorties / NOM_PUBLIE).read_bytes()
    assert brut.isascii() and b"\\u2603" in brut


def test_pub_le_temporaire_est_cree_dans_sorties_et_fsync_fichier_et_repertoire(
    sorties, monkeypatch
):
    ouvertures, syncs = [], []
    vrai_open, vrai_fsync = os.open, os.fsync

    def espion_open(chemin, flags, *a, **k):
        if (flags & os.O_TMPFILE) == os.O_TMPFILE:
            ouvertures.append(os.fstat(k["dir_fd"]).st_ino)
        return vrai_open(chemin, flags, *a, **k)

    def espion_fsync(fd):
        syncs.append("rep" if est_repertoire(fd) else "fichier")
        return vrai_fsync(fd)

    monkeypatch.setattr(mg.os, "open", espion_open)
    monkeypatch.setattr(mg.os, "fsync", espion_fsync)
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    assert ouvertures == [sorties.stat().st_ino]
    assert syncs == ["fichier", "rep"]


def test_pub_le_fichier_est_synchronise_avant_d_etre_lie(sorties, monkeypatch):
    ordre = []
    vrai_link, vrai_fsync = os.link, os.fsync

    def espion_link(*a, **k):
        ordre.append("link")
        return vrai_link(*a, **k)

    def espion_fsync(fd):
        ordre.append("rep" if est_repertoire(fd) else "fichier")
        return vrai_fsync(fd)

    monkeypatch.setattr(mg.os, "link", espion_link)
    monkeypatch.setattr(mg.os, "fsync", espion_fsync)
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    assert ordre == ["fichier", "link", "rep"]


def test_pub_aucun_fd_fui_au_succes(sorties):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    assert fds_ouverts() == avant


def test_pub_une_ecriture_courte_est_reprise(sorties, monkeypatch):
    vrai = os.write

    def court(fd, donnees):
        return vrai(fd, bytes(donnees)[:3])

    monkeypatch.setattr(mg.os, "write", court)
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    assert (sorties / NOM_PUBLIE).read_bytes() == OCTETS_PUB


# --- SORTIES -------------------------------------------------------------------


def _absent(tmp_path):
    return tmp_path / "absent"


def _lien(tmp_path):
    reel = tmp_path / "reel"
    reel.mkdir()
    reel.chmod(0o700)
    lien = tmp_path / "lien"
    lien.symlink_to(reel)
    return lien


def _fichier(tmp_path):
    f = tmp_path / "fichier"
    f.write_bytes(b"x")
    f.chmod(0o700)
    return f


def _groupe(tmp_path):
    d = tmp_path / "groupe"
    d.mkdir()
    d.chmod(0o750)
    return d


def _autres(tmp_path):
    d = tmp_path / "autres"
    d.mkdir()
    d.chmod(0o705)
    return d


MAUVAISES_SORTIES = [_absent, _lien, _fichier, _groupe, _autres]


@pytest.mark.parametrize("fabrique", MAUVAISES_SORTIES, ids=lambda f: f.__name__)
def test_pub_sorties_refusees_pour_publier(tmp_path, fabrique):
    chemin = fabrique(tmp_path)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    noms_avant = sorted(p.name for p in tmp_path.iterdir())
    exc = refus_de(publier_sortie, chemin, NOM_PUB, SORTIE_PUB)
    assert exc.args == (CodePublication.SORTIES,)
    assert fds_ouverts() == avant
    assert sorted(p.name for p in tmp_path.iterdir()) == noms_avant


@pytest.mark.parametrize("fabrique", MAUVAISES_SORTIES, ids=lambda f: f.__name__)
def test_pub_sorties_refusees_pour_sortie_presente(tmp_path, fabrique):
    chemin = fabrique(tmp_path)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    exc = refus_de(sortie_presente, chemin, NOM_PUB)
    assert exc.args == (CodePublication.SORTIES,)
    assert fds_ouverts() == avant


def _chemin_nul(tmp_path):
    return Path(str(tmp_path / "TEMOIN_chemin") + "\0suite")


@pytest.mark.parametrize("appel", ["publier", "presente"])
@pytest.mark.parametrize("forme", ["path", "str"])
def test_pub_sorties_avec_nul_est_refusee_sorties_nue_sans_rien_creer(
    tmp_path, appel, forme
):
    chemin = _chemin_nul(tmp_path)
    if forme == "str":
        chemin = str(chemin)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    noms_avant = noms_pub(tmp_path)
    try:
        if appel == "publier":
            publier_sortie(chemin, NOM_PUB, SORTIE_PUB)
        else:
            sortie_presente(chemin, NOM_PUB)
    except PublicationRefusee as exc:
        refus = exc
    else:
        pytest.fail("PublicationRefusee attendue")
    assert type(refus) is PublicationRefusee
    assert refus.args == (CodePublication.SORTIES,)
    assert refus.__context__ is None
    assert refus.__cause__ is None
    texte = str(refus) + repr(refus) + "".join(traceback.format_exception(refus))
    for interdit in ("TEMOIN_chemin", str(tmp_path), "suite", "\\x00", "\0"):
        assert interdit not in texte, interdit
    assert fds_ouverts() == avant
    assert noms_pub(tmp_path) == noms_avant


@pytest.mark.parametrize("sorties_invalides", [3, None], ids=["int", "None"])
@pytest.mark.parametrize("appel", ["publier", "presente"])
def test_pub_sorties_de_mauvais_type_leve_typeerror_et_ne_fuit_pas(
    sorties_invalides, appel
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises(TypeError) as info:
        if appel == "publier":
            publier_sortie(sorties_invalides, NOM_PUB, SORTIE_PUB)
        else:
            sortie_presente(sorties_invalides, NOM_PUB)
    assert type(info.value) is TypeError
    assert not isinstance(info.value, PublicationRefusee)
    assert fds_ouverts() == avant


def test_pub_sorties_absentes_ne_sont_pas_creees(tmp_path):
    refus_de(publier_sortie, _absent(tmp_path), NOM_PUB, SORTIE_PUB)
    refus_de(sortie_presente, _absent(tmp_path), NOM_PUB)
    assert noms_pub(tmp_path) == []


def test_pub_sorties_lien_ne_publie_rien_dans_la_cible(tmp_path):
    lien = _lien(tmp_path)
    refus_de(publier_sortie, lien, NOM_PUB, SORTIE_PUB)
    assert noms_pub(tmp_path / "reel") == []


def test_pub_sorties_non_privees_ne_publie_rien(tmp_path):
    for fabrique in (_groupe, _autres):
        d = fabrique(tmp_path)
        refus_de(publier_sortie, d, NOM_PUB, SORTIE_PUB)
        assert noms_pub(d) == []


def test_pub_sorties_lien_dans_le_chemin_intermediaire_n_est_pas_l_affaire_du_dernier_composant(
    tmp_path,
):
    """Seul le DERNIER composant est refuse s'il est un lien (O_NOFOLLOW)."""
    reel = tmp_path / "reel"
    reel.mkdir()
    (reel / "sorties").mkdir()
    (reel / "sorties").chmod(0o700)
    (tmp_path / "via").symlink_to(reel)
    publier_sortie(tmp_path / "via" / "sorties", NOM_PUB, {})
    assert noms_pub(reel / "sorties") == [NOM_PUBLIE]


# --- PRESENTE --------------------------------------------------------------------


def test_pub_nom_deja_present_fichier_est_refuse_et_rien_n_est_touche(sorties):
    existant = sorties / NOM_PUBLIE
    existant.write_bytes(b"ORIGINAL")
    existant.chmod(0o644)
    avant = existant.stat()
    gc.collect()  # voir le commentaire de tete
    avant_fds = fds_ouverts()
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    assert exc.args == (CodePublication.PRESENTE,)
    assert existant.read_bytes() == b"ORIGINAL"
    apres = existant.stat()
    assert (apres.st_ino, apres.st_mode, apres.st_mtime_ns) == (
        avant.st_ino,
        avant.st_mode,
        avant.st_mtime_ns,
    )
    assert noms_pub(sorties) == [NOM_PUBLIE]
    assert noms_pub(sorties.parent) == ["sorties"]
    assert fds_ouverts() == avant_fds


def test_pub_une_deuxieme_publication_identique_est_refusee_presente(sorties):
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    exc = refus_de(publier_sortie, sorties, NOM_PUB, {"autre": 1})
    assert exc.code is CodePublication.PRESENTE
    assert (sorties / NOM_PUBLIE).read_bytes() == OCTETS_PUB


def test_pub_nom_deja_present_lien_symbolique_est_refuse_sans_toucher_la_cible(
    tmp_path, sorties
):
    cible = tmp_path / "cible"
    cible.write_bytes(b"CIBLE")
    (sorties / NOM_PUBLIE).symlink_to(cible)
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    assert exc.args == (CodePublication.PRESENTE,)
    assert cible.read_bytes() == b"CIBLE"
    assert (sorties / NOM_PUBLIE).is_symlink()
    assert noms_pub(sorties) == [NOM_PUBLIE]


def test_pub_lien_symbolique_pendant_est_refuse_presente(sorties):
    (sorties / NOM_PUBLIE).symlink_to(sorties / "nulle-part")
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    assert exc.code is CodePublication.PRESENTE
    assert not (sorties / "nulle-part").exists()


def test_pub_presente_ne_dit_rien_du_contenu_en_cas_de_collision_d_extension(sorties):
    """Deux documents de meme empreinte (.pdf, .txt) donnent le meme nom publie."""
    publier_sortie(sorties, f"{EMPREINTE_PUB}.pdf", {"a": 1})
    exc = refus_de(publier_sortie, sorties, f"{EMPREINTE_PUB}.txt", {"a": 2})
    assert exc.code is CodePublication.PRESENTE
    assert (sorties / NOM_PUBLIE).read_bytes() == b'{"a":1}'


def test_pub_sortie_presente_vrai_faux(sorties):
    assert sortie_presente(sorties, NOM_PUB) is False
    publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    assert sortie_presente(sorties, NOM_PUB) is True
    assert (
        sortie_presente(sorties, f"{hashlib.sha256(b'autre').hexdigest()}.pdf") is False
    )


def test_pub_sortie_presente_un_lien_du_meme_nom_est_present_meme_pendant(sorties):
    (sorties / NOM_PUBLIE).symlink_to(sorties / "nulle-part")
    assert sortie_presente(sorties, NOM_PUB) is True


def test_pub_sortie_presente_ne_cree_ni_ne_modifie_rien(sorties):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    assert sortie_presente(sorties, NOM_PUB) is False
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


def test_pub_sortie_presente_ne_regarde_pas_le_nom_du_document_mais_le_nom_publie(
    sorties,
):
    (sorties / NOM_PUB).write_bytes(b"x")  # le .pdf lui-meme n'est pas la sortie
    assert sortie_presente(sorties, NOM_PUB) is False


def test_pub_sortie_presente_une_oserror_de_stat_autre_qu_absent_est_un_refus_et_ferme_le_fd(
    sorties, monkeypatch
):
    def casse(*a, **k):
        raise OSError(_errno.EIO, f"E/S {sorties}")

    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    monkeypatch.setattr(mg.os, "stat", casse)
    exc = refus_de(sortie_presente, sorties, NOM_PUB)
    monkeypatch.undo()
    assert isinstance(exc, PublicationRefusee) and len(exc.args) == 1
    assert fds_ouverts() == avant


# --- ECRITURE : entrees invalides ------------------------------------------------

NOMS_MAL_FORMES = [
    "",
    "doc.pdf",
    EMPREINTE_PUB,
    EMPREINTE_PUB + ".json",
    EMPREINTE_PUB + ".exe",
    EMPREINTE_PUB.upper() + ".pdf",
    EMPREINTE_PUB[:-1] + ".pdf",
    EMPREINTE_PUB + "0.pdf",
    "../" + NOM_PUB,
    "/" + NOM_PUB,
    NOM_PUB + "\n",
    " " + NOM_PUB,
    "a/" + NOM_PUB,
]


@pytest.mark.parametrize("nom", NOMS_MAL_FORMES)
def test_pub_un_nom_mal_forme_est_refuse_ecriture_et_rien_n_est_cree(
    tmp_path, sorties, nom
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    exc = refus_de(publier_sortie, sorties, nom, SORTIE_PUB)
    assert exc.args == (CodePublication.ECRITURE,)
    assert noms_pub(sorties) == []
    assert noms_pub(sorties.parent) == ["sorties"]
    assert fds_ouverts() == avant


@pytest.mark.parametrize("nom", [None, 12, b"x", EMPREINTE_PUB.encode() + b".pdf"])
def test_pub_un_nom_qui_n_est_pas_un_str_est_refuse_ecriture(sorties, nom):
    exc = refus_de(publier_sortie, sorties, nom, SORTIE_PUB)
    assert exc.code is CodePublication.ECRITURE


def test_pub_un_sous_type_de_str_est_refuse(sorties):
    class Faux(str):
        pass

    exc = refus_de(publier_sortie, sorties, Faux(NOM_PUB), {})
    assert exc.code is CodePublication.ECRITURE
    assert noms_pub(sorties) == []


@pytest.mark.parametrize("nom", ["", "mauvais", EMPREINTE_PUB + ".exe"])
def test_pub_sortie_presente_nom_mal_forme_est_refuse_ecriture(sorties, nom):
    exc = refus_de(sortie_presente, sorties, nom)
    assert exc.args == (CodePublication.ECRITURE,)


def _circulaire():
    d = {}
    d["moi"] = d
    return d


@pytest.mark.parametrize(
    "sortie",
    [
        {"x": object()},
        {"x": {1, 2}},
        {"x": b"octets"},
        {1, 2},
        ["liste", "pas", "mapping"],
        "texte",
        None,
        _circulaire(),
        {(1, 2): "cle tuple"},
    ],
    ids=lambda s: type(s).__name__ + ":" + repr(s)[:15],
)
def test_pub_une_sortie_non_serialisable_est_refusee_ecriture_sans_rien_creer(
    sorties, sortie
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    exc = refus_de(publier_sortie, sorties, NOM_PUB, sortie)
    assert exc.args == (CodePublication.ECRITURE,)
    assert noms_pub(sorties) == []
    assert noms_pub(sorties.parent) == ["sorties"]
    assert fds_ouverts() == avant


def test_pub_une_sortie_trop_profonde_est_refusee_ecriture(sorties):
    profonde = {}
    courant = profonde
    for _ in range(100000):
        courant["x"] = {}
        courant = courant["x"]
    exc = refus_de(publier_sortie, sorties, NOM_PUB, profonde)
    assert exc.code is CodePublication.ECRITURE
    assert noms_pub(sorties) == []


# --- ECRITURE : pannes injectees -------------------------------------------------


def _injecter(monkeypatch, nom, quand, erreur):
    vrai = getattr(os, nom)

    def faux(*a, **k):
        if quand(*a, **k):
            raise erreur
        return vrai(*a, **k)

    monkeypatch.setattr(mg.os, nom, faux)


def _est_tmpfile(chemin, flags, *a, **k):
    # O_TMPFILE contient O_DIRECTORY : comparer le masque entier.
    return (flags & os.O_TMPFILE) == os.O_TMPFILE


def _fsync_fichier(fd):
    return not est_repertoire(fd)


def _fsync_repertoire(fd):
    return est_repertoire(fd)


def _toujours(*a, **k):
    return True


PANNES = [
    ("open", _est_tmpfile, _errno.EOPNOTSUPP),
    ("open", _est_tmpfile, _errno.ENOSPC),
    ("fsync", _fsync_fichier, _errno.EIO),
    ("link", _toujours, _errno.EXDEV),
    ("link", _toujours, _errno.ENOSPC),
    ("link", _toujours, _errno.EOPNOTSUPP),
    ("fsync", _fsync_repertoire, _errno.EIO),
    ("write", _toujours, _errno.ENOSPC),
    ("fchmod", _toujours, _errno.EPERM),
]


@pytest.mark.parametrize(
    "nom,quand,code_errno", PANNES, ids=lambda x: getattr(x, "__name__", str(x))
)
def test_pub_une_panne_systeme_est_refusee_ecriture_sans_nom_ni_fd_fui(
    sorties, monkeypatch, nom, quand, code_errno
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    erreur = OSError(code_errno, f"panne dans {sorties} : TEMOIN_pub")
    _injecter(monkeypatch, nom, quand, erreur)
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert exc.args == (CodePublication.ECRITURE,)
    assert noms_pub(sorties) == []
    assert noms_pub(sorties.parent) == ["sorties"]
    assert fds_ouverts() == avant


def test_pub_apres_une_panne_la_publication_suivante_reussit(sorties, monkeypatch):
    _injecter(monkeypatch, "link", _toujours, OSError(_errno.EXDEV, "x"))
    refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert publier_sortie(sorties, NOM_PUB, SORTIE_PUB) == NOM_PUBLIE


def test_pub_fsync_repertoire_en_echec_retire_le_nom_publie(sorties, monkeypatch):
    vu = {}
    vrai_unlink = os.unlink

    def espion_unlink(chemin, *a, **k):
        vu["unlink"] = chemin
        return vrai_unlink(chemin, *a, **k)

    monkeypatch.setattr(mg.os, "unlink", espion_unlink)
    _injecter(monkeypatch, "fsync", _fsync_repertoire, OSError(_errno.EIO, "io"))
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert exc.code is CodePublication.ECRITURE
    assert vu["unlink"] == NOM_PUBLIE
    assert not (sorties / NOM_PUBLIE).exists()
    assert not (sorties / NOM_PUBLIE).is_symlink()


def test_pub_fsync_repertoire_en_echec_et_unlink_en_echec_meme_refus(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "fsync", _fsync_repertoire, OSError(_errno.EIO, "io"))
    _injecter(monkeypatch, "unlink", _toujours, OSError(_errno.EPERM, f"{sorties}"))
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert exc.args == (CodePublication.ECRITURE,)
    assert exc.__context__ is None and exc.__cause__ is None
    assert fds_ouverts() == avant


def test_pub_le_retrait_ne_vise_que_le_nom_que_l_on_a_lie(sorties, monkeypatch):
    """Un fsync de repertoire qui echoue ne retire pas un AUTRE fichier de sorties."""
    autre = sorties / ("f" * 64 + ".json")
    autre.write_bytes(b"AUTRE")
    _injecter(monkeypatch, "fsync", _fsync_repertoire, OSError(_errno.EIO, "io"))
    refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert noms_pub(sorties) == [autre.name]
    assert autre.read_bytes() == b"AUTRE"


def test_pub_un_echec_de_lien_present_ne_retire_pas_le_fichier_existant(
    sorties, monkeypatch
):
    """PRESENTE : le nom existant n'est pas le notre, on ne le retire jamais, meme si
    le fsync de repertoire echouerait."""
    (sorties / NOM_PUBLIE).write_bytes(b"ORIGINAL")
    _injecter(monkeypatch, "fsync", _fsync_repertoire, OSError(_errno.EIO, "io"))
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert exc.code is CodePublication.PRESENTE
    assert (sorties / NOM_PUBLIE).read_bytes() == b"ORIGINAL"


def test_pub_la_panne_au_lien_n_appelle_pas_le_fsync_du_repertoire(
    sorties, monkeypatch
):
    appels = []
    vrai = os.fsync

    def espion(fd):
        appels.append(est_repertoire(fd))
        return vrai(fd)

    monkeypatch.setattr(mg.os, "fsync", espion)
    _injecter(monkeypatch, "link", _toujours, OSError(_errno.EXDEV, "x"))
    refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert appels == [False]


# --- forme de l'exception -------------------------------------------------------


def test_pub_l_exception_a_le_type_exact_et_n_est_pas_une_valueerror():
    assert not issubclass(PublicationRefusee, ValueError)
    assert issubclass(PublicationRefusee, Exception)
    assert not issubclass(PublicationRefusee, OSError)
    assert [c.name for c in CodePublication] == ["SORTIES", "PRESENTE", "ECRITURE"]


def _declencher(cas, tmp_path, sorties, monkeypatch):
    if cas == "sorties":
        return refus_de(publier_sortie, tmp_path / "absent", NOM_PUB, SORTIE_PUB)
    if cas == "presente":
        (sorties / NOM_PUBLIE).write_bytes(b"x")
        return refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    if cas == "ecriture-nom":
        return refus_de(publier_sortie, sorties, "mauvais", SORTIE_PUB)
    if cas == "ecriture-sortie":
        return refus_de(publier_sortie, sorties, NOM_PUB, {"x": object()})
    if cas == "ecriture-link":
        _injecter(
            monkeypatch,
            "link",
            _toujours,
            OSError(_errno.EXDEV, f"{sorties} TEMOIN_pub"),
        )
        return refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    if cas == "ecriture-open":
        _injecter(
            monkeypatch, "open", _est_tmpfile, OSError(_errno.ENOSPC, f"{sorties}")
        )
        return refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    if cas == "ecriture-fsync":
        _injecter(
            monkeypatch, "fsync", _fsync_fichier, OSError(_errno.EIO, f"{sorties}")
        )
        return refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    if cas == "sortie-presente-sorties":
        return refus_de(sortie_presente, tmp_path / "absent", NOM_PUB)
    raise AssertionError(cas)


CAS_EXCEPTION = {
    "sorties": CodePublication.SORTIES,
    "presente": CodePublication.PRESENTE,
    "ecriture-nom": CodePublication.ECRITURE,
    "ecriture-sortie": CodePublication.ECRITURE,
    "ecriture-link": CodePublication.ECRITURE,
    "ecriture-open": CodePublication.ECRITURE,
    "ecriture-fsync": CodePublication.ECRITURE,
    "sortie-presente-sorties": CodePublication.SORTIES,
}


@pytest.mark.parametrize("cas", CAS_EXCEPTION)
def test_pub_l_exception_est_nue_sans_cause_ni_chemin_ni_contenu(
    cas, tmp_path, sorties, monkeypatch
):
    exc = _declencher(cas, tmp_path, sorties, monkeypatch)
    monkeypatch.undo()
    assert type(exc) is PublicationRefusee
    assert not isinstance(exc, ValueError)
    assert exc.args == (CAS_EXCEPTION[cas],)
    assert exc.args[0] is CAS_EXCEPTION[cas]
    assert exc.code is CAS_EXCEPTION[cas]
    assert exc.__context__ is None
    assert exc.__cause__ is None
    texte = str(exc) + repr(exc) + "".join(traceback.format_exception(exc))
    for interdit in (str(tmp_path), "TEMOIN_pub", EMPREINTE_PUB, "\\u2603", "parent"):
        assert interdit not in repr(exc) + str(exc), interdit
    assert "TEMOIN_pub" not in texte


# --- interruptions ---------------------------------------------------------------


def test_pub_keyboardinterrupt_au_fsync_du_fichier_traverse_sans_nom_ni_fd(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "fsync", _fsync_fichier, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


@pytest.mark.parametrize("nom_appel", ["write", "fchmod", "link"])
def test_pub_keyboardinterrupt_avant_le_lien_traverse_sans_nom_ni_fd(
    sorties, monkeypatch, nom_appel
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, nom_appel, _toujours, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


def test_pub_keyboardinterrupt_au_fsync_du_repertoire_traverse_sans_nom_publie_ni_fd(
    sorties, monkeypatch
):
    """Contrat : une interruption ne laisse ni nom publie ni fd."""
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "fsync", _fsync_repertoire, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert fds_ouverts() == avant
    assert noms_pub(sorties) == []


def test_pub_keyboardinterrupt_a_la_fermeture_du_temporaire_apres_le_lien_laisse_le_nom_publie(
    sorties, monkeypatch
):
    """[k] Temoin (code inchange, docstring seule) : apres le lien, la fermeture du
    temporaire n'est pas couverte par le retrait au mieux : l'interruption traverse
    et le nom reste publie, complet, 0400, nlink 1, sans descripteur laisse."""
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    vrai_link, vrai_close = os.link, os.close
    etat = {"lie": False, "leve": False}

    def link(*a, **k):
        r = vrai_link(*a, **k)
        etat["lie"] = True
        return r

    def close(fd):
        vrai_close(fd)  # ferme pour de bon : pas de fuite
        if etat["lie"] and not etat["leve"]:
            etat["leve"] = True
            raise KeyboardInterrupt

    monkeypatch.setattr(mg.os, "link", link)
    monkeypatch.setattr(mg.os, "close", close)
    with pytest.raises(KeyboardInterrupt):
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert etat["leve"], "la fermeture du temporaire n'a pas ete atteinte"
    assert noms_pub(sorties) == [NOM_PUBLIE]
    publie = sorties / NOM_PUBLIE
    stat_ = os.lstat(publie)
    assert stat.S_IMODE(stat_.st_mode) == 0o400 and stat_.st_nlink == 1
    assert publie.read_bytes() == OCTETS_PUB
    assert fds_ouverts() == avant


def test_pub_memoryerror_traverse_et_ne_laisse_pas_de_fd(sorties, monkeypatch):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "fsync", _fsync_fichier, MemoryError())
    with pytest.raises(MemoryError):
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


def test_pub_keyboardinterrupt_au_controle_du_repertoire_ferme_le_fd(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    monkeypatch.setattr(
        mg,
        "exiger_repertoire_prive",
        lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    with pytest.raises(KeyboardInterrupt):
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert fds_ouverts() == avant


def test_pub_keyboardinterrupt_au_stat_de_sortie_presente_ferme_le_fd(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "stat", _toujours, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        sortie_presente(sorties, NOM_PUB)
    monkeypatch.undo()
    assert fds_ouverts() == avant


# --- neutralite ------------------------------------------------------------------


def test_pub_magasin_ne_nomme_aucun_moteur_meme_en_commentaire():
    """`test_definitions_neutres` ne garde le texte brut (mot du moteur, `mcp__`) que
    pour `NEUTRES_DU_LOT`, qui ne contient pas `magasin.py` : cette garde-ci comble."""
    texte = Path(mg.__file__).read_text(encoding="utf-8").lower()
    assert "claude" not in texte
    assert "mcp__" not in texte


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits du parent")
def test_pub_le_temporaire_est_cree_dans_sorties_donc_le_parent_peut_etre_ferme_en_ecriture(
    sorties,
):
    """Le parent (ex. /srv/sophia, root 0755) n'est pas inscriptible par le compte :
    le temporaire ne peut pas y etre cree."""
    sorties.parent.chmod(0o500)
    try:
        assert publier_sortie(sorties, NOM_PUB, SORTIE_PUB) == NOM_PUBLIE
        assert (sorties / NOM_PUBLIE).read_bytes() == OCTETS_PUB
    finally:
        sorties.parent.chmod(0o700)


# --- SL4b1b2b1 Y2 : JSON strict (NaN / Infinity refuses) --------------------------


@pytest.mark.parametrize(
    "sortie",
    [
        {"x": float("nan")},
        {"x": float("inf")},
        {"x": float("-inf")},
        {"a": {"b": [1, {"c": float("nan")}]}},
        {"a": [float("inf")]},
        {"a": {"b": {"c": float("-inf")}}},
    ],
    ids=["nan", "inf", "-inf", "nan-imbrique", "inf-liste", "-inf-profond"],
)
def test_pub_nan_et_infinity_sont_refuses_ecriture_sans_rien_creer(sorties, sortie):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    exc = refus_de(publier_sortie, sorties, NOM_PUB, sortie)
    assert exc.args == (CodePublication.ECRITURE,)
    assert noms_pub(sorties) == []
    assert noms_pub(sorties.parent) == ["sorties"]
    assert fds_ouverts() == avant


# --- SL4b1b2b1 Y1 : toute exception apres le lien retire le nom -------------------


@pytest.mark.parametrize("erreur_type", [MemoryError, RuntimeError])
def test_pub_exception_au_fsync_du_repertoire_traverse_telle_quelle_sans_nom_ni_fd(
    sorties, monkeypatch, erreur_type
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "fsync", _fsync_repertoire, erreur_type())
    with pytest.raises(erreur_type) as info:
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert type(info.value) is erreur_type
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


def test_pub_keyboardinterrupt_au_fsync_repertoire_et_unlink_en_echec_traverse_seule(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _injecter(monkeypatch, "fsync", _fsync_repertoire, KeyboardInterrupt())
    _injecter(monkeypatch, "unlink", _toujours, OSError(_errno.EPERM, "perm"))
    with pytest.raises(KeyboardInterrupt) as info:
        publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert type(info.value) is KeyboardInterrupt
    assert not isinstance(info.value, PublicationRefusee)
    assert fds_ouverts() == avant


# --- SL4b1b2b1 Z1-Z3 : close en echec, Mapping qui leve, cles non str ----------


def _close_echoue(monkeypatch, quand, erreur):
    """os.close ferme pour de vrai (pas de fd fui par le banc) puis leve `erreur`
    quand `quand(fd)` ; `quand` est evalue avant la fermeture."""
    vrai = os.close
    appels = []

    def faux(fd):
        voulu = quand(fd)
        vrai(fd)
        if voulu:
            appels.append(fd)
            raise erreur

    monkeypatch.setattr(mg.os, "close", faux)
    return appels


def _est_fichier(fd):
    return not est_repertoire(fd)


def _eio():
    return OSError(_errno.EIO, "close differe")


def test_pub_close_du_temporaire_en_echec_apres_lien_est_ecriture_et_retire_le_nom(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, _est_fichier, _eio())
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert appels  # le close du temporaire a bien ete atteint
    assert exc.args == (CodePublication.ECRITURE,)
    assert exc.__context__ is None and exc.__cause__ is None
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


def test_pub_close_du_temporaire_en_echec_et_unlink_en_echec_reste_ecriture(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    _close_echoue(monkeypatch, _est_fichier, _eio())
    _injecter(monkeypatch, "unlink", _toujours, OSError(_errno.EPERM, "perm"))
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert exc.args == (CodePublication.ECRITURE,)
    assert fds_ouverts() == avant


def test_pub_close_du_temporaire_en_echec_sur_un_chemin_presente_garde_presente(
    sorties, monkeypatch
):
    existant = sorties / NOM_PUBLIE
    existant.write_bytes(b"EXISTANT")
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, _est_fichier, _eio())
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert appels
    assert exc.args == (CodePublication.PRESENTE,)
    assert existant.read_bytes() == b"EXISTANT"
    assert noms_pub(sorties) == [NOM_PUBLIE]
    assert fds_ouverts() == avant


def test_pub_close_du_temporaire_en_echec_sur_un_chemin_ecriture_garde_ecriture_sans_retrait(
    sorties, monkeypatch
):
    """Refus d'origine ECRITURE (lien en echec) : conserve, et aucun retrait n'est
    tente (rien n'a ete lie ; un fichier du meme nom ne doit pas etre touche)."""
    retraits = []
    vrai_unlink = os.unlink

    def espion(chemin, *a, **k):
        retraits.append(chemin)
        return vrai_unlink(chemin, *a, **k)

    monkeypatch.setattr(mg.os, "unlink", espion)
    _injecter(monkeypatch, "link", _toujours, OSError(_errno.EXDEV, "x"))
    appels = _close_echoue(monkeypatch, _est_fichier, _eio())
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert appels
    assert exc.args == (CodePublication.ECRITURE,)
    assert retraits == []
    assert fds_ouverts() == avant


def test_pub_close_du_repertoire_en_echec_apres_succes_rend_le_nom(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, est_repertoire, _eio())
    rendu = publier_sortie(sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert appels
    assert rendu == NOM_PUBLIE
    assert (sorties / NOM_PUBLIE).read_bytes() == OCTETS_PUB
    assert noms_pub(sorties) == [NOM_PUBLIE]
    assert fds_ouverts() == avant


def _prepare_presente(sorties, monkeypatch):
    (sorties / NOM_PUBLIE).write_bytes(b"EXISTANT")
    return sorties


def _prepare_ecriture(sorties, monkeypatch):
    _injecter(monkeypatch, "link", _toujours, OSError(_errno.EXDEV, "x"))
    return sorties


def _prepare_sorties(sorties, monkeypatch):
    sorties.chmod(0o770)
    return sorties


@pytest.mark.parametrize(
    "preparer,attendu",
    [
        (_prepare_presente, CodePublication.PRESENTE),
        (_prepare_ecriture, CodePublication.ECRITURE),
        (_prepare_sorties, CodePublication.SORTIES),
    ],
    ids=["presente", "ecriture", "sorties"],
)
def test_pub_close_du_repertoire_en_echec_apres_refus_garde_le_refus_d_origine(
    sorties, monkeypatch, preparer, attendu
):
    preparer(sorties, monkeypatch)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, est_repertoire, _eio())
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    assert appels
    assert exc.args == (attendu,)
    assert exc.__context__ is None and exc.__cause__ is None
    assert fds_ouverts() == avant


@pytest.mark.parametrize("existe", [True, False])
def test_pub_sortie_presente_close_du_repertoire_en_echec_garde_la_reponse(
    sorties, monkeypatch, existe
):
    if existe:
        (sorties / NOM_PUBLIE).write_bytes(b"x")
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, est_repertoire, _eio())
    rendu = sortie_presente(sorties, NOM_PUB)
    monkeypatch.undo()
    assert appels
    assert rendu is existe
    assert fds_ouverts() == avant


def test_pub_sortie_presente_close_en_echec_apres_stat_en_echec_garde_sorties(
    sorties, monkeypatch
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, est_repertoire, _eio())
    _injecter(monkeypatch, "stat", _toujours, OSError(_errno.EIO, "io"))
    exc = refus_de(sortie_presente, sorties, NOM_PUB)
    monkeypatch.undo()
    assert appels
    assert exc.args == (CodePublication.SORTIES,)
    assert fds_ouverts() == avant


def test_pub_sortie_presente_close_en_echec_sur_sorties_non_privees_garde_sorties(
    sorties, monkeypatch
):
    sorties.chmod(0o770)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    appels = _close_echoue(monkeypatch, est_repertoire, _eio())
    exc = refus_de(sortie_presente, sorties, NOM_PUB)
    monkeypatch.undo()
    assert appels
    assert exc.args == (CodePublication.SORTIES,)
    assert fds_ouverts() == avant


# Z2 : un Mapping qui leve


class _ItereEtLeve(Mapping):
    def __init__(self, erreur):
        self.erreur = erreur

    def __iter__(self):
        raise self.erreur

    def __len__(self):
        return 1

    def __getitem__(self, cle):
        raise KeyError(cle)


class _GetitemLeve(Mapping):
    def __init__(self, erreur):
        self.erreur = erreur

    def __iter__(self):
        return iter(["a"])

    def __len__(self):
        return 1

    def __getitem__(self, cle):
        raise self.erreur


@pytest.mark.parametrize("classe", [_ItereEtLeve, _GetitemLeve])
@pytest.mark.parametrize("erreur", [KeyError("TEMOIN_pub"), RuntimeError("TEMOIN_pub")])
def test_pub_un_mapping_qui_leve_est_refuse_ecriture_sans_cause_ni_rien_creer(
    sorties, classe, erreur
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    exc = refus_de(publier_sortie, sorties, NOM_PUB, classe(erreur))
    assert exc.args == (CodePublication.ECRITURE,)
    assert exc.__context__ is None and exc.__cause__ is None
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


@pytest.mark.parametrize("classe", [_ItereEtLeve, _GetitemLeve])
def test_pub_un_mapping_qui_leve_memoryerror_traverse(sorties, classe):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises(MemoryError):
        publier_sortie(sorties, NOM_PUB, classe(MemoryError()))
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant


# Z3 : cles de premier niveau


@pytest.mark.parametrize("cle", [1, True, None, 1.5], ids=repr)
def test_pub_une_cle_non_str_au_premier_niveau_est_refusee_ecriture(sorties, cle):
    exc = refus_de(publier_sortie, sorties, NOM_PUB, {cle: "v"})
    assert exc.args == (CodePublication.ECRITURE,)
    assert noms_pub(sorties) == []


def test_pub_une_cle_non_str_parmi_des_cles_str_est_refusee(sorties):
    exc = refus_de(publier_sortie, sorties, NOM_PUB, {"a": 1, 2: "v"})
    assert exc.args == (CodePublication.ECRITURE,)
    assert noms_pub(sorties) == []


def test_pub_une_cle_str_est_acceptee(sorties):
    assert publier_sortie(sorties, NOM_PUB, {"1": "v"}) == NOM_PUBLIE
    assert (sorties / NOM_PUBLIE).read_bytes() == b'{"1":"v"}'


# --- SL4b2d, P6/V5 : retirer, retour arriere borne aux references d'un essai -------


def _poser_texte(mag: Path, reference: str, octets: bytes = b"texte") -> None:
    fd = os.open(mag / reference, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    os.write(fd, octets)
    os.close(fd)


def test_retirer_ne_touche_que_les_references_donnees(mag):
    a, b, c = refs(3)
    ranger(mag, {a: "un", b: "deux", c: "trois"})
    (mag / "notes").write_bytes(b"etranger")
    assert mg.retirer(mag, [a, b]) == ()
    assert contenu(mag) == {c, "notes"}
    assert lire(mag, c) == "trois"


def test_retirer_une_reference_absente_vaut_retiree(mag):
    a, b = refs(2)
    ranger(mag, {a: "un"})
    assert mg.retirer(mag, [b, a]) == ()
    assert contenu(mag) == set()


def test_retirer_rien_ne_rend_rien(mag):
    (a,) = refs(1)
    ranger(mag, {a: "un"})
    assert mg.retirer(mag, []) == ()
    assert contenu(mag) == {a}


@pytest.mark.parametrize(
    "intruse",
    ["../magasin-voisin", "", "A" * 32, "a" * 31, "a" * 32 + "/", b"a" * 32, None, 7],
)
def test_retirer_verifie_la_grammaire_avant_tout_acces(mag, tmp_path, intruse):
    (a,) = refs(1)
    ranger(mag, {a: "un"})
    voisin = tmp_path / "magasin-voisin"
    voisin.write_bytes(b"voisin")
    with pytest.raises(MagasinRefuse):
        mg.retirer(mag, [a, intruse])
    assert contenu(mag) == {a}
    assert voisin.read_bytes() == b"voisin"


def test_retirer_un_lien_retire_le_lien_pas_sa_cible(mag, tmp_path):
    (a,) = refs(1)
    cible = tmp_path / "cible"
    cible.write_bytes(b"cible")
    os.symlink(cible, mag / a)
    assert mg.retirer(mag, [a]) == ()
    assert contenu(mag) == set()
    assert cible.read_bytes() == b"cible"


def test_retirer_dans_un_magasin_0500_rend_les_restantes_sans_lever(mag):
    a, b = refs(2)
    ranger(mag, {a: "un", b: "deux"})
    mag.chmod(0o500)
    try:
        assert mg.retirer(mag, [a, b]) == (a, b)
    finally:
        mag.chmod(0o700)
    assert contenu(mag) == {a, b}


def test_retirer_un_unlink_en_echec_ne_rend_que_lui(mag, monkeypatch):
    a, b, c = refs(3)
    ranger(mag, {a: "un", b: "deux", c: "trois"})
    vrai = os.unlink

    def unlink(chemin, *x, **kw):
        if chemin == b:
            raise OSError(errno.EIO, "retrait simule")
        return vrai(chemin, *x, **kw)

    monkeypatch.setattr(os, "unlink", unlink)
    assert mg.retirer(mag, [a, b, c]) == (b,)
    assert contenu(mag) == {b}


def test_retirer_un_fsync_en_echec_rend_aussi_les_retirees(mag, monkeypatch):
    a, b = refs(2)
    ranger(mag, {a: "un", b: "deux"})
    _tracer_fsync(monkeypatch, echec_au=1)
    assert mg.retirer(mag, [a, b]) == (a, b)


@pytest.mark.parametrize("cas", ["absent", "ouvert", "lien"])
def test_retirer_dans_un_magasin_inutilisable_rend_tout(mag, tmp_path, cas):
    (a,) = refs(1)
    ranger(mag, {a: "un"})
    chemin = mag
    if cas == "absent":
        chemin = tmp_path / "absent"
    elif cas == "ouvert":
        mag.chmod(0o750)
    else:
        chemin = tmp_path / "lien"
        chemin.symlink_to(mag, target_is_directory=True)
    try:
        assert mg.retirer(chemin, [a]) == (a,)
    finally:
        mag.chmod(0o700)
    assert contenu(mag) == {a}


def test_ranger_sortie_rend_les_references_rangees_par_cet_appel(mag):
    deja = refs(1)[0]
    _poser_texte(mag, deja)
    references: list[str] = []
    sortie = mg.ranger_sortie(
        j(ligne()), magasin=mag, document=DOCUMENT_TXT, references=references
    )
    assert references and contenu(mag) == {deja, *references}
    designees = {
        v
        for bloc in (sortie, sortie.get("ligne_bancaire") or {})
        for k, v in bloc.items()
        if k.startswith("ref_") and v is not None
    }
    assert set(references) == designees


# --- SL5a, CR6 : lire sur un FIFO nomme par une reference valide --------------------
# Contrat : registre sophia-sl5, « Contrat SL5a » (Bancs) et « CR6 ». Une ouverture
# qui bloque fait rougir le banc (echeance `SIGALRM`), elle ne le suspend pas.


@pytest.mark.parametrize("avec_ecrivain", [False, True])
def test_cr6_lire_refuse_un_fifo_sans_bloquer_avec_ou_sans_ecrivain(mag, avec_ecrivain):
    (ref,) = refs(1)
    os.mkfifo(mag / ref, 0o600)
    gc.collect()  # voir le commentaire de tete
    avant = sorted(os.listdir("/proc/self/fd"))
    ecrivain = os.open(mag / ref, os.O_RDWR | os.O_NONBLOCK) if avec_ecrivain else None
    try:
        with (
            echeance(),
            pytest.raises(MagasinRefuse, match="pas un fichier regulier") as info,
        ):
            lire(mag, ref)
    finally:
        if ecrivain is not None:
            os.close(ecrivain)
    sans_temoin(info.value, TEMOIN)
    assert info.value.__cause__ is None
    assert sorted(os.listdir("/proc/self/fd")) == avant
    assert stat.S_ISFIFO(os.lstat(mag / ref).st_mode)  # rien retire ni remplace


# --- Lot « Dettes souvenirs.py » D1 : `_lier_sortie` garde l'errno, pas `publier_sortie`
# Contrat 6 (registre sophia-v0-3, lot « Dettes souvenirs.py », cadrage expert-domaine) :
# `PublicationRefusee` inchangee, `args == (code,)`, aucun errno expose, quelle que
# soit l'etape en panne (fermeture du temporaire apres lien comprise).


@pytest.mark.parametrize(
    "nom,quand,code_errno",
    [*PANNES, ("close", _est_fichier, _errno.EIO)],
    ids=lambda x: getattr(x, "__name__", str(x)),
)
def test_dettes_publier_sortie_refuse_ecriture_sans_errno_expose(
    sorties, monkeypatch, nom, quand, code_errno
):
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    erreur = OSError(code_errno, os.strerror(code_errno))
    if nom == "close":
        appels = _close_echoue(monkeypatch, quand, erreur)
    else:
        _injecter(monkeypatch, nom, quand, erreur)
    exc = refus_de(publier_sortie, sorties, NOM_PUB, SORTIE_PUB)
    monkeypatch.undo()
    if nom == "close":
        assert appels  # la fermeture du temporaire a bien leve
    assert type(exc) is PublicationRefusee
    assert exc.args == (CodePublication.ECRITURE,)
    assert vars(exc) == {"code": CodePublication.ECRITURE}  # ni errno, ni cause
    assert exc.__cause__ is None and exc.__context__ is None
    assert noms_pub(sorties) == []
    assert fds_ouverts() == avant
