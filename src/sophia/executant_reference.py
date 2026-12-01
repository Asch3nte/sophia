"""Reference d'une entree de l'infrastructure : ce que Sophia voit a la place d'un nom.

Decision R5 (registre I-1, Q-A) : un nom de fichier est un texte tiers, il n'atteint
pas Sophia ; le rapport de l'executant porte une reference, stable d'un releve a
l'autre, que seule la personne resout en nom (`sophia-noms`, I-1b2). La reference
est un HMAC-SHA256 par la cle de `sophia-exec` du chemin de l'entree, tronque a
64 bits : sans la cle, un tiers qui choisit des noms ne choisit pas leurs
references.

Le message signe est `PREFIXE`, l'identifiant de la racine en ASCII, un NUL, puis
les composants joints par `/`. Ni l'identifiant (`IDENTIFIANT_RACINE`) ni un
composant (`composant_admis`) ne contiennent de NUL ou de `/`, et aucun composant
n'est vide : deux chemins distincts donnent deux messages distincts. Deux messages
distincts peuvent, eux, donner la meme reference (64 bits) : la projection detecte
une telle collision dans un rapport et refuse de le rendre
(`executant_rapport.RapportImpossible`).

La cle ne s'affiche jamais : ni `repr`, ni `str`, ni copie, ni serialisation. Ni
dans une trace consignee avec ses variables locales (`capture_locals`, le vecteur
mesure par `sortie_lecteur`) : avant chaque levee, `Cle` et `reference` retirent de
leur cadre la valeur refusee (`del`), et une variable effacee avant la levee
n'apparait pas dans la trace (mesure le 2026-12-01, Python 3.14.10). Le cadre de l'APPELANT, qui detient deja ces
octets, reste hors de portee : a lui de ne pas les garder en variable locale.
"""

import hashlib
import hmac
import re

from sophia.executant_requete import (
    COMPOSANTS_MAX,
    IDENTIFIANT_RACINE,
    composant_admis,
)
from sophia.sortie_lecteur import Grammaire

CLE_OCTETS = 32
# Domaine du message signe : une autre signature par la meme cle ne collisionne pas
# avec une reference. `v1` : la changer change toutes les references.
PREFIXE = b"sophia-exec/ref/v1\0"
REFERENCE_OCTETS = 8
REFERENCE_INFRA = Grammaire(
    "reference_infra", re.compile(rf"[0-9a-f]{{{2 * REFERENCE_OCTETS}}}", re.ASCII)
)
# Une cible de `COMPOSANTS_MAX` composants, plus le nom d'une entree que `lister` y
# rapporte.
CHEMIN_MAX = COMPOSANTS_MAX + 1


class Cle:
    """Cle HMAC de `sophia-exec`, `CLE_OCTETS` octets. Lue du fichier root en I-1d.

    Ni `repr` ni `str` ne la montrent ; `copy`, `deepcopy` et `pickle` levent
    `TypeError` (`__reduce_ex__`) : une copie serialisee la porterait en clair.
    """

    __slots__ = ("_octets",)

    def __init__(self, octets: bytes) -> None:
        if type(octets) is not bytes or len(octets) != CLE_OCTETS:
            # Un fichier de cle a 33 octets (saut de ligne final) en porte 32 en clair.
            del octets
            raise ValueError("cle : 32 octets attendus")
        self._octets = octets

    def __repr__(self) -> str:
        return "Cle(<masquee>)"

    def __reduce_ex__(self, protocole: object) -> object:
        raise TypeError("cle : ni copie ni serialisation")


def reference(cle: Cle, racine: str, composants: tuple[bytes, ...]) -> str:
    """La reference de l'entree au bout de `composants` sous la racine `racine` ;
    `composants` vide : la racine elle-meme. `REFERENCE_INFRA`, 16 hexadecimaux.

    Leve `TypeError` si `cle` n'est pas une `Cle`, `ValueError` si `racine` n'est pas
    un `IDENTIFIANT_RACINE` ou si `composants` n'est pas un tuple d'au plus
    `CHEMIN_MAX` composants admis. Aucun message ne porte la valeur refusee, et le
    cadre ne la garde pas.
    """
    refus = None
    if type(cle) is not Cle:
        refus = TypeError("reference : une Cle attendue")
    elif type(racine) is not str or IDENTIFIANT_RACINE.motif.fullmatch(racine) is None:
        refus = ValueError("reference : identifiant de racine invalide")
    elif (
        type(composants) is not tuple
        or len(composants) > CHEMIN_MAX
        or not all(composant_admis(c) for c in composants)
    ):
        refus = ValueError("reference : composants invalides")
    if refus is not None:
        # Une cle passee en `bytes`, des composants refuses : hors du cadre.
        del cle, racine, composants
        raise refus
    message = PREFIXE + racine.encode("ascii") + b"\0" + b"/".join(composants)
    signature = hmac.new(cle._octets, message, hashlib.sha256).digest()
    return signature[:REFERENCE_OCTETS].hex()
