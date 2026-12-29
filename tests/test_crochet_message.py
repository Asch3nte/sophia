"""Lot M-b2a : le crochet `UserPromptSubmit` (un message envoye a Sophia).

Contrat : registre `sophia-memoire-auto-contrat-mb.md`, §3.2 (six points), §1 (forme de
la ligne `demande_memoire`), §5 et §12 (entree mesuree : aucun champ d'origine).

- il ne retient jamais un message : code 0 et stderr vide en toute issue ;
- message ordinaire : aucune sortie, journal non ouvert ;
- demande : une ligne, puis une constante ASCII ; ni le texte ni son empreinte ne vont
  nulle part ;
- serie 4, V3 : puis une ligne par copie vivante, bornees en nombre et en temps ; l'annonce
  ne promet les copies que si toutes ont pu etre cherchees et marquees (§6) ;
- journal en echec : la constante « non enregistree » ; approchante : « ce message
  n'a rien change » (serie 2, U5) ; entree invalide ou enorme, echeance, sous-agent : rien.

`traiter` en processus ; le vrai `main` par l'amorce de `test_crochet_session`, ou par
`AMORCE_PATIENTE` quand l'issue attendue demande que la lecture des copies aboutisse. Aucun
banc des copies n'attend ni ne mesure : l'horloge et l'alarme y sont posees.
"""

import fcntl
import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
import test_crochet_session as tcs
from test_crochet_session import lieux  # noqa: F401 - fixture partagee
from test_familles import BASE, contenu, copier, poser

from sophia import crochet_claude_code as cc
from sophia import transcription_claude_code as mod_transcription
from sophia.journal import ABSENT, FICHIER, empreinte

# ruff: noqa: F811 - `lieux`, fixture importee, est aussi un parametre.

MESSAGE = "UserPromptSubmit"
TEMOIN = "plasmoide_Zq4"
DEMANDES = {
    "confidentiel": f"Mode confidentiel. Je te parle de {TEMOIN}",
    # U2 : le message entier, politesses admises.
    "confidentiel_annule": "Sophia, annule le mode confidentiel s'il te plaît !",
    "oubli": "Sophia, oublie cette conversation s'il te plaît.",
    "oubli_annule": "Annule l\u2019oubli !",
}
APPROCHANTE = f"tu peux oublier cette conversation sur {TEMOIN} ?"
ORDINAIRE = f"Bonjour, parle-moi de {TEMOIN}"


def message(prompt=ORDINAIRE, **modif):
    """L'entree mesuree (V2, §12), profil de Sophia."""
    base = {
        "session_id": tcs.SESSION_ID,
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": "/tmp",
        "permission_mode": "default",
        "hook_event_name": MESSAGE,
        "prompt_id": "5e5510e0-0000-4000-8000-00000000abcd",
        "agent_type": "sophia",
        "scratchpad_dir": "/tmp/x",
        "prompt": prompt,
    }
    base.update(modif)
    return {k: v for k, v in base.items() if v is not tcs._SANS}


BORNES = {n: getattr(cc, n) for n in ("FIN_LECTURE_COPIES_S", "FIN_LIGNES_COPIES_S")}


@pytest.fixture(autouse=True)
def patience(monkeypatch):
    """Sur une machine lente, la lecture des copies ne s'arrete pas en chemin : seuls les
    bancs des bornes (§6) posent les leurs."""
    for nom in BORNES:
        monkeypatch.setattr(cc, nom, 600.0)


def projet(lieux):
    """Le repertoire des transcriptions, tel que le moteur le tient."""
    chemin = lieux["execution"].parent / "projet"
    chemin.mkdir(mode=0o700, exist_ok=True)
    return chemin


def nommee(lieux, prompt, *, session=tcs.SESSION_ID, **modif):
    """L'entree dont `transcript_path` nomme la transcription de la session, presente."""
    chemin = projet(lieux) / f"{session}.jsonl"
    if not chemin.exists():
        poser(projet(lieux), session, contenu(session, BASE))
    return message(prompt, session_id=session, transcript_path=str(chemin), **modif)


# Ce que l'entree dit de la transcription, et l'annonce qui en decoule.
ANNONCES = {
    "entiere": (nommee, cc.ANNONCES_DEMANDE),
    "reduite": (lambda lieux, prompt: message(prompt), cc.ANNONCES_DEMANDE_SEULE),
}


def soumettre(lieux, entree, *, lire_attributs=tcs.avec_append, **kw):
    if not isinstance(entree, bytes):
        entree = tcs.brut(entree)
    kw.setdefault("principal", "sophia")
    return cc.traiter(
        MESSAGE,
        entree,
        execution=lieux["execution"],
        journal=lieux["journal"],
        lire_attributs=lire_attributs,
        **kw,
    )


def annonce(stdout):
    """Le texte injecte ; `None` sans sortie. L'enveloppe est exacte, sur une ligne."""
    if stdout == "":
        return None
    assert stdout.isascii() and stdout.endswith("\n") and stdout.count("\n") == 1
    assert len(stdout) <= select.PIPE_BUF
    objet = json.loads(stdout)
    texte = objet["hookSpecificOutput"].pop("additionalContext")
    assert objet == {"hookSpecificOutput": {"hookEventName": MESSAGE}}
    return texte


def rendue(issue):
    assert (issue.code, issue.stderr) == (0, "")
    return annonce(issue.stdout)


def sans_trace(prompt, *sorties):
    """Ni le texte, ni un de ses mots propres, ni une empreinte de lui ou de l'entree."""
    entree = message(prompt)
    interdits = {
        TEMOIN,
        prompt,
        json.dumps(prompt)[1:-1],
        empreinte(prompt),
        hashlib.sha256(prompt.encode()).hexdigest(),
        hashlib.sha256(prompt.strip().encode()).hexdigest(),
        empreinte(entree),
        hashlib.sha256(tcs.brut(entree)).hexdigest(),
    }
    for sortie in sorties:
        for interdit in interdits:
            assert interdit not in sortie, ascii(interdit)[:40]


def argv_message(lieux):
    return [
        MESSAGE,
        "--execution",
        str(lieux["execution"]),
        "--journal",
        str(lieux["journal"]),
        "--principal",
        "sophia",
    ]


def lancer(lieux, tmp_path, entree, *, argv=None, **kw):
    if not isinstance(entree, bytes):
        entree = tcs.brut(entree)
    fini = tcs.lancer(lieux, tmp_path, argv or argv_message(lieux), entree, **kw)
    assert (fini.returncode, fini.stderr) == (0, b"")
    return annonce(fini.stdout.decode("ascii"))


# Le vrai `main`, sans borne de temps qui puisse tomber sur une machine lente. `alarme` :
# SIGALRM, celui de l'echeance, arrive au premier appel de la fonction nommee.
AMORCE_PATIENTE = """
import signal
import sys

from sophia import crochet_claude_code as cc
from sophia import transcription_claude_code as tc
from sophia.journal import FS_APPEND_FL

cc.ECHEANCE_S = cc.FIN_LECTURE_COPIES_S = cc.FIN_LIGNES_COPIES_S = 600.0
vraie, appels = cc.ecrire, []


def sonner(*_, **__):
    signal.raise_signal(signal.SIGALRM)
    raise AssertionError("l'alarme n'a rien leve")


def ecrire(*a, **k):
    appels.append(a)
    if len(appels) == int(sys.argv[1]):
        sonner()
    return vraie(*a, **k)


cc.ecrire = ecrire
if sys.argv[1] == "0":
    tc.Familles.copies_presentes = sonner
sys.exit(cc.main(sys.argv[2:], lire_attributs=lambda d: FS_APPEND_FL))
"""
JAMAIS = "-1"


def lancer_patient(lieux, tmp_path, entree, alarme=JAMAIS):
    chemin = tmp_path / "amorce_patiente.py"
    chemin.write_text(AMORCE_PATIENTE)
    fini = subprocess.run(
        [sys.executable, "-I", str(chemin), alarme, *argv_message(lieux)],
        input=tcs.brut(entree),
        capture_output=True,
        timeout=60,
        cwd=lieux["execution"],
        env=tcs._environnement(tmp_path),
        check=False,
    )
    assert (fini.returncode, fini.stderr) == (0, b"")
    return annonce(fini.stdout.decode("ascii"))


# --- 1. Une demande : une ligne, une constante -------------------------------------


@pytest.mark.parametrize("portee", ANNONCES)
@pytest.mark.parametrize("mode", DEMANDES)
def test_une_demande_ecrit_une_ligne_conforme_et_rend_sa_constante(lieux, mode, portee):
    entree, annonces = ANNONCES[portee]
    texte = rendue(soumettre(lieux, entree(lieux, DEMANDES[mode])))
    assert texte == annonces[mode]
    (ligne,) = tcs.lignes_journal(lieux)
    ligne = {k: v for k, v in ligne.items() if k not in ("t", "prec")}
    vide = dict.fromkeys(
        ("outil", "motif", "empreinte_entree", "tool_use_id", "erreur"), ABSENT
    )
    assert ligne == vide | {
        "v": 3,
        "evenement": "demande_memoire",
        "session": tcs.SESSION_ID,
        "principal": "sophia",
        "appelant": "principal",
        "classe": "sans_objet",
        "verdict": "constate",
        "mode": mode,
    }
    sans_trace(DEMANDES[mode], texte, tcs.octets_journal(lieux).decode())


@pytest.mark.parametrize("portee", ANNONCES)
@pytest.mark.parametrize("mode", DEMANDES)
def test_une_demande_par_le_vrai_main(lieux, tmp_path, mode, portee):
    entree, annonces = ANNONCES[portee]
    texte = lancer_patient(lieux, tmp_path, entree(lieux, DEMANDES[mode]))
    assert texte == annonces[mode]
    (ligne,) = tcs.lignes_journal(lieux)
    assert (ligne["evenement"], ligne["mode"]) == ("demande_memoire", mode)
    sans_trace(DEMANDES[mode], texte, tcs.octets_journal(lieux).decode())


def test_les_constantes_sont_fermees_ascii_et_distinctes():
    assert set(cc.ANNONCES_DEMANDE) == set(DEMANDES)
    assert set(cc.ANNONCES_DEMANDE_SEULE) == set(DEMANDES)
    textes = [
        *cc.ANNONCES_DEMANDE.values(),
        *cc.ANNONCES_DEMANDE_SEULE.values(),
        cc.DEMANDE_NON_ENREGISTREE,
        cc.DEMANDE_APPROCHANTE,
    ]
    assert len(set(textes)) == 10
    for texte in textes:
        assert texte.isascii() and texte.endswith("\n") and texte.count("\n") == 1
    # Ce que chacune doit dire (contrat §3.2, §3.4.1, « L'essentiel »).
    for annonces in (cc.ANNONCES_DEMANDE, cc.ANNONCES_DEMANDE_SEULE):
        assert "ce qui precede compris" in annonces["confidentiel"]
        assert "annule le mode confidentiel" in annonces["confidentiel"]
        assert "prochaine ouverture" in annonces["oubli"]
        assert "annule l'oubli" in annonces["oubli"]
    assert "reconnue, non enregistree" in cc.DEMANDE_NON_ENREGISTREE
    # M-b2b, S1 : une annulation que le journal a manquee ne protege pas une autre
    # conversation. Rien n'est promis, la phrase est a renvoyer, et rien ne sera efface.
    assert "renvoyer la phrase" in cc.DEMANDE_NON_ENREGISTREE
    assert "relue" not in cc.DEMANDE_NON_ENREGISTREE
    assert (
        "Une annulation non enregistree peut ne pas proteger une autre conversation."
        in cc.DEMANDE_NON_ENREGISTREE
    )
    assert "n'efface rien" in cc.DEMANDE_NON_ENREGISTREE
    # U5 : vrai aussi quand une demande est deja active, ce que le code ne lit pas.
    assert "ce message n'a rien change" in cc.DEMANDE_APPROCHANTE
    assert "une demande deja enregistree reste en vigueur" in cc.DEMANDE_APPROCHANTE
    assert "rien n'a ete applique" not in cc.DEMANDE_APPROCHANTE


def test_les_annonces_d_annulation_sont_exactes():
    # T4 : aucune ne promet plus que ce que le code sait ; il ne lit pas le journal,
    # et un oubli deja execute par `sophia-oublier` ne se defait pas. U8 : vraie aussi
    # sous `--sans-memoire`. U3 : une suggestion acceptee ne leve rien. F1 et F4 : elle
    # vaut pour toutes les copies, et la memoire d'aucune n'est promise pour autant. Serie
    # 4 : la conversation ou l'annulation fut tapee disparue, elle ne leve plus rien.
    attendues = {
        "confidentiel_annule": (
            "Annonce du code : fin du mode confidentiel enregistree, pour cette"
            " conversation et toutes ses copies (/branch). Ce qui precede compris, elles"
            " peuvent de nouveau etre memorisees, sauf si l'oubli de l'une d'elles est"
            " demande ou deja execute, ou si l'une d'elles a ete ouverte sans memoire."
            " Une suggestion acceptee ne suffit pas : la phrase doit etre tapee. Si cette"
            " conversation disparait de la machine, ses copies peuvent redevenir"
            " confidentielles : renvoyer la phrase dans l'une d'elles.\n"
        ),
        "oubli_annule": (
            "Annonce du code : annulation de l'oubli enregistree, pour cette conversation"
            " et toutes ses copies (/branch). Cette demande n'effacera rien ; un oubli"
            " deja execute, lui, ne se defait pas. Si le mode confidentiel est actif, il"
            " le reste. Une suggestion acceptee ne suffit pas pour qu'elles soient de"
            " nouveau memorisees : la phrase doit etre tapee. Si cette conversation"
            " disparait de la machine, ses copies peuvent etre de nouveau ecartees :"
            " renvoyer la phrase dans l'une d'elles.\n"
        ),
    }
    for mode, texte in attendues.items():
        assert texte.isascii()
        assert cc.ANNONCES_DEMANDE[mode] == texte


def test_f2_f4_les_annonces_disent_les_copies_et_quand_l_effacement_aura_lieu():
    for mode in DEMANDES:
        assert "toutes ses copies (/branch)" in cc.ANNONCES_DEMANDE[mode]
    # Decision de la personne (F2) : effacee si elle n'a rien fait apres, sinon ecartee.
    for annonces in (cc.ANNONCES_DEMANDE, cc.ANNONCES_DEMANDE_SEULE):
        oubli = annonces["oubli"]
        condition = oubli.index(
            "a la prochaine ouverture avec memoire si cette phrase, tapee et sans image"
        )
        sinon = oubli.index("sinon elle sera seulement ecartee")
        for cas in (
            "est le dernier message ici",
            "si aucun outil n'est utilise ensuite",
            "si la conversation n'a pas de copie",
        ):
            assert condition < oubli.index(cas) < sinon
        # V1 : le retour en arriere que le moteur n'ecrit pas ne vaut pas renoncement.
        assert "Un retour en arriere n'y renonce pas." in oubli
    for mode in DEMANDES:
        seule = cc.ANNONCES_DEMANDE_SEULE[mode]
        assert "ne rien promettre pour elles, et y renvoyer la phrase" in seule
        assert "toutes ses copies (/branch) ne seront" not in seule


def test_les_formules_que_les_constantes_donnent_sont_reconnues():
    # La phrase « exacte » que Sophia fait repeter doit marcher telle quelle.
    from sophia.demandes import reconnaitre

    _, _, liste = cc.DEMANDE_APPROCHANTE.rpartition(" : ")
    formules = [f.strip() for f in liste.split("|")]
    assert {reconnaitre(f).value for f in formules} == set(DEMANDES)
    for mode, retour in (
        ("confidentiel", "confidentiel_annule"),
        ("oubli", "oubli_annule"),
    ):
        for annonces in (cc.ANNONCES_DEMANDE, cc.ANNONCES_DEMANDE_SEULE):
            _, _, formule = annonces[mode].rpartition(" : ")
            assert reconnaitre(formule).value == retour


def test_chaque_demande_ajoute_sa_ligne_dans_l_ordre(lieux):
    for mode in [*DEMANDES, *DEMANDES]:
        soumettre(lieux, message(DEMANDES[mode]))
    assert [x["mode"] for x in tcs.lignes_journal(lieux)] == [*DEMANDES, *DEMANDES]


# --- 2. Message ordinaire : rien, journal non ouvert --------------------------------


@pytest.fixture
def ouvertures(monkeypatch):
    """Chaque chemin que le processus ouvre par `os.open`, pendant le banc."""
    vus = []
    vrai = os.open

    def ouvrir(chemin, *a, **k):
        vus.append(os.fsdecode(chemin) if not isinstance(chemin, int) else chemin)
        return vrai(chemin, *a, **k)

    monkeypatch.setattr(os, "open", ouvrir)
    return vus


def journal_vu(ouvertures, lieux):
    return [c for c in ouvertures if FICHIER in str(c) or str(lieux["journal"]) in c]


@pytest.mark.parametrize(
    "prompt",
    [ORDINAIRE, "", "oublie ça", "laisse tomber", "\ud800", "é" * 5000, "/clear"],
    ids=lambda p: ascii(p[:20]),
)
def test_un_message_ordinaire_ne_rend_rien_et_n_ouvre_pas_le_journal(
    lieux, ouvertures, prompt
):
    lus = []

    def attributs(fd):
        lus.append(fd)
        return tcs.avec_append(fd)

    ordinaire, demande = nommee(lieux, prompt), nommee(lieux, DEMANDES["oubli"])
    transcription = f"{tcs.SESSION_ID}.jsonl"
    ouvertures.clear()
    issue = soumettre(lieux, ordinaire, lire_attributs=attributs)
    assert rendue(issue) is None
    # Ni le journal, ni la transcription, ni son repertoire (V3) : aucun cout en plus.
    assert journal_vu(ouvertures, lieux) == [] and lus == []
    assert [c for c in ouvertures if str(projet(lieux)) in str(c)] == []
    assert transcription not in ouvertures
    assert tcs.octets_journal(lieux) == b""
    # Temoin : l'espion voit bien les trois quand une demande les ouvre.
    soumettre(lieux, demande, lire_attributs=attributs)
    assert journal_vu(ouvertures, lieux) and lus
    assert str(projet(lieux)) in ouvertures and transcription in ouvertures


def test_un_message_ordinaire_passe_journal_absent_par_le_vrai_main(lieux, tmp_path):
    shutil.rmtree(lieux["journal"])
    assert lancer(lieux, tmp_path, message()) is None
    assert not lieux["journal"].exists()


def test_une_demande_approchante_se_dit_sans_ligne_ni_journal(lieux, ouvertures):
    entree = nommee(lieux, APPROCHANTE)
    ouvertures.clear()
    texte = rendue(soumettre(lieux, entree))
    assert texte == cc.DEMANDE_APPROCHANTE
    assert journal_vu(ouvertures, lieux) == []
    assert f"{tcs.SESSION_ID}.jsonl" not in ouvertures
    assert tcs.octets_journal(lieux) == b""
    sans_trace(APPROCHANTE, texte)


@pytest.mark.parametrize(
    "prompt",
    [
        # H2 : une annulation suivie d'autre chose.
        "Annule le mode confidentiel, mais seulement quand j'aurai fini",
        "Annule le mode confidentiel : non, attends, garde-le",
        "Fin du mode confidentiel... c'est quelle phrase déjà ?",
        "Quitte le mode confidentiel. C'est possible après le rendez-vous ?",
        "Fin du mode confidentiel\nBonjour Madame, suite à notre réunion...",
        # H5 : apres un oubli enregistre.
        "finalement n'efface pas cette conversation",
        "tu vas bien effacer cette conversation ?",
        # H7 : muets a la passe 1.
        "c'est confidentiel",
        "désactive la confidentialité",
        "efface cet échange",
    ],
    ids=lambda p: ascii(p[:32]),
)
def test_mb2_regression_h2_h5_h7_ce_message_n_a_rien_change(lieux, tmp_path, prompt):
    # Une demande est deja la : l'annonce ne doit pas laisser croire le contraire.
    for mode in ("confidentiel", "oubli"):
        assert lancer(lieux, tmp_path, message(DEMANDES[mode]))
    avant = tcs.octets_journal(lieux)
    assert lancer(lieux, tmp_path, message(prompt)) == cc.DEMANDE_APPROCHANTE
    assert tcs.octets_journal(lieux) == avant


# --- 3. Journal en echec : dit, jamais bloquant --------------------------------------


def _journal_absent(lieux):
    shutil.rmtree(lieux["journal"])


def _journal_sans_fichier(lieux):
    (lieux["journal"] / FICHIER).unlink()


def _journal_altere(lieux):
    (lieux["journal"] / FICHIER).write_bytes(b"{}\n")


def _journal_ouvert_aux_tiers(lieux):
    (lieux["journal"] / FICHIER).chmod(0o666)


PANNES = {
    "absent": _journal_absent,
    "sans_fichier": _journal_sans_fichier,
    "altere": _journal_altere,
    "ouvert_aux_tiers": _journal_ouvert_aux_tiers,
}


@pytest.mark.parametrize("panne", PANNES)
@pytest.mark.parametrize("mode", ["confidentiel", "oubli"])
def test_journal_en_echec_la_demande_est_dite_non_enregistree(
    lieux, tmp_path, panne, mode
):
    PANNES[panne](lieux)
    avant = tcs.octets_journal(lieux)
    issue = soumettre(lieux, message(DEMANDES[mode]))
    assert rendue(issue) == cc.DEMANDE_NON_ENREGISTREE
    assert lancer(lieux, tmp_path, message(DEMANDES[mode])) == (
        cc.DEMANDE_NON_ENREGISTREE
    )
    assert tcs.octets_journal(lieux) == avant
    sans_trace(DEMANDES[mode], issue.stdout)


@pytest.mark.parametrize("panne", [OSError, RuntimeError], ids=["os", "autre"])
def test_fsync_en_echec_apres_l_ecriture_non_enregistree_et_ligne_presente(
    lieux, monkeypatch, panne
):
    # Residu documente (`_message_soumis`) : la ligne est la, l'annonce la dit non
    # enregistree. Elle pese du cote prudent, et la chaine reste saine.
    def fsync(descripteur):
        raise panne("fsync")

    with monkeypatch.context() as m:
        m.setattr(os, "fsync", fsync)
        issue = soumettre(lieux, message(DEMANDES["oubli"]))
    assert rendue(issue) == cc.DEMANDE_NON_ENREGISTREE
    (ligne,) = tcs.lignes_journal(lieux)
    assert (ligne["evenement"], ligne["mode"]) == ("demande_memoire", "oubli")
    sans_trace(DEMANDES["oubli"], issue.stdout)
    suite = soumettre(lieux, nommee(lieux, DEMANDES["oubli_annule"]))
    assert rendue(suite) == cc.ANNONCES_DEMANDE["oubli_annule"]
    assert [x["mode"] for x in tcs.lignes_journal(lieux)] == ["oubli", "oubli_annule"]


def test_ecriture_partielle_jamais_annoncee_enregistree(lieux, monkeypatch):
    # Apres un `write` partiel (`journal.ecrire`) : une queue que l'ecriture suivante
    # refuse ; la demande d'apres n'est pas dite enregistree non plus.
    ecrire_vrai = os.write

    def moitie(descripteur, octets):
        return ecrire_vrai(descripteur, octets[: len(octets) // 2])

    with monkeypatch.context() as m:
        m.setattr(os, "write", moitie)
        issue = soumettre(lieux, message(DEMANDES["oubli"]))
    assert rendue(issue) == cc.DEMANDE_NON_ENREGISTREE
    queue = tcs.octets_journal(lieux)
    assert queue and not queue.endswith(b"\n")
    suite = soumettre(lieux, message(DEMANDES["confidentiel"]))
    assert rendue(suite) == cc.DEMANDE_NON_ENREGISTREE
    assert tcs.octets_journal(lieux) == queue


def test_journal_sans_ajout_seul_la_demande_est_dite_non_enregistree(lieux, tmp_path):
    texte = lancer(lieux, tmp_path, message(DEMANDES["oubli"]), attributs="aucun")
    assert texte == cc.DEMANDE_NON_ENREGISTREE
    assert tcs.octets_journal(lieux) == b""


def test_journal_verrouille_la_demande_se_dit_avant_l_echeance(lieux, tmp_path):
    fd = os.open(lieux["journal"] / FICHIER, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        texte = lancer(lieux, tmp_path, message(DEMANDES["oubli"]))
    finally:
        os.close(fd)
    assert texte == cc.DEMANDE_NON_ENREGISTREE
    assert tcs.octets_journal(lieux) == b""


@pytest.mark.parametrize(
    "session", [None, 3, "", "5e55", tcs._SANS, "../x\n"], ids=repr
)
def test_une_session_hors_grammaire_n_est_pas_dite_enregistree(lieux, session):
    # Meme quand `transcript_path` nomme une vraie conversation : aucune copie marquee.
    vraie = nommee(lieux, DEMANDES["oubli"])["transcript_path"]
    copie(lieux, COPIES[0])
    for chemin in ("/tmp/transcript.jsonl", vraie):
        entree = message(DEMANDES["oubli"], session_id=session, transcript_path=chemin)
        assert rendue(soumettre(lieux, entree)) == cc.DEMANDE_NON_ENREGISTREE
        assert tcs.octets_journal(lieux) == b""


@pytest.mark.parametrize("horloge", ["leve", "hors_grammaire"])
def test_une_horloge_en_panne_n_est_pas_dite_enregistree(lieux, horloge):
    def horodater():
        if horloge == "leve":
            raise OSError("panne")
        return "hier"

    issue = soumettre(lieux, message(DEMANDES["oubli"]), horodater=horodater)
    assert rendue(issue) == cc.DEMANDE_NON_ENREGISTREE
    assert tcs.octets_journal(lieux) == b""


# --- 4. Entree invalide ou enorme, sous-agent, autre profil : rien ---------------------

DEMANDE = DEMANDES["oubli"]
INVALIDES = {
    "vide": b"",
    "tronquee": tcs.brut(message(DEMANDE))[:-1],
    "liste": tcs.brut([message(DEMANDE)]),
    "nul": b"null",
    "non_utf8": b'{"prompt":"\xff"}',
    "autre_evenement": tcs.brut(message(DEMANDE, hook_event_name="Stop")),
    "sans_evenement": tcs.brut(message(DEMANDE, hook_event_name=tcs._SANS)),
    "sans_prompt": tcs.brut(message(tcs._SANS)),
    "prompt_nul": tcs.brut(message(None)),
    "prompt_liste": tcs.brut(message([DEMANDE])),
    "cle_de_controle": tcs.brut({**message(DEMANDE), "a\x07": 1}),
    "cle_dupliquee": tcs.brut(message(ORDINAIRE))[:-1]
    + b',"prompt":'
    + json.dumps(DEMANDE).encode()
    + b"}",
    "enorme": tcs.brut(message(DEMANDE, cwd="/" + "a" * cc.TAILLE_MAX_ENTREE)),
    "message_enorme": tcs.brut(
        message("mode confidentiel. " + "a" * cc.TAILLE_MAX_ENTREE)
    ),
    "imbriquee": b"[" * 200_000,
}


@pytest.mark.parametrize("cas", INVALIDES)
def test_une_entree_invalide_ou_enorme_ne_rend_rien(lieux, tmp_path, cas):
    assert rendue(soumettre(lieux, INVALIDES[cas])) is None
    assert lancer(lieux, tmp_path, INVALIDES[cas]) is None
    assert tcs.octets_journal(lieux) == b""


@pytest.mark.parametrize("portee", ANNONCES)
def test_une_demande_en_tete_d_un_message_a_la_borne_est_prise(lieux, tmp_path, portee):
    entree, annonces = ANNONCES[portee]
    vide = len(tcs.brut(entree(lieux, "mode confidentiel. ")))
    long = entree(lieux, "mode confidentiel. " + "a" * (cc.TAILLE_MAX_ENTREE - vide))
    assert len(tcs.brut(long)) == cc.TAILLE_MAX_ENTREE
    assert lancer_patient(lieux, tmp_path, long) == annonces["confidentiel"]


@pytest.mark.parametrize("cas", tcs.APPELANTS_AUTRES)
@pytest.mark.parametrize("prompt", [DEMANDE, APPROCHANTE], ids=["demande", "proche"])
def test_hors_du_fil_principal_de_sophia_rien(lieux, cas, prompt):
    issue = soumettre(lieux, message(prompt, **tcs.APPELANTS_AUTRES[cas]))
    assert rendue(issue) is None
    assert tcs.octets_journal(lieux) == b""


def test_sous_le_profil_du_lecteur_rien(lieux):
    entree = message(DEMANDE, agent_type="lecteur")
    assert rendue(soumettre(lieux, entree, principal="lecteur")) is None
    assert tcs.octets_journal(lieux) == b""


# --- 5. Echeance, pannes, argv, sortie perdue : code 0, muet ---------------------------

RECONNAITRE = ("sophia.demandes", "reconnaitre")


@pytest.mark.parametrize(
    "sortie", ["exception", "zero", "un", "texte", "interruption", "oserror"]
)
def test_une_panne_imprevue_est_muette_et_n_ecrit_rien(lieux, tmp_path, sortie):
    texte = lancer(lieux, tmp_path, message(DEMANDE), point=RECONNAITRE, sortie=sortie)
    assert texte is None
    assert tcs.octets_journal(lieux) == b""


def test_a_l_echeance_rien(lieux, tmp_path):
    debut = time.monotonic()
    texte = lancer(lieux, tmp_path, message(DEMANDE), point=RECONNAITRE, sortie="lent")
    assert texte is None
    assert time.monotonic() - debut < cc.ECHEANCE_S + 6
    assert tcs.octets_journal(lieux) == b""


def test_un_argv_hors_forme_est_muet(lieux, tmp_path):
    complet = argv_message(lieux)
    for argv in (
        complet[:1],
        complet[:5],
        complet[:-1],
        [*complet, "--sorties", str(lieux["sorties"])],
        [*complet, "--memoire", str(lieux["sorties"])],
        [*complet, "--reprise", str(lieux["sorties"])],
        [*complet[:-1], "comptable"],
    ):
        assert lancer(lieux, tmp_path, message(DEMANDE), argv=argv) is None, argv
    assert tcs.octets_journal(lieux) == b""


def test_stdout_ferme_ou_sans_lecteur_code_zero(lieux, tmp_path):
    commande = [
        sys.executable,
        "-I",
        str(tcs._amorce(tmp_path)),
        *("-", "-", "-", "append"),
        *argv_message(lieux),
    ]
    options = {
        "input": tcs.brut(message(DEMANDE)),
        "stderr": subprocess.PIPE,
        "timeout": tcs.DELAI_PROCESSUS,
        "cwd": lieux["execution"],
        "env": tcs._environnement(tmp_path),
    }
    ferme = subprocess.run(
        commande, check=False, preexec_fn=lambda: os.close(1), **options
    )
    assert (ferme.returncode, ferme.stderr) == (0, b"")
    lecture, ecriture = os.pipe()
    os.close(lecture)
    try:
        rompu = subprocess.run(commande, check=False, stdout=ecriture, **options)
    finally:
        os.close(ecriture)
    assert (rompu.returncode, rompu.stderr) == (0, b"")


# --- 6. V3 : la demande s'ecrit aussi au nom de chaque copie vivante ----------------------
#
# Le contrat (registre, serie 4) : la ligne de la session d'abord ; une ligne par copie
# presente, meme demande et meme instant ; 16 copies et 1,8 s au plus ; en echec ou trop
# long, au moins la ligne de la session, et l'annonce ne promet que cette conversation.

ORIGINE = tcs.SESSION_ID
COPIES = [f"{n:08x}-0000-4000-8000-0000000000c0" for n in range(1, 40)]


def copie(lieux, session, source=ORIGINE, **kw):
    """Une copie (`/branch`) de `source`, elle-meme posee par `nommee`."""
    brut = (projet(lieux) / f"{source}.jsonl").read_bytes()
    return poser(projet(lieux), session, copier(brut, session, **kw))


def marquees(lieux):
    return [(x["session"], x["mode"]) for x in tcs.lignes_journal(lieux)]


@pytest.mark.parametrize("mode", DEMANDES)
def test_v3_une_ligne_par_copie_vivante_la_session_d_abord(lieux, mode):
    entree = nommee(lieux, DEMANDES[mode], session=COPIES[1])
    copie(lieux, COPIES[2], COPIES[1])
    copie(lieux, COPIES[0], COPIES[2], nommee="derived-from")
    copie(lieux, COPIES[3], COPIES[1], nommee=None)
    # Ni une conversation sans rapport, ni une copie que le moteur a deja retiree.
    poser(projet(lieux), COPIES[5], contenu(COPIES[5], BASE))
    copie(lieux, COPIES[6], COPIES[1]).unlink()
    # Ni ce dont le nom n'est pas un identifiant de session, copie ou non.
    source = (projet(lieux) / f"{COPIES[1]}.jsonl").read_bytes()
    for nom in ("notes", COPIES[7].upper(), f"{COPIES[8]}.bak", "../ailleurs"):
        poser(projet(lieux), nom, copier(source, COPIES[7]))

    assert rendue(soumettre(lieux, entree)) == cc.ANNONCES_DEMANDE[mode]
    assert marquees(lieux)[0] == (COPIES[1], mode)
    assert sorted(marquees(lieux)[1:]) == [(COPIES[n], mode) for n in (0, 2, 3)]
    # Tout le reste est commun : c'est a cela qu'une ligne se reconnait d'un autre membre.
    propres = ("session", "prec")
    formes = [
        {k: v for k, v in x.items() if k not in propres}
        for x in tcs.lignes_journal(lieux)
    ]
    assert all(forme == formes[0] for forme in formes)


def test_v3_la_ligne_de_la_session_precede_toute_lecture(lieux, ouvertures):
    entree = nommee(lieux, DEMANDES["confidentiel"])
    copie(lieux, COPIES[0])
    ouvertures.clear()
    soumettre(lieux, entree)
    premiere = min(ouvertures.index(c) for c in journal_vu(ouvertures, lieux))
    assert premiere < ouvertures.index(str(projet(lieux)))


@pytest.mark.parametrize(
    ("copies", "annonces"),
    [(16, cc.ANNONCES_DEMANDE), (17, cc.ANNONCES_DEMANDE_SEULE)],
)
def test_v3_seize_copies_au_plus_au_dela_l_annonce_ne_les_promet_pas(
    lieux, copies, annonces
):
    entree = nommee(lieux, DEMANDES["oubli"])
    for session in COPIES[:copies]:
        copie(lieux, session)
    assert rendue(soumettre(lieux, entree)) == annonces["oubli"]
    lignes = marquees(lieux)
    assert lignes[0] == (ORIGINE, "oubli")
    assert len(lignes) == len(set(lignes)) == 1 + 16
    assert {s for s, _ in lignes[1:]} <= set(COPIES[:copies])


def _autre_nom(lieux, entree):
    return entree | {"transcript_path": str(copie(lieux, COPIES[0]))}


def _lien_du_repertoire(lieux, entree):
    lien = projet(lieux).with_name("lien")
    lien.symlink_to(projet(lieux))
    return entree | {"transcript_path": str(lien / f"{ORIGINE}.jsonl")}


def _ouvert_aux_tiers(lieux, entree):
    projet(lieux).chmod(0o777)
    return entree


def _tiers_illisible(lieux, entree):
    poser(projet(lieux), COPIES[1], b"x", mode=0o644)
    return entree


def _pas_encore_ecrite(lieux, entree):
    (projet(lieux) / f"{ORIGINE}.jsonl").unlink()
    return entree


NON_VERIFIEES = {
    "sans_chemin": lambda _, e: {k: v for k, v in e.items() if k != "transcript_path"},
    "chemin_nul": lambda _, e: e | {"transcript_path": None},
    "chemin_liste": lambda _, e: e | {"transcript_path": [e["transcript_path"]]},
    "relatif": lambda _, e: e | {"transcript_path": f"{ORIGINE}.jsonl"},
    "zero": lambda _, e: e | {"transcript_path": f"/a\0/{ORIGINE}.jsonl"},
    "repertoire_absent": lambda _, e: e | {"transcript_path": f"/xx/{ORIGINE}.jsonl"},
    "autre_nom": _autre_nom,
    "lien_du_repertoire": _lien_du_repertoire,
    "ouvert_aux_tiers": _ouvert_aux_tiers,
    "tiers_illisible": _tiers_illisible,
    "pas_encore_ecrite": _pas_encore_ecrite,
}


@pytest.mark.parametrize("cas", NON_VERIFIEES)
def test_v3_copies_non_verifiees_la_demande_est_prise_et_ne_promet_qu_elle(lieux, cas):
    entree = nommee(lieux, DEMANDES["confidentiel"])
    entree = NON_VERIFIEES[cas](lieux, entree)
    texte = rendue(soumettre(lieux, entree))
    assert texte == cc.ANNONCES_DEMANDE_SEULE["confidentiel"]
    assert marquees(lieux)[0] == (ORIGINE, "confidentiel")


@pytest.fixture
def horloge(monkeypatch):
    """L'horloge du crochet et de la lecture des copies, que le banc avance a la main ; les
    vraies bornes. `lignes` : (instant, attente) de chaque ligne demandee au journal."""
    for nom, valeur in BORNES.items():
        monkeypatch.setattr(cc, nom, valeur)
    etat = SimpleNamespace(maintenant=1000.0, lignes=[], durees=[])

    def monotonic():
        return etat.maintenant

    for module in (cc, mod_transcription):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=monotonic))
    vraie = cc.ecrire

    def ecrire(*a, attente, **k):
        etat.lignes.append((etat.maintenant - 1000.0, attente))
        vraie(*a, attente=600.0, **k)
        etat.maintenant += etat.durees.pop(0) if etat.durees else 0.0

    monkeypatch.setattr(cc, "ecrire", ecrire)
    return etat


@pytest.mark.parametrize(
    ("durees", "lignes", "annonces"),
    [
        ([], 5, cc.ANNONCES_DEMANDE),
        # La premiere ligne prend toute son attente : il reste de quoi lire les copies.
        ([1.0], 5, cc.ANNONCES_DEMANDE),
        # Passe la fin de la lecture, aucune transcription n'est lue.
        ([1.6], 1, cc.ANNONCES_DEMANDE_SEULE),
        # Les lignes s'arretent a la leur : ce qui est ecrit reste ecrit.
        ([1.0, 0.5, 0.4], 3, cc.ANNONCES_DEMANDE_SEULE),
    ],
    ids=["rapide", "premiere_lente", "lecture_trop_tard", "lignes_trop_tard"],
)
def test_v3_le_temps_est_borne_et_ce_qui_manque_ne_se_promet_pas(
    lieux, horloge, durees, lignes, annonces
):
    entree = nommee(lieux, DEMANDES["confidentiel"])
    for session in COPIES[:4]:
        copie(lieux, session)
    horloge.durees = list(durees)
    assert rendue(soumettre(lieux, entree)) == annonces["confidentiel"]
    assert len(horloge.lignes) == len(marquees(lieux)) == lignes
    assert marquees(lieux)[0] == (ORIGINE, "confidentiel")
    # Aucune attente du verrou ne peut mener a l'echeance, qui rendrait le crochet muet.
    assert all(t + attente < cc.ECHEANCE_S for t, attente in horloge.lignes)


def test_v3_une_ligne_de_copie_refusee_arrete_et_ne_se_promet_pas(lieux, monkeypatch):
    entree = nommee(lieux, DEMANDES["oubli"])
    for session in COPIES[:4]:
        copie(lieux, session)
    vraie, essais = cc.ecrire, []

    def ecrire(journal, ligne, **k):
        essais.append(ligne.session)
        if len(essais) == 3:
            raise OSError("panne")
        return vraie(journal, ligne, **k)

    monkeypatch.setattr(cc, "ecrire", ecrire)
    assert rendue(soumettre(lieux, entree)) == cc.ANNONCES_DEMANDE_SEULE["oubli"]
    assert [s for s, _ in marquees(lieux)] == essais[:2]
    assert essais[0] == ORIGINE and len(essais) == 3


@pytest.mark.parametrize(
    ("alarme", "lignes"), [("0", 1), ("2", 1), ("3", 2)], ids=["lecture", "2e", "3e"]
)
def test_v3_l_alarme_apres_la_premiere_ligne_laisse_dire_la_demande(
    lieux, tmp_path, alarme, lignes
):
    entree = nommee(lieux, DEMANDES["oubli"])
    for session in COPIES[:3]:
        copie(lieux, session)
    texte = lancer_patient(lieux, tmp_path, entree, alarme)
    assert texte == cc.ANNONCES_DEMANDE_SEULE["oubli"]
    assert marquees(lieux)[0] == (ORIGINE, "oubli")
    assert len(marquees(lieux)) == lignes


def test_v3_l_alarme_avant_la_premiere_ligne_reste_muette(lieux, tmp_path):
    entree = nommee(lieux, DEMANDES["oubli"])
    assert lancer_patient(lieux, tmp_path, entree, "1") is None
    assert tcs.octets_journal(lieux) == b""
