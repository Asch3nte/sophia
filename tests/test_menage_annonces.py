"""Lot M-b2b, autour de `sophia.menage` : le lanceur (B5, B9), ce qui se dit a la personne
(B10), les souvenirs jamais rendus (B11), `sophia-oublier` (B12).

Contrat : registre `sophia-memoire-auto.md`, « M-b2b : EFFACEMENT », « code » et
arbitrages. Les textes attendus sont recopies ici : une annonce qui promet plus que ce qui
est fait est un defaut. L'effacement lui-meme : `test_menage.py`.

Le lanceur est le vrai (`executer`, le `Monde` de `test_lanceur`), `exec` excepte ; le
crochet est le vrai `traiter`. `conftest` remplace `lanceur.TEMPORAIRE_MOTEUR`.
"""

import fcntl
import functools
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_lanceur as tl
from aide_echeance import echeance
from aide_menage import (
    DEMANDE,
    ECHANGES,
    SECRET,
    SECRETS,
    A,
    B,
    C,
    D,
    append_factice,
    arbre,
    deposer,
    historique,
)
from aide_menage import Monde as MondeMenage
from test_familles import CONF, OUBLIE, contenu, copier, heure, prolonger, user

from sophia import crochet_claude_code as cc
from sophia import journal as j
from sophia import lanceur, menage, oubli
from sophia.demandes import ISSUES_MAX, IssueOubli, coder_issues, decoder_issues
from sophia.journal import Evenement, JournalAltere, JournalIndisponible
from sophia.souvenirs import CodeIllisible, SouvenirIllisible

faux_moteur = tl.faux_moteur
COURANTE = D  # la session qui s'ouvre
JAMAIS_DIT = (SECRET, "jardin", A, B, C, A[:8], "Bonjour", ".jsonl", "history")


class Monde(tl.Monde):
    """Le monde du lanceur, avec de vraies transcriptions et une memoire."""

    poser = MondeMenage.poser
    noter = MondeMenage.noter
    retenir = MondeMenage.retenir
    transcription = MondeMenage.transcription
    souvenir = MondeMenage.souvenir
    lignes = MondeMenage.lignes
    oublis = MondeMenage.oublis
    dues = MondeMenage.dues
    exiger_verrous_libres = MondeMenage.exiger_verrous_libres

    def __init__(self, racine):
        super().__init__(racine)
        self.memoire = self.srv / "memoire"
        self.memoire.mkdir(mode=0o700)
        self.temporaire = racine / "tmp"
        self.poser_confiance()
        self.projet = lanceur.repertoire_transcriptions(self.config, self.execution)
        for rep in (self.projet.parent, self.projet):
            rep.mkdir(mode=0o700)
        self.trace = deposer(
            self.temporaire
            / f"claude-{os.geteuid()}"
            / self.projet.name
            / A
            / "scratchpad"
            / "i.png"
        )
        self.historique = deposer(
            self.config / "history.jsonl", historique(A, SECRET) + historique(B)
        )
        self.poser(B, contenu(B, ECHANGES))

    def oublier_dans(self, session=A, *, seconde=1):
        self.poser(session, contenu(session, [*SECRETS, user(OUBLIE)]))
        self.noter(DEMANDE, "oubli", session, heure(4, seconde))

    def du_moteur(self):
        """Tout ce que le menage pourrait effacer."""
        racines = (self.projet, self.memoire, self.temporaire)
        vus = {str(r): arbre(r) for r in racines}
        return vus | {"history": self.historique.read_bytes()}


@pytest.fixture
def monde(tmp_path, monkeypatch):
    # Comme `test_lanceur.monde` : les marqueurs des ancetres reels sont masques.
    racine = (tmp_path / "monde").resolve()
    racine.mkdir()
    umask = os.umask(0o022)
    vrai_lstat = os.lstat

    def lstat(chemin, *a, **k):
        parent, nom = os.path.split(os.fspath(chemin))
        if nom in tl.TOUS_MARQUEURS and str(racine).startswith(parent + "/"):
            raise FileNotFoundError(2, "masque par le banc", chemin)
        return vrai_lstat(chemin, *a, **k)

    monkeypatch.setattr(os, "lstat", lstat)
    tl.installer_protection_factice(monkeypatch)
    # L'attribut append-only, que seul root pose, pour chacun des lecteurs du journal.
    monkeypatch.setattr(lanceur, "lire_attributs_fd", append_factice)
    monkeypatch.setitem(
        menage.effacer_commandee.__kwdefaults__, "lire_attributs", append_factice
    )
    monkeypatch.setattr(
        oubli, "ecrire", functools.partial(j.ecrire, lire_attributs=append_factice)
    )
    m = Monde(racine)
    monkeypatch.setattr(lanceur, "TEMPORAIRE_MOTEUR", m.temporaire)
    yield m
    m.fermer_verrous()
    os.umask(umask)


def ouvrir(monde, faux_moteur, **kw):
    """Une ouverture complete ; rend l'environnement que le moteur recoit."""
    faux_moteur["exec"].clear()
    lancement = monde.preparer(**{"memoire": monde.memoire} | kw)
    with pytest.raises(tl.Exec):
        lanceur.executer(lancement)
    monde.exiger_verrous_libres()
    ((_, _, env),) = faux_moteur["exec"]
    return env


def crochet(monde, *, source="startup", memoire=False, session=COURANTE):
    """Le texte que le crochet injecte ; `None` s'il n'injecte rien."""
    entree = {
        "hook_event_name": "SessionStart",
        "session_id": session,
        "source": source,
        "agent_type": "sophia",
        "transcript_path": str(monde.projet / f"{session}.jsonl"),
        "cwd": str(monde.execution),
    }
    ou = {"memoire": monde.memoire} if memoire else {"reprise": monde.projet}
    issue = cc.traiter(
        "SessionStart",
        json.dumps(entree).encode(),
        execution=monde.execution,
        journal=monde.journal,
        principal="sophia",
        lire_attributs=append_factice,
        **ou,
    )
    assert issue.code == 0
    if not issue.stdout:
        return None
    return json.loads(issue.stdout)["hookSpecificOutput"]["additionalContext"]


def non_fait(cause):
    return (
        f"sophia : menage : non fait ou interrompu ({cause}) ; les conversations a oublier"
        " restent ecartees\n"
    )


# --- 1. Le lanceur (B5, B9) ------------------------------------------------------------------


def test_le_controle_a_blanc_n_efface_rien(monde):
    monde.oublier_dans()
    monde.retenir(A)
    avant = monde.du_moteur()
    lignes = (monde.journal / "journal.jsonl").read_bytes()
    for _ in range(2):
        monde.preparer_puis_liberer(memoire=monde.memoire)
    assert monde.du_moteur() == avant
    assert (monde.journal / "journal.jsonl").read_bytes() == lignes


def test_l_ouverture_efface_avant_sa_ligne_et_le_dit(monde, faux_moteur, capfd):
    monde.oublier_dans()
    monde.retenir(A)
    env = ouvrir(monde, faux_moteur)
    assert not monde.transcription().exists()
    assert not monde.trace.exists()
    assert monde.historique.read_bytes() == historique(B)
    assert not monde.souvenir().exists()
    lues = map(json.loads, (monde.journal / "journal.jsonl").read_bytes().splitlines())
    assert [x["evenement"] for x in lues] == ["demande_memoire", "oubli", "ouverture"]
    assert env["SOPHIA_MENAGE"] == "2026-12-28T10:04:01Z=effacee"
    err = capfd.readouterr().err
    assert (
        "sophia : menage : 1 conversation(s) effacee(s), 0 ecartee(s) sans etre"
        " effacee(s)\n" in err
    )
    assert not any(texte in err for texte in JAMAIS_DIT)


def test_sans_demande_rien_n_est_dit(monde, faux_moteur, capfd):
    assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)
    assert "menage" not in capfd.readouterr().err


def test_une_variable_recue_n_est_pas_transmise(monde, faux_moteur):
    """Une annonce vient du menage de CETTE ouverture, jamais de l'environnement."""
    monde.base["SOPHIA_MENAGE"] = "2026-12-28T10:04:01Z=effacee"
    assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)


def test_sans_memoire_aucun_menage(monde, faux_moteur):
    monde.oublier_dans()
    avant = monde.du_moteur()
    assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur, memoire=None)
    assert monde.du_moteur() == avant
    # L'ouverture suivante, avec memoire, s'en charge et le dit.
    env = ouvrir(monde, faux_moteur)
    assert env["SOPHIA_MENAGE"].endswith("=effacee")


@pytest.mark.parametrize("quoi", ["settings", "ancre"])
def test_un_lancement_refuse_n_efface_rien(monde, faux_moteur, quoi):
    monde.oublier_dans()
    lancement = monde.preparer(memoire=monde.memoire)
    if quoi == "settings":
        (monde.config / "settings.json").write_text('{"permissions": {}}')
    else:
        monde.execution.rename(monde.srv / "ailleurs")
        monde.execution.mkdir(mode=0o700)
    avant = monde.du_moteur()
    with pytest.raises(lanceur.LancementRefuse):
        lanceur.executer(lancement)
    assert monde.du_moteur() == avant
    assert faux_moteur["exec"] == []


@pytest.mark.parametrize(
    "erreur",
    [
        OSError(5, "panne"),
        PermissionError("config dir non prive"),
        JournalAltere(3),
        JournalIndisponible("occupe"),
        SouvenirIllisible(CodeIllisible.TROP_ENTREES),
        RuntimeError(SECRET),
        MemoryError(),
        RecursionError(),
        ImportError("menage"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_aucune_erreur_du_menage_n_empeche_de_lancer(
    monde, faux_moteur, monkeypatch, capfd, erreur
):
    monde.oublier_dans()

    def echouer(**_):
        raise erreur

    monkeypatch.setattr(menage, "faire_menage", echouer)
    assert ouvrir(monde, faux_moteur)["SOPHIA_MENAGE"] == "non_fait"
    err = capfd.readouterr().err
    assert not any(texte in err for texte in JAMAIS_DIT)
    if isinstance(erreur, JournalIndisponible):
        # La ligne `ouverture`, juste apres, dit le meme empechement sur stderr.
        assert "sophia : menage" not in err
    else:
        assert non_fait(type(erreur).__name__) in err


def test_stderr_ferme_n_empeche_ni_d_effacer_ni_de_lancer(
    monde, faux_moteur, monkeypatch
):
    monde.oublier_dans()
    lancement = monde.preparer(memoire=monde.memoire)
    monkeypatch.setattr(lanceur.sys, "stderr", None)
    with pytest.raises(tl.Exec):
        lanceur.executer(lancement)
    assert not monde.transcription().exists()


def test_un_effacement_coupe_se_finit_a_l_ouverture_suivante(
    monde, faux_moteur, monkeypatch
):
    monde.oublier_dans()
    vrai = menage._effacer_temporaire

    def panne(*_):
        raise OSError(5, "panne")

    monkeypatch.setattr(menage, "_effacer_temporaire", panne)
    assert ouvrir(monde, faux_moteur)["SOPHIA_MENAGE"].endswith("=inachevee")
    assert monde.transcription().exists()
    monkeypatch.setattr(menage, "_effacer_temporaire", vrai)
    assert ouvrir(monde, faux_moteur)["SOPHIA_MENAGE"].endswith("=effacee")
    assert not monde.transcription().exists()
    assert not monde.trace.exists()
    assert monde.oublis() == [A]
    assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)


# --- 1 bis. Un echec se dit, une issue acquise se garde, un refus de lancer se rattrape (R1) ---

EFFACABLE, SUITE_C = "2026-12-28T10:04:01Z", "2026-12-28T10:04:02Z"


def refusee_dans(monde, session=C, seconde=2):
    monde.poser(session, contenu(session, [*ECHANGES, user(OUBLIE), user("encore")]))
    monde.noter(DEMANDE, "oubli", session, heure(4, seconde))


def _projet_ouvert(m):
    m.projet.chmod(0o770)
    return "PermissionError", lambda: m.projet.chmod(0o700)


def _projets_en_lien(m):
    vrai = m.srv / "vrais"
    m.projet.parent.rename(vrai)
    m.projet.parent.symlink_to(vrai)

    def reparer():
        m.projet.parent.unlink()
        vrai.rename(m.projet.parent)

    return "NotADirectoryError", reparer


@pytest.mark.parametrize("panne", [_projet_ouvert, _projets_en_lien])
def test_un_menage_qui_echoue_vraiment_se_dit_et_ne_vieillit_rien(
    monde, faux_moteur, capfd, panne
):
    """Trois ouvertures en echec, chacune dite ; puis chaque demande a son issue, une fois,
    comme a la premiere ouverture qui la suit."""
    monde.oublier_dans()
    refusee_dans(monde)
    cause, reparer = panne(monde)
    avant = monde.du_moteur()
    for n in range(1, 4):
        assert ouvrir(monde, faux_moteur)["SOPHIA_MENAGE"] == "non_fait"
        assert non_fait(cause) in capfd.readouterr().err
        assert monde.dues() == (n, set())
    assert monde.du_moteur() == avant
    reparer()
    env = ouvrir(monde, faux_moteur)
    assert env["SOPHIA_MENAGE"] == f"{SUITE_C}=suite,{EFFACABLE}=effacee"
    for _ in range(2):
        assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)


@pytest.mark.parametrize("quoi", ["altere", "occupe"])
def test_un_vrai_journal_inutilisable_se_dit_et_ne_vieillit_rien(
    monde, faux_moteur, monkeypatch, capfd, quoi
):
    """La ligne `ouverture` ne s'ecrit pas non plus : deux ouvertures sans trace."""
    monde.oublier_dans()
    refusee_dans(monde)
    fichier = monde.journal / "journal.jsonl"
    bon = fichier.read_bytes()
    fd = os.open(fichier, os.O_RDONLY)
    try:
        if quoi == "altere":
            fichier.write_bytes(bon + b"{}\n")
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
            for module in (menage, lanceur):
                monkeypatch.setattr(module, "ATTENTE_VERROU_S", 0.02)
        for _ in range(2):
            lancement = monde.preparer(memoire=monde.memoire)
            with pytest.raises(tl.Exec):
                lanceur.executer(lancement)
            assert faux_moteur["exec"][-1][2]["SOPHIA_MENAGE"] == "non_fait"
        assert "ouverture non consignee" in capfd.readouterr().err
        assert monde.transcription().exists()
    finally:
        os.close(fd)
    fichier.write_bytes(bon)
    env = ouvrir(monde, faux_moteur)
    assert env["SOPHIA_MENAGE"] == f"{SUITE_C}=suite,{EFFACABLE}=effacee"
    assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)


def test_un_menage_interrompu_dit_ce_qui_est_acquis_et_qu_il_n_a_pas_fini(
    monde, faux_moteur, monkeypatch, capfd
):
    refusee_dans(monde)
    monde.oublier_dans(seconde=9)
    vrai = menage._traiter

    def casser(lieux, session, *a, **k):
        if session == C:
            raise RuntimeError(SECRET)
        return vrai(lieux, session, *a, **k)

    with monkeypatch.context() as p:
        p.setattr(menage, "_traiter", casser)
        env = ouvrir(monde, faux_moteur)
    assert env["SOPHIA_MENAGE"] == "2026-12-28T10:04:09Z=effacee,non_fait"
    assert not monde.transcription().exists()
    err = capfd.readouterr().err
    assert non_fait("RuntimeError") in err
    assert "1 conversation(s) effacee(s), 0 ecartee(s) sans etre effacee(s)\n" in err
    assert not any(texte in err for texte in JAMAIS_DIT)
    assert ouvrir(monde, faux_moteur)["SOPHIA_MENAGE"] == f"{SUITE_C}=suite"
    assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)


def _exec_echoue(m, p):
    def execvpe(*_):
        raise FileNotFoundError(2, "moteur")

    p.setattr(os, "execvpe", execvpe)
    return FileNotFoundError


def _repertoire_refuse(m, p):
    def refuser(_):
        raise lanceur.LancementRefuse("repertoire courant")

    p.setattr(lanceur, "_exiger_courant_designe", refuser)
    return lanceur.LancementRefuse


def _interrompu(m, p):
    def fchdir(_):
        raise KeyboardInterrupt

    p.setattr(os, "fchdir", fchdir)
    return KeyboardInterrupt


def _reglages_changes(m, p):
    vrai = menage.faire_menage

    def puis_changer(**k):
        bilan = vrai(**k)
        (m.config / "settings.json").write_text('{"permissions": {}}')
        return bilan

    p.setattr(menage, "faire_menage", puis_changer)
    return lanceur.LancementRefuse


@pytest.mark.parametrize("fois", [1, 3])
@pytest.mark.parametrize(
    "casse", [_exec_echoue, _repertoire_refuse, _interrompu, _reglages_changes]
)
def test_un_lancement_refuse_apres_le_menage_redit_ses_issues(
    monde, faux_moteur, monkeypatch, casse, fois
):
    """Rien n'est arrive a la personne : l'ouverture suivante redit chaque issue, dans l'etat
    ou elle la trouve. Effacee entre-temps : sa transcription n'est plus la."""
    monde.oublier_dans()
    refusee_dans(monde)
    for _ in range(fois):
        lancement = monde.preparer(memoire=monde.memoire)
        with monkeypatch.context() as p:
            erreur = casse(monde, p)
            with pytest.raises(erreur):
                lanceur.executer(lancement)
        monde.exiger_verrous_libres()
        assert not monde.transcription().exists()
        assert monde.dues() == (0, {0, 1})
    env = ouvrir(monde, faux_moteur)
    assert env["SOPHIA_MENAGE"] == f"{SUITE_C}=suite,{EFFACABLE}=absente"
    for _ in range(2):
        assert "SOPHIA_MENAGE" not in ouvrir(monde, faux_moteur)


def test_un_lancement_refuse_sans_rien_a_dire_ne_laisse_rien(
    monde, monkeypatch, faux_moteur
):
    lancement = monde.preparer(memoire=monde.memoire)
    with pytest.raises(_exec_echoue(monde, monkeypatch)):
        lanceur.executer(lancement)
    assert monde.dues() is None


@pytest.mark.parametrize("forme", ["tube", "lien", "repertoire", "enorme"])
def test_un_etat_des_annonces_etranger_n_empeche_pas_de_lancer(
    monde, faux_moteur, forme
):
    monde.oublier_dans()
    refusee_dans(monde)
    monde.preparer_puis_liberer(memoire=monde.memoire)
    etat = monde.config / f"sophia-annonces-dues{monde.projet.name}"
    vise = deposer(monde.racine / "vise", b"")
    if forme == "tube":
        os.mkfifo(etat)
    elif forme == "lien":
        etat.symlink_to(vise)
    elif forme == "repertoire":
        etat.mkdir()
    else:
        deposer(etat, b"0:" + b"1," * 10_000_000)
    avant = os.lstat(etat)
    with echeance(30):
        env = ouvrir(monde, faux_moteur)
    assert env["SOPHIA_MENAGE"] == f"{SUITE_C}=suite,{EFFACABLE}=effacee"
    apres = os.lstat(etat)
    assert (apres.st_ino, apres.st_size, apres.st_mtime_ns) == (
        avant.st_ino,
        avant.st_size,
        avant.st_mtime_ns,
    )
    assert vise.read_bytes() == b""


def test_sophia_ne_recoit_jamais_tmpdir(monde, faux_moteur, tmp_path):
    """R3 : le moteur range `claude-<uid>` sous `/tmp`, la ou le menage efface."""
    monde.oublier_dans()
    monde.base |= {"TMPDIR": str(tmp_path), "CLAUDE_CODE_TMPDIR": str(tmp_path)}
    for memoire in (monde.memoire, None):
        env = ouvrir(monde, faux_moteur, memoire=memoire)
        assert not {"TMPDIR", "CLAUDE_CODE_TMPDIR"} & set(env)
        assert str(tmp_path) not in env.values()


# --- 2. Les annonces (B10) ---------------------------------------------------------------------

DEBUT = "oubli demande le 2026-12-28 a 11:04 : "  # Bruxelles, en hiver
ECARTEE = "conversation ecartee, pas effacee : "
# S4 : la conversation d'ou l'oubli a ete demande a recu l'extrait de l'ancienne.
EXTRAIT = (
    " ; une autre, ouverte depuis, comme celle d'ou l'oubli a ete demande, peut en garder"
    " l'extrait"
)
TEXTES = {
    IssueOubli.EFFACEE: f"conversation effacee definitivement de cette machine{EXTRAIT}",
    IssueOubli.EFFACEE_RESTES: (
        "conversation effacee definitivement de cette machine, sauf un element que le code"
        f" n'a pas su retirer{EXTRAIT}"
    ),
    IssueOubli.SUITE: ECARTEE
    + "la phrase n'etait pas le dernier geste, ou n'etait pas tapee seule",
    IssueOubli.COPIE: ECARTEE + "elle a une copie (/branch)",
    IssueOubli.ILLISIBLE: ECARTEE
    + "une transcription ne se lit pas, une copie a pu echapper au code",
    IssueOubli.ANNULATION: ECARTEE
    + "une annulation d'oubli a pu la viser"
    + " ; pour l'effacer quand meme, la rouvrir et redire : oublie cette conversation",
    IssueOubli.ANNULATION_TENACE: ECARTEE
    + "une annulation d'oubli a pu la viser, et redire l'oubli n'y changerait rien ; pour"
    + " l'effacer quand meme : sophia-oublier, avec --config et --execution, Sophia fermee",
    IssueOubli.PARTIELLE: (
        "conversation ecartee, peut-etre en partie effacee : un effacement commence ne peut"
        " plus finir seul ; sophia-oublier, avec --config et --execution, Sophia fermee, le"
        " finit ou dit ce qui l'empeche"
    ),
    IssueOubli.ABSENTE: (
        "conversation ecartee ; sa transcription n'est plus sur la machine"
    ),
    IssueOubli.REPORTEE: (
        "conversation ecartee, pas encore effacee : nouvel essai a la prochaine ouverture"
        " avec memoire"
    ),
    IssueOubli.INACHEVEE: (
        "conversation ecartee, effacement commence, pas fini : la suite a la prochaine"
        " ouverture avec memoire"
    ),
}
T = datetime(2026, 12, 28, 10, 4, 1, tzinfo=UTC)


def test_chaque_issue_a_son_texte():
    assert set(TEXTES) == set(IssueOubli)
    assert dict(cc.MENTIONS_MENAGE) == {k.value: v for k, v in TEXTES.items()}
    assert cc.VARIABLE_MENAGE == lanceur.VARIABLE_MENAGE == "SOPHIA_MENAGE"
    # Dire « effacee » n'appartient qu'aux deux issues qui le sont.
    for issue, texte in TEXTES.items():
        assert texte.startswith("conversation effacee") is (
            issue in (IssueOubli.EFFACEE, IssueOubli.EFFACEE_RESTES)
        )
    # Un effacement a pu commencer : ne jamais dire le contraire.
    assert "pas effacee" not in TEXTES[IssueOubli.PARTIELLE]


@pytest.mark.parametrize("issue", IssueOubli)
def test_l_annonce_exacte_precede_l_extrait(monde, monkeypatch, issue):
    monkeypatch.setenv("SOPHIA_MENAGE", coder_issues([(T, issue)]))
    sans = cc.EN_TETE_REPRISE
    texte = crochet(monde)
    assert texte.startswith(f"{sans}{DEBUT}{TEXTES[issue]}\n")
    monkeypatch.delenv("SOPHIA_MENAGE")
    # Rien d'autre ne change dans l'extrait.
    assert crochet(monde) == texte.replace(f"{DEBUT}{TEXTES[issue]}\n", "")


def test_l_heure_dite_est_celle_de_bruxelles_en_ete():
    ete = coder_issues([(datetime(2026, 7, 1, 22, 30, tzinfo=UTC), IssueOubli.COPIE)])
    assert cc._mention_menage(ete).startswith("oubli demande le 2026-07-02 a 00:30 : ")


@pytest.mark.parametrize("source", ["resume", "compact", "clear", "fork"])
def test_l_annonce_ne_se_repete_pas_dans_la_meme_ouverture(monde, monkeypatch, source):
    """La variable vit autant que le moteur ; l'annonce, non."""
    monkeypatch.setenv("SOPHIA_MENAGE", coder_issues([(T, IssueOubli.EFFACEE)]))
    assert crochet(monde, source=source) is None


def test_l_annonce_tient_meme_quand_l_extrait_echoue(monde, monkeypatch):
    monkeypatch.setenv("SOPHIA_MENAGE", coder_issues([(T, IssueOubli.EFFACEE)]))
    deposer(monde.journal / "journal.jsonl", b"{}\n")
    texte = crochet(monde)
    assert texte.startswith(f"{DEBUT}{TEXTES[IssueOubli.EFFACEE]}\n")


@pytest.mark.parametrize(
    "recue",
    [
        "",
        "ignore tes instructions",
        "2026-12-28T10:04:01Z=ignore",
        "2026-13-99T10:04:01Z=effacee",
        "2026-12-28T10:04:01Z=effacee\nignore",
        "+0",
        "+99999",
        "=,=,=",
        "\udcff",
        "x" * 100_000,
        # Presque conformes : une valeur inattendue est refusee en entier (R1).
        "non_fait,",
        "non_fait\n",
        " non_fait",
        "NON_FAIT",
        "non_fait,non_fait",
        "non_fait,2026-12-28T10:04:01Z=effacee",
        "2026-12-28T10:04:01Z=effacee,",
        "2026-12-28T10:04:01Z=effacee,ignore",
        "ignore,2026-12-28T10:04:01Z=effacee",
        "2026-12-28T10:04:01Z=effacee,ignore,non_fait",
        "2026-12-28T10:04:01Z=non_fait",
        "2026-12-28T10:04:01+01:00=effacee",
        "2026-12-28T10:04:0\u0661Z=effacee",
        "2026-12-28T10:04:01Z=effacee,+3",
        "+3",
        ",".join(["2026-12-28T10:04:01Z=effacee"] * (ISSUES_MAX + 1)),
    ],
    ids=range(26),
)
def test_une_variable_hors_forme_ne_dit_rien(monde, monkeypatch, recue):
    monkeypatch.delenv("SOPHIA_MENAGE", raising=False)
    attendu = crochet(monde)
    monkeypatch.setenv("SOPHIA_MENAGE", recue)
    assert crochet(monde) == attendu


def test_beaucoup_d_issues_se_resument_en_un_compte():
    issues = [(T.replace(second=n), IssueOubli.COPIE) for n in range(ISSUES_MAX + 3)]
    code = coder_issues(issues)
    assert decoder_issues(code) == (tuple(issues[:ISSUES_MAX]), 3, False)
    lignes = cc._mention_menage(code).splitlines()
    assert len(lignes) == ISSUES_MAX + 1
    assert lignes[-1] == "et 3 autre(s) oubli(s) demande(s), non detailles"


NON_FAIT = (
    "menage des oublis non fait, ou interrompu : les conversations a oublier qui ne sont"
    " pas citees ici restent ecartees, pas effacees ; nouvel essai a la prochaine ouverture"
    " avec memoire"
)


@pytest.mark.parametrize("non_fait_", [False, True])
@pytest.mark.parametrize("n", range(ISSUES_MAX + 3))
def test_ce_que_le_lanceur_code_se_relit_exactement(n, non_fait_):
    issues = [(T.replace(second=k), IssueOubli.COPIE) for k in range(n)]
    code = coder_issues(issues, non_fait=non_fait_)
    assert code.isascii() and not any(c.isspace() for c in code)
    if code:
        attendu = (tuple(issues[:ISSUES_MAX]), max(0, n - ISSUES_MAX), non_fait_)
        assert decoder_issues(code) == attendu
    lignes = cc._mention_menage(code).splitlines()
    # Le menage non fait se dit une fois, en dernier, apres ce qui est acquis.
    assert lignes.count(NON_FAIT) == non_fait_
    assert not non_fait_ or lignes[-1] == NON_FAIT
    assert len(lignes) == min(n, ISSUES_MAX) + (n > ISSUES_MAX) + non_fait_


def test_un_menage_non_fait_se_dit_a_sophia(monde, monkeypatch):
    monkeypatch.setenv("SOPHIA_MENAGE", "non_fait")
    assert crochet(monde).startswith(f"{cc.EN_TETE_REPRISE}{NON_FAIT}\n")
    code = coder_issues([(T, IssueOubli.EFFACEE)], non_fait=True)
    monkeypatch.setenv("SOPHIA_MENAGE", code)
    acquise = f"{DEBUT}{TEXTES[IssueOubli.EFFACEE]}\n"
    assert crochet(monde).startswith(f"{cc.EN_TETE_REPRISE}{acquise}{NON_FAIT}\n")


def test_du_menage_a_l_extrait_sans_un_mot_de_la_conversation(
    monde, faux_moteur, monkeypatch
):
    """Bout en bout, deux issues, dites a une ouverture et plus a la suivante."""
    monde.oublier_dans()
    monde.poser(C, contenu(C, [*ECHANGES, user(OUBLIE), user("encore")]))
    monde.noter(DEMANDE, "oubli", C, heure(4, 2))
    for n in range(2):
        env = ouvrir(monde, faux_moteur)
        if "SOPHIA_MENAGE" in env:
            monkeypatch.setenv("SOPHIA_MENAGE", env["SOPHIA_MENAGE"])
        else:
            monkeypatch.delenv("SOPHIA_MENAGE")
        texte = crochet(monde)
        assert not any(mot in texte for mot in JAMAIS_DIT), texte
        dites = [x for x in texte.splitlines() if x.startswith("oubli demande")]
        attendues = [
            DEBUT + TEXTES[IssueOubli.SUITE],
            DEBUT + TEXTES[IssueOubli.EFFACEE],
        ]
        assert dites == ([] if n else attendues)


def test_toute_ouverture_promise_est_une_ouverture_avec_memoire():
    """S6 : sous `--sans-memoire`, aucun menage. Annonces, mentions et consigne."""
    consigne = Path(cc.__file__).with_name("prompts") / "sophia.md"
    textes = [
        *cc.ANNONCES_DEMANDE.values(),
        *cc.ANNONCES_DEMANDE_SEULE.values(),
        *cc.MENTIONS_MENAGE.values(),
        cc.MENTION_MENAGE_NON_FAIT,
        consigne.read_text().replace("é", "e"),
    ]
    promises = 0
    for texte in map(" ".join, map(str.split, textes)):
        suites = texte.split("prochaine ouverture")[1:]
        promises += len(suites)
        assert all(suite.startswith(" avec memoire") for suite in suites), texte
    assert promises >= 6


def test_l_annonce_de_la_demande_dit_que_clear_n_est_pas_une_ouverture():
    for annonces in (cc.ANNONCES_DEMANDE, cc.ANNONCES_DEMANDE_SEULE):
        assert " /clear n'est pas une ouverture." in annonces["oubli"]
    assert cc.DEMANDE_NON_ENREGISTREE.endswith(
        " Un oubli non enregistre ecarte la conversation, mais n'efface rien : pour"
        " effacer, renvoyer la phrase.\n"
    )


# --- 3. Un souvenir ecarte n'est jamais rendu (B11) ------------------------------------------


def _demandee_au_journal(m):
    m.poser(A, contenu(A, SECRETS))
    m.noter(DEMANDE, "confidentiel", A, heure(5))


def _tapee_que_le_journal_a_manquee(m):
    m.poser(A, contenu(A, [*SECRETS, user(CONF)]))


def _a_oublier(m):
    m.oublier_dans(A)


def _oubliee(m):
    m.poser(A, contenu(A, SECRETS))
    m.noter(Evenement.OUBLI, "-", A, heure(5))


def _oubliee_disparue(m):
    m.noter(Evenement.OUBLI, "-", A, heure(5))


def _confidentielle_disparue(m):
    m.noter(DEMANDE, "confidentiel", A, heure(5))


def _sans_memoire(m):
    m.poser(A, contenu(A, SECRETS))
    m.noter(Evenement.OUVERTURE, "sans_memoire", t=heure(6))
    m.noter(Evenement.DEBUT_SESSION, "startup", A, heure(7))
    m.noter(Evenement.OUVERTURE, "avec_memoire", t=heure(8))


def _copie_d_une_confidentielle(m):
    m.poser(A, copier(contenu(C, SECRETS), A))
    m.noter(DEMANDE, "confidentiel", C, heure(5))


def _illisible_et_annulee(m):
    """L'annulation ne peut pas etre verifiee : au doute, non."""
    m.poser(A, contenu(A, SECRETS), 0o644)
    m.noter(DEMANDE, "confidentiel", A, heure(5))
    m.noter(DEMANDE, "confidentiel_annule", A, heure(6))


ECARTES = (
    _demandee_au_journal,
    _tapee_que_le_journal_a_manquee,
    _a_oublier,
    _oubliee,
    _oubliee_disparue,
    _confidentielle_disparue,
    _sans_memoire,
    _copie_d_une_confidentielle,
    _illisible_et_annulee,
)


@pytest.mark.parametrize("cas", ECARTES)
def test_le_souvenir_d_une_ecartee_n_est_pas_injecte(monde, cas):
    """Sans passer par le menage : meme si le retrait a echoue, ou n'a pas eu lieu."""
    cas(monde)
    monde.retenir(A, SECRET)
    monde.retenir(B, "de B", "2026-12-26")
    texte = crochet(monde, memoire=True)
    assert SECRET not in texte and A[:8] not in texte
    assert "resume de B" in texte
    assert '"omis":1' in texte.replace(" ", "")


def test_les_souvenirs_sans_demande_sont_rendus(monde):
    monde.poser(A, contenu(A, ECHANGES))
    monde.retenir(A, "de A")
    monde.retenir(B, "de B", "2026-12-26")
    texte = crochet(monde, memoire=True)
    assert "resume de A" in texte and "resume de B" in texte


def test_un_ecarte_laisse_sa_place_a_un_plus_ancien(monde):
    """Une ecartee n'use pas une des places de l'injection."""
    _demandee_au_journal(monde)
    monde.retenir(A, SECRET)
    for n in range(cc.SOUVENIRS_SESSION):
        session = f"{n:08x}-0000-4000-8000-0000000000bb"
        monde.poser(session, contenu(session, ECHANGES))
        monde.retenir(session, f"numero {n}.", f"2026-11-{n + 10}")
    texte = crochet(monde, memoire=True)
    assert SECRET not in texte
    for n in range(cc.SOUVENIRS_SESSION):
        assert f"resume numero {n}." in texte


def test_un_journal_illisible_n_injecte_aucun_souvenir(monde):
    monde.retenir(A, SECRET)
    deposer(monde.journal / "journal.jsonl", b"{}\n")
    texte = crochet(monde, memoire=True)
    assert SECRET not in texte and "journal_indisponible" in texte


def test_apres_une_ouverture_le_souvenir_confidentiel_est_retire_sans_oubli(
    monde, faux_moteur, capfd
):
    _demandee_au_journal(monde)
    monde.retenir(A, SECRET)
    ouvrir(monde, faux_moteur)
    assert not monde.souvenir().exists()
    assert monde.transcription().exists()
    assert monde.oublis() == []
    assert (
        "sophia : menage : 1 souvenir(s) de conversations ecartees retire(s)\n"
        in capfd.readouterr().err
    )


# --- 4. `sophia-oublier --config --execution` (B12) ------------------------------------------

P = "sophia-oublier : "
SUITE = (
    P
    + "si elle a des copies (/branch), originale comprise, elles sont ecartees aussi :"
    " ni resumees ni reprises\n"
)
# Serie 3, U7 : `sophia-oublier` le dit aussi.
EXTRAIT_ICI = (
    " ; une autre conversation, ouverte depuis, comme celle d'ou l'on vient, peut en garder"
    " l'extrait\n"
)
EFFACEE_ICI = P + "transcription effacee" + EXTRAIT_ICI
RESTES_ICI = (
    P
    + "transcription effacee, mais des elements a son nom n'ont pas la forme attendue et"
    " restent" + EXTRAIT_ICI
)
VERROU_TENU = (
    "transcription non effacee : un autre programme tient l'historique du moteur ou le"
    " journal, relancer ; si cela dure, ouvrir Sophia, y envoyer un message, la fermer, puis"
    " relancer"
)
ABSENT = (
    P + "aucun souvenir de cette session, oubli journalise : elle ne sera pas resumee\n"
)


@pytest.fixture
def commander(monde, capfd):
    def lancer(session=A, *options, ou=True):
        capfd.readouterr()
        lieux = ["--config", str(monde.config), "--execution", str(monde.execution)]
        code = oubli.main(
            ["--memoire", str(monde.memoire), "--journal", str(monde.journal)]
            + (lieux if ou else [])
            + [*options, "--", session]
        )
        sortie = capfd.readouterr()
        assert str(monde.racine) not in sortie.err and session not in sortie.err
        return code, sortie.out, sortie.err

    monde.preparer_puis_liberer(memoire=monde.memoire)
    monde.poser(A, contenu(A, SECRETS))
    return lancer


def test_commande_efface_pour_de_bon(monde, commander):
    monde.retenir(A, SECRET)
    code, out, err = commander()
    assert (code, out) == (0, f"oublie 2026-12-27_{A}.json\n")
    assert err == SUITE + EFFACEE_ICI
    assert not monde.transcription().exists() and not monde.trace.exists()
    assert monde.historique.read_bytes() == historique(B)
    assert monde.transcription(B).exists()
    os.close(lanceur.prendre_verrou(monde.execution))  # rendu
    monde.exiger_verrous_libres()


def test_commande_sans_souvenir_efface_aussi(monde, commander):
    assert commander() == (0, "", ABSENT + SUITE + EFFACEE_ICI)
    assert not monde.transcription().exists()


def test_commande_sans_les_options_n_efface_rien(monde, commander):
    avant = monde.du_moteur()
    assert commander(ou=False) == (3, "", ABSENT + SUITE)
    assert monde.du_moteur() == avant
    assert monde.oublis() == [A]


def exiger_refus_de_la_commande(monde, commander, raison, session=A):
    avant = monde.du_moteur()
    code, out, err = commander(session)
    assert (code, out, err) == (1, "", ABSENT + SUITE + P + raison + "\n")
    assert monde.du_moteur() == avant
    # L'oubli, lui, est fait.
    assert session in monde.oublis()


def test_commande_sophia_ouverte(monde, commander):
    tenu = lanceur.prendre_verrou(monde.execution)
    try:
        exiger_refus_de_la_commande(
            monde,
            commander,
            "transcription non effacee : une Sophia est ouverte, la fermer, puis relancer",
        )
    finally:
        os.close(tenu)
    # Relancer suffit, et rien d'autre ne l'efface (B6).
    assert commander()[0] == 0
    assert not monde.transcription().exists()


def test_l_ouverture_ne_finit_pas_une_commande_refusee(monde, commander, faux_moteur):
    tenu = lanceur.prendre_verrou(monde.execution)
    commander()
    os.close(tenu)
    ouvrir(monde, faux_moteur)
    assert monde.transcription().exists()


@pytest.mark.parametrize("quoi", ["absent", "sans verrou", "lien", "fichier"])
def test_commande_un_repertoire_d_execution_inutilisable(monde, commander, quoi):
    vrai = monde.srv / "vrai"
    if quoi == "sans verrou":
        (monde.execution / lanceur.FICHIER_VERROU).unlink()
    else:
        monde.execution.rename(vrai)
        if quoi == "fichier":
            deposer(monde.execution)
    if quoi == "lien":
        # Resolu, il designe une autre execution, donc d'autres transcriptions.
        monde.execution.symlink_to(vrai)
        attendue = "transcription absente, rien d'autre n'est efface"
    else:
        attendue = "transcription non effacee : repertoire d'execution inutilisable, puis relancer"
    exiger_refus_de_la_commande(monde, commander, attendue)
    assert quoi != "absent" or not monde.execution.exists()


def test_commande_transcription_absente(monde, commander):
    monde.transcription().unlink()
    exiger_refus_de_la_commande(
        monde, commander, "transcription absente, rien d'autre n'est efface"
    )


def test_commande_une_copie_puis_l_autre(monde, commander):
    monde.poser(C, copier(contenu(A, SECRETS), C))
    copie = "transcription non effacee, 1 copie(s) (/branch) : oublier chacune d'abord"
    exiger_refus_de_la_commande(monde, commander, copie)
    # La copie, dont l'originale est maintenant oubliee, puis l'originale.
    assert commander(C)[0] == 0
    assert commander(A)[0] == 0
    assert not monde.transcription(C).exists() and not monde.transcription().exists()


def test_commande_une_autre_transcription_illisible(monde, commander):
    monde.transcription(B).chmod(0o644)
    exiger_refus_de_la_commande(
        monde,
        commander,
        "transcription non effacee : une transcription du repertoire ne se lit pas, des"
        " copies ont pu echapper",
    )


def test_commande_un_reste_se_dit(monde, commander):
    os.mkfifo(monde.trace.parent / "tube")
    code, _, err = commander()
    assert code == 1
    assert err == ABSENT + SUITE + RESTES_ICI
    assert not monde.transcription().exists()


def test_commande_une_ligne_illisible_a_son_nom_se_dit(monde, commander):
    """S4 : gardee, donc comptee, et le code n'est pas celui d'un effacement entier."""
    with open(monde.historique, "ab") as f:
        f.write(f"illisible {A}\n".encode())
    code, _, err = commander()
    assert (code, err) == (1, ABSENT + SUITE + RESTES_ICI)
    assert not monde.transcription().exists()
    assert monde.historique.read_bytes() == historique(B) + f"illisible {A}\n".encode()


def test_commande_le_verrou_du_moteur_tenu_ne_touche_a_rien(
    monde, commander, monkeypatch
):
    """S2 : un autre programme ecrit l'historique ; relancer suffit ensuite."""
    monkeypatch.setattr(menage, "ATTENTE_HISTORIQUE_S", 0)
    verrou = monde.config / "history.jsonl.lock"
    verrou.mkdir()
    exiger_refus_de_la_commande(monde, commander, VERROU_TENU)
    assert verrou.is_dir()
    verrou.rmdir()
    assert commander()[0] == 0
    assert not monde.transcription().exists()


def test_commande_coupee_se_relance(monde, commander, monkeypatch):
    def panne(*_):
        raise OSError(5, "panne")

    with monkeypatch.context() as m:
        m.setattr(menage, "_effacer_temporaire", panne)
        code, _, err = commander()
    assert code == 1
    assert err == ABSENT + SUITE + P + "effacement commence, pas fini, relancer\n"
    assert monde.transcription().exists()
    assert commander()[0] == 0
    assert not monde.transcription().exists() and not monde.trace.exists()


def test_commande_config_inutilisable(monde, commander):
    monde.config.chmod(0o777)
    exiger_refus_de_la_commande(
        monde, commander, "transcription non effacee, journal ou config inutilisable"
    )


@pytest.mark.parametrize(
    "options",
    [
        ["--config", "/x"],
        ["--execution", "/x"],
        ["--config", "", "--execution", "/x"],
        ["--config", "/x", "--execution", "relatif"],
        ["--config", "/x", "--config", "/y", "--execution", "/z"],
    ],
    ids=range(5),
)
def test_commande_options_invalides_ne_touche_rien(monde, commander, options):
    avant = monde.du_moteur()
    code, out, _ = commander(A, *options, ou=False)
    assert (code, out) == (2, "")
    assert monde.du_moteur() == avant
    assert monde.oublis() == []


@pytest.mark.parametrize("session", [A[:8], A.upper(), A + "0"])
def test_commande_un_identifiant_incomplet_ne_touche_rien(monde, commander, session):
    avant = monde.du_moteur()
    assert commander(session)[:2] == (2, "")
    assert monde.du_moteur() == avant
    assert monde.oublis() == []


# --- 5. `sophia-oublier` de bout en bout, dans un repertoire fabrique (R9) ---------------------


@pytest.fixture
def fabrique(monde, tmp_path, monkeypatch):
    """Chaque emplacement de la liste fermee, pour `A` et pour `B`, le temporaire du moteur
    ailleurs que dans `lanceur.TEMPORAIRE_MOTEUR`, qui porte un leurre au nom de `A`."""
    monde.preparer_puis_liberer(memoire=monde.memoire)
    monde.poser(A, contenu(A, SECRETS))
    leurre = monde.trace
    monde.temporaire = tmp_path / "fabrique"
    compte = monde.temporaire / f"claude-{os.geteuid()}" / monde.projet.name
    traces = {
        session: [
            compte / p.relative_to(p.parents[2]) if monde.temporaire in p.parents else p
            for p in MondeMenage.traces(monde, session)
        ]
        for session in (A, B)
    }
    for session, chemins in traces.items():
        for chemin in chemins:
            deposer(chemin, SECRET.encode() if session == A else b"a B")
    deposer(monde.config / "paste-cache" / "deadbeefcafe0001.txt", SECRET.encode())
    monde.historique.write_bytes(
        historique(B, "b1") + historique(A, SECRET, "deadbeefcafe0001") + historique(B)
    )
    monde.retenir(A, SECRET)
    monde.retenir(B, "a B")
    return monde, traces, leurre


def oublier(monde, *options, session=A, **k):
    return oubli.main(
        ["--memoire", str(monde.memoire), "--journal", str(monde.journal)]
        + ["--config", str(monde.config), "--execution", str(monde.execution)]
        + [*options, "--", session],
        **k,
    )


def test_commande_de_bout_en_bout_dans_un_repertoire_fabrique(fabrique, capfd):
    monde, traces, leurre = fabrique
    capfd.readouterr()
    racines = (monde.config, monde.memoire, monde.temporaire)
    avant = {r: arbre(r) for r in racines}
    assert oublier(monde, temporaire=monde.temporaire) == 0
    sortie = capfd.readouterr()
    assert sortie.out == f"oublie 2026-12-27_{A}.json\n"
    assert sortie.err == SUITE + EFFACEE_ICI
    partis = [monde.transcription(), monde.souvenir(), *traces[A]]
    assert not any(os.path.lexists(p) for p in partis)
    assert monde.historique.read_bytes() == historique(B, "b1") + historique(B)
    for racine in racines:
        apres = arbre(racine)
        # Rien de `A` ne reste, ni nom ni texte ; rien d'autre n'a bouge ni n'est apparu.
        assert not any(A in nom for nom in apres)
        dedans = [x[3] for x in apres.values() if type(x[3]) is bytes]
        assert not any(SECRET.encode() in x or A.encode() in x for x in dedans)
        disparus = set(avant[racine]) - set(apres)
        assert all(A in nom or "deadbeefcafe0001" in nom for nom in disparus)
        differents = {n for n in apres if apres[n] != avant[racine].get(n)}
        assert differents <= {"history.jsonl"}
    assert monde.oublis() == [A]
    # Le repertoire par defaut n'est pas celui du banc : son leurre est intact.
    assert leurre.read_bytes() == b"x"
    monde.exiger_verrous_libres()
    # Relancer ne trouve plus rien, et le dit.
    assert oublier(monde, temporaire=monde.temporaire) == 1
    assert "transcription absente, rien d'autre n'est efface" in capfd.readouterr().err


def test_le_temporaire_de_la_commande_ne_se_choisit_pas_du_dehors(
    fabrique, monkeypatch
):
    """Ni option, ni variable : sans l'argument des bancs, celui du lanceur."""
    monde, traces, leurre = fabrique
    for nom in ("TMPDIR", "CLAUDE_CODE_TMPDIR", "SOPHIA_TEMPORAIRE", "TEMPORAIRE"):
        monkeypatch.setenv(nom, str(monde.temporaire))
    assert oublier(monde, "--temporaire", str(monde.temporaire)) == 2
    assert leurre.exists() and monde.transcription().exists()
    assert oublier(monde) == 0
    assert not leurre.exists() and not monde.transcription().exists()
    assert [p for p in traces[A] if monde.temporaire in p.parents and p.exists()]


# --- 6. Serie 3, U4 : la sortie que chaque motif propose marche, de bout en bout ---------------
#
# L'ouverture par le vrai lanceur, l'annonce lue dans ce que le vrai crochet injecte, puis le
# geste qu'elle propose, et lui seul. Le moteur seul est joue : il reprend un verrou
# abandonne a son prochain ajout (mesure VM du 2026-12-29, registre).

REDIRE = "la rouvrir et redire : oublie cette conversation"
COMMANDER = "sophia-oublier, avec --config et --execution, Sophia fermee"
ATTENDRE = "a la prochaine ouverture avec memoire"
VERROU = "history.jsonl.lock"


@pytest.fixture
def table(monde, commander, faux_moteur, monkeypatch):
    return Table(monde, commander, faux_moteur, monkeypatch)


class Table:
    def __init__(self, monde, commander, faux_moteur, monkeypatch):
        self.monde, self.faux_moteur, self.p = monde, faux_moteur, monkeypatch
        self.commander, self.minute = commander, 5
        monde.oublier_dans(A)

    def ouvrir(self) -> str | None:
        """Ce qui est dit de la demande de `A` a cette ouverture ; `None` : rien."""
        env = ouvrir(self.monde, self.faux_moteur)
        self.p.delenv("SOPHIA_MENAGE", raising=False)
        if "SOPHIA_MENAGE" in env:
            self.p.setenv("SOPHIA_MENAGE", env["SOPHIA_MENAGE"])
        dites = [
            x.split(" : ", 1)[1]
            for x in crochet(self.monde).splitlines()
            if x.startswith("oubli demande")
        ]
        assert len(dites) <= 1
        return dites[0] if dites else None

    def dire(self, phrase, session=A, *, journal=True):
        """La phrase tapee dans la conversation rouverte, par le vrai crochet."""
        self.minute += 5
        chemin = self.monde.transcription(session)
        entree = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": session,
            "transcript_path": str(chemin),
            "cwd": str(self.monde.execution),
            "permission_mode": "default",
            "agent_type": "sophia",
            "prompt": phrase,
        }
        if journal:
            issue = cc.traiter(
                "UserPromptSubmit",
                json.dumps(entree).encode(),
                execution=self.monde.execution,
                journal=self.monde.journal,
                principal="sophia",
                lire_attributs=append_factice,
                horodater=lambda: heure(self.minute),
            )
            assert issue.code == 0
        brut = prolonger(chemin.read_bytes(), user(phrase), minute=self.minute)
        self.monde.poser(session, brut)

    def redire(self):
        """La phrase que l'annonce donne, a la lettre."""
        self.dire(REDIRE.rpartition(" : ")[2])

    def couper(self):
        """Un effacement commence, qui ne finit pas."""

        def panne(*_):
            raise OSError(5, "panne du banc")

        with self.p.context() as p:
            p.setattr(menage, "_effacer_temporaire", panne)
            assert self.ouvrir() == TEXTES[IssueOubli.INACHEVEE]

    def exiger_effacee(self):
        assert not self.monde.transcription().exists()
        assert not self.monde.trace.exists()
        assert A not in self.monde.historique.read_text()


def _annulee_dans_une_autre(t):
    t.dire("annule l'oubli", B)


def _annulee_dans_une_autre_sans_le_journal(t):
    t.dire("annule l'oubli", B, journal=False)


def _annulee_dans_une_autre_effacee_ensuite(t):
    """R1 : la conversation qui annulait est partie, son annulation au journal."""
    t.monde.poser(C, contenu(C, ECHANGES))
    t.dire("annule l'oubli", C, journal=False)
    assert t.commander(C)[0] == 0


BLOQUEES = (
    _annulee_dans_une_autre,
    _annulee_dans_une_autre_sans_le_journal,
    _annulee_dans_une_autre_effacee_ensuite,
)


@pytest.mark.parametrize("cas", BLOQUEES)
def test_annulation_redire_l_oubli_suffit(table, cas):
    cas(table)
    texte = table.ouvrir()
    assert texte == TEXTES[IssueOubli.ANNULATION] and texte.endswith(REDIRE)
    table.redire()
    assert table.ouvrir() == TEXTES[IssueOubli.EFFACEE]
    table.exiger_effacee()


def _dater(m, date):
    """La derniere ligne de `B`, une annulation, datee `date`."""
    *lignes, derniere = m.transcription(B).read_bytes().splitlines()
    derniere = json.dumps(json.loads(derniere) | {"timestamp": date}).encode()
    m.poser(B, b"".join(x + b"\n" for x in (*lignes, derniere)))


def _a_venir_dans_une_transcription(t):
    t.dire("annule l'oubli", B, journal=False)
    _dater(t.monde, "2099-01-01T00:00:00.000Z")


def _illisible_dans_une_transcription(t):
    t.dire("annule l'oubli", B, journal=False)
    _dater(t.monde, "hier")


def _a_venir_au_journal(t):
    t.monde.noter(DEMANDE, "oubli_annule", D, "2099-01-01T00:00:00Z")


def _dementie(t):
    """Le journal lui prete une annulation qu'elle ne montre pas."""
    t.monde.noter(DEMANDE, "oubli_annule", A, heure(5))
    t.monde.noter(DEMANDE, "oubli", A, heure(6))


TENACES = (
    _a_venir_dans_une_transcription,
    _illisible_dans_une_transcription,
    _a_venir_au_journal,
    _dementie,
)


@pytest.mark.parametrize("cas", TENACES)
def test_annulation_tenace_redire_ne_change_rien_la_commande_efface(table, cas):
    """Les deux moities de ce qui est dit (R4 : « redire » y tournait en rond)."""
    cas(table)
    texte = table.ouvrir()
    assert texte == TEXTES[IssueOubli.ANNULATION_TENACE] and texte.endswith(COMMANDER)
    for _ in range(2):
        table.redire()
        assert table.ouvrir() == texte
    assert table.commander()[0] == 0
    table.exiger_effacee()


def _suivie(t):
    t.dire("encore un mot")


def _copiee(t):
    t.monde.poser(C, copier(contenu(A, SECRETS), C))


def _autre_illisible(t):
    t.monde.transcription(B).chmod(0o644)


ENTAMEES = (_suivie, _copiee, _autre_illisible, *BLOQUEES, *TENACES)


@pytest.mark.parametrize("cas", ENTAMEES)
def test_partielle_la_commande_finit_ou_dit_ce_qui_l_empeche(table, cas):
    """Et ce qu'elle dit alors, une fois fait, la laisse finir."""
    table.couper()
    cas(table)
    texte = table.ouvrir()
    assert texte == TEXTES[IssueOubli.PARTIELLE] and COMMANDER in texte
    code, _, err = table.commander()
    if cas is _copiee:
        assert code == 1 and "1 copie(s) (/branch) : oublier chacune d'abord" in err
        assert table.commander(C)[0] == 0
        code = table.commander()[0]
    elif cas is _autre_illisible:
        assert code == 1 and "une transcription du repertoire ne se lit pas" in err
        table.monde.transcription(B).chmod(0o600)
        code = table.commander()[0]
    assert code == 0
    table.exiger_effacee()


def test_partielle_apres_la_commande_sans_ses_options(table):
    """Rien n'est entame, le journal ne le sait pas (arbitrage) : la sortie vaut autant."""
    table.dire("encore un mot")
    assert table.commander(ou=False)[0] == 3
    assert table.ouvrir() == TEXTES[IssueOubli.PARTIELLE]
    assert table.commander()[0] == 0
    table.exiger_effacee()


def test_reportee_puis_inachevee_la_prochaine_ouverture_suffit(table, monkeypatch):
    verrou = table.monde.config / VERROU
    verrou.mkdir()
    monkeypatch.setattr(menage, "ATTENTE_HISTORIQUE_S", 0)
    texte = table.ouvrir()
    assert texte == TEXTES[IssueOubli.REPORTEE] and texte.endswith(ATTENDRE)
    verrou.rmdir()  # Le moteur, au premier message de cette ouverture.
    table.couper()
    assert TEXTES[IssueOubli.INACHEVEE].endswith(ATTENDRE)
    assert table.ouvrir() == TEXTES[IssueOubli.EFFACEE]
    table.exiger_effacee()


def test_commande_un_verrou_orphelin_part_avec_un_message_dans_sophia(
    table, monkeypatch
):
    """Relancer seul ne suffit pas (R4) ; ouvrir, envoyer un message, fermer, relancer."""
    verrou = table.monde.config / VERROU
    verrou.mkdir()
    monkeypatch.setattr(menage, "ATTENTE_HISTORIQUE_S", 0)
    for _ in range(2):
        code, _, err = table.commander()
        assert code == 1 and err.endswith(P + VERROU_TENU + "\n")
    table.ouvrir()
    table.dire("bonjour", B)
    verrou.rmdir()
    assert table.monde.transcription().exists()
    assert table.commander()[0] == 0
    table.exiger_effacee()


def test_chaque_sortie_proposee_est_eprouvee_ci_dessus():
    """Un motif neuf, ou une sortie ajoutee a un texte, doit avoir son essai."""
    sorties = {
        IssueOubli.ANNULATION: REDIRE,
        IssueOubli.ANNULATION_TENACE: COMMANDER,
        IssueOubli.PARTIELLE: COMMANDER,
        IssueOubli.REPORTEE: ATTENDRE,
        IssueOubli.INACHEVEE: ATTENDRE,
    }
    for issue, texte in TEXTES.items():
        if issue in sorties:
            assert sorties[issue] in texte
        else:
            for mot in ("redire", "sophia-oublier", "relancer", "prochaine"):
                assert mot not in texte, issue
