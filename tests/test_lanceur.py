"""Lanceur : refus du contrat, regeneration, environnement, execution.

Tout se passe sous `tmp_path` avec un depot et un home factices. N'appelle jamais
le vrai `claude` : le PATH donne au lanceur ne contient que le faux, ecrit par le banc.
`os.chdir` et `os.execvpe` sont remplaces, sauf les vrais `exec` de bout en bout, qui
ne visent que des programmes ecrits par le banc, sous un PATH sans entree reelle.
"""

import contextlib
import errno
import os
import pwd
import re
import resource
import select
import shutil
import signal
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

from sophia import lanceur
from sophia.agents import DefinitionInvalide, RegleDeDeuxViolee
from sophia.lanceur import (
    LancementRefuse,
    construire_commande,
    construire_environnement,
    ecrire_profil,
    executer,
    main,
    prendre_verrou,
    preparer_lancement,
    verifier_config_dir,
    verifier_repertoire_execution,
)
from sophia.rendu_claude_code import ProfilRendu, rendre_profil

MARQUEURS = [
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    ".git",
    ".claude",
    ".mcp.json",
]
TOUS_MARQUEURS = set(MARQUEURS)
BASE = {"PATH": "/usr/bin", "LANG": "C", "HOME": "/home/quelquun"}
FAUX_MOTEUR = "#!/bin/sh\nexit 99\n"


class Monde:
    def __init__(self, racine: Path):
        self.racine = racine
        self.home = racine / "maison" / "usager"
        self.depot = racine / "depot"
        self.srv = racine / "srv"
        self.execution = self.srv / "run"
        self.config = self.srv / "config"
        self.verrous: list[tuple[int, os.stat_result]] = []
        for d in (self.home, self.depot, self.srv):
            d.mkdir(parents=True)
        # Seul moteur atteignable : PATH absolu, jamais herite de la machine.
        self.outils = racine / "outils"
        self.moteur = self.outils / "claude"
        self.outils.mkdir()
        self.moteur.write_text(FAUX_MOTEUR)
        self.moteur.chmod(0o755)
        self.base = {**BASE, "PATH": str(self.outils)}

    def preparer(self, **kw):
        args = {"depot": self.depot, "home": self.home, "base": self.base}
        args.update(kw)
        lancement = preparer_lancement(
            args.pop("execution", self.execution),
            args.pop("config", self.config),
            **args,
        )
        self.verrous.append((lancement.verrou, os.fstat(lancement.verrou)))
        return lancement

    def preparer_puis_liberer(self, **kw):
        """Un lancement complet dont la session est aussitot finie."""
        lancement = self.preparer(**kw)
        os.close(lancement.verrou)
        return lancement

    def fermer_verrous(self):
        """Ferme ce qui reste ouvert. Un numero peut avoir ete reattribue depuis que
        `executer` ou le banc l'a ferme : on ne ferme que s'il designe encore le verrou."""
        for fd, empreinte in self.verrous:
            with contextlib.suppress(OSError):
                if os.path.samestat(os.fstat(fd), empreinte):
                    os.close(fd)

    def verifier(self, execution=None):
        return verifier_repertoire_execution(
            execution or self.execution, depot=self.depot, home=self.home
        )

    def arbre(self, *racines: Path):
        """Instantane de tout ce qui existe sous `racines`."""
        vus = {}
        for r in racines:
            for chemin in [r, *r.rglob("*")] if r.exists() or r.is_symlink() else []:
                vus[str(chemin)] = (
                    chemin.read_bytes()
                    if chemin.is_file() and not chemin.is_symlink()
                    else None
                )
        return vus


@pytest.fixture
def monde(tmp_path, monkeypatch):
    """Monde clos. Les marqueurs des ancetres reels de `tmp_path` sont masques et
    l'umask est fixe : le banc ne depend pas de la machine qui l'execute."""
    racine = (tmp_path / "monde").resolve()
    racine.mkdir()
    umask = os.umask(0o022)
    reel_lstat = os.lstat

    def lstat(chemin, *a, **kw):
        p = Path(os.fspath(chemin))
        if p.name in TOUS_MARQUEURS and p.parent in racine.parents:
            raise FileNotFoundError(2, "masque par le banc", os.fspath(chemin))
        return reel_lstat(chemin, *a, **kw)

    monkeypatch.setattr(os, "lstat", lstat)
    m = Monde(racine)
    yield m
    m.fermer_verrous()
    os.umask(umask)


def niveaux(monde: Monde):
    """Tous les ancetres du repertoire d'execution, de son parent a la racine du monde."""
    resultat = []
    courant = monde.execution.parent
    while True:
        resultat.append(courant)
        if courant == monde.racine:
            return resultat
        courant = courant.parent


def poser(chemin: Path, marqueur: str):
    cible = chemin / marqueur
    if marqueur in (".claude", ".git"):
        cible.mkdir()
    else:
        cible.write_text("temoin")
    return cible


# --- verifications du repertoire d'execution ----------------------------


def test_un_repertoire_propre_et_inexistant_est_accepte_et_rendu_resolu(monde):
    assert monde.verifier() == monde.execution
    assert not monde.execution.exists()


def test_un_repertoire_propre_et_existant_est_accepte(monde):
    monde.execution.mkdir()
    (monde.execution / ".claude").mkdir()
    assert monde.verifier() == monde.execution


# `.claude/` dans le repertoire lui-meme est le profil genere : il n'est pas un
# marqueur a cet endroit (seulement chez les ancetres).
@pytest.mark.parametrize("marqueur", [m for m in MARQUEURS if m != ".claude"])
def test_un_marqueur_sur_le_repertoire_lui_meme_est_refuse(monde, marqueur):
    monde.execution.mkdir()
    poser(monde.execution, marqueur)
    with pytest.raises(LancementRefuse):
        monde.verifier()


@pytest.mark.parametrize("marqueur", MARQUEURS)
def test_un_marqueur_a_chaque_niveau_d_ancetre_est_refuse(monde, marqueur):
    for ancetre in niveaux(monde):
        cible = poser(ancetre, marqueur)
        try:
            with pytest.raises(LancementRefuse):
                monde.verifier()
        finally:
            shutil.rmtree(cible) if cible.is_dir() else cible.unlink()
    assert monde.verifier() == monde.execution


@pytest.mark.parametrize("marqueur", MARQUEURS)
def test_un_marqueur_a_un_niveau_d_ancetre_distant_est_refuse_meme_profond(
    monde, marqueur
):
    profond = monde.srv / "a" / "b" / "c" / "run"
    poser(monde.srv, marqueur)
    with pytest.raises(LancementRefuse):
        monde.verifier(profond)


def test_un_marqueur_git_fichier_de_worktree_est_refuse(monde):
    (monde.srv / ".git").write_text("gitdir: ailleurs")
    with pytest.raises(LancementRefuse):
        monde.verifier()


def test_un_lien_casse_a_la_place_d_un_marqueur_est_refuse(monde):
    (monde.srv / "CLAUDE.md").symlink_to(monde.racine / "n_existe_pas")
    with pytest.raises(LancementRefuse):
        monde.verifier()


def test_un_marqueur_dans_un_sous_repertoire_non_ancetre_est_sans_effet(monde):
    (monde.srv / "voisin").mkdir()
    poser(monde.srv / "voisin", "CLAUDE.md")
    assert monde.verifier() == monde.execution


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les permissions")
def test_un_ancetre_illisible_est_refuse_plutot_que_suppose_propre(monde):
    ferme = monde.srv / "ferme"
    ferme.mkdir()
    cible = ferme / "run"
    ferme.chmod(0)
    try:
        with pytest.raises(LancementRefuse):
            monde.verifier(cible)
    finally:
        ferme.chmod(0o755)


def test_un_repertoire_sous_le_depot_est_refuse(monde):
    for cible in (monde.depot / "run", monde.depot / "a" / "b" / "run", monde.depot):
        with pytest.raises(LancementRefuse):
            monde.verifier(cible)


def test_un_repertoire_sous_le_home_est_refuse(monde):
    for cible in (monde.home / "run", monde.home / "a" / "run", monde.home):
        with pytest.raises(LancementRefuse):
            monde.verifier(cible)


def test_un_repertoire_qui_contient_le_depot_ou_le_home_est_refuse(monde):
    with pytest.raises(LancementRefuse):
        monde.verifier(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.verifier(monde.home.parent)


def test_le_voisin_dont_le_nom_commence_comme_le_depot_n_est_pas_dans_le_depot(monde):
    voisin = monde.racine / "depot2" / "run"
    assert monde.verifier(voisin) == voisin


def test_un_lien_symbolique_vers_le_depot_est_resolu_puis_refuse(monde):
    lien = monde.srv / "lien"
    lien.symlink_to(monde.depot)
    with pytest.raises(LancementRefuse):
        monde.verifier(lien)
    with pytest.raises(LancementRefuse):
        monde.verifier(lien / "run")


def test_un_lien_symbolique_vers_le_home_est_resolu_puis_refuse(monde):
    lien = monde.srv / "lien"
    lien.symlink_to(monde.home)
    with pytest.raises(LancementRefuse):
        monde.verifier(lien / "run")


def test_un_lien_dans_le_chemin_vers_un_endroit_porteur_de_marqueur_est_refuse(monde):
    sale = monde.racine / "sale"
    sale.mkdir()
    poser(sale, "CLAUDE.md")
    (monde.srv / "lien").symlink_to(sale)
    with pytest.raises(LancementRefuse):
        monde.verifier(monde.srv / "lien" / "run")


def test_un_depot_et_un_home_passes_par_lien_sont_resolus_aussi(monde):
    lien_depot = monde.racine / "lien_depot"
    lien_depot.symlink_to(monde.depot)
    with pytest.raises(LancementRefuse):
        verifier_repertoire_execution(
            monde.depot / "run", depot=lien_depot, home=monde.home
        )


def test_le_repertoire_d_execution_lui_meme_en_lien_est_refuse_ou_resolu_hors_interdit(
    monde,
):
    reel = monde.srv / "reel"
    reel.mkdir()
    (monde.srv / "lien").symlink_to(reel)
    assert monde.verifier(monde.srv / "lien") == reel


def test_un_fichier_a_la_place_du_repertoire_est_refuse(monde):
    monde.execution.write_text("x")
    with pytest.raises(LancementRefuse):
        monde.verifier()


@pytest.mark.parametrize("nom", [".claude", "boite_entree"])
def test_un_lien_a_la_place_de_ce_que_l_on_genere_est_refuse(monde, nom):
    cible = monde.racine / "ailleurs"
    cible.mkdir()
    monde.execution.mkdir()
    (monde.execution / nom).symlink_to(cible)
    with pytest.raises(LancementRefuse):
        monde.verifier()


@pytest.mark.parametrize("nom", [".claude", "boite_entree"])
def test_un_lien_casse_a_la_place_de_ce_que_l_on_genere_est_refuse(monde, nom):
    monde.execution.mkdir()
    (monde.execution / nom).symlink_to(monde.racine / "rien")
    with pytest.raises((LancementRefuse,)):
        monde.verifier()


def test_un_fichier_a_la_place_de_la_boite_d_entree_est_refuse(monde):
    monde.execution.mkdir()
    (monde.execution / "boite_entree").write_text("x")
    with pytest.raises(LancementRefuse):
        monde.verifier()


def test_la_verification_n_ecrit_rien(monde):
    avant = monde.arbre(monde.racine)
    monde.verifier()
    with pytest.raises(LancementRefuse):
        monde.verifier(monde.depot / "run")
    assert monde.arbre(monde.racine) == avant


# --- verifications du config dir ----------------------------------------


def verifier_config(monde, config, settings="{}"):
    return verifier_config_dir(
        config, execution=monde.execution, depot=monde.depot, settings=settings
    )


def test_un_config_dir_distinct_et_inexistant_est_accepte(monde):
    assert verifier_config(monde, monde.config) == monde.config


def test_un_config_dir_egal_a_l_execution_est_refuse(monde):
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.execution)


def test_un_config_dir_dans_l_execution_est_refuse(monde):
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.execution / "cfg")


def test_un_config_dir_qui_contient_l_execution_est_refuse(monde):
    for parent in (monde.srv, monde.racine):
        with pytest.raises(LancementRefuse):
            verifier_config(monde, parent)


def test_un_config_dir_lien_vers_l_execution_est_refuse(monde):
    monde.execution.mkdir()
    (monde.srv / "lien").symlink_to(monde.execution)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.srv / "lien")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.srv / "lien" / "x")


def test_un_config_dir_lien_vers_un_parent_de_l_execution_est_refuse(monde):
    (monde.racine / "lien").symlink_to(monde.srv)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.racine / "lien")


def test_un_config_dir_voisin_au_nom_proche_est_accepte(monde):
    voisin = monde.srv / "run2"
    assert verifier_config(monde, voisin) == voisin


def test_un_config_dir_qui_est_un_fichier_est_refuse(monde):
    monde.config.write_text("x")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_config_dir_en_lien_est_resolu_vers_sa_cible(monde):
    reel = monde.srv / "reel"
    reel.mkdir()
    monde.config.symlink_to(reel)
    assert verifier_config(monde, monde.config) == reel


def test_un_settings_utilisateur_different_est_refuse_sans_etre_modifie(monde):
    monde.config.mkdir()
    existant = monde.config / "settings.json"
    existant.write_text('{"autre": true}')
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config, settings='{"syncClaudeAiSkills": false}')
    assert existant.read_text() == '{"autre": true}'


def test_un_settings_identique_est_accepte(monde):
    monde.config.mkdir()
    (monde.config / "settings.json").write_text("{}")
    assert verifier_config(monde, monde.config, settings="{}") == monde.config


def test_un_settings_a_un_octet_pres_est_refuse(monde):
    monde.config.mkdir()
    (monde.config / "settings.json").write_text("{}\n")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config, settings="{}")


def test_un_settings_non_utf8_est_refuse_par_lancement_refuse(monde):
    monde.config.mkdir()
    (monde.config / "settings.json").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_settings_qui_est_un_repertoire_est_refuse_par_lancement_refuse(monde):
    monde.config.mkdir()
    (monde.config / "settings.json").mkdir()
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_settings_lien_casse_est_refuse_par_lancement_refuse(monde):
    monde.config.mkdir()
    (monde.config / "settings.json").symlink_to(monde.racine / "rien")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_settings_lien_de_contenu_egal_n_est_arrete_que_par_ecrire_profil(monde):
    """Le contenu est celui qu'on ecrirait : la verification amont laisse passer, et
    seul le refus du lien dans `ecrire_profil` protege la cible et l'execution."""
    attendu = rendre_profil().settings_utilisateur
    cible = monde.racine / "ailleurs.json"
    cible.write_text(attendu)
    monde.preparer_puis_liberer()
    perime = monde.execution / ".claude" / "agents" / "perime.md"
    perime.write_text("ancien")
    reglage = monde.config / "settings.json"
    reglage.unlink()
    reglage.symlink_to(cible)
    avant = monde.arbre(monde.execution)

    assert verifier_config(monde, monde.config, settings=attendu) == monde.config
    with pytest.raises(LancementRefuse):
        monde.preparer()

    assert monde.arbre(monde.execution) == avant
    assert cible.read_text() == attendu
    assert reglage.is_symlink()


def test_un_settings_lien_au_premier_lancement_ne_laisse_que_le_verrou(monde):
    attendu = rendre_profil().settings_utilisateur
    cible = monde.racine / "ailleurs.json"
    cible.write_text(attendu)
    monde.config.mkdir()
    (monde.config / "settings.json").symlink_to(cible)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert {p.name for p in monde.execution.iterdir()} <= {".sophia-verrou"}
    assert cible.read_text() == attendu


# --- environnement et commande ------------------------------------------


def test_l_environnement_impose_ses_cinq_variables(monde):
    env = construire_environnement(BASE, monde.config)
    assert env["CLAUDE_CONFIG_DIR"] == str(monde.config)
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["CLAUDE_CODE_FORK_SUBAGENT"] == "0"
    assert env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == "1"
    assert env["CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS"] == "1"


def test_l_environnement_recu_ne_peut_defaire_aucune_variable_imposee(monde):
    hostile = {
        "CLAUDE_CONFIG_DIR": "/ailleurs",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0",
        "CLAUDE_CODE_FORK_SUBAGENT": "1",
        "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "9",
        "CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS": "0",
    }
    env = construire_environnement(hostile, monde.config)
    assert env["CLAUDE_CONFIG_DIR"] == str(monde.config)
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["CLAUDE_CODE_FORK_SUBAGENT"] == "0"
    assert env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == "1"
    assert env["CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS"] == "1"


def test_l_environnement_conserve_le_reste_de_la_base_sans_la_modifier(monde):
    base = dict(BASE)
    env = construire_environnement(base, monde.config)
    assert {k: env[k] for k in BASE} == BASE
    assert base == BASE
    assert env is not base


def test_l_environnement_ne_depend_pas_de_l_environnement_du_processus(
    monde, monkeypatch
):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/fuite")
    env = construire_environnement({}, monde.config)
    assert env["CLAUDE_CONFIG_DIR"] == str(monde.config)
    assert "PATH" not in env or env["PATH"] == os.environ.get("PATH")


def test_la_commande_est_claude_en_absolu_sans_argument(monde):
    assert construire_commande(monde.base) == (str(monde.moteur),)


# --- ecriture et regeneration -------------------------------------------


def test_le_lancement_ecrit_le_profil_complet_et_la_boite_d_entree(monde):
    lancement = monde.preparer()
    profil = rendre_profil()
    for relatif, contenu in profil.fichiers_execution.items():
        assert (monde.execution / relatif).read_text(encoding="utf-8") == contenu
    assert (monde.execution / "boite_entree").is_dir()
    assert list((monde.execution / "boite_entree").iterdir()) == []
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    assert lancement.repertoire == monde.execution
    assert lancement.commande == (str(monde.moteur),)
    assert lancement.environnement["CLAUDE_CONFIG_DIR"] == str(monde.config)


def test_le_repertoire_d_execution_ne_contient_que_le_profil_et_la_boite(monde):
    monde.preparer()
    contenu = {p.name for p in monde.execution.iterdir()}
    assert contenu == {".claude", "boite_entree", ".sophia-verrou"}
    assert (monde.execution / ".sophia-verrou").read_bytes() == b""
    assert not any(
        (monde.execution / m).exists() for m in ("CLAUDE.md", "AGENTS.md", ".git")
    )


def test_le_lancement_depose_aucun_fichier_hors_execution_et_config(monde):
    avant = monde.arbre(monde.depot, monde.home)
    monde.preparer()
    assert monde.arbre(monde.depot, monde.home) == avant
    assert {p.name for p in monde.srv.iterdir()} == {"run", "config"}


def test_le_config_dir_cree_est_prive(monde):
    monde.preparer()
    assert (monde.config.stat().st_mode & 0o077) == 0


def test_le_lancement_deux_fois_de_suite_est_accepte_et_idempotent(monde):
    monde.preparer_puis_liberer()
    premier = monde.arbre(monde.execution, monde.config)
    monde.preparer_puis_liberer()
    assert monde.arbre(monde.execution, monde.config) == premier


def test_un_agent_perime_est_retire_a_la_regeneration(monde):
    monde.preparer_puis_liberer()
    perime = monde.execution / ".claude" / "agents" / "infra.md"
    perime.write_text("ancien")
    monde.preparer_puis_liberer()
    assert not perime.exists()


def test_un_reglage_local_pose_a_la_main_ne_survit_pas(monde):
    monde.preparer_puis_liberer()
    local = monde.execution / ".claude" / "settings.local.json"
    local.write_text('{"permissions": {"defaultMode": "bypassPermissions"}}')
    (monde.execution / ".claude" / "sous").mkdir()
    monde.preparer_puis_liberer()
    assert not local.exists()
    assert not (monde.execution / ".claude" / "sous").exists()


def test_un_agent_modifie_a_la_main_est_retabli(monde):
    monde.preparer_puis_liberer()
    f = monde.execution / ".claude" / "agents" / "lecteur.md"
    attendu = f.read_text()
    f.write_text("tools: Bash")
    monde.preparer_puis_liberer()
    assert f.read_text() == attendu


def test_la_boite_d_entree_et_son_contenu_sont_conserves(monde):
    monde.preparer_puis_liberer()
    piece = monde.execution / "boite_entree" / "facture.pdf"
    piece.write_bytes(b"%PDF")
    (monde.execution / "boite_entree" / "sous").mkdir()
    monde.preparer_puis_liberer()
    assert piece.read_bytes() == b"%PDF"
    assert (monde.execution / "boite_entree" / "sous").is_dir()


def test_ecrire_profil_cree_les_repertoires_manquants_et_ecrit_en_utf8(monde):
    profil = rendre_profil()
    cible = monde.srv / "a" / "b" / "run"
    config = monde.srv / "c" / "d"
    ecrire_profil(cible, config, profil)
    assert (cible / ".claude" / "settings.json").is_file()
    assert (config / "settings.json").read_text() == profil.settings_utilisateur


@pytest.mark.parametrize("marqueur", MARQUEURS)
def test_un_marqueur_refuse_le_lancement_sans_rien_ecrire(monde, marqueur):
    poser(monde.srv, marqueur)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant


def test_un_settings_utilisateur_different_refuse_sans_rien_ecrire_dans_l_execution(
    monde,
):
    monde.config.mkdir()
    (monde.config / "settings.json").write_text('{"x": 1}')
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant


def test_un_config_dir_recoupant_l_execution_refuse_sans_rien_ecrire(monde):
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer(config=monde.execution / "cfg")
    with pytest.raises(LancementRefuse):
        monde.preparer(config=monde.srv)
    assert monde.arbre(monde.racine) == avant


def test_un_depot_comme_execution_refuse_sans_rien_ecrire(monde):
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer(execution=monde.depot / "run")
    with pytest.raises(LancementRefuse):
        monde.preparer(execution=monde.home / "run")
    assert monde.arbre(monde.racine) == avant


def test_un_lien_vers_un_endroit_interdit_refuse_sans_rien_ecrire(monde):
    (monde.srv / "lien").symlink_to(monde.depot)
    avant = monde.arbre(monde.depot)
    with pytest.raises(LancementRefuse):
        monde.preparer(execution=monde.srv / "lien" / "run")
    assert monde.arbre(monde.depot) == avant


def test_le_lancement_est_idem_pour_un_settings_deja_au_bon_contenu(monde):
    monde.config.mkdir()
    (monde.config / "settings.json").write_text(rendre_profil().settings_utilisateur)
    monde.preparer()


# --- executer et main ---------------------------------------------------


class Exec(Exception):
    pass


@pytest.fixture
def faux_moteur(monkeypatch):
    appels = {"chdir": [], "exec": []}

    def chdir(chemin):
        appels["chdir"].append(Path(chemin))

    def execvpe(fichier, args, env):
        appels["exec"].append((fichier, args, env))
        raise Exec

    monkeypatch.setattr(os, "chdir", chdir)
    monkeypatch.setattr(os, "execvpe", execvpe)
    return appels


def test_executer_se_place_dans_le_repertoire_puis_cede_a_claude(monde, faux_moteur):
    lancement = monde.preparer()
    with pytest.raises(Exec):
        executer(lancement)
    assert faux_moteur["chdir"] == [monde.execution]
    ((fichier, args, env),) = faux_moteur["exec"]
    assert fichier == str(monde.moteur)
    assert args == [str(monde.moteur)]
    assert env == dict(lancement.environnement)
    assert env["CLAUDE_CONFIG_DIR"] == str(monde.config)


def test_executer_ne_lance_rien_si_le_changement_de_repertoire_echoue(
    monde, monkeypatch
):
    lancement = monde.preparer()
    execs = []
    monkeypatch.setattr(
        os, "chdir", lambda p: (_ for _ in ()).throw(FileNotFoundError(p))
    )
    monkeypatch.setattr(os, "execvpe", lambda *a: execs.append(a))
    with pytest.raises(OSError):
        executer(lancement)
    assert execs == []


def arguments(monde, **modif):
    base = {
        "--repertoire-execution": str(monde.execution),
        "--config-dir": str(monde.config),
    }
    base.update(modif)
    return [x for paire in base.items() for x in paire]


@pytest.fixture
def depot_et_home_factices(monde, monkeypatch):
    monkeypatch.setattr(lanceur, "_depot", lambda: monde.depot)
    monkeypatch.setattr(lanceur, "_home", lambda: monde.home)
    monkeypatch.setenv("PATH", monde.base["PATH"])


def test_main_prepare_puis_cede_a_claude(monde, faux_moteur, depot_et_home_factices):
    with pytest.raises(Exec):
        main(arguments(monde))
    assert faux_moteur["chdir"] == [monde.execution]
    assert faux_moteur["exec"][0][0] == str(monde.moteur)
    assert (monde.execution / ".claude" / "settings.json").is_file()


def test_main_sans_option_obligatoire_sort_en_erreur_d_usage(monde, faux_moteur):
    for args in ([], ["--repertoire-execution", str(monde.execution)],
                 ["--config-dir", str(monde.config)]):  # fmt: skip
        with pytest.raises(SystemExit) as info:
            main(args)
        assert info.value.code == 2
    assert faux_moteur["exec"] == []


def test_main_refuse_un_depot_en_rendant_1_sur_stderr_sans_executer(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    code = main(
        arguments(monde, **{"--repertoire-execution": str(monde.depot / "run")})
    )
    assert code == 1
    assert faux_moteur["exec"] == []
    assert faux_moteur["chdir"] == []
    assert capsys.readouterr().err.startswith("sophia")
    assert not (monde.depot / "run").exists()


def test_main_refuse_un_marqueur_d_ancetre_en_rendant_1(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    poser(monde.srv, "CLAUDE.md")
    assert main(arguments(monde)) == 1
    assert faux_moteur["exec"] == []
    assert "sophia" in capsys.readouterr().err
    assert not monde.execution.exists()


def test_main_rend_1_sur_une_erreur_systeme_sans_trace(
    monde, monkeypatch, depot_et_home_factices, capsys
):
    def echec(*a):
        raise FileNotFoundError(2, "claude introuvable")

    monkeypatch.setattr(os, "chdir", lambda p: None)
    monkeypatch.setattr(os, "execvpe", echec)
    assert main(arguments(monde)) == 1
    assert "sophia" in capsys.readouterr().err


def test_main_rend_1_si_le_repertoire_ne_peut_etre_ecrit(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    monde.srv.chmod(0o500)
    try:
        if os.geteuid() == 0:
            pytest.skip("root ignore les permissions")
        assert main(arguments(monde)) == 1
    finally:
        monde.srv.chmod(0o700)
    assert faux_moteur["exec"] == []


def test_main_utilise_le_vrai_depot_et_le_vrai_home_pour_refuser(faux_moteur, capsys):
    """Sans rien ecrire : les cibles sont refusees avant toute ecriture."""
    depot = Path(lanceur.__file__).resolve().parents[2]
    home = Path.home()
    for interdit in (depot / "run_sophia_banc", home / "run_sophia_banc"):
        avant = interdit.exists()
        code = main(
            [
                "--repertoire-execution",
                str(interdit),
                "--config-dir",
                str(interdit.parent / "cfg_sophia_banc"),
            ]
        )
        assert code == 1
        assert interdit.exists() == avant
        assert not (interdit.parent / "cfg_sophia_banc").exists()
    assert faux_moteur["exec"] == []


# --- environnement : liste blanche --------------------------------------


@pytest.mark.parametrize(
    "variable",
    [
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "NODE_OPTIONS",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "LD_PRELOAD",
        "LC",
        "LCX",
        "lc_all",
        "XLC_ALL",
    ],
)
def test_une_variable_hors_liste_blanche_ne_passe_pas(monde, variable):
    env = construire_environnement({variable: "TEMOIN"}, monde.config)
    assert variable not in env
    assert "TEMOIN" not in env.values()


def test_un_lancement_ne_transmet_pas_une_cle_recue(monde):
    base = {**monde.base, "ANTHROPIC_API_KEY": "TEMOIN"}
    lancement = monde.preparer(base=base)
    assert "ANTHROPIC_API_KEY" not in lancement.environnement


@pytest.mark.parametrize(
    "variable",
    [
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "TERM",
        "TMPDIR",
        "XDG_RUNTIME_DIR",
        "LC_ALL",
        "LC_CTYPE",
        "LC_",
    ],
)
def test_une_variable_de_la_liste_blanche_passe_intacte(monde, variable):
    env = construire_environnement({variable: "valeur"}, monde.config)
    assert env[variable] == "valeur"


def test_l_environnement_est_exactement_la_liste_blanche_plus_l_impose(monde):
    env = construire_environnement(
        {"LANG": "C", "LC_ALL": "C", "HISTFILE": "/x"}, monde.config
    )
    assert env == {
        "LANG": "C",
        "LC_ALL": "C",
        "CLAUDE_CONFIG_DIR": str(monde.config),
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_FORK_SUBAGENT": "0",
        "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "1",
        "CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS": "1",
    }


# --- config dir : contenu qui se chargerait -----------------------------

REPERTOIRES_CHARGES = ["agents", "commands", "skills", "rules"]


@pytest.fixture
def config_existant(monde):
    monde.config.mkdir()
    return monde.config


def test_un_config_dir_vide_est_accepte(monde, config_existant):
    assert verifier_config(monde, config_existant) == monde.config


@pytest.mark.parametrize("forme", ["fichier", "repertoire", "lien_casse"])
def test_un_claude_md_dans_le_config_dir_est_refuse(monde, config_existant, forme):
    cible = config_existant / "CLAUDE.md"
    if forme == "fichier":
        cible.write_text("instructions")
    elif forme == "repertoire":
        cible.mkdir()
    else:
        cible.symlink_to(monde.racine / "rien")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.parametrize("nom", REPERTOIRES_CHARGES)
def test_un_repertoire_vide_du_config_dir_est_accepte(monde, config_existant, nom):
    (config_existant / nom).mkdir()
    assert verifier_config(monde, config_existant) == monde.config


@pytest.mark.parametrize("nom", REPERTOIRES_CHARGES)
def test_un_repertoire_non_vide_du_config_dir_est_refuse(monde, config_existant, nom):
    (config_existant / nom).mkdir()
    (config_existant / nom / "x.md").write_text("x")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.parametrize("nom", REPERTOIRES_CHARGES)
def test_un_sous_repertoire_vide_compte_comme_contenu(monde, config_existant, nom):
    (config_existant / nom / "sous").mkdir(parents=True)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.parametrize("nom", REPERTOIRES_CHARGES)
@pytest.mark.parametrize("forme", ["fichier", "lien_vide", "lien_casse"])
def test_autre_chose_qu_un_repertoire_du_config_dir_est_refuse(
    monde, config_existant, nom, forme
):
    cible = config_existant / nom
    if forme == "fichier":
        cible.write_text("x")
    elif forme == "lien_vide":
        (monde.racine / "vide").mkdir()
        cible.symlink_to(monde.racine / "vide")
    else:
        cible.symlink_to(monde.racine / "rien")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les permissions")
@pytest.mark.parametrize("nom", REPERTOIRES_CHARGES)
def test_un_repertoire_illisible_du_config_dir_est_refuse(monde, config_existant, nom):
    cible = config_existant / nom
    cible.mkdir()
    cible.chmod(0)
    try:
        with pytest.raises(LancementRefuse):
            verifier_config(monde, config_existant)
    finally:
        cible.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les permissions")
def test_un_config_dir_illisible_est_refuse(monde, config_existant):
    config_existant.chmod(0)
    try:
        with pytest.raises(LancementRefuse):
            verifier_config(monde, config_existant)
    finally:
        config_existant.chmod(0o700)


def test_plugins_n_est_pas_controle(monde, config_existant):
    (config_existant / "plugins").mkdir()
    (config_existant / "plugins" / "x.json").write_text("{}")
    assert verifier_config(monde, config_existant) == monde.config


@pytest.mark.parametrize(
    "contenu",
    ["{}", '{"projects": {}}', '{"mcpServers": {}}', '{"oauthAccount": {"a": 1}}'],
)
def test_un_claude_json_sans_mcp_est_accepte(monde, config_existant, contenu):
    (config_existant / ".claude.json").write_text(contenu)
    assert verifier_config(monde, config_existant) == monde.config


@pytest.mark.parametrize(
    "contenu",
    [
        '{"mcpServers": {"x": {"command": "y"}}}',
        '{"mcpServers": ["x"]}',
        '{"mcpServers": "x"}',
        '{"mcpServers": 1}',
    ],
)
def test_un_claude_json_avec_mcp_est_refuse(monde, config_existant, contenu):
    (config_existant / ".claude.json").write_text(contenu)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.parametrize(
    "contenu",
    [
        b"{",
        b"",
        b"TEMOIN",
        b'{"TEMOIN": ',
        b"\xff\xfe\x00",
        b"[]",
        b"null",
        b"1",
        b'"TEMOIN"',
    ],
)
def test_un_claude_json_invalide_ou_non_objet_est_refuse_sans_son_contenu(
    monde, config_existant, contenu
):
    (config_existant / ".claude.json").write_bytes(contenu)
    with pytest.raises(LancementRefuse) as info:
        verifier_config(monde, config_existant)
    assert "TEMOIN" not in str(info.value)


def test_un_claude_json_trop_profond_est_refuse_par_lancement_refuse(
    monde, config_existant
):
    (config_existant / ".claude.json").write_text("[" * 200_000)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les permissions")
def test_un_claude_json_illisible_est_refuse(monde, config_existant):
    fichier = config_existant / ".claude.json"
    fichier.write_text("{}")
    fichier.chmod(0)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


@pytest.mark.parametrize("forme", ["repertoire", "lien_casse"])
def test_un_claude_json_qui_n_est_pas_un_fichier_lisible_est_refuse(
    monde, config_existant, forme
):
    fichier = config_existant / ".claude.json"
    if forme == "repertoire":
        fichier.mkdir()
    else:
        fichier.symlink_to(monde.racine / "rien")
    with pytest.raises(LancementRefuse):
        verifier_config(monde, config_existant)


def test_un_config_dir_egal_ou_enfant_du_depot_est_refuse(monde):
    for config in (monde.depot, monde.depot / "cfg", monde.depot / "a" / "cfg"):
        with pytest.raises(LancementRefuse):
            verifier_config(monde, config)


def test_un_config_dir_parent_du_depot_seulement_est_refuse(monde):
    """Le parent de `dev/depot` ne contient pas l'execution : seul le depot l'interdit."""
    depot = monde.racine / "dev" / "depot"
    depot.mkdir(parents=True)
    with pytest.raises(LancementRefuse):
        verifier_config_dir(
            depot.parent, execution=monde.execution, depot=depot, settings="{}"
        )


def test_un_config_dir_lien_vers_le_depot_est_refuse(monde):
    (monde.srv / "lien").symlink_to(monde.depot)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.srv / "lien")


def test_un_depot_passe_par_lien_ne_masque_pas_le_recoupement(monde):
    lien = monde.srv / "lien_depot"
    lien.symlink_to(monde.depot)
    with pytest.raises(LancementRefuse):
        monde.preparer(depot=lien, config=monde.depot / "cfg")
    assert not (monde.depot / "cfg").exists()


def test_le_voisin_du_depot_au_nom_proche_est_accepte(monde):
    voisin = monde.racine / "depot2"
    assert verifier_config(monde, voisin) == voisin


def test_un_config_dir_sous_le_home_n_est_ni_exige_ni_refuse(monde):
    assert verifier_config(monde, monde.home / ".cfg") == monde.home / ".cfg"
    assert verifier_config(monde, monde.config) == monde.config


@pytest.mark.parametrize("piege", ["CLAUDE.md", "agents/x.md", ".claude.json"])
def test_un_config_dir_chargeant_du_contenu_refuse_sans_rien_ecrire(monde, piege):
    cible = monde.config / piege
    cible.parent.mkdir(parents=True)
    cible.write_text('{"mcpServers": {"x": {}}}')
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant


# --- settings.json : refus actionnable ----------------------------------


@pytest.mark.parametrize(
    "contenu",
    [b'{"secret": "TEMOIN"}', b'{"secret": "TEMOIN', b"TEMOIN\xff\xfe"],
    ids=["different", "tronque", "non_utf8"],
)
def test_un_settings_refuse_dit_quoi_faire_sans_citer_le_fichier(
    monde, faux_moteur, depot_et_home_factices, capsys, contenu
):
    reglage = monde.config / "settings.json"
    monde.config.mkdir()
    reglage.write_bytes(contenu)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert "TEMOIN" not in err
    assert "Traceback" not in err
    assert str(reglage) in err
    assert re.search(
        r"retir|supprim|d[eé]plac|remplac|corrig|renomm", err, re.IGNORECASE
    ), err
    assert reglage.read_bytes() == contenu
    assert faux_moteur["exec"] == []


# --- _home et erreurs de main -------------------------------------------


@pytest.mark.parametrize(
    "panne",
    [
        lambda uid: (_ for _ in ()).throw(KeyError(uid)),
        lambda uid: types.SimpleNamespace(pw_dir=""),
        lambda uid: types.SimpleNamespace(pw_dir="relatif/usager"),
    ],
    ids=["keyerror", "vide", "relatif"],
)
def test_un_home_introuvable_est_un_refus(monkeypatch, panne):
    monkeypatch.setattr(pwd, "getpwuid", panne)
    with pytest.raises(LancementRefuse):
        lanceur._home()


def test_home_rend_le_repertoire_de_la_base_des_comptes(monkeypatch):
    monkeypatch.setattr(
        pwd, "getpwuid", lambda uid: types.SimpleNamespace(pw_dir="/var/lib/sophia")
    )
    assert lanceur._home() == Path("/var/lib/sophia")


def test_main_rend_1_si_le_home_est_introuvable(
    monde, faux_moteur, monkeypatch, capsys
):
    def panne(uid):
        raise KeyError(uid)

    monkeypatch.setattr(pwd, "getpwuid", panne)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert err.startswith("sophia")
    assert "Traceback" not in err
    assert faux_moteur["exec"] == []
    assert not monde.execution.exists()


@pytest.mark.parametrize(
    "erreur",
    [ValueError, DefinitionInvalide, RegleDeDeuxViolee],
    ids=lambda e: e.__name__,
)
def test_main_rend_1_sur_une_erreur_de_rendu_sans_trace(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, capsys, erreur
):
    def panne(*a):
        raise erreur("profil impossible")

    monkeypatch.setattr(lanceur, "rendre_profil", panne)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert err.startswith("sophia")
    assert "profil impossible" in err
    assert "Traceback" not in err
    assert faux_moteur["exec"] == []
    assert not monde.execution.exists()


# --- confinement de ecrire_profil ---------------------------------------

CLES_HOSTILES = [
    "ABSOLU",
    "../dehors",
    "../../dehors",
    ".claude/../dehors",
    ".claude/../../dehors",
    ".claude/agents/../../../dehors",
    "boite_entree/dehors",
    ".sophia-verrou",
    "dehors.md",
    "CLAUDE.md",
    ".claudeX/dehors",
    ".claude",
    "",
    ".claude/a\0b",
]


def cle_reelle(monde, cle):
    return str(monde.racine / "dehors") if cle == "ABSOLU" else cle


def profil_de(fichiers, settings='{"s": 1}\n'):
    return ProfilRendu(fichiers_execution=fichiers, settings_utilisateur=settings)


@pytest.mark.parametrize("cle", CLES_HOSTILES, ids=ascii)
@pytest.mark.parametrize("position", ["seule", "apres_une_cle_valide"])
def test_une_cle_hors_de_claude_est_refusee_avant_toute_ecriture(monde, cle, position):
    """Appel direct : aucune verification amont, `ecrire_profil` se defend seul."""
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    hostile = {cle_reelle(monde, cle): "pirate"}
    fichiers = hostile
    if position == "apres_une_cle_valide":
        fichiers = {".claude/agents/ok.md": "ok", **hostile}
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        ecrire_profil(monde.execution, monde.config, profil_de(fichiers))
    assert monde.arbre(monde.racine) == avant


@pytest.mark.parametrize("cle", CLES_HOSTILES, ids=ascii)
def test_une_cle_hostile_au_premier_lancement_ne_cree_rien(monde, cle):
    avant = monde.arbre(monde.racine)
    profil = profil_de({cle_reelle(monde, cle): "pirate"})
    with pytest.raises(LancementRefuse):
        ecrire_profil(monde.execution, monde.config, profil)
    assert monde.arbre(monde.racine) == avant


# --- remplacement du profil, a chaque etape -----------------------------
#
# L'injection passe par les evenements d'audit de CPython (`sys.addaudithook`) et non
# par le remplacement de `os.rename` : `os.replace`, `Path.rename`, `shutil.rmtree` y
# passent tous, le banc ne sait pas lequel la production appelle. Le crochet ne se
# retire pas : hors `injection`, il ne fait rien.

_CROCHET = None
EVENEMENTS_ECRIVANTS = {
    "os.rename",
    "os.mkdir",
    "os.remove",
    "os.rmdir",
    "os.link",
    "os.symlink",
    "os.truncate",
    "shutil.rmtree",
}


def _audit(evenement, args):
    if _CROCHET is not None:
        _CROCHET(evenement, args)


sys.addaudithook(_audit)


@contextlib.contextmanager
def injection(crochet):
    global _CROCHET
    _CROCHET = crochet
    try:
        yield
    finally:
        _CROCHET = None


def est_ecriture(racine: Path, evenement: str, args: tuple) -> bool:
    """Vrai pour un effet sur le monde du banc ; laisse passer les `.pyc`, par exemple."""
    if evenement == "open":
        chemin, mode, drapeaux = args
        en_ecriture = isinstance(drapeaux, int) and drapeaux & (
            os.O_WRONLY | os.O_RDWR | os.O_CREAT
        )
        if not en_ecriture and not (mode and set(mode) & set("wax+")):
            return False
    elif evenement in EVENEMENTS_ECRIVANTS:
        chemin = args[0]
    else:
        return False
    if isinstance(chemin, int):
        return True
    texte = os.fsdecode(chemin)
    return not os.path.isabs(texte) or texte.startswith(f"{racine}{os.sep}")


def tracer(racine, action) -> list[tuple]:
    etapes = []

    def noter(evenement, args):
        if est_ecriture(racine, evenement, args):
            etapes.append((evenement, *map(str, args[:2])))

    with injection(noter):
        action()
    return etapes


def echouer_a(racine, k, action, *, persistant):
    """L'etape `k` leve EIO ; `persistant` : toutes les suivantes aussi."""
    vues = [0]

    def crochet(evenement, args):
        if not est_ecriture(racine, evenement, args):
            return
        i = vues[0]
        vues[0] += 1
        if i == k or (persistant and i > k):
            raise OSError(errno.EIO, "panne injectee")

    with injection(crochet):
        action()


def tuer_a(racine, k, action) -> int:
    """Le processus meurt a l'etape `k`, sans `finally` ni `except` : un SIGKILL."""
    pid = os.fork()
    if pid == 0:
        vues = [0]

        def crochet(evenement, args):
            if est_ecriture(racine, evenement, args):
                if vues[0] == k:
                    os._exit(99)
                vues[0] += 1

        try:
            with injection(crochet):
                action()
        finally:
            os._exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def profil_ancien() -> ProfilRendu:
    """Un profil installe, entierement different du nouveau, au settings conforme."""
    return profil_de(
        {
            ".claude/settings.json": '{"ancien": true}',
            ".claude/agents/lecteur.md": "ancien lecteur",
            ".claude/agents/perime.md": "ancien perime",
        },
        rendre_profil().settings_utilisateur,
    )


def contenu_claude(execution: Path):
    racine = execution / ".claude"
    if not os.path.lexists(racine):
        return None
    return {
        p.relative_to(execution).as_posix(): p.read_text()
        for p in racine.rglob("*")
        if p.is_file()
    }


def exiger_bloc(execution: Path, *permis):
    etat = contenu_claude(execution)
    assert etat is None or etat in [dict(p.fichiers_execution) for p in permis]


def exiger_settings_entier(config: Path, profil: ProfilRendu):
    reglage = config / "settings.json"
    if os.path.lexists(reglage):
        assert reglage.read_text() == profil.settings_utilisateur


def exiger_propre(monde, execution: Path, config: Path, profil: ProfilRendu):
    assert contenu_claude(execution) == dict(profil.fichiers_execution)
    assert (config / "settings.json").read_text() == profil.settings_utilisateur
    restes = {p.name for p in execution.iterdir()} - {".sophia-verrou"}
    assert restes == {".claude", "boite_entree"}


@pytest.mark.parametrize("installe", [True, False], ids=["remplacement", "premier"])
@pytest.mark.parametrize("panne", ["une_fois", "persistante", "arret_brutal"])
def test_a_chaque_etape_le_profil_est_entier_et_le_lancement_suivant_repare(
    monde, panne, installe
):
    nouveau, ancien = rendre_profil(), profil_ancien()

    def monde_neuf(numero):
        execution = monde.srv / f"cas{numero}" / "run"
        config = monde.srv / f"cas{numero}" / "cfg"
        if installe:
            ecrire_profil(execution, config, ancien)
        return execution, config

    execution, config = monde_neuf("trace")
    etapes = tracer(monde.racine, lambda: ecrire_profil(execution, config, nouveau))
    assert [e for e in etapes if e[0] == "os.rename" and e[2].endswith("/.claude")]
    exiger_propre(monde, execution, config, nouveau)

    for k in range(len(etapes)):
        execution, config = monde_neuf(k)
        ecrire = lambda: ecrire_profil(execution, config, nouveau)  # noqa: B023
        contexte = f"etape {k} sur {len(etapes)} : {etapes[k]}"
        if panne == "arret_brutal":
            assert tuer_a(monde.racine, k, ecrire) == 99, contexte
        else:
            try:
                echouer_a(monde.racine, k, ecrire, persistant=panne == "persistante")
            except OSError, LancementRefuse:
                pass
            else:
                # Une panne que le code absorbe ne doit rien laisser paraitre.
                exiger_propre(monde, execution, config, nouveau)
        exiger_bloc(execution, ancien, nouveau)
        exiger_settings_entier(config, nouveau)

        monde.preparer_puis_liberer(execution=execution, config=config)
        exiger_propre(monde, execution, config, nouveau)


def test_aucun_temporaire_ne_reste_apres_succes(monde):
    ecrire_profil(monde.execution, monde.config, profil_ancien())
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    assert {p.name for p in monde.execution.iterdir()} == {".claude", "boite_entree"}
    assert {p.name for p in monde.config.iterdir()} == {"settings.json"}


@pytest.mark.parametrize(
    "residus",
    [
        (".profil-construction",),
        (".profil-ancien",),
        (".profil-construction", ".profil-ancien"),
    ],
    ids=["construction", "ancien", "les_deux"],
)
@pytest.mark.parametrize("sans_claude", [False, True], ids=["avec", "sans_claude"])
def test_un_temporaire_laisse_par_une_interruption_est_nettoye(
    monde, residus, sans_claude
):
    nouveau = rendre_profil()
    ecrire_profil(monde.execution, monde.config, profil_ancien())
    if sans_claude:
        shutil.rmtree(monde.execution / ".claude")
    for nom in residus:
        (monde.execution / nom / "agents").mkdir(parents=True)
        (monde.execution / nom / "agents" / "reste.md").write_text("reste")
    monde.preparer_puis_liberer()
    exiger_propre(monde, monde.execution, monde.config, nouveau)


@pytest.mark.parametrize("nom", [".profil-construction", ".profil-ancien"])
@pytest.mark.parametrize("forme", ["fichier", "lien_vers_dehors", "lien_casse"])
def test_un_residu_piege_n_ecrit_ni_n_efface_dehors(monde, nom, forme):
    """Pas issu d'une interruption : refuser ou nettoyer, jamais suivre le lien."""
    dehors = monde.racine / "dehors"
    dehors.mkdir()
    (dehors / "precieux").write_text("precieux")
    ecrire_profil(monde.execution, monde.config, profil_ancien())
    residu = monde.execution / nom
    if forme == "fichier":
        residu.write_text("x")
    elif forme == "lien_vers_dehors":
        residu.symlink_to(dehors)
    else:
        residu.symlink_to(monde.racine / "rien")
    avant = monde.arbre(dehors)
    nouveau = rendre_profil()
    try:
        ecrire_profil(monde.execution, monde.config, nouveau)
    except OSError, LancementRefuse:
        exiger_bloc(monde.execution, profil_ancien(), nouveau)
    else:
        exiger_propre(monde, monde.execution, monde.config, nouveau)
    assert monde.arbre(dehors) == avant


def ecrire_borne(execution, config, profil, limite=64) -> int:
    """Ecrit dans un processus dont les fichiers sont bornes a `limite` octets : le
    noyau tronque la vraie ecriture, puis la refuse (EFBIG). Rend 7 si l'echec remonte."""
    pid = os.fork()
    if pid == 0:
        code = 9
        try:
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            dur = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
            resource.setrlimit(resource.RLIMIT_FSIZE, (limite, dur))
            try:
                ecrire_profil(execution, config, profil)
                code = 0
            except OSError:
                code = 7
        finally:
            os._exit(code)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


GROS = "x" * 8192


def test_une_ecriture_tronquee_du_profil_laisse_l_ancien_entier_et_se_repare(monde):
    ancien, nouveau = profil_ancien(), rendre_profil()
    ecrire_profil(monde.execution, monde.config, ancien)
    tronque = profil_de(
        {".claude/settings.json": "{}", ".claude/agents/gros.md": GROS},
        nouveau.settings_utilisateur,
    )
    assert ecrire_borne(monde.execution, monde.config, tronque) == 7
    assert contenu_claude(monde.execution) == dict(ancien.fichiers_execution)
    monde.preparer_puis_liberer()
    exiger_propre(monde, monde.execution, monde.config, nouveau)


def test_une_ecriture_tronquee_du_settings_ne_laisse_aucun_fichier_tronque(monde):
    profil = profil_de({".claude/settings.json": "{}"}, GROS)
    assert ecrire_borne(monde.execution, monde.config, profil) == 7
    assert not (monde.config / "settings.json").exists()
    assert list(monde.config.iterdir()) == []


def test_une_ecriture_tronquee_du_settings_conserve_l_ancien_intact(monde):
    ecrire_profil(monde.execution, monde.config, profil_de({}, '{"ancien": 1}\n'))
    profil = profil_de({".claude/settings.json": "{}"}, GROS)
    assert ecrire_borne(monde.execution, monde.config, profil) == 7
    assert (monde.config / "settings.json").read_text() == '{"ancien": 1}\n'
    assert [p.name for p in monde.config.iterdir()] == ["settings.json"]


def test_un_echec_d_ecriture_du_settings_se_repare_au_lancement_suivant(monde):
    nouveau = rendre_profil()
    profil = profil_de({".claude/settings.json": "{}"}, GROS)
    assert ecrire_borne(monde.execution, monde.config, profil) == 7
    monde.preparer_puis_liberer()
    exiger_propre(monde, monde.execution, monde.config, nouveau)


# --- verrou : vrais processus -------------------------------------------

DELAI = (
    10.0  # plafond d'une synchronisation, jamais une attente : les tubes reveillent.
)
VERROU = ".sophia-verrou"

TENIR = """
import sys
from pathlib import Path
from sophia.lanceur import LancementRefuse, prendre_verrou
try:
    fd = prendre_verrou(Path(sys.argv[1]))
except LancementRefuse:
    print("refuse", flush=True)
    sys.exit(3)
print("tenu", flush=True)
sys.stdin.read()
"""

COURIR = """
import sys
from pathlib import Path
from sophia.lanceur import LancementRefuse, prendre_verrou
print("pret", flush=True)
sys.stdin.readline()
try:
    fd = prendre_verrou(Path(sys.argv[1]))
except LancementRefuse:
    print("refuse", flush=True)
else:
    print("tenu", flush=True)
sys.stdin.read()
"""

# PATH vide et chemin absolu : rien d'autre que ce programme ne peut etre execute.
EXECUTER = """
import sys
from pathlib import Path
from sophia.lanceur import Lancement, executer, prendre_verrou
repertoire = Path(sys.argv[1])
fd = prendre_verrou(repertoire)
executer(
    Lancement(
        repertoire=repertoire,
        commande=(sys.executable, sys.argv[2], str(fd)),
        environnement={"PATH": ""},
        verrou=fd,
    )
)
"""

PROGRAMME_DE_TEST = """
import os, sys
etat = os.fstat(int(sys.argv[1]))
print(os.getcwd(), etat.st_dev, etat.st_ino, flush=True)
sys.stdin.read()
"""


class Enfant:
    def __init__(self, code, *args):
        self.proc = subprocess.Popen(
            [sys.executable, "-c", code, *map(str, args)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def ligne(self) -> str:
        prets, _, _ = select.select([self.proc.stdout], [], [], DELAI)
        assert prets, f"enfant muet apres {DELAI}s"
        texte = self.proc.stdout.readline().decode().strip()
        if not texte:
            self.proc.wait(DELAI)
            pytest.fail(f"enfant mort : {self.proc.stderr.read().decode()[-500:]}")
        return texte

    def dire(self, texte: str):
        self.proc.stdin.write(texte.encode())
        self.proc.stdin.flush()

    def finir(self) -> int:
        self.proc.stdin.close()
        return self.proc.wait(DELAI)

    def tuer(self) -> int:
        self.proc.kill()
        return self.proc.wait(DELAI)

    def nettoyer(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(DELAI)
        for flux in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            with contextlib.suppress(OSError):
                flux.close()


@pytest.fixture
def enfants():
    vivants = []

    def lancer(code, *args):
        vivants.append(Enfant(code, *args))
        return vivants[-1]

    yield lancer
    for enfant in vivants:
        enfant.nettoyer()


def descripteurs_ouverts() -> int:
    return len(os.listdir("/proc/self/fd"))


def tenir(enfants, execution) -> Enfant:
    enfant = enfants(TENIR, execution)
    assert enfant.ligne() == "tenu"
    return enfant


def exiger_libre(enfants, execution):
    """Un autre processus prend le verrou, puis le rend."""
    enfant = enfants(TENIR, execution)
    assert enfant.ligne() == "tenu"
    assert enfant.finir() == 0


def test_prendre_verrou_cree_le_repertoire_et_un_fichier_vide_prive(monde):
    fd = prendre_verrou(monde.execution)
    try:
        fichier = monde.execution / VERROU
        assert fichier.read_bytes() == b""
        assert fichier.stat().st_mode & 0o777 == 0o600
    finally:
        os.close(fd)


def test_une_seconde_prise_du_meme_processus_est_refusee_jusqu_a_la_fermeture(monde):
    fd = prendre_verrou(monde.execution)
    with pytest.raises(LancementRefuse):
        prendre_verrou(monde.execution)
    os.close(fd)
    os.close(prendre_verrou(monde.execution))


def test_le_lancement_reussi_garde_le_verrou_pris(monde):
    lancement = monde.preparer()
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert os.fstat(lancement.verrou).st_ino == (monde.execution / VERROU).stat().st_ino
    os.close(lancement.verrou)
    monde.preparer_puis_liberer()


def test_une_session_tenue_ailleurs_refuse_le_lancement_sans_ecriture(monde, enfants):
    monde.preparer_puis_liberer()
    perime = monde.execution / ".claude" / "agents" / "perime.md"
    perime.write_text("session en cours")
    enfant = tenir(enfants, monde.execution)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant
    assert enfant.finir() == 0


def test_une_session_tenue_ici_refuse_un_autre_processus(monde, enfants):
    lancement = monde.preparer()
    second = enfants(TENIR, monde.execution)
    assert second.ligne() == "refuse"
    assert second.proc.wait(DELAI) == 3
    os.close(lancement.verrou)
    exiger_libre(enfants, monde.execution)


@pytest.mark.parametrize("fin", ["normale", "tue"])
def test_la_fin_du_processus_tenant_rend_le_lancement_possible(monde, enfants, fin):
    enfant = tenir(enfants, monde.execution)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    enfant.tuer() if fin == "tue" else enfant.finir()
    monde.preparer_puis_liberer()
    assert (monde.execution / ".claude" / "settings.json").is_file()


def test_main_refuse_une_session_tenue_ailleurs(
    monde, enfants, faux_moteur, depot_et_home_factices, capsys
):
    enfant = tenir(enfants, monde.execution)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert err.startswith("sophia")
    assert "Traceback" not in err
    assert faux_moteur["exec"] == []
    assert not (monde.execution / ".claude").exists()
    assert enfant.finir() == 0


def test_le_verrou_traverse_un_vrai_exec_et_le_descripteur_est_herite(
    monde, enfants, tmp_path
):
    programme = tmp_path / "programme_de_test.py"
    programme.write_text(PROGRAMME_DE_TEST)
    enfant = enfants(EXECUTER, monde.execution, programme)

    repertoire, dev, ino = enfant.ligne().split()

    fichier = (monde.execution / VERROU).stat()
    assert Path(repertoire) == monde.execution
    assert (int(dev), int(ino)) == (fichier.st_dev, fichier.st_ino)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant
    assert enfant.finir() == 0
    monde.preparer_puis_liberer()


def test_un_seul_processus_gagne_la_prise_simultanee(monde, enfants):
    """Le repertoire n'existe pas : creation et prise se disputent aussi."""
    coureurs = [enfants(COURIR, monde.execution) for _ in range(8)]
    for coureur in coureurs:
        assert coureur.ligne() == "pret"
    for coureur in coureurs:
        coureur.dire("go\n")
    resultats = sorted(coureur.ligne() for coureur in coureurs)
    assert resultats == ["refuse"] * 7 + ["tenu"]


def poser_verrou_invalide(monde, forme) -> Path:
    fichier = monde.execution / VERROU
    monde.execution.mkdir()
    if forme == "non_vide":
        fichier.write_text("precieux")
    elif forme == "repertoire":
        fichier.mkdir()
    elif forme == "lien":
        (monde.racine / "cible").write_text("")
        fichier.symlink_to(monde.racine / "cible")
    elif forme == "lien_casse":
        fichier.symlink_to(monde.racine / "cible")
    return fichier


@pytest.mark.parametrize("forme", ["non_vide", "repertoire", "lien", "lien_casse"])
def test_un_verrou_invalide_est_refuse_sans_rien_toucher(monde, forme):
    poser_verrou_invalide(monde, forme)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        prendre_verrou(monde.execution)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant


def test_un_verrou_fifo_est_refuse_sans_bloquer(monde, enfants):
    """Dans un enfant : un `open` bloquant gelerait la suite au lieu de la faire echouer."""
    monde.execution.mkdir()
    os.mkfifo(monde.execution / VERROU)
    enfant = enfants(TENIR, monde.execution)
    assert enfant.ligne() == "refuse"
    assert enfant.proc.wait(DELAI) == 3


def panne_d_ecriture(monde, monkeypatch):
    def crochet(evenement, args):
        if evenement == "os.rename":
            raise OSError(errno.EIO, "panne injectee")

    return injection(crochet), (OSError,)


def panne_de_refus(monde, monkeypatch):
    def refus(*a):
        raise LancementRefuse("refus injecte")

    monkeypatch.setattr(lanceur, "ecrire_profil", refus)
    return contextlib.nullcontext(), (LancementRefuse,)


@pytest.mark.parametrize("panne", [panne_d_ecriture, panne_de_refus])
def test_le_verrou_est_libere_si_ecrire_profil_echoue(
    monde, enfants, monkeypatch, panne
):
    ouverts = descripteurs_ouverts()
    contexte, attendues = panne(monde, monkeypatch)
    with contexte, pytest.raises(attendues):
        monde.preparer()
    assert descripteurs_ouverts() == ouverts
    exiger_libre(enfants, monde.execution)


def echec_os(*a):
    raise OSError(errno.ENOENT, "panne injectee")


@pytest.mark.parametrize("appel", ["chdir", "execvpe"])
def test_le_verrou_est_ferme_si_exec_n_a_pas_lieu(monde, enfants, monkeypatch, appel):
    lancement = monde.preparer()
    monkeypatch.setattr(os, "chdir", (lambda p: None))
    monkeypatch.setattr(os, "execvpe", echec_os)
    monkeypatch.setattr(os, appel, echec_os)
    with pytest.raises(OSError):
        executer(lancement)
    exiger_libre(enfants, monde.execution)


def test_main_ne_fuit_pas_le_verrou_si_exec_echoue(
    monde, enfants, monkeypatch, depot_et_home_factices, capsys
):
    monkeypatch.setattr(os, "chdir", (lambda p: None))
    monkeypatch.setattr(os, "execvpe", echec_os)
    ouverts = descripteurs_ouverts()
    assert main(arguments(monde)) == 1
    assert descripteurs_ouverts() == ouverts
    exiger_libre(enfants, monde.execution)


# --- constat 1 : etat historique et serveurs par projet -----------------


@pytest.mark.parametrize(
    "contenu",
    [b" ", b"{}", b'{"mcpServers": {"x": {}}}', b"TEMOIN pas du json"],
    ids=["blanc", "objet_vide", "mcp", "non_json"],
)
def test_un_config_json_non_vide_est_refuse(monde, config_existant, contenu):
    (monde.config / ".config.json").write_bytes(contenu)
    with pytest.raises(LancementRefuse) as erreur:
        verifier_config(monde, monde.config)
    assert "TEMOIN" not in str(erreur.value)


def test_un_config_json_vide_est_refuse_sans_rien_ecrire(monde, config_existant):
    historique = monde.config / ".config.json"
    historique.write_bytes(b"")
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.srv) == avant
    assert historique.read_bytes() == b""


@pytest.mark.parametrize(
    "forme", ["repertoire", "lien_casse", "lien_non_vide", "lien_vers_vide"]
)
def test_un_config_json_autre_qu_un_fichier_regulier_est_refuse(
    monde, config_existant, forme
):
    historique = monde.config / ".config.json"
    if forme == "repertoire":
        historique.mkdir()
    elif forme == "lien_casse":
        historique.symlink_to(monde.racine / "rien")
    else:
        cible = monde.racine / "ailleurs.json"
        cible.write_text(
            "" if forme == "lien_vers_vide" else '{"mcpServers": {"x": {}}}'
        )
        historique.symlink_to(cible)
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.srv) == avant


def test_un_config_json_refuse_le_lancement_sans_rien_ecrire(monde, config_existant):
    (monde.config / ".config.json").write_text('{"mcpServers": {"x": {}}}')
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.srv) == avant


@pytest.mark.parametrize(
    "contenu",
    [
        '{"projects": {"/p": {"mcpServers": {"x": {}}}}}',
        '{"projects": {"/sain": {}, "/p": {"mcpServers": {"x": {}}}}}',
        '{"projects": {"/p": {"mcpServers": {"x": {}}}, "/sain": {}}}',
    ],
    ids=["seul", "second", "premier"],
)
def test_des_serveurs_sous_un_projet_sont_refuses(monde, config_existant, contenu):
    (monde.config / ".claude.json").write_text(contenu)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


@pytest.mark.parametrize(
    "contenu",
    [
        '{"projects": {}}',
        '{"projects": {"/p": {}}}',
        '{"projects": {"/p": {"autre": 1}}}',
        '{"projects": {"/p": {"mcpServers": {}}}}',
    ],
)
def test_un_projet_sans_serveur_est_accepte(monde, config_existant, contenu):
    (monde.config / ".claude.json").write_text(contenu)
    assert verifier_config(monde, monde.config) == monde.config


@pytest.mark.parametrize(
    "contenu",
    [
        '{"projects": []}',
        '{"projects": null}',
        '{"projects": 0}',
        '{"projects": ""}',
        '{"projects": ["TEMOIN"]}',
        '{"projects": "TEMOIN"}',
        '{"projects": {"/p": null}}',
        '{"projects": {"/p": ["TEMOIN"]}}',
    ],
)
def test_des_projets_mal_formes_sont_refuses(monde, config_existant, contenu):
    (monde.config / ".claude.json").write_text(contenu)
    with pytest.raises(LancementRefuse) as erreur:
        verifier_config(monde, monde.config)
    assert "TEMOIN" not in str(erreur.value)


# --- constat 2 : racine fermee ------------------------------------------


def poser_intrus(monde, nom, forme):
    intrus = monde.execution / nom
    if forme == "fichier":
        intrus.write_text("x")
    elif forme == "repertoire":
        intrus.mkdir()
    else:
        monde.config.mkdir(exist_ok=True)
        intrus.symlink_to(monde.config)


@pytest.mark.parametrize(
    "nom",
    [
        ".env",
        "bunfig.toml",
        "secret.txt",
        "fuite",
        "claude",
        ".profil-x",
        ".profil-",
        ".profil-construction2",
        ".profil-ancien.bak",
        ".claude2",
        "Boite_entree",
    ],
)
@pytest.mark.parametrize("forme", ["fichier", "repertoire", "lien"])
def test_un_nom_hors_de_la_racine_fermee_est_refuse_sans_rien_ecrire(monde, nom, forme):
    monde.execution.mkdir()
    poser_intrus(monde, nom, forme)
    avant = monde.arbre(monde.execution, monde.config)
    with pytest.raises(LancementRefuse):
        monde.verifier()
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.execution, monde.config) == avant


@pytest.mark.parametrize("nom", [".profil-construction", ".profil-ancien"])
@pytest.mark.parametrize(
    "forme", ["repertoire", "fichier", "lien_dehors", "lien_casse"]
)
def test_un_reste_de_profil_est_accepte_puis_retire(monde, nom, forme):
    dehors = monde.racine / "dehors"
    dehors.mkdir()
    (dehors / "precieux").write_text("precieux")
    monde.execution.mkdir()
    reste = monde.execution / nom
    if forme == "repertoire":
        reste.mkdir()
        (reste / "ancien.md").write_text("reste")
    elif forme == "fichier":
        reste.write_text("reste")
    elif forme == "lien_dehors":
        reste.symlink_to(dehors)
    else:
        reste.symlink_to(monde.racine / "rien")

    assert monde.verifier() == monde.execution
    monde.preparer_puis_liberer()

    assert {p.name for p in monde.execution.iterdir()} == {
        ".claude",
        "boite_entree",
        ".sophia-verrou",
    }
    assert (dehors / "precieux").read_text() == "precieux"


# --- constat 3 : droits -------------------------------------------------


def mode(chemin: Path) -> int:
    return stat.S_IMODE(os.lstat(chemin).st_mode)


def preexistant(chemin: Path, droits: int) -> Path:
    chemin.mkdir()
    chemin.chmod(droits)
    return chemin


def test_sous_umask_022_tout_ce_qui_est_cree_est_prive(monde):
    assert os.umask(0o022) == 0o022
    monde.preparer()
    vus = 0
    for racine in (monde.execution, monde.config):
        for chemin in (racine, *racine.rglob("*")):
            vus += 1
            attendu = 0o700 if chemin.is_dir() else 0o600
            assert mode(chemin) == attendu, chemin
    assert vus >= 10  # les deux racines, .claude, agents, les cinq agents, reglages


def test_sous_umask_022_le_verrou_seul_cree_un_repertoire_prive(monde):
    os.close(prendre_verrou(monde.execution))
    assert mode(monde.execution) == 0o700
    assert mode(monde.execution / VERROU) == 0o600


def test_sous_umask_022_les_parents_crees_sont_prives_aussi(monde):
    execution = monde.srv / "a" / "b" / "run"
    config = monde.srv / "c" / "d" / "config"
    monde.preparer_puis_liberer(execution=execution, config=config)
    for chemin in (execution.parent, execution.parent.parent):
        assert mode(chemin) == 0o700, chemin
    for chemin in (config.parent, config.parent.parent):
        assert mode(chemin) == 0o700, chemin


def test_un_settings_preexistant_identique_redevient_prive(monde):
    preexistant(monde.config, 0o700)
    reglage = monde.config / "settings.json"
    reglage.write_text(rendre_profil().settings_utilisateur)
    reglage.chmod(0o644)
    monde.preparer_puis_liberer()
    assert mode(reglage) == 0o600


@pytest.mark.parametrize("droits", [0o720, 0o702, 0o722, 0o770, 0o777], ids=oct)
def test_une_execution_inscriptible_par_un_tiers_est_refusee(monde, droits):
    preexistant(monde.execution, droits)
    avant = monde.arbre(monde.execution, monde.config)
    with pytest.raises(LancementRefuse):
        monde.verifier()
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.execution, monde.config) == avant
    assert mode(monde.execution) == droits


@pytest.mark.parametrize("droits", [0o720, 0o702, 0o722, 0o770, 0o777], ids=oct)
def test_un_config_dir_inscriptible_par_un_tiers_est_refuse(monde, droits):
    preexistant(monde.config, droits)
    avant = monde.arbre(monde.execution, monde.config)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.execution, monde.config) == avant
    assert mode(monde.config) == droits


@pytest.mark.parametrize("droits", [0o755, 0o750, 0o740, 0o705, 0o704, 0o700], ids=oct)
def test_la_lecture_tierce_est_acceptee_puis_corrigee_en_0700(monde, droits):
    preexistant(monde.execution, droits)
    preexistant(monde.config, droits)
    assert monde.verifier() == monde.execution
    assert verifier_config(monde, monde.config) == monde.config
    assert mode(monde.execution) == mode(monde.config) == droits
    monde.preparer_puis_liberer()
    assert mode(monde.execution) == mode(monde.config) == 0o700


def test_la_lecture_tierce_n_est_corrigee_que_sous_le_verrou(monde, enfants):
    preexistant(monde.execution, 0o755)
    preexistant(monde.config, 0o755)
    enfant = tenir(enfants, monde.execution)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert mode(monde.execution) == mode(monde.config) == 0o755
    assert enfant.finir() == 0
    monde.preparer_puis_liberer()
    assert mode(monde.execution) == mode(monde.config) == 0o700


def test_une_boite_d_entree_preexistante_garde_son_mode(monde):
    monde.execution.mkdir()
    boite = preexistant(monde.execution / "boite_entree", 0o750)
    monde.preparer_puis_liberer()
    assert mode(boite) == 0o750


# --- constat 7 : fichiers lus, reguliers et bornes ----------------------

LIMITE_LUE = 16 * 2**20
DELAI_COURT = 5.0

VERIFIER_CONFIG = """
import sys
from pathlib import Path
from sophia.lanceur import LancementRefuse, verifier_config_dir
config, execution, depot = map(Path, sys.argv[1:4])
try:
    verifier_config_dir(config, execution=execution, depot=depot, settings="{}")
except LancementRefuse:
    print("refuse", flush=True)
else:
    print("accepte", flush=True)
"""

# Sous cette limite, lire le fichier de 15 Mio ne peut pas reussir.
MEMOIRE_BORNEE = """
import resource
import sys
from pathlib import Path
from sophia import lanceur
execution, config, depot, home = sys.argv[1:5]
lanceur._depot = lambda: Path(depot)
lanceur._home = lambda: Path(home)
with open("/proc/self/statm") as statm:
    utilise = int(statm.read().split()[0]) * resource.getpagesize()
limite = utilise + 8 * 2**20
resource.setrlimit(resource.RLIMIT_AS, (limite, limite))
sys.exit(
    lanceur.main(["--repertoire-execution", execution, "--config-dir", config])
)
"""


def exiger_refus_sans_blocage(monde, enfants):
    enfant = enfants(VERIFIER_CONFIG, monde.config, monde.execution, monde.depot)
    assert enfant.ligne() == "refuse"
    assert enfant.proc.wait(DELAI) == 0


@pytest.mark.parametrize("nom", [".claude.json", "settings.json", ".config.json"])
def test_un_fifo_est_refuse_sans_bloquer(monde, config_existant, enfants, nom):
    os.mkfifo(monde.config / nom)
    exiger_refus_sans_blocage(monde, enfants)


@pytest.mark.parametrize("nom", [".claude.json", "settings.json", ".config.json"])
def test_un_lien_vers_dev_zero_est_refuse_sans_bloquer(
    monde, config_existant, enfants, nom
):
    (monde.config / nom).symlink_to("/dev/zero")
    exiger_refus_sans_blocage(monde, enfants)


def test_le_banc_sans_blocage_accepte_un_config_dir_sain(
    monde, config_existant, enfants
):
    enfant = enfants(VERIFIER_CONFIG, monde.config, monde.execution, monde.depot)
    assert enfant.ligne() == "accepte"


def test_un_claude_json_a_la_taille_maximale_est_accepte(monde, config_existant):
    assert lanceur.TAILLE_MAX_LUE == LIMITE_LUE
    (monde.config / ".claude.json").write_bytes(b"{}" + b" " * (LIMITE_LUE - 2))
    assert verifier_config(monde, monde.config) == monde.config


def test_un_claude_json_trop_gros_est_refuse_meme_valide(monde, config_existant):
    (monde.config / ".claude.json").write_bytes(b"{}" + b" " * (LIMITE_LUE - 1))
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_settings_trop_gros_est_refuse(monde, config_existant):
    reglage = monde.config / "settings.json"
    reglage.write_bytes(b"{}" + b" " * (LIMITE_LUE - 1))
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)
    assert reglage.stat().st_size == LIMITE_LUE + 1


def test_un_lien_vers_un_etat_regulier_reste_suivi(monde, config_existant):
    sain = monde.racine / "sain.json"
    sain.write_text("{}")
    lien = monde.config / ".claude.json"
    lien.symlink_to(sain)
    assert verifier_config(monde, monde.config) == monde.config
    sain.write_text('{"mcpServers": {"x": {}}}')
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_settings_en_crlf_est_refuse(monde, config_existant):
    attendu = rendre_profil().settings_utilisateur
    crlf = attendu.replace("\n", "\r\n").encode()
    assert crlf != attendu.encode()
    (monde.config / "settings.json").write_bytes(crlf)
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config, settings=attendu)


def test_le_manque_de_memoire_rend_1_sans_trace(monde, config_existant):
    (monde.config / ".claude.json").write_bytes(b"{}" + b" " * (15 * 2**20))
    sortie = subprocess.run(
        [
            sys.executable,
            "-c",
            MEMOIRE_BORNEE,
            monde.execution,
            monde.config,
            monde.depot,
            monde.home,
        ],
        env={**os.environ, "PATH": monde.base["PATH"]},
        check=False,
        capture_output=True,
        text=True,
        timeout=DELAI_COURT,
    )
    assert sortie.returncode == 1, sortie.stderr
    assert sortie.stderr.startswith("sophia : ")
    assert "Traceback" not in sortie.stderr
    assert not monde.execution.exists()


def test_main_rend_1_sur_memory_error_sans_trace(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, capsys
):
    def panne(*a, **kw):
        raise MemoryError

    monkeypatch.setattr(lanceur, "preparer_lancement", panne)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert err.startswith("sophia : ")
    assert err.strip() != "sophia :"
    assert faux_moteur["exec"] == []


# --- constat 8 : prompts ------------------------------------------------

LANCER_MAIN = """
import sys
from sophia.lanceur import main
sys.exit(main(["--repertoire-execution", sys.argv[2], "--config-dir", sys.argv[3]]))
"""

MOTEUR_TEMOIN = '#!/bin/sh\necho moteur\necho execute > "$SOPHIA_TEMOIN"\n'
MOTEUR_MUET = "#!/bin/sh\necho moteur\n"


def casser_prompt(copie, nom, panne):
    fichier = copie.prompts / nom
    if panne == "absent":
        fichier.unlink()
    elif panne == "latin1":
        fichier.write_bytes("é".encode("latin-1"))
    else:
        fichier.write_text("<!-- jamais ferme\nJe prefere le vrai.\n")


def banc_moteur(racine: Path, contenu=MOTEUR_MUET) -> Path:
    outils = racine / "outils"
    outils.mkdir()
    moteur = outils / "claude"
    moteur.write_text(contenu)
    moteur.chmod(0o755)
    return outils


def test_main_sur_la_copie_intacte_va_jusqu_au_moteur_ecrit_par_le_banc(
    copie, tmp_path
):
    outils = banc_moteur(tmp_path)
    sortie = copie.lancer(
        LANCER_MAIN, tmp_path / "run", tmp_path / "cfg", chemin=str(outils)
    )
    assert (sortie.returncode, sortie.stdout) == (0, "moteur\n"), sortie.stderr


@pytest.mark.parametrize(
    "nom,panne",
    [
        ("valeurs_et_style.md", "absent"),
        ("valeurs_et_style.md", "latin1"),
        ("valeurs_et_style.md", "non_ferme"),
        ("sophia.md", "absent"),
        ("sophia.md", "latin1"),
        ("lecteur.md", "absent"),
        ("lecteur.md", "latin1"),
    ],
)
def test_un_prompt_casse_sort_proprement_de_main(copie, tmp_path, nom, panne):
    outils = banc_moteur(tmp_path)
    casser_prompt(copie, nom, panne)
    sortie = copie.lancer(
        LANCER_MAIN, tmp_path / "run", tmp_path / "cfg", chemin=str(outils)
    )
    assert sortie.returncode == 1, sortie.stderr
    assert sortie.stderr.startswith("sophia : ")
    assert "Traceback" not in sortie.stderr
    assert sortie.stdout == ""
    assert not (tmp_path / "run").exists()
    assert not (tmp_path / "cfg").exists()


@pytest.mark.parametrize(
    "nom,panne",
    [
        ("valeurs_et_style.md", "absent"),
        ("valeurs_et_style.md", "latin1"),
        ("sophia.md", "absent"),
        ("lecteur.md", "latin1"),
    ],
)
def test_importer_le_lanceur_ne_lit_aucun_prompt(copie, nom, panne):
    casser_prompt(copie, nom, panne)
    sortie = copie.lancer("import sophia.lanceur\nprint('importe')")
    assert (sortie.returncode, sortie.stdout) == (0, "importe\n"), sortie.stderr


# --- constat 9 : moteur resolu en absolu --------------------------------


@pytest.mark.parametrize(
    "gabarit",
    [
        "",
        ":",
        ":{outils}",
        "{outils}:",
        "{outils}::/nonexistent",
        ".",
        "./bin",
        "bin:{outils}",
        "{outils}:bin",
        "{outils}:.",
    ],
)
def test_un_path_a_entree_vide_ou_relative_est_refuse(monde, gabarit):
    with pytest.raises(LancementRefuse):
        construire_commande({"PATH": gabarit.format(outils=monde.outils)})


def test_un_path_absent_est_refuse(monde):
    with pytest.raises(LancementRefuse):
        construire_commande({"HOME": "/home/quelquun"})


def test_le_moteur_est_trouve_dans_une_entree_absolue_suivante(monde):
    vide = monde.racine / "vide"
    vide.mkdir()
    chemin = f"{vide}:/nonexistent:{monde.outils}"
    assert construire_commande({"PATH": chemin}) == (str(monde.moteur),)


def test_le_premier_moteur_du_path_gagne(monde):
    autre = monde.racine / "autre"
    autre.mkdir()
    moteur = autre / "claude"
    moteur.write_text(FAUX_MOTEUR)
    moteur.chmod(0o755)
    chemin = f"{autre}:{monde.outils}"
    assert construire_commande({"PATH": chemin}) == (str(moteur),)


@pytest.mark.parametrize("forme", ["absent", "non_executable", "repertoire"])
def test_un_moteur_introuvable_est_refuse_sans_rien_ecrire(monde, forme):
    monde.moteur.unlink()
    if forme == "non_executable":
        monde.moteur.write_text(FAUX_MOTEUR)
        monde.moteur.chmod(0o644)
    elif forme == "repertoire":
        monde.moteur.mkdir()
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        construire_commande(monde.base)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.srv) == avant


def test_un_path_relatif_refuse_le_lancement_sans_rien_ecrire(monde):
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        monde.preparer(base={**monde.base, "PATH": f":{monde.outils}"})
    assert monde.arbre(monde.srv) == avant


def exiger_jamais_execute(sortie, temoin: Path):
    assert sortie.returncode == 1, sortie.stderr
    assert sortie.stderr.startswith("sophia : ")
    assert "Traceback" not in sortie.stderr
    assert sortie.stdout == ""
    assert not temoin.exists()


def faux_moteur_ici(repertoire: Path, temoin: Path):
    moteur = repertoire / "claude"
    moteur.write_text(f"#!/bin/sh\necho moteur\necho execute > {temoin}\n")
    moteur.chmod(0o755)


def test_un_path_a_entree_vide_n_execute_pas_le_faux_moteur_de_l_execution(
    copie, tmp_path
):
    """L'entree vide vise le repertoire courant, l'execution une fois `chdir` fait."""
    execution = tmp_path / "run"
    execution.mkdir()
    temoin = tmp_path / "temoin"
    faux_moteur_ici(execution, temoin)
    sortie = copie.lancer(
        LANCER_MAIN, execution, tmp_path / "cfg", chemin=":/nonexistent"
    )
    exiger_jamais_execute(sortie, temoin)


def test_un_path_relatif_n_execute_pas_le_faux_moteur_de_la_boite(copie, tmp_path):
    """La boite d'entree est sous la racine fermee : seul le refus du PATH l'arrete."""
    execution = tmp_path / "run"
    boite = execution / "boite_entree"
    boite.mkdir(parents=True)
    temoin = tmp_path / "temoin"
    faux_moteur_ici(boite, temoin)
    sortie = copie.lancer(
        LANCER_MAIN, execution, tmp_path / "cfg", chemin="boite_entree"
    )
    exiger_jamais_execute(sortie, temoin)
    assert (boite / "claude").exists()


def test_le_moteur_absolu_gagne_sur_le_faux_de_la_boite(copie, tmp_path):
    execution = tmp_path / "run"
    boite = execution / "boite_entree"
    boite.mkdir(parents=True)
    temoin = tmp_path / "temoin"
    faux_moteur_ici(boite, temoin)
    outils = banc_moteur(tmp_path)
    sortie = copie.lancer(LANCER_MAIN, execution, tmp_path / "cfg", chemin=str(outils))
    assert (sortie.returncode, sortie.stdout) == (0, "moteur\n"), sortie.stderr
    assert not temoin.exists()


# --- constat 10 : echange entre verification et verrou ------------------

# Le tube arrete l'enfant au point voulu : le parent echange, puis le libere.
ECHANGE = """
import os
import sys
from pathlib import Path
from sophia import lanceur

execution, config, depot, home, moment, chemin = sys.argv[1:7]
reel = lanceur.prendre_verrou


def attendre():
    print("arrete", flush=True)
    sys.stdin.readline()


def prendre(repertoire):
    if moment == "avant":
        attendre()
    verrou = reel(repertoire)
    if moment == "apres":
        attendre()
    return verrou


lanceur.prendre_verrou = prendre
try:
    lancement = lanceur.preparer_lancement(
        Path(execution),
        Path(config),
        depot=Path(depot),
        home=Path(home),
        base={"PATH": chemin},
    )
except lanceur.LancementRefuse:
    print("refuse", len(os.listdir("/proc/self/fd")), flush=True)
else:
    os.close(lancement.verrou)
    print("accepte", len(os.listdir("/proc/self/fd")), flush=True)
"""


def lancer_echange(monde, enfants, moment) -> Enfant:
    enfant = enfants(
        ECHANGE,
        monde.execution,
        monde.config,
        monde.depot,
        monde.home,
        moment,
        monde.base["PATH"],
    )
    assert enfant.ligne() == "arrete"
    return enfant


def poser_victime(monde) -> tuple[Path, dict]:
    victime = monde.srv / "victime"
    (victime / ".claude").mkdir(parents=True)
    (victime / ".claude" / "precieux").write_text("precieux")
    return victime, monde.arbre(victime)


def exiger_victime_intacte(monde, victime, avant):
    apres = monde.arbre(victime)
    assert apres.pop(str(victime / VERROU), b"") == b""
    assert apres == avant
    assert (victime / ".claude" / "precieux").read_text() == "precieux"


def echanger_contre_lien(monde, victime):
    monde.execution.rename(monde.srv / "run-ancien")
    monde.execution.symlink_to(victime)


def test_sans_echange_le_banc_d_echange_accepte(monde, enfants):
    for moment in ("avant", "apres"):
        enfant = lancer_echange(monde, enfants, moment)
        enfant.dire("suite\n")
        assert enfant.ligne().split()[0] == "accepte"
        assert enfant.finir() == 0


@pytest.mark.parametrize("moment", ["avant", "apres"])
def test_un_echange_de_chemin_est_refuse_et_la_victime_intacte(monde, enfants, moment):
    monde.preparer_puis_liberer()
    victime, avant = poser_victime(monde)
    enfant = lancer_echange(monde, enfants, moment)
    echanger_contre_lien(monde, victime)
    enfant.dire("suite\n")
    assert enfant.ligne().split()[0] == "refuse"
    assert enfant.finir() == 0
    exiger_victime_intacte(monde, victime, avant)


def test_un_verrou_remplace_apres_la_prise_est_refuse(monde, enfants):
    """Meme chemin, autre fichier : seul l'examen du fichier verrouille le voit."""
    monde.preparer_puis_liberer()
    (monde.execution / ".claude" / "agents" / "perime.md").write_text("session")
    enfant = lancer_echange(monde, enfants, "apres")
    verrou = monde.execution / VERROU
    verrou.unlink()
    verrou.write_bytes(b"")
    avant = monde.arbre(monde.execution)
    enfant.dire("suite\n")
    assert enfant.ligne().split()[0] == "refuse"
    assert enfant.finir() == 0
    assert monde.arbre(monde.execution) == avant
    exiger_libre(enfants, monde.execution)


def test_le_refus_apres_echange_ne_laisse_aucun_descripteur(monde, enfants):
    monde.preparer_puis_liberer()
    temoin = lancer_echange(monde, enfants, "apres")
    temoin.dire("suite\n")
    ouverts_sur_succes = int(temoin.ligne().split()[1])
    assert temoin.finir() == 0

    enfant = lancer_echange(monde, enfants, "apres")
    verrou = monde.execution / VERROU
    verrou.unlink()
    verrou.write_bytes(b"")
    enfant.dire("suite\n")
    verdict, ouverts = enfant.ligne().split()
    assert verdict == "refuse"
    assert int(ouverts) == ouverts_sur_succes
    assert enfant.finir() == 0


@pytest.mark.parametrize(
    "piege",
    ["marqueur", "intrus", "ecriture_tierce", "mcp", "settings", "etat_historique"],
)
@pytest.mark.parametrize("moment", ["avant", "apres"])
def test_ce_qui_change_avant_la_revalidation_est_refuse(monde, enfants, moment, piege):
    monde.preparer_puis_liberer()
    enfant = lancer_echange(monde, enfants, moment)
    if piege == "marqueur":
        (monde.execution / ".mcp.json").write_text("{}")
    elif piege == "intrus":
        (monde.execution / ".env").write_text("x")
    elif piege == "ecriture_tierce":
        monde.execution.chmod(0o770)
    elif piege == "mcp":
        (monde.config / ".claude.json").write_text('{"mcpServers": {"x": {}}}')
    elif piege == "settings":
        (monde.config / "settings.json").write_text("{}")
    else:
        (monde.config / ".config.json").write_text("{}")
    perime = monde.execution / ".claude" / "agents" / "perime.md"
    perime.write_text("rien ne doit etre ecrit")
    enfant.dire("suite\n")
    assert enfant.ligne().split()[0] == "refuse"
    assert enfant.finir() == 0
    assert perime.read_text() == "rien ne doit etre ecrit"


# --- correctifs apres passe 2 : env, _creer_prive, main --------------------


@pytest.mark.parametrize("contenu", ["{}", '{"env": {}}'], ids=["absent", "objet_vide"])
def test_un_claude_json_sans_env_ou_avec_env_vide_est_accepte(
    monde, config_existant, contenu
):
    (config_existant / ".claude.json").write_text(contenu)
    assert verifier_config(monde, config_existant) == monde.config


@pytest.mark.parametrize(
    "contenu",
    [
        '{"env": {"TEMOIN_CLE": "TEMOIN_VALEUR"}}',
        '{"env": {"TEMOIN_CLE": ""}}',
        '{"env": null}',
        '{"env": ["TEMOIN_VALEUR"]}',
        '{"env": "TEMOIN_VALEUR"}',
        '{"env": 0}',
        '{"env": 7}',
        '{"env": false}',
    ],
    ids=["objet", "valeur_vide", "null", "liste", "chaine", "zero", "nombre", "faux"],
)
def test_un_claude_json_avec_env_non_vide_ou_non_objet_est_refuse_sans_les_valeurs(
    monde, config_existant, contenu
):
    (config_existant / ".claude.json").write_text(contenu)
    with pytest.raises(LancementRefuse) as erreur:
        verifier_config(monde, config_existant)
    assert "TEMOIN" not in str(erreur.value)


def test_limite_connue_un_env_par_projet_n_est_pas_controle(monde, config_existant):
    """Limite figee, pas un souhait : seul `env` de premier niveau est controle."""
    (config_existant / ".claude.json").write_text(
        '{"projects": {"/p": {"env": {"X": "1"}}}}'
    )
    assert verifier_config(monde, config_existant) == monde.config


class Boucle(Exception):
    pass


@contextlib.contextmanager
def delai(secondes=20):
    def declencher(*_):
        raise Boucle("pas termine dans le delai")

    ancien = signal.signal(signal.SIGALRM, declencher)
    signal.alarm(secondes)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, ancien)


def test_creer_prive_cree_1500_niveaux_en_0700(monde):
    cible = monde.racine / "profond"
    niveaux = [cible]
    for _ in range(1500):
        niveaux.append(niveaux[-1] / "a")
    try:
        with delai():
            lanceur._creer_prive(niveaux[-1])
        assert all(stat.S_IMODE(n.lstat().st_mode) == 0o700 for n in niveaux)
    finally:
        subprocess.run(["rm", "-rf", str(cible)], check=False)


@pytest.mark.parametrize("relatif", ["sophia_banc_absent", "a/b"])
def test_creer_prive_refuse_sous_proc_avec_message_et_sans_boucle(relatif):
    with delai(), pytest.raises(LancementRefuse) as erreur:
        lanceur._creer_prive(Path("/proc") / relatif)
    assert str(erreur.value)
    assert not Path("/proc", relatif.split("/")[0]).exists()


def test_main_traite_une_recursion_trop_profonde_comme_un_refus(
    monde, monkeypatch, capsys, depot_et_home_factices
):
    def profond(*a, **k):
        raise RecursionError

    monkeypatch.setattr(lanceur, "preparer_lancement", profond)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert err.startswith("sophia :")
    assert "Traceback" not in err
