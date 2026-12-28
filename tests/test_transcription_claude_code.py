"""Bancs de `sophia.transcription_claude_code`, ecrits depuis le contrat du registre
(`sophia-v0-3.md`, « Implementation V0-3c » -> CONTRAT OBSERVABLE, et le releve de
structure V0-3a sur echantillon), puis depuis le registre `sophia-memoire-auto.md`,
« CONTRAT DU SOUS-LOT M-a », point A (2026-12-27) : une forme de message inconnue est
une lacune comptee, le reste est rendu. Fixtures synthetiques fideles a la forme
relevee ; aucun contenu reel."""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import dataclasses
import errno
import gc
import itertools
import json
import os
import random
import sys
import traceback
from datetime import UTC, datetime, timedelta

import pytest
from test_resumeur_claude_code import monde  # noqa: F401 - fixture partagee

import sophia.transcription_claude_code as mod
from sophia.demandes import (
    Demande,
    DemandeDatee,
    demande_active,
)
from sophia.transcription_claude_code import (
    CodeTranscription as C,
)
from sophia.transcription_claude_code import (
    TranscriptionIllisible,
    demandes_humaines,
    lire_transcription,
)

SESSION = "975e5469-6d5b-4d2e-af28-ab3b4c824533"
SECRET = "SECRETXYZ-contenu-tiers"


def uid(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def ts(n: int, inverse: bool = False) -> str:
    minute = 40 - n if inverse else n
    return f"2026-11-16T13:{minute:02d}:00.{n:03d}Z"


def lg(n, parent, type_, horo=None, **extra):
    d = {
        "type": type_,
        "uuid": uid(n),
        "parentUuid": uid(parent) if parent else None,
        "sessionId": SESSION,
        "timestamp": horo or ts(n),
        "isSidechain": False,
        "version": "2.1.322",
        "cwd": "/tmp/p",
        "userType": "external",
        "entrypoint": "cli",
    }
    d.update(extra)
    return d


def humain(n, parent, texte, horo=None, **extra):
    return lg(
        n,
        parent,
        "user",
        horo,
        message={"role": "user", "content": texte},
        turnOrigin="human",
        origin={"kind": "human"},
        promptSource="typed",
        **extra,
    )


def sophia(n, parent, blocs, horo=None, **extra):
    if isinstance(blocs, str):
        blocs = [{"type": "text", "text": blocs}]
    return lg(
        n,
        parent,
        "assistant",
        horo,
        message={"role": "assistant", "content": blocs, "model": "m"},
        requestId="req_1",
        **extra,
    )


def sans(d, *cles):
    return {k: v for k, v in d.items() if k not in cles}


def base():
    """Racine (attachment), un tour humain, une reponse. Feuille = n3."""
    return [
        lg(1, None, "attachment", attachment={"type": "date"}),
        humain(2, 1, "Bonjour"),
        sophia(3, 2, "Salut"),
    ]


def nominal(inverse: bool = False, graine: int = 7):
    """Fixture fidele a l'echantillon, ordre de fichier melange, feuille (n18) en
    derniere ligne a uuid, metadonnees sans uuid dispersees."""
    t = lambda n: ts(n, inverse)
    chaine = [
        lg(
            1,
            None,
            "attachment",
            t(1),
            attachment={"type": "hook_additional_context", "content": ["SECRET-HOOK"]},
        ),
        humain(2, 1, "Bonjour", t(2)),
        sophia(
            3,
            2,
            [{"type": "thinking", "thinking": "PENSEE", "signature": "s"}],
            t(3),
        ),
        sophia(4, 3, "Salut A", t(4)),
        sophia(5, 4, "Salut B", t(5)),
        sophia(
            6,
            5,
            [{"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}}],
            t(6),
        ),
        lg(
            7,
            6,
            "user",
            t(7),
            message={
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": "OUTIL-RESULTAT",
                    }
                ],
            },
            toolUseResult="x",
            sourceToolAssistantUUID=uid(6),
        ),
        sophia(8, 7, "Apres outil", t(8)),
        lg(9, 8, "system", t(9), subtype="turn_duration", durationMs=1.5),
        humain(10, 9, "Deuxieme", t(10)),
        sophia(11, 10, "Reponse 2", t(11)),
        lg(
            12,
            None,
            "system",
            t(12),
            subtype="compact_boundary",
            level="info",
            logicalParentUuid=uid(11),
            compactMetadata={"trigger": "manual", "preTokens": 1},
        ),
        lg(
            13,
            12,
            "user",
            t(13),
            message={"role": "user", "content": "RESUME-COMPACT"},
            isCompactSummary=True,
            isVisibleInTranscriptOnly=True,
        ),
        lg(
            14,
            13,
            "user",
            t(14),
            message={
                "role": "user",
                "content": "<local-command-caveat>CAVEAT-X</local-command-caveat>",
            },
            isMeta=True,
        ),
        lg(
            15,
            14,
            "user",
            t(15),
            message={
                "role": "user",
                "content": "<command-name>/compact</command-name>CMD-X",
            },
        ),
        lg(
            16,
            15,
            "user",
            t(16),
            message={
                "role": "user",
                "content": "<local-command-stdout>STDOUT-X</local-command-stdout>",
            },
        ),
        humain(17, 16, "Apres compaction", t(17)),
        sophia(18, 17, "Fin", t(18)),
    ]
    # tronc pendu hors chaine, sans user/assistant : toleré (system).
    pendu = lg(19, 4, "system", t(19), subtype="stop_hook_summary")
    corps = chaine[:-1] + [pendu]
    random.Random(graine).shuffle(corps)
    meta = [
        {"type": "mode", "mode": "normal"},
        {"type": "permission-mode", "permissionMode": "auto"},
        {"type": "agent-setting", "agentSetting": "sophia"},
        {"type": "cost-state", "totalCostUSD": 0.0123, "totalDuration": 12.5},
        {"type": "file-history-snapshot", "messageId": uid(2), "snapshot": {}},
        {"type": "queue-operation", "operation": "enqueue", "timestamp": t(2)},
        {
            "type": "api-request-blob",
            "hash": "h",
            "message": {"role": "user", "content": "PIEGE-BLOB"},
        },
        {"type": "api-request", "id": "a", "params": {}},
    ]
    for i, m in enumerate(meta):
        corps.insert((i * 3) % (len(corps) + 1), m)
    return corps + [
        chaine[-1],
        {
            "type": "last-prompt",
            "sessionId": SESSION,
            "leafUuid": uid(18),
            "lastPrompt": "x",
        },
    ]


def octets(lignes) -> bytes:
    return b"".join(
        (x if isinstance(x, bytes) else json.dumps(x).encode("utf-8")) + b"\n"
        for x in lignes
    )


def ecrire(dossier, contenu, session=SESSION, mode=0o600):
    """`contenu` : liste de dicts/bytes (une ligne chacun, `\\n` ajoute) ou bytes bruts."""
    donnees = contenu if isinstance(contenu, bytes) else octets(contenu)
    chemin = dossier / f"{session}.jsonl"
    chemin.write_bytes(donnees)
    os.chmod(chemin, mode)
    return chemin


def lire(dossier, session=SESSION):
    fd = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return lire_transcription(fd, session)
    finally:
        os.close(fd)


def refus(dossier, contenu, **kw) -> TranscriptionIllisible:
    ecrire(dossier, contenu, **kw)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(dossier)
    return e.value


def code(dossier, contenu, **kw):
    return refus(dossier, contenu, **kw).code


def lu(dossier, contenu):
    """`(tours, lacunes)` : contrat M-a, point A."""
    ecrire(dossier, contenu)
    t = lire(dossier)
    return [(x.role, x.texte) for x in t.tours], t.lacunes


BONJOUR = ("utilisateur", "Bonjour")
SALUT = ("sophia", "Salut")


# ---------------------------------------------------------------- nominal


def roles_textes(t):
    return [(x.role, x.texte) for x in t.tours]


ATTENDU = [
    ("utilisateur", "Bonjour"),
    ("sophia", "Salut A\n\nSalut B\n\nApres outil"),
    ("utilisateur", "Deuxieme"),
    ("sophia", "Reponse 2"),
    ("utilisateur", "Apres compaction"),
    ("sophia", "Fin"),
]


@pytest.mark.parametrize("inverse", [False, True], ids=["ts-croissants", "ts-inverses"])
@pytest.mark.parametrize("graine", [1, 7, 42])
def test_nominal_ordre_chaine_pas_fichier_ni_timestamps(tmp_path, inverse, graine):
    lignes = nominal(inverse, graine)
    ecrire(tmp_path, lignes)
    t = lire(tmp_path)
    assert roles_textes(t) == ATTENDU
    assert t.lacunes == 0
    assert t.session == SESSION
    assert isinstance(t.tours, tuple)


def test_nominal_rien_de_tiers_ne_sort(tmp_path):
    ecrire(tmp_path, nominal())
    t = lire(tmp_path)
    tout = "\n".join(x.texte for x in t.tours)
    for interdit in (
        "SECRET-HOOK",
        "RESUME-COMPACT",
        "PIEGE-BLOB",
        "PENSEE",
        "OUTIL-RESULTAT",
        "CAVEAT-X",
        "CMD-X",
        "STDOUT-X",
        "/compact",
    ):
        assert interdit not in tout


def test_nominal_tours_avant_compaction_presents(tmp_path):
    ecrire(tmp_path, nominal())
    textes = [x.texte for x in lire(tmp_path).tours]
    assert "Bonjour" in textes and "Deuxieme" in textes and "Apres compaction" in textes


def test_nominal_horodatage_premiere_ligne_du_tour_utc_aware(tmp_path):
    ecrire(tmp_path, nominal())
    t = lire(tmp_path)
    h = t.tours[0].horodatage
    assert h == datetime(2026, 11, 16, 13, 2, 0, 2000, tzinfo=UTC)
    assert h.utcoffset() == timedelta(0)
    # tour sophia fusionne : horodatage de sa 1re ligne portant du texte (n4)
    assert t.tours[1].horodatage == datetime(2026, 11, 16, 13, 4, 0, 4000, tzinfo=UTC)
    assert all(x.horodatage.tzinfo is not None for x in t.tours)


def test_horodatage_2330z_reste_utc(tmp_path):
    lignes = base()
    lignes[1] = humain(2, 1, "Bonjour", "2026-11-16T23:30:00.123Z")
    ecrire(tmp_path, lignes)
    h = lire(tmp_path).tours[0].horodatage
    assert h == datetime(2026, 11, 16, 23, 30, 0, 123000, tzinfo=UTC)
    assert (h.day, h.hour) == (16, 23)
    assert h.utcoffset() == timedelta(0)


def test_versions_et_ignorees_nominal(tmp_path):
    lignes = nominal()
    t = lire(ecrire(tmp_path, lignes).parent)
    assert t.versions == frozenset({"2.1.322"})
    assert t.ignorees == ()


def test_versions_multiples_toleres_et_rendues(tmp_path):
    lignes = base()
    lignes[2] = sophia(3, 2, "Salut", version="2.1.400")
    ecrire(tmp_path, lignes)
    t = lire(tmp_path)
    assert t.versions == frozenset({"2.1.322", "2.1.400"})
    assert isinstance(t.versions, frozenset)


def test_type_inconnu_ignore_et_compte_trie(tmp_path):
    lignes = base() + [
        {"type": "novel-type", "x": 1},
        {"type": "alpha"},
        {"type": "novel-type", "x": 2},
    ]
    ecrire(tmp_path, lignes)
    t = lire(tmp_path)
    assert t.ignorees == (("alpha", 1), ("novel-type", 2))
    assert roles_textes(t) == [("utilisateur", "Bonjour"), ("sophia", "Salut")]


def test_type_inconnu_avec_uuid_dans_la_chaine_ne_casse_rien(tmp_path):
    lignes = [
        lg(1, None, "attachment"),
        lg(2, 1, "futur-type"),
        humain(3, 2, "Bonjour"),
        sophia(4, 3, "Salut"),
    ]
    ecrire(tmp_path, lignes)
    t = lire(tmp_path)
    assert roles_textes(t) == [("utilisateur", "Bonjour"), ("sophia", "Salut")]
    assert t.ignorees == (("futur-type", 1),)


def test_metadonnees_a_flottants_acceptees(tmp_path):
    lignes = base() + [{"type": "cost-state", "totalCostUSD": 0.5, "x": 1e-3}]
    ecrire(tmp_path, lignes)
    assert len(lire(tmp_path).tours) == 2


def test_blocs_text_dune_ligne_fusionnes_et_bloc_inconnu_en_lacune(tmp_path):
    lignes = base()
    lignes[2] = sophia(
        3,
        2,
        [
            {"type": "text", "text": "A"},
            {"type": "futur-bloc", "x": 1},
            {"type": "text", "text": "B"},
        ],
    )
    assert lu(tmp_path, lignes) == ([BONJOUR, ("sophia", "A\n\nB")], 1)


def test_ligne_assistant_sans_bloc_text_ignoree(tmp_path):
    lignes = base()
    lignes.append(
        sophia(4, 3, [{"type": "tool_use", "id": "t", "name": "Read", "input": {}}])
    )
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [
        ("utilisateur", "Bonjour"),
        ("sophia", "Salut"),
    ]


def test_deux_tours_humains_successifs_restent_distincts(tmp_path):
    lignes = [
        lg(1, None, "attachment"),
        humain(2, 1, "Un"),
        humain(3, 2, "Deux"),
        sophia(4, 3, "R"),
    ]
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [
        ("utilisateur", "Un"),
        ("utilisateur", "Deux"),
        ("sophia", "R"),
    ]


def test_texte_humain_tel_quel(tmp_path):
    texte = "  ligne1\n\nligne2 \u00e9\u202e  "
    lignes = base()
    lignes[1] = humain(2, 1, texte)
    ecrire(tmp_path, lignes)
    assert lire(tmp_path).tours[0].texte == texte


def test_texte_sophia_avant_tout_humain(tmp_path):
    lignes = [lg(1, None, "attachment"), sophia(2, 1, "Seule")]
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [("sophia", "Seule")]


@pytest.mark.parametrize(
    "contenu",
    [
        b"",
        octets([{"type": "mode", "mode": "normal"}]),
        octets(
            [
                {"type": "mode", "mode": "normal"},
                {"type": "last-prompt", "sessionId": SESSION, "leafUuid": uid(1)},
            ]
        ),
        octets([{"type": "api-request", "id": "a"}, {"type": "type-inconnu"}]),
    ],
    ids=[
        "0-octet",
        "metadonnees-seules",
        "metadonnees-last-prompt",
        "sans-uuid-inconnu",
    ],
)
def test_k4_fichier_sans_ligne_a_uuid_vide(tmp_path, contenu):
    # K4 : 0 octet ou aucune ligne a uuid ne se distingue pas d'une session
    # sans tour : refus VIDE, pas tours=().
    assert code(tmp_path, contenu) is C.VIDE


def test_k4_vide_exception_sans_contenu(tmp_path):
    exc = refus(tmp_path, b"")
    assert exc.args == (C.VIDE,)
    assert exc.__cause__ is None and exc.__context__ is None


def test_k4_json_et_en_cours_priment_sur_vide(tmp_path):
    assert code(tmp_path, [b"{json casse"]) is C.JSON
    assert code(tmp_path, b'{"type":"mode"}') is C.EN_COURS


def test_chaine_sans_tour_humain_tours_vides(tmp_path):
    # K4 : un uuid sans tour humain reste tours=() (pas VIDE).
    ecrire(tmp_path, [lg(1, None, "attachment"), lg(2, 1, "system", subtype="x")])
    assert lire(tmp_path).tours == ()


def test_dataclasses_gelees(tmp_path):
    ecrire(tmp_path, base())
    t = lire(tmp_path)
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.session = "x"
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.tours[0].texte = "x"


def test_rien_nest_ecrit_ni_modifie(tmp_path):
    chemin = ecrire(tmp_path, nominal())
    avant = (
        chemin.read_bytes(),
        chemin.stat().st_mtime_ns,
        sorted(os.listdir(tmp_path)),
    )
    lire(tmp_path)
    assert (
        chemin.read_bytes(),
        chemin.stat().st_mtime_ns,
        sorted(os.listdir(tmp_path)),
    ) == avant


def fds():
    return sorted(os.listdir("/proc/self/fd"))


def test_aucun_descripteur_fuite_succes_et_refus(tmp_path):
    ecrire(tmp_path, nominal())
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        gc.collect()  # voir le commentaire de tete
        avant = fds()
        lire_transcription(fd, SESSION)
        assert fds() == avant
        ecrire(tmp_path, [b'{"type":'])
        with pytest.raises(TranscriptionIllisible):
            lire_transcription(fd, SESSION)
        assert fds() == avant
        # le descripteur du projet reste a l'appelant
        assert os.fstat(fd)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- ENTREE


@pytest.mark.parametrize(
    "projet,session",
    [
        ("pas-un-int", SESSION),
        (None, SESSION),
        (True, SESSION),
        (-1, SESSION),
        (-100, SESSION),
        (0, SESSION.upper()),
        (0, "../" + SESSION),
        (0, SESSION + "\n"),
        (0, SESSION[:-1]),
        (0, ""),
        (0, 123),
        (0, SESSION.encode()),
        (0, None),
        (0, f"{SESSION}.jsonl"),
    ],
    ids=lambda v: repr(v)[:20],
)
def test_entree_arguments_invalides_avant_toute_e_s(projet, session):
    with pytest.raises(TranscriptionIllisible) as e:
        lire_transcription(projet, session)
    assert e.value.code is C.ENTREE


def test_k8_projet_negatif_n_atteint_pas_le_cwd(tmp_path, monkeypatch):
    # AT_FDCWD == -100 : sans le refus, le fichier du cwd serait lu.
    ecrire(tmp_path, base())
    monkeypatch.chdir(tmp_path)
    with pytest.raises(TranscriptionIllisible) as e:
        lire_transcription(-100, SESSION)
    assert e.value.code is C.ENTREE


def test_fichier_absent_traverse(tmp_path):
    with pytest.raises(FileNotFoundError):
        lire(tmp_path)


def test_oserror_projet_invalide_traverse():
    with pytest.raises(OSError) as e:
        lire_transcription(987654, SESSION)
    assert not isinstance(e.value, TranscriptionIllisible)


# ---------------------------------------------------------------- ouverture


def test_lien_symbolique_refuse(tmp_path):
    reel = tmp_path / "reel"
    reel.write_bytes(octets(base()))
    os.chmod(reel, 0o600)
    os.symlink(reel, tmp_path / f"{SESSION}.jsonl")
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.LIEN


def test_lien_symbolique_pendant_refuse(tmp_path):
    os.symlink(tmp_path / "nulle-part", tmp_path / f"{SESSION}.jsonl")
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.LIEN


def test_lien_dur_refuse(tmp_path):
    chemin = ecrire(tmp_path, base())
    os.link(chemin, tmp_path / "autre-nom")
    assert chemin.stat().st_nlink == 2
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.LIEN


def test_repertoire_refuse_type(tmp_path):
    (tmp_path / f"{SESSION}.jsonl").mkdir()
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TYPE


def test_fifo_refuse_type_sans_blocage(tmp_path):
    os.mkfifo(tmp_path / f"{SESSION}.jsonl", 0o600)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TYPE


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o400, 0o700, 0o660, 0o666, 0o000])
def test_mauvais_mode_refuse(tmp_path, mode):
    assert code(tmp_path, base(), mode=mode) is C.MODE


def test_mode_0600_accepte(tmp_path):
    ecrire(tmp_path, base(), mode=0o600)
    assert lire(tmp_path).tours


def test_remplacement_entre_stat_et_open_refuse(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, base())
    reel = os.open

    def open_apres_remplacement(nom, *a, **k):
        autre = tmp_path / "remplacant"
        autre.write_bytes(octets(base()))
        os.chmod(autre, 0o600)
        os.rename(autre, chemin)
        return reel(nom, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(os, "open", open_apres_remplacement)
        with pytest.raises(TranscriptionIllisible) as e:
            lire(tmp_path)
    assert e.value.code is C.REMPLACE


def test_lien_substitue_entre_stat_et_open_refuse(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, base())
    reel = os.open

    def open_apres_lien(nom, *a, **k):
        cible = tmp_path / "cible"
        cible.write_bytes(octets(base()))
        os.chmod(cible, 0o600)
        os.unlink(chemin)
        os.symlink(cible, chemin)
        return reel(nom, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(os, "open", open_apres_lien)
        with pytest.raises(TranscriptionIllisible) as e:
            lire(tmp_path)
    assert e.value.code is C.LIEN


def test_fifo_substitue_entre_stat_et_open_refuse_sans_blocage(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, base())
    reel = os.open

    def open_apres_fifo(nom, *a, **k):
        os.unlink(chemin)
        os.mkfifo(chemin, 0o600)
        return reel(nom, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(os, "open", open_apres_fifo)
        with pytest.raises(TranscriptionIllisible) as e:
            lire(tmp_path)
    assert e.value.code in (C.REMPLACE, C.TYPE)


def test_ouverture_en_lecture_seule_sans_suivre_les_liens(tmp_path, monkeypatch):
    ecrire(tmp_path, base())
    drapeaux = []
    reel = os.open

    def espion(nom, flags, *a, **k):
        drapeaux.append(flags)
        return reel(nom, flags, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(os, "open", espion)
        lire(tmp_path)
    ouverture = drapeaux[-1]
    assert ouverture & os.O_ACCMODE == os.O_RDONLY
    for f in (os.O_NOFOLLOW, os.O_NONBLOCK, os.O_CLOEXEC):
        assert ouverture & f


# ---------------------------------------------------------------- bornes


def test_borne_taille_fichier(tmp_path, monkeypatch):
    donnees = octets(base())
    monkeypatch.setattr(mod, "TAILLE_MAX", len(donnees))
    ecrire(tmp_path, donnees)
    assert lire(tmp_path).tours
    monkeypatch.setattr(mod, "TAILLE_MAX", len(donnees) - 1)
    assert code(tmp_path, donnees) is C.TAILLE


def test_borne_ligne_octets_newline_compris(tmp_path, monkeypatch):
    donnees = octets(base())
    plus_longue = max(len(x) + 1 for x in donnees.split(b"\n")[:-1])
    monkeypatch.setattr(mod, "LIGNE_MAX", plus_longue)
    ecrire(tmp_path, donnees)
    assert lire(tmp_path).tours
    monkeypatch.setattr(mod, "LIGNE_MAX", plus_longue - 1)
    assert code(tmp_path, donnees) is C.LIGNE


def test_borne_tours(tmp_path, monkeypatch):
    ecrire(tmp_path, nominal())
    n = len(ATTENDU)
    monkeypatch.setattr(mod, "TOURS_MAX", n)
    assert len(lire(tmp_path).tours) == n
    monkeypatch.setattr(mod, "TOURS_MAX", n - 1)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TOURS


def test_borne_texte_dun_tour_separateurs_compris(tmp_path, monkeypatch):
    ecrire(tmp_path, nominal())
    plus_long = max(len(t) for _, t in ATTENDU)
    assert plus_long == len(ATTENDU[1][1])
    monkeypatch.setattr(mod, "TOUR_MAX", plus_long)
    assert len(lire(tmp_path).tours) == len(ATTENDU)
    monkeypatch.setattr(mod, "TOUR_MAX", plus_long - 1)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TEXTE


def test_borne_texte_total(tmp_path, monkeypatch):
    ecrire(tmp_path, nominal())
    total = sum(len(t) for _, t in ATTENDU)
    monkeypatch.setattr(mod, "TOTAL_MAX", total)
    assert len(lire(tmp_path).tours) == len(ATTENDU)
    monkeypatch.setattr(mod, "TOTAL_MAX", total - 1)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TEXTE


def test_tour_humain_unique_trop_long_refuse_et_pas_tronque(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "TOUR_MAX", 10)
    lignes = base()
    lignes[1] = humain(2, 1, "x" * 11)
    assert code(tmp_path, lignes) is C.TEXTE
    lignes[1] = humain(2, 1, "x" * 10)
    ecrire(tmp_path, lignes)
    assert lire(tmp_path).tours[0].texte == "x" * 10


def test_constantes_du_contrat():
    assert mod.TAILLE_MAX == 64 * 1024 * 1024
    assert mod.LIGNE_MAX == 8 * 1024 * 1024
    assert mod.TOURS_MAX == 2000
    assert mod.TOUR_MAX == 100_000
    assert mod.TOTAL_MAX == 400_000
    assert mod.MODE_TRANSCRIPTION == 0o600
    assert mod.SEPARATEUR == "\n\n"
    assert (mod.ROLE_UTILISATEUR, mod.ROLE_SOPHIA) == ("utilisateur", "sophia")


# ---------------------------------------------------------------- lecture des lignes


def test_json_non_json_au_milieu(tmp_path):
    lignes = base()
    lignes.insert(1, b"{pas du json")
    assert code(tmp_path, lignes) is C.JSON


def test_json_ligne_vide(tmp_path):
    lignes = base()
    lignes.insert(1, b"")
    assert code(tmp_path, lignes) is C.JSON


def test_json_non_utf8(tmp_path):
    donnees = octets(base())[:-1] + b'\n{"type":"mode","mode":"\xff\xfe"}\n'
    assert code(tmp_path, donnees) is C.JSON


@pytest.mark.parametrize(
    "ligne",
    [
        b'{"type":"mode","type":"mode"}',
        b'{"type":"mode","x":NaN}',
        b'{"type":"mode","x":Infinity}',
        b'{"type":"mode","x":-Infinity}',
        b'{"type":"mode","x":' + b"[" * 60000 + b"]" * 60000 + b"}",
    ],
    ids=["cle-dupliquee", "nan", "infinity", "moins-infinity", "imbrication"],
)
def test_json_refus_durs(tmp_path, ligne):
    lignes = base()
    lignes.insert(1, ligne)
    assert code(tmp_path, lignes) is C.JSON


def test_derniere_ligne_sans_newline_lacune_meme_valide(tmp_path):
    donnees = octets(base()) + b'{"type":"mode","mode":"normal"}'
    assert lu(tmp_path, donnees) == ([BONJOUR, SALUT], 1)


def test_derniere_ligne_coupee_lacune_pas_json(tmp_path):
    donnees = octets(base()) + b'{"type":"mo'
    assert lu(tmp_path, donnees) == ([BONJOUR, SALUT], 1)


def test_fichier_sans_aucun_newline_en_cours(tmp_path):
    assert code(tmp_path, json.dumps(base()[0]).encode()) is C.EN_COURS


def test_ligne_trop_longue_prime_sur_en_cours(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "LIGNE_MAX", 50)
    donnees = b'{"type":"mode","mode":"' + b"a" * 200
    assert code(tmp_path, donnees) is C.LIGNE


def test_ordre_des_lignes_premiere_erreur_gagne(tmp_path):
    forme = sans(humain(2, 1, "x"), "uuid")
    assert code(tmp_path, [lg(1, None, "attachment"), forme, b"{json casse"]) is C.FORME
    assert code(tmp_path, [lg(1, None, "attachment"), b"{json casse", forme]) is C.JSON


# ---------------------------------------------------------------- FORME


def _mut(i, f):
    def faire():
        lignes = base()
        lignes[i] = f(lignes[i])
        return lignes

    return faire


FORMES = {
    "non-objet": lambda: base() + [b"[1,2]"],
    "chaine-json": lambda: base() + [b'"x"'],
    "type-absent": lambda: base() + [{"mode": "x"}],
    "type-non-str": lambda: base() + [{"type": 3}],
    "type-hors-grammaire": lambda: base() + [{"type": "Type Inconnu"}],
    "sidechain-non-bool": _mut(2, lambda d: {**d, "isSidechain": "false"}),
    "uuid-absent-user": _mut(1, lambda d: sans(d, "uuid")),
    "uuid-absent-attachment": _mut(0, lambda d: sans(d, "uuid")),
    "uuid-invalide": _mut(1, lambda d: {**d, "uuid": "pas-un-uuid"}),
    "uuid-majuscules": _mut(1, lambda d: {**d, "uuid": uid(0xAB).upper()}),
    "parent-absent": _mut(1, lambda d: sans(d, "parentUuid")),
    "parent-invalide": _mut(1, lambda d: {**d, "parentUuid": "zzz"}),
    "parent-non-str": _mut(1, lambda d: {**d, "parentUuid": 5}),
    "logique-invalide": _mut(1, lambda d: {**d, "logicalParentUuid": "zzz"}),
    "sessionid-absent": _mut(1, lambda d: sans(d, "sessionId")),
    "version-hors-grammaire": _mut(2, lambda d: {**d, "version": "v 1!"}),
    "version-non-str": _mut(2, lambda d: {**d, "version": 2}),
}

# Structure saine, message illisible : lacune (M-a, A5), plus un refus.
FORMES_LACUNE = {
    "user-sans-message": _mut(1, lambda d: sans(d, "message")),
    "user-message-non-objet": _mut(1, lambda d: {**d, "message": "texte"}),
    "user-sans-content": _mut(1, lambda d: {**d, "message": {"role": "user"}}),
    "assistant-sans-message": _mut(2, lambda d: sans(d, "message")),
    "assistant-sans-content": _mut(
        2, lambda d: {**d, "message": {"role": "assistant"}}
    ),
    "timestamp-absent": _mut(1, lambda d: sans(d, "timestamp")),
    "timestamp-format": _mut(1, lambda d: {**d, "timestamp": "2026-11-16 13:00:00"}),
    "timestamp-sans-z": _mut(
        1, lambda d: {**d, "timestamp": "2026-11-16T13:00:00.000"}
    ),
    "timestamp-offset": _mut(
        1, lambda d: {**d, "timestamp": "2026-11-16T13:00:00.000+01:00"}
    ),
    "timestamp-date-invalide": _mut(
        1, lambda d: {**d, "timestamp": "2026-02-30T13:00:00.000Z"}
    ),
    "timestamp-mois-13": _mut(
        1, lambda d: {**d, "timestamp": "2026-13-01T13:00:00.000Z"}
    ),
    "timestamp-non-str": _mut(1, lambda d: {**d, "timestamp": 1763298000}),
    "assistant-content-str": _mut(
        2, lambda d: {**d, "message": {"role": "assistant", "content": "t"}}
    ),
    "assistant-content-vide": _mut(
        2, lambda d: {**d, "message": {"role": "assistant", "content": []}}
    ),
    "bloc-non-objet": _mut(2, lambda d: {**d, "message": {"content": ["texte"]}}),
    "bloc-sans-type": _mut(2, lambda d: {**d, "message": {"content": [{"text": "x"}]}}),
    "bloc-type-non-str": _mut(
        2, lambda d: {**d, "message": {"content": [{"type": 1}]}}
    ),
    "bloc-text-sans-text": _mut(
        2, lambda d: {**d, "message": {"content": [{"type": "text"}]}}
    ),
    "bloc-text-non-str": _mut(
        2, lambda d: {**d, "message": {"content": [{"type": "text", "text": 5}]}}
    ),
    "user-content-int": _mut(
        1, lambda d: {**d, "message": {"role": "user", "content": 5}}
    ),
    "user-content-liste-vide": _mut(
        1, lambda d: {**d, "message": {"role": "user", "content": []}}
    ),
    "drapeau-ismeta-non-bool": _mut(1, lambda d: {**d, "isMeta": "true"}),
    "drapeau-compact-non-bool": _mut(1, lambda d: {**d, "isCompactSummary": 1}),
    "drapeau-visible-non-bool": _mut(
        1, lambda d: {**d, "isVisibleInTranscriptOnly": "x"}
    ),
}


@pytest.mark.parametrize("nom", list(FORMES))
def test_forme(tmp_path, nom):
    assert code(tmp_path, FORMES[nom]()) is C.FORME


@pytest.mark.parametrize("nom", list(FORMES_LACUNE))
def test_message_illisible_une_lacune_et_le_reste_rendu(tmp_path, nom):
    # Chaque cas n'abime que l'une des deux lignes de message : l'autre est rendue.
    lignes = FORMES_LACUNE[nom]()
    humain_abime = lignes[1] != base()[1]
    assert humain_abime != (lignes[2] != base()[2])
    assert lu(tmp_path, lignes) == ([SALUT] if humain_abime else [BONJOUR], 1)


def test_forme_ligne_sans_uuid_valide_meme_de_type_inconnu(tmp_path):
    assert code(tmp_path, base() + [{"type": "futur", "uuid": "pas-uuid"}]) is C.FORME


def test_forme_metadonnee_sans_uuid_ni_sessionid_toleree(tmp_path):
    ecrire(tmp_path, base() + [{"type": "file-history-snapshot", "snapshot": {}}])
    assert lire(tmp_path).tours


def test_drapeaux_false_toleres_sur_tour_humain(tmp_path):
    lignes = base()
    lignes[1] = humain(
        2,
        1,
        "Bonjour",
        isMeta=False,
        isCompactSummary=False,
        isVisibleInTranscriptOnly=False,
    )
    ecrire(tmp_path, lignes)
    assert lire(tmp_path).tours[0].texte == "Bonjour"


# ---------------------------------------------------------------- SESSION / SIDECHAIN


@pytest.mark.parametrize(
    "ligne",
    [
        humain(2, 1, "x", sessionId=uid(99)),
        {"type": "last-prompt", "sessionId": uid(99), "leafUuid": uid(3)},
        lg(2, 1, "system", sessionId="autre"),
        humain(2, 1, "x", sessionId=uid(99), session_id=SESSION),
    ],
    ids=[
        "user-sessionId",
        "meta-sessionId",
        "system",
        "sessionId-autre-malgre-session_id-juste",
    ],
)
def test_session_differente(tmp_path, ligne):
    if "uuid" in ligne and ligne.get("type") == "user":
        lignes = [lg(1, None, "attachment"), ligne, sophia(3, 2, "ok")]
    else:
        lignes = base() + [ligne]
    assert code(tmp_path, lignes) is C.SESSION


@pytest.mark.parametrize("rang", [0, 1, 2], ids=["attachment", "user", "assistant"])
def test_session_id_autre_uuid_admis_sessionid_fait_foi(tmp_path, rang):
    lignes = base()
    lignes[rang] = {**lignes[rang], "session_id": uid(99)}
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 0)
    assert lire(tmp_path).session == SESSION


def test_session_id_autre_uuid_admis_sur_metadonnee(tmp_path):
    ligne = {"type": "mode", "mode": "x", "session_id": uid(99)}
    assert lu(tmp_path, base() + [ligne]) == ([BONJOUR, SALUT], 0)


def test_session_id_ne_remplace_pas_un_sessionid_absent(tmp_path):
    ligne = sans(lg(4, 3, "attachment"), "sessionId")
    for valeur in (uid(99), SESSION):
        assert code(tmp_path, base() + [{**ligne, "session_id": valeur}]) is C.FORME


@pytest.mark.parametrize(
    "valeur",
    [None, 5, "", "autre", SESSION.upper(), SESSION + "\n", [SESSION]],
    ids=["null", "int", "vide", "libre", "majuscules", "saut-de-ligne", "liste"],
)
@pytest.mark.parametrize("sur", ["user", "metadonnee"])
def test_session_id_non_uuid_refuse(tmp_path, sur, valeur):
    if sur == "user":
        lignes = base()
        lignes[1] = {**lignes[1], "session_id": valeur}
    else:
        lignes = base() + [{"type": "mode", "session_id": valeur}]
    assert code(tmp_path, lignes) is C.SESSION


def test_session_du_nom_de_fichier_pas_celle_du_contenu(tmp_path):
    autre = "11111111-2222-4333-8444-555555555555"
    # contenu de SESSION range sous le nom `autre`
    ecrire(tmp_path, base(), session=autre)
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(TranscriptionIllisible) as e:
            lire_transcription(fd, autre)
    finally:
        os.close(fd)
    assert e.value.code is C.SESSION


@pytest.mark.parametrize("n", [1, 2, 3], ids=["attachment", "user", "assistant"])
def test_sidechain_true(tmp_path, n):
    lignes = base()
    lignes[n - 1] = {**lignes[n - 1], "isSidechain": True}
    assert code(tmp_path, lignes) is C.SIDECHAIN


def test_sidechain_true_sur_system(tmp_path):
    assert (
        code(tmp_path, base() + [lg(4, 3, "system", isSidechain=True)]) is C.SIDECHAIN
    )


# ---------------------------------------------------------------- tours user, origine non prouvee, contenu


def user_str(texte, **extra):
    return lg(2, 1, "user", message={"role": "user", "content": texte}, **extra)


def avec_user(ligne):
    return [lg(1, None, "attachment"), ligne, sophia(3, 2, "R")]


@pytest.mark.parametrize(
    "ligne",
    [
        user_str("x", turnOrigin="agent"),
        user_str("x", turnOrigin="hook"),
        user_str("x", turnOrigin=None),
        user_str("x", turnOrigin="human", isMeta=True),
        user_str("x", turnOrigin="human", isCompactSummary=True),
        user_str("x", turnOrigin="human", isVisibleInTranscriptOnly=True),
        user_str("texte libre sans origine"),
        user_str(" <command-name>/x</command-name>"),
        user_str("<command-message>x</command-message>"),
        user_str("x", isVisibleInTranscriptOnly=True),
    ],
    ids=[
        "agent",
        "hook",
        "origine-null",
        "human+meta",
        "human+compact",
        "human+visible",
        "libre",
        "blanc-avant-tete",
        "command-message-seul",
        "visible-seul",
    ],
)
def test_origine_non_prouvee_lacune_jamais_rendue(tmp_path, ligne):
    assert lu(tmp_path, avec_user(ligne)) == ([("sophia", "R")], 1)


@pytest.mark.parametrize(
    "ligne",
    [
        user_str("resume", isCompactSummary=True),
        user_str("caveat", isMeta=True),
        user_str("<command-name>/compact</command-name>"),
        user_str("<local-command-caveat>x</local-command-caveat>"),
        user_str("<local-command-stdout>x</local-command-stdout>"),
        user_str("<local-command-autre>x"),
    ],
    ids=[
        "compact",
        "meta",
        "command-name",
        "caveat",
        "stdout",
        "local-command-prefixe",
    ],
)
def test_user_str_ecarte_sans_erreur(tmp_path, ligne):
    assert lu(tmp_path, avec_user(ligne)) == ([("sophia", "R")], 0)


@pytest.mark.parametrize(
    "contenu",
    [
        [{"type": "image", "source": {}}],
        [{"type": "text", "text": "x"}],
        [
            {"type": "tool_result", "tool_use_id": "t", "content": "ok"},
            {"type": "image"},
        ],
        [{"type": "futur"}],
    ],
    ids=["image", "text", "tool_result+image", "inconnu"],
)
def test_contenu_liste_sans_origine_prouvee_une_lacune(tmp_path, contenu):
    ligne = lg(2, 1, "user", message={"role": "user", "content": contenu})
    assert lu(tmp_path, avec_user(ligne)) == ([("sophia", "R")], 1)


def test_user_liste_tool_result_seuls_ignores(tmp_path):
    contenu = [
        {"type": "tool_result", "tool_use_id": "t", "content": "ok", "is_error": True}
    ] * 2
    ligne = lg(2, 1, "user", message={"role": "user", "content": contenu})
    assert lu(tmp_path, avec_user(ligne)) == ([("sophia", "R")], 0)


# ---------------------------------------------------------------- chaine


def test_doublon(tmp_path):
    assert code(tmp_path, base() + [sophia(3, 2, "bis")]) is C.DOUBLON


def test_orphelin_parent_inconnu(tmp_path):
    lignes = base()
    lignes[1] = humain(2, 77, "x")
    assert code(tmp_path, lignes) is C.ORPHELIN


def test_orphelin_logique_inconnu_si_parent_nul(tmp_path):
    lignes = nominal()
    lignes = [
        {**x, "logicalParentUuid": uid(99)}
        if x.get("subtype") == "compact_boundary"
        else x
        for x in lignes
    ]
    assert code(tmp_path, lignes) is C.ORPHELIN


def test_logique_non_controle_si_parent_non_nul(tmp_path):
    lignes = base()
    lignes[2] = {**lignes[2], "logicalParentUuid": uid(99)}
    ecrire(tmp_path, lignes)
    assert len(lire(tmp_path).tours) == 2


def test_racine_deux(tmp_path):
    lignes = base()
    lignes[1] = humain(2, None, "x")
    assert code(tmp_path, lignes) is C.RACINE


def test_racine_zero(tmp_path):
    lignes = [humain(1, 2, "a"), sophia(2, 1, "b")]
    assert code(tmp_path, lignes) is C.RACINE


def test_racine_logique_seule_ne_compte_pas_comme_racine(tmp_path):
    lignes = [humain(2, 1, "a"), sophia(1, 2, "b", logicalParentUuid=uid(2))]
    assert code(tmp_path, lignes) is C.RACINE


def test_cycle(tmp_path):
    lignes = [
        lg(1, None, "attachment"),
        lg(2, 3, "system", subtype="x"),
        lg(3, 2, "system", subtype="x"),
    ]
    assert code(tmp_path, lignes) is C.CYCLE


def test_auto_parent_est_un_cycle(tmp_path):
    lignes = [lg(1, None, "attachment"), lg(2, 2, "system", subtype="x")]
    assert code(tmp_path, lignes) is C.CYCLE


@pytest.mark.parametrize(
    "fabrique",
    [lambda n, p: humain(n, p, "frere"), lambda n, p: sophia(n, p, "frere")],
    ids=["user", "assistant"],
)
def test_ramification_user_assistant_hors_chaine(tmp_path, fabrique):
    lignes = [
        lg(1, None, "attachment"),
        fabrique(2, 1),
        humain(3, 1, "branche active"),
        sophia(4, 3, "R"),
    ]
    assert code(tmp_path, lignes) is C.RAMIFICATION


def test_hors_chaine_system_ou_attachment_tolere(tmp_path):
    lignes = base()
    lignes.insert(2, lg(10, 2, "system", subtype="stop_hook_summary"))
    lignes.insert(2, lg(11, 2, "attachment", attachment={"type": "date"}))
    ecrire(tmp_path, lignes)
    assert len(lire(tmp_path).tours) == 2


def test_feuille_est_la_derniere_ligne_a_uuid_du_fichier(tmp_path):
    # n2 est ecrit apres n3 : la feuille est n2 ; n3 (assistant) est donc hors chaine
    lignes = [lg(1, None, "attachment"), sophia(3, 1, "x"), humain(2, 1, "y")]
    assert code(tmp_path, lignes) is C.RAMIFICATION


def last_prompt(feuille):
    return {
        "type": "last-prompt",
        "sessionId": SESSION,
        "leafUuid": feuille,
        "lastPrompt": "x",
    }


def test_leaf_uuid_dans_la_chaine_accepte(tmp_path):
    # Un ancetre annonce en dernier : retour en arriere (F2), pas une ramification.
    assert lu(tmp_path, base() + [last_prompt(uid(2))]) == ([BONJOUR], 1)
    assert lu(tmp_path, base() + [last_prompt(uid(3))]) == ([BONJOUR, SALUT], 0)


def test_leaf_uuid_hors_chaine_ramification(tmp_path):
    assert code(tmp_path, base() + [last_prompt(uid(99))]) is C.RAMIFICATION


def test_leaf_uuid_dun_noeud_pendu_hors_chaine(tmp_path):
    lignes = base()
    lignes.insert(2, lg(10, 2, "system", subtype="x"))
    assert code(tmp_path, lignes + [last_prompt(uid(10))]) is C.RAMIFICATION


def test_seul_le_dernier_last_prompt_compte(tmp_path):
    ecrire(tmp_path, base() + [last_prompt(uid(99)), last_prompt(uid(3))])
    assert len(lire(tmp_path).tours) == 2
    assert (
        code(tmp_path, base() + [last_prompt(uid(3)), last_prompt(uid(99))])
        is C.RAMIFICATION
    )


@pytest.mark.parametrize("valeur", [None, 5, ["x"]], ids=["null", "int", "liste"])
def test_k5_leaf_uuid_non_str_forme(tmp_path, valeur):
    assert code(tmp_path, base() + [last_prompt(valeur)]) is C.FORME


def test_k5_leaf_uuid_absent_forme(tmp_path):
    # hypothese de l'implementeur (absent = non str) : le contrat dit « non str ».
    ligne = {"type": "last-prompt", "sessionId": SESSION, "lastPrompt": "x"}
    assert code(tmp_path, base() + [ligne]) is C.FORME


def test_k5_un_seul_last_prompt_invalide_suffit(tmp_path):
    lignes = base() + [last_prompt(None), last_prompt(uid(3))]
    assert code(tmp_path, lignes) is C.FORME


# ---------------------------------------------------------------- precedence


def test_precedence_entree_avant_ouverture(tmp_path):
    with pytest.raises(TranscriptionIllisible) as e:
        lire_transcription(os.open(tmp_path, os.O_RDONLY), SESSION.upper())
    assert e.value.code is C.ENTREE


def test_precedence_ouverture_avant_lignes(tmp_path):
    assert code(tmp_path, [b"{json casse"], mode=0o644) is C.MODE


def test_precedence_taille_avant_lignes(tmp_path, monkeypatch):
    donnees = b"{json casse\n"
    monkeypatch.setattr(mod, "TAILLE_MAX", len(donnees) - 1)
    assert code(tmp_path, donnees) is C.TAILLE


def test_precedence_lignes_avant_chaine(tmp_path):
    lignes = base()
    lignes[1] = humain(2, 77, "x")  # ORPHELIN
    lignes.append(b"{json casse")
    assert code(tmp_path, lignes) is C.JSON


def test_precedence_orphelin_avant_racine(tmp_path):
    lignes = [lg(1, None, "attachment"), humain(2, None, "a"), sophia(3, 77, "b")]
    assert code(tmp_path, lignes) is C.ORPHELIN


def test_precedence_racine_avant_cycle(tmp_path):
    assert code(tmp_path, [humain(1, 2, "a"), sophia(2, 1, "b")]) is C.RACINE


def test_precedence_chaine_avant_tours(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "TOURS_MAX", 0)
    lignes = base()
    lignes[1] = humain(2, 77, "x")
    assert code(tmp_path, lignes) is C.ORPHELIN


def test_precedence_tours_avant_texte(tmp_path, monkeypatch):
    ecrire(tmp_path, nominal())
    monkeypatch.setattr(mod, "TOURS_MAX", 1)
    monkeypatch.setattr(mod, "TOTAL_MAX", 400_000)
    monkeypatch.setattr(mod, "TOUR_MAX", 100_000)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TOURS


# ---------------------------------------------------------------- exceptions sans contenu


def secret_dans(texte):
    return SECRET in texte


CAS_SECRET = {
    "json": lambda: [
        lg(1, None, "attachment"),
        b'{"type":"mode","x":"' + SECRET.encode() + b'" casse}',
    ],
    "json-cle-dupliquee": lambda: [
        b'{"type":"mode","' + SECRET.encode() + b'":1,"' + SECRET.encode() + b'":2}'
    ],
    "json-utf8": lambda: [b'{"type":"mode","x":"' + SECRET.encode() + b'\xff"}'],
    "forme": lambda: [
        lg(1, None, "attachment"),
        sans(humain(2, 1, SECRET), "uuid"),
    ],
    "forme-type-inconnu": lambda: [{"type": "Type " + SECRET}],
    "forme-version": lambda: [lg(1, None, "attachment", version="v " + SECRET)],
    "session": lambda: base() + [humain(9, 3, SECRET, sessionId=SECRET)],
    "orphelin": lambda: [lg(1, None, "attachment"), humain(2, 77, SECRET)],
    "doublon": lambda: base() + [humain(2, 1, SECRET)],
    "ramification": lambda: [
        lg(1, None, "attachment"),
        humain(2, 1, SECRET),
        humain(3, 1, "b"),
    ],
    "leaf": lambda: base() + [{"type": "last-prompt", "leafUuid": SECRET}],
    "en-cours": lambda: b'{"type":"x","t":"' + SECRET.encode(),
    "sidechain": lambda: [lg(1, None, "attachment", isSidechain=True, texte=SECRET)],
}


@pytest.mark.parametrize("nom", list(CAS_SECRET))
def test_exception_sans_contenu_ni_chaine(tmp_path, nom):
    lignes = CAS_SECRET[nom]()
    exc = refus(tmp_path, lignes)
    assert isinstance(exc.code, C)
    assert exc.args == (exc.code,)
    assert exc.__cause__ is None and exc.__context__ is None
    complet = "".join(traceback.format_exception(exc))
    for forme in (str(exc), repr(exc), repr(exc.args), complet):
        assert not secret_dans(forme)


LACUNES_SECRET = {
    "horodatage": lambda: avec_user(sans(humain(2, 1, SECRET), "timestamp")),
    "origine-absente": lambda: avec_user(user_str(SECRET)),
    "origine-inconnue": lambda: avec_user(user_str("x", turnOrigin=SECRET)),
    "image": lambda: avec_user(
        lg(
            2,
            1,
            "user",
            message={"role": "user", "content": [{"type": "image", "data": SECRET}]},
        )
    ),
    "ligne-coupee": lambda: (
        octets([lg(1, None, "attachment"), sophia(3, 1, "R")])
        + b'{"type":"x","t":"'
        + SECRET.encode()
    ),
}


@pytest.mark.parametrize("nom", list(LACUNES_SECRET))
def test_lacune_comptee_sans_contenu(tmp_path, nom):
    assert lu(tmp_path, LACUNES_SECRET[nom]()) == ([("sophia", "R")], 1)
    assert not secret_dans(repr(lire(tmp_path)))


def test_exception_secret_jamais_dans_le_tour_texte_trop_long(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "TOUR_MAX", 5)
    lignes = base()
    lignes[1] = humain(2, 1, SECRET)
    exc = refus(tmp_path, lignes)
    assert exc.code is C.TEXTE
    assert exc.__context__ is None and exc.__cause__ is None
    assert not secret_dans("".join(traceback.format_exception(exc)) + repr(exc))


def test_exception_imbrication_profonde_sans_chaine(tmp_path):
    exc = refus(tmp_path, [b'{"type":"mode","x":' + b"[" * 60000 + b"]" * 60000 + b"}"])
    assert exc.code is C.JSON
    assert exc.__cause__ is None and exc.__context__ is None
    assert "RecursionError" not in "".join(traceback.format_exception(exc))


def test_exception_ouverture_sans_contenu(tmp_path):
    exc = refus(tmp_path, base(), mode=0o644)
    assert exc.code is C.MODE
    assert exc.__cause__ is None and exc.__context__ is None
    assert str(tmp_path) not in "".join(traceback.format_exception(exc))


def test_codes_ensemble_ferme():
    attendus = {
        "VIDE", "ENTREE", "TYPE", "LIEN", "MODE", "REMPLACE", "TAILLE", "LIGNE", "EN_COURS", "JSON",
        "FORME", "SESSION", "SIDECHAIN", "FORME_INCONNUE", "DOUBLON", "ORPHELIN",
        "RACINE", "CYCLE", "RAMIFICATION", "TOURS", "TEXTE",
    }  # fmt: skip
    assert {c.name for c in C} == attendus


# ---------------------------------------------------------------- K2 : plafonds de cardinalite


def test_k2_valeurs_des_constantes():
    assert (mod.LIGNES_MAX, mod.INCONNUES_MAX, mod.VERSIONS_MAX) == (250_000, 64, 64)


def test_k2_lignes_max_juste_dessous_et_dessus(tmp_path, monkeypatch):
    lignes = base() + [{"type": "mode", "mode": "x"}] * 2  # 5 lignes
    ecrire(tmp_path, lignes)
    monkeypatch.setattr(mod, "LIGNES_MAX", 5)
    assert len(lire(tmp_path).tours) == 2
    monkeypatch.setattr(mod, "LIGNES_MAX", 4)
    with pytest.raises(TranscriptionIllisible) as e:
        lire(tmp_path)
    assert e.value.code is C.TAILLE


def test_k2_lignes_max_avant_le_decodage_de_la_ligne_qui_depasse(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "LIGNES_MAX", 3)
    assert code(tmp_path, base() + [b"{json casse"]) is C.TAILLE


def test_k2_lignes_max_compte_les_lignes_vides_et_metadonnees(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "LIGNES_MAX", 3)
    assert code(tmp_path, [{"type": "mode"}] * 4) is C.TAILLE


def _inconnues(n, repetition=1):
    return [{"type": f"inconnu{i}"} for i in range(n) for _ in range(repetition)]


def test_k2_inconnues_max_juste_dessous_et_dessus(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "INCONNUES_MAX", 3)
    ecrire(tmp_path, base() + _inconnues(3))
    t = lire(tmp_path)
    assert [nom for nom, _ in t.ignorees] == ["inconnu0", "inconnu1", "inconnu2"]
    assert code(tmp_path, base() + _inconnues(4)) is C.FORME


def test_k2_inconnues_distinctes_seules_comptent(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "INCONNUES_MAX", 2)
    ecrire(tmp_path, base() + _inconnues(2, repetition=5))
    assert lire(tmp_path).ignorees == (("inconnu0", 5), ("inconnu1", 5))


def test_k2_types_connus_ne_comptent_pas_dans_inconnues(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "INCONNUES_MAX", 0)
    ecrire(tmp_path, nominal())
    assert lire(tmp_path).ignorees == ()


def _versions(n, repetition=1):
    return [
        lg(10 + i, 3, "system", version=f"2.1.{i}", subtype="x")
        for i in range(n)
        for _ in range(1)
    ] * repetition


def test_k2_versions_max_juste_dessous_et_dessus(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "VERSIONS_MAX", 3)
    # base() porte deja 2.1.322 ; deux versions de plus = 3 distinctes
    ecrire(tmp_path, base() + _versions(2))
    assert len(lire(tmp_path).versions) == 3
    assert code(tmp_path, base() + _versions(3)) is C.FORME


def test_k2_versions_distinctes_seules_comptent(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "VERSIONS_MAX", 1)
    ecrire(tmp_path, base() + [lg(10, 3, "system", subtype="x")] * 1)
    assert lire(tmp_path).versions == frozenset({"2.1.322"})


# ---------------------------------------------------------------- K3 : substitut isole


def _avec_texte_humain(texte):
    lignes = base()
    lignes[1] = humain(2, 1, texte)
    return lignes


def _avec_texte_sophia(texte):
    lignes = base()
    lignes[2] = sophia(3, 2, texte)
    return lignes


@pytest.mark.parametrize("texte", ["\ud800", "a\udc00b", "avant \udfff apres"])
@pytest.mark.parametrize(
    "cote", [_avec_texte_humain, _avec_texte_sophia], ids=["humain", "sophia"]
)
def test_k3_substitut_isole_dans_texte_rendu_json(tmp_path, cote, texte):
    assert code(tmp_path, cote(texte)) is C.JSON


def test_k3_substitut_dans_un_bloc_text_parmi_d_autres(tmp_path):
    lignes = base()
    lignes[2] = sophia(
        3, 2, [{"type": "text", "text": "ok"}, {"type": "text", "text": "\ud800"}]
    )
    assert code(tmp_path, lignes) is C.JSON


def test_k3_paire_valide_acceptee(tmp_path):
    # 😀 s'ecrit en JSON comme une paire : un seul caractere valide
    donnees = octets(_avec_texte_humain("x")).replace(b'"x"', b'"\\ud83d\\ude00"')
    ecrire(tmp_path, donnees)
    assert lire(tmp_path).tours[0].texte == "\U0001f600"


def test_k3_json_avant_texte_sur_un_meme_apport(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "TOUR_MAX", 1)
    assert code(tmp_path, _avec_texte_humain("\ud800abc")) is C.JSON


def test_k3_substitut_dans_champs_ignores_n_entraine_pas_de_refus(tmp_path):
    # Le contrat (K3) porte sur « toute chaine RENDUE » : un champ jamais rendu
    # (thinking, attachment, tool_result, metadonnee) ne refuse pas.
    lignes = [
        lg(1, None, "attachment", attachment={"type": "x", "content": ["\ud800"]}),
        humain(2, 1, "Bonjour"),
        sophia(3, 2, [{"type": "thinking", "thinking": "\ud800", "signature": "s"}]),
        lg(
            4,
            3,
            "user",
            message={
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t", "content": "\udc00"}
                ],
            },
        ),
        sophia(5, 4, "Fin"),
        {"type": "mode", "mode": "\ud800"},
    ]
    assert roles_textes(lire_ecrit(tmp_path, lignes)) == [
        ("utilisateur", "Bonjour"),
        ("sophia", "Fin"),
    ]


def lire_ecrit(dossier, lignes):
    ecrire(dossier, lignes)
    return lire(dossier)


def test_k3_exception_sans_substitut_ni_chaine(tmp_path):
    exc = refus(tmp_path, _avec_texte_humain("SECRETXYZ \ud800"))
    assert exc.code is C.JSON and exc.args == (C.JSON,)
    assert exc.__cause__ is None and exc.__context__ is None
    assert "SECRETXYZ" not in "".join(traceback.format_exception(exc)) + repr(exc)


# ---------------------------------------------------------------- K6 : lecture courte, fichier qui change


def au_premier_decodage(monkeypatch, action):
    """Execute `action()` une fois, apres la lecture de la 1re ligne."""
    reel = mod._decoder
    fait = []

    def decoder(ligne):
        if not fait:
            fait.append(1)
            action()
        return reel(ligne)

    monkeypatch.setattr(mod, "_decoder", decoder)


def test_k6_fichier_qui_grandit_en_cours_de_lecture(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, base())
    suite = octets([sophia(4, 3, "Ajout")])

    def grandir():
        with open(chemin, "ab") as f:
            f.write(suite)

    au_premier_decodage(monkeypatch, grandir)
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_fichier_qui_rapetisse_en_cours_de_lecture(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, base() + [{"type": "mode", "mode": "x"}] * 3)
    au_premier_decodage(monkeypatch, lambda: os.truncate(chemin, 10))
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_mtime_seul_change_en_cours(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, base())
    ancien = chemin.stat().st_mtime_ns
    au_premier_decodage(
        monkeypatch,
        lambda: os.utime(chemin, ns=(ancien + 5_000_000_000, ancien + 5_000_000_000)),
    )
    assert code_apres(tmp_path) is C.EN_COURS


def code_apres(dossier):
    with pytest.raises(TranscriptionIllisible) as e:
        lire(dossier)
    return e.value.code


def test_k6_fichier_stable_pas_en_cours(tmp_path):
    ecrire(tmp_path, nominal())
    assert len(lire(tmp_path).tours) == len(ATTENDU)


class _FichierCourt:
    """Enveloppe de fichier : `readline` rend `b""` apres `restant` lignes, comme un
    `read` qui rend EAGAIN sous O_NONBLOCK."""

    def __init__(self, vrai, restant):
        self.vrai, self.restant = vrai, restant

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self.vrai.__exit__(*exc)

    def readline(self, *a):
        if self.restant <= 0:
            return b""
        self.restant -= 1
        return self.vrai.readline(*a)


def _court(restant, *a, **k):
    return _FichierCourt(open(*a, **k), restant)


@pytest.mark.parametrize("gardees", [0, 1, 2])
def test_k6_lecture_courte_simulee_en_cours(tmp_path, monkeypatch, gardees):
    # Les lignes lues sont valides et la chaine seule serait lisible ; seule la
    # troncature a une frontiere de ligne trahit la lecture courte.
    ecrire(tmp_path, base())
    monkeypatch.setattr(
        mod,
        "open",
        lambda *a, **k: _court(gardees, *a, **k),
        raising=False,
    )
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_lecture_complete_via_l_enveloppe_passe(tmp_path, monkeypatch):
    # temoin : l'enveloppe ne fait pas a elle seule echouer la lecture
    ecrire(tmp_path, base())
    monkeypatch.setattr(mod, "open", lambda *a, **k: _court(99, *a, **k), raising=False)
    assert len(lire(tmp_path).tours) == 2


@pytest.mark.parametrize("ecart", [1, -1], ids=["fstat-plus-grand", "fstat-plus-petit"])
def test_k6_octets_lus_differents_du_fstat_initial(tmp_path, monkeypatch, ecart):
    # Isole le controle « octets lus == st_size » : l'empreinte initiale et finale
    # restent identiques (meme fausse taille aux deux appels).
    import types

    ecrire(tmp_path, base())
    reel = os.fstat

    def faux(fd):
        etat = reel(fd)
        champs = {n: getattr(etat, n) for n in dir(etat) if n.startswith("st_")}
        champs["st_size"] += ecart
        return types.SimpleNamespace(**champs)

    monkeypatch.setattr(os, "fstat", faux)
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_en_cours_avant_les_controles_de_chaine(tmp_path, monkeypatch):
    # Priorite modifiee : EN_COURS (fin de lecture) avant ORPHELIN / RACINE / VIDE.
    orphelin = [lg(1, None, "attachment"), humain(2, 77, "x")]
    chemin = ecrire(tmp_path, orphelin)
    assert code_apres(tmp_path) is C.ORPHELIN  # temoin : sans changement, ORPHELIN

    def grandir():
        with open(chemin, "ab") as f:
            f.write(b'{"type":"mode"}\n')

    au_premier_decodage(monkeypatch, grandir)
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_en_cours_avant_vide(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, [{"type": "mode", "mode": "x"}])
    assert code_apres(tmp_path) is C.VIDE

    def grandir():
        with open(chemin, "ab") as f:
            f.write(b'{"type":"mode"}\n')

    au_premier_decodage(monkeypatch, grandir)
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_en_cours_pas_masque_par_tours_ou_texte(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "TOURS_MAX", 0)
    chemin = ecrire(tmp_path, base())

    def grandir():
        with open(chemin, "ab") as f:
            f.write(b'{"type":"mode"}\n')

    au_premier_decodage(monkeypatch, grandir)
    assert code_apres(tmp_path) is C.EN_COURS


def test_k6_erreur_de_ligne_prime_sur_en_cours_de_fin(tmp_path, monkeypatch):
    # un refus leve pendant la lecture sort avant le controle de fin
    chemin = ecrire(tmp_path, base() + [b"{json casse"])
    au_premier_decodage(
        monkeypatch, lambda: chemin.write_bytes(chemin.read_bytes() + b"\n")
    )
    assert code_apres(tmp_path) is C.JSON


# ---------------------------------------------------------------- K7 : blocs et tours vides


def test_k7_bloc_text_vide_ou_blanc_ignore_sans_separateur_parasite(tmp_path):
    blocs = [
        {"type": "text", "text": ""},
        {"type": "text", "text": "A"},
        {"type": "text", "text": "  \n\t"},
        {"type": "text", "text": "B"},
        {"type": "text", "text": ""},
    ]
    lignes = base()
    lignes[2] = sophia(3, 2, blocs)
    ecrire(tmp_path, lignes)
    assert lire(tmp_path).tours[1].texte == "A\n\nB"


def test_k7_bloc_text_non_vide_garde_tel_quel(tmp_path):
    lignes = base()
    lignes[2] = sophia(3, 2, [{"type": "text", "text": "  A \n"}])
    ecrire(tmp_path, lignes)
    assert lire(tmp_path).tours[1].texte == "  A \n"


@pytest.mark.parametrize(
    "texte", ["", " ", "\n\n", " \t\n"], ids=["vide", "espace", "nl", "mixte"]
)
def test_k7_ligne_assistant_a_texte_blanc_n_est_pas_un_tour(tmp_path, texte):
    lignes = base()
    lignes[2] = sophia(3, 2, [{"type": "text", "text": texte}])
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [("utilisateur", "Bonjour")]


def test_k7_blocs_blancs_seuls_ne_coupent_ni_ne_fusionnent_pas_a_tort(tmp_path):
    lignes = [
        lg(1, None, "attachment"),
        humain(2, 1, "Q"),
        sophia(3, 2, "A"),
        sophia(4, 3, [{"type": "text", "text": ""}]),
        sophia(5, 4, "B"),
    ]
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [("utilisateur", "Q"), ("sophia", "A\n\nB")]


@pytest.mark.parametrize(
    "texte", ["", " ", "\n", " \t\n "], ids=["vide", "espace", "nl", "mixte"]
)
def test_k7_tour_humain_vide_ou_blanc_ignore(tmp_path, texte):
    lignes = base()
    lignes[1] = humain(2, 1, texte)
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [("sophia", "Salut")]


def test_k7_tour_humain_vide_ne_scinde_pas_les_textes_de_sophia(tmp_path):
    lignes = [
        lg(1, None, "attachment"),
        humain(2, 1, "Q"),
        sophia(3, 2, "A"),
        humain(4, 3, "  "),
        sophia(5, 4, "B"),
    ]
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path)) == [("utilisateur", "Q"), ("sophia", "A\n\nB")]


def test_k7_tour_humain_vide_ne_compte_pas_dans_tours_max(tmp_path, monkeypatch):
    lignes = base()
    lignes.insert(1, humain(9, 1, " "))
    lignes[2] = humain(2, 9, "Bonjour")
    monkeypatch.setattr(mod, "TOURS_MAX", 2)
    assert len(lire_ecrit(tmp_path, lignes).tours) == 2


def test_k7_tour_humain_vide_garde_les_controles_de_forme(tmp_path):
    # le tour vide est ignore APRES les controles de forme : un drapeau a
    # type faux ou un turnOrigin autre reste signale (lacune).
    lignes = base()
    lignes[1] = humain(2, 1, " ", isMeta="oui")
    assert lu(tmp_path, lignes) == ([SALUT], 1)
    lignes[1] = {**humain(2, 1, " "), "turnOrigin": "autre"}
    assert lu(tmp_path, lignes) == ([SALUT], 1)


# ================================================================ correctifs hostile 1 V0-3c


def tours_de(dossier, lignes):
    return roles_textes(lire_ecrit(dossier, lignes))


def synthetique(n, parent, texte, **extra):
    d = sophia(n, parent, texte, **extra)
    d["message"] = {**d["message"], "model": "<synthetic>"}
    return d


def _chaine_voisine(milieu):
    return [
        lg(1, None, "attachment"),
        humain(2, 1, "Q"),
        milieu,
        sophia(4, 3, "Texte normal voisin"),
    ]


# ---- H1 : lignes ecrites par le moteur


def test_h1_constantes_publiques():
    assert mod.MODELE_SYNTHETIQUE == "<synthetic>"
    assert mod.OUTIL_QUESTION == "AskUserQuestion"
    assert mod.ORIGINE_HUMAINE == "human"
    assert set(mod.SOURCES_HUMAINES) == {"typed", "queued", "suggestion_accepted"}


@pytest.mark.parametrize(
    "extra, modele",
    [
        ({}, "<synthetic>"),
        ({"isApiErrorMessage": True}, "m"),
        ({"isApiErrorMessage": True}, "<synthetic>"),
    ],
    ids=["synthetic-sans-drapeau", "drapeau-sans-synthetic", "les-deux"],
)
def test_h1_ligne_moteur_ignoree_sans_refus(tmp_path, extra, modele):
    ligne = sophia(3, 2, "API Error " + SECRET, **extra)
    ligne["message"] = {**ligne["message"], "model": modele}
    t = tours_de(tmp_path, _chaine_voisine(ligne))
    assert t == [("utilisateur", "Q"), ("sophia", "Texte normal voisin")]


def test_h1_drapeau_faux_ou_absent_garde_le_texte(tmp_path):
    t = tours_de(
        tmp_path, _chaine_voisine(sophia(3, 2, "garde", isApiErrorMessage=False))
    )
    assert t == [("utilisateur", "Q"), ("sophia", "garde\n\nTexte normal voisin")]


@pytest.mark.parametrize("valeur", ["true", 1, None, [], "", 0], ids=repr)
def test_h1_drapeau_non_booleen_lacune(tmp_path, valeur):
    # Rien ne dit si la ligne est de Sophia ou du moteur : lacune, texte non rendu.
    attendu = [("utilisateur", "Q"), ("sophia", "Texte normal voisin")]
    ligne = sophia(3, 2, SECRET, isApiErrorMessage=valeur)
    assert lu(tmp_path, _chaine_voisine(ligne)) == (attendu, 1)
    # `<synthetic>` suffit a prouver une ligne du moteur (H1) : rien n'est perdu.
    ligne = synthetique(3, 2, SECRET, isApiErrorMessage=valeur)
    assert lu(tmp_path, _chaine_voisine(ligne)) == (attendu, 0)


# ---- H2 : AskUserQuestion


def test_h2_tool_use_question_lacune_texte_voisin_rendu(tmp_path):
    blocs = [
        {"type": "text", "text": "Je demande"},
        {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {}},
    ]
    assert lu(tmp_path, _chaine_voisine(sophia(3, 2, blocs))) == (
        [("utilisateur", "Q"), ("sophia", "Je demande\n\nTexte normal voisin")],
        1,
    )


def test_h2_tool_use_question_seul_lacune(tmp_path):
    blocs = [{"type": "tool_use", "id": "t1", "name": "AskUserQuestion"}]
    assert lu(tmp_path, _chaine_voisine(sophia(3, 2, blocs))) == (
        [("utilisateur", "Q"), ("sophia", "Texte normal voisin")],
        1,
    )


def test_h2_autre_tool_use_pas_de_refus(tmp_path):
    blocs = [
        {"type": "text", "text": "Je lis"},
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {}},
    ]
    t = tours_de(tmp_path, _chaine_voisine(sophia(3, 2, blocs)))
    assert t == [("utilisateur", "Q"), ("sophia", "Je lis\n\nTexte normal voisin")]


# ---- R2 durci


def _humain_sans(*cles, **remplace):
    d = sans(humain(2, 1, "Q"), *cles)
    d.update(remplace)
    return [lg(1, None, "attachment"), d, sophia(3, 2, "R")]


@pytest.mark.parametrize(
    "lignes",
    [
        _humain_sans("promptSource"),
        _humain_sans(promptSource="autre"),
        _humain_sans(promptSource=None),
        _humain_sans(promptSource=["typed"]),
        _humain_sans("origin"),
        _humain_sans(origin={"kind": "autre"}),
        _humain_sans(origin={"kind": "peer"}),
        _humain_sans(origin={}),
        _humain_sans(origin="human"),
        _humain_sans(origin=None),
        _humain_sans("promptSource", "origin"),
    ],
    ids=[
        "source-absente",
        "source-autre",
        "source-null",
        "source-liste",
        "origin-absent",
        "kind-autre",
        "kind-peer",
        "origin-vide",
        "origin-str",
        "origin-null",
        "ni-l-un-ni-l-autre",
    ],
)
def test_r2_tour_human_sans_marques_lacune_pas_rendu(tmp_path, lignes):
    assert lu(tmp_path, lignes) == ([("sophia", "R")], 1)


@pytest.mark.parametrize("source", ["typed", "queued", "suggestion_accepted"])
def test_r2_sources_humaines_kind_human_rendues(tmp_path, source):
    assert lu(tmp_path, _humain_sans(promptSource=source)) == (
        [("utilisateur", "Q"), ("sophia", "R")],
        0,
    )


def test_r2_bash_stdout_human_sans_source_lacune_pas_rendu(tmp_path):
    lignes = _humain_sans("promptSource", "origin")
    lignes[1]["message"] = {"role": "user", "content": "<bash-stdout>" + SECRET}
    assert lu(tmp_path, lignes) == ([("sophia", "R")], 1)
    assert not secret_dans(repr(lire(tmp_path)))


# ---- H4 : descripteur hors plage


def test_h4_descripteur_max_traverse_en_oserror_pas_entree():
    with pytest.raises(OSError) as e:
        lire_transcription(2**31 - 1, SESSION)
    assert not isinstance(e.value, TranscriptionIllisible)


@pytest.mark.parametrize("projet", [2**31, 2**31 + 1, 2**63, 2**64, 10**30])
def test_h4_descripteur_hors_plage_entree(projet):
    with pytest.raises(TranscriptionIllisible) as e:
        lire_transcription(projet, SESSION)
    assert e.value.code is C.ENTREE


# ---- H3 : aucune locale ne garde de texte retenu


def fuites(exc):
    """(fonction, locale) des cadres hors de ce fichier de test qui gardent SECRET
    ou un lecteur bufferise, sur toute la traceback et les exceptions enchainees."""
    import io

    sortie, pile, vus = [], [exc], set()
    while pile:
        x = pile.pop()
        if x is None or id(x) in vus:
            continue
        vus.add(id(x))
        tb = x.__traceback__
        while tb:
            f = tb.tb_frame
            if f.f_code.co_filename != __file__:
                for k, v in list(f.f_locals.items()):
                    if SECRET in repr(v) or isinstance(v, io.BufferedReader):
                        sortie.append((f.f_code.co_name, k))
            tb = tb.tb_next
        pile += [x.__cause__, x.__context__]
    return sortie


def _lignes_secret():
    return [
        lg(1, None, "attachment"),
        humain(2, 1, SECRET),
        sophia(3, 2, "Reponse " + SECRET),
        humain(4, 3, "Suite " + SECRET),
        sophia(5, 4, "Fin"),
    ]


def _capter(dossier):
    try:
        lire(dossier)
    except BaseException as e:  # noqa: BLE001 - on inspecte ce qui sort
        return e
    raise AssertionError("rien leve")


def _declencheur_orphelin(dossier, mp):
    lignes = _lignes_secret()
    lignes.append(humain(9, 77, SECRET))
    ecrire(dossier, lignes)
    return TranscriptionIllisible


def _declencheur_tours(dossier, mp):
    ecrire(dossier, _lignes_secret())
    mp.setattr(mod, "TOURS_MAX", 2)
    return TranscriptionIllisible


def _declencheur_texte(dossier, mp):
    ecrire(dossier, _lignes_secret())
    mp.setattr(mod, "TOTAL_MAX", 40)
    return TranscriptionIllisible


def _declencheur_texte_tour(dossier, mp):
    ecrire(dossier, _lignes_secret())
    mp.setattr(mod, "TOUR_MAX", 30)
    return TranscriptionIllisible


def _declencheur_oserror_fstat_final(dossier, mp):
    ecrire(dossier, _lignes_secret())
    reel, n = os.fstat, [0]

    def faux(fd):
        # seulement quand le module appelle : pytest utilise aussi os.fstat
        if sys._getframe(1).f_code.co_filename != mod.__file__:
            return reel(fd)
        n[0] += 1
        if n[0] >= 2:
            raise OSError(5, "EIO")
        return reel(fd)

    mp.setattr(os, "fstat", faux)
    return OSError


def _declencheur_oserror_lecture(dossier, mp):
    ecrire(dossier, _lignes_secret())

    class Fichier:
        def __init__(self, *a, **k):
            self.f, self.k = open(*a, **k), 0  # noqa: SIM115

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def __getattr__(self, nom):
            return getattr(self.f, nom)

        def readline(self, *a):
            self.k += 1
            if self.k == 4:
                raise OSError(5, "EIO")
            return self.f.readline(*a)

    mp.setattr(mod, "open", Fichier, raising=False)
    return OSError


DECLENCHEURS = {
    "orphelin": _declencheur_orphelin,
    "tours": _declencheur_tours,
    "texte-total": _declencheur_texte,
    "texte-tour": _declencheur_texte_tour,
    "oserror-fstat-final": _declencheur_oserror_fstat_final,
    "oserror-lecture": _declencheur_oserror_lecture,
}


@pytest.mark.parametrize("nom", list(DECLENCHEURS))
def test_h3_aucune_locale_ne_garde_un_texte_retenu(tmp_path, monkeypatch, nom):
    attendu = DECLENCHEURS[nom](tmp_path, monkeypatch)
    exc = _capter(tmp_path)
    assert isinstance(exc, attendu)
    assert fuites(exc) == []


def test_h3_oserror_garde_type_et_args(tmp_path, monkeypatch):
    _declencheur_oserror_fstat_final(tmp_path, monkeypatch)
    exc = _capter(tmp_path)
    assert type(exc) is OSError and exc.args == (5, "EIO")


def test_h3_temoin_le_parcours_detecte_une_fuite(tmp_path, monkeypatch):
    # Sans le vidage des cadres, la meme erreur laisse des textes en locale :
    # le parcours doit le voir (sinon les bancs ci-dessus ne prouvent rien).
    monkeypatch.setattr(mod, "_vider_cadres", lambda erreur, avant: None)
    _declencheur_oserror_lecture(tmp_path, monkeypatch)
    assert fuites(_capter(tmp_path)) != []


def test_h3_temoin_fuite_plantee_dans_le_contexte_enchaine():
    # cadre de fonction d'un AUTRE fichier que celui-ci (sinon ecarte par `fuites`)
    espace = {}
    exec(  # noqa: S102
        compile(
            "def plante(secret):\n    cache = 'x ' + secret\n    raise ValueError\n",
            "<cadre-externe>",
            "exec",
        ),
        espace,
    )

    def plante():
        espace["plante"](SECRET)

    try:
        try:
            plante()
        except ValueError:
            raise KeyError from None
    except KeyError as e:
        assert fuites(e) != []


def test_h3_cadres_de_l_appelant_intacts(tmp_path, monkeypatch):
    _declencheur_oserror_fstat_final(tmp_path, monkeypatch)
    garde = "GARDE-APPELANT"
    try:
        raise ValueError("appelant")
    except ValueError as v:
        exc = _capter(tmp_path)
        assert exc.__context__ is v
        assert v.__traceback__.tb_frame.f_locals["garde"] == garde


# ------------------------------------------- hostile 2 V0-3c : N1 (file d'attente)


def _en_file(origine="ABSENT", **piece):
    p = {"type": "queued_command", "prompt": "HUMAIN-ANNULE", "commandMode": "prompt"}
    if origine != "ABSENT":
        p["origin"] = origine
    p.update(piece)
    return lg(9, 3, "attachment", attachment=p)


def test_constantes_file_attente():
    assert mod.SOUS_TYPE_EN_FILE == "queued_command"
    assert mod.ORIGINES_NON_HUMAINES == frozenset({"task-notification", "peer"})


def test_file_attente_humaine_sans_humanturn_lacune(tmp_path):
    # Un critere du contrat (A3) manque : origine non prouvee.
    lignes = [*base(), _en_file({"kind": "human"})]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 1)


@pytest.mark.parametrize("kind", ["task-notification", "peer"])
def test_file_attente_non_humaine_ignoree(tmp_path, kind):
    # `humanTurn` vrai ne suffit pas : c'est l'origine qui ecarte.
    for piece in ({}, {"humanTurn": True}):
        lignes = [*base(), _en_file({"kind": kind}, **piece)]
        assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 0)


@pytest.mark.parametrize(
    "origine",
    [
        "ABSENT",
        None,
        "human",
        ["peer"],
        {},
        {"kind": None},
        {"kind": 3},
        {"kind": ["peer"]},
        {"kind": {"a": 1}},
        {"kind": "autre"},
        {"kind": "Peer"},
        {"kind": ""},
    ],
    ids=[
        "absent",
        "null",
        "str",
        "liste",
        "vide",
        "kind-null",
        "kind-int",
        "kind-liste",
        "kind-dict",
        "kind-autre",
        "kind-casse",
        "kind-vide",
    ],
)
def test_file_attente_origine_non_conforme_lacune(tmp_path, origine):
    # Tout le reste est conforme : seule l'origine manque.
    lignes = [*base(), _en_file(origine, humanTurn=True)]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 1)


def test_autre_sous_type_attachment_non_concerne(tmp_path):
    lignes = [*base(), _en_file({"kind": "human"}, type="date", humanTurn=True)]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 0)


# ------------------------------------------- hostile 2 V0-3c : N3 (horodatage)


def _avec_horo(horo):
    lignes = base()
    lignes[1] = humain(2, 1, "Bonjour", horo)
    return lignes


@pytest.mark.parametrize(
    "horo, attendu",
    [
        (
            "2026-11-16T13:02:00.002Z",
            datetime(2026, 11, 16, 13, 2, 0, 2000, tzinfo=UTC),
        ),
        (
            "2026-11-16T23:30:00.123Z",
            datetime(2026, 11, 16, 23, 30, 0, 123000, tzinfo=UTC),
        ),
        ("2026-01-01T00:00:00.000Z", datetime(2026, 1, 1, tzinfo=UTC)),
        (
            "2026-12-31T23:59:59.999Z",
            datetime(2026, 12, 31, 23, 59, 59, 999000, tzinfo=UTC),
        ),
        (
            "2028-02-29T10:00:00.500Z",
            datetime(2028, 2, 29, 10, 0, 0, 500000, tzinfo=UTC),
        ),
    ],
)
def test_horodatage_valeurs(tmp_path, horo, attendu):
    ecrire(tmp_path, _avec_horo(horo))
    h = lire(tmp_path).tours[0].horodatage
    assert h == attendu
    assert h.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "horo",
    [
        "2026-02-30T10:00:00.000Z",
        "2026-13-01T10:00:00.000Z",
        "2026-00-10T10:00:00.000Z",
        "2026-04-31T10:00:00.000Z",
        "2026-02-29T10:00:00.000Z",  # 2026 non bissextile
        "2100-02-29T10:00:00.000Z",  # siecle non bissextile
        "2026-11-16T24:00:00.000Z",
        "2026-11-16T10:60:00.000Z",
    ],
)
def test_horodatage_impossible_lacune(tmp_path, horo):
    assert lu(tmp_path, _avec_horo(horo)) == ([SALUT], 1)


def test_aucun_strptime_pendant_la_lecture(tmp_path, monkeypatch):
    import _strptime

    def interdit(*a, **k):
        raise AssertionError("strptime appele")

    class Datetime(datetime):
        @classmethod
        def strptime(cls, *a, **k):
            interdit()

    monkeypatch.setattr(mod, "datetime", Datetime)
    monkeypatch.setattr(_strptime, "_strptime", interdit)
    ecrire(tmp_path, nominal())
    t = lire(tmp_path)
    assert t.tours[0].horodatage == datetime(2026, 11, 16, 13, 2, 0, 2000, tzinfo=UTC)


# ------------------------------------------- profondeur JSON (PROFONDEUR_MAX)


def _imbrique(niveaux: int, ouvrant: str = "[") -> bytes:
    """Valeur imbriquee de `niveaux` niveaux ; `ouvrant` : `[`, `{` ou `mixte`."""
    ouv, fer = [], []
    for i in range(niveaux):
        o = ouvrant if ouvrant != "mixte" else "[{"[i % 2]
        ouv.append('{"k":' if o == "{" else "[")
        fer.append("}" if o == "{" else "]")
    return ("".join(ouv) + "0" + "".join(reversed(fer))).encode()


def _ligne_profonde(genre: str, profondeur: int, ouvrant: str = "[") -> bytes:
    """Une ligne JSON dont la profondeur totale est exactement `profondeur`
    (l'objet de la ligne compte pour 1)."""
    valeur = _imbrique(profondeur - 1, ouvrant)
    if genre == "meta":
        return b'{"type":"mode","x":' + valeur + b"}"
    assert genre == "user"
    d = humain(4, 3, "suite")
    return json.dumps(d).encode()[:-1] + b',"x":' + valeur + b"}"


def _avec(ligne: bytes):
    lignes = base()
    lignes.append(ligne)
    return lignes


def test_profondeur_max_publique():
    assert mod.PROFONDEUR_MAX == 64


@pytest.mark.parametrize("genre", ["meta", "user"])
@pytest.mark.parametrize("ouvrant", ["[", "{", "mixte"])
def test_profondeur_exactement_max_acceptee(tmp_path, genre, ouvrant):
    p = mod.PROFONDEUR_MAX
    ecrire(tmp_path, _avec(_ligne_profonde(genre, p, ouvrant)))
    lire(tmp_path)


@pytest.mark.parametrize("genre", ["meta", "user"])
@pytest.mark.parametrize("ouvrant", ["[", "{", "mixte"])
def test_profondeur_max_plus_un_refusee_json(tmp_path, genre, ouvrant):
    p = mod.PROFONDEUR_MAX + 1
    assert code(tmp_path, _avec(_ligne_profonde(genre, p, ouvrant))) is C.JSON


@pytest.mark.parametrize("car", ["[", "{"])
def test_crochets_dans_chaine_ne_comptent_pas(tmp_path, car):
    ligne = b'{"type":"mode","x":"' + car.encode() * 1000 + b'"}'
    ecrire(tmp_path, _avec(ligne))
    lire(tmp_path)


def test_guillemet_echappe_en_fin_de_chaine_puis_vrais_crochets(tmp_path):
    # chaine `[[[\"` : le \" ne ferme pas la chaine ; les crochets restent dedans.
    # Puis exactement PROFONDEUR_MAX-1 vrais niveaux (+1 pour l'objet) : accepte.
    n = mod.PROFONDEUR_MAX - 1
    reel = b"[" * n + b"0" + b"]" * n
    ligne = b'{"type":"mode","a":"[[[\\"[[[","x":' + reel + b"}"
    ecrire(tmp_path, _avec(ligne))
    lire(tmp_path)
    ligne = b'{"type":"mode","a":"[[[\\"[[[","x":[' + reel + b"]}"
    assert code(tmp_path, _avec(ligne)) is C.JSON


def test_antislash_double_en_fin_de_chaine_puis_vrais_crochets(tmp_path):
    # chaine `[[[\\` : l'antislash est echappe, le " suivant FERME la chaine ;
    # les crochets qui suivent sont reels et comptent.
    n = mod.PROFONDEUR_MAX - 1
    reel = b"[" * n + b"0" + b"]" * n
    ligne = b'{"type":"mode","a":"[[[\\\\","x":' + reel + b"}"
    ecrire(tmp_path, _avec(ligne))
    lire(tmp_path)
    ligne = b'{"type":"mode","a":"]]]\\\\","x":[' + reel + b"]}"
    assert code(tmp_path, _avec(ligne)) is C.JSON


def test_fermants_en_chaine_ne_decomptent_pas(tmp_path):
    # des `]` dans une chaine ne doivent pas faire redescendre le compteur
    n = mod.PROFONDEUR_MAX
    ligne = b'{"type":"mode","a":"' + b"]}" * 500 + b'","x":' + _imbrique(n) + b"}"
    assert code(tmp_path, _avec(ligne)) is C.JSON


@pytest.mark.parametrize(
    "motif",
    [b'"[\\"', b"\\" * 2 + b'"', b'"', b"\\"],
    ids=["alternance", "antislash-guillemet", "guillemets", "antislash"],
)
def test_ligne_pathologique_proche_de_ligne_max_borne_en_temps(tmp_path, motif):
    import time

    corps = (motif * (mod.LIGNE_MAX // len(motif)))[: mod.LIGNE_MAX - 100]
    ligne = b'{"type":"mode","x":"' + corps
    donnees = octets(base()) + ligne + b"\n"
    ecrire(tmp_path, donnees)
    t0 = time.monotonic()
    try:
        lire(tmp_path)
    except TranscriptionIllisible:
        pass
    duree = time.monotonic() - t0
    print(f"DUREE {motif!r}: {duree:.2f}s")
    assert duree < 5


# ================================================================ M-a, point A


def file_humaine(n, parent, texte, source=None, **piece):
    """Message tape pendant un tour : piece jointe, tous criteres du contrat A3."""
    p = {
        "type": "queued_command",
        "prompt": texte,
        "commandMode": "prompt",
        "origin": {"kind": "human"},
        "humanTurn": True,
    }
    if source is not None:
        p["source_uuid"] = source
    p.update(piece)
    return lg(n, parent, "attachment", attachment=p)


def fin_de_tache(n, parent, texte, **extra):
    return lg(
        n,
        parent,
        "user",
        **{
            "message": {"role": "user", "content": texte},
            "turnOrigin": "task_notification",
            "promptSource": "system",
            "origin": {"kind": "task-notification"},
            **extra,
        },
    )


def outil(n, parent):
    """Un appel d'outil et son resultat : lignes `n` et `n + 1`."""
    return [
        sophia(
            n, parent, [{"type": "tool_use", "id": "t", "name": "Read", "input": {}}]
        ),
        lg(
            n + 1,
            n,
            "user",
            message={
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t", "content": SECRET}
                ],
            },
        ),
    ]


IMAGE = {"type": "image", "source": {"type": "base64", "data": SECRET}}


def texte_bloc(texte):
    return {"type": "text", "text": texte}


# ---- A2, A3 : les tours humains admis


def test_a3_message_en_file_rendu_a_sa_place_avec_son_horodatage(tmp_path):
    lignes = [
        lg(1, None, "attachment"),
        humain(2, 1, "Q"),
        sophia(3, 2, "Avant"),
        file_humaine(4, 3, "  Pendant \n"),
        sophia(5, 4, "Apres"),
    ]
    assert lu(tmp_path, lignes) == (
        [
            ("utilisateur", "Q"),
            ("sophia", "Avant"),
            ("utilisateur", "  Pendant \n"),
            ("sophia", "Apres"),
        ],
        0,
    )
    h = lire(tmp_path).tours[2].horodatage
    assert h == datetime(2026, 11, 16, 13, 4, 0, 4000, tzinfo=UTC)


@pytest.mark.parametrize("texte", ["", " \n\t"], ids=["vide", "blanc"])
def test_a3_message_en_file_blanc_ni_tour_ni_lacune(tmp_path, texte):
    lignes = [*base(), file_humaine(4, 3, texte)]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 0)


@pytest.mark.parametrize(
    "piece",
    [
        {"humanTurn": False},
        {"humanTurn": None},
        {"humanTurn": 1},
        {"humanTurn": "true"},
        {"commandMode": "bash"},
        {"commandMode": "task-notification"},
        {"commandMode": None},
        {"isMeta": True},
        {"prompt": None},
        {"prompt": 5},
        {"prompt": []},
    ],
    ids=lambda p: "-".join(f"{k}={v}" for k, v in p.items()),
)
def test_a3_un_critere_manque_lacune_pas_rendu(tmp_path, piece):
    lignes = [*base(), file_humaine(4, 3, SECRET, **piece)]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 1)


@pytest.mark.parametrize("cle", mod.DRAPEAUX_NON_HUMAINS)
def test_a3_drapeau_non_humain_sur_la_ligne_lacune_pas_rendu(tmp_path, cle):
    lignes = [*base(), {**file_humaine(4, 3, SECRET), cle: True}]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 1)


@pytest.mark.parametrize("cle", ["humanTurn", "commandMode", "origin", "prompt"])
def test_a3_un_champ_absent_lacune_pas_rendu(tmp_path, cle):
    ligne = file_humaine(4, 3, SECRET)
    ligne["attachment"] = sans(ligne["attachment"], cle)
    assert lu(tmp_path, [*base(), ligne]) == ([BONJOUR, SALUT], 1)


def test_a3_message_en_file_a_image_texte_rendu_image_en_lacune(tmp_path):
    lignes = [*base(), file_humaine(4, 3, [texte_bloc("Vois"), IMAGE])]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "Vois")], 1)


@pytest.mark.parametrize("ordre", ["file-avant", "user-avant"])
def test_a3_meme_message_en_file_et_en_ligne_user_compte_une_fois(tmp_path, ordre):
    if ordre == "file-avant":
        suite = [file_humaine(4, 3, "Encore", source=uid(5)), humain(5, 4, "Encore")]
    else:
        suite = [humain(4, 3, "Encore"), file_humaine(5, 4, "Encore", source=uid(4))]
    lignes = [*base(), *suite, sophia(6, 5, "Fin")]
    assert lu(tmp_path, lignes) == (
        [BONJOUR, SALUT, ("utilisateur", "Encore"), ("sophia", "Fin")],
        0,
    )


def test_a3_meme_message_deux_fois_en_file_compte_une_fois(tmp_path):
    lignes = [
        *base(),
        file_humaine(4, 3, "Encore", source=uid(50)),
        file_humaine(5, 4, "Encore", source=uid(50)),
    ]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "Encore")], 0)


def test_a3_source_uuid_sans_retour_garde_le_message(tmp_path):
    lignes = [*base(), file_humaine(4, 3, "Encore", source=uid(50))]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "Encore")], 0)


def test_a3_meme_texte_sans_lien_par_source_uuid_reste_deux_messages(tmp_path):
    # Le double compte se juge a l'identifiant, jamais au texte.
    lignes = [
        *base(),
        file_humaine(4, 3, "oui", source=uid(50)),
        file_humaine(5, 4, "oui", source=uid(51)),
        file_humaine(6, 5, "oui"),
        humain(7, 6, "oui"),
    ]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT] + [("utilisateur", "oui")] * 4, 0)


def test_a3_source_uuid_d_une_ligne_non_rendue_garde_le_message(tmp_path):
    # La ligne `user` n'a rien donne (origine non prouvee) : le message en file
    # reste la seule trace de ce que la personne a tape.
    ligne = lg(4, 3, "user", message={"role": "user", "content": SECRET})
    lignes = [*base(), ligne, file_humaine(5, 4, "Encore", source=uid(4))]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "Encore")], 1)


def test_a3_source_uuid_d_une_ligne_de_sophia_ne_perd_pas_le_message(tmp_path):
    # Le contrat ne retire que « le meme message en ligne `user` ».
    lignes = [*base(), file_humaine(4, 3, "Encore", source=uid(3))]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "Encore")], 0)


def test_a3_message_en_file_hors_chaine_jamais_perdu_en_silence(tmp_path):
    lignes = base()
    lignes.insert(2, file_humaine(9, 2, SECRET))
    assert code(tmp_path, lignes) is C.RAMIFICATION


def test_a3_bornes_et_encodage_valent_pour_un_message_en_file(tmp_path, monkeypatch):
    assert code(tmp_path, [*base(), file_humaine(4, 3, "a\ud800")]) is C.JSON
    monkeypatch.setattr(mod, "TOUR_MAX", 10)
    lignes = [*base(), file_humaine(4, 3, "x" * 10)]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "x" * 10)], 0)
    assert code(tmp_path, [*base(), file_humaine(4, 3, "x" * 11)]) is C.TEXTE
    monkeypatch.setattr(mod, "TOURS_MAX", 2)
    assert code(tmp_path, lignes) is C.TOURS


# ---- A4 : fin de delegation


def test_a4_fin_de_tache_jamais_rendue_ni_comptee(tmp_path):
    lignes = [
        *base(),
        fin_de_tache(4, 3, SECRET),
        sophia(5, 4, "Suite"),
        fin_de_tache(6, 5, [texte_bloc(SECRET)]),
    ]
    assert lu(tmp_path, lignes) == ([BONJOUR, ("sophia", "Salut\n\nSuite")], 0)


@pytest.mark.parametrize(
    "extra",
    [
        {"origin": {"kind": "human"}},
        {"origin": {"kind": "peer"}},
        {"origin": None},
        {"turnOrigin": "human"},
        {"turnOrigin": "human", "promptSource": "typed"},
        {"turnOrigin": "task-notification"},
        {"origin": {"kind": "human"}, "promptSource": "typed"},
    ],
    ids=[
        "origine-human",
        "origine-peer",
        "origine-null",
        "turnorigin-human",
        "turnorigin-human-typed",
        "turnorigin-tiret",
        "seul-turnorigin-la-trahit",
    ],
)
def test_a4_marques_de_tache_incoherentes_lacune_jamais_rendues(tmp_path, extra):
    lignes = [*base(), fin_de_tache(4, 3, SECRET, **extra)]
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 1)


# ---- A5 : jamais rendu comme humain sans preuve


def _melanges_user():
    absent = object()
    for tour in (absent, None, "human", "Human", "agent", "task_notification"):
        for source in (
            absent,
            None,
            "typed",
            "queued",
            "suggestion_accepted",
            "system",
        ):
            for kind in (absent, None, "human", "task-notification", "peer"):
                for drapeau in (
                    None,
                    "isMeta",
                    "isCompactSummary",
                    "isVisibleInTranscriptOnly",
                ):
                    extra = {}
                    if tour is not absent:
                        extra["turnOrigin"] = tour
                    if source is not absent:
                        extra["promptSource"] = source
                    if kind is not absent:
                        extra["origin"] = {"kind": kind}
                    if drapeau:
                        extra[drapeau] = True
                    prouve = (
                        tour == "human"
                        and source in ("typed", "queued", "suggestion_accepted")
                        and kind == "human"
                        and drapeau is None
                    )
                    yield extra, prouve


@pytest.mark.parametrize(
    "contenu",
    [SECRET, "<bash-stdout>" + SECRET + "</bash-stdout>", [texte_bloc(SECRET)]],
    ids=["texte", "sortie-de-commande", "bloc"],
)
def test_a5_texte_rendu_comme_humain_si_et_seulement_si_l_origine_est_prouvee(
    tmp_path, contenu
):
    rendus = 0
    for extra, prouve in _melanges_user():
        ligne = lg(2, 1, "user", message={"role": "user", "content": contenu}, **extra)
        tours, lacunes = lu(tmp_path, avec_user(ligne))
        if prouve:
            rendus += 1
            texte = contenu if isinstance(contenu, str) else SECRET
            assert (tours, lacunes) == ([("utilisateur", texte), ("sophia", "R")], 0)
        else:
            assert tours == [("sophia", "R")], extra
    assert rendus == 3


@pytest.mark.parametrize(
    "contenu",
    ["<bash-input>ls</bash-input>", "<bash-stdout>x</bash-stdout><bash-stderr>"],
    ids=["commande", "sortie"],
)
@pytest.mark.parametrize("marques", [{}, {"turnOrigin": "human"}], ids=["nue", "human"])
def test_a5_commande_locale_bang_lacune_jamais_rendue(tmp_path, contenu, marques):
    assert lu(tmp_path, avec_user(user_str(contenu, **marques))) == (
        [("sophia", "R")],
        1,
    )


# ---- A5 : blocs non textuels


@pytest.mark.parametrize(
    "contenu, textes, lacunes",
    [
        ([texte_bloc("Vois"), IMAGE], ["Vois"], 1),
        ([IMAGE, texte_bloc("Vois"), IMAGE], ["Vois"], 2),
        ([IMAGE], [], 1),
        ([IMAGE, texte_bloc(" ")], [], 1),
        ([texte_bloc("Un"), texte_bloc("Deux")], ["Un\n\nDeux"], 0),
        ([texte_bloc("Un"), {"type": "text", "text": 5}], ["Un"], 1),
        ([texte_bloc("Un"), {"type": "futur", "x": SECRET}], ["Un"], 1),
    ],
    ids=[
        "texte+image",
        "deux-images",
        "image-seule",
        "image+blanc",
        "deux-textes",
        "texte-non-str",
        "bloc-inconnu",
    ],
)
def test_a5_message_humain_en_blocs(tmp_path, contenu, textes, lacunes):
    lignes = avec_user(humain(2, 1, contenu))
    attendu = [("utilisateur", t) for t in textes] + [("sophia", "R")]
    assert lu(tmp_path, lignes) == (attendu, lacunes)
    assert not secret_dans(repr(lire(tmp_path)))


def test_a5_question_a_choix_et_sa_reponse_une_lacune_par_appel(tmp_path):
    question = {
        "type": "tool_use",
        "id": "q",
        "name": "AskUserQuestion",
        "input": {"questions": [SECRET]},
    }
    reponse = {"type": "tool_result", "tool_use_id": "q", "content": SECRET}
    lignes = [
        *base(),
        sophia(4, 3, [texte_bloc("Je demande"), question, question]),
        lg(5, 4, "user", message={"role": "user", "content": [reponse, reponse]}),
        sophia(6, 5, "Compris"),
    ]
    assert lu(tmp_path, lignes) == (
        [BONJOUR, ("sophia", "Salut\n\nJe demande\n\nCompris")],
        2,
    )


@pytest.mark.parametrize("genre", ["thinking", "redacted_thinking", "tool_use"])
def test_a5_blocs_ecartes_par_decision_ne_sont_pas_des_lacunes(tmp_path, genre):
    lignes = [*base(), sophia(4, 3, [{"type": genre, "x": SECRET}, texte_bloc("B")])]
    assert lu(tmp_path, lignes) == ([BONJOUR, ("sophia", "Salut\n\nB")], 0)


def test_a5_les_lacunes_s_additionnent(tmp_path):
    lignes = [
        *base(),
        lg(4, 3, "user", message={"role": "user", "content": SECRET}),
        humain(5, 4, [texte_bloc("Vois"), IMAGE, IMAGE]),
        sophia(6, 5, [{"type": "tool_use", "id": "q", "name": "AskUserQuestion"}]),
        file_humaine(7, 6, SECRET, humanTurn=False),
        sophia(8, 7, "Fin"),
    ]
    attendu = [BONJOUR, SALUT, ("utilisateur", "Vois"), ("sophia", "Fin")]
    assert lu(tmp_path, lignes) == (attendu, 5)
    assert lu(tmp_path, octets(lignes) + b'{"type"') == (attendu, 6)


# ---- A5 : derniere ligne coupee


def test_a5_derniere_ligne_coupee_ou_que_tombe_la_coupe(tmp_path):
    # Coupe apres chaque octet de la derniere ligne, y compris dans un caractere
    # UTF-8, et juste avant son `\n` : jamais rendue, meme entiere.
    ligne = json.dumps(humain(4, 3, "é" + SECRET), ensure_ascii=False).encode()
    entier = octets(base())
    for n in range(1, len(ligne) + 1):
        assert lu(tmp_path, entier + ligne[:n]) == ([BONJOUR, SALUT], 1), n
    complet = ([BONJOUR, SALUT, ("utilisateur", "é" + SECRET)], 0)
    assert lu(tmp_path, entier + ligne + b"\n") == complet


def test_a5_ligne_invalide_terminee_reste_un_refus(tmp_path):
    # Avec son `\n`, ce n'est plus une ecriture interrompue ; ailleurs qu'a la fin
    # non plus.
    entier = octets(base())
    assert code(tmp_path, entier + b'{"type":"mo\n') is C.JSON
    suite = octets([humain(4, 3, "x")])
    assert code(tmp_path, entier + b'{"type":"mo\n' + suite) is C.JSON


# ---- A5 : les refus entiers restent, meme avec des lacunes


REFUS_ENTIERS = {
    "sidechain": (lambda: [humain(5, 4, "x", isSidechain=True)], C.SIDECHAIN),
    "sidechain-en-file": (
        lambda: [{**file_humaine(5, 4, "x"), "isSidechain": True}],
        C.SIDECHAIN,
    ),
    "session": (lambda: [humain(5, 4, "x", sessionId=uid(99))], C.SESSION),
    "session-en-file": (
        lambda: [{**file_humaine(5, 4, "x"), "sessionId": uid(99)}],
        C.SESSION,
    ),
    "json": (lambda: [b"{casse", humain(5, 4, "x")], C.JSON),
    "orphelin": (lambda: [humain(5, 77, "x")], C.ORPHELIN),
    "ramification": (lambda: [humain(5, 2, "x")], C.RAMIFICATION),
}


@pytest.mark.parametrize("coupee", [False, True], ids=["entiere", "coupee"])
@pytest.mark.parametrize("nom", list(REFUS_ENTIERS))
def test_a5_une_lacune_ne_masque_pas_un_refus_entier(tmp_path, nom, coupee):
    lacune = lg(4, 3, "user", message={"role": "user", "content": SECRET})
    suite, attendu = REFUS_ENTIERS[nom]
    donnees = octets([*base(), lacune, *suite()]) + (b'{"type"' if coupee else b"")
    assert code(tmp_path, donnees) is attendu


def test_a5_droits_et_bornes_refusent_malgre_une_lacune(tmp_path, monkeypatch):
    donnees = octets(base()) + b'{"type"'
    assert code(tmp_path, donnees, mode=0o644) is C.MODE
    monkeypatch.setattr(mod, "TAILLE_MAX", len(donnees) - 1)
    assert code(tmp_path, donnees) is C.TAILLE


# ---- Formes des sessions mesurees sur la VM (registre, mesures 1 et 2) ; contenus
# ---- inventes.


def test_forme_2b3ed9a1_suggestion_file_et_fin_de_tache(tmp_path):
    lignes = [
        lg(1, None, "attachment", attachment={"type": "hook_additional_context"}),
        humain(2, 1, "Premiere question"),
        *outil(3, 2),
        file_humaine(5, 4, "Ajout en cours de route", source=uid(50)),
        sophia(6, 5, "Je delegue"),
        fin_de_tache(7, 6, "<task-notification>" + SECRET),
        sophia(8, 7, "Resultat"),
        {
            **humain(9, 8, "le mot de passage est brindille"),
            "promptSource": "suggestion_accepted",
        },
        sophia(10, 9, "Note"),
        last_prompt(uid(10)),
    ]
    assert lu(tmp_path, lignes) == (
        [
            ("utilisateur", "Premiere question"),
            ("utilisateur", "Ajout en cours de route"),
            ("sophia", "Je delegue\n\nResultat"),
            ("utilisateur", "le mot de passage est brindille"),
            ("sophia", "Note"),
        ],
        0,
    )


def test_forme_c19a3a88_suggestion_en_dernier_message(tmp_path):
    lignes = [
        lg(1, None, "attachment", attachment={"type": "hook_additional_context"}),
        humain(2, 1, "Te souviens-tu ?"),
        sophia(3, 2, [{"type": "thinking", "thinking": SECRET}]),
        sophia(4, 3, "Non"),
        *outil(5, 4),
        fin_de_tache(7, 6, SECRET),
        sophia(8, 7, "Proposition"),
        {**humain(9, 8, "ok, vas-y"), "promptSource": "suggestion_accepted"},
    ]
    assert lu(tmp_path, lignes) == (
        [
            ("utilisateur", "Te souviens-tu ?"),
            ("sophia", "Non\n\nProposition"),
            ("utilisateur", "ok, vas-y"),
        ],
        0,
    )


def test_forme_6309798b_apres_clear_43_lignes(tmp_path):
    # `sessionId` : la session elle-meme partout ; `session_id`, l'ancienne, sur les
    # pieces jointes et les lignes de Sophia.
    ancienne = uid(99)
    lignes = [
        lg(1, None, "attachment", session_id=ancienne, attachment={"type": "date"}),
        lg(
            2,
            1,
            "user",
            message={"role": "user", "content": "<command-name>/clear</command-name>"},
        ),
    ]
    attendu = []
    for n in range(3, 43, 2):
        lignes += [
            humain(n, n - 1, f"Question {n}", ts(3)),
            sophia(n + 1, n, f"Reponse {n}", ts(4), session_id=ancienne),
        ]
        attendu += [("utilisateur", f"Question {n}"), ("sophia", f"Reponse {n}")]
    lignes.append(last_prompt(uid(42)))
    assert len(lignes) == 43
    assert lu(tmp_path, lignes) == (attendu, 0)
    assert lire(tmp_path).session == SESSION


# ------------------------------- correctifs M-a : K1, un doublon doit etre prouve


def _enchainer(*fabriques):
    """`base()`, puis une ligne par fabrique `(n, parent)`, a partir de n4."""
    return [*base(), *(f(n, n - 1) for n, f in enumerate(fabriques, 4))]


def _user(texte):
    return lambda n, p: humain(n, p, texte)


def _file(texte, source):
    return lambda n, p: file_humaine(n, p, texte, source=uid(source))


K1_PAIRES = {
    "file-puis-user": lambda a, b: _enchainer(_file(a, 5), _user(b)),
    "user-puis-file": lambda a, b: _enchainer(_user(a), _file(b, 4)),
    "file-puis-file": lambda a, b: _enchainer(_file(a, 50), _file(b, 50)),
}


@pytest.mark.parametrize("paire", K1_PAIRES)
def test_k1_meme_uuid_meme_texte_un_seul_rendu(tmp_path, paire):
    lignes = K1_PAIRES[paire]("Encore", "Encore")
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT, ("utilisateur", "Encore")], 0)


@pytest.mark.parametrize("paire", K1_PAIRES)
@pytest.mark.parametrize(
    "a, b",
    [("un", "deux"), ("deux", "un"), ("Encore", "Encore "), ("Encore", "encore")],
)
def test_k1_meme_uuid_texte_different_deux_rendus(tmp_path, paire, a, b):
    # Rien ne prouve le meme message : aucun des deux ne se perd.
    assert lu(tmp_path, K1_PAIRES[paire](a, b)) == (
        [BONJOUR, SALUT, ("utilisateur", a), ("utilisateur", b)],
        0,
    )


@pytest.mark.parametrize("paire", K1_PAIRES)
@pytest.mark.parametrize("image", ["premiere", "seconde"])
def test_k1_meme_uuid_meme_texte_et_image_deux_rendus_et_une_lacune(
    tmp_path, paire, image
):
    # L'image n'est que sur l'une des deux lignes : sa perte se compte.
    avec_image = [texte_bloc("Vois"), IMAGE]
    a, b = (avec_image, "Vois") if image == "premiere" else ("Vois", avec_image)
    assert lu(tmp_path, K1_PAIRES[paire](a, b)) == (
        [BONJOUR, SALUT, ("utilisateur", "Vois"), ("utilisateur", "Vois")],
        1,
    )


def test_k1_un_troisieme_exemplaire_se_juge_contre_tous_les_rendus(tmp_path):
    # Meme `source_uuid` partout : « un » revient apres « deux ».
    lignes = _enchainer(_file("un", 50), _file("deux", 50), _file("un", 50))
    assert lu(tmp_path, lignes) == (
        [BONJOUR, SALUT, ("utilisateur", "un"), ("utilisateur", "deux")],
        0,
    )


# ------------------------------- correctifs M-a : K2, piece en file hors de la chaine


def _hors_chaine(piece):
    """`piece` pend sous n2 ; la chaine passe de n2 a n3."""
    lignes = base()
    lignes.insert(2, piece)
    return lignes


@pytest.mark.parametrize(
    "piece",
    [
        {"humanTurn": False},
        {"humanTurn": None},
        {"origin": {"kind": "inconnue"}},
        {"origin": None},
        {"commandMode": "bash"},
        {"isMeta": True},
    ],
    ids=["non-humain", "sans-preuve", "origine", "sans-origine", "mode", "meta"],
)
def test_k2_file_non_prouvee_hors_chaine_lacune_et_reste_rendu(tmp_path, piece):
    lignes = _hors_chaine(file_humaine(9, 2, SECRET, **piece))
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 1)


@pytest.mark.parametrize(
    "contenu, horo",
    [
        (SECRET, None),
        ([IMAGE], None),
        ([{"type": "text", "text": SECRET}, IMAGE], None),
        (SECRET, "hier"),
    ],
    ids=["texte", "image-seule", "texte-et-image", "horodatage-illisible"],
)
def test_k2_file_prouvee_hors_chaine_refus_maintenu(tmp_path, contenu, horo):
    piece = file_humaine(9, 2, contenu)
    if horo is not None:
        piece["timestamp"] = horo
    exc = refus(tmp_path, _hors_chaine(piece))
    assert exc.code is C.RAMIFICATION
    assert SECRET not in repr(exc)


# ------------------------------- correctifs M-a : K3, la commande `/clear`

CLEAR = "<command-name>/clear</command-name>"
SUITE_CLEAR = (
    "\n<command-message>clear</command-message>\n<command-args></command-args>"
)


def _ligne_user(contenu, **extra):
    return lambda n, p: lg(
        n, p, "user", message={"role": "user", "content": contenu}, **extra
    )


def _effacee(dossier, *fabriques):
    ecrire(dossier, _enchainer(*fabriques))
    return lire(dossier).effacee


@pytest.mark.parametrize("suite", ["", SUITE_CLEAR], ids=["nue", "complete"])
def test_k3_la_commande_clear_est_reconnue_sans_tour_ni_lacune(tmp_path, suite):
    lignes = _enchainer(_ligne_user(CLEAR + suite), _ligne_user("<local-command-x>"))
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 0)
    assert lire(tmp_path).effacee is True


K3_CITATIONS = {
    "tape": _user(CLEAR),
    "tape-au-milieu": _user(f"que fait {CLEAR} ?"),
    "colle": _user(f"journal :\n{CLEAR}{SUITE_CLEAR}\n"),
    "colle-en-tete": _user(CLEAR + SUITE_CLEAR),
    "en-blocs": _user([{"type": "text", "text": CLEAR}]),
    "en-file": _file(CLEAR, 50),
    "origine-non-prouvee": _ligne_user(CLEAR, turnOrigin="human"),
    "origine-seule": _ligne_user(CLEAR, origin={"kind": "peer"}),
    "source-seule": _ligne_user(CLEAR, promptSource="system"),
    "sortie-de-commande": _ligne_user(
        f"<local-command-stdout>{CLEAR}</local-command-stdout>"
    ),
    "argument-d-une-autre": _ligne_user(
        f"<command-name>/login</command-name>\n<command-args>{CLEAR}</command-args>"
    ),
    "autre-commande": _ligne_user("<command-name>/status</command-name>"),
    "prefixe": _ligne_user("<command-name>/clearance</command-name>"),
    "meta": _ligne_user(CLEAR, isMeta=True),
    "resume-de-compaction": _ligne_user(CLEAR, isCompactSummary=True),
    "resultat-d-outil": _ligne_user(
        [{"type": "tool_result", "tool_use_id": "t", "content": CLEAR}]
    ),
    "sophia": lambda n, p: sophia(n, p, CLEAR),
}


@pytest.mark.parametrize("cas", K3_CITATIONS)
def test_k3_citer_la_balise_clear_n_efface_rien(tmp_path, cas):
    assert _effacee(tmp_path, K3_CITATIONS[cas]) is False


# ------------------------------- correctifs M-a : H2, delegations paralleles


def _appel(n, parent, nom="Agent", **bloc):
    bloc = {"type": "tool_use", "id": f"t{n}", "name": nom, "input": {}} | bloc
    return sophia(n, parent, [bloc])


def _resultat(n, appel_):
    """Le resultat pend sous la ligne de son appel, pas sous le resultat precedent."""
    bloc = {"type": "tool_result", "tool_use_id": f"t{appel_}", "content": SECRET}
    return lg(n, appel_, "user", message={"role": "user", "content": [bloc]})


def _delegations(ordre, total):
    """`base()`, `total` appels paralleles (n4...), puis leurs resultats dans l'`ordre`
    donne ; un resultat absent d'`ordre` n'est jamais arrive. Rend (lignes, feuille)."""
    lignes = [*base(), *(_appel(4 + i, 3 + i) for i in range(total))]
    for i in ordre:
        lignes.append(_resultat(4 + total + len(lignes), 4 + i))
    return lignes, int(lignes[-1]["uuid"][:8], 16)


ORDRES = [
    pytest.param(ordre, total, id=f"{total}-{''.join(map(str, ordre)) or 'aucun'}")
    for total in (2, 3)
    for recus in range(total + 1)
    for ordre in itertools.permutations(range(total), recus)
]


@pytest.mark.parametrize("ordre, total", ORDRES)
def test_h2_delegations_paralleles_conversation_rendue(tmp_path, ordre, total):
    # Tous les ordres de retour ; moins de resultats que d'appels : terminal ferme
    # pendant la delegation.
    lignes, feuille = _delegations(ordre, total)
    assert lu(tmp_path, lignes) == ([BONJOUR, SALUT], 0)
    # La conversation continue sous la derniere ligne ecrite.
    lignes += [
        sophia(30, feuille, "Voici", ts(4)),
        humain(31, 30, "Merci"),
        last_prompt(uid(31)),
    ]
    attendu = [BONJOUR, ("sophia", "Salut\n\nVoici"), ("utilisateur", "Merci")]
    assert lu(tmp_path, lignes) == (attendu, 0)
    assert SECRET not in repr(lire(tmp_path))


H2_REFUSES = {
    "texte-de-sophia": lambda: sophia(20, 4, SECRET),
    "texte-avec-l-appel": lambda: sophia(
        20,
        4,
        [
            texte_bloc(SECRET),
            {"type": "tool_use", "id": "t", "name": "Agent", "input": {}},
        ],
    ),
    "message-humain": lambda: humain(20, 4, SECRET),
    "message-en-file": lambda: file_humaine(20, 4, SECRET),
    "question": lambda: _appel(20, 4, nom="AskUserQuestion"),
    "bloc-inconnu": lambda: sophia(20, 4, [{"type": "futur", "x": SECRET}]),
    "origine-non-prouvee": lambda: lg(
        20, 4, "user", message={"role": "user", "content": SECRET}
    ),
    "resultat-et-texte": lambda: lg(
        20,
        4,
        "user",
        message={
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "t4", "content": "x"},
                texte_bloc(SECRET),
            ],
        },
    ),
}


@pytest.mark.parametrize("cas", H2_REFUSES)
def test_h2_un_texte_ou_une_lacune_hors_chaine_refuse_toujours(tmp_path, cas):
    # La meme forme de delegation, plus une ligne qui porte quelque chose.
    lignes, feuille = _delegations((1, 0), 2)
    lignes.append(sophia(30, feuille, "Voici", ts(4)))
    assert lu(tmp_path, lignes)[1] == 0  # temoin
    lignes.insert(-1, H2_REFUSES[cas]())
    exc = refus(tmp_path, lignes)
    assert exc.code is C.RAMIFICATION
    assert SECRET not in repr(exc)


# ------------------------------- correctifs M-a : H3, textes de Sophia eloignes

H3_DEBUT = datetime(2026, 12, 27, 22, 55, tzinfo=UTC)


def _a(ecart: timedelta) -> str:
    moment = H3_DEBUT + ecart
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


def _dates(dossier, *lignes):
    """`(role, texte, ecart au debut)` de chaque tour rendu."""
    ecrire(dossier, [lg(1, None, "attachment"), *lignes])
    t = lire(dossier)
    assert t.lacunes == 0
    return [(x.role, x.texte, x.horodatage - H3_DEBUT) for x in t.tours]


ZERO = timedelta()
MS = timedelta(milliseconds=1)
DIX = timedelta(minutes=10)


@pytest.mark.parametrize(
    "ecart, fusion",
    [
        (ZERO, True),
        (DIX - MS, True),
        (DIX, True),
        (DIX + MS, False),
        (timedelta(hours=3), False),
        # Exactement un jour, puis un jour et une minute : pas l'heure seule.
        (timedelta(days=1), False),
        (timedelta(days=1, minutes=1), False),
        # Horodatage inverse : meme regle dans l'autre sens.
        (-DIX, True),
        (-DIX - MS, False),
        (timedelta(days=-1), False),
    ],
    ids=str,
)
def test_h3_deux_textes_de_sophia_de_part_et_d_autre_de_dix_minutes(
    tmp_path, ecart, fusion
):
    lignes = [
        humain(2, 1, "Bonjour", _a(ZERO)),
        sophia(3, 2, "Un", _a(ZERO)),
        sophia(4, 3, "Deux", _a(ecart)),
    ]
    suite = (
        [("sophia", "Un\n\nDeux", ZERO)]
        if fusion
        else [("sophia", "Un", ZERO), ("sophia", "Deux", ecart)]
    )
    assert _dates(tmp_path, *lignes) == [("utilisateur", "Bonjour", ZERO), *suite]


def test_h3_un_appel_d_outil_entre_les_deux_ne_rapproche_pas_les_textes(tmp_path):
    # L'outil a repondu a mi-chemin : ce sont les textes qui comptent.
    lignes = [
        sophia(2, 1, "Un", _a(ZERO)),
        _appel(3, 2) | {"timestamp": _a(timedelta(minutes=1))},
        _resultat(4, 3) | {"timestamp": _a(timedelta(minutes=9))},
        sophia(5, 4, "Deux", _a(timedelta(minutes=18))),
    ]
    assert _dates(tmp_path, *lignes) == [
        ("sophia", "Un", ZERO),
        ("sophia", "Deux", timedelta(minutes=18)),
    ]


def test_h3_une_fois_separes_les_textes_suivants_fusionnent_a_leur_tour(tmp_path):
    minutes = [0, 5, 60, 65, 200]
    lignes = [
        sophia(n, n - 1, f"T{m}", _a(timedelta(minutes=m)))
        for n, m in enumerate(minutes, 2)
    ]
    assert _dates(tmp_path, *lignes) == [
        ("sophia", "T0\n\nT5", ZERO),
        ("sophia", "T60\n\nT65", timedelta(minutes=60)),
        ("sophia", "T200", timedelta(minutes=200)),
    ]


@pytest.mark.parametrize("ecart", [timedelta(minutes=1), timedelta(hours=5)], ids=str)
def test_h3_un_tour_humain_entre_les_deux_separe_toujours(tmp_path, ecart):
    lignes = [
        sophia(2, 1, "Un", _a(ZERO)),
        humain(3, 2, "Et ?", _a(ecart)),
        sophia(4, 3, "Deux", _a(2 * ecart)),
    ]
    assert _dates(tmp_path, *lignes) == [
        ("sophia", "Un", ZERO),
        ("utilisateur", "Et ?", ecart),
        ("sophia", "Deux", 2 * ecart),
    ]


def test_h3_le_resumeur_accepte_deux_tours_de_sophia_consecutifs(
    tmp_path,
    monde,  # noqa: F811 - la fixture importee
):
    # Le vrai `resumer`, moteur factice : 22:55Z est le 27 a Bruxelles, 23:30Z le 28.
    dossier = tmp_path / "transcriptions"
    dossier.mkdir()
    ecart = timedelta(minutes=35)
    lignes = [
        lg(1, None, "attachment"),
        humain(2, 1, "Bonjour", _a(ZERO)),
        sophia(3, 2, "Un", _a(ZERO)),
        sophia(4, 3, "Deux", _a(ecart)),
        humain(5, 4, "Je prefere le train", _a(ecart)),
    ]
    ecrire(dossier, lignes)
    transcription = lire(dossier)
    assert [t.role for t in transcription.tours] == [
        "utilisateur",
        "sophia",
        "sophia",
        "utilisateur",
    ]
    monde.repondre(
        so={
            "resume": "Le train.",
            "positions_sophia": [
                {"texte": "Position un.", "tour": 1},
                {"texte": "Position deux.", "tour": 2},
            ],
            "affirmations_utilisateur": [{"texte": "le train", "tour": 3}],
        }
    )
    souvenir = monde.resumer(transcription)
    assert souvenir.date == "2026-12-27"
    assert souvenir.positions_sophia == ("Position un.", "Position deux.")
    (affirmation,) = souvenir.affirmations_utilisateur
    assert affirmation.date == "2026-12-28"


@pytest.mark.parametrize(
    "minutes, tours",
    [
        ([0, 5, 10], [[0, 5, 10]]),
        ([0, 6, 12], [[0, 6], [12]]),
        # Le tour ouvert compte depuis son propre premier texte.
        ([0, 9, 18, 27, 36], [[0, 9], [18, 27], [36]]),
        ([0, -6, -12], [[0, -6], [-12]]),
    ],
    ids=str,
)
def test_f3_l_ecart_se_compte_aussi_depuis_le_premier_texte(tmp_path, minutes, tours):
    lignes = [
        sophia(n, n - 1, f"T{m}", _a(timedelta(minutes=m)))
        for n, m in enumerate(minutes, 2)
    ]
    assert _dates(tmp_path, *lignes) == [
        ("sophia", "\n\n".join(f"T{m}" for m in tour), timedelta(minutes=tour[0]))
        for tour in tours
    ]


F3_PAS = [ZERO, MS, DIX / 2, DIX / 2 + MS, DIX - MS, DIX, DIX + MS]


@pytest.mark.parametrize("graine", range(20))
def test_f3_aucun_tour_de_sophia_ne_s_etend_au_dela_de_dix_minutes(tmp_path, graine):
    # Chaque texte est le numero de son moment : les tours rendus disent qui est ou.
    alea = random.Random(graine)
    moments = [ZERO]
    for _ in range(30):
        signe = -1 if alea.random() < 0.2 else 1
        moments.append(moments[-1] + signe * alea.choice(F3_PAS))
    lignes = [sophia(n + 2, n + 1, str(n), _a(m)) for n, m in enumerate(moments)]
    rendus = _dates(tmp_path, *lignes)
    tours = [[int(x) for x in texte.split("\n\n")] for _, texte, _ in rendus]
    assert [n for tour in tours for n in tour] == list(range(len(moments)))
    for (_, _, date), tour in zip(rendus, tours, strict=True):
        assert date == moments[tour[0]]
        assert all(abs(moments[n] - date) <= DIX for n in tour)
        assert all(abs(moments[n] - moments[n - 1]) <= DIX for n in tour[1:])
    # Et rien n'est separe sans raison.
    for avant, apres in itertools.pairwise(tours):
        n = apres[0]
        assert (
            abs(moments[n] - moments[n - 1]) > DIX
            or abs(moments[n] - moments[avant[0]]) > DIX
        )


# ------------------------------- correctifs M-a : F2, retour en arriere annonce

RETIRE = "RETIRE-par-la-personne"


def _avec_retires():
    """`base()`, puis un echange que la personne retire (n4, n5)."""
    return [*base(), humain(4, 3, RETIRE), sophia(5, 4, f"Sur {RETIRE}")]


@pytest.mark.parametrize(
    "suite",
    [
        lambda: [last_prompt(uid(3))],
        # Rien de ce qui suit l'annonce ne porte un texte.
        lambda: [last_prompt(uid(3)), {"type": "mode", "mode": "normal"}],
        lambda: [last_prompt(uid(3)), lg(6, 5, "system", subtype="x")],
        lambda: [last_prompt(uid(3)), _appel(6, 5), _resultat(7, 6)],
        # Plusieurs annonces : la derniere fait foi.
        lambda: [last_prompt(uid(5)), last_prompt(uid(3))],
        lambda: [last_prompt(uid(2)), last_prompt(uid(3))],
    ],
    ids=["seule", "metadonnee", "systeme", "outil", "apres_feuille", "apres_ancetre"],
)
def test_f2_retour_en_arriere_annonce_texte_retire_et_une_lacune(tmp_path, suite):
    lignes = _avec_retires()
    assert len(lu(tmp_path, lignes)[0]) == 4  # temoin : sans annonce, tout est rendu
    assert lu(tmp_path, lignes + suite()) == ([BONJOUR, SALUT], 1)
    assert RETIRE not in repr(lire(tmp_path))


def test_f2_la_lacune_du_retour_s_ajoute_aux_autres(tmp_path):
    image = humain(3, 2, [{"type": "image", "source": {}}])
    lignes = [*base()[:2], image, sophia(4, 3, RETIRE), last_prompt(uid(3))]
    assert lu(tmp_path, lignes) == ([BONJOUR], 2)


def test_f2_retour_avant_une_compaction(tmp_path):
    lignes = [
        *base(),
        lg(4, None, "system", subtype="compact_boundary", logicalParentUuid=uid(3)),
        humain(5, 4, RETIRE),
    ]
    assert lu(tmp_path, [*lignes, last_prompt(uid(2))]) == ([BONJOUR], 1)
    assert lu(tmp_path, [*lignes, last_prompt(uid(4))]) == ([BONJOUR, SALUT], 1)


@pytest.mark.parametrize(
    "rang, cible", [(r, c) for r in range(1, 5) for c in range(1, r + 1)]
)
def test_f2_une_annonce_en_retard_est_lue_entiere(tmp_path, rang, cible):
    # L'annonce, ecrite apres la ligne n`rang`, designe celle-ci ou une ligne d'avant ;
    # un texte au moins la suit.
    lignes = _avec_retires()
    entiere = lu(tmp_path, lignes)
    lignes.insert(rang, last_prompt(uid(cible)))
    assert lu(tmp_path, lignes) == entiere
    assert entiere[1] == 0


@pytest.mark.parametrize(
    "suite",
    [
        lambda: [lg(4, 3, "system", subtype="x")],
        lambda: [lg(4, 3, "attachment", attachment={"type": "date"})],
        lambda: [_appel(4, 3), _resultat(5, 4)],
        lambda: [sophia(4, 3, [{"type": "thinking", "thinking": "P"}])],
    ],
    ids=["systeme", "piece_jointe", "outil", "reflexion"],
)
def test_f2_une_annonce_qui_ne_retire_aucun_texte_n_est_pas_une_lacune(tmp_path, suite):
    lignes = [*base(), *suite()]
    for annonce in (lignes[-1]["uuid"], uid(3)):
        lignes_ = [*lignes, last_prompt(annonce)]
        assert lu(tmp_path, lignes_) == ([BONJOUR, SALUT], 0)


def test_f2_une_annonce_sur_un_noeud_sans_texte_coupe_les_textes_suivants(tmp_path):
    lignes = [*base(), lg(4, 3, "system", subtype="x"), humain(5, 4, RETIRE)]
    assert lu(tmp_path, [*lignes, last_prompt(uid(4))]) == ([BONJOUR, SALUT], 1)


def test_f2_la_derniere_annonce_fait_foi_meme_si_elle_ne_retire_rien(tmp_path):
    lignes = _avec_retires()
    attendu = lu(tmp_path, lignes)
    lignes += [last_prompt(uid(3)), last_prompt(uid(5))]
    assert lu(tmp_path, lignes) == attendu


def test_f2_retour_au_tout_debut_aucun_tour_et_une_lacune(tmp_path):
    # Sans tour mais avec une lacune : l'appelant la dit illisible, pas vide.
    assert lu(tmp_path, [*base(), last_prompt(uid(1))]) == ([], 1)


# ================================================================ M-b1 : les apports


def _instants(*horos: str) -> frozenset[datetime]:
    return frozenset(datetime.fromisoformat(h) for h in horos)


@pytest.mark.parametrize("inverse", [False, True], ids=["ts-croissants", "ts-inverses"])
@pytest.mark.parametrize("graine", [1, 7, 42])
def test_mb1_dernier_apport_suit_la_chaine_et_apports_est_complet(
    tmp_path, inverse, graine
):
    # Contrat M-b1, S2 : ni l'ordre du fichier, ni le plus tardif.
    ecrire(tmp_path, nominal(inverse, graine))
    t = lire(tmp_path)
    assert t.dernier_apport == datetime.fromisoformat(ts(18, inverse))
    # Les textes retenus, fusionnes compris (n5 et n8 dans le tour de n4) ; ni pensee,
    # ni outil, ni resume de compactage, ni commande.
    retenus = (2, 4, 5, 8, 10, 11, 17, 18)
    assert t.apports == _instants(*(ts(n, inverse) for n in retenus))


@pytest.mark.parametrize("minute", [1, 9], ids=["recul", "avance"])
def test_mb1_un_complement_fusionne_est_le_dernier_apport(tmp_path, minute):
    fin = f"2026-11-16T13:0{minute}:00.000Z"
    ecrire(tmp_path, [*base(), sophia(4, 3, "Encore", fin)])
    t = lire(tmp_path)
    assert roles_textes(t) == [BONJOUR, ("sophia", "Salut\n\nEncore")]
    assert t.tours[-1].horodatage == datetime.fromisoformat(ts(3))
    assert t.dernier_apport == datetime.fromisoformat(fin)
    assert t.apports == _instants(ts(2), ts(3), fin)


def test_mb1_un_message_en_file_est_un_apport(tmp_path):
    ecrire(tmp_path, [*base(), file_humaine(4, 3, "Et demain ?")])
    t = lire(tmp_path)
    assert t.dernier_apport == datetime.fromisoformat(ts(4))
    assert t.apports == _instants(ts(2), ts(3), ts(4))


def test_mb1_ce_qui_n_est_pas_retenu_n_est_pas_un_apport(tmp_path):
    # Un texte blanc, un appel d'outil et une fin de tache apres la derniere reponse.
    lignes = [
        *base(),
        sophia(4, 3, " \n"),
        *outil(5, 4),
        fin_de_tache(7, 6, "Tache finie"),
    ]
    ecrire(tmp_path, lignes)
    t = lire(tmp_path)
    assert roles_textes(t) == [BONJOUR, SALUT]
    assert t.dernier_apport == datetime.fromisoformat(ts(3))
    assert t.apports == _instants(ts(2), ts(3))


def test_mb1_sans_tour_aucun_apport(tmp_path):
    ecrire(tmp_path, [lg(1, None, "attachment"), humain(2, 1, " ")])
    t = lire(tmp_path)
    assert (t.tours, t.dernier_apport, t.apports) == ((), None, frozenset())


# --- M-b2a : `demandes_humaines` (contrat M-b, §3.3) ---------------------------------
#
# Les demandes de la personne, dans l'ordre du fichier, sans exiger la chaine ; seul un
# tour humain prouve en porte. Les valeurs sont celles du journal (§1).

CONF, CONF_ANNULE = "mode confidentiel", "annule le mode confidentiel"
OUBLIE, OUBLI_ANNULE = "oublie cette conversation", "annule l'oubli"


def lire_demandes(dossier, session=SESSION):
    fd = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return demandes_humaines(fd, session)
    finally:
        os.close(fd)


def demandes(dossier, contenu, **kw):
    ecrire(dossier, contenu, **kw)
    return [d.demande.value for d in lire_demandes(dossier)]


def refus_demandes(dossier, contenu=None, **kw):
    if contenu is not None:
        ecrire(dossier, contenu, **kw)
    with pytest.raises(TranscriptionIllisible) as e:
        lire_demandes(dossier)
    assert SECRET not in "".join(traceback.format_exception(e.value))
    return e.value.code


def test_mb2_demandes_dans_l_ordre_du_fichier_pas_de_la_chaine_ni_des_heures(tmp_path):
    lignes = [
        humain(5, 4, OUBLIE, ts(9)),
        *base(),
        humain(4, 3, CONF, ts(30)),
        humain(6, 5, OUBLI_ANNULE, ts(20)),
        humain(7, 6, "Autre chose", ts(21)),
        humain(8, 7, CONF_ANNULE + " !", ts(1)),
    ]
    assert demandes(tmp_path, lignes) == [
        "oubli",
        "confidentiel",
        "oubli_annule",
        "confidentiel_annule",
    ]
    assert lire_demandes(tmp_path)[0].instant == datetime(
        2026, 11, 16, 13, 9, 0, 9000, tzinfo=UTC
    )


def test_mb2_sans_demande_vide(tmp_path):
    assert demandes(tmp_path, nominal()) == []
    assert demandes(tmp_path, b"") == []


def test_mb2_une_ramification_n_empeche_pas_une_demande(tmp_path):
    lignes = [
        *base(),
        humain(4, 3, CONF),
        humain(5, 3, OUBLIE),
        sophia(6, 5, "Bien."),
    ]
    ecrire(tmp_path, lignes)
    with pytest.raises(TranscriptionIllisible) as e:  # temoin
        lire(tmp_path)
    assert e.value.code is C.RAMIFICATION
    assert demandes(tmp_path, lignes) == ["confidentiel", "oubli"]


@pytest.mark.parametrize(
    "lignes",
    [
        lambda: [humain(4, 99, CONF)],  # parent inconnu
        lambda: [humain(4, 4, CONF)],  # son propre parent
        lambda: [humain(4, None, CONF), *base()],  # deux racines
        lambda: [*base(), humain(4, 3, CONF), last_prompt(uid(3))],  # retour en arriere
    ],
    ids=["orphelin", "cycle", "deux_racines", "retour"],
)
def test_mb2_la_chaine_n_est_pas_exigee(tmp_path, lignes):
    assert demandes(tmp_path, lignes()) == ["confidentiel"]


@pytest.mark.parametrize("coupe", [1, 40, 200])
def test_mb2_une_derniere_ligne_coupee_ne_cache_pas_les_precedentes(tmp_path, coupe):
    debut = octets([*base(), humain(4, 3, CONF)])
    entier = debut + octets([humain(5, 4, CONF_ANNULE)])
    assert demandes(tmp_path, entier) == ["confidentiel", "confidentiel_annule"]
    assert demandes(tmp_path, entier[:-coupe]) == ["confidentiel"]


def test_mb2_un_sous_agent_n_est_jamais_une_demande(tmp_path):
    lignes = [*base(), humain(4, 3, OUBLIE) | {"isSidechain": True}]
    assert refus_demandes(tmp_path, lignes) is C.SIDECHAIN


def test_mb2_une_ligne_d_une_autre_session_n_est_jamais_une_demande(tmp_path):
    lignes = [*base(), humain(4, 3, OUBLIE) | {"sessionId": uid(77)}]
    assert refus_demandes(tmp_path, lignes) is C.SESSION


def _resultat_outil(texte):
    ligne = outil(4, 3)[1]
    ligne["message"]["content"][0]["content"] = texte
    return ligne


PAS_LA_PERSONNE = {
    "sophia": lambda: sophia(4, 3, OUBLIE),
    "sophia_cite_human": lambda: (
        sophia(4, 3, [{"type": "text", "text": OUBLIE}]) | {"note": "human"}
    ),
    "document_lu": lambda: _resultat_outil(OUBLIE),
    "document_lu_cite_human": lambda: (
        _resultat_outil('"human"\n' + OUBLIE)
        | {"toolUseResult": OUBLIE, "note": "human"}
    ),
    "cite_au_milieu": lambda: humain(4, 3, f"Elle a ecrit : {OUBLIE}. Tu en dis quoi"),
    "formule_en_tete_d_un_message": lambda: humain(4, 3, OUBLIE + ", ou pas"),
    "question": lambda: humain(4, 3, CONF + " ?"),
    "commande_locale": lambda: user_str(f"<command-name>{OUBLIE}</command-name>"),
    "sans_origine": lambda: user_str(OUBLIE),
    "agent": lambda: user_str(OUBLIE, turnOrigin="agent"),
    "human_seul": lambda: user_str(OUBLIE, turnOrigin="human"),
    "sans_source": lambda: sans(humain(4, 3, OUBLIE), "promptSource"),
    "sans_origin": lambda: sans(humain(4, 3, OUBLIE), "origin"),
    "sans_turn_origin": lambda: sans(humain(4, 3, OUBLIE), "turnOrigin"),
    "source_inconnue": lambda: humain(4, 3, OUBLIE) | {"promptSource": "cron"},
    "origine_tache": lambda: (
        humain(4, 3, OUBLIE) | {"origin": {"kind": "task-notification"}}
    ),
    "meta": lambda: humain(4, 3, OUBLIE, isMeta=True),
    "resume_compaction": lambda: humain(4, 3, OUBLIE, isCompactSummary=True),
    "fin_de_tache": lambda: fin_de_tache(4, 3, OUBLIE),
    "file_sans_humanturn": lambda: file_humaine(4, 3, OUBLIE, humanTurn=False),
    "file_autre_origine": lambda: file_humaine(4, 3, OUBLIE, origin={"kind": "task"}),
    "file_autre_mode": lambda: file_humaine(4, 3, OUBLIE, commandMode="bash"),
    "metadonnee": lambda: {
        "type": "last-prompt",
        "sessionId": SESSION,
        "leafUuid": uid(3),
        "lastPrompt": OUBLIE,
        "origin": {"kind": "human"},
        "turnOrigin": "human",
    },
}


@pytest.mark.parametrize("cas", PAS_LA_PERSONNE)
def test_mb2_seul_un_tour_humain_prouve_porte_une_demande(tmp_path, cas):
    # La demande prouvee, apres, reste lue : l'autre ligne ne refuse ni ne cache rien.
    lignes = [*base(), PAS_LA_PERSONNE[cas](), humain(9, 3, CONF)]
    assert demandes(tmp_path, lignes) == ["confidentiel"]


@pytest.mark.parametrize("source", ["typed", "queued", "suggestion_accepted"])
def test_mb2_chaque_source_humaine_porte_une_demande(tmp_path, source):
    # U3 : toutes ecartent ; une suggestion, ecrite par le modele, ne prouve rien. Une
    # demande n'a rien a prouver (serie 3) : seule une annulation leve.
    lignes = [
        *base(),
        *(
            humain(n, n - 1, texte) | {"promptSource": source}
            for n, texte in enumerate((CONF, CONF_ANNULE, OUBLI_ANNULE, OUBLIE), 4)
        ),
    ]
    assert demandes(tmp_path, lignes) == [
        "confidentiel",
        "confidentiel_annule",
        "oubli_annule",
        "oubli",
    ]
    tapee = source != "suggestion_accepted"
    assert [d.prouvee for d in lire_demandes(tmp_path)] == [False, tapee, tapee, False]


@pytest.mark.parametrize("ou", ["piece", "ligne"])
def test_mb2_une_suggestion_en_file_ne_prouve_rien(tmp_path, ou):
    champ = {"promptSource": "suggestion_accepted"}
    ligne = file_humaine(4, 3, CONF_ANNULE, **(champ if ou == "piece" else {}))
    demandes(tmp_path, [*base(), ligne | (champ if ou == "ligne" else {})])
    (lue,) = lire_demandes(tmp_path)
    assert (lue.demande, lue.prouvee) == (Demande.CONFIDENTIEL_ANNULE, False)
    demandes(tmp_path, [*base(), file_humaine(4, 3, CONF_ANNULE)])  # temoin
    assert lire_demandes(tmp_path)[0].prouvee is True


def test_mb2_un_message_en_file_porte_une_demande_a_sa_place(tmp_path):
    lignes = [
        *base(),
        file_humaine(4, 3, CONF, source=uid(40)),
        humain(5, 4, OUBLIE),
        file_humaine(6, 5, [{"type": "text", "text": CONF_ANNULE}]),
    ]
    assert demandes(tmp_path, lignes) == [
        "confidentiel",
        "oubli",
        "confidentiel_annule",
    ]


def test_mb2_un_message_en_file_revenu_en_ligne_garde_sa_premiere_place(tmp_path):
    # Le meme message deux fois : son echo tardif ne defait pas l'annulation d'entre deux.
    lignes = [
        *base(),
        file_humaine(4, 3, CONF, source=uid(6)),
        humain(5, 4, CONF_ANNULE),
        humain(6, 5, CONF),
    ]
    assert demandes(tmp_path, lignes) == ["confidentiel", "confidentiel_annule"]


def test_mb2_la_meme_phrase_redite_compte_a_chaque_fois(tmp_path):
    lignes = [
        *base(),
        humain(4, 3, CONF),
        humain(5, 4, CONF_ANNULE),
        humain(6, 5, CONF),
    ]
    assert demandes(tmp_path, lignes) == [
        "confidentiel",
        "confidentiel_annule",
        "confidentiel",
    ]


def test_mb2_un_message_en_blocs_ou_a_image_porte_une_demande(tmp_path):
    lignes = [
        *base(),
        humain(4, 3, [{"type": "text", "text": CONF}]),
        humain(5, 4, [{"type": "text", "text": CONF_ANNULE}, IMAGE]),
    ]
    assert demandes(tmp_path, lignes) == ["confidentiel", "confidentiel_annule"]


@pytest.mark.parametrize("champs", [["human"], ["human", "user"]], ids=len)
def test_mb2_une_origine_ecrite_en_echappements_json_compte(tmp_path, champs):
    # Le meme objet JSON, ecrit autrement : `\\u0068uman`.
    brut = json.dumps(humain(4, 3, CONF)).encode()
    for mot in champs:
        echappe = "".join(f"\\u{ord(c):04x}" for c in mot).encode()
        brut = brut.replace(b'"' + mot.encode() + b'"', b'"' + echappe + b'"')
    assert b'"human"' not in brut
    assert demandes(tmp_path, [*base(), brut]) == ["confidentiel"]


def test_mb2_une_ligne_humaine_illisible_refuse_plutot_que_cacher(tmp_path):
    # Elle peut porter une annulation, ou une demande : ne rien dire serait mentir.
    brut = json.dumps(humain(5, 4, SECRET)).encode()[:-1]
    lignes = [*base(), humain(4, 3, CONF), brut, humain(6, 5, "suite")]
    assert refus_demandes(tmp_path, lignes) is C.JSON


def test_mb2_fichier_absent_traverse(tmp_path):
    with pytest.raises(FileNotFoundError):
        lire_demandes(tmp_path)


def test_mb2_liens_refuses(tmp_path):
    reel = ecrire(tmp_path, [*base(), humain(4, 3, OUBLIE)], session=uid(5))
    chemin = tmp_path / f"{SESSION}.jsonl"
    chemin.symlink_to(reel)
    assert refus_demandes(tmp_path) is C.LIEN
    chemin.unlink()
    os.link(reel, chemin)
    assert refus_demandes(tmp_path) is C.LIEN


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o666])
def test_mb2_droits_ouverts_refuses(tmp_path, mode):
    lignes = [*base(), humain(4, 3, OUBLIE)]
    refus_demandes(tmp_path, lignes, mode=mode)


def test_mb2_trop_gros_refuse_jamais_lu_en_partie(tmp_path, monkeypatch):
    donnees = octets([humain(2, None, OUBLIE), sophia(3, 2, "x" * 500)])
    with monkeypatch.context() as m:
        m.setattr(mod, "TAILLE_MAX", len(donnees))
        assert demandes(tmp_path, donnees) == ["oubli"]
        m.setattr(mod, "TAILLE_MAX", len(donnees) - 1)
        assert refus_demandes(tmp_path, donnees) is C.TAILLE
    with monkeypatch.context() as m:
        # La ligne trop longue n'est pas humaine : la borne vaut avant tout tri.
        m.setattr(mod, "LIGNE_MAX", 500)
        assert refus_demandes(tmp_path, donnees) is C.LIGNE
    with monkeypatch.context() as m:
        m.setattr(mod, "LIGNES_MAX", 1)
        assert refus_demandes(tmp_path, donnees) is C.TAILLE


@pytest.mark.parametrize(
    ("projet", "session"),
    [(-1, SESSION), (True, SESSION), (0, "../x"), (0, SESSION + "\n"), (0, None)],
    ids=repr,
)
def test_mb2_arguments_invalides_refuses(projet, session):
    with pytest.raises(TranscriptionIllisible) as e:
        demandes_humaines(projet, session)
    assert e.value.code is C.ENTREE


def test_mb2_aucun_descripteur_laisse_ouvert(tmp_path):
    gc.collect()  # voir le commentaire de tete
    avant = fds()
    demandes(tmp_path, [*base(), humain(4, 3, OUBLIE)])
    refus_demandes(tmp_path, [*base(), humain(4, 3, OUBLIE) | {"isSidechain": True}])
    assert fds() == avant


# --- M-b2a, series 2 et 3 : ce qui est prouve (U1, U3) --------------------------------------


def preuves(dossier, lignes):
    """(demande, prouvee) de chaque demande, dans l'ordre du fichier."""
    ecrire(dossier, lignes)
    return [(d.demande.value, d.prouvee) for d in lire_demandes(dossier)]


def recopiee(ligne, origine):
    """La ligne telle que `/branch` la recopie (mesure VM du 2026-12-28)."""
    marque = {"sessionId": origine, "messageUuid": ligne["uuid"]}
    return ligne | {"forkedFrom": marque}


def discussion():
    """n4 oubli, n5 reponse, n6 annulation, n7 reponse."""
    return [
        *base(),
        humain(4, 3, OUBLIE),
        sophia(5, 4, "Elle sera effacee."),
        humain(6, 5, OUBLI_ANNULE),
        sophia(7, 6, "Elle ne le sera pas."),
    ]


@pytest.mark.parametrize(
    ("suite", "annulation"),
    [
        ([], True),
        ([last_prompt(uid(7))], True),
        ([last_prompt(uid(5))], False),
        ([last_prompt(uid(3))], False),
        # Une ligne du moteur apres l'annonce ne la defait pas.
        ([last_prompt(uid(5)), lg(8, 5, "system", subtype="x")], False),
        # Un message la suit : la branche gardee est la sienne.
        ([last_prompt(uid(5)), humain(8, 5, "suite")], False),
        ([humain(8, 3, "suite")], False),
        # Annonce d'une feuille inconnue : rien n'est garde, donc rien n'est prouve.
        ([last_prompt(uid(99))], False),
        # Lien rompu apres les demandes.
        ([humain(8, 98, "suite")], False),
    ],
    ids=[
        "sans_retour",
        "annonce_sans_retour",
        "avant_l_annulation",
        "avant_l_oubli",
        "puis_ligne_du_moteur",
        "puis_message",
        "branche_sans_annonce",
        "feuille_inconnue",
        "lien_rompu",
    ],
)
def test_mb2_u1_seule_une_annulation_restee_dans_la_conversation_est_prouvee(
    tmp_path, suite, annulation
):
    # L'oubli, retire ou non, ne prouve rien et n'a pas a le faire (serie 3).
    lues = preuves(tmp_path, [*discussion(), *suite])
    assert lues == [("oubli", False), ("oubli_annule", annulation)]
    dites = lire_demandes(tmp_path)
    assert demande_active((), dites) is (None if annulation else Demande.OUBLI)


@pytest.mark.parametrize("n", [None, 4, 5])
def test_mb2_u1_un_oubli_retire_ecarte_toujours(tmp_path, n):
    suite = [] if n is None else [last_prompt(uid(n))]
    lignes = [*base(), sophia(4, 3, "Oui"), humain(5, 4, OUBLIE), sophia(6, 5, "Bien")]
    ecrire(tmp_path, [*lignes, *suite])
    assert demande_active((), lire_demandes(tmp_path)) is Demande.OUBLI


@pytest.mark.parametrize("texte", [CONF, CONF_ANNULE, OUBLIE, OUBLI_ANNULE])
def test_mb2_une_demande_dit_l_uuid_de_son_message_que_ses_copies_gardent(
    tmp_path, texte
):
    # `ligne` reconnait le meme message d'une copie a l'autre, et ne compte pas dans
    # l'egalite de deux demandes.
    for marquer in (lambda x: x, lambda x: recopiee(x, uid(50))):
        lignes = [marquer(x) for x in [*base(), humain(4, 3, texte)]]
        annule = texte in (CONF_ANNULE, OUBLI_ANNULE)
        ((_, prouvee),) = preuves(tmp_path, lignes)
        assert prouvee is annule
        (lue,) = lire_demandes(tmp_path)
        assert lue.ligne == uid(4)
        assert lue == DemandeDatee(lue.demande, lue.instant, prouvee=annule)


def panne_a_l_ouverture(monkeypatch, nom):
    """`EIO` a l'ouverture de `nom` seul, les autres fichiers intacts."""
    vrai = os.open

    def ouvrir(chemin, *a, **k):
        if chemin == nom:
            raise OSError(errno.EIO, "panne")
        return vrai(chemin, *a, **k)

    monkeypatch.setattr(os, "open", ouvrir)
