"""Le cache de module de `re` ne retient rien du document ni de l'IBAN lu.

Contrat : `_iban_present` rend le meme verdict que l'ancien motif dynamique
`(?<![0-9A-Za-z])<graphie>(?![0-9A-Za-z])` (bords ASCII seuls, casse sensible), et
aucun motif derive du contenu ne reste dans `re._cache` / `re._cache2`.
"""

import functools
import gc
import itertools
import json
import random
import re
import string
import sys

import pytest

from sophia import sortie_lecteur as sl
from sophia.sortie_lecteur import SortieRejetee, valider_sortie

# IBAN de test a cle valide, assez singuliers pour ne pas figurer dans un motif constant.
IBAN_A = "NL91ABNA0417164300"
IBAN_B = "BE68539007547034"


def _reference(source: str, iban: str) -> bool:
    """L'ancien comportement, reproduit tel quel (reference locale du banc)."""
    return any(
        re.search(rf"(?<![0-9A-Za-z]){re.escape(g)}(?![0-9A-Za-z])", source)
        for g in sl._graphies_iban(iban)
    )


def _caches():
    return [c for c in (getattr(re, "_cache", None), getattr(re, "_cache2", None)) if c]


def _fuites(iban: str) -> list[str]:
    """Entrees du cache `re` dont le motif ou la cle porte l'IBAN ou une graphie."""
    morceaux = {iban, iban[:8], iban[-8:], *sl._graphies_iban(iban)}
    morceaux |= {re.escape(m) for m in list(morceaux)}
    trouvees = []
    for cache in _caches():
        for cle, motif in list(cache.items()):
            texte = repr(cle) + repr(getattr(motif, "pattern", motif))
            if any(m in texte for m in morceaux):
                trouvees.append(texte)
    return trouvees


def _doc_ligne(iban: str) -> dict:
    return {
        "type_document": "ligne_bancaire",
        "langue": "fr",
        "categorie": None,
        "emetteur_id": None,
        "date_document": None,
        "texte": None,
        "anomalies": [],
        "ligne_bancaire": {
            "date_operation": "2024-02-29",
            "date_valeur": None,
            "montant_centimes": -1250,
            "devise": "EUR",
            "iban_contrepartie": iban,
            "communication_structuree": None,
            "libelle": None,
        },
        "invitation_agenda": None,
    }


def _essayer(iban: str, document: bytes) -> bool:
    try:
        valider_sortie(json.dumps(_doc_ligne(iban)), document=document)
    except SortieRejetee:
        return False
    return True


@pytest.mark.parametrize("graphie", [0, 1])
def test_validation_acceptee_ne_laisse_aucun_motif_derive_de_l_iban(graphie):
    re.purge()
    doc = f"Virement vers {sl._graphies_iban(IBAN_A)[graphie]} merci".encode()
    assert _essayer(IBAN_A, doc) is True
    assert _fuites(IBAN_A) == []


def test_validation_rejetee_ne_laisse_aucun_motif_derive_de_l_iban():
    re.purge()
    assert _essayer(IBAN_B, b"aucun compte mentionne ici") is False
    assert _fuites(IBAN_B) == []


def test_iban_present_direct_ne_retient_rien_ni_en_trouve_ni_en_absent():
    re.purge()
    assert sl._iban_present(f"x {IBAN_A} y", IBAN_A) is True
    assert sl._iban_present("rien", IBAN_B) is False
    assert _fuites(IBAN_A) == []
    assert _fuites(IBAN_B) == []


def test_le_detecteur_de_fuite_mord_sur_un_motif_derive_de_l_iban():
    # Garde du banc : sans cela, `_fuites` pourrait ne jamais rien voir.
    re.purge()
    re.search(rf"(?<!x){re.escape(IBAN_A)}(?!x)", "")
    assert _fuites(IBAN_A) != []
    re.purge()


def _cas_aux_bords(iban):
    g1, g2 = sl._graphies_iban(iban)
    bords = ["", " ", "A", "z", "0", "9", "-", "é", "٣", "１", "_", "\n", "É"]
    cas = []
    for g in (g1, g2):
        for av, ap in itertools.product(bords, bords):
            cas.append(av + g + ap)
    cas += [
        "",
        g1,
        g2,
        g1.lower(),
        g2.lower(),
        g1.swapcase(),
        g1 + g1,
        g1 + " " + g1,
        # premiere occurrence bordee, la suivante libre, et inversement
        "A" + g1 + " " + g1,
        g1 + "Z " + g1,
        "0" + g1 + "\n" + g1 + "\n",
        g1 + "1" + g1,
        "x" + g1 + g1 + "x",
        # IBAN contenu dans un plus long identifiant, et quasi-occurrences
        g1 + g1[-4:],
        g1[:-1],
        g1[1:],
        "BE71 0961 2345 6769 " + g2,
        "A" + g2 + " " + g2 + "B",
        g2.replace(" ", "  "),
        g2.replace(" ", " "),
        g2.replace(" ", ""),
        g1[:4] + " " + g1[4:],
    ]
    return cas


@pytest.mark.parametrize("iban", [IBAN_A, IBAN_B, "FR7630006000011234567890189"])
def test_le_verdict_est_celui_de_l_ancien_motif_sur_les_cas_aux_bords(iban):
    cas = _cas_aux_bords(iban)
    attendus_vrais = 0
    for source in cas:
        attendu = _reference(source, iban)
        attendus_vrais += attendu
        assert sl._iban_present(source, iban) is attendu, repr(source)
    # la table doit couvrir les deux verdicts, sinon elle ne prouve rien
    assert 0 < attendus_vrais < len(cas)


@pytest.mark.parametrize(
    ("source", "attendu"),
    [
        ("", False),
        (IBAN_A, True),
        ("é" + IBAN_A + "é", True),
        ("٣" + IBAN_A + "１", True),
        ("A" + IBAN_A, False),
        (IBAN_A + "0", False),
        ("A" + IBAN_A + " " + IBAN_A, True),
        (IBAN_A + "a " + IBAN_A + "1 " + IBAN_A, True),
        (IBAN_A.lower(), False),
    ],
)
def test_verdicts_attendus_explicites(source, attendu):
    # Valeurs ecrites a la main depuis le contrat, independantes de la reference.
    assert sl._iban_present(source, IBAN_A) is attendu


@pytest.mark.parametrize(
    "source",
    [
        # la graphie se recouvre elle-meme : la 1re occurrence (pos 1) est bordee
        # par `x`, la libre commence 5 caracteres plus loin, DANS la 1re. Un pas
        # a `fin` au lieu de `debut + 1` la saute.
        "xAAAA AAAA AAAA",
        "xAAAA AAAA AAAA AAAA",
    ],
)
def test_occurrences_qui_se_recouvrent_sont_toutes_essayees(source):
    # Reference locale : l'ancien `re.search`, qui essaie toutes les positions.
    assert _reference(source, "AAAAAAAA") is True
    assert sl._iban_present(source, "AAAAAAAA") is True


# --- Passe hostile 1, H1-1 : la classe des bords interdits, caractere par caractere.

# Chaque caractere ASCII, plus des non ASCII qui ressemblent a des lettres ou des chiffres
# (casse speciale, chiffres non latins, pleine chasse, combinant, astral) : aucun ne doit
# etre un bord interdit.
VOISINS = [chr(c) for c in range(128)] + list("éÉ٣１ßİı\u212aſ\u0301\U0001f600")


@pytest.mark.parametrize("iban", [IBAN_A, IBAN_B])
def test_chaque_voisin_borde_comme_l_ancien_motif(iban):
    for graphie in sl._graphies_iban(iban):
        for c in VOISINS:
            for source in (c + graphie, graphie + c, " " + c + graphie + " "):
                assert sl._iban_present(source, iban) is _reference(source, iban), repr(
                    source
                )


def test_la_classe_des_bords_interdits_est_l_alphanumerique_ascii_exactement():
    # Garde l'ajout d'un non ASCII hors de l'echantillon VOISINS.
    assert sl._HORS_IBAN == frozenset(string.ascii_letters + string.digits)


# --- Passe hostile 1, H1-2 : « pour toute entree », chevauchement a distance 1.


def test_occurrence_libre_a_un_caractere_de_la_premiere_est_trouvee():
    # `--` en 1 est bordee par `x` ; la libre commence en 2, a un pas de la premiere.
    # Tout pas >= 2 (ou un saut a `fin`) la manque.
    assert _reference("x---", "--") is True
    assert sl._iban_present("x---", "--") is True


# --- Passe hostile 1, H1-3 : aucune retention au niveau d'un module, `re` ou pas.


def _iban_be(rng: random.Random) -> str:
    # Construit a l'execution : la chaine n'existe nulle part ailleurs dans le processus.
    bban = "".join(rng.choice("0123456789") for _ in range(12))
    reste = int("".join(str(int(c, 36)) for c in bban + "BE00")) % 97
    return f"BE{98 - reste:02d}{bban}"


# Chaines internees par le temoin `temoin_intern`, gardees vivantes le temps de la mesure :
# depuis Python 3.12 l'internement est « mortel » (une chaine internee que plus rien ne
# tient sort de la table), donc sans cette garde le temoin ne laisserait aucune trace.
_TENUES: list[str] = []


def _appel(
    graine: int, accepte: bool, temoin_re: bool, temoin_intern: bool = False
) -> tuple[str, str]:
    """Un `valider_sortie` dont le document porte l'IBAN (ou non) et un jeton propre.
    Ne rend que les aiguilles a l'envers : apres retour, seul le code teste peut tenir
    l'IBAN ou le jeton a l'endroit."""
    rng = random.Random(graine)
    iban = _iban_be(rng)
    jeton = "".join(rng.choice("QXJZ") for _ in range(24))
    if accepte:
        texte = f"Virement {sl._graphies_iban(iban)[1]} motif {jeton} fin"
    else:
        texte = f"Rien ici motif {jeton} fin"
    assert _essayer(iban, texte.encode()) is accepte
    if temoin_re:
        re.search(re.escape(jeton), "")
    if temoin_intern:
        # Chaine neuve a chaque appel (derivee de l'IBAN genere), donc jamais deja internee.
        _TENUES.append(sys.intern("temoin-intern-" + iban))
    return iban[::-1], jeton[::-1]


def _retenues(aiguilles: list[str]) -> list[str]:
    """Chaines atteignables (gc.get_objects + sys.modules, referents compris, donc
    tuples et dicts non suivis par le gc) qui contiennent une aiguille."""
    vus = {id(aiguilles), *map(id, aiguilles)}
    pile = list(gc.get_objects()) + list(sys.modules.values())
    trouvees = []
    while pile:
        o = pile.pop()
        if id(o) in vus:
            continue
        vus.add(id(o))
        if type(o) is str:
            trouvees += [o[:80] for a in aiguilles if a in o]
            continue
        if isinstance(o, (bytes, bytearray)):
            continue
        pile.extend(gc.get_referents(o))
    return trouvees


def _mesurer(
    accepte: bool, temoin_re: bool, n: int = 10, temoin_intern: bool = False
) -> tuple[list[str], int]:
    re.purge()
    _TENUES.clear()
    _appel(
        10_000, accepte, temoin_re, temoin_intern
    )  # chauffe : ce qui s'interne une fois pour toutes
    re.purge()
    gc.collect()
    interne_avant = sys.getunicodeinternedsize()
    envers = [_appel(g, accepte, temoin_re, temoin_intern) for g in range(n)]
    gc.collect()
    interne_delta = sys.getunicodeinternedsize() - interne_avant
    aiguilles = [a[::-1] for paire in envers for a in paire]
    trouvees = _retenues(aiguilles)
    re.purge()
    _TENUES.clear()
    return trouvees, interne_delta


@pytest.mark.parametrize("accepte", [True, False])
def test_aucune_chaine_du_document_ni_de_l_iban_ne_reste_atteignable(accepte):
    trouvees, interne_delta = _mesurer(accepte, temoin_re=False)
    assert trouvees == []
    assert interne_delta == 0


def test_le_detecteur_de_retention_voit_un_motif_re_temoin():
    # Garde : un `re.search` sur le jeton doit etre vu, 10 appels -> 10 jetons.
    trouvees, _ = _mesurer(True, temoin_re=True)
    assert len(trouvees) >= 10


def test_le_detecteur_de_retention_voit_un_cache_functools(monkeypatch):
    # Garde : la retention hors `re` (cache de fonction au niveau module) doit etre vue.
    monkeypatch.setattr(sl, "_graphies_iban", functools.cache(sl._graphies_iban))
    trouvees, _ = _mesurer(False, temoin_re=False)
    assert len(trouvees) >= 10


def test_le_detecteur_d_internement_voit_une_chaine_derivee_de_l_iban_internee():
    # Garde : sans elle, `interne_delta == 0` pourrait etre vacant (compteur aveugle,
    # chauffe qui absorbe tout). Une chaine neuve par appel -> une entree par appel.
    n = 10
    _, interne_delta = _mesurer(True, temoin_re=False, n=n, temoin_intern=True)
    assert interne_delta >= n
