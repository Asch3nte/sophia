"""Parcours A0 depuis le descripteur d'une racine : `lister`, `stat`, `du`.

Seuls des repertoires sont ouverts, et seulement apres qu'un `lstat` sous `dir_fd`
les a classes repertoires : chaque ouverture porte `O_DIRECTORY | O_NOFOLLOW`,
composant par composant, puis l'inode ouvert est compare a l'inode examine. Sur un
fichier regulier, une FIFO ou un lien, une telle ouverture echoue en ENOTDIR sans
bloquer (mesure le 2026-11-30, Python 3.14.10, Linux 7.3) ; sur un fichier de
peripherique substitue entre l'examen et l'ouverture : non verifie. Les liens
symboliques ne sont jamais suivis, ils sont rapportes `LIEN`. Les noms restent en
octets : un nom non UTF-8 n'est pas une erreur.

Un repertoire d'un autre peripherique (`st_dev`) que la racine n'est jamais lu : une
cible qui y passe est refusee, `du` le compte sans y descendre. Le `lstat` d'un point
de montage rend deja le peripherique monte (mesure : `proc` sous `/`, meme date). Un
montage pose entre ce `lstat` et l'`open` fait atterrir l'`open` sur la racine du
montage : elle est ouverte, le temps d'un `fstat`, refusee par le controle d'inode
(`REMPLACEE`) et refermee sans lecture, aucun de ses noms n'est rendu (mesure le
2026-11-30, `unshare -rm`, registre I-1 r6). Une ouverture n'est pas neutre pour
autant : elle peut declencher un automontage ou l'`opendir` d'un FUSE (non verifie).

Bornes (`Bornes`) : entrees rapportees, noms examines, enfants comptes, profondeur,
echeance sur une horloge injectable lue entre deux appels systeme. Tout depassement
s'arrete et se dit (`causes`, `omis`, `Enfants.complet`), jamais en silence. Un
appel systeme qui bloque (montage NFS `hard` coupe) n'est pas interrompu par
l'echeance : non verifie, mesure M-e. Une erreur par entree se compte par categorie
(`CategorieErreur`), sans texte ni nom, et pose la cause `ERREUR`.

Un seul predicat de completude : `causes` vide si et seulement si le resultat est
complet et exact POUR UN ARBRE IMMOBILE pendant la lecture, et la re-verification
finale terminee sans ecart ; toute exactitude promise ci-dessous l'est sous cette
condition. Une lecture d'un systeme de fichiers vivant
n'est jamais un instantane : un ecrivain concurrent peut faire manquer, doubler ou
masquer une entree. Il n'est detecte qu'au mieux (`MODIFIE`, voir `_reverifier`) :
reste indetectable ce qui ne change pas la signature d'un repertoire lu (taille ou
contenu d'un fichier, ancetre de la cible renomme), ce qui survient apres la
re-verification, et ce que masque
un cache d'attributs (NFS, non mesure). Une erreur de l'execution elle-meme
(descripteurs ou memoire epuises, descripteur invalide) ne donne aucun resultat
partiel : `REFUS_FATAL`. Une interruption asynchrone (exception levee par un
gestionnaire Python de signal, `KeyboardInterrupt` compris) traverse l'execution
sans fermer deux fois un descripteur ; elle peut en faire fuir au plus un, celui
qu'elle surprend entre son ouverture et son enregistrement ou entre son retrait et
sa fermeture (`_Descripteurs`, sans objet pour le point d'entree I-1d) ; une `OSError` levee par un gestionnaire n'est comptee comme
erreur d'entree que si elle porte un errno (`_classer`).

Le resultat est interne : les noms y sont bruts, leur projection vers Sophia est
I-1b. Rien n'est journalise ici.
"""

import math
import os
import stat
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType

from sophia.executant_requete import (
    REFUS_FATAL,
    CategorieErreur,
    OperationA0,
    Refus,
    Requete,
    RequeteRefusee,
    categorie,
)

_OUVERTURE = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# Plus grand descripteur que `os.open` accepte en `dir_fd` (un `int` C).
_DESCRIPTEUR_MAX = 2**31 - 1
# Unite de `st_blocks` sous Linux (stat(2)).
_OCTETS_PAR_BLOC = 512


class TypeEntree(StrEnum):
    REPERTOIRE = "repertoire"
    FICHIER = "fichier"
    LIEN = "lien"
    # FIFO, socket, peripherique.
    AUTRE = "autre"


class CauseTroncature(StrEnum):
    # `lister` : plus d'entrees que `Bornes.entrees` ; le surplus est dans `omis`.
    ENTREES = "entrees"
    # Une entree, un repertoire ou un compte d'enfants n'a pu etre lu, ou un repertoire
    # lu n'a pu etre re-verifie (avec `NON_REVERIFIE`, meme apres une lecture
    # complete) : l'`OSError` est comptee dans `erreurs`. Presente si et seulement si
    # `erreurs` n'est pas vide.
    ERREUR = "erreur"
    # Plus de noms que `Bornes.parcours` : l'enumeration s'est arretee.
    PARCOURS = "parcours"
    # Un compte d'enfants arrete a `Bornes.enfants` (`Enfants.complet` faux).
    ENFANTS = "enfants"
    # `du` : un repertoire au-dela de `Bornes.profondeur`, compte sans son contenu.
    PROFONDEUR = "profondeur"
    ECHEANCE = "echeance"
    # Un repertoire lu a change entre son examen et la re-verification finale
    # (`_reverifier`) : le resultat melange des etats de l'arbre. Detection au mieux.
    MODIFIE = "modifie"
    # La re-verification finale n'est pas allee au bout (echeance, ou echec compte
    # dans `erreurs`) : une modification a pu echapper. Posee seulement si la lecture
    # n'a pas ete tronquee par l'echeance ; elle peut l'avoir ete par une autre borne
    # (`PARCOURS`, `ENTREES`, `PROFONDEUR`, `ENFANTS`, `ERREUR`), qui figure a cote.
    NON_REVERIFIE = "non_reverifie"


def _entier_positif(valeur: object) -> bool:
    return type(valeur) is int and valeur >= 1


@dataclass(frozen=True)
class Bornes:
    """Bornes d'une execution. Valeurs par defaut choisies, aucune mesure."""

    # Entrees rapportees par `lister`.
    entrees: int = 256
    # Noms lus dans les repertoires par `lister` et `du`, comptes d'enfants exclus.
    parcours: int = 100_000
    # Enfants comptes par repertoire rapporte (`Entree.enfants`).
    enfants: int = 1024
    # Niveaux de repertoires dont `du` compte le contenu, la cible comptant pour un.
    profondeur: int = 32
    # Secondes d'horloge depuis le debut de l'execution.
    duree: float = 10.0

    def __post_init__(self) -> None:
        if not all(
            _entier_positif(v)
            for v in (self.entrees, self.parcours, self.enfants, self.profondeur)
        ):
            raise ValueError("bornes : entiers strictement positifs attendus")
        if not _duree_admise(self.duree):
            raise ValueError("bornes : duree finie strictement positive attendue")


def _duree_admise(duree: object) -> bool:
    if type(duree) not in (int, float):
        return False
    # Un `int` hors des flottants leve `OverflowError` dans `math.isfinite` (mesure le
    # 2026-11-30 : `10**400`) ; il n'est pas une duree finie.
    try:
        finie = math.isfinite(duree)
    except OverflowError:
        finie = False
    return finie and duree > 0


BORNES = Bornes()


@dataclass(frozen=True)
class Enfants:
    """Entrees directes d'un repertoire. `complet` vrai : tous les noms ont ete lus,
    `nombre` est exact. `complet` faux (borne `enfants`, echeance, erreur d'ouverture
    ou de lecture, chacune dans `causes`) : `nombre` est un minimum, `0` si le
    repertoire n'a pu etre ouvert."""

    nombre: int
    complet: bool


@dataclass(frozen=True)
class Entree:
    """Ce que `lstat` dit d'une entree, sans son nom.

    `autre_montage` : sur un autre peripherique que la racine. `enfants` : `None`
    pour un non-repertoire ou un repertoire d'un autre peripherique, jamais comptes ;
    pour un repertoire du peripherique de la racine, toujours un `Enfants`, dont
    `complet` est faux si on n'a pu l'ouvrir ou le lire jusqu'au bout.
    """

    type: TypeEntree
    taille: int
    mtime_ns: int
    uid: int
    gid: int
    autre_montage: bool
    enfants: Enfants | None


@dataclass(frozen=True)
class EntreeNommee:
    nom: bytes
    entree: Entree


@dataclass(frozen=True)
class ResultatStat:
    entree: Entree
    causes: frozenset[CauseTroncature]
    erreurs: Mapping[CategorieErreur, int]


@dataclass(frozen=True)
class ResultatListe:
    """`entrees` triees par nom, au plus `Bornes.entrees`.

    `repertoire.enfants.nombre` : noms lus dans le repertoire. `omis` : noms lus et
    non rapportes, chacun pour une cause dans `causes` : au-dela de `Bornes.entrees`
    (`ENTREES`), `lstat` en echec (`ERREUR`), nom en main a l'arret (`PARCOURS`,
    `ECHEANCE`). Si `repertoire.enfants.complet`, `omis` est exact ; sinon la lecture
    s'est arretee avant la fin (`PARCOURS`, `ECHEANCE`, ou `ERREUR` de lecture) et
    `omis` est un minimum.
    """

    repertoire: Entree
    entrees: tuple[EntreeNommee, ...]
    omis: int
    causes: frozenset[CauseTroncature]
    erreurs: Mapping[CategorieErreur, int]


@dataclass(frozen=True)
class ResultatDu:
    """Somme sur la cible et ce qu'elle contient, cible comprise.

    `doublons` : entrees dont (`st_dev`, `st_ino`) a deja ete vu : lien dur (y compris
    cree pendant la lecture vers un fichier deja compte), repertoire revu (montage lie du meme systeme de fichiers) ; ou, si l'arbre change pendant la
    lecture, un inode libere puis reattribue a une entree jamais comptee (mesure H1-1,
    registre I-1 r4), que `MODIFIE` signale au mieux. `montages` :
    repertoires d'un autre peripherique, ni sommes ni descendus. `omis`, exact :
    entrees dont le `lstat` a echoue (ni sommees ni descendues, `ERREUR`), plus
    repertoires sommes dont la lecture n'est pas allee au bout (`PROFONDEUR`,
    ouverture ou lecture en echec `ERREUR`, arret `PARCOURS` ou `ECHEANCE` : le
    repertoire en cours et ses ancetres). Les sommes sont des minimums des que
    `causes` n'est pas vide.
    """

    taille_apparente: int
    taille_disque: int
    repertoires: int
    fichiers: int
    liens: int
    autres: int
    doublons: int
    montages: int
    omis: int
    causes: frozenset[CauseTroncature]
    erreurs: Mapping[CategorieErreur, int]


type Resultat = ResultatStat | ResultatListe | ResultatDu


def _type(mode: int) -> TypeEntree:
    if stat.S_ISDIR(mode):
        return TypeEntree.REPERTOIRE
    if stat.S_ISREG(mode):
        return TypeEntree.FICHIER
    if stat.S_ISLNK(mode):
        return TypeEntree.LIEN
    return TypeEntree.AUTRE


@dataclass
class _Somme:
    taille_apparente: int = 0
    taille_disque: int = 0
    repertoires: int = 0
    fichiers: int = 0
    liens: int = 0
    autres: int = 0
    doublons: int = 0
    montages: int = 0

    def ajouter(self, etat: os.stat_result) -> None:
        self.taille_apparente += etat.st_size
        self.taille_disque += etat.st_blocks * _OCTETS_PAR_BLOC
        match _type(etat.st_mode):
            case TypeEntree.REPERTOIRE:
                self.repertoires += 1
            case TypeEntree.FICHIER:
                self.fichiers += 1
            case TypeEntree.LIEN:
                self.liens += 1
            case TypeEntree.AUTRE:
                self.autres += 1


# Ce qu'une ecriture dans un repertoire change de son `lstat`. L'`atime`, que la
# lecture elle-meme avance, n'y est pas ; lire un repertoire laisse le reste intact, et
# un `rename` en son sein juste apres un `lstat` change toujours `mtime` et `ctime`
# (mesure le 2026-11-30, Linux 7.3, tmpfs et btrfs : 20 000 sur 20 000).
type _Signature = tuple[int, int, int, int, int, int]


def _signature(etat: os.stat_result) -> _Signature:
    return (
        etat.st_dev,
        etat.st_ino,
        etat.st_nlink,
        etat.st_size,
        etat.st_mtime_ns,
        etat.st_ctime_ns,
    )


@dataclass
class _Lu:
    """Un repertoire dont le contenu a ete lu : son nom sous son parent, la signature
    de l'examen qui a precede sa lecture, les repertoires lus sous lui. Il y en a au
    plus un par nom examine, donc au plus `Bornes.parcours` (plus la cible)."""

    nom: bytes
    signature: _Signature
    sous: list[_Lu] = field(default_factory=list)


type _Pile = list[tuple[int, Iterator[os.DirEntry[str]], int, bool, _Lu]]


def _classer(erreur: OSError) -> CategorieErreur:
    """La categorie d'une `OSError` attrapee autour d'un appel systeme, ou
    `erreur` relevee si elle n'a pas d'errno.

    Un `except OSError` autour d'un appel C attrape aussi ce que leve un gestionnaire
    de signal au point de controle qui suit l'appel (voir `_Descripteurs`) : un
    `TimeoutError` de SIGALRM y etait compte `AUTRE` et avale (mesure implementeur,
    2026-12-01 : `du` de 3000 fichiers, 191 sur 300). Une erreur d'appel systeme
    porte toujours un errno, `TimeoutError("...")` n'en porte pas (mesure, meme
    date : `errno` vaut `None`) : elle sort telle quelle. Un gestionnaire qui leve
    une `OSError` AVEC errno (`TimeoutError(errno.ETIMEDOUT, ...)`) reste
    indiscernable de l'appel et compte dans sa categorie : non traite.
    """
    if erreur.errno is None:
        raise erreur
    return categorie(erreur)


class _Descripteurs:
    """Les descripteurs ouverts par une execution, et rien qu'eux : chacun entre dans
    `ouverts` juste apres son `open`/`dup` et en sort juste avant son `close`.

    Garanti : tout descripteur present dans `ouverts` est ferme a la sortie
    d'`executer`, quelle que soit l'exception, et aucun ne l'est deux fois. Un
    descripteur qu'une exception separe de son proprietaire (la pile d'un parcours,
    une variable locale) reste dans `ouverts` et `vidage` le ferme.

    Non garanti : une interruption asynchrone (exception levee par un gestionnaire
    Python de signal) ne se leve qu'a un point de controle de l'interpreteur (apres
    un appel C, a l'entree d'une fonction Python, sur un saut arriere : souvenir de
    CPython, non lu, conforme aux mesures du registre I-1). Il y en a un au retour
    d'`os.open`/`os.dup`, avant l'enregistrement, et un au retour du retrait, avant
    `os.close` : une interruption qui y tombe fait fuir le descripteur en cours, et
    lui seul (registre I-1, H3-1 r14 : 1 descripteur par interruption dans ces
    fenetres ; revision 5, r14 et r16 : voir le registre). Il n'y a pas de masque de
    signaux : poser un masque execute les gestionnaires deja en attente masque plein
    (registre I-1, H4-1 : processus fige, SIGTERM ignore). Ces fenetres sont sans
    objet pour le point d'entree (I-1d), qui par contrat ne survit jamais a une
    interruption : il sort du processus, et le noyau ferme alors tous ses
    descripteurs (_exit(2) : souvenir, non verifie).

    L'ordre retrait puis fermeture est choisi contre l'ordre inverse : fermer puis
    retirer laisserait, dans la fenetre, un numero deja ferme dans `ouverts`, que
    `vidage` refermerait apres qu'un autre fil ou l'appelant l'eut reattribue
    (raisonne). Une fuite d'un descripteur vaut mieux que la fermeture de celui d'un
    autre. Retrait et `close` tiennent dans une expression, sans cadre Python entre
    les deux : une `RecursionError` ne peut se lever qu'a l'entree de `fermer`,
    descripteur encore enregistre (registre I-1, H4-2 : un appel Python entre les
    deux le perdait).

    Autres limites, non traitees : `MemoryError` entre l'appel systeme et
    l'enregistrement (conversion du descripteur en `int` par CPython, agrandissement
    d'`ouverts`) perd ce descripteur ; ailleurs, il est enregistre et `vidage` le
    ferme. Un traceur (`sys.settrace`, `sys.monitoring`, pdb) qui leve dans l'une
    des deux fenetres en perd un aussi : `sys.settrace` n'y a aucun evenement `line`,
    chaque fenetre tenant sur une ligne, mais `sys.monitoring` en a (evenements
    d'appel C) [raisonne]. Les gestionnaires Python ne s'executent que dans le fil
    principal (documentation du module `signal`, non mesure ici) : appele d'un autre
    fil, `executer` ne recoit aucune exception de gestionnaire. Un autre fil qui
    fermerait un de ces descripteurs par son numero n'est pas traite.

    Le vidage ne peut pas etre une boucle Python : quand plusieurs gestionnaires sont
    en attente, le premier leve a un point de controle, les autres aux suivants
    (mesure implementeur, 2026-12-01, Python 3.14.10, deux gestionnaires en attente),
    et une boucle Python en a a chaque tour. C'est un seul appel C, `deque(vidage,
    0)`, premiere instruction du `finally` d'`executer`, qui consomme `map` de
    `os.closerange` sur `ouverts` : aucun bytecode ne s'execute entre deux
    fermetures, donc aucun gestionnaire (meme mesure : deux gestionnaires en attente
    avant l'appel, 5 descripteurs sur 5 fermes, `KeyboardInterrupt` leve apres
    l'appel, l'autre au point suivant). `os.closerange` ignore toute erreur (sa
    documentation) : un `close` qui echoue n'arrete pas le vidage. `vidage` est
    construit ici, avant tout descripteur : construire un `map` est un appel, donc
    un point de controle, a eviter dans le `finally` ; un iterateur de liste qui n'a
    pas encore avance lit la liste telle qu'elle est a la consommation (meme mesure :
    liste remplie apres la construction, tout ferme). `ouverts` n'est pas vide par
    le vidage, qui ne sert qu'une fois.
    """

    def __init__(self) -> None:
        self.ouverts: list[int] = []
        # `os.closerange(d, d + 1)` : ferme `d` seul, sans lever.
        self.vidage = map(os.closerange, self.ouverts, map((1).__add__, self.ouverts))
        # Un `close` a rendu EBADF, ou un descripteur non enregistre a ete ferme :
        # l'execution se refuse `ERREUR_INTERNE` a la fin, sans remplacer une
        # exception deja en vol.
        self.invalide = False

    def ouvrir(self, nom: bytes, parent: int) -> int | CategorieErreur:
        """Le repertoire `nom` ouvert sous `parent` et enregistre, ou l'echec."""
        return self._enregistrer(os.open, nom, _OUVERTURE, dir_fd=parent)

    def dupliquer(self, descripteur: int) -> int | CategorieErreur:
        return self._enregistrer(os.dup, descripteur)

    def _enregistrer(
        self, ouverture: Callable[..., int], *arguments: object, **options: object
    ) -> int | CategorieErreur:
        try:
            self.ouverts.append(ouverture(*arguments, **options))
        except OSError as erreur:
            return _classer(erreur)
        return self.ouverts[-1]

    def fermer(self, descripteur: int) -> None:
        """Retire `descripteur` et le ferme. Un descripteur absent d'`ouverts` n'est
        jamais ferme : il l'a deja ete, et son numero a pu etre reattribue.

        Une erreur de `close` autre qu'EBADF est ignoree : le descripteur n'est
        ouvert qu'en lecture, et on ne referme jamais, de peur de fermer un
        descripteur deja reattribue (Linux le libere meme quand `close` echoue :
        souvenir de close(2), non verifie, page absente de la machine)."""
        # Le plus souvent le dernier ouvert (piles) : sans parcourir la liste.
        if self.ouverts and self.ouverts[-1] == descripteur:
            position = -1
        elif descripteur in self.ouverts:
            position = self.ouverts.index(descripteur)
        else:
            self.invalide = True
            return
        try:
            os.close(self.ouverts.pop(position))
        except OSError as erreur:
            if _classer(erreur) is CategorieErreur.INTERNE:
                self.invalide = True


def _refus(echec: CategorieErreur) -> RequeteRefusee:
    """Le refus d'une cible qu'on n'a pu examiner ou ouvrir."""
    fatal = REFUS_FATAL.get(echec)
    if fatal is not None:
        return RequeteRefusee(fatal)
    return RequeteRefusee(Refus.CIBLE_INACCESSIBLE, echec)


def _suivant(
    noms: Iterator[os.DirEntry[str]],
) -> os.DirEntry[str] | CategorieErreur | None:
    """Le nom suivant du repertoire, `None` a la fin."""
    try:
        return next(noms, None)
    except OSError as erreur:
        return _classer(erreur)


class _Parcours:
    """Etat d'une execution : peripherique de la racine, echeance, causes, erreurs."""

    def __init__(
        self,
        peripherique: int,
        bornes: Bornes,
        horloge: Callable[[], float],
        descripteurs: _Descripteurs,
    ) -> None:
        self.peripherique = peripherique
        self.bornes = bornes
        self.horloge = horloge
        self.descripteurs = descripteurs
        self.echeance = horloge() + bornes.duree
        self.causes: set[CauseTroncature] = set()
        self.erreurs: Counter[CategorieErreur] = Counter()

    def _echu(self) -> bool:
        if self.horloge() >= self.echeance:
            self.causes.add(CauseTroncature.ECHEANCE)
            return True
        return False

    def _noter(self, echec: CategorieErreur) -> None:
        """Compte une erreur sur une entree, ou refuse l'operation entiere si c'est
        une erreur de l'execution. Jamais appele dans un `except` : le refus n'a pas
        de `__context__`."""
        fatal = REFUS_FATAL.get(echec)
        if fatal is not None:
            raise RequeteRefusee(fatal)
        self.erreurs[echec] += 1
        self.causes.add(CauseTroncature.ERREUR)

    def _fermer(self, descripteur: int) -> None:
        self.descripteurs.fermer(descripteur)

    def _erreurs(self) -> Mapping[CategorieErreur, int]:
        return MappingProxyType(dict(self.erreurs))

    def _examiner(self, parent: int, nom: bytes) -> os.stat_result | CategorieErreur:
        try:
            return os.stat(nom, dir_fd=parent, follow_symlinks=False)
        except OSError as erreur:
            return _classer(erreur)

    def _ouvrir(
        self, parent: int, nom: bytes, etat: os.stat_result
    ) -> int | CategorieErreur:
        """Ouvre le repertoire `nom` examine en `etat`, s'il l'est encore."""
        descripteur = self.descripteurs.ouvrir(nom, parent)
        if isinstance(descripteur, CategorieErreur):
            return descripteur
        try:
            ouvert = os.fstat(descripteur)
        except OSError as erreur:
            self._fermer(descripteur)
            return _classer(erreur)
        if (ouvert.st_dev, ouvert.st_ino) != (etat.st_dev, etat.st_ino):
            self._fermer(descripteur)
            return CategorieErreur.REMPLACEE
        return descripteur

    def _scandir(
        self, descripteur: int
    ) -> Iterator[os.DirEntry[str]] | CategorieErreur:
        try:
            return os.scandir(descripteur)
        except OSError as erreur:
            return _classer(erreur)

    def _compter(self, descripteur: int) -> Enfants:
        noms = self._scandir(descripteur)
        if isinstance(noms, CategorieErreur):
            self._noter(noms)
            return Enfants(0, complet=False)
        nombre = 0
        try:
            while True:
                element = _suivant(noms)
                if element is None:
                    return Enfants(nombre, complet=True)
                if isinstance(element, CategorieErreur):
                    self._noter(element)
                    break
                if nombre >= self.bornes.enfants:
                    self.causes.add(CauseTroncature.ENFANTS)
                    break
                if self._echu():
                    break
                nombre += 1
        finally:
            noms.close()
        return Enfants(nombre, complet=False)

    def _enfants(
        self, parent: int, nom: bytes, etat: os.stat_result, lus: list[_Lu]
    ) -> Enfants | None:
        """Compte les enfants du repertoire `nom` examine en `etat` ; s'il a pu etre
        ouvert, il rejoint `lus`."""
        if not stat.S_ISDIR(etat.st_mode) or etat.st_dev != self.peripherique:
            return None
        descripteur = self._ouvrir(parent, nom, etat)
        if isinstance(descripteur, CategorieErreur):
            self._noter(descripteur)
            return Enfants(0, complet=False)
        lus.append(_Lu(nom, _signature(etat)))
        try:
            return self._compter(descripteur)
        finally:
            self._fermer(descripteur)

    def _entree(self, etat: os.stat_result, enfants: Enfants | None) -> Entree:
        return Entree(
            type=_type(etat.st_mode),
            taille=etat.st_size,
            mtime_ns=etat.st_mtime_ns,
            uid=etat.st_uid,
            gid=etat.st_gid,
            autre_montage=etat.st_dev != self.peripherique,
            enfants=enfants,
        )

    def _dupliquer(self, racine: int) -> int:
        copie = self.descripteurs.dupliquer(racine)
        if isinstance(copie, CategorieErreur):
            raise _refus(copie)
        return copie

    def _descendre(self, racine: int, composants: tuple[bytes, ...]) -> int:
        """Descripteur du repertoire au bout de `composants`, a fermer par l'appelant.

        Chaque composant doit etre un repertoire du peripherique de la racine ; un
        lien ou un fichier y est refuse `CIBLE_INACCESSIBLE` (`PAS_REPERTOIRE`).
        """
        courant = self._dupliquer(racine)
        try:
            for nom in composants:
                etat = self._examiner(courant, nom)
                if isinstance(etat, CategorieErreur):
                    raise _refus(etat)
                if not stat.S_ISDIR(etat.st_mode):
                    raise RequeteRefusee(
                        Refus.CIBLE_INACCESSIBLE, CategorieErreur.PAS_REPERTOIRE
                    )
                suivant = self._ouvrir_cible(courant, nom, etat)
                # `courant` change de main avant d'etre ferme : jamais deux fois.
                precedent, courant = courant, suivant
                self._fermer(precedent)
        except BaseException:
            self._fermer(courant)
            raise
        return courant

    def _ouvrir_cible(self, parent: int, nom: bytes, etat: os.stat_result) -> int:
        """Ouvre un repertoire de la cible, ou leve `RequeteRefusee`."""
        if etat.st_dev != self.peripherique:
            raise RequeteRefusee(Refus.CIBLE_AUTRE_MONTAGE)
        descripteur = self._ouvrir(parent, nom, etat)
        if isinstance(descripteur, CategorieErreur):
            raise _refus(descripteur)
        return descripteur

    def executer(
        self, racine: int, etat_racine: os.stat_result, requete: Requete
    ) -> Resultat:
        composants = requete.cible.composants
        if not composants:
            # La racine elle-meme, rouverte par `.` sous son propre descripteur.
            return self._operer(requete.operation, racine, b".", etat_racine)
        parent = self._descendre(racine, composants[:-1])
        try:
            etat = self._examiner(parent, composants[-1])
            if isinstance(etat, CategorieErreur):
                raise _refus(etat)
            return self._operer(requete.operation, parent, composants[-1], etat)
        finally:
            self._fermer(parent)

    def _operer(
        self, operation: OperationA0, parent: int, nom: bytes, etat: os.stat_result
    ) -> Resultat:
        lus: list[_Lu] = []
        resultat = self._lire(operation, parent, nom, etat, lus)
        self._reverifier(parent, lus)
        return replace(resultat, causes=frozenset(self.causes), erreurs=self._erreurs())

    def _lire(
        self,
        operation: OperationA0,
        parent: int,
        nom: bytes,
        etat: os.stat_result,
        lus: list[_Lu],
    ) -> Resultat:
        """Le resultat de `operation` sur `nom` examine en `etat` ; la cible, si son
        contenu est lu, rejoint `lus` avec les repertoires lus sous elle."""
        if operation is OperationA0.STAT:
            entree = self._entree(etat, self._enfants(parent, nom, etat, lus))
            return ResultatStat(entree, frozenset(self.causes), self._erreurs())
        repertoire = stat.S_ISDIR(etat.st_mode)
        if operation is OperationA0.LISTER and not repertoire:
            raise RequeteRefusee(Refus.CIBLE_PAS_REPERTOIRE)
        if not repertoire:
            return self._du(None, etat, None)
        descripteur = self._ouvrir_cible(parent, nom, etat)
        cible = _Lu(nom, _signature(etat))
        lus.append(cible)
        try:
            if operation is OperationA0.LISTER:
                return self._lister(descripteur, etat, cible)
            return self._du(descripteur, etat, cible)
        finally:
            self._fermer(descripteur)

    def _reverifier(self, parent: int, lus: list[_Lu]) -> None:
        """Re-examine sous `parent` chaque repertoire de `lus` et ceux lus sous lui ;
        pose `MODIFIE` au premier dont la signature a change, ou qui a disparu ou ete
        remplace, et s'arrete la.

        Re-verifier a la fin, plutot qu'avant et apres la lecture de chacun, couvre
        aussi un repertoire modifie apres sa lecture : un fichier deplace d'un
        repertoire pas encore lu vers un repertoire deja lu (mesure H1-1, registre
        I-1 r3), un repertoire supprime dont l'inode est reattribue (r4 : son parent
        change). Cout : un `lstat` par repertoire lu, et l'ouverture, comme a la
        lecture, de ceux sous lesquels un repertoire a ete lu ; aucun fichier n'est
        ouvert, aucun lien suivi, au plus `Bornes.profondeur` descripteurs a la fois.

        L'echeance coupe la re-verification et pose `NON_REVERIFIE`, pas `ECHEANCE` :
        celle-ci dit une lecture tronquee par l'echeance, ce que la lecture n'a pas
        ete (elle a pu l'etre par une autre borne, re-verifiee quand meme). Un
        echec d'examen ou d'ouverture autre qu'une disparition ou un remplacement se
        compte (`ERREUR`), arrete la re-verification et pose aussi `NON_REVERIFIE`.
        Une lecture deja tronquee par l'echeance n'est pas re-verifiee : l'horloge
        l'arreterait au premier repertoire, et `ECHEANCE` dit deja le resultat
        incomplet."""
        if CauseTroncature.ECHEANCE in self.causes:
            return
        self._reverifier_sous(parent, lus)

    def _reverifier_sous(self, parent: int, lus: list[_Lu]) -> None:
        """Parcours en profondeur de `lus` par une pile explicite, comme la lecture
        (`_descendre_du`) : la profondeur de l'arbre ne fait pas celle de la pile
        Python (une version recursive levait `RecursionError` vers 1000 niveaux et
        perdait un descripteur, mesure H2-1, registre I-1 r10). La pile tient un
        descripteur par niveau ouvert. A une sortie par `return` ou par une
        exception levee dans le `try`, le `finally` les ferme tous ; une exception
        levee pendant ce vidage (interruption asynchrone) l'arrete, et ceux qui
        restent sont fermes par le vidage final d'`executer` (`_Descripteurs`)."""
        pile: list[tuple[int, Iterator[_Lu], bool]] = [(parent, iter(lus), False)]
        try:
            while pile:
                courant, restants, _ = pile[-1]
                lu = next(restants, None)
                if lu is None:
                    self._depiler_reverification(pile)
                    continue
                if self.horloge() >= self.echeance:
                    self.causes.add(CauseTroncature.NON_REVERIFIE)
                    return
                etat = self._examiner(courant, lu.nom)
                if isinstance(etat, CategorieErreur):
                    self._constater(etat)
                    return
                if _signature(etat) != lu.signature:
                    self.causes.add(CauseTroncature.MODIFIE)
                    return
                if not lu.sous:
                    continue
                descripteur = self._ouvrir(courant, lu.nom, etat)
                if isinstance(descripteur, CategorieErreur):
                    self._constater(descripteur)
                    return
                pile.append((descripteur, iter(lu.sous), True))
        finally:
            while pile:
                self._depiler_reverification(pile)

    def _depiler_reverification(
        self, pile: list[tuple[int, Iterator[_Lu], bool]]
    ) -> None:
        # Retire avant de fermer : un echec de fermeture ne la fait pas retenter.
        descripteur, _, possede = pile.pop()
        if possede:
            self._fermer(descripteur)

    def _constater(self, echec: CategorieErreur) -> None:
        """Un echec de re-verification : un repertoire disparu, ou un autre objet a
        sa place (le `lstat` qui precede l'ouverture venait de dire « ce repertoire
        »), est une modification ; tout autre echec se compte."""
        if echec in (
            CategorieErreur.DISPARUE,
            CategorieErreur.REMPLACEE,
            CategorieErreur.PAS_REPERTOIRE,
        ):
            self.causes.add(CauseTroncature.MODIFIE)
        else:
            self._noter(echec)
            self.causes.add(CauseTroncature.NON_REVERIFIE)

    def _lister(
        self, descripteur: int, etat: os.stat_result, cible: _Lu
    ) -> ResultatListe:
        retenus: list[EntreeNommee] = []
        omis = 0
        vus = 0
        complet = False
        noms = self._scandir(descripteur)
        if isinstance(noms, CategorieErreur):
            self._noter(noms)
        else:
            try:
                complet, vus, omis = self._enumerer(descripteur, noms, retenus, cible)
            finally:
                noms.close()
        retenus.sort(key=lambda entree: entree.nom)
        return ResultatListe(
            repertoire=self._entree(etat, Enfants(vus, complet)),
            entrees=tuple(retenus),
            omis=omis,
            causes=frozenset(self.causes),
            erreurs=self._erreurs(),
        )

    def _enumerer(
        self,
        descripteur: int,
        noms: Iterator[os.DirEntry[str]],
        retenus: list[EntreeNommee],
        cible: _Lu,
    ) -> tuple[bool, int, int]:
        """Lit `noms` dans `retenus` ; rend (lu jusqu'au bout, noms lus, omis)."""
        omis = 0
        vus = 0
        while True:
            element = _suivant(noms)
            if element is None:
                return True, vus, omis
            if isinstance(element, CategorieErreur):
                self._noter(element)
                return False, vus, omis
            vus += 1
            # Le nom en main a l'arret est lu mais pas examine : omis. Un repertoire
            # epuise sort par `None` ci-dessus, avant tout test d'echeance.
            if self._echu():
                return False, vus, omis + 1
            if vus > self.bornes.parcours:
                self.causes.add(CauseTroncature.PARCOURS)
                return False, vus, omis + 1
            if len(retenus) >= self.bornes.entrees:
                self.causes.add(CauseTroncature.ENTREES)
                omis += 1
                continue
            # Un descripteur ne se lit qu'en `str` (mesure le 2026-11-30) ;
            # `fsencode` rend les octets du nom, non UTF-8 compris (meme mesure,
            # encodage du systeme de fichiers utf-8).
            nom = os.fsencode(element.name)
            etat_enfant = self._examiner(descripteur, nom)
            if isinstance(etat_enfant, CategorieErreur):
                self._noter(etat_enfant)
                omis += 1
                continue
            enfants = self._enfants(descripteur, nom, etat_enfant, cible.sous)
            retenus.append(EntreeNommee(nom, self._entree(etat_enfant, enfants)))

    def _du(
        self, descripteur: int | None, etat: os.stat_result, cible: _Lu | None
    ) -> ResultatDu:
        """`du` de la cible examinee en `etat` ; `descripteur` et `cible` : la cible
        ouverte et son `_Lu` si c'est un repertoire, `None` sinon. Le descripteur reste
        a l'appelant. Le `finally` ferme la pile comme celui de `_reverifier_sous`, aux
        memes conditions."""
        somme = _Somme()
        somme.ajouter(etat)
        omis = 0
        pile: _Pile = []
        if descripteur is not None and cible is not None:
            noms = self._scandir(descripteur)
            if isinstance(noms, CategorieErreur):
                self._noter(noms)
                omis += 1
            else:
                pile.append((descripteur, noms, 1, False, cible))
        try:
            omis += self._descendre_du(pile, somme, {(etat.st_dev, etat.st_ino)})
            # Repertoires dont la lecture n'est pas allee au bout : arret sur
            # `PARCOURS` ou `ECHEANCE`, le nom en main non examine.
            omis += len(pile)
        finally:
            while pile:
                self._depiler(pile)
        return ResultatDu(
            taille_apparente=somme.taille_apparente,
            taille_disque=somme.taille_disque,
            repertoires=somme.repertoires,
            fichiers=somme.fichiers,
            liens=somme.liens,
            autres=somme.autres,
            doublons=somme.doublons,
            montages=somme.montages,
            omis=omis,
            causes=frozenset(self.causes),
            erreurs=self._erreurs(),
        )

    def _descendre_du(
        self, pile: _Pile, somme: _Somme, connus: set[tuple[int, int]]
    ) -> int:
        """Parcours en profondeur de `pile` ; rend les entrees et repertoires omis en
        chemin, hors ceux qui restent dans `pile` a l'arret.

        `connus` : (`st_dev`, `st_ino`) des entrees deja examinees ; il ne grandit que
        d'une cle par nom examine, donc au plus de `Bornes.parcours`.
        """
        omis = 0
        vus = 0
        while pile:
            courant, noms, profondeur, _, lu = pile[-1]
            element = _suivant(noms)
            if element is None:
                self._depiler(pile)
                continue
            if isinstance(element, CategorieErreur):
                self._noter(element)
                omis += 1
                self._depiler(pile)
                continue
            # Un nom en main : le repertoire courant n'est pas epuise, il reste dans
            # `pile` et compte omis si l'on s'arrete ici.
            if self._echu():
                return omis
            if vus >= self.bornes.parcours:
                self.causes.add(CauseTroncature.PARCOURS)
                return omis
            vus += 1
            nom = os.fsencode(element.name)
            etat = self._examiner(courant, nom)
            if isinstance(etat, CategorieErreur):
                self._noter(etat)
                omis += 1
                continue
            repertoire = stat.S_ISDIR(etat.st_mode)
            # Tout inode examine, pas seulement ceux a plusieurs liens : un lien dur
            # cree pendant la lecture vers un fichier deja compte a `st_nlink` 1
            # (son second nom examine plus tard) le doublait sans aucune cause
            # (mesure H2, registre I-1 r12).
            cle = (etat.st_dev, etat.st_ino)
            if cle in connus:
                somme.doublons += 1
                continue
            connus.add(cle)
            if repertoire and etat.st_dev != self.peripherique:
                somme.montages += 1
                continue
            somme.ajouter(etat)
            if not repertoire:
                continue
            if profondeur >= self.bornes.profondeur:
                self.causes.add(CauseTroncature.PROFONDEUR)
                omis += 1
                continue
            enfant = self._ouvrir(courant, nom, etat)
            if isinstance(enfant, CategorieErreur):
                self._noter(enfant)
                omis += 1
                continue
            noms_enfant = self._scandir(enfant)
            if isinstance(noms_enfant, CategorieErreur):
                self._fermer(enfant)
                self._noter(noms_enfant)
                omis += 1
                continue
            sous = _Lu(nom, _signature(etat))
            lu.sous.append(sous)
            pile.append((enfant, noms_enfant, profondeur + 1, True, sous))
        return omis

    def _depiler(self, pile: _Pile) -> None:
        descripteur, noms, _, possede, _ = pile.pop()
        try:
            noms.close()
        finally:
            if possede:
                self._fermer(descripteur)


def _ouvrir_racine(
    descripteurs: _Descripteurs, descripteur: object
) -> tuple[int, os.stat_result]:
    """Rouvre la racine fournie par `.` : un descripteur a nous, enregistre dans
    `descripteurs`, que l'appelant garde le sien. Leve `RESSOURCE_EPUISEE` si le
    processus manque de descripteurs ou de memoire, `RACINE_INUTILISABLE` pour toute
    autre raison (pas un descripteur, pas un repertoire, EBADF compris : c'est le
    descripteur de l'appelant)."""
    # Un entier negatif n'est pas un descripteur : `AT_FDCWD` (-100 sous Linux,
    # fcntl.h) designerait le repertoire courant. Au-dela d'un `int` C non plus :
    # `os.open` leverait `OverflowError` (mesure le 2026-12-01 : 2**31 et au-dela ;
    # 2**31 - 1 rend EBADF).
    if type(descripteur) is not int or not 0 <= descripteur <= _DESCRIPTEUR_MAX:
        raise RequeteRefusee(Refus.RACINE_INUTILISABLE)
    propre = descripteurs.ouvrir(b".", descripteur)
    if isinstance(propre, CategorieErreur):
        echec = propre
    else:
        try:
            return propre, os.fstat(propre)
        except OSError as erreur:
            echec = _classer(erreur)
        descripteurs.fermer(propre)
    if descripteurs.invalide:
        raise RequeteRefusee(Refus.ERREUR_INTERNE)
    if echec is CategorieErreur.RESSOURCE:
        raise RequeteRefusee(Refus.RESSOURCE_EPUISEE)
    raise RequeteRefusee(Refus.RACINE_INUTILISABLE)


def executer(
    requete: Requete,
    racines: Mapping[str, int],
    *,
    bornes: Bornes = BORNES,
    horloge: Callable[[], float] = time.monotonic,
) -> Resultat:
    """Execute une requete A0 sous la racine que `racines` associe a son identifiant.

    `racines` : identifiant -> descripteur d'un repertoire de confiance, ni ferme ni
    deplace ici. Leve `RequeteRefusee`, et rien d'autre qu'un `TypeError` d'appel :
    `Refus` d'execution, ou `REFUS_FATAL` si l'execution elle-meme a echoue. Une
    erreur sur une entree sous la cible ne refuse pas, elle se compte dans `erreurs`
    (cause `ERREUR`). L'echeance est `horloge()` + `bornes.duree`, lue une fois au
    debut.

    Une exception levee par un gestionnaire de signal (`KeyboardInterrupt`) sort
    telle quelle, apres la fermeture de tous les descripteurs enregistres, aucun
    deux fois ; au plus un descripteur par interruption peut fuir, s'il est
    surpris hors du registre. Fenetres et limites (`MemoryError`, fil, traceur) et
    contrat du point d'entree : `_Descripteurs`.
    """
    if not isinstance(requete, Requete) or not isinstance(bornes, Bornes):
        raise TypeError("requete et bornes attendues")
    if requete.racine not in racines:
        raise RequeteRefusee(Refus.RACINE_INCONNUE)
    fourni = racines[requete.racine]
    descripteurs = _Descripteurs()
    try:
        racine, etat_racine = _ouvrir_racine(descripteurs, fourni)
        parcours = _Parcours(etat_racine.st_dev, bornes, horloge, descripteurs)
        resultat = parcours.executer(racine, etat_racine, requete)
        descripteurs.fermer(racine)
    finally:
        # Premiere instruction, un seul appel C : voir `_Descripteurs`. Sur la voie
        # d'exception, `PUSH_EXC_INFO` et trois chargements le precedent, aucun
        # point de controle (lu : `dis`, Python 3.14.10). Vide si tout a ete ferme
        # en chemin.
        deque(descripteurs.vidage, 0)
    # Hors du `finally` : n'atteint ce point que sans exception en vol.
    if descripteurs.invalide:
        raise RequeteRefusee(Refus.ERREUR_INTERNE)
    return resultat
