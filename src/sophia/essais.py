"""Ce que vaut l'issue d'une lecture refusee pour le vidage de la boite d'entree.

Neutre : ne connait ni le moteur ni ses codes. L'adaptateur classe chaque refus en
une `Issue` ; ce module dit seulement si elle compte comme un essai du document et si
elle arrete le vidage (registre V0-2b2b, SL4b2b). Dans le doute, le cote sur est
`SYSTEMIQUE` : arreter sans compter, plutot que d'user les essais d'un document sur
une panne qui n'est pas la sienne.
"""

from enum import StrEnum


class Issue(StrEnum):
    # Panne de l'installation ou derive du moteur : rien n'est reproche au document.
    SYSTEMIQUE = "systemique"
    # Le document lui-meme fait echouer la lecture.
    DOCUMENT = "document"
    # Le document a change ou disparu depuis le depot : ni essai ni arret.
    ALTERATION = "alteration"
    # La sortie du document est deja publiee.
    DEJA_FAIT = "deja_fait"
    # La lecture a depasse son echeance : la cause n'est pas connue.
    ECHEANCE = "echeance"


# (compte un essai, arrete le vidage), par issue.
_REGLES: dict[Issue, tuple[bool, bool]] = {
    Issue.SYSTEMIQUE: (False, True),
    Issue.DOCUMENT: (True, False),
    Issue.ALTERATION: (False, False),
    Issue.DEJA_FAIT: (False, False),
    Issue.ECHEANCE: (True, True),
}


def _regle(issue: Issue) -> tuple[bool, bool]:
    # `type` et non `isinstance` ni le dictionnaire seul : une `str` egale a une
    # valeur (`"document"`) y trouverait sa regle, `StrEnum` hachant comme `str`.
    if type(issue) is not Issue:
        raise TypeError("issue attendue")
    return _REGLES[issue]


def compte_un_essai(issue: Issue) -> bool:
    """`issue` use un des essais du document. Autre chose qu'une `Issue` :
    `TypeError`."""
    return _regle(issue)[0]


def arrete_le_vidage(issue: Issue) -> bool:
    """`issue` arrete le vidage de la boite. Autre chose qu'une `Issue` :
    `TypeError`."""
    return _regle(issue)[1]
