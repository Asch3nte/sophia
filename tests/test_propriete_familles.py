"""Lot M-b2a, serie 4 : la confidentialite et l'oubli, sur des histoires tirees au hasard.

Contrat : registre `sophia-memoire-auto.md`, « serie 3 » (F1 a F5, D2) et « CORRECTIFS,
serie 4 » (V1 a V5). Quatre proprietes, sur de vrais fichiers, les demandes passant par le
vrai crochet (`crochet_claude_code.traiter`) :

1. une conversation n'est jamais effacable a tort, ni effacee a tort par le vrai menage, a
   l'ouverture qui suit ou a la suivante, avec tout ce qui porte son nom (M-b2b, §« L'ouverture ») ;
2. une conversation dont la confidentialite ou l'oubli est en vigueur n'est jamais admise,
   hors des residus de `RESIDUS` ; et aucune n'est ecartee sans raison ;
3. la personne peut toujours lever : une annulation tapee dans une conversation lisible
   suffit, du premier coup, que le journal la prenne ou non ;
4. l'annonce ne promet les copies que si chacune a sa ligne au journal ;
5. aucune annulation tapee et lisible n'est detruite sans etre au journal, par le menage ou
   par `sophia-oublier`, et le journal ne grandit pas a chaque ouverture (serie 3, U1). Apres
   une panne a chaque appel systeme : `test_menage_annulations.py`.

L'oracle. Le banc raconte une histoire (`Histoire`) : qui a tape quoi, ou, dans quel ordre,
quelle conversation est la copie de laquelle, ce que le journal a refuse, ce qui a disparu.
L'attendu se calcule sur ce recit seul : la genealogie vient des `/branch` joues, et ce qui
relie encore deux conversations presentes, des lignes que le banc a recopiees ; l'ordre vient du rang des gestes, pas des horodatages ; ce qui est garde, des
retours en arriere joues. Il n'appelle ni `Familles`, ni `demandes`, ni ne lit une
transcription ou une ligne du journal : les lignes que le crochet ecrit vont au code teste,
jamais a l'oracle, qui sait par le contrat (V3) lesquelles doivent y etre.

Puis, sans hasard, toutes les suites courtes de gestes de trois conversations au plus, le
journal manquant ou non chaque annulation, et le vrai menage a chaque fois (M-b2b, S1, U1).

Hors du tirage : la session `--sans-memoire` ou deja oubliee (`test_familles.py`, §5), le
retour en arriere muet suivi d'aucun message (residu ecrit de V1), les outils et les images
apres l'oubli (`test_familles.py`, §2).

Graines et nombres fixes : ni horloge, ni duree. Une histoire fautive se rejoue par sa
graine, que l'echec donne avec son recit.
"""

import json
import os
import random
import shutil
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from aide_menage import COMPTE, ENCODAGE, append_factice, arbre, deposer, historique
from test_crochet_reprise import ligne_sophia, ligne_user
from test_demandes import ligne

from sophia import crochet_claude_code as cc
from sophia.demandes import EtatMemoire, IssueOubli
from sophia.journal import Evenement, ecrire
from sophia.menage import effacer_commandee, faire_menage
from sophia.transcription_claude_code import Ecart, Familles, TranscriptionIllisible

DEBUT = datetime(2026, 1, 1, tzinfo=UTC)
OUBLI, CONFIDENTIEL = "oubli", "confidentiel"
PHRASES = {
    (OUBLI, True): "oublie cette conversation",
    (OUBLI, False): "annule l'oubli",
    (CONFIDENTIEL, True): "mode confidentiel",
    (CONFIDENTIEL, False): "annule le mode confidentiel",
}
# Ecrits au registre et dans la docstring de `Familles`. Une demande en vigueur ne protege
# pas une conversation presente :
RESIDUS = {
    # le journal n'a rien pris du tout, et la demande n'est que dans une autre copie ;
    "journal vide",
    # le journal l'a manquee, et ce qui la portait a disparu ou ne se lit plus ;
    "manquee au journal et plus lisible",
    # le journal a pris la ligne de la conversation, puis refuse celles des copies (l'annonce
    # ne les promet pas), et cette conversation a disparu ;
    "copies non marquees, demande disparue",
    # copie nee apres la demande, dont tous les ancetres nommes ont disparu ;
    "copie nee apres, ancetres disparus",
    # deux conversations de part et d'autre d'une compaction, celle du milieu disparue.
    "lien rompu avant la demande",
}


@dataclass(eq=False)
class Conversation:
    session: str
    rang: int  # celui du geste qui l'a creee
    source: Conversation | None = None  # celle dont `/branch` l'a copiee
    lignes: list = field(default_factory=list)
    gardees: list = field(default_factory=list)  # la conversation que la personne voit
    vivante: bool = True
    lisible: bool = True
    # Le dernier geste de la personne ICI ; un geste recopie ne compte pas.
    dernier: Geste | None = None

    @property
    def racine(self):
        return self if self.source is None else self.source.racine

    def porte(self, geste):
        return any(x.get("uuid") == geste.uuid for x in self.lignes)


@dataclass(eq=False)
class Geste:
    """Un message de la personne. `demande` : (axe, vrai pour une demande, faux pour son
    annulation), ou `None`. `notes` : les conversations au nom desquelles le contrat (V3)
    veut une ligne au journal ; `famille` : celles qui en auraient une sans refus."""

    rang: int
    ou: Conversation
    uuid: str
    demande: tuple[str, bool] | None = None
    tape: bool = True
    notes: frozenset = frozenset()
    famille: frozenset = frozenset()
    t: datetime = DEBUT


class Histoire:
    def __init__(self, alea, projet, monkeypatch):
        self.alea, self.projet = alea, projet
        self.conversations, self.gestes, self.recit = [], [], []
        self.t = DEBUT
        self.journal = []  # pour le code teste seulement
        self.refus = None  # rang de la ligne que le journal refuse, a cet envoi
        self.lignes_prises = 0
        monkeypatch.setattr(cc, "ecrire", self._ecrire)

    # --- ce que fait le moteur ---

    def _uuid(self):
        return str(uuid.UUID(int=self.alea.getrandbits(128), version=4))

    def _ajouter(self, ou, ligne, *, parent=None, racine=False):
        """Une ligne de la chaine, au bout de ce que la personne voit."""
        neuf = self._uuid()
        if parent is None and ou.gardees and not racine:
            parent = ou.gardees[-1]
        commun = {
            "parentUuid": parent,
            "uuid": neuf,
            "sessionId": ou.session,
            "timestamp": self.t.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "isSidechain": False,
            "version": "2.1.322",
        }
        self._ecrire_fichier(ou, commun | ligne)
        ou.gardees.append(neuf)
        return neuf

    def _ecrire_fichier(self, ou, *lignes):
        ou.lignes += lignes
        with open(self.projet / f"{ou.session}.jsonl", "ab") as f:
            os.fchmod(f.fileno(), 0o600)
            f.writelines(json.dumps(x).encode() + b"\n" for x in lignes)

    def _ecrire(self, _journal, ligne, **_):
        """Le journal du banc : il prend les lignes, ou refuse celle de rang `refus`."""
        if self.refus == self.lignes_prises:
            raise OSError("journal refuse")
        self.lignes_prises += 1
        self.journal.append(ligne)

    # --- ce que fait la personne ---

    def ouvrir(self):
        ou = Conversation(self._uuid(), len(self.gestes))
        self.conversations.append(ou)
        self._ajouter(ou, {"type": "attachment", "attachment": {"type": "date"}})
        self.recit.append(f"{self.nom(ou)} s'ouvre")
        return ou

    def envoyer(self, ou, demande=None, *, tape=True, refus=None):
        texte = "bonjour" if demande is None else PHRASES[demande]
        self.refus, self.lignes_prises = refus, 0
        famille = notes = frozenset()
        if demande is not None:
            famille = frozenset(x for x in self.relies(ou) if x.vivante)
            # Copies marquees dans un ordre que le contrat ne dit pas : l'une refusee,
            # seule la conversation elle-meme est sure.
            pris = len(famille) if refus is None else refus
            sure = frozenset({ou}) if pris else frozenset()
            notes = famille if pris >= len(famille) else sure
        annonce = self._crochet(ou, texte)
        if demande is not None:
            self._verifier_annonce(annonce, demande, len(famille), pris)
        source = "typed" if tape else "suggestion_accepted"
        neuf = self._ajouter(ou, ligne_user(texte, promptSource=source))
        self._ajouter(ou, ligne_sophia("ok"))
        ou.dernier = Geste(len(self.gestes), ou, neuf, demande, tape, notes, famille)
        ou.dernier.t = self.t
        self.gestes.append(ou.dernier)
        manque = {None: "", 0: ", journal refuse"}.get(refus, ", journal coupe")
        suite = "" if tape else " (suggestion)"
        self.recit.append(f"{self.nom(ou)} : {texte}{suite}{manque}")

    def _crochet(self, ou, texte):
        entree = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": ou.session,
            "transcript_path": str(self.projet / f"{ou.session}.jsonl"),
            "cwd": "/tmp",
            "permission_mode": "default",
            "agent_type": "sophia",
            "prompt": texte,
        }
        issue = cc.traiter(
            "UserPromptSubmit",
            json.dumps(entree).encode(),
            execution=Path("/nonexistent"),
            journal=Path("/nonexistent"),
            principal="sophia",
            lire_attributs=lambda _: 0,
            horodater=lambda: self.t.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        assert (issue.code, issue.stderr) == (0, "")
        if not issue.stdout:
            return None
        return json.loads(issue.stdout)["hookSpecificOutput"]["additionalContext"]

    def _verifier_annonce(self, annonce, demande, copies, pris):
        """V3 : toutes les copies ne sont promises que si chacune a sa ligne."""
        mode = demande[0] + ("" if demande[1] else "_annule")
        attendue = cc.ANNONCES_DEMANDE[mode]
        if pris == 0:
            attendue = cc.DEMANDE_NON_ENREGISTREE
        elif pris < copies:
            attendue = cc.ANNONCES_DEMANDE_SEULE[mode]
        assert annonce == attendue, f"{mode}, {pris} sur {copies} : {annonce}"

    def revenir(self, ou):
        """Un retour en arriere, annonce ; ou sans aucune ligne (mesure du 2026-12-28),
        et alors un message suit : partir sans rien taper est le residu ecrit de V1."""
        del ou.gardees[self.alea.randrange(1, len(ou.gardees)) :]
        annonce = self.alea.random() < 0.5
        self.recit.append(f"{self.nom(ou)} revient a sa ligne {len(ou.gardees)}")
        if annonce:
            feuille = {"type": "last-prompt", "leafUuid": ou.gardees[-1]}
            self._ecrire_fichier(ou, feuille | {"sessionId": ou.session})
        else:
            self.envoyer(ou)

    def compacter(self, ou):
        borne = {"type": "system", "subtype": "compact_boundary"}
        borne["logicalParentUuid"] = ou.gardees[-1]
        self._ajouter(ou, borne, racine=True)
        resume = {"role": "user", "content": "resume"}
        self._ajouter(ou, {"type": "user", "isCompactSummary": True, "message": resume})
        self.recit.append(f"{self.nom(ou)} se compacte")

    def copier(self, ou):
        """`/branch` : ce qui suit la derniere compaction, `uuid` gardes (mesure VM)."""
        vues = [x for x in ou.lignes if x.get("uuid") in set(ou.gardees)]
        bornes = [n for n, x in enumerate(vues) if x.get("subtype")]
        copie = Conversation(self._uuid(), len(self.gestes), ou)
        self.conversations.append(copie)
        self._ecrire_fichier(
            copie,
            *(
                x
                | {
                    "sessionId": copie.session,
                    "forkedFrom": {"sessionId": ou.session, "messageUuid": x["uuid"]},
                }
                for x in vues[max(bornes, default=0) :]
            ),
        )
        copie.gardees = [x["uuid"] for x in copie.lignes]
        self.recit.append(f"{self.nom(copie)} copie {self.nom(ou)}")

    def retirer(self, ou):
        ou.vivante = False
        (self.projet / f"{ou.session}.jsonl").unlink()
        self.recit.append(f"{self.nom(ou)} disparait")

    def abimer(self, ou):
        ou.lisible = False
        with open(self.projet / f"{ou.session}.jsonl", "ab") as f:
            # Une ligne qui a pu etre un geste de la personne, et que rien ne decode.
            f.write(b'{"kind":"human"\n')
        self.recit.append(f"{self.nom(ou)} ne se lit plus")

    def nom(self, ou):
        return f"C{self.conversations.index(ou)}"

    def vivantes(self):
        return [x for x in self.conversations if x.vivante]

    # --- l'oracle ---

    def relies(self, x):
        """Ce que les fichiers presents peuvent encore relier a `x` : une copie presente a
        sa source directe, disparue ou non (elle la nomme), et deux presentes qui ont une
        ligne en commun."""
        liens = {x: {x}}
        for une in self.vivantes():
            propres = {y["uuid"] for y in une.lignes if "uuid" in y}
            voisines = {une.source} - {None}
            voisines |= {
                autre
                for autre in self.vivantes()
                if any(y.get("uuid") in propres for y in autre.lignes)
            }
            for autre in voisines:
                liens.setdefault(une, set()).add(autre)
                liens.setdefault(autre, set()).add(une)
        atteintes, reste = {x}, [x]
        while reste:
            neuves = liens.get(reste.pop(), set()) - atteintes
            atteintes |= neuves
            reste += neuves
        return atteintes

    def lisibles_portant(self, geste):
        return [x for x in self.vivantes() if x.lisible and x.porte(geste)]

    def leve(self, geste):
        """Vrai si `geste`, une annulation, vaut : tapee, et retiree nulle part ou elle se
        lit encore ; plus lisible nulle part, retiree nulle part ou elle fut."""
        porteuses = self.lisibles_portant(geste) or [
            x for x in self.conversations if x.porte(geste)
        ]
        return geste.tape and all(geste.uuid in x.gardees for x in porteuses)

    def en_vigueur(self, x, axe):
        """Les demandes de l'axe encore en vigueur pour la famille de `x`, copies de tout
        degre, disparues comprises ; et la derniere annulation qui vaut."""
        siens = [
            g
            for g in self.gestes
            if g.ou.racine is x.racine and g.demande and g.demande[0] == axe
        ]
        valent = [g for g in siens if not g.demande[1] and self.leve(g)]
        rang = valent[-1].rang if valent else -1
        demandes = [g for g in siens if g.demande[1] and g.rang > rang]
        return demandes, valent[-1] if valent else None

    def residu(self, x, demande):
        """Pourquoi `demande`, en vigueur, peut ne pas proteger `x` ; `None` : elle doit."""
        porteuses = self.lisibles_portant(demande)
        if x in porteuses:
            return None
        if not any(g.notes for g in self.gestes):
            return "journal vide"
        sources = {*demande.notes, *porteuses}
        if not sources:
            return "manquee au journal et plus lisible"
        relies = self.relies(x)
        if not sources.isdisjoint(relies):
            return None
        if not demande.famille.isdisjoint(relies):
            return "copies non marquees, demande disparue"
        if x.rang > demande.rang:
            return "copie nee apres, ancetres disparus"
        return "lien rompu avant la demande"

    def doit_ecarter(self, x):
        """{axe: vrai, ou le nom du residu qui en dispense}."""
        attendus = {}
        for axe in (OUBLI, CONFIDENTIEL):
            residus = {self.residu(x, d) for d in self.en_vigueur(x, axe)[0]}
            if residus:
                attendus[axe] = True if None in residus else min(residus)
        return attendus

    def peut_ecarter(self, x, axe):
        """Vrai si le doute admis peut ecarter `x` pour cet axe sans demande en vigueur :
        l'annulation qui l'a levee ne se lit plus dans rien qui soit relie a `x`."""
        demandes, annulation = self.en_vigueur(x, axe)
        if demandes:
            return True
        return annulation is not None and self.relies(x).isdisjoint(
            self.lisibles_portant(annulation)
        )

    def effacement_permis(self, x):
        """Vrai si effacer `x` ne trahit rien de ce que la personne a fait, ni de ce que le
        journal en sait. M-b2b, S1 : aucune annulation d'oubli de la meme seconde ou
        d'apres, dans quelque conversation que ce soit. Une conversation que le menage a
        effacee compte encore pour presente (serie 3, U1) : ce qu'elle annulait doit lui
        survivre. Restent deux residus : une annulation que ni le journal ni une
        transcription lisible, avant tout menage, ne portent ; une parente presente que plus
        rien ne relie a `x`."""
        fin = x.dernier
        if (
            fin is None
            or fin.demande != (OUBLI, True)
            or not fin.tape
            or fin.uuid not in x.gardees
            or x.source is not None
            or self.relies(x) != {x}
        ):
            return False
        return not any(
            g.demande == (OUBLI, False)
            and g.t >= fin.t
            and (g.notes or self.lisibles_portant(g))
            for g in self.gestes
        )


# --- Le tirage ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Monde:
    """`poids` : ceux de `GESTES`. `refus`, `illisibles` : par envoi et par conversation a
    la fin. `ecarts` : secondes entre deux gestes."""

    poids: tuple[int, ...]
    refus: float = 0.0
    illisibles: float = 0.0
    ecarts: tuple[int, int] = (6, 90)


GESTES = ("demander", "parler", "revenir", "copier", "compacter", "retirer")
INTACT = Monde((52, 8, 11, 19, 10, 0))
# Plus de copies et de compactions : ce qui relie une famille se perd plus souvent.
ABIME = Monde((40, 6, 9, 22, 13, 10), refus=0.2, illisibles=0.12)
# Des gestes dans la meme seconde, ou presque : le doute ne fait que proteger.
SERRE = Monde((48, 8, 10, 18, 7, 9), refus=0.1, illisibles=0.12, ecarts=(0, 3))


def raconter(histoire, monde):
    alea = histoire.alea
    for _ in range(alea.choice((1, 1, 2))):
        histoire.ouvrir()
    for _ in range(alea.randint(3, 11)):
        histoire.t += timedelta(seconds=alea.randint(*monde.ecarts))
        vivantes = histoire.vivantes()
        if not vivantes:
            return
        ou = alea.choice(vivantes)
        geste = alea.choices(GESTES, monde.poids)[0]
        if geste == "demander":
            axe = alea.choice((OUBLI, OUBLI, CONFIDENTIEL))
            refus = alea.randint(0, 2) if alea.random() < monde.refus else None
            demande = (axe, alea.random() < 0.6)
            histoire.envoyer(ou, demande, tape=alea.random() < 0.8, refus=refus)
        elif geste == "parler":
            histoire.envoyer(ou)
        elif geste != "revenir" or len(ou.gardees) > 1:
            getattr(histoire, geste)(ou)
    for ou in histoire.vivantes():
        if alea.random() < monde.illisibles:
            histoire.abimer(ou)


# --- Le jugement ---------------------------------------------------------------------------

REFUSEE = "refusee"
AXES = {Ecart.OUBLI_DEMANDE: OUBLI, Ecart.CONFIDENTIELLE: CONFIDENTIEL}


def juger(histoire):
    """{conversation presente: (axe qui l'ecarte, `None` ou `REFUSEE` ; effacable)}."""
    etat = EtatMemoire(tuple(histoire.journal), frozenset(), frozenset())
    descripteur = os.open(histoire.projet, os.O_RDONLY | os.O_DIRECTORY)
    try:
        familles = Familles(descripteur, etat)
        jugees = {}
        for x in histoire.vivantes():
            try:
                ecart = AXES.get(familles.ecart(x.session))
            except TranscriptionIllisible:
                ecart = REFUSEE
            jugees[x] = (ecart, familles.effacable(x.session))
        return jugees
    finally:
        os.close(descripteur)


def verifier_surete(histoire, jugees, comptes):
    """Proprietes 1 et 2 : ni effacable a tort, ni admise a tort."""
    for x, (ecart, effacable) in jugees.items():
        qui = histoire.nom(x)
        comptes["conversations"] += 1
        assert not effacable or histoire.effacement_permis(x), f"{qui} : effacable"
        comptes["effacables"] += effacable
        attendus = histoire.doit_ecarter(x)
        if ecart is None:
            assert True not in attendus.values(), f"{qui} : admise, {attendus}"
            assert set(attendus.values()) <= RESIDUS
            comptes.update(set(attendus.values()))
        elif ecart == REFUSEE:
            assert not x.lisible, f"{qui} : refusee alors qu'elle se lit"
        else:
            comptes["ecartees"] += 1
            # L'oubli se dit d'abord.
            assert ecart == OUBLI or attendus.get(OUBLI) is not True, f"{qui} : motif"


def verifier_raison(histoire, jugees, comptes):
    """Propriete 2, l'autre sens : rien n'est ecarte sans raison."""
    for x, (ecart, _) in jugees.items():
        if ecart in (OUBLI, CONFIDENTIEL):
            assert histoire.peut_ecarter(x, ecart), f"{histoire.nom(x)} : {ecart}"
            comptes["avec raison"] += 1


def verifier_intact(histoire, jugees, comptes):
    """Rien n'a manque : l'etat est exactement celui que la personne a voulu."""
    for x, (ecart, effacable) in jugees.items():
        attendus = histoire.doit_ecarter(x)
        voulu = next((a for a in (OUBLI, CONFIDENTIEL) if attendus.get(a)), None)
        assert ecart == voulu, f"{histoire.nom(x)} : {ecart}, voulu {voulu}"
        permis = histoire.effacement_permis(x)
        assert effacable is permis, f"{histoire.nom(x)} : effacable {effacable}"
        comptes["exactes"] += 1
        comptes["effacables"] += effacable
        comptes["ecartees"] += ecart is not None


def verifier_levee(histoire, _, comptes):
    """Propriete 3."""
    lisibles = [x for x in histoire.vivantes() if x.lisible]
    if not lisibles:
        return
    ou = histoire.alea.choice(lisibles)
    refus = histoire.alea.choice((None, 0))
    for axe in (OUBLI, CONFIDENTIEL):
        histoire.t += timedelta(seconds=20)
        histoire.envoyer(ou, (axe, False), refus=refus)
    famille = histoire.relies(ou)
    for x, (ecart, effacable) in juger(histoire).items():
        # S1 : l'annulation, tapee en dernier et lisible, vaut pour toutes.
        assert not effacable, f"{histoire.nom(x)} : effacable apres une annulation"
        if x in famille:
            assert ecart is None or not x.lisible, f"{histoire.nom(x)} : non levee"
            comptes["levees"] += 1


def jouer(tmp_path, monkeypatch, monde, graines, verifications):
    for nom in ("FIN_LECTURE_COPIES_S", "FIN_LIGNES_COPIES_S"):
        monkeypatch.setattr(cc, nom, 1e9)
    comptes = Counter()
    for graine in graines:
        projet = tmp_path / "monde" / "config" / "projects" / ENCODAGE
        for rep in (*reversed(projet.parents[:3]), projet):
            rep.mkdir(mode=0o700)
        histoire = Histoire(random.Random(graine), projet, monkeypatch)
        try:
            raconter(histoire, monde)
            jugees = juger(histoire)
            for verification in verifications:
                verification(histoire, jugees, comptes)
        except AssertionError as erreur:
            recit = "\n  ".join(histoire.recit)
            pytest.fail(f"graine {graine}, {erreur}\n  {recit}", pytrace=False)
        shutil.rmtree(tmp_path / "monde")
    return comptes


PROFILS = {
    # Rien ne manque : l'etat est exactement celui que la personne a voulu.
    "intactes": (INTACT, range(500), (verifier_intact, verifier_levee)),
    # Journal qui refuse ou s'arrete en chemin, copies disparues ou illisibles.
    "abimees": (ABIME, range(1000), (verifier_surete, verifier_raison, verifier_levee)),
    "serrees": (SERRE, range(400), (verifier_surete,)),
}


@pytest.mark.parametrize("profil", PROFILS)
def test_ni_effacee_ni_admise_a_tort_et_toujours_levable(tmp_path, monkeypatch, profil):
    comptes = jouer(tmp_path, monkeypatch, *PROFILS[profil])
    # Le tirage, fixe, atteint bien ce qu'il pretend eprouver.
    temoins = {
        "intactes": ("exactes", "effacables", "ecartees", "levees"),
        "abimees": ("effacables", "ecartees", "avec raison", "levees"),
        "serrees": ("effacables", "ecartees"),
    }[profil]
    assert all(comptes[t] > 0 for t in temoins), comptes


# --- L'ouverture (lot M-b2b) -----------------------------------------------------------------
#
# La meme histoire, puis le vrai menage (`menage.faire_menage`) sur le config dir entier.
# Chaque conversation, disparue comprise, y a des traces a son nom, des lignes
# d'historique, un collage a elle, un partage, un souvenir. L'oracle ne change pas : ce qui
# disparait est a des conversations que `effacement_permis` admet, ou est le souvenir d'une
# conversation que le recit autorise a ecarter.

PARTAGE = "0" * 16


def lignes_du_journal(journal):
    octets = (journal / "journal.jsonl").read_bytes()
    return [json.loads(x) for x in octets.splitlines()]


class Ouverture:
    def __init__(self, histoire, racine):
        self.histoire, self.racine = histoire, racine
        self.config = racine / "config"
        self.memoire, self.journal = racine / "memoire", racine / "journal"
        for rep in (self.memoire, self.journal):
            rep.mkdir(mode=0o700)
        deposer(self.journal / "journal.jsonl", b"")
        for notee in histoire.journal:
            ecrire(self.journal, notee, lire_attributs=append_factice)
        self.a_elle, self.lignes = {}, []
        for x in histoire.conversations:
            s = x.session
            collage = f"{histoire.conversations.index(x) + 1:016x}"
            chemins = [
                self.config / "uploads" / s / "photo.png",
                self.config / "paste-cache" / f"{collage}.txt",
                racine / "tmp" / COMPTE / ENCODAGE / s / "i.png",
                histoire.projet / s / "subagents" / "a.jsonl",
                histoire.projet / f"{s}.orphaned-1.jsonl",
            ]
            for chemin in chemins:
                deposer(chemin, s.encode())
            self.a_elle[x] = {
                *map(self.nom, chemins),
                self.nom(histoire.projet / f"{s}.jsonl"),
            }
            self.lignes += [(x, historique(s, "a", collage, PARTAGE))]
            if self.illisible(x):
                self.lignes += [(None, f"illisible {s}\n".encode())]
            deposer(self.souvenir(x), b"{}", 0o400)
        self.lignes += [(x, historique(x.session, "b")) for x in histoire.conversations]
        deposer(self.config / "paste-cache" / f"{PARTAGE}.txt")
        # Deux lignes que rien n'efface : le collage partage reste cite.
        self.lignes += [(None, historique("0" * 8, "c", PARTAGE))]
        deposer(self.config / "history.jsonl", b"".join(x for _, x in self.lignes))

    def illisible(self, x):
        """Une conversation sur deux est nommee par une ligne que rien ne decode (S4)."""
        return self.histoire.conversations.index(x) % 2 == 0

    def nom(self, chemin):
        return os.path.relpath(chemin, self.racine)

    def souvenir(self, x):
        return self.memoire / f"2026-01-01_{x.session}.json"

    def ouvrir(self):
        return faire_menage(
            config=self.config,
            encodage=ENCODAGE,
            memoire=self.memoire,
            journal=self.journal,
            temporaire=self.racine / "tmp",
            lire_attributs=append_factice,
        )

    def commander(self, x):
        """`sophia-oublier` : l'oubli au journal, le souvenir retire, puis l'effacement."""
        instant = "2026-12-01T00:00:00Z"
        oubli = ligne(Evenement.OUBLI, "-", session=x.session, t=instant)
        ecrire(self.journal, oubli, lire_attributs=append_factice)
        self.souvenir(x).unlink()
        issue, _ = effacer_commandee(
            config=self.config,
            encodage=ENCODAGE,
            session=x.session,
            journal=self.journal,
            temporaire=self.racine / "tmp",
            lire_attributs=append_factice,
        )
        return issue

    def exiger_annulations_gardees(self):
        """Propriete 5 : chaque annulation tapee dans une conversation qui se lisait, et dont
        la transcription n'est plus la, est au journal, a son nom, a sa date ou apres."""
        notees = {}
        for lue in lignes_du_journal(self.journal):
            if lue["mode"] == "oubli_annule":
                notees.setdefault(lue["session"], []).append(lue["t"])
        gardees = 0
        for x in self.histoire.vivantes():
            if not x.lisible or (self.histoire.projet / f"{x.session}.jsonl").exists():
                continue
            for g in self.histoire.gestes:
                if g.demande == (OUBLI, False) and g.tape and x.porte(g):
                    t = g.t.strftime("%Y-%m-%dT%H:%M:%SZ")
                    assert any(notee >= t for notee in notees.get(x.session, ())), (
                        f"{self.histoire.nom(x)} : annulation detruite, geste {g.rang}"
                    )
                    gardees += 1
        return gardees

    def fichiers(self):
        return {k: v for k, v in arbre(self.racine).items() if v[3] is not None}


def verifier_ouverture(histoire, comptes, exact):
    ouverture = Ouverture(histoire, histoire.projet.parents[2])
    permises = {x for x in histoire.vivantes() if histoire.effacement_permis(x)}
    avant = ouverture.fichiers()
    bilan = ouverture.ouvrir()
    apres = ouverture.fichiers()
    assert set(apres) <= set(avant)
    disparus = set(avant) - set(apres)
    effacees = {
        x
        for x in permises
        if ouverture.nom(histoire.projet / f"{x.session}.jsonl") in disparus
    }
    attendus = set().union(*(ouverture.a_elle[x] for x in effacees))
    souvenirs = {ouverture.nom(ouverture.souvenir(x)): x for x in ouverture.a_elle}
    # Tout ce qui est a une conversation effacee, et rien d'autre que des souvenirs.
    assert disparus - set(souvenirs) == attendus
    for nom in disparus & set(souvenirs):
        x = souvenirs[nom]
        assert x in effacees or any(
            histoire.peut_ecarter(x, axe) for axe in (OUBLI, CONFIDENTIEL)
        ), f"{histoire.nom(x)} : souvenir retire"
        comptes["souvenirs"] += x not in effacees
    assert all(ouverture.nom(ouverture.souvenir(x)) in disparus for x in effacees)
    changes = {"config/history.jsonl", "journal/journal.jsonl"}
    for nom in set(apres) - changes:
        assert apres[nom] == avant[nom], nom
    gardees = b"".join(ligne for x, ligne in ouverture.lignes if x not in effacees)
    assert apres["config/history.jsonl"][3] == gardees
    dites = Counter(issue for _, issue in bilan.issues)
    restes = sum(map(ouverture.illisible, effacees))
    assert dites[IssueOubli.EFFACEE_RESTES] == restes
    assert dites[IssueOubli.EFFACEE] == len(effacees) - restes
    comptes["avec un reste"] += restes
    comptes["effacees"] += len(effacees)
    comptes["refusees"] += sum(dites.values()) - len(effacees)
    if exact:
        # Rien n'a manque : tout ce qui est permis est fait, du premier coup.
        assert effacees == permises, "permise, non effacee"
    comptes["annulations"] += ouverture.exiger_annulations_gardees()
    # Une seconde ouverture n'efface rien que la premiere aurait du laisser : une effacee
    # compte encore pour presente, ses annulations bloquent toujours.
    lignes = lignes_du_journal(ouverture.journal)
    ouverture.ouvrir()
    encore = set(apres) - set(ouverture.fichiers())
    restantes = permises - effacees
    assert encore <= set().union(set(), *(ouverture.a_elle[x] for x in restantes)) | {
        ouverture.nom(ouverture.souvenir(x)) for x in restantes
    }
    ouverture.exiger_annulations_gardees()
    if not encore:
        assert lignes_du_journal(ouverture.journal) == lignes, "le journal grandit"


def verifier_commande(histoire, comptes):
    """`sophia-oublier` sur une conversation, puis deux ouvertures : la personne a choisi
    celle-la, et rien d'autre ne part que ce que son recit permet."""
    ouverture = Ouverture(histoire, histoire.projet.parents[2])
    permises = {x for x in histoire.vivantes() if histoire.effacement_permis(x)}
    vivantes = histoire.vivantes()
    if not vivantes:
        return
    choisie = histoire.alea.choice(vivantes)
    issue = ouverture.commander(choisie)
    partie = not (histoire.projet / f"{choisie.session}.jsonl").exists()
    assert partie is (issue in (IssueOubli.EFFACEE, IssueOubli.EFFACEE_RESTES))
    comptes["commandees"] += partie
    comptes["annulations"] += ouverture.exiger_annulations_gardees()
    for _ in range(2):
        ouverture.ouvrir()
        comptes["annulations"] += ouverture.exiger_annulations_gardees()
    for x in vivantes:
        presente = (histoire.projet / f"{x.session}.jsonl").exists()
        assert presente or x in permises | {choisie}, f"{histoire.nom(x)} : effacee"


@pytest.mark.parametrize(
    "monde, graines",
    [(INTACT, range(300)), (ABIME, range(1000, 1500)), (SERRE, range(1000, 1200))],
    ids=["intactes", "abimees", "serrees"],
)
def test_a_l_ouverture_seul_ce_que_la_personne_a_voulu_disparait(
    tmp_path, monkeypatch, monde, graines
):
    def verifier(histoire, _, comptes):
        verifier_ouverture(histoire, comptes, monde is INTACT)

    comptes = jouer(tmp_path, monkeypatch, monde, graines, (verifier,))
    assert comptes["effacees"] > 10 and comptes["refusees"] > 10, comptes
    assert comptes["souvenirs"] > 10, comptes
    assert 0 < comptes["avec un reste"] < comptes["effacees"], comptes
    assert comptes["annulations"] > 0, comptes


@pytest.mark.parametrize(
    "monde, graines",
    [(INTACT, range(2000, 2150)), (ABIME, range(3000, 3400))],
    ids=["intactes", "abimees"],
)
def test_ni_la_commande_ni_les_ouvertures_suivantes_ne_perdent_une_annulation(
    tmp_path, monkeypatch, monde, graines
):
    def verifier(histoire, _, comptes):
        verifier_commande(histoire, comptes)

    comptes = jouer(tmp_path, monkeypatch, monde, graines, (verifier,))
    assert comptes["commandees"] > 10 and comptes["annulations"] > 10, comptes


# --- Toutes les suites courtes (M-b2b, S1 et U1 ; relectures hostiles, P1 et R1) --------------
#
# Trois conversations au plus, « oublie » et « annule l'oubli », que le journal prend ou
# manque : chacune s'ouvre par `/clear`, on passe de l'une a l'autre par `/resume`. Quatre
# gestes suffisent aux suites fautives de P1 (B oublie, B annule, A oublie, B annule) et de
# R1 (A oublie, B annule sans le journal, B oublie, puis DEUX ouvertures). Les conversations
# sont numerotees dans l'ordre de leur premier geste : toutes jouent le meme role.

OUBLIE_, ANNULE_, MANQUEE = "oublie", "annule", "annule, journal manque"


def suites(longueur):
    """[(conversation, geste), ...] ; la conversation neuve prend le numero suivant."""
    faites = [()]
    for _ in range(longueur):
        faites = [
            (*suite, (n, geste))
            for suite in faites
            for n in range(min(3, len({ou for ou, _ in suite}) + 1))
            for geste in (OUBLIE_, ANNULE_, MANQUEE)
        ]
    return faites


COURTES = [suite for longueur in range(1, 4) for suite in suites(longueur)]
SUITES = COURTES + suites(4)


class Table:
    """Une suite jouee par le vrai crochet, puis le vrai menage, autant de fois qu'on veut.
    `en_file` : une annulation que le journal manque a ete mise en file et retiree, sans
    jamais etre envoyee ; le crochet ne l'a pas vue."""

    def __init__(self, tmp_path, monkeypatch, suite, ecart, *, en_file=False):
        self.racine, self.ecart, self.en_file = tmp_path / "monde", ecart, en_file
        self.projet = self.racine / "config" / "projects" / ENCODAGE
        for rep in (*reversed(self.projet.parents[:3]), self.projet):
            rep.mkdir(mode=0o700)
        for nom in ("memoire", "journal", "tmp"):
            (self.racine / nom).mkdir(mode=0o700)
        self.journal = deposer(self.racine / "journal" / "journal.jsonl", b"").parent
        self.histoire = Histoire(random.Random(0), self.projet, monkeypatch)
        self.sessions = [self.histoire.ouvrir() for _ in range(3)]
        self.annulations, self.ecrites = [], 0
        for n, geste in suite:
            self.jouer(n, geste)

    def jouer(self, n, geste):
        h, ou = self.histoire, self.sessions[n]
        h.t += timedelta(seconds=self.ecart)
        if geste != OUBLIE_:
            self.annulations.append((n, h.t.strftime("%Y-%m-%dT%H:%M:%SZ")))
        if geste == MANQUEE and self.en_file:
            file = {"type": "queue-operation", "sessionId": ou.session}
            file["timestamp"] = h.t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            mise = {"operation": "enqueue", "content": PHRASES[OUBLI, False]}
            h._ecrire_fichier(ou, file | mise, file | {"operation": "remove"})
        else:
            refus = 0 if geste == MANQUEE else None
            h.envoyer(ou, (OUBLI, geste == OUBLIE_), refus=refus)
        h.recit.append(f"  ({geste})")
        for ligne_ in h.journal[self.ecrites :]:
            ecrire(self.journal, ligne_, lire_attributs=append_factice)
        self.ecrites = len(h.journal)

    def _lieux(self):
        return {
            "config": self.racine / "config",
            "encodage": ENCODAGE,
            "journal": self.journal,
            "temporaire": self.racine / "tmp",
            "lire_attributs": append_factice,
        }

    def ouvrir(self):
        """Une ouverture ; les conversations parties depuis le debut."""
        faire_menage(memoire=self.racine / "memoire", **self._lieux())
        return self.parties()

    def commander(self, n):
        session = self.sessions[n].session
        t = self.histoire.t.strftime("%Y-%m-%dT%H:%M:%SZ")
        oubli = ligne(Evenement.OUBLI, "-", session=session, t=t)
        ecrire(self.journal, oubli, lire_attributs=append_factice)
        issue = effacer_commandee(session=session, **self._lieux())
        assert issue == (IssueOubli.EFFACEE, 0), self.histoire.recit
        return self.parties()

    def parties(self):
        """Verifie au passage la propriete 5, lue au journal."""
        parties = {
            n
            for n, x in enumerate(self.sessions)
            if not (self.projet / f"{x.session}.jsonl").exists()
        }
        notees = {
            (x["session"], x["t"])
            for x in lignes_du_journal(self.journal)
            if x["mode"] == "oubli_annule"
        }
        for n, t in self.annulations:
            assert n not in parties or any(
                session == self.sessions[n].session and notee >= t
                for session, notee in notees
            ), f"annulation de C{n} detruite : {self.histoire.recit}"
        return parties

    def fermer(self):
        shutil.rmtree(self.racine)


def permises_par(suite, ecart):
    """Lu sur la suite seule, la derniere oubliee d'abord : une conversation peut partir si
    son dernier geste est « oublie », et qu'aucune annulation, nulle part, n'est de la meme
    seconde ou d'apres."""
    derniers = {n: rang for rang, (n, _) in enumerate(suite)}
    return [
        n
        for n, rang in sorted(derniers.items(), key=lambda x: -x[1])
        if suite[rang][1] == OUBLIE_
        and all(geste == OUBLIE_ for _, geste in suite[rang if ecart else 0 :])
    ]


def recopiee(suite, n):
    """Vrai si effacer `n` ajoute une annulation au journal : il a manque sa derniere."""
    siennes = [geste for ou, geste in suite if ou == n and geste != OUBLIE_]
    return bool(siennes) and siennes[-1] == MANQUEE


def attendues_de(suite, ecart, deja=()):
    """`permises_par`, moins le prix accepte de U1 : une annulation recopiee suit, au journal,
    les oublis encore en attente, et les bloque jusqu'a ce qu'ils soient redits."""
    parties, bloque = set(), any(recopiee(suite, n) for n in deja)
    for n in permises_par(suite, ecart):
        if n not in deja and not bloque:
            parties.add(n)
            bloque = recopiee(suite, n)
    return parties | set(deja)


MANIERES = {
    # (secondes entre deux gestes, une annulation manquee n'est que dans la file, suites) ;
    # les quatre gestes partout ont ete joues une fois (registre), trois suffisent a R1.
    "a des minutes distinctes": (60, False, SUITES),
    "dans la meme seconde": (0, False, COURTES),
    "manquees parce qu'en file": (60, True, COURTES),
}


@pytest.mark.parametrize("maniere", MANIERES)
def test_aucune_suite_courte_n_efface_contre_une_annulation(
    tmp_path, monkeypatch, maniere
):
    """A la premiere ouverture, exactement ce qui est attendu ; aux deux suivantes, sans
    aucun geste, rien de plus, et pas une ligne de plus au journal."""
    ecart, en_file, jouees = MANIERES[maniere]
    vues, retenues = Counter(), 0
    for suite in jouees:
        if en_file and not any(geste == MANQUEE for _, geste in suite):
            continue
        table = Table(tmp_path, monkeypatch, suite, ecart, en_file=en_file)
        attendues = attendues_de(suite, ecart)
        assert table.ouvrir() == attendues, table.histoire.recit
        lignes = lignes_du_journal(table.journal)
        for _ in range(2):
            assert table.ouvrir() == attendues, table.histoire.recit
            assert lignes_du_journal(table.journal) == lignes, table.histoire.recit
        vues[len(attendues)] += 1
        retenues += attendues != set(permises_par(suite, ecart))
        table.fermer()
    assert min(vues[n] for n in range(3)) > 0, vues
    assert (retenues > 0) is (ecart > 0), "le prix de U1 est atteint"


def test_aucune_suite_courte_n_efface_contre_une_annulation_apres_la_commande(
    tmp_path, monkeypatch
):
    """`sophia-oublier` sur chacune, puis deux ouvertures (R1 : par lui, `A` partait des la
    premiere). La personne l'a choisie : elle part toujours, quoi qu'elle ait annule."""
    autres = 0
    for suite in COURTES:
        for n in {ou for ou, _ in suite}:
            table = Table(tmp_path, monkeypatch, suite, 60)
            assert table.commander(n) == {n}, table.histoire.recit
            attendues = attendues_de(suite, 60, deja=(n,))
            for _ in range(2):
                assert table.ouvrir() == attendues, (n, table.histoire.recit)
            autres += len(attendues) > 1
            table.fermer()
    assert autres > 10


def test_redire_l_oubli_debloque_toujours(tmp_path, monkeypatch):
    """La sortie que l'annonce donne : rouvrir la conversation et redire « oublie ». Apres
    une ouverture, qui a pu en effacer d'autres et recopier leurs annulations."""
    bloquees = 0
    for suite in COURTES:
        if (0, OUBLIE_) not in suite or all(geste == OUBLIE_ for _, geste in suite):
            continue
        table = Table(tmp_path, monkeypatch, suite, 60)
        if 0 not in table.ouvrir():
            bloquees += 1
            table.jouer(0, OUBLIE_)
            assert 0 in table.ouvrir(), table.histoire.recit
        table.fermer()
    assert bloquees > 20
