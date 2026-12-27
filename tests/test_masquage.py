"""M-b1 : `sophia.masquage`, le masquage des numeros d'identite et de paiement.

Contrat : registre sophia-memoire-auto, « CONTRAT DU LOT M-b », §2.2 ; les choix hors
contrat (UUID, dates, telephone `+`, IBAN de prose) sont ceux du rapport du lot.

Aucun numero reel : tout est calcule ici depuis les regles de cle, ecrites a part du
module (registre national et BIS : 97 moins le reste, precede d'un 2 depuis 2000 ;
IBAN : ISO 13616 ; carte : Luhn). `LONGUEURS` a ete confronte a python-stdnum 2.2.
"""

import datetime
import random
import time
import uuid

import pytest

from sophia.masquage import LONGUEURS_IBAN, MARQUES, Genre, masquer

RN, IBAN, CB = "[RN masque]", "[IBAN masque]", "[CB masquee]"

LONGUEURS = {
    entree[:2]: int(entree[2:])
    for entree in [
        "AD24",
        "AL28",
        "AT20",
        "BE16",
        "BG22",
        "CH21",
        "CY28",
        "CZ24",
        "DE22",
        "DK18",
        "EE20",
        "ES24",
        "FI18",
        "FR27",
        "GB22",
        "GI23",
        "GR27",
        "HR21",
        "HU28",
        "IE22",
        "IS26",
        "IT27",
        "LI21",
        "LT20",
        "LU20",
        "LV21",
        "MC27",
        "MD24",
        "ME22",
        "MK19",
        "MT31",
        "NL18",
        "NO15",
        "PL28",
        "PT25",
        "RO24",
        "RS22",
        "SE24",
        "SI19",
        "SK24",
        "SM27",
        "VA22",
    ]
}
# Lettres que porte la partie nationale de ces pays (le reste est en chiffres).
LETTRES_BBAN = {"GB": "NWBK", "NL": "ABNA", "IE": "AIBK", "RO": "AAAA", "BG": "BNBG"}


def chiffres(alea, n):
    return "".join(alea.choices("0123456789", k=n))


def cle_rn(neuf, depuis_2000):
    return 97 - int(("2" if depuis_2000 else "") + neuf) % 97


def rn(aa=85, mois=7, jour=30, suite=33, depuis_2000=False):
    neuf = f"{aa:02}{mois:02}{jour:02}{suite:03}"
    return f"{neuf}{cle_rn(neuf, depuis_2000):02}"


def cle_iban(pays, bban):
    valeur = "".join(str(int(c, 36)) for c in bban + pays + "00")
    return f"{98 - int(valeur) % 97:02}"


def iban(pays="BE", graine=1):
    lettres = LETTRES_BBAN.get(pays, "")
    reste = LONGUEURS[pays] - 4 - len(lettres)
    bban = lettres + chiffres(random.Random(f"{pays}{graine}"), reste)
    return pays + cle_iban(pays, bban) + bban


def luhn_juste(numero):
    total = 0
    for rang, c in enumerate(reversed(numero)):
        v = int(c) * (2 if rang % 2 else 1)
        total += v - 9 if v > 9 else v
    return total % 10 == 0


def avec_luhn(debut):
    return next(debut + c for c in "0123456789" if luhn_juste(debut + c))


def carte(longueur=16, premier="4", graine=1):
    alea = random.Random(f"{longueur}{premier}{graine}")
    return avec_luhn(premier + chiffres(alea, longueur - 2))


def grouper(numero, tailles, separateur):
    morceaux, ici = [], 0
    for taille in tailles:
        morceaux.append(numero[ici : ici + taille])
        ici += taille
    assert ici >= len(numero)
    return separateur.join(m for m in morceaux if m)


def par_quatre(numero, separateur):
    return grouper(numero, [4] * 9, separateur)


FORMES_RN = {
    "compact": lambda n: n,
    "officiel": lambda n: f"{n[:2]}.{n[2:4]}.{n[4:6]}-{n[6:9]}.{n[9:]}",
    "barres": lambda n: f"{n[:2]}/{n[2:4]}/{n[4:6]} {n[6:9]} {n[9:]}",
    "espaces": lambda n: grouper(n, [6, 3, 2], " "),
    "insecables": lambda n: grouper(n, [6, 3, 2], "\u00a0"),
    "fines": lambda n: grouper(n, [2, 2, 2, 3, 2], "\u202f"),
    "trois_separateurs": lambda n: grouper(n, [6, 3, 2], " - "),
}


def autour(numero, marque):
    """Le numero entre deux mots : lui seul change."""
    assert masquer(f"voici {numero}, merci") == (f"voici {marque}, merci", 1)


# --- la marque et ses bornes -----------------------------------------------------------


def test_les_marques_sont_fixes_et_ascii():
    assert MARQUES == {Genre.REGISTRE_NATIONAL: RN, Genre.IBAN: IBAN, Genre.CARTE: CB}


def test_la_table_iban_couvre_la_zone_sepa_aux_bonnes_longueurs():
    assert LONGUEURS_IBAN == LONGUEURS


# --- registre national -----------------------------------------------------------------


@pytest.mark.parametrize("forme", FORMES_RN)
@pytest.mark.parametrize(
    "numero",
    [rn(), rn(aa=4, depuis_2000=True), rn(mois=27), rn(mois=47, depuis_2000=True)],
    ids=["avant_2000", "depuis_2000", "bis_20", "bis_40_depuis_2000"],
)
def test_registre_national_masque_sous_chaque_forme(forme, numero):
    autour(FORMES_RN[forme](numero), RN)


@pytest.mark.parametrize("mois", [0, 1, 12, 20, 21, 32, 40, 41, 52])
def test_registre_national_mois_admis(mois):
    autour(rn(mois=mois), RN)


@pytest.mark.parametrize("mois", [13, 19, 33, 39, 53, 60, 99])
def test_registre_national_mois_refuses(mois):
    texte = FORMES_RN["officiel"](rn(mois=mois))
    assert masquer(texte) == (texte, 0)


@pytest.mark.parametrize("jour", [0, 1, 31])
def test_registre_national_jour_admis(jour):
    autour(rn(jour=jour), RN)


@pytest.mark.parametrize("jour", [32, 40, 99])
def test_registre_national_jour_refuse(jour):
    texte = FORMES_RN["officiel"](rn(jour=jour))
    assert masquer(texte) == (texte, 0)


@pytest.mark.parametrize("depuis_2000", [False, True])
def test_registre_national_cle_1_et_97(depuis_2000):
    for voulue in ("01", "97"):
        numero = next(
            n
            for n in (rn(suite=s, depuis_2000=depuis_2000) for s in range(1000))
            if n.endswith(voulue)
        )
        autour(numero, RN)


def test_registre_national_cle_fausse_non_masquee():
    neuf = "850730033"
    justes = {cle_rn(neuf, False), cle_rn(neuf, True)}
    for cle in range(100):
        texte = FORMES_RN["officiel"](f"{neuf}{cle:02}")
        attendu = (RN, 1) if cle in justes else (texte, 0)
        assert masquer(texte) == attendu, cle


# --- IBAN ------------------------------------------------------------------------------


@pytest.mark.parametrize("pays", LONGUEURS)
def test_iban_de_chaque_pays_compact_et_groupe(pays):
    numero = iban(pays)
    autour(numero, IBAN)
    autour(par_quatre(numero, " "), IBAN)


@pytest.mark.parametrize("separateur", [" ", ".", "-", "\u00a0", "\u202f", " - "])
def test_iban_separateurs(separateur):
    autour(par_quatre(iban(), separateur), IBAN)


def test_iban_casse_libre():
    numero = par_quatre(iban("NL"), " ")
    autour(numero.lower(), IBAN)


def test_iban_cle_fausse_non_masque():
    numero = iban()
    for cle in range(100):
        faux = f"BE{cle:02}{numero[4:]}"
        juste = int(f"{faux[4:]}1114{cle:02}") % 97 == 1
        # Une cle fausse peut laisser quatorze chiffres justes selon Luhn (une carte).
        assert (IBAN in masquer(faux)[0]) is juste, cle


def test_iban_tronque_non_reconnu():
    numero = iban("FR")[:-1]
    assert masquer(f"{numero} fin")[0].count(IBAN) == 0


@pytest.mark.parametrize(
    "apres", ["", " merci", ".", " 12 euros", "\n3", ")", " - loyer"]
)
def test_iban_suivi_d_un_texte(apres):
    assert masquer(par_quatre(iban(), " ") + apres) == (IBAN + apres, 1)


@pytest.mark.parametrize("separateur", ["", " "])
def test_iban_colle_a_son_etiquette(separateur):
    assert masquer(f"IBAN{separateur}{iban()}") == (f"IBAN{separateur}{IBAN}", 1)


def phrase_a_cle_juste():
    """Une phrase sans numero de compte qui a, par hasard, la forme et la cle d'un IBAN
    allemand : `de NN ...`, vingt-deux caracteres utiles."""
    for fin in ("mars", "juin", "aout", "mois", "trop", "tout", "cher", "beau", "lent"):
        for objet in ("loyer", "garde", "train", "repas", "cours"):
            for nn in range(100):
                corps = f"eurospourle{objet}de{fin}"[:18].ljust(18, "x")
                valeur = "".join(str(int(c, 36)) for c in f"{corps}de{nn:02}")
                if int(valeur) % 97 == 1:
                    return f"de {nn:02} euros pour le {objet} de {fin} xxxxxxxx"
    raise AssertionError("aucune phrase")


def test_une_phrase_a_cle_iban_juste_par_hasard_n_est_pas_masquee():
    phrase = phrase_a_cle_juste()
    assert masquer(phrase) == (phrase, 0)


# --- cartes ----------------------------------------------------------------------------


@pytest.mark.parametrize("longueur", range(13, 20))
def test_carte_de_13_a_19_chiffres(longueur):
    autour(carte(longueur), CB)


@pytest.mark.parametrize("premier", "23456")
def test_carte_premiers_chiffres_admis(premier):
    autour(carte(premier=premier), CB)


@pytest.mark.parametrize("premier", "01789")
def test_carte_premiers_chiffres_refuses(premier):
    numero = carte(premier=premier)
    assert masquer(numero) == (numero, 0)


@pytest.mark.parametrize("separateur", [" ", "-", "\u00a0", "\u202f", " - "])
def test_carte_separateurs(separateur):
    autour(par_quatre(carte(), separateur), CB)


@pytest.mark.parametrize("tailles", [(4, 6, 5), (4, 4, 4, 3)])
def test_carte_groupements_usuels(tailles):
    autour(grouper(carte(15, "3"), tailles, " "), CB)


def test_carte_cle_fausse_non_masquee():
    numero = carte()
    for dernier in "0123456789":
        faux = numero[:-1] + dernier
        assert masquer(faux) == ((CB, 1) if faux == numero else (faux, 0))


@pytest.mark.parametrize("longueur", [12, 20, 24, 40])
def test_carte_hors_longueur_en_un_bloc_non_masquee(longueur):
    numero = carte(longueur)
    assert masquer(f"ref {numero}.") == (f"ref {numero}.", 0)


@pytest.mark.parametrize("graine", range(200))
def test_une_carte_ne_fuit_pas_derriere_d_autres_nombres(graine):
    """Precedee ou suivie de nombres, la carte disparait entiere."""
    alea = random.Random(graine)
    groupes = [chiffres(alea, 4) for _ in range(4)]
    groupes[0] = "4" + groupes[0][1:]
    numero = avec_luhn("".join(groupes)[:-1])
    avant = " ".join(chiffres(alea, alea.randint(1, 5)) for _ in range(3))
    texte, marques = masquer(f"{avant} {par_quatre(numero, ' ')} {avant}")
    assert marques >= 1
    groupes = [numero[i : i + 4] for i in (0, 4, 8, 12)]
    assert [g for g in groupes if g in texte and g not in avant] == []


def amex_dont_la_fin_est_un_registre():
    """4-6-5 : les 6 et les 5 derniers chiffres font 11 chiffres a cle de registre."""
    for suite in range(1000):
        fin = rn(aa=82, mois=8, jour=14, suite=suite)
        for tete in range(3700, 3800):
            if luhn_juste(f"{tete}{fin}"):
                return f"{tete}{fin}"
    raise AssertionError("aucun")


def carte_dont_la_fin_forme_un_registre_avec_l_echeance(echeance, cvc):
    """Les quatre derniers chiffres, l'echeance `MM/AA` et le code : onze chiffres a cle
    de registre."""
    reste = echeance.replace("/", "") + cvc
    for graine in range(100_000):
        numero = carte(graine=graine)
        neuf_et_cle = numero[-4:] + reste
        mois, jour = int(neuf_et_cle[2:4]), int(neuf_et_cle[4:6])
        cle = int(neuf_et_cle[9:])
        if mois <= 12 and jour <= 31 and cle == cle_rn(neuf_et_cle[:9], False):
            return numero
    raise AssertionError("aucune carte")


def test_une_carte_suivie_de_son_echeance_et_de_son_code_est_masquee():
    for cvc in (f"{i:03}" for i in range(100, 1000)):
        try:
            numero = carte_dont_la_fin_forme_un_registre_avec_l_echeance("12/27", cvc)
        except AssertionError:
            continue
        break
    texte = masquer(f"{par_quatre(numero, ' ')} 12/27 {cvc}")[0]
    assert numero[:4] not in texte and numero[8:12] not in texte, texte


def test_une_carte_dont_la_fin_ressemble_a_un_registre_est_masquee_entiere():
    numero = amex_dont_la_fin_est_un_registre()
    autour(grouper(numero, [4, 6, 5], " "), CB)


# --- bords -----------------------------------------------------------------------------

NUMEROS = {
    "rn": (rn(), RN),
    "rn_points": (FORMES_RN["officiel"](rn()), RN),
    "iban": (iban(), IBAN),
    "iban_groupe": (par_quatre(iban("FR"), " "), IBAN),
}


@pytest.mark.parametrize("nom", NUMEROS)
@pytest.mark.parametrize("colle", "0123456789")
def test_un_chiffre_colle_empeche_la_reconnaissance(nom, colle):
    numero, marque = NUMEROS[nom]
    for texte in (colle + numero, numero + colle):
        assert marque not in masquer(texte)[0], texte


@pytest.mark.parametrize("colle", "0123456789")
def test_un_chiffre_colle_a_une_carte_change_le_nombre(colle):
    numero = carte(19)  # 20 chiffres avec le colle : hors longueur
    for texte in (colle + numero, numero + colle):
        assert masquer(texte) == (texte, 0)


@pytest.mark.parametrize("nom", NUMEROS)
def test_une_lettre_ou_une_ponctuation_collee_n_empeche_rien(nom):
    numero, marque = NUMEROS[nom]
    for avant, apres in (("(", ")"), ("n:", "."), ('"', '"'), ("é ", " é"), ("", "\n")):
        assert masquer(avant + numero + apres) == (avant + marque + apres, 1)


@pytest.mark.parametrize(
    "separateur",
    # Voisins, en Unicode, des separateurs admis compris.
    ["    ", "\n", "\r\n", "\u200b", "\u2003", "\u2006", "\u2008", "\u2016", ",", "_"],
    ids=ascii,
)
def test_au_dela_des_separateurs_admis_rien_n_est_reuni(separateur):
    for numero in (rn(), iban(), carte()):
        texte = separateur.join([numero[:8], numero[8:]])
        assert masquer(texte) == (texte, 0), ascii(texte)


# --- separateurs d'un texte copie (S7) -------------------------------------------------

S7 = [*"\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u2007\u2009\u200a"]
S7_IBAN = [*S7, "\t"]  # arbitrage : la tabulation dans un IBAN seul
GROUPES = {
    RN: lambda sep: grouper(rn(), [2, 2, 2, 3, 2], sep),
    IBAN: lambda sep: par_quatre(iban(), sep),
    CB: lambda sep: par_quatre(carte(), sep),
}


@pytest.mark.parametrize(
    ("marque", "separateur"),
    [(m, s) for m in GROUPES for s in (S7_IBAN if m == IBAN else S7)],
    ids=ascii,
)
def test_s7_chaque_separateur_dans_chaque_genre(marque, separateur):
    for admis in (separateur, f" {separateur} ", separateur * 3):
        autour(GROUPES[marque](admis), marque)
    texte = GROUPES[marque](separateur * 4)
    assert masquer(texte) == (texte, 0)


@pytest.mark.parametrize("separateur", S7, ids=ascii)
def test_s7_registre_national_de_forme_officielle_copie(separateur):
    # Constat hostile 7 : seul le tiret change.
    autour(FORMES_RN["officiel"](rn()).replace("-", separateur), RN)


@pytest.mark.parametrize("marque", [RN, CB])
def test_la_tabulation_ne_reunit_ni_registre_national_ni_carte(marque):
    for tabulation in ("\t", " \t", "\t "):
        texte = GROUPES[marque](tabulation)
        assert masquer(texte) == (texte, 0)


@pytest.mark.parametrize("graine", range(200))
def test_un_tableau_a_tabulations_n_est_pas_masque(graine):
    alea = random.Random(graine)
    # Des colonnes courtes : aucune ne porte un numero a elle seule.
    lignes = [
        "\t".join(chiffres(alea, alea.randint(1, 5)) for _ in range(8))
        for _ in range(20)
    ]
    # Et une ligne dont les colonnes, reunies, feraient une carte et un registre.
    lignes += [GROUPES[CB]("\t"), GROUPES[RN]("\t")]
    texte = "\n".join(lignes)
    assert masquer(texte) == (texte, 0)


@pytest.mark.parametrize("separateur", [*" .-\u00a0\u202f", *S7_IBAN], ids=ascii)
def test_un_montant_apres_un_iban_reste_lisible(separateur):
    for graine in range(100):
        alea = random.Random(graine)
        numero = par_quatre(iban(alea.choice(["BE", "DE", "FR"]), graine), separateur)
        for montant in (chiffres(alea, 4), f"{alea.randint(1, 999)},50 EUR", "1 250"):
            texte = f"loyer {numero}{separateur}{montant}"
            attendu = f"loyer {IBAN}{separateur}{montant}"
            assert masquer(texte) == (attendu, 1), ascii(texte)


@pytest.mark.parametrize(
    "tiret", [s for s in S7 if s not in "\u2007\u2009\u200a"], ids=ascii
)
def test_s7_dates_et_uuid_a_tirets_copies_non_masques(tiret):
    jour = datetime.date(2026, 1, 1)
    for i in range(0, 1500, 7):
        dates = f"{jour + datetime.timedelta(i)} {jour + datetime.timedelta(i + 1)}"
        texte = dates.replace("-", tiret)
        assert masquer(texte) == (texte, 0), ascii(texte)
    seize = carte(16)
    texte = tiret.join([seize[:8], seize[8:12], seize[12:], "1234", "123456789012"])
    assert masquer(texte) == (texte, 0)


# --- ce qui n'est pas masque -----------------------------------------------------------


def entreprise(alea):
    huit = "0" + chiffres(alea, 7)
    return f"{huit}{97 - int(huit) % 97:02}"


def communication(alea):
    dix = chiffres(alea, 10)
    n = f"{dix}{int(dix) % 97 or 97:02}"
    return f"+++{n[:3]}/{n[3:7]}/{n[7:]}+++"


def test_numeros_d_entreprise_non_masques():
    alea = random.Random(3)
    for _ in range(500):
        n = entreprise(alea)
        for texte in (n, f"BE {n[:4]}.{n[4:7]}.{n[7:]}", f"BE{n} TVA"):
            assert masquer(texte) == (texte, 0), texte


def test_communications_structurees_non_masquees():
    alea = random.Random(4)
    for _ in range(500):
        c = communication(alea)
        for texte in (c, c.replace("+", "*"), c.strip("+"), c.strip("+").replace("/", "")):  # fmt: skip
            assert masquer(texte) == (texte, 0), texte


@pytest.mark.parametrize(
    "texte",
    [
        "0470 12 34 56",
        "0470/12.34.56",
        "02/123.45.67",
        "+32 470 12 34 56",
        "+32(0)470 12 34 56",
        "0032 470 12 34 56",
        "1 234,56 €",
        "12.345,67 EUR",
        "1\u202f234\u202f567,89",
        "le 27/12/2026 a 14:30",
        "du 2026-12-27 2026-12-28",
        "27.12.2026 - 31.12.2026",
        "version 2.1.325",
        "192.168.100.200",
    ],
)
def test_texte_ordinaire_non_masque(texte):
    assert masquer(texte) == (texte, 0)


def test_telephone_international_a_cle_juste_non_masque():
    for numero in (rn(aa=32, mois=4, jour=7), carte(13, "3"), carte(15, "4")):
        texte = f"appelle le +{numero}"
        assert masquer(texte) == (texte, 0)


def test_le_plus_ne_couvre_pas_une_carte_trop_longue_pour_un_telephone():
    assert masquer(f"+{carte(16)}") == (f"+{CB}", 1)


def test_uuid_non_masque_meme_a_cle_juste():
    seize = carte(16)
    texte = f"{seize[:8]}-{seize[8:12]}-{seize[12:]}-1234-123456789012"
    uuid.UUID(texte)
    for cas in (texte, f"session {texte}.jsonl"):
        assert masquer(cas) == (cas, 0)


def test_dates_reelles_et_horodatages_non_masques():
    jour = datetime.date(2026, 1, 1)
    for i in range(0, 1500, 7):
        a, b = jour + datetime.timedelta(i), jour + datetime.timedelta(i + 1)
        for texte in (f"{a} {b}", f"{a:%d/%m/%Y} {b:%d/%m/%Y}", f"{a}T08:00:00Z"):
            assert masquer(texte) == (texte, 0), texte


# --- plusieurs, chevauchements, `sauf` -------------------------------------------------


def trois():
    return f"{FORMES_RN['officiel'](rn())} puis {par_quatre(iban(), ' ')} et {par_quatre(carte(), ' ')}."  # fmt: skip


def test_plusieurs_numeros_chacun_sa_marque():
    assert masquer(trois()) == (f"{RN} puis {IBAN} et {CB}.", 3)
    assert masquer(f"{rn()} {rn(suite=2)}") == (f"{RN} {RN}", 2)
    assert masquer(f"{carte()} / {carte(graine=2)}") == (f"{CB} / {CB}", 2)


@pytest.mark.parametrize("graine", range(100))
def test_des_numeros_a_la_suite_ne_laissent_aucun_chiffre(graine):
    alea = random.Random(graine)
    fabriques = [
        lambda: rn(suite=alea.randrange(1000)),
        lambda: par_quatre(carte(graine=alea.random()), " "),
        lambda: par_quatre(iban("DE", alea.random()), " "),
    ]
    numeros = [alea.choice(fabriques)() for _ in range(alea.randint(2, 5))]
    texte, marques = masquer(" ".join(numeros))
    # Des chevauchements par hasard peuvent reunir deux marques, jamais laisser un numero.
    assert not any(c.isdigit() for c in texte), texte
    assert 1 <= marques <= len(numeros)


def fenetres_luhn_chevauchantes():
    """Deux numeros justes qui partagent des groupes : `a b c d` et `b c d e`."""
    alea = random.Random(9)
    while True:
        g = ["4" + chiffres(alea, 3) for _ in range(5)]
        if luhn_juste("".join(g[:4])) and luhn_juste("".join(g[1:])):
            return g


def test_deux_numeros_qui_se_chevauchent_une_seule_marque():
    assert masquer(" ".join(fenetres_luhn_chevauchantes())) == (CB, 1)


@pytest.mark.parametrize("genre", Genre)
def test_sauf_laisse_ce_genre_et_masque_les_autres(genre):
    originaux = {
        Genre.REGISTRE_NATIONAL: FORMES_RN["officiel"](rn()),
        Genre.IBAN: par_quatre(iban(), " "),
        Genre.CARTE: par_quatre(carte(), " "),
    }
    attendu = {g: originaux[g] if g is genre else MARQUES[g] for g in Genre}
    voulu = "{} puis {} et {}.".format(*attendu.values())
    assert masquer(trois(), sauf=frozenset({genre})) == (voulu, 2)


def test_sauf_tout_ne_change_rien():
    assert masquer(trois(), sauf=frozenset(Genre)) == (trois(), 0)


def test_sauf_iban_ne_le_fait_pas_reprendre_comme_carte():
    """Les chiffres d'un IBAN retenu ne sont pas relus comme un autre genre."""
    alea = random.Random(5)
    while True:
        bban = "00" + "4" + chiffres(alea, 15)
        if luhn_juste(bban[2:]):
            break
    numero = par_quatre("DE" + cle_iban("DE", bban) + bban, " ")
    assert masquer(numero) == (IBAN, 1)
    assert masquer(numero, sauf=frozenset({Genre.IBAN})) == (numero, 0)


# --- proprietes sur des textes quelconques ---------------------------------------------

BRIQUES = [
    rn(), FORMES_RN["officiel"](rn(mois=27)), iban(), par_quatre(iban("FR"), " "),
    iban("MT"), iban("NL").lower(), carte(), par_quatre(carte(19), "-"), carte(13),
    "0470", "12", "4", "7", "+", "+++", "-", ".", "/", " ", " ", " ", "\u00a0",
    "\u202f", "\n", "BE", "68", "MT84", "a", "é", "euros", "2026-12-27", "[", "]",
    "550e8400-e29b-41d4-a716-446655440000", "\ud800", "\udfff", "\x00", "\u0663",
    "\uff14", "\u00b2", "\U0001f600", "\u200b", "\u2028", "",
]  # fmt: skip


def soupe(graine):
    alea = random.Random(graine)
    return "".join(alea.choices(BRIQUES, k=alea.randint(0, 40)))


def verifier(texte):
    masque, marques = masquer(texte)
    assert len(masque) <= len(texte), ascii(texte)
    assert marques == sum(masque.count(m) - texte.count(m) for m in MARQUES.values())
    assert (marques == 0) == (masque == texte), ascii(texte)
    return masque


@pytest.mark.parametrize("bloc", range(20))
def test_idempotent_jamais_plus_long_et_compte_les_marques(bloc):
    for graine in range(bloc * 500, (bloc + 1) * 500):
        alea = random.Random(graine)
        texte = " ".join(alea.choices(BRIQUES, k=alea.randint(0, 40)))
        masque = verifier(texte)
        assert masquer(masque) == (masque, 0), ascii(texte)


def test_jamais_plus_long_sur_des_briques_collees():
    for graine in range(5000):
        verifier(soupe(graine))


def test_idempotent_sur_deux_iban_colles():
    masque = masquer(iban() + iban("FR"))[0]
    assert masquer(masque) == (masque, 0)


@pytest.mark.parametrize(
    "texte",
    [
        "",
        " ",
        "\ud800",
        "\udc00" * 50,
        f"\ud800{rn()}\udfff",
        "\x00" * 100,
        "\u0663" * 11,
        "BE\u0663\u0663" + "1" * 12,
        "BE68" + "\u00e9" * 12,
        "4" * 100_000,
        "BE68" * 10_000,
        "+" + "4" * 13,
    ],
    ids=lambda t: ascii(t[:20]),
)
def test_ne_leve_pour_aucune_str(texte):
    masque, marques = masquer(texte)
    assert type(masque) is str and type(marques) is int
    assert len(masque) <= len(texte)


def test_un_texte_vide():
    assert masquer("") == ("", 0)


def test_des_chiffres_non_ascii_ne_sont_pas_des_chiffres():
    pleine_chasse = "".join(chr(0xFF10 + int(c)) for c in carte())
    assert masquer(pleine_chasse) == (pleine_chasse, 0)


# --- cout ------------------------------------------------------------------------------

MOTIFS = {
    "chiffres_isoles": "4 ",
    "bloc": "4",
    "pays": "MT84",
    "iban_espaces": "BE68 ",
    "separateurs": "1   ",
    "separateurs_longs": "BE68" + " " * 40,
    "registres": "85073003328 ",
    "cartes": "4111 ",
    "dates": "2026-12-27 ",
    "uuid": "550e8400-e29b-41d4-a716-446655440000 ",
    "lettres": "a",
    "plus": "+4 ",
    "insecables": "1\u00a0",
}


def duree(texte):
    meilleure = float("inf")
    for _ in range(3):
        avant = time.process_time()
        masquer(texte)
        meilleure = min(meilleure, time.process_time() - avant)
    return meilleure


@pytest.mark.parametrize("nom", MOTIFS)
def test_le_cout_est_lineaire(nom):
    """Quatre fois plus de texte : environ quatre fois plus de temps (quadratique :
    seize). Le plancher absorbe la mesure des motifs presque gratuits."""
    motif = MOTIFS[nom]
    petit, grand = (motif * (n // len(motif)) for n in (50_000, 200_000))
    assert duree(grand) < 9 * max(duree(petit), 0.002)
