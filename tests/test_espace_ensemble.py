"""Les deux moities de l'espace ensemble : le vrai `espace_mcp`, en sous-processus, au
bout de la socket du vrai `espace_interne` (contrat P1 ; H7, H11, U1, U4, arbitrage 7 du
registre sophia-agir).

Chaque moitie a son fichier, ou l'autre est un faux ecrit depuis le protocole. Ici rien
n'est faux : un champ, une borne ou un format sur lequel elles different fait rougir.
Memes garanties que `test_espace_interne` : racines temporaires, aucun processus laisse.
"""

import base64
import json
import random
import re
from pathlib import Path

import pytest
from test_espace_interne import (
    DISQUE_SATURE,
    MIO,
    Banc,
    attendre,
    boucle,
    exiger_imagemagick,
    exiger_outils,
    jusqu_a,
    numero,
    pdf,
    png,
    tiff,
    vivant,
)
from test_espace_mcp import MARQUES, Processus

from sophia import espace_interne, espace_mcp


class Ensemble:
    def __init__(self, banc: Banc) -> None:
        self.banc = banc
        self.moteur: Processus | None = None
        self._ident = 0

    def demarrer(self, **reglages) -> Ensemble:
        self.banc.demarrer(**reglages)
        if self.moteur is None:
            self.moteur = Processus("--prise", str(self.banc.prise))
        return self

    def resultat(self, outil: str, **arguments) -> dict:
        champs = {k: str(v) if isinstance(v, Path) else v for k, v in arguments.items()}
        if outil == "executer":
            champs.setdefault("dossier", str(self.banc.dossier))
        self._ident += 1
        self.moteur.appeler(self._ident, outil, champs)
        # Pas `resultat` : ses 10 s sont courtes pour une conversion sur poste charge.
        reponse = self.moteur.suivant(60)
        assert reponse["id"] == self._ident
        return reponse["result"]

    def appeler(self, outil: str, **arguments) -> tuple[str, str]:
        """En-tete et contenu d'un appel reussi."""
        resultat = self.resultat(outil, **arguments)
        assert resultat.get("isError", False) is False, resultat
        textes = [b["text"] for b in resultat["content"] if b["type"] == "text"]
        return textes[0], "".join(textes[1:])

    def refus(self, outil: str, **arguments) -> str:
        """Code du refus."""
        resultat = self.resultat(outil, **arguments)
        assert resultat.get("isError") is True, resultat
        return resultat["content"][0]["text"].split(" : ")[0]

    def fermer(self) -> None:
        try:
            if self.moteur is not None:
                assert self.moteur.fermer() == b""
        finally:
            self.banc.nettoyer()


@pytest.fixture
def arret():
    ensemble = Ensemble(Banc())
    try:
        yield ensemble
    finally:
        ensemble.fermer()


@pytest.fixture
def espace(arret):
    return arret.demarrer()


@pytest.fixture(scope="module")
def commun():
    ensemble = Ensemble(Banc())
    try:
        yield ensemble.demarrer()
    finally:
        ensemble.fermer()


def identifiant(entete: str) -> str:
    return re.match(r"Travail (\S+) : ", entete)[1]


# --- Le parcours --------------------------------------------------------------------


def test_les_cinq_outils_de_bout_en_bout(espace):
    note = espace.banc.dossier / "sous" / "note.txt"
    entete, _ = espace.appeler("ecrire", chemin=note, contenu="un\ndeux\ntrois\n")
    assert "14 octets" in entete and "neuf" in entete
    entete, contenu = espace.appeler("lire", chemin=note, debut=2, lignes=1)
    assert contenu == "deux\n"
    assert "Lignes 2 à 2" in entete and "debut=3" in entete
    entete, _ = espace.appeler("remplacer", chemin=note, ancien="deux", nouveau="DEUX")
    version = re.search(r"(/\S+)$", entete)[1]
    assert "Remplacements : 1" in entete
    _, contenu = espace.appeler("lire", chemin=version)
    assert contenu == "un\ndeux\ntrois\n"

    entete, contenu = espace.appeler("executer", commande=f"cat {note}; exit 3")
    assert contenu == "un\nDEUX\ntrois\n"
    assert "fini" in entete and "code 3" in entete
    travail = identifiant(entete)
    suivi, contenu = espace.appeler("suivre", travail=travail)
    assert (suivi, contenu) == (entete, "un\nDEUX\ntrois\n")

    # Un travail en fond : relu, arrete, puis dans la liste avec le premier.
    trace = espace.banc.dossier / "trace"
    commande = f"echo depart; timeout 60 {boucle(trace)}"
    entete, _ = espace.appeler("executer", commande=commande, attente=0)
    assert "en cours" in entete
    fond, fils = identifiant(entete), numero(trace)
    entete, contenu = espace.appeler("suivre", travail=fond, arreter=True)
    assert "arrêté" in entete and contenu == "depart\n"
    assert not vivant(fils)
    liste, _ = espace.appeler("suivre")
    assert liste.index(fond) < liste.index(travail)
    assert "écarté" not in liste

    entete, _ = espace.appeler("suivre", travail="tous", arreter=True)
    assert "redémarre" in entete
    espace.banc.attendre_sortie()
    # Le meme serveur retrouve l'espace revenu, et ses travaux.
    espace.demarrer()
    entete, contenu = espace.appeler("suivre", travail=travail)
    assert (entete, contenu) == (suivi, "un\nDEUX\ntrois\n")


def test_un_travail_interrompu_et_un_survivant_se_disent(arret):
    arret.demarrer()
    libre = arret.banc.base / "libre"
    commande = f"echo parti; {jusqu_a(libre)}"
    travail = identifiant(arret.appeler("executer", commande=commande, attente=0)[0])
    attendre(lambda: arret.appeler("suivre", travail=travail)[1], "la sortie")
    arret.banc.mourir()
    arret.demarrer()
    entete, contenu = arret.appeler("suivre", travail=travail)
    assert "interrompu" in entete and contenu == "parti\n"
    # Un processus reste en fond : la sortie est ouverte et le processus compte.
    entete, _ = arret.appeler("executer", commande=f"({jusqu_a(libre)}) & echo la")
    assert "encore ouverte" in entete and "vivants : " in entete
    libre.touch()


def test_h3_une_fin_perdue_se_dit_jusqu_a_sophia(arret):
    arret.demarrer(SORTIE_MAX=50_000)
    entete, contenu = arret.appeler("executer", commande="seq 100000; sleep 60")
    assert "sortie trop grande" in entete
    assert re.search(r"FIN de la sortie manque : [1-9]", entete)
    assert "26000 octets omis" in contenu


def test_u4_une_fin_perdue_apres_coup_se_dit_encore_apres_un_redemarrage(arret):
    arret.demarrer(SORTIE_MAX=50_000)
    libre = arret.banc.base / "libre"
    commande = f"({jusqu_a(libre)}; seq 100000) & echo parti"
    entete, _ = arret.appeler("executer", commande=commande)
    assert "fini" in entete and "manque" not in entete
    travail = identifiant(entete)
    libre.touch()

    def refermee():
        vu, _ = arret.appeler("suivre", travail=travail)
        return None if "encore ouverte" in vu else vu

    manque = r"FIN de la sortie manque : ([1-9]\d*) octets ou plus"
    total = int(re.search(manque, attendre(refermee, "la fin du fils"))[1])
    arret.banc.mourir()
    arret.demarrer()
    entete, _ = arret.appeler("suivre", travail=travail)
    assert "fini" in entete
    assert 1 <= int(re.search(manque, entete)[1]) <= total


def test_w1_code_et_perte_se_disent_apres_un_disque_plein_et_un_redemarrage(arret):
    arret.demarrer(injection=DISQUE_SATURE, zone=arret.banc.travaux)
    libre = arret.banc.base / "libre"
    commande = f"{jusqu_a(libre)}; echo 0123456789; exit 3"
    entete, _ = arret.appeler("executer", commande=commande, attente=0)
    travail = identifiant(entete)
    arret.banc.temoin.touch()
    libre.touch()
    avant, _ = arret.appeler("suivre", travail=travail, attente=50)
    arret.banc.mourir()
    arret.demarrer()
    apres, _ = arret.appeler("suivre", travail=travail)
    assert apres == avant
    assert "fini" in apres and "code 3" in apres
    assert re.search(r"FIN de la sortie manque : 11\b", apres)


def test_w2_les_controles_d_un_vrai_script_sont_comptes(commun):
    """Le banc de la relecture : recopier le rendu perdrait deux ESC et un saut."""
    script = "#!/bin/sh\nprintf '\x1b[31mrouge\x1b[0m'\n\x0c# page 2\n"
    chemin = commun.banc.fichier("couleurs.sh", script.encode())
    rendu = script.replace("\x1b", "\ufffd").replace("\x0c", "\ufffd")
    for entete, contenu in (
        commun.appeler("lire", chemin=chemin),
        commun.appeler("executer", commande=f"cat {chemin}"),
    ):
        assert contenu == rendu
        assert (compte(entete, "contrôle"), compte(entete, "couleur")) == (1, 2)


def test_lire_images_pdf_et_ce_qui_n_est_pas_montre(commun):
    exiger_imagemagick()
    exiger_outils("pdftotext", "pdfinfo", "pdftoppm")
    banc = commun.banc

    def images(chemin: Path, **champs) -> tuple[str, list[str]]:
        contenu = commun.resultat("lire", chemin=chemin, **champs)["content"]
        return contenu[0]["text"], [bloc["mimeType"] for bloc in contenu[1:]]

    courrier = banc.fichier("courrier.tiff", tiff([(40, 30)] * 3))
    entete, rendues = images(courrier)
    assert "1 sur 3" in entete and len(rendues) == 1
    entete, rendues = images(courrier, pages="2-3")
    assert "2, 3 sur 3" in entete and len(rendues) == 2
    # Trop lourde en PNG : c'est un JPEG d'ImageMagick, que le client doit admettre.
    assert images(banc.fichier("bruit", png(1200, 1200, bruit=True)))[1] == [
        "image/jpeg"
    ]
    document = banc.fichier("doc.pdf", pdf(2))
    entete, contenu = commun.appeler("lire", chemin=document)
    assert "2 pages" in entete and "page numero 2" in contenu
    assert images(document, pages="1-2")[1] == ["image/png"] * 2

    latin = banc.fichier("latin.csv", b"H\xe9l\xe8ne;1\r\n")
    entete, contenu = commun.appeler("lire", chemin=latin)
    assert re.search(r"\b2 octets illisibles", entete) and "CRLF" in entete
    assert contenu == "H\ufffdl\ufffdne;1\n"
    # Ce que `lire` montre d'un fichier aux fins melangees, `remplacer` le retrouve.
    mixte = banc.fichier("mixte", b"\xef\xbb\xbfa\r\nb\nc\r\n")
    entete, contenu = commun.appeler("lire", chemin=mixte)
    assert "mélangées" in entete and "BOM" in entete and contenu == "a\nb\nc\n"
    commun.appeler("remplacer", chemin=mixte, ancien="a\nb\n", nouveau="x\ny\n")
    assert mixte.read_bytes() == b"\xef\xbb\xbfx\r\ny\nc\r\n"


def test_les_refus_de_l_executeur_gardent_leur_code(commun):
    banc = commun.banc
    texte = banc.fichier("texte", b"a b a")
    champs = {"nouveau": "x"}
    for attendu, outil, arguments in (
        ("introuvable", "lire", {"chemin": banc.dossier / "absent"}),
        ("introuvable", "executer", {"commande": ":", "dossier": "/nonexistent"}),
        ("pas_un_fichier", "lire", {"chemin": banc.dossier}),
        ("pas_du_texte", "lire", {"chemin": banc.fichier("nul", b"\0")}),
        ("ancien_absent", "remplacer", {"chemin": texte, "ancien": "z", **champs}),
        ("ancien_multiple", "remplacer", {"chemin": texte, "ancien": "a", **champs}),
        ("argument_invalide", "lire", {"chemin": texte, "pages": "1"}),
        ("travail_inconnu", "suivre", {"travail": "20260101t000000-000001"}),
    ):
        assert commun.refus(outil, **arguments) == attendu, (outil, arguments)


# --- U1 : toute ligne annoncee est visible, tout retrait est dans l'en-tete ----------

HEBREU = "\u200fשלום עולם\u200f, בראשית ברא"
# Ce que l'en-tete ajoute a un contenu dont rien n'est retire ni change : rien.
RETRAITS = re.compile(
    "omis|manque|coup|trompeurs|contrôle|couleur|illisibles|Non montré"
)


def montre(brut: str) -> str:
    """Le rendu attendu, un caractere pour un."""
    return "".join("⍰" if c in MARQUES else c for c in brut)


def compte(entete: str, motif: str) -> int:
    """Le nombre que l'en-tete dit apres `motif`, 0 s'il n'en parle pas."""
    trouve = re.search(rf"{motif}\D*(\d+)", entete)
    return int(trouve[1]) if trouve else 0


def verifier_trompeurs(entete: str, visible: str) -> None:
    """`visible` : la partie d'origine dont le rendu est montre."""
    assert compte(entete, "trompeurs") == sum(c in MARQUES for c in visible)


def fichiers_u1() -> dict[str, list[str]]:
    """Lignes sans leur fin. Chacune est numerotee : aucune ne passe pour une autre."""
    tirage = random.Random(20261228)
    sortes = (
        lambda: "",
        lambda: "court",
        lambda: HEBREU * tirage.randint(1, 8),
        lambda: "".join(tirage.choices([*MARQUES, "a", "⍰", "\U0001f600"], k=60)),
        lambda: "\u200b" * tirage.randint(1900, 2100),
        lambda: "x" * tirage.randint(1985, 2010),
        lambda: "é\u2028" * 2500,
    )
    melange = [f"{n}:{tirage.choice(sortes)()}" for n in range(400)]
    return {
        "hebreu": [f"{n}:{HEBREU}" for n in range(700)],
        "trompeurs": [f"{n:05}" + "\u200b" * 94 for n in range(900)],
        # Lignes entieres, puis chacune un caractere trop longue.
        "a-la-borne": [f"{n:04}".ljust(2000, "x") for n in range(30)],
        "coupees": [f"{n:04}".ljust(2001, "\u200f") for n in range(30)],
        "2001-lignes": [str(n) for n in range(2001)],
        "melange": melange,
    }


@pytest.mark.parametrize("nom", fichiers_u1())
def test_u1_lire_montre_chaque_ligne_annoncee_et_dit_chaque_retrait(commun, nom):
    lignes = fichiers_u1()[nom]
    chemin = commun.banc.fichier(f"u1-{nom}", "\n".join([*lignes, ""]).encode())
    debut = 1
    while debut:
        entete, contenu = commun.appeler("lire", chemin=chemin, debut=debut)
        premiere, derniere = map(
            int, re.match(r"Lignes (\d+) à (\d+)", entete).groups()
        )
        assert premiere == debut and derniere >= debut
        annoncees, coupees = lignes[debut - 1 : derniere], 0
        assert contenu.endswith("\n")
        visibles = contenu.removesuffix("\n").split("\n")
        assert len(visibles) == len(annoncees), entete
        for ligne, visible in zip(annoncees, visibles, strict=True):
            if len(ligne) <= 2000:
                assert visible == montre(ligne)
            else:
                coupees += 1
                assert visible.startswith(montre(ligne[:2000]) + " [")
        assert compte(entete, r"coupées à 2000 caractères") == coupees
        verifier_trompeurs(entete, "".join(ligne[:2000] for ligne in annoncees))
        # La suite commence juste apres, jusqu'a la derniere ligne du fichier.
        suite = re.search(r"la suite : debut=(\d+)", entete)
        assert (suite is None) == (derniere == len(lignes)) == ("rien après" in entete)
        assert suite is None or int(suite[1]) == derniere + 1
        debut = suite and int(suite[1])


def sorties_u1() -> dict[str, str]:
    """Sorties qui finissent toutes par un verdict, comme celle d'un script."""
    verdict = "\nERREUR: 3 fichiers non copies\n"
    seq = "".join(f"{n}\n" for n in range(1, 1201))
    page = "<p>Bonjour</p>" + "\u200b" * 2600 + "\n"
    tailles = (4000, 4001, 8000, 8001, 23_999, 24_000, 24_001, 24_500)
    motif = "".join(f"{n:03}{HEBREU}\u2066⍰é\U0001f600\n" for n in range(700))
    bornes = {f"{n}-car": motif[: n - len(verdict)] + verdict for n in tailles}
    return {
        "page-puis-verdict": seq + page + verdict,
        # Le trou du milieu tombe apres un debut plein de trompeurs.
        "page-au-debut": page + verdict + "".join(f"{n}\n" for n in range(9000)),
        "sans-trompeur": "é" * 23_000 + verdict,
        "tout-trompeur": "\u200f" * 60_000 + verdict,
        **bornes,
    }


@pytest.mark.parametrize("nom", sorties_u1())
def test_u1_executer_et_suivre_disent_chaque_retrait(commun, nom):
    brut = sorties_u1()[nom]
    source = commun.banc.fichier("u1-sortie", brut.encode())
    execution = commun.appeler("executer", commande=f"cat {source}")
    travail = identifiant(execution[0])
    suivi = commun.appeler("suivre", travail=travail)
    for (entete, contenu), borne in ((execution, 24_000), (suivi, 8_000)):
        omis = compte(entete, "omis")
        assert (omis == 0) == (len(brut) <= borne)
        if borne == 24_000 and omis:
            tete, queue = contenu.split(f"\n[... {omis} octets omis ...]\n")
        else:
            tete, queue = "", contenu
        # Ce qui est montre, et ce que l'en-tete dit omis, font toute la sortie.
        fin = len(brut) - len(queue)
        assert tete == montre(brut[: len(tete)]) and queue == montre(brut[fin:])
        assert len(brut[len(tete) : fin].encode()) == omis
        verifier_trompeurs(entete, brut[: len(tete)] + brut[fin:])
        assert contenu.endswith(brut[-30:])
        assert "manque" not in entete
        if not omis and not set(MARQUES) & set(brut):
            assert RETRAITS.search(entete) is None


def test_u1_ce_que_l_executeur_borne_le_client_l_admet(commun):
    """Le client refuse ce qui depasse au lieu de le couper : chez l'executeur, une
    borne plus large ferait perdre toute la reponse."""
    long = f"{commun.banc.dossier}/" + "\u200bé" * 700
    assert commun.refus("executer", commande=":", dossier=long) == "introuvable"
    for longueur in (200, 201, 5000):
        entete, _ = commun.appeler("executer", commande=":".ljust(longueur, " ") + "#")
        assert "fini" in entete
        assert identifiant(entete) in (liste := commun.appeler("suivre")[0])
        assert "écarté" not in liste


# --- H7 et H11 : les memes bornes des deux cotes -------------------------------------


def test_h7_les_constantes_communes_sont_egales():
    def bornes(module) -> dict[str, int]:
        return {
            nom: valeur
            for nom, valeur in vars(module).items()
            if nom.isupper() and not nom.startswith("_") and type(valeur) is int
        }

    client, executeur = bornes(espace_mcp), bornes(espace_interne)
    communes = client.keys() & executeur.keys()
    assert communes >= {
        *("REQUETE_MAX", "REPONSE_MAX", "CONTENU_MAX", "CHEMIN_MAX"),
        *("COMMANDE_OCTETS_MAX", "ATTENTE_MAX", "PAGES_MAX", "IMAGE_MAX"),
    }
    ecarts = {n: (client[n], executeur[n]) for n in communes}
    assert [n for n, (a, b) in ecarts.items() if a != b] == []
    # Memes bornes sous deux noms.
    assert espace_mcp.COTE_MAX == espace_interne.IMAGE_COTE
    assert espace_mcp.TRAVAUX_MAX == espace_interne.DERNIERS
    assert espace_mcp.TEXTE_MAX == espace_interne.TEXTE_CARACTERES
    assert espace_mcp.LIGNE_MAX == espace_interne.LIGNE_CARACTERES


def test_h7_ce_que_le_client_admet_a_ses_bornes_l_executeur_l_admet(commun):
    """Un refus ici serait une borne plus etroite chez l'executeur."""
    banc = commun.banc
    gros, texte = banc.dossier / "gros", banc.fichier("lignes", b"l\n" * 2001)
    prefixe = f"{banc.dossier}/"
    # 4 095 octets et non 4 096 : le noyau compte l'octet nul final (PATH_MAX), et rend
    # ENAMETOOLONG au-dela, quelle que soit la borne de l'executeur.
    profond = prefixe + "a/" * ((4095 - len(prefixe)) // 2)
    profond = profond[:-1].ljust(4095, "b")
    for outil, arguments in (
        ("executer", {"commande": "#" + "x" * 32_767, "attente": 110}),
        ("executer", {"commande": "#" + "\U0001f600" * 32_767}),
        ("ecrire", {"chemin": gros, "contenu": "\x01" * (5 * MIO // 3)}),
        ("ecrire", {"chemin": gros, "contenu": "a" * (5 * MIO)}),
        ("ecrire", {"chemin": gros, "contenu": ""}),
        ("lire", {"chemin": texte, "lignes": 2000}),
        ("lire", {"chemin": texte, "debut": 1_000_000_000, "lignes": 1}),
    ):
        commun.appeler(outil, **arguments)
    assert commun.refus("lire", chemin=profond) == "introuvable"
    for travail in ("a" * 64, "-", "0"):
        assert commun.refus("suivre", travail=travail) == "travail_inconnu"
        assert commun.refus("suivre", travail=travail, arreter=True, attente=110) == (
            "travail_inconnu"
        )


ETATS_PIEGES = {
    "code-1000": {"etat": "fini", "code": 1000},
    "code-negatif": {"etat": "arrete", "code": -256},
    "entiers-geants": {"etat": "fini", "code": 0, "duree_ms": 2**80, "perdu": 2**80},
    "negatifs": {"etat": "fini", "code": 0, "duree_ms": -1, "perdu": -1},
    "types": {"etat": ["fini"], "code": "0", "motif": 3, "commande": {"a": 1}},
    "booleens": {"etat": "fini", "code": True, "duree_ms": True, "perdu": True},
    "motif": {"etat": "fini", "motif": "autre", "code": None},
    "commande": {"etat": "fini", "commande": "\ud800\u2028\n" * 5000, "code": 1},
    "vieux": {"etat": "fini", "code": 0, "debut_ms": 2**52},
}


def test_h7_un_etat_ecrit_par_une_commande_ne_casse_ni_la_liste_ni_le_suivi(espace):
    travaux = {}
    for nom in ETATS_PIEGES:
        entete, _ = espace.appeler("executer", commande=f"echo {nom}")
        travaux[nom] = identifiant(entete)
    sain, _ = espace.appeler("executer", commande="echo sain")
    espace.banc.mourir()
    for nom, etat in ETATS_PIEGES.items():
        fichier = espace.banc.travaux / travaux[nom] / "etat.json"
        fichier.write_text(json.dumps(etat))
    (espace.banc.travaux / "tous").mkdir()
    (espace.banc.travaux / "tous" / "etat.json").write_text('{"etat":"fini"}')
    espace.demarrer()
    liste, _ = espace.appeler("suivre")
    assert "écarté" not in liste
    places = [liste.index(i) for i in (identifiant(sain), *reversed(travaux.values()))]
    assert places == sorted(places)
    for nom, travail in travaux.items():
        entete, contenu = espace.appeler("suivre", travail=travail)
        assert contenu == f"{nom}\n", entete


def test_h11_la_plus_grosse_reponse_reelle_passe(commun):
    """Trois pages de pres de 1 Mio chacune : le pire qu'un `lire` puisse rendre."""
    exiger_imagemagick()
    chemin = commun.banc.fichier("lourd", tiff([(1000, 1000)] * 3, bruit=True))
    resultat = commun.resultat("lire", chemin=chemin, pages="1-3")
    assert not resultat.get("isError"), resultat["content"][0]["text"]
    images = [base64.b64decode(b["data"]) for b in resultat["content"][1:]]
    assert len(images) == 3 and all(0.9 * MIO < len(i) <= MIO for i in images)


def test_h11_au_dela_de_la_borne_l_executeur_rend_une_erreur_claire(arret):
    """Borne abaissee chez l'executeur seul : la vraie n'est pas atteignable."""
    arret.demarrer(REPONSE_MAX=2000)
    chemin = arret.banc.fichier("f", b"x" * 1900 + b"\n")
    assert arret.refus("lire", chemin=chemin) == "trop_grand"
    assert arret.refus("executer", commande=f"cat {chemin}") == "trop_grand"
    # Il sert encore, et ce qui tient passe.
    chemin.write_bytes(b"petit\n")
    assert arret.appeler("lire", chemin=chemin)[1] == "petit\n"
