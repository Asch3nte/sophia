#!/usr/bin/env python3
"""Executeur de tests de l'atelier : la suite tourne, seul le verdict revient.

    usage: atelier-tests.py <mode> [--depuis REF] [--liste] [--suite NOM] [-- args...]

    mode    delta, ou toute cle-commande de la section `tests` du manifeste
            (complet, rapide...). `delta` ne lance que les unites touchees
            depuis la branche principale.
    --depuis REF   base du delta (defaut : merge-base avec tests.branche_principale ;
                   sans merge-base, le delta escalade en complet)
    --liste        dit ce que delta lancerait, sans rien lancer
    --suite NOM    forme a suites : ne lance que cette suite
    -- args        ajoutes tels quels a la commande (un filtre de nom de banc) ;
                   avec plusieurs suites lancees, exige --suite

Pourquoi il existe. Un agent paie chaque ligne de sortie d'outil a chaque tour
qui suit : 1 000 lignes de `test ... ok` produites au dixieme tour d'un lot de
quatre-vingts sont relues soixante-dix fois. Filtrer a la main dans chaque
commande marche tant que l'agent n'oublie pas le filtre ; ici, la sortie brute
va dans un journal hors du depot, et seuls le compte, les bancs rouges et leur
`fichier:ligne` remontent. Le detail d'un echec se redemande au journal, cible.

Stack-agnostique comme atelier-gate.sh : il ne connait aucune commande, il les
lit dans .claude/project.json, section `tests`. Il ne connait que des formes de
sortie (`sortie`) : cargo, pytest, go, unittest, et une forme generique.

Deux formes de manifeste, distinguees par la presence de `tests.suites` :
  - a plat : `tests` porte directement complet, delta, sortie, unites... ;
    sortie et journal (.git/atelier/tests-<mode>.log) d'avant les suites ;
  - a suites : `tests.suites = {nom: {complet, delta, sortie, unites, tout_si,
    <mode>...}}`, avec ignorer, tout_si et branche_principale au niveau de
    `tests`. Un projet a plusieurs lanceurs (pytest et unittest, cargo et
    vitest) y declare chacun. Les suites tournent l'une apres l'autre dans
    l'ordre du manifeste, sans arret au premier rouge ; chacune rend son bloc
    `TESTS <mode> [nom]` et son journal tests-<mode>.<nom>.log. Le delta
    rattache chaque fichier aux suites dont les unites le couvrent ; un fichier
    qu'aucune ne rattache fait tout passer en complet.

Une suite de 30 s ou plus cite ses trois bancs les plus lents, si la commande
du manifeste demande les durees (`--durations` : pytest, unittest 3.12+ ; go :
avec `-v`) — ce script ne l'ajoute jamais. Une invocation de plus de 90 s
le signale en derniere ligne.

Codes de sortie : 0 vert (ou rien a lancer), 1 rouge, 2 manifeste ou usage.
"""

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import sysconfig
import time

MAX_ECHECS_DETAILLES = 10
MAX_LIGNES_PAR_ECHEC = 5
MAX_LARGEUR = 200
# Duree (s) au-dela de laquelle une suite dit ses NB_LENTS bancs les plus lents.
SEUIL_LENTS = 30
NB_LENTS = 3
# Duree (s) d'invocation au-dela de laquelle on previent : l'outil Bash de
# Claude Code coupe a 120 s par defaut (sa description d'outil : « default
# 120000 » ms).
SEUIL_ALERTE = 90

# Forme a suites : les seules cles admises a cote de `suites`, et les cles d'une
# suite qui ne sont pas des commandes de mode.
CLES_TESTS_A_SUITES = {"suites", "ignorer", "tout_si", "branche_principale"}
CLES_NON_MODES = {"sortie", "unites", "tout_si", "delta"}


def sortir(message, code=2):
    print("atelier-tests: " + message, file=sys.stderr)
    sys.exit(code)


def lancer_git(*args, **options):
    try:
        return subprocess.run(["git", *args], capture_output=True, check=False, **options)
    except OSError as e:
        sortir(f"git introuvable — {e.strerror}")


def git(*args):
    r = lancer_git(*args, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def couper(ligne):
    ligne = ligne.rstrip()
    return ligne if len(ligne) <= MAX_LARGEUR else ligne[: MAX_LARGEUR - 1] + "…"


# ---------------------------------------------------------------- selection


def correspond(chemin, motif):
    """Un motif finissant par / est un prefixe de repertoire, sinon un glob
    teste sur le chemin complet et sur le nom seul (`*.md` attrape docs/a.md)."""
    if motif.endswith("/"):
        return chemin.startswith(motif)
    return fnmatch.fnmatch(chemin, motif) or fnmatch.fnmatch(os.path.basename(chemin), motif)


def chemins_git(lecture, *args):
    """Les chemins d'une commande git en `-z` : ni guillemets ni octal, quel que
    soit core.quotePath, et un nom non UTF-8 survit en surrogateescape. Un echec
    de git sort en 2 : il ne vaut jamais « aucun fichier touche »."""
    r = lancer_git(*args)
    if r.returncode != 0:
        erreur = os.fsdecode(r.stderr).strip().split("\n")[0]
        sortir(f"delta impossible {lecture} — {erreur or f'git {args[0]} : code {r.returncode}'}")
    return [os.fsdecode(f) for f in r.stdout.split(b"\0") if f]


def fichiers_touches(base):
    """Tout ce qui differe de `base` dans l'arbre de travail — commits de la
    branche, index et modifications non indexees — plus les non suivis. Le lot
    en cours n'est souvent pas encore commite : l'ignorer viderait le delta.
    `--end-of-options` et `--` forcent `base` a etre une revision : sans eux, un
    nom de fichier passe pour un chemin, et une valeur en `-` pour une option.
    `--no-renames` : un renommage touche son origine autant que son arrivee.
    `--ignore-submodules=none` : un sous-module change (config `ignore`) est un
    fichier touche, sinon un simple bump rendrait un delta vide."""
    suivis = chemins_git(
        f"depuis '{base}'",
        "diff",
        "--name-only",
        "--no-renames",
        "--ignore-submodules=none",
        "-z",
        "--end-of-options",
        base,
        "--",
    )
    nouveaux = chemins_git("sur les non suivis", "ls-files", "-z", "--others", "--exclude-standard")
    return sorted(set(suivis + nouveaux))


def base_du_delta(conf, depuis):
    """Rend (base, nom de la base), ou (None, raison) si le delta n'a pas de base."""
    if git("rev-parse", "--git-dir") is None:
        sortir("delta impossible : pas de depot git.")
    if depuis is not None:
        # `--` seul est le separateur de chemins de git : `diff ... -- --` reussit
        # et rend un delta vide (mesure).
        if depuis == "--":
            sortir("delta impossible depuis '--' — pas une revision")
        return depuis, depuis
    branche = conf.get("branche_principale", "main")
    for ref in (branche, "origin/" + branche):
        mb = git("merge-base", "HEAD", ref)
        if mb:
            # Sur la branche principale elle-meme, merge-base == HEAD : le delta
            # est alors ce qui n'est pas encore commite, ce qui est le bon sens.
            return mb, f"{ref}@{mb[:7]}"
    # Sans aucun commit, HEAD n'existe pas : le delta part de l'arbre vide, sinon
    # les fichiers indexes du premier commit disparaissent.
    if git("rev-parse", "-q", "--verify", "HEAD") is None:
        return git(
            "hash-object", "-t", "tree", os.devnull
        ), f"HEAD (branche '{branche}' introuvable)"
    # Partir de HEAD oublierait les commits de la branche : rien a lancer sur un lot
    # commite (mesure). Ni exit 2 : un depot sans cette branche doit rester utilisable.
    return None, f"pas de merge-base avec la branche '{branche}' (absente, ou clone superficiel)"


def unite_de(chemin, unites):
    """Le prefixe d'`unites` qui rattache `chemin`, ou None. Le plus long gagne :
    crates/x/tests/ peut viser plus fin que crates/x/."""
    prefixes = sorted((p for p in unites if chemin.startswith(p)), key=len, reverse=True)
    return prefixes[0] if prefixes else None


def extrait_orphelins(orphelins):
    return ", ".join(orphelins[:5]) + (" …" if len(orphelins) > 5 else "")


def commande_delta(modele, cibles, retenus):
    """Le gabarit `delta` du manifeste, `{cibles}` et `{fichiers}` substitues."""
    return modele.replace("{cibles}", " ".join(cibles)).replace(
        "{fichiers}", " ".join(shlex.quote(f) for f in retenus)
    )


def selectionner(conf, depuis):
    """Rend (commande | None, description, raison_d_escalade | None)."""
    base, nom_base = base_du_delta(conf, depuis)
    if base is None:
        return None, nom_base, nom_base
    touches = fichiers_touches(base)
    if not touches:
        return None, f"aucun fichier modifie depuis {nom_base}", None

    ignorer = conf.get("ignorer", [])
    tout_si = conf.get("tout_si", [])
    unites = conf.get("unites", {})

    cibles, sans_tests, orphelins, retenus = [], [], [], []
    for f in touches:
        if any(correspond(f, m) for m in ignorer):
            continue
        declencheur = next((m for m in tout_si if correspond(f, m)), None)
        if declencheur:
            return None, nom_base, f"{f} touche (tout_si : {declencheur})"
        prefixe = unite_de(f, unites)
        if prefixe is None:
            orphelins.append(f)
            continue
        retenus.append(f)
        cible = unites[prefixe]
        if cible is None:
            sans_tests.append(prefixe)
        elif cible not in cibles:
            cibles.append(cible)

    if orphelins:
        # Du cote sur : un fichier que le manifeste ne rattache a rien peut
        # concerner n'importe qui. Le dire ici, c'est ce qui fera completer
        # `unites` ou `ignorer` au lieu de payer la suite entiere en silence.
        return (
            None,
            nom_base,
            "fichier(s) rattache(s) a aucune unite : " + extrait_orphelins(orphelins),
        )

    desc = f"{len(touches)} fichier(s) depuis {nom_base}"
    if sans_tests:
        desc += " ; sans tests declares : " + ", ".join(sorted(set(sans_tests)))
    if not cibles:
        return None, desc, None

    modele = conf.get("delta")
    if not modele:
        return None, desc, "tests.delta absent du manifeste"
    commande = commande_delta(modele, cibles, retenus)
    return commande, desc + " → " + " ".join(cibles), None


def selectionner_suites(conf, suites, depuis):
    """Le delta de la forme a suites. Rend {nom: (commande | None, description,
    raison_d_escalade | None)} pour toutes les suites, `--suite` ou non : un
    fichier n'est orphelin que si aucune suite du manifeste ne le rattache."""
    base, nom_base = base_du_delta(conf, depuis)
    if base is None:
        return {nom: (None, nom_base, nom_base) for nom, _ in suites}
    touches = fichiers_touches(base)
    if not touches:
        desc = f"aucun fichier modifie depuis {nom_base}"
        return {nom: (None, desc, None) for nom, _ in suites}

    ignorer = conf.get("ignorer", [])
    tout_si = conf.get("tout_si", [])
    etat = {
        nom: {"cibles": [], "sans_tests": [], "retenus": [], "escalade": None} for nom, _ in suites
    }
    orphelins, escalade_globale = [], None
    for f in touches:
        if any(correspond(f, m) for m in ignorer):
            continue
        declencheur = next((m for m in tout_si if correspond(f, m)), None)
        if declencheur:
            escalade_globale = f"{f} touche (tout_si : {declencheur})"
            break
        rattache = False
        for nom, suite in suites:
            e = etat[nom]
            declencheur = next((m for m in suite.get("tout_si", []) if correspond(f, m)), None)
            if declencheur:
                rattache = True
                if e["escalade"] is None:
                    e["escalade"] = f"{f} touche (tout_si : {declencheur})"
                continue
            unites = suite.get("unites", {})
            prefixe = unite_de(f, unites)
            if prefixe is None:
                continue
            rattache = True
            e["retenus"].append(f)
            cible = unites[prefixe]
            if cible is None:
                e["sans_tests"].append(prefixe)
            elif cible not in e["cibles"]:
                e["cibles"].append(cible)
        if not rattache:
            orphelins.append(f)

    if escalade_globale:
        return {nom: (None, nom_base, escalade_globale) for nom, _ in suites}
    if orphelins:
        raison = "fichier(s) rattache(s) a aucune unite : " + extrait_orphelins(orphelins)
        return {nom: (None, nom_base, raison) for nom, _ in suites}

    rendu = {}
    for nom, suite in suites:
        e = etat[nom]
        if e["escalade"]:
            rendu[nom] = (None, nom_base, e["escalade"])
            continue
        desc = f"{len(touches)} fichier(s) depuis {nom_base}"
        if e["sans_tests"]:
            desc += " ; sans tests declares : " + ", ".join(sorted(set(e["sans_tests"])))
        if not e["cibles"]:
            rendu[nom] = (None, desc, None)
            continue
        modele = suite.get("delta")
        if not modele:
            rendu[nom] = (None, desc, f"tests.suites.{nom}.delta absent du manifeste")
            continue
        commande = commande_delta(modele, e["cibles"], e["retenus"])
        rendu[nom] = (commande, desc + " → " + " ".join(e["cibles"]), None)
    return rendu


# ---------------------------------------------------------------- lecture des sorties


def lire_cargo(lignes):
    total = {"reussis": 0, "echecs": 0, "ignores": 0}
    vus = False
    echecs, details, binaire, binaire_de = [], {}, "", {}
    compilation = []
    courant = None
    i = 0
    while i < len(lignes):
        l = lignes[i]
        m = re.match(r"\s*Running (.+?) \(.*/deps/([A-Za-z0-9_]+)-[0-9a-f]+", l)
        if m:
            binaire = f"{m.group(2)}, {m.group(1)}"
        elif re.match(r"\s*Doc-tests (\S+)", l):
            binaire = "doc-tests " + l.split()[-1]
        m = re.match(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored", l)
        if m:
            vus = True
            total["reussis"] += int(m.group(1))
            total["echecs"] += int(m.group(2))
            total["ignores"] += int(m.group(3))
        m = re.match(r"test (.+?) \.\.\. FAILED$", l)
        if m and m.group(1) not in binaire_de:
            echecs.append(m.group(1))
            binaire_de[m.group(1)] = binaire
        m = re.match(r"---- (.+?) stdout ----$", l)
        if m:
            courant = m.group(1)
            details[courant] = []
        elif courant is not None:
            # Rust recent intercale l'identifiant du thread : 'nom' (12345) panicked.
            p = re.match(r"thread '.*'(?: \(\d+\))? panicked at (.+):$", l)
            if l == "failures:" or l.startswith("test result:"):
                courant = None
            elif p:
                details[courant].append(p.group(1))
            elif l.strip() and not l.startswith("note: run with"):
                details[courant].append(l)
        # Erreur de compilation : la seule utile est la premiere, avec son lieu.
        # « error: test failed » et « error: N targets failed » sont le bilan de
        # cargo, pas une erreur de code.
        if re.match(r"error(\[E\d+\])?: ", l) and not re.match(
            r"error: (test failed|\d+ targets? failed|could not compile)", l
        ):
            lieu = ""
            for suivante in lignes[i + 1 : i + 4]:
                s = re.match(r"\s*--> (.+)", suivante)
                if s:
                    lieu = s.group(1)
                    break
            compilation.append((l, lieu))
        i += 1
    return (
        total if vus else None,
        [(n, binaire_de.get(n, ""), details.get(n, [])) for n in echecs],
        compilation,
    )


def lire_pytest(lignes):
    total = None
    for l in reversed(lignes):
        # `-q` rend le bilan nu, sans les === qui l'encadrent sinon.
        m = re.match(r"=*\s*(\d+ \w+.*?) in [\d.]+s", l)
        if m:
            total = {"reussis": 0, "echecs": 0, "ignores": 0}
            for n, quoi in re.findall(r"(\d+) (\w+)", m.group(1)):
                if quoi == "passed":
                    total["reussis"] += int(n)
                elif quoi in ("failed", "error", "errors"):
                    total["echecs"] += int(n)
                elif quoi in ("skipped", "xfailed", "deselected"):
                    total["ignores"] += int(n)
            break
    lieux = [l.strip() for l in lignes if re.match(r"^\S+\.py:\d+: \w", l)]
    echecs = []
    for l in lignes:
        m = re.match(r"(FAILED|ERROR) (\S+)(?: - (.*))?", l)
        if m:
            echecs.append((m.group(2), "", [m.group(3)] if m.group(3) else []))
    # Les lieux sortent dans l'ordre des echecs : les apparier est le mieux
    # qu'on puisse faire sans relancer, et la sortie dit que c'est un appariement.
    for k, (nom, b, d) in enumerate(echecs):
        if k < len(lieux):
            d.insert(0, lieux[k])
    return total, echecs, []


def lire_go(lignes):
    echecs, courant = [], None
    for l in lignes:
        m = re.match(r"\s*--- FAIL: (\S+)", l)
        if m:
            courant = (m.group(1), "", [])
            echecs.append(courant)
        elif courant and re.match(r"\s+\S+_test\.go:\d+: ", l):
            courant[2].append(l.strip())
    ok = sum(1 for l in lignes if re.match(r"ok\s+\S+", l))
    ko = sum(1 for l in lignes if re.match(r"FAIL\s+\S+", l))
    total = {"reussis": ok, "echecs": ko, "ignores": 0, "unite": "paquet(s)"} if ok or ko else None
    compilation = [(l, "") for l in lignes if re.match(r"\S+\.go:\d+:\d+: ", l)]
    return total, echecs, compilation


def lire_generique(lignes):
    motif = re.compile(r"(FAIL|Error|error|panic|assert|✗|✕)")
    vues = []
    for l in lignes:
        if motif.search(l) and l.strip() not in vues:
            vues.append(l.strip())
    return None, [("", "", vues[:20])] if vues else [], []


def sans_cadre_de_groupe(bloc):
    """Un ExceptionGroup imprime ses cadres derriere `  | ` et les borne de
    lignes `+ …` / `+-+---`. On rend les lignes sans ce prefixe, indentation
    relative gardee (sinon une ligne source `raise` nue passerait pour une
    exception). Forme lue sur une trace reelle python 3.14, registre #18."""
    rendu = []
    for l in bloc:
        if re.match(r"\s*(\|\s*)*\+[-+ ]", l):
            continue
        rendu.append(re.sub(r"^\s*\| ?", "", l))
    return rendu


STDLIB_POSIX = re.compile(r"/lib(64)?/python3(\.\d+)?/")
STDLIB_WINDOWS = re.compile(r"\\Lib\\", re.IGNORECASE)
DEPENDANCES = ("site-packages", "dist-packages")


def dans_la_bibliotheque(chemin):
    """Vrai pour un cadre de la bibliotheque standard (ou `<frozen …>`).

    Reconnue par motif de chemin, pas par l'interpreteur qui execute ce script :
    les bancs peuvent tourner sous un autre Python (registre #22).
    """
    if chemin.startswith("<"):
        return True
    if any(d in chemin for d in DEPENDANCES):
        return False
    if STDLIB_POSIX.search(chemin) or STDLIB_WINDOWS.search(chemin):
        return True
    racines = {sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib")}
    return any(chemin.startswith(r + os.sep) for r in racines)


def lire_unittest(lignes):
    total = None
    for i in range(len(lignes) - 1, -1, -1):
        m = re.match(r"Ran (\d+) tests? in [\d.]+s", lignes[i])
        if not m:
            continue
        n, compteurs, aucun = int(m.group(1)), {}, False
        for l in lignes[i + 1 :]:
            # Premiere ligne de statut : le stdout des bancs, tamponne, peut etre
            # vide apres le bilan et en porter une autre (mesure, registre #15).
            s = re.match(r"(OK|FAILED)(?: \((.*)\))?\s*$", l)
            if s:
                compteurs = dict(re.findall(r"([a-z][a-z ]*)=(\d+)", s.group(2) or ""))
                break
            if l.strip() == "NO TESTS RAN":
                aucun = True
                break
        if aucun:
            total = {"reussis": 0, "echecs": 0, "ignores": 0}
        else:
            c = {k.strip(): int(v) for k, v in compteurs.items()}
            ko = c.get("failures", 0) + c.get("errors", 0) + c.get("unexpected successes", 0)
            ignores = c.get("skipped", 0) + c.get("expected failures", 0)
            total = {"reussis": max(0, n - ko - ignores), "echecs": ko, "ignores": ignores}
        break

    # Une ligne de tirets suit chaque en-tete et ferme chaque bloc ; la section
    # des durees (--durations, 3.12+) suit le dernier sans separateur entre eux
    # (mesure, python 3.14 : `python3 -m unittest --durations 3`).
    separateur = re.compile(r"(=+|-+)$")
    echecs, vus = [], set()
    i = 0
    while i < len(lignes):
        m = re.match(r"(FAIL|ERROR): (\S+) \(([^()\s]+)\)(.*)$", lignes[i])
        if not m or lignes[i].rstrip() in vus:
            i += 1
            continue
        vus.add(lignes[i].rstrip())
        meth, ident = m.group(2), m.group(3)
        # 3.11+ ecrit l'identifiant complet, avant la methode seule apres la classe.
        nom = ident if ident.endswith("." + meth) else ident + "." + meth
        nom += m.group(4).rstrip()
        i += 1
        while i < len(lignes) and separateur.match(lignes[i]):
            i += 1
        bloc = []
        while (
            i < len(lignes)
            and not separateur.match(lignes[i])
            and lignes[i].strip() != "Slowest test durations"
        ):
            bloc.append(lignes[i])
            i += 1
        # La sortie capturee par -b (`Stdout:`/`Stderr:`, mesure registre #19) et
        # les traces qu'y journalise le code teste ne sont pas l'echec : la zone
        # utile s'arrete a la premiere de ces lignes.
        for k, l in enumerate(bloc):
            if l.rstrip() in ("Stdout:", "Stderr:"):
                bloc = bloc[:k]
                break
        bloc = sans_cadre_de_groupe(bloc)
        # Avec une chaine (`raise ... from`, ou exception pendant le traitement
        # d'une autre), l'echec est l'exception finale : on repart apres la
        # derniere ligne de liaison (mesure, python 3.14, registre #18).
        for k in range(len(bloc) - 1, -1, -1):
            if re.match(
                r"(The above exception was the direct cause|During handling of the above)", bloc[k]
            ):
                bloc = bloc[k + 1 :]
                break
        detail = []
        lieux_bruts = [re.match(r'\s*File "(.+)", line (\d+)(?:, in |\s*$)', l) for l in bloc]
        lieux = [f"{x.group(1)}:{x.group(2)}" for x in lieux_bruts if x]
        # Dernier cadre du projet : un cadre de la bibliotheque standard (chemin
        # `/lib[64]/python3[.N]/` ou `\\Lib\\`, cadre `<...>`, jamais sous
        # site-packages/dist-packages) n'est le lieu que s'il n'y en a pas d'autre
        # (erreur de chargement : le dernier cadre brut est unittest/loader.py,
        # mesure registre #18).
        propres = [x for x in lieux if not dans_la_bibliotheque(x.rsplit(":", 1)[0])]
        if lieux:
            detail.append((propres or lieux)[-1])
        # La ligne d'exception suit le dernier `File` : non indentee, `Type: message`
        # ou nom seul (`<locals>` admis). La fin d'un diff multiligne ne passe pas
        # (mesure, registre #16).
        debut_exc = max((k for k, x in enumerate(lieux_bruts) if x), default=None)
        exception = None
        if debut_exc is not None:
            exception = next(
                (
                    l.strip()
                    for l in bloc[debut_exc + 1 :]
                    if re.match(r"[A-Za-z_][\w.<>]*(: .*)?\s*$", l)
                ),
                None,
            )
        if exception is None:
            pleines = [l.strip() for l in bloc if l.strip()]
            exception = pleines[-1] if pleines else None
        if exception:
            detail.append(exception)
        echecs.append((nom, "", detail))
    return total, echecs, []


LECTEURS = {
    "cargo": lire_cargo,
    "pytest": lire_pytest,
    "go": lire_go,
    "unittest": lire_unittest,
    "generique": lire_generique,
}


def lire_durees(forme, lignes):
    """Les bancs les plus lents, [(secondes, nom)] decroissant, ou [] : la
    sortie ne les donne que si la commande du manifeste les demande
    (`--durations`), et ce script ne l'ajoute jamais."""
    durees = []
    if forme == "go":
        for l in lignes:
            m = re.match(r"\s*--- (?:PASS|FAIL): (\S+) \((\d+(?:\.\d+)?)s\)", l)
            if m:
                durees.append((float(m.group(2)), m.group(1)))
    elif forme in ("pytest", "unittest"):
        if forme == "pytest":
            entete = re.compile(r"=+ slowest .*durations? =+$")
            ligne = re.compile(r"\s*(\d+(?:\.\d+)?)s (?:call|setup|teardown)\s+(\S.*)$")
        else:
            entete = re.compile(r"Slowest test durations$")
            ligne = re.compile(r"\s*(\d+(?:\.\d+)?)s\s+(\S.*)$")
        dedans = False
        for l in lignes:
            if entete.match(l.strip()):
                dedans = True
            elif dedans and re.match(r"=+|Ran \d+ tests? in ", l):
                dedans = False
            elif dedans:
                m = ligne.match(l)
                if m:
                    durees.append((float(m.group(1)), m.group(2).rstrip()))
    return sorted(durees, key=lambda d: d[0], reverse=True)


# ---------------------------------------------------------------- execution


def verifier_types(objet, chemin, attendus):
    """Sort en 2 si une cle presente de `objet` n'a pas la forme attendue :
    `chaine`, `liste` (de chaines) ou `unites` (objet chemin → chaine ou null)."""
    formes = {
        "chaine": (lambda v: isinstance(v, str), "une chaine"),
        "liste": (
            lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
            "une liste de chaines",
        ),
        "unites": (
            lambda v: (
                isinstance(v, dict) and all(x is None or isinstance(x, str) for x in v.values())
            ),
            "un objet {prefixe: cible | null}",
        ),
    }
    for cle, forme in attendus.items():
        valide, attendu = formes[forme]
        if cle in objet and not valide(objet[cle]):
            sortir(f"{chemin}.{cle} doit etre {attendu}.")


class ObjetADoublons(dict):
    """Objet JSON dont une cle apparait deux fois : `doublons` les nomme. Le
    contenu reste celui de json.load (la derniere valeur gagne)."""

    doublons = ()


def lire_sans_perdre_les_doublons(paires):
    objet = dict(paires)
    if len(objet) == len(paires):
        return objet
    vus, doubles = set(), []
    for cle, _ in paires:
        if cle in vus and cle not in doubles:
            doubles.append(cle)
        vus.add(cle)
    resultat = ObjetADoublons(objet)
    resultat.doublons = doubles
    return resultat


def doublons_sous(valeur, chemin):
    """Chemins des objets a cle repetee sous `valeur`. Pile explicite : un
    manifeste profond ne doit pas epuiser la recursion de Python (mesure,
    registre #20 : 1100 niveaux -> RecursionError avec la forme recursive)."""
    trouves, pile = [], [(valeur, chemin)]
    while pile:
        v, ch = pile.pop()
        if isinstance(v, dict):
            if getattr(v, "doublons", ()):
                trouves.append(f"{ch} ({', '.join(v.doublons)})")
            pile.extend((x, f"{ch}.{cle}") for cle, x in reversed(list(v.items())))
    return trouves


def suites_du_manifeste(conf, racine_json=None):
    """Valide la forme a suites avant toute execution et rend [(nom, suite)]
    dans l'ordre de declaration. Toute erreur sort en 2 : aucune suite ne
    tourne tant que le manifeste n'est pas lisible en entier."""
    suites = conf["suites"]
    if not isinstance(suites, dict) or not suites:
        sortir("tests.suites doit etre un objet non vide {nom: suite}.")
    # json.load garde la derniere valeur : la premiere ne tournerait jamais.
    doubles = doublons_sous(conf, "tests")
    if "tests" in getattr(racine_json, "doublons", ()):
        doubles.append("manifeste (tests)")
    if doubles:
        sortir("cle declaree deux fois : " + " ; ".join(doubles))
    en_trop = sorted(set(conf) - CLES_TESTS_A_SUITES)
    if en_trop:
        sortir(
            "avec tests.suites, ces cles se declarent dans une suite, pas dans tests : "
            + ", ".join(en_trop)
        )
    verifier_types(
        conf, "tests", {"ignorer": "liste", "tout_si": "liste", "branche_principale": "chaine"}
    )
    for nom, suite in suites.items():
        # Le nom finit entre crochets dans le verdict et dans le nom du journal.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", nom):
            sortir(f"tests.suites : nom de suite invalide '{nom}' (lettres, chiffres, _ et -).")
        # Le nom de fichier se borne en octets, pas en caracteres (registre #21).
        if len(nom.encode()) > 64:
            sortir(
                f"tests.suites : nom de suite trop long ({len(nom.encode())} > 64 octets) : "
                f"'{nom[:20]}...'"
            )
        if not isinstance(suite, dict):
            sortir(f"tests.suites.{nom} doit etre un objet.")
        longues = sorted(k for k in suite if len(k.encode()) > 64)
        if longues:
            sortir(f"tests.suites.{nom} : cle de plus de 64 octets : '{longues[0][:20]}...'")
        if isinstance(suite.get("delta"), str) and not suite["delta"].strip():
            sortir(f"tests.suites.{nom}.delta vide ou blanc.")
        globales = sorted(k for k in suite if k in ("ignorer", "branche_principale"))
        if globales:
            sortir(f"tests.suites.{nom} : {', '.join(globales)} se declare au niveau de tests.")
        inconnues = sorted(
            k for k, v in suite.items() if k not in CLES_NON_MODES and not isinstance(v, str)
        )
        if inconnues:
            sortir(f"tests.suites.{nom} : cle(s) inconnue(s) : {', '.join(inconnues)}")
        verifier_types(
            suite,
            f"tests.suites.{nom}",
            {"unites": "unites", "tout_si": "liste", "sortie": "chaine", "delta": "chaine"},
        )
        if suite.get("sortie", "generique") not in LECTEURS:
            sortir(
                f"tests.suites.{nom}.sortie '{suite['sortie']}' inconnue (formes : "
                + ", ".join(LECTEURS)
                + ")."
            )
        complet = suite.get("complet")
        if not isinstance(complet, str) or not complet:
            sortir(
                f"tests.suites.{nom}.complet absent : chaque suite declare sa commande complete."
            )
        # `bash -lc " "` rend 0 : une commande blanche ferait un PASS sans rien lancer.
        blanches = sorted(
            k
            for k, v in suite.items()
            if (k == "complet" or k not in CLES_NON_MODES) and not v.strip()
        )
        if blanches:
            sortir(f"tests.suites.{nom} : commande vide ou blanche : {', '.join(blanches)}")
    return list(suites.items())


def dossier_des_journaux(racine):
    dossier = os.path.join(
        git("rev-parse", "--absolute-git-dir") or os.path.join(racine, ".git"), "atelier"
    )
    os.makedirs(dossier, exist_ok=True)
    return dossier


def executer(commande, journal):
    """Lance `commande`, sortie brute au journal. Rend (code, duree, lignes)."""
    debut = time.time()
    with open(journal, "w", errors="replace") as j:
        j.write(f"$ {commande}\n")
        j.flush()
        # Shell login, pour la meme raison qu'atelier-gate.sh : rustup, nvm,
        # pyenv s'installent dans le profil, qu'un shell non login ne lit pas.
        code = subprocess.run(
            ["bash", "-lc", commande], stdout=j, stderr=subprocess.STDOUT, check=False
        ).returncode
    duree = time.time() - debut
    with open(journal, errors="replace") as relecture:
        lignes = relecture.read().splitlines()
    return code, duree, lignes


def rapporter(mode, nom, commande, forme, selection, journal, racine):
    """Lance une suite et imprime son bloc de verdict. `nom` vaut None pour la
    forme a plat : pas de crochets, sortie d'avant les suites. Rend (code, duree)."""
    code, duree, lignes = executer(commande, journal)
    total, echecs, compilation = LECTEURS.get(forme, lire_generique)(lignes)

    unite = (total or {}).get("unite", "tests")
    if total:
        compte = (
            f"{total['reussis']} reussis, {total['echecs']} echec(s), {total['ignores']} ignore(s)"
        )
        if unite != "tests":
            compte += " — " + unite
    else:
        compte = f"compte non reconnu (sortie '{forme}')"
    verdict = "PASS" if code == 0 else "FAIL"
    etiquette = f"TESTS {mode}" if nom is None else f"TESTS {mode} [{nom}]"
    print(f"{etiquette} : {verdict} — {compte} ({duree:.1f}s)")

    if code != 0:
        if compilation and not (total and total["reussis"]):
            print("  ✗ ne compile pas :")
            for err, lieu in compilation[:3]:
                print("      " + couper(err) + ("  @ " + lieu if lieu else ""))
        for nom_echec, binaire, detail in echecs[:MAX_ECHECS_DETAILLES]:
            if nom_echec:
                print("  ✗ " + couper(nom_echec + ("  [" + binaire + "]" if binaire else "")))
            for d in detail[:MAX_LIGNES_PAR_ECHEC]:
                print("      " + couper(d))
        if len(echecs) > MAX_ECHECS_DETAILLES:
            print(f"  … et {len(echecs) - MAX_ECHECS_DETAILLES} autre(s) — voir le journal")
        if not echecs and not compilation:
            # Rouge sans echec reconnu : un code de sortie ne ment pas, la
            # lecture si. On montre la fin du journal plutot que rien.
            print("  sortie non reconnue — fin du journal :")
            for l in [l for l in lignes if l.strip()][-12:]:
                print("      " + couper(l))
    if duree >= SEUIL_LENTS:
        # Meme verte : une suite lente se raccourcit en sachant ou va le temps.
        lents = lire_durees(forme, lignes)[:NB_LENTS]
        if lents:
            print(couper("  lents     : " + " ; ".join(f"{s:.1f}s {n}" for s, n in lents)))
        else:
            print(f"  lents     : durees non disponibles (sortie '{forme}')")
    if selection:
        print("  selection : " + selection)
    print("  journal   : " + os.path.relpath(journal, racine))
    if code != 0 and os.environ.get("CI"):
        # En CI, personne ne paie le contexte, et le journal meurt avec la
        # machine : on le deverse.
        print("---- journal complet ----" if nom is None else f"---- journal complet [{nom}] ----")
        print("\n".join(lignes))
    return code, duree


def alerter_si_long(duree_totale):
    if duree_totale > SEUIL_ALERTE:
        print(
            f"⚠ {duree_totale:.1f}s : le delai Bash est de 120 s — "
            "lancer en arriere-plan ou rendre la commande"
        )


def main_suites(conf, mode, depuis, liste, extra, suite_demandee, racine, racine_json=None):
    """La forme a suites : tout se resout avant la premiere execution, puis
    chaque suite tourne a son tour, sans arret au premier rouge."""
    suites = suites_du_manifeste(conf, racine_json)
    retenues = suites
    if suite_demandee is not None:
        retenues = [(n, s) for n, s in suites if n == suite_demandee]
        if not retenues:
            sortir(
                f"--suite {suite_demandee} : pas de suite de ce nom (connues : "
                + ", ".join(n for n, _ in suites)
                + ")."
            )

    # plan : [(nom, suite, commande | None, selection, ligne_si_rien_ne_tourne)]
    plan = []
    if mode == "delta":
        choix = selectionner_suites(conf, suites, depuis)
        for nom, suite in retenues:
            commande, selection, escalade = choix[nom]
            if escalade:
                plan.append((nom, suite, suite["complet"], "delta → COMPLET : " + escalade, ""))
            elif commande is None:
                ligne = f"TESTS delta [{nom}] : RIEN A LANCER — {selection}"
                plan.append((nom, suite, None, selection, ligne))
            else:
                plan.append((nom, suite, commande, selection, ""))
    else:

        def commande_de_suite(suite):
            c = suite.get(mode)
            return c if mode not in CLES_NON_MODES and isinstance(c, str) and c else None

        if not any(commande_de_suite(s) for _, s in retenues):
            sortir(f"mode '{mode}' : ni tests.{mode} ni commande de repli dans le manifeste.")
        for nom, suite in retenues:
            commande = commande_de_suite(suite)
            ligne = f"TESTS {mode} [{nom}] : SANS OBJET — pas de cle '{mode}' dans cette suite"
            plan.append((nom, suite, commande, "", "" if commande else ligne))

    lancees = [p for p in plan if p[2]]
    if extra and len(lancees) >= 2:
        sortir("-- args demande --suite quand plusieurs suites tournent")
    if extra:
        bout = " " + " ".join(shlex.quote(a) for a in extra)
        plan = [(n, s, c + bout if c else c, sel, l) for n, s, c, sel, l in plan]

    if liste:
        for nom, _, commande, selection, _ in plan:
            print(f"commande  [{nom}] : " + (commande or "(rien)"))
            if selection:
                print(f"selection [{nom}] : " + selection)
        return 0

    dossier = dossier_des_journaux(racine) if lancees else None
    rouge, duree_totale = False, 0.0
    for nom, suite, commande, selection, ligne in plan:
        if not commande:
            print(ligne)
            continue
        journal = os.path.join(dossier, f"tests-{mode}.{nom}.log")
        forme = suite.get("sortie", "generique")
        code, duree = rapporter(mode, nom, commande, forme, selection, journal, racine)
        rouge = rouge or code != 0
        duree_totale += duree
    alerter_si_long(duree_totale)
    return 1 if rouge else 0


def main(argv):
    depuis, liste, extra, args, suite_demandee = None, False, [], [], None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            extra = argv[i + 1 :]
            break
        if a == "--depuis":
            if i + 1 >= len(argv):
                sortir("--depuis attend une reference git")
            depuis = argv[i + 1]
            i += 1
        elif a == "--suite":
            if i + 1 >= len(argv):
                sortir("--suite attend un nom de suite")
            if suite_demandee is not None:
                sortir("--suite ne se donne qu'une fois")
            suite_demandee = argv[i + 1]
            i += 1
        elif a == "--liste":
            liste = True
        else:
            args.append(a)
        i += 1
    if len(args) != 1:
        sortir("usage: atelier-tests.py <delta|complet|...> [--depuis REF] [--liste] [-- args]")
    mode = args[0]

    racine = git("rev-parse", "--show-toplevel") or os.getcwd()
    os.chdir(racine)
    manifeste = os.path.join(racine, ".claude", "project.json")
    try:
        with open(manifeste) as fm:
            m = json.load(fm, object_pairs_hook=lire_sans_perdre_les_doublons)
    except FileNotFoundError:
        sortir(f"pas de manifeste ({manifeste}) — projet non amorce, lancer /atelier-init.")
    except ValueError as e:
        sortir(f"manifeste illisible — {e}")
    except RecursionError:
        sortir("manifeste illisible — imbrication trop profonde.")
    if not isinstance(m, dict):
        sortir("manifeste illisible — la racine n'est pas un objet.")
    conf = m.get("tests") or {}

    # La forme se lit a la presence de `suites`, jamais a leur nombre : une
    # seule suite declaree garde crochets et journal nomme.
    if isinstance(conf, dict) and isinstance(conf.get("suites"), dict):
        return main_suites(conf, mode, depuis, liste, extra, suite_demandee, racine, m)
    if suite_demandee is not None:
        sortir("--suite demande la forme a suites du manifeste (tests.suites).")

    def commande_ou_repli(nom):
        c = conf.get(nom)
        if isinstance(c, str) and c:
            return c
        # Manifeste d'avant la section `tests` : on retombe sur `commandes`, sauf
        # si elle pointe sur ce script, ce qui ferait boucler.
        repli = {"complet": "test", "rapide": "test:rapide"}.get(nom)
        c = (m.get("commandes") or {}).get(repli or "")
        if c and "atelier-tests" not in c:
            return c
        sortir(f"mode '{nom}' : ni tests.{nom} ni commande de repli dans le manifeste.")

    selection = ""
    if mode == "delta":
        commande, selection, escalade = selectionner(conf, depuis)
        if escalade:
            selection = "delta → COMPLET : " + escalade
            commande = commande_ou_repli("complet")
        elif commande is None:
            print("TESTS delta : RIEN A LANCER — " + selection)
            return 0
    else:
        commande = commande_ou_repli(mode)

    if extra:
        commande += " " + " ".join(shlex.quote(a) for a in extra)
    if liste:
        print("commande  : " + commande)
        if selection:
            print("selection : " + selection)
        return 0

    journal = os.path.join(dossier_des_journaux(racine), f"tests-{mode}.log")
    forme = conf.get("sortie", "generique")
    code, duree = rapporter(mode, None, commande, forme, selection, journal, racine)
    alerter_si_long(duree)
    return 1 if code != 0 else 0


if __name__ == "__main__":
    # Un nom de fichier non UTF-8 (surrogateescape) ne doit pas faire planter un print.
    sys.stdout.reconfigure(errors="replace")
    sys.exit(main(sys.argv[1:]))
