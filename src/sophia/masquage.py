"""Masquage des numeros d'identite et de paiement dans un texte de conversation.

`masquer` remplace par une marque fixe un numero de registre national, un IBAN ou un
numero de carte, reconnus par leur forme ET leur cle de controle (registre
`sophia-memoire-auto`, contrat M-b, §2.2). Module neutre et pur : ni fichier, ni
horloge, ni moteur. Appelants : l'extrait de reprise
(`crochet_claude_code._rendre_reprise`, avant la coupe : un numero tronque n'a plus de
cle valide et sortirait en clair) et le resume (`resumer`, avant l'appel au modele puis
sur le souvenir).

Un masquage ne refuse rien et ne demande rien : a tort, il change un nombre en marque.
Une marque est en ASCII et jamais plus longue que ce qu'elle remplace (11 caracteres
pour 11 chiffres, 13 pour un IBAN d'au moins 15, 12 pour 13 chiffres) : le masquage ne
fait depasser aucune borne de longueur.

Bords : aucun chiffre ASCII colle de part et d'autre du numero. Entre deux chiffres, au
plus `SEPARATEURS_MAX` separateurs : l'espace, ses variantes d'un texte copie
(U+00A0, U+2007, U+2009, U+200A, U+202F), le tiret et les siens (U+2010 a U+2015,
U+2212), le point sauf dans une carte, la barre dans un registre national, la
tabulation dans un IBAN seul : ailleurs, les colonnes de nombres d'un tableau
formeraient un numero a tort. Jamais un saut de ligne.

Ecarte malgre une cle juste, parce que la cle seule laisse passer un nombre sur 97
(registre national, IBAN) ou sur 10 (carte) :
- un UUID, et une date a quatre chiffres d'annee (`2026-12-27 2026-12-28` a seize
  chiffres) : leurs chiffres n'entrent dans aucun numero, sauf une date a cheval sur un
  IBAN ;
- un numero de 15 chiffres au plus colle a un `+` : un telephone international ;
- un IBAN qui contient une minuscule, et dont moins de la moitie des caracteres apres la
  cle sont des chiffres ou qui finirait au milieu d'un mot : `de 15 euros pour le loyer`
  a la forme d'un IBAN allemand. Tout en capitales, il est masque.

Chevauchements : un IBAN reconnu passe avant, exempte par `sauf` ou non : aucun autre
numero ne se cherche a partir de ses chiffres, meme a cheval sur un de ses bords, et ce
qui le suit (un montant) reste lisible. Un numero entierement hors de lui est masque.
Les zones qui se touchent ou se chevauchent ne font qu'une marque, du genre de la plus
longue.

Residus : un numero ecrit en lettres, coupe par une fin de ligne, un caractere
invisible ou deux messages ; un mot de passe ; un telephone sans `+` dont les chiffres
ont une cle juste est masque a tort ; un registre national ou une carte a tabulations
reste en clair. L'idempotence est imparfaite : avec un IBAN possible colle a des
chiffres des deux cotes, un second passage peut masquer ce que le premier a laisse
(28 cas sur 600 000 tirages : registre `sophia-memoire-auto`, « RESIDUS acceptes »).
La transcription brute et le fournisseur du modele
ont le texte en clair. Une cle d'IBAN juste par hasard (1 sur 97) juste devant une
carte ou un registre national, et mordant dessus, en laisse la fin en clair.
"""

import enum
import re
from collections.abc import Iterable, Iterator
from itertools import accumulate


class Genre(enum.Enum):
    """Ce que `masquer` reconnait : ensemble ferme."""

    REGISTRE_NATIONAL = "registre_national"
    IBAN = "iban"
    CARTE = "carte"


MARQUES = {
    Genre.REGISTRE_NATIONAL: "[RN masque]",
    Genre.IBAN: "[IBAN masque]",
    Genre.CARTE: "[CB masquee]",
}

# Longueur d'un IBAN par pays de la zone SEPA (ISO 13616 ; comparee a
# python-stdnum : registre `sophia-memoire-auto`, « Tests M-b1, masquage »).
LONGUEURS_IBAN = {
    "AD": 24, "AL": 28, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24,
    "DE": 22, "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "GI": 23,
    "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20,
    "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MT": 31, "NL": 18,
    "NO": 15, "PL": 28, "PT": 25, "RO": 24, "RS": 22, "SE": 24, "SI": 19, "SK": 24,
    "SM": 27, "VA": 22,
}  # fmt: skip

# Choisi, non mesure : ` - ` entre deux groupes passe, un vide de mise en page non.
SEPARATEURS_MAX = 3
CHIFFRES_RN = 11
CHIFFRES_CARTE = (13, 19)
# Un numero de telephone international a au plus 15 chiffres (UIT-T E.164, de memoire).
CHIFFRES_TELEPHONE = 15

_ESPACES = " \u00a0\u2007\u2009\u200a\u202f"
# Sans le `-` : il s'echappe dans une classe de caracteres.
_TIRETS = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
# Remplace ce qui ne doit plus etre lu, a longueur egale : ni chiffre, ni lettre, ni
# separateur, et donc un bord pour ce qui l'entoure.
_ECRAN = "\n"

_CHIFFRES = "0123456789"
_CHIFFRE = re.compile(r"[0-9]")
_UUID = re.compile(
    rf"(?<![0-9a-z])[0-9a-f]{{8}}(?:[\-{_TIRETS}][0-9a-f]{{4}}){{3}}"
    rf"[\-{_TIRETS}][0-9a-f]{{12}}(?![0-9a-z])",
    re.ASCII | re.IGNORECASE,
)
_ANNEE, _MOIS, _JOUR = (
    r"(?:19|20)[0-9]{2}",
    r"(?:0[1-9]|1[0-2])",
    r"(?:0[1-9]|[12][0-9]|3[01])",
)
# Sans rien consommer : deux dates qui se chevauchent sont trouvees toutes les deux.
_DATE = re.compile(
    rf"(?<![0-9])(?=({_ANNEE}([-./{_TIRETS}]){_MOIS}\2{_JOUR}"
    rf"|{_JOUR}([-./{_TIRETS}]){_MOIS}\3{_ANNEE})(?![0-9]))"
)


def _suites(separateurs: str) -> re.Pattern[str]:
    """Les groupes de chiffres que separent au plus `SEPARATEURS_MAX` separateurs."""
    # Quantificateurs possessifs : aucun retour en arriere, donc un cout lineaire.
    return re.compile(rf"[0-9]++(?:[{separateurs}]{{1,{SEPARATEURS_MAX}}}+[0-9]++)*+")


_SUITE_RN = _suites(rf"{_ESPACES}{_TIRETS}.\-/")
_SUITE_CARTE = _suites(rf"{_ESPACES}{_TIRETS}\-")
_VERS_ESPACE = str.maketrans(dict.fromkeys(f"{_ESPACES}{_TIRETS}.-/", " "))

# La tabulation ne separe que les groupes d'un IBAN.
_SEPARATEURS_IBAN = f"{_ESPACES}\t{_TIRETS}.-"
_SANS_SEPARATEUR = str.maketrans("", "", _SEPARATEURS_IBAN)
_VIDE_IBAN = re.compile(rf"[{_ESPACES}\t{_TIRETS}.\-]{{{SEPARATEURS_MAX + 1}}}")
# Dans un texte sans separateur. Deux debuts ne se chevauchent pas : lettres, puis
# chiffres. Le pays est cherche ensuite dans la table, moins cher qu'une alternance.
_DEBUT_IBAN = re.compile(r"[A-Za-z]{2}[0-9]{2}")
_VERS_CHIFFRES = str.maketrans(
    {
        lettre: str(rang)
        for rang, majuscule in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ", start=10)
        for lettre in (majuscule, majuscule.lower())
    }
)

# Luhn : la valeur d'un chiffre double, indexee par son octet ASCII.
_DOUBLE = bytes(
    (2 * (o - 48) - 9 * (o >= 53)) if 48 <= o <= 57 else 0 for o in range(256)
)
_SIMPLE = bytes(o - 48 if 48 <= o <= 57 else 0 for o in range(256))
# La cle d'un registre national vaut 97 moins le reste de ses neuf premiers chiffres,
# seuls ou precedes d'un 2 (naissance depuis 2000) : base + cle a l'un de ces restes.
_RESTES_RN = frozenset({0, -2_000_000_000 % 97})
# Octet hors de 0 a 9 : aucun numero ne finit la.
_HORS_FIN = 255

# `[debut, fin[` d'un numero dans le texte.
_Zone = tuple[int, int]
_Trouve = tuple[int, int, Genre]
# Une zone, puis : un chiffre la precede-t-il, un chiffre ou la suite d'un mot la
# suit-il ?
_Iban = tuple[int, int, bool, bool]


def masquer(texte: str, *, sauf: frozenset[Genre] = frozenset()) -> tuple[str, int]:
    """`texte`, chaque numero reconnu remplace par la marque de son genre, et le nombre
    de marques posees. Un genre de `sauf` n'est pas masque ; ses chiffres peuvent l'etre
    dans un numero d'un autre genre. Les chiffres d'un IBAN reconnu, exempte ou non, ne
    servent a aucun autre numero.

    Pur, idempotent aux residus du module pres ; ne leve pas pour une `str`. Cout lineaire en `len(texte)`. Des
    numeros qui se touchent ou se chevauchent (une cle juste par hasard a cheval sur deux
    nombres) ne donnent qu'une marque, qui les couvre tous."""
    if _CHIFFRE.search(texte) is None:
        return texte, 0
    lisible = _UUID.sub(_ecran, texte)
    ibans = list(_ibans(lisible))
    lisible = _sans_dates(lisible, [iban[:2] for iban in ibans])
    # Les autres numeros se cherchent d'abord hors de tout IBAN possible : ce qui est
    # trouve la dit quels IBAN aux bords colles sont reconnus.
    possibles = [iban[:2] for iban in ibans]
    trouves = _autres(_remplacer(lisible, _fusionner(possibles)), sauf)
    reconnus = _admis(ibans, [trouve[:2] for trouve in trouves])
    if len(reconnus) < len(ibans):
        # Un IBAN possible mais non reconnu ne cache rien. La premiere recherche est
        # gardee : un bord qu'elle a libere doit rester masque.
        couvert = _remplacer(lisible, _fusionner(sorted(reconnus)))
        trouves += _autres(couvert, sauf)
        reconnus = _admis(ibans, [trouve[:2] for trouve in trouves])
    if Genre.IBAN not in sauf:
        trouves += ((*zone, Genre.IBAN) for zone in reconnus)
    morceaux = []
    ici = marques = 0
    for debut, fin, genre in _reunir(trouves):
        morceaux += (texte[ici:debut], MARQUES[genre])
        ici = fin
        marques += 1
    morceaux.append(texte[ici:])
    return "".join(morceaux), marques


def _autres(texte: str, sauf: frozenset[Genre]) -> list[_Trouve]:
    """Les numeros de `texte` qui ne sont pas des IBAN, hors genres de `sauf`."""
    trouves: list[_Trouve] = []
    if Genre.REGISTRE_NATIONAL not in sauf:
        trouves += ((*zone, Genre.REGISTRE_NATIONAL) for zone in _registres(texte))
    if Genre.CARTE not in sauf:
        trouves += ((*zone, Genre.CARTE) for zone in _cartes(texte))
    return trouves


def _ecran(trouve: re.Match[str]) -> str:
    return _ECRAN * len(trouve.group())


def _remplacer(texte: str, zones: list[_Zone]) -> str:
    """`texte`, ses `zones` (disjointes, croissantes) couvertes de `_ECRAN`."""
    morceaux = []
    ici = 0
    for debut, fin in zones:
        morceaux += (texte[ici:debut], _ECRAN * (fin - debut))
        ici = fin
    morceaux.append(texte[ici:])
    return "".join(morceaux)


def _fusionner(zones: Iterable[_Zone]) -> list[_Zone]:
    """Les `zones`, par debut croissant, celles qui se chevauchent reunies."""
    fusionnees: list[_Zone] = []
    depart = limite = -1
    for debut, fin in zones:
        if debut < limite:
            limite = max(fin, limite)
            continue
        if limite != -1:
            fusionnees.append((depart, limite))
        depart, limite = debut, fin
    if limite != -1:
        fusionnees.append((depart, limite))
    return fusionnees


def _reunir(trouves: list[_Trouve]) -> list[_Trouve]:
    """Les `trouves` par debut croissant, ceux qui se touchent ou se chevauchent reunis
    sous le genre du plus long : sa marque tient dans sa zone, donc dans la reunion."""
    reunis: list[_Trouve] = []
    longueur = 0
    for debut, fin, genre in sorted(trouves, key=lambda trouve: trouve[:2]):
        if reunis and debut <= reunis[-1][1]:
            depart, limite, retenu = reunis[-1]
            if fin - debut > longueur:
                longueur, retenu = fin - debut, genre
            reunis[-1] = (depart, max(fin, limite), retenu)
        else:
            longueur = fin - debut
            reunis.append((debut, fin, genre))
    return reunis


def _sans_dates(texte: str, ibans: list[_Zone]) -> str:
    """`texte`, ses dates couvertes de `_ECRAN`, sauf celles qui mordent sur une zone de
    `ibans` : masquer l'IBAN n'en laisserait qu'un morceau, lisible au passage suivant."""
    couvert = _remplacer(texte, _fusionner(ibans))
    dates = (
        trouve.span(1)
        for trouve in _DATE.finditer(texte)
        if couvert.startswith(trouve[1], trouve.start(1))
    )
    return _remplacer(texte, _fusionner(dates))


def _admis(ibans: list[_Iban], zones: list[_Zone]) -> list[_Zone]:
    """Les zones des `ibans` dont chaque bord est libre, ou touche une des `zones` ou un
    IBAN admis : une fois la voisine changee en marque, ce bord serait libre, et un
    second passage masquerait l'IBAN.

    Chaque zone n'est depilee qu'une fois et chaque bord n'est leve qu'une fois : le cout
    reste lineaire, meme pour une longue chaine d'IBAN colles."""
    admis = []
    manques = []
    # Les rangs dans `ibans` de ceux qui attendent une zone finissant, ou commencant, la.
    attend_fin: dict[int, list[int]] = {}
    attend_debut: dict[int, list[int]] = {}
    for rang, (debut, fin, avant, apres) in enumerate(ibans):
        manques.append(avant + apres)
        if avant:
            attend_fin.setdefault(debut, []).append(rang)
        if apres:
            attend_debut.setdefault(fin, []).append(rang)
        if not (avant or apres):
            admis.append((debut, fin))
    if not (attend_fin or attend_debut):
        return admis
    pile = zones + admis
    while pile:
        debut, fin = pile.pop()
        for rang in attend_fin.pop(fin, []) + attend_debut.pop(debut, []):
            manques[rang] -= 1
            if not manques[rang]:
                admis.append(ibans[rang][:2])
                pile.append(ibans[rang][:2])
    return admis


def _est_chiffre(texte: str, rang: int) -> bool:
    return 0 <= rang < len(texte) and "0" <= texte[rang] <= "9"


def _ibans(texte: str) -> Iterator[_Iban]:
    """Les IBAN de `texte` et l'etat de leurs bords, par debut croissant."""
    compact = texte.translate(_SANS_SEPARATEUR)
    rangs: list[int] | None = None
    for trouve in _DEBUT_IBAN.finditer(compact):
        tete = trouve.group()
        longueur = LONGUEURS_IBAN.get(tete[:2].upper())
        if longueur is None:
            continue
        debut = trouve.start()
        fin = debut + longueur
        corps = compact[debut + 4 : fin]
        if len(corps) != longueur - 4 or not (corps.isascii() and corps.isalnum()):
            continue
        if int((corps + tete).translate(_VERS_CHIFFRES)) % 97 != 1:
            continue
        prose = any("a" <= c <= "z" for c in tete + corps)
        if prose and 2 * sum("0" <= c <= "9" for c in corps) < len(corps):
            continue
        if rangs is None:
            # Le rang dans `texte` de chaque caractere de `compact`.
            rangs = [r for r, c in enumerate(texte) if c not in _SEPARATEURS_IBAN]
        premier, dernier = rangs[debut], rangs[fin - 1]
        if _VIDE_IBAN.search(texte, premier, dernier) is not None:
            continue
        dans_un_mot = (
            prose
            and texte[dernier].isalpha()
            and texte[dernier + 1 : dernier + 2].isalpha()
        )
        yield (
            premier,
            dernier + 1,
            _est_chiffre(texte, premier - 1),
            dans_un_mot or _est_chiffre(texte, dernier + 1),
        )


class _Suite:
    """Une suite de groupes de chiffres : ses chiffres seuls, et le rang parmi eux du
    debut et de la fin de chaque groupe."""

    def __init__(self, trouve: re.Match[str]) -> None:
        groupes = trouve.group().translate(_VERS_ESPACE).split()
        self.chiffres = "".join(groupes)
        self.fins = list(accumulate(map(len, groupes)))
        self.debuts = [0, *self.fins[:-1]]
        self._trouve = trouve
        # Seul le debut d'une suite peut suivre un `+` : il n'est pas un separateur.
        avant = trouve.start() - 1
        self.telephone = avant >= 0 and trouve.string[avant] == "+"

    def zones(self, trouves: Iterable[_Zone]) -> list[_Zone]:
        """Les zones du texte des chiffres `[debut, fin[` de `trouves` (par debut
        croissant), reunies si elles se chevauchent."""
        reunies = _fusionner(trouves)
        if not reunies:
            return reunies
        places = [r for r, c in enumerate(self._trouve.group()) if c in _CHIFFRES]
        base = self._trouve.start()
        return [
            (base + places[debut], base + places[fin - 1] + 1) for debut, fin in reunies
        ]


def _registres(texte: str) -> Iterator[_Zone]:
    """Les numeros de registre national (ou BIS) de `texte`, par debut croissant."""
    for trouve in _SUITE_RN.finditer(texte):
        if trouve.end() - trouve.start() < CHIFFRES_RN:
            continue
        suite = _Suite(trouve)
        chiffres = suite.chiffres
        fins = set(suite.fins)
        yield from suite.zones(
            (debut, debut + CHIFFRES_RN)
            for debut in suite.debuts
            if debut + CHIFFRES_RN in fins
            # Onze chiffres colles a un `+` : un telephone international.
            and (debut or not suite.telephone)
            # Dizaines du mois (0 a 5) et du jour (0 a 3) : ecarte tot, sans entier.
            and chiffres[debut + 2] <= "5"
            and chiffres[debut + 4] <= "3"
            and (
                int(chiffres[debut : debut + 9]) + int(chiffres[debut + 9 : debut + 11])
            )
            % 97
            in _RESTES_RN
            and _date_de_registre(chiffres[debut : debut + CHIFFRES_RN])
        )


def _date_de_registre(chiffres: str) -> bool:
    """Une cle de 01 a 97 ; un mois, 20 ou 40 de plus pour un numero BIS, et un jour,
    nuls si inconnus."""
    mois, jour, cle = int(chiffres[2:4]), int(chiffres[4:6]), int(chiffres[9:])
    return (
        1 <= cle <= 97
        and (mois <= 12 or 20 <= mois <= 32 or 40 <= mois <= 52)
        and jour <= 31
    )


def _cartes(texte: str) -> Iterator[_Zone]:
    """Les numeros de carte de `texte`, par debut croissant."""
    for trouve in _SUITE_CARTE.finditer(texte):
        if trouve.end() - trouve.start() < CHIFFRES_CARTE[0]:
            continue
        suite = _Suite(trouve)
        nombre = len(suite.chiffres)
        if nombre < CHIFFRES_CARTE[0]:
            continue
        if len(suite.fins) == 1 and nombre > CHIFFRES_CARTE[1]:
            continue
        yield from suite.zones(_justes_luhn(suite))


def _justes_luhn(suite: _Suite) -> Iterator[_Zone]:
    """Les `[debut, fin[` justes ; le plus long de ceux qui ont le meme debut.

    Dans un numero, le dernier chiffre compte simple, le precedent double, et ainsi de
    suite : les doubles sont ceux dont le rang a la parite de `fin`. Pour chaque parite,
    la somme modulo 10 des `i` premiers chiffres, doubles a cette parite, est gardee
    pour chaque `i` : `[debut, fin[` est juste si les sommes en `debut` et en `fin` sont
    egales, ce qu'une recherche d'octet trouve sans resommer. `fins_*` ne garde ces
    sommes qu'aux fins de groupe de sa parite."""
    chiffres = suite.chiffres
    octets = chiffres.encode("ascii")
    sommes = []
    for parite in (0, 1):
        valeurs = bytearray(octets.translate(_SIMPLE))
        valeurs[parite::2] = octets[parite::2].translate(_DOUBLE)
        sommes.append(bytes([s % 10 for s in accumulate(valeurs, initial=0)]))
    paires, impaires = sommes
    fins_paires = bytearray([_HORS_FIN]) * len(paires)
    fins_impaires = bytearray(fins_paires)
    for fin in suite.fins:
        if fin % 2:
            fins_impaires[fin] = impaires[fin]
        else:
            fins_paires[fin] = paires[fin]
    court, long = CHIFFRES_CARTE
    # Bornes et recherches en variables locales, et un depart deja couvert ecarte des
    # qu'il n'allonge rien : la boucle porte le cout d'un texte de chiffres isoles.
    chercher_paire, chercher_impaire = fins_paires.rfind, fins_impaires.rfind
    couvert = 0
    for debut in suite.debuts:
        if "2" <= chiffres[debut] <= "6":
            premiere = max(debut + court, couvert + 1)
            if suite.telephone and not debut:
                premiere = CHIFFRES_TELEPHONE + 1
            derniere = debut + long + 1
            fin = chercher_paire(paires[debut], premiere, derniere)
            fin = max(fin, chercher_impaire(impaires[debut], premiere, derniere))
            if fin != -1:
                couvert = fin
                yield debut, fin
