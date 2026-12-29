"""Lot M-b2a, serie 3 : `transcription_claude_code.Familles`, sur de vrais fichiers.

Contrat : registre `sophia-memoire-auto.md`, « serie 3 », F1 a F5 et « PRECISIONS », qui
priment. Une famille (les sessions qui partagent un `uuid` de ligne, ou dont l'une nomme
l'autre) n'a qu'un etat. `effacable` exige quatre conditions ensemble : (a) le dernier geste
de la personne est un oubli tape, entier, non retire ; (b) la conversation n'a pas de
copie ; (c) la derniere demande d'oubli au journal, s'il y en a une, est un oubli ; (d) le
journal ne note aucune annulation d'oubli que la conversation ne montre pas. Toute lecture
incomplete rend faux.

`donnees/fins_2_1_322/` : transcriptions ecrites par le vrai moteur 2.1.322 (faux serveur,
conversation synthetique, 2026-12-28), une par facon de fermer apres « oublie cette
conversation » ; les corps volumineux (invite, requetes) en sont retires.
"""

import contextlib
import itertools
import json
import os
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from aide_echeance import echeance
from test_crochet_reprise import (
    ligne_file,
    ligne_image,
    ligne_sophia,
    ligne_user,
    octets,
    sid,
    uuid_de,
)
from test_demandes import ligne as ligne_journal
from test_transcription_claude_code import panne_a_l_ouverture

from sophia import transcription_claude_code as mod
from sophia.demandes import Demande, EtatMemoire
from sophia.journal import Evenement
from sophia.transcription_claude_code import Ecart, Familles

A, B, C, D, E = (sid(n) for n in (0x61, 0x62, 0x63, 0x64, 0x65))
DEBUT = "2026-12-28T10:00:00"
PHRASES = {
    Demande.CONFIDENTIEL: "mode confidentiel",
    Demande.CONFIDENTIEL_ANNULE: "annule le mode confidentiel",
    Demande.OUBLI: "oublie cette conversation",
    Demande.OUBLI_ANNULE: "annule l'oubli",
}
CONF, CONF_ANNULE, OUBLIE, OUBLI_ANNULE = PHRASES.values()
ANNULATIONS = {
    Demande.CONFIDENTIEL: Demande.CONFIDENTIEL_ANNULE,
    Demande.OUBLI: Demande.OUBLI_ANNULE,
}
ECARTS = {
    Demande.CONFIDENTIEL: Ecart.CONFIDENTIELLE,
    Demande.OUBLI: Ecart.OUBLI_DEMANDE,
}
VIDE = EtatMemoire((), frozenset(), frozenset())
user, sophia = ligne_user, ligne_sophia
BASE = [user("Bonjour"), sophia("Oui ?"), user("Une question"), sophia("Bien.")]
OUBLIEE = [*BASE, user(OUBLIE), sophia("Entendu.")]


# --- 0. Le banc --------------------------------------------------------------------------


def heure(minute, seconde=0, debut=DEBUT):
    """L'heure du journal pour la ligne `minute` (0 : la premiere) de `contenu`."""
    t = datetime.fromisoformat(debut) + timedelta(minutes=minute, seconds=seconde)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def journal(*demandes, oubliees=(), sans_memoire=()):
    """L'etat de la memoire ; `demandes` : (session, demande, minute)."""
    lignes = tuple(
        ligne_journal(
            Evenement.DEMANDE_MEMOIRE, demande.value, session=session, t=heure(m, 1)
        )
        for session, demande, m in demandes
    )
    return EtatMemoire(lignes, frozenset(oubliees), frozenset(sans_memoire))


def contenu(session, lignes):
    return octets(session, lignes, debut=DEBUT)


def prolonger(brut, *lignes, minute=None, parent=None, debut=DEBUT):
    """`brut`, puis des lignes neuves (`uuid` a elles) chainees a la derniere, ou a
    `parent`, une par minute. Une ligne sans message est une metadonnee, sans `uuid`."""
    vues = [json.loads(x) for x in brut.splitlines()]
    derniere = [x for x in vues if "uuid" in x][-1]
    session, precedent = derniere["sessionId"], parent or derniere["uuid"]
    minute = len(vues) if minute is None else minute
    for rang, ligne in enumerate(lignes):
        commun = {"sessionId": session}
        if ligne["type"] in ("user", "assistant", "system", "attachment"):
            neuf = uuid_de(session, f"{len(vues)}+{rang}")
            commun |= {
                "uuid": neuf,
                "parentUuid": precedent,
                "timestamp": heure(minute + rang, debut=debut)[:-1] + ".000Z",
                "isSidechain": False,
                "version": "2.1.322",
            }
            precedent = neuf
        brut += json.dumps(commun | ligne).encode() + b"\n"
    return brut


def copier(brut, session, *, nommee="forkedFrom", depuis=0):
    """La copie de `brut` sous `session`, chaque ligne gardant son `uuid`. `nommee` : la
    marque qui dit son origine, `forkedFrom` (`/branch`, 2.1.322), `derived-from` (2.1.341),
    ou `None` ; `depuis` : la premiere ligne recopiee (apres une compaction)."""
    lignes = [json.loads(x) for x in brut.splitlines()][depuis:]
    origine = lignes[0]["sessionId"]
    lignes[0]["parentUuid"] = None
    sortie = []
    if nommee == "derived-from":
        source = {"type": "session", "id": origine, "via": "fork"}
        sortie.append(
            {"type": "derived-from", "sessionId": session, "sessions": [source]}
        )
    for ligne in lignes:
        ligne.pop("forkedFrom", None)
        if nommee == "forkedFrom" and "uuid" in ligne:
            marque = {"sessionId": origine, "messageUuid": ligne["uuid"]}
            ligne["forkedFrom"] = marque
        sortie.append(ligne | {"sessionId": session})
    return b"".join(json.dumps(x).encode() + b"\n" for x in sortie)


def poser(projet, session, brut, mode=0o600):
    chemin = projet / f"{session}.jsonl"
    chemin.write_bytes(brut)
    chemin.chmod(mode)
    return chemin


@contextlib.contextmanager
def ouvertes(projet, etat=VIDE):
    fd = os.open(projet, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield Familles(fd, etat)
    finally:
        os.close(fd)


def ecart(projet, session, etat=VIDE):
    with ouvertes(projet, etat) as familles:
        return familles.ecart(session)


def effacable(projet, session, etat=VIDE):
    """La decision d'un objet neuf ; sa docstring en promet deux choses de plus."""
    with ouvertes(projet, etat) as familles:
        vrai = familles.effacable(session)
    assert type(vrai) is bool
    if vrai:
        assert ecart(projet, session, etat) in (
            Ecart.OUBLI_DEMANDE,
            Ecart.OUBLIEE,
            Ecart.SANS_MEMOIRE,
        )
    return vrai


def famille(projet, session, etat=VIDE):
    with ouvertes(projet, etat) as familles:
        return familles.famille(session)


# --- 1. `effacable` : les quatre conditions, chacune seule suffit a refuser --------------


def quatre_conditions(projet, a, b, c, d):
    """Des fichiers et un journal ou chaque condition vaut ce qui est demande."""
    lignes = [*BASE, user(OUBLIE), sophia("Entendu.")]
    notees = [(A, Demande.OUBLI, 4)]
    if not d:
        # Annulation que la conversation ne montre pas, puis (c) un oubli, montre.
        notees.append((A, Demande.OUBLI_ANNULE, 5))
        lignes += [user(OUBLIE)]
        if c:
            notees.append((A, Demande.OUBLI, 6))
    elif not c:
        # Le journal a manque le second oubli, pas l'annulation d'avant, bien montree.
        lignes += [user(OUBLI_ANNULE), sophia("Annule."), user(OUBLIE)]
        notees.append((A, Demande.OUBLI_ANNULE, 6))
    if not a:
        lignes += [user("Au fait, une derniere chose")]
    brut = contenu(A, lignes)
    poser(projet, A, brut)
    poser(projet, B, contenu(B, BASE) if b else copier(brut, B, nommee=None))
    return journal(*notees)


@pytest.mark.parametrize("vraies", list(itertools.product([True, False], repeat=4)))
def test_effacable_si_et_seulement_si_les_quatre_conditions_sont_vraies(
    tmp_path, vraies
):
    etat = quatre_conditions(tmp_path, *vraies)
    assert effacable(tmp_path, A, etat) is all(vraies)
    # Le refus d'effacer n'est pas un refus d'ecarter.
    assert ecart(tmp_path, A, etat) is Ecart.OUBLI_DEMANDE


def local(texte, **extra):
    """Une ligne `user` du moteur, sans marque d'origine (commandes locales)."""
    return {"type": "user", "message": {"role": "user", "content": texte}} | extra


def systeme(texte=None):
    corps = {"subtype": "turn_duration"}
    if texte is not None:
        corps = {"subtype": "local_command", "content": texte}
    return {"type": "system"} | corps


def outil(resultat, **extra):
    bloc = {"type": "tool_result", "tool_use_id": "t", "content": resultat}
    return {"type": "user", "message": {"role": "user", "content": [bloc]}} | extra


def file(operation):
    return {"type": "queue-operation", "operation": operation, "timestamp": heure(9)}


def commande(nom, arguments=""):
    return (
        f"<command-name>/{nom}</command-name>\n<command-message>{nom}</command-message>"
        f"\n<command-args>{arguments}</command-args>"
    )


BYE = "<local-command-stdout>Bye!</local-command-stdout>"
CAVEAT = local("<local-command-caveat>x</local-command-caveat>", isMeta=True)
SANS_GESTE = {
    "rien": [],
    "reponse": [sophia("Autre chose ?")],
    "duree": [systeme()],
    "exit": [CAVEAT, local(commande("exit")), local(BYE)],
    "exit_systeme": [systeme(commande("exit")), systeme(BYE)],
    "clear": [local(commande("clear")), local(BYE)],
    "crochet": [
        {"type": "attachment", "attachment": {"type": "hook_additional_context"}}
    ],
    "metadonnees": [{"type": "mode", "mode": "normal"}, {"type": "cost-state"}],
}
GESTES = {
    "message": [user("Merci")],
    "message_blanc": [user("  ")],
    "message_en_file": [ligne_file("Attends")],
    "image_seule": [ligne_image()],
    "annulation": [user(OUBLI_ANNULE)],
    "annulation_en_file": [ligne_file(OUBLI_ANNULE)],
    "confidentiel": [user(CONF)],
    # J2 : renoncer sans la formule.
    "renoncement": [user("annule la suppression")],
    "garde": [user("garde cette conversation")],
    "renoncement_approchant": [user("finalement n'efface pas cette conversation")],
    "suggestion": [user("Oui", promptSource="suggestion_accepted")],
    # La reponse a une question, ou le mot joint a un refus, arrive en `tool_result`.
    "reponse_a_une_question": [outil("annule l'oubli")],
    "resultat_d_outil": [outil("42")],
    "usage": [local(commande("usage"))],
    "usage_systeme": [systeme(commande("usage"))],
    "sortie_seule": [local("<local-command-stdout>x</local-command-stdout>")],
    "exit_avec_mots": [local(commande("exit", "non, garde-la"))],
    "compact": [local(commande("compact"))],
    "commande_bang": [local("<bash-input>ls</bash-input>")],
    "interruption": [
        local([{"type": "text", "text": "[Request interrupted by user]"}])
    ],
    "origine_inconnue": [user("x") | {"origin": {"kind": "telephone"}}],
    # Un message envoye pendant une reponse, retire ou non, est un geste.
    "file_envoi_retire": [file("enqueue"), file("remove")],
    "file_inconnue": [file("popAll")],
    "type_inconnu": [{"type": "geste-du-futur"}],
    "exit_puis_message": [local(commande("exit")), local(BYE), user("Me revoila")],
}


@pytest.mark.parametrize("cas", [*SANS_GESTE, *GESTES])
def test_condition_a_l_oubli_est_le_dernier_geste(tmp_path, cas):
    suite = SANS_GESTE.get(cas, GESTES.get(cas))
    poser(tmp_path, A, prolonger(contenu(A, OUBLIEE), *suite))
    assert effacable(tmp_path, A) is (cas in SANS_GESTE)
    attendu = None if cas.startswith("annulation") else Ecart.OUBLI_DEMANDE
    assert ecart(tmp_path, A) is attendu


# Une operation inconnue de la file refuse le fichier : au doute, ecartee pour de bon.
@pytest.mark.parametrize("cas", sorted(set(GESTES) - {"file_inconnue"}))
def test_condition_a_un_oubli_redit_apres_le_geste_efface_de_nouveau(tmp_path, cas):
    brut = prolonger(contenu(A, OUBLIEE), *GESTES[cas])
    poser(tmp_path, A, prolonger(brut, user(OUBLIE), minute=30))
    assert effacable(tmp_path, A) is True


IMAGE = {"type": "image", "source": {}}
FAUX_OUBLIS = {
    "suggere": user(OUBLIE, promptSource="suggestion_accepted"),
    "avec_image": user([{"type": "text", "text": OUBLIE}, IMAGE]),
    "bloc_inconnu": user([{"type": "text", "text": OUBLIE}, {"type": "document"}]),
    "suivi_de_mots": user(f"{OUBLIE}, sauf la fin"),
    "question": user(f"{OUBLIE} ?"),
    "dit_par_sophia": sophia(OUBLIE),
    "lu_par_un_outil": outil(OUBLIE),
    "origine_absente": local(OUBLIE),
    "confidentiel": user(CONF),
}


@pytest.mark.parametrize("cas", FAUX_OUBLIS)
def test_condition_a_l_oubli_est_tape_entier_et_seul(tmp_path, cas):
    poser(tmp_path, A, contenu(A, [*BASE, FAUX_OUBLIS[cas]]))
    # Le journal le dirait oublie : il ne prouve ni la main, ni l'entier.
    for etat in (VIDE, journal((A, Demande.OUBLI, 4))):
        assert effacable(tmp_path, A, etat) is False


@pytest.mark.parametrize(
    ("operations", "attendu"),
    [
        ((), True),
        (("enqueue", "remove"), True),
        (("enqueue", "dequeue", "enqueue", "remove"), True),
        (("enqueue",), False),  # un message attend encore : peut-etre l'annulation
        (("enqueue", "enqueue", "remove"), False),
        (("remove",), False),
        (("popAll",), False),
    ],
    ids=lambda x: "-".join(x) or "vide" if isinstance(x, tuple) else str(x),
)
def test_condition_a_aucun_message_n_attend_dans_la_file(tmp_path, operations, attendu):
    brut = prolonger(contenu(A, BASE), *map(file, operations), ligne_file(OUBLIE))
    poser(tmp_path, A, brut)
    assert effacable(tmp_path, A) is attendu
    assert ecart(tmp_path, A) is Ecart.OUBLI_DEMANDE


def test_condition_a_un_oubli_en_file_ou_en_un_bloc_de_texte_est_tape(tmp_path):
    for ligne in (ligne_file(OUBLIE), user([{"type": "text", "text": OUBLIE}])):
        poser(tmp_path, A, contenu(A, [*BASE, ligne]))
        assert effacable(tmp_path, A) is True


def annonce(session, rang):
    """Un retour en arriere jusqu'a la ligne `rang` de `contenu` (0 : la racine)."""
    return {
        "type": "last-prompt",
        "leafUuid": uuid_de(session, rang),
        "lastPrompt": "x",
    }


@pytest.mark.parametrize(
    ("suite", "attendu"),
    [
        ([annonce(A, 6)], True),  # la derniere ligne : rien n'est retire
        ([annonce(A, 5)], True),  # seule la reponse est retiree
        ([annonce(A, 4)], False),
        ([annonce(A, 0)], False),
        ([annonce(B, 0)], False),  # feuille inconnue
        ([annonce(A, 4), annonce(A, 6)], True),  # et revenu
        # J5 : une ligne de l'ancienne branche, ecrite apres l'annonce.
        ([annonce(A, 4), sophia("reponse tardive")], False),
        ([annonce(A, 4), systeme()], False),
    ],
    ids=lambda x: None if isinstance(x, list) else str(x),
)
def test_condition_a_un_oubli_retire_n_efface_pas(tmp_path, suite, attendu):
    poser(tmp_path, A, prolonger(contenu(A, OUBLIEE), *suite))
    assert effacable(tmp_path, A) is attendu
    assert ecart(tmp_path, A) is Ecart.OUBLI_DEMANDE


def test_condition_a_un_oubli_d_une_branche_quittee_n_efface_pas(tmp_path):
    # Rien ne l'annonce : la derniere ligne ne descend plus de l'oubli.
    brut = prolonger(contenu(A, OUBLIEE), systeme(), parent=uuid_de(A, 4))
    poser(tmp_path, A, brut)
    assert effacable(tmp_path, A) is False


LECTURES_INCOMPLETES = {
    "derniere_coupee": lambda b: b + b'{"type":"user","mess',
    "ligne_illisible": lambda b: b + b"pas du json\n",
    "illisible_avant": lambda b: b"{\n" + b,
    "autre_session": lambda b: b + contenu(B, BASE),
    "sous_agent": lambda b: (
        b + b.splitlines(keepends=True)[-1].replace(b"false", b"true")
    ),
}


@pytest.mark.parametrize("cas", LECTURES_INCOMPLETES)
def test_une_lecture_incomplete_n_efface_pas(tmp_path, cas):
    brut = contenu(A, OUBLIEE)
    poser(tmp_path, A, brut)
    assert effacable(tmp_path, A) is True  # temoin
    abimee = LECTURES_INCOMPLETES[cas](brut)
    assert abimee != brut
    poser(tmp_path, A, abimee)
    assert effacable(tmp_path, A, journal((A, Demande.OUBLI, 4))) is False


def test_une_session_absente_refusee_ou_hors_grammaire_n_efface_pas(tmp_path):
    etat = journal((A, Demande.OUBLI, 4))
    assert effacable(tmp_path, A, etat) is False
    chemin = poser(tmp_path, A, contenu(A, OUBLIEE), mode=0o644)
    assert effacable(tmp_path, A, etat) is False
    chemin.chmod(0o600)
    assert effacable(tmp_path, A, etat) is True  # temoin
    for nom in ("../x", f"{A}\n", f"{A}.jsonl", "", None):
        with ouvertes(tmp_path, etat) as familles:
            assert familles.effacable(nom) is False
    assert Familles(None, etat).effacable(A) is False
    assert Familles(None, etat).ecart(A) is Ecart.OUBLI_DEMANDE  # le journal seul


CONDITION_CD = {
    # (demandes du journal, textes de la conversation) -> effacable
    "journal_muet": ([], [OUBLIE], True),
    "journal_d_accord": ([(Demande.OUBLI, 4)], [OUBLIE], True),
    "annule_au_journal_seul": (
        [(Demande.OUBLI, 4), (Demande.OUBLI_ANNULE, 5)],
        [OUBLIE],
        False,
    ),
    "annule_puis_redemande_au_journal_seul": (
        [(Demande.OUBLI, 4), (Demande.OUBLI_ANNULE, 5), (Demande.OUBLI, 6)],
        [OUBLIE],
        False,
    ),
    "annule_puis_redemande_partout": (
        [(Demande.OUBLI, 4), (Demande.OUBLI_ANNULE, 5), (Demande.OUBLI, 6)],
        [OUBLIE, OUBLI_ANNULE, OUBLIE],
        True,
    ),
    "second_oubli_manque_par_le_journal": (
        [(Demande.OUBLI, 4), (Demande.OUBLI_ANNULE, 5)],
        [OUBLIE, OUBLI_ANNULE, OUBLIE],
        False,
    ),
    "annulation_manquee_par_le_journal": (
        [(Demande.OUBLI, 4)],
        [OUBLIE, OUBLI_ANNULE, OUBLIE],
        True,
    ),
    "confidentialite_annulee_au_journal_seul": (
        [(Demande.CONFIDENTIEL_ANNULE, 3), (Demande.OUBLI, 4)],
        [OUBLIE],
        True,
    ),
}


@pytest.mark.parametrize("cas", CONDITION_CD)
def test_conditions_c_et_d_le_journal_ne_dement_pas(tmp_path, cas):
    notees, textes, attendu = CONDITION_CD[cas]
    poser(tmp_path, A, contenu(A, [*BASE, *map(user, textes)]))
    etat = journal(*((A, demande, m) for demande, m in notees))
    assert effacable(tmp_path, A, etat) is attendu
    # Une annulation envoyee dans une autre conversation, avant l'oubli : sans effet.
    siennes = [(A, d, m) for d, m in notees]
    avant = [(B, Demande.OUBLI, 1), (B, Demande.OUBLI_ANNULE, 2)]
    presente = poser(tmp_path, B, contenu(B, BASE))
    assert effacable(tmp_path, A, journal(*avant, *siennes)) is attendu
    # Apres lui : jamais (M-b2b, S1), que l'autre ait eu ou non son propre oubli, qu'elle
    # l'ait encore ou non, qu'elle soit presente ou non.
    annule, redit = (B, Demande.OUBLI_ANNULE, 9), (B, Demande.OUBLI, 10)
    suites = [
        [annule],
        [(B, Demande.OUBLI, 8), annule],
        [annule, redit],
        [*avant, annule],
    ]
    for efface in (False, True):
        if efface:
            presente.unlink()
        for ailleurs in suites:
            assert effacable(tmp_path, A, journal(*siennes, *ailleurs)) is False


# --- L'annulation d'ailleurs (M-b2b, S1) : une borne, une seconde ---

# L'oubli de `A` est tape a la minute 4, seconde 0 (`contenu`).
SECONDES = {"une avant": (-1, True), "la meme": (0, False), "une apres": (1, False)}


def annulee_ailleurs(projet, instant, **extra):
    """`B` dit « annule l'oubli » a `instant`, un texte brut de `timestamp`."""
    brut = contenu(B, [*BASE, user(OUBLI_ANNULE, **extra)]).splitlines(keepends=True)
    derniere = json.loads(brut[-1]) | {"timestamp": instant}
    poser(projet, B, b"".join(brut[:-1]) + json.dumps(derniere).encode() + b"\n")


@pytest.mark.parametrize("decalage", SECONDES)
@pytest.mark.parametrize("ou", ["journal", "transcription"])
def test_une_annulation_d_ailleurs_de_la_meme_seconde_ou_d_apres_bloque(
    tmp_path, ou, decalage
):
    """Au journal, ou dans une transcription presente que le journal a manquee."""
    secondes, attendu = SECONDES[decalage]
    poser(tmp_path, A, contenu(A, OUBLIEE))
    t = heure(4, secondes)
    lignes = [ligne_journal(Evenement.DEMANDE_MEMOIRE, "oubli", session=A, t=heure(4))]
    if ou == "journal":
        poser(tmp_path, B, contenu(B, BASE))
        # Avant dans le journal : seule la date peut bloquer.
        annulee = ligne_journal(
            Evenement.DEMANDE_MEMOIRE, "oubli_annule", session=B, t=t
        )
        lignes.insert(0, annulee)
    else:
        # Les fractions ne departagent pas une seconde.
        annulee_ailleurs(tmp_path, t[:-1] + ".000Z")
    etat = EtatMemoire(tuple(lignes), frozenset(), frozenset())
    assert effacable(tmp_path, A, etat) is attendu


def test_dans_la_meme_seconde_les_fractions_ne_liberent_pas(tmp_path):
    """L'oubli a .900, l'annulation a .100 : au doute, elle bloque."""
    brut = contenu(A, [*BASE, user(OUBLIE)]).replace(b":04:00.000Z", b":04:00.900Z")
    assert b":04:00.900Z" in brut, "le banc doit dater l'oubli dans la seconde"
    poser(tmp_path, A, brut)
    annulee_ailleurs(tmp_path, heure(4)[:-1] + ".100Z")
    assert effacable(tmp_path, A, journal((A, Demande.OUBLI, 4))) is False


@pytest.mark.parametrize("rang", ["apres", "avant"])
def test_au_journal_le_rang_bloque_meme_si_l_horloge_a_recule(tmp_path, rang):
    """Notee apres l'oubli mais datee d'une heure avant : bloque. Notee et datee avant : non."""
    poser(tmp_path, A, contenu(A, OUBLIEE))
    lignes = [
        ligne_journal(Evenement.DEMANDE_MEMOIRE, "oubli", session=A, t=heure(4)),
        ligne_journal(
            Evenement.DEMANDE_MEMOIRE, "oubli_annule", session=B, t=heure(-60)
        ),
    ]
    if rang == "avant":
        lignes.reverse()
    etat = EtatMemoire(tuple(lignes), frozenset(), frozenset())
    assert effacable(tmp_path, A, etat) is (rang == "avant")


@pytest.mark.parametrize("instant", ["hier", "", None, 12, "2026-13-45T99:00:00Z"])
def test_une_annulation_d_ailleurs_sans_date_lisible_bloque(tmp_path, instant):
    poser(tmp_path, A, contenu(A, OUBLIEE))
    etat = journal((A, Demande.OUBLI, 4))
    annulee_ailleurs(tmp_path, heure(2)[:-1] + ".000Z")
    assert effacable(tmp_path, A, etat) is True
    annulee_ailleurs(tmp_path, instant)
    assert effacable(tmp_path, A, etat) is False


@pytest.mark.parametrize("texte", [CONF_ANNULE, OUBLIE, "j'annule l'oubli demain"])
def test_un_autre_message_d_ailleurs_ne_bloque_pas(tmp_path, texte):
    """Seule l'annulation d'un oubli compte, pas ce qui lui ressemble."""
    poser(tmp_path, A, contenu(A, OUBLIEE))
    poser(tmp_path, B, contenu(B, [*BASE, sophia("Oui ?"), user(texte)]))
    assert effacable(tmp_path, A, journal((A, Demande.OUBLI, 4))) is True


# --- 2. Propriete : de vraies transcriptions au hasard, une verite tenue a part ----------


class Tirage:
    """Une conversation au hasard et sa verite, notee geste par geste par le banc, jamais
    relue dans le fichier : `structure` (F2 a : dernier geste oubli tape, entier, garde,
    fichier complet), `copiee` (b), `annulee` (une annulation connue d'une source a ete
    envoyee apres le dernier oubli tape), `propre` (tout est au journal et lu aussitot)."""

    def __init__(self, alea):
        self.brut = contenu(A, BASE[: alea.choice([2, 4])])
        self.notees, self.propre = [], True
        self.structure = self.annulee = False
        self.minute = 10
        for _ in range(alea.randint(1, 7)):
            self.geste(alea)
        if alea.random() < 0.15:
            self.brut += b'{"type":"user","mes'
            self.structure = False
        self.copiee = alea.random() < 0.2

    def ajouter(self, *lignes):
        self.brut = prolonger(self.brut, *lignes, minute=self.minute)
        self.minute += len(lignes)

    def geste(self, alea):
        genre = alea.choice(["demande"] * 6 + ["message", "outil", "neutre", "retour"])
        if genre == "neutre":
            self.ajouter(*SANS_GESTE[alea.choice([*SANS_GESTE])])
        elif genre == "retour":
            # Jusqu'a la racine : tout est retire.
            self.ajouter(annonce(A, 0))
            self.structure = False
        elif genre in ("message", "outil"):
            self.ajouter(user("Suite") if genre == "message" else outil("42"))
            self.structure = False
        else:
            self.demander(alea)
        if alea.random() < 0.5:
            self.ajouter(sophia("Bien."))

    def demander(self, alea):
        demande = alea.choice([Demande.OUBLI] * 4 + [Demande.OUBLI_ANNULE] * 2)
        if alea.random() < 0.15:
            demande = alea.choice([Demande.CONFIDENTIEL, Demande.CONFIDENTIEL_ANNULE])
        texte = PHRASES[demande]
        forme = alea.choice(["tape"] * 4 + ["file", "suggere", "image", "perdu"])
        notee = alea.random() < 0.8
        retard = alea.choice([0, 0, 0, 5])
        self.propre &= notee and not retard and forme != "perdu"
        if notee:
            self.notees.append((A, demande, self.minute))
        self.minute += retard
        if forme != "perdu":
            self.ajouter(
                {
                    "tape": user(texte),
                    "file": ligne_file(texte),
                    "suggere": user(texte, promptSource="suggestion_accepted"),
                    "image": user([{"type": "text", "text": texte}, IMAGE]),
                }[forme]
            )
            self.structure = demande is Demande.OUBLI and forme in ("tape", "file")
        else:
            self.minute += 1
        if demande is Demande.OUBLI and forme in ("tape", "file"):
            self.annulee = False
        elif demande is Demande.OUBLI_ANNULE and (notee or forme != "perdu"):
            self.annulee = True


@pytest.mark.parametrize("graine", [1, 20261228])
def test_propriete_effacable_implique_les_quatre_conditions(tmp_path, graine):
    alea = random.Random(graine)
    vrais = 0
    for tirage in range(1500):
        t = Tirage(alea)
        poser(tmp_path, A, t.brut)
        voisine = tmp_path / f"{B}.jsonl"
        voisine.unlink(missing_ok=True)
        if t.copiee:
            entier = t.brut[: t.brut.rindex(b"\n") + 1]
            nommee = alea.choice(["forkedFrom", "derived-from", None])
            poser(tmp_path, B, copier(entier, B, nommee=nommee))
        permis = t.structure and not t.copiee and not t.annulee
        rendu = effacable(tmp_path, A, journal(*t.notees))
        vrais += rendu
        assert permis or not rendu, (tirage, t.notees, t.brut)
        # Et rien n'est refuse sans raison quand les deux sources sont d'accord.
        if t.propre:
            assert rendu is permis, (tirage, t.notees, t.brut)
    assert vrais > 150  # la garde n'est pas vide


# --- 3. Les vraies transcriptions du moteur 2.1.322 --------------------------------------

FINS = Path(__file__).parent / "donnees" / "fins_2_1_322"
FERMETURES = ("exit", "clear", "ctrlc", "coupe")


def reelle(projet, nom):
    """La transcription `nom` sous le nom de sa session, comme le moteur l'a ecrite."""
    brut = (FINS / f"{nom}.jsonl").read_bytes()
    session = json.loads(brut.splitlines()[0])["sessionId"]
    poser(projet, session, brut)
    return session, brut


@pytest.mark.parametrize("fin", FERMETURES)
def test_une_vraie_conversation_oubliee_puis_fermee_est_effacable(tmp_path, fin):
    session, brut = reelle(tmp_path, fin)
    oubli = next(
        x["timestamp"]
        for x in map(json.loads, brut.splitlines())
        if x["type"] == "user" and x["message"]["content"] == OUBLIE
    )
    ligne = ligne_journal(
        Evenement.DEMANDE_MEMOIRE, "oubli", session=session, t=oubli[:19] + "Z"
    )
    notee = EtatMemoire((ligne,), frozenset(), frozenset())
    for etat in (VIDE, notee):
        assert ecart(tmp_path, session, etat) is Ecart.OUBLI_DEMANDE
        assert effacable(tmp_path, session, etat) is True
    # La meme, sans l'oubli, puis reprise par un message : rien, puis ecartee seulement.
    poser(tmp_path, session, brut.replace(OUBLIE.encode(), b"second message"))
    assert (ecart(tmp_path, session), effacable(tmp_path, session)) == (None, False)
    poser(tmp_path, session, prolonger(brut, user("Me revoila")))
    assert ecart(tmp_path, session) is Ecart.OUBLI_DEMANDE
    assert effacable(tmp_path, session) is False


def test_la_session_qu_ouvre_clear_ne_doit_rien_a_celle_qu_il_quitte(tmp_path):
    quittee, _ = reelle(tmp_path, "clear")
    neuve, _ = reelle(tmp_path, "clear_nouvelle")
    assert quittee != neuve
    assert (ecart(tmp_path, neuve), effacable(tmp_path, neuve)) == (None, False)
    assert effacable(tmp_path, quittee) is True  # `/clear` n'est pas une copie


def test_les_quatre_vraies_conversations_ensemble_restent_etrangeres(tmp_path):
    sessions = [reelle(tmp_path, fin)[0] for fin in FERMETURES]
    for session in sessions:
        assert famille(tmp_path, session) == {session}
        assert effacable(tmp_path, session) is True


def test_les_vraies_transcriptions_sont_petites_et_sans_donnee_personnelle():
    fichiers = sorted(FINS.iterdir())
    assert [f.stem for f in fichiers] == sorted([*FERMETURES, "clear_nouvelle"])
    for fichier in fichiers:
        texte = fichier.read_text("utf-8")
        assert len(texte) < 20_000
        assert not re.search(
            r"/home/|/root|@|sk-|api.?key|bearer|password", texte, re.IGNORECASE
        )
        chemins = set(re.findall(r'"cwd":"([^"]*)"', texte))
        assert all(c.startswith("/var/tmp/mesure-mb2-") for c in chemins) and chemins


# --- 4. Qui est de la famille -------------------------------------------------------------

O = contenu(A, BASE)


def suivre(brut, *textes, minute=20, debut=DEBUT):
    return prolonger(brut, *map(user, textes), minute=minute, debut=debut)


def compactee(brut):
    """Une compaction ecrit a la suite, dans le meme fichier (mesure VM, 2.1.322)."""
    resume = local("Resume de la suite", isCompactSummary=True)
    borne = {"type": "system", "subtype": "compact_boundary"}
    return prolonger(brut, borne, resume, user("Apres"), sophia("Oui."))


def famille_de_copies(nom):
    """{session: contenu} de ses membres presents."""
    if nom == "copie":
        return {A: O, B: copier(O, B)}
    if nom == "copie_de_copie":
        # `forkedFrom` nomme la copie directe ; les `uuid` d'origine sont gardes.
        b = suivre(copier(O, B), "suite de B")
        return {A: O, B: b, C: copier(b, C)}
    if nom == "copie_apres_compaction":
        # Seule la suite est recopiee : la premiere ligne n'est pas commune.
        a = compactee(O)
        return {A: a, B: copier(a, B, depuis=len(O.splitlines()))}
    if nom == "compaction_sans_marque":
        # Rien que des `uuid` communs, et pas le premier de l'originale.
        a = compactee(O)
        return {A: a, B: copier(a, B, nommee=None, depuis=len(O.splitlines()))}
    if nom == "copies_soeurs_sans_originale":
        return {B: suivre(copier(O, B), "b"), C: suivre(copier(O, C), "c")}
    if nom == "derived_from":
        return {A: O, B: copier(O, B, nommee="derived-from")}
    if nom == "sans_marque":
        return {A: O, B: copier(O, B, nommee=None)}
    if nom == "nommee_sans_uuid_commun":
        # `forkedFrom` seul : la copie, d'apres une compaction que l'originale n'a plus.
        b = contenu(B, BASE).replace(
            b'"isSidechain"',
            json.dumps({"forkedFrom": {"sessionId": A}}).encode()[1:-1]
            + b', "isSidechain"',
        )
        return {A: O, B: b}
    if nom == "derived_from_sans_uuid_commun":
        tete = copier(O, B, nommee="derived-from").splitlines(keepends=True)[0]
        return {A: O, B: tete + contenu(B, BASE)}
    assert nom == "cycle"
    copies = {A: copier(contenu(C, BASE), A)}
    copies[B] = copier(contenu(A, BASE), B)
    copies[C] = copier(contenu(B, BASE), C)
    return copies


COPIES = (
    "copie",
    "copie_de_copie",
    "copie_apres_compaction",
    "compaction_sans_marque",
    "copies_soeurs_sans_originale",
    "derived_from",
    "sans_marque",
    "nommee_sans_uuid_commun",
    "derived_from_sans_uuid_commun",
    "cycle",
)


def poser_famille(projet, nom, *, sauf=()):
    """La famille, et une conversation etrangere `E`."""
    membres = famille_de_copies(nom)
    for session, brut in membres.items():
        if session not in sauf:
            poser(projet, session, brut)
    poser(projet, E, contenu(E, BASE))
    return membres


@pytest.mark.parametrize("nom", COPIES)
def test_f1_une_famille_est_la_meme_vue_de_chaque_membre(tmp_path, nom):
    membres = poser_famille(tmp_path, nom)
    presents = (
        {A} if nom == "copies_soeurs_sans_originale" else set()
    )  # nommee, disparue
    for session in membres:
        assert famille(tmp_path, session) == set(membres) | presents
        assert ecart(tmp_path, session) is None
    assert famille(tmp_path, E) == {E}


def test_f1_une_famille_ne_depend_pas_de_l_ordre_du_repertoire(tmp_path, monkeypatch):
    # B et C n'ont rien en commun : A, qui porte les deux moities, reunit deux groupes deja
    # formes (chacune a sa copie, D et E).
    a = compactee(O)
    moitie = len(O.splitlines())
    b = copier(b"".join(a.splitlines(True)[:moitie]), B, nommee=None)
    c = copier(a, C, nommee=None, depuis=moitie)
    bruts = {A: a, B: b, C: c}
    bruts |= {D: copier(b, D, nommee=None), E: copier(c, E, nommee=None)}
    for session, brut in bruts.items():
        poser(tmp_path, session, brut)
    for ordre in itertools.permutations(bruts):
        noms = [f"{session}.jsonl" for session in ordre]
        with monkeypatch.context() as m:
            m.setattr(os, "listdir", lambda _, noms=noms: noms)
            with ouvertes(tmp_path) as familles:
                vues = [familles.famille(session) for session in bruts]
        assert vues == [set(bruts)] * 5, ordre
    # Temoin : sans A, deux familles.
    (tmp_path / f"{A}.jsonl").unlink()
    assert famille(tmp_path, B) == {B, D} and famille(tmp_path, C) == {C, E}


def test_f1_ce_qui_ne_fait_pas_une_copie(tmp_path):
    # `clear`, `compact` et `resume` figurent aussi en `derived-from` ; un texte qui cite
    # une marque, un nom forge, un `uuid` cite en `parentUuid` ne relient rien.
    poser(tmp_path, A, O)
    sources = [{"type": "session", "id": A, "via": v} for v in ("clear", "resume", "x")]
    sources += [{"id": f"../{A}", "via": "fork"}, {"id": None, "via": "fork"}, 3]
    liee = {"type": "derived-from", "sessionId": B, "sessions": sources}
    cite = json.dumps({"forkedFrom": {"sessionId": A}, "uuid": uuid_de(A, 1)})
    brut = json.dumps(liee).encode() + b"\n"
    brut += contenu(B, [user(cite), sophia(cite), user(f"voir {A}")])
    brut += prolonger(brut, systeme(), parent=uuid_de(A, 2)).splitlines(True)[-1]
    poser(tmp_path, B, brut)
    assert famille(tmp_path, B) == {B} and famille(tmp_path, A) == {A}


# V4 : seul l'`uuid`, et seul le `forkedFrom`, de premier niveau de la ligne comptent. Un
# objet d'outil (agenda, MCP) peut en porter qui ne disent rien des conversations.
def _dans_un_resultat(valeur):
    return outil([{"type": "text", "text": "ok"}], toolUseResult=valeur)


def _dans_un_appel(valeur):
    bloc = {"type": "tool_use", "id": "t", "name": "agenda", "input": {"ou": valeur}}
    return sophia("") | {
        "message": {"role": "assistant", "model": "m", "content": [bloc]}
    }


CITATIONS = {
    "resultat_d_outil": _dans_un_resultat,
    "appel_d_outil": _dans_un_appel,
    "requete": lambda valeur: {"type": "api-request-blob", "blob": [valeur]},
    # Rien, au premier niveau, que le nom : ce n'est pas l'`uuid` d'une ligne.
    "sous_le_nom": lambda valeur: {"type": "file-history-snapshot", "uuid": valeur},
}


@pytest.mark.parametrize("ordre", [(A, B), (B, A)], ids=["a_d_abord", "b_d_abord"])
@pytest.mark.parametrize("ou", CITATIONS)
@pytest.mark.parametrize("cite", ["uuid", "forkedFrom"])
def test_v4_citer_le_meme_objet_ne_relie_pas_deux_conversations(
    tmp_path, monkeypatch, cite, ou, ordre
):
    # K4 : reliees, l'annulation tapee dans l'une levait la confidentialite de l'autre.
    commun = {"uuid": uuid_de(E, 7), "titre": "Dentiste"}
    if cite == "forkedFrom":
        commun = {"forkedFrom": {"sessionId": A, "messageUuid": uuid_de(E, 7)}}
    citation = CITATIONS[ou](commun)
    a = suivre(prolonger(O, citation), CONF, minute=30)
    b = prolonger(contenu(B, BASE), citation)
    b = suivre(b, CONF, CONF_ANNULE, minute=40)
    poser(tmp_path, A, a)
    poser(tmp_path, B, b)
    monkeypatch.setattr(mod.os, "listdir", lambda _: [f"{s}.jsonl" for s in ordre])
    etat = journal((A, Demande.CONFIDENTIEL, 30))
    assert famille(tmp_path, A, etat) == {A}
    assert famille(tmp_path, B, etat) == {B}
    assert ecart(tmp_path, A, etat) is Ecart.CONFIDENTIELLE
    assert ecart(tmp_path, B, etat) is None


def test_v4_une_citation_ne_cache_pas_la_vraie_copie(tmp_path):
    # La ligne citee porte aussi son propre `uuid`, et la copie son propre `forkedFrom`.
    leurre = {"uuid": uuid_de(E, 7), "forkedFrom": {"sessionId": E}}
    seule = {"toolUseResult": leurre} | user("ici")
    a = prolonger(O, seule)
    poser(tmp_path, A, a)
    poser(tmp_path, B, copier(a, B, depuis=len(O.splitlines())))
    poser(tmp_path, E, contenu(E, BASE))
    assert famille(tmp_path, A) == famille(tmp_path, B) == {A, B}
    assert famille(tmp_path, E) == {E}


BLOC = 8 * 2**20


@pytest.mark.parametrize("avant", [20, 40, 45], ids=["valeur", "cle", "debut"])
def test_un_uuid_a_cheval_sur_une_coupure_de_8_mio_relie_encore(tmp_path, avant):
    # Une ligne plus longue que 8 Mio se lit d'une piece : son `uuid`, ecrit de part et
    # d'autre de la coupure, reste ce qui relie la copie a l'originale.
    commun = uuid_de(E, 9)
    queue = f', "uuid": "{commun}"}}\n'.encode()
    tete = b'{"type": "file-history-snapshot", "x": "'
    longue = tete + b"a" * (BLOC - avant - len(tete) - 1) + b'"' + queue
    debut = longue.index(b'"uuid"')
    assert debut < BLOC < debut + len(queue)
    poser(tmp_path, A, O + longue)
    # La seconde lecture est decalee : la ligne, elle, est au debut du fichier.
    poser(tmp_path, B, longue)
    courte = b'{"type": "file-history-snapshot"' + queue
    poser(tmp_path, C, courte)
    assert famille(tmp_path, C) == {A, B, C}


# --- 5. Un seul etat, dans les deux sens, leve depuis chaque membre ----------------------


def _couples():
    return [(nom, qui) for nom in COPIES for qui in famille_de_copies(nom)]


@pytest.mark.parametrize("source", ["conversation", "journal"])
@pytest.mark.parametrize("demande", ECARTS)
@pytest.mark.parametrize(("nom", "qui"), _couples())
def test_f1_une_demande_dans_un_membre_ecarte_tous_les_autres(
    tmp_path, nom, qui, demande, source
):
    membres = poser_famille(tmp_path, nom)
    etat = journal((qui, demande, 30))
    if source == "conversation":
        poser(tmp_path, qui, suivre(membres[qui], PHRASES[demande], minute=30))
        # Le journal l'a manquee ; une demande d'ailleurs suffit a faire lire les copies.
        etat = journal((E, Demande.CONFIDENTIEL_ANNULE, 0))
    for session in membres:
        assert ecart(tmp_path, session, etat) is ECARTS[demande]
        assert effacable(tmp_path, session, etat) is False  # (b)
    assert ecart(tmp_path, E, etat) is None


@pytest.mark.parametrize("notee", [True, False], ids=["notee", "manquee"])
@pytest.mark.parametrize("demande", ECARTS)
@pytest.mark.parametrize("nom", ["copie_de_copie", "copie_apres_compaction", "cycle"])
def test_f5_l_annulation_marche_depuis_chaque_membre(tmp_path, nom, demande, notee):
    annulation = ANNULATIONS[demande]
    membres = famille_de_copies(nom)
    for qui, ou in itertools.product(membres, repeat=2):
        poser_famille(tmp_path, nom)
        brut = suivre(membres[qui], PHRASES[demande], minute=30)
        poser(tmp_path, qui, brut)
        etat = journal((qui, demande, 30))
        assert ecart(tmp_path, ou, etat) is ECARTS[demande]  # temoin
        depart = brut if ou == qui else membres[ou]
        poser(tmp_path, ou, suivre(depart, PHRASES[annulation], minute=40))
        if notee:
            etat = journal((qui, demande, 30), (ou, annulation, 40))
        for session in membres:
            assert ecart(tmp_path, session, etat) is None, (qui, ou, session)
            assert effacable(tmp_path, session, etat) is False


@pytest.mark.parametrize("demande", ECARTS)
def test_f5_une_annulation_qui_ne_suit_pas_surement_ne_leve_rien(tmp_path, demande):
    annulation = ANNULATIONS[demande]
    poser(tmp_path, A, suivre(O, PHRASES[demande], minute=30))
    etat = journal((A, demande, 30))
    copie = copier(O, B)
    for minute, suggeree, attendu in (
        (20, False, ECARTS[demande]),  # avant la demande
        (30, False, ECARTS[demande]),  # au meme instant : au doute, protegee
        (40, True, ECARTS[demande]),  # ecrite par le modele
        (40, False, None),
    ):
        extra = {"promptSource": "suggestion_accepted"} if suggeree else {}
        ligne = user(PHRASES[annulation], **extra)
        poser(tmp_path, B, prolonger(copie, ligne, minute=minute))
        for session in (A, B):
            assert ecart(tmp_path, session, etat) is attendu, (minute, suggeree)
    # Notee au journal sans etre dans aucune conversation : elle ne prouve rien.
    poser(tmp_path, B, copie)
    etat = journal((A, demande, 30), (B, annulation, 40))
    assert ecart(tmp_path, A, etat) is ecart(tmp_path, B, etat) is ECARTS[demande]


@pytest.mark.parametrize("demande", ECARTS)
def test_f5_une_annulation_d_une_branche_quittee_puis_designee_ne_leve_rien(
    tmp_path, demande
):
    # La derniere ligne et la derniere feuille annoncee se contredisent : au doute, protege.
    brut = suivre(O, PHRASES[demande], PHRASES[ANNULATIONS[demande]])
    poser(tmp_path, A, brut)
    assert ecart(tmp_path, A) is None  # temoin
    vues = [json.loads(x) for x in brut.splitlines()]
    ailleurs = prolonger(brut, user("ailleurs"), parent=vues[-2]["uuid"])
    feuille = {"type": "last-prompt", "leafUuid": vues[-1]["uuid"]}
    poser(tmp_path, A, prolonger(ailleurs, feuille))
    assert ecart(tmp_path, A) is ECARTS[demande]


@pytest.mark.parametrize("demande", ECARTS)
def test_f5_au_meme_instant_dans_deux_copies_la_demande_protege(tmp_path, demande):
    # Le journal n'a rien pris : seuls les horodatages des deux copies les ordonnent.
    etat = journal((E, Demande.CONFIDENTIEL_ANNULE, 0))
    annulee = PHRASES[ANNULATIONS[demande]]
    for avant, apres in ((A, B), (B, A)):  # ni le nom, ni l'ordre de lecture ne jouent
        bruts = {A: O, B: copier(O, B)}
        poser(tmp_path, avant, suivre(bruts[avant], PHRASES[demande], minute=30))
        for minute, attendu in ((30, ECARTS[demande]), (31, None)):
            poser(tmp_path, apres, suivre(bruts[apres], annulee, minute=minute))
            for session in (A, B):
                assert ecart(tmp_path, session, etat) is attendu


def test_f5_une_annulation_recopiee_puis_retiree_d_une_copie_ne_leve_plus(tmp_path):
    brut = suivre(O, CONF, CONF_ANNULE, minute=30)
    poser(tmp_path, A, brut)
    poser(tmp_path, B, copier(brut, B))
    etat = journal((A, Demande.CONFIDENTIEL, 30))
    assert ecart(tmp_path, B, etat) is None
    poser(tmp_path, B, prolonger(copier(brut, B), annonce(A, 4)))
    assert ecart(tmp_path, A, etat) is ecart(tmp_path, B, etat) is Ecart.CONFIDENTIELLE


@pytest.mark.parametrize("cas", ["oubliees", "sans_memoire"])
@pytest.mark.parametrize(("nom", "qui"), _couples())
def test_f1_un_membre_oublie_ou_sans_memoire_ecarte_la_famille_sans_retour(
    tmp_path, nom, qui, cas
):
    membres = poser_famille(tmp_path, nom)
    attendu = Ecart.OUBLIEE if cas == "oubliees" else Ecart.SANS_MEMOIRE
    for session, brut in membres.items():
        # Aucune annulation n'y fait rien.
        poser(tmp_path, session, suivre(brut, OUBLI_ANNULE, CONF_ANNULE, minute=40))
    etat = journal((qui, Demande.OUBLI_ANNULE, 40), **{cas: [qui]})
    for session in membres:
        assert ecart(tmp_path, session, etat) is attendu
        assert effacable(tmp_path, session, etat) is False
    assert ecart(tmp_path, E, etat) is None


def test_f1_la_raison_la_plus_forte_se_dit(tmp_path):
    poser(tmp_path, A, O)
    poser(tmp_path, B, copier(O, B))
    demandes = [(A, Demande.CONFIDENTIEL, 30)]
    assert ecart(tmp_path, B, journal(*demandes)) is Ecart.CONFIDENTIELLE
    demandes.append((B, Demande.OUBLI, 31))
    assert ecart(tmp_path, A, journal(*demandes)) is Ecart.OUBLI_DEMANDE
    etat = journal(*demandes, sans_memoire=[A])
    assert ecart(tmp_path, B, etat) is Ecart.SANS_MEMOIRE
    etat = journal(*demandes, sans_memoire=[A], oubliees=[B])
    assert ecart(tmp_path, A, etat) is Ecart.OUBLIEE


def test_f1_une_originale_disparue_mais_nommee_ecarte_encore_sa_copie(tmp_path):
    # `sophia-oublier` a efface l'originale : la copie qui la nomme reste ecartee.
    for nommee in ("forkedFrom", "derived-from"):
        poser(tmp_path, B, copier(O, B, nommee=nommee))
        assert ecart(tmp_path, B, journal(oubliees=[A])) is Ecart.OUBLIEE
        etat = journal((A, Demande.OUBLI, 5))
        assert ecart(tmp_path, B, etat) is Ecart.OUBLI_DEMANDE


# --- 6. Un fichier tiers illisible : ni lever, ni effacer --------------------------------


def _lien(chemin, tmp_path):
    cible = tmp_path / "ailleurs.txt"
    cible.write_bytes(b"x\n")
    chemin.symlink_to(cible)


def _droits(chemin, _):
    chemin.write_bytes(contenu(chemin.stem, BASE))
    chemin.chmod(0o644)


def _enorme(chemin, _):
    # Creux : ni le disque ni la memoire ne le portent.
    with open(chemin, "wb") as f:
        f.truncate(5 * 2**30)
    chemin.chmod(0o600)


def _en_double(chemin, tmp_path):
    chemin.write_bytes(contenu(chemin.stem, BASE))
    chemin.chmod(0o600)
    os.link(chemin, tmp_path / "ailleurs.jsonl.sauve")


TIERS = {
    "lien": _lien,
    "lien_mort": lambda c, _: c.symlink_to("absente"),
    "lien_double": _en_double,
    "fifo": lambda c, _: os.mkfifo(c, 0o600),
    "repertoire": lambda c, _: c.mkdir(),
    "droits_ouverts": _droits,
    "enorme": _enorme,
}


@pytest.mark.parametrize("cas", TIERS)
def test_un_fichier_tiers_refuse_ne_leve_pas_et_empeche_d_effacer(tmp_path, cas):
    projet = tmp_path / "projet"
    projet.mkdir()
    poser(projet, A, contenu(A, OUBLIEE))
    poser(projet, C, contenu(C, BASE))
    etat = journal((A, Demande.OUBLI, 4))
    assert effacable(projet, A, etat) is True  # temoin
    TIERS[cas](projet / f"{B}.jsonl", tmp_path)
    with echeance(20):  # ni attendre l'ecrivain du FIFO, ni lire 5 Gio
        assert effacable(projet, A, etat) is False
    # Le reste se juge comme sans lui.
    assert ecart(projet, A, etat) is Ecart.OUBLI_DEMANDE
    assert ecart(projet, C, etat) is None
    # Vise par le journal, il est ecarte sans rien casser non plus.
    vise = journal((B, Demande.OUBLI, 4), (A, Demande.OUBLI, 4))
    assert ecart(projet, B, vise) is Ecart.OUBLI_DEMANDE
    assert effacable(projet, B, vise) is effacable(projet, A, vise) is False


def test_un_fichier_tiers_en_panne_empeche_d_effacer_sans_lever(tmp_path, monkeypatch):
    poser(tmp_path, A, contenu(A, OUBLIEE))
    poser(tmp_path, B, contenu(B, BASE))
    etat = journal((A, Demande.OUBLI, 4))
    with monkeypatch.context() as m:
        panne_a_l_ouverture(m, f"{B}.jsonl")
        assert effacable(tmp_path, A, etat) is False
        assert ecart(tmp_path, A, etat) is Ecart.OUBLI_DEMANDE
        # Sur une session que le journal ecarte, la panne se dit : ses copies en dependent.
        vise = journal((B, Demande.CONFIDENTIEL, 4))
        with pytest.raises(OSError, match="panne"):
            ecart(tmp_path, A, vise)
        assert effacable(tmp_path, A, vise) is False
    with monkeypatch.context() as m:
        panne_a_l_ouverture(m, f"{A}.jsonl")
        assert effacable(tmp_path, A, etat) is False
    assert effacable(tmp_path, A, etat) is True


@pytest.mark.parametrize("borne", ["TAILLE_MAX", "LIGNE_MAX"])
def test_une_copie_trop_grosse_est_reconnue_sur_ce_qui_en_est_lu(
    tmp_path, monkeypatch, borne
):
    # J7 : sa tete suffit a l'ecarter avec l'originale ; et rien n'est plus effacable.
    poser(tmp_path, A, O)
    grosse = prolonger(copier(O, B), sophia("x" * 40_000), sophia("fin"))
    poser(tmp_path, B, grosse)
    poser(tmp_path, C, contenu(C, OUBLIEE))
    monkeypatch.setattr(mod, borne, 20_000)
    etat = journal((B, Demande.CONFIDENTIEL, 5))
    assert ecart(tmp_path, A, etat) is Ecart.CONFIDENTIELLE
    if borne == "TAILLE_MAX":
        assert effacable(tmp_path, C, etat) is False


def test_ce_qui_n_est_pas_une_transcription_n_empeche_rien(tmp_path):
    poser(tmp_path, A, contenu(A, OUBLIEE))
    (tmp_path / B).mkdir()  # sous-agents et sorties d'outil d'une session
    (tmp_path / "notes.jsonl").write_bytes(b"x")
    (tmp_path / f"{C}.jsonl.bak").symlink_to("absente")
    assert effacable(tmp_path, A) is True


def test_un_voisin_au_contenu_illisible_ne_fait_rien_lever(tmp_path):
    # Lu jusqu'au bout, il ne porte aucun `uuid` : il n'est la copie de personne.
    poser(tmp_path, A, contenu(A, OUBLIEE))
    poser(tmp_path, B, b"\x00\xff{{{\n" * 9)
    assert effacable(tmp_path, A) is True
    # Une ligne `derived-from` qui ne se decode pas, elle, laisse un doute.
    poser(tmp_path, B, b'{"type":"derived-from","sessions":[\n')
    assert effacable(tmp_path, A) is False
