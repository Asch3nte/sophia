"""Permis `Read` de la boite d'entree : contrat V0-2b1 C1 et amendement C1bis.

Chaque refus s'obtient par **un seul** ecart a un document conforme (`_deposer`,
celui des temoins) : sans cela, un refus pourrait venir d'un autre controle que celui
que le banc nomme. Les memes cas passent par la politique (`decider`) et par le
crochet de bout en bout (`traiter`), dont le journal ne doit porter ni chemin ni nom.

Depuis V0-2b2b SL2b, le Lecteur est le fil principal de sa propre session (principal
attendu « lecteur », argument `--principal` du crochet) : ces regles, inchangees, se
prouvent sur les definitions reelles, dans cette session, et par `main` en
sous-processus (lecture reelle des definitions, comme le moteur).
"""

import hashlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from sophia import politique
from sophia.agents import AGENT_PRINCIPAL, NOM_RESUMEUR, Droit, charger_agents
from sophia.crochet_claude_code import Issue, traiter
from sophia.document import NOM_DOCUMENT
from sophia.journal import FICHIER, FS_APPEND_FL, verifier_chaine
from sophia.politique import Appelant, LireDocument, Motif, Verdict, decider

AGENTS = charger_agents()
LECTEUR = Appelant("lecteur", True)  # le fil principal de la session du Lecteur
MIO = 1024 * 1024
TAILLE_MAX = 10 * MIO  # decision de la personne du 2026-11-09, recopiee, pas importee
# C1 : « motif existant ou nouveau, ferme ». Les deux motifs de la boite.
MOTIFS_BOITE = {Motif.HORS_BOITE, Motif.DOCUMENT_INVALIDE}
DELAI_BLOCAGE = 5
DELAI_PROCESSUS = 20

PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
CONTENUS = {
    "pdf": PDF,
    "png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
    "jpg": b"\xff\xd8\xff\xe0\x00\x10JFIF\x00",
    "txt": "relevé de compte\n".encode(),
}


def _hex(contenu):
    return hashlib.sha256(contenu).hexdigest()


def _nom(contenu, extension):
    return f"{_hex(contenu)}.{extension}"


def _deposer(repertoire, contenu=PDF, extension="pdf", nom=None):
    """Un document conforme : nom `<sha256>.<ext>`, regulier, lien unique, 0400."""
    chemin = repertoire / (nom or _nom(contenu, extension))
    chemin.write_bytes(contenu)
    chemin.chmod(0o400)
    return chemin


@pytest.fixture
def lieux(tmp_path, journal_prive):
    execution = tmp_path / "execution"
    boite = execution / "boite_entree"
    boite.mkdir(parents=True, mode=0o700)
    dehors = tmp_path / "dehors"
    dehors.mkdir()
    journal = tmp_path / "journal"
    journal.mkdir(mode=0o700)
    journal_prive(journal)
    return SimpleNamespace(
        execution=execution, boite=boite, dehors=dehors, journal=journal
    )


# --- Les cas : chacun un seul ecart au document conforme ----------------------------
#
# Chaque fabrique rend le `file_path` demande (chaine). Ceux que `Path` normalise
# (`//`, `/./`, barre finale) ne peuvent atteindre la politique que deja normalises :
# ils sont au crochet seul (C1bis).


def _lien_fichier_interne(l, mp):
    cible = _deposer(l.boite)
    # Nom conforme, empreinte juste (meme contenu) : seul ecart, c'est un lien.
    lien = l.boite / _nom(PDF, "txt")
    lien.symlink_to(cible)
    return str(lien)


def _lien_fichier_externe(l, mp):
    cible = _deposer(l.dehors)
    lien = l.boite / cible.name
    lien.symlink_to(cible)
    return str(lien)


def _lien_repertoire_interne(l, mp):
    document = _deposer(l.boite)
    (l.boite / "rep").symlink_to(l.boite)
    return f"{l.boite}/rep/{document.name}"


def _lien_repertoire_externe(l, mp):
    document = _deposer(l.dehors)
    (l.boite / "rep").symlink_to(l.dehors)
    return f"{l.boite}/rep/{document.name}"


def _sous_repertoire(l, mp):
    (l.boite / "sous").mkdir(mode=0o700)
    return str(_deposer(l.boite / "sous"))


def _point_point(l, mp):
    document = _deposer(l.boite)
    (l.boite / "sous").mkdir(mode=0o700)
    return f"{l.boite}/sous/../{document.name}"


def _relatif(l, mp):
    document = _deposer(l.boite)
    mp.chdir(l.boite)
    return document.name


def _nom_force(nom):
    def fabrique(l, mp):
        return str(_deposer(l.boite, nom=nom))

    return fabrique


def _absent(l, mp):
    return str(l.boite / _nom(PDF, "pdf"))


def _nlink_2(l, mp):
    document = _deposer(l.boite)
    os.link(document, l.dehors / "second_lien")
    return str(document)


def _trop_grand(l, mp):
    return str(_deposer(l.boite, b"a" * (TAILLE_MAX + 1), "txt"))


def _altere(l, mp, *, rendre_lecture_seule=True):
    document = _deposer(l.boite)
    document.chmod(0o600)
    document.write_bytes(PDF.replace(b"1.7", b"1.8"))
    if rendre_lecture_seule:
        document.chmod(0o400)
    return str(document)


def _altere_inscriptible(l, mp):
    return _altere(l, mp, rendre_lecture_seule=False)


def _altere_apres_le_premier_bloc(l, mp):
    # Une empreinte calculee sur le seul premier bloc (1 Mio) ne le verrait pas.
    contenu = b"a" * (MIO + 10)
    document = _deposer(l.boite, contenu, "txt")
    document.chmod(0o600)
    document.write_bytes(contenu[:-1] + b"b")
    document.chmod(0o400)
    return str(document)


H = _hex(PDF)
CAS_REFUS = {
    "lien_fichier_interne": _lien_fichier_interne,
    "lien_fichier_externe": _lien_fichier_externe,
    "lien_repertoire_interne": _lien_repertoire_interne,
    "lien_repertoire_externe": _lien_repertoire_externe,
    "sous_repertoire": _sous_repertoire,
    "point_point": _point_point,
    "relatif": _relatif,
    "hex_majuscule": _nom_force(H.upper() + ".pdf"),
    "hex_63": _nom_force(H[:63] + ".pdf"),
    "hex_65": _nom_force(H + "0.pdf"),
    "extension_hors_liste": _nom_force(H + ".gif"),
    "extension_jpeg": _nom_force(H + ".jpeg"),
    "extension_majuscule": _nom_force(H + ".PDF"),
    "double_extension": _nom_force(H + ".pdf.pdf"),
    "sans_extension": _nom_force(H),
    "saut_de_ligne_final": _nom_force(H + ".pdf\n"),
    "absent": _absent,
    "nlink_2": _nlink_2,
    "taille_max_plus_un": _trop_grand,
    "contenu_altere": _altere,
    "contenu_altere_inscriptible": _altere_inscriptible,
    "altere_apres_le_premier_bloc": _altere_apres_le_premier_bloc,
}


def _temoin(extension, contenu):
    def fabrique(l, mp):
        return str(_deposer(l.boite, contenu, extension))

    return fabrique


TEMOINS = {
    **{
        extension: _temoin(extension, contenu)
        for extension, contenu in CONTENUS.items()
    },
    "taille_max_pile": _temoin("txt", b"a" * TAILLE_MAX),
}


# Depuis SL4b2a, la session ne lit que le document qu'elle traite : chaque banc le
# nomme. Par defaut, celui que `chemin` designe ; si ce nom n'est pas conforme (cas de
# refus de nom), un nom conforme quelconque, pour que le refus attendu reste celui de
# la boite (`_sous_boite` precede la comparaison du nom).
NOM_PAR_DEFAUT = H + ".pdf"


def _document_de(chemin):
    nom = Path(chemin).name
    return nom if NOM_DOCUMENT.fullmatch(nom) else NOM_PAR_DEFAUT


def _decider(
    l,
    chemin,
    appelant=LECTEUR,
    agents=AGENTS,
    principal="lecteur",
    document=...,
):
    return decider(
        appelant,
        LireDocument(Path(chemin)),
        agents=agents,
        boite=l.boite,
        principal=principal,
        document=_document_de(chemin) if document is ... else document,
    )


def _refuse_boite(decision):
    assert decision.verdict is Verdict.REFUSE, decision
    assert decision.motif in MOTIFS_BOITE, decision


# --- Politique -----------------------------------------------------------------------


@pytest.mark.parametrize("cas", TEMOINS)
def test_politique_permet_un_document_conforme(lieux, monkeypatch, cas):
    chemin = TEMOINS[cas](lieux, monkeypatch)
    assert _decider(lieux, chemin).verdict is Verdict.PERMIS


@pytest.mark.parametrize("cas", CAS_REFUS)
def test_politique_refuse_un_seul_ecart(lieux, monkeypatch, cas):
    chemin = CAS_REFUS[cas](lieux, monkeypatch)
    _refuse_boite(_decider(lieux, chemin))


def test_un_document_conforme_sans_le_droit_est_refuse(lieux):
    chemin = _deposer(lieux.boite)
    # Le resumeur est hors profil : aucun principal ne lui delegue, il n'est donc pas
    # un appelant connu (banc suivant), et ne peut pas atteindre le refus au droit.
    sans_droit = [
        a
        for a in AGENTS
        if Droit.LIRE_DOCUMENTS not in a.droits and a.nom != NOM_RESUMEUR
    ]
    assert sans_droit
    for agent in sans_droit:
        # Chacun dans la session sophia, ou il est reconnu : le refus tient au droit.
        appelant = Appelant(agent.nom, agent.nom == AGENT_PRINCIPAL)
        d = _decider(lieux, chemin, appelant, AGENTS, "sophia")
        assert (d.verdict, d.motif) == (Verdict.REFUSE, Motif.DROIT_ABSENT), agent.nom


def test_le_resumeur_hors_profil_est_refuse_comme_appelant_inconnu(lieux):
    chemin = _deposer(lieux.boite)
    assert NOM_RESUMEUR in {a.nom for a in AGENTS}
    for principal in (True, False):
        d = _decider(lieux, chemin, Appelant(NOM_RESUMEUR, principal), AGENTS, "sophia")
        assert (d.verdict, d.motif) == (Verdict.REFUSE, Motif.APPELANT_INCONNU), (
            principal
        )


def _sans_blocage(fonction, fifo):
    """Rend `fonction()`, ou echoue si elle reste bloquee (ouverture d'un FIFO)."""
    resultat = []
    fil = threading.Thread(target=lambda: resultat.append(fonction()), daemon=True)
    fil.start()
    fil.join(DELAI_BLOCAGE)
    if fil.is_alive():
        # Un lecteur bloque dans open() : un ecrivain le libere.
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        fil.join(DELAI_BLOCAGE)
        pytest.fail("la decision bloque sur un FIFO de la boite")
    return resultat[0]


def test_politique_refuse_un_fifo_sans_bloquer(lieux):
    fifo = lieux.boite / _nom(b"", "txt")
    os.mkfifo(fifo, 0o600)
    _refuse_boite(_sans_blocage(lambda: _decider(lieux, fifo), fifo))


def test_politique_refuse_un_echange_entre_stat_et_ouverture(lieux, monkeypatch):
    # Meme nom, meme contenu, meme mode : seul l'inode change entre la decision
    # sur le chemin et l'ouverture du descripteur.
    document = _deposer(lieux.boite)
    ouvrir = os.open
    echanges = []

    def ouvrir_apres_echange(chemin, *args, **kw):
        if os.fspath(chemin) == str(document) and not echanges:
            jumeau = _deposer(lieux.boite, nom=".jumeau")
            os.rename(jumeau, document)
            echanges.append(True)
        return ouvrir(chemin, *args, **kw)

    monkeypatch.setattr(politique.os, "open", ouvrir_apres_echange)
    d = _decider(lieux, document)
    assert echanges, "la politique n'a pas ouvert le document"
    _refuse_boite(d)


def test_le_banc_d_echange_permet_sans_echange(lieux, monkeypatch):
    # Temoin du banc precedent : l'enveloppe d'os.open seule ne fait pas refuser.
    document = _deposer(lieux.boite)
    ouvrir = os.open
    monkeypatch.setattr(politique.os, "open", lambda *a, **kw: ouvrir(*a, **kw))
    assert _decider(lieux, document).verdict is Verdict.PERMIS


@pytest.mark.parametrize("erreur", [OSError(5, "EIO"), ValueError("x")])
def test_politique_refuse_si_le_hachage_echoue(lieux, monkeypatch, erreur):
    document = _deposer(lieux.boite)

    def echoue(*_, **__):
        raise erreur

    monkeypatch.setattr(politique, "empreinte_descripteur", echoue)
    _refuse_boite(_decider(lieux, document))


# --- Crochet de bout en bout ---------------------------------------------------------


def _avec_append(descripteur):
    return FS_APPEND_FL


def _lire(chemin):
    return {
        "session_id": "5e5510e0-0000-4000-8000-000000000001",
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": "/tmp",
        "permission_mode": "dontAsk",
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": chemin},
        "tool_use_id": "toolu_01ABC",
        "agent_type": "lecteur",
    }


def _traiter(l, chemin, principal="lecteur", document=...):
    if document is ...:
        document = _document_de(chemin) if principal == "lecteur" else None
    return traiter(
        "PreToolUse",
        json.dumps(_lire(chemin)).encode(),
        execution=l.execution,
        journal=l.journal,
        principal=principal,
        document=document,
        agents=None,
        lire_attributs=_avec_append,
    )


def _sans_trace(l, chemin):
    """Ni le chemin, ni le nom, ni l'empreinte du nom, ni la boite au journal."""
    texte = (l.journal / FICHIER).read_bytes()
    assert texte, "le crochet n'a rien journalise"
    nom = chemin.rstrip("/").rsplit("/", 1)[-1]
    fragments = {chemin, nom, nom[:64], str(l.boite), "boite_entree", H}
    for fragment in fragments:
        assert fragment.encode() not in texte, fragment


def _refuse(issue):
    assert isinstance(issue, Issue)
    assert issue.code == 2, issue
    assert issue.stdout == ""
    assert issue.stderr.startswith("sophia: refus")


@pytest.mark.parametrize("cas", TEMOINS)
def test_crochet_permet_un_document_conforme_sans_trace(lieux, monkeypatch, cas):
    chemin = TEMOINS[cas](lieux, monkeypatch)
    assert _traiter(lieux, chemin) == Issue(0, "", "")
    _sans_trace(lieux, chemin)


@pytest.mark.parametrize("cas", CAS_REFUS)
def test_crochet_refuse_un_seul_ecart_sans_trace(lieux, monkeypatch, cas):
    chemin = CAS_REFUS[cas](lieux, monkeypatch)
    _refuse(_traiter(lieux, chemin))
    _sans_trace(lieux, chemin)


# C1bis : ce que `Path` normaliserait n'atteint pas la politique ; le crochet refuse.
NON_NORMAUX = {
    "double_barre_interne": lambda b, n: f"{b}//{n}",
    "double_barre_initiale": lambda b, n: f"/{b}/{n}",
    "point_interne": lambda b, n: f"{b}/./{n}",
    "point_final": lambda b, n: f"{b}/{n}/.",
    "barre_finale": lambda b, n: f"{b}/{n}/",
}


@pytest.mark.parametrize("cas", NON_NORMAUX)
def test_crochet_refuse_un_chemin_non_normal_vers_un_document_conforme(lieux, cas):
    document = _deposer(lieux.boite)
    chemin = NON_NORMAUX[cas](str(lieux.boite), document.name)
    _refuse(_traiter(lieux, chemin))
    _sans_trace(lieux, chemin)
    # Temoin : le meme document, demande sous sa forme normale, est permis.
    assert _traiter(lieux, str(document)) == Issue(0, "", "")


def test_crochet_refuse_un_fifo_sans_bloquer(lieux):
    fifo = lieux.boite / _nom(b"", "txt")
    os.mkfifo(fifo, 0o600)
    _refuse(_sans_blocage(lambda: _traiter(lieux, str(fifo)), fifo))
    _sans_trace(lieux, str(fifo))


@pytest.mark.parametrize(
    "erreur", [OSError, ValueError, MemoryError, RuntimeError, RecursionError]
)
def test_crochet_refuse_toute_exception_du_hachage(lieux, monkeypatch, erreur):
    document = _deposer(lieux.boite)

    def echoue(*_, **__):
        raise erreur("TEMOIN")

    monkeypatch.setattr(politique, "empreinte_descripteur", echoue)
    issue = _traiter(lieux, str(document))
    _refuse(issue)
    assert "TEMOIN" not in issue.stderr


# --- Echeance pendant le hachage -----------------------------------------------------
#
# Deterministe : l'empreinte est remplacee par une fonction qui dort plus longtemps
# que l'echeance reduite, puis rend l'empreinte juste. Sans echeance, l'appel serait
# permis ; avec elle, il doit etre refuse `echeance`.
AMORCE_ECHEANCE = """
import sys
import time

import sophia.crochet_claude_code as cc
import sophia.politique as pol
from sophia.journal import FS_APPEND_FL

reelle = pol.empreinte_descripteur


def lente(descripteur, maximum):
    time.sleep(float(sys.argv[2]))
    return reelle(descripteur, maximum)


pol.empreinte_descripteur = lente
cc.ECHEANCE_S = float(sys.argv[1])
sys.exit(cc.main(sys.argv[3:], lire_attributs=lambda descripteur: FS_APPEND_FL))
"""


def _lancer_echeance(l, tmp_path, chemin, echeance, sommeil):
    amorce = tmp_path / "amorce_echeance.py"
    amorce.write_text(AMORCE_ECHEANCE)
    commande = [
        sys.executable,
        "-I",
        str(amorce),
        str(echeance),
        str(sommeil),
        "PreToolUse",
        "--execution",
        str(l.execution),
        "--journal",
        str(l.journal),
        "--principal",
        "lecteur",
        "--document",
        _document_de(chemin),
    ]
    return subprocess.run(
        commande,
        input=json.dumps(_lire(chemin)).encode(),
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        cwd=tmp_path,
        env={"PATH": "/nonexistent", "HOME": str(tmp_path), "LANG": "C.UTF-8"},
        check=False,
    )


def test_echeance_pendant_le_hachage_refuse_echeance(lieux, tmp_path):
    document = _deposer(lieux.boite)
    fini = _lancer_echeance(lieux, tmp_path, str(document), 0.3, 3)
    assert (fini.returncode, fini.stdout) == (2, b""), fini
    assert fini.stderr == b"sophia: refus echeance\n"


def test_le_banc_d_echeance_permet_sans_echeance(lieux, tmp_path):
    # Temoin : la meme amorce, echeance plus longue que le sommeil, permet.
    document = _deposer(lieux.boite)
    fini = _lancer_echeance(lieux, tmp_path, str(document), 5, 0.1)
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b""), fini


# --- Dette SL1 levee (contrat SL2 point 5) : les memes regles par `main` ------------
#
# Le crochet tel que le moteur le lance (`python -I`), definitions reelles chargees par
# lui-meme (`charger_agents`, rien d'injecte), principal par `--principal`. Seule la
# lecture de l'attribut ajout seul est remplacee (root seul le pose) : « ajout » le
# donne a tout fichier ouvert, « sans » a aucun.
AMORCE_MAIN = """
import sys

import sophia.crochet_claude_code as cc
from sophia.journal import FS_APPEND_FL

ajout = sys.argv[1] == "ajout"
sys.exit(cc.main(sys.argv[2:], lire_attributs=lambda d: FS_APPEND_FL if ajout else 0))
"""


def _main(l, tmp_path, chemin, principal, attribut="ajout", document=...):
    if document is ...:
        document = _document_de(chemin) if principal == "lecteur" else None
    amorce = tmp_path / "amorce_main.py"
    amorce.write_text(AMORCE_MAIN)
    commande = [
        sys.executable,
        "-I",
        str(amorce),
        attribut,
        "PreToolUse",
        "--execution",
        str(l.execution),
        "--journal",
        str(l.journal),
        "--principal",
        principal,
        *(() if document is None else ("--document", document)),
    ]
    return subprocess.run(
        commande,
        input=json.dumps(_lire(chemin)).encode(),
        capture_output=True,
        timeout=DELAI_PROCESSUS,
        # Le repertoire courant du banc (`_relatif` le place dans la boite).
        cwd=Path.cwd(),
        env={"PATH": "/nonexistent", "HOME": str(tmp_path), "LANG": "C.UTF-8"},
        check=False,
    )


def _lignes(l):
    fichier = l.journal / FICHIER
    if not fichier.exists():
        return []
    assert verifier_chaine(fichier) == len(fichier.read_bytes().splitlines())
    return [json.loads(ligne) for ligne in fichier.read_bytes().splitlines()]


@pytest.mark.parametrize("cas", TEMOINS)
def test_main_le_principal_lecteur_lit_un_document_conforme(
    lieux, tmp_path, monkeypatch, cas
):
    chemin = TEMOINS[cas](lieux, monkeypatch)
    fini = _main(lieux, tmp_path, chemin, "lecteur")
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b""), fini
    (ligne,) = _lignes(lieux)
    assert (
        ligne["v"],
        ligne["principal"],
        ligne["appelant"],
        ligne["classe"],
        ligne["verdict"],
        ligne["erreur"],
    ) == (3, "lecteur", "principal", "lecture", "permis", "-")
    _sans_trace(lieux, chemin)


@pytest.mark.parametrize("cas", TEMOINS)
def test_main_les_memes_octets_en_session_sophia_sont_un_appelant_inconnu(
    lieux, tmp_path, monkeypatch, cas
):
    # Contrat SL2 points 2 et 5 : seul le principal attendu change.
    chemin = TEMOINS[cas](lieux, monkeypatch)
    fini = _main(lieux, tmp_path, chemin, "sophia")
    assert (fini.returncode, fini.stdout) == (2, b""), fini
    assert fini.stderr == b"sophia: refus appelant_inconnu\n"
    (ligne,) = _lignes(lieux)
    assert (ligne["principal"], ligne["verdict"], ligne["motif"]) == (
        "sophia",
        "refuse",
        "appelant_inconnu",
    )
    _sans_trace(lieux, chemin)


@pytest.mark.parametrize("cas", CAS_REFUS)
def test_main_refuse_un_seul_ecart_au_principal_lecteur(
    lieux, tmp_path, monkeypatch, cas
):
    chemin = CAS_REFUS[cas](lieux, monkeypatch)
    fini = _main(lieux, tmp_path, chemin, "lecteur")
    assert (fini.returncode, fini.stdout) == (2, b""), fini
    motif = fini.stderr.decode().removeprefix("sophia: refus ").rstrip("\n")
    assert motif in MOTIFS_BOITE, fini.stderr
    (ligne,) = _lignes(lieux)
    assert (ligne["principal"], ligne["verdict"], ligne["motif"]) == (
        "lecteur",
        "refuse",
        motif,
    )
    _sans_trace(lieux, chemin)


def test_main_sans_ligne_au_journal_le_principal_lecteur_ne_lit_pas(lieux, tmp_path):
    """La ligne s'ecrit avant le permis : journal refuse (pas d'ajout seul), le meme
    document conforme est refuse, et aucune ligne « permis » n'existe."""
    chemin = str(_deposer(lieux.boite))
    fini = _main(lieux, tmp_path, chemin, "lecteur", attribut="sans")
    assert (fini.returncode, fini.stdout) == (2, b""), fini
    assert fini.stderr == b"sophia: refus journal_indisponible\n"
    assert all(ligne["verdict"] != "permis" for ligne in _lignes(lieux))
    # Temoin : le meme appel, journal en ajout seul, est permis.
    assert _main(lieux, tmp_path, chemin, "lecteur").returncode == 0


# --- SL4b2a : la session ne lit que le document qu'elle traite -----------------------
#
# L'ordre est fige par le contrat : droit, `_sous_boite`, PUIS le nom, PUIS l'empreinte.
# Un autre document de la boite, meme au contenu altere, est donc `autre_document` :
# il n'est pas ouvert, et son alteration n'est pas jugee.


def _autre_document_altere(l):
    attendu = _deposer(l.boite, b"attendu", "txt")
    autre = _altere(l, None)  # contenu altere, nom conforme (empreinte fausse)
    assert Path(autre).name != attendu.name
    return attendu, Path(autre)


def test_un_autre_document_altere_est_autre_document_et_non_document_invalide(lieux):
    attendu, autre = _autre_document_altere(lieux)
    d = _decider(lieux, autre, document=attendu.name)
    assert (d.verdict, d.motif) == (Verdict.REFUSE, Motif.AUTRE_DOCUMENT), d
    # Temoin : le meme document altere, une fois designe comme le traite, est invalide.
    d = _decider(lieux, autre, document=autre.name)
    assert (d.verdict, d.motif) == (Verdict.REFUSE, Motif.DOCUMENT_INVALIDE), d


def test_le_crochet_refuse_un_autre_document_altere_en_autre_document(lieux):
    attendu, autre = _autre_document_altere(lieux)
    issue = _traiter(lieux, str(autre), document=attendu.name)
    assert issue == Issue(2, "", "sophia: refus autre_document")
    (ligne,) = _lignes(lieux)
    assert (ligne["principal"], ligne["verdict"], ligne["motif"]) == (
        "lecteur",
        "refuse",
        "autre_document",
    )
    _sans_trace(lieux, str(autre))


def test_un_document_conforme_sans_document_nomme_est_refuse(lieux):
    chemin = _deposer(lieux.boite)
    d = _decider(lieux, chemin, document=None)
    assert (d.verdict, d.motif) == (Verdict.REFUSE, Motif.AUTRE_DOCUMENT), d
    issue = _traiter(lieux, str(chemin), document=None)
    assert issue == Issue(2, "", "sophia: refus autre_document")


def test_hors_boite_prime_sur_autre_document(lieux):
    attendu = _deposer(lieux.boite)
    dehors = _deposer(lieux.dehors, b"autre contenu", "txt")
    d = _decider(lieux, dehors, document=attendu.name)
    assert (d.verdict, d.motif) == (Verdict.REFUSE, Motif.HORS_BOITE), d


def test_main_un_autre_document_conforme_est_refuse_au_principal_lecteur(
    lieux, tmp_path
):
    attendu = _deposer(lieux.boite)
    autre = _deposer(lieux.boite, b"autre contenu", "txt")
    fini = _main(lieux, tmp_path, str(autre), "lecteur", document=attendu.name)
    assert (fini.returncode, fini.stdout) == (2, b""), fini
    assert fini.stderr == b"sophia: refus autre_document\n"
    (ligne,) = _lignes(lieux)
    assert ligne["motif"] == "autre_document"
    # Temoin : le document nomme, lui, est permis dans la meme boite.
    assert _main(lieux, tmp_path, str(attendu), "lecteur").returncode == 0
