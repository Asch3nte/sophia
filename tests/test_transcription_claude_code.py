"""Bancs de `sophia.transcription_claude_code`, ecrits depuis le contrat du registre
(`sophia-v0-3.md`, « Implementation V0-3c » -> CONTRAT OBSERVABLE, et le releve de
structure V0-3a sur echantillon). Fixtures synthetiques fideles a la forme relevee ;
aucun contenu reel."""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import dataclasses
import gc
import json
import os
import random
import sys
import traceback
from datetime import UTC, datetime, timedelta

import pytest

import sophia.transcription_claude_code as mod
from sophia.transcription_claude_code import (
    CodeTranscription as C,
)
from sophia.transcription_claude_code import (
    TranscriptionIllisible,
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


def test_blocs_text_dune_ligne_fusionnes_et_blocs_inconnus_ignores(tmp_path):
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
    ecrire(tmp_path, lignes)
    assert roles_textes(lire(tmp_path))[1] == ("sophia", "A\n\nB")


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


def test_en_cours_derniere_ligne_sans_newline_meme_valide(tmp_path):
    donnees = octets(base()) + b'{"type":"mode","mode":"normal"}'
    assert code(tmp_path, donnees) is C.EN_COURS


def test_en_cours_distinct_de_json(tmp_path):
    donnees = octets(base()) + b'{"type":"mo'
    assert code(tmp_path, donnees) is C.EN_COURS


def test_fichier_sans_aucun_newline_en_cours(tmp_path):
    assert code(tmp_path, json.dumps(base()[0]).encode()) is C.EN_COURS


def test_ligne_trop_longue_prime_sur_en_cours(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "LIGNE_MAX", 50)
    donnees = b'{"type":"mode","mode":"' + b"a" * 200
    assert code(tmp_path, donnees) is C.LIGNE


def test_ordre_des_lignes_premiere_erreur_gagne(tmp_path):
    forme = sans(humain(2, 1, "x"), "timestamp")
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
        humain(2, 1, "x", session_id=uid(99)),
        sans(lg(2, 1, "attachment"), "sessionId") | {"session_id": uid(99)},
        {"type": "last-prompt", "sessionId": uid(99), "leafUuid": uid(3)},
        {"type": "mode", "mode": "x", "session_id": uid(99)},
        lg(2, 1, "system", sessionId="autre"),
    ],
    ids=[
        "user-sessionId",
        "user-session_id",
        "attachment-session_id",
        "meta-sessionId",
        "meta-session_id",
        "system",
    ],
)
def test_session_differente(tmp_path, ligne):
    if "uuid" in ligne and ligne.get("type") == "user":
        lignes = [lg(1, None, "attachment"), ligne, sophia(3, 2, "ok")]
    else:
        lignes = base() + [ligne]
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


# ---------------------------------------------------------------- tours user, FORME_INCONNUE / CONTENU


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
def test_forme_inconnue(tmp_path, ligne):
    assert code(tmp_path, avec_user(ligne)) is C.FORME_INCONNUE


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
    ecrire(tmp_path, avec_user(ligne))
    assert roles_textes(lire(tmp_path)) == [("sophia", "R")]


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
def test_contenu_liste_autre_que_tool_result(tmp_path, contenu):
    ligne = lg(2, 1, "user", message={"role": "user", "content": contenu})
    assert code(tmp_path, avec_user(ligne)) is C.CONTENU


def test_user_liste_tool_result_seuls_ignores(tmp_path):
    contenu = [
        {"type": "tool_result", "tool_use_id": "t", "content": "ok", "is_error": True}
    ] * 2
    ligne = lg(2, 1, "user", message={"role": "user", "content": contenu})
    ecrire(tmp_path, avec_user(ligne))
    assert roles_textes(lire(tmp_path)) == [("sophia", "R")]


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
    ecrire(tmp_path, base() + [last_prompt(uid(2))])
    assert len(lire(tmp_path).tours) == 2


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
        sans(humain(2, 1, SECRET), "timestamp"),
    ],
    "forme-type-inconnu": lambda: [{"type": "Type " + SECRET}],
    "forme-version": lambda: [lg(1, None, "attachment", version="v " + SECRET)],
    "session": lambda: base() + [humain(9, 3, SECRET, sessionId=SECRET)],
    "forme-inconnue": lambda: avec_user(user_str(SECRET)),
    "forme-inconnue-origine": lambda: avec_user(user_str("x", turnOrigin=SECRET)),
    "contenu": lambda: avec_user(
        lg(
            2,
            1,
            "user",
            message={"role": "user", "content": [{"type": "image", "data": SECRET}]},
        )
    ),
    "orphelin": lambda: [lg(1, None, "attachment"), humain(2, 77, SECRET)],
    "doublon": lambda: base() + [humain(2, 1, SECRET)],
    "ramification": lambda: [
        lg(1, None, "attachment"),
        humain(2, 1, SECRET),
        humain(3, 1, "b"),
    ],
    "leaf": lambda: base() + [{"type": "last-prompt", "leafUuid": SECRET}],
    "en-cours": lambda: octets(base()) + b'{"type":"x","t":"' + SECRET.encode(),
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
        "FORME", "SESSION", "SIDECHAIN", "FORME_INCONNUE", "CONTENU", "DOUBLON", "ORPHELIN",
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
    # type faux ou un turnOrigin autre reste refuse.
    lignes = base()
    lignes[1] = humain(2, 1, " ", isMeta="oui")
    assert code(tmp_path, lignes) is C.FORME
    lignes[1] = {**humain(2, 1, " "), "turnOrigin": "autre"}
    assert code(tmp_path, lignes) is C.FORME_INCONNUE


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
    assert set(mod.SOURCES_HUMAINES) == {"typed", "queued"}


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
def test_h1_drapeau_non_booleen_forme(tmp_path, valeur):
    ligne = synthetique(3, 2, "x", isApiErrorMessage=valeur)
    assert code(tmp_path, _chaine_voisine(ligne)) is C.FORME


# ---- H2 : AskUserQuestion


def test_h2_tool_use_question_forme_inconnue(tmp_path):
    blocs = [
        {"type": "text", "text": "Je demande"},
        {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {}},
    ]
    assert code(tmp_path, _chaine_voisine(sophia(3, 2, blocs))) is C.FORME_INCONNUE


def test_h2_tool_use_question_seul_forme_inconnue(tmp_path):
    blocs = [{"type": "tool_use", "id": "t1", "name": "AskUserQuestion"}]
    assert code(tmp_path, _chaine_voisine(sophia(3, 2, blocs))) is C.FORME_INCONNUE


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
        _humain_sans(promptSource="suggestion_accepted"),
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
        "suggestion",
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
def test_r2_tour_human_sans_marques_forme_inconnue(tmp_path, lignes):
    assert code(tmp_path, lignes) is C.FORME_INCONNUE


@pytest.mark.parametrize("source", ["typed", "queued"])
def test_r2_typed_et_queued_kind_human_rendus(tmp_path, source):
    t = tours_de(tmp_path, _humain_sans(promptSource=source))
    assert t == [("utilisateur", "Q"), ("sophia", "R")]


def test_r2_bash_stdout_human_sans_source_refuse_pas_rendu(tmp_path):
    lignes = _humain_sans("promptSource", "origin")
    lignes[1]["message"] = {"role": "user", "content": "<bash-stdout>" + SECRET}
    exc = refus(tmp_path, lignes)
    assert exc.code is C.FORME_INCONNUE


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


def test_file_attente_humaine_refusee_forme(tmp_path):
    assert code(tmp_path, [*base(), _en_file({"kind": "human"})]) is C.FORME


@pytest.mark.parametrize("kind", ["task-notification", "peer"])
def test_file_attente_non_humaine_ignoree(tmp_path, kind):
    ecrire(tmp_path, [*base(), _en_file({"kind": kind})])
    t = lire(tmp_path)
    assert roles_textes(t) == roles_textes(
        (ecrire(tmp_path, base()), lire(tmp_path))[1]
    )
    assert "HUMAIN-ANNULE" not in repr(t)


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
def test_file_attente_origine_non_conforme_forme(tmp_path, origine):
    assert code(tmp_path, [*base(), _en_file(origine)]) is C.FORME


def test_autre_sous_type_attachment_non_concerne(tmp_path):
    ecrire(tmp_path, [*base(), _en_file({"kind": "human"}, type="date")])
    lire(tmp_path)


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
def test_horodatage_impossible_forme(tmp_path, horo):
    assert code(tmp_path, _avec_horo(horo)) is C.FORME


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
