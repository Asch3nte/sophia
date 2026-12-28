"""Lot M-b2a, serie 4 : la confidentialite et l'oubli, sur des histoires tirees au hasard.

Contrat : registre `sophia-memoire-auto.md`, « serie 3 » (F1 a F5, D2) et « CORRECTIFS,
serie 4 » (V1 a V5). Quatre proprietes, sur de vrais fichiers, les demandes passant par le
vrai crochet (`crochet_claude_code.traiter`) :

1. une conversation n'est jamais effacable a tort ;
2. une conversation dont la confidentialite ou l'oubli est en vigueur n'est jamais admise,
   hors des residus de `RESIDUS` ; et aucune n'est ecartee sans raison ;
3. la personne peut toujours lever : une annulation tapee dans une conversation lisible
   suffit, du premier coup, que le journal la prenne ou non ;
4. l'annonce ne promet les copies que si chacune a sa ligne au journal.

L'oracle. Le banc raconte une histoire (`Histoire`) : qui a tape quoi, ou, dans quel ordre,
quelle conversation est la copie de laquelle, ce que le journal a refuse, ce qui a disparu.
L'attendu se calcule sur ce recit seul : la genealogie vient des `/branch` joues, et ce qui
relie encore deux conversations presentes, des lignes que le banc a recopiees ; l'ordre vient du rang des gestes, pas des horodatages ; ce qui est garde, des
retours en arriere joues. Il n'appelle ni `Familles`, ni `demandes`, ni ne lit une
transcription ou une ligne du journal : les lignes que le crochet ecrit vont au code teste,
jamais a l'oracle, qui sait par le contrat (V3) lesquelles doivent y etre.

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
from test_crochet_reprise import ligne_sophia, ligne_user

from sophia import crochet_claude_code as cc
from sophia.demandes import EtatMemoire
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
        """Vrai si effacer `x` ne trahit rien de ce que la personne a fait. Deux residus :
        une annulation envoyee dans une copie disparue, quand le journal n'a pas pu la noter
        au nom de `x` (l'annonce ne promet alors rien pour `x`) ; une parente presente que
        plus rien ne relie a `x`."""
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
        # Une annulation posterieure, ou qu'elle fut envoyee, si le journal la doit a `x`.
        return not any(
            g.rang > fin.rang and g.demande == (OUBLI, False) and x in g.notes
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
        if x in famille:
            assert ecart is None or not x.lisible, f"{histoire.nom(x)} : non levee"
            assert not effacable, f"{histoire.nom(x)} : effacable apres l'annulation"
            comptes["levees"] += 1


def jouer(tmp_path, monkeypatch, monde, graines, verifications):
    for nom in ("FIN_LECTURE_COPIES_S", "FIN_LIGNES_COPIES_S"):
        monkeypatch.setattr(cc, nom, 1e9)
    comptes = Counter()
    for graine in graines:
        projet = tmp_path / "projet"
        projet.mkdir(mode=0o700)
        histoire = Histoire(random.Random(graine), projet, monkeypatch)
        try:
            raconter(histoire, monde)
            jugees = juger(histoire)
            for verification in verifications:
                verification(histoire, jugees, comptes)
        except AssertionError as erreur:
            recit = "\n  ".join(histoire.recit)
            pytest.fail(f"graine {graine}, {erreur}\n  {recit}", pytrace=False)
        shutil.rmtree(projet)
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
