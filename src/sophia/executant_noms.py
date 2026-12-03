"""Noms de fichiers approuves par la personne : les seuls que le rapport montre.

Un nom de fichier est un texte tiers (INV-7) : par defaut, Sophia n'en voit que la
reference (`executant_reference`). La personne approuve des noms dans le fichier
root (decision de la personne, 2026-11-30 et 2026-12-01) : un nom approuve s'affiche
dans le rapport comme nom du dernier composant d'une cible `stat` ou `lister`, et
comme nom d'une entree de `lister`, sous toute racine. Il ne s'affiche jamais pour
la cible d'une section `du` ou refusee, ni pour un composant intermediaire d'une
cible : ces noms-la restent des references. Le modele n'approuve jamais.

Un nom est approuvable (`nom_affichable`) s'il est un composant de chemin
(`executant_requete.composant_admis`), de l'UTF-8 strict et un texte admis
(`sortie_lecteur.texte_admis`) d'au plus `NOM_AFFICHE_MAX` caracteres : la meme regle
que les textes du Lecteur, ni controle, ni invisible, ni separateur de ligne. Les
noms restent des octets jusque-la (INV-14) : un nom non UTF-8 n'est jamais decode
par substitution (`\\udcXX`), il n'est simplement pas affichable.

`rendu_terminal` est la seule forme sous laquelle un nom quelconque, approuvable ou
non, s'ecrit sur un terminal (P-3, `sophia-noms` en I-1b2).

Aucune levee de ce module ne restitue un nom, ni par son message, ni par les
variables locales de ses cadres (trace consignee avec `capture_locals`) : la valeur
refusee est retiree du cadre (`del`) avant la levee, et `decoder_noms_approuves` leve
depuis un cadre qui ne porte plus `donnees` (meme mecanisme qu'`executant_reference`).
Le cadre de l'appelant, qui detient deja ces octets, reste hors de portee.
"""

from sophia.executant_requete import COMPOSANT_HEX, composant_admis
from sophia.sortie_lecteur import CodeRejet, SortieRejetee, texte_admis

# Decision de la personne (Q3, 2026-12-01).
NOM_AFFICHE_MAX = 64
# Noms au fichier root : choisi, aucune mesure.
NOMS_APPROUVES_MAX = 4096
# Octets ASCII imprimables rendus tels quels par `rendu_terminal`, sauf `\`.
_IMPRIMABLE_MIN = 0x20
_IMPRIMABLE_MAX = 0x7E
_BARRE_INVERSE = 0x5C


def nom_affichable(nom: bytes) -> str | None:
    """Le texte de `nom` s'il est approuvable, `None` sinon.

    Approuvable : `composant_admis`, decodable en UTF-8 strict, et `texte_admis`
    d'au plus `NOM_AFFICHE_MAX` caracteres. L'UTF-8 strict de Python refuse les
    substituts encodes (`ed a0 80`) : le texte rendu n'en contient jamais. Leve
    `TypeError` si `nom` n'est pas `bytes`.
    """
    if type(nom) is not bytes:
        del nom
        raise TypeError("nom : bytes attendu")
    if not composant_admis(nom):
        return None
    texte = None
    try:
        texte = nom.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        pass
    if texte is None or not texte_admis(texte, NOM_AFFICHE_MAX):
        return None
    return texte


class NomsApprouves:
    """Ensemble ferme de noms approuves, en octets exacts.

    Ne contient que des noms approuvables (`nom_affichable`), au plus
    `NOMS_APPROUVES_MAX`. Ni `repr` ni `str` ne montrent un nom ; l'ensemble ne
    s'itere pas : on demande si un nom y est (`in`), et combien il y en a (`len`).

    `noms` est un `frozenset`, un `tuple` ou une `list` EXACTS (identite de type,
    pas de sous-classe), dont chaque element est un `bytes` exact : aucun autre
    iterable, aucun code de l'appelant n'est donc execute (ni `__iter__`, ni `next`,
    ni `__hash__`, ni `__eq__`). Refus, dans cet ordre, sans rien iterer avant le
    controle du conteneur : conteneur d'un autre type `TypeError` ; plus de
    `NOMS_APPROUVES_MAX` elements (`len`, doublons compris) `ValueError` ; element
    non `bytes` exact `TypeError` (sans examiner son type) ; nom non approuvable
    `ValueError`.

    Hors modele de menace : un appelant Python hostile du meme processus (objets
    fabriques : metaclasses, descripteurs). Seule l'entree de production, le fragment
    JSON du fichier root par `decoder_noms_approuves`, est defendue.
    """

    __slots__ = ("_noms",)

    def __init__(
        self, noms: frozenset[bytes] | tuple[bytes, ...] | list[bytes] = ()
    ) -> None:
        refus = None
        t = type(noms)
        if not (t is frozenset or t is tuple or t is list):
            refus = TypeError("noms approuves : un frozenset, tuple ou list attendu")
        elif len(noms) > NOMS_APPROUVES_MAX:
            refus = ValueError("noms approuves : trop de noms")
        else:
            for nom in noms:
                if type(nom) is not bytes:
                    refus = TypeError("noms approuves : des bytes attendus")
                    break
                if nom_affichable(nom) is None:
                    refus = ValueError("noms approuves : nom non approuvable")
                    break
        if refus is not None:
            nom = None
            del noms, nom
            raise refus
        self._noms = frozenset(noms)

    def __contains__(self, nom: object) -> bool:
        return type(nom) is bytes and nom in self._noms

    def __len__(self) -> int:
        return len(self._noms)

    def __eq__(self, autre: object) -> bool:
        if type(autre) is not NomsApprouves:
            return NotImplemented
        return self._noms == autre._noms

    def __hash__(self) -> int:
        return hash(self._noms)

    def __repr__(self) -> str:
        return f"NomsApprouves(<{len(self._noms)} noms>)"


def decoder_noms_approuves(donnees: object) -> NomsApprouves:
    """Les noms approuves que porte `donnees`, fragment JSON deja decode du fichier
    root : une liste d'au plus `NOMS_APPROUVES_MAX` chaines `COMPOSANT_HEX`, chacune
    les octets exacts d'un nom approuvable, sans doublon.

    Leve `SortieRejetee` : `TYPE` (`$` pas une liste, `$[i]` pas une chaine), `LISTE`
    (`$` trop longue, `$[i]` doublon d'un nom precedent), `VALEUR` (`$[i]` pas
    hexadecimal minuscule, ou nom non approuvable). Le chemin ne porte qu'un indice,
    jamais le nom.
    """
    try:
        return _decoder_noms(donnees)
    except SortieRejetee as rejet:
        # Une `SortieRejetee` neuve, levee hors du `except` : ni `__context__`, ni les
        # cadres de `_decoder_noms` (`valeur`, `nom`, `noms`) dans la trace.
        refus = SortieRejetee(rejet.code, rejet.chemin)
    del donnees
    raise refus


def _decoder_noms(donnees: object) -> NomsApprouves:
    if type(donnees) is not list:
        raise SortieRejetee(CodeRejet.TYPE, "$")
    if len(donnees) > NOMS_APPROUVES_MAX:
        raise SortieRejetee(CodeRejet.LISTE, "$")
    noms: set[bytes] = set()
    for indice, valeur in enumerate(donnees):
        chemin = f"$[{indice}]"
        if type(valeur) is not str:
            raise SortieRejetee(CodeRejet.TYPE, chemin)
        if COMPOSANT_HEX.motif.fullmatch(valeur) is None:
            raise SortieRejetee(CodeRejet.VALEUR, chemin)
        nom = bytes.fromhex(valeur)
        if nom_affichable(nom) is None:
            raise SortieRejetee(CodeRejet.VALEUR, chemin)
        if nom in noms:
            raise SortieRejetee(CodeRejet.LISTE, chemin)
        noms.add(nom)
    return NomsApprouves(frozenset(noms))


def rendu_terminal(nom: bytes) -> str:
    """`nom` ecrit pour un terminal : chaque octet ASCII imprimable (0x20 a 0x7E)
    tel quel, sauf `\\` ; tout autre octet, `\\` compris, en `\\xNN` minuscule.

    Rendu injectif et entierement ASCII imprimable : aucune sequence de controle
    (ESC, CSI 0x9B, retour chariot) n'atteint le terminal, et `\\x41` ecrit dans un
    nom se lit `\\x5cx41`. Leve `TypeError` si `nom` n'est pas `bytes`.
    """
    if type(nom) is not bytes:
        del nom
        raise TypeError("nom : bytes attendu")
    return "".join(
        chr(octet)
        if _IMPRIMABLE_MIN <= octet <= _IMPRIMABLE_MAX and octet != _BARRE_INVERSE
        else f"\\x{octet:02x}"
        for octet in nom
    )
