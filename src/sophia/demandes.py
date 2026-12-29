"""Demandes de la personne sur la memoire d'une conversation, reconnues dans son texte.

Module neutre et pur : aucun fichier, aucun moteur, rien au journal. Quatre demandes
(`Demande`), et elles seules (registre `sophia-memoire-auto`, contrat M-b, §3.1). Qui
appelle prouve l'origine du texte : ici, seule sa forme compte.

`reconnaitre` compare une forme normalisee (`_normaliser`) a une liste fermee de
formules. La demande de confidentialite, que le doute ne fait que proteger, occupe toute
la premiere phrase ou toute la premiere ligne, ou son debut jusqu'a `,`, `:`, `;` ou un
tiret entoure d'espaces si la phrase ne finit pas par `?` ; la suite est libre. Les trois
autres, qui effacent ou levent une protection, occupent le message entier. Un `?` n'est
jamais admis : une question n'est pas
une demande. « Oublie ca » et « laisse tomber » ne sont ni reconnus ni approchants : ils
veulent dire « peu importe ». `approchante` est le filet : un texte qui parle d'une de ces
demandes sans en etre une.

Cout : lineaire en la longueur du texte, par la copie que fait `strip` et la recherche de
la fin d'une premiere phrase longue (`_finit_en_question`) ; tout le reste porte sur au plus `LONGUEUR_FORMULE` ou `FENETRE_APPROCHANTE` caracteres. Rien ne
leve pour une `str`.

L'etat d'une conversation se lit dans ses deux sources, le journal et la conversation
elle-meme : `demande_active`, faut-il l'ecarter. Ce module ne dit jamais d'effacer ; il y
faut la structure de la conversation, pas ses seules demandes
(`transcription_claude_code.Familles.effacable`).
"""

import re
import unicodedata
from collections.abc import Container, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import NamedTuple

from sophia.journal import (
    DEMANDE_CONFIDENTIEL,
    DEMANDE_CONFIDENTIEL_ANNULE,
    DEMANDE_OUBLI,
    DEMANDE_OUBLI_ANNULE,
    Entree,
    Evenement,
)


class Demande(StrEnum):
    """Une demande ; sa valeur est le `mode` de sa ligne `demande_memoire`."""

    CONFIDENTIEL = DEMANDE_CONFIDENTIEL
    CONFIDENTIEL_ANNULE = DEMANDE_CONFIDENTIEL_ANNULE
    OUBLI = DEMANDE_OUBLI
    OUBLI_ANNULE = DEMANDE_OUBLI_ANNULE


ANNULATIONS = frozenset({Demande.CONFIDENTIEL_ANNULE, Demande.OUBLI_ANNULE})


@dataclass(frozen=True, slots=True)
class DemandeDatee:
    """Une demande et son instant, avec fuseau.

    `prouvee` : une annulation que la personne a tapee et n'a pas retiree
    (`transcription_claude_code.demandes_humaines`), la seule qui puisse lever une
    protection. Faux pour tout le reste, qui ne peut que proteger : une demande, qui n'a
    rien a prouver pour cela, et une ligne du journal, qui ne prouve jamais l'origine.
    Sans valeur par defaut : une preuve ne se suppose pas.

    `ligne` : l'`uuid` du message dans la conversation, que ses copies gardent ; `None` au
    journal."""

    demande: Demande
    instant: datetime
    prouvee: bool = field(kw_only=True)
    ligne: str | None = field(default=None, kw_only=True, compare=False)


class EtatMemoire(NamedTuple):
    """Ce que le journal dit de la memoire (`journal.sessions_sous_memoire`) : ses lignes
    `demande_memoire` dans l'ordre, toutes sessions (d'autres lignes y sont ignorees), les
    sessions oubliees, et celles ouvertes sans memoire."""

    lignes: tuple[Entree, ...]
    oubliees: frozenset[str]
    sans_memoire: frozenset[str]


class IssueOubli(StrEnum):
    """Ce qu'est devenue, a une ouverture, une conversation dont l'oubli est demande
    (`menage`). Les deux premieres seules disent qu'elle est effacee."""

    EFFACEE = "effacee"
    # Effacee, mais un element a son nom n'a pas la forme attendue : laisse.
    EFFACEE_RESTES = "effacee_restes"
    # Non effacable, `transcription_claude_code.Familles.empechement`.
    SUITE = "suite"
    COPIE = "copie"
    ILLISIBLE = "illisible"
    ANNULATION = "annulation"
    ANNULATION_TENACE = "annulation_tenace"
    # L'un des refus ci-dessus, apres un effacement qui a pu commencer.
    PARTIELLE = "partielle"
    # Sa transcription n'est pas sur la machine : rien n'autorise a effacer le reste.
    ABSENTE = "absente"
    # Rien n'a ete efface : l'ouverture suivante reessaie. Temps, nombre, verrou de la
    # memoire ou du moteur : rien n'est ecrit au journal non plus, une annulation rend donc
    # la conversation. Journal en panne : sa derniere ligne a pu etre prise
    # (`journal.ecrire`), l'oubli execute compris.
    REPORTEE = "reportee"
    # Commence, pas fini : l'ouverture suivante reprend.
    INACHEVEE = "inachevee"


EFFACEES = frozenset({IssueOubli.EFFACEE, IssueOubli.EFFACEE_RESTES})
# Demandes detaillees au plus dans le texte de `coder_issues`, pour que l'extrait
# d'ouverture garde de la place. Choisi.
ISSUES_MAX = 6
_ISSUE = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)=([a-z_]{1,20})", re.ASCII
)
_AUTRES = re.compile(r"\+([1-9][0-9]{0,3})", re.ASCII)
# Dernier element du texte de `coder_issues` : le menage n'a pas abouti.
MENAGE_NON_FAIT = "non_fait"


def coder_issues(
    issues: Sequence[tuple[datetime, IssueOubli]], *, non_fait: bool = False
) -> str:
    """`issues` (l'instant de la demande, son issue) en un texte ASCII sans blanc, pour une
    variable d'environnement ; au-dela de `ISSUES_MAX`, un compte ; puis `MENAGE_NON_FAIT`
    si `non_fait`. Ni session, ni texte."""
    dites = [
        f"{instant.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}={issue.value}"
        for instant, issue in issues[:ISSUES_MAX]
    ]
    if len(issues) > ISSUES_MAX:
        dites.append(f"+{min(len(issues) - ISSUES_MAX, 9999)}")
    if non_fait:
        dites.append(MENAGE_NON_FAIT)
    return ",".join(dites)


def decoder_issues(
    texte: str,
) -> tuple[tuple[tuple[datetime, IssueOubli], ...], int, bool]:
    """L'inverse de `coder_issues` : les issues, combien d'autres, et si le menage n'a pas
    abouti. `ValueError`, sans rien citer, si `texte` n'a pas exactement sa forme."""
    elements = texte.split(",", ISSUES_MAX + 2)
    non_fait = elements[-1] == MENAGE_NON_FAIT
    if non_fait:
        elements.pop()
    autres = 0
    if elements and (compte := _AUTRES.fullmatch(elements[-1])) is not None:
        autres = int(compte[1])
        elements.pop()
    lus = [_ISSUE.fullmatch(element) for element in elements]
    if None in lus or len(lus) > ISSUES_MAX or (autres and len(lus) < ISSUES_MAX):
        raise ValueError("issues hors forme")
    try:
        issues = tuple((datetime.fromisoformat(lu[1]), IssueOubli(lu[2])) for lu in lus)
    except ValueError:
        raise ValueError("issues hors forme") from None
    return issues, autres, non_fait


# Caracteres d'un message, blancs des bords exclus, au-dela desquels il n'est plus une
# formule entiere, et de la tete ou se cherche la premiere phrase. La plus longue formule
# en prend une cinquantaine. Choisi, non mesure.
LONGUEUR_FORMULE = 200
# Caracteres lus a chaque bout d'un message par `approchante`. Choisi, non mesure.
FENETRE_APPROCHANTE = 300
# Caracteres d'un message, blancs des bords exclus, jusqu'auxquels le seul mot
# « confidentiel » le rend approchant ; au-dela, il parle sans doute d'autre chose.
# Choisi, non mesure.
LONGUEUR_CONFIDENTIEL = 60
# Avance au plus d'une demande dans la conversation sur sa ligne du journal, qui est
# horodatee par le crochet, sous son echeance de 2 s (`crochet_claude_code.ECHEANCE_S`),
# plus la seconde que `demandes_du_journal` ajoute. Un retard, lui, n'est pas borne : un
# message en file est horodate quand Sophia le lit (releve local, registre
# `sophia-memoire-auto`, H6). Choisie, non mesuree.
AVANCE_CONVERSATION = timedelta(seconds=3)

_APOSTROPHES = str.maketrans(
    dict.fromkeys("\u2018\u2019\u201b\u02bc\u2032`\u00b4", "'")
)
# Marques (accents) et caracteres de format (invisibles) : retires.
_CATEGORIES_RETIREES = frozenset({"Mn", "Cf"})
_BORDS = " ,.!"
_POLITESSES = (
    "sophia",
    "s'il te plait",
    "s'il vous plait",
    "stp",
    "svp",
    "merci",
)
_PREMIERE_PHRASE = re.compile(r"([^.!?]*)([.!?]*)")
# Ce qui ferme une formule de confidentialite dans sa phrase, sur un texte normalise.
_COUPURE = re.compile(r"[,:;]| [-\u2010\u2012-\u2015\u2212]+ ")
# Sur le texte recu, non normalise : la suite d'une phrase et sa ponctuation finale, dans
# la meme ligne (fins de ligne de `str.splitlines`), formes de compatibilite comprises.
_FINALES = (
    ".!?\u2026\u203c\u2047-\u2049\ufe15\ufe16\ufe52\ufe56\ufe57\uff01\uff0e\uff1f"
)
_SUITE_DE_PHRASE = re.compile(
    rf"[^{_FINALES}\n\r\v\f\x1c-\x1e\x85\u2028\u2029]*([{_FINALES}]*)"
)
_SUITE_DE_FINALES = re.compile(rf"([{_FINALES}]*)")
_INTERROGATION = re.compile(r"[?\u2047-\u2049\ufe16\ufe56\uff1f]")

# Sur un texte normalise, par `fullmatch`.
_EN_TETE = (
    (
        Demande.CONFIDENTIEL,
        re.compile(
            r"(?:passe en |active (?:le )?)?mode confidentiel"
            r"|passe en confidentiel"
            r"|(?:cette )?conversation (?:est )?confidentielle"
            r"|(?:ne )?(?:retiens|garde|memorise) pas cette conversation"
            r"|(?:ne )?(?:retiens|garde|memorise) rien de cette conversation"
            r"|(?:ne )?retiens pas (?:ca|cela)"
        ),
    ),
)
_MESSAGE_ENTIER = (
    (
        Demande.CONFIDENTIEL_ANNULE,
        re.compile(
            r"(?:annule|quitte|desactive) (?:le )?mode confidentiel"
            r"|fin (?:du|de) mode confidentiel"
        ),
    ),
    (
        Demande.OUBLI,
        re.compile(r"(?:oublie|efface|supprime) (?:toute )?cette conversation"),
    ),
    (
        Demande.OUBLI_ANNULE,
        re.compile(r"annule l'oubli|(?:n')?oublie pas cette conversation"),
    ),
)
# « Echange » seul se dit de bien autre chose (un echange de cles) : pas sans l'un de ces
# determinants.
_CONVERSATION = r"conversation|discussion|(?:cet|ces|notre|nos)\W+echanges?"
# Sur un texte normalise, par `search`. Chaque repetition est bornee.
_CONFIDENTIEL = re.compile(r"\bconfiden[tc]i(?:el|al)")
_APPROCHANTES = re.compile(
    r"\b(?:mode|en) confidentiel\b"
    r"|\b(?:conversation|discussion)(?:\W+\w+){0,2}\W+confidentielle\b"
    r"|\b(?:oubli|effac|supprim)\w*(?:\W+\w+){0,4}\W+"
    rf"(?:{_CONVERSATION})\b"
    r"|\b(?:reten|retien|gard|memoris|enregistr)\w*(?:\W+\w+)?\W+(?:pas|rien)"
    rf"(?:\W+\w+){{0,3}}\W+(?:{_CONVERSATION})\b"
    r"|\b(?:pas|rien)\W+(?:reten|retien|gard|memoris|enregistr)\w*(?:\W+\w+){0,3}"
    rf"\W+(?:{_CONVERSATION})\b"
    r"|\b(?:retiens|memorise)\W+pas\W+(?:ca|cela)\b"
    r"|\bannul\w*(?:\W+\w+){0,3}\W+oubli\b"
)


def _normaliser(texte: str) -> str:
    """`texte` sans casse, accents, caracteres invisibles ni formes de compatibilite, une
    seule apostrophe, un seul espace entre les mots."""
    plat = unicodedata.normalize("NFKD", texte.translate(_APOSTROPHES)).casefold()
    plat = "".join(
        c for c in plat if unicodedata.category(c) not in _CATEGORIES_RETIREES
    )
    return " ".join(plat.split()).replace(" '", "'").replace("' ", "'")


def _sans_debut(texte: str) -> str:
    """`texte` normalise, `_BORDS` et `_POLITESSES` retires au debut."""
    while True:
        texte = texte.lstrip(_BORDS)
        for mot in _POLITESSES:
            if texte.startswith(mot) and not texte[len(mot) : len(mot) + 1].isalnum():
                texte = texte[len(mot) :]
                break
        else:
            return texte


def _sans_fin(texte: str) -> str:
    """Comme `_sans_debut`, a la fin."""
    while True:
        texte = texte.rstrip(_BORDS)
        for mot in _POLITESSES:
            if texte.endswith(mot) and not texte[: -len(mot)][-1:].isalnum():
                texte = texte[: -len(mot)]
                break
        else:
            return texte


def _finit_en_question(texte: str, finales: str) -> bool:
    """Vrai si la phrase que la coupe a `LONGUEUR_FORMULE` interrompt porte un `?` dans sa
    ponctuation finale ; `finales` : ce que la tete en porte deja."""
    suite = _SUITE_DE_FINALES if finales else _SUITE_DE_PHRASE
    fin = suite.match(texte, LONGUEUR_FORMULE)[1]
    return "?" in finales or _INTERROGATION.search(fin) is not None


def reconnaitre(texte: str) -> Demande | None:
    """La demande que `texte`, un message de la personne, formule exactement ; `None`
    sinon (docstring du module)."""
    texte = texte.strip()
    entier = len(texte) <= LONGUEUR_FORMULE
    tete = texte[:LONGUEUR_FORMULE]
    if entier:
        message = _sans_fin(_sans_debut(_normaliser(tete)))
        for demande, motif in _MESSAGE_ENTIER:
            if motif.fullmatch(message):
                return demande
    lignes = tete.splitlines()
    if not lignes:
        return None
    # Une ligne que la coupe a pu raccourcir n'est pas lue comme entiere. Sa fin de ligne
    # (celles de `str.splitlines`) la dit entiere, meme en dernier caractere de la tete
    # ou juste apres elle.
    premiere = texte[: LONGUEUR_FORMULE + 1].splitlines(keepends=True)[0]
    ligne_entiere = entier or premiere.splitlines()[0] != premiere
    ligne = _sans_debut(_normaliser(lignes[0]))
    phrase = _PREMIERE_PHRASE.match(ligne)
    question = "?" in phrase[2]
    if not ligne_entiere and phrase.end() == len(ligne):
        question = _finit_en_question(texte, phrase[2])
    candidats = [ligne] if ligne_entiere else []
    if not question:
        if phrase[2]:
            candidats.append(phrase[1])
        coupure = _COUPURE.search(phrase[1])
        if coupure is not None:
            candidats.append(phrase[1][: coupure.start()])
    for candidat in map(_sans_fin, candidats):
        for demande, motif in _EN_TETE:
            if motif.fullmatch(candidat):
                return demande
    return None


def approchante(texte: str) -> bool:
    """Vrai si `texte` parle d'une demande sans que `reconnaitre` en trouve une. Au
    mieux : cherche dans les `FENETRE_APPROCHANTE` premiers et derniers caracteres, et le
    seul mot « confidentiel », sous toutes ses formes, dans un message d'au plus
    `LONGUEUR_CONFIDENTIEL`. Se trompe dans les deux sens ; ne sert qu'a dire que ce
    message n'a rien change."""
    if reconnaitre(texte) is not None:
        return False
    texte = texte.strip()
    if len(texte) <= LONGUEUR_CONFIDENTIEL and _CONFIDENTIEL.search(_normaliser(texte)):
        return True
    if len(texte) <= FENETRE_APPROCHANTE:
        zones = (texte,)
    else:
        zones = (texte[:FENETRE_APPROCHANTE], texte[-FENETRE_APPROCHANTE:])
    return any(_APPROCHANTES.search(_normaliser(zone)) for zone in zones)


def demandes_du_journal(
    entrees: Iterable[Entree],
    sessions: Container[str],
    *,
    lues: Container[str] | None = None,
) -> tuple[DemandeDatee, ...]:
    """Les demandes que portent les lignes `demande_memoire` d'`entrees` pour `sessions`,
    dans leur ordre. Aucune n'est `prouvee`. `instant` est la fin de la seconde de leur
    `t`, qui n'a pas mieux : un doute d'une seconde protege (`demande_active`).

    `lues`, s'il est donne : les sessions dont la transcription a ete lue en entier. Une
    annulation n'est alors rendue que si la conversation ou elle a ete envoyee en est :
    la ou rien ne peut dire si la personne l'a tapee, elle ne leve rien. Celle qu'une
    ligne porte pour une copie (`crochet_claude_code._marquer_copies`) ne l'est donc
    jamais ; la ligne de la conversation d'origine suffit. Une ligne pour une copie se
    reconnait a ce qu'une ligne anterieure d'une autre session a les memes `mode` et `t`.
    Deux annulations envoyees dans la meme seconde a deux conversations s'y confondent, du
    cote qui protege."""
    rendues: list[DemandeDatee] = []
    origines: dict[tuple[str, str], str] = {}
    for entree in entrees:
        if entree.evenement is not Evenement.DEMANDE_MEMOIRE:
            continue
        origine = origines.setdefault((entree.mode, entree.t), entree.session)
        if entree.session not in sessions:
            continue
        demande = Demande(entree.mode)
        if (
            lues is not None
            and demande in ANNULATIONS
            and (origine != entree.session or origine not in lues)
        ):
            continue
        rendues.append(
            DemandeDatee(
                demande,
                datetime.fromisoformat(entree.t) + timedelta(seconds=1),
                prouvee=False,
            )
        )
    return tuple(rendues)


def _apparier(
    journal: Sequence[DemandeDatee],
    conversation: Sequence[DemandeDatee],
    demande: Demande,
) -> dict[int, int]:
    """Quelle demande de la conversation peut etre celle qu'une ligne du journal note, pour
    la seule valeur `demande` : rang au journal -> rang dans la conversation. Dans
    l'ordre, chaque ligne prend la premiere encore libre qui ne la precede pas de plus
    d'`AVANCE_CONVERSATION`."""
    paires: dict[int, int] = {}
    libre = 0
    for rang, notee in enumerate(journal):
        if notee.demande is not demande:
            continue
        for place in range(libre, len(conversation)):
            dite = conversation[place]
            if (
                dite.demande is demande
                and dite.instant >= notee.instant - AVANCE_CONVERSATION
            ):
                paires[rang] = place
                libre = place + 1
                break
    return paires


def _axe_actif(
    journal: Sequence[DemandeDatee],
    conversation: Sequence[DemandeDatee],
    demande: Demande,
    annulation: Demande,
) -> bool:
    """Un axe de `demande_active`, dont la docstring porte la regle."""
    annulees = _apparier(journal, conversation, annulation)
    dites = [
        (place, d)
        for place, d in enumerate(conversation)
        if d.demande is demande or (d.demande is annulation and d.prouvee)
    ]
    if dites and dites[-1][1].demande is demande:
        return True
    notees = [
        (rang, d)
        for rang, d in enumerate(journal)
        if d.demande is demande
        or (
            d.demande is annulation
            and (rang not in annulees or conversation[annulees[rang]].prouvee)
        )
    ]
    if not notees or notees[-1][1].demande is annulation:
        return False
    if not dites:
        return True
    rang, notee = notees[-1]
    place, dite = dites[-1]
    # Annulation anterieure a la demande, ou deja notee avant elle et lue apres coup.
    return dite.instant <= notee.instant or any(
        r < rang and p == place for r, p in annulees.items()
    )


def demande_active(
    journal: Sequence[DemandeDatee], conversation: Sequence[DemandeDatee]
) -> Demande | None:
    """Pourquoi ecarter la conversation (ni extrait, ni resume) : `Demande.OUBLI` ou
    `Demande.CONFIDENTIEL` si l'une est active, l'oubli d'abord ; `None` sinon.
    `Demande.OUBLI` n'autorise PAS a effacer. `journal` : les demandes notees au journal
    (`demandes_du_journal`) ; `conversation` : celles que porte la conversation ; toutes
    deux de la meme famille de copies (`transcription_claude_code.Familles`), qui n'a
    qu'un etat, et dans l'ordre.

    Les deux axes (confidentialite, oubli) sont independants. Une annulation que la
    conversation porte sans etre `prouvee` (retiree par un retour en arriere, suggestion
    acceptee) ne leve rien, ni elle, ni la ligne du journal qui la note. Celle d'une
    conversation qui n'a pas pu etre lue non plus, si l'appelant l'ecarte de `journal`
    (`demandes_du_journal`, `lues`). Pour chaque axe,
    la derniere demande de chaque source gagne alors dans cette source ; puis :

    - la conversation laisse la demande active : active. Une annulation que le journal
      seul porte ne la leve pas, son origine humaine n'etant pas prouvee ;
    - le journal seul la laisse active : active, le doute protege, sauf si la derniere
      demande de cet axe dans la conversation est une annulation posterieure a la ligne
      du journal, et que le journal ne notait pas deja avant cette ligne. L'annulation de
      la personne marche donc meme si le journal ne l'a pas prise ;
    - ni l'un ni l'autre : inactive.

    « Posterieure » se lit aux horodatages, seul ordre commun aux deux sources ; quelle
    annulation le journal notait, par `_apparier`, ou le doute protege aussi. Une
    annulation prouvee que l'un ou l'autre retient marche une fois repetee : le journal la
    prend, ou elle est de plus que celles qu'il notait. Residus : horloge reculee entre la
    demande et une annulation que le journal n'a pas prise, la demande reste active
    jusqu'a ce que l'annulation soit repetee ; horloge avancee puis corrigee, une
    annulation plus ancienne peut lever une demande que le journal seul porte ; de meme
    une annulation manquee par le journal, lue apres une demande que la conversation ne
    porte pas encore, ou que le journal a manquee dans une autre copie.
    """
    for demande, annulation in (
        (Demande.OUBLI, Demande.OUBLI_ANNULE),
        (Demande.CONFIDENTIEL, Demande.CONFIDENTIEL_ANNULE),
    ):
        if _axe_actif(journal, conversation, demande, annulation):
            return demande
    return None


def oubli_dementi(
    journal: Sequence[DemandeDatee], conversation: Sequence[DemandeDatee]
) -> bool:
    """Vrai si le journal fait douter d'un oubli que porte la conversation : sa derniere
    demande de cet axe est une annulation, ou il note une annulation que la conversation
    ne montre pas (`_apparier`). Memes arguments que `demande_active`."""
    axe = [
        d.demande for d in journal if d.demande in (Demande.OUBLI, Demande.OUBLI_ANNULE)
    ]
    vues = _apparier(journal, conversation, Demande.OUBLI_ANNULE)
    return axe[-1:] == [Demande.OUBLI_ANNULE] or len(vues) < axe.count(
        Demande.OUBLI_ANNULE
    )


def sans_recopies(
    lignes: Sequence[Entree], session: str, portees: Iterable[datetime | None]
) -> list[Entree]:
    """`lignes` sans les annulations d'oubli que `menage` a recopiees au nom de `session`
    avant de l'effacer : la conversation les montre, a la seconde pres, parmi `portees`
    (les instants de toutes celles qu'elle porte), et le journal les range apres un oubli
    de date plus recente. Pour `oubli_dementi`, a qui elles n'apprennent rien ;
    `annulation_posterieure`, elle, les compte."""
    montrees = {seconde(portee) for portee in portees if portee is not None}
    gardees: list[Entree] = []
    oubliee = ""
    for ligne in lignes:
        if ligne.session == session:
            if ligne.mode == Demande.OUBLI:
                oubliee = max(oubliee, ligne.t)
            elif (
                ligne.mode == Demande.OUBLI_ANNULE
                and ligne.t in montrees
                and ligne.t < oubliee
            ):
                continue
        gardees.append(ligne)
    return gardees


def seconde(instant: datetime) -> str:
    """`instant` dans la forme du `t` d'une ligne du journal, ou l'ordre des textes est
    celui des dates."""
    return f"{instant.astimezone(UTC).replace(microsecond=0, tzinfo=None).isoformat()}Z"


def annulation_tenace(
    lignes: Sequence[Entree],
    journal: Sequence[DemandeDatee],
    conversation: Sequence[DemandeDatee],
    dites: Iterable[datetime | None],
    maintenant: datetime,
) -> bool:
    """Vrai si un oubli redit a `maintenant` dans la conversation n'en leverait pas
    l'empechement : une annulation datee d'apres, une date illisible, ou une annulation que
    le journal lui prete sans qu'elle la montre (`oubli_dementi`). `journal` et
    `conversation` : ceux d'`oubli_dementi` ; `lignes` et `dites` : ceux
    d'`annulation_posterieure`."""
    notees = sum(d.demande is Demande.OUBLI_ANNULE for d in journal)
    return (
        len(_apparier(journal, conversation, Demande.OUBLI_ANNULE)) < notees
        or any(dite is None or dite > maintenant for dite in dites)
        or any(
            ligne.mode == Demande.OUBLI_ANNULE and ligne.t > seconde(maintenant)
            for ligne in lignes
        )
    )


def annulation_posterieure(
    lignes: Sequence[Entree],
    session: str,
    demandee: datetime,
    dites: Iterable[datetime | None],
) -> bool:
    """Vrai si une annulation d'oubli suit l'oubli que `session` porte, tape a l'instant
    `demandee`, ou date de la meme seconde. Peu importe la conversation ou elle a ete
    envoyee, et ce que celle-ci est devenue : la personne pensait peut-etre a `session`.

    `dites` : les instants des annulations que portent les transcriptions, `None` pour une
    date illisible, qui compte. Au journal (`lignes`), une annulation suit l'oubli par son
    rang ou par sa date, au doute : l'horloge a pu reculer."""
    seuil = demandee.replace(microsecond=0)
    if any(dite is None or dite >= seuil for dite in dites):
        return True
    notee = apres = False
    for ligne in lignes:
        if ligne.evenement is not Evenement.DEMANDE_MEMOIRE:
            continue
        if ligne.mode == Demande.OUBLI_ANNULE:
            # `t` est a la seconde ; sa forme est controlee a la lecture du journal.
            if datetime.fromisoformat(ligne.t) >= seuil:
                return True
            apres = True
        elif ligne.mode == Demande.OUBLI and ligne.session == session:
            notee, apres = True, False
    return notee and apres
