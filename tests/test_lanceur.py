"""Lanceur : refus du contrat, regeneration, environnement, execution.

Tout se passe sous `tmp_path` avec un depot et un home factices. N'appelle jamais
le vrai `claude` : le PATH donne au lanceur ne contient que le faux, ecrit par le banc.
`os.fchdir` et `os.execvpe` sont remplaces, sauf les vrais `exec` de bout en bout, qui
ne visent que des programmes ecrits par le banc, sous un PATH sans entree reelle.
"""

# Instantanes de descripteurs : `gc.collect()` avant l'instantane `avant`, et lui
# seul. Un objet d'un banc anterieur tenu par un cycle (trace d'exception,
# monkeypatch) ferme son fd quand passe le ramasse-miettes : s'il passe entre
# `avant` et `apres`, le banc voit fermer un fd qui n'est pas le sien (vu en CI,
# tests/test_resumer.py). Pas avant `apres` : ce serait fermer sans le voir un fd
# que le code sous test laisserait dans un cycle.

import contextlib
import dataclasses
import errno
import fcntl
import gc
import hashlib
import json
import math
import os
import pwd
import re
import resource
import select
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import types
from pathlib import Path

import pytest
from conftest import creer_journal_prive

from sophia import crochet_claude_code as cc
from sophia import lanceur
from sophia.agents import AGENT_PRINCIPAL, DefinitionInvalide, RegleDeDeuxViolee
from sophia.journal import (
    CLES,
    JournalIndisponible,
    lire_attributs_fd,
    sessions_sous_memoire,
    verifier_chaine,
)
from sophia.lanceur import (
    CONTENU_EXECUTION_LECTEUR,
    CONTENU_EXECUTION_SOPHIA,
    FS_APPEND_FL,
    FS_IOC_GETFLAGS,
    PREFIXE_SETTINGS,
    Balayage,
    LancementRefuse,
    RepertoireRemplace,
    VerrouTenu,
    avertir_balayage,
    balayer_settings_orphelins,
    commande_crochet,
    construire_commande,
    construire_environnement,
    ecrire_profil,
    executer,
    exiger_journal_protege,
    lire_attributs_fs,
    main,
    prendre_verrou,
    preparer_lancement,
    remettre_settings,
    verifier_config_dir,
    verifier_journal,
    verifier_repertoire_execution,
    verifier_version_moteur,
    verrouiller_config_dir,
)
from sophia.rendu_claude_code import ProfilRendu, rendre_settings_utilisateur
from sophia.rendu_claude_code import rendre_profil as rendre_profil_pour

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
# Repond a --version (le lanceur l'interroge sous le verrou) puis, pour toute autre
# invocation, sort en 99 : ce qui prouvait le banc reste identique.
VERSION_VALIDE = "2.1.322 (Claude Code)"
FAUX_MOTEUR = f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "{VERSION_VALIDE}"; exit 0; fi\nexit 99\n'


def rendre_profil(
    agents=None,
    *,
    principal=AGENT_PRINCIPAL,
    execution=Path("/srv/sophia/run"),
    journal=Path("/srv/sophia/journal"),
    sorties=Path("/srv/sophia/sorties"),
):
    """Le profil que rendrait le lanceur (celui de Sophia seul, SL2a), avec les
    chemins donnes. Sans chemins, des chemins fixes : suffit a un banc qui ne compare
    pas avec ce qui est ecrit."""
    return rendre_profil_pour(
        agents,
        principal=principal,
        commande_crochet=commande_crochet(),
        execution=execution,
        journal=journal,
        sorties=sorties if principal == "sophia" else None,
    )


# Le banc ne peut pas obtenir ce que le lanceur exige du poste reel : un journal en
# ajout seul (chattr +a, root) dans un parent qui n'est pas au compte (tmp_path
# appartient toujours au compte du banc). Les deux lecteurs s'injectent : la fausse
# protection remplace ceux par defaut (attribut present, parent « a root ») et laisse
# passer ceux qu'un banc donne. Les bancs des lecteurs reels sont dans « H1 » et « T6 ».
# M-b1 : la ligne `ouverture` relit l'attribut sur le descripteur ouvert ; meme
# remplacement, autour du vrai `journal.ecrire`, qui ecrit pour de bon.
PROTECTION_FACTICE = """
from sophia import lanceur as _lanceur
_protege = _lanceur.exiger_journal_protege
_lanceur.exiger_journal_protege = lambda j, **k: _protege(
    j,
    lire_attributs=(
        (lambda f: _lanceur.FS_APPEND_FL)
        if k["lire_attributs"] is _lanceur.lire_attributs_fs
        else k["lire_attributs"]
    ),
    parent_modifiable=(
        (lambda p: False)
        if k["parent_modifiable"] is _lanceur.modifiable_par_le_compte
        else k["parent_modifiable"]
    ),
)
_ecrire_journal = _lanceur.ecrire_journal
_lanceur.ecrire_journal = lambda r, e, *, lire_attributs, **k: _ecrire_journal(
    r,
    e,
    lire_attributs=(
        (lambda fd: _lanceur.FS_APPEND_FL)
        if lire_attributs is _lanceur.lire_attributs_fd
        else lire_attributs
    ),
    **k,
)
"""


def installer_protection_factice(monkeypatch):
    reel_protege = lanceur.exiger_journal_protege

    def protege(journal, **kw):
        return reel_protege(
            journal,
            lire_attributs=(
                (lambda fichier: lanceur.FS_APPEND_FL)
                if kw["lire_attributs"] is lanceur.lire_attributs_fs
                else kw["lire_attributs"]
            ),
            parent_modifiable=(
                (lambda parent: False)
                if kw["parent_modifiable"] is lanceur.modifiable_par_le_compte
                else kw["parent_modifiable"]
            ),
        )

    monkeypatch.setattr(lanceur, "exiger_journal_protege", protege)
    reel_ecrire = lanceur.ecrire_journal

    def ecrire(repertoire, entree, *, lire_attributs, **kw):
        if lire_attributs is lanceur.lire_attributs_fd:
            lire_attributs = append_factice
        return reel_ecrire(repertoire, entree, lire_attributs=lire_attributs, **kw)

    monkeypatch.setattr(lanceur, "ecrire_journal", ecrire)


def append_factice(descripteur: int) -> int:
    return FS_APPEND_FL


def poser_confiance_fichier(config: Path, execution: Path) -> None:
    """Le `.claude.json` qu'une acceptation du dialogue de confiance laisse (D11)."""
    config.mkdir(parents=True, exist_ok=True)
    (config / ".claude.json").write_text(
        json.dumps(
            {"projects": {str(execution.resolve()): {"hasTrustDialogAccepted": True}}}
        )
    )


class Monde:
    def __init__(self, racine: Path):
        self.racine = racine
        self.home = racine / "maison" / "usager"
        self.depot = racine / "depot"
        self.srv = racine / "srv"
        self.execution = self.srv / "run"
        self.config = self.srv / "config"
        self.journal = self.srv / "journal"
        # SL4a1 (D11-D13) : l'execution du Lecteur, le magasin et les sorties, hors
        # des deux cwd. Absents : le lanceur les cree.
        self.lecteur = self.srv / "lecteur"
        self.magasin = self.srv / "magasin"
        self.sorties = self.srv / "sorties"
        self.verrous: list[tuple[int, os.stat_result]] = []
        for d in (self.home, self.depot, self.srv):
            d.mkdir(parents=True)
        # Le repertoire du journal, tel que root le pose (0700, au compte) : le lanceur
        # ne le cree plus (P5, registre V0-2a). M-b1 : son fichier aussi, vide, que
        # `executer` exige pour consigner l'ouverture.
        self.journal.mkdir(mode=0o700)
        creer_journal_prive(self.journal)
        # Le fichier de valeurs et style, vide (V0-3f1) : `main` le lit.
        self.valeurs = racine / "valeurs" / "valeurs_et_style.md"
        self.valeurs.parent.mkdir(mode=0o755)
        self.valeurs.write_text("")
        self.valeurs.chmod(0o640)
        # Seul moteur atteignable : PATH absolu, jamais herite de la machine.
        self.outils = racine / "outils"
        self.moteur = self.outils / "claude"
        self.outils.mkdir()
        self.moteur.write_text(FAUX_MOTEUR)
        self.moteur.chmod(0o755)
        self.base = {**BASE, "PATH": str(self.outils)}

    def poser_confiance(self, config=None, execution=None):
        """Ce que fait la personne, une fois, a la main (D11) : le moteur pose
        `hasTrustDialogAccepted` pour le repertoire d'execution resolu. Ne touche
        a rien de ce qui existe deja (un `.claude.json` pose par le banc, un lien,
        un config dir qui n'en est pas un)."""
        config = Path(config or self.config)
        execution = Path(execution or self.execution)
        fichier = config / ".claude.json"
        if config.is_symlink() or (config.exists() and not config.is_dir()):
            return
        if os.path.lexists(fichier):
            return
        # Un config dir que le lanceur refuserait pour sa place (dans l'execution ou
        # le depot, ou qui les contient) reste tel que le banc l'a voulu.
        for autre in (execution, self.depot, self.lecteur):
            if config.is_relative_to(autre) or autre.is_relative_to(config):
                return
        manquants = [p for p in (config, *config.parents) if not p.exists()]
        for p in reversed(manquants):
            p.mkdir(mode=0o700)
        fichier.write_text(
            json.dumps(
                {
                    "projects": {
                        str(execution.resolve()): {"hasTrustDialogAccepted": True}
                    }
                }
            )
        )
        fichier.chmod(0o600)

    def preparer(self, **kw):
        if kw.pop("confiance", True):
            self.poser_confiance(kw.get("config"), kw.get("execution"))
        args = {
            "depot": self.depot,
            "home": self.home,
            "base": self.base,
            "repertoire_lecteur": self.lecteur,
            "magasin": self.magasin,
            "sorties": self.sorties,
            # V0-3e2 : `memoire` sans defaut ; `None` (--sans-memoire) garde a ces
            # bancs ce qu'ils prouvaient avant le lot.
            "memoire": None,
            "valeurs_et_style": "",
        }
        args.update(kw)
        lancement = preparer_lancement(
            args.pop("execution", self.execution),
            args.pop("config", self.config),
            args.pop("journal", self.journal),
            **args,
        )
        self.verrous.append((lancement.verrou, os.fstat(lancement.verrou)))
        self.verrous.append((lancement.ancre, os.fstat(lancement.ancre)))
        self.verrous.append(
            (lancement.verrou_journal, os.fstat(lancement.verrou_journal))
        )
        return lancement

    def profil(self):
        """Le profil tel que le lanceur l'ecrit pour ce monde."""
        return rendre_profil(
            execution=self.execution, journal=self.journal, sorties=self.sorties
        )

    def profil_lecteur(self):
        """Le profil du Lecteur tel que le lanceur l'ecrit dans son execution."""
        return rendre_profil(
            principal="lecteur", execution=self.lecteur, journal=self.journal
        )

    def preparer_puis_liberer(self, **kw):
        """Un lancement complet dont la session est aussitot finie."""
        lancement = self.preparer(**kw)
        os.close(lancement.ancre)
        os.close(lancement.verrou_journal)
        os.close(lancement.verrou)
        return lancement

    def retirer_journal(self):
        (self.journal / "journal.jsonl").unlink()
        self.journal.rmdir()

    def fermer_verrous(self):
        """Ferme ce qui reste ouvert. Un numero peut avoir ete reattribue depuis que
        `executer` ou le banc l'a ferme : on ne ferme que s'il designe encore le verrou."""
        for fd, empreinte in self.verrous:
            with contextlib.suppress(OSError):
                if os.path.samestat(os.fstat(fd), empreinte):
                    os.close(fd)

    def verifier(self, execution=None, contenu=None):
        return verifier_repertoire_execution(
            execution or self.execution,
            depot=self.depot,
            home=self.home,
            contenu=contenu or CONTENU_EXECUTION_SOPHIA,
        )

    def arbre(self, *racines: Path):
        """Instantane de tout ce qui existe sous `racines`, la confiance deja posee :
        un banc "refuse sans rien ecrire" compare avant et apres le meme monde."""
        self.poser_confiance()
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
    installer_protection_factice(monkeypatch)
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
            monde.depot / "run",
            depot=lien_depot,
            home=monde.home,
            contenu=CONTENU_EXECUTION_SOPHIA,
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


# SL4a1 (D14) : la boite d'entree n'est plus dans l'execution de Sophia ; ce qu'elle
# prouvait se reporte sur celle du Lecteur, dont le contenu la prevoit.
GENERES = [
    pytest.param(".claude", CONTENU_EXECUTION_SOPHIA, id="sophia-.claude"),
    pytest.param(".claude", CONTENU_EXECUTION_LECTEUR, id="lecteur-.claude"),
    pytest.param("boite_entree", CONTENU_EXECUTION_LECTEUR, id="lecteur-boite_entree"),
]


@pytest.mark.parametrize(("nom", "contenu"), GENERES)
def test_un_lien_a_la_place_de_ce_que_l_on_genere_est_refuse(monde, nom, contenu):
    cible = monde.racine / "ailleurs"
    cible.mkdir()
    monde.execution.mkdir()
    (monde.execution / nom).symlink_to(cible)
    with pytest.raises(LancementRefuse, match="pas un repertoire reel"):
        monde.verifier(contenu=contenu)


@pytest.mark.parametrize(("nom", "contenu"), GENERES)
def test_un_lien_casse_a_la_place_de_ce_que_l_on_genere_est_refuse(monde, nom, contenu):
    monde.execution.mkdir()
    (monde.execution / nom).symlink_to(monde.racine / "rien")
    with pytest.raises(LancementRefuse, match="pas un repertoire reel"):
        monde.verifier(contenu=contenu)


def test_un_fichier_a_la_place_de_la_boite_d_entree_est_refuse(monde):
    monde.execution.mkdir()
    (monde.execution / "boite_entree").write_text("x")
    with pytest.raises(LancementRefuse, match="pas un repertoire reel"):
        monde.verifier(contenu=CONTENU_EXECUTION_LECTEUR)


def test_la_verification_n_ecrit_rien(monde):
    avant = monde.arbre(monde.racine)
    monde.verifier()
    with pytest.raises(LancementRefuse):
        monde.verifier(monde.depot / "run")
    assert monde.arbre(monde.racine) == avant


# --- verifications du config dir ----------------------------------------


def verifier_config(monde, config):
    return verifier_config_dir(
        config,
        execution=monde.execution,
        lecteur=monde.lecteur,
        depot=monde.depot,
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


def test_un_settings_different_est_accepte_ici_sans_etre_modifie(monde):
    """U1, « toujours reparer » : la verification ne juge plus le contenu et n'ecrit
    rien ; la remise vient ensuite, sous verrou (`test_u1_ecart_*`)."""
    monde.config.mkdir()
    existant = monde.config / "settings.json"
    existant.write_text('{"autre": true}')
    avant = monde.arbre(monde.racine)
    assert verifier_config(monde, monde.config) == monde.config
    assert monde.arbre(monde.racine) == avant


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


def test_un_settings_lien_de_contenu_egal_est_refuse_des_la_verification(monde):
    """Le contenu est celui qu'on ecrirait : c'est le lien qui est refuse, avant toute
    ecriture, et la cible comme l'execution restent intactes."""
    attendu = rendre_profil().settings_utilisateur
    cible = monde.racine / "ailleurs.json"
    cible.write_text(attendu)
    monde.preparer_puis_liberer()
    perime = monde.execution / ".claude" / "agents" / "perime.md"
    perime.write_text("ancien")
    reglage = monde.config / "settings.json"
    reglage.unlink()
    reglage.symlink_to(cible)
    avant = monde.arbre(monde.racine)

    with pytest.raises(LancementRefuse, match="lien symbolique"):
        verifier_config(monde, monde.config)
    with pytest.raises(LancementRefuse, match="lien symbolique"):
        monde.preparer()
    # Seule garde de qui appelle `ecrire_profil` sans la verification.
    with pytest.raises(LancementRefuse, match="lien symbolique"):
        ecrire_profil(monde.execution, monde.config, monde.profil())

    assert monde.arbre(monde.racine) == avant
    assert cible.read_text() == attendu
    assert reglage.is_symlink()


def test_un_settings_lien_au_premier_lancement_ne_laisse_rien(monde):
    attendu = rendre_profil().settings_utilisateur
    cible = monde.racine / "ailleurs.json"
    cible.write_text(attendu)
    monde.config.mkdir()
    (monde.config / "settings.json").symlink_to(cible)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse, match="lien symbolique"):
        monde.preparer()
    assert monde.arbre(monde.racine) == avant
    assert not monde.execution.exists()


# --- environnement et commande ------------------------------------------


def test_l_environnement_impose_ses_cinq_variables(monde):
    env = construire_environnement(BASE, monde.config)
    assert env["CLAUDE_CONFIG_DIR"] == str(monde.config)
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["CLAUDE_CODE_FORK_SUBAGENT"] == "0"
    assert env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == "1"
    assert env["CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS"] == "1"


def test_l_environnement_impose_la_mise_a_jour_automatique_coupee(monde):
    # SL4b1a, D19 : DISABLE_AUTOUPDATER (et non DISABLE_UPDATES), pour tout lancement.
    assert construire_environnement(BASE, monde.config)["DISABLE_AUTOUPDATER"] == "1"
    assert lanceur.ENVIRONNEMENT_IMPOSE["DISABLE_AUTOUPDATER"] == "1"
    env = construire_environnement({"DISABLE_AUTOUPDATER": "0"}, monde.config)
    assert env["DISABLE_AUTOUPDATER"] == "1"
    assert "DISABLE_UPDATES" not in env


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
    profil = monde.profil()
    for relatif, contenu in profil.fichiers_execution.items():
        assert (monde.execution / relatif).read_text(encoding="utf-8") == contenu
    # SL4a1 (D14) : la boite est chez le Lecteur, jamais dans l'execution de Sophia.
    assert not (monde.execution / "boite_entree").exists()
    assert (monde.lecteur / "boite_entree").is_dir()
    assert list((monde.lecteur / "boite_entree").iterdir()) == []
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    assert lancement.repertoire == monde.execution
    assert lancement.commande == (str(monde.moteur),)
    assert lancement.environnement["CLAUDE_CONFIG_DIR"] == str(monde.config)


def test_le_repertoire_d_execution_ne_contient_que_le_profil_et_la_boite(monde):
    monde.preparer()
    contenu = {p.name for p in monde.execution.iterdir()}
    assert contenu == {".claude", ".sophia-verrou"}
    assert (monde.execution / ".sophia-verrou").read_bytes() == b""
    contenu = {p.name for p in monde.lecteur.iterdir()}
    assert contenu == {".claude", "boite_entree", ".sophia-verrou"}
    assert (monde.lecteur / ".sophia-verrou").read_bytes() == b""
    assert not any(
        (monde.execution / m).exists() for m in ("CLAUDE.md", "AGENTS.md", ".git")
    )


def test_le_lancement_depose_aucun_fichier_hors_execution_et_config(monde):
    avant = monde.arbre(monde.depot, monde.home)
    monde.preparer()
    assert monde.arbre(monde.depot, monde.home) == avant
    assert {p.name for p in monde.srv.iterdir()} == {
        "run",
        "config",
        "journal",
        "lecteur",
        "magasin",
        "sorties",
    }


def test_le_config_dir_cree_est_prive(monde):
    # `preparer` pose la confiance, donc pre-cree le config dir : la preuve de la
    # creation privee se fait ici sur `ecrire_profil`, config dir absent.
    assert not monde.config.exists()
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    assert mode(monde.config) == 0o700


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
    f = monde.execution / ".claude" / "agents" / "comptable.md"
    attendu = f.read_text()
    f.write_text("tools: Bash")
    monde.preparer_puis_liberer()
    assert f.read_text() == attendu


def test_le_lanceur_n_ecrit_que_le_profil_sophia_sans_lecteur(monde):
    monde.preparer_puis_liberer()
    agents = monde.execution / ".claude" / "agents"
    assert sorted(p.name for p in agents.iterdir()) == [
        "comptable.md",
        "contradicteur.md",
        "operateur.md",
        "sophia.md",
    ]
    assert not (monde.config / "agents" / "lecteur.md").exists()
    reglages = json.loads((monde.execution / ".claude" / "settings.json").read_text())
    assert reglages["agent"] == "sophia"
    assert (monde.execution / ".claude" / "settings.json").read_text() == (
        monde.profil().fichiers_execution[".claude/settings.json"]
    )
    for racine in (monde.execution, monde.config):
        assert not [p for p in racine.rglob("lecteur.md")]


def test_la_boite_d_entree_et_son_contenu_sont_conserves(monde):
    monde.preparer_puis_liberer()
    piece = monde.lecteur / "boite_entree" / "facture.pdf"
    piece.write_bytes(b"%PDF")
    (monde.lecteur / "boite_entree" / "sous").mkdir()
    monde.preparer_puis_liberer()
    assert piece.read_bytes() == b"%PDF"
    assert (monde.lecteur / "boite_entree" / "sous").is_dir()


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


def test_un_settings_illisible_refuse_sans_rien_ecrire_dans_l_execution(monde):
    (monde.config / "settings.json").mkdir(parents=True)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse, match="reglages illisibles"):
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
    """`exec` et changement de repertoire remplaces. Un vrai `fchdir` deplacerait le
    repertoire courant du processus pytest : le faux releve seulement ce que designe
    le descripteur recu (identite, heritabilite). `chdir` par chemin est releve pour
    qu'un banc exige qu'il n'ait pas servi (F1.a)."""
    appels = {"chdir": [], "fchdir": [], "exec": []}

    def chdir(chemin):
        appels["chdir"].append(chemin)

    reel_getcwdb = os.getcwdb
    courant = []

    def fchdir(fd):
        appels["fchdir"].append((os.fstat(fd), os.get_inheritable(fd)))
        # Le faux ne deplace pas le processus : `getcwdb` rend le repertoire que
        # designait le descripteur, comme un vrai `fchdir` suivi d'un `getcwd`.
        courant[:] = [os.fsencode(os.readlink(f"/proc/self/fd/{fd}"))]

    def getcwdb():
        return courant[0] if courant else reel_getcwdb()

    def execvpe(fichier, args, env):
        appels["exec"].append((fichier, args, env))
        raise Exec

    monkeypatch.setattr(os, "chdir", chdir)
    monkeypatch.setattr(os, "fchdir", fchdir)
    monkeypatch.setattr(os, "getcwdb", getcwdb)
    monkeypatch.setattr(os, "execvpe", execvpe)
    return appels


def exiger_place_dans(appels, repertoire: Path) -> None:
    """Un seul `fchdir`, sur un descripteur non heritable de `repertoire` ; aucun
    `chdir`."""
    assert appels["chdir"] == []
    ((etat, heritable),) = appels["fchdir"]
    assert stat.S_ISDIR(etat.st_mode)
    assert os.path.samestat(etat, os.stat(repertoire, follow_symlinks=False))
    assert heritable is False


def test_executer_se_place_dans_le_repertoire_puis_cede_a_claude(monde, faux_moteur):
    lancement = monde.preparer()
    with pytest.raises(Exec):
        executer(lancement)
    exiger_place_dans(faux_moteur, monde.execution)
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
        os, "fchdir", lambda fd: (_ for _ in ()).throw(FileNotFoundError(fd))
    )
    monkeypatch.setattr(os, "execvpe", lambda *a: execs.append(a))
    with pytest.raises(OSError):
        executer(lancement)
    assert execs == []


LIRE_VALEURS_REEL = lanceur.lire_valeurs_et_style


@pytest.fixture(autouse=True)
def valeurs_lues_comme_par_un_autre_compte(monkeypatch):
    """Les bancs de `main` posent le fichier de valeurs dans `tmp_path`, qui est du
    compte du banc : le lanceur le refuserait (controle de proprietaire). Le temps de
    la seule lecture, `os.geteuid` rend un autre compte ; tout le reste du lanceur
    garde le vrai. Les bancs du contrat de lecture appellent `LIRE_VALEURS_REEL`."""

    def lire(chemin):
        reel = os.geteuid
        monkeypatch.setattr(os, "geteuid", lambda: reel() + 1)
        try:
            return LIRE_VALEURS_REEL(chemin)
        finally:
            monkeypatch.setattr(os, "geteuid", reel)

    monkeypatch.setattr(lanceur, "lire_valeurs_et_style", lire)


def arguments(monde, **modif):
    """L'argv de `main` pour ce monde. V0-3e2 : `--memoire` ou `--sans-memoire` est
    requis ; sans `--memoire` dans `modif`, `--sans-memoire` s'ajoute en fin, ce qui
    garde a chaque banc ce qu'il prouvait avant le lot."""
    base = {
        "--repertoire-execution": str(monde.execution),
        "--config-dir": str(monde.config),
        "--journal": str(monde.journal),
        "--repertoire-lecteur": str(monde.lecteur),
        "--magasin": str(monde.magasin),
        "--sorties": str(monde.sorties),
        "--valeurs-et-style": str(monde.valeurs),
    }
    base.update(modif)
    fin = [] if "--memoire" in base else [SANS_MEMOIRE]
    return [x for paire in base.items() for x in paire] + fin


SANS_MEMOIRE = "--sans-memoire"


@pytest.fixture
def depot_et_home_factices(monde, monkeypatch):
    monkeypatch.setattr(lanceur, "_depot", lambda: monde.depot)
    monkeypatch.setattr(lanceur, "_home", lambda: monde.home)
    monkeypatch.setenv("PATH", monde.base["PATH"])
    monde.poser_confiance()


def test_main_prepare_puis_cede_a_claude(monde, faux_moteur, depot_et_home_factices):
    with pytest.raises(Exec):
        main(arguments(monde))
    exiger_place_dans(faux_moteur, monde.execution)
    assert faux_moteur["exec"][0][0] == str(monde.moteur)
    assert (monde.execution / ".claude" / "settings.json").is_file()


OPTIONS_OBLIGATOIRES = (
    "--repertoire-execution",
    "--config-dir",
    "--journal",
    "--repertoire-lecteur",
    "--magasin",
    "--sorties",
    "--valeurs-et-style",
)


def test_main_sans_option_obligatoire_sort_en_erreur_d_usage(monde, faux_moteur):
    complet = arguments(monde)
    assert complet[-1] == SANS_MEMOIRE
    complet = complet[:-1]
    paires = dict(zip(complet[::2], complet[1::2], strict=True))
    assert tuple(paires) == OPTIONS_OBLIGATOIRES
    jeux = [[]]
    # Chaque option seule, et toutes sauf une : aucune n'a de valeur par defaut.
    # `--sans-memoire` (V0-3e2) accompagne chaque jeu : l'option ote reste la seule
    # cause du refus.
    for option in OPTIONS_OBLIGATOIRES:
        jeux.append([option, paires[option], SANS_MEMOIRE])
        jeux.append(
            [x for o, v in paires.items() if o != option for x in (o, v)]
            + [SANS_MEMOIRE]
        )
    for args in jeux:
        with pytest.raises(SystemExit) as info:
            main(args)
        assert info.value.code == 2
    assert faux_moteur["exec"] == []
    assert not monde.execution.exists()
    assert not monde.lecteur.exists()


def test_main_refuse_un_depot_en_rendant_1_sur_stderr_sans_executer(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    code = main(
        arguments(monde, **{"--repertoire-execution": str(monde.depot / "run")})
    )
    assert code == 1
    assert faux_moteur["exec"] == []
    assert faux_moteur["chdir"] == []
    assert faux_moteur["fchdir"] == []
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

    monkeypatch.setattr(os, "fchdir", lambda fd: None)
    monkeypatch.setattr(os, "getcwdb", lambda: os.fsencode(monde.execution))
    monkeypatch.setattr(os, "execvpe", echec)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert "sophia" in err and "claude introuvable" in err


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


def test_main_utilise_le_vrai_depot_et_le_vrai_home_pour_refuser(
    faux_moteur, capsys, tmp_path
):
    """Sans rien ecrire : les cibles sont refusees avant toute ecriture."""
    valeurs = tmp_path / "v" / "valeurs_et_style.md"
    valeurs.parent.mkdir(mode=0o755)
    valeurs.write_text("")
    valeurs.chmod(0o640)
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
                "--journal",
                str(interdit.parent / "jrn_sophia_banc"),
                "--repertoire-lecteur",
                str(interdit.parent / "lec_sophia_banc"),
                "--magasin",
                str(interdit.parent / "mag_sophia_banc"),
                "--sorties",
                str(interdit.parent / "sor_sophia_banc"),
                "--valeurs-et-style",
                str(valeurs),
                "--sans-memoire",
            ]
        )
        assert code == 1
        assert interdit.exists() == avant
        for nom in ("cfg", "jrn", "lec", "mag", "sor"):
            assert not (interdit.parent / f"{nom}_sophia_banc").exists()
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
        # M-b2b, R3 : le moteur rangerait `claude-<uid>` hors du `/tmp` du menage.
        "TMPDIR",
        "CLAUDE_CODE_TMPDIR",
        "TMP",
        "TEMP",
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
        "DISABLE_AUTOUPDATER": "1",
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
            depot.parent,
            execution=monde.execution,
            lecteur=monde.lecteur,
            depot=depot,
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


@pytest.mark.parametrize("forme", ["repertoire", "fifo"])
def test_un_settings_refuse_dit_quoi_faire(
    monde, faux_moteur, depot_et_home_factices, capsys, forme
):
    reglage = monde.config / "settings.json"
    if forme == "fifo":
        os.mkfifo(reglage)
    else:
        reglage.mkdir()
    with delai():
        assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert str(reglage) in err
    assert re.search(
        r"retir|supprim|d[eé]plac|remplac|corrig|renomm", err, re.IGNORECASE
    ), err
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
    def panne(*a, **kw):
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
    # SL4a1 (D14) : ni ecrire_profil ni le lancement ne posent de boite chez Sophia.
    assert restes == {".claude"}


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
        exiger_propre(
            monde,
            execution,
            config,
            rendre_profil(
                execution=execution, journal=monde.journal, sorties=monde.sorties
            ),
        )


def test_aucun_temporaire_ne_reste_apres_succes(monde):
    ecrire_profil(monde.execution, monde.config, profil_ancien())
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    assert {p.name for p in monde.execution.iterdir()} == {".claude"}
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
    nouveau = monde.profil()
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
    ancien, nouveau = profil_ancien(), monde.profil()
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
    # U1 : la copie de l'ancien precede l'ecriture ; aucun temporaire ne reste.
    copie = monde.config / "sophia-reglages-ecartes.1"
    assert {p.name for p in monde.config.iterdir()} == {"settings.json", copie.name}
    assert copie.read_text() == '{"ancien": 1}\n'


def test_un_echec_d_ecriture_du_settings_se_repare_au_lancement_suivant(monde):
    nouveau = monde.profil()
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
import time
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
import time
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
EXECUTER = (
    PROTECTION_FACTICE
    + """
import sys
import time
from pathlib import Path
from sophia.lanceur import Lancement, executer, prendre_verrou, verrouiller_journal
from sophia.repertoires import ouvrir_repertoire
repertoire = Path(sys.argv[1])
fd = prendre_verrou(repertoire)
verrou_journal = verrouiller_journal(Path(sys.argv[3]))
executer(
    Lancement(
        repertoire=repertoire,
        commande=(sys.executable, sys.argv[2], str(fd), str(verrou_journal)),
        environnement={"PATH": ""},
        verrou=fd,
        ancre=ouvrir_repertoire(repertoire),
        journal=Path(sys.argv[3]),
        avec_memoire=False,
        verrou_journal=verrou_journal,
        config=Path(sys.argv[4]),
        settings="{}",
    )
)
"""
)

PROGRAMME_DE_TEST = """
import os, sys
etats = [os.fstat(int(fd)) for fd in sys.argv[1:3]]
print(os.getcwd(), *(n for e in etats for n in (e.st_dev, e.st_ino)), flush=True)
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


def journal_libre(monde) -> bool:
    """Vrai si le verrou du repertoire du journal (S1) se prend, puis se rend. Un
    descripteur neuf : `flock` y voit tout autre porteur, ce processus compris."""
    fd = os.open(monde.journal, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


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
    os.close(lancement.ancre)
    os.close(lancement.verrou_journal)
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
    os.close(lancement.ancre)
    os.close(lancement.verrou_journal)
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
    # Les reglages de ce `Lancement` ecrit a la main, hors du config dir du monde.
    config = tmp_path / "config_exec"
    config.mkdir(mode=0o700)
    (config / "settings.json").write_text("{}")
    enfant = enfants(EXECUTER, monde.execution, programme, monde.journal, config)

    repertoire, *numeros = enfant.ligne().split()

    fichier = (monde.execution / VERROU).stat()
    journal = monde.journal.stat()
    assert Path(repertoire) == monde.execution
    # Le verrou d'execution, puis celui du repertoire du journal (S1).
    assert [int(n) for n in numeros] == [
        fichier.st_dev,
        fichier.st_ino,
        journal.st_dev,
        journal.st_ino,
    ]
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
    def refus(*a, **kw):
        raise LancementRefuse("refus injecte")

    monkeypatch.setattr(lanceur, "ecrire_profil", refus)
    return contextlib.nullcontext(), (LancementRefuse,)


@pytest.mark.parametrize("panne", [panne_d_ecriture, panne_de_refus])
def test_le_verrou_est_libere_si_ecrire_profil_echoue(
    monde, enfants, monkeypatch, panne
):
    gc.collect()  # voir le commentaire de tete
    ouverts = descripteurs_ouverts()
    contexte, attendues = panne(monde, monkeypatch)
    with contexte, pytest.raises(attendues):
        monde.preparer()
    assert descripteurs_ouverts() == ouverts
    exiger_libre(enfants, monde.execution)


def echec_os(*a):
    raise OSError(errno.ENOENT, "panne injectee")


@pytest.mark.parametrize("appel", ["fchdir", "execvpe"])
def test_le_verrou_est_ferme_si_exec_n_a_pas_lieu(monde, enfants, monkeypatch, appel):
    lancement = monde.preparer()
    monkeypatch.setattr(os, "fchdir", (lambda fd: None))
    monkeypatch.setattr(os, "getcwdb", lambda: os.fsencode(monde.execution))
    monkeypatch.setattr(os, "execvpe", echec_os)
    monkeypatch.setattr(os, appel, echec_os)
    with pytest.raises(OSError):
        executer(lancement)
    assert journal_libre(monde)
    exiger_libre(enfants, monde.execution)


def test_main_ne_fuit_pas_le_verrou_si_exec_echoue(
    monde, enfants, monkeypatch, depot_et_home_factices, capsys
):
    monkeypatch.setattr(os, "fchdir", (lambda fd: None))
    monkeypatch.setattr(os, "getcwdb", lambda: os.fsencode(monde.execution))
    monkeypatch.setattr(os, "execvpe", echec_os)
    gc.collect()  # voir le commentaire de tete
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
        ".sophia-verrou",
    }
    assert (dehors / "precieux").read_text() == "precieux"


# --- constat 3 : droits -------------------------------------------------


def mode(chemin: Path) -> int:
    return stat.S_IMODE(os.lstat(chemin).st_mode)


def preexistant(chemin: Path, droits: int) -> Path:
    chemin.mkdir(exist_ok=True)  # le journal de `monde` existe deja (pose par root)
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


def test_sous_umask_022_le_config_dir_et_ses_parents_crees_par_le_code_sont_prives(
    monde,
):
    # Les parents de config sont crees par `ecrire_profil`, pas par la fixture.
    config = monde.srv / "c" / "d" / "config"
    assert not config.parent.exists()
    ecrire_profil(monde.execution, config, rendre_profil())
    for chemin in (config, config.parent, config.parent.parent):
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
    monde.lecteur.mkdir()
    boite = preexistant(monde.lecteur / "boite_entree", 0o750)
    monde.preparer_puis_liberer()
    assert mode(boite) == 0o750


# --- constat 7 : fichiers lus, reguliers et bornes ----------------------

LIMITE_LUE = 16 * 2**20
DELAI_COURT = 5.0

VERIFIER_CONFIG = """
import sys
import time
from pathlib import Path
from sophia.lanceur import LancementRefuse, verifier_config_dir
config, execution, depot, lecteur = map(Path, sys.argv[1:5])
try:
    verifier_config_dir(
        config, execution=execution, lecteur=lecteur, depot=depot
    )
except LancementRefuse:
    print("refuse", flush=True)
else:
    print("accepte", flush=True)
"""

# Sous cette limite, lire le fichier de 15 Mio ne peut pas reussir.
MEMOIRE_BORNEE = """
import resource
import sys
import time
from pathlib import Path
from sophia import lanceur
execution, config, depot, home, journal, lecteur, magasin, sorties, valeurs = sys.argv[1:10]
lanceur._depot = lambda: Path(depot)
lanceur._home = lambda: Path(home)
import os
_lire = lanceur.lire_valeurs_et_style
def _lire_en_autre_compte(chemin):
    _g = os.geteuid
    os.geteuid = lambda: _g() + 1
    try:
        return _lire(chemin)
    finally:
        os.geteuid = _g
lanceur.lire_valeurs_et_style = _lire_en_autre_compte
with open("/proc/self/statm") as statm:
    utilise = int(statm.read().split()[0]) * resource.getpagesize()
limite = utilise + 8 * 2**20
resource.setrlimit(resource.RLIMIT_AS, (limite, limite))
sys.exit(
    lanceur.main(
        [
            "--repertoire-execution", execution,
            "--config-dir", config,
            "--journal", journal,
            "--repertoire-lecteur", lecteur,
            "--magasin", magasin,
            "--sorties", sorties,
            "--valeurs-et-style", valeurs,
            "--sans-memoire",
        ]
    )
)
"""


def exiger_refus_sans_blocage(monde, enfants):
    enfant = enfants(
        VERIFIER_CONFIG, monde.config, monde.execution, monde.depot, monde.lecteur
    )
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
    enfant = enfants(
        VERIFIER_CONFIG, monde.config, monde.execution, monde.depot, monde.lecteur
    )
    assert enfant.ligne() == "accepte"


def test_un_claude_json_a_la_taille_maximale_est_accepte(monde, config_existant):
    assert lanceur.TAILLE_MAX_LUE == LIMITE_LUE
    (monde.config / ".claude.json").write_bytes(b"{}" + b" " * (LIMITE_LUE - 2))
    assert verifier_config(monde, monde.config) == monde.config


def test_un_claude_json_trop_gros_est_refuse_meme_valide(monde, config_existant):
    (monde.config / ".claude.json").write_bytes(b"{}" + b" " * (LIMITE_LUE - 1))
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


def test_un_lien_vers_un_etat_regulier_reste_suivi(monde, config_existant):
    sain = monde.racine / "sain.json"
    sain.write_text("{}")
    lien = monde.config / ".claude.json"
    lien.symlink_to(sain)
    assert verifier_config(monde, monde.config) == monde.config
    sain.write_text('{"mcpServers": {"x": {}}}')
    with pytest.raises(LancementRefuse):
        verifier_config(monde, monde.config)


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
            monde.journal,
            monde.lecteur,
            monde.magasin,
            monde.sorties,
            monde.valeurs,
        ],
        # Locale fixee : l'enfant ne depend pas de celle de la machine de test.
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("LC_")},
            "PATH": monde.base["PATH"],
            "LANG": "C.UTF-8",
        },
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

POSE_CONFIANCE = """
# D11 : la personne a accepte le dialogue de confiance, une fois, a la main.
import json
_c = Path(sys.argv[3])
_c.mkdir(parents=True, exist_ok=True)
if not (_c / ".claude.json").exists():
    (_c / ".claude.json").write_text(json.dumps(
        {"projects": {str(Path(sys.argv[2]).resolve()): {"hasTrustDialogAccepted": True}}}))
"""

LANCER_MAIN_SANS_POSE = (
    PROTECTION_FACTICE
    + """
import sys
import time
from pathlib import Path
from sophia.lanceur import main
# SL4a1 : Lecteur, magasin et sorties a cote de l'execution de Sophia.
@@POSE@@
_r = Path(sys.argv[2]).parent
# V0-3f1 : le fichier de valeurs, pose par le banc s'il est absent (vide, 0640, dans un
# repertoire 0755) ; le banc le lit comme l'aurait posee un autre compte (le sien est
# l'euid du processus : `os.geteuid` decale le temps de la lecture seule).
_v = _r / "valeurs" / "valeurs_et_style.md"
if not _v.parent.exists():
    _v.parent.mkdir(mode=0o755)
    _v.write_text("")
    _v.chmod(0o640)
import os
import sophia.lanceur as _l
_lire = _l.lire_valeurs_et_style
def _lire_en_autre_compte(chemin):
    _g = os.geteuid
    os.geteuid = lambda: _g() + 1
    try:
        return _lire(chemin)
    finally:
        os.geteuid = _g
_l.lire_valeurs_et_style = _lire_en_autre_compte
sys.exit(main(["--repertoire-execution", sys.argv[2], "--config-dir", sys.argv[3], "--journal", sys.argv[4],
               "--repertoire-lecteur", str(_r / "lecteur"), "--magasin", str(_r / "magasin"),
               "--sorties", str(_r / "sorties"), "--valeurs-et-style", str(_v),
               "--sans-memoire"]))
"""
)
# Le meme lanceur, apres que la personne a accepte le dialogue de confiance (D11).
LANCER_MAIN = LANCER_MAIN_SANS_POSE.replace("@@POSE@@", POSE_CONFIANCE)
LANCER_MAIN_SANS_POSE = LANCER_MAIN_SANS_POSE.replace("@@POSE@@", "")

REPONSE_VERSION = (
    f'if [ "$1" = "--version" ]; then echo "{VERSION_VALIDE}"; exit 0; fi\n'
)
MOTEUR_TEMOIN = (
    "#!/bin/sh\n" + REPONSE_VERSION + 'echo moteur\necho execute > "$SOPHIA_TEMOIN"\n'
)
MOTEUR_MUET = "#!/bin/sh\n" + REPONSE_VERSION + "echo moteur\n"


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
    (tmp_path / "jrn").mkdir(mode=0o700)  # pose par root (P5)
    creer_journal_prive(tmp_path / "jrn")
    sortie = copie.lancer(
        LANCER_MAIN,
        tmp_path / "run",
        tmp_path / "cfg",
        tmp_path / "jrn",
        chemin=str(outils),
    )
    assert (sortie.returncode, sortie.stdout) == (0, "moteur\n"), sortie.stderr


@pytest.mark.parametrize(
    "nom,panne",
    [
        ("sophia.md", "absent"),
        ("sophia.md", "latin1"),
        ("lecteur.md", "absent"),
        ("lecteur.md", "latin1"),
    ],
)
def test_un_prompt_casse_sort_proprement_de_main(copie, tmp_path, nom, panne):
    outils = banc_moteur(tmp_path)
    casser_prompt(copie, nom, panne)
    # Le config dir existe, confiance posee a la main (D11) : le refus du prompt vient
    # avant tout, et le lanceur n'y touche pas.
    poser_confiance_fichier(tmp_path / "cfg", tmp_path / "run")
    avant = (tmp_path / "cfg" / ".claude.json").read_bytes()
    sortie = copie.lancer(
        LANCER_MAIN_SANS_POSE,
        tmp_path / "run",
        tmp_path / "cfg",
        tmp_path / "jrn",
        chemin=str(outils),
    )
    assert sortie.returncode == 1, sortie.stderr
    assert sortie.stderr.startswith("sophia : ")
    assert "Traceback" not in sortie.stderr
    assert sortie.stdout == ""
    assert [p.name for p in (tmp_path / "cfg").iterdir()] == [".claude.json"]
    assert (tmp_path / "cfg" / ".claude.json").read_bytes() == avant
    for cree in ("run", "lecteur", "magasin", "sorties"):
        assert not (tmp_path / cree).exists()


@pytest.mark.parametrize(
    "nom,panne",
    [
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
        LANCER_MAIN,
        execution,
        tmp_path / "cfg",
        tmp_path / "jrn",
        chemin=":/nonexistent",
    )
    exiger_jamais_execute(sortie, temoin)


def test_un_path_relatif_n_execute_pas_le_faux_moteur_de_la_boite(copie, tmp_path):
    """La boite d'entree est sous la racine fermee : seul le refus du PATH l'arrete.

    SL4a1 (D14) : la boite est chez le Lecteur ; l'entree relative l'atteint depuis
    l'execution de Sophia, ou le moteur est lance."""
    execution = tmp_path / "run"
    execution.mkdir()
    boite = tmp_path / "lecteur" / "boite_entree"
    boite.mkdir(parents=True)
    temoin = tmp_path / "temoin"
    faux_moteur_ici(boite, temoin)
    sortie = copie.lancer(
        LANCER_MAIN,
        execution,
        tmp_path / "cfg",
        tmp_path / "jrn",
        chemin="../lecteur/boite_entree",
    )
    exiger_jamais_execute(sortie, temoin)
    assert (boite / "claude").exists()


def test_le_moteur_absolu_gagne_sur_le_faux_de_la_boite(copie, tmp_path):
    execution = tmp_path / "run"
    execution.mkdir()
    boite = tmp_path / "lecteur" / "boite_entree"
    boite.mkdir(parents=True)
    temoin = tmp_path / "temoin"
    faux_moteur_ici(boite, temoin)
    outils = banc_moteur(tmp_path)
    (tmp_path / "jrn").mkdir(mode=0o700)  # pose par root (P5)
    creer_journal_prive(tmp_path / "jrn")
    sortie = copie.lancer(
        LANCER_MAIN, execution, tmp_path / "cfg", tmp_path / "jrn", chemin=str(outils)
    )
    assert (sortie.returncode, sortie.stdout) == (0, "moteur\n"), sortie.stderr
    assert not temoin.exists()


# --- constat 10 : echange entre verification et verrou ------------------

# Le tube arrete l'enfant au point voulu : le parent echange, puis le libere.
ECHANGE = (
    PROTECTION_FACTICE
    + """
import os
import sys
import time
from pathlib import Path
from sophia import lanceur

execution, config, journal, depot, home, moment, chemin = sys.argv[1:8]
lecteur, magasin, sorties, cible = sys.argv[8:12]
reel = lanceur.prendre_verrou
# SL4a1 : deux prises, rs puis rl ; l'arret ne vise que celle de `cible`.
prises = []


def attendre():
    print("arrete", flush=True)
    sys.stdin.readline()


def prendre(repertoire):
    prises.append(repertoire)
    vise = len(prises) == (1 if cible == "sophia" else 2)
    if vise and moment == "avant":
        attendre()
    verrou = reel(repertoire)
    if vise and moment == "apres":
        attendre()
    return verrou


lanceur.prendre_verrou = prendre
try:
    lancement = lanceur.preparer_lancement(
        Path(execution),
        Path(config),
        Path(journal),
        repertoire_lecteur=Path(lecteur),
        magasin=Path(magasin),
        sorties=Path(sorties),
        memoire=None,
        depot=Path(depot),
        home=Path(home),
        base={"PATH": chemin},
        valeurs_et_style="",
    )
except lanceur.LancementRefuse:
    print("refuse", len(os.listdir("/proc/self/fd")), flush=True)
else:
    os.close(lancement.ancre)
    os.close(lancement.verrou_journal)
    os.close(lancement.verrou)
    print("accepte", len(os.listdir("/proc/self/fd")), flush=True)
"""
)


def lancer_echange(monde, enfants, moment, cible="sophia") -> Enfant:
    monde.poser_confiance()
    enfant = enfants(
        ECHANGE,
        monde.execution,
        monde.config,
        monde.journal,
        monde.depot,
        monde.home,
        moment,
        monde.base["PATH"],
        monde.lecteur,
        monde.magasin,
        monde.sorties,
        cible,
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
    [
        "marqueur",
        "intrus",
        "ecriture_tierce",
        "mcp",
        "settings_lien",
        "etat_historique",
    ],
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
    elif piege == "settings_lien":
        # Le contenu, lui, n'est plus un refus : banc suivant.
        (monde.config / "settings.json").rename(monde.racine / "ailleurs.json")
        (monde.config / "settings.json").symlink_to(monde.racine / "ailleurs.json")
    else:
        (monde.config / ".config.json").write_text("{}")
    perime = monde.execution / ".claude" / "agents" / "perime.md"
    perime.write_text("rien ne doit etre ecrit")
    enfant.dire("suite\n")
    assert enfant.ligne().split()[0] == "refuse"
    assert enfant.finir() == 0
    assert perime.read_text() == "rien ne doit etre ecrit"


@pytest.mark.parametrize("moment", ["avant", "apres"])
def test_un_settings_change_avant_la_revalidation_est_remis(monde, enfants, moment):
    """U1 : ce que la premiere passe a lu ne compte pas ; la copie porte le dernier."""
    monde.preparer_puis_liberer()
    enfant = lancer_echange(monde, enfants, moment)
    reglage = monde.config / "settings.json"
    reglage.write_text('{"tardif": 1}')
    enfant.dire("suite\n")
    assert enfant.ligne().split()[0] == "accepte"
    assert enfant.finir() == 0
    assert reglage.read_text() == rendre_settings_utilisateur()
    copie = monde.config / "sophia-reglages-ecartes.1"
    assert copie.read_text() == '{"tardif": 1}'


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


# --- V0-2a : le journal --------------------------------------------------


def verifier_le_journal(monde, journal):
    return verifier_journal(
        journal,
        execution=monde.execution,
        lecteur=monde.lecteur,
        config=monde.config,
        depot=monde.depot,
        home=monde.home,
    )


def test_un_journal_distinct_et_inexistant_passe_la_verification_sans_rien_creer(
    monde,
):
    monde.retirer_journal()
    assert verifier_le_journal(monde, monde.journal) == monde.journal
    assert not monde.journal.exists()


def test_un_repertoire_du_journal_absent_est_refuse_par_le_geste_root_sans_rien_creer(
    monde,
):
    # P5 : le lanceur ne cree plus le repertoire du journal ; il nomme le geste root.
    assert os.umask(0o022) == 0o022
    monde.retirer_journal()
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse, match="root") as exc:
        monde.preparer()
    assert "repertoire du journal absent" in str(exc.value)
    assert "0700" in str(exc.value)
    assert not monde.journal.exists()
    # SL4a1 : le Lecteur, le magasin et les sorties s'ecrivent avant le journal.
    autorises = {
        str(r)
        for r in (
            monde.execution,
            monde.config,
            monde.lecteur,
            monde.magasin,
            monde.sorties,
        )
    }
    nouveaux = set(monde.arbre(monde.racine)) - set(avant)
    assert not {n for n in nouveaux if "journal" in Path(n).name}
    assert not [n for n in nouveaux if not any(n.startswith(a) for a in autorises)], (
        nouveaux
    )


def endroits_interdits(monde):
    """Chaque chemin recoupe execution, config, depot ou home : egal, parent, enfant."""
    return {
        "egal_execution": monde.execution,
        "enfant_execution": monde.execution / "journal",
        "petit_enfant_execution": monde.execution / "a" / "b",
        "parent_execution": monde.srv,
        "grand_parent_execution": monde.racine,
        "egal_config": monde.config,
        "enfant_config": monde.config / "journal",
        "egal_depot": monde.depot,
        "enfant_depot": monde.depot / "journal",
        "egal_home": monde.home,
        "enfant_home": monde.home / "journal",
        "parent_du_home": monde.home.parent,
        "parent_du_depot": monde.depot.parent,
    }


@pytest.mark.parametrize(
    "cas",
    [
        "egal_execution", "enfant_execution", "petit_enfant_execution",
        "parent_execution", "grand_parent_execution", "egal_config",
        "enfant_config", "egal_depot", "enfant_depot", "egal_home", "enfant_home",
        "parent_du_home", "parent_du_depot",
    ],
)  # fmt: skip
def test_un_journal_qui_recoupe_execution_config_depot_ou_home_est_refuse(monde, cas):
    journal = endroits_interdits(monde)[cas]
    with pytest.raises(LancementRefuse):
        verifier_le_journal(monde, journal)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer(journal=journal)
    assert monde.arbre(monde.racine) == avant


@pytest.mark.parametrize("cible", ["execution", "depot", "home", "config"])
def test_un_journal_lien_vers_un_endroit_interdit_est_refuse_sans_rien_ecrire(
    monde, cible
):
    vers = {
        "execution": monde.execution,
        "depot": monde.depot,
        "home": monde.home,
        "config": monde.config,
    }[cible]
    vers.mkdir(parents=True, exist_ok=True)
    lien = monde.srv / "lien-journal"
    lien.symlink_to(vers)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse):
        monde.preparer(journal=lien)
    assert monde.arbre(monde.racine) == avant


def test_un_journal_dont_un_parent_est_un_lien_vers_le_depot_est_refuse(monde):
    (monde.srv / "lien").symlink_to(monde.depot)
    with pytest.raises(LancementRefuse):
        monde.preparer(journal=monde.srv / "lien" / "journal")
    assert not (monde.depot / "journal").exists()


def test_un_journal_en_lien_vers_un_repertoire_sain_est_resolu_comme_le_config(monde):
    reel = monde.srv / "reel"
    reel.mkdir()
    reel.chmod(0o700)
    lien = monde.srv / "lien-journal"
    lien.symlink_to(reel)
    assert verifier_le_journal(monde, lien) == reel
    lancement = monde.preparer(journal=lien)
    reglages = (monde.execution / ".claude" / "settings.json").read_text()
    assert str(reel) in reglages
    assert str(lien) not in reglages
    assert lancement.verrou >= 0


@pytest.mark.parametrize("forme", ["fichier", "fifo"])
def test_un_journal_qui_n_est_pas_un_repertoire_est_refuse(monde, forme):
    monde.retirer_journal()
    if forme == "fichier":
        monde.journal.write_text("x")
    else:
        os.mkfifo(monde.journal)
    with pytest.raises(LancementRefuse):
        verifier_le_journal(monde, monde.journal)
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.srv) == avant


@pytest.mark.parametrize("droits", [0o720, 0o702, 0o722, 0o770, 0o777], ids=oct)
def test_un_journal_inscriptible_par_un_tiers_est_refuse(monde, droits):
    preexistant(monde.journal, droits)
    with pytest.raises(LancementRefuse):
        verifier_le_journal(monde, monde.journal)
    avant = monde.arbre(monde.execution, monde.config)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.execution, monde.config) == avant
    assert mode(monde.journal) == droits


def test_le_repertoire_du_journal_pose_par_root_reste_0700_et_vide_sous_umask_022(
    monde,
):
    assert os.umask(0o022) == 0o022
    monde.preparer()
    assert mode(monde.journal) == 0o700
    assert monde.journal.is_dir() and not monde.journal.is_symlink()
    # M-b1 : le fichier pose par root, que preparer n'a pas touche.
    (fichier,) = monde.journal.iterdir()
    assert fichier.name == "journal.jsonl" and fichier.read_bytes() == b""


def test_un_journal_aux_parents_manquants_est_refuse_sans_rien_creer(monde):
    # P5 : plus de creation des parents manquants (ancien banc « prives aussi »).
    journal = monde.srv / "a" / "b" / "journal"
    with pytest.raises(LancementRefuse, match="root"):
        monde.preparer(journal=journal)
    assert not (monde.srv / "a").exists()


@pytest.mark.parametrize("droits", [0o755, 0o750, 0o705], ids=oct)
def test_un_journal_lisible_par_un_tiers_est_ferme_en_0700(monde, droits):
    preexistant(monde.journal, droits)
    assert verifier_le_journal(monde, monde.journal) == monde.journal
    assert mode(monde.journal) == droits  # la verification n'ecrit rien
    monde.preparer_puis_liberer()
    assert mode(monde.journal) == 0o700


def test_un_journal_existant_garde_son_contenu_et_son_mode_0700(monde):
    preexistant(monde.journal, 0o700)
    fichier = monde.journal / "journal.jsonl"
    fichier.write_bytes(b"ligne\n")
    fichier.chmod(0o600)
    monde.preparer_puis_liberer()
    assert fichier.read_bytes() == b"ligne\n"
    assert mode(fichier) == 0o600
    assert mode(monde.journal) == 0o700


def test_le_lancement_deux_fois_avec_journal_est_idempotent(monde):
    monde.preparer_puis_liberer()
    premier = monde.arbre(monde.execution, monde.config, monde.journal)
    monde.preparer_puis_liberer()
    assert monde.arbre(monde.execution, monde.config, monde.journal) == premier


def test_un_refus_d_un_autre_chemin_ne_cree_pas_le_journal(monde):
    monde.retirer_journal()
    monde.execution.mkdir()
    (monde.execution / "intrus").write_text("x")
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert not monde.journal.exists()


def test_un_journal_hors_de_tout_n_ajoute_rien_au_depot_ni_au_home(monde):
    avant = monde.arbre(monde.depot, monde.home)
    monde.preparer()
    assert monde.arbre(monde.depot, monde.home) == avant


def test_un_journal_change_entre_deux_verifications_est_refuse_sous_le_verrou(
    monde, monkeypatch
):
    """Le journal est reverifie sous le verrou, comme execution et config."""
    reel = lanceur.verifier_journal
    appels = []

    def change(journal, **kw):
        appels.append(journal)
        if len(appels) == 2:  # la seconde passe est celle du verrou
            return reel(journal.parent / "autre", **kw)
        return reel(journal, **kw)

    monkeypatch.setattr(lanceur, "verifier_journal", change)
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse, match="chemins changes"):
        monde.preparer()
    assert len(appels) == 2
    apres = monde.arbre(monde.srv)
    assert {k: v for k, v in apres.items() if k.startswith(str(monde.journal))} == {
        k: v for k, v in avant.items() if k.startswith(str(monde.journal))
    }
    assert not (monde.srv / "autre").exists()


def test_les_reglages_ecrits_portent_les_chemins_resolus_et_la_commande_du_crochet(
    monde,
):
    monde.preparer()
    reglages = json.loads((monde.execution / ".claude" / "settings.json").read_text())
    attendu = list(commande_crochet())
    for evenement, entrees in reglages["hooks"].items():
        (crochet,) = entrees[0]["hooks"]
        assert crochet["command"] == attendu[0]
        assert crochet["args"][: len(attendu) - 1] == attendu[1:]
        assert crochet["args"][len(attendu) - 1] == evenement
        # SL2b : le lanceur ecrit le profil sophia, son crochet attend sophia.
        # SL5b2 : seul SessionStart porte en plus --sorties (resolu).
        fin = [
            "--execution",
            str(monde.execution),
            "--journal",
            str(monde.journal),
            "--principal",
            "sophia",
        ]
        if evenement == "SessionStart":
            fin += ["--sorties", str(monde.sorties)]
        assert crochet["args"][-len(fin) :] == fin


def test_main_passe_le_journal_au_lancement_et_le_cree(
    monde, faux_moteur, depot_et_home_factices
):
    with pytest.raises(Exec):
        main(arguments(monde))
    assert mode(monde.journal) == 0o700
    reglages = (monde.execution / ".claude" / "settings.json").read_text()
    assert str(monde.journal) in reglages


def test_main_refuse_un_journal_dans_le_depot_en_rendant_1_sans_executer(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    code = main(arguments(monde, **{"--journal": str(monde.depot / "journal")}))
    assert code == 1
    assert capsys.readouterr().err.startswith("sophia")
    assert faux_moteur["exec"] == []
    assert not (monde.depot / "journal").exists()


# --- V0-2a : commande du crochet -----------------------------------------


def test_la_commande_du_crochet_est_l_interpreteur_courant_non_resolu():
    assert commande_crochet() == (
        sys.executable,
        "-I",
        "-m",
        "sophia.crochet_claude_code",
    )


def test_la_commande_du_crochet_ne_resout_pas_le_lien_de_l_interpreteur(
    tmp_path, monkeypatch
):
    lien = tmp_path / "venv" / "bin" / "python"
    lien.parent.mkdir(parents=True)
    lien.symlink_to(Path(sys.executable).resolve())
    monkeypatch.setattr(sys, "executable", str(lien))
    assert commande_crochet()[0] == str(lien)
    assert commande_crochet()[0] != str(lien.resolve())


@pytest.mark.parametrize("executable", ["", None, "python3", "bin/python", "./python"])
def test_une_commande_de_crochet_sans_interpreteur_absolu_est_refusee(
    monkeypatch, executable
):
    monkeypatch.setattr(sys, "executable", executable)
    with pytest.raises(LancementRefuse):
        commande_crochet()


def test_un_interpreteur_relatif_refuse_le_lancement_sans_rien_ecrire(
    monde, monkeypatch
):
    monkeypatch.setattr(sys, "executable", "python3")
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    assert monde.arbre(monde.srv) == avant


# --- SL4b1a (D19 c) : version EXACTE du moteur -----------------------------
#
# Le contrat : seule la derniere version mesuree sur la VM (2.1.322) est acceptee ;
# toute autre, superieure comprise, est refusee, avec un message qui nomme la version
# lue et l'attendue. Le format accepte ne change pas.


@pytest.mark.parametrize(
    "texte",
    ["2.1.322", "2.1.322 (Claude Code)", "2.1.322\n", "  2.1.322 (Claude Code)\n"],
)
def test_la_version_exacte_attendue_est_acceptee(texte):
    assert verifier_version_moteur(texte) == (2, 1, 322)


@pytest.mark.parametrize(
    "texte",
    [
        "2.1.321",
        "2.1.323",
        "2.1.319 (Claude Code)",
        "2.1.295",
        "2.1.1000",
        "2.2.0",
        "2.10.0",
        "3.0.0",
        "10.0.0",
        "2.1.0",
        "2.0.999",
        "1.99.9999",
        "0.0.0",
    ],
)
def test_toute_autre_version_est_refusee_superieure_comprise(texte):
    with pytest.raises(LancementRefuse):
        verifier_version_moteur(texte)


@pytest.mark.parametrize(
    "texte,lue", [("2.1.323", "2.1.323"), ("2.1.321 (Claude Code)", "2.1.321")]
)
def test_le_refus_de_version_nomme_la_lue_et_l_attendue(texte, lue):
    with pytest.raises(LancementRefuse) as e:
        verifier_version_moteur(texte)
    message = str(e.value)
    assert lue in message
    assert "2.1.322" in message


def test_il_n_y_a_plus_de_version_minimale():
    # Pas deux regles : un plancher a cote de l'exacte laisserait croire que les
    # versions superieures passent.
    assert not hasattr(lanceur, "VERSION_MOTEUR_MIN")


@pytest.mark.parametrize(
    "texte",
    [
        "",
        " ",
        "\n",
        "claude",
        "abc",
        "2",
        "2.1",
        "2.1.",
        ".2.1.319",
        "2..319",
        "2.1.x",
        "2.1.319.1",
        "v2.1.319",
        "-2.1.319",
        "+2.1.319",
        "2.1.-1",
        "2,1,319",
        "2.1.319-beta",
        "2.1.319\n(Claude Code)",
        "2.1.319;rm",
        "Claude Code 2.1.319",
        "2.1.3 19",
        "\u0662.1.319",  # chiffre arabo-indien : pas un chiffre ASCII
        "２.１.３１９",  # chiffres pleine chasse
        "2.1.319\x00",
        "9" * 7 + ".0.0",
    ],
    ids=ascii,
)
def test_une_version_malformee_est_refusee(texte):
    with pytest.raises(LancementRefuse):
        verifier_version_moteur(texte)


@pytest.mark.parametrize("valeur", [None, 2, b"2.1.319", (2, 1, 319), 2.1])
def test_une_version_qui_n_est_pas_une_chaine_est_refusee(valeur):
    with pytest.raises(LancementRefuse):
        verifier_version_moteur(valeur)


# --- K10 : la version du moteur, lue sous le verrou ------------------------
#
# Les faux moteurs sont des scripts sh ecrits dans tmp_path : aucun vrai `claude`.
# Le delai est reduit par monkeypatch, pour que le banc reste court.

PATH_OUTILS = "/usr/bin:/bin"
BORNE_BANC_S = 3.0


def moteur_sh(chemin: Path, corps: str) -> str:
    chemin.write_text(f"#!/bin/sh\n{corps}\n")
    chemin.chmod(0o755)
    return str(chemin)


def lire(moteur: str, tmp_path: Path, **environnement):
    execution = tmp_path / "exec"
    execution.mkdir(exist_ok=True)
    env = {"PATH": PATH_OUTILS, **environnement}
    return lanceur.lire_version_moteur(moteur, env, execution)


def test_une_version_valide_est_lue_telle_quelle(tmp_path):
    moteur = moteur_sh(tmp_path / "m", f"echo '{VERSION_VALIDE}'")
    sortie = lire(moteur, tmp_path)
    assert verifier_version_moteur(sortie) == (2, 1, 322)


def test_une_sortie_de_256_octets_exactement_est_acceptee(tmp_path):
    moteur = moteur_sh(
        tmp_path / "m", "printf '2.1.322 '; head -c 248 /dev/zero | tr '\\0' a"
    )
    assert len(lire(moteur, tmp_path).encode()) == 256


def test_une_sortie_de_257_octets_est_refusee(tmp_path):
    moteur = moteur_sh(
        tmp_path / "m", "printf '2.1.322 '; head -c 249 /dev/zero | tr '\\0' a"
    )
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)


def test_une_sortie_sans_fin_est_refusee_vite_et_le_moteur_est_tue(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(lanceur, "DELAI_VERSION_S", 2.0)
    temoin = tmp_path / "pid"
    moteur = moteur_sh(tmp_path / "m", f"echo $$ > {temoin}\nexec yes")
    debut = time.monotonic()
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)
    assert time.monotonic() - debut < BORNE_BANC_S
    with pytest.raises(ProcessLookupError):
        os.kill(int(temoin.read_text()), 0)


def test_un_moteur_qui_ne_repond_pas_est_refuse_a_l_echeance_et_tue(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(lanceur, "DELAI_VERSION_S", 0.3)
    temoin = tmp_path / "pid"
    moteur = moteur_sh(tmp_path / "m", f"echo $$ > {temoin}\nexec sleep 30")
    debut = time.monotonic()
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)
    assert time.monotonic() - debut < BORNE_BANC_S
    with pytest.raises(ProcessLookupError):
        os.kill(int(temoin.read_text()), 0)


def test_un_moteur_qui_ecrit_la_version_puis_ne_finit_pas_est_refuse(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(lanceur, "DELAI_VERSION_S", 0.3)
    moteur = moteur_sh(tmp_path / "m", f"echo '{VERSION_VALIDE}'\nexec sleep 30")
    debut = time.monotonic()
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)
    assert time.monotonic() - debut < BORNE_BANC_S


def test_une_sortie_non_ascii_est_refusee(tmp_path):
    moteur = moteur_sh(tmp_path / "m", "printf '2.1.322 \\303\\251\\n'")
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)


@pytest.mark.parametrize("code", [1, 2, 99, 127])
def test_un_code_de_sortie_non_nul_est_refuse_meme_avec_une_version_valide(
    tmp_path, code
):
    moteur = moteur_sh(tmp_path / "m", f"echo '{VERSION_VALIDE}'\nexit {code}")
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)


def test_un_moteur_tue_par_un_signal_est_refuse(tmp_path):
    moteur = moteur_sh(tmp_path / "m", f"echo '{VERSION_VALIDE}'\nkill -9 $$")
    with pytest.raises(LancementRefuse):
        lire(moteur, tmp_path)


@pytest.mark.parametrize("nom", ["absent", "non_executable", "repertoire"])
def test_un_moteur_qui_ne_se_lance_pas_est_refuse(tmp_path, nom):
    moteur = tmp_path / "m"
    if nom == "non_executable":
        moteur.write_text("#!/bin/sh\necho 2.1.322\n")
        moteur.chmod(0o644)
    elif nom == "repertoire":
        moteur.mkdir()
    with pytest.raises(LancementRefuse):
        lire(str(moteur), tmp_path)


def test_l_appel_se_fait_avec_l_environnement_donne_et_le_repertoire_d_execution(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SOPHIA_FUITE", "oui")
    sortie = tmp_path / "vu"
    moteur = moteur_sh(
        tmp_path / "m",
        f'{{ pwd; echo "$CLAUDE_CONFIG_DIR"; echo "${{SOPHIA_FUITE-absente}}"; '
        f'echo "$1"; }} > {sortie}\necho {VERSION_VALIDE.split()[0]}',
    )
    execution = tmp_path / "exec"
    execution.mkdir()
    env = {"PATH": PATH_OUTILS, "CLAUDE_CONFIG_DIR": "/srv/config-du-banc"}
    lanceur.lire_version_moteur(moteur, env, execution)
    cwd, config, fuite, argument = sortie.read_text().splitlines()
    assert os.path.realpath(cwd) == os.path.realpath(execution)
    assert config == "/srv/config-du-banc"
    assert fuite == "absente"
    assert argument == "--version"


# Ce que preparer_lancement fait de la sortie lue : version autre que l'attendue ou
# illisible n'est jamais lance.


def moteur_de_monde(monde, corps: str):
    moteur_sh(monde.moteur, corps)


@pytest.mark.parametrize(
    "version", ["2.1.294", "2.0.999", "1.9.9", "2.1.0 (Claude Code)"]
)
def test_un_moteur_trop_ancien_refuse_le_lancement(monde, version):
    moteur_de_monde(monde, f"echo '{version}'")
    with pytest.raises(LancementRefuse):
        monde.preparer()


@pytest.mark.parametrize("version", ["moteur", "", "v2.1.319", "2.1", "2.1.319x"])
def test_une_version_illisible_refuse_le_lancement(monde, version):
    moteur_de_monde(monde, f"echo '{version}'")
    with pytest.raises(LancementRefuse):
        monde.preparer()


def test_un_moteur_qui_echoue_a_repondre_refuse_le_lancement(monde):
    moteur_de_monde(monde, f"echo '{VERSION_VALIDE}'\nexit 7")
    with pytest.raises(LancementRefuse):
        monde.preparer()


@pytest.mark.parametrize("version", ["2.1.322", "2.1.322 (Claude Code)"])
def test_la_version_attendue_est_acceptee(monde, version):
    moteur_de_monde(monde, f"echo '{version}'")
    lancement = monde.preparer()
    assert lancement.commande[0] == str(monde.moteur)


@pytest.mark.parametrize(
    "version",
    ["2.1.295", "2.1.319", "2.1.321", "2.1.323", "2.2.0", "3.0.0 (Claude Code)"],
)
def test_une_autre_version_arrete_le_lancement_et_rend_le_verrou(monde, version):
    moteur_de_monde(monde, f"echo '{version}'")
    with pytest.raises(LancementRefuse):
        monde.preparer()
    moteur_de_monde(monde, f"echo '{VERSION_VALIDE}'")
    monde.preparer()


def test_un_refus_de_version_rend_le_verrou(monde):
    moteur_de_monde(monde, "echo '1.0.0'")
    with pytest.raises(LancementRefuse):
        monde.preparer()
    moteur_de_monde(monde, f"echo '{VERSION_VALIDE}'")
    monde.preparer()  # le verrou n'est pas reste pris par l'echec.


def test_la_version_est_lue_avec_l_environnement_construit_et_apres_le_profil(monde):
    vus = []

    def lecteur(moteur, environnement, repertoire):
        vus.append(
            (
                moteur,
                dict(environnement),
                repertoire,
                (monde.execution / ".claude" / "settings.json").is_file(),
                monde.journal.is_dir(),
            )
        )
        return VERSION_VALIDE

    lancement = monde.preparer(version_moteur=lecteur)
    ((moteur, env, repertoire, profil_ecrit, journal_pret),) = vus
    assert moteur == str(monde.moteur)
    assert env == dict(lancement.environnement)
    assert env["CLAUDE_CONFIG_DIR"] == str(monde.config)
    assert repertoire == monde.execution
    assert profil_ecrit and journal_pret


@pytest.mark.parametrize("refus", ["tard", "illisible", "ancien"])
def test_une_version_injectee_inacceptable_refuse_le_lancement(monde, refus):
    def lecteur(*_):
        if refus == "tard":
            raise LancementRefuse("delai")
        return {"illisible": "?", "ancien": "2.1.294"}[refus]

    with pytest.raises(LancementRefuse):
        monde.preparer(version_moteur=lecteur)


def test_main_ne_lance_pas_un_moteur_trop_ancien(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    code = main(arguments(monde), version_moteur=lambda *_: "2.1.294")
    assert code == 1
    assert faux_moteur["exec"] == []
    assert capsys.readouterr().err.startswith("sophia : ")


def test_main_lit_la_vraie_version_du_moteur_par_defaut(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    moteur_de_monde(monde, "echo '2.1.1'")
    assert main(arguments(monde)) == 1
    assert faux_moteur["exec"] == []


# --- V0-2a, H1 : journal en ajout seul, parent ferme -----------------------------
#
# Ces bancs appellent `exiger_journal_protege` et `lire_attributs_fs` pour de vrai
# (sans la fausse protection de `monde`) : le parent « non inscriptible » est un
# repertoire du banc en 0o555. Root ignore les droits : les bancs sont alors sautes.

sans_root = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ecrit malgre les droits du parent"
)


@pytest.fixture
def protege(tmp_path):
    """`parent/journal/journal.jsonl` (0600), parent ferme en ecriture au compte."""
    parent = tmp_path / "srv"
    journal = parent / "journal"
    journal.mkdir(parents=True, mode=0o700)
    fichier = journal / "journal.jsonl"
    fichier.touch(mode=0o600)
    parent.chmod(0o555)
    yield journal
    parent.chmod(0o700)


def avec_append(_fichier):
    return FS_APPEND_FL


def test_les_constantes_ioctl_sont_celles_de_linux_fs_h_sur_x86_64():
    # <linux/fs.h> : FS_IOC_GETFLAGS = _IOR('f', 1, long) = 0x80086601 (long = 8
    # octets) ; FS_APPEND_FL = 0x00000020.
    assert FS_IOC_GETFLAGS == 0x80086601
    assert FS_APPEND_FL == 0x20


def test_lire_attributs_fs_reel_rend_un_entier_sans_append_ou_un_refus_explicite(
    tmp_path,
):
    fichier = tmp_path / "ordinaire"
    fichier.write_bytes(b"x")
    try:
        attributs = lire_attributs_fs(fichier)
    except OSError as erreur:
        assert erreur.errno in (errno.ENOTTY, errno.EOPNOTSUPP, errno.ENOSYS)
        pytest.skip(f"le systeme de fichiers du banc n'a pas l'ioctl : {erreur}")
    assert type(attributs) is int
    assert not attributs & FS_APPEND_FL


def test_lire_attributs_fs_refuse_ce_qui_n_est_pas_un_fichier_ordinaire(tmp_path):
    cible = tmp_path / "cible"
    cible.write_bytes(b"x")
    lien = tmp_path / "lien"
    lien.symlink_to(cible)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for refuse in (lien, fifo, tmp_path):
        with pytest.raises(OSError):
            lire_attributs_fs(refuse)


@sans_root
def test_journal_protege_nominal_est_accepte(protege):
    vus = []

    parents = []

    def lire(fichier):
        vus.append(fichier)
        return FS_APPEND_FL

    def parent_a_root(parent):
        # Ce que `modifiable_par_le_compte` rendrait d'un parent a root en 0755 (K18).
        parents.append(parent)
        return False

    assert (
        exiger_journal_protege(
            protege, lire_attributs=lire, parent_modifiable=parent_a_root
        )
        is None
    )
    assert vus == [protege / "journal.jsonl"]
    assert parents == [protege.parent]


@sans_root
def test_d_autres_drapeaux_avec_append_sont_acceptes(protege):
    exiger_journal_protege(
        protege,
        lire_attributs=lambda f: FS_APPEND_FL | 0x80000,
        parent_modifiable=lambda p: False,
    )


@sans_root
def test_un_journal_absent_est_refuse_par_le_geste_root_sans_etre_cree(protege):
    fichier = protege / "journal.jsonl"
    fichier.unlink()
    with pytest.raises(LancementRefuse, match="root") as exc:
        exiger_journal_protege(protege)
    assert "chattr +a" in str(exc.value)
    assert not fichier.exists()
    assert list(protege.iterdir()) == []


@sans_root
@pytest.mark.parametrize("attributs", [0, 0x10, 0x80000, FS_APPEND_FL << 1])
def test_un_journal_sans_append_only_est_refuse_par_le_geste_root(protege, attributs):
    with pytest.raises(LancementRefuse, match="root") as exc:
        exiger_journal_protege(protege, lire_attributs=lambda f: attributs)
    assert "chattr +a" in str(exc.value)


@sans_root
@pytest.mark.parametrize("panne", [PermissionError, OSError, IsADirectoryError])
def test_des_attributs_illisibles_sont_un_refus(protege, panne):
    def lire(fichier):
        raise panne(errno.EIO, "panne du banc")

    with pytest.raises(LancementRefuse) as exc:
        exiger_journal_protege(protege, lire_attributs=lire)
    assert str(protege / "journal.jsonl") in str(exc.value)


@sans_root
def test_un_lien_symbolique_a_la_place_du_journal_est_refuse(protege, tmp_path):
    ailleurs = tmp_path / "ailleurs.jsonl"
    ailleurs.touch(mode=0o600)
    (protege.parent).chmod(0o755)
    (protege / "journal.jsonl").unlink()
    (protege / "journal.jsonl").symlink_to(ailleurs)
    protege.parent.chmod(0o555)
    # lire_attributs_fs reel : O_NOFOLLOW. Meme un faux qui dirait « append » pour
    # la cible ne doit pas etre atteint par le lien.
    with pytest.raises(LancementRefuse):
        exiger_journal_protege(protege)


@sans_root
@pytest.mark.parametrize("droits", [0o570, 0o507, 0o577, 0o520, 0o502, 0o575], ids=oct)
def test_un_parent_inscriptible_par_le_groupe_ou_les_autres_est_refuse(protege, droits):
    protege.parent.chmod(droits)
    with pytest.raises(LancementRefuse, match="root"):
        exiger_journal_protege(protege, lire_attributs=avec_append)


@sans_root
@pytest.mark.parametrize("droits", [0o700, 0o755, 0o775, 0o777], ids=oct)
def test_un_parent_inscriptible_par_le_compte_est_refuse(protege, droits):
    protege.parent.chmod(droits)
    with pytest.raises(LancementRefuse, match="root"):
        exiger_journal_protege(protege, lire_attributs=avec_append)


def test_preparer_lancement_appelle_la_protection_sous_verrou_apres_preparer_journal(
    monde, depot_et_home_factices
):
    vu = {}

    def lire(fichier):
        vu["fichier"] = fichier
        vu["journal_existe"] = monde.journal.is_dir()
        vu["mode"] = mode(monde.journal)
        with pytest.raises(LancementRefuse):
            prendre_verrou(monde.execution)  # le verrou est tenu
        vu["profil_ecrit"] = (monde.execution / ".claude").exists()
        return FS_APPEND_FL

    lancement = monde.preparer_puis_liberer(lire_attributs=lire)
    assert lancement is not None
    assert vu == {
        "fichier": monde.journal / "journal.jsonl",
        "journal_existe": True,
        "mode": 0o700,
        "profil_ecrit": True,
    }


@pytest.mark.parametrize("attributs", [0, 0x10])
def test_preparer_lancement_refuse_un_journal_sans_append_et_rend_le_verrou(
    monde, depot_et_home_factices, attributs
):
    with pytest.raises(LancementRefuse, match="root"):
        monde.preparer(lire_attributs=lambda f: attributs)
    os.close(prendre_verrou(monde.execution))  # verrou rendu apres le refus


def test_preparer_lancement_refuse_si_la_lecture_des_attributs_echoue(
    monde, depot_et_home_factices
):
    def lire(fichier):
        raise PermissionError(errno.EACCES, "banc")

    with pytest.raises(LancementRefuse):
        monde.preparer(lire_attributs=lire)
    os.close(prendre_verrou(monde.execution))


def test_preparer_lancement_refuse_un_journal_absent_et_ne_le_cree_pas(
    monde, depot_et_home_factices
):
    def lire(fichier):
        raise FileNotFoundError(errno.ENOENT, "absent")

    (monde.journal / "journal.jsonl").unlink()  # M-b1 : `Monde` le pose
    with pytest.raises(LancementRefuse, match="root"):
        monde.preparer(lire_attributs=lire)
    assert not (monde.journal / "journal.jsonl").exists()


def test_preparer_lancement_ne_lance_pas_le_moteur_si_la_protection_refuse(
    monde, depot_et_home_factices
):
    appels = []
    with pytest.raises(LancementRefuse):
        monde.preparer(
            lire_attributs=lambda f: 0,
            version_moteur=lambda *a: appels.append(a) or VERSION_VALIDE,
        )
    assert appels == []


# --- V0-2a, T5 (cas 1) : l'objet controle est-il celui qu'ecrit le crochet ? -------
#
# Le lanceur controle `journal/journal.jsonl` une fois, avant le moteur ; le crochet
# l'ouvre ensuite par son chemin, a chaque appel. Rien ne transmet st_dev/st_ino de
# l'un a l'autre : l'identite tient au noyau (fichier en ajout seul, parent ferme au
# compte), pas au code. Ces bancs etablissent ce qui tient et ce qui n'est garde par
# personne d'autre que le noyau.


def _journaux_des_crochets(execution):
    reglages = json.loads((execution / ".claude" / "settings.json").read_text())
    vus = set()
    for groupes in reglages["hooks"].values():
        for groupe in groupes:
            for crochet in groupe["hooks"]:
                args = crochet["args"]
                vus.add(args[args.index("--journal") + 1])
    return vus


def test_chaque_crochet_recoit_le_repertoire_controle_meme_donne_par_un_alias(
    monde, depot_et_home_factices
):
    # Un alias (lien sur un ancetre) se resout avant le controle : le chemin que
    # les crochets ouvriront est exactement celui dont le fichier a ete controle.
    alias = monde.racine / "alias"
    alias.symlink_to(monde.srv)
    vus = []

    def lire(fichier):
        vus.append(fichier)
        return FS_APPEND_FL

    monde.preparer_puis_liberer(journal=alias / "journal", lire_attributs=lire)
    assert vus == [monde.journal / "journal.jsonl"]
    assert _journaux_des_crochets(monde.execution) == {str(monde.journal)}


@sans_root
def test_parent_ferme_le_compte_ne_renomme_ni_ne_remplace_le_repertoire_du_journal(
    protege, tmp_path
):
    # (b) du contrat, par le noyau et non par un faux : parent en 0o555 reel. Le
    # lanceur, lui, refuse ce parent (au compte, K18) : le parent « a root » s'injecte.
    exiger_journal_protege(
        protege, lire_attributs=avec_append, parent_modifiable=lambda p: False
    )
    parent = protege.parent
    ailleurs = tmp_path / "ailleurs"
    ailleurs.mkdir(mode=0o700)
    with pytest.raises(PermissionError):
        os.rename(protege, parent / "ancien")
    with pytest.raises(PermissionError):
        os.rename(ailleurs, protege)
    with pytest.raises(PermissionError):
        os.rename(protege, tmp_path / "deplace")
    with pytest.raises(PermissionError):
        os.symlink(ailleurs, parent / "autre")
    assert (protege / "journal.jsonl").is_file()


DELEGATION = json.dumps(
    {
        "session_id": "5e5510e0-0000-4000-8000-000000000001",
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": "/tmp",
        "permission_mode": "dontAsk",
        "hook_event_name": "PreToolUse",
        "tool_name": "Agent",
        "tool_input": {
            "description": "lire",
            "prompt": "lis le releve",
            # V0-2b2b SL1 : le Lecteur n'est plus un delegue ; `run_in_background`
            # au booleen `false` est exige (D1).
            "subagent_type": "comptable",
            "run_in_background": False,
        },
        "tool_use_id": "toolu_01ABC",
        "agent_type": "sophia",
    }
).encode()


@pytest.fixture
def append_sur():
    """Fabrique de lectures d'attributs ou seul l'objet `fichier` (son st_dev,
    st_ino) porte +a : ce que root aurait pose. Un objet mis a sa place ne l'a pas.

    L'objet pose est tenu ouvert (O_PATH) jusqu'a la fin du banc : sans cela, un
    fichier supprime libere son inode, que ext4 redonne aussitot au fichier cree a sa
    place (meme st_ino) ; le faux lui preterait alors +a et le banc permettrait
    (vu en CI, run 42551471424 ; tmpfs, lui, ne reutilise pas le numero).

    La garde se ferme au teardown, pas a la recolte de la lecture : tenue par un
    cycle (trace d'exception, monkeypatch), elle se fermait quand passait le
    ramasse-miettes, au milieu d'un banc ulterieur dont elle faussait l'instantane
    de descripteurs."""
    gardes = []

    def fabriquer(fichier):
        garde = os.open(fichier, os.O_PATH)
        gardes.append(garde)
        pose = os.fstat(garde)

        def lire(descripteur):
            return FS_APPEND_FL if os.path.samestat(os.fstat(descripteur), pose) else 0

        return lire

    yield fabriquer
    for garde in gardes:
        os.close(garde)


def pre_delegation(execution, journal, lire_attributs):
    return cc.traiter(
        "PreToolUse",
        DELEGATION,
        execution=execution,
        journal=journal,
        principal="sophia",
        lire_attributs=lire_attributs,
    )


@sans_root
def test_un_fichier_remplace_apres_le_controle_est_refuse_par_le_crochet(
    protege, journal_prive, append_sur
):
    """T5-2 requalifie (decision P1) : le crochet relit +a sur ce qu'il ouvre ; un
    fichier mis a la place de celui que root a pose est refuse (code 2), rien n'y
    est ecrit."""
    fichier = protege / "journal.jsonl"
    lire = append_sur(fichier)
    exiger_journal_protege(
        protege, lire_attributs=avec_append, parent_modifiable=lambda p: False
    )
    assert pre_delegation(protege.parent, protege, lire).code == 0  # temoin
    assert len(fichier.read_bytes().splitlines()) == 1
    fichier.unlink()  # sous chattr +a : EPERM
    journal_prive(protege)
    issue = pre_delegation(protege.parent, protege, lire)
    assert (issue.code, issue.stderr) == (2, "sophia: refus journal_indisponible")
    assert fichier.read_bytes() == b""


# FS_IOC_SETFLAGS = _IOW('f', 2, long) ; seul root (CAP_LINUX_IMMUTABLE) le passe.
FS_IOC_SETFLAGS = (1 << 30) | (struct.calcsize("l") << 16) | (ord("f") << 8) | 2


@pytest.mark.skipif(os.geteuid() != 0, reason="seul root pose l'attribut ajout seul")
def test_sous_ajout_seul_reel_le_fichier_ne_se_remplace_ni_ne_se_tronque(
    tmp_path, journal_prive
):
    rep = tmp_path / "journal"
    rep.mkdir(mode=0o700)
    fichier = journal_prive(rep)
    fd = os.open(fichier, os.O_RDONLY)
    try:
        try:
            fcntl.ioctl(fd, FS_IOC_SETFLAGS, struct.pack("l", FS_APPEND_FL))
        except OSError as erreur:
            pytest.skip(f"attribut non pose sur ce systeme de fichiers : {erreur}")
        try:
            assert lire_attributs_fs(fichier) & FS_APPEND_FL
            autre = tmp_path / "autre"
            autre.write_bytes(b"")
            for geste in (
                lambda: os.unlink(fichier),
                lambda: os.rename(fichier, rep / "ancien"),
                lambda: os.rename(autre, fichier),
                lambda: os.link(fichier, rep / "second"),
                lambda: os.close(os.open(fichier, os.O_WRONLY | os.O_TRUNC)),
                lambda: os.close(os.open(fichier, os.O_WRONLY)),
            ):
                with pytest.raises(PermissionError):
                    geste()
            issue = cc.traiter(
                "PermissionRequest",
                b"{}",
                execution=tmp_path,
                journal=rep,
                principal="sophia",
            )
            assert issue.code == 0
            assert len(fichier.read_bytes().splitlines()) == 1
        finally:
            fcntl.ioctl(fd, FS_IOC_SETFLAGS, struct.pack("l", 0))
    finally:
        os.close(fd)


# --- V0-2a, T5 (cas 2) : un ancetre, et pas seulement le parent ------------------
#
# Le contrat (decision de la personne sur H1) : refuser si le compte peut renommer
# ou remplacer le repertoire du journal. Renommer n'importe quel ancetre remplace le
# chemin entier : `haut/milieu` se renomme dans `haut` (inscriptible) sans droit
# d'ecriture sur `milieu` (le noyau ne l'exige que pour changer de parent).


@pytest.fixture
def branche(tmp_path):
    """`haut` (0o700, au compte) / `milieu` (0o555) / `srv` (0o555) / `journal`."""
    haut = tmp_path / "haut"
    milieu = haut / "milieu"
    srv = milieu / "srv"
    journal = srv / "journal"
    journal.mkdir(parents=True, mode=0o700)
    (journal / "journal.jsonl").touch(mode=0o600)
    srv.chmod(0o555)
    milieu.chmod(0o555)
    yield journal
    for d in (haut, milieu, srv, haut / "ancien", haut / "ancien" / "srv"):
        if d.is_dir() and not d.is_symlink():
            d.chmod(0o700)


# Decision de la personne sur P1 : PAS de remontee des ancetres. Le lanceur ne
# demande que le parent direct a `parent_modifiable` ; un ancetre inscriptible n'est
# vu qu'a l'ecriture (le journal substitue n'a pas +a : refus, banc qui suit). Ces
# bancs gardent ce comportement assume (anciens xfail strict de T5-1).


def _parents_demandes():
    demandes = []

    def parent_a_root(parent):
        demandes.append(parent)
        return False

    return demandes, parent_a_root


@sans_root
def test_un_grand_parent_inscriptible_par_le_compte_n_est_pas_examine(tmp_path):
    srv = tmp_path / "gp" / "srv"
    journal = srv / "journal"
    journal.mkdir(parents=True, mode=0o700)
    (journal / "journal.jsonl").touch(mode=0o600)
    srv.chmod(0o555)
    demandes, parent_a_root = _parents_demandes()
    try:
        exiger_journal_protege(
            journal, lire_attributs=avec_append, parent_modifiable=parent_a_root
        )
    finally:
        srv.chmod(0o700)
    assert demandes == [srv]


@sans_root
def test_un_arriere_grand_parent_inscriptible_par_le_compte_n_est_pas_examine(branche):
    demandes, parent_a_root = _parents_demandes()
    exiger_journal_protege(
        branche, lire_attributs=avec_append, parent_modifiable=parent_a_root
    )
    assert demandes == [branche.parent]


@sans_root
@pytest.mark.parametrize("droits", [0o575, 0o557], ids=oct)
def test_un_ancetre_inscriptible_par_le_groupe_ou_les_autres_n_est_pas_examine(
    branche, droits
):
    haut = branche.parent.parent.parent
    haut.chmod(droits)
    demandes, parent_a_root = _parents_demandes()
    try:
        exiger_journal_protege(
            branche, lire_attributs=avec_append, parent_modifiable=parent_a_root
        )
    finally:
        haut.chmod(0o700)
    assert demandes == [branche.parent]


@sans_root
def test_un_journal_vierge_substitue_par_un_ancetre_est_refuse_a_l_ecriture(
    branche, journal_prive, append_sur
):
    """Le chemin d'atteinte de T5-1, par le compte seul (sans root) : le parent ferme
    (0o555) n'empeche pas de renommer l'ancetre et de poser un journal vierge. Depuis
    la decision P1, le crochet le refuse (pas de +a sur l'objet mis a la place) ;
    l'ancien journal reste intact : un deni de service, pas une falsification."""
    haut = branche.parent.parent.parent
    lire = append_sur(branche / "journal.jsonl")
    assert pre_delegation(haut, branche, lire).code == 0  # temoin
    original = (branche / "journal.jsonl").read_bytes()
    assert len(original.splitlines()) == 1
    os.rename(haut / "milieu", haut / "ancien")  # sans ecrire dans `milieu`
    nouveau = haut / "milieu" / "srv" / "journal"
    nouveau.mkdir(parents=True, mode=0o700)
    journal_prive(nouveau)
    assert nouveau == branche
    issue = pre_delegation(haut, branche, lire)
    assert (issue.code, issue.stderr) == (2, "sophia: refus journal_indisponible")
    assert (branche / "journal.jsonl").read_bytes() == b""
    ancien = haut / "ancien" / "srv" / "journal" / "journal.jsonl"
    assert ancien.read_bytes() == original
    assert verifier_chaine(ancien) == 1


# --- V0-2a, T6 : K18 (parent du journal), K19 (message), P5 (rien ne se cree) -------
#
# Contrat (decision P1, implementeur 5, ecart K18 accepte) : le parent du journal est
# refuse s'il est au compte (meme en 0555 : chmod(2)), inscriptible par lui, ou par le
# groupe ou les autres ; un parent a root en 0755 ou moins passe. `parent_modifiable`
# s'injecte. Sans root, un repertoire « a un autre compte » se simule en faisant
# repondre a `os.geteuid` un autre uid : `os.access` reste celui du noyau.


@sans_root
@pytest.mark.parametrize("droits", [0o555, 0o500, 0o700, 0o000], ids=oct)
def test_t6_k18_un_parent_au_compte_est_modifiable_quels_que_soient_ses_droits(
    tmp_path, droits
):
    parent = tmp_path / "parent"
    parent.mkdir()
    parent.chmod(droits)
    try:
        assert lanceur.modifiable_par_le_compte(parent) is True
    finally:
        parent.chmod(0o700)


@sans_root
def test_t6_k18_par_defaut_le_lanceur_refuse_un_parent_au_compte_en_0555(protege):
    assert stat.S_IMODE(os.stat(protege.parent).st_mode) == 0o555
    with pytest.raises(LancementRefuse, match="parent du journal") as exc:
        exiger_journal_protege(protege, lire_attributs=avec_append)
    assert str(protege.parent) in str(exc.value)


@pytest.fixture
def parent_d_un_autre_compte(monkeypatch):
    """Le compte du banc devient, aux yeux de `os.geteuid`, un autre que le
    proprietaire de tmp_path : un repertoire du banc passe pour celui de root."""
    autre = os.geteuid() + 1
    monkeypatch.setattr(os, "geteuid", lambda: autre)


@sans_root
@pytest.mark.parametrize(
    "droits,modifiable",
    [
        (0o555, False),
        (0o755, True),  # inscriptible par le compte (os.access, noyau)
        (0o575, True),  # groupe
        (0o557, True),  # autres
        (0o525, True),
        (0o552, True),
        (0o1777, True),
    ],
    ids=lambda v: oct(v) if isinstance(v, int) and not isinstance(v, bool) else str(v),
)
def test_t6_k18_un_parent_a_un_autre_compte_n_est_modifiable_que_s_il_est_inscriptible(
    protege, parent_d_un_autre_compte, droits, modifiable
):
    protege.parent.chmod(droits)
    assert lanceur.modifiable_par_le_compte(protege.parent) is modifiable
    if modifiable:
        with pytest.raises(LancementRefuse, match="parent du journal"):
            exiger_journal_protege(protege, lire_attributs=avec_append)
    else:
        assert exiger_journal_protege(protege, lire_attributs=avec_append) is None


@sans_root
def test_t6_k18_un_vrai_repertoire_de_root_ferme_n_est_pas_modifiable():
    # Lecture seule des metadonnees de `/` ; rien n'est touche.
    racine = os.stat("/")
    if racine.st_uid != 0 or racine.st_mode & 0o022:
        pytest.skip("/ n'est pas a root en 0755 ou moins sur cette machine")
    assert lanceur.modifiable_par_le_compte(Path("/")) is False


@sans_root
def test_t6_k18_un_repertoire_partage_comme_tmp_est_modifiable():
    tmp = os.stat("/tmp")
    if not tmp.st_mode & 0o002:
        pytest.skip("/tmp n'est pas inscriptible par les autres sur cette machine")
    assert lanceur.modifiable_par_le_compte(Path("/tmp")) is True


def test_t6_k18_un_parent_modifiable_injecte_est_refuse(protege):
    with pytest.raises(LancementRefuse, match="parent du journal"):
        exiger_journal_protege(
            protege, lire_attributs=avec_append, parent_modifiable=lambda p: True
        )


@pytest.mark.parametrize("panne", [PermissionError, FileNotFoundError, OSError])
def test_t6_k18_un_parent_illisible_est_refuse(protege, panne):
    def parent_modifiable(parent):
        raise panne(errno.EACCES, "banc")

    with pytest.raises(LancementRefuse, match="illisible"):
        exiger_journal_protege(
            protege, lire_attributs=avec_append, parent_modifiable=parent_modifiable
        )


def test_t6_k18_preparer_lancement_refuse_un_parent_modifiable_et_rend_le_verrou(
    monde, depot_et_home_factices
):
    appels = []
    with pytest.raises(LancementRefuse, match="parent du journal"):
        monde.preparer(
            parent_modifiable=lambda p: appels.append(p) or True,
            version_moteur=lambda *a: pytest.fail("moteur interroge apres un refus"),
        )
    assert appels == [monde.journal.parent]
    os.close(prendre_verrou(monde.execution))


def test_t6_k18_main_relaie_parent_modifiable_et_ne_lance_pas_le_moteur(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    assert main(arguments(monde), parent_modifiable=lambda p: True) != 0
    assert "parent du journal" in capsys.readouterr().err
    assert faux_moteur["exec"] == []


@pytest.mark.parametrize(
    "numero", [errno.ENOTTY, errno.EOPNOTSUPP, errno.EINVAL, errno.EIO, errno.EACCES]
)
def test_t6_k19_des_attributs_illisibles_nomment_le_geste_root(protege, numero):
    def lire(fichier):
        raise OSError(numero, "banc")

    with pytest.raises(LancementRefuse) as exc:
        exiger_journal_protege(
            protege, lire_attributs=lire, parent_modifiable=lambda p: False
        )
    message = str(exc.value)
    assert str(protege / "journal.jsonl") in message
    for geste in ("root", "touch", "chown", "chmod 600", "chattr +a"):
        assert geste in message, (geste, message)


@pytest.mark.parametrize("profondeur", [0, 1, 3])
def test_t6_p5_preparer_lancement_ne_cree_aucun_repertoire_de_journal(
    monde, depot_et_home_factices, profondeur
):
    monde.retirer_journal()
    journal = monde.journal
    for i in range(profondeur):
        journal = journal / f"n{i}"
    avant = set(monde.arbre(monde.srv))
    with pytest.raises(LancementRefuse, match="root") as exc:
        monde.preparer(journal=journal)
    assert "absent" in str(exc.value)
    assert not monde.journal.exists()
    crees = set(monde.arbre(monde.srv)) - avant
    # SL4a1 : le Lecteur, le magasin et les sorties s'ecrivent avant le journal.
    ecrits = (
        monde.execution,
        monde.config,
        monde.lecteur,
        monde.magasin,
        monde.sorties,
    )
    assert all(any(Path(c).is_relative_to(e) for e in ecrits) for c in crees), crees
    os.close(prendre_verrou(monde.execution))


def test_t6_p5_main_refuse_un_journal_absent_sans_le_creer(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    monde.retirer_journal()
    assert main(arguments(monde)) != 0
    assert "root" in capsys.readouterr().err
    assert not monde.journal.exists()
    assert faux_moteur["exec"] == []


# --- V0-2b2b SL4a1 : execution du Lecteur, magasin, sorties (D11-D14) -----------
#
# Contrat : registre V0-2b2b, « Avis expert SL4a1 », points 1 a 4 et 6. Le Lecteur a
# son propre repertoire d'execution (rl), disjoint de celui de Sophia (rs) ; la boite
# d'entree n'est plus que dans rl (D14) ; le magasin et les sorties sont hors de tout.


def exiger_tenu(enfants, repertoire):
    """Un autre processus ne peut pas prendre le verrou de `repertoire`."""
    enfant = enfants(TENIR, repertoire)
    assert enfant.ligne() == "refuse"
    assert enfant.proc.wait(DELAI) == 3


def test_sl4a1_les_deux_contenus_fermes_sont_ceux_du_contrat():
    assert CONTENU_EXECUTION_SOPHIA == {
        ".claude",
        ".sophia-verrou",
        ".profil-construction",
        ".profil-ancien",
    }
    assert CONTENU_EXECUTION_LECTEUR == CONTENU_EXECUTION_SOPHIA | {"boite_entree"}


@pytest.mark.parametrize("forme", ["repertoire", "vide", "fichier", "lien"])
def test_sl4a1_une_boite_dans_l_execution_de_sophia_est_refusee_sans_correction(
    monde, forme
):
    """D14 : refus « contenu non prevu », la boite n'est ni retiree ni videe."""
    monde.execution.mkdir()
    boite = monde.execution / "boite_entree"
    if forme == "repertoire":
        boite.mkdir()
        (boite / "facture.pdf").write_bytes(b"%PDF")
    elif forme == "vide":
        boite.mkdir()
    elif forme == "fichier":
        boite.write_text("x")
    else:
        boite.symlink_to(monde.racine)
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse) as exc:
        monde.verifier()
    assert str(exc.value) == f"contenu non prevu : {boite}"
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value) == f"contenu non prevu : {boite}"
    assert monde.arbre(monde.racine) == avant
    assert not monde.lecteur.exists()


def test_sl4a1_la_boite_est_admise_dans_l_execution_du_lecteur_seule(monde):
    monde.lecteur.mkdir()
    (monde.lecteur / "boite_entree").mkdir()
    (monde.lecteur / "boite_entree" / "piece.pdf").write_bytes(b"%PDF")
    assert monde.verifier(monde.lecteur, CONTENU_EXECUTION_LECTEUR) == monde.lecteur
    with pytest.raises(LancementRefuse, match="contenu non prevu"):
        monde.verifier(monde.lecteur, CONTENU_EXECUTION_SOPHIA)


@pytest.mark.parametrize("intrus", [".env", "CLAUDE.md.bak", "sortie", "magasin"])
def test_sl4a1_un_intrus_dans_l_execution_du_lecteur_refuse_le_lancement(monde, intrus):
    monde.lecteur.mkdir()
    (monde.lecteur / intrus).write_text("x")
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value) == f"contenu non prevu : {monde.lecteur / intrus}"
    assert not (monde.execution / ".claude").exists()


@pytest.mark.parametrize("cas", ["egal", "lecteur_dans_sophia", "sophia_dans_lecteur"])
def test_sl4a1_les_deux_executions_sont_disjointes_et_le_refus_les_nomme(monde, cas):
    if cas == "egal":
        execution, lecteur = monde.execution, monde.execution
    elif cas == "lecteur_dans_sophia":
        execution, lecteur = monde.execution, monde.execution / "lecteur"
    else:
        execution, lecteur = monde.lecteur / "run", monde.lecteur
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(execution=execution, repertoire_lecteur=lecteur)
    message = str(exc.value)
    assert "recoupe" in message
    assert str(execution) in message and str(lecteur) in message
    assert monde.arbre(monde.racine) == avant


def test_sl4a1_un_alias_du_lecteur_vers_l_execution_de_sophia_est_refuse(monde):
    monde.preparer_puis_liberer()
    alias = monde.srv / "alias"
    alias.symlink_to(monde.execution)
    with pytest.raises(LancementRefuse, match="recoupe"):
        monde.preparer(repertoire_lecteur=alias)


@pytest.mark.parametrize("cible", ["config", "journal"])
@pytest.mark.parametrize("cas", ["dans", "contient"])
def test_sl4a1_config_et_journal_sont_disjoints_du_lecteur(monde, cible, cas):
    if cas == "dans":
        lecteur = monde.lecteur
        chemin = monde.lecteur / cible
    else:
        lecteur = monde.srv / "abri" / "lecteur"
        chemin = monde.srv / "abri"
    if cible == "journal":
        chemin.mkdir(parents=True, mode=0o700)
        args = {"journal": chemin}
        appel = lambda: verifier_journal(
            chemin,
            execution=monde.execution,
            lecteur=lecteur,
            config=monde.config,
            depot=monde.depot,
            home=monde.home,
        )
    else:
        args = {"config": chemin}
        appel = lambda: verifier_config_dir(
            chemin,
            execution=monde.execution,
            lecteur=lecteur,
            depot=monde.depot,
        )
    with pytest.raises(LancementRefuse, match="recoupe"):
        appel()
    # Un journal pose dans rl y est d'abord un nom hors du contenu ferme du Lecteur.
    attendu = "contenu non prevu" if (cible, cas) == ("journal", "dans") else "recoupe"
    with pytest.raises(LancementRefuse, match=attendu):
        monde.preparer(repertoire_lecteur=lecteur, **args)


def fichiers_sous(racine: Path) -> dict[str, str]:
    return {
        str(p.relative_to(racine)): p.read_text(encoding="utf-8")
        for p in racine.rglob("*")
        if p.is_file()
    }


def test_sl4a1_le_profil_du_lecteur_est_ecrit_dans_son_execution_et_seulement_la(
    monde,
):
    monde.preparer_puis_liberer()
    lecteur = monde.profil_lecteur()
    sophia = monde.profil()
    assert fichiers_sous(monde.lecteur / ".claude") == {
        str(Path(k).relative_to(".claude")): v
        for k, v in lecteur.fichiers_execution.items()
    }
    assert fichiers_sous(monde.execution / ".claude") == {
        str(Path(k).relative_to(".claude")): v
        for k, v in sophia.fichiers_execution.items()
    }
    reglages = json.loads((monde.lecteur / ".claude" / "settings.json").read_text())
    assert reglages["agent"] == "lecteur"
    assert not list(monde.lecteur.rglob("sophia.md"))
    assert not list(monde.execution.rglob("lecteur.md"))
    for groupes in reglages["hooks"].values():
        for groupe in groupes:
            for crochet in groupe["hooks"]:
                assert crochet["args"][-6:] == [
                    "--execution",
                    str(monde.lecteur),
                    "--journal",
                    str(monde.journal),
                    "--principal",
                    "lecteur",
                ]
    # Les reglages du config dir sont ceux de Sophia, ecrits une fois.
    assert (monde.config / "settings.json").read_text() == sophia.settings_utilisateur


def test_sl4b2a_le_profil_du_lecteur_du_lanceur_ne_porte_aucun_document(monde):
    monde.preparer_puis_liberer()
    reglages = json.loads((monde.lecteur / ".claude" / "settings.json").read_text())
    assert reglages["hooks"]
    for evenement, groupes in reglages["hooks"].items():
        for groupe in groupes:
            for crochet in groupe["hooks"]:
                assert "--document" not in crochet["args"], evenement
                assert crochet["args"][-2:] == ["--principal", "lecteur"], evenement
    # Celui de Sophia n'en porte pas non plus.
    sophia = json.loads((monde.execution / ".claude" / "settings.json").read_text())
    for groupes in sophia["hooks"].values():
        for groupe in groupes:
            for crochet in groupe["hooks"]:
                assert "--document" not in crochet["args"]


def test_sl4a1_le_profil_du_lecteur_est_refait_de_zero(monde):
    monde.preparer_puis_liberer()
    perime = monde.lecteur / ".claude" / "agents" / "perime.md"
    perime.write_text("pose a la main")
    monde.preparer_puis_liberer()
    assert not perime.exists()


def test_sl4a1_sous_umask_022_tout_ce_qui_est_cree_chez_le_lecteur_est_prive(monde):
    assert os.umask(0o022) == 0o022
    monde.preparer_puis_liberer()
    vus = 0
    for racine in (monde.lecteur, monde.magasin, monde.sorties):
        for chemin in (racine, *racine.rglob("*")):
            vus += 1
            attendu = 0o700 if chemin.is_dir() else 0o600
            assert mode(chemin) == attendu, chemin
    assert vus >= 8  # trois racines, .claude, agents, lecteur.md, reglages, boite


def test_sl4a1_un_lecteur_lisible_des_tiers_est_corrige_en_0700_sous_le_verrou(monde):
    preexistant(monde.lecteur, 0o755)
    monde.preparer_puis_liberer()
    assert mode(monde.lecteur) == 0o700


def test_sl4a1_les_parents_crees_du_magasin_et_des_sorties_sont_prives(monde):
    magasin = monde.srv / "a" / "b" / "magasin"
    sorties = monde.srv / "c" / "d" / "sorties"
    monde.preparer_puis_liberer(magasin=magasin, sorties=sorties)
    for chemin in (magasin, magasin.parent, magasin.parent.parent):
        assert mode(chemin) == 0o700, chemin
    for chemin in (sorties, sorties.parent, sorties.parent.parent):
        assert mode(chemin) == 0o700, chemin


def test_sl4a1_magasin_et_sorties_presents_et_prives_ne_sont_pas_touches(monde):
    for r in (monde.magasin, monde.sorties):
        preexistant(r, 0o700)
        (r / "deja").write_text("garde")
        (r / "deja").chmod(0o644)
    monde.preparer_puis_liberer()
    for r in (monde.magasin, monde.sorties):
        assert (r / "deja").read_text() == "garde"
        assert mode(r / "deja") == 0o644
        assert {p.name for p in r.iterdir()} == {"deja"}


def lieux_prives(monde):
    return {"magasin": monde.magasin, "sorties": monde.sorties}


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
@pytest.mark.parametrize("droits", [0o750, 0o705, 0o755, 0o770, 0o701, 0o710])
def test_sl4a1_present_et_ouvert_aux_tiers_est_refuse_sans_chmod(monde, quoi, droits):
    repertoire = preexistant(lieux_prives(monde)[quoi], droits)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value) == f"{repertoire} : acces ouvert au groupe ou aux autres"
    assert mode(repertoire) == droits
    assert not (monde.execution / ".claude").exists()
    assert not monde.lecteur.exists()


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
def test_sl4a1_present_mais_pas_au_compte_est_refuse(monde, monkeypatch, quoi):
    repertoire = preexistant(lieux_prives(monde)[quoi], 0o700)
    vrai = os.geteuid()
    # Le banc ne peut pas poser un repertoire d'un autre compte (pas root) : le compte
    # courant change, le proprietaire reel reste. Seul le refus attendu est accepte.
    monkeypatch.setattr(os, "geteuid", lambda: vrai + 1)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value) == f"{repertoire} : pas au compte courant"
    monkeypatch.undo()
    assert not (monde.execution / ".claude").exists()


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
def test_sl4a1_present_mais_pas_un_repertoire_est_refuse(monde, quoi):
    chemin = lieux_prives(monde)[quoi]
    chemin.write_text("x")
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value) == f"pas un repertoire reel : {chemin}"
    assert chemin.read_text() == "x"
    assert not (monde.execution / ".claude").exists()


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
def test_sl4a1_un_lien_casse_est_resolu_et_sa_cible_creee_privee(monde, quoi):
    """Resolu avant comparaison (point 2) : c'est la cible qui est verifiee et creee."""
    chemin = lieux_prives(monde)[quoi]
    cible = monde.racine / "cible"
    chemin.symlink_to(cible)
    monde.preparer_puis_liberer()
    assert chemin.is_symlink()
    assert mode(cible) == 0o700


def interdits_sl4a1(monde):
    """Ce que magasin et sorties ne peuvent recouper (point 2)."""
    return {
        "execution": monde.execution,
        "lecteur": monde.lecteur,
        "config": monde.config,
        "journal": monde.journal,
        "depot": monde.depot,
        "home": monde.home,
    }


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
@pytest.mark.parametrize(
    "interdit", ["execution", "lecteur", "config", "journal", "depot", "home"]
)
@pytest.mark.parametrize("relation", ["egal", "dedans", "contient"])
def test_sl4a1_magasin_et_sorties_ne_recoupent_rien(monde, quoi, interdit, relation):
    monde.preparer_puis_liberer()
    cible = interdits_sl4a1(monde)[interdit]
    if relation == "egal":
        chemin = cible
    elif relation == "dedans":
        chemin = cible / "sous"
    else:
        # Un abri qui ne contient que l'interdit : le refus vient de lui seul.
        abri = monde.racine / "abri"
        deplace = abri / cible.name
        abri.mkdir(mode=0o700)
        cible.rename(deplace)
        cible.symlink_to(deplace)  # le monde l'atteint encore par son ancien nom
        chemin = abri
        cible = deplace
    avant = monde.arbre(monde.srv, monde.depot)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(**{quoi: chemin})
    message = str(exc.value)
    assert message.startswith(f"{chemin.resolve()} recoupe "), message
    assert monde.arbre(monde.srv, monde.depot) == avant


@pytest.mark.parametrize(
    "cas",
    ["egal", "magasin_dans_sorties", "sorties_dans_magasin"],
)
def test_sl4a1_magasin_et_sorties_sont_disjoints_entre_eux(monde, cas):
    if cas == "egal":
        magasin = sorties = monde.srv / "commun"
    elif cas == "magasin_dans_sorties":
        sorties, magasin = monde.sorties, monde.sorties / "magasin"
    else:
        magasin, sorties = monde.magasin, monde.magasin / "sorties"
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(magasin=magasin, sorties=sorties)
    assert str(exc.value) == f"{sorties} recoupe {magasin}"
    assert not monde.execution.exists()
    assert not magasin.exists() and not sorties.exists()


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
@pytest.mark.parametrize("vers", ["execution", "lecteur", "boite"])
def test_sl4a1_un_lien_vers_un_interdit_est_resolu_puis_refuse(monde, quoi, vers):
    monde.preparer_puis_liberer()
    cibles = {**interdits_sl4a1(monde), "boite": monde.lecteur / "boite_entree"}
    lien = monde.racine / f"lien_{quoi}"
    lien.symlink_to(cibles[vers])
    with pytest.raises(LancementRefuse, match="recoupe"):
        monde.preparer(**{quoi: lien})
    # Un ancetre en lien est resolu de meme.
    ancetre = monde.racine / f"alias_{quoi}"
    ancetre.symlink_to(cibles[vers].parent)
    with pytest.raises(LancementRefuse, match="recoupe"):
        monde.preparer(**{quoi: ancetre / cibles[vers].name / "sous"})


# Point 6, cote lanceur : les cas exacts du contrat.
@pytest.mark.parametrize(
    "cas",
    [
        "egal_boite",
        "dans_boite",
        "dans_lecteur",
        "dans_sophia",
        "contient_lecteur",
        "egal_sorties",
    ],
)
def test_sl4a1_cr2_le_magasin_ne_peut_etre_ni_boite_ni_cwd(monde, cas):
    monde.preparer_puis_liberer()
    boite = monde.lecteur / "boite_entree"
    sorties = monde.sorties
    lecteur = monde.lecteur
    if cas == "egal_boite":
        magasin = boite
    elif cas == "dans_boite":
        magasin = boite / "magasin"
    elif cas == "dans_lecteur":
        magasin = monde.lecteur / "magasin"
    elif cas == "dans_sophia":
        magasin = monde.execution / "magasin"
    elif cas == "contient_lecteur":
        lecteur = monde.srv / "parc" / "lecteur"
        magasin = monde.srv / "parc"
    else:
        magasin = sorties
    avant = monde.arbre(monde.srv)
    with pytest.raises(LancementRefuse, match="recoupe"):
        monde.preparer(magasin=magasin, repertoire_lecteur=lecteur)
    assert monde.arbre(monde.srv) == avant


def test_sl4a1_le_verrou_du_lecteur_tenu_refuse_le_lancement_et_libere_sophia(
    monde, enfants
):
    monde.preparer_puis_liberer()
    perime = monde.execution / ".claude" / "agents" / "perime.md"
    perime.write_text("rien ne doit etre ecrit")
    tenant = tenir(enfants, monde.lecteur)
    gc.collect()  # voir le commentaire de tete
    ouverts = descripteurs_ouverts()
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value).startswith(f"une session tient deja {monde.lecteur} :")
    assert descripteurs_ouverts() == ouverts
    assert perime.read_text() == "rien ne doit etre ecrit"
    exiger_libre(enfants, monde.execution)
    assert tenant.finir() == 0
    monde.preparer_puis_liberer()


def test_sl4a1_en_succes_seuls_les_verrous_de_sophia_et_du_journal_restent_pris(
    monde, enfants
):
    """Depuis V0-2c3, le repertoire d'execution ancre reste ouvert aussi (F1.f), et
    depuis M-b1 (S1) le verrou du journal : les descripteurs nouveaux sont exactement
    ces trois-la."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    assert len(fds_ouverts()) == len(ouverts) + 3
    assert len({lancement.verrou, lancement.ancre, lancement.verrou_journal}) == 3
    assert os.path.samestat(os.fstat(lancement.verrou_journal), monde.journal.stat())
    assert os.path.samestat(
        os.fstat(lancement.verrou), (monde.execution / VERROU).stat()
    )
    assert os.path.samestat(os.fstat(lancement.ancre), monde.execution.stat())
    exiger_libre(enfants, monde.lecteur)
    exiger_tenu(enfants, monde.execution)
    assert not journal_libre(monde)
    gc.collect()  # voir le commentaire de tete
    avant_fermeture = descripteurs_ouverts()
    os.close(lancement.ancre)
    os.close(lancement.verrou_journal)
    os.close(lancement.verrou)
    assert descripteurs_ouverts() == avant_fermeture - 3
    exiger_libre(enfants, monde.execution)
    assert journal_libre(monde)


def echouer_etape(monkeypatch, etape, erreur):
    """Fait echouer une etape de `preparer_lancement` situee sous les deux verrous."""

    def panne(*a, **k):
        raise erreur

    if etape in ("magasin", "sorties"):
        reel = lanceur.preparer_repertoire_prive
        rang = {"magasin": 0, "sorties": 1}[etape]
        appels = []

        def preparer(repertoire, **k):
            appels.append(repertoire)
            if len(appels) - 1 == rang:
                raise erreur
            return reel(repertoire, **k)

        monkeypatch.setattr(lanceur, "preparer_repertoire_prive", preparer)
    else:
        nom = {
            "revalidation": "_revalider_sous_verrou",
            "profil_sophia": "ecrire_profil",
            "profil_lecteur": "ecrire_profil_lecteur",
            "journal": "preparer_journal",
            "journal_protege": "exiger_journal_protege",
            "version": "verifier_version_moteur",
        }[etape]
        monkeypatch.setattr(lanceur, nom, panne)


ETAPES_SOUS_VERROU = [
    "revalidation",
    "profil_sophia",
    "profil_lecteur",
    "magasin",
    "sorties",
    "journal",
    "journal_protege",
    "version",
]


@pytest.mark.parametrize("etape", ETAPES_SOUS_VERROU)
@pytest.mark.parametrize(
    "erreur",
    [LancementRefuse("panne du banc"), OSError(errno.EIO, "panne du banc")],
    ids=["refus", "oserror"],
)
def test_sl4a1_un_echec_a_chaque_etape_ne_lance_rien_et_libere_les_deux_verrous(
    monde, faux_moteur, depot_et_home_factices, enfants, monkeypatch, etape, erreur
):
    echouer_etape(monkeypatch, etape, erreur)
    gc.collect()  # voir le commentaire de tete
    ouverts = descripteurs_ouverts()
    assert main(arguments(monde)) == 1
    assert faux_moteur["exec"] == []
    assert faux_moteur["chdir"] == []
    assert faux_moteur["fchdir"] == []
    assert descripteurs_ouverts() == ouverts
    assert journal_libre(monde)
    exiger_libre(enfants, monde.execution)
    exiger_libre(enfants, monde.lecteur)


def test_sl4a1_un_echec_de_prise_du_verrou_du_lecteur_libere_celui_de_sophia(
    monde, enfants, monkeypatch
):
    reel = lanceur.prendre_verrou
    vus = []

    def prendre(repertoire):
        vus.append(repertoire)
        if repertoire == monde.lecteur:
            raise LancementRefuse("panne du banc")
        return reel(repertoire)

    monkeypatch.setattr(lanceur, "prendre_verrou", prendre)
    with pytest.raises(LancementRefuse, match="panne du banc"):
        monde.preparer()
    assert vus == [monde.execution, monde.lecteur]
    assert journal_libre(monde)
    exiger_libre(enfants, monde.execution)


# Un vrai `exec` : le moteur, ecrit par le banc, liste les verrous qu'il a recus.
LANCER_ET_EXECUTER = (
    PROTECTION_FACTICE
    + """
import sys
from pathlib import Path
from sophia import lanceur
execution, config, journal, lecteur, magasin, sorties, depot, home, outils = sys.argv[1:10]
lancement = lanceur.preparer_lancement(
    Path(execution),
    Path(config),
    Path(journal),
    repertoire_lecteur=Path(lecteur),
    magasin=Path(magasin),
    sorties=Path(sorties),
    memoire=None,
    depot=Path(depot),
    home=Path(home),
    base={"PATH": outils},
    valeurs_et_style="",
)
lanceur.executer(lancement)
"""
)

INVENTAIRE = """
import os, sys
vus = []
for nom in os.listdir("/proc/self/fd"):
    try:
        etat = os.fstat(int(nom))
    except OSError:
        continue
    vus.append(f"{etat.st_dev}:{etat.st_ino}")
print(" ".join(vus), flush=True)
sys.stdin.read()
"""


def test_sl4a1_seul_le_verrou_de_sophia_traverse_l_exec(monde, enfants, tmp_path):
    inventaire = tmp_path / "inventaire.py"
    inventaire.write_text(INVENTAIRE)
    monde.poser_confiance()
    outils = tmp_path / "outils_exec"
    outils.mkdir()
    moteur = outils / "claude"
    # Chemins absolus nommes : le moteur n'execute que l'interpreteur et le
    # programme du banc.
    moteur.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "{VERSION_VALIDE}"; '
        f"exit 0; fi\nexec {sys.executable} {inventaire}\n"
    )
    moteur.chmod(0o755)
    enfant = enfants(
        LANCER_ET_EXECUTER,
        monde.execution,
        monde.config,
        monde.journal,
        monde.lecteur,
        monde.magasin,
        monde.sorties,
        monde.depot,
        monde.home,
        outils,
    )
    recus = set(enfant.ligne().split())

    def empreinte(repertoire):
        etat = (repertoire / VERROU).stat()
        return f"{etat.st_dev}:{etat.st_ino}"

    assert empreinte(monde.execution) in recus
    assert empreinte(monde.lecteur) not in recus
    exiger_libre(enfants, monde.lecteur)
    exiger_tenu(enfants, monde.execution)
    assert enfant.finir() == 0


@pytest.mark.parametrize(
    "piege",
    ["boite_chez_sophia", "intrus_lecteur", "magasin_ouvert", "magasin_lien_lecteur"],
)
@pytest.mark.parametrize("moment", ["avant", "apres"])
def test_sl4a1_ce_qui_change_avant_la_revalidation_sous_le_verrou_du_lecteur(
    monde, enfants, moment, piege
):
    """La revalidation porte sur tout, apres la prise des deux verrous."""
    monde.preparer_puis_liberer()
    temoin = lancer_echange(monde, enfants, "apres", cible="lecteur")
    temoin.dire("suite\n")
    verdict, ouverts_sur_succes = temoin.ligne().split()
    assert verdict == "accepte"
    assert temoin.finir() == 0

    enfant = lancer_echange(monde, enfants, moment, cible="lecteur")
    if piege == "boite_chez_sophia":
        (monde.execution / "boite_entree").mkdir()
    elif piege == "intrus_lecteur":
        (monde.lecteur / ".env").write_text("x")
    elif piege == "magasin_ouvert":
        monde.magasin.chmod(0o755)
    else:
        monde.magasin.rmdir()
        monde.magasin.symlink_to(monde.lecteur)
    perimes = [
        monde.execution / ".claude" / "agents" / "perime.md",
        monde.lecteur / ".claude" / "agents" / "perime.md",
    ]
    for perime in perimes:
        perime.write_text("rien ne doit etre ecrit")
    enfant.dire("suite\n")
    verdict, ouverts = enfant.ligne().split()
    assert verdict == "refuse"
    assert ouverts == ouverts_sur_succes
    assert enfant.finir() == 0
    for perime in perimes:
        assert perime.read_text() == "rien ne doit etre ecrit"


# --- SL4a1 point 6 : garde CR2, par le crochet reel sur les profils du lanceur ---
#
# Le lanceur reel rend et ecrit les deux profils sous `tmp_path` ; la commande de
# chaque crochet est lue dans le profil ecrit. Le moteur lance `python -I -m` avec la
# lecture reelle de l'attribut append-only, que seul root peut satisfaire : le banc
# remplace ce seul prefixe par une amorce `-I` qui injecte la lecture (meme geste que
# tests/test_crochet_claude_code.py, AMORCE_ATTRIBUTS). Les arguments du crochet
# (evenement, --execution, --journal, --principal) sont ceux du profil, intacts.

AMORCE_CR2 = """
import sys
from sophia import crochet_claude_code as cc
from sophia.journal import FS_APPEND_FL
sys.exit(cc.main(sys.argv[1:], lire_attributs=lambda descripteur: FS_APPEND_FL))
"""
PDF_CR2 = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"


def commande_du_profil(execution: Path, amorce: Path) -> list[str]:
    reglages = json.loads((execution / ".claude" / "settings.json").read_text())
    (groupe,) = reglages["hooks"]["PreToolUse"]
    (crochet,) = groupe["hooks"]
    prefixe = ["-I", "-m", "sophia.crochet_claude_code"]
    assert crochet["command"] == sys.executable
    assert crochet["args"][:3] == prefixe, crochet["args"]
    return [crochet["command"], "-I", str(amorce), *crochet["args"][3:]]


@pytest.fixture
def cr2(monde, tmp_path):
    """Les deux profils ecrits par le lanceur reel, magasin garni par `ranger`."""
    from sophia import magasin as mg

    monde.preparer_puis_liberer()
    amorce = tmp_path / "amorce_cr2.py"
    amorce.write_text(AMORCE_CR2)
    reference = mg.nouvelle_reference()
    mg.ranger(monde.magasin, {reference: "texte tiers range par le Lecteur"})
    texte = monde.magasin / reference
    assert texte.is_file()
    boite = monde.lecteur / "boite_entree"
    document = boite / (hashlib.sha256(PDF_CR2).hexdigest() + ".pdf")
    document.write_bytes(PDF_CR2)
    document.chmod(0o400)
    lien = boite / ("a" * 64 + ".pdf")
    lien.symlink_to(texte)
    dur = boite / ("b" * 64 + ".pdf")
    os.link(texte, dur)
    assert os.stat(texte).st_nlink == 2
    sortie = monde.sorties / ("c" * 64 + ".pdf")
    sortie.write_bytes(PDF_CR2)
    return types.SimpleNamespace(
        monde=monde,
        amorce=amorce,
        chemins={
            "texte_du_magasin": texte,
            "repertoire_du_magasin": monde.magasin,
            "lien_vers_le_magasin": lien,
            "lien_dur_64hex": dur,
            "fichier_des_sorties": sortie,
            "document_conforme": document,
        },
        home=tmp_path / "home_cr2",
    )


def lire_par_le_crochet(cr2, principal: str, chemin: Path):
    execution = cr2.monde.lecteur if principal == "lecteur" else cr2.monde.execution
    donnees = {
        "session_id": "5e5510e0-0000-4000-8000-000000000001",
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": str(execution),
        "permission_mode": "dontAsk",
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": str(chemin)},
        "tool_use_id": "toolu_01ABC",
        "agent_type": principal,
    }
    return subprocess.run(
        commande_du_profil(execution, cr2.amorce),
        input=json.dumps(donnees).encode(),
        capture_output=True,
        timeout=DELAI_COURT * 4,
        cwd=execution,
        env={"PATH": "/nonexistent", "HOME": str(cr2.home), "LANG": "C.UTF-8"},
        check=False,
    )


HORS_BOITE_LECTEUR = [
    "texte_du_magasin",
    "repertoire_du_magasin",
    "lien_vers_le_magasin",
    "lien_dur_64hex",
    "fichier_des_sorties",
]


@pytest.mark.parametrize("cas", HORS_BOITE_LECTEUR)
def test_sl4a1_cr2_le_lecteur_ne_lit_ni_le_magasin_ni_les_sorties(cr2, cas):
    fini = lire_par_le_crochet(cr2, "lecteur", cr2.chemins[cas])
    assert (fini.returncode, fini.stdout) == (2, b""), fini.stderr
    # Motif fige tel que rendu (contrat : hors_boite pour le texte du magasin).
    assert fini.stderr == b"sophia: refus hors_boite\n", fini.stderr


@pytest.mark.parametrize("cas", [*HORS_BOITE_LECTEUR, "document_conforme"])
def test_sl4a1_cr2_sophia_n_a_pas_le_droit_de_lire(cr2, cas):
    fini = lire_par_le_crochet(cr2, "sophia", cr2.chemins[cas])
    assert (fini.returncode, fini.stdout) == (2, b""), fini.stderr
    assert fini.stderr == b"sophia: refus droit_absent\n", fini.stderr


def test_sl4b2a_le_profil_du_lanceur_sans_document_refuse_meme_un_document_conforme(
    cr2,
):
    # Etait le temoin positif de SL4a1 (CR2). Depuis SL4b2a (decision A2), le profil
    # que `preparer_lancement` ecrit ne nomme aucun document : toute lecture est
    # refusee, document conforme de la boite compris. Seul `lancer_lecteur` ecrit un
    # profil qui en nomme un.
    fini = lire_par_le_crochet(cr2, "lecteur", cr2.chemins["document_conforme"])
    assert (fini.returncode, fini.stdout) == (2, b""), fini.stderr
    assert fini.stderr == b"sophia: refus autre_document\n", fini.stderr


def test_sl4a1_cr2_temoin_le_lecteur_lit_le_document_conforme_que_son_profil_nomme(
    cr2,
):
    # Temoin du banc precedent : le meme appel, le profil reecrit pour ce document
    # (ce que fait `lancer_lecteur`), est permis. Le refus ne tient donc qu'au nom.
    document = cr2.chemins["document_conforme"]
    lecteur = cr2.monde.lecteur
    profil = rendre_profil_pour(
        principal="lecteur",
        commande_crochet=lanceur.commande_crochet(),
        execution=lecteur,
        journal=cr2.monde.journal,
        document=document.name,
    )
    lanceur.ecrire_profil_lecteur(lecteur, profil)
    fini = lire_par_le_crochet(cr2, "lecteur", document)
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, b"", b"")
    # Et un autre fichier de la boite, meme conforme de nom, reste refuse.
    fini = lire_par_le_crochet(cr2, "lecteur", cr2.chemins["lien_dur_64hex"])
    assert fini.returncode == 2  # lien dur : refuse hors_boite, avant le nom
    # Et un second document regulier, conforme (nom = sha256 du contenu, 0400) mais
    # que le profil ne nomme pas, est refuse pour ce seul motif.
    autre = PDF_CR2 + b"1 0 obj\nendobj\n"
    second = document.parent / (hashlib.sha256(autre).hexdigest() + ".pdf")
    second.write_bytes(autre)
    second.chmod(0o400)
    assert second != document
    fini = lire_par_le_crochet(cr2, "lecteur", second)
    assert (fini.returncode, fini.stdout) == (2, b""), fini.stderr
    assert fini.stderr == b"sophia: refus autre_document\n", fini.stderr


# --- SL4a1 correctifs apres passe adverse 2 (registre « Arbitrage orchestrateur apres
# passe 2 ») : C3-1 alias par montage ou casse, C3-2 parent des repertoires, C4
# creation impossible, C5 cause dans le message de `_exiger_prive`.
#
# Sans root, un alias reel ne s'obtient que dans un espace de noms utilisateur
# (`unshare -Urm`) : ces bancs-la se rejouent dans un pytest enfant lance sous lui, et
# sautent si `unshare` manque. Les autres simulent : un `os.stat` qui rend l'inode d'un autre
# repertoire pour la casse, un `os.stat` qui rend un autre proprietaire pour le parent.

SOUS_UN_AUTRE_NOM = "sous un autre nom (casse ou montage de l'interdit ou d'un ancetre)"
ESPACE = "SOPHIA_BANC_ESPACE_DE_NOMS"
dans_l_espace = pytest.mark.skipif(
    os.environ.get(ESPACE) != "1", reason="rejoue sous unshare -Urm par son pilote"
)


def refus_alias(argument, chemin, interdit, nom):
    return f"{argument} : {chemin} recoupe {interdit} ({nom}) {SOUS_UN_AUTRE_NOM}"


# Bout a bout, casse simulee : `os.stat` rend pour l'alias l'inode de sa cible.


def casse_simulee(monkeypatch, alias: Path, cible: Path):
    reel = os.stat

    def stat_(chemin, *a, **k):
        if os.fspath(chemin) == os.fspath(alias):
            return reel(cible, *a, **k)
        return reel(chemin, *a, **k)

    monkeypatch.setattr(os, "stat", stat_)


@pytest.mark.parametrize(
    "quoi,cible,nom",
    [
        ("magasin", "execution", "--repertoire-execution"),
        ("sorties", "lecteur", "--repertoire-lecteur"),
        ("sorties", "magasin", "--magasin"),
    ],
)
def test_sl4a1_c31_un_alias_de_casse_est_refuse(monde, monkeypatch, quoi, cible, nom):
    monde.preparer_puis_liberer()
    vise = getattr(monde, cible)
    alias = monde.srv / vise.name.upper()
    alias.mkdir(mode=0o700)
    casse_simulee(monkeypatch, alias, vise)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(**{quoi: alias / "x"})
    assert str(exc.value) == refus_alias(f"--{quoi}", alias / "x", vise, nom)
    assert not (alias / "x").exists()


def test_sl4a1_c31_temoin_deux_freres_sous_un_meme_parent_passent(monde):
    """L'identite d'un ancetre commun ne suffit pas : magasin et sorties freres dans
    srv, eux-memes freres des executions, passent (c'est la disposition du monde)."""
    monde.preparer_puis_liberer()
    assert monde.magasin.is_dir() and monde.sorties.is_dir()


# Bout a bout, alias reels sous `unshare -Urm`.


def _unshare_disponible() -> bool:
    if shutil.which("unshare") is None:
        return False
    return (
        subprocess.run(
            ["unshare", "-Urm", "true"], capture_output=True, check=False
        ).returncode
        == 0
    )


ESPACE_BANCS = [
    "test_sl4a1_c31_espace_bind_de_l_execution_refuse",
    "test_sl4a1_c31_espace_bind_d_un_descendant_limite_hors_frontiere_accepte",
    "test_sl4a1_c31_espace_lecteur_egal_a_sophia_par_bind_refuse",
    "test_sl4a1_c31_espace_casse_reelle_refusee",
]


@pytest.mark.parametrize("banc", ESPACE_BANCS)
def test_sl4a1_c31_pilote_sous_unshare(tmp_path, banc):
    if not _unshare_disponible():
        pytest.skip("unshare -Urm indisponible : alias reels non verifies")
    racine = Path(__file__).resolve().parent.parent
    fini = subprocess.run(
        [
            "unshare",
            "-Urm",
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--basetemp={tmp_path / 'enfant'}",
            f"{Path(__file__).resolve()}::{banc}",
        ],
        cwd=racine,
        env={**os.environ, ESPACE: "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    sortie = fini.stdout[-3000:] + fini.stderr[-1000:]
    if fini.returncode == 0 and "1 skipped" in fini.stdout:
        pytest.skip(f"saute dans l'espace : {sortie[-300:]}")
    assert fini.returncode == 0 and "1 passed" in fini.stdout, sortie


def monter(*arguments):
    subprocess.run(["mount", *map(str, arguments)], check=True, capture_output=True)


@dans_l_espace
def test_sl4a1_c31_espace_bind_de_l_execution_refuse(monde):
    monde.preparer_puis_liberer()
    alias = monde.racine / "alias"
    alias.mkdir(mode=0o700)
    monter("--bind", monde.execution, alias)
    assert os.path.samestat(os.stat(alias), os.stat(monde.execution))
    for quoi, chemin in (("magasin", alias), ("sorties", alias / "s")):
        with pytest.raises(LancementRefuse) as exc:
            monde.preparer(**{quoi: chemin})
        assert str(exc.value) == refus_alias(
            f"--{quoi}", chemin, monde.execution, "--repertoire-execution"
        )
    assert ".sophia-verrou" in os.listdir(monde.execution)
    assert "s" not in os.listdir(monde.execution)


@dans_l_espace
def test_sl4a1_c31_espace_bind_d_un_descendant_limite_hors_frontiere_accepte(monde):
    """LIMITE CONNUE, hors frontiere (root ou operateur) : un bind d'un DESCENDANT de
    l'interdit (rl/boite_entree) pris comme magasin n'est ferme ni par le texte ni
    par l'identite ; il est accepte. Ce banc le documente, il ne l'exige pas."""
    monde.preparer_puis_liberer()
    alias = monde.racine / "alias"
    alias.mkdir(mode=0o700)
    monter("--bind", monde.lecteur / "boite_entree", alias)
    monde.preparer_puis_liberer(magasin=alias)


@dans_l_espace
def test_sl4a1_c31_espace_lecteur_egal_a_sophia_par_bind_refuse(monde):
    monde.preparer_puis_liberer()
    alias = monde.racine / "alias"
    alias.mkdir(mode=0o700)
    monter("--bind", monde.execution, alias)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(repertoire_lecteur=alias)
    assert str(exc.value) == refus_alias(
        "--repertoire-lecteur", alias, monde.execution, "--repertoire-execution"
    )
    assert "boite_entree" not in os.listdir(monde.execution)


@dans_l_espace
def test_sl4a1_c31_espace_casse_reelle_refusee(tmp_path, monkeypatch):
    systeme = tmp_path / "cf"
    systeme.mkdir()
    try:
        monter("-t", "tmpfs", "-o", "casefold", "tmpfs", systeme)
        racine = systeme / "monde"
        racine.mkdir()
        subprocess.run(["chattr", "+F", str(racine)], check=True, capture_output=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        pytest.skip(f"casefold indisponible : {e}")
    os.chmod(systeme, 0o755)
    umask = os.umask(0o022)
    try:
        installer_protection_factice(monkeypatch)
        m = Monde(racine)
        assert (m.srv / "SRV_ABSENT").exists() is False
        m.preparer_puis_liberer()
        assert (m.srv / "RUN").is_dir()  # casefold actif
        for quoi, chemin, vise, nom in (
            ("magasin", m.srv / "RUN" / "m", m.execution, "--repertoire-execution"),
            (
                "sorties",
                m.srv / "LECTEUR" / "boite_entree" / "s",
                m.lecteur,
                "--repertoire-lecteur",
            ),
        ):
            with pytest.raises(LancementRefuse) as exc:
                m.preparer(**{quoi: chemin})
            assert str(exc.value) == refus_alias(f"--{quoi}", chemin, vise, nom)
        assert "m" not in os.listdir(m.execution)
        m.fermer_verrous()
    finally:
        os.umask(umask)


# C3-2 : le parent de rs, rl, magasin, sorties.

ARGUMENTS_A_PARENT = {
    "execution": "--repertoire-execution",
    "repertoire_lecteur": "--repertoire-lecteur",
    "magasin": "--magasin",
    "sorties": "--sorties",
}


def sous_un_parent(monde, cle, droits=0o755):
    parent = monde.srv / f"parent_{cle}"
    parent.mkdir()
    parent.chmod(droits)
    return parent, {cle: parent / "x"}


def proprietaire_simule(monkeypatch, cible: Path, uid: int, droits: int):
    reel = os.stat

    def stat_(chemin, *a, **k):
        etat = reel(chemin, *a, **k)
        if os.fspath(chemin) != os.fspath(cible):
            return etat
        champs = list(etat[:10])
        champs[stat.ST_MODE] = stat.S_IFDIR | droits
        champs[stat.ST_UID] = uid
        return os.stat_result(champs)

    monkeypatch.setattr(os, "stat", stat_)


def exiger_refus_parent(monde, cle, parent, kw):
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(**kw)
    message = str(exc.value)
    assert message.startswith(
        f"{ARGUMENTS_A_PARENT[cle]} : parent modifiable par un autre compte que root "
        f"ou celui-ci : {parent} ;"
    ), message
    assert os.listdir(parent) == []
    assert not monde.execution.exists() or cle == "execution"


@pytest.mark.parametrize("cle", ARGUMENTS_A_PARENT)
@pytest.mark.parametrize("droits", [0o777, 0o1777, 0o775, 0o757], ids=oct)
def test_sl4a1_c32_un_parent_inscriptible_par_des_tiers_est_refuse(monde, cle, droits):
    parent, kw = sous_un_parent(monde, cle, droits)
    exiger_refus_parent(monde, cle, parent, kw)


@pytest.mark.parametrize("cle", ARGUMENTS_A_PARENT)
def test_sl4a1_c32_un_parent_d_un_autre_compte_est_refuse(monde, monkeypatch, cle):
    parent, kw = sous_un_parent(monde, cle, 0o755)
    proprietaire_simule(monkeypatch, parent, os.geteuid() + 1, 0o755)
    exiger_refus_parent(monde, cle, parent, kw)


def test_sl4a1_c32_le_compte_courant_change_le_parent_de_rs_devient_tiers(
    monde, monkeypatch
):
    """Comme les bancs « pas au compte » : `os.geteuid` repond un autre uid, srv (au
    compte reel) passe pour un repertoire d'un tiers."""
    vrai = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: vrai + 1)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer()
    assert str(exc.value).startswith(
        f"--repertoire-execution : parent modifiable par un autre compte que root ou "
        f"celui-ci : {monde.srv} ;"
    )


@pytest.mark.parametrize("cle", ARGUMENTS_A_PARENT)
def test_sl4a1_c32_le_premier_ancetre_present_est_examine(monde, cle):
    parent = monde.srv / f"parent_{cle}"
    parent.mkdir()
    parent.chmod(0o777)
    exiger_refus_parent(monde, cle, parent, {cle: parent / "absent" / "x"})


@pytest.mark.parametrize("cle", ARGUMENTS_A_PARENT)
@pytest.mark.parametrize("temoin", ["root_0755", "compte_0700", "compte_0755"])
def test_sl4a1_c32_temoins_un_parent_root_ou_au_compte_sans_ecriture_tierce_passe(
    monde, monkeypatch, cle, temoin
):
    parent, kw = sous_un_parent(monde, cle, 0o700 if temoin == "compte_0700" else 0o755)
    if temoin == "root_0755":
        proprietaire_simule(monkeypatch, parent, 0, 0o755)
    monde.preparer_puis_liberer(**kw)
    assert (parent / "x").is_dir()


# C4 : creation impossible.


@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
def test_sl4a1_c4_un_ancetre_fichier_refuse_en_nommant_l_argument(monde, quoi):
    fichier = monde.srv / "fichier"
    fichier.write_text("x")
    chemin = fichier / "x"
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(**{quoi: chemin})
    assert str(exc.value) == (
        f"--{quoi} : creation impossible : {chemin} ({os.strerror(errno.ENOTDIR)})"
    )
    assert str(exc.value).count(str(fichier)) == 1
    assert isinstance(exc.value.__cause__, NotADirectoryError)
    assert fichier.read_text() == "x"


@sans_root
@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
def test_sl4a1_c4_un_parent_non_inscriptible_refuse_en_nommant_l_argument(monde, quoi):
    parent = monde.srv / "ferme"
    parent.mkdir()
    parent.chmod(0o500)
    chemin = parent / "x"
    try:
        with pytest.raises(LancementRefuse) as exc:
            monde.preparer(**{quoi: chemin})
    finally:
        parent.chmod(0o700)
    assert str(exc.value) == (
        f"--{quoi} : creation impossible : {chemin} ({os.strerror(errno.EACCES)})"
    )
    assert str(exc.value).count(str(chemin)) == 1
    assert isinstance(exc.value.__cause__, PermissionError)


# C5 : la cause dans le message de `_exiger_prive`.


def test_sl4a1_c5_exiger_prive_porte_la_cause_sans_le_nom_en_double(tmp_path):
    fichier = tmp_path / "fichier"
    fichier.write_text("x")
    with pytest.raises(LancementRefuse) as exc:
        lanceur._exiger_prive(fichier)
    assert str(exc.value) == (
        f"pas un repertoire reel, ou illisible : {fichier} "
        f"({os.strerror(errno.ENOTDIR)})"
    )
    assert isinstance(exc.value.__cause__, NotADirectoryError)


@sans_root
@pytest.mark.parametrize("quoi", ["magasin", "sorties"])
def test_sl4a1_c5_un_present_illisible_refuse_avec_sa_cause(monde, quoi):
    chemin = preexistant(lieux_prives(monde)[quoi], 0o000)
    try:
        with pytest.raises(LancementRefuse) as exc:
            monde.preparer()
    finally:
        chemin.chmod(0o700)
    assert str(exc.value) == (
        f"pas un repertoire reel, ou illisible : {chemin} ({os.strerror(errno.EACCES)})"
    )


# --- V0-2b2b SL4a2 : controle de confiance du dossier par le lanceur (D11) --------
#
# Contrat : registre V0-2b2b, « Avis expert SL4a2 ». Le lanceur n'accepte que
# `projects[str(execution)]["hasTrustDialogAccepted"] is True` dans le `.claude.json`
# du config dir, en lecture seule ; sinon il refuse en nommant le geste a la main.

CLE = "hasTrustDialogAccepted"


def ecrire_etat(monde, etat):
    monde.config.mkdir(exist_ok=True)
    fichier = monde.config / ".claude.json"
    fichier.write_text(etat if isinstance(etat, str) else json.dumps(etat))
    return fichier


def etat_confiance(execution, valeur=True):
    return {"projects": {str(execution): {CLE: valeur}}}


def confiance(monde, config=None, execution=None, installe=True):
    """`installe` : l'execution existe, a soi et inscriptible (D15) ; `False` la
    laisse telle que le monde l'a (absente)."""
    if installe and not (execution or monde.execution).exists():
        (execution or monde.execution).mkdir(mode=0o700)
    return lanceur.verifier_confiance_dossier(
        config or monde.config, execution=execution or monde.execution
    )


def empreinte_fichier(fichier):
    etat = os.lstat(fichier)
    return (fichier.read_bytes(), etat.st_mtime_ns, etat.st_mode, etat.st_ino)


def test_sl4a2_la_confiance_acceptee_est_acceptee(monde):
    ecrire_etat(monde, etat_confiance(monde.execution))
    assert confiance(monde) is None


def test_sl4a2_un_fichier_absent_est_refuse_et_le_dit(monde):
    monde.config.mkdir(mode=0o700)
    with pytest.raises(LancementRefuse, match="fichier absent"):
        confiance(monde)


def test_sl4a2_un_config_dir_absent_est_refuse(monde):
    with pytest.raises(LancementRefuse, match="installation incomplete"):
        confiance(monde)


@pytest.mark.parametrize(
    "etat,trouve",
    [
        ({}, "aucune entree pour ce repertoire"),
        ({"projects": {}}, "aucune entree pour ce repertoire"),
        ({"projects": {"/autre": {CLE: True}}}, "aucune entree pour ce repertoire"),
        ({"projects": {"EXEC": {}}}, "cle absente"),
        ({"projects": {"EXEC": {"autre": True}}}, "cle absente"),
        ({"projects": {"EXEC": {CLE: False}}}, "valeur false"),
        ({"projects": {"EXEC": {CLE: None}}}, "valeur null"),
        ({"projects": {"EXEC": {CLE: 1}}}, "valeur 1"),
        ({"projects": {"EXEC": {CLE: "true"}}}, 'valeur "true"'),
        ({"projects": {"EXEC": {CLE: {"a": True}}}}, "valeur objet"),
        ({"projects": {"EXEC": {CLE: [True]}}}, "valeur tableau"),
    ],
    ids=lambda v: v if isinstance(v, str) else None,
)
def test_sl4a2_tout_ce_qui_n_est_pas_true_est_refuse_en_disant_ce_qui_est_trouve(
    monde, etat, trouve
):
    texte = json.dumps(etat).replace("EXEC", str(monde.execution))
    ecrire_etat(monde, texte)
    with pytest.raises(LancementRefuse) as exc:
        confiance(monde)
    assert trouve in str(exc.value)


@pytest.mark.parametrize(
    "cle",
    [
        lambda e: f"{e}/",
        lambda e: f"{e}/sous",
        lambda e: f"{e.parent}/./{e.name}",
        lambda e: f"{e.parent}/../{e.parent.name}/{e.name}",
        lambda e: f"{e.parent}/",
        lambda e: f"{e.parent}/ru",
        lambda e: f"{e.parent}/autre",
    ],
    ids=[
        "barre_finale",
        "enfant",
        "point",
        "non_resolu",
        "ancetre_barre_finale",
        "prefixe_textuel",
        "frere",
    ],
)
def test_sl4a2_une_cle_de_projet_differente_du_texte_exact_est_refusee(monde, cle):
    ecrire_etat(monde, {"projects": {cle(monde.execution): {CLE: True}}})
    with pytest.raises(LancementRefuse, match="aucune entree pour ce repertoire"):
        confiance(monde)


# D13 (HA1) : le lanceur accepte comme le moteur, par heritage : l'entree du
# repertoire d'execution OU d'un ancetre (texte exact, jusqu'a "/"), booleen strict.


def _ancetre(monde, niveau):
    return {"parent": monde.execution.parent, "grand_parent": monde.srv.parent}[niveau]


@pytest.mark.parametrize("niveau", ["parent", "grand_parent"])
def test_sl4a2_la_confiance_d_un_ancetre_est_acceptee(monde, niveau):
    ecrire_etat(monde, etat_confiance(_ancetre(monde, niveau)))
    assert confiance(monde) is None


def test_sl4a2_la_confiance_de_la_racine_est_acceptee(monde):
    ecrire_etat(monde, {"projects": {"/": {CLE: True}}})
    assert confiance(monde) is None


def test_sl4a2_un_ancetre_de_confiance_l_emporte_sur_un_run_false(monde):
    ecrire_etat(
        monde,
        {
            "projects": {
                str(monde.execution.parent): {CLE: True},
                str(monde.execution): {CLE: False},
            }
        },
    )
    assert confiance(monde) is None


@pytest.mark.parametrize("valeur", [1, "true", {}], ids=["un", "texte", "objet"])
def test_sl4a2_un_ancetre_non_booleen_est_refuse(monde, valeur):
    ecrire_etat(monde, etat_confiance(monde.execution.parent, valeur))
    with pytest.raises(LancementRefuse):
        confiance(monde)


def _refus_install(monde, **kw):
    with pytest.raises(LancementRefuse) as exc:
        confiance(monde, **kw)
    return str(exc.value)


def _exiger_install_incomplete(msg, *chemins):
    assert "installation incomplete" in msg
    for chemin in chemins:
        assert str(chemin) in msg
    assert "EXPLOITATION.md §3" in msg
    assert "§3.8 (a)" in msg
    assert "install -d" not in msg


def _sans_root():
    if os.geteuid() == 0:
        pytest.skip("root ignore les droits d'ecriture : cas non simulable ici")


def test_sl4a2_une_execution_inexistante_est_refusee_en_disant_l_installation_incomplete(
    monde,
):
    assert not monde.execution.exists()
    monde.config.mkdir()
    _exiger_install_incomplete(_refus_install(monde, installe=False), monde.execution)


def test_sl4a2_un_config_dir_inexistant_est_refuse_en_disant_l_installation_incomplete(
    monde,
):
    monde.execution.mkdir()
    assert not monde.config.exists()
    _exiger_install_incomplete(_refus_install(monde), monde.config)


def test_sl4a2_un_parent_de_config_absent_est_refuse_en_disant_l_installation_incomplete(
    monde,
):
    monde.execution.mkdir()
    config = monde.srv / "absent" / "config"
    msg = _refus_install(monde, config=config)
    _exiger_install_incomplete(msg, config)


def test_sl4a2_un_config_absent_sous_un_parent_non_inscriptible_est_refuse(monde):
    _sans_root()
    monde.execution.mkdir()
    monde.srv.chmod(0o555)
    try:
        _exiger_install_incomplete(_refus_install(monde), monde.config)
    finally:
        monde.srv.chmod(0o700)


@pytest.mark.parametrize("quoi", ["execution", "config"])
def test_sl4a2_un_repertoire_present_mais_non_inscriptible_est_refuse(monde, quoi):
    _sans_root()
    monde.execution.mkdir()
    monde.config.mkdir()
    cible = getattr(monde, quoi)
    cible.chmod(0o555)
    try:
        _exiger_install_incomplete(_refus_install(monde), cible)
    finally:
        cible.chmod(0o700)


@pytest.mark.parametrize("quoi", ["execution", "config"])
def test_sl4a2_un_repertoire_d_un_autre_compte_est_refuse(monde, monkeypatch, quoi):
    """Seul root peut donner un repertoire : on simule un autre compte courant."""
    monde.execution.mkdir()
    monde.config.mkdir()
    reel = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: reel + 4242)
    cible = getattr(monde, quoi)
    msg = _refus_install(monde)
    _exiger_install_incomplete(msg, cible)


def test_sl4a2_tout_present_sans_confiance_donne_le_geste_et_pas_l_installation(
    monde,
):
    monde.execution.mkdir(mode=0o700)
    monde.config.mkdir(mode=0o700)
    msg = _refus_install(monde)
    assert "installation incomplete" not in msg
    assert "env -C" in msg
    assert "/exit" in msg
    assert "jq" in msg
    assert "claude" in msg


def _metadonnees(racine):
    vus = {}
    for chemin in [racine, *racine.rglob("*")]:
        etat = os.lstat(chemin)
        contenu = (
            chemin.read_bytes()
            if chemin.is_file() and not chemin.is_symlink()
            else None
        )
        vus[str(chemin)] = (etat.st_mode, etat.st_mtime_ns, etat.st_ino, contenu)
    return vus


@pytest.mark.parametrize("cas", ["execution", "config", "parent", "tout_present"])
def test_sl4a2_les_sondes_de_l_installation_n_ecrivent_rien(monde, cas):
    if cas != "execution":
        monde.execution.mkdir(mode=0o700)
    if cas not in ("config", "parent"):
        monde.config.mkdir(mode=0o700)
    config = monde.srv / "absent" / "config" if cas == "parent" else monde.config
    avant = _metadonnees(monde.srv)
    with pytest.raises(LancementRefuse):
        confiance(monde, config=config, installe=False)
    assert _metadonnees(monde.srv) == avant


@pytest.mark.parametrize("quoi", ["execution", "config"])
def test_sl4a2_l_acceptation_ne_depend_pas_des_sondes_d_installation(monde, quoi):
    """La confiance `true` est acceptee meme si l'installation parait incomplete :
    les sondes ne portent que le message de refus."""
    _sans_root()
    monde.execution.mkdir()
    ecrire_etat(monde, etat_confiance(monde.execution))
    cible = getattr(monde, quoi)
    cible.chmod(0o555)
    try:
        assert confiance(monde) is None
    finally:
        cible.chmod(0o700)


def test_sl4a2_l_acceptation_ne_demande_pas_que_l_execution_existe(monde):
    ecrire_etat(monde, etat_confiance(monde.execution))
    assert not monde.execution.exists()
    assert confiance(monde, installe=False) is None


def test_sl4a2_un_ancetre_de_confiance_est_accepte_meme_execution_absente(monde):
    ecrire_etat(monde, etat_confiance(monde.execution.parent))
    assert confiance(monde, installe=False) is None


def test_sl4a2_la_confiance_d_un_autre_repertoire_ne_suffit_pas(monde):
    ecrire_etat(
        monde,
        {
            "projects": {
                str(monde.execution): {CLE: False},
                str(monde.lecteur): {CLE: True},
            }
        },
    )
    with pytest.raises(LancementRefuse, match="valeur false"):
        confiance(monde)


def test_sl4a2_config_json_present_est_refuse_meme_avec_un_etat_de_confiance_valide(
    monde,
):
    ecrire_etat(monde, etat_confiance(monde.execution))
    (monde.config / ".config.json").write_text("{}")
    with pytest.raises(LancementRefuse, match=r"\.config\.json"):
        confiance(monde)


def test_sl4a2_config_json_present_est_refuse_meme_sans_claude_json(monde):
    monde.config.mkdir()
    (monde.config / ".config.json").write_text("{}")
    with pytest.raises(LancementRefuse, match=r"\.config\.json"):
        confiance(monde)


@pytest.mark.parametrize(
    "contenu",
    ["", "{", "[]", "null", '"x"', "1", '{"projects": []}', '{"projects": 1}'],
)
def test_sl4a2_un_etat_illisible_ou_de_mauvaise_forme_est_refuse(monde, contenu):
    ecrire_etat(monde, contenu)
    with pytest.raises(LancementRefuse, match="illisible ou invalide"):
        confiance(monde)


def test_sl4a2_un_projet_non_objet_est_refuse_comme_illisible(monde):
    ecrire_etat(monde, {"projects": {str(monde.execution): True}})
    with pytest.raises(LancementRefuse, match="illisible ou invalide"):
        confiance(monde)


@pytest.mark.parametrize(
    "forme", ["lien_casse", "lien_repertoire", "repertoire", "fifo"]
)
def test_sl4a2_un_claude_json_lien_ou_non_regulier_est_refuse(monde, forme):
    monde.config.mkdir()
    fichier = monde.config / ".claude.json"
    if forme == "lien_casse":
        fichier.symlink_to(monde.racine / "rien.json")
    elif forme == "lien_repertoire":
        fichier.symlink_to(monde.config)
    elif forme == "repertoire":
        fichier.mkdir()
    else:
        os.mkfifo(fichier)
    with pytest.raises(LancementRefuse):
        confiance(monde)


@pytest.mark.parametrize(
    "extra,motif",
    [
        ({"mcpServers": {"x": {}}}, "serveurs MCP"),
        ({"env": {"A": "1"}}, "variables d'environnement"),
    ],
)
def test_sl4a2_les_verdicts_mcp_et_env_restent_appliques(monde, extra, motif):
    ecrire_etat(monde, {**etat_confiance(monde.execution), **extra})
    with pytest.raises(LancementRefuse, match=motif):
        confiance(monde)


def test_sl4a2_un_mcp_par_projet_reste_refuse_malgre_la_confiance(monde):
    etat = etat_confiance(monde.execution)
    etat["projects"][str(monde.execution)]["mcpServers"] = {"x": {}}
    ecrire_etat(monde, etat)
    with pytest.raises(LancementRefuse, match="serveurs MCP"):
        confiance(monde)


def test_sl4a2_un_claude_json_absent_reste_accepte_par_les_controles_du_lecteur(
    monde,
):
    """D2 : le `-p` du Lecteur ne depend pas de la confiance ; le tronc commun
    laisse passer l'absence du fichier."""
    monde.config.mkdir()
    lanceur._exiger_sans_mcp(monde.config / ".claude.json")
    assert verifier_config(monde, monde.config) == monde.config


@pytest.mark.parametrize(
    "etat",
    [
        etat_confiance("EXEC"),
        etat_confiance("EXEC", False),
        {"projects": {}},
        {"projects": {"EXEC": {}}},
    ],
    ids=["accepte", "false", "sans_entree", "sans_cle"],
)
def test_sl4a2_le_controle_ne_change_ni_contenu_ni_metadonnees(monde, etat):
    fichier = ecrire_etat(monde, json.dumps(etat).replace("EXEC", str(monde.execution)))
    fichier.chmod(0o640)
    os.utime(fichier, ns=(10**18, 10**18))
    avant = empreinte_fichier(fichier)
    arbre = monde.arbre(monde.config)
    with contextlib.suppress(LancementRefuse):
        confiance(monde)
    assert empreinte_fichier(fichier) == avant
    assert monde.arbre(monde.config) == arbre


def test_sl4a2_le_message_de_refus_donne_le_geste_et_la_verification(monde):
    fichier = ecrire_etat(monde, etat_confiance(monde.execution, False))
    compte = pwd.getpwuid(os.getuid()).pw_name
    with pytest.raises(LancementRefuse) as exc:
        confiance(monde)
    message = str(exc.value)
    assert str(monde.execution) in message
    assert str(fichier) in message
    assert "valeur false" in message
    assert (f"sudo -u {compte} -i env -C {monde.execution} ") in message
    # F2 : la mise a jour automatique est coupee ; l'ordre des variables est libre.
    assert "DISABLE_AUTOUPDATER=1" in message
    assert f"CLAUDE_CONFIG_DIR={monde.config} " in message or (
        f"CLAUDE_CONFIG_DIR={monde.config}" in message
    )
    assert " claude`" in message
    assert "/exit" in message
    assert "jq" in message
    assert "hasTrustDialogAccepted" in message


def test_sl4a2_les_chemins_a_espaces_et_guillemets_sont_cites(tmp_path):
    execution = tmp_path / "un run" / "l'ete"
    config = tmp_path / "ma config" / 'a"b'
    # D15 : le message D11 n'apparait que si execution et config existent, au compte.
    config.mkdir(parents=True, mode=0o700)
    execution.mkdir(parents=True, mode=0o700)
    with pytest.raises(LancementRefuse) as exc:
        lanceur.verifier_confiance_dossier(config, execution=execution)
    message = str(exc.value)
    compte = shlex.quote(pwd.getpwuid(os.getuid()).pw_name)
    assert (f"sudo -u {compte} -i env -C {shlex.quote(str(execution))} ") in message
    assert f"CLAUDE_CONFIG_DIR={shlex.quote(str(config))}" in message
    assert "DISABLE_AUTOUPDATER=1" in message
    assert " claude`" in message
    assert shlex.quote(str(config / ".claude.json")) in message
    assert shlex.quote(f'.projects["{execution}"].hasTrustDialogAccepted') in message


# --- branchement dans preparer_lancement ------------------------------------------


def test_sl4a2_preparer_sans_confiance_refuse_avant_d_ecrire_quoi_que_ce_soit(monde):
    ecrire_etat(monde, etat_confiance(monde.execution, False))
    avant = monde.arbre(monde.racine)
    with pytest.raises(LancementRefuse, match="confiance du dossier"):
        monde.preparer(confiance=False)
    assert monde.arbre(monde.racine) == avant
    assert not (monde.execution / VERROU).exists()
    assert not (monde.lecteur / VERROU).exists()


def test_sl4a2_preparer_sans_config_dir_refuse_sans_le_creer(monde):
    with pytest.raises(LancementRefuse, match="installation incomplete"):
        monde.preparer(confiance=False)
    assert not monde.config.exists()
    assert not (monde.execution / ".claude").exists()


def test_sl4a2_un_lien_vers_un_etat_regulier_reste_suivi_pour_la_confiance(monde):
    """Meme regle que `_exiger_sans_mcp` (test_un_lien_vers_un_etat_regulier_...)."""
    vrai = monde.racine / "vrai.json"
    vrai.write_text(json.dumps(etat_confiance(monde.execution)))
    monde.config.mkdir()
    (monde.config / ".claude.json").symlink_to(vrai)
    assert confiance(monde) is None


def test_sl4a2_preparer_avec_confiance_reussit_et_ne_touche_pas_le_fichier(monde):
    fichier = ecrire_etat(monde, etat_confiance(monde.execution))
    avant = empreinte_fichier(fichier)
    monde.preparer_puis_liberer(confiance=False)
    assert empreinte_fichier(fichier) == avant


def test_sl4a2_la_confiance_du_lecteur_n_est_pas_exigee(monde):
    """Un `.claude.json` sans entree pour le Lecteur ne gene pas : `-p` n'en pose
    pas (D2)."""
    ecrire_etat(monde, etat_confiance(monde.execution))
    assert (
        str(monde.lecteur)
        not in json.loads((monde.config / ".claude.json").read_text())["projects"]
    )
    monde.preparer_puis_liberer(confiance=False)


def test_sl4a2_la_confiance_du_lecteur_seule_ne_suffit_pas_a_sophia(monde):
    ecrire_etat(monde, etat_confiance(monde.lecteur))
    with pytest.raises(LancementRefuse, match="aucune entree pour ce repertoire"):
        monde.preparer(confiance=False)


def test_sl4a2_la_cle_est_le_repertoire_resolu_pas_le_lien_passe(monde):
    lien = monde.srv / "lien_run"
    lien.symlink_to(monde.execution)
    ecrire_etat(monde, etat_confiance(monde.execution))
    monde.preparer_puis_liberer(execution=lien, confiance=False)
    # La cle au nom du lien, elle, n'est pas celle que le moteur lit.
    ecrire_etat(monde, etat_confiance(lien))
    with pytest.raises(LancementRefuse, match="aucune entree pour ce repertoire"):
        monde.preparer(execution=lien, confiance=False)


def test_sl4a2_un_drapeau_retire_pendant_version_est_refuse_et_les_verrous_rendus(
    monde, enfants
):
    """Revalidation sous verrou apres `--version`, qui peut reecrire l'etat."""
    fichier = ecrire_etat(monde, etat_confiance(monde.execution))
    monde.moteur.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "{VERSION_VALIDE}"; '
        f"echo '{{}}' > '{fichier}'; exit 0; fi\nexit 99\n"
    )
    with pytest.raises(LancementRefuse, match="confiance du dossier"):
        monde.preparer(confiance=False)
    exiger_libre(enfants, monde.execution)
    exiger_libre(enfants, monde.lecteur)


@pytest.mark.parametrize("brut", ["\u202e", "\u0085"], ids=["U+202E", "U+0085"])
def test_sl4a2_une_valeur_non_ascii_apparait_echappee_dans_le_refus(monde, brut):
    ecrire_etat(
        monde,
        {"projects": {str(monde.execution): {CLE: "x\u202ey\u0085z"}}},
    )
    with pytest.raises(LancementRefuse) as e:
        confiance(monde)
    message = str(e.value)
    assert "\\u202e" in message
    assert "\\u0085" in message
    assert brut not in message


def test_sl4a2_main_sans_confiance_rend_1_nomme_le_geste_et_ne_lance_pas(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    fichier = monde.config / ".claude.json"
    fichier.unlink()
    # D15 : execution presente, au compte, 0700 -> message D11 et non « incomplete ».
    monde.execution.mkdir(mode=0o700, exist_ok=True)
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    assert err.startswith("sophia : ")
    assert "Traceback" not in err
    assert "confiance du dossier" in err
    assert "/exit" in err
    assert faux_moteur["exec"] == []


# SL4b1a, correctifs de la passe adverse 1 (F2, F3), ecrits d'apres le contrat.


def test_sl4b1a_f2_le_geste_de_confiance_pose_disable_autoupdater(monde):
    # Une mise a jour faite par la session `claude` lancee a la main ferait refuser
    # tout lancement ensuite (version non attendue) : la commande du geste la coupe.
    monde.execution.mkdir(mode=0o700)
    monde.config.mkdir(mode=0o700)
    msg = _refus_install(monde)
    commande = msg.split("`")[1]  # le premier segment entre accents graves : le geste
    mots = shlex.split(commande)
    assert "DISABLE_AUTOUPDATER=1" in mots, commande
    assert "claude" in mots
    assert mots.index("DISABLE_AUTOUPDATER=1") < mots.index("claude")


def _moteur_lie(monde, tmp_path):
    versions = tmp_path / "versions"
    versions.mkdir()
    cible = versions / "2.1.322"
    cible.write_text("#!/bin/sh\necho '2.1.322 (Claude Code)'\n")
    cible.chmod(0o755)
    bin_ = tmp_path / "bin-lien"
    bin_.mkdir()
    (bin_ / "claude").symlink_to(cible)
    return bin_, cible


def test_sl4b1a_f3_la_commande_rendue_est_le_chemin_resolu_sans_lien(monde, tmp_path):
    bin_, cible = _moteur_lie(monde, tmp_path)
    (commande,) = construire_commande({"PATH": str(bin_)})
    assert commande == os.path.realpath(bin_ / "claude") == str(cible.resolve())
    assert not os.path.islink(commande)


def test_sl4b1a_f3_un_lien_qui_bascule_apres_la_resolution_n_execute_pas_la_cible_neuve(
    monde, tmp_path
):
    bin_, cible = _moteur_lie(monde, tmp_path)
    neuve = cible.parent / "2.1.323"
    neuve.write_text("#!/bin/sh\necho '2.1.323 (Claude Code)'\n")
    neuve.chmod(0o755)
    (commande,) = construire_commande({"PATH": str(bin_)})
    # l'installeur natif bascule le lien entre la lecture de version et l'exec
    (bin_ / "claude.tmp").symlink_to(neuve)
    os.replace(bin_ / "claude.tmp", bin_ / "claude")
    sortie = subprocess.run(
        [commande], capture_output=True, text=True, check=False
    ).stdout
    assert "2.1.322" in sortie and "2.1.323" not in sortie


def test_sl4b1a_f3_la_version_est_lue_sur_le_meme_chemin_que_celui_de_l_exec(
    monde, tmp_path
):
    bin_, cible = _moteur_lie(monde, tmp_path)
    vus = []

    def lecteur(moteur, environnement, repertoire):
        vus.append(moteur)
        return VERSION_VALIDE

    env = {**monde.base, "PATH": str(bin_)}
    lancement = monde.preparer(version_moteur=lecteur, base=env)
    assert vus == [lancement.commande[0]] == [str(cible.resolve())]
    assert not os.path.islink(lancement.commande[0])


# --- L2 (H2) : SIGCHLD ignore, la version ne se lit pas ----------------------


@pytest.mark.parametrize("code", [0, 1])
def test_sigchld_ignore_refuse_la_lecture_de_version(tmp_path, code):
    """Sous SIG_IGN le noyau recolte le fils, subprocess invente rc 0 : un moteur qui
    sort 1 passerait. Refus LancementRefuse quel que soit son code ; la disposition
    retablie, le meme moteur (code 0) se lit."""
    moteur = moteur_sh(tmp_path / "m", f"echo '{VERSION_VALIDE}'\nexit {code}")
    precedent = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    try:
        with pytest.raises(LancementRefuse):
            lire(moteur, tmp_path)
    finally:
        signal.signal(signal.SIGCHLD, precedent)
    if code == 0:
        assert verifier_version_moteur(lire(moteur, tmp_path)) == (2, 1, 322)


# --- SL4b2e : prise du verrou a attente bornee (bancs 1-8) -------------------------
# Contrat : registre sophia-sl4b2.md, « Cadrage SL4b2e ... — contrat », « Prise
# bornee » et « Contrat de tests » 1-8. Le detenteur est toujours un vrai processus
# (`TENIR`) ; l'horloge et le sommeil sont injectes : aucun banc ne dort pour de bon,
# sauf le banc 3, dont le sommeil reel suit la sortie du detenteur.

FLOCK_NB = fcntl.LOCK_EX | fcntl.LOCK_NB
EPSILON = 1e-9


class Temps:
    """Horloge et sommeil du banc : le sommeil avance l'horloge, rien ne dort."""

    def __init__(self, depart: float = 1000.0):
        self.depart = depart
        self.t = depart
        self.sommeils: list[float] = []

    def horloge(self) -> float:
        return self.t

    def sommeil(self, duree: float) -> None:
        self.sommeils.append(duree)
        self.t += duree


def _cible(descripteur: int) -> str:
    try:
        return os.readlink(f"/proc/self/fd/{descripteur}")
    except OSError:
        return "?"


def espionner_flock(monkeypatch, temps: Temps | None = None, panne=None) -> list:
    """Chaque `flock` du processus : (descripteur, operation, cible, instant du banc).
    `panne(descripteur)` rend une exception a lever a la place du vrai `flock`."""
    appels: list = []
    reel = fcntl.flock

    def flock(descripteur, operation):
        appels.append(
            (descripteur, operation, _cible(descripteur), temps.t if temps else None)
        )
        if panne is not None and (erreur := panne(descripteur)) is not None:
            raise erreur
        return reel(descripteur, operation)

    monkeypatch.setattr(fcntl, "flock", flock)
    return appels


def espionner_ouvertures(monkeypatch, chemin: Path) -> list:
    vues: list = []
    reel = os.open

    def ouvrir(fichier, *a, **kw):
        if os.fspath(fichier) == os.fspath(chemin):
            vues.append(fichier)
        return reel(fichier, *a, **kw)

    monkeypatch.setattr(os, "open", ouvrir)
    return vues


def fds_ouverts() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


def tiers_refuse(enfants, execution: Path) -> None:
    """Une description neuve, dans un autre processus : LOCK_NB echoue."""
    tiers = enfants(TENIR, execution)
    assert tiers.ligne() == "refuse"
    assert tiers.proc.wait(DELAI) == 3


def test_sl4b2e_le_pas_du_verrou_est_positif_et_court():
    assert 0 < lanceur.PAS_VERROU_S <= 1.0
    assert issubclass(lanceur.VerrouTenu, LancementRefuse)


@pytest.mark.parametrize("forme", ["attente_0", "attente_0.0", "defaut"])
@pytest.mark.parametrize("tenu", [False, True], ids=["libre", "tenu"])
def test_sl4b2e_1_attente_nulle_une_tentative_aucun_sommeil(
    tmp_path, enfants, monkeypatch, forme, tenu
):
    execution = tmp_path / "x"
    detenteur = tenir(enfants, execution) if tenu else None
    temps = Temps()
    appels = espionner_flock(monkeypatch, temps)
    kw = {"horloge": temps.horloge, "sommeil": temps.sommeil}
    if forme == "attente_0":
        kw["attente"] = 0
    elif forme == "attente_0.0":
        kw["attente"] = 0.0
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    if tenu:
        with pytest.raises(lanceur.VerrouTenu):
            prendre_verrou(execution, **kw)
        assert fds_ouverts() == avant
    else:
        os.close(prendre_verrou(execution, **kw))
    assert len(appels) == 1
    assert appels[0][1] == FLOCK_NB
    assert temps.sommeils == []
    if detenteur is not None:
        assert detenteur.finir() == 0


@pytest.mark.parametrize("tenu", ["sophia", "lecteur"])
def test_sl4b2e_1_preparer_lancement_refuse_sans_attendre(
    monde, enfants, monkeypatch, tenu
):
    """Non-regression : le lancement de Sophia ne reessaie aucun des deux verrous."""
    monde.preparer_puis_liberer()
    execution = monde.execution if tenu == "sophia" else monde.lecteur
    detenteur = tenir(enfants, execution)
    appels = espionner_flock(monkeypatch)
    with pytest.raises(LancementRefuse):
        monde.preparer()
    cible = str((execution / VERROU).resolve())
    sur_le_verrou = [a for a in appels if a[2] == cible]
    assert len(sur_le_verrou) == 1
    assert sur_le_verrou[0][1] == FLOCK_NB
    assert detenteur.finir() == 0


@pytest.mark.parametrize("attente", [0.05, 0.1, 0.35, 1.0])
def test_sl4b2e_2_tenu_par_un_autre_processus_attend_borne_puis_refuse_tenu(
    tmp_path, enfants, monkeypatch, attente
):
    execution = tmp_path / "x"
    detenteur = tenir(enfants, execution)
    temps = Temps()
    appels = espionner_flock(monkeypatch, temps)
    ouvertures = espionner_ouvertures(monkeypatch, execution / VERROU)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises(lanceur.VerrouTenu):
        prendre_verrou(
            execution, attente=attente, horloge=temps.horloge, sommeil=temps.sommeil
        )
    echeance = temps.depart + attente
    # Refus apres l'echeance, jamais avant ; sommeils bornes en somme et un a un.
    assert temps.t >= echeance - EPSILON
    assert sum(temps.sommeils) <= attente + EPSILON
    assert all(0 < s <= lanceur.PAS_VERROU_S + EPSILON for s in temps.sommeils)
    # Une tentative avant tout sommeil et apres chacun ; la derniere a l'echeance.
    assert len(appels) == len(temps.sommeils) + 1
    assert appels[-1][3] >= echeance - EPSILON
    # Une seule ouverture, toutes les tentatives non bloquantes sur ce descripteur.
    assert len(ouvertures) == 1
    assert {(a[0], a[1]) for a in appels} == {(appels[0][0], FLOCK_NB)}
    assert fds_ouverts() == avant
    assert detenteur.finir() == 0


def test_sl4b2e_3_detenteur_qui_relache_pendant_l_attente_la_prise_reussit(
    tmp_path, enfants
):
    execution = tmp_path / "x"
    detenteur = tenir(enfants, execution)
    codes: list[int] = []

    def sommeil(duree):
        if not codes:
            # Le detenteur sort : le noyau libere son flock.
            codes.append(detenteur.finir())
        time.sleep(duree)

    fd = prendre_verrou(execution, attente=DELAI, sommeil=sommeil)
    try:
        assert codes == [0]
        assert os.fstat(fd).st_ino == (execution / VERROU).stat().st_ino
        tiers_refuse(enfants, execution)
    finally:
        os.close(fd)
    exiger_libre(enfants, execution)


@pytest.mark.parametrize("forme", ["recule", "figee", "saute"])
def test_sl4b2e_4_horloge_qui_recule_ou_se_fige_reste_bornee(
    tmp_path, enfants, monkeypatch, forme
):
    execution = tmp_path / "x"
    detenteur = tenir(enfants, execution)
    attente = 0.5
    lectures: list[float] = []

    def horloge():
        n = len(lectures)
        if forme == "recule":
            valeur = 1000.0 - 7.0 * n
        elif forme == "figee":
            valeur = 1000.0
        else:  # saute au-dela de l'echeance des la seconde lecture
            valeur = 1000.0 if n == 0 else 1e9
        lectures.append(valeur)
        return valeur

    sommeils: list[float] = []
    appels = espionner_flock(monkeypatch)
    with pytest.raises(lanceur.VerrouTenu):
        prendre_verrou(
            execution, attente=attente, horloge=horloge, sommeil=sommeils.append
        )
    assert sum(sommeils) <= attente + EPSILON
    assert all(0 < s <= lanceur.PAS_VERROU_S + EPSILON for s in sommeils)
    assert len(appels) <= math.ceil(attente / lanceur.PAS_VERROU_S) + 2
    if forme == "saute":
        assert sommeils == []
    assert detenteur.finir() == 0


@pytest.mark.parametrize("numero", [errno.EIO, errno.ENOLCK, errno.EBADF])
def test_sl4b2e_5_erreur_hors_blocking_io_refus_immediat_sans_sommeil(
    tmp_path, monkeypatch, numero
):
    execution = tmp_path / "x"
    temps = Temps()
    appels = espionner_flock(
        monkeypatch, temps, panne=lambda fd: OSError(numero, "panne du banc")
    )
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises((OSError, LancementRefuse)) as info:
        prendre_verrou(
            execution, attente=5.0, horloge=temps.horloge, sommeil=temps.sommeil
        )
    assert not isinstance(info.value, lanceur.VerrouTenu)
    assert not isinstance(info.value, BlockingIOError)
    assert len(appels) == 1
    assert temps.sommeils == []
    assert fds_ouverts() == avant


def test_sl4b2e_5_verrou_non_vide_refuse_apres_prise_sans_attendre(
    tmp_path, monkeypatch
):
    """Le controle « fichier regulier vide » tient toujours, apres la prise."""
    execution = tmp_path / "x"
    os.close(prendre_verrou(execution))
    (execution / VERROU).write_bytes(b"pas vide")
    temps = Temps()
    appels = espionner_flock(monkeypatch, temps)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises(LancementRefuse) as info:
        prendre_verrou(
            execution, attente=5.0, horloge=temps.horloge, sommeil=temps.sommeil
        )
    assert not isinstance(info.value, lanceur.VerrouTenu)
    assert len(appels) == 1
    assert temps.sommeils == []
    assert fds_ouverts() == avant


@pytest.mark.parametrize(
    "attente",
    [-1, -0.001, float("nan"), float("inf"), float("-inf"), "1", None, 1j, b"1"],
    ids=repr,
)
@pytest.mark.parametrize("repertoire", ["absent", "present"])
def test_sl4b2e_6_attente_invalide_refusee_avant_toute_ouverture(
    tmp_path, monkeypatch, attente, repertoire
):
    execution = tmp_path / "x"
    if repertoire == "present":
        execution.mkdir(mode=0o700)
    temps = Temps()
    appels = espionner_flock(monkeypatch, temps)
    ouvertures = espionner_ouvertures(monkeypatch, execution / VERROU)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises((TypeError, ValueError)):
        prendre_verrou(
            execution, attente=attente, horloge=temps.horloge, sommeil=temps.sommeil
        )
    assert ouvertures == [] and appels == [] and temps.sommeils == []
    assert fds_ouverts() == avant
    if repertoire == "absent":
        assert not execution.exists()
    else:
        assert os.listdir(execution) == []


@pytest.mark.parametrize("attente", [10**400, -(10**400), 10**309], ids=repr)
@pytest.mark.parametrize("repertoire", ["absent", "present"])
def test_sl4b2e_k5_entier_hors_de_float_est_un_value_error_rien_cree(
    tmp_path, monkeypatch, attente, repertoire
):
    # K5 : la docstring promet TypeError ou ValueError ; jamais OverflowError.
    execution = tmp_path / "x"
    if repertoire == "present":
        execution.mkdir(mode=0o700)
    temps = Temps()
    appels = espionner_flock(monkeypatch, temps)
    ouvertures = espionner_ouvertures(monkeypatch, execution / VERROU)
    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises(ValueError) as info:
        prendre_verrou(
            execution, attente=attente, horloge=temps.horloge, sommeil=temps.sommeil
        )
    assert not isinstance(info.value, OverflowError)
    assert ouvertures == [] and appels == [] and temps.sommeils == []
    assert fds_ouverts() == avant
    if repertoire == "absent":
        assert not execution.exists()
    else:
        assert os.listdir(execution) == []


def test_sl4b2e_7_interruption_du_sommeil_remonte_descripteur_ferme(
    tmp_path, enfants, monkeypatch
):
    execution = tmp_path / "x"
    detenteur = tenir(enfants, execution)
    sommeils: list[float] = []

    def sommeil(duree):
        sommeils.append(duree)
        raise KeyboardInterrupt

    gc.collect()  # voir le commentaire de tete
    avant = fds_ouverts()
    with pytest.raises(KeyboardInterrupt):
        prendre_verrou(execution, attente=5.0, sommeil=sommeil)
    assert len(sommeils) == 1
    assert fds_ouverts() == avant
    assert detenteur.finir() == 0
    exiger_libre(enfants, execution)


def test_sl4b2e_8_seconde_prise_du_meme_processus_epuise_l_attente_puis_refuse(
    tmp_path, enfants, monkeypatch
):
    execution = tmp_path / "x"
    premier = prendre_verrou(execution)
    try:
        temps = Temps()
        gc.collect()  # voir le commentaire de tete
        avant = fds_ouverts()
        with pytest.raises(lanceur.VerrouTenu):
            prendre_verrou(
                execution, attente=0.3, horloge=temps.horloge, sommeil=temps.sommeil
            )
        assert temps.t >= temps.depart + 0.3 - EPSILON
        assert sum(temps.sommeils) <= 0.3 + EPSILON
        assert fds_ouverts() == avant
        # La premiere prise tient toujours.
        tiers_refuse(enfants, execution)
    finally:
        os.close(premier)
    exiger_libre(enfants, execution)


# --- SL5b2 : --sorties du hook SessionStart --------------------------------------


def _args_sorties(execution: Path) -> dict[str, list[str]]:
    """evenement -> arguments `--sorties` du settings ecrit (vide si absent)."""
    reglages = json.loads((execution / ".claude" / "settings.json").read_text())
    rendu = {}
    for evenement, entrees in reglages["hooks"].items():
        for entree in entrees:
            for crochet in entree["hooks"]:
                args = crochet["args"]
                rendu[evenement] = [
                    args[i + 1] for i, a in enumerate(args) if a == "--sorties"
                ]
    return rendu


def test_sl5b2_le_profil_sophia_ecrit_porte_sorties_sur_le_seul_sessionstart(monde):
    monde.preparer_puis_liberer()
    rendu = _args_sorties(monde.execution)
    assert rendu.pop("SessionStart") == [str(monde.sorties)]
    assert all(v == [] for v in rendu.values()) and rendu


def test_sl5b2_le_chemin_rendu_est_le_chemin_resolu_meme_par_un_lien(monde):
    reel = monde.srv / "reel_sorties"
    reel.mkdir(mode=0o700)
    lien = monde.srv / "lien_sorties"
    lien.symlink_to(reel)
    monde.preparer_puis_liberer(sorties=lien)
    (valeur,) = _args_sorties(monde.execution)["SessionStart"]
    assert valeur == str(reel.resolve())
    assert valeur != str(lien)


def test_sl5b2_le_profil_du_lecteur_ecrit_ne_porte_aucun_sorties_ni_sessionstart(monde):
    monde.preparer_puis_liberer()
    reglages = json.loads((monde.lecteur / ".claude" / "settings.json").read_text())
    assert "SessionStart" not in reglages["hooks"]
    assert "--sorties" not in json.dumps(reglages)


# --- SL5b2 R1 : un `$` dans un chemin rendu dans un hook est refuse --------------


# --- SL5b2 R4 : un `$` dans un chemin est refuse A L'ADMISSION (decision 2026-11-14) ---
# Le refus de rendu (R1) reste en filet (test_rendu_claude_code) ; ici, le lanceur
# refuse avant le verrou et avant toute ecriture, par son refus type, en nommant
# l'option (jamais la valeur).


def _arbre_du_monde(racine):
    vu = {}
    for base, dirs, fichiers in os.walk(racine):
        for n in dirs + fichiers:
            p = os.path.join(base, n)
            s = os.lstat(p)
            vu[p] = (s.st_mode, s.st_size, s.st_mtime_ns, s.st_ino)
    return vu


@pytest.mark.parametrize(
    "champ", ["sorties", "execution", "journal", "repertoire_lecteur"]
)
@pytest.mark.parametrize("valeur", ["a$b", "${CLAUDE_PROJECT_DIR}"])
def test_sl5b2_r4_un_dollar_dans_un_chemin_est_refuse_a_l_admission(
    monde, champ, valeur
):
    cible = monde.srv / ("dollar" + valeur)
    if champ == "journal":
        cible.mkdir(mode=0o700)
    monde.poser_confiance(None, cible if champ == "execution" else None)
    avant = _arbre_du_monde(monde.racine)
    with pytest.raises(LancementRefuse) as info:
        monde.preparer(confiance=False, **{champ: cible})
    assert not isinstance(info.value, DefinitionInvalide)
    message = str(info.value)
    assert "--" + champ.replace("_", "-") in message or champ in message
    assert "dollar" + valeur not in message
    assert str(cible) not in message
    assert _arbre_du_monde(monde.racine) == avant


@pytest.mark.parametrize(
    "champ", ["sorties", "execution", "journal", "repertoire_lecteur"]
)
def test_sl5b2_r4_temoin_le_meme_chemin_sans_dollar_est_admis(monde, champ):
    cible = monde.srv / "dollar_absent"
    if champ == "journal":
        cible.mkdir(mode=0o700)
    monde.poser_confiance(None, cible if champ == "execution" else None)
    monde.preparer_puis_liberer(confiance=False, **{champ: cible})


def test_sl5b2_s2_un_interpreteur_a_dollar_est_refuse_par_le_lanceur(
    monde, monkeypatch
):
    # Tue le mutant `if "$" in sys.executable:` -> `if False:` : sans ce refus
    # propre, seul le filet du rendu leve (DefinitionInvalide, hors contrat).
    valeur = "/opt/dollar$bin/python"
    monde.poser_confiance()
    monkeypatch.setattr(sys, "executable", valeur)
    avant = _arbre_du_monde(monde.racine)
    with pytest.raises(LancementRefuse) as info:
        monde.preparer(confiance=False)
    assert not isinstance(info.value, DefinitionInvalide)
    assert "interpreteur" in str(info.value)
    assert valeur not in str(info.value)
    assert "dollar$bin" not in str(info.value)
    assert _arbre_du_monde(monde.racine) == avant


# --- V0-2c1 (J1, J2) : la session de Sophia ne recoit jamais de jeton ------------------
# Registre V0-2c, decision Q1 : le jeton du config dir va au Lecteur `-p` seul.

_JETON_V0_2C1 = "sk-ant-oat01-SENTINELLE-SOPHIA-4e8a"
_VARIABLES_AUTH_V0_2C1 = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)


def _poser_jeton_v0_2c1(config: Path) -> None:
    for p in reversed([p for p in (config, *config.parents) if not p.exists()]):
        p.mkdir(mode=0o700)
    fichier = config / ".sophia-jeton"
    fichier.write_text(_JETON_V0_2C1 + "\n")
    fichier.chmod(0o600)


@pytest.mark.parametrize("variable", _VARIABLES_AUTH_V0_2C1)
def test_jeton_v0_2c1_variable_d_auth_recue_hors_de_l_environnement(monde, variable):
    env = construire_environnement({variable: "TEMOIN"}, monde.config)
    assert variable not in env
    assert "TEMOIN" not in env.values()


@pytest.mark.parametrize("present", [True, False], ids=["fichier", "sans_fichier"])
def test_jeton_v0_2c1_la_session_de_sophia_ne_recoit_ni_jeton_ni_auth_recue(
    monde, faux_moteur, monkeypatch, present
):
    for v in _VARIABLES_AUTH_V0_2C1:
        monkeypatch.setenv(v, "RECUE")
    base = {**monde.base, **{v: "RECUE" for v in _VARIABLES_AUTH_V0_2C1}}
    if present:
        _poser_jeton_v0_2c1(monde.config)
    lancement = monde.preparer(base=base)
    with pytest.raises(Exec):
        executer(lancement)
    ((_, _, env),) = faux_moteur["exec"]
    for vu in (env, dict(lancement.environnement)):
        assert not set(_VARIABLES_AUTH_V0_2C1) & set(vu)
        assert not any(n.startswith("CLAUDE_CODE_USE_") for n in vu)
        assert "RECUE" not in vu.values()
        assert _JETON_V0_2C1 not in vu.values()
    assert _JETON_V0_2C1 not in repr(lancement)


# --- V0-2c3 : contrat F1 (fenetre), `executer` se place par `fchdir` --------------
#
# Registre sophia-v0-2c, « Contrat F1 (fenetre) ». Le repertoire d'execution est ancre
# sous les verrous, juste apres la revalidation ; tout ce qui change ensuite le
# repertoire designe par le chemin, ou le fichier de verrou qu'il contient, est un
# refus avant `exec`. Les echanges ci-dessous agissent comme le ferait un compte qui
# ecrit dans le parent : renommer, recreer, poser un lien, supprimer.


def _f1_ancien(monde) -> Path:
    return monde.srv / "run-ancien"


def _f1_recree_par_copie(monde):
    """Renomme puis recree au meme chemin, contenu copie : `.sophia-verrou` y est un
    fichier neuf, vide."""
    monde.execution.rename(_f1_ancien(monde))
    shutil.copytree(_f1_ancien(monde), monde.execution, symlinks=True)
    assert (monde.execution / VERROU).read_bytes() == b""


def _f1_recree_avec_le_verrou_tenu(monde):
    """Recree au meme chemin, et y deplace le fichier de verrou tenu lui-meme."""
    monde.execution.rename(_f1_ancien(monde))
    shutil.copytree(
        _f1_ancien(monde),
        monde.execution,
        symlinks=True,
        ignore=shutil.ignore_patterns(VERROU),
    )
    os.rename(_f1_ancien(monde) / VERROU, monde.execution / VERROU)


def _f1_recree_avec_lien_dur(monde):
    """Recree au meme chemin, avec un lien dur vers le verrou tenu."""
    monde.execution.rename(_f1_ancien(monde))
    shutil.copytree(
        _f1_ancien(monde),
        monde.execution,
        symlinks=True,
        ignore=shutil.ignore_patterns(VERROU),
    )
    os.link(_f1_ancien(monde) / VERROU, monde.execution / VERROU)


def _f1_lien_vers_l_original(monde):
    monde.execution.rename(_f1_ancien(monde))
    monde.execution.symlink_to(_f1_ancien(monde))


def _f1_lien_ailleurs(monde):
    ailleurs = monde.srv / "ailleurs"
    shutil.copytree(monde.execution, ailleurs, symlinks=True)
    monde.execution.rename(_f1_ancien(monde))
    monde.execution.symlink_to(ailleurs)


def _f1_supprime(monde):
    shutil.rmtree(monde.execution)


def _f1_verrou_remplace(monde):
    """Meme repertoire (meme dev/ino), autre fichier sous le meme nom : le cas qu'une
    identite de repertoire seule ne voit pas."""
    (monde.execution / VERROU).unlink()
    (monde.execution / VERROU).write_bytes(b"")


def _f1_verrou_absent(monde):
    (monde.execution / VERROU).unlink()


def _f1_verrou_en_lien(monde):
    """Le nom du verrou devient un lien vers le fichier tenu : sans suivre de lien,
    ce n'est plus lui."""
    os.rename(monde.execution / VERROU, monde.execution / "verrou-ancien")
    os.symlink("verrou-ancien", monde.execution / VERROU)


F1_ECHANGES_REPERTOIRE = {
    "recree_par_copie": _f1_recree_par_copie,
    "recree_avec_le_verrou_tenu": _f1_recree_avec_le_verrou_tenu,
    "recree_avec_lien_dur": _f1_recree_avec_lien_dur,
    "lien_vers_l_original": _f1_lien_vers_l_original,
    "lien_ailleurs": _f1_lien_ailleurs,
    "supprime": _f1_supprime,
}
F1_ECHANGES_VERROU = {
    "verrou_remplace": _f1_verrou_remplace,
    "verrou_absent": _f1_verrou_absent,
    "verrou_en_lien": _f1_verrou_en_lien,
}
F1_ECHANGES = {**F1_ECHANGES_REPERTOIRE, **F1_ECHANGES_VERROU}


def _f1_renomme_puis_remis(monde):
    monde.execution.rename(_f1_ancien(monde))
    _f1_ancien(monde).rename(monde.execution)


def exiger_refus_de_fenetre(
    erreur: BaseException, repertoire: Path, *, verrou: bool
) -> None:
    """F1.d : refus type, la cause d'une OSError sans son `filename` brut ni son
    `[Errno n]`. Le libelle depend du cas, exige exactement : `verrou=False` (le
    repertoire est remplace ou supprime) « repertoire d'execution remplace :
    <chemin> » ; `verrou=True` (repertoire inchange, `.sophia-verrou` absent, remplace
    ou en lien) « verrou du repertoire d'execution absent ou remplace : <chemin> »."""
    assert isinstance(erreur, RepertoireRemplace)
    assert isinstance(erreur, LancementRefuse)
    message = str(erreur)
    if verrou:
        attendu = f"verrou du repertoire d'execution absent ou remplace : {repertoire}"
    else:
        attendu = f"repertoire d'execution remplace : {repertoire}"
    assert message.startswith(attendu), message
    assert "Errno" not in message
    assert VERROU not in message
    if erreur.__cause__ is not None:
        assert isinstance(erreur.__cause__, OSError)
        assert str(erreur.__cause__) not in message


def exiger_rien_lance(faux_moteur) -> None:
    assert faux_moteur["exec"] == []
    assert faux_moteur["fchdir"] == []
    assert faux_moteur["chdir"] == []


@pytest.mark.parametrize("echange", list(F1_ECHANGES))
def test_f1_c3_echange_apres_preparer_refuse_avant_exec(monde, faux_moteur, echange):
    """B2 / B4 : entre `preparer_lancement` et `executer`."""
    courant = os.getcwd()
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    F1_ECHANGES[echange](monde)
    with pytest.raises(LancementRefuse) as info:
        executer(lancement)
    exiger_refus_de_fenetre(
        info.value, monde.execution, verrou=echange in F1_ECHANGES_VERROU
    )
    exiger_rien_lance(faux_moteur)
    assert os.getcwd() == courant
    assert fds_ouverts() == ouverts


@pytest.mark.parametrize(
    "echange",
    ["recree_par_copie", "lien_vers_l_original", "supprime", "verrou_remplace"],
)
def test_f1_c3_echange_apres_preparer_via_main_rend_1_sur_stderr(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, capsys, echange
):
    reel = lanceur.preparer_lancement

    def preparer(*a, **kw):
        lancement = reel(*a, **kw)
        F1_ECHANGES[echange](monde)
        return lancement

    monkeypatch.setattr(lanceur, "preparer_lancement", preparer)
    courant = os.getcwd()
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    assert main(arguments(monde)) == 1
    err = capsys.readouterr().err
    if echange in F1_ECHANGES_VERROU:
        attendu = (
            f"verrou du repertoire d'execution absent ou remplace : {monde.execution}"
        )
    else:
        attendu = f"repertoire d'execution remplace : {monde.execution}"
    assert err.startswith(f"sophia : {attendu}")
    assert "Traceback" not in err
    assert "Errno" not in err
    exiger_rien_lance(faux_moteur)
    assert os.getcwd() == courant
    assert fds_ouverts() == ouverts


def test_f1_c3_renomme_puis_remis_apres_preparer_passe(monde, faux_moteur):
    """Le meme repertoire, remis a sa place : voulu (F1.d)."""
    lancement = monde.preparer()
    _f1_renomme_puis_remis(monde)
    with pytest.raises(Exec):
        executer(lancement)
    exiger_place_dans(faux_moteur, monde.execution)


@pytest.mark.parametrize("etape", ["ecrire_profil", "version_moteur"])
@pytest.mark.parametrize(
    "echange",
    [
        "recree_par_copie",
        "recree_avec_le_verrou_tenu",
        "recree_avec_lien_dur",
        "lien_vers_l_original",
        "lien_ailleurs",
        "verrou_remplace",
    ],
)
def test_f1_c3_echange_pendant_les_profils_ou_la_version_refuse_avant_exec(
    monde, faux_moteur, monkeypatch, etape, echange
):
    """B3 (CR-c3-4) : l'echange a lieu sous les verrous, au moment ou le profil de
    Sophia s'ecrit ou dans le `--version` du moteur, et reste en place. Prouve que
    l'ancre est prise avant ces etapes (`recree_avec_le_verrou_tenu` : une ancre prise
    apres contiendrait le fichier tenu et passerait) et que le lancement est refuse
    avant `exec` ; le refus peut venir de `executer`. Ne prouve rien de la fenetre
    entre la revalidation et la designation : voir
    `test_f1_c3_echange_a_la_fin_de_la_revalidation_refuse_avant_les_profils`."""
    if etape == "ecrire_profil":
        reel = lanceur.ecrire_profil
        faits = []

        def ecrire(*a, **kw):
            if not faits:
                faits.append(echange)
                F1_ECHANGES[echange](monde)
            return reel(*a, **kw)

        monkeypatch.setattr(lanceur, "ecrire_profil", ecrire)
        kw = {}
    else:

        def version(commande, environnement, execution):
            F1_ECHANGES[echange](monde)
            return VERSION_VALIDE

        kw = {"version_moteur": version}
    courant = os.getcwd()
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    with pytest.raises(LancementRefuse) as info:
        executer(monde.preparer(**kw))
    assert "Errno" not in str(info.value)
    exiger_rien_lance(faux_moteur)
    assert os.getcwd() == courant
    assert fds_ouverts() == ouverts


@pytest.mark.parametrize("etape", ["ecrire_profil", "version_moteur"])
def test_f1_c3_renomme_puis_remis_dans_la_fenetre_passe(
    monde, faux_moteur, monkeypatch, etape
):
    """Temoin de B3 : sans changement d'identite, le banc d'echange accepte."""
    if etape == "ecrire_profil":
        reel = lanceur.ecrire_profil

        def ecrire(*a, **kw):
            _f1_renomme_puis_remis(monde)
            return reel(*a, **kw)

        monkeypatch.setattr(lanceur, "ecrire_profil", ecrire)
        kw = {}
    else:

        def version(commande, environnement, execution):
            _f1_renomme_puis_remis(monde)
            return VERSION_VALIDE

        kw = {"version_moteur": version}
    with pytest.raises(Exec):
        executer(monde.preparer(**kw))
    exiger_place_dans(faux_moteur, monde.execution)


@pytest.mark.parametrize("appel", ["fchdir", "set_inheritable", "execvpe"])
@pytest.mark.parametrize(
    "erreur",
    [OSError(errno.EIO, "panne du banc"), KeyboardInterrupt()],
    ids=["oserror", "interruption"],
)
def test_f1_c3_panne_dans_executer_ne_laisse_aucun_descripteur(
    monde, faux_moteur, enfants, monkeypatch, appel, erreur
):
    """B5 / F1.e : l'echec remonte tel quel, ni l'ancre ni le verrou ne restent."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    reel = getattr(os, appel)

    def panne(*a, **kw):
        raise erreur

    monkeypatch.setattr(os, appel, panne)
    with pytest.raises(type(erreur)) as info:
        executer(lancement)
    monkeypatch.setattr(os, appel, reel)
    assert info.value is erreur
    if appel != "execvpe":
        assert faux_moteur["exec"] == []
    assert fds_ouverts() == ouverts
    exiger_libre(enfants, monde.execution)


def _f1_ouvertures_d_un_lancement(monde, monkeypatch) -> list[Path]:
    """Chemins passes a `ouvrir_repertoire` du lanceur, dans l'ordre, preparation et
    `executer` compris, sur un lancement sain."""
    reel = lanceur.ouvrir_repertoire
    vus = []

    def relever(nom, *a, **kw):
        vus.append(Path(nom))
        return reel(nom, *a, **kw)

    monkeypatch.setattr(lanceur, "ouvrir_repertoire", relever)
    with pytest.raises(Exec):
        executer(monde.preparer())
    monkeypatch.setattr(lanceur, "ouvrir_repertoire", reel)
    return vus


# SF-c3-3 : les causes qui disent que le chemin ne designe plus un repertoire.
F1_ERRNOS_REMPLACE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ESTALE)
F1_ERRNOS_ILLISIBLE = (errno.EACCES, errno.EMFILE, errno.EIO)
F1_NOM_SECRET = "/nom/secret-du-banc"


def exiger_illisible(erreur: BaseException, repertoire: Path, cause) -> None:
    """SF-c3-3 : refus « illisible », qui n'est pas « remplace » ; cause enveloppee,
    message sans `[Errno n]` ni `filename` de l'erreur."""
    assert isinstance(erreur, LancementRefuse)
    assert not isinstance(erreur, RepertoireRemplace)
    message = str(erreur)
    assert message.startswith(f"repertoire d'execution illisible : {repertoire} (")
    assert erreur.__cause__ is cause
    assert "Errno" not in message
    assert F1_NOM_SECRET not in message


@pytest.mark.parametrize(
    "cause",
    [*F1_ERRNOS_REMPLACE, *F1_ERRNOS_ILLISIBLE, "interruption"],
    ids=[
        *(errno.errorcode[e] for e in F1_ERRNOS_REMPLACE + F1_ERRNOS_ILLISIBLE),
        "interruption",
    ],
)
def test_f1_c3_chaque_ouverture_de_repertoire_qui_leve_ne_laisse_rien(
    monde, faux_moteur, enfants, monkeypatch, cause
):
    """B5 / F1.d-e / SF-c3-3 : la k-ieme ouverture de repertoire du lancement echoue,
    pour chaque k. Sur le repertoire d'execution (ancrage, puis designation apres la
    revalidation et avant `fchdir`, Q6) : ENOENT/ENOTDIR/ELOOP/ESTALE -> refus
    « remplace » ; EACCES/EMFILE/EIO -> refus « illisible », qui n'est pas
    « remplace ». Ailleurs : un refus qui n'est pas « remplace ». Une interruption
    remonte telle quelle. Jamais d'`exec`, jamais de descripteur restant."""
    # Le premier lancement cree magasin et sorties ; les suivants les ouvrent des la
    # premiere passe : la suite des ouvertures se releve sur un monde deja lance.
    _f1_ouvertures_d_un_lancement(monde, monkeypatch)
    ouvertures = _f1_ouvertures_d_un_lancement(monde, monkeypatch)
    faux_moteur["exec"].clear()
    faux_moteur["fchdir"].clear()
    # Q6 : l'ancrage, la designation apres la revalidation, celle d'`executer`.
    assert ouvertures.count(monde.execution) == 3
    reel = lanceur.ouvrir_repertoire
    for rang, chemin in enumerate(ouvertures):
        if cause == "interruption":
            erreur = KeyboardInterrupt()
        else:
            erreur = OSError(cause, os.strerror(cause), F1_NOM_SECRET)
        vus = []

        def ouvrir(nom, *a, _rang=rang, _vus=vus, _erreur=erreur, **kw):
            _vus.append(nom)
            if len(_vus) - 1 == _rang:
                raise _erreur
            return reel(nom, *a, **kw)

        monkeypatch.setattr(lanceur, "ouvrir_repertoire", ouvrir)
        gc.collect()  # voir le commentaire de tete
        ouverts = fds_ouverts()
        with pytest.raises((LancementRefuse, KeyboardInterrupt)) as info:
            executer(monde.preparer())
        monkeypatch.setattr(lanceur, "ouvrir_repertoire", reel)
        if cause == "interruption":
            assert info.value is erreur, rang
        elif chemin != monde.execution:
            assert isinstance(info.value, LancementRefuse), rang
            assert not isinstance(info.value, RepertoireRemplace), rang
            assert info.value.__cause__ is erreur, rang
            assert "Errno" not in str(info.value), rang
        elif cause in F1_ERRNOS_REMPLACE:
            exiger_refus_de_fenetre(info.value, monde.execution, verrou=False)
            assert info.value.__cause__ is erreur, rang
            assert F1_NOM_SECRET not in str(info.value), rang
        else:
            exiger_illisible(info.value, monde.execution, erreur)
        exiger_rien_lance(faux_moteur)
        assert fds_ouverts() == ouverts, rang
        exiger_libre(enfants, monde.execution)
        exiger_libre(enfants, monde.lecteur)


@pytest.mark.parametrize("etape", ["profil_sophia", "profil_lecteur", "version"])
def test_f1_c3_interruption_apres_l_ancrage_ferme_l_ancre(
    monde, faux_moteur, enfants, monkeypatch, etape
):
    """F1.e : `BaseException` sous les verrous, apres l'ancrage, dans
    `preparer_lancement` : rien ne reste ouvert."""
    echouer_etape(monkeypatch, etape, KeyboardInterrupt())
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    with pytest.raises(KeyboardInterrupt):
        monde.preparer()
    assert fds_ouverts() == ouverts
    exiger_rien_lance(faux_moteur)
    exiger_libre(enfants, monde.execution)
    exiger_libre(enfants, monde.lecteur)


def test_f1_c3_ordre_fchdir_puis_heritage_des_deux_verrous_puis_exec(
    monde, monkeypatch
):
    """F1.e / F1.g, S1 : `fchdir` sur le repertoire, puis le verrou d'execution et
    celui du journal, eux seuls, rendus heritables, puis `exec`. Aucun `chdir` par
    chemin."""
    lancement = monde.preparer()
    verrous = {
        (e.st_dev, e.st_ino)
        for e in map(os.fstat, (lancement.verrou, lancement.verrou_journal))
    }
    assert len(verrous) == 2
    ordre = []

    def chdir(chemin):
        ordre.append(("chdir", chemin))

    def fchdir(fd):
        ordre.append(("fchdir", os.fstat(fd)))

    def set_inheritable(fd, valeur):
        ordre.append(("set_inheritable", os.fstat(fd), valeur))

    def execvpe(fichier, args, env):
        ordre.append(("execvpe", fichier))
        raise Exec

    monkeypatch.setattr(os, "chdir", chdir)
    monkeypatch.setattr(os, "fchdir", fchdir)
    # Le faux `fchdir` ne deplace rien : `getcwdb` rend le repertoire designe.
    monkeypatch.setattr(os, "getcwdb", lambda: os.fsencode(monde.execution))
    monkeypatch.setattr(os, "set_inheritable", set_inheritable)
    monkeypatch.setattr(os, "execvpe", execvpe)
    with pytest.raises(Exec):
        executer(lancement)
    assert [o[0] for o in ordre] == [
        "fchdir",
        "set_inheritable",
        "set_inheritable",
        "execvpe",
    ]
    assert os.path.samestat(ordre[0][1], monde.execution.stat())
    assert {(o[1].st_dev, o[1].st_ino) for o in ordre[1:3]} == verrous
    assert all(o[2] is True for o in ordre[1:3])
    assert ordre[3][1] == str(monde.moteur)


def test_f1_c3_lancement_fige_porte_un_descripteur_d_ancre(monde):
    """F1.f : `Lancement` reste fige ; l'ancre est un descripteur du repertoire."""
    lancement = monde.preparer()
    assert isinstance(lancement.ancre, int)
    assert os.path.samestat(os.fstat(lancement.ancre), monde.execution.stat())
    assert os.get_inheritable(lancement.ancre) is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        lancement.ancre = lancement.verrou  # type: ignore[misc]


# B1 : un vrai `exec`. Le moteur est un programme Python ecrit par le banc (chemin
# absolu de l'interpreteur en premiere ligne, PATH limite a son repertoire) : il
# releve son repertoire courant et ses descripteurs, puis attend.
MOTEUR_F1 = """
import json, os, sys
if sys.argv[1:] == ["--version"]:
    print(VERSION, flush=True)
    sys.exit(0)
fds = {}
for nom in os.listdir("/proc/self/fd"):
    try:
        etat = os.fstat(int(nom))
    except OSError:
        continue
    fds[nom] = [etat.st_dev, etat.st_ino]
point = os.stat(".")
print(json.dumps({"cwd": os.getcwd(), "point": [point.st_dev, point.st_ino],
                  "fds": fds}), flush=True)
sys.stdin.read()
"""


def test_f1_c3_vrai_exec_dans_le_repertoire_ancre_avec_les_deux_seuls_verrous(
    monde, enfants, tmp_path
):
    monde.poser_confiance()
    outils = tmp_path / "outils_f1"
    outils.mkdir()
    moteur = outils / "claude"
    moteur.write_text(f"#!{sys.executable}\nVERSION = {VERSION_VALIDE!r}\n" + MOTEUR_F1)
    moteur.chmod(0o755)
    enfant = enfants(
        LANCER_ET_EXECUTER,
        monde.execution,
        monde.config,
        monde.journal,
        monde.lecteur,
        monde.magasin,
        monde.sorties,
        monde.depot,
        monde.home,
        outils,
    )
    releve = json.loads(enfant.ligne())
    repertoire = monde.execution.stat()
    verrous = [(monde.execution / VERROU).stat(), monde.journal.stat()]
    assert Path(releve["cwd"]) == monde.execution
    assert releve["point"] == [repertoire.st_dev, repertoire.st_ino]
    fds = {int(n): tuple(e) for n, e in releve["fds"].items()}
    autres = {n: e for n, e in fds.items() if n not in (0, 1, 2)}
    assert {0, 1, 2} <= set(fds)
    # Ni l'ancre, ni `journal.jsonl`, ni un double : un descripteur par verrou.
    assert sorted(autres.values()) == sorted((v.st_dev, v.st_ino) for v in verrous), fds
    assert not journal_libre(monde)
    exiger_tenu(enfants, monde.execution)
    exiger_libre(enfants, monde.lecteur)
    assert enfant.finir() == 0


# --- V0-2c3, correctifs de relecture (registre sophia-v0-2c, « Correctifs c3 ») ---


def _f1_instantane(racine: Path) -> dict:
    """Ce qui existe sous `racine` (liens suivis au premier niveau seulement), avec
    l'identite et la date de chaque entree : un fichier reecrit a l'identique se voit."""
    cible = Path(os.path.realpath(racine))
    vus = {}
    if not cible.is_dir():
        return vus
    for dossier, sous, fichiers in os.walk(cible):
        for nom in [*sous, *fichiers]:
            chemin = Path(dossier) / nom
            etat = os.lstat(chemin)
            vus[str(chemin.relative_to(cible))] = (
                etat.st_ino,
                etat.st_mtime_ns,
                etat.st_size,
            )
    return vus


def _f1_echanger_a_la_fin_de_la_revalidation(monde, monkeypatch, echange) -> dict:
    """Arme `echange` sur le dernier controle de la revalidation sous verrou : le
    `lstat` du verrou du Lecteur, le premier apres la prise de ce verrou (sonde du
    2026-11-15 : le seul entre cette prise et `ecrire_profil`). L'echange suit le
    retour du vrai `lstat` : la revalidation passe, l'echange reste en place. Aucun
    symbole prive n'est monte : `prendre_verrou` et `os.lstat`. Rend l'etat du banc :
    `fait` (l'echange a eu lieu), `substitut` (instantane de ce que le chemin designe
    juste apres), `profils` (appels a `ecrire_profil` / `ecrire_profil_lecteur`)."""
    etat = {"arme": False, "fait": False, "substitut": None, "profils": []}
    reel_prendre = lanceur.prendre_verrou
    reel_lstat = os.lstat
    reel_profil = lanceur.ecrire_profil
    reel_profil_lecteur = lanceur.ecrire_profil_lecteur

    def prendre(execution, *a, **kw):
        descripteur = reel_prendre(execution, *a, **kw)
        if Path(execution) == monde.lecteur:
            etat["arme"] = True
        return descripteur

    def lstat(chemin, *a, **kw):
        resultat = reel_lstat(chemin, *a, **kw)
        if (
            etat["arme"]
            and not etat["fait"]
            and Path(os.fspath(chemin)) == monde.lecteur / VERROU
        ):
            etat["fait"] = True
            F1_ECHANGES[echange](monde)
            etat["substitut"] = _f1_instantane(monde.execution)
        return resultat

    def profil(*a, **kw):
        etat["profils"].append("sophia")
        return reel_profil(*a, **kw)

    def profil_lecteur(*a, **kw):
        etat["profils"].append("lecteur")
        return reel_profil_lecteur(*a, **kw)

    monkeypatch.setattr(lanceur, "prendre_verrou", prendre)
    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(lanceur, "ecrire_profil", profil)
    monkeypatch.setattr(lanceur, "ecrire_profil_lecteur", profil_lecteur)
    return etat


@pytest.mark.parametrize("echange", list(F1_ECHANGES))
def test_f1_c3_echange_a_la_fin_de_la_revalidation_refuse_avant_les_profils(
    monde, faux_moteur, enfants, monkeypatch, echange
):
    """Q6 / CR-c3-1 : l'ancre est prise avant la revalidation ; un echange fait juste
    apres son dernier controle, et laisse en place, est refuse dans
    `preparer_lancement`, avant tout profil : rien n'est ecrit dans ce que le chemin
    designe alors, pas d'`exec`, les descripteurs sont rendus.
    `recree_avec_le_verrou_tenu` / `recree_avec_lien_dur` : le substitut contient le
    fichier tenu, une ancre prise apres la revalidation l'accepterait."""
    courant = os.getcwd()
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    etat = _f1_echanger_a_la_fin_de_la_revalidation(monde, monkeypatch, echange)
    with pytest.raises(LancementRefuse) as info:
        monde.preparer()
    assert etat["fait"]
    exiger_refus_de_fenetre(
        info.value, monde.execution, verrou=echange in F1_ECHANGES_VERROU
    )
    assert etat["profils"] == []
    assert _f1_instantane(monde.execution) == etat["substitut"]
    exiger_rien_lance(faux_moteur)
    assert os.getcwd() == courant
    assert fds_ouverts() == ouverts
    exiger_libre(enfants, monde.lecteur)


def test_f1_c3_residu_temoin_echange_puis_retour_pendant_ecrire_profil_passe(
    monde, faux_moteur, monkeypatch
):
    """TEMOIN DU RESIDU (docs/EXPLOITATION.md §1, Q4 (c)) — ce banc ne garde pas un
    contrat de securite, il fixe une limite acceptee. Le profil de Sophia s'ecrit par
    chemin : un echange pendant `ecrire_profil`, suivi d'un retour avant la fin, fait
    ecrire le profil dans le substitut ; l'original revient a sa place, le lancement
    passe et le moteur demarre dans l'original. S'il se met a echouer parce que le
    lanceur refuse, le residu est ferme : mettre a jour EXPLOITATION §1 et ce banc."""
    reel = lanceur.ecrire_profil
    substitut = monde.srv / "run-substitut"
    instantanes = {}

    def ecrire(*a, **kw):
        instantanes["original"] = _f1_instantane(monde.execution)
        _f1_recree_par_copie(monde)
        instantanes["substitut"] = _f1_instantane(monde.execution)
        reel(*a, **kw)
        monde.execution.rename(substitut)
        _f1_ancien(monde).rename(monde.execution)

    monkeypatch.setattr(lanceur, "ecrire_profil", ecrire)
    with pytest.raises(Exec):
        executer(monde.preparer())
    exiger_place_dans(faux_moteur, monde.execution)
    # Le profil est alle dans le substitut, l'original n'en a rien recu.
    assert _f1_instantane(substitut) != instantanes["substitut"]
    assert _f1_instantane(monde.execution) == instantanes["original"]


def _f1_close_en_panne(monkeypatch, cibles) -> list[int]:
    """`os.close` ferme vraiment, puis leve pour les descripteurs de `cibles` (un
    ensemble que le banc peut remplir apres coup). Rend les fermetures en panne."""
    reel = os.close
    pannes = []

    def close(fd):
        reel(fd)
        if fd in cibles:
            pannes.append(fd)
            raise OSError(errno.EIO, "fermeture en panne du banc", F1_NOM_SECRET)

    monkeypatch.setattr(os, "close", close)
    return pannes


def exiger_note_de_fermeture(erreur: BaseException) -> None:
    notes = getattr(erreur, "__notes__", [])
    assert any("fermeture d'un descripteur en echec" in n for n in notes), notes


@pytest.mark.parametrize(
    "echange", ["recree_par_copie", "lien_vers_l_original", "verrou_remplace"]
)
def test_f1_c3_close_en_panne_sous_un_refus_d_executer_garde_le_refus(
    monde, faux_moteur, monkeypatch, echange
):
    """SF-c3-1 : pendant qu'`executer` refuse, la fermeture de l'ancre et du verrou
    leve. Le refus d'origine sort (sa cause intacte), avec une note de la fermeture
    en echec ; aucun descripteur ne reste."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    F1_ECHANGES[echange](monde)
    pannes = _f1_close_en_panne(monkeypatch, {lancement.ancre, lancement.verrou})
    with pytest.raises(BaseException) as info:
        executer(lancement)
    monkeypatch.undo()
    exiger_refus_de_fenetre(
        info.value, monde.execution, verrou=echange in F1_ECHANGES_VERROU
    )
    if echange == "lien_vers_l_original":
        assert isinstance(info.value.__cause__, OSError)
        assert info.value.__cause__.errno == errno.ENOTDIR
    exiger_note_de_fermeture(info.value)
    assert sorted(pannes) == sorted({lancement.ancre, lancement.verrou})
    exiger_rien_lance(faux_moteur)
    assert fds_ouverts() == ouverts


def test_f1_c3_close_en_panne_sous_une_interruption_garde_l_interruption(
    monde, faux_moteur, monkeypatch
):
    """SF-c3-1 : `fchdir` interrompu, puis la fermeture de l'ancre et du verrou leve :
    c'est l'interruption elle-meme qui sort, annotee ; rien ne reste ouvert."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    interruption = KeyboardInterrupt()

    def fchdir(fd):
        raise interruption

    monkeypatch.setattr(os, "fchdir", fchdir)
    _f1_close_en_panne(monkeypatch, {lancement.ancre, lancement.verrou})
    with pytest.raises(BaseException) as info:
        executer(lancement)
    monkeypatch.undo()
    assert info.value is interruption
    exiger_note_de_fermeture(info.value)
    assert faux_moteur["exec"] == []
    assert fds_ouverts() == ouverts


@pytest.mark.parametrize("moment", ["ancrage", "fin_de_revalidation"])
def test_f1_c3_close_en_panne_sous_un_refus_de_preparer_garde_le_refus(
    monde, faux_moteur, monkeypatch, moment
):
    """SF-c3-1 : refus dans `preparer_lancement`, a l'ancrage (le verrou n'est plus le
    fichier tenu quand l'ancre se prend) ou apres la revalidation (Q6) ; la fermeture
    de l'ancre et du verrou de Sophia leve. Le refus sort, annote ; rien ne reste.
    Le verrou du Lecteur n'est pas mis en panne : sa fermeture (`finally`) n'est pas
    dans ce correctif (registre, « vus non corriges »)."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    cibles = set()
    reel_prendre = lanceur.prendre_verrou
    reel_ouvrir = lanceur.ouvrir_repertoire

    if moment == "fin_de_revalidation":
        _f1_echanger_a_la_fin_de_la_revalidation(monde, monkeypatch, "recree_par_copie")
        reel_prendre = lanceur.prendre_verrou

    def prendre(execution, *a, **kw):
        descripteur = reel_prendre(execution, *a, **kw)
        if Path(execution) == monde.execution:
            cibles.add(descripteur)
            if moment == "ancrage":
                _f1_verrou_remplace(monde)
        return descripteur

    def ouvrir(nom, *a, **kw):
        descripteur = reel_ouvrir(nom, *a, **kw)
        if Path(nom) == monde.execution and len(cibles) == 1:
            cibles.add(descripteur)  # l'ancre : premiere ouverture apres le verrou
        return descripteur

    monkeypatch.setattr(lanceur, "prendre_verrou", prendre)
    monkeypatch.setattr(lanceur, "ouvrir_repertoire", ouvrir)
    pannes = _f1_close_en_panne(monkeypatch, cibles)
    with pytest.raises(BaseException) as info:
        monde.preparer()
    monkeypatch.undo()
    exiger_refus_de_fenetre(info.value, monde.execution, verrou=moment == "ancrage")
    exiger_note_de_fermeture(info.value)
    assert pannes  # au moins une fermeture a leve sous le refus
    exiger_rien_lance(faux_moteur)
    assert fds_ouverts() == ouverts


def test_f1_c3_close_de_l_ancre_en_panne_apres_fchdir_est_visible(
    monde, faux_moteur, monkeypatch
):
    """SF-c3-1, chemin de succes : `fchdir` reussi, la fermeture de l'ancre leve.
    L'erreur sort (pas avalee), pas d'`exec`, rien ne reste ouvert."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    pannes = _f1_close_en_panne(monkeypatch, {lancement.ancre})
    with pytest.raises(OSError) as info:
        executer(lancement)
    monkeypatch.undo()
    assert info.value.strerror == "fermeture en panne du banc"
    assert pannes == [lancement.ancre]
    assert len(faux_moteur["fchdir"]) == 1
    assert faux_moteur["exec"] == []
    assert fds_ouverts() == ouverts


def test_f1_c3_fstat_en_panne_dans_les_controles_d_executer_est_un_refus(
    monde, faux_moteur, monkeypatch
):
    """SF-c3-4 : chaque `os.fstat` des controles d'`executer` (avant `fchdir`) leve a
    son tour. Refus `LancementRefuse` au style `_cause` : cause enveloppee, ni
    `[Errno n]` ni `filename` ; pas de changement de repertoire ni d'`exec` ; rien ne
    reste ouvert. M-b1 : les `fstat` de la ligne `ouverture` en sont, sous
    `--sans-memoire` ; leur refus nomme le journal, pas le repertoire d'execution. S6 :
    celui de la relecture des reglages en est aussi ; son refus nomme settings.json."""
    reel_fstat = os.fstat

    def fchdir(fd):
        faux_moteur["fchdir"].append(fd)

    monkeypatch.setattr(os, "fchdir", fchdir)
    monkeypatch.setattr(os, "getcwdb", lambda: os.fsencode(monde.execution))

    def compter(lancement) -> int:
        vus = []

        def fstat(fd):
            vus.append(fd)
            return reel_fstat(fd)

        monkeypatch.setattr(os, "fstat", fstat)
        with pytest.raises(Exec):
            executer(lancement)
        monkeypatch.setattr(os, "fstat", reel_fstat)
        return len(vus)

    total = compter(monde.preparer())
    faux_moteur["exec"].clear()
    faux_moteur["fchdir"].clear()
    assert total >= 2  # le verrou tenu, et l'identite du repertoire
    vises, rangs_journal, rangs_reglages = [], 0, 0
    reglages = str(monde.config / "settings.json")
    for rang in range(total):
        gc.collect()  # voir le commentaire de tete
        ouverts = fds_ouverts()
        lancement = monde.preparer()
        erreur = OSError(errno.EIO, "panne du banc", F1_NOM_SECRET)
        vus = []

        def fstat(fd, _rang=rang, _vus=vus, _erreur=erreur):
            _vus.append(fd)
            if len(_vus) - 1 == _rang:
                vises.append(os.readlink(f"/proc/self/fd/{fd}"))
                raise _erreur
            return reel_fstat(fd)

        monkeypatch.setattr(os, "fstat", fstat)
        with pytest.raises(BaseException) as info:
            executer(lancement)
        monkeypatch.setattr(os, "fstat", reel_fstat)
        assert isinstance(info.value, LancementRefuse), (rang, info.value)
        message = str(info.value)
        du_journal = vises[-1].startswith(str(monde.journal))
        rangs_journal += du_journal
        des_reglages = vises[-1] == reglages
        rangs_reglages += des_reglages
        assert "Errno" not in message, rang
        assert F1_NOM_SECRET not in message, rang
        if du_journal:
            assert "journal" in message and "--sans-memoire" in message, rang
            assert isinstance(info.value.__cause__, JournalIndisponible), rang
        elif des_reglages:
            assert message.startswith(f"reglages illisibles : {reglages} ;"), rang
            assert info.value.__cause__ is erreur, rang
        else:
            assert str(monde.execution) in message, rang
            assert info.value.__cause__ is erreur, rang
        assert faux_moteur["fchdir"] == [], rang
        exiger_rien_lance(faux_moteur)
        assert fds_ouverts() == ouverts, rang
    # Les trois familles sont vues : les controles d'avant, le journal, les reglages.
    assert rangs_journal >= 1 and rangs_reglages == 1
    assert total - rangs_journal - rangs_reglages >= 2


def test_f1_c3_memoire_epuisee_a_la_construction_du_lancement_ne_laisse_rien(
    monde, faux_moteur, enfants, monkeypatch
):
    """SF-c3-2 : `MemoryError` en construisant le `Lancement` rendu : elle remonte,
    l'ancre et le verrou sont fermes, les deux verrous libres."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    epuisee = MemoryError()

    def construire(*a, **kw):
        raise epuisee

    monkeypatch.setattr(lanceur, "Lancement", construire)
    with pytest.raises(MemoryError) as info:
        monde.preparer()
    assert info.value is epuisee
    assert fds_ouverts() == ouverts
    exiger_rien_lance(faux_moteur)
    exiger_libre(enfants, monde.execution)
    exiger_libre(enfants, monde.lecteur)


# --- V0-3f1 : le fichier de valeurs et style, lu hors du paquet par le lanceur seul ---
#
# Contrat (registre sophia-v0-3.md, Implementation V0-3f1) : `lire_valeurs_et_style`
# examine, dans l'ordre 3a..3j, un fichier que la personne seule ecrit. Les bancs
# posent le fichier sous `tmp_path`, du compte du banc : pour qu'il passe pour celui
# d'un autre compte, `os.geteuid` rend un autre numero (contrat 9).

OPTION_VALEURS = "--valeurs-et-style"
PREFIXE_VALEURS = f"{OPTION_VALEURS} : "
TITRE_VALEURS = "## Valeurs et style de l'utilisateur"


def poser_valeurs(tmp_path, contenu=b"", mode=0o640, parent_mode=0o755):
    parent = tmp_path / "v"
    parent.mkdir(mode=parent_mode)
    parent.chmod(parent_mode)
    fichier = parent / "valeurs_et_style.md"
    fichier.write_bytes(contenu)
    fichier.chmod(mode)
    return fichier


@pytest.fixture
def autre_compte(monkeypatch):
    """Tout ce que le banc pose passe pour appartenir a un autre compte."""
    reel = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: reel + 1)
    return reel


def lire_valeurs(chemin):
    return LIRE_VALEURS_REEL(Path(chemin))


def refus_valeurs(chemin) -> str:
    with pytest.raises(LancementRefuse) as exc:
        lire_valeurs(chemin)
    return str(exc.value)


def test_valeurs_un_fichier_sain_est_lu_et_son_texte_rendu(tmp_path, autre_compte):
    fichier = poser_valeurs(tmp_path, b"Je prefere le vrai.\n")
    assert lire_valeurs(fichier) == "Je prefere le vrai."


@pytest.mark.parametrize(
    "contenu",
    [b"", b"\xef\xbb\xbf", b"<!-- gabarit -->\n", b"\xef\xbb\xbf<!--\na\n-->\n \n"],
    ids=["vide", "bom", "commente", "bom_commente"],
)
def test_valeurs_vide_ou_commente_ne_donne_pas_de_section(
    tmp_path, autre_compte, contenu
):
    assert lire_valeurs(poser_valeurs(tmp_path, contenu)) == ""


def test_valeurs_le_gabarit_livre_dans_docs_ne_donne_pas_de_section(
    tmp_path, autre_compte
):
    exemple = (
        Path(__file__).resolve().parents[1] / "docs" / "valeurs_et_style.exemple.md"
    )
    assert lire_valeurs(poser_valeurs(tmp_path, exemple.read_bytes())) == ""


def test_valeurs_3a_un_chemin_relatif_est_refuse(autre_compte):
    assert refus_valeurs("valeurs_et_style.md") == (
        f"{PREFIXE_VALEURS}chemin absolu attendu : valeurs_et_style.md"
    )


def test_valeurs_3b_un_parent_absent_est_refuse(tmp_path, autre_compte):
    chemin = tmp_path / "absent" / "valeurs_et_style.md"
    message = refus_valeurs(chemin)
    assert message.startswith(
        f"{PREFIXE_VALEURS}repertoire illisible ou lien : {chemin.parent} ("
    )


def test_valeurs_3b_un_parent_qui_est_un_lien_est_refuse(tmp_path, autre_compte):
    vrai = poser_valeurs(tmp_path, b"Texte").parent
    lien = tmp_path / "lien"
    lien.symlink_to(vrai)
    message = refus_valeurs(lien / "valeurs_et_style.md")
    assert message.startswith(
        f"{PREFIXE_VALEURS}repertoire illisible ou lien : {lien} ("
    )


def test_valeurs_3b_un_parent_qui_n_est_pas_un_repertoire_est_refuse(
    tmp_path, autre_compte
):
    fichier = tmp_path / "pas_un_repertoire"
    fichier.write_text("x")
    message = refus_valeurs(fichier / "valeurs_et_style.md")
    assert message.startswith(
        f"{PREFIXE_VALEURS}repertoire illisible ou lien : {fichier} ("
    )


def test_valeurs_3c_un_parent_du_compte_est_refuse(tmp_path):
    # Pas de decalage d'euid : le repertoire du banc est de ce compte.
    fichier = poser_valeurs(tmp_path, b"Texte")
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}repertoire modifiable par ce compte, le groupe ou les "
        f"autres : {fichier.parent} ; le donner a un autre compte (root au "
        "deploiement, docs/EXPLOITATION.md §3.4), sans ecriture pour le groupe ni "
        "les autres"
    )


@pytest.mark.parametrize("mode", [0o775, 0o757, 0o777, 0o722], ids=oct)
def test_valeurs_3c_un_parent_inscriptible_par_le_groupe_ou_les_autres_est_refuse(
    tmp_path, autre_compte, mode
):
    fichier = poser_valeurs(tmp_path, b"Texte", parent_mode=mode)
    message = refus_valeurs(fichier)
    assert message.startswith(
        f"{PREFIXE_VALEURS}repertoire modifiable par ce compte, le groupe ou les "
        f"autres : {fichier.parent} ;"
    )


def test_valeurs_3d_un_fichier_absent_dit_ou_le_poser(tmp_path, autre_compte):
    parent = poser_valeurs(tmp_path).parent
    chemin = parent / "autre.md"
    assert refus_valeurs(chemin) == (
        f"{PREFIXE_VALEURS}absent : {chemin} ; le poser (docs/EXPLOITATION.md §3.12)"
    )


def test_valeurs_3d_un_lien_sur_le_fichier_est_refuse(tmp_path, autre_compte):
    reel = poser_valeurs(tmp_path, b"Texte")
    lien = reel.parent / "lien.md"
    lien.symlink_to(reel)
    message = refus_valeurs(lien)
    assert message.startswith(f"{PREFIXE_VALEURS}illisible ou lien : {lien} (")


def test_valeurs_3d_un_lien_vers_dev_zero_est_refuse_sans_lire(tmp_path, autre_compte):
    parent = poser_valeurs(tmp_path).parent
    lien = parent / "zero.md"
    lien.symlink_to("/dev/zero")
    message = refus_valeurs(lien)
    assert message.startswith(f"{PREFIXE_VALEURS}illisible ou lien : {lien} (")


def test_valeurs_3d_un_fichier_sans_droit_de_lecture_est_refuse(tmp_path, autre_compte):
    if os.geteuid() == 0 or autre_compte == 0:
        pytest.skip("root ignore les permissions")
    fichier = poser_valeurs(tmp_path, b"Texte", mode=0o000)
    message = refus_valeurs(fichier)
    assert message.startswith(
        f"{PREFIXE_VALEURS}lecture refusee a ce compte : {fichier} ("
    )
    assert message.endswith(
        "; le donner au groupe sophia en 0640 (docs/EXPLOITATION.md §3.12)"
    )


def test_valeurs_3d_un_lien_n_est_pas_dit_refus_de_lecture(tmp_path, autre_compte):
    reel = poser_valeurs(tmp_path, b"Texte")
    lien = reel.parent / "lien.md"
    lien.symlink_to(reel)
    assert "lecture refusee" not in refus_valeurs(lien)


def test_valeurs_3b_prime_un_fstat_du_parent_en_echec_est_refuse(
    tmp_path, autre_compte, monkeypatch
):
    fichier = poser_valeurs(tmp_path, b"Texte")
    vus = []

    def fstat(fd):
        vus.append(fd)
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "fstat", fstat)
    message = refus_valeurs(fichier)
    monkeypatch.undo()
    assert vus, "le parent n'a pas ete examine par fstat"
    assert message == (
        f"{PREFIXE_VALEURS}repertoire illisible : {fichier.parent} (Input/output error)"
    )


def test_valeurs_3b_prime_ferme_le_parent(tmp_path, autre_compte, monkeypatch):
    fichier = poser_valeurs(tmp_path, b"Texte")
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()

    def fstat(fd):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "fstat", fstat)
    refus_valeurs(fichier)
    monkeypatch.undo()
    assert fds_ouverts() == ouverts


def test_valeurs_3e_un_fifo_est_refuse_sans_bloquer(tmp_path, autre_compte):
    parent = poser_valeurs(tmp_path).parent
    fifo = parent / "fifo.md"
    os.mkfifo(fifo, 0o640)
    resultat = []
    fil = threading.Thread(
        target=lambda: resultat.append(refus_valeurs(fifo)), daemon=True
    )
    fil.start()
    fil.join(10)
    assert not fil.is_alive(), "la lecture du FIFO a bloque"
    assert resultat == [f"{PREFIXE_VALEURS}pas un fichier regulier : {fifo}"]


def test_valeurs_3e_un_repertoire_a_la_place_du_fichier_est_refuse(
    tmp_path, autre_compte
):
    parent = poser_valeurs(tmp_path).parent
    (parent / "dossier.md").mkdir()
    chemin = parent / "dossier.md"
    assert refus_valeurs(chemin) == (
        f"{PREFIXE_VALEURS}pas un fichier regulier : {chemin}"
    )


def une_fois_autre_puis_ce_compte(monkeypatch):
    """Le parent passe pour d'un autre compte, le fichier pour celui de ce compte :
    s'appuie sur l'ordre du contrat (le parent est examine avant le fichier)."""
    reel = os.geteuid()
    reponses = iter([reel + 1])
    monkeypatch.setattr(os, "geteuid", lambda: next(reponses, reel))


def test_valeurs_3f_un_fichier_du_compte_est_refuse(tmp_path, monkeypatch):
    fichier = poser_valeurs(tmp_path, b"Texte")
    une_fois_autre_puis_ce_compte(monkeypatch)
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}fichier de ce compte, qui pourrait le reecrire : {fichier} "
        "; le donner a la personne (docs/EXPLOITATION.md §3.12)"
    )


def test_valeurs_3f_precede_3g(tmp_path, monkeypatch):
    fichier = poser_valeurs(tmp_path, b"Texte", mode=0o666)
    une_fois_autre_puis_ce_compte(monkeypatch)
    assert "fichier de ce compte" in refus_valeurs(fichier)


@pytest.mark.parametrize("mode", [0o660, 0o646, 0o666, 0o622], ids=oct)
def test_valeurs_3g_un_fichier_inscriptible_par_le_groupe_ou_les_autres_est_refuse(
    tmp_path, autre_compte, mode
):
    fichier = poser_valeurs(tmp_path, b"Texte", mode=mode)
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}inscriptible par le groupe ou les autres : {fichier} ; "
        "le passer en 0640"
    )


@pytest.mark.parametrize("mode", [0o640, 0o644, 0o600, 0o400], ids=oct)
def test_valeurs_un_fichier_lisible_sans_ecriture_tierce_est_accepte(
    tmp_path, autre_compte, mode
):
    assert lire_valeurs(poser_valeurs(tmp_path, b"Texte", mode=mode)) == "Texte"


def test_valeurs_3g_precede_la_lecture_du_contenu(tmp_path, autre_compte):
    fichier = poser_valeurs(tmp_path, b"\xff<!--", mode=0o666)
    assert "inscriptible par le groupe" in refus_valeurs(fichier)


def test_valeurs_3h_seize_kio_exactement_est_accepte(tmp_path, autre_compte):
    assert lanceur.TAILLE_MAX_VALEURS_ET_STYLE == 16384
    fichier = poser_valeurs(tmp_path, b"a" * 16384)
    assert lire_valeurs(fichier) == "a" * 16384


def test_valeurs_3h_la_borne_compte_des_octets_pas_des_caracteres(
    tmp_path, autre_compte
):
    fichier = poser_valeurs(tmp_path, "é".encode() * 8192)
    assert lire_valeurs(fichier) == "é" * 8192


@pytest.mark.parametrize("taille", [16385, 100_000], ids=["un_de_trop", "grand"])
def test_valeurs_3h_plus_de_seize_kio_est_refuse(tmp_path, autre_compte, taille):
    fichier = poser_valeurs(tmp_path, b"a" * taille)
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}plus de 16384 octets : {fichier} ; le raccourcir"
    )


def test_valeurs_3h_la_taille_precede_l_utf8(tmp_path, autre_compte):
    fichier = poser_valeurs(tmp_path, b"\xff" * 16385)
    assert "plus de 16384 octets" in refus_valeurs(fichier)


@pytest.mark.parametrize(
    "contenu",
    [b"\xff", b"abc\xc3", "é".encode("latin-1")],
    ids=["ff", "coupe", "latin1"],
)
def test_valeurs_3i_un_fichier_pas_en_utf8_est_refuse(tmp_path, autre_compte, contenu):
    fichier = poser_valeurs(tmp_path, contenu)
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}pas en UTF-8 valide : {fichier} ; l'enregistrer en UTF-8"
    )


def test_valeurs_3j_un_commentaire_non_ferme_est_refuse(tmp_path, autre_compte):
    fichier = poser_valeurs(tmp_path, b"<!-- jamais ferme\nJe prefere le vrai.\n")
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}{fichier} : commentaire non ferme : fermer le `<!--` par "
        "`-->`"
    )


@pytest.mark.parametrize(
    "caractere",
    ["\r", "\u2028", "\u2029", "\x00", "\x1b", "\u200b", "\u202e", "\u034f", "\ufe0f"],
    ids=lambda c: f"U+{ord(c):04X}",
)
def test_valeurs_3j_un_controle_ou_un_invisible_est_refuse_avec_sa_ligne(
    tmp_path, autre_compte, caractere
):
    fichier = poser_valeurs(tmp_path, f"a\nb{caractere}c\n".encode())
    assert refus_valeurs(fichier) == (
        f"{PREFIXE_VALEURS}{fichier} : caractere de controle ou invisible a la "
        f"ligne 2, colonne 2 (U+{ord(caractere):04X}) : seuls le saut de ligne et "
        "la tabulation sont admis (une fin de ligne CRLF compte)"
    )


def test_valeurs_3j_un_fichier_en_crlf_est_refuse(tmp_path, autre_compte):
    fichier = poser_valeurs(tmp_path, b"a\r\nb\r\n")
    message = refus_valeurs(fichier)
    assert "a la ligne 1, colonne 2 (U+000D)" in message


def test_valeurs_le_saut_de_ligne_et_la_tabulation_sont_admis(tmp_path, autre_compte):
    fichier = poser_valeurs(tmp_path, b"a\tb\n\n\tc\n")
    assert lire_valeurs(fichier) == "a\tb\n\n\tc"


@pytest.mark.parametrize(
    "contenu",
    [
        b"SECRET-PERSONNE\xff",
        b"SECRET-PERSONNE\x00",
        b"<!-- SECRET-PERSONNE",
        b"SECRET-PERSONNE\r\n",
        b"SECRET-PERSONNE" + b"a" * 17000,
    ],
    ids=["utf8", "controle", "commentaire", "crlf", "taille"],
)
def test_valeurs_aucun_message_ne_recopie_le_contenu(tmp_path, autre_compte, contenu):
    message = refus_valeurs(poser_valeurs(tmp_path, contenu))
    assert "SECRET" not in message


# --- main : refus avant toute ecriture, option obligatoire -------------------


def test_main_sans_valeurs_et_style_dit_l_argument_requis(monde, capsys):
    args = [x for x in arguments(monde) if x != str(monde.valeurs)]
    args.remove(OPTION_VALEURS)
    with pytest.raises(SystemExit) as info:
        main(args)
    assert info.value.code == 2
    assert (
        "the following arguments are required: --valeurs-et-style"
        in capsys.readouterr().err
    )


def refus_de_main(monde, faux_moteur, capsys, monkeypatch, chemin):
    appels = []
    versions = []
    monkeypatch.setattr(
        lanceur, "preparer_lancement", lambda *a, **k: appels.append((a, k))
    )
    code = main(
        arguments(monde, **{OPTION_VALEURS: str(chemin)}),
        version_moteur=lambda *a: versions.append(a),
    )
    sortie = capsys.readouterr()
    assert code == 1
    assert sortie.out == ""
    assert appels == [], "preparer_lancement appele malgre le refus"
    assert versions == [], "le moteur a ete interroge (meme --version)"
    assert faux_moteur["exec"] == []
    for cree in (monde.execution, monde.lecteur, monde.magasin, monde.sorties):
        assert not cree.exists()
    return sortie.err


def test_main_refuse_un_chemin_relatif_sans_rien_ecrire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    erreur = refus_de_main(
        monde, faux_moteur, capsys, monkeypatch, Path("valeurs_et_style.md")
    )
    assert (
        erreur
        == f"sophia : {PREFIXE_VALEURS}chemin absolu attendu : valeurs_et_style.md\n"
    )


def test_main_refuse_un_fichier_absent_sans_rien_ecrire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    chemin = monde.valeurs.with_name("absent.md")
    erreur = refus_de_main(monde, faux_moteur, capsys, monkeypatch, chemin)
    assert erreur.startswith(f"sophia : {PREFIXE_VALEURS}absent : {chemin}")
    assert "Traceback" not in erreur


def test_main_refuse_un_commentaire_non_ferme_sans_rien_ecrire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    monde.valeurs.write_text("<!-- SECRET-PERSONNE\n")
    erreur = refus_de_main(monde, faux_moteur, capsys, monkeypatch, monde.valeurs)
    assert erreur.startswith(f"sophia : {PREFIXE_VALEURS}{monde.valeurs} : commentaire")
    assert "SECRET" not in erreur


def test_main_refuse_un_fichier_inscriptible_par_les_autres_sans_rien_ecrire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    monde.valeurs.chmod(0o666)
    erreur = refus_de_main(monde, faux_moteur, capsys, monkeypatch, monde.valeurs)
    assert f"inscriptible par le groupe ou les autres : {monde.valeurs}" in erreur


def test_main_refuse_un_fichier_du_compte_sans_rien_ecrire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    # La lecture reelle, sans le decalage d'euid des autres bancs de main.
    monkeypatch.setattr(lanceur, "lire_valeurs_et_style", LIRE_VALEURS_REEL)
    erreur = refus_de_main(monde, faux_moteur, capsys, monkeypatch, monde.valeurs)
    assert erreur.startswith(
        f"sophia : {PREFIXE_VALEURS}repertoire modifiable par ce compte"
    )


def test_main_refuse_avant_toute_ecriture_meme_si_les_autres_chemins_sont_faux(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    """La lecture precede la verification des chemins : le refus du fichier de
    valeurs est celui que dit le lanceur."""
    monde.valeurs.chmod(0o666)
    monkeypatch.setattr(
        lanceur, "preparer_lancement", lambda *a, **k: pytest.fail("appele")
    )
    code = main(
        arguments(monde, **{"--repertoire-execution": str(monde.depot / "run")})
    )
    assert code == 1
    assert PREFIXE_VALEURS in capsys.readouterr().err


def sections_ecrites(execution: Path) -> str:
    return (execution / ".claude" / "agents" / "sophia.md").read_text(encoding="utf-8")


def test_main_porte_le_texte_de_la_personne_dans_le_profil_de_sophia_seul(
    monde, faux_moteur, depot_et_home_factices
):
    monde.valeurs.write_text("<!-- gabarit -->\nJe prefere le vrai.\n")
    with pytest.raises(Exec):
        main(arguments(monde))
    ecrit = sections_ecrites(monde.execution)
    assert ecrit.endswith(f"\n{TITRE_VALEURS}\n\nJe prefere le vrai.\n")
    assert ecrit.count(TITRE_VALEURS) == 1
    for fichier in (monde.lecteur / ".claude").rglob("*"):
        if fichier.is_file():
            assert "Je prefere le vrai" not in fichier.read_text(encoding="utf-8"), (
                fichier
            )
            assert TITRE_VALEURS not in fichier.read_text(encoding="utf-8"), fichier


def test_main_sans_texte_n_ecrit_pas_de_section(
    monde, faux_moteur, depot_et_home_factices
):
    monde.valeurs.write_text("<!-- rien -->\n")
    with pytest.raises(Exec):
        main(arguments(monde))
    assert TITRE_VALEURS not in sections_ecrites(monde.execution)


def test_main_relit_le_fichier_a_chaque_lancement(
    monde, faux_moteur, depot_et_home_factices
):
    monde.valeurs.write_text("Premier.\n")
    with pytest.raises(Exec):
        main(arguments(monde))
    assert "Premier." in sections_ecrites(monde.execution)
    monde.valeurs.write_text("Second.\n")
    with pytest.raises(Exec):
        main(arguments(monde))
    ecrit = sections_ecrites(monde.execution)
    assert "Second." in ecrit and "Premier." not in ecrit


# --- preparer_lancement : le texte est obligatoire, il va a Sophia seule ---


def test_preparer_lancement_exige_valeurs_et_style(monde):
    with pytest.raises(TypeError, match="valeurs_et_style"):
        preparer_lancement(
            monde.execution,
            monde.config,
            monde.journal,
            repertoire_lecteur=monde.lecteur,
            magasin=monde.magasin,
            sorties=monde.sorties,
            memoire=None,
            depot=monde.depot,
            home=monde.home,
            base=monde.base,
        )


def test_preparer_lancement_ecrit_la_section_chez_sophia_et_pas_chez_le_lecteur(monde):
    monde.preparer_puis_liberer(valeurs_et_style="Je prefere le vrai.")
    ecrit = sections_ecrites(monde.execution)
    assert ecrit.endswith(f"\n{TITRE_VALEURS}\n\nJe prefere le vrai.\n")
    lecteur = (monde.lecteur / ".claude" / "agents" / "lecteur.md").read_text(
        encoding="utf-8"
    )
    assert TITRE_VALEURS not in lecteur and "Je prefere le vrai" not in lecteur


def test_preparer_lancement_sans_texte_ecrit_le_prompt_livre_de_sophia(monde):
    monde.preparer_puis_liberer(valeurs_et_style="")
    livre = (Path(lanceur.__file__).parent / "prompts" / "sophia.md").read_text(
        encoding="utf-8"
    )
    assert TITRE_VALEURS not in sections_ecrites(monde.execution)
    assert livre.strip() in sections_ecrites(monde.execution)


# --- les bancs de FIFO et de fichier sans fin, sur le chemin de main (ex test_agents) ---


@pytest.mark.parametrize("forme", ["fifo", "lien_dev_zero"])
def test_un_fichier_de_valeurs_fifo_ou_sans_fin_donne_un_refus_net_sans_blocage(
    copie, tmp_path, forme
):
    parent = tmp_path / "valeurs"
    parent.mkdir(mode=0o755)
    fichier = parent / "valeurs_et_style.md"
    if forme == "fifo":
        os.mkfifo(fichier, 0o640)
    else:
        fichier.symlink_to("/dev/zero")
    sortie = copie.lancer(
        LANCER_MAIN,
        tmp_path / "run",
        tmp_path / "cfg",
        tmp_path / "jrn",
        chemin=str(tmp_path / "bin"),
    )
    assert sortie.returncode == 1, sortie.stderr
    assert sortie.stderr.startswith(f"sophia : {PREFIXE_VALEURS}"), sortie.stderr
    assert "Traceback" not in sortie.stderr
    assert sortie.stdout == ""
    assert not (tmp_path / "run").exists()


# --- V0-3f1, correctifs : lecture courte, morcelee ou EAGAIN (F1) ------------


def lecture_morcelee(monkeypatch, fichier, taille=1, apres=None):
    """`os.read` du fichier rend `taille` octets au plus ; `apres` (erreur) est leve
    des que `taille` octets ont ete rendus au total, avant la fin."""
    reel_read = os.read
    etat = {"rendus": 0}

    def lire(fd, n):
        if os.fstat(fd).st_ino != fichier.stat().st_ino or n <= 0:
            return reel_read(fd, n)
        if apres is not None and etat["rendus"] >= apres[0]:
            raise apres[1]
        morceau = reel_read(fd, min(n, taille))
        etat["rendus"] += len(morceau)
        return morceau

    monkeypatch.setattr(os, "read", lire)


@pytest.mark.parametrize("taille", [1, 7])
def test_valeurs_f1_une_lecture_morcelee_rend_le_texte_complet(
    tmp_path, autre_compte, monkeypatch, taille
):
    texte = "Je prefere le vrai, é et ✓.\nSecond paragraphe.\n"
    fichier = poser_valeurs(tmp_path, texte.encode())
    lecture_morcelee(monkeypatch, fichier, taille)
    assert lire_valeurs(fichier) == texte.strip()


@pytest.mark.parametrize(
    "octets, accepte", [(16384, True), (16385, False)], ids=["16384", "16385"]
)
def test_valeurs_f1_la_limite_tient_sous_lecture_morcelee(
    tmp_path, autre_compte, monkeypatch, octets, accepte
):
    fichier = poser_valeurs(tmp_path, b"a" * octets)
    lecture_morcelee(monkeypatch, fichier, 1)
    if accepte:
        assert lire_valeurs(fichier) == "a" * octets
    else:
        assert refus_valeurs(fichier) == (
            f"{PREFIXE_VALEURS}plus de 16384 octets : {fichier} ; le raccourcir"
        )


@pytest.mark.parametrize("apres", [0, 5], ids=["debut", "milieu"])
def test_valeurs_f1_un_eagain_est_un_refus_illisible_jamais_un_texte_tronque(
    tmp_path, autre_compte, monkeypatch, apres
):
    fichier = poser_valeurs(tmp_path, b"Je prefere le vrai.\nEt le reste.\n")
    lecture_morcelee(
        monkeypatch, fichier, 1, apres=(apres, BlockingIOError(errno.EAGAIN, "again"))
    )
    message = refus_valeurs(fichier)
    assert message.startswith(f"{PREFIXE_VALEURS}illisible : {fichier} (")
    assert "Traceback" not in message and "Je prefere" not in message


def test_valeurs_f1_le_fichier_est_lu_en_mode_bloquant(
    tmp_path, autre_compte, monkeypatch
):
    fichier = poser_valeurs(tmp_path, b"Texte")
    bloquant = []
    reel_read = os.read

    def lire(fd, n):
        bloquant.append(os.get_blocking(fd))
        return reel_read(fd, n)

    monkeypatch.setattr(os, "read", lire)
    assert lire_valeurs(fichier) == "Texte"
    monkeypatch.undo()
    assert bloquant and all(bloquant)


# --- V0-3e2 : --memoire PATH | --sans-memoire ----------------------------------------
#
# Contrat : registre sophia-v0-3, cadrage expert V0-3e §6 C14-C16, decisions de la
# personne V0-3e2 (Q-E ; gardes de --memoire : disjonction B9 et parent sur),
# Implementation V0-3e2 L1-L8 et « Gardes --memoire » (messages exacts). Tout refus de
# --memoire : code 1, stderr exact, jamais la valeur, rien d'ecrit, memoire jamais
# creee.

from sophia import lecteur_claude_code as _lc
from sophia import souvenirs as _souvenirs
from sophia.souvenirs import Souvenir

PREFIXE_MEMOIRE = "sophia : --memoire : "
REFUS_PARENT_MEMOIRE = (
    "parent modifiable par un autre compte que root ou celui-ci ; le donner a root "
    "ou a ce compte, sans ecriture pour le groupe ni les autres"
)
AVERTISSEMENT = (
    "sophia : avertissement : --memoire : {} nom(s) en doublon, ecarte(s) a chaque "
    "relecture\n"
)
NOM_MEMOIRE = "souv_Zq7"


def lieu_memoire(monde, droits=0o755) -> Path:
    """Le parent de la memoire, hors de tout repertoire du lancement."""
    lieu = monde.racine / "lieu_m"
    lieu.mkdir(exist_ok=True)
    lieu.chmod(droits)
    return lieu


def memoire_privee(monde) -> Path:
    m = lieu_memoire(monde) / NOM_MEMOIRE
    m.mkdir(mode=0o700)
    m.chmod(0o700)
    return m


def session_banc(i: int) -> str:
    return f"{i:08x}-0003-e2"


def souvenir_banc(i, date="2025-06-01") -> Souvenir:
    return Souvenir(
        session=session_banc(i),
        date=date,
        resume=f"recit {i}",
        positions_sophia=(),
        affirmations_utilisateur=(),
    )


def deposer(rep: Path, nom: str, octets: bytes, mode=0o400) -> Path:
    chemin = rep / nom
    chemin.write_bytes(octets)
    chemin.chmod(mode)
    return chemin


def poser_valide(rep: Path, i: int, date="2025-06-01") -> Path:
    s = souvenir_banc(i, date)
    return deposer(
        rep, _souvenirs.nom_souvenir(s), _souvenirs.canonique_souvenir(s), 0o400
    )


def poser_doublon(rep: Path, i: int, noms=2):
    """`noms` fichiers pour une meme session : `noms` noms DOUBLON."""
    s = souvenir_banc(i)
    for j in range(noms):
        deposer(
            rep,
            f"2025-06-{j + 1:02d}_{s.session}.json",
            _souvenirs.canonique_souvenir(s),
        )


def etat_memoire(m: Path, atimes=False):
    """Noms, modes, contenus, mtimes (atimes si `atimes`) des entrees ; mode, mtime, inode du
    repertoire (son atime bouge au listage, qui est permis). Ne lit pas ce que le
    mode interdit."""
    if not os.path.lexists(m):
        return None
    e = os.lstat(m)
    tete = (e.st_mode, e.st_mtime_ns, e.st_ino)
    if not stat.S_ISDIR(e.st_mode):
        return tete, m.read_bytes() if stat.S_ISREG(e.st_mode) else os.readlink(m)
    try:
        noms = sorted(os.listdir(m))
    except PermissionError:
        return tete, None
    entrees = {}
    for nom in noms:
        f = os.lstat(m / nom)
        lisible = stat.S_ISREG(f.st_mode) and f.st_mode & 0o400
        entrees[nom] = (
            f.st_mode,
            f.st_mtime_ns,
            f.st_atime_ns if atimes else None,
            f.st_ino,
            _lire_sans_atime(m / nom) if lisible else None,
        )
    return tete, entrees


def _lire_sans_atime(chemin: Path) -> bytes:
    """Le banc lit sans poser l'atime (O_NOATIME, fichier du compte) : sa propre
    lecture ne masque pas celle de la sonde."""
    fd = os.open(chemin, os.O_RDONLY | os.O_NOATIME | os.O_NOFOLLOW)
    try:
        return os.read(fd, 1 << 20)
    finally:
        os.close(fd)


def args_memoire(monde, memoire, **modif):
    return arguments(monde, **{"--memoire": str(memoire), **modif})


def hooks_session(execution: Path):
    reglages = json.loads((execution / ".claude" / "settings.json").read_text())
    return reglages["hooks"]["SessionStart"]


def argv_crochet(hook) -> list[str]:
    args = hook["args"]
    return args[args.index("SessionStart") :]


def exiger_refus_memoire(
    monde, faux_moteur, capsys, monkeypatch, memoire, attendu, pendant=None
):
    """Code 1, stderr exactement `sophia : --memoire : <attendu>\\n`, rien sur stdout,
    aucun moteur, aucun fichier ni verrou, memoire intacte (absente : absente)."""
    avant = monde.arbre(monde.srv, monde.home, monde.depot)
    etat = etat_memoire(memoire)
    with monkeypatch.context() as mp:
        if pendant is not None:
            pendant(mp)
        code = main(args_memoire(monde, memoire))
    sortie = capsys.readouterr()
    assert (code, sortie.out) == (1, "")
    assert sortie.err == PREFIXE_MEMOIRE + attendu + "\n"
    assert str(memoire) not in sortie.err and NOM_MEMOIRE not in sortie.err
    assert faux_moteur["exec"] == []
    assert monde.arbre(monde.srv, monde.home, monde.depot) == avant
    assert etat_memoire(memoire) == etat
    return sortie.err


# C14 : deux hooks sous --memoire, un seul sous --sans-memoire, Lecteur jamais.
# M-a (registre sophia-memoire-auto, B et C) : sous --memoire, un troisieme, `--reprise`,
# au repertoire des transcriptions du config dir.


def transcriptions_de(monde) -> Path:
    """`<config>/projects/<encodage>` : le chemin d'execution, tout caractere hors
    lettres et chiffres ASCII en `-` (mesure VM : `/srv/sophia/run` -> `-srv-sophia-run`).
    Oracle du banc, ecrit sans `lanceur.repertoire_transcriptions`."""
    encode = "".join(
        c if c.isascii() and c.isalnum() else "-" for c in str(monde.execution)
    )
    return monde.config / "projects" / encode


def test_v0_3e2_c14_main_avec_memoire_rend_trois_hooks_sessionstart(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    m = memoire_privee(monde)
    avant = etat_memoire(m)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().err == ""
    (groupe,) = hooks_session(monde.execution)
    assert groupe["matcher"] == "*"
    h_s, h_m, h_r = groupe["hooks"]
    assert cc._arguments(argv_crochet(h_s))[5:] == (monde.sorties, None)
    assert cc._arguments(argv_crochet(h_m)) == (
        "SessionStart",
        monde.execution,
        monde.journal,
        "sophia",
        None,
        None,
        m,
    )
    assert h_m["args"][-2:] == ["--memoire", str(m)]
    # M-a : le troisieme ne differe du second que par son option.
    assert h_r == {
        **h_m,
        "args": [*h_m["args"][:-2], "--reprise", str(transcriptions_de(monde))],
    }
    assert cc._argument_reprise(argv_crochet(h_r)) == transcriptions_de(monde)
    du_lecteur = (monde.lecteur / ".claude" / "settings.json").read_text()
    assert "--memoire" not in du_lecteur and "--reprise" not in du_lecteur
    assert etat_memoire(m) == avant


def test_v0_3e2_c14_main_sans_memoire_rend_un_seul_hook_sans_memoire(
    monde, faux_moteur, depot_et_home_factices
):
    with pytest.raises(Exec):
        main(arguments(monde))
    (groupe,) = hooks_session(monde.execution)
    (h_s,) = groupe["hooks"]
    assert "--sorties" in h_s["args"]
    for execution in (monde.execution, monde.lecteur):
        reglages = (execution / ".claude" / "settings.json").read_text()
        assert "--memoire" not in reglages and "--reprise" not in reglages


def test_v0_3e2_c14_une_memoire_relative_est_portee_absolue(monde, monkeypatch):
    m = memoire_privee(monde)
    monkeypatch.chdir(m.parent)
    monde.preparer_puis_liberer(memoire=Path(NOM_MEMOIRE))
    (_, h_m, h_r) = hooks_session(monde.execution)[0]["hooks"]
    assert h_m["args"][-2] == "--memoire" and h_r["args"][-2] == "--reprise"
    assert h_m["args"][-1] == str(m)
    assert Path(h_m["args"][-1]).is_absolute()


def test_v0_3e2_l7_un_lien_dans_un_ancetre_est_resolu(monde):
    m = memoire_privee(monde)
    lien = monde.racine / "lien_m"
    lien.symlink_to(m.parent)
    monde.preparer_puis_liberer(memoire=lien / NOM_MEMOIRE)
    (_, h_m, h_r) = hooks_session(monde.execution)[0]["hooks"]
    assert h_m["args"][-2] == "--memoire" and h_r["args"][-2] == "--reprise"
    assert h_m["args"][-1] == str(m)


def test_ma_les_reglages_rendus_sont_les_memes_a_chaque_lancement(monde):
    m = memoire_privee(monde)
    reglages = monde.execution / ".claude" / "settings.json"
    monde.preparer_puis_liberer(memoire=m)
    premier = reglages.read_bytes()
    # Le repertoire des transcriptions apparait entre les deux, comme sur la VM.
    transcriptions_de(monde).mkdir(parents=True, mode=0o700)
    monde.preparer_puis_liberer(memoire=m)
    assert reglages.read_bytes() == premier
    assert str(transcriptions_de(monde)).encode() in premier


def test_ma_le_repertoire_des_transcriptions_n_est_ni_exige_ni_cree(monde):
    monde.preparer_puis_liberer(memoire=memoire_privee(monde))
    assert not transcriptions_de(monde).exists()
    assert not (monde.config / "projects").exists()


@pytest.mark.parametrize(
    ("execution", "nom"),
    [
        ("/srv/sophia/run", "-srv-sophia-run"),  # releve sur la VM
        ("/srv/a_b.c d/é1", "-srv-a-b-c-d--1"),
    ],
)
def test_ma_l_encodage_du_repertoire_des_transcriptions(execution, nom):
    config = Path("/srv/sophia/config")
    rendu = lanceur.repertoire_transcriptions(config, Path(execution))
    assert rendu == config / "projects" / nom


@pytest.mark.parametrize("forme", ["nom", "ancetre", "lien"])
def test_ma_un_dollar_dans_config_dir_est_refuse_sous_memoire(monde, forme):
    # Le crochet de reprise porte ce chemin, et le moteur substitue `${...}`.
    m = memoire_privee(monde)
    reel = monde.srv / "c$HOME"
    config = {"nom": reel, "ancetre": reel / "config", "lien": monde.srv / "lien_c"}[
        forme
    ]
    if forme == "lien":
        reel.mkdir(mode=0o700)
        config.symlink_to(reel)
    monde.poser_confiance(reel if forme == "lien" else config)
    avant = monde.arbre(monde.srv, monde.home, monde.depot)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(config=config, memoire=m)
    assert "$" not in str(exc.value).replace("`$`", "")
    if forme != "lien":  # un lien peut etre refuse plus tot, pour lui-meme
        assert str(exc.value) == "--config-dir : `$` interdit dans le chemin"
    assert monde.arbre(monde.srv, monde.home, monde.depot) == avant


def test_ma_un_dollar_dans_config_dir_reste_admis_sans_memoire(monde):
    # Aucun hook ne porte alors le config dir.
    monde.preparer_puis_liberer(config=monde.srv / "c$HOME", memoire=None)
    assert "$HOME" not in (monde.execution / ".claude" / "settings.json").read_text()


def test_v0_3e2_l8_le_lecteur_ne_recoit_jamais_memoire(monde):
    monde.preparer_puis_liberer(memoire=memoire_privee(monde))
    assert "--memoire" not in (monde.lecteur / ".claude" / "settings.json").read_text()
    for fonction in (_lc.preparer_lecteur, _lc.lancer_lecteur):
        assert "memoire" not in inspect_parametres(fonction)


def inspect_parametres(fonction):
    import inspect

    return inspect.signature(fonction).parameters


def test_v0_3e2_preparer_lancement_exige_memoire_sans_defaut(monde):
    parametre = inspect_parametres(preparer_lancement)["memoire"]
    assert parametre.default is parametre.empty
    with pytest.raises(TypeError, match="memoire"):
        preparer_lancement(
            monde.execution,
            monde.config,
            monde.journal,
            repertoire_lecteur=monde.lecteur,
            magasin=monde.magasin,
            sorties=monde.sorties,
            depot=monde.depot,
            home=monde.home,
            base=monde.base,
            valeurs_et_style="",
        )


# C15 / L1 : ni l'une ni l'autre, ou les deux : code 2 d'argparse, rien ecrit.


@pytest.mark.parametrize(
    "cas", ["aucune", "les_deux", "les_deux_inverses", "sans_valeur"]
)
def test_v0_3e2_c15_memoire_et_sans_memoire_exclusives_et_requises(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, cas
):
    m = memoire_privee(monde)
    sans = arguments(monde)[:-1]
    argv = {
        "aucune": sans,
        "les_deux": [*sans, "--memoire", str(m), SANS_MEMOIRE],
        "les_deux_inverses": [*sans, SANS_MEMOIRE, "--memoire", str(m)],
        "sans_valeur": [*sans, "--memoire"],
    }[cas]
    lus = []
    monkeypatch.setattr(lanceur, "lire_valeurs_et_style", lambda *a: lus.append(a))
    avant = monde.arbre(monde.srv, monde.home, monde.depot)
    etat = etat_memoire(m)
    with pytest.raises(SystemExit) as info:
        main(argv)
    err = capsys.readouterr().err
    assert info.value.code == 2
    if cas == "aucune":
        assert "one of the arguments --memoire --sans-memoire is required" in err
    elif cas == "les_deux":
        assert "argument --sans-memoire: not allowed with argument --memoire" in err
    elif cas == "les_deux_inverses":
        assert "argument --memoire: not allowed with argument --sans-memoire" in err
    assert lus == []
    assert faux_moteur["exec"] == []
    assert monde.arbre(monde.srv, monde.home, monde.depot) == avant
    assert etat_memoire(m) == etat


# C16 : la sonde refuse, code 1, sans la valeur.


def _lien_vers_prive(monde):
    lieu = lieu_memoire(monde)
    vraie = lieu / "vraie"
    vraie.mkdir(mode=0o700)
    (lieu / NOM_MEMOIRE).symlink_to(vraie)
    return lieu / NOM_MEMOIRE


def _non_prive(droits):
    def poser(monde):
        m = memoire_privee(monde)
        m.chmod(droits)
        return m

    return poser


def _fichier(monde):
    return deposer(lieu_memoire(monde), NOM_MEMOIRE, b"", 0o600)


def _lien_pendant(monde):
    (lieu_memoire(monde) / NOM_MEMOIRE).symlink_to(monde.racine / "nulle_part")
    return lieu_memoire(monde) / NOM_MEMOIRE


def _point_point(monde):
    memoire_privee(monde)
    return lieu_memoire(monde) / NOM_MEMOIRE / ".."


def _dollar(monde):
    return lieu_memoire(monde) / "so$uv_Zq7"


def _dollar_ancetre(monde):
    lieu = monde.racine / "li$eu"
    lieu.mkdir()
    return lieu / NOM_MEMOIRE


def _boucle(monde):
    lieu = lieu_memoire(monde)
    (lieu / "boucle").symlink_to(lieu / "boucle")
    return lieu / "boucle" / NOM_MEMOIRE


REFUS_SONDE = {
    "absente": (lambda monde: lieu_memoire(monde) / NOM_MEMOIRE, "memoire_absente"),
    "ancetre_absent": (
        lambda monde: lieu_memoire(monde) / "absent" / NOM_MEMOIRE,
        "memoire_absente",
    ),
    "mode_0750": (_non_prive(0o750), "memoire"),
    "mode_0705": (_non_prive(0o705), "memoire"),
    "mode_0770": (_non_prive(0o770), "memoire"),
    "mode_0701": (_non_prive(0o701), "memoire"),
    "lien": (_lien_vers_prive, "memoire"),
    "lien_pendant": (_lien_pendant, "memoire"),
    "fichier": (_fichier, "memoire"),
    "point_point": (_point_point, "memoire"),
    "dollar": (_dollar, "`$` interdit dans le chemin"),
    "dollar_ancetre": (_dollar_ancetre, "`$` interdit dans le chemin"),
    # Une boucle de liens dans un ancetre : `resolve` non strict ne leve pas, le stat
    # de l'ascendance echoue (ELOOP) -> « illisible », sans le chemin.
    "boucle": (_boucle, f"illisible ({os.strerror(errno.ELOOP)})"),
}


@pytest.mark.parametrize("cas", REFUS_SONDE)
def test_v0_3e2_c16_la_sonde_refuse_sans_la_valeur_et_sans_rien_ecrire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, cas
):
    poser, attendu = REFUS_SONDE[cas]
    memoire = poser(monde)
    exiger_refus_memoire(monde, faux_moteur, capsys, monkeypatch, memoire, attendu)
    if attendu == "memoire_absente":
        assert not os.path.lexists(memoire)
        assert not os.path.lexists(memoire.parent) or memoire.parent == lieu_memoire(
            monde
        )


def test_v0_3e2_c16_au_dela_de_max_entrees_trop_entrees(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    for i in range(4):
        poser_valide(m, i, f"2025-01-0{i + 1}")
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        "trop_entrees",
        pendant=lambda mp: mp.setattr(_souvenirs, "MAX_ENTREES", 3),
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits du repertoire")
def test_v0_3e2_c16_memoire_privee_mais_illisible_memoire_panne(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    poser_valide(m, 1)
    m.chmod(0o300)
    try:
        exiger_refus_memoire(
            monde, faux_moteur, capsys, monkeypatch, m, "memoire_panne EACCES"
        )
    finally:
        m.chmod(0o700)


# Gardes --memoire (decision de la personne) : disjonction B9, parent sur.

INTERDITS_MEMOIRE = (
    ("--repertoire-execution", "execution"),
    ("--repertoire-lecteur", "lecteur"),
    ("--config-dir", "config"),
    ("--journal", "journal"),
    ("--magasin", "magasin"),
    ("--sorties", "sorties"),
    ("le depot", "depot"),
    ("le home", "home"),
)


@pytest.mark.parametrize("relation", ["egal", "dedans"])
@pytest.mark.parametrize(
    "nom,attribut", INTERDITS_MEMOIRE, ids=[a for _, a in INTERDITS_MEMOIRE]
)
def test_v0_3e2_garde_memoire_recoupe_un_repertoire_du_lancement(
    monde,
    faux_moteur,
    depot_et_home_factices,
    capsys,
    monkeypatch,
    nom,
    attribut,
    relation,
):
    interdit = getattr(monde, attribut)
    memoire = interdit if relation == "egal" else interdit / NOM_MEMOIRE
    exiger_refus_memoire(
        monde, faux_moteur, capsys, monkeypatch, memoire, f"recoupe {nom}"
    )


@pytest.mark.parametrize(
    "contenant,nom",
    [
        (lambda monde: monde.srv, "--repertoire-execution"),
        (lambda monde: monde.racine, "--repertoire-execution"),
        (lambda monde: monde.home.parent, "le home"),
        (lambda monde: monde.journal.parent, "--repertoire-execution"),
    ],
    ids=["srv", "racine", "parent_du_home", "parent_du_journal"],
)
def test_v0_3e2_garde_memoire_qui_contient_un_repertoire_du_lancement(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, contenant, nom
):
    """Le premier interdit recoupe, dans l'ordre du contrat, est nomme."""
    exiger_refus_memoire(
        monde, faux_moteur, capsys, monkeypatch, contenant(monde), f"recoupe {nom}"
    )


@pytest.mark.parametrize("ou", ["egal", "dedans"])
def test_v0_3e2_garde_memoire_recoupe_les_sorties_sous_un_autre_nom(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, ou
):
    """Identite (casse simulee) : refus SANS cause OSError -> « recoupe ... sous un
    autre nom », pas « illisible » (point 3 : tri par `__cause__`)."""
    monde.preparer_puis_liberer()
    alias = monde.srv / monde.sorties.name.upper()
    alias.mkdir(mode=0o700)
    memoire = alias if ou == "egal" else alias / NOM_MEMOIRE
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        memoire,
        "recoupe --sorties " + SOUS_UN_AUTRE_NOM,
        pendant=lambda mp: casse_simulee(mp, alias, monde.sorties),
    )


def _stat_refuse(cible: Path, appelant=None):
    """`os.stat(cible)` leve EACCES ; seulement depuis `appelant` s'il est donne."""

    def installer(mp):
        reel = os.stat

        def stat_(chemin, *a, **k):
            if os.fspath(chemin) == os.fspath(cible) and (
                appelant is None or sys._getframe(1).f_code.co_name == appelant
            ):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
            return reel(chemin, *a, **k)

        mp.setattr(os, "stat", stat_)

    return installer


def test_v0_3e2_garde_memoire_illisible_dit_illisible_et_sa_cause(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        f"illisible ({os.strerror(errno.EACCES)})",
        pendant=_stat_refuse(m),
    )


def test_v0_3e2_garde_memoire_un_ancetre_illisible_dit_illisible(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        f"illisible ({os.strerror(errno.EACCES)})",
        pendant=_stat_refuse(m.parent),
    )


def test_v0_3e2_garde_memoire_parent_illisible_a_la_garde_du_parent(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    """Le parent devient illisible entre la disjonction et la garde du parent : refus
    « parent illisible », jamais « parent modifiable »."""
    m = memoire_privee(monde)
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        f"parent illisible ({os.strerror(errno.EACCES)})",
        pendant=_stat_refuse(m.parent, appelant="_exiger_parent_sur"),
    )


@pytest.mark.parametrize("droits", [0o777, 0o1777, 0o775, 0o757, 0o770], ids=oct)
@pytest.mark.parametrize("presente", [True, False], ids=["presente", "absente"])
def test_v0_3e2_garde_memoire_parent_inscriptible_par_des_tiers(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, droits, presente
):
    m = memoire_privee(monde) if presente else lieu_memoire(monde) / NOM_MEMOIRE
    lieu_memoire(monde, droits)
    exiger_refus_memoire(
        monde, faux_moteur, capsys, monkeypatch, m, REFUS_PARENT_MEMOIRE
    )


def test_v0_3e2_garde_memoire_premier_ancetre_present_inscriptible(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = lieu_memoire(monde, 0o777) / "absent" / NOM_MEMOIRE
    exiger_refus_memoire(
        monde, faux_moteur, capsys, monkeypatch, m, REFUS_PARENT_MEMOIRE
    )


def test_v0_3e2_garde_memoire_parent_d_un_autre_compte(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        REFUS_PARENT_MEMOIRE,
        pendant=lambda mp: proprietaire_simule(mp, m.parent, os.geteuid() + 1, 0o755),
    )


@pytest.mark.parametrize("temoin", ["root_0755", "compte_0700", "compte_0755"])
def test_v0_3e2_garde_memoire_temoins_parent_sur_passe(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, temoin
):
    m = memoire_privee(monde)
    lieu_memoire(monde, 0o700 if temoin == "compte_0700" else 0o755)
    if temoin == "root_0755":
        proprietaire_simule(monkeypatch, m.parent, 0, 0o755)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert hooks_session(monde.execution)[0]["hooks"][1]["args"][-1] == str(m)


# L3 : les autres chemins et la confiance passent avant la sonde.


def test_v0_3e2_l3_un_refus_des_sorties_passe_avant_la_memoire(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    m = memoire_privee(monde)
    poser_doublon(m, 1)
    code = main(args_memoire(monde, m, **{"--sorties": str(monde.depot / "s")}))
    err = capsys.readouterr().err
    assert code == 1
    assert err.startswith("sophia : ") and "--memoire" not in err
    assert "avertissement" not in err


def test_v0_3e2_l3_la_confiance_passe_avant_la_memoire(monde):
    absente = lieu_memoire(monde) / NOM_MEMOIRE
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(confiance=False, memoire=absente)
    assert not str(exc.value).startswith("--memoire")
    assert not os.path.lexists(absente)


# Non-regression : les gardes des autres options gardent leurs messages (avec chemin).


@pytest.mark.parametrize("cle", ARGUMENTS_A_PARENT)
def test_v0_3e2_les_autres_options_gardent_leur_message_de_parent(monde, cle):
    m = memoire_privee(monde)
    parent, kw = sous_un_parent(monde, cle, 0o777)
    exiger_refus_parent(monde, cle, parent, {**kw, "memoire": m})


def test_v0_3e2_les_autres_options_gardent_leur_message_d_alias(monde, monkeypatch):
    m = memoire_privee(monde)
    monde.preparer_puis_liberer()
    vise = monde.lecteur
    alias = monde.srv / vise.name.upper()
    alias.mkdir(mode=0o700)
    casse_simulee(monkeypatch, alias, vise)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(sorties=alias / "x", memoire=m)
    assert str(exc.value) == refus_alias(
        "--sorties", alias / "x", vise, "--repertoire-lecteur"
    )


def test_v0_3e2_les_autres_options_gardent_leur_message_de_recoupement(monde):
    m = memoire_privee(monde)
    with pytest.raises(LancementRefuse) as exc:
        monde.preparer(sorties=monde.magasin / "sorties", memoire=m)
    assert str(exc.value) == f"{monde.magasin / 'sorties'} recoupe {monde.magasin}"


# Q-E / L4 : avertissement sur DOUBLON seul ; L5 : lecture seule.


@pytest.mark.parametrize(
    "noms_par_session,attendu",
    [((2,), 2), ((3,), 3), ((2, 2), 4)],
    ids=["une_session_deux_noms", "une_session_trois_noms", "deux_sessions"],
)
def test_v0_3e2_qe_les_doublons_s_annoncent_et_le_lancement_continue(
    monde, faux_moteur, depot_et_home_factices, capsys, noms_par_session, attendu
):
    m = memoire_privee(monde)
    poser_valide(m, 0x50)
    for i, noms in enumerate(noms_par_session):
        poser_doublon(m, 0x60 + i, noms)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().err == AVERTISSEMENT.format(attendu)
    assert len(hooks_session(monde.execution)[0]["hooks"]) == 3


def test_v0_3e2_qe_l_avertissement_sort_avant_la_prise_du_verrou(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    poser_doublon(m, 1)
    vu = []

    def prendre(*a, **k):
        if not vu:
            vu.append(capsys.readouterr().err)
        return prendre_verrou(*a, **k)

    monkeypatch.setattr(lanceur, "prendre_verrou", prendre)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert vu == [AVERTISSEMENT.format(2)]
    assert capsys.readouterr().err == ""


def test_v0_3e2_qe_sans_doublon_aucun_avertissement_meme_avec_d_autres_ecarts(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    m = memoire_privee(monde)
    poser_valide(m, 1)
    deposer(m, "pas-un-souvenir.txt", b"x")  # NOM
    deposer(m, f"2025-07-01_{session_banc(2)}.json", b"{")  # JSON
    futur = souvenir_banc(3, "9999-01-01")
    deposer(m, _souvenirs.nom_souvenir(futur), b"{}")  # FUTUR
    s = souvenir_banc(4, "2025-07-02")
    deposer(m, _souvenirs.nom_souvenir(s), _souvenirs.canonique_souvenir(s), 0o600)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().err == ""


def test_v0_3e2_qe_memoire_vide_aucun_avertissement(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    with pytest.raises(Exec):
        main(args_memoire(monde, memoire_privee(monde)))
    assert capsys.readouterr().err == ""


def test_v0_3e2_l5_la_sonde_ne_modifie_ni_ne_lit_la_memoire(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    m = memoire_privee(monde)
    poser_valide(m, 1, "2025-01-01")
    poser_valide(m, 2, "2025-01-02")
    poser_doublon(m, 3)
    deposer(m, "pas-un-souvenir.txt", b"x")
    # Un souvenir candidat illisible : la sonde n'ouvre aucun fichier.
    illisible = souvenir_banc(4, "2025-05-01")
    deposer(
        m,
        _souvenirs.nom_souvenir(illisible),
        _souvenirs.canonique_souvenir(illisible),
        0o000,
    )
    # atime < mtime : une lecture le poserait meme sous relatime.
    for nom in os.listdir(m):
        e = os.lstat(m / nom)
        os.utime(
            m / nom, ns=(e.st_mtime_ns - 10**9, e.st_mtime_ns), follow_symlinks=False
        )
    avant = etat_memoire(m, atimes=True)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().err == AVERTISSEMENT.format(2)
    assert etat_memoire(m, atimes=True) == avant


# --- V0-3e2, correctifs de la passe hostile 1 (H1, H2, S1, S3, lien, irresolvable) ---
#
# Contrat (registre sophia-v0-3, « Correctifs passe hostile 1 V0-3e2 ») : un chemin
# non UTF-8 d'une option que le rendu porte en chaine est refuse AVANT tout verrou et
# toute ecriture, code 1, `sophia : <option> : chemin non UTF-8`, sans la valeur ; un
# repertoire de memoire sans lecture ou traversee effective est `memoire` ; un lien au
# dernier composant est `memoire`, meme vers un interdit.

# Nom de dernier composant dont l'octet \xff n'est pas de l'UTF-8 (rendu `\udcff`).
NON_UTF8 = "n\udcffom"


def _refus_sans_trace(monde, faux_moteur, capsys, argv, attendu, valeur):
    """Code 1, stdout vide, stderr EXACT `sophia : <attendu>\\n` sans la valeur ;
    aucun moteur ; RIEN de cree ni de modifie sous la racine du monde (donc ni verrou
    ni profil du lecteur : le defaut d'origine prenait les verrous et les ecrivait)."""
    avant = monde.arbre(monde.racine)
    code = main(argv)
    sortie = capsys.readouterr()
    assert (code, sortie.out) == (1, "")
    assert sortie.err == f"sophia : {attendu}\n"
    assert "udcff" not in sortie.err and valeur not in sortie.err
    assert faux_moteur["exec"] == []
    assert monde.arbre(monde.racine) == avant


def _a_lecteur_et_verrous_inchanges(monde):
    # Garde-fou du banc : le monde de depart n'a ni verrou ni profil du lecteur.
    assert not list(monde.racine.rglob(VERROU))


@pytest.mark.parametrize(
    "option,fabrique",
    [
        ("--repertoire-execution", lambda monde: monde.srv / NON_UTF8),
        ("--repertoire-lecteur", lambda monde: monde.srv / NON_UTF8),
        ("--sorties", lambda monde: monde.srv / NON_UTF8),
        ("--journal", lambda monde: monde.journal.parent / (NON_UTF8 + ".jsonl")),
    ],
    ids=["execution", "lecteur", "sorties", "journal"],
)
def test_v0_3e2h_h1_un_chemin_non_utf8_d_option_est_refuse_avant_tout_verrou(
    monde, faux_moteur, depot_et_home_factices, capsys, option, fabrique
):
    chemin = fabrique(monde)
    _a_lecteur_et_verrous_inchanges(monde)
    argv = arguments(monde, **{option: str(chemin)})
    _refus_sans_trace(
        monde, faux_moteur, capsys, argv, f"{option} : chemin non UTF-8", str(chemin)
    )
    assert not list(monde.racine.rglob(VERROU))


def test_v0_3e2h_h1_memoire_non_utf8_meme_dans_un_repertoire_reel_prive(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    """Regression : la repro du relecteur (repertoire reel 0700 au nom invalide) ;
    sans le correctif, `srv/run` et `srv/lecteur` et leurs verrous etaient crees."""
    reel = lieu_memoire(monde) / NON_UTF8
    os.mkdir(reel, 0o700)
    _a_lecteur_et_verrous_inchanges(monde)
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        args_memoire(monde, reel),
        "--memoire : chemin non UTF-8",
        str(reel),
    )
    assert not list(monde.racine.rglob(VERROU))
    assert not monde.execution.exists() and not monde.lecteur.exists()


def test_v0_3e2h_h1_memoire_non_utf8_dans_un_ancetre(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    ancetre = lieu_memoire(monde) / NON_UTF8
    os.mkdir(ancetre)
    (ancetre / NOM_MEMOIRE).mkdir(mode=0o700)
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        args_memoire(monde, ancetre / NOM_MEMOIRE),
        "--memoire : chemin non UTF-8",
        str(ancetre),
    )


def test_v0_3e2h_h1_interpreteur_non_utf8_est_refuse_avant_tout_verrou(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    monkeypatch.setattr(sys, "executable", "/usr/bin/py" + NON_UTF8)
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde),
        "interpreteur : chemin non UTF-8",
        "/usr/bin/py",
    )


def test_v0_3e2h_h1_commande_crochet_refuse_un_interpreteur_non_utf8(monkeypatch):
    monkeypatch.setattr(sys, "executable", "/usr/bin/py" + NON_UTF8)
    with pytest.raises(LancementRefuse) as info:
        commande_crochet()
    assert str(info.value) == "interpreteur : chemin non UTF-8"


def test_v0_3e2h_h1_temoin_un_chemin_accentue_valide_reste_accepte(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    """Le refus vise l'octet invalide, pas le non-ASCII : é est de l'UTF-8."""
    m = lieu_memoire(monde) / "mémoire"
    m.mkdir(mode=0o700)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().err == ""


# H2 : un repertoire sans lecture ou sans traversee effective.


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits du repertoire")
@pytest.mark.parametrize("droits", [0o600, 0o400], ids=oct)
@pytest.mark.parametrize("contenu", ["vide", "souvenir"])
def test_v0_3e2h_h2_une_memoire_sans_traversee_est_refusee(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, droits, contenu
):
    m = memoire_privee(monde)
    if contenu == "souvenir":
        poser_valide(m, 1)
    # L'etat de reference se prend en 0700 : sous 0600/0400 le banc ne lirait rien.
    avant = monde.arbre(monde.srv, monde.home, monde.depot)
    etat = etat_memoire(m)
    m.chmod(droits)
    try:
        code = main(args_memoire(monde, m))
        sortie = capsys.readouterr()
        assert (code, sortie.out) == (1, "")
        assert sortie.err == PREFIXE_MEMOIRE + "memoire\n"
        assert faux_moteur["exec"] == []
        assert monde.arbre(monde.srv, monde.home, monde.depot) == avant
    finally:
        m.chmod(0o700)
    assert etat_memoire(m) == etat


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits du repertoire")
def test_v0_3e2h_h2_0300_reste_memoire_panne_le_listage_echoue_avant(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    """0300 (ecriture + traversee, pas de lecture) : le listage echoue deja, code
    `memoire_panne EACCES` (ce que le crochet dirait) : le correctif H2 n'y change rien."""
    m = memoire_privee(monde)
    m.chmod(0o300)
    try:
        exiger_refus_memoire(
            monde, faux_moteur, capsys, monkeypatch, m, "memoire_panne EACCES"
        )
    finally:
        m.chmod(0o700)


@pytest.mark.parametrize("contenu", ["vide", "souvenir"])
def test_v0_3e2h_h2_temoin_0700_est_accepte(
    monde, faux_moteur, depot_et_home_factices, capsys, contenu
):
    m = memoire_privee(monde)
    if contenu == "souvenir":
        poser_valide(m, 1)
    m.chmod(0o700)
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().err == ""


# Lien en dernier composant : `memoire`, vers un repertoire valide comme vers un interdit.


@pytest.mark.parametrize(
    "attribut",
    ["sorties", "execution", "lecteur", "magasin", "journal", "config"],
)
def test_v0_3e2h_lien_dernier_composant_vers_un_interdit_est_memoire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, attribut
):
    """Ancien attendu : `recoupe <nom> sous un autre nom` (l'identite suit les liens) ;
    le lien est desormais juge avant les gardes."""
    monde.preparer_puis_liberer()
    cible = getattr(monde, attribut)
    lien = lieu_memoire(monde) / NOM_MEMOIRE
    lien.symlink_to(cible)
    exiger_refus_memoire(monde, faux_moteur, capsys, monkeypatch, lien, "memoire")


@pytest.mark.parametrize("vers", ["depot", "home"])
def test_v0_3e2h_lien_dernier_composant_vers_depot_ou_home_est_memoire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, vers
):
    lien = lieu_memoire(monde) / NOM_MEMOIRE
    lien.symlink_to(getattr(monde, vers))
    exiger_refus_memoire(monde, faux_moteur, capsys, monkeypatch, lien, "memoire")


def test_v0_3e2h_lien_dernier_composant_vers_un_repertoire_valide_est_memoire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    lien = _lien_vers_prive(monde)
    exiger_refus_memoire(monde, faux_moteur, capsys, monkeypatch, lien, "memoire")


# S1 : l'OSError nomme celui dont l'ascendance est illisible.


def test_v0_3e2h_s1_ascendance_de_la_memoire_illisible_nomme_memoire(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        f"illisible ({os.strerror(errno.EIO)})",
        pendant=_stat_refuse_avec(m.parent, errno.EIO),
    )


@pytest.mark.parametrize(
    "attribut,nom", [("sorties", "--sorties"), ("journal", "--journal")]
)
def test_v0_3e2h_s1_ascendance_d_un_interdit_illisible_nomme_l_interdit(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, attribut, nom
):
    """Ni imputee a `--memoire` (message `illisible (...)` seul), ni `recoupe`."""
    monde.preparer_puis_liberer()
    m = memoire_privee(monde)
    cible = getattr(monde, attribut)
    exiger_refus_memoire(
        monde,
        faux_moteur,
        capsys,
        monkeypatch,
        m,
        f"{nom} illisible ({os.strerror(errno.EACCES)})",
        pendant=_stat_refuse_avec(cible, errno.EACCES, hors=m),
    )


def _stat_refuse_avec(cible: Path, numero: int, hors: Path | None = None):
    """`os.stat(cible)` leve `numero`. Si `hors` est donne, seulement quand la pile ne
    vient pas de la lecture de l'ascendance de `hors` (la memoire), c'est-a-dire pour
    la lecture de l'ascendance de l'interdit."""

    def installer(mp):
        reel = os.stat
        etat = {"memoire_lue": hors is None}

        def stat_(chemin, *a, **k):
            if os.fspath(chemin) == os.fspath(hors or ""):
                etat["memoire_lue"] = True
            if os.fspath(chemin) == os.fspath(cible) and etat["memoire_lue"]:
                raise OSError(numero, os.strerror(numero))
            return reel(chemin, *a, **k)

        mp.setattr(os, "stat", stat_)

    return installer


# Chemin irresolvable : cwd supprime et memoire relative.


def test_v0_3e2h_chemin_irresolvable_cwd_supprime_et_memoire_relative(
    monde, depot_et_home_factices, capsys, monkeypatch
):
    """Un vrai cwd supprime : `faux_moteur` remplace `os.chdir`, donc il n'est pas
    demande ici ; `exec`/`fchdir` sont neutralises a la main (un refus manque
    lancerait sinon le vrai moteur)."""
    execs = []

    def execvpe(*a):
        execs.append(a)
        raise Exec

    monkeypatch.setattr(os, "execvpe", execvpe)
    monkeypatch.setattr(os, "fchdir", lambda fd: None)
    mort = monde.racine / "cwd_mort"
    mort.mkdir()
    avant = monde.arbre(monde.srv, monde.home, monde.depot)
    monkeypatch.chdir(mort)
    mort.rmdir()
    with pytest.raises(FileNotFoundError):
        os.getcwd()
    code = main(arguments(monde, **{"--memoire": NOM_MEMOIRE}))
    sortie = capsys.readouterr()
    monkeypatch.chdir(monde.racine)
    assert (code, sortie.out) == (1, "")
    assert sortie.err == PREFIXE_MEMOIRE + "chemin irresolvable\n"
    assert execs == []
    assert monde.arbre(monde.srv, monde.home, monde.depot) == avant


# S3 : avertir_doublons ne fait jamais echouer le lancement.


class _StderrQuiEchoue:
    def __init__(self, erreur):
        self.erreur = erreur

    def write(self, texte):
        raise self.erreur

    def flush(self):
        raise self.erreur


@pytest.mark.parametrize(
    "stderr",
    [
        None,
        _StderrQuiEchoue(OSError(errno.EBADF, "Bad file descriptor")),
        _StderrQuiEchoue(ValueError("I/O operation on closed file")),
    ],
    ids=["none", "oserror", "valueerror"],
)
def test_v0_3e2h_s3_avertir_doublons_au_mieux(monkeypatch, capsys, stderr):
    monkeypatch.setattr(sys, "stderr", stderr)
    lanceur.avertir_doublons(2)
    assert capsys.readouterr().out == ""


def test_v0_3e2h_s3_le_lancement_continue_quand_stderr_est_inutilisable(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    m = memoire_privee(monde)
    poser_doublon(m, 1)
    monkeypatch.setattr(
        sys, "stderr", _StderrQuiEchoue(OSError(errno.EBADF, "Bad file descriptor"))
    )
    with pytest.raises(Exec):
        main(args_memoire(monde, m))
    assert capsys.readouterr().out == ""
    assert len(hooks_session(monde.execution)[0]["hooks"]) == 3


def test_v0_3e2h_s3_fd_2_reellement_ferme_aucune_exception_rien_sur_stdout():
    code = (
        "import os, sys\n"
        "from sophia.lanceur import avertir_doublons\n"
        "os.close(2)\n"
        "avertir_doublons(3)\n"
        "sys.stdout.write('fini')\n"
        "sys.stdout.flush()\n"
        # Sortie sans arret normal : l'arret de l'interpreteur echouerait (code 120)
        # a vider son propre stderr ferme, ce qui n'est pas ce que le banc juge.
        "os._exit(0)\n"
    )
    fini = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    # stderr de l'enfant est ferme : le code de sortie et stdout sont les seuls temoins.
    assert (fini.returncode, fini.stdout) == (0, "fini")


# --- V0-3e2, correctifs de la passe hostile 2 (frontiere UTF-8, flux standard, 0300) ---
#
# Contrat (registre sophia-v0-3, « Correctifs passe hostile 2 V0-3e2 ») : tout ce que
# le lancement transmet au moteur (repertoire de session, environnement construit,
# commande, profils, reglages) s'encode en UTF-8 strict, sinon refus code 1 AVANT tout
# verrou, stderr `sophia : <message>`, sans la valeur, stdout vide, rien cree.


def _non_utf8_bytes(texte: str) -> bool:
    try:
        texte.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _moteur_dans(dossier: Path, *, vers: Path | None = None) -> Path:
    """Un `claude` de banc dans `dossier` (un lien vers `vers` s'il est donne)."""
    dossier.mkdir(parents=True, exist_ok=True)
    moteur = dossier / "claude"
    if vers is None:
        moteur.write_text(FAUX_MOTEUR)
        moteur.chmod(0o755)
    else:
        vers.parent.mkdir(parents=True, exist_ok=True)
        vers.write_text(FAUX_MOTEUR)
        vers.chmod(0o755)
        moteur.symlink_to(vers)
    return moteur


def test_v0_3e2f_h2_1_config_dir_non_utf8_est_refuse_avant_tout_verrou(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    """La repro H2-1 : config dir au nom `conf\\xff`, confiance posee dedans (donc
    `verifier_config_dir` et la confiance passent) ; sans la frontiere le lancement
    allait jusqu'a l'exec avec `CLAUDE_CONFIG_DIR` non UTF-8."""
    config = monde.srv / "conf\udcff"
    monde.poser_confiance(config)
    assert (config / ".claude.json").is_file()
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde, **{"--config-dir": str(config)}),
        "--config-dir : chemin non UTF-8",
        str(config),
    )
    assert not list(monde.racine.rglob(VERROU))
    assert not monde.execution.exists() and not monde.lecteur.exists()


@pytest.mark.parametrize("nom", ["HOME", "TERM", "LC_ALL", "LC_MESSAGES", "PATH"])
def test_v0_3e2f_h2_variable_conservee_non_utf8_est_refusee_en_la_nommant(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, nom
):
    if nom == "PATH":
        # Un dossier de moteur au nom invalide : le moteur existe, c'est le PATH
        # lui-meme qui est refuse (avant `moteur`, voir la priorite plus bas).
        valeur = str(monde.racine / "out\udcff")
        _moteur_dans(Path(valeur))
    else:
        valeur = "/valeur/x\udcff"
    monkeypatch.setenv(nom, valeur)
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde),
        f"environnement {nom} : non UTF-8",
        valeur,
    )


def test_v0_3e2f_h2_nom_de_variable_non_utf8_est_refuse_sans_le_nom(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    monkeypatch.setenv("LC_\udcff", "fr")
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde),
        "environnement : nom non UTF-8",
        "LC_",
    )


def test_v0_3e2f_h2_moteur_resolu_non_utf8_est_refuse(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    """Le PATH est valide ; c'est le `realpath` du moteur (un lien) qui ne s'encode
    pas."""
    outils = monde.racine / "outils_lien"
    vrai = monde.racine / "versions" / "m\udcffoteur"
    _moteur_dans(outils, vers=vrai)
    assert _non_utf8_bytes(os.path.realpath(outils / "claude"))
    monkeypatch.setenv("PATH", str(outils))
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde),
        "moteur : chemin non UTF-8",
        str(vrai),
    )


def test_v0_3e2f_h2_priorite_config_dir_avant_les_autres_variables(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    config = monde.srv / "conf\udcff"
    monde.poser_confiance(config)
    monkeypatch.setenv("HOME", "/h\udcff")
    monkeypatch.setenv("PATH", str(monde.racine / "out\udcff"))
    _moteur_dans(monde.racine / "out\udcff")
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde, **{"--config-dir": str(config)}),
        "--config-dir : chemin non UTF-8",
        str(config),
    )


def test_v0_3e2f_h2_priorite_environnement_avant_moteur(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    """PATH non UTF-8 ET moteur resolu non UTF-8 : le PATH est nomme."""
    outils = monde.racine / "out\udcff"
    _moteur_dans(outils, vers=monde.racine / "versions" / "m\udcff")
    monkeypatch.setenv("PATH", str(outils))
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde),
        "environnement PATH : non UTF-8",
        str(outils),
    )


def _main_sans_capsys(monkeypatch, argv):
    """`main` avec des flux sans encodage strict : le refus d'un config dir non UTF-8
    cite la valeur (message de `verifier_confiance_dossier`, anterieur a la
    frontiere) ; le vrai stderr d'un processus est `backslashreplace`, pas `capsys`."""
    import io

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    code = main(argv)
    return code, out.getvalue(), err.getvalue()


def test_v0_3e2f_h2_config_dir_non_utf8_sans_confiance_est_refuse_comme_non_utf8(
    monde, faux_moteur, depot_et_home_factices, monkeypatch
):
    """Config dir non UTF-8 SANS confiance : le refus d'encodage du chemin passe avant
    celui de la confiance (qui citerait la valeur, `verifier_confiance_dossier`).
    Le jumeau UTF-8 garde, lui, le refus de la confiance."""
    config = monde.srv / "conf\udcff"
    config.mkdir(mode=0o700)
    code, out, err = _main_sans_capsys(
        monkeypatch, arguments(monde, **{"--config-dir": str(config)})
    )
    assert (code, out) == (1, "")
    assert err == "sophia : --config-dir : chemin non UTF-8\n"
    assert "\udcff" not in err and "\\xff" not in err
    assert faux_moteur["exec"] == []
    jumeau = monde.srv / "confx"
    jumeau.mkdir(mode=0o700)
    _, _, err = _main_sans_capsys(
        monkeypatch, arguments(monde, **{"--config-dir": str(jumeau)})
    )
    assert err.startswith("sophia : ") and "non UTF-8" not in err


def test_v0_3e2f_h2_config_dir_non_utf8_absent_est_refuse_comme_non_utf8(
    monde, faux_moteur, depot_et_home_factices, monkeypatch
):
    """Config dir non UTF-8 absent : meme refus, sans citer le chemin."""
    config = monde.srv / "absent\udcff"
    code, out, err = _main_sans_capsys(
        monkeypatch, arguments(monde, **{"--config-dir": str(config)})
    )
    assert (code, out) == (1, "")
    assert err == "sophia : --config-dir : chemin non UTF-8\n"
    assert "\udcff" not in err and "\\xff" not in err
    assert faux_moteur["exec"] == []


@pytest.mark.parametrize(
    "chemin",
    ["", "relatif", "{outils}:relatif", ":{outils}"],
    ids=["vide", "relatif", "entree-relative", "entree-vide"],
)
def test_un_path_relatif_ou_absent_est_refuse_sans_citer_le_path(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, chemin
):
    monkeypatch.setenv("PATH", chemin.format(outils=monde.outils))
    assert main(arguments(monde)) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "sophia : PATH absent ou a entree relative\n"
    assert "relatif" not in err and str(monde.outils) not in err
    assert faux_moteur["exec"] == []


def test_un_path_sans_claude_est_refuse_sans_citer_le_path(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    vide = monde.racine / "vide-PATH-MARQUE"
    vide.mkdir()
    monkeypatch.setenv("PATH", str(vide))
    assert main(arguments(monde)) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "sophia : claude introuvable dans le PATH\n"
    assert "MARQUE" not in err and str(vide) not in err
    assert faux_moteur["exec"] == []


def test_un_path_absent_de_l_environnement_est_refuse(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    monkeypatch.delenv("PATH")
    assert main(arguments(monde)) == 1
    out, err = capsys.readouterr()
    assert (out, err) == ("", "sophia : PATH absent ou a entree relative\n")


def test_v0_3e2f_h2_temoin_des_valeurs_accentuees_valides_sont_acceptees(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    """Le refus vise l'octet invalide, pas le non-ASCII : config dir, HOME,
    LC_*, PATH et moteur accentues, tous de l'UTF-8 valide, arrivent a l'exec. TMPDIR,
    elle, n'est jamais transmise (M-b2b, R3) : meme invalide, elle ne refuse rien."""
    config = monde.srv / "confé"
    monde.poser_confiance(config)
    outils = monde.racine / "outilsé"
    _moteur_dans(outils)
    monkeypatch.setenv("PATH", str(outils))
    monkeypatch.setenv("HOME", "/home/usagé")
    monkeypatch.setenv("TMPDIR", "/tmp/tmp\udcff")
    # Locale accentuee VALIDE (jeu UTF-8) sur une variable que la frontiere ne juge
    # pas comme categorie de locale : seul son encodage compte ici.
    monkeypatch.setenv("LC_TERMINAL", "fr_BE.é")
    with pytest.raises(Exec):
        main(arguments(monde, **{"--config-dir": str(config)}))
    assert capsys.readouterr().err == ""
    ((_, _, env),) = faux_moteur["exec"]
    assert env["CLAUDE_CONFIG_DIR"] == str(config)
    assert (env["HOME"], env["LC_TERMINAL"]) == ("/home/usagé", "fr_BE.é")
    assert "TMPDIR" not in env


# Filets, par appel direct de `_exiger_transmis_utf8` (inatteignables par `main` tant
# que les gardes par option tiennent).

_MAUVAIS = "x\udcff"


def _profil(relatif="a.md", contenu="c"):
    return ProfilRendu(fichiers_execution={relatif: contenu}, settings_utilisateur="{}")


def _frontiere(**remplace):
    args = {
        "repertoire": Path("/srv/run"),
        "commande": ("/usr/bin/claude",),
        "environnement": {"PATH": "/usr/bin"},
        "profils": (("profil sophia", _profil()), ("profil lecteur", _profil())),
        "settings": "{}",
    }
    args.update(remplace)
    lanceur._exiger_transmis_utf8(**args)


def test_v0_3e2f_frontiere_directe_temoin_tout_valide_ne_leve_rien():
    _frontiere(
        repertoire=Path("/srv/rué"),
        commande=("/usr/bin/clâude",),
        environnement={"PATH": "/usr/bin", "CLAUDE_CONFIG_DIR": "/c/é", "LC_é": "é"},
        profils=(("profil sophia", _profil("é.md", "é")),),
        settings='{"é": 1}',
    )


FILETS = {
    "repertoire": (
        {"repertoire": Path("/srv/run" + _MAUVAIS)},
        "--repertoire-execution : chemin non UTF-8",
    ),
    "config_dir": (
        {"environnement": {"CLAUDE_CONFIG_DIR": "/c" + _MAUVAIS}},
        "--config-dir : chemin non UTF-8",
    ),
    "valeur": (
        {"environnement": {"PATH": "/usr/bin", "HOME": "/h" + _MAUVAIS}},
        "environnement HOME : non UTF-8",
    ),
    "nom": (
        {"environnement": {"PATH": "/usr/bin", "LC_" + _MAUVAIS: "ok"}},
        "environnement : nom non UTF-8",
    ),
    "moteur": ({"commande": ("/m" + _MAUVAIS,)}, "moteur : chemin non UTF-8"),
    "argument": (
        {"commande": ("/usr/bin/claude", "--" + _MAUVAIS)},
        "argument du moteur : chemin non UTF-8",
    ),
    "profil_sophia_chemin": (
        {"profils": (("profil sophia", _profil("a" + _MAUVAIS)),)},
        "profil sophia : non UTF-8",
    ),
    "profil_sophia_contenu": (
        {"profils": (("profil sophia", _profil(contenu="c" + _MAUVAIS)),)},
        "profil sophia : non UTF-8",
    ),
    "profil_lecteur_chemin": (
        {"profils": (("profil lecteur", _profil("a" + _MAUVAIS)),)},
        "profil lecteur : non UTF-8",
    ),
    "profil_lecteur_contenu": (
        {"profils": (("profil lecteur", _profil(contenu="c" + _MAUVAIS)),)},
        "profil lecteur : non UTF-8",
    ),
    "settings": ({"settings": "{" + _MAUVAIS + "}"}, "settings.json : non UTF-8"),
}


@pytest.mark.parametrize("cas", FILETS)
def test_v0_3e2f_frontiere_directe_message_exact_sans_la_valeur(cas):
    remplace, attendu = FILETS[cas]
    with pytest.raises(LancementRefuse) as info:
        _frontiere(**remplace)
    assert str(info.value) == attendu
    assert "udcff" not in str(info.value)


def test_v0_3e2f_frontiere_directe_le_second_profil_est_atteint_si_le_premier_est_bon():
    with pytest.raises(LancementRefuse) as info:
        _frontiere(
            profils=(
                ("profil sophia", _profil()),
                ("profil lecteur", _profil(contenu=_MAUVAIS)),
            )
        )
    assert str(info.value) == "profil lecteur : non UTF-8"


@pytest.mark.parametrize(
    "remplace,attendu",
    [
        # Repertoire d'abord, avant tout le reste.
        (
            {
                "repertoire": Path("/r" + _MAUVAIS),
                "environnement": {"HOME": _MAUVAIS},
                "commande": (_MAUVAIS,),
            },
            "--repertoire-execution : chemin non UTF-8",
        ),
        # CLAUDE_CONFIG_DIR avant les autres variables, meme insere en dernier.
        (
            {"environnement": {"HOME": _MAUVAIS, "CLAUDE_CONFIG_DIR": _MAUVAIS}},
            "--config-dir : chemin non UTF-8",
        ),
        # Les autres variables dans l'ordre d'insertion ; nom puis valeur.
        (
            {"environnement": {"HOME": _MAUVAIS, "LC_" + _MAUVAIS: "x"}},
            "environnement HOME : non UTF-8",
        ),
        (
            {"environnement": {"LC_" + _MAUVAIS: _MAUVAIS, "HOME": _MAUVAIS}},
            "environnement : nom non UTF-8",
        ),
        # Environnement avant commande, commande avant profils, profils avant settings.
        (
            {"environnement": {"HOME": _MAUVAIS}, "commande": (_MAUVAIS,)},
            "environnement HOME : non UTF-8",
        ),
        (
            {
                "commande": (_MAUVAIS,),
                "profils": (("profil sophia", _profil(contenu=_MAUVAIS)),),
            },
            "moteur : chemin non UTF-8",
        ),
        (
            {
                "profils": (("profil sophia", _profil(contenu=_MAUVAIS)),),
                "settings": _MAUVAIS,
            },
            "profil sophia : non UTF-8",
        ),
    ],
    ids=[
        "repertoire",
        "config_avant_autres",
        "ordre_insertion",
        "nom_avant_valeur_suivante",
        "env_avant_commande",
        "commande_avant_profils",
        "profils_avant_settings",
    ],
)
def test_v0_3e2f_frontiere_directe_priorites(remplace, attendu):
    with pytest.raises(LancementRefuse) as info:
        _frontiere(**remplace)
    assert str(info.value) == attendu


# --- SF2 (lot Residus, contrat R-b) : le refus d'encodage porte un detail ferme ------
# `EncodageRefuse(LancementRefuse)`, `.detail` dans `DetailEncodage`, `str()` inchange
# et sans la valeur. Le Lecteur et le resumeur ne lisent que ce detail.

DE = lanceur.DetailEncodage

DETAIL_DES_FILETS = {
    "repertoire": DE.REPERTOIRE,
    "config_dir": DE.CONFIG_DIR,
    "valeur": DE.VALEUR,
    "nom": DE.NOM,
    "moteur": DE.MOTEUR,
    "argument": DE.ARGUMENT,
    "profil_sophia_chemin": DE.PROFIL,
    "profil_sophia_contenu": DE.PROFIL,
    "profil_lecteur_chemin": DE.PROFIL,
    "profil_lecteur_contenu": DE.PROFIL,
    "settings": DE.SETTINGS,
}


def test_sf2_detail_encodage_est_l_ensemble_ferme_du_contrat():
    assert {d.value for d in DE} == {
        "chemin",
        "repertoire",
        "config_dir",
        "nom",
        "valeur",
        "locale",
        "moteur",
        "argument",
        "interpreteur",
        "profil",
        "settings",
    }
    assert issubclass(lanceur.EncodageRefuse, LancementRefuse)


def test_sf2_chaque_filet_a_son_detail():
    assert set(DETAIL_DES_FILETS) == set(FILETS)


@pytest.mark.parametrize("cas", FILETS)
def test_sf2_frontiere_directe_rend_le_detail_du_cas_message_inchange(cas):
    remplace, attendu = FILETS[cas]
    with pytest.raises(lanceur.EncodageRefuse) as info:
        _frontiere(**remplace)
    assert info.value.detail is DETAIL_DES_FILETS[cas]
    assert str(info.value) == attendu
    assert "\udcff" not in str(info.value) and "udcff" not in str(info.value)


@pytest.mark.parametrize(
    "nom", ["LANG", "LC_ALL", "LC_CTYPE", "LC_TIME", "LC_MESSAGES", "LC_IDENTIFICATION"]
)
def test_sf2_frontiere_directe_locale_non_utf8_est_detail_locale(nom):
    with pytest.raises(lanceur.EncodageRefuse) as info:
        _frontiere(environnement={"PATH": "/usr/bin", nom: "fr_BE.ISO-8859-1"})
    assert info.value.detail is DE.LOCALE
    assert str(info.value) == f"environnement {nom} : locale non UTF-8"
    assert "8859" not in str(info.value)


@pytest.mark.parametrize(
    ("remplace", "attendu"),
    [
        (
            {
                "repertoire": Path("/r" + _MAUVAIS),
                "environnement": {"CLAUDE_CONFIG_DIR": _MAUVAIS},
                "commande": (_MAUVAIS,),
            },
            DE.REPERTOIRE,
        ),
        (
            {"environnement": {"LC_" + _MAUVAIS: "x", "CLAUDE_CONFIG_DIR": _MAUVAIS}},
            DE.CONFIG_DIR,
        ),
        ({"environnement": {"LC_" + _MAUVAIS: _MAUVAIS}}, DE.NOM),
        ({"environnement": {"LC_TIME": "fr_BE" + _MAUVAIS}}, DE.VALEUR),
        (
            {"environnement": {"LC_TIME": "fr_BE"}, "commande": (_MAUVAIS,)},
            DE.LOCALE,
        ),
        ({"commande": (_MAUVAIS, _MAUVAIS)}, DE.MOTEUR),
        (
            {
                "commande": ("/usr/bin/claude", _MAUVAIS),
                "profils": (("profil sophia", _profil(contenu=_MAUVAIS)),),
            },
            DE.ARGUMENT,
        ),
        (
            {
                "profils": (("profil sophia", _profil(contenu=_MAUVAIS)),),
                "settings": _MAUVAIS,
            },
            DE.PROFIL,
        ),
    ],
    ids=[
        "repertoire-d-abord",
        "config-dir-avant-les-autres",
        "nom-avant-valeur",
        "valeur-avant-locale",
        "environnement-avant-commande",
        "moteur-avant-argument",
        "commande-avant-profils",
        "profils-avant-settings",
    ],
)
def test_sf2_frontiere_directe_le_premier_element_refuse_decide_le_detail(
    remplace, attendu
):
    with pytest.raises(lanceur.EncodageRefuse) as info:
        _frontiere(**remplace)
    assert info.value.detail is attendu


def test_sf2_exiger_encodable_est_detail_chemin(tmp_path):
    with pytest.raises(lanceur.EncodageRefuse) as info:
        lanceur._exiger_encodable([("--journal", tmp_path / ("j" + _MAUVAIS))])
    assert info.value.detail is DE.CHEMIN
    assert str(info.value) == "--journal : chemin non UTF-8"


def test_sf2_sonder_memoire_non_utf8_est_detail_chemin(tmp_path):
    with pytest.raises(lanceur.EncodageRefuse) as info:
        lanceur.sonder_memoire(tmp_path / ("m" + _MAUVAIS), interdits=())
    assert info.value.detail is DE.CHEMIN
    assert str(tmp_path) not in str(info.value)


# Voisin `commande_crochet` (contrat R-b1) : aucun refus ne cite le chemin.


@pytest.mark.parametrize("executable", ["", None])
def test_r_b1_commande_crochet_sans_interpreteur_dit_introuvable(
    monkeypatch, executable
):
    monkeypatch.setattr(sys, "executable", executable)
    with pytest.raises(LancementRefuse) as info:
        commande_crochet()
    assert str(info.value) == "interpreteur : introuvable"


@pytest.mark.parametrize(
    "executable", ["python3", "bin/python", "./python", "venv-secret/bin/py"]
)
def test_r_b1_commande_crochet_relatif_dit_chemin_absolu_attendu_sans_le_chemin(
    monkeypatch, executable
):
    monkeypatch.setattr(sys, "executable", executable)
    with pytest.raises(LancementRefuse) as info:
        commande_crochet()
    assert str(info.value) == "interpreteur : chemin absolu attendu"
    assert executable not in str(info.value) and executable not in repr(info.value)


def test_r_b1_commande_crochet_non_utf8_est_detail_interpreteur(monkeypatch):
    monkeypatch.setattr(sys, "executable", "/usr/bin/py" + _MAUVAIS)
    with pytest.raises(lanceur.EncodageRefuse) as info:
        commande_crochet()
    assert info.value.detail is DE.INTERPRETEUR
    assert str(info.value) == "interpreteur : chemin non UTF-8"


def test_r_b1_commande_crochet_dollar_inchange(monkeypatch):
    monkeypatch.setattr(sys, "executable", "/opt/$HOME/bin/python")
    with pytest.raises(LancementRefuse) as info:
        commande_crochet()
    assert str(info.value) == "interpreteur : `$` interdit dans le chemin"


# H2-2 : `rouvrir_flux_standard` dans un VRAI processus enfant dont 0/1/2 sont fermes
# avant que l'interpreteur ne demarre (redirections du shell, sans `preexec_fn`).

ENFANT_FLUX = """
import json, os, sys
from sophia.lanceur import rouvrir_flux_standard

def etat(fd):
    try:
        s = os.fstat(fd)
    except OSError:
        return None
    return [s.st_dev, s.st_ino]

avant = [etat(i) for i in range(3)]
rouvrir_flux_standard()
flux = (sys.stdin, sys.stdout, sys.stderr)
ecriture = []
for i in (1, 2):
    if avant[i] is None:
        flux[i].write("perdu")
        flux[i].flush()
        ecriture.append(i)
resultat = {
    "avant": avant,
    "apres": [etat(i) for i in range(3)],
    "liens": [os.readlink(f"/proc/self/fd/{i}") for i in range(3)],
    "heritables": [os.get_inheritable(i) for i in range(3)],
    "flux": [f is not None for f in flux],
    "ecrit": ecriture,
}
with open(sys.argv[1], "w") as sortie:
    json.dump(resultat, sortie)
"""

_FERMETURE = {0: "0<&-", 1: "1>&-", 2: "2>&-"}


def _lancer_flux_ferme(fermes, argv_python, *, extra_env=None, timeout=120):
    """`argv_python` sous `sh` qui ferme les descripteurs `fermes` avant l'`exec`."""
    redirections = " ".join(_FERMETURE[i] for i in fermes)
    return subprocess.run(
        [
            shutil.which("sh") or "/bin/sh",
            "-c",
            f'exec "$@" {redirections}',
            "sh",
            sys.executable,
            *argv_python,
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=extra_env,
    )


@pytest.mark.parametrize(
    "fermes",
    [(0,), (1,), (2,), (0, 1), (0, 2), (1, 2), (0, 1, 2)],
    ids=["0", "1", "2", "01", "02", "12", "012"],
)
def test_v0_3e2f_h2_2_les_flux_fermes_sont_rouverts_sur_dev_null_heritables(
    tmp_path, fermes
):
    sortie = tmp_path / "flux.json"
    fini = _lancer_flux_ferme(fermes, ["-c", ENFANT_FLUX, str(sortie)])
    assert fini.returncode == 0, fini.stderr
    r = json.loads(sortie.read_text())
    for i in range(3):
        if i in fermes:
            # Garde-fou : le descripteur etait vraiment ferme au depart.
            assert r["avant"][i] is None
            assert r["liens"][i] == "/dev/null"
            assert r["heritables"][i] is True
        else:
            # Un descripteur ouvert n'est pas touche.
            assert r["apres"][i] == r["avant"][i] is not None
        assert r["flux"][i] is True
    assert r["ecrit"] == [i for i in (1, 2) if i in fermes]
    # Rien de ce qui a ete ecrit sur un flux rouvert n'a atteint le tube de stdout.
    assert fini.stdout == ""


# Un lancement reel (`main` dans l'enfant, moteur ecrit par le banc) : stderr ferme au
# demarrage. Le moteur liste ses descripteurs dans un fichier.
INVENTAIRE_LIENS = """
import json, os, sys
liens = {}
for nom in os.listdir("/proc/self/fd"):
    try:
        liens[nom] = os.readlink(f"/proc/self/fd/{nom}")
    except OSError:
        pass
with open(sys.argv[1], "w") as sortie:
    json.dump(liens, sortie)
"""

ENFANT_MAIN = (
    PROTECTION_FACTICE
    + """
import json, os, sys
from pathlib import Path
from sophia import lanceur

donnees = json.loads(sys.argv[1])
reel_lstat = os.lstat
racine = Path(donnees["racine"])
marqueurs = set(donnees["marqueurs"])

def lstat(chemin, *a, **k):
    p = Path(os.fspath(chemin))
    if p.name in marqueurs and p.parent in racine.parents:
        raise FileNotFoundError(2, "masque par le banc", os.fspath(chemin))
    return reel_lstat(chemin, *a, **k)

os.lstat = lstat
lanceur._depot = lambda: Path(donnees["depot"])
lanceur._home = lambda: Path(donnees["home"])
lire = lanceur.lire_valeurs_et_style
reel_euid = os.geteuid

def lire_autre(chemin):
    os.geteuid = lambda: reel_euid() + 1
    try:
        return lire(chemin)
    finally:
        os.geteuid = reel_euid

lanceur.lire_valeurs_et_style = lire_autre
code = lanceur.main(donnees["argv"])
with open(donnees["code"], "w") as sortie:
    sortie.write(str(code))
sys.exit(code)
"""
)


def _lancer_main_stderr_ferme(monde, tmp_path, argv, moteur_dir):
    donnees = {
        "argv": argv,
        "racine": str(monde.racine),
        "marqueurs": sorted(TOUS_MARQUEURS),
        "depot": str(monde.depot),
        "home": str(monde.home),
        "code": str(tmp_path / "code.txt"),
    }
    # Locale fixee : ni LC_* ni LANG de la machine de test ne decide du refus.
    env = {**os.environ, "PATH": str(moteur_dir), "LANG": "C.UTF-8"}
    for nom in [n for n in env if n.startswith("LC_")]:
        del env[nom]
    return _lancer_flux_ferme(
        (2,), ["-c", ENFANT_MAIN, json.dumps(donnees)], extra_env=env
    )


def test_v0_3e2f_h2_2_lancement_reussi_stderr_ferme_le_moteur_recoit_dev_null_pas_le_verrou(
    monde, tmp_path
):
    monde.poser_confiance()
    inventaire = tmp_path / "inventaire_liens.py"
    inventaire.write_text(INVENTAIRE_LIENS)
    liens = tmp_path / "liens.json"
    outils = monde.racine / "outils_liens"
    outils.mkdir()
    moteur = outils / "claude"
    moteur.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "{VERSION_VALIDE}"; '
        f"exit 0; fi\nexec {sys.executable} {inventaire} {liens}\n"
    )
    moteur.chmod(0o755)
    fini = _lancer_main_stderr_ferme(monde, tmp_path, arguments(monde), outils)
    assert (fini.returncode, fini.stdout) == (0, "")
    recus = json.loads(liens.read_text())
    verrou = os.path.realpath(monde.execution / VERROU)
    # Le descripteur 2 du moteur est /dev/null ; le verrou est tenu, sur un autre.
    assert recus["2"] == "/dev/null"
    assert [n for n, lien in recus.items() if lien == verrou] != []
    assert recus["2"] != verrou


def test_v0_3e2f_h2_2_refus_stderr_ferme_rien_sur_stdout(monde, tmp_path):
    monde.poser_confiance()
    outils = monde.racine / "outils_refus"
    _moteur_dans(outils)
    absente = lieu_memoire(monde) / NOM_MEMOIRE
    avant = monde.arbre(monde.racine)
    fini = _lancer_main_stderr_ferme(
        monde, tmp_path, arguments(monde, **{"--memoire": str(absente)}), outils
    )
    # Avant le correctif, `print(file=None)` ecrivait le refus sur stdout.
    assert fini.stdout == ""
    assert fini.returncode == 1
    assert (tmp_path / "code.txt").read_text() == "1"
    assert monde.arbre(monde.racine) == avant


# H2-3 : sonde, sans lecture -> memoire_panne (0600/0400 -> memoire, deja couvert).


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits du repertoire")
@pytest.mark.parametrize("mode", [0o300, 0o000], ids=["0300", "0000"])
@pytest.mark.parametrize("contenu", ["vide", "souvenir"])
def test_v0_3e2f_h2_3_memoire_sans_lecture_est_memoire_panne_eacces(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, mode, contenu
):
    m = memoire_privee(monde)
    if contenu == "souvenir":
        poser_valide(m, 1)
    m.chmod(mode)
    try:
        exiger_refus_memoire(
            monde, faux_moteur, capsys, monkeypatch, m, "memoire_panne EACCES"
        )
    finally:
        m.chmod(0o700)


# ---------------------------------------------------------------------------
# V0-3e2 passe hostile 3 : H3-1 (encodage des fichiers et locale transmise) et H3-2
# (repertoire courant different du repertoire controle). Contrat : registre
# « Correctifs passe hostile 3 V0-3e2 ». Les enfants fixent leur locale ; aucun ne
# lance le vrai `claude`.
# ---------------------------------------------------------------------------

# `ENFANT_MAIN`, mais l'argv de `main` est celui de l'enfant, en octets, tel quel :
# un chemin a octet invalide arrive sans passer par du JSON.
ENFANT_ARGV = ENFANT_MAIN.replace('donnees["argv"]', "sys.argv[2:]")
MSG_ENCODAGE = b"sophia : encodage des fichiers non UTF-8 (locale)\n"


def _locale_presente(nom: str) -> bool:
    sortie = subprocess.run(
        ["locale", "-a"], capture_output=True, text=True, check=False, timeout=30
    )
    return nom in sortie.stdout.split()


def _enfant_main_reel(monde, tmp_path, argv, moteur_dir, env_extra):
    """`main` reel dans un enfant, argv en octets, environnement du monde (LANG=C)
    plus `env_extra`. Retourne le `CompletedProcess` (octets)."""
    donnees = {
        "racine": str(monde.racine),
        "marqueurs": sorted(TOUS_MARQUEURS),
        "depot": str(monde.depot),
        "home": str(monde.home),
        "code": str(tmp_path / "code.txt"),
    }
    env = {**monde.base, "PATH": str(moteur_dir), **env_extra}
    return subprocess.run(
        [sys.executable, "-c", ENFANT_ARGV, json.dumps(donnees), *argv],
        env=env,
        capture_output=True,
        check=False,
        timeout=120,
    )


_ENVIRONNEMENTS_NON_UTF8 = [
    pytest.param({"LC_ALL": "fr_BE.iso88591"}, id="iso88591"),
    pytest.param(
        {"LC_ALL": "fr_BE.iso88591", "PYTHONUTF8": "0"}, id="iso88591-pythonutf8-0"
    ),
    pytest.param(
        {"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"},
        id="C-sans-mode-utf8-ni-coercition",
    ),
]


def _exiger_locale_machine(env_extra):
    if env_extra.get("LC_ALL") == "fr_BE.iso88591" and not _locale_presente(
        "fr_BE.iso88591"
    ):
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")


@pytest.mark.parametrize("env_extra", _ENVIRONNEMENTS_NON_UTF8)
@pytest.mark.parametrize("option", [None, "--help"], ids=["argv-normal", "help"])
def test_v0_3e2l_h3_1_encodage_des_fichiers_non_utf8_est_refuse_avant_tout(
    monde, tmp_path, env_extra, option
):
    """Sous un encodage de fichiers non UTF-8, le controle porte sur la `str`, pas
    sur les octets : refus en tete de `main` (avant argparse, donc meme `--help`),
    code 1, aucun verrou, arbre inchange."""
    _exiger_locale_machine(env_extra)
    monde.poser_confiance()
    outils = monde.racine / "outils_l"
    _moteur_dans(outils)
    argv = [option] if option else [os.fsencode(a) for a in arguments(monde)]
    avant = monde.arbre(monde.racine)
    fini = _enfant_main_reel(monde, tmp_path, argv, outils, env_extra)
    assert (fini.returncode, fini.stdout, fini.stderr) == (1, b"", MSG_ENCODAGE)
    assert (tmp_path / "code.txt").read_text() == "1"
    assert not list(monde.racine.rglob(VERROU))
    assert monde.arbre(monde.racine) == avant


@pytest.mark.skipif(
    sys.getfilesystemencoding() != "utf-8",
    reason="le banc pose un nom a octet invalide",
)
@pytest.mark.parametrize(
    "locale,attendu",
    [
        ("fr_BE.iso88591", MSG_ENCODAGE),
        ("C.UTF-8", b"sophia : --config-dir : chemin non UTF-8\n"),
    ],
    ids=["latin1-regression-h3", "utf8-temoin"],
)
def test_v0_3e2l_h3_1_la_repro_config_dir_xff_ne_va_plus_jusqu_a_l_exec(
    monde, tmp_path, locale, attendu
):
    """Regression de la passe 3 : `--config-dir conf\\xff`, confiance posee. Sous
    latin-1 elle allait jusqu'a l'exec (code 0, verrou pris, profil ecrit dans
    `conf\\xff`) ; sous UTF-8 elle est refusee par la frontiere. Dans les deux cas :
    code 1, aucun verrou, aucun profil, arbre inchange, jamais la valeur."""
    if locale == "fr_BE.iso88591" and not _locale_presente(locale):
        pytest.skip("locale fr_BE.iso88591 absente de la machine (`locale -a`)")
    config = monde.srv / "conf\udcff"
    monde.poser_confiance(config)
    outils = monde.racine / "outils_l"
    _moteur_dans(outils)
    argv = [os.fsencode(a) for a in arguments(monde, **{"--config-dir": str(config)})]
    avant = monde.arbre(monde.racine)
    fini = _enfant_main_reel(monde, tmp_path, argv, outils, {"LC_ALL": locale})
    assert (fini.returncode, fini.stdout, fini.stderr) == (1, b"", attendu)
    assert b"conf\xff" not in fini.stderr and b"udcff" not in fini.stderr
    assert not list(monde.racine.rglob(VERROU))
    assert not (config / "settings.json").exists()
    assert monde.arbre(monde.racine) == avant


# H3-1, locale transmise au moteur : LANG et chaque categorie LC_* sont jugees.

_NOMS_DE_LOCALE = [
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "LC_NUMERIC",
    "LC_TIME",
    "LC_COLLATE",
    "LC_MONETARY",
    "LC_MESSAGES",
    "LC_PAPER",
    "LC_NAME",
    "LC_ADDRESS",
    "LC_TELEPHONE",
    "LC_MEASUREMENT",
    "LC_IDENTIFICATION",
]


def _seule_locale(monkeypatch, nom, valeur):
    """L'environnement du processus ne porte, comme locale, que `nom=valeur`."""
    for autre in [n for n in os.environ if n == "LANG" or n.startswith("LC_")]:
        monkeypatch.delenv(autre)
    monkeypatch.setenv(nom, valeur)


@pytest.mark.parametrize("valeur", ["fr_BE", "fr_BE@euro", "fr_BE.ISO-8859-1"])
@pytest.mark.parametrize("nom", _NOMS_DE_LOCALE)
def test_v0_3e2l_h3_1_une_locale_transmise_non_utf8_est_refusee_par_son_nom(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, nom, valeur
):
    _seule_locale(monkeypatch, nom, valeur)
    _refus_sans_trace(
        monde,
        faux_moteur,
        capsys,
        arguments(monde),
        f"environnement {nom} : locale non UTF-8",
        valeur,
    )


@pytest.mark.parametrize(
    "valeur", ["", "C", "POSIX", "fr_BE.UTF-8", "fr_BE.utf8", "x.UTF-8@euro"]
)
@pytest.mark.parametrize("nom", _NOMS_DE_LOCALE)
def test_v0_3e2l_h3_1_une_locale_transmise_utf8_ou_neutre_est_acceptee(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, nom, valeur
):
    _seule_locale(monkeypatch, nom, valeur)
    with pytest.raises(Exec):
        main(arguments(monde))
    assert capsys.readouterr().err == ""
    ((_, _, env),) = faux_moteur["exec"]
    if valeur:
        assert env[nom] == valeur


@pytest.mark.parametrize("valeur", ["iTerm2", "fr_BE.iso88591"])
def test_v0_3e2l_h3_1_lc_terminal_n_est_pas_une_categorie_de_locale(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch, valeur
):
    """iTerm2 envoie `LC_TERMINAL` par ssh : le juger bloquerait ces lancements."""
    _seule_locale(monkeypatch, "LC_TERMINAL", valeur)
    with pytest.raises(Exec):
        main(arguments(monde))
    assert capsys.readouterr().err == ""
    ((_, _, env),) = faux_moteur["exec"]
    assert env["LC_TERMINAL"] == valeur


# H3-2 : le repertoire courant du moteur est celui que la frontiere a controle.

MSG_DEPLACE = "repertoire d'execution deplace : "


def test_v0_3e2l_h3_2_un_ancetre_renomme_pendant_version_est_refuse_en_banc_reel(
    monde, tmp_path
):
    """La repro de la passe 3 : pendant `--version` (sous verrou, apres la
    revalidation), `srv` devient `srv\\xff` et `srv` un lien vers lui. Vrai `fchdir`,
    en enfant : le `getcwd` du moteur serait non UTF-8. Refus code 1, chemin resolu
    controle cite (jamais le `getcwd`), aucun exec, verrou relache."""
    monde.poser_confiance()
    sortie = tmp_path / "sortie"
    sortie.mkdir()
    outils = monde.racine / "outils_l"
    outils.mkdir()
    srv = monde.srv
    moteur = outils / "claude"
    moteur.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then '
        f'/usr/bin/mv {srv} {srv}$(printf "\\377"); '
        f'/usr/bin/ln -s {srv.name}$(printf "\\377") {srv}; '
        f'echo "{VERSION_VALIDE}"; exit 0; fi\n'
        f"/usr/bin/readlink /proc/$$/cwd > {sortie}/cwd\nexit 0\n"
    )
    moteur.chmod(0o755)
    argv = [os.fsencode(a) for a in arguments(monde)]
    fini = _enfant_main_reel(monde, tmp_path, argv, outils, {"LC_ALL": "C.UTF-8"})
    assert fini.returncode == 1, fini.stderr
    assert fini.stdout == b""
    assert fini.stderr == f"sophia : {MSG_DEPLACE}{monde.execution}\n".encode()
    assert b"\xff" not in fini.stderr
    assert not (sortie / "cwd").exists()  # le moteur n'a jamais ete execute
    assert (tmp_path / "code.txt").read_text() == "1"
    # Le renommage a bien eu lieu (garde-fou du banc), et le verrou est libre.
    assert os.path.islink(srv)
    descripteur = os.open(monde.execution / VERROU, os.O_RDWR)
    try:
        fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(descripteur)


def _getcwdb_en_panne(*_):
    raise FileNotFoundError(errno.ENOENT, "repertoire supprime")


@pytest.mark.parametrize(
    "faux_courant",
    [
        pytest.param(lambda: b"/ailleurs/run", id="autre-chemin"),
        pytest.param(lambda: b"/srv/ancetre-\xff/run", id="chemin-non-utf8"),
        pytest.param(_getcwdb_en_panne, id="getcwdb-enoent"),
    ],
)
def test_v0_3e2l_h3_2_un_getcwd_different_du_repertoire_controle_refuse_sans_rien_laisser(
    monde, faux_moteur, monkeypatch, faux_courant
):
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    monkeypatch.setattr(os, "getcwdb", faux_courant)
    with pytest.raises(RepertoireRemplace) as info:
        executer(lancement)
    monkeypatch.undo()
    # Le chemin cite est le chemin resolu controle, jamais la valeur de `getcwd`.
    assert str(info.value) == f"{MSG_DEPLACE}{monde.execution}"
    assert faux_moteur["exec"] == []
    assert len(faux_moteur["fchdir"]) == 1
    assert fds_ouverts() == ouverts  # ancre et verrou fermes
    descripteur = os.open(monde.execution / VERROU, os.O_RDWR)
    try:
        fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)  # verrou relache
    finally:
        os.close(descripteur)


def test_v0_3e2l_h3_2_temoin_un_getcwd_conforme_mene_a_l_exec(monde, faux_moteur):
    lancement = monde.preparer()
    with pytest.raises(Exec):
        executer(lancement)
    assert len(faux_moteur["exec"]) == 1


# --- _ecrire_settings : le descripteur de mkstemp n'est jamais fuite ---------------


def _instrumenter_mkstemp(monkeypatch):
    """Memorise les descripteurs rendus par mkstemp, pour les sonder apres coup."""
    rendus: list[int] = []
    vrai = lanceur.tempfile.mkstemp

    def mkstemp(*args, **kwargs):
        descripteur, chemin = vrai(*args, **kwargs)
        rendus.append(descripteur)
        return descripteur, chemin

    monkeypatch.setattr(lanceur.tempfile, "mkstemp", mkstemp)
    return rendus


def _exiger_ferme(descripteur: int) -> None:
    with pytest.raises(OSError) as info:
        os.fstat(descripteur)
    assert info.value.errno == errno.EBADF


def _exiger_rien_laisse(rendus, repertoire: Path, cible: Path, avant: set[str]):
    assert len(rendus) == 1
    _exiger_ferme(rendus[0])
    assert fds_ouverts() == avant
    assert list(repertoire.glob(".settings-*")) == []
    assert not cible.exists()


def _instrumenter_close(monkeypatch, rendus, *, en_panne=False):
    """Journalise les `os.close` sur un descripteur de mkstemp : (numero, ouvert a l'appel).

    Un close sur un numero deja ferme est la double fermeture : le numero pourrait
    appartenir a quelqu'un d'autre.
    """
    appels: list[tuple[int, bool]] = []
    vrai_close = os.close

    def close(descripteur):
        if descripteur in rendus:
            try:
                os.fstat(descripteur)
                ouvert = True
            except OSError:
                ouvert = False
            appels.append((descripteur, ouvert))
            if en_panne:
                if ouvert:
                    vrai_close(descripteur)  # ne pas fuiter dans le banc lui-meme
                raise OSError(errno.EIO, "close")
        vrai_close(descripteur)

    monkeypatch.setattr(lanceur.os, "close", close)
    return appels


def _exiger_une_fermeture(rendus, appels) -> None:
    assert len(rendus) == 1
    assert appels == [(rendus[0], True)]


def _exiger_au_plus_une_fermeture(rendus, appels) -> None:
    """Le contrat, pas le moyen : jamais de close sur un numero deja ferme, au plus un
    close de notre part ; que le descripteur soit ferme a la fin se juge a part."""
    assert len(rendus) == 1
    assert [d for d, ouvert in appels if not ouvert] == []
    assert len(appels) <= 1


@pytest.mark.parametrize(
    "fermeture_en_panne", [False, True], ids=["close_ok", "close_EIO"]
)
@pytest.mark.parametrize(
    "origine",
    [OSError(errno.EIO, "open"), ValueError("autre"), KeyboardInterrupt()],
    ids=["OSError", "ValueError", "KeyboardInterrupt"],
)
def test_ecrire_settings_ouverture_en_echec_ferme_une_fois_et_laisse_l_origine(
    tmp_path, monkeypatch, origine, fermeture_en_panne
):
    cible = tmp_path / "settings.json"
    rendus = _instrumenter_mkstemp(monkeypatch)
    appels = _instrumenter_close(monkeypatch, rendus, en_panne=fermeture_en_panne)

    def ouvrir(*args, **kwargs):
        raise origine

    # Les deux noms : le banc exige le contrat, pas le moyen d'ouvrir.
    monkeypatch.setattr(lanceur, "open", ouvrir, raising=False)
    monkeypatch.setattr(lanceur.os, "fdopen", ouvrir)
    gc.collect()
    avant = fds_ouverts()
    with pytest.raises(BaseException) as info:
        lanceur._ecrire_settings(cible, "{}")
    assert info.value is origine
    monkeypatch.undo()
    _exiger_une_fermeture(rendus, appels)
    _exiger_rien_laisse(rendus, tmp_path, cible, avant)


@pytest.mark.parametrize(
    "fermeture_en_panne", [False, True], ids=["close_ok", "close_EIO"]
)
def test_ecrire_settings_echec_tardif_de_l_ouverture_ne_ferme_pas_deux_fois(
    tmp_path, monkeypatch, fermeture_en_panne
):
    """Le FileIO est cree puis la construction echoue (codec inconnu, reel) : l'objet
    ferme alors le descripteur de lui-meme s'il en a la propriete ; un second
    `os.close` toucherait un numero peut-etre reutilise."""
    cible = tmp_path / "settings.json"
    rendus = _instrumenter_mkstemp(monkeypatch)
    appels = _instrumenter_close(monkeypatch, rendus, en_panne=fermeture_en_panne)
    vrai_open = open

    def ouvrir_codec_inconnu(*args, **kwargs):
        kwargs["encoding"] = "codec-inconnu-sophia"
        return vrai_open(*args, **kwargs)

    monkeypatch.setattr(lanceur, "open", ouvrir_codec_inconnu, raising=False)
    monkeypatch.setattr(lanceur.os, "fdopen", ouvrir_codec_inconnu)
    gc.collect()
    avant = fds_ouverts()
    with pytest.raises(LookupError):
        lanceur._ecrire_settings(cible, "{}")
    monkeypatch.undo()
    # Ferme par l'objet ou par nous, mais jamais deux fois sur un numero ouvert.
    assert [d for d, ouvert in appels if not ouvert] == []
    assert len(appels) <= 1
    _exiger_rien_laisse(rendus, tmp_path, cible, avant)


def test_ecrire_settings_nominal_ecrit_ferme_une_fois_sans_fuite(tmp_path, monkeypatch):
    cible = tmp_path / "settings.json"
    rendus = _instrumenter_mkstemp(monkeypatch)
    appels = _instrumenter_close(monkeypatch, rendus)
    gc.collect()
    avant = fds_ouverts()
    lanceur._ecrire_settings(cible, '{"a": 1}')
    monkeypatch.undo()
    assert cible.read_text() == '{"a": 1}'
    assert list(tmp_path.glob(".settings-*")) == []
    assert fds_ouverts() == avant
    _exiger_ferme(rendus[0])
    _exiger_au_plus_une_fermeture(rendus, appels)


def test_ecrire_settings_close_en_echec_laisse_l_ancien_contenu_et_l_origine(
    tmp_path, monkeypatch
):
    """Fermer, puis remplacer : un close en EIO ne doit pas avoir publie le nouveau."""
    cible = tmp_path / "settings.json"
    cible.write_text("ancien")
    rendus = _instrumenter_mkstemp(monkeypatch)
    appels = _instrumenter_close(monkeypatch, rendus, en_panne=True)
    gc.collect()
    avant = fds_ouverts()
    with pytest.raises(OSError) as info:
        lanceur._ecrire_settings(cible, "nouveau")
    assert info.value.errno == errno.EIO
    monkeypatch.undo()
    assert cible.read_text() == "ancien"
    assert list(tmp_path.glob(".settings-*")) == []
    assert fds_ouverts() == avant
    _exiger_ferme(rendus[0])
    _exiger_au_plus_une_fermeture(rendus, appels)


@pytest.mark.parametrize(
    "fermeture_en_panne", [False, True], ids=["close_ok", "close_EIO"]
)
@pytest.mark.parametrize(
    "panne",
    [OSError(errno.ENOSPC, "fsync"), KeyboardInterrupt()],
    ids=["OSError", "KeyboardInterrupt"],
)
def test_ecrire_settings_echec_a_l_ecriture_ferme_une_fois_sans_fuite(
    tmp_path, monkeypatch, fermeture_en_panne, panne
):
    cible = tmp_path / "settings.json"
    cible.write_text("ancien")
    rendus = _instrumenter_mkstemp(monkeypatch)
    appels = _instrumenter_close(monkeypatch, rendus, en_panne=fermeture_en_panne)

    def fsync(_):
        raise panne

    monkeypatch.setattr(lanceur.os, "fsync", fsync)
    gc.collect()
    avant = fds_ouverts()
    with pytest.raises(BaseException) as info:
        lanceur._ecrire_settings(cible, "nouveau")
    assert info.value is panne
    monkeypatch.undo()
    assert cible.read_text() == "ancien"
    assert list(tmp_path.glob(".settings-*")) == []
    assert fds_ouverts() == avant
    _exiger_ferme(rendus[0])
    _exiger_au_plus_une_fermeture(rendus, appels)


# --- balayage des .settings-* orphelins et verrou du config dir ---------------
# Registre `sophia-balayage-settings`, « Contrat retenu » 1-7. Bancs ecrits contre le
# contrat : nom exact, filtre lstat, echec non bloquant, verrou propre au config dir.

_BS_RETIRES = (
    ".sophia-settings-abcdefgh",
    ".sophia-settings-0123_xyz",
    ".sophia-settings-________",
)


def _bs_poser(repertoire: Path, nom: str, mode: int = 0o600) -> Path:
    chemin = repertoire / nom
    os.close(os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    os.chmod(chemin, mode)
    return chemin


def _bs_noms(repertoire: Path) -> set[str]:
    return set(os.listdir(repertoire))


@contextlib.contextmanager
def _bs_fd(repertoire: Path):
    fd = os.open(repertoire, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


def _bs_balayer(repertoire: Path) -> Balayage:
    with _bs_fd(repertoire) as fd:
        return balayer_settings_orphelins(fd)


def _bs_fds() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


@pytest.fixture
def config_bs(tmp_path):
    config = tmp_path / "config"
    config.mkdir(mode=0o700)
    yield config
    with contextlib.suppress(OSError):
        os.chmod(config, 0o700)


def test_bs_le_balayage_retire_exactement_les_temporaires_du_motif(config_bs):
    for nom in _BS_RETIRES:
        _bs_poser(config_bs, nom)
    voisins = {
        ".sophia-settings-abcdefg",  # 7
        ".sophia-settings-abcdefghi",  # 9
        ".sophia-settings-ABCDEFGH",
        ".sophia-settings-abcdefG1",
        ".sophia-settings-abc-defg",
        ".sophia-settings-abcdefg.",
        ".sophia-settings-abcdefgé",  # 8 caracteres, hors ASCII
        ".sophia-settings-abcdefgh\n",  # `$` de re accepterait ce nom
        ".sophia-settings-abcdefgh~",
        "x.sophia-settings-abcdefgh",
        ".sophia-settings-",
        ".settings-abcdefgh",  # ancien prefixe : jamais balaye (D2)
        ".settings.json.tmp",
        "settings.json",
    }
    for nom in voisins:
        _bs_poser(config_bs, nom)
    bilan = _bs_balayer(config_bs)
    assert bilan == Balayage(retires=len(_BS_RETIRES), echecs=0, premier_errno=None)
    assert _bs_noms(config_bs) == voisins


@pytest.mark.parametrize("mode", [0o644, 0o400, 0o700, 0o640, 0o4600, 0o601])
def test_bs_un_temporaire_d_un_autre_mode_reste_en_place(config_bs, mode):
    _bs_poser(config_bs, ".sophia-settings-abcdefgh", mode)
    assert _bs_balayer(config_bs) == Balayage(0, 0, None)
    assert _bs_noms(config_bs) == {".sophia-settings-abcdefgh"}


def test_bs_un_lien_symbolique_du_motif_reste_et_sa_cible_survit(config_bs):
    cible = _bs_poser(config_bs, "cible", 0o600)
    cible.write_text("temoin")
    os.symlink("cible", config_bs / ".sophia-settings-lienlien")
    os.symlink("/inexistant", config_bs / ".sophia-settings-pendant1")
    assert _bs_balayer(config_bs) == Balayage(0, 0, None)
    assert (config_bs / ".sophia-settings-lienlien").is_symlink()
    assert (config_bs / ".sophia-settings-pendant1").is_symlink()
    assert cible.read_text() == "temoin"
    assert stat.S_IMODE(cible.stat().st_mode) == 0o600


def test_bs_un_lien_dur_reste_en_place(config_bs):
    _bs_poser(config_bs, ".sophia-settings-durdur12")
    os.link(
        config_bs / ".sophia-settings-durdur12", config_bs / ".sophia-settings-durdur34"
    )
    os.link(config_bs / ".sophia-settings-durdur12", config_bs / "autre")
    assert _bs_balayer(config_bs) == Balayage(0, 0, None)
    assert _bs_noms(config_bs) == {
        ".sophia-settings-durdur12",
        ".sophia-settings-durdur34",
        "autre",
    }


def test_bs_un_repertoire_du_motif_et_un_sous_repertoire_ne_sont_pas_balayes(
    config_bs,
):
    (config_bs / ".sophia-settings-repertoi").mkdir(mode=0o700)
    _bs_poser(config_bs / ".sophia-settings-repertoi", ".sophia-settings-abcdefgh")
    (config_bs / "sous").mkdir(mode=0o700)
    _bs_poser(config_bs / "sous", ".sophia-settings-abcdefgh")
    assert _bs_balayer(config_bs) == Balayage(0, 0, None)
    assert (
        config_bs / ".sophia-settings-repertoi" / ".sophia-settings-abcdefgh"
    ).is_file()
    assert (config_bs / "sous" / ".sophia-settings-abcdefgh").is_file()


def test_bs_les_noms_de_mkstemp_sont_reconnus_et_l_alphabet_est_fige(config_bs):
    # Detail interne de CPython (contrat 3) : si l'alphabet ou la longueur du
    # suffixe de `tempfile` change, le motif du balayage est a revoir et ce banc
    # doit tomber.
    assert tempfile._RandomNameSequence.characters == (
        "abcdefghijklmnopqrstuvwxyz0123456789_"
    )
    assert len(next(tempfile._RandomNameSequence())) == 8
    for _ in range(200):
        fd, _nom = tempfile.mkstemp(prefix=PREFIXE_SETTINGS, dir=config_bs)
        os.close(fd)
    assert PREFIXE_SETTINGS == ".sophia-settings-"
    assert _bs_balayer(config_bs) == Balayage(200, 0, None)
    assert _bs_noms(config_bs) == set()


def test_bs_un_repertoire_vide_rend_un_bilan_nul(config_bs):
    assert _bs_balayer(config_bs) == Balayage(0, 0, None)


@pytest.mark.parametrize("etape", ["stat", "unlink"])
def test_bs_un_temporaire_disparu_en_course_est_ignore_en_silence(
    config_bs, monkeypatch, capsys, etape
):
    _bs_poser(config_bs, ".sophia-settings-course12")
    reel = getattr(os, etape)

    def course(nom, *a, **kw):
        if os.fspath(nom) == ".sophia-settings-course12":
            os.unlink(config_bs / ".sophia-settings-course12")
        return reel(nom, *a, **kw)

    monkeypatch.setattr(os, etape, course)
    with _bs_fd(config_bs) as fd:
        bilan = balayer_settings_orphelins(fd)
    monkeypatch.undo()
    assert bilan == Balayage(0, 0, None)
    avertir_balayage(bilan)
    assert capsys.readouterr().err == ""


@pytest.mark.skipif(os.geteuid() == 0, reason="root passe outre les droits")
def test_bs_un_repertoire_non_inscriptible_compte_les_echecs(config_bs):
    for nom in _BS_RETIRES:
        _bs_poser(config_bs, nom)
    os.chmod(config_bs, 0o500)
    bilan = _bs_balayer(config_bs)
    assert bilan == Balayage(0, len(_BS_RETIRES), errno.EACCES)
    os.chmod(config_bs, 0o700)
    assert _bs_noms(config_bs) == set(_BS_RETIRES)


def test_bs_le_premier_errno_est_garde_et_les_autres_retires(config_bs, monkeypatch):
    for nom in _BS_RETIRES:
        _bs_poser(config_bs, nom)
    reel = os.unlink
    pannes = [errno.EPERM, errno.EACCES]

    def unlink(nom, *a, **kw):
        if pannes:
            raise OSError(pannes.pop(0), "panne injectee")
        return reel(nom, *a, **kw)

    monkeypatch.setattr(os, "unlink", unlink)
    bilan = _bs_balayer(config_bs)
    monkeypatch.undo()
    assert bilan == Balayage(retires=1, echecs=2, premier_errno=errno.EPERM)
    assert len(_bs_noms(config_bs)) == 2


def test_bs_une_liste_en_echec_est_comptee_sans_lever(config_bs, monkeypatch):
    _bs_poser(config_bs, ".sophia-settings-abcdefgh")

    def scandir(*a, **kw):
        raise OSError(errno.EIO, "panne injectee")

    monkeypatch.setattr(os, "scandir", scandir)
    bilan = _bs_balayer(config_bs)
    monkeypatch.undo()
    # K4 : une liste en echec compte un echec, exactement (decision de
    # l'orchestrateur), et se distingue d'un echec de retrait.
    assert bilan == Balayage(0, 1, errno.EIO, liste_en_echec=True)
    assert _bs_noms(config_bs) == {".sophia-settings-abcdefgh"}


@pytest.mark.parametrize("etape", ["stat", "unlink", "scandir"])
def test_bs_keyboardinterrupt_pendant_le_balayage_remonte(
    config_bs, monkeypatch, etape
):
    _bs_poser(config_bs, ".sophia-settings-abcdefgh")
    interruption = KeyboardInterrupt()

    def interrompre(*a, **kw):
        raise interruption

    # Le patch est defait par le contexte meme si le banc rougit : un `os.stat`
    # laisse en KeyboardInterrupt avorterait toute la session.
    with _bs_fd(config_bs) as fd, monkeypatch.context() as m:
        m.setattr(os, etape, interrompre)
        with pytest.raises(KeyboardInterrupt) as info:
            balayer_settings_orphelins(fd)
    assert info.value is interruption


@pytest.mark.parametrize(
    "code, nom", [(errno.EACCES, "EACCES"), (errno.EPERM, "EPERM"), (99999, "99999")]
)
def test_bs_avertir_ecrit_une_seule_ligne_exacte(capsys, code, nom):
    avertir_balayage(Balayage(retires=0, echecs=3, premier_errno=code))
    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert sortie.err == (
        "sophia : avertissement : config dir : 3 echec(s) au retrait des"
        f" .sophia-settings-* orphelins, premier errno {nom}\n"
    )


def test_bs_avertir_est_muet_sans_retrait_ni_echec(capsys):
    avertir_balayage(Balayage(retires=0, echecs=0, premier_errno=None))
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("retires", [1, 5])
def test_bs_avertir_dit_le_compte_retire_en_une_ligne_exacte(capsys, retires):
    avertir_balayage(Balayage(retires=retires, echecs=0, premier_errno=None))
    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert sortie.err == (
        f"sophia : avertissement : config dir : {retires}"
        " .sophia-settings-* orphelin(s) retire(s)\n"
    )


def test_bs_avertir_dit_le_retrait_puis_les_echecs(capsys):
    avertir_balayage(Balayage(retires=2, echecs=3, premier_errno=errno.EPERM))
    assert capsys.readouterr().err.splitlines() == [
        (
            "sophia : avertissement : config dir : 2"
            " .sophia-settings-* orphelin(s) retire(s)"
        ),
        (
            "sophia : avertissement : config dir : 3 echec(s) au retrait des"
            " .sophia-settings-* orphelins, premier errno EPERM"
        ),
    ]


def test_bs_avertir_un_echec_seul_ne_dit_pas_de_retrait(capsys):
    avertir_balayage(Balayage(retires=0, echecs=1, premier_errno=errno.EIO))
    err = capsys.readouterr().err
    assert "retire(s)" not in err and len(err.splitlines()) == 1


# D2 / PA1-1 : les copies que le compte nomme `.settings-*` ne sont jamais
# touchees, ni par le balayage ni par `ecrire_profil`, et rien ne les mentionne.
_BS_COPIES_DU_COMPTE = (
    ".settings-original",
    ".settings-20261122",
    ".settings-backup_1",
    ".settings-abcdefgh",  # un vrai nom de l'ancien mkstemp
)


def _bs_copie(chemin: Path) -> tuple[int, int, int, bytes]:
    etat = os.lstat(chemin)
    return etat.st_ino, stat.S_IMODE(etat.st_mode), etat.st_nlink, chemin.read_bytes()


def _bs_poser_copies(repertoire: Path) -> dict[str, tuple[int, int, int, bytes]]:
    for nom in _BS_COPIES_DU_COMPTE:
        chemin = _bs_poser(repertoire, nom, 0o600)
        chemin.write_bytes(("copie " + nom).encode())
    return {nom: _bs_copie(repertoire / nom) for nom in _BS_COPIES_DU_COMPTE}


def test_bs_les_copies_du_compte_survivent_au_balayage(config_bs, capsys):
    avant = _bs_poser_copies(config_bs)
    assert all(v[1:3] == (0o600, 1) for v in avant.values())
    assert _bs_balayer(config_bs) == Balayage(0, 0, None)
    assert {n: _bs_copie(config_bs / n) for n in _BS_COPIES_DU_COMPTE} == avant
    assert _bs_noms(config_bs) == set(_BS_COPIES_DU_COMPTE)
    assert capsys.readouterr() == ("", "")


def test_bs_les_copies_du_compte_survivent_a_ecrire_profil_sans_ligne(monde, capsys):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    avant = _bs_poser_copies(monde.config)
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    assert {n: _bs_copie(monde.config / n) for n in _BS_COPIES_DU_COMPTE} == avant
    assert _bs_noms(monde.config) == set(_BS_COPIES_DU_COMPTE) | {"settings.json"}
    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert ".settings-" not in sortie.err and "orphelin" not in sortie.err


def test_bs_avertir_ne_fait_pas_echouer_sans_stderr(monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    avertir_balayage(Balayage(0, 1, errno.EACCES))


def test_bs_avertir_ne_fait_pas_echouer_sur_stderr_ferme(monkeypatch):
    import io

    ferme = io.StringIO()
    ferme.close()
    monkeypatch.setattr(sys, "stderr", ferme)
    avertir_balayage(Balayage(0, 1, errno.EACCES))


# Verrou du config dir. `flock` est par description de fichier ouvert : une seconde
# ouverture du repertoire dans ce processus est un porteur distinct.


def _bs_tenir_ici(config: Path) -> int:
    fd = os.open(config, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


class _BsTemps:
    def __init__(self, avance=True):
        self.t = 0.0
        self.avance = avance
        self.sommeils: list[float] = []

    def horloge(self) -> float:
        return self.t

    def sommeil(self, pas: float) -> None:
        self.sommeils.append(pas)
        if self.avance:
            self.t += pas


def _bs_message_tenu(config: Path) -> str:
    return (
        f"verrou du config dir tenu : {config} : un autre lancement y ecrit, reessayer"
    )


def test_bs_verrou_pris_rend_un_fd_exclusif_libere_a_la_fermeture(config_bs):
    fd = verrouiller_config_dir(config_bs, attente=0)
    try:
        autre = os.open(config_bs, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(autre, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(autre)
    finally:
        os.close(fd)
    os.close(verrouiller_config_dir(config_bs, attente=0))


@pytest.mark.parametrize("avance", [True, False], ids=["horloge", "horloge_figee"])
def test_bs_verrou_tenu_refuse_apres_une_attente_bornee(config_bs, avance):
    porteur = _bs_tenir_ici(config_bs)
    temps = _BsTemps(avance)
    gc.collect()  # voir le commentaire de tete
    avant = _bs_fds()
    try:
        with pytest.raises(VerrouTenu) as info:
            verrouiller_config_dir(
                config_bs, attente=1.0, horloge=temps.horloge, sommeil=temps.sommeil
            )
    finally:
        apres = _bs_fds()
        os.close(porteur)
    assert str(info.value) == _bs_message_tenu(config_bs)
    assert isinstance(info.value, LancementRefuse)
    assert temps.sommeils, "aucune nouvelle tentative pendant l'attente"
    assert sum(temps.sommeils) <= 1.0 + 1e-9
    assert apres == avant


def test_bs_verrou_tenu_sans_attente_refuse_sans_dormir(config_bs):
    porteur = _bs_tenir_ici(config_bs)
    temps = _BsTemps()
    try:
        with pytest.raises(VerrouTenu):
            verrouiller_config_dir(
                config_bs, attente=0, horloge=temps.horloge, sommeil=temps.sommeil
            )
    finally:
        os.close(porteur)
    assert temps.sommeils == []


def test_bs_verrou_libere_pendant_l_attente_est_pris(config_bs):
    porteur = [_bs_tenir_ici(config_bs)]
    temps = _BsTemps()

    def sommeil(pas):
        temps.sommeil(pas)
        if porteur:
            os.close(porteur.pop())

    fd = verrouiller_config_dir(
        config_bs, attente=1.0, horloge=temps.horloge, sommeil=sommeil
    )
    os.close(fd)
    assert porteur == []


@pytest.mark.parametrize(
    "attente, attendue",
    [
        (-1, ValueError),
        (math.nan, ValueError),
        (math.inf, ValueError),
        (10**400, ValueError),
        ("1", TypeError),
        (None, TypeError),
    ],
)
def test_bs_attente_invalide_refusee_avant_toute_ouverture(tmp_path, attente, attendue):
    # Repertoire absent : une ouverture tentee leverait `LancementRefuse`.
    gc.collect()
    avant = _bs_fds()
    with pytest.raises(attendue):
        verrouiller_config_dir(tmp_path / "absent", attente=attente)
    assert _bs_fds() == avant


def test_bs_config_dir_absent_refuse_avec_la_cause(tmp_path):
    absent = tmp_path / "absent"
    gc.collect()
    avant = _bs_fds()
    with pytest.raises(LancementRefuse) as info:
        verrouiller_config_dir(absent, attente=0)
    assert not isinstance(info.value, VerrouTenu)
    assert str(info.value) == (
        f"verrou du config dir inutilisable : {absent} ({os.strerror(errno.ENOENT)})"
    )
    assert _bs_fds() == avant


def test_bs_config_dir_en_lien_symbolique_refuse(config_bs, tmp_path):
    lien = tmp_path / "lien"
    lien.symlink_to(config_bs)
    with pytest.raises(LancementRefuse) as info:
        verrouiller_config_dir(lien, attente=0)
    assert not isinstance(info.value, VerrouTenu)
    assert str(info.value).startswith(f"verrou du config dir inutilisable : {lien} (")


def test_bs_flock_en_echec_refuse_sans_fuite(config_bs, monkeypatch):
    # `strerror` porte par l'erreur, comme le noyau le donnerait.
    def flock(*a):
        raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))

    gc.collect()
    avant = _bs_fds()
    monkeypatch.setattr(fcntl, "flock", flock)
    with pytest.raises(LancementRefuse) as info:
        verrouiller_config_dir(config_bs, attente=1.0)
    monkeypatch.undo()
    assert not isinstance(info.value, VerrouTenu)
    assert str(info.value) == (
        f"verrou du config dir inutilisable : {config_bs} ({os.strerror(errno.ENOLCK)})"
    )
    assert _bs_fds() == avant


def test_bs_keyboardinterrupt_pendant_l_attente_remonte_sans_fuite(config_bs):
    porteur = _bs_tenir_ici(config_bs)
    interruption = KeyboardInterrupt()

    def sommeil(_):
        raise interruption

    gc.collect()
    avant = _bs_fds()
    try:
        with pytest.raises(KeyboardInterrupt) as info:
            verrouiller_config_dir(config_bs, attente=1.0, sommeil=sommeil)
        apres = _bs_fds()
    finally:
        os.close(porteur)
    assert info.value is interruption
    assert apres == avant


TENIR_CONFIG = """
import os
import sys
import tempfile
from pathlib import Path
from sophia.lanceur import verrouiller_config_dir
fd = verrouiller_config_dir(Path(sys.argv[1]), attente=0)
nom = ""
if sys.argv[2:] == ["en-vol"]:
    sortie, nom = tempfile.mkstemp(prefix=".sophia-settings-", dir=sys.argv[1])
# Une seule ligne : `Enfant.ligne` lit par tampon, une seconde ligne deja lue
# laisserait `select` muet.
print(("tenu " + os.path.basename(nom)).strip(), flush=True)
sys.stdin.read()
"""


def test_bs_un_autre_processus_tient_le_verrou_puis_meurt(config_bs, enfants):
    porteur = enfants(TENIR_CONFIG, config_bs)
    assert porteur.ligne() == "tenu"
    with pytest.raises(VerrouTenu) as info:
        verrouiller_config_dir(config_bs, attente=0)
    assert str(info.value) == _bs_message_tenu(config_bs)
    assert porteur.tuer() == -signal.SIGKILL
    os.close(verrouiller_config_dir(config_bs, attente=0))


def test_bs_deux_lanceurs_s_excluent(config_bs, enfants):
    fd = verrouiller_config_dir(config_bs, attente=0)
    try:
        second = enfants(TENIR_CONFIG, config_bs)
        assert second.proc.wait(DELAI) != 0
        assert b"verrou du config dir tenu" in second.proc.stderr.read()
    finally:
        os.close(fd)


# Bout en bout : `ecrire_profil`, puis `main`.


def test_bs_ecrire_profil_retire_les_orphelins_et_ecrit_settings(monde):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    for _ in range(3):
        fd, _nom = tempfile.mkstemp(prefix=PREFIXE_SETTINGS, dir=monde.config)
        os.close(fd)
    _bs_poser(monde.config, ".sophia-settings-abcdefg", 0o600)
    _bs_poser(monde.config, ".sophia-settings-abcdefgh", 0o644)
    profil = rendre_profil()
    gc.collect()
    avant = _bs_fds()
    ecrire_profil(monde.execution, monde.config, profil)
    assert _bs_fds() == avant
    assert _bs_noms(monde.config) == {
        "settings.json",
        ".sophia-settings-abcdefg",
        ".sophia-settings-abcdefgh",
    }
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    os.close(verrouiller_config_dir(monde.config, attente=0))


def test_bs_ecrire_profil_ne_retire_pas_le_temporaire_en_vol(
    monde, enfants, monkeypatch
):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    reglage = monde.config / "settings.json"
    reglage.write_text("ancien")
    os.chmod(reglage, 0o600)
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    autre = enfants(TENIR_CONFIG, monde.config, "en-vol")
    tenu, en_vol = autre.ligne().split(" ")
    assert tenu == "tenu"
    profil = rendre_profil()
    gc.collect()
    avant = _bs_fds()
    with pytest.raises(VerrouTenu) as info:
        ecrire_profil(monde.execution, monde.config, profil)
    assert str(info.value) == _bs_message_tenu(monde.config)
    assert _bs_fds() == avant
    assert (monde.config / en_vol).is_file()
    assert reglage.read_text() == "ancien"
    autre.finir()
    # L'autre est mort sans retirer son temporaire : c'est un orphelin.
    ecrire_profil(monde.execution, monde.config, profil)
    assert not (monde.config / en_vol).exists()
    assert reglage.read_text() == profil.settings_utilisateur


def test_bs_ecrire_profil_ecrit_malgre_un_balayage_en_echec(monde, monkeypatch, capsys):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    for nom in _BS_RETIRES:
        _bs_poser(monde.config, nom)
    reel = os.unlink

    def unlink(nom, *a, **kw):
        if os.path.basename(os.fspath(nom)) in _BS_RETIRES:
            raise OSError(errno.EPERM, "panne injectee")
        return reel(nom, *a, **kw)

    monkeypatch.setattr(os, "unlink", unlink)
    profil = rendre_profil()
    ecrire_profil(monde.execution, monde.config, profil)
    monkeypatch.setattr(os, "unlink", reel)
    sortie = capsys.readouterr()
    ligne = (
        f"sophia : avertissement : config dir : {len(_BS_RETIRES)} echec(s) au"
        " retrait des .sophia-settings-* orphelins, premier errno EPERM"
    )
    assert sortie.err.splitlines() == [ligne]
    assert sortie.out == ""
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    assert set(_BS_RETIRES) <= _bs_noms(monde.config)


def test_bs_keyboardinterrupt_pendant_le_balayage_de_ecrire_profil_libere_le_verrou(
    monde, monkeypatch
):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    _bs_poser(monde.config, ".sophia-settings-abcdefgh")
    interruption = KeyboardInterrupt()
    reel = os.unlink

    def unlink(nom, *a, **kw):
        if os.path.basename(os.fspath(nom)) == ".sophia-settings-abcdefgh":
            raise interruption
        return reel(nom, *a, **kw)

    gc.collect()
    avant = _bs_fds()
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(KeyboardInterrupt) as info:
        ecrire_profil(monde.execution, monde.config, rendre_profil())
    monkeypatch.setattr(os, "unlink", reel)
    assert info.value is interruption
    assert _bs_fds() == avant
    assert not (monde.config / "settings.json").exists()
    os.close(verrouiller_config_dir(monde.config, attente=0))


def test_bs_main_rend_1_si_le_verrou_du_config_dir_est_tenu(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    porteur = _bs_tenir_ici(monde.config)
    try:
        code = main(arguments(monde))
    finally:
        os.close(porteur)
    assert code == 1
    assert faux_moteur["exec"] == []
    err = capsys.readouterr().err
    assert f"sophia : {_bs_message_tenu(monde.config)}" in err
    assert "Traceback" not in err
    assert not (monde.config / "settings.json").exists()


# K1-K4 (registre `sophia-balayage-settings`, « Correctifs decides avant la passe
# adverse »).


def _bs_arbre(racine: Path) -> dict[str, tuple]:
    """Etat octet pour octet de `racine` : type, mode, inode et contenu de chaque
    entree, sans suivre de lien. Un profil refait de zero change les inodes meme a
    contenu egal."""
    etat: dict[str, tuple] = {}
    if not racine.exists():
        return etat
    for chemin in sorted(racine.rglob("*")):
        e = os.lstat(chemin)
        contenu = chemin.read_bytes() if stat.S_ISREG(e.st_mode) else None
        etat[str(chemin.relative_to(racine))] = (
            stat.S_IFMT(e.st_mode),
            stat.S_IMODE(e.st_mode),
            e.st_ino,
            contenu,
        )
    return etat


def _bs_profil_autre() -> ProfilRendu:
    """Les memes chemins que `rendre_profil()`, d'autres contenus."""
    rendu = rendre_profil()
    return ProfilRendu(
        fichiers_execution={
            relatif: contenu + "\nautre\n"
            for relatif, contenu in rendu.fichiers_execution.items()
        },
        settings_utilisateur=rendu.settings_utilisateur + "\n",
    )


def _bs_libre(config: Path) -> bool:
    """Le verrou du config dir est libre : une autre description l'obtient."""
    fd = os.open(config, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


class _BsStderrSonde:
    """stderr qui note, a chaque ecriture, si le verrou du config dir est libre."""

    def __init__(self, config: Path):
        self.config = config
        self.texte = ""
        self.libre: list[bool] = []

    def write(self, texte: str) -> int:
        self.libre.append(_bs_libre(self.config))
        self.texte += texte
        return len(texte)

    def flush(self) -> None:
        pass


def _bs_balayage_en_panne(monkeypatch, config: Path):
    """Le retrait de chaque orphelin pose echoue en EPERM."""
    for nom in _BS_RETIRES:
        _bs_poser(config, nom)
    reel = os.unlink

    def unlink(nom, *a, **kw):
        if os.path.basename(os.fspath(nom)) in _BS_RETIRES:
            raise OSError(errno.EPERM, "panne injectee")
        return reel(nom, *a, **kw)

    monkeypatch.setattr(os, "unlink", unlink)
    return (
        f"sophia : avertissement : config dir : {len(_BS_RETIRES)} echec(s) au"
        " retrait des .sophia-settings-* orphelins, premier errno EPERM"
    )


# K4 : libelle d'une liste en echec.


@pytest.mark.parametrize(
    "code, nom", [(errno.EIO, "EIO"), (errno.EACCES, "EACCES"), (99999, "99999")]
)
def test_bs_avertir_une_liste_en_echec_a_son_libelle_exact(capsys, code, nom):
    avertir_balayage(Balayage(0, 1, code, liste_en_echec=True))
    sortie = capsys.readouterr()
    assert sortie.err.splitlines() == [
        (
            "sophia : avertissement : config dir : liste en echec, aucun"
            f" .sophia-settings-* orphelin retire, errno {nom}"
        )
    ]
    assert sortie.out == ""


def test_bs_ecrire_profil_une_liste_en_echec_avertit_et_ecrit(
    monde, monkeypatch, capsys
):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    _bs_poser(monde.config, ".sophia-settings-abcdefgh")
    cible = os.stat(monde.config).st_ino
    reel = os.scandir

    # Seule la liste du config dir par son descripteur tombe : `_remplacer_profil`
    # peut lister d'autres repertoires.
    def scandir(arg=".", *a, **kw):
        if isinstance(arg, int) and os.fstat(arg).st_ino == cible:
            raise OSError(errno.EIO, "panne injectee")
        return reel(arg, *a, **kw)

    monkeypatch.setattr(os, "scandir", scandir)
    profil = rendre_profil()
    ecrire_profil(monde.execution, monde.config, profil)
    monkeypatch.setattr(os, "scandir", reel)
    sortie = capsys.readouterr()
    assert sortie.err.splitlines() == [
        (
            "sophia : avertissement : config dir : liste en echec, aucun"
            " .sophia-settings-* orphelin retire, errno EIO"
        )
    ]
    assert sortie.out == ""
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    assert (monde.config / ".sophia-settings-abcdefgh").is_file()


# K2 : refus du verrou avant toute modification.


def test_bs_refus_du_verrou_laisse_profil_et_settings_intacts(
    monde, enfants, monkeypatch
):
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    avant_execution = _bs_arbre(monde.execution)
    avant_config = _bs_arbre(monde.config)
    assert "settings.json" in avant_config
    assert any(cle.startswith(".claude") for cle in avant_execution)
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    porteur = enfants(TENIR_CONFIG, monde.config)
    assert porteur.ligne() == "tenu"
    gc.collect()
    fds = _bs_fds()
    with pytest.raises(VerrouTenu) as info:
        ecrire_profil(monde.execution, monde.config, _bs_profil_autre())
    assert str(info.value) == _bs_message_tenu(monde.config)
    assert _bs_fds() == fds
    assert _bs_arbre(monde.execution) == avant_execution
    assert _bs_arbre(monde.config) == avant_config
    porteur.finir()


def test_bs_refus_du_verrou_ne_cree_pas_le_repertoire_d_execution(monde, monkeypatch):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    reglage = monde.config / "settings.json"
    reglage.write_bytes(b"ancien\x00octets")
    os.chmod(reglage, 0o600)
    assert not monde.execution.exists()
    srv_avant = _bs_noms(monde.srv)
    config_avant = _bs_arbre(monde.config)
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    porteur = _bs_tenir_ici(monde.config)
    try:
        with pytest.raises(VerrouTenu):
            ecrire_profil(monde.execution, monde.config, rendre_profil())
    finally:
        os.close(porteur)
    assert not monde.execution.exists()
    assert _bs_noms(monde.srv) == srv_avant
    assert _bs_arbre(monde.config) == config_avant


# K3 : l'avertissement s'ecrit verrou libere.


def test_bs_l_avertissement_de_balayage_s_ecrit_verrou_libere(monde, monkeypatch):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    ligne = _bs_balayage_en_panne(monkeypatch, monde.config)
    sonde = _BsStderrSonde(monde.config)
    monkeypatch.setattr(sys, "stderr", sonde)
    profil = rendre_profil()
    ecrire_profil(monde.execution, monde.config, profil)
    monkeypatch.undo()
    assert sonde.texte.splitlines() == [ligne]
    assert sonde.libre and all(sonde.libre)
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur


def test_bs_la_ligne_de_retrait_s_ecrit_verrou_libere(monde, monkeypatch):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    for nom in _BS_RETIRES:
        _bs_poser(monde.config, nom)
    sonde = _BsStderrSonde(monde.config)
    monkeypatch.setattr(sys, "stderr", sonde)
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    monkeypatch.undo()
    assert sonde.texte.splitlines() == [
        (
            f"sophia : avertissement : config dir : {len(_BS_RETIRES)}"
            " .sophia-settings-* orphelin(s) retire(s)"
        )
    ]
    assert sonde.libre and all(sonde.libre)  # print ecrit texte puis fin de ligne
    assert _bs_noms(monde.config) == {"settings.json"}


def test_bs_retrait_et_echecs_ensemble_disent_le_retrait_d_abord(monde, monkeypatch):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    _bs_poser(monde.config, ".sophia-settings-abcdefgh")
    _bs_poser(monde.config, ".sophia-settings-0123_xyz")
    reel = os.unlink

    def unlink(nom, *a, **kw):
        if os.path.basename(os.fspath(nom)) == ".sophia-settings-0123_xyz":
            raise OSError(errno.EPERM, "panne injectee")
        return reel(nom, *a, **kw)

    sonde = _BsStderrSonde(monde.config)
    monkeypatch.setattr(sys, "stderr", sonde)
    monkeypatch.setattr(os, "unlink", unlink)
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    monkeypatch.undo()
    assert sonde.texte.splitlines() == [
        (
            "sophia : avertissement : config dir : 1"
            " .sophia-settings-* orphelin(s) retire(s)"
        ),
        (
            "sophia : avertissement : config dir : 1 echec(s) au retrait des"
            " .sophia-settings-* orphelins, premier errno EPERM"
        ),
    ]
    assert sonde.libre and all(sonde.libre)
    assert (monde.config / ".sophia-settings-0123_xyz").is_file()
    assert not (monde.config / ".sophia-settings-abcdefgh").exists()


@pytest.mark.parametrize("panne", [KeyboardInterrupt, OSError])
def test_bs_l_avertissement_sur_le_chemin_d_exception_s_ecrit_verrou_libere(
    monde, monkeypatch, panne
):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    ligne = _bs_balayage_en_panne(monkeypatch, monde.config)
    erreur = panne() if panne is KeyboardInterrupt else OSError(errno.ENOSPC, "plein")

    def ecrire_settings(*_a, **_kw):
        raise erreur

    monkeypatch.setattr(lanceur, "_ecrire_settings", ecrire_settings)
    sonde = _BsStderrSonde(monde.config)
    monkeypatch.setattr(sys, "stderr", sonde)
    gc.collect()
    fds = _bs_fds()
    with pytest.raises(panne) as info:
        ecrire_profil(monde.execution, monde.config, rendre_profil())
    monkeypatch.undo()
    assert info.value is erreur
    assert _bs_fds() == fds
    assert sonde.texte.splitlines() == [ligne]
    assert sonde.libre and all(sonde.libre)


# K1 : liberation en echec, et aucune fuite sur les chemins d'exception.


def _bs_instrumenter_verrou(monkeypatch, config: Path, panne_au_close=None):
    """Note le descripteur sur lequel `flock` prend le verrou du config dir ; son
    `close` le ferme reellement (Linux libere le numero meme en echec, close(2)) puis
    leve `panne_au_close` si donnee. Rend la liste des numeros fermes sur ce
    descripteur."""
    cible = os.stat(config).st_ino
    verrou: list[int] = []
    fermetures: list[int] = []
    reel_flock = fcntl.flock
    reel_close = os.close

    def flock(fd, operation):
        reel_flock(fd, operation)
        if not verrou and operation & fcntl.LOCK_EX and os.fstat(fd).st_ino == cible:
            verrou.append(fd)

    def close(fd):
        if verrou and fd == verrou[0]:
            fermetures.append(fd)
            verrou.clear()
            reel_close(fd)
            if panne_au_close is not None:
                raise panne_au_close
            return None
        return reel_close(fd)

    monkeypatch.setattr(fcntl, "flock", flock)
    monkeypatch.setattr(os, "close", close)
    return fermetures


def test_bs_liberation_en_echec_apres_ecriture_avertit_sans_lever(
    monde, monkeypatch, capsys
):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    fermetures = _bs_instrumenter_verrou(
        monkeypatch, monde.config, OSError(errno.EIO, "Input/output error")
    )
    profil = rendre_profil()
    gc.collect()
    fds = _bs_fds()
    ecrire_profil(monde.execution, monde.config, profil)
    monkeypatch.undo()
    assert len(fermetures) == 1
    assert _bs_fds() == fds
    sortie = capsys.readouterr()
    assert sortie.err.splitlines() == [
        (
            "sophia : avertissement : config dir : liberation du verrou en echec"
            " (Input/output error)"
        )
    ]
    assert sortie.out == ""
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    assert _bs_libre(monde.config)


def test_bs_interruption_au_close_du_verrou_ne_le_referme_pas(monde, monkeypatch):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    interruption = KeyboardInterrupt()
    fermetures = _bs_instrumenter_verrou(monkeypatch, monde.config, interruption)
    instrumente = os.close
    apres: list[int] = []

    # Toute fermeture apres celle du verrou : aucune ne doit viser son numero, qui
    # a pu etre redonne.
    def close(fd):
        if fermetures:
            apres.append(fd)
        return instrumente(fd)

    monkeypatch.setattr(os, "close", close)
    profil = rendre_profil()
    gc.collect()
    fds = _bs_fds()
    with pytest.raises(KeyboardInterrupt) as info:
        ecrire_profil(monde.execution, monde.config, profil)
    monkeypatch.undo()
    assert info.value is interruption
    assert len(fermetures) == 1
    assert fermetures[0] not in apres
    assert _bs_fds() == fds
    assert (monde.config / "settings.json").read_text() == profil.settings_utilisateur
    assert _bs_libre(monde.config)


@pytest.mark.parametrize(
    "etape", ["_attendre_flock", "_remplacer_profil", "_ecrire_settings"]
)
def test_bs_interruption_dans_ecrire_profil_ne_fuit_aucun_fd(monde, monkeypatch, etape):
    monde.config.mkdir(mode=0o700, parents=True, exist_ok=True)
    reglage = monde.config / "settings.json"
    reglage.write_text("ancien")
    os.chmod(reglage, 0o600)
    interruption = KeyboardInterrupt()

    def interrompre(*_a, **_kw):
        raise interruption

    monkeypatch.setattr(lanceur, etape, interrompre)
    gc.collect()
    fds = _bs_fds()
    with pytest.raises(KeyboardInterrupt) as info:
        ecrire_profil(monde.execution, monde.config, rendre_profil())
    monkeypatch.undo()
    assert info.value is interruption
    assert _bs_fds() == fds
    assert _bs_libre(monde.config)
    assert reglage.read_text() == "ancien"
    assert {
        n for n in _bs_noms(monde.config) if n.startswith(PREFIXE_SETTINGS)
    } == set()


def test_bs_interruption_juste_apres_l_ouverture_du_verrou_ne_fuit_pas(
    config_bs, monkeypatch
):
    # Le premier appel apres l'affectation de `ouvrir_repertoire` : la fenetre que
    # K1/SF2 ferme. L'interruption dans `ouvrir_repertoire` apres son `os.open` est
    # la fenetre residuelle documentee (contrat 6) : un banc y fuirait par
    # construction.
    interruption = KeyboardInterrupt()

    def interrompre(*_a, **_kw):
        raise interruption

    monkeypatch.setattr(lanceur, "_attendre_flock", interrompre)
    gc.collect()
    fds = _bs_fds()
    with pytest.raises(KeyboardInterrupt) as info:
        verrouiller_config_dir(config_bs, attente=0)
    monkeypatch.undo()
    assert info.value is interruption
    assert _bs_fds() == fds
    assert _bs_libre(config_bs)


# --- U1 : acces a distance (`--remote-control`) ----------------------------------
#
# Contrat U1 : l'option n'ajoute qu'un drapeau, le dernier, sans valeur (le moteur
# prendrait l'argument suivant pour un nom de session) ; rien d'autre ne change. Le
# refus du mode « auto » par le crochet est deja garde par les bancs D4 de
# `test_crochet_claude_code.py` (`test_d4_mode_auto_refuse_tout_pre_tool_use`,
# `test_d4_main_mode_auto_refuse_et_journalise`) : il n'est pas repete ici.

REMOTE = "--remote-control"


def test_u1_le_nom_de_l_option():
    assert lanceur.OPTION_REMOTE_CONTROL == REMOTE


def test_u1_la_commande_sans_l_option_est_le_moteur_seul(monde):
    attendu = (str(monde.moteur),)
    assert construire_commande(monde.base) == attendu
    assert construire_commande(monde.base, remote_control=False) == attendu


def test_u1_la_commande_avec_l_option_finit_par_le_drapeau_sans_valeur(monde):
    commande = construire_commande(monde.base, remote_control=True)
    assert commande == (str(monde.moteur), REMOTE)


def test_u1_l_option_de_la_commande_ne_se_passe_que_par_son_nom(monde):
    with pytest.raises(TypeError):
        construire_commande(monde.base, True)


@pytest.mark.parametrize("path", [None, "", "outils", ".:/nulle/part"])
def test_u1_la_commande_refuse_toujours_un_moteur_introuvable(monde, path):
    environnement = {} if path is None else {"PATH": path}
    with pytest.raises(LancementRefuse):
        construire_commande(environnement, remote_control=True)


def fichiers_poses(monde):
    """Ce qu'un lancement pose : les deux executions, la configuration, le magasin
    et les sorties (le journal, horodate, n'est pas compare)."""
    return monde.arbre(
        monde.execution, monde.lecteur, monde.config, monde.magasin, monde.sorties
    )


def test_u1_le_lancement_ne_change_que_la_commande(monde):
    sans = monde.preparer_puis_liberer()
    poses = fichiers_poses(monde)
    avec = monde.preparer_puis_liberer(remote_control=True)
    assert sans.commande == (str(monde.moteur),)
    assert avec.commande == (str(monde.moteur), REMOTE)
    assert dict(avec.environnement) == dict(sans.environnement)
    assert fichiers_poses(monde) == poses


@pytest.mark.parametrize("position", ["tete", "milieu", "avant_memoire", "queue"])
def test_u1_main_porte_l_option_jusqu_a_l_exec(
    monde, faux_moteur, depot_et_home_factices, position
):
    base = arguments(monde)
    with pytest.raises(Exec):
        main(base)
    ((fichier_sans, args_sans, env_sans),) = faux_moteur["exec"]
    assert (fichier_sans, args_sans) == (str(monde.moteur), [str(monde.moteur)])
    poses = fichiers_poses(monde)
    faux_moteur["exec"].clear()
    environnement = dict(os.environ)
    rang = {"tete": 0, "milieu": 4, "avant_memoire": len(base) - 1, "queue": len(base)}
    argv = list(base)
    argv.insert(rang[position], REMOTE)

    with pytest.raises(Exec):
        main(argv)

    ((fichier, args, env),) = faux_moteur["exec"]
    assert fichier == str(monde.moteur)
    assert list(args) == [str(monde.moteur), REMOTE]
    assert env == env_sans
    assert dict(os.environ) == environnement
    assert fichiers_poses(monde) == poses


@pytest.mark.parametrize("option", [[], [REMOTE]], ids=["sans", "avec"])
def test_u1_la_version_se_lit_sur_le_seul_chemin_du_moteur(
    monde, faux_moteur, depot_et_home_factices, option
):
    lus = []

    def version(moteur, *reste):
        lus.append(moteur)
        return "2.1.322"

    with pytest.raises(Exec):
        main([*arguments(monde), *option], version_moteur=version)
    assert lus == [str(monde.moteur)]


@pytest.mark.parametrize("option", [[], [REMOTE]], ids=["sans", "avec"])
def test_u1_la_vraie_lecture_de_version_ne_passe_pas_l_option_au_moteur(
    monde, faux_moteur, depot_et_home_factices, option
):
    recus = monde.racine / "arguments_recus"
    moteur_de_monde(
        monde, f"echo \"$*\" >> {shlex.quote(str(recus))}; echo '{VERSION_VALIDE}'"
    )
    with pytest.raises(Exec):
        main([*arguments(monde), *option])
    assert recus.read_text() == "--version\n"


# Tout ce qui glisserait un nom, un autre drapeau du moteur ou un texte jusqu'au
# moteur : usage, code 2, avant toute lecture, tout verrou et toute ecriture.
ARGUMENTS_REFUSES = {
    "nom_separe": [REMOTE, "Nom"],
    "nom_colle": [f"{REMOTE}=Nom"],
    "nom_vide": [f"{REMOTE}="],
    "abrege_nom_separe": ["--remote", "Nom"],
    "abrege_nom_colle": ["--remote=Nom"],
    "rc": ["--rc"],
    "p": ["-p"],
    "permission_mode": ["--permission-mode", "auto"],
    "permission_mode_apres": [REMOTE, "--permission-mode", "auto"],
    "texte_apres_tirets": ["--", "texte"],
    "option_puis_texte": [REMOTE, "--", "texte"],
}


@pytest.mark.parametrize("place", ["tete", "queue"])
@pytest.mark.parametrize("cas", ARGUMENTS_REFUSES)
def test_u1_un_argument_en_trop_est_une_erreur_d_usage_sans_effet(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, cas, place
):
    ajout, base = ARGUMENTS_REFUSES[cas], arguments(monde)
    argv = [*ajout, *base] if place == "tete" else [*base, *ajout]
    effets = []
    monkeypatch.setattr(
        lanceur, "lire_valeurs_et_style", lambda *a: effets.append("valeurs")
    )
    monkeypatch.setattr(fcntl, "flock", lambda *a: effets.append("verrou"))
    avant = monde.arbre(monde.racine)

    with pytest.raises(SystemExit) as info:
        main(argv, version_moteur=lambda *a: effets.append("version"))

    assert info.value.code == 2
    assert effets == []
    assert faux_moteur["exec"] == []
    assert monde.arbre(monde.racine) == avant


REFUS_EXISTANTS = {
    "marqueur": lambda m: poser(m.srv, ".git"),
    "moteur_absent": lambda m: m.moteur.unlink(),
    "moteur_ancien": lambda m: m.moteur.write_text(
        "#!/bin/sh\necho '2.1.1 (Claude Code)'\n"
    ),
    "reglages_utilisateur_en_lien": lambda m: (m.config / "settings.json").symlink_to(
        m.racine / "absent.json"
    ),
    "valeurs_absentes": lambda m: m.valeurs.unlink(),
}


@pytest.mark.parametrize("cas", REFUS_EXISTANTS)
def test_u1_un_refus_reste_le_meme_refus_avec_l_option(
    monde, faux_moteur, depot_et_home_factices, capsys, cas
):
    REFUS_EXISTANTS[cas](monde)
    code_sans = main(arguments(monde))
    erreur_sans = capsys.readouterr().err
    apres_sans = monde.arbre(monde.racine)

    code_avec = main([*arguments(monde), REMOTE])

    assert (code_avec, capsys.readouterr().err) == (code_sans, erreur_sans)
    assert code_avec == 1
    assert erreur_sans.startswith("sophia")
    assert faux_moteur["exec"] == []
    # Le meme refus, au meme stade : rien de plus n'est pose (le refus de version
    # vient apres l'ecriture du profil, avec comme sans l'option).
    assert monde.arbre(monde.racine) == apres_sans


@pytest.mark.parametrize("option", [[], [REMOTE]], ids=["sans", "avec"])
def test_u1_main_pose_le_refus_du_mode_auto_dans_le_seul_profil_de_sophia(
    monde, faux_moteur, depot_et_home_factices, option
):
    with pytest.raises(Exec):
        main([*arguments(monde), *option])
    ecrit = (monde.execution / ".claude" / "settings.json").read_text()
    assert json.loads(ecrit)["permissions"]["disableAutoMode"] == "disable"
    for autre in (
        monde.lecteur / ".claude" / "settings.json",
        monde.config / "settings.json",
    ):
        assert "AutoMode" not in autre.read_text()


def test_u1_les_reglages_poses_par_la_version_d_avant_sont_acceptes_et_remplaces(
    monde, faux_moteur, depot_et_home_factices
):
    projet = monde.execution / ".claude" / "settings.json"
    utilisateur = monde.config / "settings.json"
    monde.preparer_puis_liberer()
    attendu, utilisateur_avant = projet.read_bytes(), utilisateur.read_bytes()
    ancien = json.loads(attendu)
    del ancien["permissions"]["disableAutoMode"]
    projet.write_text(json.dumps(ancien, indent=2) + "\n")

    with pytest.raises(Exec):
        main([*arguments(monde), REMOTE])

    assert projet.read_bytes() == attendu
    assert utilisateur.read_bytes() == utilisateur_avant


@pytest.mark.parametrize("option", [[], [REMOTE]], ids=["sans", "avec"])
def test_u1_main_ferme_les_entrees_a_distance_dans_le_seul_profil_de_sophia(
    monde, faux_moteur, depot_et_home_factices, option
):
    with pytest.raises(Exec):
        main([*arguments(monde), *option])
    ecrit = json.loads((monde.execution / ".claude" / "settings.json").read_text())
    assert ecrit["crossSessionInbound"] == "refuse"
    assert ecrit["remoteControlAtStartup"] is False
    for autre in (
        monde.lecteur / ".claude" / "settings.json",
        monde.config / "settings.json",
    ):
        texte = autre.read_text()
        assert "crossSessionInbound" not in texte
        assert "remoteControlAtStartup" not in texte


# --- U1, « toujours reparer » : un settings.json au contenu different ------------
#
# Decision de la personne du 2026-12-23 : quel que soit son CONTENU, l'ancien est garde
# a cote (`sophia-reglages-ecartes.1`), le canonique remis, une ligne ecrite, et le
# lancement continue. Restent refuses les cas qui ne sont pas un contenu.

ECARTES = "sophia-reglages-ecartes."
MIO = 2**20
VALEUR = "VALEUR-A-NE-PAS-RECOPIER"
CANONIQUE = rendre_settings_utilisateur().encode()
SOUS_ROOT = os.geteuid() == 0


def reglages_plus(**ajouts) -> bytes:
    return json.dumps({**json.loads(CANONIQUE), **ajouts}, indent=2).encode()


ECARTS = {
    "cles_du_moteur": reglages_plus(theme=VALEUR, modelSettings={VALEUR: {"e": 1}}),
    "hooks": reglages_plus(
        hooks={"Stop": [{"hooks": [{"type": "command", "command": VALEUR}]}]}
    ),
    "env": reglages_plus(env={"ANTHROPIC_BASE_URL": VALEUR}),
    "permissions": reglages_plus(permissions={"allow": ["Bash"]}),
    "acces_au_demarrage": reglages_plus(remoteControlAtStartup=True),
    "cle_inconnue": reglages_plus(**{VALEUR: VALEUR}),
    "canonique_changee": CANONIQUE.replace(b"false", b"true", 1),
    "meme_longueur": CANONIQUE.replace(b"false", b" true", 1),
    "cle_en_double": CANONIQUE.replace(b"{", b'{"syncClaudeAiSkills": true,', 1),
    "memes_donnees": json.dumps(json.loads(CANONIQUE)).encode(),
    "crlf": CANONIQUE.replace(b"\n", b"\r\n"),
    "un_octet_de_plus": CANONIQUE + b"\n",
    "un_octet_de_moins": CANONIQUE[:-1],
    "liste": b"[]",
    "json_tronque": b'{"theme": "' + VALEUR.encode(),
    "vide": b"",
    "non_utf8": b"\xff\xfe\x00" + VALEUR.encode(),
    "nul": b"\x00" * 64,
    "tres_imbrique": b'{"theme": ' + b"[" * 200_000 + b"]" * 200_000 + b"}",
    "canonique_puis_tres_gros": CANONIQUE + b" " * (17 * MIO),
}


def poser_reglages(config: Path, contenu: bytes, mode: int = 0o600) -> Path:
    config.mkdir(mode=0o700, parents=True, exist_ok=True)
    fichier = config / "settings.json"
    fichier.write_bytes(contenu)
    fichier.chmod(mode)
    return fichier


def attributs(chemin: Path) -> tuple:
    """Tout ce qu'une ecriture ou un `chmod` changerait, sans lire le contenu : le
    `ctime` ne se remet pas."""
    e = os.lstat(chemin)
    return (e.st_mode, e.st_uid, e.st_nlink, e.st_ino, e.st_size, e.st_ctime_ns)


def attributs_sous(racine: Path) -> dict[str, tuple]:
    return {str(p): attributs(p) for p in (racine, *racine.rglob("*"))}


def exiger_prive(fichier: Path, contenu: bytes):
    e = os.lstat(fichier)
    assert stat.S_ISREG(e.st_mode)
    assert (stat.S_IMODE(e.st_mode), e.st_uid, e.st_nlink) == (0o600, os.geteuid(), 1)
    assert fichier.read_bytes() == contenu


def exiger_canonique(config: Path):
    exiger_prive(config / "settings.json", CANONIQUE)


def copies(config: Path) -> dict[str, bytes]:
    """Les copies par rang (le texte apres le prefixe)."""
    return {
        p.name.removeprefix(ECARTES): p.read_bytes()
        for p in config.iterdir()
        if p.name.startswith(ECARTES)
    }


def rangs(*contenus: bytes) -> dict[str, bytes]:
    return {str(i): c for i, c in enumerate(contenus, start=1)}


def poser_copies(config: Path, *contenus: bytes):
    for rang, contenu in rangs(*contenus).items():
        copie = config / f"{ECARTES}{rang}"
        copie.write_bytes(contenu)
        copie.chmod(0o600)


def temporaires(config: Path) -> list[str]:
    return [p.name for p in config.iterdir() if p.name.startswith(PREFIXE_SETTINGS)]


def ligne_d_ecart(config: Path) -> str:
    return (
        "sophia : avertissement : config dir : reglages differents du profil, non"
        f" conserves ; copie : {config / ECARTES}1\n"
    )


class Versions:
    """La vraie lecture de version, qui note le settings.json qu'elle trouve."""

    def __init__(self, config: Path, avant=None, rendu=None):
        self.fichier = config / "settings.json"
        self.avant = avant
        self.rendu = rendu
        self.vus: list[bytes] = []

    def __call__(self, moteur, environnement, repertoire):
        self.vus.append(self.fichier.read_bytes())
        if self.avant is not None:
            self.avant()
        if self.rendu is not None:
            return self.rendu
        return lanceur.lire_version_moteur(moteur, environnement, repertoire)


def autour_du_remplacement(monkeypatch, fichier: Path, avant=None, apres=None):
    """Appelle `avant()` et `apres()` autour de tout `os.replace` vers `fichier`."""
    reel = os.replace

    def replace(source, cible, *a, **kw):
        vise = Path(os.fspath(cible)) == fichier
        if vise and avant is not None:
            avant()
        rendu = reel(source, cible, *a, **kw)
        if vise and apres is not None:
            apres()
        return rendu

    monkeypatch.setattr(os, "replace", replace)


def test_u1_ecart_les_constantes_du_contrat():
    assert lanceur.PREFIXE_ECARTES == ECARTES
    assert lanceur.NOMBRE_ECARTES == 10
    assert lanceur.TAILLE_MAX_ECARTE == MIO


# Tout contenu est repare.


@pytest.mark.parametrize("option", [[], [REMOTE]], ids=["sans", "avec"])
@pytest.mark.parametrize("cas", ECARTS)
def test_u1_ecart_tout_contenu_est_garde_remis_annonce_et_le_moteur_lance(
    monde, faux_moteur, depot_et_home_factices, capsys, cas, option
):
    contenu = ECARTS[cas]
    assert contenu != CANONIQUE
    poser_reglages(monde.config, contenu)
    versions = Versions(monde.config)
    argv = [*arguments(monde), *option]

    with pytest.raises(Exec):
        main(argv, version_moteur=versions)

    # Remis avant le premier lancement du moteur, `--version` compris.
    assert versions.vus == [CANONIQUE]
    assert [list(a) for _, a, _ in faux_moteur["exec"]] == [
        [str(monde.moteur), *option]
    ]
    exiger_canonique(monde.config)
    assert copies(monde.config) == {"1": contenu[:MIO]}
    exiger_prive(monde.config / f"{ECARTES}1", contenu[:MIO])
    assert temporaires(monde.config) == []
    sortie = capsys.readouterr()
    assert sortie.err == ligne_d_ecart(monde.config)
    assert VALEUR not in sortie.out

    # Le lancement suivant n'a plus rien a dire ni a garder.
    with pytest.raises(Exec):
        main(argv)
    assert capsys.readouterr().err == ""
    assert copies(monde.config) == {"1": contenu[:MIO]}


@pytest.mark.parametrize("cas", ECARTS)
def test_u1_ecart_la_verification_ne_juge_pas_le_contenu_et_n_ecrit_rien(monde, cas):
    poser_reglages(monde.config, ECARTS[cas])
    avant = attributs_sous(monde.racine)
    assert verifier_config(monde, monde.config) == monde.config
    assert attributs_sous(monde.racine) == avant


@pytest.mark.parametrize("mode", [0o644, 0o666, 0o640, 0o602, 0o400, 0o700, 0o4600])
def test_u1_ecart_le_mode_ne_compte_pas_et_la_copie_est_privee(
    monde, faux_moteur, depot_et_home_factices, capsys, mode
):
    fichier = poser_reglages(monde.config, ECARTS["hooks"], mode)
    assert stat.S_IMODE(os.lstat(fichier).st_mode) == mode
    with pytest.raises(Exec):
        main(arguments(monde))
    exiger_canonique(monde.config)
    exiger_prive(monde.config / f"{ECARTES}1", ECARTS["hooks"])
    assert capsys.readouterr().err == ligne_d_ecart(monde.config)


def test_u1_ecart_un_lien_dur_garde_contenu_et_mode_sous_son_autre_nom(
    monde, faux_moteur, depot_et_home_factices
):
    fichier = poser_reglages(monde.config, ECARTS["env"], 0o644)
    autre = monde.racine / "second_nom"
    os.link(fichier, autre)
    inode = os.lstat(autre).st_ino
    with pytest.raises(Exec):
        main(arguments(monde))
    exiger_canonique(monde.config)
    exiger_prive(monde.config / f"{ECARTES}1", ECARTS["env"])
    e = os.lstat(autre)
    assert (stat.S_IMODE(e.st_mode), e.st_nlink, e.st_ino) == (0o644, 1, inode)
    assert autre.read_bytes() == ECARTS["env"]


@pytest.mark.parametrize("forme", ["0644", "0400", "deux_noms", "absent"])
def test_u1_ecart_un_canonique_ou_un_absent_ne_laisse_ni_copie_ni_ligne(
    monde, faux_moteur, depot_et_home_factices, capsys, forme
):
    if forme != "absent":
        mode = 0o600 if forme == "deux_noms" else int(forme, 8)
        fichier = poser_reglages(monde.config, CANONIQUE, mode)
        if forme == "deux_noms":
            os.link(fichier, monde.racine / "second_nom")
    with pytest.raises(Exec):
        main(arguments(monde))
    assert capsys.readouterr().err == ""
    assert copies(monde.config) == {}
    exiger_canonique(monde.config)


# La copie : bornee, tournante, sans doublon.


@pytest.mark.parametrize("taille", [MIO - 1, MIO, MIO + 1])
def test_u1_ecart_la_copie_est_tronquee_a_un_mio_exactement(config_bs, taille):
    contenu = (bytes(range(1, 252)) * (taille // 251 + 1))[:taille]
    poser_reglages(config_bs, contenu)
    remettre_settings(config_bs, CANONIQUE.decode())
    assert copies(config_bs) == {"1": contenu[:MIO]}


def test_u1_ecart_un_fichier_demesure_n_est_pas_lu_en_entier(config_bs):
    """2 Gio creux : au plus la borne de la copie passe en memoire."""
    fichier = poser_reglages(config_bs, b"{")
    os.truncate(fichier, 2 * 2**30)
    tracemalloc.start()
    try:
        remettre_settings(config_bs, CANONIQUE.decode())
        pointe = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert pointe < 16 * MIO
    exiger_canonique(config_bs)
    assert copies(config_bs) == {"1": b"{" + b"\0" * (MIO - 1)}


def test_u1_ecart_dix_copies_au_plus_la_plus_recente_en_un(config_bs):
    gardees: list[bytes] = []
    for i in range(13):
        contenu = b'{"n": %d}' % i
        poser_reglages(config_bs, contenu)
        rendu = remettre_settings(config_bs, CANONIQUE.decode())
        assert rendu == config_bs / f"{ECARTES}1"
        gardees = [contenu, *gardees][:10]
        assert copies(config_bs) == rangs(*gardees)
        exiger_canonique(config_bs)
    for rang in range(1, 11):
        exiger_prive(config_bs / f"{ECARTES}{rang}", gardees[rang - 1])


def test_u1_ecart_les_copies_reculent_jusqu_au_premier_rang_libre(config_bs):
    poser_copies(config_bs, b"a", b"b", b"trou", b"d")
    (config_bs / f"{ECARTES}3").unlink()
    quatrieme = attributs(config_bs / f"{ECARTES}4")
    poser_reglages(config_bs, b"neuf")
    remettre_settings(config_bs, CANONIQUE.decode())
    assert copies(config_bs) == rangs(b"neuf", b"a", b"b", b"d")
    assert attributs(config_bs / f"{ECARTES}4") == quatrieme


@pytest.mark.parametrize("cas", ["hooks", "vide", "canonique_puis_tres_gros"])
def test_u1_ecart_un_contenu_egal_a_la_derniere_copie_n_en_chasse_aucune(
    config_bs, cas
):
    anciennes = [b"%d" % i for i in range(9)]
    poser_copies(config_bs, ECARTS[cas][:MIO], *anciennes)
    (config_bs / f"{ECARTES}1").chmod(0o644)
    for _ in range(3):
        poser_reglages(config_bs, ECARTS[cas])
        assert (
            remettre_settings(config_bs, CANONIQUE.decode())
            == config_bs / f"{ECARTES}1"
        )
        assert copies(config_bs) == rangs(ECARTS[cas][:MIO], *anciennes)
    # Reecrite, donc privee de nouveau.
    exiger_prive(config_bs / f"{ECARTES}1", ECARTS[cas][:MIO])


def test_u1_ecart_un_contenu_egal_a_une_copie_plus_ancienne_est_garde_en_un(config_bs):
    poser_copies(config_bs, b"a", b"b")
    poser_reglages(config_bs, b"b")
    remettre_settings(config_bs, CANONIQUE.decode())
    assert copies(config_bs) == rangs(b"b", b"a", b"b")


def test_u1_ecart_une_copie_en_lien_n_est_ni_suivie_ni_ecrite(config_bs, tmp_path):
    """Un lien pose au rang 1, vers un fichier de meme contenu : la cible n'est pas
    touchee, et la copie est un vrai fichier."""
    cible = tmp_path / "precieux"
    cible.write_bytes(b"neuf")
    avant = attributs(cible)
    (config_bs / f"{ECARTES}1").symlink_to(cible)
    poser_reglages(config_bs, b"neuf")
    remettre_settings(config_bs, CANONIQUE.decode())
    assert attributs(cible) == avant
    exiger_prive(config_bs / f"{ECARTES}1", b"neuf")
    exiger_canonique(config_bs)


# Ce qui n'est pas un contenu reste refuse, sans aucun effet.


def _autre_compte(monkeypatch, fichier: Path):
    """`fstat` rend un autre proprietaire pour ce seul fichier : un vrai `chown`
    demanderait root."""
    inode, reel = os.lstat(fichier).st_ino, os.fstat

    def fstat(fd):
        e = reel(fd)
        if e.st_ino != inode:
            return e
        champs = list(e)
        champs[stat.ST_UID] = os.geteuid() + 1
        return os.stat_result(champs)

    monkeypatch.setattr(os, "fstat", fstat)


def poser_non_contenu(monkeypatch, config: Path, ailleurs: Path, forme: str) -> str:
    """Pose un settings.json qui n'est pas un fichier ordinaire du compte et rend le
    debut du refus attendu. Le contenu vise est canonique : seule la forme refuse."""
    fichier = config / "settings.json"
    if forme == "lien":
        cible = poser_reglages(ailleurs, CANONIQUE)
        fichier.symlink_to(cible)
        return "lien symbolique"
    if forme == "lien_casse":
        fichier.symlink_to(ailleurs / "absent")
        return "lien symbolique"
    if forme == "repertoire":
        fichier.mkdir()
    elif forme == "fifo":
        os.mkfifo(fichier)
    elif forme == "socket":
        # Nom relatif au repertoire : la longueur d'une adresse AF_UNIX est bornee.
        with socket.socket(socket.AF_UNIX) as prise, _bs_fd(config) as fd:
            prise.bind(f"/proc/self/fd/{fd}/settings.json")
    elif forme == "illisible":
        poser_reglages(config, CANONIQUE, 0o200)
    else:
        assert forme == "autre_compte"
        _autre_compte(monkeypatch, poser_reglages(config, CANONIQUE))
        return "reglages d'un autre compte"
    return "reglages illisibles"


NON_CONTENUS = [
    "lien",
    "lien_casse",
    "repertoire",
    "fifo",
    "socket",
    pytest.param(
        "illisible",
        marks=pytest.mark.skipif(SOUS_ROOT, reason="root ignore les permissions"),
    ),
    "autre_compte",
]


@pytest.mark.parametrize("option", [[], [REMOTE]], ids=["sans", "avec"])
@pytest.mark.parametrize("forme", NON_CONTENUS)
def test_u1_ecart_ce_qui_n_est_pas_un_contenu_est_refuse_sans_effet(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, capsys, forme, option
):
    attendu = poser_non_contenu(
        monkeypatch, monde.config, monde.racine / "ailleurs", forme
    )
    versions = Versions(monde.config)
    avant = attributs_sous(monde.racine)
    with delai():
        code = main([*arguments(monde), *option], version_moteur=versions)
    erreur = capsys.readouterr().err
    assert code == 1
    assert erreur.startswith(f"sophia : {attendu}")
    assert str(monde.config / "settings.json") in erreur
    assert "avertissement" not in erreur
    assert versions.vus == [] and faux_moteur["exec"] == []
    assert attributs_sous(monde.racine) == avant


@pytest.mark.parametrize("forme", NON_CONTENUS)
def test_u1_ecart_remettre_refuse_ce_qui_n_est_pas_un_contenu(
    config_bs, tmp_path, monkeypatch, forme
):
    attendu = poser_non_contenu(monkeypatch, config_bs, tmp_path / "ailleurs", forme)
    avant = attributs_sous(tmp_path)
    gc.collect()  # voir le commentaire de tete
    fds = _bs_fds()
    with delai(), pytest.raises(LancementRefuse, match=f"^{attendu}"):
        remettre_settings(config_bs, CANONIQUE.decode())
    assert _bs_fds() == fds
    assert attributs_sous(tmp_path) == avant


REFUS_AVANT_ECRITURE = {
    "marqueur": lambda m: poser(m.srv, ".git"),
    "moteur_absent": lambda m: m.moteur.unlink(),
    "valeurs_absentes": lambda m: m.valeurs.unlink(),
    "extensions": lambda m: (m.config / "CLAUDE.md").write_text("x"),
    "etat_historique": lambda m: (m.config / ".config.json").write_text('{"a": 1}'),
}


@pytest.mark.parametrize("cas", REFUS_AVANT_ECRITURE)
def test_u1_ecart_un_autre_refus_vient_avant_la_remise(
    monde, faux_moteur, depot_et_home_factices, capsys, cas
):
    poser_reglages(monde.config, ECARTS["hooks"])
    REFUS_AVANT_ECRITURE[cas](monde)
    avant = attributs_sous(monde.racine)
    assert main(arguments(monde)) == 1
    assert "reglages differents" not in capsys.readouterr().err
    assert faux_moteur["exec"] == []
    assert attributs_sous(monde.racine) == avant


@pytest.mark.parametrize("tenu", ["sophia", "lecteur"])
def test_u1_ecart_une_session_ou_une_lecture_en_cours_laisse_le_fichier_intact(
    monde, faux_moteur, depot_et_home_factices, capsys, tenu
):
    fichier = poser_reglages(monde.config, ECARTS["hooks"])
    avant = attributs(fichier)
    verrou = prendre_verrou(monde.execution if tenu == "sophia" else monde.lecteur)
    try:
        assert main(arguments(monde)) == 1
    finally:
        os.close(verrou)
    assert "reglages differents" not in capsys.readouterr().err
    assert faux_moteur["exec"] == []
    assert attributs(fichier) == avant
    assert copies(monde.config) == {}


def test_u1_ecart_le_verrou_du_config_dir_tenu_refuse_fichier_intact(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, capsys
):
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    fichier = poser_reglages(monde.config, ECARTS["hooks"])
    avant = attributs(fichier)
    porteur = _bs_tenir_ici(monde.config)
    try:
        assert main(arguments(monde)) == 1
    finally:
        os.close(porteur)
    assert "reglages differents" not in capsys.readouterr().err
    assert faux_moteur["exec"] == []
    assert attributs(fichier) == avant
    assert copies(monde.config) == {}


# La remise : d'un bloc, sous le verrou, puis comparee.


def test_u1_ecart_la_copie_precede_un_remplacement_d_un_bloc_sous_le_verrou(
    monde, faux_moteur, depot_et_home_factices, monkeypatch
):
    fichier = poser_reglages(monde.config, ECARTS["hooks"])
    vus = []

    def noter():
        vus.append(
            (_bs_libre(monde.config), fichier.read_bytes(), copies(monde.config))
        )

    autour_du_remplacement(monkeypatch, fichier, avant=noter, apres=noter)
    with pytest.raises(Exec):
        main(arguments(monde))
    gardee = {"1": ECARTS["hooks"]}
    assert vus == [(False, ECARTS["hooks"], gardee), (False, CANONIQUE, gardee)]


def reecrire(fichier: Path, forme: str):
    if forme == "supprime":
        fichier.unlink()
    elif forme == "lien":
        fichier.rename(fichier.parent.parent / "deplace.json")
        fichier.symlink_to(fichier.parent.parent / "deplace.json")
    else:
        fichier.write_bytes(ECARTS[forme])


FORMES_TARDIVES = ["hooks", "meme_longueur", "un_octet_de_plus", "supprime", "lien"]


@pytest.mark.parametrize("ecart", [True, False], ids=["ecart", "canonique"])
@pytest.mark.parametrize("forme", FORMES_TARDIVES)
def test_u1_ecart_reecrit_juste_apres_la_remise_refuse_avant_version(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, capsys, forme, ecart
):
    """Le moteur ne prend pas le verrou du config dir : ce qu'il y ecrit entre la remise
    et la comparaison ne doit pas etre lance."""
    fichier = poser_reglages(monde.config, ECARTS["env"] if ecart else CANONIQUE)
    autour_du_remplacement(monkeypatch, fichier, apres=lambda: reecrire(fichier, forme))
    versions = Versions(monde.config)
    assert main(arguments(monde), version_moteur=versions) == 1
    erreur = capsys.readouterr().err
    attendu = "lien symbolique" if forme == "lien" else "reglages changes pendant le"
    assert attendu in erreur
    assert erreur.count(ligne_d_ecart(monde.config)) == ecart
    assert versions.vus == [] and faux_moteur["exec"] == []
    assert _bs_libre(monde.config)


@pytest.mark.parametrize("forme", FORMES_TARDIVES)
def test_u1_ecart_reecrit_pendant_version_refuse_avant_l_exec(
    monde, faux_moteur, depot_et_home_factices, capsys, forme
):
    fichier = poser_reglages(monde.config, CANONIQUE)
    versions = Versions(monde.config, avant=lambda: reecrire(fichier, forme))
    assert main(arguments(monde), version_moteur=versions) == 1
    erreur = capsys.readouterr().err
    attendu = "lien symbolique" if forme == "lien" else "reglages changes pendant le"
    assert attendu in erreur
    assert "avertissement" not in erreur
    assert versions.vus == [CANONIQUE] and faux_moteur["exec"] == []


# L'avertissement : verrous liberes, jamais perdu, jamais bloquant.


class SondeVerrous:
    """stderr qui note, a chaque ecriture, quels verrous sont libres. `config` a `None` :
    le verrou du config dir n'est pas sonde."""

    def __init__(self, monde, config: Path | None):
        self.config = config
        self.fichiers = (monde.lecteur / VERROU, monde.execution / VERROU)
        self.texte = ""
        self.libres: set[tuple] = set()

    @staticmethod
    def _libre(fichier: Path) -> bool:
        with open(fichier, "rb") as f:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        return True

    def write(self, texte: str) -> int:
        config = True if self.config is None else _bs_libre(self.config)
        if "avertissement" in texte:
            self.libres.add((config, *map(self._libre, self.fichiers)))
        self.texte += texte
        return len(texte)

    def flush(self) -> None:
        pass


# Config dir et Lecteur libres, execution de Sophia tenue.
LIBRES_SAUF_SOPHIA = {(True, True, False)}


@pytest.mark.parametrize("issue", ["lance", "refuse"])
def test_u1_ecart_les_avertissements_s_ecrivent_verrou_du_lecteur_libere(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, issue
):
    poser_reglages(monde.config, ECARTS["hooks"])
    _bs_poser(monde.config, f"{PREFIXE_SETTINGS}abcdefgh")
    sonde = SondeVerrous(monde, monde.config)
    versions = Versions(
        monde.config, rendu=None if issue == "lance" else "2.1.1 (Claude Code)"
    )
    monkeypatch.setattr(sys, "stderr", sonde)
    if issue == "lance":
        with pytest.raises(Exec):
            main(arguments(monde), version_moteur=versions)
    else:
        assert main(arguments(monde), version_moteur=versions) == 1
        assert faux_moteur["exec"] == []
    monkeypatch.undo()
    lignes = sonde.texte.splitlines(keepends=True)
    avertissements = [ligne for ligne in lignes if "avertissement" in ligne]
    assert sorted(avertissements) == sorted(
        [
            (
                "sophia : avertissement : config dir : 1 .sophia-settings-* orphelin(s)"
                " retire(s)\n"
            ),
            ligne_d_ecart(monde.config),
        ]
    )
    assert len(lignes) == (2 if issue == "lance" else 3)
    assert sonde.libres == LIBRES_SAUF_SOPHIA
    exiger_canonique(monde.config)


def test_u1_ecart_la_liberation_en_echec_s_annonce_verrou_du_lecteur_libere(
    monde, faux_moteur, depot_et_home_factices, monkeypatch
):
    sonde = SondeVerrous(monde, None)
    _bs_instrumenter_verrou(monkeypatch, monde.config, OSError(errno.EIO, "panne"))
    monkeypatch.setattr(sys, "stderr", sonde)
    with pytest.raises(Exec):
        main(arguments(monde))
    monkeypatch.undo()
    assert "liberation du verrou en echec" in sonde.texte
    assert sonde.libres == LIBRES_SAUF_SOPHIA


@pytest.mark.parametrize(
    "etape", ["ecrire_profil_lecteur", "preparer_journal", "version"]
)
def test_u1_ecart_un_refus_apres_la_remise_annonce_une_fois_la_copie(
    monde, faux_moteur, depot_et_home_factices, capsys, etape
):
    poser_reglages(monde.config, ECARTS["hooks"])

    def panne(*_a, **_kw):
        raise LancementRefuse("refus injecte")

    kw = {"version_moteur": panne} if etape == "version" else {}
    with pytest.MonkeyPatch.context() as mp:
        if etape != "version":
            mp.setattr(lanceur, etape, panne)
        assert main(arguments(monde), **kw) == 1
    assert capsys.readouterr().err == (
        ligne_d_ecart(monde.config) + "sophia : refus injecte\n"
    )
    assert faux_moteur["exec"] == []
    exiger_canonique(monde.config)
    # Deja annonce : le lancement suivant est muet.
    monde.preparer_puis_liberer()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("forme", ["aucun", "ferme", "casse"])
def test_u1_ecart_un_stderr_inutilisable_n_arrete_pas_le_lancement(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, forme
):
    poser_reglages(monde.config, ECARTS["hooks"])

    class Casse:
        def write(self, _):
            raise BrokenPipeError(errno.EPIPE, "tube ferme")

        def flush(self):
            raise BrokenPipeError(errno.EPIPE, "tube ferme")

    if forme == "ferme":
        flux = open(os.devnull, "w")  # noqa: SIM115
        flux.close()
    else:
        flux = None if forme == "aucun" else Casse()
    monkeypatch.setattr(sys, "stderr", flux)
    with pytest.raises(Exec):
        main(arguments(monde))
    exiger_canonique(monde.config)
    assert copies(monde.config) == {"1": ECARTS["hooks"]}


def test_u1_ecart_ecrire_profil_remet_ses_lignes_a_avertir(monde, monkeypatch, capfd):
    poser_reglages(monde.config, ECARTS["hooks"])
    _bs_poser(monde.config, f"{PREFIXE_SETTINGS}abcdefgh")
    _bs_instrumenter_verrou(monkeypatch, monde.config, OSError(errno.EIO, "panne"))
    recus = []
    ecrire_profil(monde.execution, monde.config, rendre_profil(), avertir=recus.append)
    monkeypatch.undo()
    assert len(recus) == 3
    assert f"1 {PREFIXE_SETTINGS}* orphelin(s) retire(s)" in recus
    assert (
        "reglages differents du profil, non conserves ; copie :"
        f" {monde.config / ECARTES}1"
    ) in recus
    assert any(r.startswith("liberation du verrou en echec") for r in recus)
    assert tuple(capfd.readouterr()) == ("", "")


def test_u1_ecart_ecrire_profil_ecrit_sur_stderr_par_defaut(monde, monkeypatch):
    poser_reglages(monde.config, ECARTS["hooks"])
    sonde = _BsStderrSonde(monde.config)
    monkeypatch.setattr(sys, "stderr", sonde)
    ecrire_profil(monde.execution, monde.config, rendre_profil())
    monkeypatch.undo()
    assert sonde.texte == ligne_d_ecart(monde.config)
    assert sonde.libre and all(sonde.libre)


@pytest.mark.parametrize(
    "balayage",
    [Balayage(2, 0, None), Balayage(1, 1, errno.EIO), Balayage(0, 1, 5, True)],
    ids=["retires", "melange", "liste"],
)
def test_u1_ecart_avertir_balayage_remet_les_memes_lignes_a_avertir(capsys, balayage):
    avertir_balayage(balayage)
    lignes = capsys.readouterr().err.splitlines()
    recus = []
    avertir_balayage(balayage, recus.append)
    assert recus
    assert [f"sophia : avertissement : config dir : {r}" for r in recus] == lignes
    assert capsys.readouterr().err == ""


# Pannes : l'ancien fichier entier ou le canonique, a chaque instant.

ANCIENNES = [b"copie-a", b"copie-b", b"copie-c"]
PLEINES = [b"copie-%d" % i for i in range(10)]


def casser(monkeypatch, config: Path, etape: str, erreur: BaseException):
    """Une seule operation du config dir echoue. `recul_N` : le recul de la copie N ;
    `copie_*`, `remise_*` : le temporaire a moitie ecrit (disque plein), ou son
    remplacement."""
    if etape.startswith("recul_"):
        source_en_panne = config / f"{ECARTES}{etape.removeprefix('recul_')}"
    else:
        source_en_panne = None
    cible_en_panne = {
        "copie_remplacement": config / f"{ECARTES}1",
        "remise_remplacement": config / "settings.json",
    }.get(etape)
    reel_replace, reel_fsync = os.replace, os.fsync

    def replace(source, cible, *a, **kw):
        if source_en_panne == Path(os.fspath(source)):
            raise erreur
        if cible_en_panne == Path(os.fspath(cible)):
            raise erreur
        return reel_replace(source, cible, *a, **kw)

    def fsync(fd):
        chemin = Path(os.readlink(f"/proc/self/fd/{fd}"))
        if chemin.parent == config and etape.endswith("_ecriture"):
            remise = chemin.read_bytes() == CANONIQUE
            if remise == etape.startswith("remise"):
                os.ftruncate(fd, 5)
                raise erreur
        return reel_fsync(fd)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "fsync", fsync)


ETAPES = [
    "recul_3",
    "recul_2",
    "recul_1",
    "copie_ecriture",
    "copie_remplacement",
    "remise_ecriture",
    "remise_remplacement",
]


@pytest.mark.parametrize("etape", ETAPES)
def test_u1_ecart_une_panne_refuse_sans_rien_perdre_puis_le_lancement_suivant_repare(
    monde, faux_moteur, depot_et_home_factices, capsys, etape
):
    fichier = poser_reglages(monde.config, ECARTS["hooks"])
    poser_copies(monde.config, *ANCIENNES)
    avant = attributs(fichier)
    with pytest.MonkeyPatch.context() as mp:
        casser(mp, monde.config, etape, OSError(errno.ENOSPC, "disque plein"))
        assert main(arguments(monde)) == 1
    erreur = capsys.readouterr().err
    assert "disque plein" in erreur
    # Annoncee des qu'elle existe, pas avant.
    copiee = etape.startswith("remise")
    assert erreur.count(ligne_d_ecart(monde.config)) == copiee
    assert erreur.count("reglages differents") == copiee
    assert faux_moteur["exec"] == []
    assert attributs(fichier) == avant
    assert fichier.read_bytes() == ECARTS["hooks"]
    assert set(ANCIENNES) <= set(copies(monde.config).values())
    assert temporaires(monde.config) == []
    assert _bs_libre(monde.config)

    with pytest.raises(Exec):
        main(arguments(monde))
    assert capsys.readouterr().err == ligne_d_ecart(monde.config)
    exiger_canonique(monde.config)
    assert copies(monde.config) == rangs(ECARTS["hooks"], *ANCIENNES)


@pytest.mark.parametrize("etape", ETAPES)
@pytest.mark.parametrize(
    "erreur",
    [OSError(errno.ENOSPC, "disque plein"), MemoryError(), KeyboardInterrupt()],
    ids=["disque", "memoire", "interruption"],
)
def test_u1_ecart_remettre_en_panne_propage_sans_rien_perdre(config_bs, etape, erreur):
    fichier = poser_reglages(config_bs, ECARTS["hooks"])
    poser_copies(config_bs, *ANCIENNES)
    avant = attributs(fichier)
    gc.collect()  # voir le commentaire de tete
    fds = _bs_fds()
    with pytest.MonkeyPatch.context() as mp:
        casser(mp, config_bs, etape, erreur)
        with pytest.raises(type(erreur)) as info:
            remettre_settings(config_bs, CANONIQUE.decode())
    assert info.value is erreur
    assert _bs_fds() == fds
    assert attributs(fichier) == avant
    assert set(ANCIENNES) <= set(copies(config_bs).values())
    assert temporaires(config_bs) == []
    assert _bs_libre(config_bs)
    remettre_settings(config_bs, CANONIQUE.decode())
    exiger_canonique(config_bs)
    assert copies(config_bs) == rangs(ECARTS["hooks"], *ANCIENNES)


def mourir_avant(n: int, config: Path, action) -> bool:
    """`action` dans un processus tue sans menage juste avant sa n-ieme operation sur
    `config` (creation d'un temporaire, `fsync`, remplacement) : aucun `finally` ne
    passe, comme sous SIGKILL. Vrai si elle a fini avant."""
    pid = os.fork()
    if pid == 0:
        code = 3
        try:
            faites = 0

            def compter(reel, vise):
                def appel(*a, **kw):
                    nonlocal faites
                    if vise(*a, **kw):
                        faites += 1
                        if faites == n:
                            os._exit(9)
                    return reel(*a, **kw)

                return appel

            os.replace = compter(
                os.replace, lambda _s, c, *a, **kw: Path(c).parent == config
            )
            os.fsync = compter(
                os.fsync,
                lambda fd: Path(os.readlink(f"/proc/self/fd/{fd}")).parent == config,
            )
            tempfile.mkstemp = compter(
                tempfile.mkstemp, lambda *a, **kw: Path(kw["dir"]) == config
            )
            action()
            code = 0
        finally:
            os._exit(code)
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert code in (0, 9)
    return code == 0


@pytest.mark.parametrize("voie", ["remettre", "ecrire_profil"])
@pytest.mark.parametrize("copies_avant", [[], ANCIENNES, PLEINES], ids=len)
def test_u1_ecart_un_arret_brutal_a_chaque_etape_se_reprend(
    tmp_path, capsys, voie, copies_avant
):
    ancien = ECARTS["hooks"]
    for n in range(1, 100):
        config, execution = tmp_path / f"c{n}", tmp_path / f"x{n}"
        fichier = poser_reglages(config, ancien)
        poser_copies(config, *copies_avant)

        def profil(execution=execution, config=config):
            ecrire_profil(execution, config, rendre_profil())

        def remettre(config=config):
            remettre_settings(config, CANONIQUE.decode())

        fini = mourir_avant(n, config, remettre if voie == "remettre" else profil)

        # L'instant de l'arret : un fichier entier, et l'ancien quelque part.
        trouve = fichier.read_bytes()
        assert trouve in (ancien, CANONIQUE)
        assert ancien in (trouve, *copies(config).values())
        assert set(copies_avant[:9]) <= set(copies(config).values())

        profil()
        exiger_canonique(config)
        assert copies(config) == rangs(*[ancien, *copies_avant][:10])
        assert temporaires(config) == []
        if fini:
            break
    # Deux temporaires crees, ecrits et poses, plus un recul par copie.
    assert n > 6 + min(len(copies_avant), 9)


def test_u1_ecart_un_temporaire_orphelin_ne_bloque_pas(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    poser_reglages(monde.config, ECARTS["hooks"])
    _bs_poser(monde.config, f"{PREFIXE_SETTINGS}abcdefgh")
    with pytest.raises(Exec):
        main(arguments(monde))
    exiger_canonique(monde.config)
    assert temporaires(monde.config) == []
    assert ligne_d_ecart(monde.config) in capsys.readouterr().err


# `remettre_settings` : la remise du Lecteur, muette.


def test_u1_ecart_remettre_agit_sous_le_verrou_et_se_tait(
    config_bs, monkeypatch, capfd
):
    fichier = poser_reglages(config_bs, ECARTS["hooks"])
    libres = []
    autour_du_remplacement(
        monkeypatch, fichier, avant=lambda: libres.append(_bs_libre(config_bs))
    )
    gc.collect()  # voir le commentaire de tete
    fds = _bs_fds()
    assert remettre_settings(config_bs, CANONIQUE.decode()) == config_bs / f"{ECARTES}1"
    assert _bs_fds() == fds
    assert libres == [False]
    assert _bs_libre(config_bs)
    exiger_canonique(config_bs)
    assert copies(config_bs) == {"1": ECARTS["hooks"]}
    assert remettre_settings(config_bs, CANONIQUE.decode()) is None
    assert copies(config_bs) == {"1": ECARTS["hooks"]}
    assert tuple(capfd.readouterr()) == ("", "")


@pytest.mark.parametrize("forme", ["0600", "0644", "deux_noms", "absent"])
def test_u1_ecart_remettre_n_ecrit_rien_ni_n_attend_si_rien_ne_differe(
    config_bs, tmp_path, monkeypatch, forme
):
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    if forme != "absent":
        mode = 0o644 if forme == "0644" else 0o600
        fichier = poser_reglages(config_bs, CANONIQUE, mode)
        if forme == "deux_noms":
            os.link(fichier, tmp_path / "second_nom")
    avant = attributs_sous(tmp_path)
    porteur = _bs_tenir_ici(config_bs)
    try:
        assert remettre_settings(config_bs, CANONIQUE.decode()) is None
    finally:
        os.close(porteur)
    assert attributs_sous(tmp_path) == avant


def test_u1_ecart_remettre_refuse_si_le_verrou_est_tenu(config_bs, monkeypatch):
    monkeypatch.setattr(lanceur, "ATTENTE_CONFIG_S", 0.0)
    poser_reglages(config_bs, ECARTS["hooks"])
    avant = attributs_sous(config_bs)
    porteur = _bs_tenir_ici(config_bs)
    try:
        with pytest.raises(VerrouTenu):
            remettre_settings(config_bs, CANONIQUE.decode())
    finally:
        os.close(porteur)
    assert attributs_sous(config_bs) == avant


@pytest.mark.parametrize("devenu", ["env", "canonique", "absent", "lien"])
def test_u1_ecart_remettre_relit_le_fichier_sous_le_verrou(
    config_bs, tmp_path, monkeypatch, devenu
):
    """Le fichier change pendant l'attente du verrou : seul compte ce qu'il est
    ensuite."""
    fichier = poser_reglages(config_bs, ECARTS["hooks"])
    ailleurs = tmp_path / "ailleurs.json"
    reel, apres = lanceur.verrouiller_config_dir, []

    def verrouiller(*a, **kw):
        fd = reel(*a, **kw)
        if devenu == "absent":
            fichier.unlink()
        elif devenu == "lien":
            fichier.rename(ailleurs)
            fichier.symlink_to(ailleurs)
        else:
            poser_reglages(config_bs, ECARTS.get(devenu, CANONIQUE))
        apres.append(attributs_sous(tmp_path))
        return fd

    monkeypatch.setattr(lanceur, "verrouiller_config_dir", verrouiller)
    if devenu == "env":
        assert remettre_settings(config_bs, CANONIQUE.decode()) is not None
        assert copies(config_bs) == {"1": ECARTS["env"]}
        exiger_canonique(config_bs)
        return
    if devenu == "lien":
        with pytest.raises(LancementRefuse, match="lien symbolique"):
            remettre_settings(config_bs, CANONIQUE.decode())
    else:
        assert remettre_settings(config_bs, CANONIQUE.decode()) is None
    assert apres == [attributs_sous(tmp_path)]
    assert _bs_libre(config_bs)


# Un repertoire sous un nom de copie ne compte pas parmi les rangs (H3-1).

TOUS_LES_RANGS = tuple(range(1, 11))


def poser_repertoires_de_copie(config: Path, *numeros: int) -> list[Path]:
    """Non vides : ni remplacables par `os.replace` ni effacables par megarde."""
    poses = []
    for rang in numeros:
        repertoire = config / f"{ECARTES}{rang}"
        repertoire.mkdir(mode=0o700)
        (repertoire / "temoin").write_bytes(b"temoin")
        poses.append(repertoire)
    return poses


def copies_hors_repertoires(config: Path) -> dict[int, bytes]:
    return {
        int(p.name.removeprefix(ECARTES)): p.read_bytes()
        for p in config.iterdir()
        if p.name.startswith(ECARTES) and not p.is_dir()
    }


def attributs_des(repertoires: list[Path]) -> list[dict]:
    return [attributs_sous(r) for r in repertoires]


@pytest.mark.parametrize("remplis", [True, False], ids=["pleins", "vides"])
@pytest.mark.parametrize(
    "numeros",
    [(1,), (9,), (10,), (1, 10), (1, 2, 3), TOUS_LES_RANGS[1:], TOUS_LES_RANGS[:-1]],
    ids=["en_1", "en_9", "en_10", "aux_bouts", "en_tete", "seul_1", "seul_10"],
)
def test_u1_ecart_un_repertoire_n_est_pas_un_rang(config_bs, numeros, remplis):
    libres = [r for r in TOUS_LES_RANGS if r not in numeros]
    repertoires = poser_repertoires_de_copie(config_bs, *numeros)
    anciennes = [b"ancienne %d" % r for r in libres] if remplis else []
    for rang, contenu in zip(libres, anciennes):
        (config_bs / f"{ECARTES}{rang}").write_bytes(contenu)
    avant = attributs_des(repertoires)
    poser_reglages(config_bs, b"neuf")

    rendu = remettre_settings(config_bs, CANONIQUE.decode())

    assert rendu == config_bs / f"{ECARTES}{libres[0]}"
    attendues = [b"neuf", *anciennes][: len(libres)]
    assert copies_hors_repertoires(config_bs) == dict(zip(libres, attendues))
    assert attributs_des(repertoires) == avant
    exiger_canonique(config_bs)


def test_u1_ecart_le_recul_saute_un_repertoire_et_s_arrete_au_rang_libre(config_bs):
    (config_bs / f"{ECARTES}1").write_bytes(b"a")
    (config_bs / f"{ECARTES}4").write_bytes(b"d")
    repertoires = poser_repertoires_de_copie(config_bs, 2)
    avant = attributs_des(repertoires)
    quatrieme = attributs(config_bs / f"{ECARTES}4")
    poser_reglages(config_bs, b"neuf")
    remettre_settings(config_bs, CANONIQUE.decode())
    assert copies_hors_repertoires(config_bs) == {1: b"neuf", 3: b"a", 4: b"d"}
    assert attributs(config_bs / f"{ECARTES}4") == quatrieme
    assert attributs_des(repertoires) == avant


def test_u1_ecart_le_doublon_se_juge_sur_le_premier_rang_hors_repertoire(config_bs):
    poser_repertoires_de_copie(config_bs, 1)
    (config_bs / f"{ECARTES}2").write_bytes(b"meme")
    (config_bs / f"{ECARTES}3").write_bytes(b"autre")
    poser_reglages(config_bs, b"meme")
    assert remettre_settings(config_bs, CANONIQUE.decode()) == (
        config_bs / f"{ECARTES}2"
    )
    assert copies_hors_repertoires(config_bs) == {2: b"meme", 3: b"autre"}


@pytest.mark.parametrize("rang", [1, 10])
def test_u1_ecart_un_lien_vers_un_repertoire_reste_un_rang(config_bs, tmp_path, rang):
    cible = tmp_path / "cible"
    cible.mkdir()
    (cible / "temoin").write_bytes(b"temoin")
    for autre in TOUS_LES_RANGS:
        if autre != rang:
            (config_bs / f"{ECARTES}{autre}").write_bytes(b"%d" % autre)
    (config_bs / f"{ECARTES}{rang}").symlink_to(cible)
    avant = attributs_sous(cible)
    poser_reglages(config_bs, b"neuf")
    assert remettre_settings(config_bs, CANONIQUE.decode()) == (
        config_bs / f"{ECARTES}1"
    )
    assert attributs_sous(cible) == avant
    exiger_prive(config_bs / f"{ECARTES}1", b"neuf")
    if rang == 1:
        assert (config_bs / f"{ECARTES}2").is_symlink()
    else:
        # Le dernier rang : le plus ancien, chasse par le neuvieme.
        dernier = config_bs / f"{ECARTES}10"
        assert not dernier.is_symlink() and dernier.read_bytes() == b"9"


@pytest.mark.parametrize("numeros", [(1,), (1, 2)], ids=["en_2", "en_3"])
def test_u1_ecart_l_avertissement_donne_le_rang_reellement_ecrit(
    monde, faux_moteur, depot_et_home_factices, capsys, numeros
):
    poser_reglages(monde.config, ECARTS["hooks"])
    poser_repertoires_de_copie(monde.config, *numeros)
    with pytest.raises(Exec):
        main(arguments(monde))
    copie = monde.config / f"{ECARTES}{len(numeros) + 1}"
    assert capsys.readouterr().err == (
        "sophia : avertissement : config dir : reglages differents du profil, non"
        f" conserves ; copie : {copie}\n"
    )
    exiger_prive(copie, ECARTS["hooks"])


def test_u1_ecart_dix_repertoires_remettre_refuse_sans_rien_ecrire(config_bs):
    poser_repertoires_de_copie(config_bs, *TOUS_LES_RANGS)
    poser_reglages(config_bs, ECARTS["hooks"])
    avant = attributs_sous(config_bs)
    with pytest.raises(LancementRefuse, match="reglages ecartes impossibles a garder"):
        remettre_settings(config_bs, CANONIQUE.decode())
    assert attributs_sous(config_bs) == avant
    assert _bs_libre(config_bs)


def test_u1_ecart_dix_repertoires_et_un_canonique_ne_refusent_rien(
    monde, faux_moteur, depot_et_home_factices, capsys
):
    poser_reglages(monde.config, CANONIQUE)
    poser_repertoires_de_copie(monde.config, *TOUS_LES_RANGS)
    with pytest.raises(Exec):
        main(arguments(monde))
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("retire", [1, 5, 10])
def test_u1_ecart_dix_repertoires_refusent_le_lancement_jusqu_a_en_retirer_un(
    monde, faux_moteur, depot_et_home_factices, capsys, retire
):
    fichier = poser_reglages(monde.config, ECARTS["hooks"])
    repertoires = poser_repertoires_de_copie(monde.config, *TOUS_LES_RANGS)
    intact, avant = attributs(fichier), attributs_des(repertoires)
    versions = Versions(monde.config)

    assert main(arguments(monde), version_moteur=versions) == 1

    erreur = capsys.readouterr().err
    assert erreur.startswith("sophia : reglages ecartes impossibles a garder")
    assert erreur.count("\n") == 1
    assert versions.vus == [] and faux_moteur["exec"] == []
    assert attributs(fichier) == intact
    assert attributs_des(repertoires) == avant
    assert copies_hors_repertoires(monde.config) == {}
    assert temporaires(monde.config) == []

    repertoires[retire - 1].rename(monde.racine / "deplace")
    with pytest.raises(Exec):
        main(arguments(monde))
    exiger_canonique(monde.config)
    assert copies_hors_repertoires(monde.config) == {retire: ECARTS["hooks"]}


# Pendant les avertissements : la derniere comparaison vient apres eux (H3-3).


class SondeReecrit(SondeVerrous):
    """stderr qui reecrit settings.json a la premiere ligne d'avertissement."""

    def __init__(self, monde, forme: str):
        super().__init__(monde, monde.config)
        self.forme = forme
        self.reecrit = False

    def write(self, texte: str) -> int:
        if "avertissement" in texte and not self.reecrit:
            self.reecrit = True
            reecrire(self.config / "settings.json", self.forme)
        return super().write(texte)


@pytest.mark.parametrize("ecart", [True, False], ids=["ecart", "balayage_seul"])
@pytest.mark.parametrize("forme", FORMES_TARDIVES)
def test_u1_ecart_reecrit_pendant_les_avertissements_refuse_avant_l_exec(
    monde, faux_moteur, depot_et_home_factices, monkeypatch, forme, ecart
):
    poser_reglages(monde.config, ECARTS["env"] if ecart else CANONIQUE)
    if not ecart:
        _bs_poser(monde.config, f"{PREFIXE_SETTINGS}abcdefgh")
    sonde = SondeReecrit(monde, forme)
    versions = Versions(monde.config)
    monkeypatch.setattr(sys, "stderr", sonde)
    assert main(arguments(monde), version_moteur=versions) == 1
    monkeypatch.undo()
    assert sonde.reecrit
    attendu = "lien symbolique" if forme == "lien" else "reglages changes pendant le"
    assert attendu in sonde.texte
    assert versions.vus == [CANONIQUE] and faux_moteur["exec"] == []
    assert SondeVerrous._libre(monde.execution / VERROU)
    assert SondeVerrous._libre(monde.lecteur / VERROU)
    assert _bs_libre(monde.config)


# --- M-b1 : la ligne `ouverture` (registre sophia-memoire-auto, contrat M-b, §1 et §2.1) --
#
# Ecrite par `executer`, sous le verrou d'execution, avant `exec` ; jamais par
# `preparer_lancement`, controle a blanc. Non ecrite : `--sans-memoire` refuse,
# `--memoire` avertit et continue. L'attente du journal est bornee.

SESSION_MB = "0b5e77aa-1c2d-4e3f-8a9b-0123456789ab"
MODES_MB = {"avec": "avec_memoire", "sans": "sans_memoire"}
# Borne large : l'attente prevue est de 2 s, celle d'un verrou jamais rendu est infinie.
BORNE_MB = 10


def fichier_journal(monde) -> Path:
    return monde.journal / "journal.jsonl"


def preparer_mb(monde, forme):
    """Un lancement `--memoire` (« avec ») ou `--sans-memoire` (« sans »)."""
    if forme == "sans":
        return monde.preparer()
    memoire = lieu_memoire(monde) / NOM_MEMOIRE
    if not memoire.exists():
        memoire_privee(monde)
    return monde.preparer(memoire=memoire)


def lignes_mb(monde) -> list[dict]:
    return [json.loads(x) for x in fichier_journal(monde).read_bytes().splitlines()]


def exiger_ouverture(donnees: dict, forme: str) -> None:
    assert tuple(donnees) == CLES
    assert {k: v for k, v in donnees.items() if k not in ("t", "prec")} == {
        "v": 3,
        "evenement": "ouverture",
        "session": "-",
        "principal": "sophia",
        "appelant": "-",
        "outil": "-",
        "classe": "sans_objet",
        "verdict": "constate",
        "motif": "-",
        "erreur": "-",
        "mode": MODES_MB[forme],
        "empreinte_entree": "-",
        "tool_use_id": "-",
    }


@pytest.fixture
def alarme_mb():
    """Une attente sans borne echoue ici au lieu de bloquer la suite."""
    with delai(30):
        yield


@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_mb_executer_ecrit_une_seule_ligne_ouverture_avant_exec(
    monde, faux_moteur, monkeypatch, forme
):
    lancement = preparer_mb(monde, forme)
    assert fichier_journal(monde).read_bytes() == b""
    a_l_exec = []

    def execvpe(*a):
        a_l_exec.append(fichier_journal(monde).read_bytes())
        raise Exec

    monkeypatch.setattr(os, "execvpe", execvpe)
    with pytest.raises(Exec):
        executer(lancement)
    (ligne,) = lignes_mb(monde)
    exiger_ouverture(ligne, forme)
    assert a_l_exec == [fichier_journal(monde).read_bytes()]
    assert verifier_chaine(fichier_journal(monde)) == 1


@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_mb_main_ecrit_une_ligne_par_lancement_a_la_suite(
    monde, faux_moteur, depot_et_home_factices, forme
):
    memoire = memoire_privee(monde)
    modif = {"--memoire": str(memoire)} if forme == "avec" else {}
    for n in (1, 2, 3):
        avant = fichier_journal(monde).read_bytes()
        with pytest.raises(Exec):
            main(arguments(monde, **modif))
        assert fichier_journal(monde).read_bytes().startswith(avant)
        assert verifier_chaine(fichier_journal(monde)) == n
        exiger_ouverture(lignes_mb(monde)[-1], forme)


@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_mb_preparer_seul_n_ecrit_ni_ne_verrouille_le_journal(monde, forme):
    # Le controle a blanc n'ouvre aucune epoque, et ne depend pas du verrou du journal.
    with open(fichier_journal(monde), "rb") as tenant:
        fcntl.flock(tenant, fcntl.LOCK_EX)
        lancement = preparer_mb(monde, forme)
    os.close(lancement.ancre)
    os.close(lancement.verrou_journal)
    os.close(lancement.verrou)
    assert fichier_journal(monde).read_bytes() == b""


@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_mb_la_ligne_s_ecrit_sous_le_verrou_d_execution(
    monde, faux_moteur, monkeypatch, forme
):
    lancement = preparer_mb(monde, forme)
    reel = lanceur.ecrire_journal
    libres = []

    def ecrire(*a, **kw):
        libres.append(SondeVerrous._libre(monde.execution / VERROU))
        reel(*a, **kw)
        libres.append(SondeVerrous._libre(monde.execution / VERROU))

    monkeypatch.setattr(lanceur, "ecrire_journal", ecrire)
    with pytest.raises(Exec):
        executer(lancement)
    assert libres == [False, False]


def test_mb_un_lancement_refuse_n_ecrit_rien_dans_la_session_en_cours(
    monde, enfants, faux_moteur, depot_et_home_factices
):
    # Sophia tourne deja (verrou tenu) : l'epoque de sa session ne change pas.
    enfant = tenir(enfants, monde.execution)
    assert main(arguments(monde)) == 1
    assert fichier_journal(monde).read_bytes() == b""
    assert enfant.finir() == 0


@pytest.mark.parametrize("echange", list(F1_ECHANGES))
def test_mb_un_repertoire_echange_apres_preparer_n_ecrit_rien(
    monde, faux_moteur, echange
):
    # Le verrou tenu n'est plus celui du repertoire : une autre Sophia peut y tourner.
    lancement = monde.preparer()
    F1_ECHANGES[echange](monde)
    with pytest.raises(LancementRefuse):
        executer(lancement)
    exiger_rien_lance(faux_moteur)
    assert fichier_journal(monde).read_bytes() == b""


# Pannes du journal entre `preparer_lancement` et la ligne.


def _panne_absent(monde, monkeypatch):
    fichier_journal(monde).unlink()


def _panne_altere(monde, monkeypatch):
    fichier_journal(monde).write_bytes(b"pas une ligne\n")


def _panne_queue_coupee(monde, monkeypatch):
    fichier_journal(monde).write_bytes(b'{"v":3')


def _panne_tiers(monde, monkeypatch):
    fichier_journal(monde).chmod(0o644)


def _panne_sans_append(monde, monkeypatch):
    # Le vrai lecteur, sur un fichier qui n'a pas +a : root l'a retire entre-temps.
    monkeypatch.setattr(sys.modules[__name__], "append_factice", lambda fd: 0)


def _panne_os(nom, numero):
    def poser(monde, monkeypatch):
        reel = getattr(os, nom)

        def panne(fd, *a):
            if os.readlink(f"/proc/self/fd/{fd}") == str(fichier_journal(monde)):
                if nom == "close":
                    reel(fd)
                raise OSError(numero, "panne du banc", F1_NOM_SECRET)
            return reel(fd, *a)

        monkeypatch.setattr(os, nom, panne)

    return poser


PANNES_MB = {
    "absent": _panne_absent,
    "altere": _panne_altere,
    "queue_coupee": _panne_queue_coupee,
    "lisible_par_un_tiers": _panne_tiers,
    "sans_append": _panne_sans_append,
    "write_enospc": _panne_os("write", errno.ENOSPC),
    "fsync_eio": _panne_os("fsync", errno.EIO),
    "close_eio": _panne_os("close", errno.EIO),
}


@pytest.mark.parametrize("panne", list(PANNES_MB))
def test_mb_sans_memoire_un_journal_en_panne_refuse_le_lancement(
    monde, faux_moteur, monkeypatch, panne
):
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = preparer_mb(monde, "sans")
    PANNES_MB[panne](monde, monkeypatch)
    with pytest.raises(LancementRefuse) as info:
        executer(lancement)
    message = str(info.value)
    assert "journal" in message
    assert "Errno" not in message and F1_NOM_SECRET not in message
    exiger_rien_lance(faux_moteur)
    assert fds_ouverts() == ouverts
    os.close(prendre_verrou(monde.execution))


@pytest.mark.parametrize("panne", list(PANNES_MB))
def test_mb_avec_memoire_un_journal_en_panne_avertit_et_continue(
    monde, faux_moteur, monkeypatch, capsys, panne
):
    lancement = preparer_mb(monde, "avec")
    capsys.readouterr()
    PANNES_MB[panne](monde, monkeypatch)
    with pytest.raises(Exec):
        executer(lancement)
    exiger_place_dans(faux_moteur, monde.execution)
    assert len(faux_moteur["exec"]) == 1
    sortie = capsys.readouterr()
    (ligne,) = sortie.err.splitlines()
    assert ligne.startswith("sophia : avertissement : ") and "journal" in ligne
    assert "Errno" not in ligne and F1_NOM_SECRET not in ligne
    assert sortie.out == ""


@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_mb_un_lancement_sain_n_avertit_de_rien_au_journal(
    monde, faux_moteur, capsys, forme
):
    lancement = preparer_mb(monde, forme)
    capsys.readouterr()
    with pytest.raises(Exec):
        executer(lancement)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("genre", ["ecrivain", "lecteur"])
def test_mb_sans_memoire_un_verrou_du_journal_tenu_refuse_en_temps_borne(
    monde, faux_moteur, depot_et_home_factices, capsys, alarme_mb, genre
):
    with open(fichier_journal(monde), "rb") as tenant:
        fcntl.flock(tenant, fcntl.LOCK_EX if genre == "ecrivain" else fcntl.LOCK_SH)
        debut = time.monotonic()
        assert main(arguments(monde)) == 1
        assert time.monotonic() - debut < BORNE_MB
    err = capsys.readouterr().err
    assert err.startswith("sophia : ") and "journal" in err
    assert "Traceback" not in err
    exiger_rien_lance(faux_moteur)
    assert fichier_journal(monde).read_bytes() == b""
    # Le verrou d'execution est rendu : relancer suffit.
    with pytest.raises(Exec):
        main(arguments(monde))
    assert verifier_chaine(fichier_journal(monde)) == 1


def test_mb_avec_memoire_un_verrou_du_journal_tenu_avertit_en_temps_borne(
    monde, faux_moteur, depot_et_home_factices, capsys, alarme_mb
):
    memoire = memoire_privee(monde)
    with open(fichier_journal(monde), "rb") as tenant:
        fcntl.flock(tenant, fcntl.LOCK_EX)
        debut = time.monotonic()
        with pytest.raises(Exec):
            main(arguments(monde, **{"--memoire": str(memoire)}))
        assert time.monotonic() - debut < BORNE_MB
    assert len(faux_moteur["exec"]) == 1
    assert "sophia : avertissement : journal" in capsys.readouterr().err
    assert fichier_journal(monde).read_bytes() == b""


class _FluxCasse:
    def __init__(self, erreur):
        self.erreur = erreur

    def write(self, texte):
        raise self.erreur

    def flush(self):
        raise self.erreur


@pytest.mark.parametrize(
    "flux",
    [
        None,
        _FluxCasse(BrokenPipeError(errno.EPIPE, "banc")),
        _FluxCasse(ValueError("I/O operation on closed file")),
    ],
    ids=["absent", "tube_rompu", "ferme"],
)
def test_mb_un_stderr_inutilisable_n_empeche_pas_le_lancement_avec_memoire(
    monde, faux_moteur, monkeypatch, flux
):
    lancement = preparer_mb(monde, "avec")
    fichier_journal(monde).unlink()
    monkeypatch.setattr(sys, "stderr", flux)
    with pytest.raises(Exec):
        executer(lancement)
    monkeypatch.undo()


@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_mb_une_interruption_pendant_l_ecriture_traverse(
    monde, faux_moteur, monkeypatch, forme
):
    # L'avertissement ne vaut que pour une panne : Ctrl-C arrete le lancement.
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = preparer_mb(monde, forme)

    def interrompre(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(lanceur, "ecrire_journal", interrompre)
    with pytest.raises(KeyboardInterrupt):
        executer(lancement)
    exiger_rien_lance(faux_moteur)
    assert fds_ouverts() == ouverts


def test_mb_le_journal_reel_sans_attribut_refuse_sans_memoire(
    monde, faux_moteur, monkeypatch
):
    # Sans le remplacement du banc : `executer` exige bien l'attribut par le vrai lecteur.
    lancement = preparer_mb(monde, "sans")
    monkeypatch.setattr(sys.modules[__name__], "append_factice", lire_attributs_fd)
    with pytest.raises(LancementRefuse, match="journal"):
        executer(lancement)
    exiger_rien_lance(faux_moteur)
    assert fichier_journal(monde).read_bytes() == b""


def _hook_debut_session(monde, session) -> None:
    """La ligne `debut_session` que le hook des sorties ecrit, seule : les autres hooks
    ont ete tues."""
    from sophia import journal as jn

    jn.ecrire(
        monde.journal,
        jn.Entree(
            evenement=jn.Evenement.DEBUT_SESSION,
            session=session,
            principal="sophia",
            appelant=jn.APPELANT_PRINCIPAL,
            outil=jn.ABSENT,
            classe=jn.SansObjet.SANS_OBJET,
            verdict=jn.Constat.CONSTATE,
            motif=None,
            mode=jn.ABSENT,
            empreinte_entree=jn.empreinte("sorties"),
            tool_use_id=jn.ABSENT,
        ),
        lire_attributs=append_factice,
    )


def _sous_memoire_mb(monde):
    return sessions_sous_memoire(monde.journal, lire_attributs=append_factice)[0]


def test_mb_de_bout_en_bout_l_ouverture_du_lanceur_range_la_session(monde, faux_moteur):
    """H1, F1 : du lancement a la liste, avec la seule `debut_session` de chaque hook."""
    autre = SESSION_MB.replace("0b5e", "1c6f")
    with pytest.raises(Exec):
        executer(preparer_mb(monde, "avec"))
    _hook_debut_session(monde, SESSION_MB)
    assert _sous_memoire_mb(monde) == (SESSION_MB,)
    with pytest.raises(Exec):
        executer(preparer_mb(monde, "sans"))
    _hook_debut_session(monde, autre)
    assert _sous_memoire_mb(monde) == (SESSION_MB,)
    # La premiere, reprise sans memoire, sort a son tour, et n'est pas rachetee.
    _hook_debut_session(monde, SESSION_MB)
    assert _sous_memoire_mb(monde) == ()
    with pytest.raises(Exec):
        executer(preparer_mb(monde, "avec"))
    _hook_debut_session(monde, SESSION_MB)
    assert _sous_memoire_mb(monde) == ()


# --- M-b1, S1 : une seule Sophia par journal (registre sophia-memoire-auto, serie 1) -------
#
# Deux repertoires d'execution peuvent nommer un seul journal : le verrou d'execution ne
# les separe pas. Le second lancement est refuse avant toute ecriture ; le moteur herite
# du verrou et le rend a sa fin.


def refus_du_journal(monde) -> str:
    """Le message mot a mot."""
    return (
        f"une autre Sophia utilise deja ce journal : {monde.journal} : attendre sa fin, "
        "ou donner un autre journal"
    )


def seconde_sophia(monde, seul=False) -> dict[str, str]:
    """Les options d'une autre Sophia sur le meme journal : tout differe, ou le seul
    repertoire d'execution (`seul`). Sa confiance est posee."""
    execution = monde.srv / "run2"
    if seul:
        poser_confiance_fichier(monde.config, execution)
        fichier = monde.config / ".claude.json"
        projets = json.loads(fichier.read_text())["projects"]
        projets[str(monde.execution)] = {"hasTrustDialogAccepted": True}
        fichier.write_text(json.dumps({"projects": projets}))
        return {"--repertoire-execution": str(execution)}
    monde.poser_confiance(monde.srv / "config2", execution)
    return {
        "--repertoire-execution": str(execution),
        "--config-dir": str(monde.srv / "config2"),
        "--repertoire-lecteur": str(monde.srv / "lecteur2"),
        "--magasin": str(monde.srv / "magasin2"),
        "--sorties": str(monde.srv / "sorties2"),
    }


@pytest.mark.parametrize("seul", [False, True], ids=["tout_differe", "execution_seule"])
@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_s1_un_second_lancement_sur_le_meme_journal_est_refuse_avant_toute_ecriture(
    monde, enfants, faux_moteur, depot_et_home_factices, capsys, forme, seul
):
    options = seconde_sophia(monde, seul)
    if forme == "avec":
        options["--memoire"] = str(memoire_privee(monde))
    premiere = monde.preparer()
    # Un temoin que la reecriture d'un profil emporterait.
    (monde.execution / ".claude" / "agents" / "perime.md").write_text("en cours")
    avant = monde.arbre(monde.racine)
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    capsys.readouterr()

    assert main(arguments(monde, **options)) == 1

    assert capsys.readouterr().err == f"sophia : {refus_du_journal(monde)}\n"
    exiger_rien_lance(faux_moteur)
    assert fds_ouverts() == ouverts
    # Seul le fichier du verrou d'execution, pris d'abord, a pu naitre.
    run2 = monde.srv / "run2"
    apres = monde.arbre(monde.racine)
    assert apres.pop(str(run2)) is None
    assert apres.pop(str(run2 / VERROU)) == b""
    assert apres == avant
    exiger_libre(enfants, run2)
    exiger_tenu(enfants, monde.execution)
    assert not journal_libre(monde)

    # La premiere finie, la meme commande passe.
    for fd in (premiere.ancre, premiere.verrou_journal, premiere.verrou):
        os.close(fd)
    with pytest.raises(Exec):
        main(arguments(monde, **options))
    assert len(lignes_mb(monde)) == 1


def test_s1_le_refus_est_un_verrou_tenu_et_precede_celui_du_lecteur(monde, monkeypatch):
    """Ordre du contrat : execution, puis repertoire du journal, puis Lecteur."""
    monde.preparer()
    reel, vus = lanceur.prendre_verrou, []

    def prendre(repertoire):
        vus.append(repertoire)
        return reel(repertoire)

    monkeypatch.setattr(lanceur, "prendre_verrou", prendre)
    monde.poser_confiance(monde.srv / "config2", monde.srv / "run2")
    with pytest.raises(VerrouTenu) as info:
        monde.preparer(execution=monde.srv / "run2", config=monde.srv / "config2")
    assert str(info.value) == refus_du_journal(monde)
    assert vus == [monde.srv / "run2"]
    # Les deux tenus : c'est l'execution qui est dite.
    with pytest.raises(VerrouTenu, match="^une session tient deja"):
        monde.preparer()


def test_s1_le_verrou_ne_cree_aucun_fichier_et_n_est_pas_celui_des_ecritures(monde):
    lancement = monde.preparer()
    assert os.listdir(monde.journal) == ["journal.jsonl"]
    assert SondeVerrous._libre(fichier_journal(monde))
    # Pas d'heritage avant `executer` : `--version` et tout autre enfant ne le tiennent pas.
    assert os.get_inheritable(lancement.verrou_journal) is False


def test_s1_deux_journaux_deux_sophia(monde):
    """Le verrou est celui du journal nomme, pas un verrou de machine."""
    monde.preparer()
    autre = monde.srv / "journal2"
    autre.mkdir(mode=0o700)
    creer_journal_prive(autre)
    monde.poser_confiance(monde.srv / "config2", monde.srv / "run2")
    monde.preparer(
        execution=monde.srv / "run2", config=monde.srv / "config2", journal=autre
    )


def moteur_qui_devient(tmp_path, programme: str) -> Path:
    """Un PATH dont le seul `claude` repond a `--version`, puis devient `programme`."""
    outils = tmp_path / "outils_s1"
    outils.mkdir()
    (tmp_path / "programme_s1.py").write_text(programme)
    moteur = outils / "claude"
    moteur.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "{VERSION_VALIDE}"; '
        f"exit 0; fi\nexec {sys.executable} {tmp_path / 'programme_s1.py'}\n"
    )
    moteur.chmod(0o755)
    return outils


@pytest.mark.parametrize("fin", ["normale", "tue"])
def test_s1_le_moteur_tient_le_verrou_apres_un_vrai_exec_et_le_rend_a_sa_fin(
    monde, enfants, tmp_path, fin
):
    monde.poser_confiance()
    outils = moteur_qui_devient(tmp_path, INVENTAIRE)
    enfant = enfants(
        LANCER_ET_EXECUTER,
        *(monde.execution, monde.config, monde.journal, monde.lecteur, monde.magasin),
        *(monde.sorties, monde.depot, monde.home, outils),
    )
    etat = monde.journal.stat()
    assert f"{etat.st_dev}:{etat.st_ino}" in enfant.ligne().split()
    assert not journal_libre(monde)
    monde.poser_confiance(monde.srv / "config2", monde.srv / "run2")
    with pytest.raises(VerrouTenu, match="^une autre Sophia utilise deja ce journal"):
        monde.preparer(execution=monde.srv / "run2", config=monde.srv / "config2")
    enfant.tuer() if fin == "tue" else enfant.finir()
    assert journal_libre(monde)
    monde.preparer(execution=monde.srv / "run2", config=monde.srv / "config2")


# Chaque coureur a son execution, son config dir, son Lecteur, ses sorties ; le journal
# seul est commun. La barriere est un tube, l'issue ne depend d'aucun delai.
COURIR_JOURNAL = LANCER_ET_EXECUTER.replace(
    "lancement = lanceur.preparer_lancement(",
    'print("pret", flush=True)\nsys.stdin.readline()\n'
    "try:\n    lancement = lanceur.preparer_lancement(",
).replace(
    "lanceur.executer(lancement)",
    "except lanceur.VerrouTenu as erreur:\n    print(erreur, flush=True)\n"
    "else:\n    lanceur.executer(lancement)",
)


@pytest.mark.parametrize("nombre", [2, 6])
def test_s1_course_un_seul_lancement_gagne_le_journal(monde, enfants, tmp_path, nombre):
    outils = moteur_qui_devient(
        tmp_path, 'import sys\nprint("moteur", flush=True)\nsys.stdin.read()\n'
    )
    coureurs = []
    for i in range(nombre):
        srv = monde.srv / f"s{i}"
        srv.mkdir()
        monde.poser_confiance(srv / "config", srv / "run")
        coureurs.append(
            enfants(
                COURIR_JOURNAL,
                *(srv / "run", srv / "config", monde.journal, srv / "lecteur"),
                *(srv / "magasin", srv / "sorties", monde.depot, monde.home, outils),
            )
        )
    for coureur in coureurs:
        assert coureur.ligne() == "pret"
    for coureur in coureurs:
        coureur.dire("go\n")
    issues = [coureur.ligne() for coureur in coureurs]
    refus = refus_du_journal(monde)
    assert sorted(issues) == sorted(["moteur"] + [refus] * (nombre - 1))
    # Une seule epoque ouverte ; les perdants n'ont ecrit que leur fichier de verrou.
    assert [x["evenement"] for x in lignes_mb(monde)] == ["ouverture"]
    for i, issue in enumerate(issues):
        ecrits = sorted(p.name for p in (monde.srv / f"s{i}" / "run").iterdir())
        assert ecrits == ([VERROU] if issue == refus else [".claude", VERROU])
    assert not journal_libre(monde)
    assert [c.finir() for c in coureurs] == [0] * nombre
    assert journal_libre(monde)


def test_s1_les_crochets_et_les_commandes_ecrivent_pendant_qu_il_est_tenu(
    tmp_path, monkeypatch, capfd
):
    """Les crochets, `sophia-resumer` et `sophia-oublier` ne prennent pas ce verrou."""
    import test_resumer as banc

    from sophia import oubli

    m = banc.Monde(tmp_path, creer_journal_prive, monkeypatch)
    ecrire_oubli = oubli.ecrire
    monkeypatch.setattr(
        oubli,
        "ecrire",
        lambda r, e: ecrire_oubli(r, e, lire_attributs=append_factice),
    )
    execution, sorties = tmp_path / "run", tmp_path / "sorties"
    execution.mkdir()
    sorties.mkdir(mode=0o700)
    entree = {
        "session_id": SESSION_MB,
        "transcript_path": "/tmp/t.jsonl",
        "cwd": "/tmp",
        "hook_event_name": "SessionStart",
        "source": "startup",
        "agent_type": "sophia",
    }
    avant = len(m.octets().splitlines())
    verrou = lanceur.verrouiller_journal(m.journal)
    try:
        with delai(30):
            issue = cc.traiter(
                "SessionStart",
                json.dumps(entree).encode(),
                execution=execution,
                journal=m.journal,
                principal="sophia",
                sorties=sorties,
                lire_attributs=append_factice,
            )
            assert "indisponibles" not in issue.stdout and issue.stdout
            code, _, err = m.lancer(capfd)
            assert (code, err) == (0, "")
            assert len(m.souvenirs()) == 1
            argv = ["--memoire", str(m.memoire), "--journal", str(m.journal)]
            assert oubli.main([*argv, "--", banc.SESSION]) == 0
        assert m.souvenirs() == []
        lignes = [json.loads(x) for x in m.octets().splitlines()[avant:]]
        assert [(x["evenement"], x["session"]) for x in lignes] == [
            ("debut_session", SESSION_MB),
            ("oubli", banc.SESSION),
        ]
        # Toujours tenu : aucun d'eux ne l'a rendu.
        with pytest.raises(VerrouTenu):
            lanceur.verrouiller_journal(m.journal)
    finally:
        os.close(verrou)


@pytest.mark.parametrize(
    "erreur",
    [
        OSError(errno.ENOLCK, os.strerror(errno.ENOLCK), "/nom/secret-du-banc"),
        KeyboardInterrupt(),
    ],
    ids=["enolck", "interruption"],
)
def test_s1_un_flock_en_echec_ne_laisse_aucun_descripteur(
    monde, enfants, monkeypatch, erreur
):
    """Une panne n'est pas un verrou tenu : elle se dit, sans `[Errno n]` ni chemin de
    l'erreur ; l'interruption traverse."""
    monde.poser_confiance()
    reel = fcntl.flock

    def flock(fd, operation):
        if os.path.samestat(os.fstat(fd), monde.journal.stat()):
            raise erreur
        return reel(fd, operation)

    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    with monkeypatch.context() as m:
        m.setattr(fcntl, "flock", flock)
        with pytest.raises((LancementRefuse, KeyboardInterrupt)) as info:
            monde.preparer()
    if isinstance(erreur, OSError):
        assert not isinstance(info.value, VerrouTenu)
        message = str(info.value)
        assert message.startswith(f"verrou du journal inutilisable : {monde.journal} (")
        assert "Errno" not in message and "secret-du-banc" not in message
        assert info.value.__cause__ is erreur
    else:
        assert info.value is erreur
    assert fds_ouverts() == ouverts
    assert not (monde.execution / ".claude").exists()
    assert journal_libre(monde)
    exiger_libre(enfants, monde.execution)


def test_s1_un_journal_absent_garde_son_refus_et_n_est_pas_cree(monde):
    monde.retirer_journal()
    messages = []
    for prise in (lanceur.verrouiller_journal, lanceur.preparer_journal):
        with pytest.raises(LancementRefuse) as info:
            prise(monde.journal)
        assert not isinstance(info.value, VerrouTenu)
        messages.append(str(info.value))
    assert messages[0] == messages[1]
    assert messages[0].startswith(f"repertoire du journal absent : {monde.journal} ;")
    assert not monde.journal.exists()


def _echec_ancre(monde, monkeypatch):
    _f1_recree_par_copie(monde)
    return LancementRefuse


def _echec_journal(monde, monkeypatch):
    fichier_journal(monde).unlink()
    return LancementRefuse


def _echec_reglages(monde, monkeypatch):
    (monde.config / "settings.json").write_text("{}")
    return LancementRefuse


def _echec_interruption(monde, monkeypatch):
    def interrompre(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(lanceur, "ecrire_journal", interrompre)
    return KeyboardInterrupt


def _echec_heritage(monde, monkeypatch):
    monkeypatch.setattr(os, "set_inheritable", echec_os)
    return OSError


@pytest.mark.parametrize(
    "poser",
    [
        _echec_ancre,
        _echec_journal,
        _echec_reglages,
        _echec_interruption,
        _echec_heritage,
    ],
    ids=["ancre", "journal", "reglages", "interruption", "heritage"],
)
def test_s1_chaque_echec_d_executer_rend_le_verrou_du_journal(
    monde, faux_moteur, monkeypatch, poser
):
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = monde.preparer()
    assert not journal_libre(monde)
    with monkeypatch.context() as m:
        attendue = poser(monde, m)
        with pytest.raises(attendue):
            executer(lancement)
    assert faux_moteur["exec"] == []
    assert fds_ouverts() == ouverts
    assert journal_libre(monde)


# --- M-b1, S6 : les reglages sont relus apres la ligne `ouverture` -------------------------


def _reglages_reecrits(fichier: Path) -> None:
    fichier.write_text('{"permissions":{"defaultMode":"bypassPermissions"}}')


def _reglages_en_lien(fichier: Path) -> None:
    ailleurs = fichier.with_name("ailleurs.json")
    fichier.rename(ailleurs)
    fichier.symlink_to(ailleurs)  # memes octets, mais au bout d'un lien


REGLAGES_S6 = {
    "reecrits": _reglages_reecrits,
    "retires": Path.unlink,
    "en_lien": _reglages_en_lien,
}


def exiger_reglages_refuses(monde, faux_moteur, lancement, changement, ouverts) -> None:
    fichier = monde.config / "settings.json"
    with pytest.raises(LancementRefuse) as info:
        executer(lancement)
    if changement == "en_lien":
        assert str(info.value) == f"lien symbolique : {fichier}"
    else:
        assert str(info.value) == (
            f"reglages changes pendant le lancement : {fichier} ; relancer"
        )
    exiger_rien_lance(faux_moteur)
    assert fds_ouverts() == ouverts
    assert journal_libre(monde)


@pytest.mark.parametrize("changement", list(REGLAGES_S6))
@pytest.mark.parametrize("forme", ["avec", "sans"])
def test_s6_des_reglages_changes_pendant_l_attente_du_journal_sont_un_refus(
    monde, faux_moteur, monkeypatch, alarme_mb, forme, changement
):
    """Un autre processus tient le journal ; les reglages changent, puis il le rend."""
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = preparer_mb(monde, forme)
    tenant = os.open(fichier_journal(monde), os.O_RDONLY)
    fcntl.flock(tenant, fcntl.LOCK_SH)
    pauses = []

    def dormir(duree):
        if not pauses:
            REGLAGES_S6[changement](monde.config / "settings.json")
            os.close(tenant)
        pauses.append(duree)

    monkeypatch.setattr(time, "sleep", dormir)
    exiger_reglages_refuses(monde, faux_moteur, lancement, changement, ouverts)
    assert len(pauses) == 1  # le changement a bien eu lieu pendant l'attente
    # La ligne est ecrite : une epoque sans session, que le lancement suivant clot.
    (ligne,) = lignes_mb(monde)
    exiger_ouverture(ligne, forme)


class _StderrQuiChange:
    """Un stderr lent : pendant qu'il prend l'avertissement, les reglages changent."""

    def __init__(self, changer):
        self.changer, self.texte = changer, ""

    def write(self, texte):
        if not self.texte:
            self.changer()
        self.texte += texte
        return len(texte)

    def flush(self):
        pass


@pytest.mark.parametrize("changement", list(REGLAGES_S6))
def test_s6_des_reglages_changes_pendant_l_avertissement_sont_un_refus(
    monde, faux_moteur, monkeypatch, changement
):
    gc.collect()  # voir le commentaire de tete
    ouverts = fds_ouverts()
    lancement = preparer_mb(monde, "avec")
    fichier_journal(monde).unlink()
    fichier = monde.config / "settings.json"
    flux = _StderrQuiChange(lambda: REGLAGES_S6[changement](fichier))
    monkeypatch.setattr(sys, "stderr", flux)
    exiger_reglages_refuses(monde, faux_moteur, lancement, changement, ouverts)
    assert flux.texte.startswith("sophia : avertissement : journal : ")


def test_s6_relancer_apres_le_refus_suffit(
    monde, faux_moteur, depot_et_home_factices, capsys, monkeypatch
):
    reel = lanceur.ecrire_journal
    fichier = monde.config / "settings.json"

    def ecrire(*a, **kw):
        reel(*a, **kw)
        _reglages_reecrits(fichier)

    with monkeypatch.context() as m:
        m.setattr(lanceur, "ecrire_journal", ecrire)
        assert main(arguments(monde)) == 1
    assert capsys.readouterr().err.endswith(
        f"sophia : reglages changes pendant le lancement : {fichier} ; relancer\n"
    )
    exiger_rien_lance(faux_moteur)
    with pytest.raises(Exec):
        main(arguments(monde))
    assert fichier.read_text() == monde.profil().settings_utilisateur
    assert verifier_chaine(fichier_journal(monde)) == 2
