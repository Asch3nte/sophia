"""Rapport de l'executant (I-1b1) : projection, budget INV-15, decodage ferme.

Ecrit depuis le contrat du registre sophia-i1 (« I-1b — Cadrage expert-domaine »,
« I-1b1 — contrat » et ses pistes), pas depuis le code. Les resultats viennent du
vrai `executant_parcours.executer` sur `tmp_path` ; les cas que le noyau ne produit
pas (incoherences, bornes) sont fabriques a la main avec les dataclasses d'I-1a.
Les references attendues sont recalculees ici par la stdlib.
"""

import hashlib
import hmac
import json
import os
import random
from datetime import UTC, datetime, timedelta, timezone

import pytest

import sophia.executant_rapport as R
from sophia.executant_noms import NomsApprouves, nom_affichable
from sophia.executant_parcours import (
    Bornes,
    CauseTroncature,
    Enfants,
    Entree,
    EntreeNommee,
    ResultatDu,
    ResultatListe,
    ResultatStat,
    TypeEntree,
    executer,
)
from sophia.executant_rapport import (
    CATEGORIES_RAPPORTEES,
    COMPTE_MAX,
    RAPPORT_MAX,
    REFUS_RAPPORTES,
    SECTIONS_GARANTIES,
    SECTIONS_MAX,
    Execution,
    MotifImpossible,
    Rapport,
    RapportImpossible,
    RapportRejete,
    RegleRapport,
    decoder_rapport,
    garde_budget,
    mesurer,
    projeter,
    serialiser,
    squelette_pire_cas,
)
from sophia.executant_reference import Cle
from sophia.executant_requete import (
    CategorieErreur,
    Cible,
    OperationA0,
    Refus,
    Requete,
    RequeteRefusee,
)
from sophia.souvenirs import longueur_echappee

OCTETS = bytes(range(32))
CLE = Cle(OCTETS)
RELEVE = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
ASTRAL = "\U0001f600"


def _ref(racine: str, *noms: bytes, octets: bytes = OCTETS) -> str:
    """Oracle independant de `executant_reference.reference` (message du contrat)."""
    message = b"sophia-exec/ref/v1\0" + racine.encode("ascii") + b"\0" + b"/".join(noms)
    return hmac.new(octets, message, hashlib.sha256).digest()[:8].hex()


def _proj(executions, approuves=(), releve=RELEVE, cle=CLE):
    return projeter(
        list(executions), cle=cle, approuves=NomsApprouves(approuves), releve=releve
    )


def _requete(operation, racine="r", *noms):
    return Requete(OperationA0(operation), racine, Cible(tuple(noms)))


def _exec(operation, fd, *noms, racine="r", **options):
    requete = _requete(operation, racine, *noms)
    try:
        issue = executer(requete, {racine: fd}, **options)
    except RequeteRefusee as refus:
        issue = refus
    return Execution(requete, issue)


def _une():
    """Une execution minimale valide (depuis K4, `projeter([])` est refuse)."""
    return Execution(_requete("stat", "r", b"x"), _stat(_e()))


@pytest.fixture
def fd(tmp_path):
    chemin = tmp_path / "r"
    chemin.mkdir()
    descripteur = os.open(chemin, os.O_RDONLY | os.O_DIRECTORY)
    yield descripteur
    os.close(descripteur)


def _fichier(tmp_path, nom, contenu=b"x", sous="r"):
    base = os.fsencode(tmp_path / sous)
    os.makedirs(base, exist_ok=True)
    with open(base + b"/" + nom, "wb") as f:
        f.write(contenu)


def _arbre_simple(tmp_path):
    _fichier(tmp_path, b"a.txt", b"abc")
    _fichier(tmp_path, b"b.txt", b"0123456789")
    _fichier(tmp_path, b"c.txt", b"0123456789")
    _fichier(tmp_path, b"f", b"1", sous="r/sous")


# --- fabrication de resultats (dataclasses d'I-1a) --------------------------


def _e(
    type_=TypeEntree.FICHIER,
    taille=1,
    mtime_ns=0,
    uid=0,
    gid=0,
    autre=False,
    enfants=None,
):
    return Entree(type_, taille, mtime_ns, uid, gid, autre, enfants)


def _rep(n=0, complet=True, **kw):
    return _e(TypeEntree.REPERTOIRE, enfants=Enfants(n, complet), **kw)


def _stat(entree, causes=(), erreurs=None):
    return ResultatStat(entree, frozenset(causes), dict(erreurs or {}))


def _liste(repertoire=None, entrees=(), omis=0, causes=(), erreurs=None):
    repertoire = repertoire or _rep(len(entrees) + omis)
    return ResultatListe(
        repertoire, tuple(entrees), omis, frozenset(causes), dict(erreurs or {})
    )


def _du(causes=(), erreurs=None, **kw):
    champs = dict.fromkeys(
        (
            "taille_apparente",
            "taille_disque",
            "repertoires",
            "fichiers",
            "liens",
            "autres",
            "doublons",
            "montages",
            "omis",
        ),
        0,
    )
    champs.update(kw)
    return ResultatDu(causes=frozenset(causes), erreurs=dict(erreurs or {}), **champs)


def _ex(operation, issue, *noms, racine="r"):
    return Execution(_requete(operation, racine, *noms), issue)


def _impossible(executions, motif, **kw):
    with pytest.raises(RapportImpossible) as info:
        _proj(executions, **kw)
    assert info.value.motif is motif
    e = info.value
    if e.regle is None:
        assert str(e) == f"rapport impossible : {motif}"
    else:  # K2 : regle et chemin du schema, jamais un nom
        assert motif is MotifImpossible.INCOHERENT
        assert str(e) == f"rapport impossible : {motif} ({e.regle} {e.chemin})"
    assert e.args == (motif,)
    return info.value


# === constantes et garde de budget ==========================================


def test_constantes():
    assert RAPPORT_MAX == 4096 - 83 - 256 == 3757
    assert SECTIONS_MAX == 8
    assert SECTIONS_GARANTIES == 4
    assert COMPTE_MAX == 2**31
    assert R.VERSION == 1
    assert R.SIGNE64_MIN == -(2**63)
    assert R.SIGNE64_MAX == 2**63 - 1
    assert R.IDENTIFIANT_MAX == 2**32 - 1
    assert R.SOMME_MAX == 2**105


def test_ensembles_de_refus_et_categories():
    assert REFUS_RAPPORTES == frozenset(Refus) - {
        Refus.ILLISIBLE,
        Refus.OPERATION_HORS_GRAMMAIRE,
        Refus.RACINE_INVALIDE,
        Refus.CIBLE_INVALIDE,
    }
    assert CATEGORIES_RAPPORTEES == frozenset(CategorieErreur) - {
        CategorieErreur.RESSOURCE,
        CategorieErreur.INTERNE,
    }


def test_garde_budget_pire_cas_et_ecart_documente():
    assert garde_budget() == mesurer(squelette_pire_cas(4)) == 3551
    assert mesurer(squelette_pire_cas(SECTIONS_GARANTIES)) <= RAPPORT_MAX
    # L'ecart documente : 5 sections pire cas ne tiennent plus.
    assert mesurer(squelette_pire_cas(5)) > RAPPORT_MAX
    assert mesurer(squelette_pire_cas(0)) < mesurer(squelette_pire_cas(1))


def test_mesurer_est_la_longueur_echappee_du_serialise():
    rapport = squelette_pire_cas(1)
    assert mesurer(rapport) == longueur_echappee(serialiser(rapport))
    assert mesurer(rapport) > len(serialiser(rapport)) - 1  # echappe les guillemets


# === serialiser =============================================================


def test_serialiser_canonique_ascii(tmp_path, fd):
    _arbre_simple(tmp_path)
    texte = serialiser(_proj([_exec("lister", fd)], [b"a.txt"]).rapport)
    assert texte.isascii()
    assert " " not in texte.replace("\\u", "")  # pas d'espace de mise en forme
    donnees = json.loads(texte)
    assert texte == json.dumps(
        donnees, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )


def test_serialiser_causes_triees_et_ne_valide_pas():
    section = R.Section(
        operation=OperationA0.DU,
        racine="r",
        cible="0" * 16,
        refus=None,
        categorie=None,
        causes=frozenset({CauseTroncature.PARCOURS, CauseTroncature.ENTREES}),
        erreurs={},
        omis=0,
        omis_minimum=False,
        omis_projection=0,
        entree=None,
        entrees=None,
        du=R.SommeDu(0, 0, 0, 0, 0, 0, 0, 0),
    )
    rapport = Rapport(7, "pas un horodatage", (section,), 0, 0)
    donnees = json.loads(serialiser(rapport))  # ne valide pas : version 7 passe
    assert donnees["version"] == 7
    assert donnees["sections"][0]["causes"] == ["entrees", "parcours"]


def test_serialiser_refuse_ce_qui_n_est_pas_un_rapport():
    class Sous(Rapport):
        pass

    for mauvais in (None, {}, "x", Sous(1, "x", (), 0, 0)):
        with pytest.raises(TypeError):
            serialiser(mauvais)


# === projeter : arguments ===================================================


def test_sans_execution_refuse():
    # K4 : un releve sans requete n'est pas un rapport « rien a signaler ».
    for vide in ([], ()):
        with pytest.raises(ValueError):
            _proj(vide)


def test_sans_execution_apres_les_types_et_le_releve():
    # Ordre du contrat : TypeError d'argument et releve invalide avant le refus du vide.
    with pytest.raises(TypeError):
        projeter([], cle=None, approuves=NomsApprouves(), releve=RELEVE)
    with pytest.raises(TypeError):
        _proj([], releve="x")
    with pytest.raises(ValueError):
        _proj([], releve=datetime(2026, 12, 1))


def test_projeter_conteneur_a_metaclasse_eq_vraie_refuse_sans_code_appelant():
    # r54 : `Meta.__eq__` rend True ; un `type(x) in (tuple, list)` y tomberait.
    appels = []

    class Meta(type):
        def __eq__(cls, autre):
            appels.append("Meta.__eq__")
            return True

        __hash__ = type.__hash__

    class Faux(metaclass=Meta):
        def __iter__(self):
            appels.append("__iter__")
            yield _une()

        def __len__(self):
            appels.append("__len__")
            return 1

    with pytest.raises(TypeError):
        projeter(Faux(), cle=CLE, approuves=NomsApprouves(), releve=RELEVE)
    assert appels == []


def test_executions_tuple_ou_liste_seulement(tmp_path, fd):
    _arbre_simple(tmp_path)
    une = _exec("stat", fd, b"a.txt")
    assert projeter((une,), cle=CLE, approuves=NomsApprouves(), releve=RELEVE).rapport
    assert projeter([une], cle=CLE, approuves=NomsApprouves(), releve=RELEVE).rapport
    for mauvais in ((x for x in [une]), iter([une]), "x", None, [une, "x"], [None]):
        with pytest.raises(TypeError):
            projeter(mauvais, cle=CLE, approuves=NomsApprouves(), releve=RELEVE)


def test_cle_et_approuves_mal_types():
    for cle in (OCTETS, "x", None):
        with pytest.raises(TypeError):
            projeter([], cle=cle, approuves=NomsApprouves(), releve=RELEVE)
    for approuves in (frozenset(), {b"a"}, [b"a"], None):
        with pytest.raises(TypeError):
            projeter([], cle=CLE, approuves=approuves, releve=RELEVE)


def test_arguments_nommes_seulement():
    with pytest.raises(TypeError):
        projeter([], CLE, NomsApprouves(), RELEVE)  # type: ignore[misc]


def test_requete_mal_typee():
    faux = Execution(object(), _stat(_e()))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        _proj([faux])


def test_releve_utc_a_la_seconde():
    p = _proj([_une()], releve=datetime(2026, 12, 1, 12, 0, 0, 999999, tzinfo=UTC))
    assert p.rapport.releve == "2026-12-01T12:00:00Z"


def test_releve_fuseau_converti():
    plus2 = timezone(timedelta(hours=2))
    p = _proj([_une()], releve=datetime(2026, 12, 1, 14, 30, 5, 5, tzinfo=plus2))
    assert p.rapport.releve == "2026-12-01T12:30:05Z"
    moins = timezone(timedelta(hours=-5, minutes=-30))
    assert _proj(
        [_une()], releve=datetime(2026, 12, 1, 0, 0, tzinfo=moins)
    ).rapport.releve == ("2026-12-01T05:30:00Z")


def test_releve_naif_refuse():
    with pytest.raises(ValueError):
        _proj([_une()], releve=datetime(2026, 12, 1, 12, 0, 0))


def test_releve_hors_grammaire_apres_conversion():
    plus1 = timezone(timedelta(hours=1))
    with pytest.raises(ValueError):
        _proj([_une()], releve=datetime(1, 1, 1, 0, 0, tzinfo=plus1))


def test_releve_pas_un_datetime_ou_sous_classe():
    class Sous(datetime):
        pass

    for mauvais in ("2026-12-01T12:00:00Z", 0, None, Sous(2026, 12, 1, tzinfo=UTC)):
        with pytest.raises(TypeError):
            _proj([_une()], releve=mauvais)


def test_horloge_injectee_pas_d_horloge_reelle():
    a = _proj([_une()], releve=datetime(2000, 1, 1, tzinfo=UTC))
    b = _proj([_une()], releve=datetime(2000, 1, 1, tzinfo=UTC))
    assert a.rapport.releve == "2000-01-01T00:00:00Z" == b.rapport.releve


# === projeter : sections reelles ============================================


def test_stat_fichier_reel(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj([_exec("stat", fd, b"a.txt")])
    (section,) = p.rapport.sections
    cible = _ref("r", b"a.txt")
    assert section.operation is OperationA0.STAT
    assert section.racine == "r"
    assert section.cible == cible
    assert section.refus is None and section.categorie is None
    assert section.omis is None and section.omis_minimum is None
    assert section.omis_projection == 0
    assert section.entrees is None and section.du is None
    assert section.causes == frozenset() and dict(section.erreurs) == {}
    e = section.entree
    assert e.ref == cible
    assert e.type is TypeEntree.FICHIER
    assert e.taille == 3
    assert e.mtime == int(os.stat(tmp_path / "r" / "a.txt").st_mtime_ns // 10**9)
    assert e.enfants is None and e.enfants_complet is None
    assert e.nom is None
    assert dict(p.noms) == {cible: ("r", (b"a.txt",))}


def test_stat_repertoire_reel_porte_ses_enfants(tmp_path, fd):
    _arbre_simple(tmp_path)
    e = _proj([_exec("stat", fd, b"sous")]).rapport.sections[0].entree
    assert e.type is TypeEntree.REPERTOIRE
    assert (e.enfants, e.enfants_complet) == (1, True)


def test_stat_de_la_racine_pas_de_nom(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj([_exec("stat", fd)], [b"a.txt"])
    (s,) = p.rapport.sections
    assert s.cible == _ref("r")
    assert s.entree.nom is None
    assert dict(p.noms) == {_ref("r"): ("r", ())}


def test_du_reel(tmp_path, fd):
    _arbre_simple(tmp_path)
    resultat = executer(_requete("du"), {"r": fd})
    (s,) = _proj([_exec("du", fd)]).rapport.sections
    assert s.operation is OperationA0.DU
    assert s.entree is None and s.entrees is None
    assert s.omis == resultat.omis == 0
    assert s.omis_minimum is False
    assert s.omis_projection == 0
    d = s.du
    assert (d.taille_apparente, d.taille_disque) == (
        resultat.taille_apparente,
        resultat.taille_disque,
    )
    assert (d.repertoires, d.fichiers, d.liens, d.autres, d.doublons, d.montages) == (
        resultat.repertoires,
        resultat.fichiers,
        resultat.liens,
        resultat.autres,
        resultat.doublons,
        resultat.montages,
    )
    assert d.fichiers == 4


def test_lister_reel_ordre_taille_decroissante_puis_reference(tmp_path, fd):
    _arbre_simple(tmp_path)
    resultat = executer(_requete("lister"), {"r": fd})
    p = _proj([_exec("lister", fd)])
    (s,) = p.rapport.sections
    assert s.entree.ref == s.cible == _ref("r")
    assert s.entree.type is TypeEntree.REPERTOIRE
    assert s.omis == 0 and s.omis_minimum is False and s.omis_projection == 0
    attendu = sorted((-e.entree.taille, _ref("r", e.nom)) for e in resultat.entrees)
    assert [(-e.taille, e.ref) for e in s.entrees] == attendu
    # b.txt et c.txt : meme taille, departages par la reference croissante.
    memes = [e.ref for e in s.entrees if e.taille == 10]
    assert memes == sorted([_ref("r", b"b.txt"), _ref("r", b"c.txt")])
    assert {e.ref for e in s.entrees} == {_ref("r", n.nom) for n in resultat.entrees}
    assert dict(p.noms) == {
        _ref("r"): ("r", ()),
        **{_ref("r", e.nom): ("r", (e.nom,)) for e in resultat.entrees},
    }


def test_lister_sous_repertoire_references_de_chemin_complet(tmp_path, fd):
    _arbre_simple(tmp_path)
    (s,) = _proj([_exec("lister", fd, b"sous")]).rapport.sections
    assert s.cible == _ref("r", b"sous")
    assert [e.ref for e in s.entrees] == [_ref("r", b"sous", b"f")]


def test_lister_omis_minimum_quand_enfants_incomplets(tmp_path, fd):
    for i in range(5):
        _fichier(tmp_path, b"f%d" % i)
    ex = _exec("lister", fd, bornes=Bornes(parcours=2))
    assert ex.issue.repertoire.enfants.complet is False
    (s,) = _proj([ex]).rapport.sections
    assert s.omis_minimum is True
    assert s.entree.enfants_complet is False
    assert s.entree.enfants == len(s.entrees) + s.omis_projection + s.omis


def test_lister_omis_du_noyau_distinct_de_omis_projection(tmp_path, fd):
    for i in range(7):
        _fichier(tmp_path, b"f%d" % i)
    ex = _exec("lister", fd, bornes=Bornes(entrees=3))
    (s,) = _proj([ex]).rapport.sections
    assert s.omis == ex.issue.omis == 4
    assert s.omis_projection == 0  # jamais additionne a omis
    assert len(s.entrees) == 3
    assert s.entree.enfants == 7


def test_causes_et_erreurs_reportees(tmp_path, fd):
    for i in range(5):
        _fichier(tmp_path, b"f%d" % i)
    ex = _exec("du", fd, bornes=Bornes(parcours=2))
    assert CauseTroncature.PARCOURS in ex.issue.causes
    (s,) = _proj([ex]).rapport.sections
    assert s.causes == ex.issue.causes


def test_refus_cible_inaccessible_porte_la_categorie(fd):
    ex = _exec("stat", fd, b"absente")
    assert isinstance(ex.issue, RequeteRefusee)
    (s,) = _proj([ex]).rapport.sections
    assert s.refus is Refus.CIBLE_INACCESSIBLE
    assert s.categorie is CategorieErreur.DISPARUE
    assert s.cible == _ref("r", b"absente")
    assert s.causes == frozenset() and dict(s.erreurs) == {}
    assert s.omis is None and s.omis_minimum is None and s.omis_projection == 0
    assert s.entree is None and s.entrees is None and s.du is None


def test_refus_sans_categorie_et_nom_de_cible_jamais_montre(tmp_path):
    ex = Execution(
        _requete("lister", "inconnue", b"x"), RequeteRefusee(Refus.RACINE_INCONNUE)
    )
    p = _proj([ex], [b"x"])
    (s,) = p.rapport.sections
    assert s.refus is Refus.RACINE_INCONNUE and s.categorie is None
    assert s.cible == _ref("inconnue", b"x")
    assert _ref("inconnue", b"x") in p.noms


@pytest.mark.parametrize("refus", sorted(REFUS_RAPPORTES - {Refus.CIBLE_INACCESSIBLE}))
def test_tout_refus_rapporte_est_projetable(refus):
    ex = Execution(_requete("stat", "r", b"x"), RequeteRefusee(refus))
    (s,) = _proj([ex]).rapport.sections
    assert s.refus is refus


@pytest.mark.parametrize("categorie", sorted(CATEGORIES_RAPPORTEES))
def test_toute_categorie_rapportee_est_projetable(categorie):
    ex = Execution(
        _requete("stat", "r", b"x"),
        RequeteRefusee(Refus.CIBLE_INACCESSIBLE, categorie),
    )
    (s,) = _proj([ex]).rapport.sections
    assert s.categorie is categorie


@pytest.mark.parametrize(
    "refus",
    [
        Refus.ILLISIBLE,
        Refus.OPERATION_HORS_GRAMMAIRE,
        Refus.RACINE_INVALIDE,
        Refus.CIBLE_INVALIDE,
    ],
)
def test_refus_de_decodage_est_incoherent(refus):
    ex = Execution(_requete("stat", "r", b"x"), RequeteRefusee(refus))
    _impossible([ex], MotifImpossible.INCOHERENT)


def test_sections_dans_l_ordre_des_executions(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj(
        [_exec("du", fd), _exec("stat", fd, b"a.txt"), _exec("lister", fd, b"sous")]
    )
    assert [s.operation for s in p.rapport.sections] == [
        OperationA0.DU,
        OperationA0.STAT,
        OperationA0.LISTER,
    ]
    assert p.rapport.omis_sections == 0


def test_meme_cible_deux_fois_pas_de_collision(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj([_exec("stat", fd, b"a.txt"), _exec("stat", fd, b"a.txt")])
    assert p.rapport.sections[0].cible == p.rapport.sections[1].cible


def test_stat_d_une_entree_aussi_listee_une_seule_reference(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj([_exec("lister", fd), _exec("stat", fd, b"a.txt")])
    assert p.rapport.sections[1].cible in {e.ref for e in p.rapport.sections[0].entrees}


# === noms ===================================================================


def test_nom_seulement_si_approuve(tmp_path, fd):
    for nom in (b"visible.txt", b"cache.txt"):
        _fichier(tmp_path, nom)
    p = _proj([_exec("lister", fd)], [b"visible.txt"])
    noms = {e.ref: e.nom for e in p.rapport.sections[0].entrees}
    assert noms == {
        _ref("r", b"visible.txt"): "visible.txt",
        _ref("r", b"cache.txt"): None,
    }
    assert "cache.txt" not in serialiser(p.rapport)


def test_sans_approbation_aucun_nom_dans_le_rapport(tmp_path, fd):
    _fichier(tmp_path, b"secret-nom.txt")
    p = _proj([_exec("lister", fd), _exec("stat", fd, b"secret-nom.txt")])
    texte = serialiser(p.rapport)
    assert "secret" not in texte
    assert all(e.nom is None for e in p.rapport.sections[0].entrees)
    assert p.rapport.noms_omis == 0


def test_nom_de_la_cible_stat_et_lister(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj(
        [_exec("stat", fd, b"a.txt"), _exec("lister", fd, b"sous"), _exec("stat", fd)],
        [b"a.txt", b"sous"],
    )
    s0, s1, s2 = p.rapport.sections
    assert s0.entree.nom == "a.txt"
    assert s1.entree.nom == "sous"
    assert s2.entree.nom is None
    assert p.rapport.noms_omis == 0


def test_nom_approuve_sous_toute_racine(tmp_path):
    for racine in ("r", "s"):
        _fichier(tmp_path, b"partage.txt", sous=racine)
    fds = {
        racine: os.open(tmp_path / racine, os.O_RDONLY | os.O_DIRECTORY)
        for racine in ("r", "s")
    }
    try:
        exs = [
            Execution(
                _requete("stat", r, b"partage.txt"),
                executer(_requete("stat", r, b"partage.txt"), fds),
            )
            for r in ("r", "s")
        ]
    finally:
        for d in fds.values():
            os.close(d)
    p = _proj(exs, [b"partage.txt"])
    assert [s.entree.nom for s in p.rapport.sections] == ["partage.txt", "partage.txt"]
    assert p.rapport.sections[0].cible != p.rapport.sections[1].cible


def test_approbation_octets_exacts_nfc_nfd_casse(tmp_path, fd):
    import unicodedata

    nfc = unicodedata.normalize("NFC", "é").encode()
    nfd = unicodedata.normalize("NFD", "é").encode()
    for nom in (nfc, nfd, b"Casse", b"casse"):
        _fichier(tmp_path, nom)
    p = _proj([_exec("lister", fd)], [nfc, b"casse"])
    noms = {e.ref: e.nom for e in p.rapport.sections[0].entrees}
    assert noms[_ref("r", nfc)] == "é"
    assert noms[_ref("r", nfd)] is None
    assert noms[_ref("r", b"casse")] == "casse"
    assert noms[_ref("r", b"Casse")] is None


def test_nom_non_utf8_jamais_montre_et_reference_stable(tmp_path, fd):
    _fichier(tmp_path, b"\xff\xfe\x1b]52;c;Zm9v\x07")
    p = _proj([_exec("lister", fd)])
    (e,) = p.rapport.sections[0].entrees
    assert e.nom is None
    assert e.ref == _ref("r", b"\xff\xfe\x1b]52;c;Zm9v\x07")
    texte = serialiser(p.rapport)
    assert "\\u001b" not in texte and "\\ufffd" not in texte and "\\udc" not in texte


def test_noms_omis_zero_quand_tout_tient(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj([_exec("stat", fd, b"a.txt")], [b"a.txt"])
    assert p.rapport.noms_omis == 0
    assert p.rapport.sections[0].entree.nom == "a.txt"


# === collisions =============================================================


def test_collision_de_reference_rien_n_est_rendu(tmp_path, fd, monkeypatch):
    _arbre_simple(tmp_path)
    monkeypatch.setattr(R, "reference", lambda cle, racine, comp: "0" * 16)
    exs = [_exec("stat", fd, b"a.txt"), _exec("stat", fd, b"b.txt")]
    e = _impossible(exs, MotifImpossible.COLLISION_REFERENCE)
    assert "a.txt" not in str(e) and "0000" not in str(e)


def test_collision_entre_cible_et_entree(tmp_path, fd, monkeypatch):
    _fichier(tmp_path, b"a.txt")
    monkeypatch.setattr(R, "reference", lambda cle, racine, comp: "1" * 16)
    _impossible([_exec("lister", fd)], MotifImpossible.COLLISION_REFERENCE)


def test_collision_meme_chemin_constante_est_admise(tmp_path, fd, monkeypatch):
    _fichier(tmp_path, b"a.txt")
    monkeypatch.setattr(R, "reference", lambda cle, racine, comp: "1" * 16)
    p = _proj([_exec("stat", fd, b"a.txt"), _exec("stat", fd, b"a.txt")])
    assert len(p.rapport.sections) == 2


def test_collision_sur_entree_retiree_par_le_budget(tmp_path, fd, monkeypatch):
    # 40 noms astraux approuves : la plupart sont retirees par le budget, mais la
    # collision se juge AVANT le budget, sur toutes les entrees.
    vrai = R.reference
    noms = [(ASTRAL * 62 + chr(0x20000 + i)).encode() for i in range(40)]
    for i, nom in enumerate(noms):
        _fichier(tmp_path, nom, b"x" * i)
    victime = noms[0]  # le plus petit : dernier dans l'ordre (taille desc)

    def truquee(cle, racine, comp):
        if comp == (victime,):
            return vrai(cle, racine, ())
        return vrai(cle, racine, comp)

    monkeypatch.setattr(R, "reference", truquee)
    _impossible(
        [_exec("lister", fd)], MotifImpossible.COLLISION_REFERENCE, approuves=noms
    )


def test_executions_au_dela_de_sections_max_sans_reference_ni_collision(
    tmp_path, fd, monkeypatch
):
    _arbre_simple(tmp_path)
    appels = []
    vrai = R.reference

    def espion(cle, racine, comp):
        appels.append(comp)
        return vrai(cle, racine, comp)

    monkeypatch.setattr(R, "reference", espion)
    exs = [_exec("stat", fd, b"a.txt")] * SECTIONS_MAX + [_exec("stat", fd, b"b.txt")]
    p = _proj(exs)
    assert (b"b.txt",) not in appels
    assert p.rapport.omis_sections == 1


# === incoherences et bornes (resultats fabriques) ===========================


@pytest.mark.parametrize(
    "execution",
    [
        _ex("lister", _stat(_e())),
        _ex("lister", _du()),
        _ex("stat", _liste()),
        _ex("stat", _du()),
        _ex("du", _stat(_e())),
        _ex("du", _liste()),
        _ex("stat", None),
        _ex("stat", "texte"),
        # repertoire de lister pas repertoire / autre montage
        _ex("lister", _liste(_e(TypeEntree.FICHIER))),
        _ex("lister", _liste(_e(TypeEntree.REPERTOIRE, autre=True))),
        # decompte
        _ex("lister", _liste(_rep(5), (), omis=0)),
        _ex("lister", _liste(_rep(0), (EntreeNommee(b"x", _e()),), omis=0)),
        # enfants : non-repertoire avec enfants, repertoire sans
        _ex("stat", _stat(_e(TypeEntree.FICHIER, enfants=Enfants(0, True)))),
        _ex("stat", _stat(_e(TypeEntree.REPERTOIRE))),
        _ex(
            "stat",
            _stat(_e(TypeEntree.REPERTOIRE, autre=True, enfants=Enfants(0, True))),
        ),
        # Entree / Enfants / EntreeNommee mal types
        _ex("stat", _stat("pas une entree")),
        _ex("stat", _stat(_e(TypeEntree.REPERTOIRE, enfants=(0, True)))),
        _ex("lister", _liste(_rep(1), ((b"x", _e()),))),
        _ex("stat", _stat(_e("fichier"))),
        # categorie fatale ou non enumeree
        _ex(
            "stat",
            _stat(_e(), {CauseTroncature.ERREUR}, {CategorieErreur.RESSOURCE: 1}),
        ),
        _ex(
            "stat", _stat(_e(), {CauseTroncature.ERREUR}, {CategorieErreur.INTERNE: 1})
        ),
        _ex("stat", _stat(_e(), {CauseTroncature.ERREUR}, {"acces": 1})),
        # nom d'entree non composant_admis
        *[
            _ex("lister", _liste(_rep(1), (EntreeNommee(nom, _e()),)))
            for nom in (b"", b".", b"..", b"a/b", b"a\0b", b"n" * 256, "str")
        ],
        # rapport final non relu par le decodeur : erreurs sans cause, causes exclusives
        _ex("stat", _stat(_e(), (), {CategorieErreur.ACCES: 1})),
        _ex("stat", _stat(_e(), {CauseTroncature.ERREUR}, {})),
        _ex(
            "stat",
            _stat(_e(), {CauseTroncature.MODIFIE, CauseTroncature.NON_REVERIFIE}),
        ),
        _ex(
            "stat",
            _stat(_e(), {CauseTroncature.ECHEANCE, CauseTroncature.NON_REVERIFIE}),
        ),
    ],
)
def test_resultat_incoherent(execution):
    e = _impossible([execution], MotifImpossible.INCOHERENT)
    assert e.__cause__ is None


@pytest.mark.parametrize(
    "issue",
    [
        _stat(_e(taille=2**63)),
        _stat(_e(taille=-(2**63) - 1)),
        _stat(_e(uid=-1)),
        _stat(_e(uid=2**32)),
        _stat(_e(gid=-1)),
        _stat(_e(gid=2**32)),
        _stat(_e(mtime_ns=(2**63) * 10**9)),
        _stat(_e(mtime_ns=-(2**63) * 10**9 - 1)),
        _stat(_rep(2**31 + 1)),
        _stat(_rep(-1)),
        _stat(_e(), {CauseTroncature.ERREUR}, {CategorieErreur.ACCES: 0}),
        _stat(_e(), {CauseTroncature.ERREUR}, {CategorieErreur.ACCES: 2**31 + 1}),
        _du(omis=2**31 + 1),
        _du(omis=-1),
        _du(fichiers=2**31 + 1),
        _du(montages=-1),
        _du(taille_apparente=2**105 + 1),
        _du(taille_disque=-(2**105) - 1),
    ],
)
def test_entier_hors_borne(issue):
    operation = "du" if isinstance(issue, ResultatDu) else "stat"
    _impossible([_ex(operation, issue)], MotifImpossible.HORS_BORNE)


def test_lister_omis_hors_borne():
    exe = _ex("lister", _liste(_rep(2**31 + 1), omis=2**31 + 1))
    _impossible([exe], MotifImpossible.HORS_BORNE)


@pytest.mark.parametrize(
    "issue",
    [
        _stat(
            _e(
                taille=2**63 - 1,
                mtime_ns=(2**63 - 1) * 10**9 + 999_999_999,
                uid=2**32 - 1,
                gid=2**32 - 1,
            )
        ),
        _stat(_e(taille=-(2**63), mtime_ns=-(2**63) * 10**9, uid=0, gid=0)),
        _stat(_rep(2**31)),
        _stat(_e(), {CauseTroncature.ERREUR}, {CategorieErreur.ACCES: 2**31}),
        _du(
            omis=2**31, fichiers=2**31, taille_apparente=2**105, taille_disque=-(2**105)
        ),
    ],
)
def test_entier_a_la_borne_accepte(issue):
    operation = "du" if isinstance(issue, ResultatDu) else "stat"
    p = _proj([_ex(operation, issue)])
    assert decoder_rapport(serialiser(p.rapport)) == p.rapport


@pytest.mark.parametrize(
    ("mtime_ns", "attendu"),
    [
        (0, 0),
        (999_999_999, 0),
        (10**9, 1),
        (1_999_999_999, 1),
        (-1, -1),
        (-(10**9), -1),
        (-(10**9) - 1, -2),
        (1_700_000_000_123_456_789, 1_700_000_000),
    ],
)
def test_mtime_plancher_signe(mtime_ns, attendu):
    (s,) = _proj([_ex("stat", _stat(_e(mtime_ns=mtime_ns)))]).rapport.sections
    assert s.entree.mtime == attendu


def test_enfants_complet_faux_projete():
    (s,) = _proj([_ex("stat", _stat(_rep(3, complet=False)))]).rapport.sections
    assert (s.entree.enfants, s.entree.enfants_complet) == (3, False)


def test_autre_montage_repertoire_sans_enfants():
    (s,) = _proj(
        [_ex("stat", _stat(_e(TypeEntree.REPERTOIRE, autre=True)))]
    ).rapport.sections
    assert s.entree.autre_montage is True
    assert s.entree.enfants is None and s.entree.enfants_complet is None


# === budget INV-15 ==========================================================


def _pire_du(i):
    q = 2**105
    return _ex(
        "du",
        _du(
            causes=set(CauseTroncature) - {CauseTroncature.NON_REVERIFIE},
            erreurs=dict.fromkeys(CATEGORIES_RAPPORTEES, 2**31),
            taille_apparente=-q,
            taille_disque=-q,
            repertoires=2**31,
            fichiers=2**31,
            liens=2**31,
            autres=2**31,
            doublons=2**31,
            montages=2**31,
            omis=2**31,
        ),
        b"c%d" % i,
        racine="a" * 64,
    )


def _pire_stat(i):
    return _ex(
        "stat",
        _stat(
            _rep(
                2**31,
                False,
                taille=-(2**63),
                mtime_ns=-(2**63) * 10**9,
                uid=2**32 - 1,
                gid=2**32 - 1,
            ),
            set(CauseTroncature) - {CauseTroncature.NON_REVERIFIE},
            dict.fromkeys(CATEGORIES_RAPPORTEES, 2**31),
        ),
        b"c%d" % i,
        racine="a" * 64,
    )


def _pire_lister(i):
    return _ex(
        "lister",
        _liste(
            _rep(
                2**31,
                False,
                taille=-(2**63),
                mtime_ns=-(2**63) * 10**9,
                uid=2**32 - 1,
                gid=2**32 - 1,
            ),
            (),
            omis=2**31,
            causes=set(CauseTroncature) - {CauseTroncature.NON_REVERIFIE},
            erreurs=dict.fromkeys(CATEGORIES_RAPPORTEES, 2**31),
        ),
        b"c%d" % i,
        racine="a" * 64,
    )


def _pire_refus(i):
    return Execution(
        _requete("stat", "a" * 64, b"c%d" % i),
        RequeteRefusee(Refus.CIBLE_INACCESSIBLE, CategorieErreur.NOM_TROP_LONG),
    )


FORMES = [_pire_du, _pire_stat, _pire_lister, _pire_refus]


@pytest.mark.parametrize("forme", FORMES, ids=lambda f: f.__name__)
def test_pire_cas_garanti_tient(forme):
    p = _proj([forme(i) for i in range(SECTIONS_GARANTIES)])
    assert len(p.rapport.sections) == SECTIONS_GARANTIES
    assert p.rapport.omis_sections == 0
    assert mesurer(p.rapport) <= RAPPORT_MAX
    assert decoder_rapport(serialiser(p.rapport)) == p.rapport


def test_pire_cas_garanti_melange():
    for decalage in range(4):
        exs = [FORMES[(i + decalage) % 4](i) for i in range(4)]
        p = _proj(exs)
        assert p.rapport.omis_sections == 0 and len(p.rapport.sections) == 4


@pytest.mark.parametrize("forme", FORMES, ids=lambda f: f.__name__)
def test_au_dela_des_garanties_jamais_de_troncature_muette(forme):
    exs = [forme(i) for i in range(SECTIONS_MAX)]
    p = _proj(exs)
    publiees = len(p.rapport.sections)
    assert SECTIONS_GARANTIES <= publiees <= SECTIONS_MAX
    if forme is not _pire_refus:  # un refus pire cas est plus court : 8 tiennent
        assert publiees < SECTIONS_MAX
    assert p.rapport.omis_sections == SECTIONS_MAX - publiees
    assert mesurer(p.rapport) <= RAPPORT_MAX
    # Les sections publiees sont un prefixe, dans l'ordre.
    assert [s.cible for s in p.rapport.sections] == [
        _ref("a" * 64, b"c%d" % i) for i in range(publiees)
    ]
    assert decoder_rapport(serialiser(p.rapport)) == p.rapport


def test_omis_sections_compte_aussi_les_executions_non_examinees():
    exs = [_pire_du(i) for i in range(12)]
    p = _proj(exs)
    publiees = len(p.rapport.sections)
    assert p.rapport.omis_sections == 12 - publiees
    assert publiees < SECTIONS_MAX


def test_neuf_executions_legeres_huit_examinees(tmp_path, fd):
    _arbre_simple(tmp_path)
    p = _proj([_exec("stat", fd, b"a.txt")] * 9)
    assert len(p.rapport.sections) == 8
    assert p.rapport.omis_sections == 1


def test_noms_omis_exact_quand_le_nom_ne_tient_pas():
    long = (ASTRAL * 63).encode()
    court = b"a"
    base = [_pire_du(i) for i in range(3)]
    stat_long = _ex("stat", _stat(_e(taille=5)), long, racine="a" * 64)
    stat_court = _ex("stat", _stat(_e(taille=5)), court, racine="a" * 64)
    sans = _proj([*base, stat_long])  # aucun nom approuve : reference seule
    assert sans.rapport.noms_omis == 0
    assert sans.rapport.sections[3].entree.nom is None
    # Le nom astral de 63 caracteres (756 echappes) ne tient pas apres 3 sections pire cas.
    p = _proj([*base, stat_long], [long])
    assert len(p.rapport.sections) == 4
    assert p.rapport.sections[3].entree.nom is None
    assert p.rapport.noms_omis == 1
    assert mesurer(p.rapport) <= RAPPORT_MAX
    # Un nom court tient.
    q = _proj([*base, stat_court], [court])
    assert q.rapport.sections[3].entree.nom == "a"
    assert q.rapport.noms_omis == 0


def test_noms_omis_compte_les_noms_non_retenus_un_a_un():
    base = [_pire_du(i) for i in range(2)]
    exs = [
        *base,
        *[
            _ex("stat", _stat(_e()), bytes([97 + i]) * 3, racine="a" * 64)
            for i in range(2)
        ],
    ]
    p = _proj(exs, [bytes([97]) * 3, bytes([98]) * 3])
    montres = sum(s.entree.nom is not None for s in p.rapport.sections[2:])
    assert montres + p.rapport.noms_omis == 2


def _arbre_astral(tmp_path, n=256, sous="r"):
    noms = []
    for i in range(n):
        nom = (ASTRAL * 62 + chr(0x20000 + i)).encode()
        _fichier(tmp_path, nom, b"x" * (i % 7), sous=sous)
        noms.append(nom)
    return noms


def _sections_lister(tmp_path):
    return _arbre_astral(tmp_path)


def test_lister_256_noms_astraux_approuves_tient_et_compte(tmp_path, fd):
    noms = _arbre_astral(tmp_path)
    ex = _exec("lister", fd)
    assert len(ex.issue.entrees) == 256
    p = _proj([ex], noms)
    (s,) = p.rapport.sections
    k = len(s.entrees)
    assert 0 < k < 256
    assert s.omis_projection == 256 - k
    assert s.omis == 0
    assert mesurer(p.rapport) <= RAPPORT_MAX
    assert s.entree.enfants == k + s.omis_projection + s.omis
    # Entrees publiees = prefixe de l'ordre (taille desc, ref), noms compris (atomique).
    ordre = sorted(
        (-e.entree.taille, _ref("r", e.nom), e.nom) for e in ex.issue.entrees
    )
    assert [(-e.taille, e.ref) for e in s.entrees] == [(t, r) for t, r, _ in ordre[:k]]
    assert [e.nom for e in s.entrees] == [nom_affichable(n) for _, _, n in ordre[:k]]
    assert all(e.nom is not None for e in s.entrees)
    assert set(p.noms) == {s.cible} | {e.ref for e in s.entrees}
    # Maximalite : l'entree suivante ne tenait pas.
    _, _, suivante = ordre[k]
    plus = R.EntreeRapport(
        ref=_ref("r", suivante),
        type=TypeEntree.FICHIER,
        taille=-ordre[k][0],
        mtime=0,
        uid=0,
        gid=0,
        autre_montage=False,
        enfants=None,
        enfants_complet=None,
        nom=nom_affichable(suivante),
    )
    from dataclasses import replace

    plus_grand = replace(
        p.rapport,
        sections=(
            replace(
                s, entrees=(*s.entrees, plus), omis_projection=s.omis_projection - 1
            ),
        ),
    )
    assert mesurer(plus_grand) > RAPPORT_MAX


def test_noms_astraux_sans_approbation_tout_tient_en_entrees_courtes(tmp_path, fd):
    _arbre_astral(tmp_path, 60)
    p = _proj([_exec("lister", fd)])
    s = p.rapport.sections[0]
    assert s.omis_projection + len(s.entrees) == 60
    assert all(e.nom is None for e in s.entrees)
    assert mesurer(p.rapport) <= RAPPORT_MAX


def test_repartition_rang_par_rang_entre_sections(tmp_path):
    for sous in ("r", "s"):
        for i in range(60):
            _fichier(tmp_path, b"fichier-%03d" % i, b"x" * 100, sous=sous)
    fds = {s: os.open(tmp_path / s, os.O_RDONLY | os.O_DIRECTORY) for s in ("r", "s")}
    try:
        exs = [
            Execution(_requete("lister", s), executer(_requete("lister", s), fds))
            for s in ("r", "s")
        ]
    finally:
        for d in fds.values():
            os.close(d)
    p = _proj(exs)
    a, b = (len(s.entrees) for s in p.rapport.sections)
    assert a > 0 and b > 0, "une section ne prend pas tout le budget"
    assert abs(a - b) <= 1 and a >= b
    for s in p.rapport.sections:
        assert s.omis_projection + len(s.entrees) == 60
    assert mesurer(p.rapport) <= RAPPORT_MAX


def test_noms_hostiles_approuves_serialisation_tient(tmp_path, fd):
    noms = []
    motifs = ['"', "\\", '"\\', "é", ASTRAL, "<>&'", "\u00a0"]
    for i, motif in enumerate(motifs * 6):
        nom = (motif * 20 + chr(0x4E00 + i))[:60].encode()
        noms.append(nom)
        _fichier(tmp_path, nom, b"x" * i)
    approuvables = [n for n in noms if nom_affichable(n) is not None]
    assert approuvables
    p = _proj([_exec("lister", fd)], approuvables)
    texte = serialiser(p.rapport)
    assert texte.isascii()
    assert longueur_echappee(texte) <= RAPPORT_MAX
    assert decoder_rapport(texte) == p.rapport
    montres = [e.nom for e in p.rapport.sections[0].entrees if e.nom]
    assert montres


def test_depassement_si_le_garde_est_contourne(tmp_path, fd, monkeypatch):
    noms = _arbre_astral(tmp_path, 40)
    monkeypatch.setattr(R, "mesurer", lambda rapport: 0)
    _impossible([_exec("lister", fd)], MotifImpossible.DEPASSEMENT, approuves=noms)


def test_incoherent_si_le_rapport_final_ne_se_relit_pas(tmp_path, fd, monkeypatch):
    _arbre_simple(tmp_path)

    def rejet(brut):
        raise RapportRejete(RegleRapport.VALEUR, "$")

    monkeypatch.setattr(R, "decoder_rapport", rejet)
    _impossible([_exec("stat", fd, b"a.txt")], MotifImpossible.INCOHERENT)
    monkeypatch.setattr(R, "decoder_rapport", lambda brut: Rapport(1, "x", (), 0, 0))
    _impossible([_exec("stat", fd, b"a.txt")], MotifImpossible.INCOHERENT)


# === Projection, repr, fuites ===============================================


def test_projection_noms_exactement_les_refs_publiees_et_immuable(tmp_path, fd):
    _arbre_simple(tmp_path)
    refus = Execution(
        _requete("stat", "r", b"absent"),
        RequeteRefusee(Refus.CIBLE_INACCESSIBLE, CategorieErreur.DISPARUE),
    )
    p = _proj([_exec("lister", fd, b"sous"), refus, _exec("stat", fd, b"a.txt")])
    assert dict(p.noms) == {
        _ref("r", b"sous"): ("r", (b"sous",)),
        _ref("r", b"sous", b"f"): ("r", (b"sous", b"f")),
        _ref("r", b"absent"): ("r", (b"absent",)),
        _ref("r", b"a.txt"): ("r", (b"a.txt",)),
    }
    with pytest.raises(TypeError):
        p.noms["x"] = ("r", ())  # type: ignore[index]


def test_projection_ne_garde_pas_les_entrees_retirees(tmp_path, fd):
    noms = _arbre_astral(tmp_path, 40)
    p = _proj([_exec("lister", fd)], noms)
    s = p.rapport.sections[0]
    assert s.omis_projection > 0
    assert len(p.noms) == 1 + len(s.entrees)


def test_aucun_nom_ni_cle_dans_les_repr(tmp_path, fd):
    secret = b"nom-secret-xyz"
    _fichier(tmp_path, secret)
    p = _proj([_exec("lister", fd), _exec("stat", fd, secret)], [secret])
    assert p.rapport.sections[1].entree.nom == "nom-secret-xyz"
    for texte in (
        repr(p),
        str(p),
        repr(p.rapport),
        repr(p.rapport.sections[0].entrees[0]),
        repr(p.rapport.sections[1].entree),
        repr(CLE),
        repr(NomsApprouves([secret])),
    ):
        assert "secret" not in texte
        assert OCTETS.hex() not in texte
    assert "secret" in serialiser(p.rapport)  # le rapport, lui, porte le nom approuve


def test_aucun_nom_dans_les_exceptions_de_projection(tmp_path, fd):
    secret = b"nom-secret-xyz"
    _fichier(tmp_path, secret)
    ex = _exec("stat", fd, secret)
    bad = Execution(ex.requete, _stat(_e(taille=2**70)))
    erreurs = []
    for cas in (bad, Execution(ex.requete, _liste())):
        with pytest.raises(RapportImpossible) as info:
            _proj([cas], [secret])
        erreurs.append(info.value)
    with pytest.raises(RapportImpossible) as info:
        _proj([_ex("lister", _liste(_rep(1), (EntreeNommee(secret + b"/", _e()),)))])
    erreurs.append(info.value)
    for e in erreurs:
        chaine = e
        while chaine is not None:
            for texte in (str(chaine), repr(chaine), repr(chaine.args)):
                assert "secret" not in texte
                assert OCTETS.hex() not in texte
            chaine = chaine.__cause__ or chaine.__context__


# === determinisme ===========================================================


def test_projection_deterministe_et_cle_dependante(tmp_path, fd):
    _arbre_simple(tmp_path)
    exs = [_exec("lister", fd), _exec("du", fd), _exec("stat", fd, b"a.txt")]
    a = _proj(exs, [b"a.txt"])
    b = _proj(exs, [b"a.txt"])
    assert a.rapport == b.rapport
    assert serialiser(a.rapport) == serialiser(b.rapport)
    assert dict(a.noms) == dict(b.noms)
    autre = _proj(exs, [b"a.txt"], cle=Cle(b"\x09" * 32))
    assert autre.rapport.sections[2].cible == _ref("r", b"a.txt", octets=b"\x09" * 32)
    assert autre.rapport.sections[2].cible != a.rapport.sections[2].cible


def test_inclut_pas_l_ordre_de_creation_des_fichiers(tmp_path, fd):
    noms = [b"z", b"m", b"a", b"k"]
    for n in noms:
        _fichier(tmp_path, n, b"x")
    a = _proj([_exec("lister", fd)]).rapport
    refs = [e.ref for e in a.sections[0].entrees]
    assert refs == sorted(refs)  # meme taille : ordre par reference


# === aller-retour et propriete ==============================================


def _scenario_arbre(tmp_path):
    """Un arbre fixe aux noms varies, hostiles compris. Retourne (noms_approuvables, dossiers)."""
    base = tmp_path / "r"
    base.mkdir(exist_ok=True)
    noms = [
        b"a",
        b"b.txt",
        "é".encode(),
        ASTRAL.encode() * 3,
        b'"q"',
        b"\\x",
        b"\xff\xfe",
        b"\x1b[0m",
        b" ",
    ]
    for i, nom in enumerate(noms):
        _fichier(tmp_path, nom, b"y" * (i * 3))
    for i in range(80):
        _fichier(
            tmp_path,
            (ASTRAL * 40 + chr(0x20000 + i)).encode(),
            b"z" * (i % 5),
            sous="r/gros",
        )
    for i in range(30):
        _fichier(tmp_path, b"p%02d" % i, b"z", sous="r/petit")
    (tmp_path / "r" / "vide").mkdir(exist_ok=True)
    return noms


def test_propriete_tout_rapport_produit_se_relit_et_tient_le_budget(tmp_path):
    noms = _scenario_arbre(tmp_path)
    fd = os.open(tmp_path / "r", os.O_RDONLY | os.O_DIRECTORY)
    try:
        cibles = [
            (),
            (b"a",),
            (b"gros",),
            (b"petit",),
            (b"vide",),
            (b"absente",),
            (b"gros", b"nope"),
            ("é".encode(),),
            (b'"q"',),
        ]
        aleatoire = random.Random(20261201)
        tous = [n for n in noms if nom_affichable(n)]
        tous += [(ASTRAL * 40 + chr(0x20000 + i)).encode() for i in range(80)]
        for _ in range(150):
            exs = [
                _exec(
                    aleatoire.choice(("lister", "stat", "du")),
                    fd,
                    *aleatoire.choice(cibles),
                )
                for _ in range(aleatoire.randint(1, 11))
            ]
            approuves = aleatoire.sample(tous, aleatoire.randint(0, len(tous)))
            p = _proj(exs, approuves)
            rapport = p.rapport
            texte = serialiser(rapport)
            assert decoder_rapport(texte) == rapport
            assert decoder_rapport(texte.encode()) == rapport
            assert mesurer(rapport) <= RAPPORT_MAX
            assert texte.isascii()
            publiees = len(rapport.sections)
            assert publiees <= SECTIONS_MAX
            assert rapport.omis_sections == len(exs) - publiees
            assert rapport.noms_omis <= SECTIONS_MAX
            refs = {s.cible for s in rapport.sections}
            for exe, s in zip(exs, rapport.sections, strict=False):
                assert s.operation is exe.requete.operation
                if s.entrees is not None:
                    refs |= {e.ref for e in s.entrees}
                    complet = exe.issue.entrees
                    assert len(s.entrees) + s.omis_projection == len(complet)
                    ordre = sorted(
                        (
                            -n.entree.taille,
                            _ref("r", *exe.requete.cible.composants, n.nom),
                        )
                        for n in complet
                    )
                    assert [(-e.taille, e.ref) for e in s.entrees] == ordre[
                        : len(s.entrees)
                    ]
            assert set(p.noms) == refs
            for s in rapport.sections:
                for e in (s.entree, *(s.entrees or ())):
                    if e is not None and e.nom is not None:
                        assert nom_affichable(e.nom.encode()) == e.nom
                        assert e.nom.encode() in approuves
    finally:
        os.close(fd)


# === decoder_rapport ========================================================


def _texte(doc):
    return json.dumps(doc, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


@pytest.fixture
def base(tmp_path, fd):
    _arbre_simple(tmp_path)
    refus_acces = Execution(
        _requete("stat", "r", b"x"),
        RequeteRefusee(Refus.CIBLE_INACCESSIBLE, CategorieErreur.ACCES),
    )
    refus_racine = Execution(
        _requete("stat", "q", b"x"), RequeteRefusee(Refus.RACINE_INCONNUE)
    )
    p = _proj(
        [
            _exec("lister", fd),
            _exec("stat", fd, b"a.txt"),
            _exec("du", fd),
            refus_acces,
            refus_racine,
        ],
        [b"a.txt", b"sous"],
    )
    r = p.rapport
    assert [s.operation.value for s in r.sections] == [
        "lister",
        "stat",
        "du",
        "stat",
        "stat",
    ]
    assert r.omis_sections == 0 and len(r.sections[0].entrees) == 4
    assert r.sections[0].omis_projection == 0
    return serialiser(r)


def _doc(base):
    return json.loads(base)


def test_base_se_relit(base):
    r = decoder_rapport(base)
    assert serialiser(r) == base
    assert decoder_rapport(base.encode("utf-8")) == r


def test_aller_retour_sur_squelettes_pire_cas():
    for n in range(SECTIONS_GARANTIES + 1):
        rapport = squelette_pire_cas(n)
        # Le squelette pire cas est incoherent par construction : le decodeur peut le
        # refuser, mais il ne doit jamais lever autre chose que RapportRejete.
        try:
            decoder_rapport(serialiser(rapport))
        except RapportRejete:
            pass


def _rejet(entree):
    with pytest.raises(RapportRejete) as info:
        decoder_rapport(entree)
    return info.value


def _verifier(regle, chemin, entree):
    e = _rejet(entree)
    assert (e.regle, e.chemin) == (regle, chemin), (e.regle, e.chemin)
    assert str(e) == f"rapport rejete : {regle} ({chemin})"
    assert isinstance(e, ValueError)
    return e


def _cas(identifiant, regle, chemin, mutation):
    return pytest.param(regle, chemin, mutation, id=identifiant)


def _poser(chemin_cles, valeur):
    def appliquer(doc):
        cible = doc
        for cle in chemin_cles[:-1]:
            cible = cible[cle]
        cible[chemin_cles[-1]] = valeur

    return appliquer


def _retirer(chemin_cles):
    def appliquer(doc):
        cible = doc
        for cle in chemin_cles[:-1]:
            cible = cible[cle]
        del cible[chemin_cles[-1]]

    return appliquer


S0, S1, S2, S3, S4 = (["sections", i] for i in range(5))
T, C, V, L = (
    RegleRapport.TYPE,
    RegleRapport.CHAMPS,
    RegleRapport.VALEUR,
    RegleRapport.LISTE,
)


def _p(*cles):
    return [*cles]


SCHEMA = [
    # --- type (booleen != entier, dans les deux sens)
    _cas("type-version-bool", T, "$.version", _poser(["version"], True)),
    _cas("type-version-chaine", T, "$.version", _poser(["version"], "1")),
    _cas("type-releve-entier", T, "$.releve", _poser(["releve"], 5)),
    _cas("type-sections-objet", T, "$.sections", _poser(["sections"], {})),
    _cas(
        "type-omis-sections-bool",
        T,
        "$.omis_sections",
        _poser(["omis_sections"], False),
    ),
    _cas("type-noms-omis-chaine", T, "$.noms_omis", _poser(["noms_omis"], "0")),
    _cas("type-section-liste", T, "$.sections[0]", _poser(["sections", 0], [])),
    _cas("type-racine-entier", T, "$.sections[1].racine", _poser([*S1, "racine"], 5)),
    _cas(
        "type-operation-entier",
        T,
        "$.sections[1].operation",
        _poser([*S1, "operation"], 1),
    ),
    _cas("type-cible-entier", T, "$.sections[1].cible", _poser([*S1, "cible"], 1)),
    _cas("type-refus-entier", T, "$.sections[3].refus", _poser([*S3, "refus"], 1)),
    _cas(
        "type-categorie-entier",
        T,
        "$.sections[3].categorie",
        _poser([*S3, "categorie"], 1),
    ),
    _cas("type-causes-chaine", T, "$.sections[1].causes", _poser([*S1, "causes"], "x")),
    _cas(
        "type-cause-entier", T, "$.sections[1].causes[0]", _poser([*S1, "causes"], [1])
    ),
    _cas(
        "type-erreurs-liste", T, "$.sections[1].erreurs", _poser([*S1, "erreurs"], [])
    ),
    _cas(
        "type-erreurs-valeur-chaine",
        T,
        "$.sections[1].erreurs.acces",
        _poser([*S1, "erreurs"], {"acces": "1"}),
    ),
    _cas("type-omis-bool", T, "$.sections[0].omis", _poser([*S0, "omis"], False)),
    _cas(
        "type-omis-minimum-entier",
        T,
        "$.sections[0].omis_minimum",
        _poser([*S0, "omis_minimum"], 0),
    ),
    _cas(
        "type-omis-projection-bool",
        T,
        "$.sections[0].omis_projection",
        _poser([*S0, "omis_projection"], False),
    ),
    _cas("type-entree-liste", T, "$.sections[1].entree", _poser([*S1, "entree"], [])),
    _cas(
        "type-entrees-objet", T, "$.sections[0].entrees", _poser([*S0, "entrees"], {})
    ),
    _cas(
        "type-entree-element",
        T,
        "$.sections[0].entrees[1]",
        _poser([*S0, "entrees", 1], 5),
    ),
    _cas("type-du-liste", T, "$.sections[2].du", _poser([*S2, "du"], [])),
    _cas(
        "type-du-compte-chaine",
        T,
        "$.sections[2].du.fichiers",
        _poser([*S2, "du", "fichiers"], "1"),
    ),
    _cas(
        "type-taille-bool",
        T,
        "$.sections[1].entree.taille",
        _poser([*S1, "entree", "taille"], True),
    ),
    _cas(
        "type-mtime-chaine",
        T,
        "$.sections[1].entree.mtime",
        _poser([*S1, "entree", "mtime"], "0"),
    ),
    _cas(
        "type-uid-flottant-str",
        T,
        "$.sections[1].entree.uid",
        _poser([*S1, "entree", "uid"], "0"),
    ),
    _cas(
        "type-autre-montage-entier",
        T,
        "$.sections[1].entree.autre_montage",
        _poser([*S1, "entree", "autre_montage"], 0),
    ),
    _cas(
        "type-enfants-complet-entier",
        T,
        "$.sections[0].entree.enfants_complet",
        _poser([*S0, "entree", "enfants_complet"], 1),
    ),
    _cas(
        "type-enfants-chaine",
        T,
        "$.sections[0].entree.enfants",
        _poser([*S0, "entree", "enfants"], "4"),
    ),
    _cas(
        "type-nom-entier",
        T,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], 5),
    ),
    _cas(
        "type-ref-entier",
        T,
        "$.sections[1].entree.ref",
        _poser([*S1, "entree", "ref"], 5),
    ),
    _cas(
        "type-type-entier",
        T,
        "$.sections[1].entree.type",
        _poser([*S1, "entree", "type"], 5),
    ),
    # --- champs (objet a cles exactes)
    _cas("champs-racine-en-plus", C, "$", _poser(["en_plus"], 1)),
    _cas("champs-racine-manquant", C, "$", _retirer(["noms_omis"])),
    _cas("champs-section-en-plus", C, "$.sections[0]", _poser([*S0, "x"], 1)),
    _cas("champs-section-manquant", C, "$.sections[2]", _retirer([*S2, "du"])),
    _cas(
        "champs-entree-en-plus",
        C,
        "$.sections[1].entree",
        _poser([*S1, "entree", "x"], 1),
    ),
    _cas(
        "champs-entree-manquant",
        C,
        "$.sections[0].entrees[2]",
        _retirer([*S0, "entrees", 2, "nom"]),
    ),
    _cas("champs-du-en-plus", C, "$.sections[2].du", _poser([*S2, "du", "x"], 1)),
    _cas(
        "champs-du-manquant", C, "$.sections[2].du", _retirer([*S2, "du", "montages"])
    ),
    # --- valeur
    _cas("valeur-version", V, "$.version", _poser(["version"], 2)),
    _cas("valeur-version-zero", V, "$.version", _poser(["version"], 0)),
    _cas(
        "valeur-releve-format", V, "$.releve", _poser(["releve"], "2026-12-01 12:00:00")
    ),
    _cas(
        "valeur-releve-fuseau",
        V,
        "$.releve",
        _poser(["releve"], "2026-12-01T12:00:00+01:00"),
    ),
    _cas("valeur-releve-vide", V, "$.releve", _poser(["releve"], "")),
    _cas(
        "valeur-racine-majuscule",
        V,
        "$.sections[1].racine",
        _poser([*S1, "racine"], "R"),
    ),
    _cas(
        "valeur-racine-longue",
        V,
        "$.sections[1].racine",
        _poser([*S1, "racine"], "a" * 65),
    ),
    _cas("valeur-racine-vide", V, "$.sections[1].racine", _poser([*S1, "racine"], "")),
    _cas(
        "valeur-cible-majuscule",
        V,
        "$.sections[1].cible",
        _poser([*S1, "cible"], "A" * 16),
    ),
    _cas(
        "valeur-cible-courte",
        V,
        "$.sections[1].cible",
        _poser([*S1, "cible"], "a" * 15),
    ),
    _cas(
        "valeur-cible-longue",
        V,
        "$.sections[1].cible",
        _poser([*S1, "cible"], "a" * 17),
    ),
    _cas(
        "valeur-ref-courte",
        V,
        "$.sections[0].entrees[0].ref",
        _poser([*S0, "entrees", 0, "ref"], "a" * 15),
    ),
    _cas(
        "valeur-operation",
        V,
        "$.sections[1].operation",
        _poser([*S1, "operation"], "ecrire"),
    ),
    _cas(
        "valeur-type",
        V,
        "$.sections[1].entree.type",
        _poser([*S1, "entree", "type"], "socket"),
    ),
    _cas(
        "valeur-cause",
        V,
        "$.sections[1].causes[0]",
        _poser([*S1, "causes"], ["inconnue"]),
    ),
    _cas(
        "valeur-refus-de-decodage",
        V,
        "$.sections[3].refus",
        _poser([*S3, "refus"], "illisible"),
    ),
    _cas("valeur-refus-inconnu", V, "$.sections[3].refus", _poser([*S3, "refus"], "x")),
    _cas(
        "valeur-categorie-ressource",
        V,
        "$.sections[3].categorie",
        _poser([*S3, "categorie"], "ressource"),
    ),
    _cas(
        "valeur-categorie-interne",
        V,
        "$.sections[3].categorie",
        _poser([*S3, "categorie"], "interne"),
    ),
    _cas(
        "valeur-erreurs-cle",
        V,
        "$.sections[1].erreurs",
        _poser([*S1, "erreurs"], {"nom-secret": 1}),
    ),
    _cas(
        "valeur-erreurs-cle-ressource",
        V,
        "$.sections[1].erreurs",
        _poser([*S1, "erreurs"], {"ressource": 1}),
    ),
    _cas(
        "valeur-erreurs-zero",
        V,
        "$.sections[1].erreurs.acces",
        _poser([*S1, "erreurs"], {"acces": 0}),
    ),
    _cas(
        "valeur-erreurs-trop",
        V,
        "$.sections[1].erreurs.acces",
        _poser([*S1, "erreurs"], {"acces": 2**31 + 1}),
    ),
    _cas(
        "valeur-taille-haut",
        V,
        "$.sections[1].entree.taille",
        _poser([*S1, "entree", "taille"], 2**63),
    ),
    _cas(
        "valeur-taille-bas",
        V,
        "$.sections[1].entree.taille",
        _poser([*S1, "entree", "taille"], -(2**63) - 1),
    ),
    _cas(
        "valeur-mtime-haut",
        V,
        "$.sections[1].entree.mtime",
        _poser([*S1, "entree", "mtime"], 2**63),
    ),
    _cas(
        "valeur-mtime-bas",
        V,
        "$.sections[1].entree.mtime",
        _poser([*S1, "entree", "mtime"], -(2**63) - 1),
    ),
    _cas(
        "valeur-uid-negatif",
        V,
        "$.sections[1].entree.uid",
        _poser([*S1, "entree", "uid"], -1),
    ),
    _cas(
        "valeur-uid-haut",
        V,
        "$.sections[1].entree.uid",
        _poser([*S1, "entree", "uid"], 2**32),
    ),
    _cas(
        "valeur-gid-negatif",
        V,
        "$.sections[1].entree.gid",
        _poser([*S1, "entree", "gid"], -1),
    ),
    _cas(
        "valeur-gid-haut",
        V,
        "$.sections[1].entree.gid",
        _poser([*S1, "entree", "gid"], 2**32),
    ),
    _cas(
        "valeur-enfants-negatif",
        V,
        "$.sections[0].entree.enfants",
        _poser([*S0, "entree", "enfants"], -1),
    ),
    _cas(
        "valeur-enfants-haut",
        V,
        "$.sections[0].entree.enfants",
        _poser([*S0, "entree", "enfants"], 2**31 + 1),
    ),
    _cas("valeur-omis-negatif", V, "$.sections[0].omis", _poser([*S0, "omis"], -1)),
    _cas("valeur-omis-haut", V, "$.sections[0].omis", _poser([*S0, "omis"], 2**31 + 1)),
    _cas(
        "valeur-omis-projection-negatif",
        V,
        "$.sections[0].omis_projection",
        _poser([*S0, "omis_projection"], -1),
    ),
    _cas(
        "valeur-omis-projection-haut",
        V,
        "$.sections[0].omis_projection",
        _poser([*S0, "omis_projection"], 2**31 + 1),
    ),
    _cas(
        "valeur-omis-sections-negatif",
        V,
        "$.omis_sections",
        _poser(["omis_sections"], -1),
    ),
    _cas(
        "valeur-omis-sections-haut",
        V,
        "$.omis_sections",
        _poser(["omis_sections"], 2**31 + 1),
    ),
    _cas(
        "valeur-noms-omis-haut",
        V,
        "$.noms_omis",
        _poser(["noms_omis"], SECTIONS_MAX + 1),
    ),
    _cas("valeur-noms-omis-negatif", V, "$.noms_omis", _poser(["noms_omis"], -1)),
    _cas(
        "valeur-du-compte-negatif",
        V,
        "$.sections[2].du.liens",
        _poser([*S2, "du", "liens"], -1),
    ),
    _cas(
        "valeur-du-compte-haut",
        V,
        "$.sections[2].du.montages",
        _poser([*S2, "du", "montages"], 2**31 + 1),
    ),
    _cas(
        "valeur-du-somme-haut",
        V,
        "$.sections[2].du.taille_apparente",
        _poser([*S2, "du", "taille_apparente"], 2**105 + 1),
    ),
    _cas(
        "valeur-du-somme-bas",
        V,
        "$.sections[2].du.taille_disque",
        _poser([*S2, "du", "taille_disque"], -(2**105) - 1),
    ),
    _cas(
        "valeur-nom-controle",
        V,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], "a\nb"),
    ),
    _cas(
        "valeur-nom-escape",
        V,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], "a\x1bb"),
    ),
    _cas(
        "valeur-nom-bidi",
        V,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], "a\u202eb"),
    ),
    _cas(
        "valeur-nom-invisible",
        V,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], "a\u200bb"),
    ),
    _cas(
        "valeur-nom-trop-long",
        V,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], "a" * 65),
    ),
    _cas(
        "valeur-nom-vide",
        V,
        "$.sections[1].entree.nom",
        _poser([*S1, "entree", "nom"], ""),
    ),
    # --- liste
    _cas(
        "liste-neuf-sections",
        L,
        "$.sections",
        lambda d: d["sections"].extend([d["sections"][4]] * 4),
    ),
    _cas(
        "liste-causes-desordre",
        L,
        "$.sections[1].causes",
        _poser([*S1, "causes"], ["parcours", "entrees"]),
    ),
    _cas(
        "liste-causes-doublon",
        L,
        "$.sections[1].causes",
        _poser([*S1, "causes"], ["entrees", "entrees"]),
    ),
]

COHERENCES = [
    # refus_categorie : `categorie` non nulle <=> refus == cible_inaccessible
    _cas(
        "refus-categorie-manquante",
        RegleRapport.REFUS_CATEGORIE,
        "$.sections[3]",
        _poser([*S3, "categorie"], None),
    ),
    _cas(
        "refus-categorie-en-trop",
        RegleRapport.REFUS_CATEGORIE,
        "$.sections[4]",
        _poser([*S4, "categorie"], "acces"),
    ),
    _cas(
        "refus-categorie-sur-non-refus",
        RegleRapport.REFUS_CATEGORIE,
        "$.sections[1]",
        _poser([*S1, "categorie"], "acces"),
    ),
    # refus_avec_resultat
    _cas(
        "refus-avec-causes",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        _poser([*S3, "causes"], ["entrees"]),
    ),
    _cas(
        "refus-avec-erreurs",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        _poser([*S3, "erreurs"], {"acces": 1}),
    ),
    _cas(
        "refus-avec-omis",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        _poser([*S3, "omis"], 0),
    ),
    _cas(
        "refus-avec-omis-minimum",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        _poser([*S3, "omis_minimum"], False),
    ),
    _cas(
        "refus-avec-omis-projection",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        _poser([*S3, "omis_projection"], 1),
    ),
    _cas(
        "refus-avec-entree",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        lambda d: d["sections"][3].__setitem__("entree", d["sections"][1]["entree"]),
    ),
    _cas(
        "refus-avec-entrees",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[3]",
        _poser([*S3, "entrees"], []),
    ),
    _cas(
        "refus-avec-du",
        RegleRapport.REFUS_AVEC_RESULTAT,
        "$.sections[4]",
        lambda d: d["sections"][4].__setitem__("du", d["sections"][2]["du"]),
    ),
    # forme_operation
    _cas(
        "forme-lister-avec-du",
        RegleRapport.FORME_OPERATION,
        "$.sections[0]",
        lambda d: d["sections"][0].__setitem__("du", d["sections"][2]["du"]),
    ),
    _cas(
        "forme-lister-sans-entrees",
        RegleRapport.FORME_OPERATION,
        "$.sections[0]",
        _poser([*S0, "entrees"], None),
    ),
    _cas(
        "forme-lister-sans-omis",
        RegleRapport.FORME_OPERATION,
        "$.sections[0]",
        _poser([*S0, "omis"], None),
    ),
    _cas(
        "forme-lister-sans-omis-minimum",
        RegleRapport.FORME_OPERATION,
        "$.sections[0]",
        _poser([*S0, "omis_minimum"], None),
    ),
    _cas(
        "forme-lister-sans-entree",
        RegleRapport.FORME_OPERATION,
        "$.sections[0]",
        _poser([*S0, "entree"], None),
    ),
    _cas(
        "forme-stat-avec-entrees",
        RegleRapport.FORME_OPERATION,
        "$.sections[1]",
        _poser([*S1, "entrees"], []),
    ),
    _cas(
        "forme-stat-avec-omis",
        RegleRapport.FORME_OPERATION,
        "$.sections[1]",
        _poser([*S1, "omis"], 0),
    ),
    _cas(
        "forme-stat-avec-omis-minimum",
        RegleRapport.FORME_OPERATION,
        "$.sections[1]",
        _poser([*S1, "omis_minimum"], False),
    ),
    _cas(
        "forme-stat-avec-omis-projection",
        RegleRapport.FORME_OPERATION,
        "$.sections[1]",
        _poser([*S1, "omis_projection"], 1),
    ),
    _cas(
        "forme-stat-avec-du",
        RegleRapport.FORME_OPERATION,
        "$.sections[1]",
        lambda d: d["sections"][1].__setitem__("du", d["sections"][2]["du"]),
    ),
    _cas(
        "forme-stat-sans-entree",
        RegleRapport.FORME_OPERATION,
        "$.sections[1]",
        _poser([*S1, "entree"], None),
    ),
    _cas(
        "forme-du-avec-entree",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        lambda d: d["sections"][2].__setitem__("entree", d["sections"][1]["entree"]),
    ),
    _cas(
        "forme-du-avec-entrees",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        _poser([*S2, "entrees"], []),
    ),
    _cas(
        "forme-du-omis-minimum-vrai",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        _poser([*S2, "omis_minimum"], True),
    ),
    _cas(
        "forme-du-omis-minimum-nul",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        _poser([*S2, "omis_minimum"], None),
    ),
    _cas(
        "forme-du-sans-omis",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        _poser([*S2, "omis"], None),
    ),
    _cas(
        "forme-du-omis-projection",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        _poser([*S2, "omis_projection"], 1),
    ),
    _cas(
        "forme-du-sans-du",
        RegleRapport.FORME_OPERATION,
        "$.sections[2]",
        _poser([*S2, "du"], None),
    ),
    # erreurs <=> cause erreur
    _cas(
        "erreurs-sans-cause",
        RegleRapport.ERREURS_SANS_CAUSE,
        "$.sections[1]",
        _poser([*S1, "erreurs"], {"acces": 1}),
    ),
    _cas(
        "cause-erreur-sans-erreurs",
        RegleRapport.ERREURS_SANS_CAUSE,
        "$.sections[1]",
        _poser([*S1, "causes"], ["erreur"]),
    ),
    # causes exclusives
    _cas(
        "modifie-non-reverifie",
        RegleRapport.MODIFIE_NON_REVERIFIE,
        "$.sections[1]",
        _poser([*S1, "causes"], ["modifie", "non_reverifie"]),
    ),
    _cas(
        "echeance-non-reverifie",
        RegleRapport.ECHEANCE_NON_REVERIFIE,
        "$.sections[1]",
        _poser([*S1, "causes"], ["echeance", "non_reverifie"]),
    ),
    # enfants (chemin de l'entree)
    _cas(
        "enfants-nul-complet-non-nul",
        RegleRapport.ENFANTS,
        "$.sections[1].entree",
        lambda d: d["sections"][1]["entree"].update(enfants_complet=True),
    ),
    _cas(
        "enfants-non-nul-complet-nul",
        RegleRapport.ENFANTS,
        "$.sections[0].entree",
        _poser([*S0, "entree", "enfants_complet"], None),
    ),
    _cas(
        "enfants-repertoire-sans-enfants",
        RegleRapport.ENFANTS,
        "$.sections[0].entree",
        lambda d: d["sections"][0]["entree"].update(enfants=None, enfants_complet=None),
    ),
    _cas(
        "enfants-fichier-avec-enfants",
        RegleRapport.ENFANTS,
        "$.sections[1].entree",
        lambda d: d["sections"][1]["entree"].update(enfants=0, enfants_complet=True),
    ),
    _cas(
        "enfants-autre-montage-avec-enfants",
        RegleRapport.ENFANTS,
        "$.sections[0].entree",
        _poser([*S0, "entree", "autre_montage"], True),
    ),
    _cas(
        "enfants-entree-de-liste",
        RegleRapport.ENFANTS,
        "$.sections[0].entrees[1]",
        lambda d: d["sections"][0]["entrees"][1].update(
            enfants=0, enfants_complet=True, type="fichier"
        ),
    ),
    # entree_cible
    _cas(
        "entree-cible-ref",
        RegleRapport.ENTREE_CIBLE,
        "$.sections[1]",
        _poser([*S1, "entree", "ref"], "f" * 16),
    ),
    _cas(
        "entree-cible-lister-fichier",
        RegleRapport.ENTREE_CIBLE,
        "$.sections[0]",
        lambda d: d["sections"][0]["entree"].update(
            type="fichier", enfants=None, enfants_complet=None
        ),
    ),
    _cas(
        "entree-cible-lister-autre-montage",
        RegleRapport.ENTREE_CIBLE,
        "$.sections[0]",
        lambda d: d["sections"][0]["entree"].update(
            autre_montage=True, enfants=None, enfants_complet=None
        ),
    ),
    # omis_minimum
    _cas(
        "omis-minimum-inverse",
        RegleRapport.OMIS_MINIMUM,
        "$.sections[0]",
        _poser([*S0, "omis_minimum"], True),
    ),
    _cas(
        "omis-minimum-inverse-incomplet",
        RegleRapport.OMIS_MINIMUM,
        "$.sections[0]",
        lambda d: d["sections"][0]["entree"].update(enfants_complet=False),
    ),
    # decompte
    _cas(
        "decompte-omis",
        RegleRapport.DECOMPTE,
        "$.sections[0]",
        lambda d: d["sections"][0].update(omis=d["sections"][0]["omis"] + 1),
    ),
    _cas(
        "decompte-omis-projection",
        RegleRapport.DECOMPTE,
        "$.sections[0]",
        _poser([*S0, "omis_projection"], 1),
    ),
    _cas(
        "decompte-enfants",
        RegleRapport.DECOMPTE,
        "$.sections[0]",
        lambda d: d["sections"][0]["entree"].update(
            enfants=d["sections"][0]["entree"]["enfants"] + 1
        ),
    ),
    _cas(
        "decompte-entree-en-moins",
        RegleRapport.DECOMPTE,
        "$.sections[0]",
        lambda d: d["sections"][0]["entrees"].pop(),
    ),
    # ordre_entrees
    _cas(
        "ordre-echange",
        RegleRapport.ORDRE_ENTREES,
        "$.sections[0]",
        lambda d: d["sections"][0]["entrees"].reverse(),
    ),
    _cas(
        "ordre-doublon",
        RegleRapport.ORDRE_ENTREES,
        "$.sections[0]",
        lambda d: d["sections"][0]["entrees"].__setitem__(
            1, dict(d["sections"][0]["entrees"][0])
        ),
    ),
    _cas(
        "ordre-ref-egale-taille-egale",
        RegleRapport.ORDRE_ENTREES,
        "$.sections[0]",
        lambda d: d["sections"][0]["entrees"].__setitem__(
            2,
            {
                **d["sections"][0]["entrees"][2],
                "ref": d["sections"][0]["entrees"][1]["ref"],
                "taille": d["sections"][0]["entrees"][1]["taille"],
            },
        ),
    ),
    # references (A3) : ordre respecte, tailles distinctes, ref en double
    _cas(
        "references-entrees-en-double",
        RegleRapport.REFERENCES,
        "$.sections[0]",
        lambda d: d["sections"][0]["entrees"][1].update(
            ref=d["sections"][0]["entrees"][0]["ref"]
        ),
    ),
    _cas(
        "references-entree-egale-cible",
        RegleRapport.REFERENCES,
        "$.sections[0]",
        lambda d: d["sections"][0]["entrees"][0].update(ref=d["sections"][0]["cible"]),
    ),
]


@pytest.mark.parametrize(("regle", "chemin", "mutation"), SCHEMA)
def test_schema_un_seul_defaut(base, regle, chemin, mutation):
    doc = _doc(base)
    mutation(doc)
    _verifier(regle, chemin, _texte(doc))


@pytest.mark.parametrize(("regle", "chemin", "mutation"), COHERENCES)
def test_coherence_un_seul_defaut(base, regle, chemin, mutation):
    doc = _doc(base)
    mutation(doc)
    _verifier(regle, chemin, _texte(doc))


def test_chaque_regle_de_coherence_listee_est_couverte():
    couvertes = {regle for regle, _, _ in (p.values for p in SCHEMA + COHERENCES)}
    for regle in RegleRapport:
        if regle in (
            RegleRapport.ILLISIBLE,
            RegleRapport.TAILLE,
            RegleRapport.NON_CANONIQUE,
        ):
            continue
        assert regle in couvertes, regle


def test_ordre_entrees_meme_taille_par_reference(base):
    doc = _doc(base)
    liste = doc["sections"][0]["entrees"]
    memes = [e for e in liste if e["taille"] == 10]
    assert len(memes) == 2
    i, j = (liste.index(memes[0]), liste.index(memes[1]))
    assert memes[0]["ref"] < memes[1]["ref"]
    liste[i], liste[j] = liste[j], liste[i]
    _verifier(RegleRapport.ORDRE_ENTREES, "$.sections[0]", _texte(doc))


def test_erreurs_cle_inconnue_chemin_sans_texte_lu(base):
    doc = _doc(base)
    doc["sections"][1]["erreurs"] = {"nom-secret": 1}
    e = _verifier(RegleRapport.VALEUR, "$.sections[1].erreurs", _texte(doc))
    assert "secret" not in str(e) and "secret" not in e.chemin


def test_aucun_texte_lu_dans_les_messages(base):
    doc = _doc(base)
    doc["sections"][1]["racine"] = "NOM-SECRET"
    doc["sections"][1]["operation"] = "NOM-SECRET"
    e = _rejet(_texte(doc))
    assert "SECRET" not in str(e) and "SECRET" not in e.chemin


# --- bornes acceptees


def test_bornes_acceptees(base):
    doc = _doc(base)
    doc["omis_sections"] = 2**31
    doc["noms_omis"] = SECTIONS_MAX
    e = doc["sections"][1]["entree"]
    e.update(taille=2**63 - 1, mtime=-(2**63), uid=2**32 - 1, gid=2**32 - 1)
    doc["sections"][1]["causes"] = ["erreur"]
    doc["sections"][1]["erreurs"] = {"acces": 2**31}
    du = doc["sections"][2]["du"]
    du.update(taille_apparente=2**105, taille_disque=-(2**105), repertoires=2**31)
    doc["sections"][2]["omis"] = 2**31
    r = decoder_rapport(_texte(doc))
    assert r.omis_sections == 2**31 and r.noms_omis == 8
    assert r.sections[2].du.taille_disque == -(2**105)


def test_huit_sections_acceptees(base):
    doc = _doc(base)
    doc["sections"] = [doc["sections"][4]] * 8
    assert len(decoder_rapport(_texte(doc)).sections) == 8


# --- illisible


@pytest.mark.parametrize(
    "brut",
    [
        "",
        "   ",
        "{",
        "pas du json",
        "nul",
        "{'a':1}",
        '{"a":1,"a":2}',
        '{"version":1.0}',
        '{"x":NaN}',
        '{"x":Infinity}',
        '{"x":1e5}',
        "[" * 300 + "]" * 300,
        b"\xff\xfe",
        b'{"a":"\xc3"}',
        b"\xef\xbb\xbf{}",
        5,
        None,
        1.5,
        ["x"],
        {"a": 1},
    ],
)
def test_illisible(brut):
    _verifier(RegleRapport.ILLISIBLE, "$", brut)


def test_illisible_cle_dupliquee_dans_un_rapport_valide(base):
    texte = base.replace('"version":1', '"version":1,"version":1', 1)
    _verifier(RegleRapport.ILLISIBLE, "$", texte)


def test_illisible_flottant_dans_un_rapport_valide(base):
    texte = base.replace('"version":1', '"version":1.0', 1)
    _verifier(RegleRapport.ILLISIBLE, "$", texte)


def test_illisible_plus_de_rapport_max_caracteres(base):
    _verifier(RegleRapport.ILLISIBLE, "$", " " * (RAPPORT_MAX + 1) + base)
    _verifier(RegleRapport.ILLISIBLE, "$", (" " * (RAPPORT_MAX + 1) + base).encode())


def test_illisible_surrogate_isole_ou_valeur(base):
    for brut in (
        base.replace('"racine":"r"', '"racine":"\\udc80"', 1),
        base.replace('"nom":"a.txt"', '"nom":"\\udc80"', 1),
        base.replace('"nom":"a.txt"', '"nom":"\\ud800"', 1),
    ):
        e = _rejet(brut)
        assert e.regle in (RegleRapport.ILLISIBLE, RegleRapport.VALEUR)


# --- taille


def test_taille_longueur_echappee_au_dela_de_rapport_max():
    texte = json.dumps({"x": '"' * 1500})
    assert len(texte) <= RAPPORT_MAX < longueur_echappee(texte)
    _verifier(RegleRapport.TAILLE, "$", texte)
    _verifier(RegleRapport.TAILLE, "$", texte.encode())


def test_taille_precede_le_schema():
    texte = json.dumps({"x": '"' * 1500})
    assert _rejet(texte).regle is RegleRapport.TAILLE  # pas CHAMPS


def test_illisible_precede_taille():
    texte = '{"x":"' + '"' * 1500  # JSON invalide ET trop long une fois echappe
    assert _rejet(texte).regle is RegleRapport.ILLISIBLE


# --- types d'entree et racine


def test_racine_pas_un_objet():
    _verifier(RegleRapport.TYPE, "$", "[]")
    _verifier(RegleRapport.TYPE, "$", "1")
    _verifier(RegleRapport.TYPE, "$", '"x"')
    _verifier(RegleRapport.TYPE, "$", "null")


def test_bytes_et_str_equivalents(base):
    assert decoder_rapport(base) == decoder_rapport(base.encode("utf-8"))


# --- non canonique


def test_non_canonique_espaces(base):
    doc = _doc(base)
    _verifier(RegleRapport.NON_CANONIQUE, "$", json.dumps(doc, sort_keys=True))
    _verifier(RegleRapport.NON_CANONIQUE, "$", base + " ")
    _verifier(RegleRapport.NON_CANONIQUE, "$", base + "\n")
    _verifier(RegleRapport.NON_CANONIQUE, "$", " " + base)
    _verifier(RegleRapport.NON_CANONIQUE, "$", base.encode() + b"\n")


def test_non_canonique_ordre_des_cles(base):
    doc = _doc(base)
    texte = json.dumps(doc, sort_keys=False, separators=(",", ":"), ensure_ascii=True)
    inverse = json.dumps(dict(reversed(list(doc.items()))), separators=(",", ":"))
    assert inverse != base
    _verifier(RegleRapport.NON_CANONIQUE, "$", inverse)
    if texte != base:
        _verifier(RegleRapport.NON_CANONIQUE, "$", texte)


def test_non_canonique_echappement_inutile(base):
    assert "2026-12-01T" in base
    _verifier(
        RegleRapport.NON_CANONIQUE,
        "$",
        base.replace("2026-12-01T", "2026-12-01\\u0054", 1),
    )


def test_non_canonique_slash_echappe(base):
    # `\/` est un echappement JSON valide de `/` ; la forme canonique n'en porte pas.
    # Un nom approuve avec `/` est impossible : on echappe une lettre de l'enveloppe.
    _verifier(
        RegleRapport.NON_CANONIQUE,
        "$",
        base.replace('"racine":"r"', '"racine":"\\u0072"', 1),
    )


def test_non_canonique_ecriture_majuscule_de_l_echappement(tmp_path, fd):
    _fichier(tmp_path, "é".encode())
    texte = serialiser(_proj([_exec("lister", fd)], ["é".encode()]).rapport)
    assert "\\u00e9" in texte
    _verifier(RegleRapport.NON_CANONIQUE, "$", texte.replace("\\u00e9", "\\u00E9"))


def test_non_canonique_vient_apres_les_coherences(base):
    doc = _doc(base)
    doc["sections"][0]["omis"] += 1
    texte = json.dumps(doc, sort_keys=True)  # incoherent ET non canonique
    _verifier(RegleRapport.DECOMPTE, "$.sections[0]", texte)


# --- ordre des familles


def test_schema_avant_coherences(base):
    doc = _doc(base)
    doc["sections"][0]["omis"] += 1  # decompte (coherence, section 0)
    doc["sections"][2]["du"]["fichiers"] = -1  # valeur (schema, section 2)
    _verifier(RegleRapport.VALEUR, "$.sections[2].du.fichiers", _texte(doc))


def test_coherences_section_par_section(base):
    doc = _doc(base)
    doc["sections"][3]["categorie"] = None  # refus_categorie, section 3
    doc["sections"][0]["omis"] += 1  # decompte, section 0
    _verifier(RegleRapport.DECOMPTE, "$.sections[0]", _texte(doc))


def test_coherences_ordre_des_regles_dans_une_section(base):
    doc = _doc(base)
    s = doc["sections"][3]
    s["categorie"] = None  # refus_categorie
    s["causes"] = ["entrees"]  # refus_avec_resultat
    _verifier(RegleRapport.REFUS_CATEGORIE, "$.sections[3]", _texte(doc))
    doc = _doc(base)
    s = doc["sections"][1]
    s["omis"] = 0  # forme_operation
    s["erreurs"] = {"acces": 1}  # erreurs_sans_cause
    _verifier(RegleRapport.FORME_OPERATION, "$.sections[1]", _texte(doc))


# --- INV-14 : aller-retour de noms astraux, jamais de substitut isole


def _sans_substitut_isole(valeur):
    if isinstance(valeur, str):
        valeur.encode("utf-8")  # leve sur un substitut isole
    elif isinstance(valeur, dict):
        for k, v in valeur.items():
            _sans_substitut_isole(k)
            _sans_substitut_isole(v)
    elif isinstance(valeur, list):
        for v in valeur:
            _sans_substitut_isole(v)


def test_inv14_noms_astraux_aller_retour(tmp_path, fd):
    noms = [
        ASTRAL.encode(),
        "\U00010000".encode(),
        "\U00020000".encode(),
        "x\U00010400y".encode(),
    ]
    for n in noms:
        _fichier(tmp_path, n)
    p = _proj([_exec("lister", fd)], noms)
    texte = serialiser(p.rapport)
    assert texte.isascii()
    # Un `\udcXX` peut etre la SECONDE moitie d'une paire valide : on juge le decode.
    _sans_substitut_isole(json.loads(texte))
    lu = decoder_rapport(texte)
    assert lu == p.rapport
    assert {e.nom for e in lu.sections[0].entrees} == {nom_affichable(n) for n in noms}
    for e in lu.sections[0].entrees:
        e.nom.encode("utf-8")
        assert not any(0xD800 <= ord(c) <= 0xDFFF for c in e.nom)


def test_inv14_nom_non_utf8_ne_produit_aucun_substitut(tmp_path, fd):
    _fichier(tmp_path, b"\xff\xfe")
    _fichier(tmp_path, b"\xed\xa0\x80")
    p = _proj([_exec("lister", fd)])
    donnees = json.loads(serialiser(p.rapport))
    _sans_substitut_isole(donnees)
    assert all(e["nom"] is None for e in donnees["sections"][0]["entrees"])


# === revision 1 : K1 repr, K2 regle/chemin, R3 copie, erreurs non-mapping ===

SECRET = b"secret-xyz"


def _chaines(objet):
    return (repr(objet), str(objet))


def _pas_de_nom(objet):
    for texte in _chaines(objet):
        assert "secret-xyz" not in texte
        assert "secret" not in texte
        assert repr(SECRET) not in texte


def test_k1_aucun_nom_dans_repr_ni_str(tmp_path, fd):
    _fichier(tmp_path, SECRET)
    os.makedirs(os.fsencode(tmp_path / "r") + b"/" + SECRET + b"d")
    executions = [
        _exec("stat", fd, SECRET),
        _exec("lister", fd),
        _exec("du", fd, SECRET + b"d"),
        _exec("stat", fd, SECRET + b"absent"),
    ]
    p = _proj(executions, approuves=[SECRET])
    # garde : le nom approuve est bien dans le rapport lui-meme (le banc est atteignable)
    assert nom_affichable(SECRET) in serialiser(p.rapport)
    for ex in executions:
        _pas_de_nom(ex)
    _pas_de_nom(p)
    _pas_de_nom(p.rapport)
    for section in p.rapport.sections:
        _pas_de_nom(section)


def test_k1_execution_a_fabriquee_a_la_main():
    ex = Execution(
        Requete(OperationA0("lister"), "r", Cible((SECRET,))),
        ResultatListe(_rep(1), (EntreeNommee(SECRET, _e()),), 0, frozenset(), {}),
    )
    _pas_de_nom(ex)
    assert ex == Execution(ex.requete, ex.issue)


def test_k1_projeteur_et_rapports_en_erreur_sans_nom(tmp_path, fd):
    _fichier(tmp_path, SECRET)
    ex = _exec("stat", fd, SECRET)
    projeteur = R._Projeteur(CLE, NomsApprouves([SECRET]))
    R._section(projeteur, ex)
    _pas_de_nom(projeteur)
    for exc in (
        RapportImpossible(MotifImpossible.INCOHERENT),
        RapportImpossible(MotifImpossible.INCOHERENT, RegleRapport.VALEUR, "$"),
        RapportRejete(RegleRapport.VALEUR, "$.sections[0]"),
    ):
        _pas_de_nom(exc)


def _erreurs_sans_cause():
    return Execution(
        _requete("stat", "r", SECRET),
        ResultatStat(_e(), frozenset(), {CategorieErreur.IO: 1}),
    )


def test_k2_impossible_porte_regle_et_chemin():
    ex = _erreurs_sans_cause()
    with pytest.raises(RapportImpossible) as info:
        _proj([ex], approuves=[SECRET])
    e = info.value
    assert e.motif is MotifImpossible.INCOHERENT
    assert e.regle is RegleRapport.ERREURS_SANS_CAUSE
    assert e.chemin == "$.sections[0]"
    assert str(e) == (
        "rapport impossible : incoherent (erreurs_sans_cause $.sections[0])"
    )
    assert e.__cause__ is None
    _pas_de_nom(e)


def test_k2_chemin_designe_la_section_fautive(tmp_path, fd):
    _arbre_simple(tmp_path)
    with pytest.raises(RapportImpossible) as info:
        _proj([_exec("stat", fd, b"a.txt"), _erreurs_sans_cause()])
    assert info.value.chemin == "$.sections[1]"


def test_k2_autres_levees_sans_regle(monkeypatch, tmp_path, fd):
    e = RapportImpossible(MotifImpossible.HORS_BORNE)
    assert (e.regle, e.chemin) == (None, None)
    assert str(e) == "rapport impossible : hors_borne"
    # relu != rapport, sans refus : motif INCOHERENT mais sans regle.
    _arbre_simple(tmp_path)
    monkeypatch.setattr(R, "decoder_rapport", lambda brut: Rapport(1, "x", (), 0, 0))
    with pytest.raises(RapportImpossible) as info:
        _proj([_exec("stat", fd, b"a.txt")])
    assert info.value.motif is MotifImpossible.INCOHERENT
    assert (info.value.regle, info.value.chemin) == (None, None)
    assert str(info.value) == "rapport impossible : incoherent"


def test_k2_refus_du_decodeur_propage_regle_et_chemin(tmp_path, fd, monkeypatch):
    _arbre_simple(tmp_path)

    def rejet(brut):
        raise RapportRejete(RegleRapport.DECOMPTE, "$.sections[0]")

    monkeypatch.setattr(R, "decoder_rapport", rejet)
    with pytest.raises(RapportImpossible) as info:
        _proj([_exec("stat", fd, b"a.txt")])
    assert info.value.regle is RegleRapport.DECOMPTE
    assert info.value.chemin == "$.sections[0]"


@pytest.mark.parametrize("erreurs", [5, None, [(CategorieErreur.IO, 1)], "io", 0.5])
def test_erreurs_non_mapping_est_incoherent(erreurs):
    ex = Execution(
        _requete("stat", "r", b"x"), ResultatStat(_e(), frozenset(), erreurs)
    )
    with pytest.raises(RapportImpossible) as info:
        _proj([ex])
    assert info.value.motif is MotifImpossible.INCOHERENT


@pytest.mark.parametrize("erreurs", [5, None, [1]])
def test_erreurs_non_mapping_liste_et_du_incoherent(erreurs):
    liste = ResultatListe(_rep(0), (), 0, frozenset(), erreurs)
    with pytest.raises(RapportImpossible) as info:
        _proj([Execution(_requete("lister", "r"), liste)])
    assert info.value.motif is MotifImpossible.INCOHERENT


def test_r3_rapport_rejete_copiable_et_picklable():
    import copy
    import pickle

    original = RapportRejete(RegleRapport.DECOMPTE, "$.sections[3]")
    copies = [
        copy.copy(original),
        copy.deepcopy(original),
        pickle.loads(pickle.dumps(original)),
    ]
    for c in copies:
        assert type(c) is RapportRejete
        assert c.regle is RegleRapport.DECOMPTE
        assert c.chemin == "$.sections[3]"
        assert c.args == original.args
        assert str(c) == str(original) == "rapport rejete : decompte ($.sections[3])"


# === A1 : aucune trace a locales ne restitue un nom tiers ni la cle ==========
#
# Contrat (registre « I-1b1 — contrat, revision 2 ») : pour toute levee publique du
# lot, `TracebackException(capture_locals=True)` ne montre ni octets de nom ni cle
# dans les cadres DU LOT. Le cadre de l'appelant (ce banc) est la population
# residuelle declaree : il est filtre explicitement (`_cadre_du_banc`) ; pour ne pas
# mesurer le banc lui-meme, les octets sont construits en expression inline
# (globale `SECRET`/`OCTETS`, jamais une locale).

import traceback

from sophia.executant_noms import (
    decoder_noms_approuves,
    rendu_terminal,
)
from sophia.executant_reference import reference
from sophia.sortie_lecteur import SortieRejetee

SECRET = b"secret" + b"-xyz"
_FORMES = (
    SECRET.decode(),
    repr(SECRET),
    SECRET.hex(),
    SECRET.decode("latin-1"),
    OCTETS.decode("latin-1"),
    repr(OCTETS),
    OCTETS.hex(),
)


def _cadre_du_banc(cadre):
    return cadre.filename == __file__


def _fuites(e, ignorer=_cadre_du_banc):
    """Texte des cadres hors banc (ligne + locales), repr et str de la chaine."""
    morceaux, vus, pile = [], set(), [e]
    while pile:
        x = pile.pop()
        if x is None or id(x) in vus:
            continue
        vus.add(id(x))
        morceaux += [repr(x), str(x), repr(x.args)]
        te = traceback.TracebackException.from_exception(x, capture_locals=True)
        morceaux += list(te.format_exception_only())
        for cadre in te.stack:
            if not ignorer(cadre):
                morceaux += [cadre.line or "", repr(cadre.locals)]
        pile += [x.__context__, x.__cause__]
    texte = "\n".join(morceaux)
    return [f for f in _FORMES if f in texte]


def _lever(appel, type_):
    with pytest.raises(type_) as info:
        appel()
    return info.value


def test_a1_le_detecteur_voit_une_locale_hors_banc():
    # Garde du banc : un cadre hors banc qui detient les octets est vu.
    espace = {}
    exec(compile("def f(nom):\n    raise ValueError('x')\n", "<fuite>", "exec"), espace)  # noqa: S102
    e = _lever(lambda: espace["f"](SECRET), ValueError)
    assert _fuites(e) != []
    assert _fuites(e, ignorer=lambda c: True) == []


def _liste_secrete(entrees, n=None, **kw):
    return _ex(
        "lister",
        _liste(_rep(len(entrees) if n is None else n), entrees),
        SECRET,
        **kw,
    )


def _proj_brut(executions, **kw):
    kw.setdefault("cle", CLE)
    kw.setdefault("approuves", NomsApprouves())
    kw.setdefault("releve", RELEVE)
    return projeter(executions, **kw)


def _ok_secret():
    return _proj_brut(
        [_liste_secrete((EntreeNommee(SECRET, _e()),))],
        approuves=NomsApprouves([SECRET]),
    )


CAS_A1 = [
    ("cle-33-octets", lambda: Cle(OCTETS + b"\n"), ValueError),
    ("cle-str", lambda: Cle(OCTETS.decode("latin-1")), ValueError),
    ("reference-cle-nue", lambda: reference(OCTETS, "r", ()), TypeError),
    (
        "reference-composant",
        lambda: reference(CLE, "r", (SECRET + b"/x",)),
        ValueError,
    ),
    ("nom-affichable-str", lambda: nom_affichable(SECRET.decode()), TypeError),
    ("rendu-terminal-str", lambda: rendu_terminal(SECRET.decode()), TypeError),
    (
        "approuves-non-approuvable",
        lambda: NomsApprouves([SECRET + b"\x1b"]),
        ValueError,
    ),
    ("approuves-non-hachable", lambda: NomsApprouves([SECRET, [1]]), TypeError),
    ("approuves-non-iterable", lambda: NomsApprouves(len(SECRET)), TypeError),
    (
        "noms-valeur",
        lambda: decoder_noms_approuves([(SECRET + b"\x1b").hex()]),
        SortieRejetee,
    ),
    (
        "noms-doublon",
        lambda: decoder_noms_approuves([SECRET.hex(), SECRET.hex()]),
        SortieRejetee,
    ),
    (
        "projeter-hors-borne",
        lambda: _proj_brut(
            [
                _liste_secrete(
                    (
                        EntreeNommee(SECRET, _e()),
                        EntreeNommee(b"zz", _e(uid=2**32)),
                    )
                )
            ]
        ),
        RapportImpossible,
    ),
    (
        "projeter-decompte",
        lambda: _proj_brut([_liste_secrete((EntreeNommee(SECRET, _e()),), n=5)]),
        RapportImpossible,
    ),
    (
        "projeter-nom-en-double",
        lambda: _proj_brut(
            [_liste_secrete((EntreeNommee(SECRET, _e()), EntreeNommee(SECRET, _e())))]
        ),
        RapportImpossible,
    ),
    (
        "projeter-composant-non-admis",
        lambda: _proj_brut([_liste_secrete((EntreeNommee(SECRET + b"/", _e()),))]),
        RapportImpossible,
    ),
    ("projeter-collision", lambda: _collision(), RapportImpossible),
    ("projeter-cle-nue", lambda: _proj_brut([_une()], cle=OCTETS), TypeError),
    ("projeter-executions-brutes", lambda: _proj_brut([SECRET]), TypeError),
    (
        "projeter-releve-naif",
        lambda: _proj_brut([_liste_secrete(())], releve=datetime(2026, 1, 1)),
        ValueError,
    ),
    (
        "projeter-approuves-bruts",
        lambda: _proj_brut([_liste_secrete(())], approuves={SECRET}),
        TypeError,
    ),
    (
        "decoder-non-canonique",
        lambda: decoder_rapport(serialiser(_ok_secret().rapport) + " "),
        RapportRejete,
    ),
    (
        "decoder-references",
        lambda: decoder_rapport(_texte_ref_en_double()),
        RapportRejete,
    ),
    ("decoder-illisible", lambda: decoder_rapport(b"\xff" + SECRET), RapportRejete),
    ("serialiser-bytes", lambda: serialiser(SECRET), TypeError),
]


def _collision():
    # Une reference constante : deux entrees distinctes entrent en collision.
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(R, "reference", lambda *a, **k: "0" * 16)
        return _proj_brut(
            [_liste_secrete((EntreeNommee(SECRET, _e()), EntreeNommee(b"zz", _e())))]
        )
    finally:
        mp.undo()


def _texte_ref_en_double():
    doc = json.loads(serialiser(_ok_secret().rapport))
    s = doc["sections"][0]
    s["entrees"].append(dict(s["entrees"][0]))
    return _texte(doc)


@pytest.mark.parametrize(
    ("appel", "type_"), [pytest.param(a, t, id=i) for i, a, t in CAS_A1]
)
def test_a1_trace_a_locales_sans_nom_ni_cle(appel, type_):
    e = _lever(appel, type_)
    assert _fuites(e) == []


@pytest.mark.parametrize(
    ("appel", "type_"),
    [
        pytest.param(a, t, id=i)
        for i, a, t in CAS_A1
        if i.startswith(("projeter-", "decoder-", "noms-"))
        and i not in ("projeter-collision",)
    ],
)
def test_a1_exception_neuve_sans_contexte(appel, type_):
    e = _lever(appel, type_)
    assert e.__context__ is None
    assert e.__cause__ is None
    assert e.__suppress_context__ is False


def test_a1_collision_est_vraiment_une_collision():
    e = _lever(_collision, RapportImpossible)
    assert e.motif is MotifImpossible.COLLISION_REFERENCE
    assert e.__context__ is None and e.__cause__ is None
    assert _fuites(e) == []


def test_a1_sous_classe_etrangere_traverse_telle_quelle(monkeypatch):
    class Etrangere(ValueError):
        pass

    voulue = Etrangere("etrangere")

    def _interne(*a, **k):
        raise voulue

    monkeypatch.setattr(R, "_projeter", _interne)
    e = _lever(lambda: _proj_brut([_une()]), ValueError)
    assert e is voulue
    # ses cadres sont conserves : le cadre interne `_interne` est dans la trace
    assert any(f.name == "_interne" for f in traceback.extract_tb(e.__traceback__))


def test_references_cas_a_tailles_distinctes_et_ordre_tenu(base):
    # Garde des deux cas REFERENCES : ils ne passent pas par ORDRE_ENTREES.
    liste = _doc(base)["sections"][0]["entrees"]
    assert liste[0]["taille"] != liste[1]["taille"]


def test_references_meme_ref_dans_deux_sections_admise(base):
    doc = _doc(base)
    doc["sections"][1]["cible"] = doc["sections"][0]["entrees"][0]["ref"]
    doc["sections"][1]["entree"]["ref"] = doc["sections"][1]["cible"]
    assert decoder_rapport(_texte(doc)) is not None


def test_references_ordre_prime_sur_references(base):
    # Doublon a meme taille : ORDRE_ENTREES d'abord (contrat A3).
    doc = _doc(base)
    liste = doc["sections"][0]["entrees"]
    liste[1] = {**liste[0]}
    _verifier(RegleRapport.ORDRE_ENTREES, "$.sections[0]", _texte(doc))


# === A2 : RAPPORT_MAX lie a la place reelle du crochet =======================


def test_rapport_max_tient_dans_pipe_buf_avec_le_crochet_reel():
    # Calcule depuis le code : si `injection("")` s'allonge, ce banc rougit. La
    # reserve d'en-tete (256) est le choix du contrat, relue de la difference.
    import select

    from sophia.crochet_claude_code import injection

    place = len(injection(""))
    reserve = select.PIPE_BUF - place - RAPPORT_MAX
    assert reserve >= 256, (place, RAPPORT_MAX, reserve)
    assert place + RAPPORT_MAX + 256 <= select.PIPE_BUF
    # et le contrat n'a pas de mou cache : la reserve vaut exactement 256
    assert RAPPORT_MAX == select.PIPE_BUF - place - 256
