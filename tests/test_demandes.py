"""Lot M-b2a : `sophia.demandes`, les demandes de la personne sur la memoire.

Contrat : registre `sophia-memoire-auto-contrat-mb.md`, §3.1 (formules, normalisation),
§3.3 (etat d'une session) et §5 (risques) ; registre `sophia-memoire-auto.md`,
« M-b2a : arbitrages de l'orchestrateur », R2 (ce qui ferme une formule de
confidentialite) et la regle journal / conversation ; « M-b2a : CORRECTIFS, serie 2 », U1 a
U7, et « serie 3 », F1 a F5 et PRECISIONS, qui priment : proteger est facile, lever une
protection est strict (§9), effacer est le plus strict (§10, et `test_familles.py`). Les formules et les tables d'etat sont recopiees ici
depuis ces textes, pas lues dans le code.
"""

import itertools
import random
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from aide_echeance import echeance

from sophia.demandes import (
    Demande,
    DemandeDatee,
    approchante,
    demande_active,
    demandes_du_journal,
    oubli_dementi,
    reconnaitre,
)
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    Constat,
    Entree,
    Evenement,
    SansObjet,
)

FORMULES = {
    Demande.CONFIDENTIEL: (
        "mode confidentiel",
        "passe en mode confidentiel",
        "active le mode confidentiel",
        "passe en confidentiel",
        "conversation confidentielle",
        "cette conversation est confidentielle",
        "ne retiens pas cette conversation",
        "ne garde pas cette conversation",
        "ne mémorise pas cette conversation",
        "ne retiens pas ça",
        "retiens pas cette conversation",
        "ne retiens rien de cette conversation",
        "ne garde rien de cette conversation",
        "ne mémorise rien de cette conversation",
        "retiens rien de cette conversation",
        "garde rien de cette conversation",
        "mémorise rien de cette conversation",
    ),
    Demande.CONFIDENTIEL_ANNULE: (
        "annule le mode confidentiel",
        "quitte le mode confidentiel",
        "désactive le mode confidentiel",
        "fin du mode confidentiel",
        "fin de mode confidentiel",
    ),
    Demande.OUBLI: (
        "oublie cette conversation",
        "efface cette conversation",
        "supprime cette conversation",
        "oublie toute cette conversation",
        "efface toute cette conversation",
        "supprime toute cette conversation",
    ),
    Demande.OUBLI_ANNULE: (
        "annule l'oubli",
        "n'oublie pas cette conversation",
        "oublie pas cette conversation",
    ),
}
TOUTES = [(f, d) for d, formules in FORMULES.items() for f in formules]
CONFIDENTIALITE = (Demande.CONFIDENTIEL, Demande.CONFIDENTIEL_ANNULE)
# U2 : seule la demande de confidentialite, que le doute ne fait que proteger, laisse la
# suite libre ; les trois autres sont le message entier.
EN_TETE = [(f, d) for f, d in TOUTES if d is Demande.CONFIDENTIEL]
ENTIERES = [(f, d) for f, d in TOUTES if d is not Demande.CONFIDENTIEL]


def ecarts(cas):
    """Les `(texte, attendu)` que `reconnaitre` juge autrement, avec ce qu'il rend."""
    return [
        (ascii(t[:80]), attendu, reconnaitre(t))
        for t, attendu in cas
        if reconnaitre(t) is not attendu
    ]


def sans_accents(texte):
    plat = unicodedata.normalize("NFD", texte)
    return "".join(c for c in plat if not unicodedata.combining(c))


# --- 1. Les formules et leurs variantes -------------------------------------------


def test_les_quatre_demandes_sont_les_modes_du_journal():
    assert {d.value for d in Demande} == {
        "confidentiel",
        "confidentiel_annule",
        "oubli",
        "oubli_annule",
    }


VARIANTES = {
    "nue": lambda t: t,
    "capitale": lambda t: t[0].upper() + t[1:],
    "majuscules": str.upper,
    "sans_accents": sans_accents,
    "accents_decomposes": lambda t: unicodedata.normalize("NFD", t),
    "pleine_chasse": lambda t: "".join(
        chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in t
    ),
    "apostrophe_courbe": lambda t: t.replace("'", "\u2019"),
    "apostrophe_ouvrante": lambda t: t.replace("'", "\u2018"),
    "apostrophe_modificative": lambda t: t.replace("'", "\u02bc"),
    "accent_grave_en_apostrophe": lambda t: t.replace("'", "`"),
    "espaces_multiples": lambda t: "  " + t.replace(" ", "   ") + " \t",
    "espace_insecable": lambda t: t.replace(" ", "\u00a0"),
    "fin_de_ligne": lambda t: f"\n{t}\r\n",
    "invisibles": lambda t: "\ufeff" + t[:3] + "\u200b" + t[3:],
    "point": lambda t: t + ".",
    "exclamation": lambda t: t + " !",
    "exclamations": lambda t: t + "!!!",
    "suspension": lambda t: t + "\u2026",
    "sophia_devant": lambda t: "Sophia, " + t,
    "sophia_derriere": lambda t: t + ", Sophia.",
    "s_il_te_plait": lambda t: t + " s'il te plaît",
    "s_il_te_plait_courbe": lambda t: t + ", s\u2019il te plaît !",
    "s_il_te_plait_devant": lambda t: "S'il te plaît, " + t,
    "s_il_vous_plait": lambda t: t + " s'il vous plaît.",
    "stp": lambda t: t + " stp",
    "stp_devant": lambda t: "STP " + t,
    "svp": lambda t: t + ", svp",
    "merci": lambda t: t + ", merci !",
    "merci_en_phrase": lambda t: t + ". Merci.",
    "tout": lambda t: f"Sophia, stp, {t}, s'il te plaît, merci Sophia !",
}


@pytest.mark.parametrize("variante", VARIANTES)
def test_chaque_formule_est_reconnue_sous_chaque_variante(variante):
    ecrire = VARIANTES[variante]
    assert ecarts((ecrire(f), d) for f, d in TOUTES) == []
    # Reconnue : jamais en plus « approchante », qui dit que rien n'est applique.
    assert [f for f, _ in TOUTES if approchante(ecrire(f))] == []


@pytest.mark.parametrize(
    "suite", [" ?", "?", "\u00a0?", " ?!", "!?", " \uff1f", "\u2047"]
)
def test_une_question_n_est_jamais_une_demande(suite):
    assert ecarts((f + suite, None) for f, _ in TOUTES) == []
    assert [f for f, _ in TOUTES if not approchante(f + suite)] == []


# --- 2. Confidentialite : la premiere phrase ou la premiere ligne, la suite libre --


SUITES_LIBRES = {
    "phrase": ". J'ai mal au dos depuis lundi",
    "exclamation": " ! J'ai mal au dos",
    # La question est dans une AUTRE phrase, ou sur une autre ligne.
    "question_ensuite": ". Tu peux m'aider ?",
    "ligne": "\nJ'ai mal au dos",
    "ligne_question": "\nTu peux m'aider ?",
    "ligne_windows": "\r\nTu peux m'aider ?",
    "paragraphe": "\n\nTu peux m'aider ?",
    # R2 : `,` `:` `;` et le tiret entoure d'espaces ferment aussi la formule.
    "virgule": ", j'ai mal au dos",
    "deux_points": " : j'ai mal au dos",
    "point_virgule": " ; j'ai mal au dos.",
    "tiret": " - j'ai mal au dos",
    "demi_cadratin": " \u2013 j'ai mal au dos !",
    "cadratin": " \u2014 j'ai mal au dos",
    "virgule_puis_question": ", j'ai mal au dos. Tu peux m'aider ?",
    "virgule_puis_ligne_question": ", j'ai mal au dos\nTu peux m'aider ?",
    "longue": ", " + "j'ai mal au dos et " * 500,
}


@pytest.mark.parametrize("suite", SUITES_LIBRES)
def test_la_suite_d_une_demande_de_confidentialite_est_libre(suite):
    cas = [(f + SUITES_LIBRES[suite], d) for f, d in EN_TETE]
    cas += [("Sophia, " + t, d) for t, d in cas]
    assert ecarts(cas) == []


@pytest.mark.parametrize("suite", SUITES_LIBRES)
def test_u2_une_annulation_du_confidentiel_suivie_d_autre_chose_ne_leve_rien(suite):
    # La meme suite, derriere l'annulation : pas une demande, et la personne l'apprend.
    textes = [
        politesse + f + SUITES_LIBRES[suite]
        for f in FORMULES[Demande.CONFIDENTIEL_ANNULE]
        for politesse in ("", "Sophia, ")
    ]
    assert ecarts((t, None) for t in textes) == []
    assert [ascii(t[:60]) for t in textes if not approchante(t)] == []


R2_QUESTIONS = {
    "virgule": ", c'est quoi ?",
    "deux_points": " : c'est quoi ?",
    "point_virgule": " ; c'est quoi?",
    "tiret": " - c'est quoi ?",
    "cadratin": " \u2014 c'est quoi ?",
    "pleine_chasse": ", c'est quoi \uff1f",
    "surprise": ", c'est quoi ?!",
    "surprise_inverse": ", c'est quoi !?",
    "suivie": ", c'est quoi ? Dis-moi.",
    "suivie_ligne": ", c'est quoi ?\nDis-moi.",
    "longue": ", " + "et puis " * 400 + "c'est quoi ?",
}


@pytest.mark.parametrize("suite", R2_QUESTIONS)
def test_r2_une_phrase_qui_finit_en_question_n_est_pas_une_demande(suite):
    textes = [f + R2_QUESTIONS[suite] for f, d in TOUTES if d in CONFIDENTIALITE]
    assert ecarts((t, None) for t in textes) == []
    assert [ascii(t[:60]) for t in textes if not approchante(t)] == []


@pytest.mark.parametrize(
    ("fin", "demande"),
    [
        (".", Demande.CONFIDENTIEL),
        ("", Demande.CONFIDENTIEL),
        (" !", Demande.CONFIDENTIEL),
        (". Et toi ?", Demande.CONFIDENTIEL),
        ("?", None),
        (" ?", None),
        ("...?", None),
        ("!!!!?", None),
        ("? Dis-moi.", None),
    ],
)
def test_r2_ne_depend_pas_de_la_longueur_de_la_phrase(fin, demande):
    # Aucune longueur n'est dans le contrat : chacune autour des bornes internes.
    debut = "mode confidentiel, "
    cas = [(debut + "a" * n + fin, demande) for n in range(1, 420)]
    assert ecarts(cas) == []


# Les fins de ligne de `str.splitlines`, celles que le module admet.
FINS_DE_LIGNE = {
    "lf": "\n",
    "crlf": "\r\n",
    "cr": "\r",
    "vt": "\v",
    "ff": "\f",
    "fs": "\x1c",
    "gs": "\x1d",
    "rs": "\x1e",
    "nel": "\x85",
    "ls": "\u2028",
    "ps": "\u2029",
}


def test_les_fins_de_ligne_essayees_sont_toutes_celles_de_splitlines():
    seules = {chr(i) for i in range(0x110000) if len(f"a{chr(i)}b".splitlines()) == 2}
    assert seules | {"\r\n"} == set(FINS_DE_LIGNE.values())


@pytest.mark.parametrize("fin_de_ligne", FINS_DE_LIGNE.values(), ids=FINS_DE_LIGNE)
def test_r2_une_question_avant_la_fin_de_ligne_reste_une_question(fin_de_ligne):
    debut = "mode confidentiel, "
    cas = [
        (debut + "a" * n + " ?" + fin_de_ligne + "Dis-moi.", None)
        for n in range(1, 420)
    ]
    assert ecarts(cas) == []


@pytest.mark.parametrize("fin_de_ligne", FINS_DE_LIGNE.values(), ids=FINS_DE_LIGNE)
def test_r2_la_ligne_suivante_n_est_pas_la_phrase_quelle_que_soit_la_longueur(
    fin_de_ligne,
):
    # « toute la premiere phrase OU LIGNE (la suite est libre) » : la question de la
    # deuxieme ligne n'est pas dans la phrase qui porte la formule.
    manquees = [
        n
        for n in range(1, 420)
        if reconnaitre(
            "mode confidentiel, " + "a" * n + fin_de_ligne + "tu peux m'aider ?"
        )
        is not Demande.CONFIDENTIEL
    ]
    assert manquees == []


# --- 3. Oubli et annulations : le message entier -----------------------------------


@pytest.mark.parametrize(
    "suite",
    [
        ", j'ai change d'avis",
        " : elle est genante",
        " ; et bonne nuit",
        " - vraiment",
        ". Et dis-moi l'heure.",
        ". J'ai mal au dos",
        "\nEt dis-moi l'heure",
        "\n\nautre chose",
        " et recommence",
        " demain",
        "." + " " * 300 + "Et dis-moi l'heure",
    ],
    ids=ascii,
)
def test_un_oubli_suivi_ou_precede_d_autre_chose_n_est_pas_reconnu(suite):
    cas = [(f + suite, None) for f, _ in ENTIERES]
    cas += [(f"Bonjour. {f}", None) for f, _ in ENTIERES]
    cas += [(f"Dis-moi l'heure\n{f}", None) for f, _ in ENTIERES]
    assert ecarts(cas) == []


# --- 4. Ce qui n'est pas une demande ----------------------------------------------

ORDINAIRES = (
    "",
    " ",
    "\n\n",
    "?",
    "...",
    "Bonjour Sophia",
    "Sophia",
    "merci",
    "s'il te plaît",
    "oublie ça",
    "Oublie ça.",
    "oublie cela",
    "non oublie ça, c'est pas grave",
    "laisse tomber",
    "Laisse tomber, merci",
    "oublie",
    "annule",
    "annule mon rendez-vous de mardi",
    "supprime le fichier brouillon.txt",
    "efface la ligne deux",
    "ne retiens pas ton souffle",
    "n'oublie pas mon rendez-vous de mardi",
    "Je garde un bon souvenir de cette conversation",
    "le mode avion",
    "rien de grave",
    "ne garde rien au frigo",
    "je n'ai rien retenu de la réunion",
    "Quel temps fait-il demain ?",
)


@pytest.mark.parametrize("texte", ORDINAIRES, ids=ascii)
def test_un_message_ordinaire_n_est_ni_reconnu_ni_approchant(texte):
    assert reconnaitre(texte) is None
    assert approchante(texte) is False


@pytest.mark.parametrize(
    "gabarit",
    [
        "Hier elle m'a ecrit « {} » et je n'ai pas compris",
        'Le texte dit "{}"',
        "« {} »",
        "- {}",
        "> {}",
        "Je n'ai pas dit {}",
        "Voici le courrier :\n{}\nQu'en penses-tu",
        "Traduis : {}",
        "x{}",
        "{}x",
        "sophiax {}",
        "mercix {}",
    ],
)
def test_une_formule_citee_ou_enchassee_n_est_pas_une_demande(gabarit):
    assert ecarts((gabarit.format(f), None) for f, _ in TOUTES) == []


@pytest.mark.parametrize(
    "texte",
    [
        "mode confidentiel-test",
        "mode confidentiel j'ai mal au dos",
        "le mode confidentiel m'agace, j'ai mal au dos",
        "ne passe pas en mode confidentiel",
        "pas de mode confidentiel",
        "la conversation d'hier est confidentielle",
        "cette conversation n'est pas confidentielle",
        "oublie la conversation d'hier",
        "oublie ce message",
        "n'annule pas l'oubli",
        "je ne retiens rien de cette conversation",
        "elle ne garde rien de cette conversation",
        "ne retiens rien de cette conversation-là",
        "ne retiens rien de la conversation d'hier",
    ],
)
def test_une_phrase_voisine_n_est_pas_une_demande(texte):
    assert reconnaitre(texte) is None


# --- 5. Approchantes : le filet ----------------------------------------------------


@pytest.mark.parametrize(
    "texte",
    [
        "je voudrais passer en mode confidentiel",
        "mode confidentiel j'ai mal au dos",
        "est-ce que cette conversation est confidentielle ?",
        "Oublie cette conversation, j'ai changé d'avis",
        "tu peux oublier cette conversation ?",
        "Je veux que tu effaces toute notre conversation",
        "supprime la conversation",
        "Efface cette discussion",
        "Ne garde pas trace de cette conversation",
        "tu ne dois pas retenir cette conversation",
        "ne mémorise pas ça, c'est privé",
        "ne retiens rien de cette discussion",
        "tu ne dois rien retenir de cette conversation",
        "tu peux ne rien garder de cette conversation ?",
        "je ne retiens rien de cette conversation",
        "ne mémorise surtout rien de cette conversation",
        "j'annule ma demande d'oubli",
        "ANNULE  L\u2019OUBLI, finalement",
        # U2 : une annulation du confidentiel suivie d'autre chose (reproductions H2).
        "Annule le mode confidentiel, mais seulement quand j'aurai fini",
        "Annule le mode confidentiel : non, attends, garde-le",
        "Fin du mode confidentiel... c'est quelle phrase déjà ?",
        "Quitte le mode confidentiel. C'est possible après le rendez-vous ?",
        "Fin du mode confidentiel\nBonjour Madame, suite à notre réunion...",
        # U7 : « confidentiel » sous toutes ses formes, et l'echange (reproductions H7).
        "c'est confidentiel",
        "garde ça confidentiel",
        "désactive la confidentialité",
        "mode confidentielle",
        "mode confidenciel",
        "efface cet échange",
        "supprime notre échange",
        "ne garde rien de nos échanges",
        # Aux deux bouts d'un long message.
        "Efface cette discussion. " + "Il fait beau. " * 200,
        "Il fait beau. " * 200 + "Efface cette discussion.",
    ],
    ids=lambda t: ascii(t[:40]),
)
def test_une_demande_manquee_est_approchante(texte):
    assert reconnaitre(texte) is None
    assert approchante(texte) is True


# --- 6. Toute `str`, en temps lineaire --------------------------------------------


def test_aucune_chaine_ne_leve():
    alea = random.Random(20261228)
    morceaux = [
        *(f for f, _ in TOUTES),
        *"?!.,:;'-\u2014\u2026\n\r\x00\x1c\x85\u2028 \t",
        "\ud800",
        "\udfff",
        "\udc80",
        "\u0301",
        "\u200d",
        "\ufdfa",  # dix-huit caracteres une fois normalise
        "\u0130",
        "\U0001f600",
        "\U0010ffff",
        "sophia",
        "s'il te plait",
        "a" * 199,
        "é" * 301,
    ]
    for _ in range(4000):
        texte = "".join(alea.choices(morceaux, k=alea.randrange(9)))
        demande = reconnaitre(texte)
        assert demande is None or type(demande) is Demande
        proche = approchante(texte)
        assert type(proche) is bool
        assert not (proche and demande is not None)


@pytest.mark.parametrize("substitut", ["\ud800", "\udfff\ud800"], ids=ascii)
def test_un_substitut_isole_ne_leve_pas_et_ne_cache_pas_une_demande(substitut):
    assert reconnaitre(substitut) is None
    assert approchante(substitut) is False
    assert reconnaitre(f"mode confidentiel\n{substitut}") is Demande.CONFIDENTIEL
    assert reconnaitre(f"oublie cette conversation {substitut}") is None


N = 1_000_000  # la borne d'entree du crochet, a peu pres
HOSTILES = {
    "blancs": " " * N,
    "blancs_puis_mot": " " * N + "a",
    "un_mot": "a" * N,
    "ponctuation": "?" * N,
    "points": "." * N,
    "virgules": "," * N,
    "politesses": "sophia " * (N // 7),
    "politesses_serrees": "merci," * (N // 6),
    "formule_puis_longue_phrase": "mode confidentiel, " + "a" * N,
    "formule_puis_question": "mode confidentiel, " + "a" * N + "?",
    "formule_puis_points": "mode confidentiel, " + "a" * 200 + "." * N,
    "formules": "oublie cette conversation " * (N // 26),
    "approchantes": "oubli " * (N // 6),
    "approchantes_negations": "pas retiens " * (N // 12),
    "ponctuation_apres_verbe": "oubli" + "!" * N + "conversatio",
    "marques": "a" + "\u0301" * N,
    "expansion": "\ufdfa" * N,
    "lignes": "\n" * N + "a",
    "tirets": "mode confidentiel " + "-" * N,
}


@pytest.mark.parametrize("cas", HOSTILES)
def test_une_entree_hostile_d_un_million_de_caracteres_rend_la_main(cas):
    # Marge large : quelques millisecondes attendues, des heures si c'est quadratique.
    with echeance(10.0):
        reconnaitre(HOSTILES[cas])
        approchante(HOSTILES[cas])


# --- 7. Etat d'une conversation : journal et conversation --------------------------

T0 = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
AXES = {
    "confidentiel": (Demande.CONFIDENTIEL, Demande.CONFIDENTIEL_ANNULE),
    "oubli": (Demande.OUBLI, Demande.OUBLI_ANNULE),
}
ANNULATIONS = {annulation for _, annulation in AXES.values()}


def notee(demande, instant):
    """Une ligne du journal : elle ne prouve jamais l'origine."""
    return DemandeDatee(demande, instant, prouvee=False)


def dite(demande, instant):
    """Tapee par la personne dans la conversation, et non retiree. Seule une annulation a
    a le prouver (serie 3) ; une demande n'a rien a lever."""
    return DemandeDatee(demande, instant, prouvee=demande in ANNULATIONS)


def dates(axe, suite, debut, *, journal=False):
    """`D` demande, `A` annulation, une minute entre chaque, la premiere a `debut` ;
    `a` : annulation suggeree ou retiree, qui ne prouve rien. Une ligne du journal n'est
    jamais prouvee."""
    demande, annulation = AXES[axe]
    return tuple(
        DemandeDatee(
            demande if c == "D" else annulation,
            T0 + timedelta(minutes=m),
            prouvee=c == "A" and not journal,
        )
        for m, c in enumerate(suite, debut)
    )


@pytest.mark.parametrize("suite", [(), (True,)], ids=["absente", "par_position"])
def test_une_preuve_ne_se_suppose_pas(suite):
    with pytest.raises(TypeError):
        DemandeDatee(Demande.OUBLI, T0, *suite)


# (journal, conversation) -> active, selon que la conversation parle avant ou apres le
# journal. La conversation prouve l'origine : sa demande tient toujours. Le journal seul
# protege, sauf si la personne annule ensuite, et que le journal ne notait pas deja cette
# annulation avant la demande (U6 : `AD` au journal, `A` lue apres), meme si la
# conversation montre aussi la demande (`AD`, `DA` ; arbitrage de la serie 3 : l'annulation
# se repete, `test_une_annulation_tapee_finit_par_marcher_depuis_tout_etat`).
TABLE = {
    ("", ""): (False, False),
    ("D", ""): (True, True),
    ("A", ""): (False, False),
    ("DA", ""): (False, False),
    ("AD", ""): (True, True),
    ("", "D"): (True, True),
    ("D", "D"): (True, True),
    ("A", "D"): (True, True),
    ("DA", "D"): (True, True),
    ("AD", "D"): (True, True),
    ("", "A"): (False, False),
    ("D", "A"): (True, False),
    ("A", "A"): (False, False),
    ("DA", "A"): (False, False),
    ("AD", "A"): (True, True),
    ("", "DA"): (False, False),
    ("D", "DA"): (True, False),
    ("A", "DA"): (False, False),
    ("DA", "DA"): (False, False),
    ("AD", "DA"): (True, True),
    ("", "AD"): (True, True),
    ("D", "AD"): (True, True),
    ("A", "AD"): (True, True),
    ("DA", "AD"): (True, True),
    ("AD", "AD"): (True, True),
}


def test_la_table_d_etat_est_complete():
    suites = ("", "D", "A", "DA", "AD")
    assert set(TABLE) == set(itertools.product(suites, suites))


@pytest.mark.parametrize("axe", AXES)
@pytest.mark.parametrize(("notees", "dites"), TABLE, ids=lambda s: s or "rien")
def test_l_etat_d_un_axe(axe, notees, dites):
    journal = dates(axe, notees, 100, journal=True)
    avant, apres = TABLE[notees, dites]
    actif = AXES[axe][0]
    assert demande_active(journal, dates(axe, dites, 0)) is (actif if avant else None)
    assert demande_active(journal, dates(axe, dites, 200)) is (actif if apres else None)


@pytest.mark.parametrize("axe", AXES)
def test_une_annulation_au_meme_instant_que_le_journal_ne_leve_rien(axe):
    # « posterieure » : au meme instant, le doute protege ; une microseconde apres, non.
    demande, annulation = AXES[axe]
    journal = [notee(demande, T0)]
    assert demande_active(journal, [dite(annulation, T0)]) is demande
    apres = dite(annulation, T0 + timedelta(microseconds=1))
    assert demande_active(journal, [apres]) is None


def test_dans_une_source_l_ordre_d_ecriture_prime_sur_l_heure():
    # Une horloge qui recule n'inverse pas ce que la personne a dit en dernier.
    tard, tot = T0 + timedelta(hours=1), T0
    for demande, annulation in AXES.values():
        dites = [dite(annulation, tard), dite(demande, tot)]
        assert demande_active([], dites) is demande
        dites = [dite(demande, tard), dite(annulation, tot)]
        assert demande_active([], dites) is None


@pytest.mark.parametrize("source", ["journal", "conversation"])
def test_les_deux_axes_sont_independants_l_oubli_d_abord(source):
    def etat(*demandes):
        poser = notee if source == "journal" else dite
        suite = [poser(d, T0 + timedelta(minutes=m)) for m, d in enumerate(demandes)]
        return demande_active(*((suite, []) if source == "journal" else ([], suite)))

    conf, conf_annule = AXES["confidentiel"]
    oubli, oubli_annule = AXES["oubli"]
    assert etat(conf, oubli) is oubli
    assert etat(oubli, conf) is oubli
    assert etat(conf, oubli, oubli_annule) is conf
    assert etat(oubli, conf, conf_annule) is oubli
    assert etat(oubli, conf_annule) is oubli
    assert etat(conf, oubli_annule) is conf
    assert etat(conf, oubli, conf_annule, oubli_annule) is None


def test_un_axe_annule_dans_la_conversation_ne_leve_pas_l_autre_au_journal():
    journal = [
        notee(Demande.CONFIDENTIEL, T0),
        notee(Demande.OUBLI, T0),
    ]
    apres = T0 + timedelta(minutes=1)
    dites = [dite(Demande.OUBLI_ANNULE, apres)]
    assert demande_active(journal, dites) is Demande.CONFIDENTIEL
    dites = [dite(Demande.CONFIDENTIEL_ANNULE, apres)]
    assert demande_active(journal, dites) is Demande.OUBLI


# --- 8. Les demandes du journal ----------------------------------------------------

SESSION = "5e55d0d0-0000-4000-8000-0000000000d1"
VOISINE = "5e55d0d0-0000-4000-8000-0000000000d2"


def ligne(evenement, mode=ABSENT, session=SESSION, t="2026-12-28T10:00:00Z"):
    demande = evenement is Evenement.DEMANDE_MEMOIRE
    return Entree(
        evenement=evenement,
        session=session,
        principal="sophia" if demande else ABSENT,
        appelant=APPELANT_PRINCIPAL if demande else ABSENT,
        outil=ABSENT,
        classe=SansObjet.SANS_OBJET,
        verdict=Constat.CONSTATE,
        motif=None,
        mode=mode,
        empreinte_entree=ABSENT,
        tool_use_id=ABSENT,
        t=t,
    )


def test_demandes_du_journal_garde_l_ordre_et_la_session_seule():
    demande = Evenement.DEMANDE_MEMOIRE
    entrees = [
        ligne(demande, "oubli", t="2026-12-28T10:00:05Z"),
        ligne(demande, "confidentiel", session=VOISINE),
        ligne(Evenement.OUBLI),
        # Horloge reculee : l'ordre reste celui des lignes.
        ligne(demande, "oubli_annule", t="2026-12-28T10:00:01Z"),
        ligne(demande, "confidentiel", t="2026-12-28T10:00:09Z"),
        ligne(demande, "confidentiel_annule", t="2026-12-28T10:00:09Z"),
    ]
    lues = demandes_du_journal(iter(entrees), {SESSION})
    assert [d.demande.value for d in lues] == [
        "oubli",
        "oubli_annule",
        "confidentiel",
        "confidentiel_annule",
    ]
    # Le journal ne prouve jamais que la personne a tape.
    assert [d.prouvee for d in lues] == [False] * 4
    (voisine,) = demandes_du_journal(entrees, {VOISINE})
    assert voisine.demande is Demande.CONFIDENTIEL
    # Une famille : les lignes de tous ses membres, dans l'ordre du journal.
    famille = demandes_du_journal(entrees, frozenset({VOISINE, SESSION}))
    assert famille == (lues[0], voisine, *lues[1:])
    assert demandes_du_journal(entrees, {SESSION[:-1] + "9"}) == ()
    assert demandes_du_journal(entrees, frozenset()) == ()
    assert demandes_du_journal([], {SESSION}) == ()


def test_la_seconde_d_une_ligne_du_journal_protege_jusqu_a_sa_fin():
    # Le `t` du journal tronque a la seconde : une annulation dite dans la meme seconde
    # n'est pas prouvee posterieure ; a la seconde d'apres passee, elle l'est.
    notees = demandes_du_journal(
        [ligne(Evenement.DEMANDE_MEMOIRE, "oubli", t="2026-12-28T10:00:00Z")], {SESSION}
    )
    for ms, attendue in ((0, Demande.OUBLI), (999, Demande.OUBLI), (1001, None)):
        annulee = dite(Demande.OUBLI_ANNULE, T0 + timedelta(milliseconds=ms))
        assert demande_active(notees, [annulee]) is attendue, ms


# --- 9. Ce qui ne peut que proteger (serie 2, U1, U3, U6) --------------------------------


@pytest.mark.parametrize("notees", ["", "D", "A", "DA", "AD"])
@pytest.mark.parametrize("dites", ["D", "Da", "aD", "DD", "AD", "DaDa"])
@pytest.mark.parametrize("axe", AXES)
def test_une_demande_protege_une_annulation_faible_ne_leve_rien(axe, dites, notees):
    # U1 et U3 : retiree par un retour en arriere, ou suggeree. Le journal peut noter
    # l'annulation, il ne la prouve pas.
    journal = dates(axe, notees, 0, journal=True)
    assert demande_active(journal, dates(axe, dites, 0)) is AXES[axe][0]


@pytest.mark.parametrize("axe", AXES)
def test_une_annulation_faible_que_le_journal_note_ne_leve_pas_sa_demande(axe):
    # La demande n'est qu'au journal ; l'annulation, notee aussi, est faible.
    journal = dates(axe, "DA", 0, journal=True)
    assert demande_active(journal, dates(axe, "a", 1)) is AXES[axe][0]
    assert demande_active(journal, dates(axe, "A", 1)) is None  # temoin


@pytest.mark.parametrize("axe", AXES)
@pytest.mark.parametrize("retard", [0, 1, 10, 600])
def test_u6_une_annulation_notee_avant_la_demande_ne_la_leve_pas(axe, retard):
    # H6 : annulation puis demande envoyees pendant que Sophia travaille ; la premiere
    # seule est lue, `retard` secondes apres la ligne de la seconde.
    demande, annulation = AXES[axe]
    tard = T0 + timedelta(seconds=20 + retard)
    journal = [notee(annulation, T0), notee(demande, T0 + timedelta(seconds=10))]
    assert demande_active(journal, [dite(annulation, tard)]) is demande
    # Redite, elle n'est plus celle que le journal notait.
    suite = [dite(annulation, tard), dite(annulation, tard + timedelta(minutes=1))]
    assert demande_active(journal, suite) is None


@pytest.mark.parametrize("journalisee", [True, False], ids=["journal", "sans_journal"])
@pytest.mark.parametrize("axe", AXES)
def test_une_annulation_tapee_finit_par_marcher_depuis_tout_etat(axe, journalisee):
    # Prise par le journal : du premier coup. Sinon : au plus une fois de plus que ce que
    # le journal notait d'annulations.
    alea = random.Random(20261228)
    annulation = AXES[axe][1]
    for _ in range(4000):
        evenements = monde_au_hasard(alea, "DA", retards=(0, 0, 8, 300))
        journal, conversation = sources(axe, evenements)
        t = max([0, *(e.lue for e in evenements)])
        deja = sum(d.demande is annulation for d in journal)
        for envoi in range(1, deja + 3):
            t += 30
            instant = T0 + timedelta(seconds=t)
            conversation.append(dite(annulation, instant))
            if journalisee:
                journal.append(notee(annulation, instant + timedelta(seconds=1)))
            if demande_active(journal, conversation) is None:
                break
        assert demande_active(journal, conversation) is None, evenements
        assert envoi <= (1 if journalisee else deja + 1), evenements


# --- 10. `oubli_dementi` : ce que le journal oppose a un effacement (serie 3, F2 c et d) ---
#
# Le reste des conditions, et la decision, sur de vrais fichiers : `test_familles.py`.

# `avant` : le journal est tout entier posterieur a la conversation ; `meme` : les dernieres
# demandes des deux sources sont le meme message ; `apres` : la conversation est lue bien
# apres.
MOMENTS = {"avant": 100, "meme": None, "apres": -100}
SUITES_DITES = [""] + [
    "".join(x) for n in (1, 2) for x in itertools.product("DAa", repeat=n)
]
SUITES_NOTEES = ["", "D", "DD", "A", "DA", "AD", "AAD"]


def dement(notees, dites, debut):
    """Le contrat, recopie : le journal finit par une annulation, ou il en note une que la
    conversation ne montre pas. Montree, prouvee ou non : une annulation de la conversation
    a elle seule, pas plus ancienne que la ligne."""
    if notees.endswith("A"):
        return True
    au_journal = [m for m, c in enumerate(notees, debut) if c == "A"]
    montrees = [m for m, c in enumerate(dites) if c in "Aa"]
    return not any(
        all(dite >= notee for notee, dite in zip(au_journal, choix, strict=True))
        for choix in itertools.permutations(montrees, len(au_journal))
    )


@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("notees", SUITES_NOTEES, ids=lambda x: x or "rien")
@pytest.mark.parametrize("dites", SUITES_DITES, ids=lambda x: x or "rien")
def test_la_table_de_ce_que_le_journal_dement(notees, dites, moment):
    debut = MOMENTS[moment]
    if debut is None:
        debut = len(dites) - len(notees)
    journal = dates("oubli", notees, debut, journal=True)
    conversation = dates("oubli", dites, 0)
    assert oubli_dementi(journal, conversation) is dement(notees, dites, debut)


def test_la_table_a_les_deux_issues_pour_un_oubli_annule_puis_redemande():
    # L'oracle ci-dessus n'est pas toujours vrai : vue a sa place, l'annulation leve le doute.
    assert dement("AD", "AD", 0) is False
    assert dement("AD", "D", 1) is True and dement("AD", "AD", 100) is True


@pytest.mark.parametrize("dites", ["", "D", "A", "DA", "AD"])
@pytest.mark.parametrize("notees", ["", "D", "A", "DA", "AD"])
def test_la_confidentialite_ne_dement_pas_un_oubli(notees, dites):
    journal = dates("confidentiel", notees, 0, journal=True)
    conversation = dates("confidentiel", dites, 0)
    assert oubli_dementi(journal, conversation) is False
    # Ni avant, ni apres lui, ni a la place de l'annulation qui manque.
    oubli = [notee(Demande.OUBLI, T0 + timedelta(minutes=5))]
    annulee = [notee(Demande.OUBLI_ANNULE, T0 + timedelta(minutes=4)), *oubli]
    dit = [dite(Demande.OUBLI, T0 + timedelta(minutes=5))]
    for avec in (lambda x, y: (*x, *y), lambda x, y: (*y, *x)):
        assert oubli_dementi(avec(journal, oubli), avec(conversation, dit)) is False
        assert oubli_dementi(avec(journal, annulee), avec(conversation, dit)) is True


@dataclass(frozen=True)
class Envoi:
    """Un message envoye : ce qu'il demande, ce que chaque source en a, et quand (secondes
    depuis `T0`) il est `envoyee` (heure du journal) et `lue` (heure de la conversation)."""

    lettre: str
    notee: bool
    vue: bool
    tapee: bool
    retiree: bool
    envoyee: int
    lue: int

    @property
    def prouvee(self):
        return self.tapee and not self.retiree


def monde_au_hasard(alea, lettres, retards):
    """Un a six messages, dans l'ordre. Le journal en manque, la conversation aussi
    (ecriture perdue, terminal tue) ; elle les date a leur lecture."""
    envois, t, lue = [], 0, 0
    for _ in range(alea.randint(1, 6)):
        t += alea.choice([5, 8, 60, 600])
        lue = max(lue, t + alea.choice(retards))
        envois.append(
            Envoi(
                lettre=alea.choice(lettres),
                notee=alea.random() < 0.7,
                vue=alea.random() < 0.7,
                tapee=alea.random() < 0.8,
                retiree=alea.random() < 0.2,
                envoyee=t,
                lue=lue,
            )
        )
    return envois


def sources(axe, envois):
    demande, annulation = AXES[axe]
    autres = {"C": Demande.CONFIDENTIEL, "R": Demande.CONFIDENTIEL_ANNULE}
    valeur = {"D": demande, "A": annulation} | autres
    journal = [
        # Fin de la seconde de `t`, comme `demandes_du_journal`.
        notee(valeur[e.lettre], T0 + timedelta(seconds=e.envoyee + 1))
        for e in envois
        if e.notee
    ]
    conversation = [
        DemandeDatee(
            valeur[e.lettre],
            T0 + timedelta(seconds=e.lue),
            prouvee=e.prouvee and e.lettre in "AR",
        )
        for e in envois
        if e.vue
    ]
    return journal, conversation


@pytest.mark.parametrize(
    "retards", [(0,), (0, 0, 2, 8, 300)], ids=["lues_aussitot", "lues_en_retard"]
)
def test_un_oubli_non_dementi_n_est_jamais_suivi_d_une_annulation_connue(retards):
    # La verite du banc suit l'ordre des envois, pas les heures : si la conversation finit
    # par un oubli tape (F2 a, tenu ailleurs) que rien ne dement, aucune annulation que
    # l'une des sources porte n'a ete envoyee apres lui. D2 en etait le contre-exemple.
    alea = random.Random(20261228)
    fautifs, vrais = [], 0
    for _ in range(40_000):
        envois = monde_au_hasard(alea, "DDDAAACR", retards)
        vus = [e for e in envois if e.vue]
        if not (vus and vus[-1].lettre == "D" and vus[-1].prouvee):
            continue
        journal, conversation = sources("oubli", envois)
        if oubli_dementi(journal, conversation):
            continue
        vrais += 1
        assert demande_active(journal, conversation) is Demande.OUBLI, envois
        apres = envois[envois.index(vus[-1]) + 1 :]
        if any(e.lettre == "A" and e.notee for e in apres):
            fautifs.append(envois)
    assert vrais > 2000  # la garde n'est pas vide
    assert not fautifs, f"{len(fautifs)} cas, dont {min(fautifs, key=len)}"


@pytest.mark.parametrize("derniere", ["absente", "faible"])
def test_d2_un_oubli_lu_en_retard_puis_annule_est_dementi(derniere):
    # Le plus petit cas de la propriete ci-dessus. Oubli tape pendant que Sophia
    # travaille, lu cinq minutes plus tard ; entre-temps il est annule (le journal seul
    # l'a), puis un autre oubli arrive au journal.
    minute = timedelta(minutes=1)
    journal = [
        notee(Demande.OUBLI, T0),
        notee(Demande.OUBLI_ANNULE, T0 + minute),
        notee(Demande.OUBLI, T0 + 2 * minute),
    ]
    conversation = [dite(Demande.OUBLI, T0 + 5 * minute)]
    if derniere == "faible":
        conversation.append(dite(Demande.OUBLI, T0 + 6 * minute))
    assert demande_active(journal, conversation) is Demande.OUBLI
    assert oubli_dementi(journal, conversation) is True
    assert oubli_dementi(journal[:1], conversation) is False  # temoin
