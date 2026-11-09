"""Validation humaine : refus sans reponse, a echeance ou sur toute valeur douteuse.

Horloge injectee : aucun banc n'attend. Seul `Reponse.ACCEPTEE` (par identite), lue
avant l'echeance, permet ; le paiement n'est jamais soumis.
"""

import enum
import math

import pytest

from sophia.politique import CLASSES_A_VALIDER, ClasseAction, Motif, Verdict
from sophia.validation import (
    DELAI_MAX_S,
    DELAI_MIN_S,
    CanalAbsent,
    Reponse,
    valider,
)

T0 = 1000.0
DELAI = 30.0
REFUS_ADMIS = {Motif.SANS_VALIDATION, Motif.ECHEANCE}


class Horloge:
    """Horloge manuelle : `avancer` la fait progresser depuis le canal."""

    def __init__(self, depart=T0):
        self.maintenant = depart
        self.appels = 0

    def __call__(self):
        self.appels += 1
        return self.maintenant

    def avancer(self, duree):
        self.maintenant += duree


class Espion:
    """Canal qui note chaque demande et rend `reponse`, apres `duree` d'horloge."""

    def __init__(self, reponse, horloge=None, duree=0.0, leve=None):
        self.reponse = reponse
        self.horloge = horloge
        self.duree = duree
        self.leve = leve
        self.demandes = []

    def demander(self, identifiant, classe, echeance):
        self.demandes.append((identifiant, classe, echeance))
        if self.horloge is not None:
            self.horloge.avancer(self.duree)
        if self.leve is not None:
            raise self.leve
        return self.reponse


def _valider(canal, classe=ClasseAction.ENVOI, horloge=None, delai=DELAI):
    return valider(
        "demande-1", classe, canal, delai_s=delai, horloge=horloge or Horloge()
    )


def _refuse(decision, classe=ClasseAction.ENVOI):
    assert decision.verdict is Verdict.REFUSE
    assert decision.classe is classe
    assert decision.motif in REFUS_ADMIS | {Motif.PAIEMENT_INTERDIT}


@pytest.mark.parametrize("classe", sorted(CLASSES_A_VALIDER))
def test_seule_l_acceptation_avant_echeance_permet(classe):
    horloge = Horloge()
    canal = Espion(Reponse.ACCEPTEE, horloge, duree=DELAI - 0.5)
    d = _valider(canal, classe, horloge)
    assert (d.verdict, d.classe, d.motif) == (Verdict.PERMIS, classe, None)
    assert canal.demandes == [("demande-1", classe, T0 + DELAI)]


def test_l_echeance_transmise_suit_l_horloge_injectee():
    horloge = Horloge(depart=-5.0)
    canal = Espion(Reponse.REFUSEE)
    _valider(canal, horloge=horloge, delai=DELAI_MIN_S)
    assert canal.demandes[0][2] == -5.0 + DELAI_MIN_S


def test_canal_absent_refuse():
    _refuse(_valider(CanalAbsent()))
    assert CanalAbsent().demander("x", ClasseAction.ENVOI, T0) is None


def test_sans_reponse_refuse():
    _refuse(_valider(Espion(None)))


def test_reponse_refusee_refuse():
    _refuse(_valider(Espion(Reponse.REFUSEE)))


@pytest.mark.parametrize("retard", [0.001, 1.0, 1e6])
def test_acceptation_apres_echeance_refusee(retard):
    horloge = Horloge()
    canal = Espion(Reponse.ACCEPTEE, horloge, duree=DELAI + retard)
    d = _valider(canal, horloge=horloge)
    _refuse(d)
    assert d.motif is Motif.ECHEANCE


class FausseReponse(enum.Enum):
    ACCEPTEE = "acceptee"


class ReponseChaine(enum.StrEnum):
    ACCEPTEE = "acceptee"


@pytest.mark.parametrize(
    "reponse",
    [
        "oui",
        "acceptee",
        "ACCEPTEE",
        True,
        1,
        1.0,
        Reponse.ACCEPTEE.value,
        Reponse.ACCEPTEE.name,
        [Reponse.ACCEPTEE],
        (Reponse.ACCEPTEE,),
        {"reponse": Reponse.ACCEPTEE},
        FausseReponse.ACCEPTEE,
        ReponseChaine.ACCEPTEE,
        object(),
    ],
    ids=repr,
)
def test_toute_autre_valeur_refuse(reponse):
    _refuse(_valider(Espion(reponse)))


@pytest.mark.parametrize(
    "exception",
    [RuntimeError("canal"), OSError("reseau"), ValueError("x"), TimeoutError()],
)
def test_exception_du_canal_refuse(exception):
    _refuse(_valider(Espion(Reponse.ACCEPTEE, leve=exception)))


def test_exception_de_l_horloge_refuse():
    def horloge():
        raise RuntimeError("horloge")

    canal = Espion(Reponse.ACCEPTEE)
    _refuse(_valider(canal, horloge=horloge))


def test_horloge_qui_tombe_apres_la_reponse_refuse():
    # La reponse arrive, mais l'instant de lecture ne peut pas etre etabli.
    valeurs = iter([T0])

    def horloge():
        return next(valeurs)

    _refuse(_valider(Espion(Reponse.ACCEPTEE), horloge=horloge))


def test_horloge_non_numerique_refuse():
    _refuse(_valider(Espion(Reponse.ACCEPTEE), horloge=lambda: "maintenant"))


def test_horloge_nan_refuse():
    # NaN rend toute comparaison fausse : « pas apres l'echeance » ne vaut pas
    # « avant l'echeance ».
    _refuse(_valider(Espion(Reponse.ACCEPTEE), horloge=lambda: math.nan))


def test_paiement_refuse_sans_appeler_le_canal():
    canal = Espion(Reponse.ACCEPTEE)
    d = _valider(canal, ClasseAction.PAIEMENT)
    _refuse(d, ClasseAction.PAIEMENT)
    assert canal.demandes == []


@pytest.mark.parametrize(
    "classe",
    [ClasseAction.LECTURE, ClasseAction.DELEGATION, ClasseAction.INCONNUE],
)
def test_classe_hors_validation_refusee_sans_appeler_le_canal(classe):
    canal = Espion(Reponse.ACCEPTEE)
    d = _valider(canal, classe)
    assert d.verdict is Verdict.REFUSE
    assert canal.demandes == []


@pytest.mark.parametrize("delai", [DELAI_MIN_S, 1, 60.5, DELAI_MAX_S, 3600])
def test_delai_aux_bornes_admis(delai):
    canal = Espion(Reponse.ACCEPTEE)
    assert _valider(canal, delai=delai).verdict is Verdict.PERMIS


@pytest.mark.parametrize(
    "delai",
    [0, 0.999, -1, 3600.001, 1e9, math.nan, math.inf, -math.inf],
    ids=repr,
)
def test_delai_hors_bornes_leve(delai):
    canal = Espion(Reponse.ACCEPTEE)
    with pytest.raises(ValueError):
        _valider(canal, delai=delai)
    assert canal.demandes == []


def test_bornes_du_delai():
    assert (DELAI_MIN_S, DELAI_MAX_S) == (1.0, 3600.0)


def test_reponse_n_est_pas_une_chaine():
    # « acceptee » ne doit jamais valoir acceptation par egalite.
    assert Reponse.ACCEPTEE != "acceptee"
    assert not isinstance(Reponse.ACCEPTEE, str)
