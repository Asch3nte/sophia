"""V0-3e1 : le crochet `SessionStart` sous `--memoire` (injection des souvenirs).

Contrat : registre sophia-v0-3, « Cadrage expert V0-3e » (§2 budget et comptes, §6
C1-C13), « Decisions personne V0-3e » (N = 5 ; arret au premier souvenir qui ne
tient pas ; RESUME_MAX non tranche) et « Implementation V0-3e1 / Constantes
exactes ». Les attendus partent de ces textes : l'oracle du texte injecte
(`attendu`), l'objet (`objet`), le cout echappe (`esc`), les constantes et l'en-tete
sont ecrits ici. Aucun banc ne depend de la valeur de `souvenirs.RESUME_MAX` : les
souvenirs de budget sont calibres sur leur cout echappe mesure (`de_cout`), faits de
positions bornees par `POSITION_MAX` / `POSITIONS_MAX`, le recit reste court.

`traiter` en processus pour les issues et le journal ; l'amorce de
`test_crochet_session` (`python -I`, comme le moteur) pour l'argv, le code et les
flux. Tout s'ecrit sous `tmp_path`. Les souvenirs sont dates de 2025 et ecrits au
jour fixe `JOUR` : la relecture du crochet, au jour reel, ne les voit jamais futurs
tant que l'horloge de la machine est apres 2025 (seule dependance a l'horloge).
"""

import errno
import hashlib
import json
import os
import random
import select
import stat
import subprocess
import sys
import time
from datetime import date as Date
from pathlib import Path

import pytest
import test_crochet_session as tcs
from test_crochet_session import lieux  # noqa: F401 - fixture partagee

from sophia import crochet_claude_code as cc
from sophia import souvenirs as mod_souvenirs
from sophia.journal import ABSENT, APPELANT_PRINCIPAL, JournalIndisponible, empreinte
from sophia.souvenirs import (
    MAX_ENTREES,
    POSITION_MAX,
    POSITIONS_MAX,
    Affirmation,
    CodeIllisible,
    Souvenir,
    SouvenirIllisible,
    ecrire_souvenir,
    oublier_souvenir,
    rendre_souvenir,
)

DEBUT = "SessionStart"
TEMOIN = "TEMOIN_v03e1Kq"
JOUR = Date(2026, 1, 1)
N = 5  # decision Q-A de la personne
# Implementation V0-3e1, « Constantes exactes » (registre) : recopiee, pas importee.
EN_TETE_CONTRAT = (
    "Souvenirs des conversations passees, relus et revalides, plus recents d'abord ;"
    " derniere ligne : comptes.\n"
)
CODES_MEMOIRE = (
    "memoire_absente",
    "memoire_refusee",
    "memoire_panne",
    "memoire_retiree",
    "trop_entrees",
    "erreur_interne",
    "journal_indisponible",
)
CONSTANTES = {
    code: json.dumps(
        {"code": code, "souvenirs": "indisponibles"},
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    + "\n"
    for code in CODES_MEMOIRE
}


def comptes(d: int, e: int, o: int) -> str:
    """La derniere ligne du contrat : `{"doublons":D,"ecartes":E,"omis":O}`."""
    return f'{{"doublons":{d},"ecartes":{e},"omis":{o}}}\n'


def esc(texte: str) -> int:
    """Le cout de `texte` dans une chaine JSON ASCII, guillemets exclus (C5)."""
    return len(json.dumps(texte, ensure_ascii=True)) - 2


def objet(texte: str) -> bytes:
    return (
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": DEBUT,
                    "additionalContext": texte,
                }
            },
            ensure_ascii=True,
        )
        + "\n"
    ).encode("ascii")


# Cadrage §2 : la place des souvenirs est ce que laisse l'objet de l'en-tete seul,
# moins la ligne de comptes maximale (chaque compte a MAX_ENTREES, au-dela refus).
PLACE = (
    select.PIPE_BUF
    - len(objet(EN_TETE_CONTRAT))
    - esc(comptes(MAX_ENTREES, MAX_ENTREES, MAX_ENTREES))
)


def attendu(valides, doublons=0, ecartes=0, non_lus=0) -> str:
    """Le texte du contrat. `valides` : tous les souvenirs valides de la memoire, les
    plus recents d'abord (C3). Au plus N relus ; chacun entier s'il tient dans ce qui
    reste, et le premier qui ne tient pas arrete tout (Q-B). O = valides non injectes
    + `non_lus` (candidats invalides que la relecture n'a pas atteints)."""
    reste = PLACE
    rendus = []
    for s in valides[:N]:
        r = rendre_souvenir(s)
        if esc(r) > reste:
            break
        reste -= esc(r)
        rendus.append(r)
    omis = len(valides) - len(rendus) + non_lus
    return EN_TETE_CONTRAT + "".join(rendus) + comptes(doublons, ecartes, omis)


# --- souvenirs poses par le banc ---------------------------------------------------


def sess(i: int) -> str:
    return f"{i:08x}-0003-e1"


def souv(i, date="2025-06-01", resume=None, positions=(), affirmations=()):
    return Souvenir(
        session=sess(i),
        date=date,
        resume=resume if resume is not None else f"recit {i}",
        positions_sophia=tuple(positions),
        affirmations_utilisateur=tuple(affirmations),
    )


def recents(souvenirs):
    """L'ordre du contrat C3 : (date, session) decroissant."""
    return sorted(souvenirs, key=lambda s: (s.date, s.session), reverse=True)


def poser(memoire, *souvenirs):
    for s in souvenirs:
        ecrire_souvenir(memoire, s, aujourd_hui=JOUR)
    return list(souvenirs)


def de_cout(i, cible, date="2025-06-01"):
    """Un souvenir dont le rendu coute exactement `cible` une fois echappe : positions
    ASCII de 1 a POSITION_MAX caracteres, recit `r` de 1 a 64 (jamais pres de
    RESUME_MAX, quelle qu'elle soit au-dessus de 64)."""
    recit_max = min(64, mod_souvenirs.RESUME_MAX)
    for n in range(POSITIONS_MAX + 1):
        base = souv(i, date, resume="r", positions=["a"] * n)
        manque = cible - esc(rendre_souvenir(base))
        if manque < 0:
            break
        capacite = n * (POSITION_MAX - 1) + recit_max - 1
        if manque > capacite:
            continue
        longueurs = [1] * n
        for k in range(n):
            ajout = min(manque, POSITION_MAX - 1)
            longueurs[k] += ajout
            manque -= ajout
        s = souv(
            i, date, resume="r" * (1 + manque), positions=["a" * x for x in longueurs]
        )
        assert esc(rendre_souvenir(s)) == cible  # le calibrage du banc, pas le code
        return s
    raise AssertionError(f"cout {cible} non atteignable")


def gros(i, date="2025-06-01"):
    """Un souvenir valide qui ne tient qu'en tete : son rendu coute toute la place.

    Adapte (decision K1) : un souvenir qui ne tiendrait jamais n'est plus valide ; le
    plus grand valide coute RENDU_MAX == PLACE et ne tient apres aucun autre."""
    return de_cout(i, PLACE, date)


# --- lieux, appels -----------------------------------------------------------------


@pytest.fixture
def lm(lieux):  # noqa: F811 - la fixture importee
    memoire = lieux["execution"].parent / "memoire"
    memoire.mkdir()
    memoire.chmod(0o700)
    return {**lieux, "memoire": memoire}


def appel(lm, entree=None, *, lire_attributs=tcs.avec_append, **kw):
    if entree is None:
        entree = tcs.donnees()
    if not isinstance(entree, bytes):
        entree = tcs.brut(entree)
    kw.setdefault("principal", "sophia")
    kw.setdefault("memoire", lm["memoire"])
    return cc.traiter(
        DEBUT,
        entree,
        execution=lm["execution"],
        journal=lm["journal"],
        lire_attributs=lire_attributs,
        **kw,
    )


def texte_de(issue):
    """C1/C2 : code 0, stderr vide, une ligne ASCII <= PIPE_BUF, l'objet exact."""
    texte = tcs.contexte(issue)
    if texte is not None:
        assert issue.stdout.encode("ascii") == objet(texte)
    return texte


def ligne_memoire(lm, motif):
    """La seule ligne du journal : `debut_memoire`, au motif attendu (C8/C9)."""
    (ligne,) = tcs.lignes_journal(lm)
    assert ligne["evenement"] == "debut_memoire"
    assert (ligne["verdict"], ligne["classe"]) == ("constate", "sans_objet")
    assert ligne["motif"] == (ABSENT if motif is None else motif)
    assert (ligne["outil"], ligne["tool_use_id"]) == (ABSENT, ABSENT)
    # Correctifs de relecture V0-3e1 (N2/K1) : comptes ordonnes sur un succes, « - »
    # sur tout echec.
    if motif is None:
        assert list(ligne["comptes"]) == ["injectes", "doublons", "ecartes", "omis"]
    else:
        assert ligne["comptes"] == ABSENT
    return ligne


def injectes(valides) -> int:
    """I du contrat : le nombre de souvenirs que l'oracle `attendu` rend."""
    reste, n = PLACE, 0
    for s in valides[:N]:
        cout = esc(rendre_souvenir(s))
        if cout > reste:
            break
        reste -= cout
        n += 1
    return n


def comptes_au_journal(lm, texte, i):
    """La derniere ligne du journal, un succes `debut_memoire`, porte octet a octet
    `"comptes":{"injectes":I,"doublons":D,"ecartes":E,"omis":O}` entre `tool_use_id`
    et `prec`, D/E/O ceux de la derniere ligne du texte injecte."""
    derniere = tcs.octets_journal(lm).splitlines()[-1]
    dernier_compte = json.loads(texte.splitlines()[-1])
    assert list(dernier_compte) == ["doublons", "ecartes", "omis"]
    d, e, o = dernier_compte.values()
    attendu_brut = (
        f'"tool_use_id":"-","comptes":{{"injectes":{i},"doublons":{d},'
        f'"ecartes":{e},"omis":{o}}},"prec":"'
    ).encode()
    assert attendu_brut in derniere, derniere
    assert json.loads(derniere)["empreinte_entree"] == empreinte(texte)
    return i, d, e, o


def argv_memoire(lm, **kw):
    return [
        DEBUT,
        "--execution",
        str(lm["execution"]),
        "--journal",
        str(lm["journal"]),
        "--principal",
        kw.get("principal", "sophia"),
        "--memoire",
        str(kw.get("memoire", lm["memoire"])),
    ]


def lancer(lm, tmp_path, argv, entree=None):
    if entree is None:
        entree = tcs.brut(tcs.donnees())
    return tcs.lancer(lm, tmp_path, argv, entree)


def instantane(rep):
    """Noms, modes, contenus, mtimes de `rep` et de ses entrees (C11)."""
    etat = os.stat(rep, follow_symlinks=False)
    entrees = {}
    for nom in sorted(os.listdir(rep)):
        chemin = rep / nom
        e = os.stat(chemin, follow_symlinks=False)
        contenu = chemin.read_bytes() if stat.S_ISREG(e.st_mode) else None
        entrees[nom] = (e.st_mode, e.st_mtime_ns, e.st_ino, e.st_nlink, contenu)
    return (etat.st_mode, etat.st_mtime_ns, etat.st_ino), entrees


def lever(erreur):
    def effet(*_, **__):
        raise erreur

    return effet


# --- C1, C2, C3, C7 : forme et nominal ---------------------------------------------


def test_v0_3e1_l_en_tete_et_les_constantes_sont_celles_du_registre():
    assert cc.EN_TETE_MEMOIRE == EN_TETE_CONTRAT
    assert EN_TETE_CONTRAT.isascii() and EN_TETE_CONTRAT.count("\n") == 1
    assert cc.SOUVENIRS_SESSION == N
    assert set(cc.ECHECS_MEMOIRE.values()) == set(CONSTANTES.values())
    assert {m.value for m in cc.ECHECS_MEMOIRE} == set(CODES_MEMOIRE)
    for motif, constante in cc.ECHECS_MEMOIRE.items():
        assert constante == CONSTANTES[motif.value]


def test_v0_3e1_nominal_en_processus_injecte_les_souvenirs_entiers_en_ordre(
    lm, tmp_path
):
    # C1, C2, C3 par l'argv du contrat (9 elements), en sous-processus.
    valides = poser(
        lm["memoire"],
        souv(1, "2025-03-01", affirmations=[Affirmation("il pleut", "2025-03-02")]),
        souv(2, "2025-05-01", positions=["je doute"]),
        souv(3, "2025-04-01"),
    )
    fini = lancer(lm, tmp_path, argv_memoire(lm))
    assert (fini.returncode, fini.stderr) == (0, b"")
    texte = tcs._contexte(fini.stdout.decode("ascii"))
    assert fini.stdout == objet(texte)
    assert texte == attendu(recents(valides))
    assert texte.startswith(EN_TETE_CONTRAT)
    assert texte.endswith(comptes(0, 0, 0))
    ligne_memoire(lm, None)
    assert comptes_au_journal(lm, texte, 3) == (3, 0, 0, 0)


def test_v0_3e1_ordre_date_puis_session_decroissant(lm):
    # Meme date : la session decide ; dates differentes : la date decide (C3).
    poser(
        lm["memoire"],
        souv(0x10, "2025-01-02"),
        souv(0x30, "2025-01-01"),
        souv(0x20, "2025-01-02"),
        souv(0x05, "2025-02-01"),
    )
    texte = texte_de(appel(lm))
    ordre = [texte.find(f"Souvenir {sess(i)},") for i in (0x05, 0x20, 0x10, 0x30)]
    assert -1 not in ordre and ordre == sorted(ordre)


def test_v0_3e1_memoire_vide_en_tete_et_comptes_nuls(lm):
    # C7.
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + comptes(0, 0, 0)
    ligne_memoire(lm, None)
    assert comptes_au_journal(lm, texte, 0) == (0, 0, 0, 0)


def test_v0_3e1_accents_et_astraux_relus_a_l_identique(lm):
    # Le texte transporte est le rendu exact : l'echappement externe se defait.
    s = souv(
        1,
        resume='il a dit "été" \\ \U0001f600 fin',
        positions=["à voir \U0001d11e"],
    )
    poser(lm["memoire"], s)
    issue = appel(lm)
    assert issue.stdout.isascii()
    texte = texte_de(issue)
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(s) + comptes(0, 0, 0)


# --- C9 : la ligne du journal --------------------------------------------------------


def test_v0_3e1_succes_une_ligne_debut_memoire_a_l_empreinte_du_texte(lm):
    poser(lm["memoire"], souv(1, resume=TEMOIN), souv(2))
    texte = texte_de(appel(lm))
    ligne = ligne_memoire(lm, None)
    assert ligne["empreinte_entree"] == empreinte(texte)
    assert ligne["principal"] == "sophia"
    assert ligne["appelant"] == APPELANT_PRINCIPAL
    assert ligne["session"] == tcs.SESSION_ID
    assert ligne["mode"] == ABSENT
    # Rien des souvenirs au journal : ni recit, ni session d'un souvenir.
    brut_journal = tcs.octets_journal(lm)
    assert TEMOIN.encode() not in brut_journal
    assert sess(1).encode() not in brut_journal


@pytest.mark.parametrize(
    "maniere", ["sans_append", "absent", "0644", "repertoire_absent", "altere"]
)
def test_v0_3e1_journal_indisponible_constante_et_aucun_souvenir(lm, maniere):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    tcs._journal_casse(lm, maniere)
    avant = tcs.octets_journal(lm)
    attributs = tcs.sans_append if maniere == "sans_append" else tcs.avec_append
    issue = appel(lm, lire_attributs=attributs)
    assert texte_de(issue) == CONSTANTES["journal_indisponible"]
    assert TEMOIN not in issue.stdout and sess(1) not in issue.stdout
    assert tcs.octets_journal(lm) == avant


@pytest.mark.parametrize(
    ("erreur", "code"),
    [
        (JournalIndisponible("x"), "journal_indisponible"),
        (RuntimeError(TEMOIN), "erreur_interne"),
    ],
    ids=["indisponible", "runtime"],
)
def test_v0_3e1_la_ligne_de_succes_refusee_aucun_souvenir_ne_sort(
    lm, monkeypatch, erreur, code
):
    # C9 : l'objet des souvenirs seulement si sa ligne est prise.
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    tentees = tcs._ecrire_qui_echoue_sur(monkeypatch, None, erreur)
    issue = appel(lm)
    assert texte_de(issue) == CONSTANTES[code]
    assert TEMOIN not in issue.stdout
    assert tentees[0] is None


def test_v0_3e1_echec_de_relecture_et_journal_indisponible_constante_du_motif(lm):
    # Precedent D-b des sorties (meme discipline) : le journal n'a pas refuse une ligne
    # de succes, c'est le motif de la relecture qui sort.
    lm["memoire"].rmdir()
    issue = appel(lm, lire_attributs=tcs.sans_append)
    assert texte_de(issue) == CONSTANTES["memoire_absente"]
    assert tcs.octets_journal(lm) == b""


# --- C4, C5 : budget, maximalite, arret -----------------------------------------------


def test_v0_3e1_au_plus_n_souvenirs_les_autres_comptes_omis(lm):
    # C6 au-dela de N : 8 valides, 5 injectes, O = 3.
    valides = poser(lm["memoire"], *(souv(i, f"2025-01-{i + 1:02d}") for i in range(8)))
    texte = texte_de(appel(lm))
    assert texte == attendu(recents(valides))
    assert texte.endswith(comptes(0, 0, 3))
    for i in range(3):  # les trois plus anciens
        assert sess(i) not in texte
    assert comptes_au_journal(lm, texte, 5) == (5, 0, 0, 3)


def test_v0_3e1_a_la_place_exacte_les_deux_tiennent_un_de_plus_arrete(lm, tmp_path):
    # C4 : la frontiere. Deux souvenirs dont les couts font PLACE : injectes tous deux.
    a = de_cout(1, PLACE // 2, "2025-02-01")
    b = de_cout(2, PLACE - PLACE // 2, "2025-01-01")
    poser(lm["memoire"], a, b)
    issue = appel(lm)
    texte = texte_de(issue)
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(a) + rendre_souvenir(b) + (
        comptes(0, 0, 0)
    )
    assert len(issue.stdout) <= select.PIPE_BUF


def test_v0_3e1_un_octet_echappe_de_trop_et_le_second_n_est_pas_injecte(lm):
    a = de_cout(1, PLACE // 2, "2025-02-01")
    b = de_cout(2, PLACE - PLACE // 2 + 1, "2025-01-01")
    poser(lm["memoire"], a, b)
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(a) + comptes(0, 0, 1)


def test_v0_3e1_arret_au_premier_qui_ne_tient_pas_meme_si_un_plus_ancien_tiendrait(
    lm,
):
    # Q-B : fenetre contigue. Le plus ancien, court, tiendrait : il n'est pas rendu.
    recent = souv(1, "2025-03-01")
    trop = gros(2, "2025-02-01")
    ancien = souv(3, "2025-01-01")
    poser(lm["memoire"], recent, trop, ancien)
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(recent) + comptes(0, 0, 2)
    assert sess(3) not in texte
    assert comptes_au_journal(lm, texte, 1) == (1, 0, 0, 2)


def test_v0_3e1_le_plus_recent_au_maximum_est_injecte_seul(lm):
    # Adapte (decision K1) : le cas « plus recent trop grand, aucun souvenir » n'existe
    # plus ; le plus recent valide, au plus grand, est injecte, le suivant omis.
    grand = gros(1, "2025-03-01")
    poser(lm["memoire"], grand, souv(2, "2025-02-01"))
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(grand) + comptes(0, 0, 1)
    ligne_memoire(lm, None)
    assert comptes_au_journal(lm, texte, 1) == (1, 0, 0, 1)


@pytest.mark.parametrize(
    "car",
    ["é", '"', "\\", "\U0001f600"],
    ids=["accent", "guillemet", "barre", "astral"],
)
def test_v0_3e1_le_budget_se_compte_apres_echappement_externe(lm, car):
    # C5 : le second tiendrait compte en caracteres ou en octets UTF-8 du rendu, pas
    # une fois echappe dans l'objet ASCII ; il n'est pas injecte, l'objet tient.
    b = souv(2, "2025-01-01", positions=[car * 100])
    r = rendre_souvenir(b)
    brut = max(len(r), len(r.encode("utf-8")))
    assert brut < esc(r)  # donnee du banc : le caractere coute plus une fois echappe
    a = de_cout(1, PLACE - brut, "2025-02-01")
    poser(lm["memoire"], a, b)
    issue = appel(lm)
    texte = texte_de(issue)
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(a) + comptes(0, 0, 1)
    assert len(issue.stdout) <= select.PIPE_BUF


def test_v0_3e1_un_souvenir_riche_en_echappements_injecte_seul_tient_l_objet(lm):
    # C5 : riche en accents, guillemets, barres, astraux, au plus pres de la place.
    # Adapte (decision K1) : douze positions sont TROP_LONG a la construction ; le
    # banc garde le plus grand nombre de positions admis.
    melange = 'é"\\\U0001f600' * 15  # 60 caracteres
    n = POSITIONS_MAX
    while True:
        try:
            s = souv(1, positions=[melange] * n)
            break
        except mod_souvenirs.SouvenirInvalide as refus:
            assert refus.args == (mod_souvenirs.CodeSouvenir.TROP_LONG, "$")
            n -= 1
    assert n < POSITIONS_MAX  # donnee du banc : douze ne tenaient pas
    assert esc(rendre_souvenir(s)) <= PLACE
    poser(lm["memoire"], s)
    issue = appel(lm)
    texte = texte_de(issue)
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(s) + comptes(0, 0, 0)
    assert len(issue.stdout) <= select.PIPE_BUF and issue.stdout.isascii()


def test_v0_3e1_propriete_le_texte_est_celui_de_l_oracle(lm):
    # C3/C4/C5/C6 sur des memoires tirees (graine fixe) : couts melanges, petits,
    # moyens, trop grands, caracteres a echappement.
    tirage = random.Random(0x03E1)
    racine = lm["memoire"]
    for essai in range(30):
        rep = racine.parent / f"memoire_{essai}"
        rep.mkdir()
        rep.chmod(0o700)
        valides = []
        for i in range(tirage.randrange(0, 9)):
            date = f"2025-{tirage.randrange(1, 13):02d}-{tirage.randrange(1, 29):02d}"
            genre = tirage.choice(["petit", "moyen", "gros", "echappe"])
            j = essai * 100 + i
            if genre == "petit":
                s = souv(j, date)
            elif genre == "moyen":
                s = de_cout(j, tirage.randrange(PLACE // 6, PLACE // 2), date)
            elif genre == "gros":
                s = gros(j, date)
            else:
                car = tirage.choice(["é", '"', "\\", "\U0001f600"])
                s = souv(j, date, positions=[car * tirage.randrange(1, POSITION_MAX)])
            valides.append(s)
        poser(rep, *valides)
        issue = appel(lm, memoire=rep)
        texte = texte_de(issue)
        assert texte == attendu(recents(valides)), essai
        comptes_au_journal(lm, texte, injectes(recents(valides)))


# --- C6 : comptes ----------------------------------------------------------------------


def _deposer(rep, nom, octets, mode=0o400):
    chemin = rep / nom
    chemin.write_bytes(octets)
    chemin.chmod(mode)
    return chemin


def test_v0_3e1_comptes_doublons_ecartes_omis_exacts(lm):
    m = lm["memoire"]
    valides = poser(m, *(souv(i, f"2025-01-{i + 10:02d}") for i in range(7)))
    # DOUBLON : deux noms pour une session -> D = 2, aucun des deux lu.
    double = souv(0x77, "2025-06-01")
    canon = mod_souvenirs.canonique_souvenir(double)
    _deposer(m, f"2025-06-01_{sess(0x77)}.json", canon)
    _deposer(m, f"2025-06-02_{sess(0x77)}.json", canon)
    # Autres ecarts, tous plus recents que les valides (donc lus) : nom hors
    # grammaire, mode, JSON, et un nom futur (jamais lu).
    _deposer(m, "pas-un-souvenir.txt", b"x")
    _deposer(m, f"2025-07-01_{sess(0x78)}.json", b"{", mode=0o400)
    s = souv(0x79, "2025-07-02")
    _deposer(
        m, mod_souvenirs.nom_souvenir(s), mod_souvenirs.canonique_souvenir(s), 0o600
    )
    futur = souv(0x7A, "9999-01-01")
    _deposer(m, mod_souvenirs.nom_souvenir(futur), b"{}")
    texte = texte_de(appel(lm))
    assert texte == attendu(recents(valides), doublons=2, ecartes=4)
    assert texte.endswith(comptes(2, 4, 2))
    assert comptes_au_journal(lm, texte, 5) == (5, 2, 4, 2)
    # Ni nom, ni session, ni date d'un ecarte dans le texte.
    for marque in (sess(0x77), sess(0x78), sess(0x79), sess(0x7A), "pas-un-souvenir"):
        assert marque not in texte
    assert "9999" not in texte


def test_v0_3e1_un_ecart_ne_prend_pas_la_place_d_un_valide(lm):
    m = lm["memoire"]
    valides = poser(m, *(souv(i, f"2025-01-{i + 10:02d}") for i in range(6)))
    _deposer(m, f"2025-02-01_{sess(0x55)}.json", b"[]")  # le plus recent, invalide
    texte = texte_de(appel(lm))
    assert texte == attendu(recents(valides), ecartes=1)
    assert texte.endswith(comptes(0, 1, 1))
    assert comptes_au_journal(lm, texte, 5) == (5, 0, 1, 1)


# --- C8 : echecs du repertoire ---------------------------------------------------------


def _echec(lm, code):
    issue = appel(lm)
    assert texte_de(issue) == CONSTANTES[code]
    ligne = ligne_memoire(lm, code)
    assert ligne["empreinte_entree"] == ABSENT
    if code != "erreur_interne":
        assert ligne["principal"] == "sophia"
        assert ligne["session"] == tcs.SESSION_ID
    return issue


def test_v0_3e1_memoire_absente(lm):
    lm["memoire"].rmdir()
    _echec(lm, "memoire_absente")


def test_v0_3e1_memoire_dont_un_ancetre_manque_est_absente(lm):
    lm["memoire"] = lm["memoire"] / "nulle" / "part"
    _echec(lm, "memoire_absente")


def test_v0_3e1_memoire_lien_vers_un_repertoire_prive_est_refusee(lm):
    vraie = lm["memoire"]
    poser(vraie, souv(1, resume=TEMOIN))
    lien = vraie.parent / "lien"
    lien.symlink_to(vraie)
    lm["memoire"] = lien
    issue = _echec(lm, "memoire_refusee")
    assert TEMOIN not in issue.stdout


def test_v0_3e1_memoire_qui_n_est_pas_un_repertoire_est_refusee(lm):
    lm["memoire"].rmdir()
    lm["memoire"].write_bytes(b"")
    lm["memoire"].chmod(0o600)
    _echec(lm, "memoire_refusee")


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o770, 0o701])
def test_v0_3e1_memoire_non_privee_est_refusee(lm, mode):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    lm["memoire"].chmod(mode)
    issue = _echec(lm, "memoire_refusee")
    assert TEMOIN not in issue.stdout


def test_v0_3e1_au_dela_de_max_entrees_trop_entrees(lm, monkeypatch):
    # MAX_ENTREES abaisse : le meme chemin que 10 001 entrees, sans les creer.
    poser(lm["memoire"], *(souv(i, resume=TEMOIN) for i in range(4)))
    monkeypatch.setattr(mod_souvenirs, "MAX_ENTREES", 3)
    issue = _echec(lm, "trop_entrees")
    assert TEMOIN not in issue.stdout


def test_v0_3e1_a_max_entrees_exactement_injecte(lm, monkeypatch):
    monkeypatch.setattr(mod_souvenirs, "MAX_ENTREES", 3)
    valides = poser(lm["memoire"], *(souv(i, f"2025-01-0{i + 1}") for i in range(3)))
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + "".join(
        rendre_souvenir(s) for s in recents(valides)
    ) + comptes(0, 0, 0)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits du repertoire")
def test_v0_3e1_memoire_illisible_reelle_est_memoire_panne(lm):
    # Une OSError reelle (EACCES) : repertoire prive mais sans lecture.
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    lm["memoire"].chmod(0o300)
    try:
        issue = _echec(lm, "memoire_panne")
    finally:
        lm["memoire"].chmod(0o700)
    assert TEMOIN not in issue.stdout


@pytest.mark.parametrize(
    ("erreur", "code"),
    [
        (OSError(errno.EIO, TEMOIN), "memoire_panne"),
        (PermissionError(errno.EACCES, TEMOIN), "memoire_panne"),
        (FileNotFoundError(errno.ENOENT, TEMOIN), "memoire_panne"),
        (SouvenirIllisible(CodeIllisible.MEMOIRE_PANNE, errno.EIO), "memoire_panne"),
        (SouvenirIllisible(CodeIllisible.MEMOIRE_RETIREE), "memoire_retiree"),
        (SouvenirIllisible(CodeIllisible.MEMOIRE_ABSENTE), "memoire_absente"),
        (SouvenirIllisible(CodeIllisible.MEMOIRE), "memoire_refusee"),
        (SouvenirIllisible(CodeIllisible.TROP_ENTREES), "trop_entrees"),
        (RuntimeError(TEMOIN), "erreur_interne"),
        (ValueError(TEMOIN), "erreur_interne"),
    ],
    ids=[
        "oserror-eio",
        "permission",
        "absent-enoent",
        "illisible-panne",
        "illisible-retiree",
        "illisible-absente",
        "illisible-memoire",
        "illisible-trop",
        "runtime",
        "valeur",
    ],
)
def test_v0_3e1_l_echec_de_la_relecture_remonte_en_constante_et_motif(
    lm, monkeypatch, erreur, code
):
    # La dependance echoue : l'echec remonte, ferme et signale, jamais avale.
    poser(lm["memoire"], souv(1, resume="present"))
    monkeypatch.setattr(mod_souvenirs, "relire_souvenirs", lever(erreur))
    issue = _echec(lm, code)
    assert TEMOIN not in issue.stdout
    assert TEMOIN.encode() not in tcs.octets_journal(lm)


def test_v0_3e1_erreur_interne_la_session_validee_et_aucun_autre_champ_borne(
    lm, monkeypatch
):
    # S4 : la session, seule, pour que la ligne dise quelle conversation a commence.
    monkeypatch.setattr(mod_souvenirs, "relire_souvenirs", lever(RuntimeError(TEMOIN)))
    appel(lm)
    ligne = ligne_memoire(lm, "erreur_interne")
    assert ligne["session"] == tcs.SESSION_ID
    for champ in ("appelant", "outil", "mode", "empreinte_entree", "tool_use_id"):
        assert ligne[champ] == ABSENT, champ


def test_v0_3e1_un_module_souvenirs_qui_ne_s_importe_pas_donne_erreur_interne(
    lm, monkeypatch
):
    monkeypatch.setitem(sys.modules, "sophia.souvenirs", None)
    monkeypatch.delattr("sophia.souvenirs", raising=False)
    assert texte_de(appel(lm)) == CONSTANTES["erreur_interne"]
    ligne_memoire(lm, "erreur_interne")


def test_v0_3e1_echec_en_processus_par_l_argv(lm, tmp_path):
    # C8 de bout en bout : argv reel, memoire absente.
    lm["memoire"].rmdir()
    fini = lancer(lm, tmp_path, argv_memoire(lm))
    assert (fini.returncode, fini.stderr) == (0, b"")
    assert tcs._contexte(fini.stdout.decode("ascii")) == CONSTANTES["memoire_absente"]
    ligne_memoire(lm, "memoire_absente")


# --- C10 : rien sur stdout -------------------------------------------------------------


def test_v0_3e1_entree_invalide_rien_et_ligne_debut_memoire(lm):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    issue = appel(lm, b"{")
    assert texte_de(issue) is None
    ligne_memoire(lm, "entree_invalide")


@pytest.mark.parametrize(
    "modif",
    [{"agent_type": "lecteur"}, {"agent_id": "a1"}, {"agent_type": tcs._SANS}],
    ids=["lecteur", "sous-agent", "sans-type"],
)
def test_v0_3e1_appelant_non_reconnu_rien_et_ligne_debut_memoire(lm, modif):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    issue = appel(lm, tcs.donnees(**modif))
    assert texte_de(issue) is None
    ligne_memoire(lm, "appelant_inconnu")


def test_v0_3e1_journal_indisponible_avant_reconnaissance_rien(lm):
    assert texte_de(appel(lm, b"{", lire_attributs=tcs.sans_append)) is None
    autre = tcs.donnees(agent_type="lecteur")
    assert texte_de(appel(lm, autre, lire_attributs=tcs.sans_append)) is None


def _argv_malformes(lm):
    base = argv_memoire(lm)
    m = str(lm["memoire"])
    s = str(lm["sorties"])
    doc = "a" * 64 + ".pdf"
    return {
        "lecteur": argv_memoire(lm, principal="lecteur"),
        "comptable": argv_memoire(lm, principal="comptable"),
        "relatif": argv_memoire(lm, memoire="memoire"),
        "point": argv_memoire(lm, memoire="./memoire"),
        "vide": argv_memoire(lm, memoire=""),
        "repete": [*base, "--memoire", m],
        "avec_sorties_apres": [*base, "--sorties", s],
        "avec_sorties_avant": [*base[:7], "--sorties", s, "--memoire", m],
        "mal_place": [*base[:5], "--memoire", m, "--principal", "sophia"],
        "option_voisine": [*base[:7], "--memoir", m],
        "sans_valeur": base[:8],
        "document": [*base, "--document", doc],
        "document_lecteur": [
            *argv_memoire(lm, principal="lecteur")[:7],
            "--document",
            doc,
            "--memoire",
            m,
        ],
    }


def test_v0_3e1_argv_hors_forme_rien_sur_stdout_et_aucune_ligne(lm, tmp_path):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    tcs.poser_valides(lm["sorties"], 1)
    for cas, argv in _argv_malformes(lm).items():
        fini = lancer(lm, tmp_path, argv)
        assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b""), cas
        assert tcs.octets_journal(lm) == b"", cas


@pytest.mark.parametrize("evenement", tcs.AUTRES)
def test_v0_3e1_memoire_sur_un_autre_evenement_refuse_comme_un_argv_malforme(
    lm, tmp_path, evenement
):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    entree = tcs.brut(
        tcs.donnees(
            hook_event_name=evenement,
            tool_name="Read",
            tool_input={"file_path": "/x"},
            tool_use_id="toolu_1",
        )
    )
    for principal in ("sophia", "lecteur"):
        argv = [evenement, *argv_memoire(lm, principal=principal)[1:]]
        fini = lancer(lm, tmp_path, argv, entree)
        assert b"Traceback" not in fini.stderr
        assert TEMOIN.encode() not in fini.stdout
        assert tcs.octets_journal(lm) == b"", principal
        if evenement == "PermissionRequest":
            assert (fini.returncode, fini.stdout.decode()) == (0, cc.REFUS_PERMISSION)
        elif evenement in ("PostToolUse", "PostToolUseFailure", "StopFailure"):
            assert (fini.returncode, fini.stdout) == (0, b"")
        else:
            assert (fini.returncode, fini.stdout) == (2, b"")
            assert fini.stderr.decode().startswith("sophia: refus")


@pytest.mark.parametrize(
    "kw",
    [
        {"memoire": "relatif"},
        {"memoire": "/chaine/et/non/path"},
        {"principal": "lecteur"},
        {"document": "a" * 64 + ".pdf"},
        {"sorties": "SORTIES"},
    ],
    ids=["relatif", "chaine", "lecteur", "document", "avec-sorties"],
)
def test_v0_3e1_traiter_hors_forme_n_injecte_rien(lm, kw):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    kw = dict(kw)
    if kw.get("memoire") == "relatif":
        kw["memoire"] = Path("memoire")
    if kw.get("sorties") == "SORTIES":
        kw["sorties"] = lm["sorties"]
    issue = appel(lm, **kw)
    assert issue.stdout == "" and TEMOIN not in issue.stderr
    assert all(x["motif"] != ABSENT for x in tcs.lignes_journal(lm))


def test_v0_3e1_rendu_au_dela_de_l_echeance_rien_code_0(lm, monkeypatch, capfd):
    monkeypatch.setattr(cc, "ECHEANCE_S", 0.3)
    monkeypatch.setattr(
        mod_souvenirs, "relire_souvenirs", lambda *a, **k: time.sleep(30)
    )
    poser(lm["memoire"], souv(1))
    code, out, err, duree = tcs._main_en_processus(
        monkeypatch, capfd, argv_memoire(lm), tcs.brut(tcs.donnees())
    )
    assert (code, out, err) == (0, "", "")
    assert duree < 10
    assert tcs.octets_journal(lm) == b""


def test_v0_3e1_temoin_sous_l_echeance_injecte_par_main(lm, monkeypatch, capfd):
    monkeypatch.setattr(cc, "ECHEANCE_S", 5.0)
    valides = poser(lm["memoire"], souv(1))
    code, out, err, _ = tcs._main_en_processus(
        monkeypatch, capfd, argv_memoire(lm), tcs.brut(tcs.donnees())
    )
    assert (code, err) == (0, "")
    assert tcs._contexte(out) == attendu(valides)


# --- C11 : memoire non modifiee ---------------------------------------------------------


def test_v0_3e1_la_memoire_n_est_pas_modifiee(lm, tmp_path):
    m = lm["memoire"]
    poser(
        m, *(souv(i, f"2025-01-{i + 1:02d}") for i in range(7)), gros(9, "2025-03-01")
    )
    double = mod_souvenirs.canonique_souvenir(souv(0x77))
    _deposer(m, f"2025-06-01_{sess(0x77)}.json", double)
    _deposer(m, f"2025-06-02_{sess(0x77)}.json", double)
    _deposer(m, "intrus.txt", b"x", mode=0o644)
    avant = instantane(m)
    time.sleep(0.01)  # une mtime reecrite differerait d'au moins ce pas
    appel(lm)
    lancer(lm, tmp_path, argv_memoire(lm))
    assert instantane(m) == avant


# --- C12 : non-regression du chemin --sorties ------------------------------------------

# Empreinte de stdout rendue par main@692458d (avant V0-3e1) pour la memoire de
# sorties ci-dessous (trois valides et une ecartee) : figee une fois par ce code-la
# (git archive HEAD, traiter en processus, 2026-11-18) ; la meme mesure sur le lot
# donne la meme empreinte, 909 octets.
STDOUT_SORTIES_AVANT = (
    "d858518d9b72d27c857658aeb7ca74f22bc1b47f2cad7c2c883509d678c1cf64"
)


def test_v0_3e1_c12_le_chemin_sorties_rend_le_meme_octet_a_octet(lm):
    tcs.poser_valides(lm["sorties"], 3)
    tcs.poser(
        lm["sorties"],
        tcs.nom(9),
        tcs.canon(tcs.autre(emetteur_id="e" * 8)),
        ns=1_700_000_000_000_000_000 + 9 * 10**9,
    )
    poser(lm["memoire"], souv(1, resume=TEMOIN))  # une memoire voisine n'y change rien
    issue = tcs.session(lm)
    assert (issue.code, issue.stderr) == (0, "")
    assert len(issue.stdout) == 909
    assert hashlib.sha256(issue.stdout.encode()).hexdigest() == STDOUT_SORTIES_AVANT
    (ligne,) = tcs.lignes_journal(lm)
    assert ligne["evenement"] == "debut_session"
    assert TEMOIN not in issue.stdout


@pytest.mark.parametrize("code", ["sorties_refusees", "trop_entrees"])
def test_v0_3e1_c12_les_constantes_des_sorties_gardent_la_cle_sorties(
    lm, monkeypatch, code
):
    from sophia import sorties as mod_sorties
    from sophia.sorties import CodeIllisible as CodeSorties
    from sophia.sorties import SortieIllisible

    erreur = SortieIllisible(
        CodeSorties.SORTIES if code == "sorties_refusees" else CodeSorties.TROP_ENTREES
    )
    monkeypatch.setattr(mod_sorties, "rendre_sorties", lever(erreur))
    issue = tcs.session(lm)
    assert tcs.contexte(issue) == tcs.CONSTANTES[code]
    (ligne,) = tcs.lignes_journal(lm)
    assert (ligne["evenement"], ligne["motif"]) == ("debut_session", code)


def test_v0_3e1_c12_journal_indisponible_des_sorties_garde_la_cle_sorties(lm):
    tcs.poser_valides(lm["sorties"], 1)
    issue = tcs.session(lm, lire_attributs=tcs.sans_append)
    assert tcs.contexte(issue) == tcs.CONSTANTES["journal_indisponible"]


# --- C13 : apres oubli ---------------------------------------------------------------


def test_v0_3e1_apres_oubli_le_souvenir_n_est_plus_injecte(lm):
    garde, oublie = poser(
        lm["memoire"], souv(1, "2025-01-01"), souv(2, "2025-02-01", resume=TEMOIN)
    )
    assert TEMOIN in texte_de(appel(lm))
    oublier_souvenir(lm["memoire"], oublie.session, journaliser=lambda: None)
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(garde) + comptes(0, 0, 0)
    assert TEMOIN not in texte and oublie.session not in texte


# --- Correctifs de relecture V0-3e1 : comptes, C12 du journal, K3 ---------------------


def test_v0_3e1c_un_compte_au_dela_de_la_borne_du_journal_est_erreur_interne(
    lm, monkeypatch
):
    # Un compte hors [0, COMPTE_MAX] ne s'ecrit pas : la ligne de succes est refusee
    # a la construction, l'echec reste ferme (`erreur_interne`), aucun souvenir ne sort.
    from sophia import journal as mod_journal

    poser(
        lm["memoire"], *(souv(i, f"2025-01-0{i + 1}", resume=TEMOIN) for i in range(3))
    )
    monkeypatch.setattr(mod_journal, "COMPTE_MAX", 2)
    issue = appel(lm)
    assert texte_de(issue) == CONSTANTES["erreur_interne"]
    assert TEMOIN not in issue.stdout
    ligne_memoire(lm, "erreur_interne")


def test_v0_3e1c_souvenirs_session_au_dela_de_max_rendus_est_erreur_interne(
    lm, monkeypatch
):
    # K3 sans garde d'import : la constante hors borne echoue ferme sur ce seul
    # debut de memoire.
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    monkeypatch.setattr(cc, "SOUVENIRS_SESSION", mod_souvenirs.MAX_RENDUS + 1)
    issue = appel(lm)
    assert texte_de(issue) == CONSTANTES["erreur_interne"]
    assert TEMOIN not in issue.stdout
    ligne_memoire(lm, "erreur_interne")


def test_v0_3e1c_k3_souvenirs_session_tient_dans_max_rendus():
    assert type(cc.SOUVENIRS_SESSION) is int
    assert 0 <= cc.SOUVENIRS_SESSION <= mod_souvenirs.MAX_RENDUS


def test_v0_3e1c_k3_max_entrees_tient_dans_la_borne_des_comptes():
    # Chaque compte est au plus MAX_ENTREES (au-dela, trop_entrees) : il doit
    # s'ecrire au journal.
    from sophia import journal as mod_journal

    assert mod_souvenirs.MAX_ENTREES <= mod_journal.COMPTE_MAX


def test_v0_3e1c_k3_charger_le_crochet_ne_charge_pas_souvenirs(tmp_path):
    fini = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys, sophia.crochet_claude_code; "
            + "print('sophia.souvenirs' in sys.modules)",
        ],
        capture_output=True,
        timeout=tcs.DELAI_PROCESSUS,
        cwd=tmp_path,
        env=tcs._environnement(tmp_path),
        check=False,
    )
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"False\n", b"")


# Le sous-processus du banc : un chercheur de modules en tete de `sys.meta_path` qui
# refuse `sophia.souvenirs`, puis `main` sur l'argv recu. Rien d'autre n'est touche.
AMORCE_SANS_SOUVENIRS = """
import sys


class Piege:
    def find_spec(self, nom, chemin=None, cible=None):
        if nom == "sophia.souvenirs":
            raise ImportError("TEMOIN_k3piege")
        return None


sys.meta_path.insert(0, Piege())

from sophia import crochet_claude_code as cc
from sophia.journal import FS_APPEND_FL

sys.exit(cc.main(sys.argv[1:], lire_attributs=lambda d: FS_APPEND_FL))
"""


def _sans_souvenirs(lm, tmp_path, argv, entree):
    amorce = tmp_path / "amorce_k3" / "amorce.py"
    amorce.parent.mkdir(exist_ok=True)
    amorce.write_text(AMORCE_SANS_SOUVENIRS)
    return subprocess.run(
        [sys.executable, "-I", str(amorce), *argv],
        input=entree,
        capture_output=True,
        timeout=tcs.DELAI_PROCESSUS,
        cwd=lm["execution"],
        env=tcs._environnement(tmp_path),
        check=False,
    )


def _avant_outil(outil, tool_input):
    return tcs.brut(
        {
            "session_id": tcs.SESSION_ID,
            "transcript_path": "/tmp/transcript.jsonl",
            "cwd": "/tmp",
            "permission_mode": "dontAsk",
            "hook_event_name": "PreToolUse",
            "tool_name": outil,
            "tool_input": tool_input,
            "tool_use_id": "toolu_k3",
            "agent_type": "sophia",
        }
    )


def _argv_sept(lm, evenement):
    return [
        evenement,
        "--execution",
        str(lm["execution"]),
        "--journal",
        str(lm["journal"]),
        "--principal",
        "sophia",
    ]


def test_v0_3e1c_k3_sans_souvenirs_les_autres_hooks_fonctionnent(lm, tmp_path):
    # PreToolUse permis (delegation) et refuse (Bash), puis le debut de session des
    # sorties : chacun rend son issue ordinaire et ecrit sa ligne.
    deleguer = _avant_outil(
        "Agent",
        {
            "description": "lire",
            "prompt": "lis le releve",
            "subagent_type": "comptable",
            "run_in_background": False,
        },
    )
    permis = _sans_souvenirs(lm, tmp_path, _argv_sept(lm, "PreToolUse"), deleguer)
    assert (permis.returncode, permis.stderr) == (0, b""), permis.stderr[-300:]
    bash = _avant_outil("Bash", {"command": "ls"})
    refuse = _sans_souvenirs(lm, tmp_path, _argv_sept(lm, "PreToolUse"), bash)
    assert refuse.returncode == 2
    assert refuse.stderr.startswith(b"sophia: refus "), refuse.stderr[-300:]
    tcs.poser_valides(lm["sorties"], 1)
    sorties = _sans_souvenirs(
        lm, tmp_path, tcs.argv_session(lm), tcs.brut(tcs.donnees())
    )
    assert (sorties.returncode, sorties.stderr) == (0, b"")
    texte = tcs._contexte(sorties.stdout.decode("ascii"))
    assert texte is not None and '"code"' not in texte
    lignes = tcs.lignes_journal(lm)
    assert [(x["evenement"], x["verdict"]) for x in lignes] == [
        ("avant_outil", "permis"),
        ("avant_outil", "refuse"),
        ("debut_session", "constate"),
    ]
    assert lignes[2]["motif"] == ABSENT
    assert all(b"TEMOIN_k3piege" not in f.stderr for f in (permis, refuse, sorties))


def test_v0_3e1c_k3_sans_souvenirs_debut_memoire_rend_erreur_interne(lm, tmp_path):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    fini = _sans_souvenirs(lm, tmp_path, argv_memoire(lm), tcs.brut(tcs.donnees()))
    assert (fini.returncode, fini.stderr) == (0, b"")
    assert fini.stdout == objet(CONSTANTES["erreur_interne"])
    assert TEMOIN.encode() not in fini.stdout
    ligne = ligne_memoire(lm, "erreur_interne")
    assert ligne["empreinte_entree"] == ABSENT


# Ligne de journal du chemin --sorties rendue par main@692458d (avant V0-3e1) pour la
# memoire de sorties de `test_v0_3e1_c12_le_chemin_sorties_rend_le_meme_octet_a_octet`,
# `t` remplace par « T » : mesuree une fois par ce code-la (git archive HEAD dans un
# repertoire temporaire, meme banc, 2026-11-18). Aucune cle `comptes`.
LIGNE_SORTIES_AVANT = (
    b'{"v":3,"t":"2001-02-03T04:05:06Z","evenement":"debut_session",'
    b'"session":"5e5510e0-0000-4000-8000-0000000005b1","principal":"sophia",'
    b'"appelant":"principal","outil":"-","classe":"sans_objet","verdict":"constate",'
    b'"motif":"-","erreur":"-","mode":"-",'
    b'"empreinte_entree":'
    b'"bedf0ad15fd1a72076489281a2732afb652f56222d141875b3839d9bf5357ffb",'
    b'"tool_use_id":"-",'
    b'"prec":"0000000000000000000000000000000000000000000000000000000000000000"}\n'
)


def test_v0_3e1c_c12_la_ligne_du_chemin_sorties_est_celle_d_avant_le_lot(lm):
    tcs.poser_valides(lm["sorties"], 3)
    tcs.poser(
        lm["sorties"],
        tcs.nom(9),
        tcs.canon(tcs.autre(emetteur_id="e" * 8)),
        ns=1_700_000_000_000_000_000 + 9 * 10**9,
    )
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    # Horloge fixee (lot Residus, R-b4) : la ligne entiere se compare, `t` compris.
    issue = tcs.session(lm, horodater=lambda: "2001-02-03T04:05:06Z")
    assert (issue.code, issue.stderr) == (0, "")
    brut = tcs.octets_journal(lm)
    assert brut == LIGNE_SORTIES_AVANT
    assert b"comptes" not in brut


# --- V0-3e1 correctifs, decision K1 : la borne RENDU_MAX (contrat B1-B6) ---------------
# Registre sophia-v0-3, « Decision personne K1 », « Correctifs passe hostile 1 V0-3e1 /
# CONTRAT observable ». Constante recopiee, pas importee ; calibrage des souvenirs par
# `a_cout` de test_souvenirs (rendu mesure a l'unite echappee).

from test_souvenirs import BORNES, a_cout, sans_regle

RENDU_MAX_CONTRAT = 3851


def test_v0_3e1k_b1_la_place_du_contrat_est_rendu_max_exactement():
    # Egalite, pas seulement >= : la borne est serree sur la place.
    assert PLACE == RENDU_MAX_CONTRAT == mod_souvenirs.RENDU_MAX
    m = mod_souvenirs.MAX_ENTREES
    place = (
        select.PIPE_BUF
        - len(cc.injection(cc.EN_TETE_MEMOIRE))
        - cc._echappee(cc._comptes_memoire(m, m, m))
    )
    assert place == mod_souvenirs.RENDU_MAX


def _cout_oracle(c: str) -> int:
    """RFC 8259 et `json.dumps(ensure_ascii=True)` : `"` `\\` et les cinq controles
    courts en 2, le reste de 0x20..0x7E en 1, tout autre BMP en `\\uXXXX`, au-dela une
    paire de substitution."""
    if c in '"\\\n\r\t\b\f':
        return 2
    o = ord(c)
    if 0x20 <= o <= 0x7E:
        return 1
    return 6 if o < 0x10000 else 12


def test_v0_3e1k_b2_longueur_echappee_est_l_echappee_du_crochet():
    echantillon = [
        "",
        "a",
        'é"\\\U0001f600',
        "\ufe68\uff02\uff3c\u201c\u201d\u2028\u2029\u200b\ufeff",  # sosies, invisibles
        "".join(map(chr, range(0x20))) + "\x7f\x80\x9f",  # controles
        "e\u0301\u0300",  # combinants
        "𐏿",  # substitutions isolees
    ]
    for debut in range(0, 0x110000, 0x400):  # tout l'espace des points de code
        echantillon.append(
            "".join(map(chr, range(debut, min(debut + 0x400, 0x110000))))
        )
    tirage = random.Random(0xB2)
    for _ in range(300):
        echantillon.append(
            "".join(
                chr(tirage.randrange(0x110000)) for _ in range(tirage.randrange(64))
            )
        )
    for texte in echantillon:
        attendu = sum(_cout_oracle(c) for c in texte)
        assert mod_souvenirs.longueur_echappee(texte) == attendu, repr(texte[:8])
        assert cc._echappee(texte) == attendu, repr(texte[:8])


@pytest.mark.parametrize("cas", list(BORNES))
def test_v0_3e1k_b3_un_souvenir_a_la_borne_s_injecte_seul_sous_pipe_buf(lm, cas):
    car, positions, affirmations, session = BORNES[cas]
    s = mod_souvenirs.valider_souvenir(
        a_cout(
            RENDU_MAX_CONTRAT,
            car,
            positions,
            affirmations,
            date="2025-06-01",
            session=session,
        )
    )
    r = rendre_souvenir(s)
    assert esc(r) == RENDU_MAX_CONTRAT
    # La relation qui garantit « tout souvenir admis tient » : seul, avec la ligne de
    # comptes au maximum, son objet fait PIPE_BUF octets, pas un de plus.
    m = MAX_ENTREES
    assert len(objet(EN_TETE_CONTRAT + r + comptes(m, m, m))) == select.PIPE_BUF
    ancien = souv(2, "2025-01-01")
    poser(lm["memoire"], s, ancien)
    issue = appel(lm)
    texte = texte_de(issue)
    assert texte == EN_TETE_CONTRAT + r + comptes(0, 0, 1)
    assert len(issue.stdout.encode("ascii")) <= select.PIPE_BUF
    assert comptes_au_journal(lm, texte, 1) == (1, 0, 0, 1)


@pytest.mark.parametrize("car", ["x", "é", "\U0001f600"])
def test_v0_3e1k_b4_un_fichier_trop_long_pose_a_la_main_est_ecarte_le_suivant_injecte(
    lm, car
):
    m = lm["memoire"]
    trop = sans_regle(
        a_cout(RENDU_MAX_CONTRAT + 1, car, POSITIONS_MAX, date="2025-03-01")
    )
    _deposer(
        m, mod_souvenirs.nom_souvenir(trop), mod_souvenirs.canonique_souvenir(trop)
    )
    suivant = gros(2, "2025-02-01")  # au maximum : l'ecart ne lui a rien pris
    poser(m, suivant, souv(3, "2025-01-01"))
    issue = appel(lm)
    texte = texte_de(issue)
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(suivant) + comptes(0, 1, 1)
    assert trop.session not in issue.stdout
    ligne_memoire(lm, None)  # un succes : pas d'arret
    assert comptes_au_journal(lm, texte, 1) == (1, 0, 1, 1)


@pytest.mark.parametrize("resume_max", [64, 2000, 100_000])
def test_v0_3e1k_b5_le_plus_recent_valide_est_toujours_injecte(
    lm, monkeypatch, resume_max
):
    # K1 ferme quelle que soit RESUME_MAX : quel que soit son cout, le plus recent
    # valide ouvre le texte ; un suivant au maximum ne tient jamais derriere lui.
    monkeypatch.setattr(mod_souvenirs, "RESUME_MAX", resume_max)
    for k, cout in enumerate([PLACE, PLACE - 1, PLACE - 12, PLACE // 2, 200]):
        rep = lm["memoire"].parent / f"memoire_b5_{k}"
        rep.mkdir()
        rep.chmod(0o700)
        recent = de_cout(10 + k, cout, "2025-03-01")
        poser(rep, recent, gros(20 + k, "2025-02-01"))
        texte = texte_de(appel(lm, memoire=rep))
        assert texte == EN_TETE_CONTRAT + rendre_souvenir(recent) + comptes(0, 0, 1), k


def _espion_relecture(monkeypatch):
    appels = []
    vraie = mod_souvenirs.relire_souvenirs

    def espion(*a, **k):
        appels.append(a)
        return vraie(*a, **k)

    monkeypatch.setattr(mod_souvenirs, "relire_souvenirs", espion)
    return appels


@pytest.mark.parametrize("retrecir", ["rendu_max_plus_un", "en_tete_allonge"])
def test_v0_3e1k_b6_place_sous_rendu_max_erreur_interne_avant_relecture(
    lm, monkeypatch, retrecir
):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    appels = _espion_relecture(monkeypatch)
    if retrecir == "rendu_max_plus_un":
        monkeypatch.setattr(mod_souvenirs, "RENDU_MAX", RENDU_MAX_CONTRAT + 1)
    else:
        monkeypatch.setattr(cc, "EN_TETE_MEMOIRE", cc.EN_TETE_MEMOIRE + "x")
    issue = appel(lm)
    assert texte_de(issue) == CONSTANTES["erreur_interne"]
    assert TEMOIN not in issue.stdout
    ligne_memoire(lm, "erreur_interne")
    assert appels == []
    with pytest.raises(ValueError):
        cc._rendre_memoire(lm["memoire"])
    assert appels == []


def test_v0_3e1k_b6_place_sous_rendu_max_passe_avant_la_memoire_absente(
    lm, monkeypatch
):
    lm["memoire"].rmdir()
    monkeypatch.setattr(mod_souvenirs, "RENDU_MAX", RENDU_MAX_CONTRAT + 1)
    assert texte_de(appel(lm)) == CONSTANTES["erreur_interne"]
    ligne_memoire(lm, "erreur_interne")


def test_v0_3e1k_b6_temoin_une_place_au_dessus_de_la_borne_est_admise(lm, monkeypatch):
    # Le refus porte sur place < RENDU_MAX, pas sur l'inegalite.
    s = souv(1, resume=TEMOIN)
    poser(lm["memoire"], s)
    appels = _espion_relecture(monkeypatch)
    monkeypatch.setattr(mod_souvenirs, "RENDU_MAX", RENDU_MAX_CONTRAT - 1)
    texte = texte_de(appel(lm))
    assert texte == EN_TETE_CONTRAT + rendre_souvenir(s) + comptes(0, 0, 0)
    assert len(appels) == 1


# --- V0-3e2 : le crochet sur l'argv que rend `rendre_hooks` -------------------------
#
# N4 (registre sophia-v0-3, cadrage V0-3e) : un argv rendu derive de la forme admise
# ferait refuser le hook en silence (code 0, rien) ; seul un banc qui lance le crochet
# sur l'argv RENDU le voit. C10 corrige (passe hostile 1 V0-3e1, H2) : sous
# `--memoire`, PermissionRequest/PreToolUse/ConfigChange rendent leur refus habituel,
# octet pour octet celui de `--sorties` ; les autres evenements, rien.

COMMANDE_RENDUE = (
    "/opt/sophia/venv/bin/python",
    "-I",
    "-m",
    "sophia.crochet_claude_code",
)


def argv_rendus(lm):
    """(argv du hook des sorties, argv du hook de la memoire), tels que rendus, sans
    la commande : ce qui suit `-m sophia.crochet_claude_code`."""
    from sophia.rendu_claude_code import rendre_hooks

    hooks = rendre_hooks(
        COMMANDE_RENDUE,
        execution=lm["execution"],
        journal=lm["journal"],
        principal="sophia",
        sorties=lm["sorties"],
        memoire=lm["memoire"],
    )
    h_s, h_m = hooks[DEBUT][0]["hooks"]
    debut = len(COMMANDE_RENDUE) - 1
    return h_s["args"][debut:], h_m["args"][debut:]


def test_v0_3e2_n4_le_crochet_en_processus_injecte_sur_l_argv_rendu(lm, tmp_path):
    _, argv = argv_rendus(lm)
    fini = lancer(lm, tmp_path, argv)
    assert (fini.returncode, fini.stderr) == (0, b"")
    assert fini.stdout == objet(attendu([]))
    ligne_memoire(lm, None)


def test_v0_3e2_n4_les_deux_hooks_rendus_rendent_chacun_son_objet(lm, tmp_path):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    argv_s, argv_m = argv_rendus(lm)
    m = lancer(lm, tmp_path, argv_m)
    s = lancer(lm, tmp_path, argv_s)
    assert (m.returncode, m.stderr, s.returncode, s.stderr) == (0, b"", 0, b"")
    assert m.stdout == objet(attendu([souv(1, resume=TEMOIN)]))
    # Le hook des sorties n'emporte pas la memoire.
    assert s.stdout and TEMOIN.encode() not in s.stdout
    assert cc.EN_TETE_MEMOIRE.encode() not in s.stdout


ENTREE_OUTIL = {"tool_name": "Read", "tool_input": {"file_path": "/x"}}


@pytest.mark.parametrize("evenement", tcs.AUTRES)
def test_v0_3e2_c10_argv_rendu_sur_un_autre_evenement_comme_sous_sorties(
    lm, tmp_path, evenement
):
    poser(lm["memoire"], souv(1, resume=TEMOIN))
    entree = tcs.brut(
        tcs.donnees(hook_event_name=evenement, tool_use_id="toolu_1", **ENTREE_OUTIL)
    )
    argv_s, argv_m = argv_rendus(lm)
    sous_memoire = lancer(lm, tmp_path, [evenement, *argv_m[1:]], entree)
    sous_sorties = lancer(lm, tmp_path, [evenement, *argv_s[1:]], entree)
    vu = (sous_memoire.returncode, sous_memoire.stdout, sous_memoire.stderr)
    assert vu == (sous_sorties.returncode, sous_sorties.stdout, sous_sorties.stderr)
    assert TEMOIN.encode() not in sous_memoire.stdout
    assert tcs.octets_journal(lm) == b""
    if evenement == "PermissionRequest":
        assert vu[:2] == (0, cc.REFUS_PERMISSION.encode())
    elif evenement in ("PreToolUse", "ConfigChange"):
        assert vu[:2] == (2, b"")
        assert vu[2].decode().startswith("sophia: refus")
    else:
        assert vu == (0, b"", b"")


# --- M-b1 : ce qu'une version de retour doit savoir relire --------------------------------

# Octets figes, tels que M-b1 les ecrit : avec `dernier_tour` et, comme avant, sans. Toute
# version installee ensuite, un retour arriere compris, doit les injecter.
SOUVENIR_MB = (
    '{"affirmations_utilisateur":[{"date":"2025-06-02","texte":"les courges aiment le'
    ' compost"}],"date":"2025-06-02","dernier_tour":"2025-06-03T13:03:00.003Z",'
    '"positions_sophia":["Sophia a dout\u00e9 du calendrier."],"resume":"recit du'
    ' jardin","session":"5e55a01c-0000-4000-8000-0000000000c1"}'
).encode()
SOUVENIR_AVANT_MB = (
    b'{"affirmations_utilisateur":[],"date":"2025-06-01","positions_sophia":[],'
    b'"resume":"recit ancien","session":"5e55a01c-0000-4000-8000-0000000000c2"}'
)


def test_mb_retour_un_souvenir_neuf_et_un_ancien_restent_relisibles(lm):
    objets = [json.loads(o) for o in (SOUVENIR_MB, SOUVENIR_AVANT_MB)]
    for octets, o in zip((SOUVENIR_MB, SOUVENIR_AVANT_MB), objets, strict=True):
        fichier = lm["memoire"] / f"{o['date']}_{o['session']}.json"
        fichier.write_bytes(octets)
        fichier.chmod(0o400)
    texte = texte_de(appel(lm))
    ligne = ligne_memoire(lm, None)
    assert ligne["comptes"] == {"injectes": 2, "doublons": 0, "ecartes": 0, "omis": 0}
    assert "recit du jardin" in texte and "recit ancien" in texte
    # La forme ecrite n'a pas bouge non plus.
    relus = mod_souvenirs.relire_souvenirs(
        lm["memoire"], aujourd_hui=JOUR, maximum=N
    ).souvenirs
    assert [mod_souvenirs.canonique_souvenir(s) for s in relus] == [
        SOUVENIR_MB,
        SOUVENIR_AVANT_MB,
    ]
