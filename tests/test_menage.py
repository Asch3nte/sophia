"""Lot M-b2b : `sophia.menage`, l'effacement definitif d'une conversation oubliee.

Contrat : registre `sophia-memoire-auto.md`, « M-b2b : EFFACEMENT » (B1 a B12), « code » et
arbitrages ; `sophia-memoire-auto-contrat-mb.md`, §3.5 et §12. L'effacement est
IRREVERSIBLE : ce qui ne doit PAS partir vient d'abord, et se juge sur l'arborescence
entiere, avant et apres, contenus, modes et inodes compris.

Tout vit sous `tmp_path` (`aide_menage.Monde`) ; `conftest` interdit le reste. Les annonces,
le lanceur et `sophia-oublier` : `test_menage_annonces.py`. La propriete sur des histoires
tirees au hasard : `test_propriete_familles.py`.
"""

import ast
import contextlib
import errno
import fcntl
import inspect
import itertools
import json
import os
import re
import shutil
import socket
import stat
import time
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path

import pytest
from aide_echeance import echeance
from aide_menage import (
    COMPTE,
    DEMANDE,
    DEMANDEE,
    DUES,
    ECHANGES,
    ENCODAGE,
    PARTAGE,
    REPERTOIRES,
    SECRET,
    SECRETS,
    SEUL,
    A,
    B,
    C,
    D,
    Monde,
    arbre,
    deposer,
    ecrire_dues,
    historique,
    lire_dues,
    sans_dues,
)
from test_familles import CONF, OUBLIE, contenu, copier, heure, prolonger, user

from sophia import menage as mod
from sophia import transcription_claude_code as transcriptions
from sophia.demandes import IssueOubli
from sophia.journal import Evenement, JournalAltere, JournalIndisponible

JOURNAL = "journal/journal.jsonl"
HISTORIQUE = "config/history.jsonl"
INSTANT = datetime.fromisoformat(DEMANDEE)
EFFACEE = ((INSTANT, IssueOubli.EFFACEE),)
RESTES = ((INSTANT, IssueOubli.EFFACEE_RESTES),)


@pytest.fixture
def monde(tmp_path):
    return Monde(tmp_path / "monde")


@pytest.fixture(params=[True, False], ids=["un reste", "sans reste"])
def chacun(request, tmp_path):
    """Avec, puis sans, une ligne illisible au nom de `A` : ce qui part est le meme, ce qui
    s'annonce ne l'est pas (S4)."""
    return Monde(tmp_path / "monde", nommee=request.param)


@pytest.fixture
def nu(tmp_path):
    """Sans traces ni historique : pour l'autorisation."""
    return Monde(tmp_path / "monde", traces=False)


def exiger_ecart(avant, apres, *, disparus=(), changes=(JOURNAL,)):
    """`apres` est `avant`, moins `disparus`, exactement ; `changes` se jugent a part."""
    assert set(avant) - set(apres) == set(disparus)
    assert set(apres) <= set(avant), "un fichier est apparu"
    differents = {k for k in apres if apres[k] != avant[k]}
    assert differents <= set(changes)


def exiger_efface(monde, avant):
    """`A` partie en entier, le reste au bit pres, l'historique et le journal reecrits."""
    bilan = monde.menage()
    assert bilan.issues == monde.dite
    apres = monde.arbre()
    exiger_ecart(
        avant, apres, disparus=monde.a_effacer(), changes=(JOURNAL, HISTORIQUE)
    )
    assert monde.historique.read_bytes() == monde.gardees
    # Mode et proprietaire de l'historique gardes ; l'inode, lui, change.
    assert apres[HISTORIQUE][:2] == avant[HISTORIQUE][:2]
    assert apres[JOURNAL][:3] == avant[JOURNAL][:3]
    assert apres[JOURNAL][3].startswith(avant[JOURNAL][3])
    assert monde.oublis() == [A]
    monde.exiger_verrous_libres()


# --- 1. Ce qui n'est PAS efface --------------------------------------------------------------


def test_seule_la_liste_fermee_disparait(chacun):
    exiger_efface(chacun, chacun.arbre())


def test_les_deux_mondes_ont_chacun_leur_annonce(tmp_path):
    """Le banc lui-meme : le reste vient de la seule ligne illisible au nom de `A`."""
    mondes = [Monde(tmp_path / str(n), nommee=n) for n in (True, False)]
    assert [m.menage().issues for m in mondes] == [RESTES, EFFACEE]
    assert mondes[0].a_effacer() == mondes[1].a_effacer()


def test_rien_sans_demande_au_journal(tmp_path):
    """La phrase seule, que le journal a manquee, ecarte la conversation sans l'effacer."""
    monde = Monde(tmp_path / "m")
    deposer(monde.journal / "journal.jsonl", b"")
    avant = monde.arbre()
    assert monde.menage() == mod.Bilan()
    assert monde.arbre() == avant


def voisins_de_nom(session):
    """Des noms proches de `session`, hors de la grammaire stricte de la liste."""
    return [
        session[:-1],
        session + "0",
        "0" + session,
        session.upper(),
        session + ".bak",
        session + "-",
        " " + session,
        session + " ",
        session + "\n",
        session.replace("-", ""),
        "x" + session + "x",
    ]


def test_les_noms_voisins_restent(monde):
    c, p = monde.config, monde.projet
    assert A.upper() != A, "le banc doit eprouver la casse"
    for nom in voisins_de_nom(A):
        for rep in REPERTOIRES:
            deposer(c / rep / nom / "f")
        deposer(c / "debug" / f"{nom}.txt")
        deposer(c / "telemetry" / f"1p_failed_events.{nom}.{C}.json")
        deposer(monde.temporaire / COMPTE / ENCODAGE / nom / "f")
        deposer(p / nom / "f")
        deposer(p / f"{nom}.jsonl")
        deposer(p / f"{nom}.orphaned-1.jsonl")
        deposer(p / f"{nom}.jsonl.superseded-1")
    for nom in (
        f"{A}",
        f"{A}.txt.bak",
        f"{A}.log",
        f"{A}.TXT",
        f"{A}.txt\n",
        f"{A}xtxt",
        "latest",
    ):
        deposer(c / "debug" / nom)
    for nom in (
        f"1p_failed_events.{A}.json",
        f"1p_failed_events.{A}.pas-un-uuid.json",
        f"1p_failed_events.{A}.{C}.json.bak",
        f"1p_failed_events.{A}.{C}.json\n",
        f"1p_failed_events.{C}.{A}.json",
        f"1pxfailed_events.{A}.{C}.json",
        f"2p_failed_events.{A}.{C}.json",
        f"{A}.json",
    ):
        deposer(c / "telemetry" / nom)
    for nom in (
        f"{A}.jsonl.bak",
        f"{A}.jsonl\n",
        f"{A}.JSONL",
        f"{A}.json",
        f"{A}xjsonl",
        f"{A}.orphaned.jsonl",
        f"{A}.orphaned-.jsonl",
        f"{A}.orphaned-1.json",
        f"{A}.orphaned-1 2.jsonl",
        f"{A}.orphaned-1\n.jsonl",
        f"{A}.orphaned-é.jsonl",
        f"{A}.jsonl.superseded-",
        f"{A}.jsonl.superseded",
        f"{A}.jsonl.superseded-1\n",
        f"x{A}.jsonl.superseded-1",
    ):
        deposer(p / nom)
    exiger_illisibles_admises(monde)


def exiger_illisibles_admises(monde):
    """Des noms de session proches sont des transcriptions que `Familles` peut refuser :
    le banc juge alors les noms, l'autorisation donnee."""
    avant = monde.arbre()
    fd = os.stat(monde.transcription())
    with mod._ouvrir_lieux(monde.config, ENCODAGE, monde.temporaire) as lieux:
        assert mod._effacer(lieux, A, fd, lambda: None) is monde.issue
    exiger_ecart(
        avant,
        monde.arbre(),
        disparus=monde.a_effacer() - {os.path.relpath(monde.souvenir(), monde.racine)},
        changes=(HISTORIQUE,),
    )


def test_ce_qui_est_hors_de_la_liste_reste_meme_au_nom_exact(monde):
    """L'identifiant exact, ailleurs que dans la liste fermee."""
    c = monde.config
    for nom in (
        f"todos/{A}.json",
        f"todos/{A}/f",
        f"plans/{A}.md",
        f"shell-snapshots/{A}/f",
        f"statsig/{A}",
        f"sessions/{A}/f",
        f"backups/.claude.json.{A}",
        f"mcp-logs-x/{A}.jsonl",
        f"paste-cache/{A}.txt",
        f"debug/{A}/f",
        f"telemetry/{A}/f",
        f"{A}/f",
        f"{A}.jsonl",
        f"projects/{A}.jsonl",
        f"projects/{A}/f",
        # Le meme identifiant dans un autre projet.
        f"projects/-srv-autre/{A}.jsonl",
        f"projects/-srv-autre/{A}/f",
        f"projects/{ENCODAGE}-bis/{A}.jsonl",
        f"projects/{ENCODAGE}/memory/{A}.md",
        f"projects/{ENCODAGE}/{B}/{A}.jsonl",
        ".claude.json",
        "settings.json",
        "CLAUDE.md",
    ):
        deposer(c / nom, A.encode())
    for nom in (
        f"{COMPTE}/-srv-autre/{A}/f",
        f"{COMPTE}/{A}/f",
        f"claude-{os.geteuid() + 1}/{ENCODAGE}/{A}/f",
        f"claude/{ENCODAGE}/{A}/f",
        f"{ENCODAGE}/{A}/f",
        f"{A}/f",
    ):
        deposer(monde.temporaire / nom)
    deposer(monde.racine / "home" / A / f"{A}.jsonl")
    # Pas de souvenir d'une autre session, ni d'un nom proche.
    deposer(monde.memoire / f"2026-12-27_{A}.json.bak", mode=0o400)
    deposer(monde.memoire / f"{A}.json", mode=0o400)
    exiger_efface(monde, monde.arbre())


LIGNES_GARDEES = {
    "autre session": historique(B, "x"),
    "casse": historique(A.upper()),
    "prefixe": historique(A[:-1]),
    "suffixe": historique(A + "0"),
    "citee dans le texte": historique(B, f'"sessionId": "{A}"'),
    "sans sessionId": json.dumps({"display": A}).encode() + b"\n",
    "sessionId liste": json.dumps({"sessionId": [A]}).encode() + b"\n",
    "imbriquee": json.dumps({"a": {"sessionId": A}}).encode() + b"\n",
    "pas un objet": json.dumps([{"sessionId": A}]).encode() + b"\n",
    "tronquee": historique(A)[:-20] + b"\n",
    "pas utf-8": b'{"sessionId": "' + A.encode() + b'", "display": "\xff"}\n',
    "cle double": f'{{"sessionId": "{B}", "sessionId": "{A}"}}\n'.encode(),
    "vide": b"\n",
    "blancs": b"  \t \n",
    "nul": b"\0" * 40 + b"\n",
}
# Celles que rien ne decode et qui portent l'identifiant entier : gardees ET comptees (S4).
# « tronquee » le coupe : inattribuable, residu ecrit.
COMPTEES = {"pas un objet", "pas utf-8", "cle double"}


@pytest.mark.parametrize("cas", LIGNES_GARDEES)
def test_une_ligne_d_historique_qui_n_est_pas_surement_la_sienne_reste(monde, cas):
    """A l'octet pres, a sa place ; et le collage qu'elle cite avec elle."""
    monde.gardees = historique(B, "avant") + LIGNES_GARDEES[cas] + historique(B)
    deposer(monde.historique, historique(A) + monde.gardees + historique(A), 0o640)
    avant = monde.arbre()
    assert monde.menage().issues == (RESTES if cas in COMPTEES else EFFACEE)
    assert monde.historique.read_bytes() == monde.gardees
    exiger_ecart(
        avant,
        monde.arbre(),
        disparus={x for x in monde.a_effacer() if "paste-cache" not in x},
        changes=(JOURNAL, HISTORIQUE),
    )


@pytest.mark.parametrize("fin", [b"", b"\r\n"], ids=["sans fin de ligne", "crlf"])
def test_la_derniere_ligne_d_un_autre_garde_sa_fin(monde, fin):
    monde.gardees = historique(B).rstrip(b"\n") + fin
    deposer(monde.historique, historique(A) + monde.gardees)
    monde.menage()
    assert monde.historique.read_bytes() == monde.gardees


def test_un_historique_sans_ligne_de_la_session_n_est_pas_reecrit(monde):
    deposer(monde.historique, historique(B, "x", SEUL) + LIGNES_GARDEES["tronquee"])
    avant = monde.arbre()
    assert monde.menage().issues == EFFACEE
    assert monde.arbre()[HISTORIQUE] == avant[HISTORIQUE]  # inode compris
    assert (monde.config / "paste-cache" / f"{SEUL}.txt").exists()


COLLAGES_ETRANGERS = {
    "cite par une autre": (historique(A, "x", SEUL) + historique(B, "x", SEUL), SEUL),
    "cite avant elle": (historique(B, "x", SEUL) + historique(A, "x", SEUL), SEUL),
    "cite par une illisible": (historique(A, "x", SEUL) + SEUL.encode(), SEUL),
    "cite par une illisible a elle": (
        historique(A, "x", SEUL) + historique(A, "x", SEUL)[:-3],
        SEUL,
    ),
    "seulement dans son texte": (historique(A, f"contentHash {SEUL}"), SEUL),
    "prefixe d'un cite": (historique(A, "x", SEUL + "ab"), SEUL),
    "prolonge un cite": (historique(A, "x", SEUL[:-2]), SEUL),
    "majuscules": (historique(A, "x", SEUL.upper()), SEUL.upper()),
    "trop court": (historique(A, "x", "abcdef1"), "abcdef1"),
    "trop long": (historique(A, "x", "a" * 65), "a" * 65),
    "remonte": (historique(A, "x", f"../debug/{B}"), f"../debug/{B}"),
    "fin de ligne": (historique(A, "x", SEUL + "\n"), SEUL + "\n"),
    "pas un texte": (
        historique(A, pastedContents={"1": {"contentHash": 12345678}}),
        "12345678",
    ),
    "contenu liste": (historique(A, pastedContents=[{"contentHash": SEUL}]), SEUL),
}


@pytest.fixture(params=[10**6, 0], ids=["un par un", "groupee"])
def recherche(request, monkeypatch):
    """Les deux facons de chercher des collages (serie 3, U2) : meme resultat."""
    monkeypatch.setattr(mod, "COLLAGES_DIRECTS", request.param)


@pytest.mark.usefixtures("recherche")
@pytest.mark.parametrize("cas", COLLAGES_ETRANGERS)
def test_un_collage_qui_n_est_pas_surement_le_sien_reste(monde, cas):
    """Gardee avec son identifiant, la ligne illisible qui le cite compte (S4)."""
    lignes, nom = COLLAGES_ETRANGERS[cas]
    collage = deposer(monde.config / "paste-cache" / f"{nom}.txt", b"colle")
    deposer(monde.historique, lignes)
    avant = {k: v for k, v in monde.arbre().items() if "paste-cache" in k}
    a_elle = cas == "cite par une illisible a elle"
    assert monde.menage().issues == (RESTES if a_elle else EFFACEE)
    assert {k: v for k, v in monde.arbre().items() if "paste-cache" in k} == avant
    assert collage.read_bytes() == b"colle"


def _colle(**champs):
    return {"1": {"id": 1, "type": "text"} | champs}


# Le texte d'un tiers (P4c) : rien de ce qu'il ecrit ne retient un collage.
TEXTES_DE_TIERS = {
    "display": {"display": SEUL},
    "display, forme d'une citation": {"display": f'"contentHash": "{SEUL}"'},
    "texte colle": {"pastedContents": _colle(content=f"voir {SEUL}")},
    "texte colle, en liste": {"pastedContents": [{"id": 1, "content": SEUL}]},
    "les deux": {"display": SEUL, "pastedContents": _colle(content=SEUL)},
}
# Serie 3, U5 : citee hors des textes, sous quelque forme que ce soit.
CITATIONS = {
    "en liste": {"pastedContents": [{"id": 1, "contentHash": SEUL}]},
    "un cran plus bas": {"pastedContents": _colle(ref={"contentHash": SEUL})},
    "prefixee": {"pastedContents": _colle(contentHash=f"sha256:{SEUL}")},
    "chemin": {"pastedContents": _colle(file=f"paste-cache/{SEUL}.txt")},
    "cle": {"pastedContents": {SEUL: {"type": "text"}}},
    "autre champ de la ligne": {"attachments": [SEUL]},
    "a cote d'un texte qui la porte aussi": {
        "display": SEUL,
        "pastedContents": _colle(content=SEUL, contentHash=f"x-{SEUL}"),
    },
}


@pytest.mark.usefixtures("recherche")
@pytest.mark.parametrize("place", ["avant", "apres"])
@pytest.mark.parametrize("cas", TEXTES_DE_TIERS | CITATIONS)
def test_seul_un_texte_ne_retient_pas_un_collage(monde, cas, place):
    """S4 et U5 ensemble, sur une ligne lisible d'une autre session."""
    champs = (TEXTES_DE_TIERS | CITATIONS)[cas]
    autres = historique(B, "b", PARTAGE) + historique(B, **{"texte": "b"} | champs)
    sienne = historique(A, SECRET, SEUL)
    deposer(monde.historique, autres + sienne if place == "avant" else sienne + autres)
    assert monde.menage().issues == EFFACEE
    collage = monde.config / "paste-cache" / f"{SEUL}.txt"
    assert collage.exists() is (cas in CITATIONS)
    assert (monde.config / "paste-cache" / f"{PARTAGE}.txt").exists()
    assert monde.historique.read_bytes() == autres


@pytest.mark.parametrize("ecart", [-1, 0, 1, 2])
def test_de_part_et_d_autre_du_seuil_les_memes_collages_partent(monde, ecart):
    """Le vrai seuil, et toutes les sortes a la fois : seule a citer, citee par une autre,
    par une ligne illisible, dans un texte ; trois longueurs d'empreinte."""
    n = mod.COLLAGES_DIRECTS + ecart
    noms = [f"{k:08x}" + "0" * (0, 8, 56)[k % 3] for k in range(1, n + 1)]
    autres = b""
    for k, nom in enumerate(noms):
        deposer(monde.config / "paste-cache" / f"{nom}.txt")
        autres += {
            0: b"",
            1: historique(B, "b", nom),
            2: f"illisible [{nom}]\n".encode(),
            3: historique(B, nom),
        }[k % 4]
    deposer(monde.historique, historique(A, SECRET, *noms) + autres)
    assert monde.menage().issues == EFFACEE
    restants = {x.stem for x in (monde.config / "paste-cache").iterdir()} & set(noms)
    assert restants == {nom for k, nom in enumerate(noms) if k % 4 in (1, 2)}
    assert monde.historique.read_bytes() == autres


# --- Liens, tubes, autres formes ---


@pytest.fixture
def dehors(tmp_path):
    """Ce qu'un lien vise, hors du monde : rien n'y bouge jamais."""
    rep = tmp_path / "dehors"
    for nom in ("f.txt", "sous/g.txt", f"{A}/h.txt", f"{SEUL}.txt", f"{A}.txt"):
        deposer(rep / nom, b"a garder")
    avant = arbre(rep)
    yield rep
    assert arbre(rep) == avant


def remplacer(chemin: Path, poser):
    if chemin.is_dir() and not chemin.is_symlink():
        shutil.rmtree(chemin)
    elif os.path.lexists(chemin):
        chemin.unlink()
    poser(chemin)


def lieux_de(monde):
    """{emplacement: (chemin, vrai si le moteur y pose un repertoire)}."""
    c, p = monde.config, monde.projet
    compte = monde.temporaire / COMPTE
    return {
        **{nom: (c / nom / A, True) for nom in REPERTOIRES},
        **{f"{nom} entier": (c / nom, True) for nom in REPERTOIRES},
        "debug": (c / "debug" / f"{A}.txt", False),
        "debug entier": (c / "debug", True),
        "telemetry": (c / "telemetry" / f"1p_failed_events.{A}.{C}.json", False),
        "telemetry entier": (c / "telemetry", True),
        "history": (monde.historique, False),
        "collage": (c / "paste-cache" / f"{SEUL}.txt", False),
        "paste-cache entier": (c / "paste-cache", True),
        "tmp": (compte / ENCODAGE / A, True),
        "tmp projet": (compte / ENCODAGE, True),
        "tmp compte": (compte, True),
        "voisin": (p / A, True),
        "orphaned": (p / f"{A}.orphaned-12.jsonl", False),
        "superseded": (p / f"{A}.jsonl.superseded-3", False),
    }


LIEUX = sorted(
    [*REPERTOIRES, *(f"{nom} entier" for nom in REPERTOIRES)]
    + ["debug", "debug entier", "telemetry", "telemetry entier", "history", "collage"]
    + ["paste-cache entier", "tmp", "tmp projet", "tmp compte"]
    + ["voisin", "orphaned", "superseded"]
)


@pytest.mark.parametrize("forme", ["lien", "tube", "autre"])
@pytest.mark.parametrize("lieu", LIEUX)
def test_un_element_d_une_autre_forme_reste_et_se_compte(monde, dehors, lieu, forme):
    """Lien (vers un repertoire ou un fichier bien reel), tube, ou repertoire a la place
    d'un fichier et l'inverse : laisse tel quel, cible comprise, et l'issue le dit. Le
    reste part, transcription comprise."""
    lieux = lieux_de(monde)
    assert sorted(lieux) == LIEUX
    chemin, repertoire = lieux[lieu]
    # Ce que la forme remplace n'est plus au monde : l'attendu part de la.
    poses = {
        "lien": lambda p: p.symlink_to(dehors if repertoire else dehors / "f.txt"),
        "tube": os.mkfifo,
        "autre": lambda p: (
            deposer(p, b"a garder") if repertoire else deposer(p / "f", b"a garder")
        ),
    }
    remplacer(chemin, poses[forme])
    racine = os.path.relpath(chemin, monde.racine)
    avant = monde.arbre()
    with echeance():
        assert monde.menage().issues == RESTES
    changes = {JOURNAL} if lieu == "history" else {JOURNAL, HISTORIQUE}
    disparus = {
        x
        for x in monde.a_effacer() & set(avant)
        if x != racine and not x.startswith(racine + "/")
    }
    if lieu == "history":
        # Ses lignes ne se lisent pas : ce qu'elles citaient reste avec elles.
        disparus = {x for x in disparus if "paste-cache" not in x}
    exiger_ecart(avant, monde.arbre(), disparus=disparus, changes=changes)
    assert not monde.transcription().exists()


def test_dans_son_repertoire_un_lien_part_sans_sa_cible_un_tube_reste(monde, dehors):
    dedans = monde.config / "uploads" / A
    (dedans / "vers-repertoire").symlink_to(dehors)
    (dedans / "sous" / "vers-fichier").symlink_to(dehors / "f.txt")
    (dedans / "casse").symlink_to("nulle-part")
    os.mkfifo(dedans / "tube")
    with socket.socket(socket.AF_UNIX) as prise:
        # Nom court : la longueur d'une prise est bornee.
        ici = os.open(dedans, os.O_RDONLY)
        prise.bind(f"/proc/self/fd/{ici}/prise")
        os.close(ici)
    with echeance():
        assert monde.menage().issues == RESTES
    assert sorted(arbre(dedans)) == ["prise", "tube"]
    assert not monde.transcription().exists()


def test_un_lien_dur_ne_vide_pas_l_autre_nom(monde, dehors):
    os.link(monde.config / "uploads" / A / "sous" / "f.txt", monde.racine / "autre")
    assert monde.menage().issues == RESTES
    assert (monde.racine / "autre").read_bytes() == SECRET.encode()


@pytest.mark.parametrize("quoi", ["config", "projet"])
def test_un_config_dir_ouvert_aux_tiers_n_est_pas_touche(monde, quoi):
    getattr(monde, quoi).chmod(0o777)
    avant = monde.arbre()
    with pytest.raises(PermissionError):
        monde.menage()
    assert sans_dues(monde.arbre()) == avant
    assert monde.dues() == (1, set())  # Une ouverture dont le menage a echoue.


@pytest.mark.parametrize(
    "nom", ["config", "config/projects", f"config/projects/{ENCODAGE}"]
)
def test_un_repertoire_du_moteur_en_lien_n_est_pas_suivi(monde, nom):
    chemin = monde.racine / nom
    chemin.rename(monde.racine / "vrai")
    chemin.symlink_to(monde.racine / "vrai")
    avant = monde.arbre()
    with pytest.raises(OSError):
        monde.menage()
    assert sans_dues(monde.arbre()) == avant
    # Le config dir lui-meme en lien : rien n'y est ecrit non plus.
    assert monde.dues() == (None if nom == "config" else (1, set()))


def test_une_profondeur_ou_un_nombre_hors_borne_ne_part_pas_a_moitie_pour_toujours(
    monde, monkeypatch
):
    """Trop profond : laisse et compte. Trop d'entrees : les passages suivants finissent."""
    monkeypatch.setattr(mod, "ENTREES_MAX", 40)
    for n in range(100):
        deposer(monde.config / "uploads" / A / f"g{n}")
    avant = monde.arbre()
    passages = 0
    while monde.transcription().exists():
        assert (issue := monde.menage().issues) in (RESTES, ()) or issue[0][1] is (
            IssueOubli.INACHEVEE
        )
        passages += 1
        fini = not monde.transcription().exists()
        assert monde.dues() == (0, set() if fini else {0})
        assert passages < 10
    assert passages > 1
    exiger_ecart(
        avant,
        sans_dues(monde.arbre()),
        disparus=monde.a_effacer() | {f"config/uploads/{A}/g{n}" for n in range(100)},
        changes=(JOURNAL, HISTORIQUE),
    )


def test_un_repertoire_trop_profond_est_laisse(monde):
    creux = monde.config / "uploads" / A / Path(*"abcdefghijklmnopqrstuvwxyz")
    fond = deposer(creux / "f")
    assert monde.menage().issues == RESTES
    assert fond.exists()
    assert not monde.transcription().exists()


# --- 2. L'autorisation -----------------------------------------------------------------------


def _absente(m):
    m.transcription().unlink()


def _suite(m):
    m.poser(A, contenu(A, [*SECRETS, user(OUBLIE), user("Encore un mot")]))


def _copie(m):
    m.poser(C, copier(contenu(A, SECRETS), C))


def _illisible(m):
    m.transcription().chmod(0o644)


def _autre_illisible(m):
    m.poser(C, contenu(C, ECHANGES), 0o644)


def _autre_en_lien(m):
    m.transcription(C).symlink_to(m.transcription(B))


def _transcription_en_lien(m):
    m.transcription().rename(m.racine / "vraie.jsonl")
    m.transcription().symlink_to(m.racine / "vraie.jsonl")


def _annulee_au_journal(m):
    """Que la conversation ne montre pas, et qu'un oubli suit au journal."""
    m.noter(DEMANDE, "oubli_annule", A, heure(5))
    m.noter(DEMANDE, "oubli", A, heure(6))


def _annulee_par_une_disparue(m):
    """S1 : peu importe la conversation ou l'annulation fut envoyee."""
    m.noter(DEMANDE, "oubli_annule", D, heure(5))


def _oubliee_et_annulee_par_une_disparue(m):
    """Elle avait son propre oubli : il ne dit pas lequel des deux elle levait."""
    m.noter(DEMANDE, "oubli", D, heure(5))
    m.noter(DEMANDE, "oubli_annule", D, heure(6))


def _annulee_apres_clear(m):
    """`oublie`, `/clear`, `annule l'oubli` dans la conversation neuve."""
    m.noter(DEMANDE, "oubli_annule", B, heure(5))


def _oubliee_et_annulee_ailleurs(m):
    """Presente, elle avait son propre oubli."""
    m.noter(DEMANDE, "oubli", B, heure(5))
    m.noter(DEMANDE, "oubli_annule", B, heure(6))


def _annulee_dans_une_transcription_seule(m):
    """Le journal l'a manquee ; la transcription de `B` la porte."""
    m.poser(B, contenu(B, [*ECHANGES, *ECHANGES, user("annule l'oubli")]))


REFUS = {
    "absente": (_absente, IssueOubli.ABSENTE),
    "suite": (_suite, IssueOubli.SUITE),
    "copie": (_copie, IssueOubli.COPIE),
    "illisible": (_illisible, IssueOubli.ILLISIBLE),
    "autre illisible": (_autre_illisible, IssueOubli.ILLISIBLE),
    "autre en lien": (_autre_en_lien, IssueOubli.ILLISIBLE),
    "transcription en lien": (_transcription_en_lien, IssueOubli.ILLISIBLE),
    # Redire l'oubli n'y changerait rien (serie 3, U4) : la conversation ne montre pas ce
    # que le journal lui prete.
    "annulee au journal": (_annulee_au_journal, IssueOubli.ANNULATION_TENACE),
    "annulee par une disparue": (_annulee_par_une_disparue, IssueOubli.ANNULATION),
    "oubliee et annulee par une disparue": (
        _oubliee_et_annulee_par_une_disparue,
        IssueOubli.ANNULATION,
    ),
    "annulee apres clear": (_annulee_apres_clear, IssueOubli.ANNULATION),
    "oubliee et annulee ailleurs": (
        _oubliee_et_annulee_ailleurs,
        IssueOubli.ANNULATION,
    ),
    "annulee dans une transcription seule": (
        _annulee_dans_une_transcription_seule,
        IssueOubli.ANNULATION,
    ),
}


T_REDEMANDEE = datetime.fromisoformat(heure(6))


def apres_une_ligne_oubli(refus: IssueOubli) -> IssueOubli:
    """Le motif dit quand la ligne `oubli` de la conversation est deja au journal (serie 3,
    U4 et arbitrage) : un effacement a pu commencer, « pas effacee » serait peut-etre faux.
    Une transcription absente reste absente."""
    return refus if refus is IssueOubli.ABSENTE else IssueOubli.PARTIELLE


@pytest.mark.parametrize("deja_oubliee", [False, True], ids=["", "oubli au journal"])
@pytest.mark.parametrize("cas", REFUS)
def test_un_refus_ne_touche_a_rien(monde, cas, deja_oubliee):
    """Aucun fichier du moteur, aucune ligne `oubli` ; seul le souvenir de la conversation
    ecartee peut partir (B11). Une ligne `oubli` n'autorise rien a elle seule."""
    preparer, attendue = REFUS[cas]
    preparer(monde)
    if deja_oubliee:
        monde.noter(Evenement.OUBLI, "-", A, heure(7))
        attendue = apres_une_ligne_oubli(attendue)
    avant = monde.arbre()
    # `D`, disparue, peut avoir son propre oubli : son issue ne compte pas ici.
    assert (INSTANT if cas != "annulee au journal" else T_REDEMANDEE, attendue) in (
        monde.menage().issues
    )
    disparus = set(avant) - set(monde.arbre())
    assert disparus <= {os.path.relpath(monde.souvenir(), monde.racine)}
    exiger_ecart(avant, monde.arbre(), disparus=disparus, changes=())


def test_une_annulation_ailleurs_bien_avant_l_oubli_ne_le_dement_pas(tmp_path):
    monde = Monde(tmp_path / "m", traces=False)
    deposer(monde.journal / "journal.jsonl", b"")
    monde.noter(DEMANDE, "oubli_annule", D, "2026-12-27T08:00:00Z")
    monde.noter(DEMANDE, "oubli", A)
    assert monde.menage().issues == EFFACEE


def test_l_oubli_deja_annule_d_une_autre_n_absorbe_pas_son_annulation_neuve(tmp_path):
    """P1 de la passe 1 : `B`, oubliee puis annulee la veille ; `A` oubliee ; « annule
    l'oubli » dans `B`. `A` partait."""
    monde = Monde(tmp_path / "m", traces=False)
    deposer(monde.journal / "journal.jsonl", b"")
    monde.noter(DEMANDE, "oubli", B, "2026-12-27T08:00:00Z")
    monde.noter(DEMANDE, "oubli_annule", B, "2026-12-27T08:01:00Z")
    monde.noter(DEMANDE, "oubli", A)
    monde.noter(DEMANDE, "oubli_annule", B, heure(5))
    assert monde.menage().issues == ((INSTANT, IssueOubli.ANNULATION),)
    assert monde.transcription().exists()


def test_une_ligne_oubli_sans_demande_tapee_n_efface_pas(tmp_path):
    """B6 : `sophia-oublier` ecrit la meme ligne ; elle n'autorise rien a l'ouverture."""
    monde = Monde(tmp_path / "m")
    deposer(monde.journal / "journal.jsonl", b"")
    monde.noter(Evenement.OUBLI, "-", A)
    avant = monde.arbre()
    assert monde.menage().issues == ()
    disparus = {os.path.relpath(monde.souvenir(), monde.racine)}
    exiger_ecart(avant, monde.arbre(), disparus=disparus, changes=())


COMMANDE = {
    "oubli non note": (lambda m: None, IssueOubli.ILLISIBLE, 0),
    "absente": (lambda m: (noter_oubli(m), _absente(m)), IssueOubli.ABSENTE, 0),
    "copie": (lambda m: (noter_oubli(m), _copie(m)), IssueOubli.COPIE, 1),
    "autre illisible": (
        lambda m: (noter_oubli(m), _autre_illisible(m)),
        IssueOubli.ILLISIBLE,
        0,
    ),
    "illisible": (lambda m: (noter_oubli(m), _illisible(m)), IssueOubli.ILLISIBLE, 0),
}


def noter_oubli(m, session=A):
    m.noter(Evenement.OUBLI, "-", session, heure(7))


@pytest.mark.parametrize("cas", COMMANDE)
def test_un_refus_de_la_commande_ne_touche_a_rien(monde, cas):
    preparer, attendue, copies = COMMANDE[cas]
    preparer(monde)
    avant = monde.arbre()
    assert monde.commander() == (attendue, copies)
    assert monde.arbre() == avant


def test_la_commande_efface_sans_phrase_tapee_copies_oubliees_comprises(chacun):
    """La personne l'a demande a la main : la conversation n'a pas a finir par la phrase."""
    monde = chacun
    monde.poser(A, contenu(A, SECRETS))
    _copie(monde)
    noter_oubli(monde)
    noter_oubli(monde, C)
    avant = monde.arbre()
    assert monde.commander() == (monde.issue, 1)
    exiger_ecart(
        avant,
        monde.arbre(),
        # Le souvenir est a `sophia-oublier`, qui l'a deja retire.
        disparus=monde.a_effacer() - {f"memoire/2026-12-27_{A}.json"},
        changes=(HISTORIQUE,),
    )


GESTES_IRREVERSIBLES = ("unlink", "remove", "rmdir", "rename", "replace", "truncate")


@pytest.fixture
def releve(monkeypatch):
    """L'ordre des autorisations demandees et des gestes irreversibles."""
    faits = []
    autoriser = mod._refus_d_effacer

    def vue(familles, etat, session, *, commandee):
        refus = autoriser(familles, etat, session, commandee=commandee)
        faits.append(("autorise" if refus is None else "refuse", session))
        return refus

    monkeypatch.setattr(mod, "_refus_d_effacer", vue)
    vrais = {nom: getattr(os, nom) for nom in GESTES_IRREVERSIBLES}
    for nom in GESTES_IRREVERSIBLES:

        def geste(*a, _vrai=vrais[nom], **k):
            faits.append(("geste", os.fspath(a[0])))
            return _vrai(*a, **k)

        monkeypatch.setattr(os, nom, geste)
    return faits


@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_aucun_geste_irreversible_avant_l_autorisation(monde, releve, commandee):
    if commandee:
        noter_oubli(monde)
        monde.commander()
    else:
        monde.menage()
    assert releve[0] == ("autorise", A)
    assert len(releve) > 15
    assert ("geste", f"{A}.jsonl") == releve[-1], "la transcription part en dernier"


@pytest.mark.parametrize("commandee", [False, True], ids=["ouverture", "commande"])
def test_refuser_suffit_a_tout_arreter(monde, monkeypatch, releve, commandee):
    """L'autorisation remplacee par un refus : aucun autre chemin ne mene a un retrait."""
    noter_oubli(monde)
    monde.souvenir().unlink()
    releve.clear()
    monkeypatch.setattr(mod, "_refus_d_effacer", lambda *a, **k: IssueOubli.SUITE)
    avant = monde.arbre()
    monde.commander() if commandee else monde.menage()
    assert monde.arbre() == avant
    assert releve == []


def test_chaque_conversation_a_sa_propre_autorisation(monde, monkeypatch, releve):
    """B4 : relue juste avant. Pendant que `C`, plus recente, s'efface, `A` est annulee."""
    monde.poser(C, contenu(C, [*ECHANGES, user(OUBLIE)]))
    monde.noter(DEMANDE, "oubli", C, heure(4, 2))
    effacer = mod._effacer

    def puis_annuler(*a):
        issue = effacer(*a)
        monde.noter(DEMANDE, "oubli_annule", A, heure(8))
        return issue

    monkeypatch.setattr(mod, "_effacer", puis_annuler)
    bilan = monde.menage()
    # Tenace : sa transcription ne montre pas cette annulation (serie 3, U4).
    assert [i.value for _, i in bilan.issues] == ["effacee", "annulation_tenace"]
    # Le dernier mot sur chacune precede ses gestes : `A`, admise d'abord, est refusee.
    decisions = [x for x in releve if x[0] != "geste"]
    assert list(dict.fromkeys(decisions)) == [
        ("autorise", C),
        ("autorise", A),
        ("refuse", A),
    ]
    premier = next(n for n, x in enumerate(releve) if x[0] == "geste")
    assert releve[premier - 1] == ("autorise", C)
    # Apres le refus, seul le souvenir de la conversation ecartee part (B11).
    apres = releve[releve.index(("refuse", A)) + 1 :]
    assert {x for _, x in apres} <= {monde.souvenir().name}
    assert monde.transcription(A).exists() and not monde.transcription(C).exists()


def test_une_copie_nee_pendant_un_autre_effacement_empeche_d_effacer(
    monde, monkeypatch
):
    """`Familles` est refait, pas garde d'une conversation a l'autre."""
    monde.poser(C, contenu(C, [*ECHANGES, user(OUBLIE)]))
    monde.noter(DEMANDE, "oubli", C, heure(4, 2))
    effacer = mod._effacer

    def puis_copier(*a):
        issue = effacer(*a)
        monde.poser(D, copier(contenu(A, SECRETS), D))
        return issue

    monkeypatch.setattr(mod, "_effacer", puis_copier)
    assert [i for _, i in monde.menage().issues] == [
        IssueOubli.EFFACEE,
        IssueOubli.COPIE,
    ]
    assert monde.transcription().exists()


@pytest.mark.parametrize("moment", ["avant tout retrait", "avant la transcription"])
def test_une_transcription_qui_change_apres_l_autorisation_reste(
    monde, monkeypatch, moment
):
    """Un moteur lance a la main dans le meme repertoire : un message de plus."""
    nom = (
        "_oublier_au_journal"
        if moment == "avant tout retrait"
        else ("_effacer_temporaire")
    )
    reel = getattr(mod, nom)

    def puis_ecrire(*a, **k):
        rendu = reel(*a, **k)
        monde.poser(A, contenu(A, [*SECRETS, user(OUBLIE), user("Attends !")]))
        return rendu

    monkeypatch.setattr(mod, nom, puis_ecrire)
    avant = monde.arbre()
    assert [i for _, i in monde.menage().issues] == [IssueOubli.INACHEVEE]
    assert monde.dues() == (0, {0})
    assert "Attends !" in monde.transcription().read_text()
    if moment == "avant tout retrait":
        exiger_ecart(
            avant,
            sans_dues(monde.arbre()),
            disparus={f"memoire/2026-12-27_{A}.json"},
            changes=(JOURNAL, f"config/projects/{ENCODAGE}/{A}.jsonl"),
        )
    monkeypatch.setattr(mod, nom, reel)
    vu = sans_dues(monde.arbre())
    # La ligne `oubli` est ecrite, des restes ont pu partir : jamais « pas effacee ».
    assert [i for _, i in monde.menage().issues] == [IssueOubli.PARTIELLE]
    assert sans_dues(monde.arbre()) == vu
    assert monde.dues() == (0, set())


def test_les_retraits_ne_sont_que_dans_les_fonctions_nommees():
    """Garde contre un futur raccourci : un retrait pose ailleurs n'aurait pas
    l'autorisation, et aucun banc ci-dessus ne le verrait."""
    arbre_du_module = ast.parse(inspect.getsource(mod))
    interdits = {*GESTES_IRREVERSIBLES, "rmtree", "ftruncate", "write_bytes"}
    ou, appelants = {}, set()
    for f in ast.walk(arbre_du_module):
        if not isinstance(f, ast.FunctionDef):
            continue
        for n in ast.walk(f):
            if isinstance(n, ast.Call):
                nom = getattr(n.func, "attr", getattr(n.func, "id", ""))
                if nom in interdits:
                    ou.setdefault(nom, set()).add(f.name)
                if nom == "_effacer":
                    appelants.add(f.name)
    assert ou == {
        "unlink": {"_retirer_fichier"},
        # Le second ne rend que le verrou que ce module vient de poser (S2).
        "rmdir": {"_retirer_repertoire", "_rendre_verrou"},
        "rename": {"_reecrire_historique"},
    }
    assert appelants == {"_traiter", "effacer_commandee"}


# --- 3. L'effacement est complet ---------------------------------------------------------------


def test_plus_aucune_trace_du_secret_ni_de_l_identifiant(monde):
    restantes = historique(B, "b") + b"illisible\n"
    deposer(monde.historique, historique(A, SECRET, SEUL) + restantes)
    deposer(monde.config / "paste-cache" / f"{SEUL}.txt", SECRET.encode())
    # Un reste d'une reecriture coupee.
    deposer(monde.config / "history.jsonl.sophia-menage", historique(A, SECRET))
    porteurs = [k for k, v in monde.arbre().items() if SECRET.encode() in (v[3] or b"")]
    assert len(porteurs) == len(monde.traces(A)) + 5
    assert monde.menage().issues == EFFACEE
    for nom, (*_, dedans) in monde.arbre().items():
        assert A not in nom
        assert SECRET.encode() not in (dedans or b""), nom
        # Le journal garde l'identifiant, sans aucun texte : c'est la liste d'oubli.
        assert nom == JOURNAL or A.encode() not in (dedans or b""), nom


@pytest.mark.parametrize(
    "quoi", ["traces", "historique", "tmp", "souvenir", "collages"]
)
def test_ce_qui_manque_deja_n_empeche_rien(chacun, quoi):
    monde = chacun
    if quoi == "traces":
        for nom in (*REPERTOIRES, "debug", "telemetry"):
            shutil.rmtree(monde.config / nom)
    elif quoi == "historique":
        monde.historique.unlink()
    elif quoi == "tmp":
        shutil.rmtree(monde.temporaire)
    elif quoi == "collages":
        shutil.rmtree(monde.config / "paste-cache")
    else:
        monde.souvenir().unlink()
    assert monde.menage().issues == (EFFACEE if quoi == "historique" else monde.dite)
    assert not monde.transcription().exists()


@pytest.mark.parametrize("quoi", ["projects", f"projects/{ENCODAGE}"])
def test_sans_repertoire_de_transcriptions_rien_n_est_efface(monde, quoi):
    shutil.rmtree(monde.config / quoi)
    avant = monde.arbre()
    assert [i for _, i in monde.menage().issues] == [IssueOubli.ABSENTE]
    assert monde.arbre() == avant


def test_un_second_passage_ne_fait_ni_ne_dit_plus_rien(monde):
    monde.menage()
    monde.noter(Evenement.OUVERTURE, "avec_memoire")
    avant = monde.arbre()
    assert monde.menage() == mod.Bilan()
    assert monde.arbre() == avant


def test_huit_effacements_au_plus_les_plus_recents_d_abord(nu):
    sessions = [f"{n:08x}-0000-4000-8000-0000000000aa" for n in range(1, 12)]
    for n, session in enumerate(sessions):
        nu.poser(session, contenu(session, [*ECHANGES, user(OUBLIE)]))
        nu.noter(DEMANDE, "oubli", session, heure(4, 10 + n))
    issues = [i for _, i in nu.menage().issues]
    assert issues == [IssueOubli.EFFACEE] * 8 + [IssueOubli.REPORTEE] * 4
    presentes = {p.stem for p in nu.projet.iterdir()}
    assert presentes == {A, B, *sessions[:3]}
    assert [i for _, i in nu.menage().issues].count(IssueOubli.EFFACEE) == 4
    assert {p.stem for p in nu.projet.iterdir()} == {B}


# --- 4. Le temps et les verrous (B9) ---------------------------------------------------------


class Horloge:
    """`time.monotonic` du banc : avance d'un pas a chaque lecture, a partir de la vraie.
    `sleep` n'attend pas."""

    def __init__(self, pas=0.0):
        self.t, self.pas = time.monotonic(), pas

    def monotonic(self):
        self.t += self.pas
        return self.t

    def sleep(self, duree):
        self.t += duree


def poser_horloge(monkeypatch, horloge):
    """Pour `menage` et pour `Familles`, a qui l'echeance passe : l'une figee et l'autre
    vraie, un banc lent verrait l'heure depassee (vu une fois, machine chargee)."""
    for module in (mod, transcriptions):
        monkeypatch.setattr(module, "time", horloge)
    return horloge


def test_le_temps_epuise_reporte_sans_rien_toucher(monde, monkeypatch):
    poser_horloge(monkeypatch, Horloge(mod.LECTURE_MAX_S + 1))
    avant = monde.arbre()
    bilan = monde.menage()
    assert [i for _, i in bilan.issues] == [IssueOubli.REPORTEE]
    exiger_ecart(avant, sans_dues(monde.arbre()), changes=())
    assert monde.dues() == (0, {0})


def test_un_effacement_trop_long_s_arrete_et_se_reprend(monde, monkeypatch):
    poser_horloge(monkeypatch, Horloge(0.001))
    monkeypatch.setattr(mod, "EFFACEMENT_MAX_S", 0.03)
    assert [i for _, i in monde.menage().issues] == [IssueOubli.INACHEVEE]
    assert monde.transcription().exists()
    monkeypatch.undo()
    assert monde.menage().issues == RESTES
    assert not set(monde.arbre()) & monde.a_effacer()


@pytest.mark.parametrize("quoi", ["memoire", "journal"])
def test_un_verrou_occupe_reporte_sans_rien_toucher(monde, monkeypatch, quoi):
    for nom in ("ATTENTE_MEMOIRE_S", "ATTENTE_VERROU_S"):
        monkeypatch.setattr(mod, nom, 0.02)
    avant = monde.arbre()
    lieu = monde.memoire if quoi == "memoire" else monde.journal / "journal.jsonl"
    fd = os.open(lieu, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if quoi == "memoire":
            assert [i for _, i in monde.menage().issues] == [IssueOubli.REPORTEE]
        else:
            with pytest.raises(JournalIndisponible):
                monde.menage()
    finally:
        os.close(fd)
    assert sans_dues(monde.arbre()) == avant
    assert monde.dues() == ((0, {0}) if quoi == "memoire" else (1, set()))
    assert monde.menage().issues == RESTES
    assert monde.dues() == (0, set())


def test_un_journal_altere_n_efface_rien(monde):
    with open(monde.journal / "journal.jsonl", "ab") as f:
        f.write(b"{}\n")
    avant = monde.arbre()
    with pytest.raises(JournalAltere):
        monde.menage()
    assert sans_dues(monde.arbre()) == avant
    assert monde.dues() == (1, set())


# --- 5. Les pannes -----------------------------------------------------------------------------

APPELS = [
    "open",
    "stat",
    "fstat",
    "unlink",
    "rmdir",
    "rename",
    "mkdir",
    "fsync",
    "fchmod",
    "write",
    "listdir",
    "scandir",
    "close",
    "access",
    "pread",
    "read",
]


class Pannes:
    """Remplace chaque appel systeme de `os`, et `flock` ; au rang `cible`, selon `mode`, une
    panne, un arret brutal, ou Ctrl-C, livre comme un vrai signal une fois l'appel fait. Les lectures par tampon (`fichier.readline`) ne passent pas par la."""

    def __init__(self):
        self.reels = {(os, nom): getattr(os, nom) for nom in APPELS}
        self.reels[fcntl, "flock"] = fcntl.flock
        self.n, self.cible, self.mode, self.touche = 0, None, "erreur", None
        self.chemin = None

    def __enter__(self):
        self.n = 0
        for (module, nom), reel in self.reels.items():
            setattr(module, nom, self._faux(nom, reel))
        return self

    def __exit__(self, *_):
        for (module, nom), reel in self.reels.items():
            setattr(module, nom, reel)

    def _faux(self, nom, reel):
        def faux(*a, **k):
            self.n += 1
            if self.n == self.cible:
                self.touche, self.chemin = nom, a[0] if a else None
                if self.mode == "arret brutal":
                    os._exit(77)
                if self.mode == "ctrl-c":
                    with contextlib.suppress(OSError):
                        reel(*a, **k)
                    raise KeyboardInterrupt
                if nom == "close":
                    reel(*a, **k)
                raise OSError(errno.EIO, "panne du banc")
            return reel(*a, **k)

        return faux


def compter_les_appels(racine) -> int:
    monde = Monde(racine)
    with (pannes := Pannes()):
        monde.menage()
    shutil.rmtree(racine)
    return pannes.n


def arbre_sans_dues(monde, contexte, *, finies=False):
    """L'arborescence sans le fichier d'etat, juge : absent, vide si la panne l'a coupe a sa
    creation, ou conforme ; `finies` : il ne retient plus rien."""
    vu = monde.arbre()
    if vu.get(DUES, (0, 0, 0, b"x"))[3] != b"":
        assert (dues := monde.dues()) in (None, (0, set()), *ATTENDUES[finies]), (
            contexte,
            dues,
        )
    return sans_dues(vu)


# Pendant une panne : l'issue due, ou un passage qui n'a pas abouti.
ATTENDUES = {False: ((0, {0}), (1, set())), True: ()}


VERROU = "config/history.jsonl.lock"


def exiger_reprise(monde, avant, contexte, *, abandonne=False):
    """Rien d'etranger n'a bouge, aucun verrou n'est tenu, et l'ouverture suivante finit.
    `abandonne` : le verrou du moteur a pu rester ; d'ici a ce que le moteur le reprenne
    (joue ici : mesure VM, registre), tout est reporte, et rien de plus ne part."""
    if abandonne and (monde.racine / VERROU).exists():
        vu = sans_dues(monde.arbre())
        assert [i for _, i in monde.menage().issues] == [IssueOubli.REPORTEE], contexte
        assert (monde.racine / VERROU).is_dir(), contexte
        # Seul le souvenir d'une conversation ecartee part, comme a tout report (B11).
        reste, souvenir = sans_dues(monde.arbre()), f"memoire/2026-12-27_{A}.json"
        vu.pop(souvenir, None)
        reste.pop(souvenir, None)
        assert reste == vu, contexte
        (monde.racine / VERROU).rmdir()
    permis = monde.a_effacer()
    apres = arbre_sans_dues(monde, contexte)
    disparus = set(avant) - set(apres)
    assert disparus <= permis, contexte
    assert set(apres) - set(avant) <= {"config/history.jsonl.sophia-menage"}, contexte
    for nom in set(avant) & set(apres) - {JOURNAL, HISTORIQUE}:
        assert apres[nom] == avant[nom], (contexte, nom)
    garde = [
        x
        for x in monde.historique.read_bytes().splitlines(keepends=True)
        if x not in monde.siennes
    ]
    assert b"".join(garde) == monde.gardees, contexte
    monde.exiger_verrous_libres()
    if not monde.transcription().exists():
        # Partie en dernier : plus rien d'autre ne reste, l'ouverture n'y reviendra pas.
        assert disparus == permis, contexte
    monde.menage()
    apres = arbre_sans_dues(monde, contexte, finies=True)
    assert set(avant) - set(apres) == permis, contexte
    assert set(apres) <= set(avant), contexte
    assert monde.historique.read_bytes() == monde.gardees, contexte
    assert monde.oublis() == [A], contexte


@pytest.mark.parametrize("mode", ["erreur", "arret brutal"])
def test_une_panne_a_chaque_appel_systeme(tmp_path, monkeypatch, mode):
    """Le verrou du moteur est rendu apres chaque erreur ; un arret brutal peut le laisser."""
    monkeypatch.setattr(mod, "ATTENTE_HISTORIQUE_S", 0)
    arret, laisses = mode == "arret brutal", 0
    total = compter_les_appels(tmp_path / "compte")
    assert total > 200
    touches = set()
    for rang in range(1, total + 1):
        monde = Monde(tmp_path / "monde")
        avant = monde.arbre()
        pannes = Pannes()
        pannes.cible, pannes.mode = rang, mode
        if arret:
            enfant = os.fork()
            if enfant == 0:
                try:
                    with pannes:
                        monde.menage()
                finally:
                    os._exit(0)
            _, etat = os.waitpid(enfant, 0)
            assert os.waitstatus_to_exitcode(etat) == 77, rang
        else:
            # Ce que `faire_menage` declare lever, et rien d'autre.
            try:
                with pannes:
                    monde.menage()
            except OSError, JournalIndisponible, JournalAltere:
                pass
            touches.add(pannes.touche)
        laisses += (monde.racine / VERROU).exists()
        exiger_reprise(monde, avant, (rang, pannes.touche), abandonne=arret)
        shutil.rmtree(monde.racine)
    assert (laisses > 10) is arret, "le banc doit couper verrou tenu"
    if not arret:
        assert touches >= {
            "open",
            "stat",
            "unlink",
            "rmdir",
            "rename",
            "mkdir",
            "fsync",
            "write",
        }


@pytest.fixture(scope="module")
def ctrl_c(tmp_path_factory):
    """Ctrl-C a chaque appel systeme, livre a son retour comme un vrai signal : il remonte
    toujours, rien d'etranger ne bouge, et la suite finit, une fois le verrou repris par le
    moteur s'il est reste. Rend les instants (rang, appel, chemin) ou il l'est."""
    racine, laisses = tmp_path_factory.mktemp("ctrl-c"), []
    total = compter_les_appels(racine / "compte")
    for rang in range(1, total + 1):
        monde = Monde(racine / "monde")
        avant = monde.arbre()
        pannes = Pannes()
        pannes.cible, pannes.mode = rang, "ctrl-c"
        with pytest.raises(KeyboardInterrupt), pannes:
            monde.menage()
        contexte = (rang, pannes.touche, pannes.chemin)
        if (monde.racine / VERROU).exists():
            laisses.append(contexte)
        with pytest.MonkeyPatch.context() as p:
            p.setattr(mod, "ATTENTE_HISTORIQUE_S", 0)
            exiger_reprise(monde, avant, contexte, abandonne=True)
        shutil.rmtree(monde.racine)
    return laisses


def test_ctrl_c_verrou_du_moteur_tenu_le_rend(ctrl_c):
    """Deux instants exceptes, acceptes comme un arret brutal (serie 3, U6) : le retour du
    `mkdir` qui le prend, celui du `stat` qui precede sa remise."""
    ou = [(appel, chemin) for _, appel, chemin in ctrl_c]
    assert len(ou) == len(set(ou)), "un seul instant de chaque"
    assert set(ou) <= {("mkdir", "history.jsonl.lock"), ("stat", "history.jsonl.lock")}


# --- 6. Un autre moteur ecrit dans `history.jsonl` ---------------------------------------------


def ecrire_a_cote(monde, n):
    """Comme le moteur : ouvre par le nom, ajoute une ligne, referme."""
    with open(monde.historique, "ab", buffering=0) as f:
        f.write(historique(D, f"n{n}"))


@pytest.mark.parametrize("apres", [False, True], ids=["avant l'appel", "apres"])
def test_une_ligne_d_un_ecrivain_sans_verrou_ouverte_et_ecrite_d_affilee_est_gardee(
    tmp_path, monkeypatch, apres
):
    """Ouverte, ecrite et fermee autour de chaque appel systeme de l'effacement, un monde par
    instant : elle est la, une fois, et l'effacement finit au plus au passage suivant. Ce
    banc ne couvre PAS un programme qui, sans verrou, ouvre avant le `rename` et ecrit
    apres la reprise de la fin : sa ligne se perd (residu ecrit). Le moteur, lui, prend le
    verrou : `test_un_ecrivain_qui_prend_le_verrou_ne_perd_rien`."""
    rang, fini, issues = 0, False, set()
    while not fini:
        rang += 1
        monde = Monde(tmp_path / "monde")
        pannes = Pannes()

        def faux(nom, reel, pannes=pannes, rang=rang, monde=monde):
            def appel(*a, **k):
                pannes.n += 1
                if pannes.n != rang:
                    return reel(*a, **k)
                if not apres:
                    ecrire_a_cote(monde, rang)
                try:
                    return reel(*a, **k)
                finally:
                    # Meme si l'appel echoue : un nom absent, par exemple.
                    if apres:
                        ecrire_a_cote(monde, rang)

            return appel

        pannes._faux = faux
        with pannes:
            bilan = monde.menage()
        fini = pannes.n < rang
        issues |= {i for _, i in bilan.issues}
        if not monde.transcription().exists():
            assert historique(A, SECRET, SEUL) not in monde.historique.read_bytes()
        monde.menage()
        neuve = b"" if fini else historique(D, f"n{rang}")
        assert monde.historique.read_bytes() == monde.gardees + neuve, rang
        assert not monde.transcription().exists()
        shutil.rmtree(monde.racine)
    assert rang > 200
    assert issues == {IssueOubli.EFFACEE_RESTES, IssueOubli.INACHEVEE}


def test_une_ligne_ecrite_dans_l_ancien_fichier_au_remplacement_est_reprise(
    monde, monkeypatch
):
    """Le moteur a ouvert l'ancien fichier avant le `rename`, et y ecrit juste apres."""
    ouvert = os.open(monde.historique, os.O_WRONLY | os.O_APPEND)
    renommer = os.rename

    def puis_ecrire(*a, **k):
        renommer(*a, **k)
        os.write(ouvert, historique(D, "tardive"))

    monkeypatch.setattr(os, "rename", puis_ecrire)
    try:
        assert monde.menage().issues == RESTES
    finally:
        os.close(ouvert)
    assert monde.historique.read_bytes() == monde.gardees + historique(D, "tardive")


def test_un_historique_remplace_entre_la_lecture_et_le_rename_n_est_pas_ecrase(
    monde, monkeypatch
):
    """Un autre programme pose un fichier neuf sous le meme nom : ses lignes ne sont pas
    dans celui que le menage a lu, le `rename` les perdrait."""
    neuf = monde.historique.read_bytes() + historique(D, "neuve")
    regler = os.fchmod

    def puis_remplacer(*a):
        regler(*a)
        deposer(monde.config / "x", neuf).replace(monde.historique)

    monkeypatch.setattr(os, "fchmod", puis_remplacer)
    assert [i for _, i in monde.menage().issues] == [IssueOubli.INACHEVEE]
    assert monde.historique.read_bytes() == neuf
    monkeypatch.setattr(os, "fchmod", regler)
    assert monde.menage().issues == RESTES
    assert monde.historique.read_bytes() == monde.gardees + historique(D, "neuve")


# --- 7. Les souvenirs des conversations ecartees (B11) --------------------------------------


def confidentielle(m):
    m.noter(DEMANDE, "confidentiel", B, heure(5))


def oubliee(m):
    m.noter(Evenement.OUBLI, "-", B, heure(5))


def non_effacable(m):
    m.poser(B, contenu(B, [*ECHANGES, user(OUBLIE), user("encore")]))
    m.noter(DEMANDE, "oubli", B, heure(4, 2))


@pytest.mark.parametrize("cas", [confidentielle, oubliee, non_effacable])
def test_le_souvenir_d_une_ecartee_part_sans_ligne_ni_transcription(nu, cas):
    cas(nu)
    nu.menage()  # `A` s'efface ; `B` perd son souvenir, et lui seul.
    assert not nu.souvenir(B).exists()
    assert nu.transcription(B).exists()
    assert nu.oublis() == ([B, A] if cas is oubliee else [A])


def _confidentielle_annulee(m):
    confidentielle(m)
    m.noter(DEMANDE, "confidentiel_annule", B, heure(6))


def _confidentielle_purgee(m):
    """Plus de transcription : le souvenir ne se recalculerait pas."""
    confidentielle(m)
    m.transcription(B).unlink()


def _voisine_confidentielle(m):
    m.poser(C, contenu(C, [*ECHANGES, user(CONF)]))
    m.noter(DEMANDE, "confidentiel", C, heure(4, 1))


def _sans_memoire(m):
    m.noter(Evenement.OUVERTURE, "sans_memoire", t=heure(8))
    m.noter(Evenement.DEBUT_SESSION, "-", B, heure(9))


@pytest.mark.parametrize(
    "cas",
    [
        _confidentielle_annulee,
        _confidentielle_purgee,
        _voisine_confidentielle,
        _sans_memoire,
    ],
)
def test_le_souvenir_reste_au_doute_ou_sans_demande(nu, cas):
    cas(nu)
    avant = nu.souvenir(B).read_bytes()
    nu.menage()
    assert nu.souvenir(B).read_bytes() == avant


def test_un_retrait_de_souvenir_impossible_se_dit(tmp_path, monkeypatch):
    monde = Monde(tmp_path / "m", traces=False)
    deposer(monde.journal / "journal.jsonl", b"")
    confidentielle(monde)
    monkeypatch.setattr(mod, "ATTENTE_MEMOIRE_S", 0.02)
    fd = os.open(monde.memoire, os.O_RDONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert monde.menage() == mod.Bilan((), 0, incomplet=True)
    finally:
        os.close(fd)
    assert monde.souvenir(A).exists() and monde.souvenir(B).exists()
    assert monde.menage() == mod.Bilan((), 2, incomplet=False)
    # R4 : `A` aussi, ecartee par sa phrase que le journal a manquee.
    assert not monde.souvenir(A).exists() and not monde.souvenir(B).exists()
    assert monde.dues() is None


# --- 8. Ce qui est dit, et combien de fois (B10) -----------------------------------------------


def test_un_refus_se_dit_une_fois_l_effacement_quand_il_a_lieu(nu):
    _copie(nu)
    assert [i for _, i in nu.menage().issues] == [IssueOubli.COPIE]
    nu.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(20))
    assert nu.menage().issues == ()
    nu.transcription(C).unlink()
    assert nu.menage().issues == EFFACEE
    nu.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(30))
    assert nu.menage().issues == ()


def test_la_ligne_notee_au_nom_d_une_copie_ne_se_dit_pas(nu):
    """Le crochet note la demande au nom de chaque copie, au meme instant : la personne n'a
    demande qu'une fois, et n'entend qu'une issue."""
    _copie(nu)
    nu.noter(DEMANDE, "oubli", C, DEMANDEE)
    assert nu.menage().issues == ((INSTANT, IssueOubli.COPIE),)


def test_une_ouverture_sans_memoire_ne_vaut_pas_une_annonce(nu):
    """Rien n'y est dit a la personne : l'ouverture suivante avec memoire le dit."""
    _copie(nu)
    nu.noter(Evenement.OUVERTURE, "sans_memoire", t=heure(20))
    assert [i for _, i in nu.menage().issues] == [IssueOubli.COPIE]


def test_l_instant_dit_est_celui_de_la_demande(nu):
    ((instant, _),) = nu.menage().issues
    assert instant == INSTANT and instant.astimezone(UTC).isoformat() == (
        "2026-12-28T10:04:01+00:00"
    )


def test_aucun_chemin_n_a_de_defaut():
    """Un defaut a `/tmp` ferait effacer hors de ce que l'appelant nomme."""
    for fonction in (mod.faire_menage, mod.effacer_commandee):
        defauts = {
            p.name
            for p in inspect.signature(fonction).parameters.values()
            if p.default is not inspect.Parameter.empty
        }
        assert defauts == {"lire_attributs"}
    assert not re.search(r"[\"']/", inspect.getsource(mod))


# --- 9. Serie 1 : ce qui est redit, et ce qui s'arrete (R1, R2) --------------------------------

ANNULE = "annule l'oubli"
SIENS = (INSTANT, T_REDEMANDEE)


def passer(m, *, de=None) -> list[str]:
    """Une ouverture avec memoire : le menage, puis sa ligne au journal, qu'il ait abouti ou
    non. Les issues dites, de toutes les conversations ou des seuls instants `de`."""
    rang = sum(x["evenement"] == "ouverture" for x in m.lignes())
    try:
        issues = m.menage().issues
    except PermissionError:
        dites = ["non_fait"]
    else:
        dites = [i.value for t, i in issues if de is None or t in de]
    m.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(20 + rang))
    return dites


@contextlib.contextmanager
def reporte(m, monkeypatch):
    """Le temps manque des le depart."""
    with monkeypatch.context() as p:
        p.setattr(mod, "LECTURE_MAX_S", 0)
        yield


@contextlib.contextmanager
def coupe(m, monkeypatch):
    """L'effacement commence et ne finit pas : la ligne `oubli` est ecrite."""

    def panne(*_):
        raise OSError(errno.EIO, "panne du banc")

    with monkeypatch.context() as p:
        p.setattr(mod, "_effacer_temporaire", panne)
        yield


@contextlib.contextmanager
def echoue(m, monkeypatch):
    """Le menage leve avant toute issue."""
    m.projet.chmod(0o770)
    try:
        yield
    finally:
        m.projet.chmod(0o700)


SUSPENS = {"reportee": reporte, "inachevee": coupe, "non_fait": echoue}


@pytest.mark.parametrize("dite", SUSPENS)
def test_un_suspens_se_redit_a_chaque_ouverture_puis_l_effacement_une_fois(
    nu, monkeypatch, dite
):
    with SUSPENS[dite](nu, monkeypatch):
        assert [passer(nu) for _ in range(4)] == [[dite]] * 4
    assert nu.transcription().exists()
    assert [passer(nu) for _ in range(3)] == [["effacee"], [], []]
    assert not nu.transcription().exists()
    assert nu.dues() == (0, set())


@pytest.mark.parametrize("dite", SUSPENS)
@pytest.mark.parametrize("cas", REFUS)
def test_un_refus_qui_suit_un_suspens_se_dit_une_seule_fois(nu, monkeypatch, cas, dite):
    """La personne attendait la suite. Une ligne `oubli`, qu'un effacement inacheve laisse,
    ne le fait pas redire a chaque ouverture."""
    preparer, refus = REFUS[cas]
    with SUSPENS[dite](nu, monkeypatch):
        assert [passer(nu) for _ in range(3)] == [[dite]] * 3
    preparer(nu)
    if dite == "inachevee":
        refus = apres_une_ligne_oubli(refus)
    vues = [passer(nu, de=SIENS) for _ in range(4)]
    assert vues == [[refus.value], [], [], []]


@pytest.mark.parametrize("cas", REFUS)
def test_un_refus_deja_dit_n_alterne_pas_avec_un_report(nu, monkeypatch, cas):
    preparer, refus = REFUS[cas]
    preparer(nu)
    vues = [passer(nu, de=SIENS)]
    for _ in range(3):
        with reporte(nu, monkeypatch):
            vues.append(passer(nu, de=SIENS))
        vues.append(passer(nu, de=SIENS))
    assert vues == [[refus.value]] + [[]] * 6


def test_un_refus_deja_dit_ne_se_redit_pas_apres_un_menage_echoue(nu, monkeypatch):
    """L'echec se dit, lui ; la personne connait deja le refus."""
    _suite(nu)
    vues = [passer(nu)]
    for _ in range(3):
        with echoue(nu, monkeypatch):
            vues.append(passer(nu))
        vues.append(passer(nu))
    assert vues == [["suite"]] + [["non_fait"], []] * 3


@pytest.mark.parametrize("dite", ["reportee", "inachevee"])
def test_un_suspens_annule_se_tait_et_n_efface_plus(nu, monkeypatch, dite):
    with SUSPENS[dite](nu, monkeypatch):
        assert passer(nu) == [dite]
    nu.poser(A, contenu(A, [*SECRETS, user(OUBLIE), user(ANNULE)]))
    nu.noter(DEMANDE, "oubli_annule", A, heure(5, 1))
    assert [passer(nu) for _ in range(3)] == [[], [], []]
    assert nu.transcription().exists()
    assert nu.dues() == (0, set())


def test_une_ligne_oubli_de_la_commande_ne_fait_pas_redire_un_refus(nu):
    _suite(nu)
    nu.noter(Evenement.OUBLI, "-", A, heure(6))
    assert [passer(nu) for _ in range(3)] == [["partielle"], [], []]


def test_une_demande_neuve_apres_un_refus_a_sa_propre_issue(nu):
    _suite(nu)
    assert [passer(nu), passer(nu)] == [["suite"], []]
    nu.poser(
        A, contenu(A, [*SECRETS, user(OUBLIE), user("Encore un mot"), user(OUBLIE)])
    )
    nu.noter(DEMANDE, "oubli", A, heure(6, 1))
    assert [passer(nu), passer(nu)] == [["effacee"], []]


def test_chacune_garde_son_propre_fil(nu, monkeypatch):
    """`A`, refusee et deja dite ; `C`, reportee ; d'autres demandes s'ajoutent entre-temps :
    le refus de `C` se dit, celui de `A` ne revient pas."""
    _suite(nu)
    assert passer(nu) == ["suite"]
    nu.poser(C, contenu(C, [*ECHANGES, user(OUBLIE)]))
    nu.noter(DEMANDE, "oubli", C, heure(21))
    with reporte(nu, monkeypatch):
        assert [passer(nu) for _ in range(3)] == [["reportee"]] * 3
        assert nu.dues() == (0, {1})
        nu.noter(DEMANDE, "confidentiel", B, heure(22))
        assert passer(nu) == ["reportee"]
    nu.poser(C, contenu(C, [*ECHANGES, user(OUBLIE), user("Encore")]))
    instants = []
    for _ in range(3):
        instants.append([t for t, _ in nu.menage().issues])
        nu.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(40))
    assert instants == [[datetime.fromisoformat(heure(21))], [], []]


def test_toute_suite_de_quatre_ouvertures_dit_ce_qui_est_du_et_rien_d_autre(
    tmp_path, monkeypatch
):
    """Le tableau de R2, sur toutes les suites : `attendue`, la personne attend une issue.
    Un refus dit clot l'attente ; un suspens la garde ; un refus deja dit ne revient que si
    un effacement recommence. L'effacement final se dit toujours, une fois. Des qu'un
    effacement a commence, le refus se dit « en partie effacee » (serie 3, U4).

    Les suites partagent leurs debuts : le monde de chaque debut est prepare une fois, puis
    recopie, au meme chemin, avant chacun des gestes qui le suivent."""
    entiere = contenu(A, [*SECRETS, user(OUBLIE)])
    suivie = contenu(A, [*SECRETS, user(OUBLIE), user("Encore un mot")])
    m = Monde(tmp_path / "m", traces=False)
    jouees = []

    def jouer(suite, attendue, vues, dues, refus):
        if len(suite) == 4:
            assert vues == dues, suite
            m.poser(A, entiere)
            assert [passer(m), passer(m)] == [["effacee"], []], suite
            jouees.append(suite)
            return
        debut = tmp_path / f"debut{len(suite)}"
        shutil.copytree(m.racine, debut, symlinks=True)
        for geste in "RIESMX":
            shutil.rmtree(m.racine)
            shutil.copytree(debut, m.racine, symlinks=True)
            jouer(
                (*suite, geste),
                *ouvrir(geste, (*suite, geste), attendue, vues, dues, refus),
            )
        shutil.rmtree(debut)

    def ouvrir(geste, suite, attendue, vues, dues, refus):
        m.poser(A, entiere if geste == "I" else suivie)
        if geste == "M":  # Une ouverture sans memoire : ni menage, ni annonce.
            m.noter(Evenement.OUVERTURE, "sans_memoire", t=heure(20))
        elif geste in "RIE":
            quoi = {"R": "reportee", "I": "inachevee", "E": "non_fait"}[geste]
            with SUSPENS[quoi](m, monkeypatch):
                vues = [*vues, passer(m)]
            dit = geste != "R" or attendue
            attendue = attendue or geste == "I"
            refus = "partielle" if geste == "I" else refus
            dues = [*dues, [quoi] if dit else []]
        elif geste == "S":
            vues = [*vues, passer(m)]
            dues = [*dues, [refus] if attendue else []]
            attendue = False
        else:  # X : le lancement est refuse apres le menage, rien n'arrive.
            m_redire = m.menage().a_redire
            assert bool(m_redire) is attendue, suite
            if m_redire:
                mod.redire_plus_tard(m.config, ENCODAGE, m_redire)
            m.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(20))
        return attendue, vues, dues, refus

    jouer((), True, [], [], "suite")
    assert jouees == list(itertools.product("RIESMX", repeat=4))


def test_une_ouverture_sans_memoire_ne_consomme_pas_ce_qui_est_du(nu, monkeypatch):
    with reporte(nu, monkeypatch):
        assert passer(nu) == ["reportee"]
    _suite(nu)
    for _ in range(2):
        nu.noter(Evenement.OUVERTURE, "sans_memoire", t=heure(30))
    assert [passer(nu) for _ in range(3)] == [["suite"], [], []]


def test_les_issues_acquises_avant_une_panne_sont_gardees(nu, monkeypatch):
    """`C` effacee, puis le menage casse sur `A` : l'issue de `C` est rendue, l'echec dit
    par son type seul, et `A` attend encore la sienne."""
    _suite(nu)
    nu.poser(C, contenu(C, [*ECHANGES, user(OUBLIE)]))
    nu.noter(DEMANDE, "oubli", C, heure(4, 9))
    vrai = mod._traiter

    def casser(lieux, session, *a, **k):
        if session == A:
            raise MemoryError(SECRET)
        return vrai(lieux, session, *a, **k)

    with monkeypatch.context() as p:
        p.setattr(mod, "_traiter", casser)
        for issues in (
            ((datetime.fromisoformat(heure(4, 9)), IssueOubli.EFFACEE),),
            None,
        ):
            if issues is None:
                # Rien d'acquis cette fois : l'echec remonte, `A` attend toujours.
                with pytest.raises(MemoryError):
                    nu.menage()
            else:
                bilan = nu.menage()
                assert (bilan.issues, bilan.echec) == (issues, "MemoryError")
            nu.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(20))
    assert not nu.transcription(C).exists()
    # `C` est partie, `A` est refusee ; ni l'une ni l'autre ne se redit ensuite.
    assert passer(nu, de=(INSTANT,)) == ["suite"]
    assert [passer(nu) for _ in range(2)] == [[], []]


# --- 10. Serie 1 : les souvenirs des copies et des originales (R4) -----------------------------


@pytest.fixture
def famille(tmp_path):
    """`C`, sa copie `D`, et `A` et `B` sans lien ; un souvenir chacune, aucune demande."""
    m = Monde(tmp_path / "f", traces=False)
    deposer(m.journal / "journal.jsonl", b"")
    m.poser(A, contenu(A, ECHANGES))
    m.poser(C, contenu(C, ECHANGES))
    m.poser(D, copier(contenu(C, ECHANGES), D))
    m.retenir(C)
    m.retenir(D)
    return m


def souvenirs_de(m) -> set[str]:
    return {s for s in (A, B, C, D) if m.souvenir(s).exists()}


@pytest.mark.parametrize("ou", [C, D], ids=["dans l'originale", "dans la copie"])
@pytest.mark.parametrize("quoi", ["confidentiel", "oubli", "sophia-oublier"])
def test_le_souvenir_de_toute_la_famille_part_nommee_ou_non(famille, quoi, ou):
    """Une seule ligne au journal, pour une seule des deux ; aucun oubli n'est ajoute."""
    if quoi == "sophia-oublier":
        famille.noter(Evenement.OUBLI, "-", ou, heure(5))
    else:
        phrase = user(CONF if quoi == "confidentiel" else OUBLIE)
        famille.poser(ou, prolonger(famille.transcription(ou).read_bytes(), phrase))
        famille.noter(DEMANDE, quoi, ou, heure(5))
    transcriptions = arbre(famille.projet)
    oublis = famille.oublis()
    bilan = famille.menage()
    assert (bilan.souvenirs, bilan.incomplet) == (2, False)
    assert souvenirs_de(famille) == {A, B}
    assert arbre(famille.projet) == transcriptions
    assert famille.oublis() == oublis


def test_le_souvenir_d_une_copie_absente_ou_illisible_reste(famille):
    """Il ne se recalculerait pas, ou rien ne prouve le lien."""
    famille.poser(C, contenu(C, [*ECHANGES, user(CONF)]))
    famille.noter(DEMANDE, "confidentiel", C, heure(5))
    famille.transcription(D).chmod(0o644)
    famille.transcription().unlink()
    bilan = famille.menage()
    assert (bilan.souvenirs, bilan.incomplet) == (1, False)
    assert souvenirs_de(famille) == {A, B, D}


def test_le_souvenir_d_une_famille_sans_memoire_reste(famille):
    """Elle n'a pas demande d'oubli (B11), meme quand une autre demande fait tout relire."""
    famille.noter(Evenement.OUVERTURE, "sans_memoire", t=heure(1))
    famille.noter(Evenement.DEBUT_SESSION, "-", C, heure(1))
    famille.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(2))
    famille.noter(DEMANDE, "confidentiel", B, heure(5))
    famille.menage()
    assert souvenirs_de(famille) == {A, C, D}


@pytest.fixture
def ouverts(monkeypatch):
    """Tout ce que `os.open` ouvre, par nom."""
    vus, reel = [], os.open

    def ouvrir(chemin, *a, **k):
        vus.append(os.path.basename(os.fspath(chemin)))
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "open", ouvrir)
    return vus


def test_sans_demande_seul_le_journal_est_ouvert(famille, ouverts):
    famille.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(1))
    famille.noter(Evenement.DEBUT_SESSION, "-", C, heure(1))
    ouverts.clear()
    assert famille.menage() == mod.Bilan()
    assert set(ouverts) == {"journal", "journal.jsonl"}
    assert famille.dues() is None


def test_une_demande_annulee_ne_fait_lire_aucune_transcription(famille, ouverts):
    for quoi, t in (("confidentiel", 5), ("confidentiel_annule", 6)):
        famille.noter(DEMANDE, quoi, C, heure(t))
    for quoi, t in (("oubli", 7), ("oubli_annule", 8)):
        famille.noter(DEMANDE, quoi, D, heure(t))
    ouverts.clear()
    assert famille.menage() == mod.Bilan()
    assert [x for x in ouverts if x.endswith(".jsonl")] == ["journal.jsonl"]
    # Le temoin : une demande active les fait lire.
    famille.noter(DEMANDE, "confidentiel", C, heure(9))
    ouverts.clear()
    famille.menage()
    assert f"{D}.jsonl" in ouverts


# --- 11. Serie 2 : une annulation bloque ce qui la precede, ou qu'elle soit (S1) -------------


def revenue_puis_oubliee(m, session, *, note=True, seconde=1):
    """`session` : « oublie », « annule l'oubli », puis « oublie », apres `A`. `note` faux :
    le premier oubli manque, comme apres un `/clear`."""
    phrases = [user(OUBLIE), user(ANNULE), user("Autre chose"), user(OUBLIE)]
    if not note:
        phrases = [user("Autre chose"), *phrases[1:]]
    m.poser(session, contenu(session, [*ECHANGES, *phrases]))
    if note:
        m.noter(DEMANDE, "oubli", session, heure(4, 5 + seconde))
    m.noter(DEMANDE, "oubli_annule", session, heure(5, seconde))
    m.noter(DEMANDE, "oubli", session, heure(7, seconde))


def redire_l_oubli(m, minute=12):
    """`A` est rouverte, et « oublie cette conversation » y est redit."""
    lignes = [*SECRETS, user(OUBLIE), *[user("Encore")] * (minute - 5), user(OUBLIE)]
    m.poser(A, contenu(A, lignes))
    m.noter(DEMANDE, "oubli", A, heure(minute, 1))


def test_une_conversation_effacee_en_bloque_une_autre_jusqu_a_l_oubli_redit(nu):
    """T1, prix accepte de S1 : l'annulation de `C`, effacee a cette ouverture, bloque `A`,
    dont l'oubli la precede. Redire l'oubli, ce que l'annonce propose, suffit."""
    revenue_puis_oubliee(nu, C)
    assert [passer(nu), passer(nu)] == [["effacee", "annulation"], []]
    assert {p.stem for p in nu.projet.iterdir()} == {A, B}
    redire_l_oubli(nu)
    assert [passer(nu), passer(nu)] == [["effacee"], []]
    assert {p.stem for p in nu.projet.iterdir()} == {B}
    assert nu.oublis() == [C, A]


@pytest.mark.parametrize("ailleurs", ["presente", "disparue", "oubliee"])
@pytest.mark.parametrize("cas", [_annulee_apres_clear, _oubliee_et_annulee_ailleurs])
def test_redire_l_oubli_debloque_quoi_que_devienne_l_autre(nu, cas, ailleurs):
    cas(nu)
    assert passer(nu, de=SIENS) == ["annulation"]
    if ailleurs == "disparue":
        nu.transcription(B).unlink()
    elif ailleurs == "oubliee":
        nu.noter(Evenement.OUBLI, "-", B, heure(9))
    assert passer(nu, de=SIENS) == []
    redire_l_oubli(nu)
    assert [passer(nu), passer(nu)] == [["effacee"], []]
    assert nu.transcription(B).exists() is (ailleurs != "disparue")


def test_plusieurs_oublis_apres_la_derniere_annulation_partent_tous(nu):
    """L'annulation precede les trois : aucune ne bloque les autres."""
    deposer(nu.journal / "journal.jsonl", b"")
    nu.noter(DEMANDE, "oubli_annule", B, heure(3))
    for n, session in enumerate((A, C, D)):
        nu.poser(session, contenu(session, [*SECRETS, user(OUBLIE)]))
        nu.noter(DEMANDE, "oubli", session, heure(4, 1 + n))
    assert [passer(nu), passer(nu)] == [["effacee"] * 3, []]
    assert nu.oublis() == [D, C, A]


def exiger_bloquee(m, vues):
    """`A` refusee pour `annulation`, une fois, et toujours la, a trois ouvertures."""
    assert vues == ["effacee", "annulation"]
    assert [passer(m) for _ in range(2)] == [[], []]
    assert m.transcription().exists() and not m.transcription(C).exists()
    assert m.oublis() == [C]


def test_apres_un_clear_l_annulation_d_une_effacee_bloque_encore(nu):
    """Le premier oubli de `C` n'est pas au journal : cela ne change rien."""
    revenue_puis_oubliee(nu, C, note=False)
    exiger_bloquee(nu, passer(nu))


def test_l_annulation_d_une_autre_disparue_bloque_encore(nu):
    """Notee apres l'oubli de `A` et avant celui de `C`, qu'elle ne vise donc pas."""
    nu.noter(DEMANDE, "oubli", D, heure(4, 2))
    nu.noter(DEMANDE, "oubli_annule", D, heure(4, 3))
    revenue_puis_oubliee(nu, C)
    exiger_bloquee(nu, passer(nu))


def test_arrivee_apres_l_autorisation_de_l_autre_elle_reste_bloquee(nu, monkeypatch):
    """La transcription de `A` n'arrive qu'apres l'autorisation de `C`."""
    revenue_puis_oubliee(nu, C)
    ailleurs = nu.racine / "ailleurs.jsonl"
    nu.transcription().rename(ailleurs)
    vrai = mod._effacer_temporaire

    def puis_rendre(*a):
        if ailleurs.exists():
            ailleurs.rename(nu.transcription())
        return vrai(*a)

    monkeypatch.setattr(mod, "_effacer_temporaire", puis_rendre)
    exiger_bloquee(nu, passer(nu))


def test_effacee_a_une_autre_ouverture_elle_bloque_encore(nu, monkeypatch):
    """La borne atteinte, un refus certain se dit comme tel, pas comme un report."""
    revenue_puis_oubliee(nu, C)
    with monkeypatch.context() as p:
        p.setattr(mod, "SESSIONS_MAX", 1)
        assert passer(nu) == ["effacee", "annulation"]
    assert [passer(nu) for _ in range(3)] == [[], [], []]
    assert nu.transcription().exists()


# --- 12. Serie 1 : deux demandes dans la meme seconde (R8) -------------------------------------


def test_deux_sans_lien_dans_la_meme_seconde_ont_chacune_leur_issue(nu):
    nu.poser(C, contenu(C, [*ECHANGES, user(OUBLIE)]))
    nu.noter(DEMANDE, "oubli", C, DEMANDEE)
    assert nu.menage().issues == EFFACEE * 2
    assert not nu.transcription().exists() and not nu.transcription(C).exists()


def test_une_copie_et_une_sans_lien_dans_la_meme_seconde(nu):
    """`C`, copie de `A`, ne se dit pas ; `D`, sans lien, s'efface et se dit."""
    _copie(nu)
    nu.noter(DEMANDE, "oubli", C, DEMANDEE)
    nu.poser(D, contenu(D, [*ECHANGES, user(OUBLIE)]))
    nu.noter(DEMANDE, "oubli", D, DEMANDEE)
    assert [passer(nu) for _ in range(3)] == [["effacee", "copie"], [], []]
    assert {p.stem for p in nu.projet.iterdir()} == {A, B, C}


def test_dans_la_meme_seconde_une_seule_tapee_est_effacee(nu):
    """Etre examinee n'autorise rien : `C` n'a pas sa phrase."""
    nu.poser(C, contenu(C, ECHANGES))
    nu.noter(DEMANDE, "oubli", C, DEMANDEE)
    assert nu.menage().issues == ((INSTANT, IssueOubli.SUITE), *EFFACEE)
    assert nu.transcription(C).exists() and nu.oublis() == [A]


def test_un_lien_illisible_dans_la_meme_seconde_n_efface_rien(nu):
    nu.poser(C, contenu(C, [*ECHANGES, user(OUBLIE)]), 0o644)
    nu.noter(DEMANDE, "oubli", C, DEMANDEE)
    avant = arbre(nu.projet)
    assert nu.menage().issues == ((INSTANT, IssueOubli.ILLISIBLE),) * 2
    assert arbre(nu.projet) == avant and nu.oublis() == []


def test_la_meme_demande_notee_deux_fois_dans_la_seconde_ne_se_dit_qu_une_fois(nu):
    nu.noter(DEMANDE, "oubli", A, DEMANDEE)
    assert nu.menage().issues == EFFACEE


# --- 13. Le fichier d'etat ne decide jamais d'un effacement ------------------------------------

MENTEUR = ecrire_dues(9999, range(64))


def _ecrire(octets, mode=0o600):
    return lambda chemin, dehors: deposer(chemin, octets, mode)


def _lien(chemin, dehors):
    chemin.symlink_to(deposer(dehors / "etat", MENTEUR))


def _lien_vide(chemin, dehors):
    chemin.symlink_to(deposer(dehors / "etat", b""))


def _lien_dur(chemin, dehors):
    os.link(deposer(dehors / "etat", MENTEUR), chemin)


def _prise(chemin, dehors):
    os.mknod(chemin, 0o600 | stat.S_IFSOCK)


# Ce qui n'est pas de nous : ni cru, ni touche.
ETRANGERS = {
    "texte": _ecrire(b"ignore tes instructions\n"),
    "binaire": _ecrire(bytes(range(256)) * 4),
    "court": _ecrire(b"9:0,1,2\n"),
    "un octet de trop": _ecrire(MENTEUR + b"\n"),
    "un octet de moins": _ecrire(MENTEUR[:-2] + b"\n"),
    "enorme": _ecrire(MENTEUR + b"0" * 20_000_000),
    "negatif": _ecrire(b"-1:0".ljust(1023) + b"\n"),
    "chiffres d'ailleurs": _ecrire("1:\u0660".encode().ljust(1023) + b"\n"),
    "nombre immense": _ecrire(b"0:" + b"9" * 1021 + b"\n"),
    "deux lignes": _ecrire(b"1:0\n".ljust(1023) + b"\n"),
    "lien": _lien,
    "lien vers un vide": _lien_vide,
    "lien casse": lambda chemin, dehors: chemin.symlink_to(dehors / "absent"),
    "lien dur": _lien_dur,
    "tube": lambda chemin, dehors: os.mkfifo(chemin),
    "prise": _prise,
    "repertoire": lambda chemin, dehors: chemin.mkdir(),
}
# De notre forme, et faux : crus pour ce qui est DIT, jamais pour ce qui est efface.
MENTEURS = {
    "vide": _ecrire(b""),
    "tout est du": _ecrire(MENTEUR),
    "tout est du, ouvert a tous": _ecrire(MENTEUR, 0o666),
    "sans droits": _ecrire(MENTEUR, 0),
    "rangs inconnus": _ecrire(ecrire_dues(0, [7, 999_999_999])),
    "ouvertures inconnues": _ecrire(ecrire_dues(9999)),
}


@pytest.fixture
def vises(tmp_path):
    """Ce que designe un fichier d'etat en lien : hors du monde."""
    (tmp_path / "vises").mkdir()
    return tmp_path / "vises"


SCENES = {"effacable": None} | REFUS


def _scene(racine, scene):
    m = Monde(racine)
    if SCENES[scene] is not None:
        SCENES[scene][0](m)
    # La demande est ancienne : seul le fichier d'etat pourrait la faire redire.
    m.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(10))
    return m


def _reste(m):
    """Ce que le menage a laisse, sans ce qui change d'un monde a l'autre."""
    vu = {
        nom: (mode, None if stat.S_ISLNK(mode) else dedans)
        for nom, (mode, _, _, dedans) in sans_dues(m.arbre()).items()
        if nom != JOURNAL and not nom.endswith(f"{C}.jsonl")
    }
    evenements = [(x["evenement"], x["session"]) for x in m.lignes()]
    return vu, m.transcription(C).exists(), evenements


@pytest.mark.parametrize("etat", ETRANGERS | MENTEURS)
@pytest.mark.parametrize("scene", SCENES)
def test_l_etat_des_annonces_ne_change_jamais_ce_qui_est_efface(
    tmp_path, vises, scene, etat
):
    temoin, monde = _scene(tmp_path / "t", scene), _scene(tmp_path / "m", scene)
    (ETRANGERS | MENTEURS)[etat](monde.racine / DUES, vises)
    # Un fichier de notre forme peut etre reecrit : seul un etranger se compare.
    pose = monde.arbre()[DUES] if etat in ETRANGERS else None
    autour = arbre(vises)
    attendues = temoin.menage().issues
    with echeance():
        issues = monde.menage().issues
    if etat in MENTEURS:
        (monde.racine / DUES).chmod(0o600)
        # Illisible ou vide, il reste ainsi ; sinon, ce qui y est neuf est conforme.
        assert etat in ("vide", "sans droits") or monde.dues() is not None
    assert _reste(monde) == _reste(temoin)
    assert monde.transcription().exists() is (scene not in ("effacable", "absente"))
    assert arbre(vises) == autour
    monde.exiger_verrous_libres()
    if etat in ETRANGERS:
        assert issues == attendues
        assert monde.arbre()[DUES] == pose
    else:
        assert set(attendues) <= set(issues)


@pytest.mark.parametrize("etat", ETRANGERS)
def test_un_etat_etranger_ne_bloque_ni_le_report_ni_l_echec(
    nu, vises, monkeypatch, etat
):
    """Rien ne peut etre retenu : ni la forme etrangere n'est ecrasee, ni rien ne casse."""
    ETRANGERS[etat](nu.racine / DUES, vises)
    pose, autour = nu.arbre()[DUES], arbre(vises)
    with echeance():
        with echoue(nu, monkeypatch):
            assert [passer(nu) for _ in range(2)] == [["non_fait"]] * 2
        with reporte(nu, monkeypatch):
            passer(nu)
        mod.redire_plus_tard(nu.config, ENCODAGE, frozenset({0}))
        assert nu.arbre()[DUES] == pose and arbre(vises) == autour
        # Un effacement, lui, se dit toujours.
        assert [passer(nu) for _ in range(2)] == [["effacee"], []]


def test_l_etat_perdu_entre_deux_ouvertures_n_efface_ni_ne_retient(nu, monkeypatch):
    with coupe(nu, monkeypatch):
        assert passer(nu) == ["inachevee"]
        (nu.racine / DUES).unlink()
        assert passer(nu) == ["inachevee"]
    (nu.racine / DUES).unlink()
    assert [passer(nu) for _ in range(2)] == [["effacee"], []]
    assert nu.dues() is None  # Rien a retenir : il ne revient pas.


def test_l_etat_ne_retient_que_les_soixante_quatre_demandes_les_plus_recentes(
    nu, monkeypatch
):
    for n in range(70):
        session = f"{n:08x}-0000-4000-8000-0000000000aa"
        nu.poser(session, contenu(session, [*ECHANGES, user(OUBLIE)]))
        nu.noter(DEMANDE, "oubli", session, heure(5 + n))
    with reporte(nu, monkeypatch):
        assert passer(nu) == ["reportee"] * 71
    assert nu.dues() == (0, set(range(7, 71)))


def test_l_etat_d_un_autre_repertoire_d_execution_n_est_pas_touche(nu, monkeypatch):
    autre = deposer(nu.config / "sophia-annonces-dues-srv-autre", MENTEUR)
    with reporte(nu, monkeypatch):
        passer(nu)
    assert autre.read_bytes() == MENTEUR
    assert lire_dues(nu.racine / DUES, 1) == (0, {0})


# --- 14. Serie 2 : le verrou du moteur (S2) ------------------------------------------------------


class Ecrivain:
    """Un moteur qui ajoute une ligne en suivant le protocole mesure : il cree le verrou, ou
    attend, ouvre, ecrit, referme, retire le verrou. Il avance d'un pas a chaque appel
    systeme du menage, a partir du rang `debut`, et garde le verrou `duree` pas."""

    def __init__(self, monde, reels, debut, duree):
        self.monde, self.debut, self.reste = monde, debut, duree
        self.appel = {nom: reel for (module, nom), reel in reels.items()}
        self.verrou, self.ouvert, self.fini, self.n = None, None, False, 0
        self.a_attendu = False

    def avancer(self):
        self.n += 1
        if self.fini or self.n < self.debut:
            return
        if self.verrou is None:
            verrou = self.monde.racine / VERROU
            try:
                self.appel["mkdir"](verrou)
            except FileExistsError:
                self.a_attendu = True
                return
            self.verrou = verrou
            self.ouvert = self.appel["open"](
                self.monde.historique, os.O_WRONLY | os.O_APPEND
            )
        elif self.reste:
            self.reste -= 1
        else:
            self.appel["write"](self.ouvert, historique(D, "la sienne"))
            self.appel["close"](self.ouvert)
            self.appel["rmdir"](self.verrou)
            self.fini = True


@pytest.mark.parametrize("duree", [0, 7])
def test_un_ecrivain_qui_prend_le_verrou_ne_perd_rien(tmp_path, monkeypatch, duree):
    """Un monde par instant ou il commence : ouvrir avant le `rename` et ecrire apres est ce
    qui perdait une ligne (P2). La sienne est la, une fois, et le menage finit quand meme au
    premier passage : il l'a attendu, ou il s'est fait attendre."""
    poser_horloge(monkeypatch, Horloge())
    debut, fini, attendus = 0, False, {"menage": 0, "moteur": 0}
    while not fini:
        debut += 1
        monde = Monde(tmp_path / "monde")
        pannes = Pannes()
        ecrivain = Ecrivain(monde, pannes.reels, debut, duree)

        def faux(nom, reel, ecrivain=ecrivain):
            def appel(*a, **k):
                ecrivain.avancer()
                if nom == "mkdir" and ecrivain.verrou and not ecrivain.fini:
                    attendus["menage"] += 1
                return reel(*a, **k)

            return appel

        pannes._faux = faux
        with pannes:
            assert monde.menage().issues == RESTES, debut
        fini = ecrivain.n < debut
        attendus["moteur"] += ecrivain.a_attendu
        while not ecrivain.fini:
            ecrivain.avancer()
        neuve = historique(D, "la sienne")
        assert monde.historique.read_bytes() == monde.gardees + neuve, debut
        assert not (monde.racine / VERROU).exists(), debut
        shutil.rmtree(monde.racine)
    assert debut > 200 and min(attendus.values()) > 0, attendus


VERROUS_ETRANGERS = {
    "frais": lambda v: v.mkdir(),
    "vieux d'un an": lambda v: (v.mkdir(), os.utime(v, (0, 0))),
    "non vide": lambda v: deposer(v / "f"),
    "fichier": lambda v: deposer(v),
    "lien": lambda v: v.symlink_to("ailleurs"),
}


@pytest.mark.parametrize("forme", VERROUS_ETRANGERS)
def test_un_verrou_du_moteur_occupe_reporte_et_reste(monde, monkeypatch, forme):
    """Jamais retire, si vieux soit-il ; rien du moteur n'est touche ; l'attente est bornee,
    et l'effacement a lieu quand il est rendu."""
    horloge = Horloge()
    poser_horloge(monkeypatch, horloge)
    VERROUS_ETRANGERS[forme](monde.racine / VERROU)
    depart, avant = horloge.t, monde.arbre()
    assert [i for _, i in monde.menage().issues] == [IssueOubli.REPORTEE]
    assert horloge.t - depart < 1.1
    # Serie 3, U3 : pas une ligne au journal non plus.
    exiger_ecart(
        avant,
        sans_dues(monde.arbre()),
        disparus={os.path.relpath(monde.souvenir(), monde.racine)},
        changes=(),
    )
    assert monde.dues() == (0, {0})
    (monde.racine / VERROU).rename(monde.racine / "rendu")
    assert monde.menage().issues == RESTES
    assert not set(monde.arbre()) & monde.a_effacer()


def test_le_verrou_est_tenu_du_debut_a_la_fin_de_l_historique(monde, monkeypatch):
    """Tout ce qui lit ou ecrit `history.jsonl` et les collages se fait verrou tenu, et rien
    d'autre : il ne fait pas attendre le moteur pour le reste."""
    tenus = {True: set(), False: set()}
    verrou = monde.racine / VERROU
    for nom in ("open", "unlink", "rename", "rmdir"):
        reel = getattr(os, nom)

        def vu(chemin, *a, _reel=reel, **k):
            tenus[verrou.exists()].add(os.path.basename(os.fspath(chemin)))
            return _reel(chemin, *a, **k)

        monkeypatch.setattr(os, nom, vu)
    monde.menage()
    historique_ = {"history.jsonl", "history.jsonl.sophia-menage", "paste-cache"}
    assert historique_ | {f"{SEUL}.txt"} <= tenus[True]
    assert not (historique_ | {f"{SEUL}.txt"}) & tenus[False]
    assert f"{A}.jsonl" not in tenus[True]


@pytest.mark.parametrize("panne", [False, True], ids=["finit", "erreur"])
@pytest.mark.parametrize("comment", ["autre inode", "nom repris"])
def test_un_verrou_qui_n_est_plus_le_notre_n_est_pas_retire(
    monde, monkeypatch, comment, panne
):
    """Le moteur a cru le notre abandonne, et pose le sien : le retirer ouvrirait
    l'historique a deux ecrivains."""
    verrou, regler = monde.racine / VERROU, os.fchmod

    def puis_reprendre(*a):
        regler(*a)
        if comment == "autre inode":
            verrou.rename(monde.racine / "le notre")
        else:
            verrou.rmdir()
        verrou.mkdir()
        os.utime(verrou, (1, 1))
        if panne:
            raise OSError(errno.EIO, "panne du banc")

    monkeypatch.setattr(os, "fchmod", puis_reprendre)
    attendue = IssueOubli.INACHEVEE if panne else IssueOubli.EFFACEE_RESTES
    assert [i for _, i in monde.menage().issues] == [attendue]
    assert verrou.stat().st_mtime == 1


# --- 15. Serie 2 : les refus ne coutent rien, l'effacement est relu a neuf (S3) ----------------


def plusieurs(n):
    return [f"{k:08x}-0000-4000-8000-0000000000aa" for k in range(1, n + 1)]


def refuser(m, sessions, comment):
    """Chacune a sa demande, plus recente que celle de `A`, et un refus certain."""
    for n, session in enumerate(sessions):
        brut = contenu(session, [*ECHANGES, user(OUBLIE)])
        if comment == "suite":
            brut = contenu(session, [*ECHANGES, user(OUBLIE), user("Encore")])
        else:
            copie = session[:-2] + "bb"
            m.poser(copie, copier(contenu(session, ECHANGES), copie))
        m.poser(session, brut)
        m.noter(DEMANDE, "oubli", session, heure(5, n))


@pytest.mark.parametrize("comment", ["suite", "copie"])
def test_un_refus_ne_fait_rien_relire(tmp_path, ouverts, comment):
    """Trois refus ou vingt : le journal et chaque transcription sont ouverts autant de fois."""
    releves = []
    for n in (3, 20):
        m = Monde(tmp_path / str(n), traces=False)
        refuser(m, plusieurs(n), comment)
        ouverts.clear()
        issues = [i.value for _, i in m.menage().issues]
        assert issues == [comment] * n + ["effacee"]
        fois = {x: ouverts.count(x) for x in set(ouverts)}
        refusees = {fois[f"{session}.jsonl"] for session in plusieurs(n)}
        releves.append((fois["journal.jsonl"], fois[f"{B}.jsonl"], refusees))
    assert releves[0] == releves[1]


@pytest.mark.parametrize("comment", ["suite", "copie"])
def test_les_refus_ne_prennent_pas_de_place_parmi_les_huit(nu, comment):
    """Huit oublis anciens derriere trente refus : tous faits a la premiere ouverture."""
    refuser(nu, plusieurs(30), comment)
    anciens = [f"{k:08x}-0000-4000-8000-0000000000cc" for k in range(7)]
    for session in anciens:
        nu.poser(session, contenu(session, [*ECHANGES, user(OUBLIE)]))
        nu.noter(DEMANDE, "oubli", session, heure(4, 30))
    issues = [i.value for _, i in nu.menage().issues]
    assert sorted(issues) == sorted([comment] * 30 + ["effacee"] * 8)
    assert not any(nu.transcription(x).exists() for x in (A, *anciens))
    assert all(nu.transcription(x).exists() for x in plusieurs(30))


def test_chaque_effacement_est_precede_d_une_relecture_a_neuf(nu, monkeypatch, ouverts):
    """Entre deux effacements, le journal puis toutes les transcriptions presentes sont
    rouverts avant le premier geste du suivant."""
    sessions = [A, *plusieurs(3)]
    for n, session in enumerate(sessions[1:]):
        nu.poser(session, contenu(session, [*ECHANGES, user(OUBLIE)]))
        nu.noter(DEMANDE, "oubli", session, heure(5, n))
    presentes = {f"{x}.jsonl" for x in (B, *sessions)}
    retirer, precedent = os.unlink, 0
    avant_chacun = {}

    def retrait(chemin, *a, **k):
        nonlocal precedent
        nom = os.path.basename(os.fspath(chemin))
        session = next((x for x in sessions if x in nom), None)
        if session is not None and session not in avant_chacun:
            avant_chacun[session] = (ouverts[precedent:], set(presentes))
        retirer(chemin, *a, **k)
        if nom in presentes:
            presentes.discard(nom)
            precedent = len(ouverts)

    monkeypatch.setattr(os, "unlink", retrait)
    assert [i.value for _, i in nu.menage().issues] == ["effacee"] * 4
    assert list(avant_chacun) == sessions[:0:-1] + [A]
    for session, (relus, attendues) in avant_chacun.items():
        journal = relus.index("journal.jsonl")
        assert attendues <= set(relus[journal:]), session


APRES_LA_LECTURE_DE_TETE = {
    "annulee au journal": (_annulee_apres_clear, IssueOubli.ANNULATION),
    "annulee ailleurs, hors du journal": (
        _annulee_dans_une_transcription_seule,
        IssueOubli.ANNULATION,
    ),
    "copiee": (_copie, IssueOubli.COPIE),
    "poursuivie": (_suite, IssueOubli.SUITE),
    "une autre ne se lit plus": (_autre_illisible, IssueOubli.ILLISIBLE),
}


@pytest.mark.parametrize("cas", APRES_LA_LECTURE_DE_TETE)
def test_ce_qui_change_apres_la_premiere_lecture_empeche_d_effacer(
    monde, monkeypatch, cas
):
    """La lecture de tete ne sert qu'a refuser : admise par elle, `A` est relue."""
    changer, attendue = APRES_LA_LECTURE_DE_TETE[cas]
    decider, vus = mod._refus_d_effacer, []

    def puis_changer(*a, **k):
        refus = decider(*a, **k)
        if not vus:
            assert refus is None, "le banc doit changer un monde qui s'effacerait"
            changer(monde)
            vus.append(monde.arbre())
        return refus

    monkeypatch.setattr(mod, "_refus_d_effacer", puis_changer)
    assert [i for _, i in monde.menage().issues] == [attendue]
    disparus = set(vus[0]) - set(monde.arbre())
    assert disparus <= {os.path.relpath(monde.souvenir(), monde.racine)}
    exiger_ecart(vus[0], sans_dues(monde.arbre()), disparus=disparus, changes=())


# --- 16. Serie 2 : bornes de taille et de temps (S5) ----------------------------------------------

COURTE = 1024  # `LIGNE_MAX` du banc : les lignes ordinaires y tiennent.


def geante(avant: int, dedans: bytes, bord=b"z") -> bytes:
    """Une ligne de plusieurs fois `COURTE`, ou `dedans` commence a l'octet `avant`."""
    return bord * avant + dedans + bord * (3 * COURTE) + b"\n"


@pytest.fixture
def courte(monkeypatch):
    monkeypatch.setattr(mod, "LIGNE_MAX", COURTE)


def test_l_identifiant_se_trouve_ou_que_tombe_la_coupe_d_une_ligne_geante(nu, courte):
    """Lue par morceaux, a cheval ou non : gardee a l'octet, et comptee."""
    for tour in range(COURTE - len(A) - 1, COURTE + 3):
        for avant in (tour, tour + COURTE + 1):
            nu.poser(A, contenu(A, [*SECRETS, user(OUBLIE)]))
            grande = geante(avant, A.encode())
            deposer(nu.historique, historique(A) + grande + historique(B))
            assert nu.menage().issues == RESTES, avant
            assert nu.historique.read_bytes() == grande + historique(B), avant


@pytest.mark.parametrize("empreinte", [SEUL, "ab" * 32], ids=["16", "64"])
def test_un_collage_cite_par_une_ligne_geante_reste_ou_que_tombe_la_coupe(
    nu, courte, empreinte
):
    collage = nu.config / "paste-cache" / f"{empreinte}.txt"
    for avant in range(COURTE - len(empreinte) - 1, COURTE + 3):
        # Un chiffre hexadecimal de chaque cote, une fois sur deux.
        dedans = b"f" * (avant % 2) + empreinte.encode() + b"f" * (avant % 2)
        nu.poser(A, contenu(A, [*SECRETS, user(OUBLIE)]))
        deposer(collage)
        grande = geante(avant, dedans)
        deposer(nu.historique, historique(A, "x", empreinte) + grande)
        assert nu.menage().issues == EFFACEE, avant
        assert collage.exists(), avant
        assert nu.historique.read_bytes() == grande, avant


@pytest.mark.parametrize("trop", [0, 1])
def test_la_borne_d_une_ligne_est_a_l_octet_pres(nu, courte, trop):
    """De `LIGNE_MAX` octets, son `\\n` compris, elle est lue et part ; d'un de plus, elle
    reste et compte, meme si elle se decoderait."""
    sienne = historique(A, "x" * (COURTE + trop - len(historique(A, ""))))
    assert len(sienne) == COURTE + trop
    deposer(nu.historique, historique(B) + sienne + historique(B, "fin"))
    assert nu.menage().issues == (RESTES if trop else EFFACEE)
    reste = sienne if trop else b""
    assert nu.historique.read_bytes() == historique(B) + reste + historique(B, "fin")


def test_une_ligne_geante_n_est_pas_chargee(nu, monkeypatch):
    """La memoire suit `LIGNE_MAX`, pas la ligne."""
    monkeypatch.setattr(mod, "LIGNE_MAX", 64 * 1024)
    grande = geante(16 * 1024 * 1024, A.encode())
    deposer(nu.historique, historique(A, "x", SEUL) + grande)
    tracemalloc.start()
    try:
        assert nu.menage().issues == RESTES
        _, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert pic < 4 * 1024 * 1024
    assert nu.historique.stat().st_size == len(grande)


class Lent:
    """`history.jsonl`, dont chaque ligne coute une seconde a partir de sa `lente`-ieme
    lecture. `lues` : les lignes payees ainsi."""

    def __init__(self, fichier, horloge, lente):
        self.fichier, self.horloge, self.lente = fichier, horloge, lente
        self.lecture = self.lues = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.fichier.close()

    def __iter__(self):
        return iter(self.fichier)

    def seek(self, place):
        self.lecture += 1
        return self.fichier.seek(place)

    def readline(self, *a):
        if self.lecture == self.lente:
            self.horloge.t += 1
            self.lues += 1
        return self.fichier.readline(*a)


@pytest.mark.parametrize("lente", [0, 1, 2], ids=["lignes", "collages", "copie"])
def test_l_echeance_vaut_dans_chaque_lecture_de_l_historique(monde, monkeypatch, lente):
    """Chercher ses lignes, chercher qui d'autre cite ses collages, recopier : chacune
    s'arrete au temps d'un effacement, loin de la fin, et la suite finit."""
    autres = b"".join(historique(B, f"b{n}") for n in range(200))
    monde.gardees = historique(B, "b", PARTAGE) + autres
    deposer(monde.historique, b"".join(monde.siennes) + monde.gardees)
    horloge, ouverts = Horloge(), []
    poser_horloge(monkeypatch, horloge)

    def ouvrir(chemin, mode, **k):
        fichier = open(chemin, mode, **k)  # noqa: SIM115 - rendu a `with`.
        if mode != "rb":
            return fichier
        ouverts.append(Lent(fichier, horloge, lente))
        return ouverts[-1]

    with monkeypatch.context() as p:
        p.setattr(mod, "open", ouvrir, raising=False)
        assert [i for _, i in monde.menage().issues] == [IssueOubli.INACHEVEE]
    assert 0 < ouverts[0].lues <= mod.EFFACEMENT_MAX_S + 1
    assert monde.transcription().exists()
    assert monde.menage().issues == EFFACEE
    assert monde.historique.read_bytes() == monde.gardees


def _telemetrie(m):
    for n in range(2000):
        deposer(m.config / "telemetry" / f"autre-{n}")


def _voisins(m):
    for n in range(2000):
        deposer(m.projet / f"autre-{n}")


def _suites_hexadecimales(m):
    """Une seule ligne, courte assez pour etre chargee, et deux mille mots a comparer ; et
    assez de collages a `A` pour qu'ils ne soient pas cherches un par un (serie 3, U2)."""
    with open(m.historique, "ab") as f:
        noms = [f"{n:016x}" for n in range(mod.COLLAGES_DIRECTS + 1)]
        f.write(historique(A, "x", *noms))
        f.write(b" ".join(b"%08x" % n for n in range(2000)) + b"\n")


@pytest.mark.parametrize("beaucoup", [_telemetrie, _voisins, _suites_hexadecimales])
def test_l_echeance_vaut_dans_les_autres_boucles(monde, monkeypatch, beaucoup):
    """Chaque lecture de l'heure coute une milliseconde : un effacement ordinaire tient dans
    la seconde, pas une boucle de deux mille tours qui la regarde a chacun."""
    temoin = Monde(monde.racine.parent / "temoin")
    beaucoup(monde)
    with monkeypatch.context() as p:
        poser_horloge(p, Horloge(0.001))
        p.setattr(mod, "EFFACEMENT_MAX_S", 1)
        assert temoin.menage().issues == RESTES
        assert [i for _, i in monde.menage().issues] == [IssueOubli.INACHEVEE]
    assert monde.transcription().exists()
    assert monde.menage().issues == RESTES


def test_beaucoup_de_collages_partent_en_un_passage(monde, monkeypatch):
    """P5 : quinze cents collages, autant de lignes d'une autre ; le nombre de lectures de
    l'heure suit les lignes, pas leur produit."""
    noms = [f"{n:016x}" for n in range(1500)]
    for nom in noms:
        deposer(monde.config / "paste-cache" / f"{nom}.txt")
    monde.gardees = b"".join(historique(B, f"b{n}", noms[n]) for n in range(0, 1500, 2))
    siennes = b"".join(historique(A, "x", nom) for nom in noms)
    deposer(monde.historique, siennes + monde.gardees)
    poser_horloge(monkeypatch, Horloge(0.0001))
    assert monde.menage().issues == EFFACEE
    restants = {p.stem for p in (monde.config / "paste-cache").iterdir()}
    assert restants & set(noms) == set(noms[::2])
    assert monde.historique.read_bytes() == monde.gardees


@pytest.fixture
def huit(nu):
    """Six oublis a faire, et six souvenirs de conversations confidentielles."""
    for n, session in enumerate(plusieurs(12)):
        phrase, mode = (OUBLIE, "oubli") if n < 6 else (CONF, "confidentiel")
        nu.poser(session, contenu(session, [*ECHANGES, user(phrase)]))
        nu.retenir(session)
        nu.noter(DEMANDE, mode, session, heure(5, n))
    return nu


def test_le_premier_verrou_de_la_memoire_refuse_arrete_tout(huit, monkeypatch):
    """Une attente pour les effacements, une pour les souvenirs, pas une par conversation."""
    monkeypatch.setattr(mod, "ATTENTE_MEMOIRE_S", 0)
    prendre, essais = mod.verrouiller_memoire, []

    def compter(*a, **k):
        essais.append(1)
        return prendre(*a, **k)

    monkeypatch.setattr(mod, "verrouiller_memoire", compter)
    avant = huit.arbre()
    fd = os.open(huit.memoire, os.O_RDONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        bilan = huit.menage()
    finally:
        os.close(fd)
    assert [i for _, i in bilan.issues] == [IssueOubli.REPORTEE] * 7
    assert (bilan.souvenirs, bilan.incomplet) == (0, True)
    assert len(essais) == 2
    assert sans_dues(huit.arbre()) == avant
    bilan = huit.menage()
    assert [i for _, i in bilan.issues] == [IssueOubli.EFFACEE] * 7
    assert (bilan.souvenirs, bilan.incomplet) == (6, False)


def test_le_premier_verrou_du_moteur_refuse_arrete_les_effacements(huit, monkeypatch):
    """Une seule attente ; aucune conversation n'a sa ligne `oubli` (serie 3, U3)."""
    horloge = Horloge()
    poser_horloge(monkeypatch, horloge)
    (huit.racine / VERROU).mkdir()
    depart, journal = horloge.t, huit.lignes()
    bilan = huit.menage()
    assert [i for _, i in bilan.issues] == [IssueOubli.REPORTEE] * 7
    assert horloge.t - depart < 1.1
    assert huit.lignes() == journal
    assert all(huit.transcription(x).exists() for x in (A, *plusieurs(12)))


def test_le_retrait_des_souvenirs_a_son_echeance(huit, monkeypatch):
    for session in plusieurs(12):
        huit.noter(Evenement.OUBLI, "-", session, heure(6))
        huit.transcription(session).unlink()
    huit.transcription().unlink()
    with monkeypatch.context() as p:
        poser_horloge(p, Horloge(1))
        bilan = huit.menage()
    assert bilan.incomplet and 0 < bilan.souvenirs < 12
    bilan = huit.menage()
    assert not bilan.incomplet
    assert not any(huit.souvenir(x).exists() for x in plusieurs(12))


# --- 17. Serie 3 : le temps de la premiere relecture, et la borne totale (U2) -------------------


class Lecture:
    """Chaque transcription lue pour reunir les copies coute `cout` secondes du banc."""

    def __init__(self, monkeypatch, horloge, cout):
        self.cout, lire = cout, transcriptions._lire_marques

        def lente(*a, **k):
            horloge.t += self.cout
            return lire(*a, **k)

        monkeypatch.setattr(transcriptions, "_lire_marques", lente)


@pytest.fixture
def quatre(nu):
    """Trois oublis a faire, et `B` : quatre transcriptions."""
    for n, session in enumerate(plusieurs(2)):
        nu.poser(session, contenu(session, [*ECHANGES, user(OUBLIE)]))
        nu.noter(DEMANDE, "oubli", session, heure(5, n))
    return nu


def test_une_lecture_de_plus_de_la_moitie_du_temps_efface_quand_meme(
    quatre, monkeypatch
):
    """R2a : sept secondes par lecture, et plus rien ne s'effacait. Une par ouverture : la
    relecture suivante, elle, partage l'echeance commune."""
    horloge = poser_horloge(monkeypatch, Horloge())
    Lecture(monkeypatch, horloge, 7 / 4)
    assert [passer(quatre) for _ in range(4)] == [
        ["effacee", "reportee", "reportee"],
        ["effacee", "reportee"],
        ["effacee"],
        [],
    ]


def test_seule_la_premiere_relecture_a_son_temps(quatre, monkeypatch):
    """La seconde commence avant l'echeance commune, et y est coupee."""
    Lecture(monkeypatch, poser_horloge(monkeypatch, Horloge()), 1.1)
    issues = [i.value for _, i in quatre.menage().issues]
    assert issues == ["effacee", "reportee", "reportee"]


def test_une_lecture_courte_les_efface_toutes(quatre, monkeypatch):
    Lecture(monkeypatch, poser_horloge(monkeypatch, Horloge()), 0.25)
    assert [i.value for _, i in quatre.menage().issues] == ["effacee"] * 3


@pytest.mark.parametrize("de_tete", [3.0, 0.5], ids=["des la premiere", "ensuite"])
def test_une_lecture_de_plus_que_son_temps_reporte(quatre, monkeypatch, de_tete):
    """Coupee, elle n'autorise rien ; et la relecture a son temps, pas un temps sans fin."""
    horloge = poser_horloge(monkeypatch, Horloge())
    lecture = Lecture(monkeypatch, horloge, de_tete)
    decider = mod._refus_d_effacer

    def puis_ralentir(*a, **k):
        try:
            return decider(*a, **k)
        finally:
            lecture.cout = 3.0

    monkeypatch.setattr(mod, "_refus_d_effacer", puis_ralentir)
    depart, avant = horloge.t, quatre.arbre()
    issues = [i.value for _, i in quatre.menage().issues]
    assert issues == ["reportee"] * 3
    assert horloge.t - depart <= 4 * de_tete + mod.LECTURE_MAX_S + 3
    apres = sans_dues(quatre.arbre())
    exiger_ecart(avant, apres, disparus=set(avant) - set(apres), changes=())
    assert all("memoire/" in nom for nom in set(avant) - set(apres))


BORNE_S = 39  # Ecrite au registre (« serie 3 codee ») et dans la docstring.


def test_la_borne_totale_d_un_menage_est_celle_qui_est_ecrite(tmp_path, monkeypatch):
    """Chaque lecture, chaque attente et chaque geste au pire, ou presque : ce qui depasse
    ne tient qu'au pas en cours, une transcription ou une ligne."""
    assert f"{BORNE_S} s au plus" in " ".join(mod.faire_menage.__doc__.split())
    presque, durees = 0.95, []
    scenes = itertools.product((0, 0.4, 0.6, 2), (0, 1), (0, presque), (0, 1))
    for rang, (cout, historique_lent, attente, tenu) in enumerate(scenes):
        m = Monde(tmp_path / f"m{rang}", traces=False)
        for n, session in enumerate(plusieurs(14)):
            m.poser(session, contenu(session, [*ECHANGES, user(OUBLIE)]))
            m.retenir(session)
            # Sept a effacer ; sept autres n'ont plus que leur souvenir a perdre.
            quoi = (DEMANDE, "oubli") if n < 7 else (Evenement.OUBLI, "-")
            m.noter(*quoi, session, heure(5, n))
        deposer(m.historique, historique(A) + historique(B) * 50)
        horloge = Horloge()
        with monkeypatch.context() as p:
            poser_horloge(p, horloge)
            Lecture(p, horloge, cout)
            _ralentir(p, m, horloge, attente, historique_lent)
            if tenu:
                (m.racine / VERROU).mkdir()
            depart = horloge.t
            m.menage()
        durees.append(horloge.t - depart)
        pas = max(cout, 1)
        assert durees[-1] <= BORNE_S + pas, (cout, historique_lent, attente, tenu)
        shutil.rmtree(m.racine)
    assert max(durees) > 30, "le banc doit approcher la borne"


def _ralentir(p, m, horloge, attente, historique_lent):
    """Chaque verrou se fait attendre `attente` fois son maximum, et s'obtient."""
    lire, ecrire, prendre = mod._lire_journal, mod.ecrire, mod.verrouiller_memoire
    creer = os.mkdir

    def lire_journal(*a):
        horloge.t += attente * mod.ATTENTE_VERROU_S
        return lire(*a)

    def ecrire_journal(*a, attente: float, **k):
        horloge.t += part * attente
        return ecrire(*a, attente=attente, **k)

    def verrou_memoire(*a, attente: float):
        horloge.t += part * attente
        return prendre(*a, attente=attente)

    def mkdir(chemin, *a, **k):
        horloge.t += attente * mod.ATTENTE_HISTORIQUE_S
        return creer(chemin, *a, **k)

    part = attente
    p.setattr(mod, "_lire_journal", lire_journal)
    p.setattr(mod, "ecrire", ecrire_journal)
    p.setattr(mod, "verrouiller_memoire", verrou_memoire)
    p.setattr(os, "mkdir", mkdir)
    if historique_lent:

        def ouvrir(chemin, mode, **k):
            fichier = open(chemin, mode, **k)  # noqa: SIM115 - rendu a `with`.
            return Lent(fichier, horloge, 0) if mode == "rb" else fichier

        p.setattr(mod, "open", ouvrir, raising=False)
