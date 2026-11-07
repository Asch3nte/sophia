#!/usr/bin/env bash
# Executeur de portes de l'atelier. Stack-agnostique : il ne connait aucune
# commande, il les lit dans .claude/project.json.
#   usage: atelier-gate.sh <nom-de-porte>
#          atelier-gate.sh --verdict <nom-de-porte>
# `--verdict` : une ligne par etape, sortie des etapes dans un journal par
# etape, et pour la porte pre-commit une empreinte qui saute une porte deja
# verte sur le meme arbre, le meme index et la meme branche depuis moins de 30
# min (cle de manifeste `empreinte_sans_index: true` : l'index n'en fait plus partie).
# Les etapes recoivent ATELIER_PORTE_EN_COURS=<porte>. Une porte lancee par une
# etape (hook d'un `git commit` d'etape) est imbriquee : ni verrou, ni cache, et
# ses journaux dans un dossier propre a l'appel (sinon elle attendait le verrou
# que tient la porte exterieure, qui attend son etape : interblocage).
set -uo pipefail

IMBRIQUEE="${ATELIER_PORTE_EN_COURS:-}"

VERDICT=
for A in "$@"; do [ "$A" = "--verdict" ] && VERDICT=1; done
if [ -n "$VERDICT" ]; then
  if [ "$#" -ne 2 ]; then PORTE=; elif [ "$1" = "--verdict" ]; then PORTE="$2"; else PORTE="$1"; fi
  case "$PORTE" in ""|-*) echo "usage: $0 [--verdict] <porte>" >&2; exit 2 ;; esac
else
  PORTE="${1:-}"
  if [ -z "$PORTE" ]; then echo "usage: $0 <porte>" >&2; exit 2; fi
fi

RACINE="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
MANIFESTE="$RACINE/.claude/project.json"
GITDIR="$(git rev-parse --absolute-git-dir 2>/dev/null || true)"

# Un verdict autre que PASS ne laisse jamais d'empreinte de la porte
# pre-commit derriere lui : sinon l'appel suivant sauterait une porte rouge.
oublier_empreinte() {
  if [ -n "$VERDICT" ] && [ "$PORTE" = "pre-commit" ] && [ -n "$GITDIR" ] && [ -z "${CI:-}" ] \
     && [ -z "$IMBRIQUEE" ]; then
    J="$GITDIR/atelier/porte-pre-commit.json"
    # Suppression impossible (dossier non inscriptible) : on reecrit le JSON en
    # FAIL, faute de quoi le prochain appel sauterait une porte rouge.
    rm -f "$J" 2>/dev/null || [ ! -e "$J" ] \
      || printf '{"format": 1, "verdict": "FAIL"}' > "$J" 2>/dev/null \
      || echo "atelier: cache de porte non invalidable : $J"
  fi
}

if [ ! -f "$MANIFESTE" ]; then
  echo "atelier: pas de manifeste ($MANIFESTE) — projet non amorce." >&2
  echo "atelier: lancer /atelier-init dans Claude Code." >&2
  oublier_empreinte; exit 2
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "atelier: python3 requis pour lire le manifeste." >&2; oublier_empreinte; exit 2
fi

# Rend une ligne "cle<TAB>commande" par etape de la porte. Toute forme inattendue
# (racine non objet, porte non liste, etape non chaine...) = manifeste illisible ;
# la sortie n'est emise qu'une fois toutes les etapes validees, et le code de
# sortie du lecteur est controle : jamais de « porte vide » sur un plantage.
# La commande est encodee (`\` `\n` `\r` `\t`, decodee par `printf %b` et par
# le mode --verdict) : une commande sur plusieurs lignes s'execute entiere, au lieu
# d'etre coupee en etapes (mesure avant correctif : "true\nfalse" -> PASS). Une
# cle ne peut pas porter ce qui la couperait, ni une commande d'octet nul, ni
# etre vide (la ligne "\tcmd" perdait sa cle au decoupage : la commande devenait
# la cle, et l'etape un vert sans rien lancer). Les marqueurs commencent par \r,
# qu'aucune cle ne porte et que l'encodage retire des commandes : une cle ne
# peut pas les imiter.
ETAPES="$(python3 -S - "$MANIFESTE" "$PORTE" <<'PY'
import _signal,sys
# Meme gestionnaire que la porte, plus bas : voir ses commentaires.
_recu=[]
def _sur_signal(n,_f):
    _recu.append(128+n); sys.exit(128+n)
sys.unraisablehook=lambda u: _recu or sys.__unraisablehook__(u)
for _s in (_signal.SIGINT, _signal.SIGTERM, _signal.SIGHUP):
    if _signal.getsignal(_s)!=_signal.SIG_IGN:
        _signal.signal(_s, _sur_signal)
import json
def invalide(raison):
    print("\rMANIFESTE_INVALIDE\t%s"%raison); sys.exit(0)
def encode(s):
    return s.replace("\\","\\\\").replace("\n","\\n").replace("\r","\\r").replace("\t","\\t")
try:
    try:
        m=json.load(open(sys.argv[1]))
    except Exception as e:
        invalide(e)
    if not isinstance(m,dict): invalide("la racine n'est pas un objet")
    porte=sys.argv[2]
    portes=m.get("portes", m.get("gates"))
    cmds=m.get("commandes", m.get("commands"))
    portes={} if portes is None else portes
    cmds={} if cmds is None else cmds
    if not isinstance(portes,dict): invalide("'portes' n'est pas un objet")
    if not isinstance(cmds,dict): invalide("'commandes' n'est pas un objet")
    if porte not in portes:
        print("\rPORTE_INCONNUE\t%s"%(", ".join(sorted(portes)) or "(aucune)")); sys.exit(0)
    if not isinstance(portes[porte],list): invalide("la porte '%s' n'est pas une liste"%porte)
    lignes=[]
    for cle in portes[porte]:
        if not isinstance(cle,str): invalide("etape de la porte '%s' qui n'est pas une chaine"%porte)
        if not cle or any(c in cle for c in "\t\n\r\0"):
            invalide("cle d'etape %s : vide, tabulation, fin de ligne ou octet nul"%json.dumps(cle))
        if cle not in cmds:
            lignes.append("\rABSENTE\t%s"%encode(cle)); continue
        cmd="%s"%(cmds[cle],)
        if "\0" in cmd: invalide("commande %s : octet nul"%json.dumps(cle))
        lignes.append("%s\t%s"%(cle,encode(cmd)))
    print("\n".join(lignes))
    if _recu: sys.exit(_recu[0])  # en dernier : bash ne voit que le code de sortie
except SystemExit:
    raise
except BaseException as e:
    invalide("%s: %s"%(type(e).__name__,e))
PY
)" || {
  CODE=$?; oublier_empreinte
  case "$CODE" in 129|130|143) exit "$CODE" ;; esac  # signal recu par le lecteur seul
  echo "atelier: manifeste illisible — lecteur en echec (code $CODE)" >&2; exit 2
}

case "$ETAPES" in
  $'\r'MANIFESTE_INVALIDE*) echo "atelier: manifeste illisible — ${ETAPES#*$'\t'}" >&2; oublier_empreinte; exit 2 ;;
  $'\r'PORTE_INCONNUE*)     echo "atelier: porte '$PORTE' absente du manifeste. Portes connues : ${ETAPES#*$'\t'}" >&2; oublier_empreinte; exit 2 ;;
esac
if [ -z "$ETAPES" ]; then echo "atelier: porte '$PORTE' vide, rien a faire."; exit 0; fi
export ATELIER_PORTE_EN_COURS="$PORTE"

if [ -n "$VERDICT" ]; then
  # `exec` : le processus de la porte devient python, si bien qu'un SIGTERM
  # envoye a la porte atteint le gestionnaire qui nettoie l'index temporaire.
  # Les etapes passent par le descripteur 3, pas par l'argv : une chaine de plus
  # de 128 Kio y donnait E2BIG, rc=126 (mesure avant correctif). Les etapes ne
  # l'heritent pas : subprocess ferme les descripteurs >= 3 (close_fds, defaut ;
  # mesure : /proc/<pid>/fd/3 absent dans l'etape, lu ou non).
  exec python3 -S - "$RACINE" "$MANIFESTE" "$PORTE" "$GITDIR" "$IMBRIQUEE" 3<<<"$ETAPES" <<'PY'
import _signal, sys
# Gestionnaire en PREMIERE instruction, python lance avec `-S` (aucune dependance au
# `site` : stdlib seule) : un SIGINT pendant l'import de `site` ou des modules
# ci-dessous sortait en trace, voire en code 1 (mesure, balayage). `_signal` et non
# `signal` : deja dans sys.modules a l'entree (mesure), son import n'execute aucun
# python, quand `import signal` tire `enum`, ou un SIGINT sans gestionnaire sortait en
# trace ou se perdait (mesure, balayage). Residu, avant ce code : SIGINT pendant
# l'initialisation de l'interpreteur, trace en ligne 0 (code 130) ou `Fatal Python
# error` en code 1 (mesure, balayage). Residu accepte, cote bash : un SIGINT recu
# pendant un `$(...)` du demarrage est absorbe par bash (73/27 947 essais sous 6 fils,
# 0/3 224 a un fil), ou avale avant le gestionnaire (1/~72 000) ; la porte va alors au
# bout, le verdict est vrai, l'interruption est perdue (mesure, balayage). Le contrat
# ne vaut que pour un signal recu par python : il ne finit pas en PASS. Un signal
# IGNORE a l'entree le reste (job `&` non interactif, `nohup`).
# SystemExit dans le fil principal : les `finally` tournent, et subprocess.run
# tue l'etape en cours avant de relancer l'exception
# (/usr/lib64/python3.14/subprocess.py:571-574, `except: process.kill()`).
# Sans gestionnaire, Python >= 3.8 sort par SIGINT (130) AVEC une trace (mesure) :
# le gestionnaire ne retire que la trace.
# Le SystemExit peut tomber dans un rappel weakref de l'import, qui l'avale et
# l'affiche, et la porte allait jusqu'a PASS (mesure, balayage : « Exception
# ignored while calling weakref callback ») : d'ou `_recu`, relu avant tout verdict,
# et le crochet qui tait cet affichage une fois le signal recu. `_retenu` differe la
# sortie le temps de creer ou retirer un temporaire : coupes la, mkdtemp n'a pas rendu
# son nom ou rmtree s'arrete en route (`atelier-index-*` restant, mesure).
_recu, _retenu = [], False


def _sur_signal(n, _f):
    _recu.append(128 + n)
    if not _retenu:
        sys.exit(128 + n)


sys.unraisablehook = lambda u: _recu or sys.__unraisablehook__(u)
for _s in (_signal.SIGINT, _signal.SIGTERM, _signal.SIGHUP):
    if _signal.getsignal(_s) != _signal.SIG_IGN:
        _signal.signal(_s, _sur_signal)
import hashlib, json, os, re, shutil, stat, subprocess, tempfile, time
from subprocess import DEVNULL, PIPE, STDOUT

try:
    import fcntl
except ImportError:  # hors Unix : pas de verrou
    fcntl = None


def honorer_signal():
    """Leve la retenue (`_retenu` retombe) et sort si un signal est tombe."""
    global _retenu
    _retenu = False
    if _recu:
        sys.exit(_recu[0])


honorer_signal()

racine, manifeste, porte, git_dir, imbriquee = sys.argv[1:6]
with os.fdopen(3, "rb") as _f:
    etapes = os.fsdecode(_f.read())
# Locale du hook non UTF-8 : sans cela '✓' leve UnicodeEncodeError apres les etapes.
sys.stdout.reconfigure(errors="replace")

CACHE = porte == "pre-commit" and bool(git_dir) and not os.environ.get("CI") and not imbriquee
SANS_CACHE = os.environ.get("ATELIER_SANS_CACHE", "") not in ("", "0")
JSON_CACHE = os.path.join(git_dir, "atelier", "porte-pre-commit.json") if git_dir else ""
VALIDITE = 1800
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
SUITE = re.compile(r"TESTS [^ ]+( \[[^\]]*\])? : ")
# Premier diagnostic, regles b) a d) : gravite en TETE de ligne (lieu facultatif
# devant), puis ligne qui commence par un lieu, puis premiere ligne hors cadre de
# code, diff, bandeau ou progression. Une regle « contient error » prenait des
# lignes de code, des bancs verts et la progression de cargo (18 sorties d'outils
# reels, scratchpad adv1/corpus : 7 diagnostics faux avant, 0 apres).
LIEU = r"(?:(?!\d+:)[^\s:]+(?::\d+)+:?|\S+\(\d+,\d+\):)"  # f.py:3:5, f.ts(3,7): ; pas 16:40:01
LIEU_G = r"(?:[^\s:]+(?::\d+)+:?|\S+\(\d+,\d+\):)"  # 3:10 admis devant une gravite (eslint)
GRAVE = re.compile(r"^(?:---\s+|%s\s+(?:-\s+)?)?(?:(?:thread\s+'[^']*'\s+(?:\(\d+\)\s+)?)?(?i:error|erreur|fatal|panic(?:ked)?|fail(?:ed|ure)?)\b|E\s)"
                   r"|^\w*(?:Error|Exception):" % LIEU_G)
EN_TETE = re.compile(r"^%s" % LIEU)
HORS = re.compile(r"^(?:\d*\s*[|│]|\d*\s*[-+]\s|-->|=\s|\^|[=_!*#~-]{3,}"
                  r"|(?:Compiling|Checking|Finished|Running|Fresh|Download(?:ed|ing)|Updating|Locking"
                  r"|Blocking|Adding)\s|(?:platform|rootdir|configfile|cachedir|plugins|collecting|collected)\b)")


def dire(ligne):
    print(ligne, flush=True)


def git(args, env=None):
    r = subprocess.run(["git"] + args, cwd=racine, env=env, stdin=DEVNULL,
                       stdout=PIPE, stderr=DEVNULL)
    return r.returncode, r.stdout.decode("utf-8", "replace").strip()


def empreinte():
    """SHA-256 de l'arbre (non suivis compris), de HEAD, de l'index, de la branche,
    du manifeste et des versions d'outils ; None si un calcul echoue. L'index reel
    n'est que lu : `git add -A` travaille sur une copie."""
    global _retenu
    tmp = None
    try:
        _retenu = True
        tmp = tempfile.mkdtemp(prefix="atelier-index-")
        honorer_signal()
        reel = os.environ.get("GIT_INDEX_FILE") or os.path.join(git_dir, "index")
        copie = os.path.join(tmp, "index")  # inexistante si pas d'index reel
        if os.path.exists(reel):
            # copy2 : la date de l'index est conservee, donc git garde sa detection
            # "racy" (entree non anterieure a l'index) ; avec copyfile, un fichier modifie
            # a taille egale dans la meme seconde que l'indexation restait invisible
            # (mesure : tree/blob lu apres add -A, copyfile -> ancien contenu, copy2 -> nouveau).
            shutil.copy2(reel, copie)
        env = dict(os.environ, GIT_INDEX_FILE=copie)
        # Ce qui est indexe et la branche : une etape peut en dependre (lint-staged,
        # `git diff --cached`, garde de branche), et `add -A` efface le premier
        # (mesure avant correctif : commit abandonne, `git add`, second commit
        # saute la porte et passe le contenu refuse).
        index = "aucun"
        if os.path.exists(copie):
            code, index = git(["write-tree"], env)  # index en conflit : echec, pas de cache
            if code != 0 or not index:
                return None
        code, ref = git(["symbolic-ref", "-q", "HEAD"])
        ref = ref if code == 0 and ref else "detachee"
        if git(["add", "-A"], env)[0] != 0:
            return None
        code, arbre = git(["write-tree"], env)
        if code != 0 or not arbre:
            return None
        code, head = git(["rev-parse", "-q", "--verify", "HEAD"])
        with open(manifeste, "rb") as f:
            brut = f.read()
        manif = hashlib.sha256(brut).hexdigest()
        # Cle facultative : seul `true` booleen l'active ; tout autre cas = index compris.
        try:
            sans_index = json.loads(brut).get("empreinte_sans_index") is True
        except (ValueError, AttributeError):
            sans_index = False
        # Un seul shell login, comme les etapes ; le marqueur isole les
        # versions d'un eventuel bavardage du profil.
        script = ('echo @@atelier-versions@@; for c in "rustc -V" "python3 -V" "node -v"; do '
                  'o=$($c 2>&1 </dev/null) || o=absent; [ -n "$o" ] || o=absent; '
                  'printf "%s\\n" "$o" | head -n1; done')
        r = subprocess.run(["bash", "-lc", script], cwd=racine, stdin=DEVNULL,
                           stdout=PIPE, stderr=DEVNULL)
        versions = r.stdout.decode("utf-8", "replace").split("@@atelier-versions@@\n")[-1].splitlines()
        if len(versions) != 3:
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        _retenu = True
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        honorer_signal()
    texte = "format=1\narbre=%s\nhead=%s\n%sref=%s\nmanifeste=%s\nrustc=%s\npython3=%s\nnode=%s\n" % (
        arbre, head if code == 0 and head else "aucun", "" if sans_index else "index=%s\n" % index,
        ref, manif, *versions)
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def age_du_cache(emp):
    """Minutes depuis le PASS enregistre pour cette empreinte, ou None."""
    try:
        with open(JSON_CACHE, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or type(d.get("format")) is not int or d["format"] != 1:
            return None
        date = d.get("date")
        if d.get("verdict") != "PASS" or d.get("empreinte") != emp or type(date) not in (int, float):
            return None
        age = time.time() - date
    except FileNotFoundError:
        return None
    except Exception:
        # Illisible, JSON pathologique (RecursionError, MemoryError...) : pas de cache,
        # et le fichier fautif part s'il le peut, sans trace.
        oublier_cache()
        return None
    return int(age // 60) if 0 <= age < VALIDITE else None


def ecrire_cache(emp):
    tmp = None
    try:
        os.makedirs(os.path.dirname(JSON_CACHE), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(JSON_CACHE), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"format": 1, "empreinte": emp, "verdict": "PASS", "date": int(time.time())}, f)
        os.replace(tmp, JSON_CACHE)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def invalidable():
    """Vrai si le JSON pourrait etre retire ou reecrit : la lecture ne saute jamais
    sur un PASS qu'un FAIL ne pourrait pas defaire (mesure avant correctif : JSON
    444 dans atelier/ 555 -> FAIL, puis l'appel suivant saute en PASS)."""
    return (os.access(os.path.dirname(JSON_CACHE), os.W_OK | os.X_OK)
            or os.access(JSON_CACHE, os.W_OK))


def oublier_cache(verdict="FAIL"):
    """Retire le JSON ; sinon le reecrit sans PASS (la lecture ne saute que sur PASS) ;
    sinon le dit. Vrai si aucun PASS ne subsiste ; le code de la porte ne change pas."""
    try:
        os.unlink(JSON_CACHE)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        pass
    try:
        with open(JSON_CACHE, "w", encoding="utf-8") as f:
            json.dump({"format": 1, "verdict": verdict}, f)
        return True
    except OSError:
        dire("atelier: cache de porte non invalidable : %s" % JSON_CACHE)
        return False


def nettoyer(ligne):
    return " ".join(ANSI.sub("", ligne).split())


def retrait(ligne):
    ligne = ANSI.sub("", ligne)
    return len(ligne) - len(ligne.lstrip())


def diagnostic(lignes, entete=1):
    """Premier diagnostic du journal d'une etape (les `entete` lignes de `$ ...` exclues)."""
    corps = [(i, l) for i, l in enumerate(lignes) if i >= entete and not SUITE.match(l)]
    trouve = None
    for i, l in corps:
        t = nettoyer(l)
        if t.startswith("✗ "):
            trouve = t[2:]
            suite = lignes[i + 1] if i + 1 < len(lignes) else ""
            if nettoyer(suite) and retrait(suite) > retrait(l):
                trouve += " — " + nettoyer(suite)
            break
    textes = [nettoyer(l) for _, l in corps]
    for regle in (GRAVE.match, EN_TETE.match, lambda t: t and not HORS.match(t), bool):
        if trouve is None:
            trouve = next((t for t in textes if regle(t)), None)
    if trouve is None:
        trouve = "(aucune sortie)"
    return trouve if len(trouve) <= 160 else trouve[:160] + "…"


def affiche(chemin):
    rel = os.path.relpath(chemin, racine)
    return chemin if rel == ".." or rel.startswith(".." + os.sep) else rel


def decode(cmd):
    """Inverse de l'encodage du lecteur (`printf %b` du mode classique)."""
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), cmd, flags=re.S)


# Memes etapes que le mode classique : meme decoupage que `read -r CLE CMD`
# avec IFS=tabulation (tabulations de bord retirees), puis decodage.
liste = []
for ligne in etapes.split("\n"):
    cle, _, cmd = ligne.strip("\t").partition("\t")
    if cle:
        liste.append((len(liste) + 1, cle, decode(cmd.lstrip("\t"))))
absentes = [e for e in liste if e[1] == "\rABSENTE"]


def a_moi(d):
    """Dossier reel (pas un lien : os.lstat), a nous, inscriptible."""
    st = os.lstat(d)
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and os.access(d, os.W_OK | os.X_OK)


def dossier_des_journaux():
    """<git-dir>/atelier, sinon ${TMPDIR:-/tmp}/atelier-porte-<uid>-<projet> (reutilise
    d'un appel a l'autre, jamais supprime : les chemins affiches y pointent), sinon un
    dossier neuf pour cet appel ; None si aucun. Le nom fixe est previsible : un autre
    compte peut l'occuper (dossier a lui, lien) ; il est alors ecarte, pas suivi."""
    candidats = []
    if git_dir:
        candidats.append(os.path.join(git_dir, "atelier"))
    projet = hashlib.sha256(os.path.abspath(racine).encode("utf-8", "surrogateescape")).hexdigest()[:8]
    candidats.append(os.path.join(os.environ.get("TMPDIR") or "/tmp", "atelier-porte-%d-%s" % (os.getuid(), projet)))
    for d in candidats:
        try:
            os.makedirs(d, mode=0o700, exist_ok=True)
            if a_moi(d):
                return d
        except OSError:
            pass
    try:
        return tempfile.mkdtemp(prefix="atelier-porte-")
    except OSError:
        return None


DELAI_VERROU = 600  # secondes ; ATELIER_VERROU_DELAI (entier >= 0) pour les bancs
try:
    _d = os.environ.get("ATELIER_VERROU_DELAI", "")
    if _d.isdigit():
        DELAI_VERROU = int(_d)
except ValueError:
    pass


def verrouiller(dossier):
    """Verrou exclusif de la porte, tenu jusqu'a la sortie du processus : deux portes
    de meme nom sur le meme dossier se succedent au lieu de reecrire les journaux
    l'une de l'autre. Sans fcntl ou sans fichier de verrou : sans verrou (None).
    Attente bornee et dite (A13) : verrou pris -> une ligne, puis attente jusqu'a
    DELAI_VERROU ; au-dela, -1 (l'appelant tourne sans verrou ni cache)."""
    if fcntl is None or dossier is None:
        return None
    try:
        fd = os.open(os.path.join(dossier, "porte-%s.lock" % re.sub(r"[^A-Za-z0-9._-]", "_", porte)),
                     os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            pass
        chemin = os.path.join(dossier, "porte-%s.lock" % re.sub(r"[^A-Za-z0-9._-]", "_", porte))
        dire("atelier: porte %s deja en cours (verrou %s), attente…" % (porte, chemin))
        fin = time.monotonic() + DELAI_VERROU
        while True:  # sondage : l'attente bornee ne repose pas sur SIGALRM
            time.sleep(0.1)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= fin:
                    break
    except OSError:
        os.close(fd)
        return None
    os.close(fd)
    dire("atelier: verrou non obtenu apres %d s, porte sans cache" % DELAI_VERROU)
    return -1


if imbriquee:
    # Porte imbriquee : aucun journal partage avec la porte exterieure, aucun verrou.
    try:
        dossier, verrou = tempfile.mkdtemp(prefix="atelier-porte-"), None
    except OSError:
        dossier, verrou = None, None
else:
    dossier = dossier_des_journaux()
    verrou = verrouiller(dossier)
    if verrou == -1:  # delai ecoule : ni verrou, ni cache, journaux a part (A13)
        verrou, CACHE = None, False
        try:
            dossier = tempfile.mkdtemp(prefix="atelier-porte-")
        except OSError:
            dossier = None

avant = None
if CACHE and not absentes:
    avant = empreinte()
    if avant and not SANS_CACHE and invalidable():
        n = age_du_cache(avant)
        if n is not None:
            honorer_signal()
            dire("PORTE %s : PASS (deja verte sur cet arbre il y a %d min)" % (porte, n))
            sys.exit(0)

# Aucun PASS ne survit au debut des etapes : un passage interrompu (SIGTERM,
# plantage) ou qui ne peut pas invalider son cache n'en laisse jamais.
neutralise = oublier_cache("EN_COURS") if CACHE else False

echecs = 0
pris = set()
for rang, cle, cmd in liste:
    if cle == "\rABSENTE":
        dire("~ %s : absente du manifeste (etape sautee)" % cmd)
        continue
    debut = time.monotonic()
    journal = None
    try:
        if dossier is None:
            raise OSError("aucun dossier de journaux utilisable")
        base = nom = "porte-%s-%s" % (re.sub(r"[^A-Za-z0-9._-]", "_", porte), re.sub(r"[^A-Za-z0-9._-]", "_", cle))
        suffixe = rang
        while nom in pris:  # le nom suffixe est lui-meme re-teste
            nom = "%s-%d" % (base, suffixe)
            suffixe += 1
        pris.add(nom)
        journal = os.path.join(dossier, nom + ".log")
        # Une commande sur plusieurs lignes a un en-tete sur plusieurs lignes : il est
        # compte comme le journal sera relu (meme decodage, meme splitlines).
        tete = ("$ %s\n" % cmd).encode("utf-8", "replace")
        entete = len(tete.decode("utf-8", "replace").splitlines())
        with open(journal, "wb") as f:
            f.write(tete)
            f.flush()
            # Shell login et racine : memes raisons que le mode classique, plus bas.
            code = subprocess.run(["bash", "-lc", cmd], cwd=racine, stdin=DEVNULL,
                                  stdout=f, stderr=STDOUT).returncode
        with open(journal, "rb") as f:
            lignes = f.read().decode("utf-8", "replace").splitlines()
        erreur = None
    except Exception as e:  # jamais de trace brute : l'etape compte en echec
        code, lignes, entete, erreur = 1, [], 1, "%s: %s" % (type(e).__name__, e)
    duree = time.monotonic() - debut
    if erreur:
        echecs += 1
        dire("✗ %s (%.1fs, code -) — erreur de la porte : %s — journal : (aucun)" % (cle, duree, erreur))
        continue
    if code == 0:
        dire("✓ %s (%.1fs)" % (cle, duree))
    else:
        echecs += 1
        code = 128 - code if code < 0 else code
        dire("✗ %s (%.1fs, code %d) — %s — journal : %s"
             % (cle, duree, code, diagnostic(lignes, entete), affiche(journal)))
    for l in lignes[entete:]:
        if SUITE.match(l):
            dire("  " + l)
    if code != 0 and os.environ.get("CI"):
        dire("---- journal complet [%s] ----" % cle)
        dire("\n".join(lignes))

if CACHE:
    if (echecs or absentes) and neutralise:
        oublier_cache()
    elif neutralise and avant and empreinte() == avant:
        # Recalculee : une etape qui modifie l'arbre n'a pas teste ce qu'elle laisse.
        _retenu = True  # sortir ici laisserait le PASS au JSON, malgre le signal (mesure)
        ecrire_cache(avant)
if _recu and CACHE:
    oublier_cache()
honorer_signal()
if echecs:
    dire("PORTE %s : FAIL (%d etape(s))" % (porte, echecs))
    sys.exit(1)
if absentes:
    dire("PORTE %s : MANIFESTE INCOMPLET (%d etape(s) introuvable(s))" % (porte, len(absentes)))
    dire("atelier: ajouter ces cles a 'commandes', ou les retirer de la porte.")
    sys.exit(2)
dire("PORTE %s : PASS" % porte)
PY
fi

# Sans piege, bash continue apres un SIGINT si l'etape l'attrape et sort en 0, et la
# porte finissait en PASS (mesure). Pas plus haut : pose avant l'`exec`, ce piege
# donnait PASS rc=0 autour du passage a python (mesure, cause non etablie). Un signal
# ignore a l'entree le reste : bash ignore ce piege, verdict normal (mesure).
trap 'exit 130' INT
echo "atelier: porte '$PORTE'"
ECHECS=0; MANQUANTES=0
while IFS=$'\t' read -r CLE CMD; do
  [ -z "$CLE" ] && continue
  printf -v CMD '%b' "$CMD"  # encodage du lecteur : \\ \n \r \t seulement
  if [ "$CLE" = $'\r'ABSENTE ]; then
    echo "  ~ $CMD : absente du manifeste (etape sautee)"
    MANQUANTES=$((MANQUANTES+1)); continue
  fi
  echo "  → $CLE"
  DEBUT=$SECONDS
  # Shell **login** : un hook git tourne dans un shell non interactif et non
  # login, qui ne lit ni ~/.bashrc ni ~/.profile. Les gestionnaires de version
  # de langage — rustup, nvm, pyenv, sdkman — s'y installent pourtant tous, si
  # bien qu'une porte lancee depuis une IHM git echoue sur « commande
  # introuvable » alors que le code est bon : un echec pour la mauvaise raison,
  # qui apprend a se mefier de la porte.
  #
  # `-l` reste **agnostique** : on ne nomme aucune stack, on lit la
  # configuration que l'usager a deja ecrite, quelle qu'elle soit. Verifie :
  # la sortie n'est pas polluee, le repertoire courant est conserve, le code de
  # sortie est propage.
  #
  # stdin = /dev/null : sinon une etape qui lit stdin consomme le reste de
  # "$ETAPES" (here-string de la boucle) et les etapes suivantes ne tournent
  # jamais. Mesure le 2026-11-04 : portes ["lit","faux"], lit="cat >/dev/null",
  # faux="false" -> seule `lit` lancee, PORTE PASS, code 0.
  if ( cd "$RACINE" && bash -lc "$CMD" </dev/null ); then
    echo "  ✓ $CLE ($((SECONDS-DEBUT))s)"
  else
    echo "  ✗ $CLE — echec" >&2
    ECHECS=$((ECHECS+1))
  fi
done <<< "$ETAPES"

if [ "$ECHECS" -gt 0 ]; then
  echo "PORTE $PORTE : FAIL ($ECHECS etape(s))" >&2; exit 1
fi
if [ "$MANQUANTES" -gt 0 ]; then
  # Une porte incomplete ne PASSE pas : sinon on croit qu'une etape a tourne
  # alors qu'elle a ete sautee, ce qui est pire qu'un echec visible.
  echo "PORTE $PORTE : MANIFESTE INCOMPLET ($MANQUANTES etape(s) introuvable(s))" >&2
  echo "atelier: ajouter ces cles a 'commandes', ou les retirer de la porte." >&2
  exit 2
fi
echo "PORTE $PORTE : PASS"
