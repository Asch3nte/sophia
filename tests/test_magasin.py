"""Magasin des textes du Lecteur (contrat V0-2b2a, C3 et C6) et `ranger_sortie`.

Tout se passe sous `tmp_path` : aucun banc ne touche le repertoire personnel.
"""

import ast
import errno
import json
import os
import stat
import traceback
from pathlib import Path

import pytest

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
