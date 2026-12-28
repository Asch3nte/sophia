"""Lot M-b2a : une regression par constat des relectures hostiles, passes 1 a 3.

Contrat : registre `sophia-memoire-auto.md`, « M-b2a, relecture hostile passe 1 » (H1 a H8)
et « passe 2 » (J1 a J7), « CORRECTIFS, serie 2 » (U1 a U8) et « serie 3 » (F1 a F5, D2),
qui prime. De bout en bout : la meme conversation, posee
en transcription et au journal, passe par les deux sorties d'un texte, l'extrait d'une
nouvelle session (`SessionStart --reprise`) et `sophia-resumer` ; le SECRET n'est dans
aucune des deux. Chaque scenario a son temoin, ou le SECRET sort.

H5, H7 et H8 ne portent que sur ce que le crochet des messages annonce : voir
`test_crochet_message.py` (`test_mb2_regression_h2_h5_h7_...`,
`test_les_annonces_d_annulation_sont_exactes`) et `test_demandes.py` (§5). J5 a J7 :
`test_familles.py`, ou toute la decision d'effacer est eprouvee.

Passe 3 (« serie 4 », V1 a V5) : K1, K2 et D3 ici ; K4 et l'`uuid` a cheval sur 8 Mio dans
`test_familles.py` ; les bornes de V3 dans `test_crochet_message.py` ; l'ensemble, sur des
histoires au hasard, dans `test_propriete_familles.py`.
"""

import json
from datetime import datetime, timedelta

import pytest
import test_crochet_reprise as tcr
import test_crochet_session as tcs
from test_crochet_reprise import lr  # noqa: F401 - fixture partagee
from test_crochet_session import lieux  # noqa: F401 - fixture de `lr`
from test_familles import (
    OUBLIEE,
    copier,
    ecart,
    effacable,
    outil,
    prolonger,
    suivre,
)
from test_resumer import SESSION, monde, noter, refus  # noqa: F401 - fixture
from test_transcription_claude_code import panne_a_l_ouverture

from sophia import crochet_claude_code as cc
from sophia.demandes import EtatMemoire
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    Constat,
    Entree,
    Evenement,
    SansObjet,
    ecrire,
    empreinte,
    sessions_sous_memoire,
)
from sophia.transcription_claude_code import Ecart

# ruff: noqa: F811 - `lr` et `monde`, fixtures importees, sont aussi des parametres.

SECRET = "SECRET_plasmoide_Vq8"
DEBUT = "2026-11-16T10:00:00"
CONF, CONF_ANNULE = "mode confidentiel", "annule le mode confidentiel"
OUBLIE, OUBLI_ANNULE = "oublie cette conversation", "annule l'oubli"
PHRASES = {
    "confidentiel": CONF,
    "confidentiel_annule": CONF_ANNULE,
    "oubli": OUBLIE,
    "oubli_annule": OUBLI_ANNULE,
}
REFUS = {
    "confidentiel": (5, "session confidentielle"),
    "oubli": (4, "oubli demande"),
}
COPIE, COPIE_2, COPIE_3 = (tcr.sid(n) for n in (0x51, 0x52, 0x53))
user, sophia = tcr.ligne_user, tcr.ligne_sophia


def suggeree(texte):
    return user(texte, promptSource="suggestion_accepted")


def heure(minute, seconde=0):
    """L'heure du journal pour la ligne `minute` de la conversation."""
    t = datetime.fromisoformat(DEBUT) + timedelta(minutes=minute, seconds=seconde)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def retour(contenu, session, rang, suite=None):
    """Retour en arriere annonce jusqu'a la ligne `rang` ; `suite` : la ligne d'apres."""
    cible = json.loads(contenu.splitlines()[rang + 1])["uuid"]
    annonce = {
        "type": "last-prompt",
        "leafUuid": cible,
        "sessionId": session,
        "lastPrompt": "x",
    }
    lignes = [annonce]
    if suite is not None:
        commun = json.loads(contenu.splitlines()[-1])
        commun = {k: commun[k] for k in ("sessionId", "isSidechain", "version")}
        lignes.append(
            commun
            | {
                "uuid": tcr.sid(0x2000),
                "parentUuid": cible,
                "timestamp": "2026-11-16T10:30:00.000Z",
            }
            | suite
        )
    return contenu + b"".join(json.dumps(x).encode() + b"\n" for x in lignes)


CONFIDENCE = [user(CONF), sophia("Entendu."), user(SECRET), sophia("Bien.")]
USAGE = {
    "type": "user",
    "message": {"role": "user", "content": "<command-name>/usage</command-name>"},
}
APRES_RETOUR = {
    "seul": None,
    "puis_usage": USAGE,
    "puis_message": user("La suite, toujours entre nous"),
}
H2 = {
    "a_terme": "Annule le mode confidentiel, mais seulement quand j'aurai fini",
    "repentir": "Annule le mode confidentiel : non, attends, garde-le",
    "question": "Fin du mode confidentiel... c'est quelle phrase déjà ?",
    "condition": "Quitte le mode confidentiel. C'est possible après le rendez-vous ?",
    "colle": "Fin du mode confidentiel\nBonjour Madame, suite à notre réunion...",
}


class Scenario:
    """`lignes` : la conversation, une par minute ; `rang` : la ligne ou ramene un retour
    en arriere, suivi de `suite` ; `journal` : (mode, minute, seconde) ; `mode` : pourquoi
    elle est ecartee, `None` pour un temoin."""

    def __init__(self, mode, lignes, journal=(), rang=None, suite=None):
        self.mode, self.lignes, self.journal = mode, lignes, journal
        self.rang, self.suite = rang, suite

    def contenu(self, session):
        brut = tcr.octets(session, self.lignes, debut=DEBUT)
        if self.rang is None:
            return brut
        return retour(brut, session, self.rang, self.suite)


ANNULEE = [*CONFIDENCE, user(CONF_ANNULE), sophia("Annule.")]
SCENARIOS = {
    # H1 : l'annulation, ou l'oubli, retire par un retour en arriere annonce.
    **{
        f"h1_annulation_retiree_{apres}_{'journal' if notee else 'sans_journal'}": (
            Scenario(
                "confidentiel",
                ANNULEE,
                [("confidentiel", 0, 1), ("confidentiel_annule", 4, 1)] * notee,
                rang=3,
                suite=suite,
            )
        )
        for apres, suite in APRES_RETOUR.items()
        for notee in (0, 1)
    },
    "h1_oubli_retire": Scenario(
        "oubli",
        [user(SECRET), sophia("Bien."), user(OUBLIE), sophia("Entendu.")],
        [("oubli", 2, 1)],
        rang=1,
    ),
    "h1_confidentiel_retire": Scenario(
        "confidentiel",
        [user(SECRET), sophia("Bien."), user(CONF), sophia("Entendu.")],
        rang=1,
    ),
    # H2 : une annulation du confidentiel suivie d'autre chose.
    **{
        f"h2_{cas}": Scenario("confidentiel", [*CONFIDENCE, user(texte)])
        for cas, texte in H2.items()
    },
    # H3 : une suggestion du modele, acceptee.
    "h3_annulation_suggeree": Scenario(
        "confidentiel",
        [*CONFIDENCE, suggeree(CONF_ANNULE)],
        [("confidentiel", 0, 1), ("confidentiel_annule", 4, 1)],
    ),
    "h3_oubli_suggere": Scenario(
        "oubli",
        [user(SECRET), sophia("Bien."), suggeree("Supprime cette conversation")],
        [("oubli", 2, 1)],
    ),
    # H6 : annulation puis demande en file ; la premiere seule est lue, apres coup.
    "h6_annulation_lue_apres_la_demande": Scenario(
        "confidentiel",
        [user(SECRET), sophia("Je cherche"), user(CONF_ANNULE, promptSource="queued")],
        [("confidentiel_annule", 1, 10), ("confidentiel", 1, 20)],
    ),
}
TEMOINS = {
    "annulation_tapee": Scenario(
        None,
        ANNULEE,
        [("confidentiel", 0, 1), ("confidentiel_annule", 4, 1)],
    ),
    "annulation_tapee_sans_journal": Scenario(None, ANNULEE),
    "annulation_gardee_par_un_retour": Scenario(
        None, [*ANNULEE, user("Autre chose"), sophia("Oui.")], rang=5
    ),
    # Oubli et confidentialite annules : les deux axes se levent.
    "les_deux_annules": Scenario(
        None, [*CONFIDENCE, user(OUBLIE), user(OUBLI_ANNULE), user(CONF_ANNULE)]
    ),
}
TOUS = SCENARIOS | TEMOINS


def noter_lr(lr, session, scenario):
    for mode, minute, seconde in scenario.journal:
        tcr.demander(lr, session, mode, t=heure(minute, seconde))


@pytest.mark.parametrize("nom", TOUS)
def test_l_extrait_ne_porte_pas_le_secret(lr, nom):
    scenario = TOUS[nom]
    gardee = tcr.converser(lr, tcr.sid(1), (tcr.H, "gardee"), (tcr.S, "Bien."))
    tcr.ouvrir(lr, COPIE)
    tcr.deposer(lr, COPIE, scenario.contenu(COPIE))
    noter_lr(lr, COPIE, scenario)
    texte = tcs.contexte(tcr.appel(lr))
    assert (SECRET in texte) is (scenario.mode is None)
    if scenario.mode is not None:
        tcr.exiger(texte, gardee)  # la conversation d'avant, entiere


@pytest.mark.parametrize("nom", TOUS)
def test_le_resumeur_ne_recoit_pas_le_secret(monde, capfd, nom):
    scenario = TOUS[nom]
    tcr.deposer({"transcriptions": monde.projet}, SESSION, scenario.contenu(SESSION))
    for mode, minute, seconde in scenario.journal:
        noter(monde, mode, t=heure(minute, seconde))
    issue = monde.lancer(capfd)
    if scenario.mode is None:
        assert issue[0] == 0
        ((transcription, _),) = monde.faux.appels
        assert SECRET in repr(transcription)
    else:
        refus(issue, *REFUS[scenario.mode])
        assert monde.faux.appels == [] and monde.souvenirs() == []


@pytest.mark.parametrize("nom", TOUS)
def test_aucun_de_ces_cas_n_est_effacable(lr, nom):
    scenario = TOUS[nom]
    tcr.deposer(lr, COPIE, scenario.contenu(COPIE))
    noter_lr(lr, COPIE, scenario)
    assert juger(lr, COPIE) == (ECARTS[scenario.mode], False)


def test_h1_l_annulation_redite_apres_le_retour_leve(lr):
    # La lecture des tours refuse encore cette ramification (M-a) : l'etat seul se juge.
    brut = tcr.octets(COPIE, ANNULEE, debut=DEBUT)
    tcr.deposer(lr, COPIE, retour(brut, COPIE, 3))
    assert juger(lr, COPIE) == (Ecart.CONFIDENTIELLE, False)
    tcr.deposer(lr, COPIE, retour(brut, COPIE, 3, user(CONF_ANNULE)))
    assert juger(lr, COPIE) == (None, False)


ECARTS = {
    None: None,
    "confidentiel": Ecart.CONFIDENTIELLE,
    "oubli": Ecart.OUBLI_DEMANDE,
}


def etat(lr):
    """L'etat de la memoire que lisent l'ouverture et `sophia-resumer`, vrai journal."""
    lignes, sans_memoire = [], set()
    _, oubliees, _ = sessions_sous_memoire(
        lr["journal"],
        lire_attributs=tcs.avec_append,
        voir_demande=lignes.append,
        voir_sans_memoire=sans_memoire.add,
    )
    return EtatMemoire(tuple(lignes), oubliees, frozenset(sans_memoire))


def juger(lr, session):
    """(pourquoi l'ecarter, peut-on l'effacer)."""
    projet, memoire = lr["transcriptions"], etat(lr)
    return ecart(projet, session, memoire), effacable(projet, session, memoire)


# --- H4 : `/branch`. La demande est faite dans la copie, l'originale a les memes echanges --

ORIGINALE = [user("Bonjour"), sophia("Oui ?"), user(SECRET), sophia("Bien.")]


def contenu_copie(session, origine, *textes):
    """La forme mesuree sur la VM : chaque ligne recopiee garde son `uuid` et porte
    `forkedFrom`, qui nomme la copie directe ; celles d'apres ne l'ont pas."""
    source = tcr.octets(SESSION, ORIGINALE, debut=DEBUT)
    brut = source if origine == SESSION else copier(source, origine)
    return suivre(copier(brut, session), *textes, minute=len(ORIGINALE), debut=DEBUT)


def originale(lr):
    """« gardee », puis l'originale au SECRET ; rend les tours de « gardee »."""
    gardee = tcr.converser(lr, tcr.sid(1), (tcr.H, "gardee"), (tcr.S, "Bien."))
    tcr.ouvrir(lr, SESSION)
    tcr.deposer(lr, SESSION, tcr.octets(SESSION, ORIGINALE, debut=DEBUT))
    return gardee


def brancher(lr, session, origine, *textes):
    tcr.ouvrir(lr, session)
    tcr.deposer(lr, session, contenu_copie(session, origine, *textes))


@pytest.mark.parametrize("notee", [True, False], ids=["journal", "sans_journal"])
@pytest.mark.parametrize("mode", REFUS)
def test_h4_l_extrait_ecarte_aussi_l_originale(lr, mode, notee):
    gardee = originale(lr)
    brancher(lr, COPIE, SESSION, PHRASES[mode])
    if notee:
        tcr.demander(lr, COPIE, mode, t=heure(4, 1))
    texte = tcs.contexte(tcr.appel(lr))
    assert SECRET not in texte
    tcr.exiger(texte, gardee)  # ni la copie, ni l'originale, ni comptees


@pytest.mark.parametrize("notee", [True, False], ids=["journal", "sans_journal"])
@pytest.mark.parametrize("mode", REFUS)
def test_h4_annulee_dans_la_copie_l_originale_revient(lr, mode, notee):
    originale(lr)
    brancher(lr, COPIE, SESSION, PHRASES[mode], PHRASES[f"{mode}_annule"])
    tcr.demander(lr, COPIE, mode, t=heure(4, 1))
    if notee:
        tcr.demander(lr, COPIE, f"{mode}_annule", t=heure(5, 1))
    assert SECRET in tcs.contexte(tcr.appel(lr))
    (lr["transcriptions"] / f"{COPIE}.jsonl").write_bytes(b"")  # la copie sans tour
    tcr.demander(lr, COPIE, f"{mode}_annule", t=heure(6, 1))
    assert SECRET in tcs.contexte(tcr.appel(lr))


@pytest.mark.parametrize("mode", REFUS)
def test_h4_toute_la_lignee_est_ecartee(lr, mode):
    gardee = originale(lr)
    brancher(lr, COPIE, SESSION)
    brancher(lr, COPIE_2, COPIE)
    brancher(lr, COPIE_3, COPIE_2, PHRASES[mode])
    tcr.demander(lr, COPIE_3, mode, t=heure(4, 1))
    texte = tcs.contexte(tcr.appel(lr))
    assert SECRET not in texte
    tcr.exiger(texte, gardee)


@pytest.mark.parametrize("mode", PHRASES)
def test_h4_une_demande_dans_la_copie_pendant_le_calcul_ecarte_l_originale(
    lr, monkeypatch, mode
):
    gardee = originale(lr)
    # La copie est la session qui s'ouvre : elle n'est pas candidate.
    tcr.deposer(lr, tcs.SESSION_ID, contenu_copie(tcs.SESSION_ID, SESSION))

    def effet(session):
        if session == SESSION:
            tcr.demander(lr, tcs.SESSION_ID, mode, t=heure(4, 1))

    lues = tcr.pendant_la_lecture(monkeypatch, effet)
    texte = tcs.contexte(tcr.appel(lr))
    assert lues == [SESSION, tcr.sid(1)]
    assert SECRET not in texte
    tcr.exiger(texte, gardee)


def poser_monde(monde, *textes, session=COPIE, origine=SESSION):
    lieu = {"transcriptions": monde.projet}
    tcr.deposer(lieu, SESSION, tcr.octets(SESSION, ORIGINALE, debut=DEBUT))
    return tcr.deposer(lieu, session, contenu_copie(session, origine, *textes))


@pytest.mark.parametrize("mode", REFUS)
def test_h4_l_originale_n_est_pas_envoyee_au_resumeur(monde, capfd, mode):
    poser_monde(monde, PHRASES[mode])
    noter(monde, mode, session=COPIE, t=heure(4, 1))
    code, message = REFUS[mode]
    refus(monde.lancer(capfd), code, message)
    assert monde.faux.appels == [] and monde.souvenirs() == []


@pytest.mark.parametrize("mode", REFUS)
def test_h4_toute_la_lignee_est_refusee_au_resumeur(monde, capfd, mode):
    poser_monde(monde)
    poser_monde(monde, PHRASES[mode], session=COPIE_2, origine=COPIE)
    noter(monde, mode, session=COPIE_2, t=heure(4, 1))
    code, message = REFUS[mode]
    refus(monde.lancer(capfd), code, message)
    assert monde.faux.appels == []


@pytest.mark.parametrize("instant", ["pendant_le_resume", "sous_le_verrou"])
@pytest.mark.parametrize("mode", REFUS)
def test_h4_une_demande_dans_la_copie_perd_le_resume(monde, capfd, mode, instant):
    # Dite d'avance, elle serait vue avant le modele (serie 3) : elle arrive ici pendant.
    poser_monde(monde)

    def avant():
        poser_monde(monde, PHRASES[mode])
        noter(monde, mode, session=COPIE, t=heure(4, 1))

    if instant == "sous_le_verrou":
        monde.relire.avant = avant
    else:
        monde.faux.action = avant
    code, message = REFUS[mode]
    refus(monde.lancer(capfd), code, f"{message}, resume perdu")
    assert monde.relire.verrou_libre == [False]
    assert monde.souvenirs() == [] and monde.ecriture.appels == []


@pytest.mark.parametrize("mode", REFUS)
def test_h4_annulee_dans_la_copie_l_originale_se_resume(monde, capfd, mode):
    poser_monde(monde, PHRASES[mode], PHRASES[f"{mode}_annule"])
    noter(monde, mode, session=COPIE, t=heure(4, 1))
    # Et l'annulation notee pendant le resume ne la rend pas de nouveau ecartee.
    monde.faux.action = lambda: noter(
        monde, f"{mode}_annule", session=COPIE, t=heure(5, 1)
    )
    assert monde.lancer(capfd)[0] == 0
    ((transcription, _),) = monde.faux.appels
    assert SECRET in repr(transcription)


@pytest.mark.parametrize("instant", ["avant", "pendant"])
def test_h4_une_copie_en_panne_refuse_au_lieu_de_resumer(
    monde, capfd, monkeypatch, instant
):
    poser_monde(monde)

    def demander():
        poser_monde(monde, CONF)
        noter(monde, "confidentiel", session=COPIE, t=heure(4, 1))
        panne_a_l_ouverture(monkeypatch, f"{COPIE}.jsonl")

    if instant == "avant":
        demander()
        refus(monde.lancer(capfd), 1, "transcription panne EIO")
        assert monde.faux.appels == []
    else:
        monde.faux.action = demander
        refus(monde.lancer(capfd), 1, "transcription panne EIO, resume perdu")
    assert monde.souvenirs() == []


# --- Passe hostile 2, serie 3 : J1 a J4 et D2, par les deux sorties d'un texte -----------
#
# Une histoire pose des transcriptions et des lignes de journal ; l'originale (SESSION) et
# la copie (COPIE) portent le SECRET toutes les deux, et sont donc jugees toutes les deux.


def seance(lieu, session, mode="avec_memoire"):
    """Une ouverture de `session` : la ligne du lanceur, puis celles des hooks."""
    tcr.epoque(lieu, mode)
    if mode == "avec_memoire":
        tcr.ouvrir(lieu, session)
        return
    entree = Entree(
        evenement=Evenement.DEBUT_SESSION,
        session=session,
        principal="sophia",
        appelant=APPELANT_PRINCIPAL,
        outil=ABSENT,
        classe=SansObjet.SANS_OBJET,
        verdict=Constat.CONSTATE,
        motif=None,
        mode=ABSENT,
        empreinte_entree=empreinte("x"),
        tool_use_id=ABSENT,
    )
    ecrire(lieu["journal"], entree, lire_attributs=tcs.avec_append)


SOURCE = tcr.octets(SESSION, ORIGINALE, debut=DEBUT)


class Histoire:
    """`refus` : (code, message) de `sophia-resumer`, `None` si le SECRET sort. `modes` :
    comment chaque session fut ouverte, dans l'ordre ; `dites` : ce que la personne tape,
    (session, minute, lignes) ; `journal` : (session, mode, minute) ; `nommee` : la marque
    de la copie, `False` sans copie."""

    def __init__(self, refus, dites=(), journal=(), *, modes=None, **options):
        self.refus, self.dites, self.journal = refus, dites, journal
        self.modes = modes or [(SESSION, "avec_memoire"), (COPIE, "avec_memoire")]
        self.nommee = options.pop("nommee", "forkedFrom")
        self.oubliee = options.pop("oubliee", None)
        assert not options

    def sessions(self):
        return [SESSION] if self.nommee is False else [SESSION, COPIE]

    def poser(self, lieu):
        for session, mode in self.modes:
            if session in self.sessions():
                seance(lieu, session, mode)
        bruts = {SESSION: SOURCE}
        if COPIE in self.sessions():
            bruts[COPIE] = copier(SOURCE, COPIE, nommee=self.nommee)
        for session, minute, lignes in self.dites:
            bruts[session] = prolonger(
                bruts[session], *lignes, minute=minute, debut=DEBUT
            )
        for session, brut in bruts.items():
            tcr.deposer(lieu, session, brut)
        for session, mode, minute in self.journal:
            tcr.demander(lieu, session, mode, t=heure(minute, 1))
        if self.oubliee is not None:
            tcr.oublier(lieu, self.oubliee)


SANS_MEMOIRE = (5, "session sans memoire")
DEJA_OUBLIEE = (4, "session oubliee")
REPRISE = [
    (SESSION, "sans_memoire"),
    (SESSION, "avec_memoire"),  # `/resume` sous memoire, puis `/branch`
    (COPIE, "avec_memoire"),
]
HISTOIRES = {
    # J1 : la copie n'est pas marquee `forkedFrom` ; elle porte `derived-from`, ou rien.
    **{
        f"j1_{mode}_{nommee}_{'journal' if notee else 'sans_journal'}": Histoire(
            REFUS[mode],
            [(COPIE, 10, [user(PHRASES[mode]), sophia("Entendu.")])],
            [(COPIE, mode, 10)] * notee,
            nommee=nommee,
        )
        for mode in REFUS
        for nommee in ("derived-from", None)
        for notee in (True, False)
    },
    "j1_oubli_dans_l_originale_copie_poursuivie": Histoire(
        REFUS["oubli"],
        [
            (SESSION, 10, [user(OUBLIE), sophia("Entendu.")]),
            (COPIE, 20, [user("Je continue ici")]),
        ],
        [(SESSION, "oubli", 10)],
        nommee="derived-from",
    ),
    # J2 : renoncer sans la formule laisse la conversation ecartee.
    **{
        f"j2_{cas}": Histoire(
            REFUS["oubli"],
            [(SESSION, 10, [user(OUBLIE), sophia("Entendu."), ligne])],
            [(SESSION, "oubli", 10)],
            nommee=False,
        )
        for cas, ligne in {
            "reponse_a_une_question": outil("annule l'oubli"),
            "annule_la_suppression": user("annule la suppression"),
            "garde": user("garde cette conversation"),
            "approchant": user("finalement n'efface pas cette conversation"),
        }.items()
    },
    # J3 : demandee dans la copie, la suite se dit dans l'originale.
    **{
        f"j3_{mode}": Histoire(
            REFUS[mode],
            [(COPIE, 10, [user(PHRASES[mode])]), (SESSION, 20, [user("Suite")])],
            [(COPIE, mode, 10)],
        )
        for mode in REFUS
    },
    # J4 : une copie admise d'une session qui ne l'est pas.
    "j4_sans_memoire_puis_reprise_et_copiee": Histoire(SANS_MEMOIRE, modes=REPRISE),
    "j4_annuler_n_y_fait_rien": Histoire(
        SANS_MEMOIRE,
        [(COPIE, 10, [user(CONF_ANNULE), user(OUBLI_ANNULE)])],
        [(COPIE, "confidentiel_annule", 10), (COPIE, "oubli_annule", 11)],
        modes=REPRISE,
    ),
    "j4_copie_sans_memoire": Histoire(
        SANS_MEMOIRE, modes=[(SESSION, "avec_memoire"), (COPIE, "sans_memoire")]
    ),
    "j4_originale_oubliee": Histoire(DEJA_OUBLIEE, oubliee=SESSION),
    "j4_copie_oubliee": Histoire(DEJA_OUBLIEE, oubliee=COPIE, nommee=None),
    # D2 : oubli lu cinq minutes en retard, annule entre-temps, un autre au journal.
    "d2_oubli_lu_en_retard": Histoire(
        REFUS["oubli"],
        [(SESSION, 15, [user(OUBLIE, promptSource="queued")])],
        [
            (SESSION, "oubli", 10),
            (SESSION, "oubli_annule", 11),
            (SESSION, "oubli", 12),
        ],
        nommee=False,
    ),
}
TEMOINS_J = {
    # Chaque histoire, a ceci pres : rien n'est demande, ou la personne l'a annule.
    **{
        f"copie_{nommee}": Histoire(None, nommee=nommee)
        for nommee in ("forkedFrom", "derived-from", None)
    },
    **{
        f"j3_{mode}_annulee_dans_l_originale_{'notee' if notee else 'manquee'}": Histoire(
            None,
            [
                (COPIE, 10, [user(PHRASES[mode])]),
                (SESSION, 20, [user(PHRASES[f"{mode}_annule"])]),
            ],
            [(COPIE, mode, 10), (SESSION, f"{mode}_annule", 20)][: 1 + notee],
        )
        for mode in REFUS
        for notee in (True, False)
    },
    "j1_annulee_dans_la_copie": Histoire(
        None,
        [(COPIE, 10, [user(CONF), sophia("Fait."), user(CONF_ANNULE)])],
        [(COPIE, "confidentiel", 10), (COPIE, "confidentiel_annule", 12)],
        nommee="derived-from",
    ),
    "j2_la_formule": Histoire(
        None,
        [(SESSION, 10, [user(OUBLIE), sophia("Entendu."), user(OUBLI_ANNULE)])],
        [(SESSION, "oubli", 10), (SESSION, "oubli_annule", 12)],
        nommee=False,
    ),
}
TOUTES = HISTOIRES | TEMOINS_J


@pytest.mark.parametrize("nom", TOUTES)
def test_serie3_l_extrait_ne_porte_pas_le_secret(lr, nom):
    histoire = TOUTES[nom]
    seance(lr, tcr.sid(1))
    gardee = [(tcr.H, "gardee"), (tcr.S, "Bien.")]
    tcr.deposer(lr, tcr.sid(1), tcr.octets(tcr.sid(1), tcr.lignes_de(gardee)))
    histoire.poser(lr)
    texte = tcs.contexte(tcr.appel(lr))
    assert (SECRET in texte) is (histoire.refus is None)
    if histoire.refus is not None:
        tcr.exiger(texte, gardee)  # la conversation d'avant, entiere, rien de compte


@pytest.mark.parametrize(
    ("nom", "session"), [(nom, s) for nom, h in TOUTES.items() for s in h.sessions()]
)
def test_serie3_le_resumeur_ne_recoit_pas_le_secret(monde, capfd, nom, session):
    histoire = TOUTES[nom]
    histoire.poser({"transcriptions": monde.projet, "journal": monde.journal})
    monde.figer()
    issue = monde.lancer(capfd, monde.argv(session))
    if histoire.refus is None:
        ((transcription, _),) = monde.faux.appels
        assert SECRET in repr(transcription)
    else:
        refus(issue, *histoire.refus)
        assert monde.faux.appels == [] and monde.souvenirs() == []


@pytest.mark.parametrize("nom", TOUTES)
def test_serie3_aucune_de_ces_histoires_n_est_effacable(lr, nom):
    histoire = TOUTES[nom]
    histoire.poser(lr)
    # Residu ecrit (`Familles`) : sans rien au journal, l'originale demandee seule ne sait
    # pas que sa copie porte une demande. L'ouverture juge la copie, plus recente, d'abord.
    sessions = histoire.sessions() if histoire.journal else histoire.sessions()[-1:]
    for session in sessions:
        pourquoi, efface = juger(lr, session)
        assert efface is False
        assert (pourquoi is None) is (histoire.refus is None)


def test_serie3_temoin_l_oubli_simple_est_effacable(lr):
    # Sans quoi le banc precedent serait vert d'un `effacable` toujours faux.
    tcr.deposer(lr, SESSION, tcr.octets(SESSION, OUBLIEE, debut=DEBUT))
    tcr.demander(lr, SESSION, "oubli", t=heure(4, 1))
    assert juger(lr, SESSION) == (Ecart.OUBLI_DEMANDE, True)


ARRIVEES = {
    # Ce qui arrive a la COPIE pendant que le modele resume l'originale, ou l'inverse.
    "j1_confidentiel": (REFUS["confidentiel"], lambda x, s: noter_a(x, s, CONF)),
    "j1_oubli": (REFUS["oubli"], lambda x, s: noter_a(x, s, OUBLIE)),
    "j4_oubliee": (DEJA_OUBLIEE, lambda x, s: tcr.oublier(x, s)),
    "j4_sans_memoire": (SANS_MEMOIRE, lambda x, s: seance(x, s, "sans_memoire")),
}


def noter_a(lieu, session, texte):
    mode = next(m for m, phrase in PHRASES.items() if phrase == texte)
    tcr.demander(lieu, session, mode, t=heure(30))


@pytest.mark.parametrize("instant", ["pendant_le_resume", "sous_le_verrou"])
@pytest.mark.parametrize("touchee", ["copie", "originale", "elle_meme"])
@pytest.mark.parametrize("cas", ARRIVEES)
def test_serie3_ce_qui_arrive_a_un_membre_perd_le_resume(
    monde, capfd, cas, touchee, instant
):
    lieu = {"transcriptions": monde.projet, "journal": monde.journal}
    Histoire(None, nommee=None).poser(lieu)
    monde.figer()
    resumee = COPIE if touchee == "originale" else SESSION
    qui = {"copie": COPIE, "originale": SESSION, "elle_meme": SESSION}[touchee]
    (code, message), arriver = ARRIVEES[cas]

    def effet():
        arriver(lieu, qui)
        monde.figer()

    if instant == "sous_le_verrou":
        monde.relire.avant = effet
    else:
        monde.faux.action = effet
    refus(monde.lancer(capfd, monde.argv(resumee)), code, f"{message}, resume perdu")
    assert len(monde.faux.appels) == 1
    assert monde.souvenirs() == [] and monde.ecriture.appels == []


# --- L'annulation tapee, de bout en bout -------------------------------------------------


@pytest.mark.parametrize("journal", ["prises", "demande_seule", "manquees"])
@pytest.mark.parametrize("mode", REFUS)
def test_une_annulation_tapee_rend_la_conversation(lr, tmp_path, mode, journal):
    # Les messages passent par le vrai crochet ; le journal en panne manque les siens.
    tcr.ouvrir(lr, COPIE)
    lignes = [user(SECRET), sophia("Bien.")]
    fichier = lr["journal"] / tcr.FICHIER

    def envoyer(texte, prise):
        lignes.append(user(texte))
        tcr.deposer(lr, COPIE, tcr.octets(COPIE, lignes, debut=DEBUT))
        if not prise:
            fichier.chmod(0o666)
        entree = tcs.donnees(
            hook_event_name="UserPromptSubmit", session_id=COPIE, prompt=texte
        )
        argv = ["UserPromptSubmit", *tcr.argv_reprise(lr)[1:7]]
        fini = tcs.lancer(lr, tmp_path, argv, tcs.brut(entree))
        fichier.chmod(mode_journal)
        assert (fini.returncode, fini.stderr) == (0, b"")
        assert (b"non enregistree" in fini.stdout) is (not prise)

    mode_journal = fichier.stat().st_mode & 0o777
    envoyer(PHRASES[mode], journal != "manquees")
    assert SECRET not in tcs.contexte(tcr.appel(lr))
    # Le journal date a maintenant, la conversation du banc a ete dite avant : seule une
    # annulation prise par lui, ou jamais demandee a lui, est posterieure.
    if journal == "demande_seule":
        lignes.append(user("Autre chose", timestamp="2099-01-01T00:00:00.000Z"))
        annulation = user(
            PHRASES[f"{mode}_annule"], timestamp="2099-01-01T00:01:00.000Z"
        )
        lignes.append(annulation)
        tcr.deposer(lr, COPIE, tcr.octets(COPIE, lignes, debut=DEBUT))
    else:
        envoyer(PHRASES[f"{mode}_annule"], journal == "prises")
    assert SECRET in tcs.contexte(tcr.appel(lr))


# --- Passe hostile 3, serie 4 -------------------------------------------------------------


@pytest.fixture
def dire(lr, monkeypatch):
    """`dire(session, mode, minute)` : la personne envoie la phrase. Le vrai crochet, puis
    ce que le moteur ecrit ; `dite=suggeree` : une suggestion acceptee, que le crochet ne
    distingue pas. Rend l'annonce."""
    monkeypatch.setattr(cc, "FIN_LECTURE_COPIES_S", 600.0)
    monkeypatch.setattr(cc, "FIN_LIGNES_COPIES_S", 600.0)

    def envoyer(session, mode, minute, dite=user):
        chemin = lr["transcriptions"] / f"{session}.jsonl"
        entree = tcs.donnees(
            hook_event_name="UserPromptSubmit",
            session_id=session,
            transcript_path=str(chemin),
            prompt=PHRASES[mode],
        )
        issue = cc.traiter(
            "UserPromptSubmit",
            tcs.brut(entree),
            execution=lr["execution"],
            journal=lr["journal"],
            principal="sophia",
            lire_attributs=tcs.avec_append,
            horodater=lambda: heure(minute, 1),
        )
        assert (issue.code, issue.stderr) == (0, "")
        ligne = dite(PHRASES[mode])
        chemin.write_bytes(
            prolonger(chemin.read_bytes(), ligne, minute=minute, debut=DEBUT)
        )
        return json.loads(issue.stdout)["hookSpecificOutput"]["additionalContext"]

    return envoyer


def deux_copies(lr):
    """L'originale (SESSION) et sa copie, le SECRET dans les deux."""
    originale(lr)
    brancher(lr, COPIE, SESSION)
    assert SECRET in tcs.contexte(tcr.appel(lr))  # temoin


def retirer(lr, session):
    """Le menage du moteur."""
    (lr["transcriptions"] / f"{session}.jsonl").unlink()


@pytest.mark.parametrize("ou", [COPIE, SESSION], ids=["copie", "originale"])
@pytest.mark.parametrize("mode", REFUS)
def test_k2a_la_copie_ou_la_demande_fut_faite_disparait(lr, dire, mode, ou):
    deux_copies(lr)
    assert dire(ou, mode, 10) == cc.ANNONCES_DEMANDE[mode]
    retirer(lr, ou)
    reste = SESSION if ou == COPIE else COPIE
    assert juger(lr, reste) == (ECARTS[mode], False)
    assert SECRET not in tcs.contexte(tcr.appel(lr))
    # Seul residu : il faut retaper l'annulation dans un membre present. Une fois suffit.
    dire(reste, f"{mode}_annule", 20)
    assert juger(lr, reste) == (None, False)
    assert SECRET in tcs.contexte(tcr.appel(lr))


def test_k2b_l_oubli_annule_dans_une_copie_disparue_n_efface_pas(lr, dire):
    originale(lr)
    dire(SESSION, "oubli", 10)
    assert juger(lr, SESSION) == (Ecart.OUBLI_DEMANDE, True)  # temoin
    chemin = lr["transcriptions"] / f"{SESSION}.jsonl"
    tcr.deposer(lr, COPIE, copier(chemin.read_bytes(), COPIE))
    assert dire(COPIE, "oubli_annule", 20) == cc.ANNONCES_DEMANDE["oubli_annule"]
    assert juger(lr, SESSION) == juger(lr, COPIE) == (None, False)
    retirer(lr, COPIE)
    # L'annulation ne se prouve plus : ecartee. Mais plus jamais effacee.
    assert juger(lr, SESSION) == (Ecart.OUBLI_DEMANDE, False)


# Une ligne qui a pu etre un geste de la personne, et que rien ne decode.
ILLISIBLE = b'{"kind":"human"\n'


def _illisible(chemin):
    """Une ligne de plus que personne ne decode : la conversation entiere est refusee."""
    chemin.write_bytes(chemin.read_bytes() + ILLISIBLE)


def _ligne_enorme(chemin):
    longue = json.dumps({"type": "file-history-snapshot", "x": "a" * 2**23})
    chemin.write_bytes(chemin.read_bytes() + longue.encode() + b"\n")


PERTES = {
    "illisible": _illisible,
    "ligne_enorme": _ligne_enorme,
    "disparue": lambda chemin: chemin.unlink(),
}


@pytest.mark.parametrize("perte", PERTES)
@pytest.mark.parametrize("mode", REFUS)
def test_k1_une_suggestion_que_plus_rien_ne_dement_ne_leve_rien(lr, dire, mode, perte):
    # Le journal porte l'annulation aux deux noms : la conversation ou elle fut envoyee,
    # seule a dire que la personne ne l'a pas tapee, ne se lit plus ; et la ligne ecrite
    # au nom de l'originale, qui se lit, n'est pas une preuve.
    deux_copies(lr)
    dire(COPIE, mode, 10)
    dire(COPIE, f"{mode}_annule", 20, dite=suggeree)
    lignes = [x for x in tcs.lignes_journal(lr) if x["evenement"] == "demande_memoire"]
    assert [(x["session"], x["mode"]) for x in lignes] == [
        (COPIE, mode),
        (SESSION, mode),
        (COPIE, f"{mode}_annule"),
        (SESSION, f"{mode}_annule"),
    ]
    assert juger(lr, SESSION) == (ECARTS[mode], False)
    PERTES[perte](lr["transcriptions"] / f"{COPIE}.jsonl")
    assert juger(lr, SESSION) == (ECARTS[mode], False)
    assert SECRET not in tcs.contexte(tcr.appel(lr))
    # Tapee dans l'originale, elle leve.
    dire(SESSION, f"{mode}_annule", 30)
    assert juger(lr, SESSION) == (None, False)


@pytest.mark.parametrize("perte", ["illisible", "ligne_enorme"])
@pytest.mark.parametrize("mode", REFUS)
def test_k1_l_annulation_d_une_conversation_illisible_se_dit_refusee(
    lr, dire, mode, perte
):
    # Seule, sans copie : le journal la dit annulee, rien ne le prouve. Ni levee, ni tue.
    originale(lr)
    dire(SESSION, mode, 10)
    dire(SESSION, f"{mode}_annule", 20)
    assert SECRET in tcs.contexte(tcr.appel(lr))  # temoin
    PERTES[perte](lr["transcriptions"] / f"{SESSION}.jsonl")
    tcr.exiger_echec(tcr.appel(lr), "reprise_refusee")


@pytest.mark.parametrize("mode", REFUS)
def test_k1_le_resumeur_non_plus(monde, capfd, mode):
    lieu = {"transcriptions": monde.projet, "journal": monde.journal}
    brut = copier(SOURCE, COPIE)
    brut = prolonger(brut, user(PHRASES[mode]), minute=10, debut=DEBUT)
    fausse = suggeree(PHRASES[f"{mode}_annule"])
    brut = prolonger(brut, fausse, minute=20, debut=DEBUT)
    tcr.deposer(lieu, SESSION, SOURCE)
    tcr.deposer(lieu, COPIE, brut + ILLISIBLE)
    for session in (SESSION, COPIE):
        seance(lieu, session)
    tcr.demander(lieu, COPIE, mode, t=heure(10, 1))
    tcr.demander(lieu, COPIE, f"{mode}_annule", t=heure(20, 1))
    monde.figer()
    code, message = REFUS[mode]
    refus(monde.lancer(capfd, monde.argv(SESSION)), code, message)
    assert monde.faux.appels == [] and monde.souvenirs() == []


@pytest.mark.parametrize("touchee", [SESSION, COPIE], ids=["elle_meme", "copie"])
def test_d3_ouverte_sans_memoire_pendant_le_calcul_de_l_extrait(
    lr, monkeypatch, touchee
):
    gardee = originale(lr)
    # La copie est la plus ancienne : l'originale est examinee la premiere.
    tcr.deposer(lr, COPIE, contenu_copie(COPIE, SESSION))

    def effet(session):
        if session == SESSION:
            seance(lr, touchee, "sans_memoire")

    lues = tcr.pendant_la_lecture(monkeypatch, effet)
    texte = tcs.contexte(tcr.appel(lr))
    assert lues[0] == SESSION
    assert SECRET not in texte
    tcr.exiger(texte, gardee)


def test_d3_temoin_une_ouverture_etrangere_n_ecarte_rien(lr, monkeypatch):
    originale(lr)
    tcr.pendant_la_lecture(monkeypatch, lambda _: seance(lr, COPIE_3, "sans_memoire"))
    assert SECRET in tcs.contexte(tcr.appel(lr))
