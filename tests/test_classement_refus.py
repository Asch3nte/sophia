"""`classer_refus` (SL4b2b, bancs T, T', P) : l'issue de chaque refus du Lecteur.

Les tables attendues sont ecrites a la main d'apres le cadrage (registre
sophia-sl4b2, §3 et §4) : jamais importees de la production. La totalite est
verifiee contre les enumerations : un code ajoute sans ligne ici fait echouer.
"""

import pytest

from sophia import lecteur_claude_code as lc
from sophia.essais import Issue
from sophia.magasin import CodePublication
from sophia.sortie_claude_code import CodeEnveloppe
from sophia.sortie_lecteur import CodeRejet

Code = lc.CodeLecture
S, D, A, F, E = (
    Issue.SYSTEMIQUE,
    Issue.DOCUMENT,
    Issue.ALTERATION,
    Issue.DEJA_FAIT,
    Issue.ECHEANCE,
)

# Codes classes par leur seul code (hors ENVELOPPE et SORTIE, classes par detail).
PAR_CODE = {
    Code.CHEMINS: S,
    Code.CHEMIN_LECTEUR: S,
    Code.VERROU: S,
    # SL4b2e : verrou tenu a l'echeance, occupe ; meme issue que VERROU.
    Code.VERROU_TENU: S,
    Code.CONFIG: S,
    Code.JETON: S,
    Code.JOURNAL: S,
    Code.MANAGED_RENDU: S,
    Code.MANAGED_ABSENT: S,
    Code.MANAGED_ILLISIBLE: S,
    Code.MANAGED_DIFFERENT: S,
    Code.PROFIL: S,
    Code.VERSION: S,
    Code.MOTEUR_NON_LANCE: S,
    Code.ENCODAGE: S,
    Code.SIGCHLD_IGNORE: S,
    Code.MOTEUR_ARRETE: S,
    Code.DOCUMENT_ILLISIBLE: S,
    Code.DOCUMENT_NOM: A,
    Code.DOCUMENT_ABSENT: A,
    Code.DOCUMENT_NON_CONFORME: A,
    Code.ECHEANCE: E,
    Code.STDOUT_DEPASSE: D,
    Code.PREUVE_ABSENTE: S,
    Code.PREUVE_PRINCIPAL: S,
    Code.PREUVE_CROCHET: S,
    Code.PREUVE_AUTRE_DOCUMENT: D,
    Code.PREUVE_LECTURE: D,
    Code.PREUVE_SORTIE: S,
    Code.PREUVE_JOURNAL: S,
    Code.MOTEUR_CODE: S,
    Code.MAGASIN: S,
    Code.SORTIES: S,
    Code.SORTIE_PRESENTE: F,
    Code.PUBLICATION: S,
}

ENVELOPPE = {
    CodeEnveloppe.TAILLE: D,
    CodeEnveloppe.ENCODAGE: S,
    CodeEnveloppe.JSON: S,
    CodeEnveloppe.FORME: S,
    CodeEnveloppe.SOUS_TYPE: S,
    CodeEnveloppe.NOMBRE_INTERDIT: S,
    CodeEnveloppe.SESSION: S,
    CodeEnveloppe.TOURS_EPUISES: D,
    CodeEnveloppe.SORTIE_ABSENTE: D,
}

SORTIE = {
    CodeRejet.ENTREE: S,
    CodeRejet.ENCODAGE: S,
    CodeRejet.JSON: S,
    CodeRejet.CLE_DUPLIQUEE: S,
    CodeRejet.NOMBRE_INTERDIT: S,
    CodeRejet.TYPE: S,
    CodeRejet.CHAMP_MANQUANT: S,
    CodeRejet.CHAMP_INCONNU: S,
    CodeRejet.TAILLE: D,
    CodeRejet.VALEUR: D,
    CodeRejet.LISTE: D,
    CodeRejet.COHERENCE: D,
    CodeRejet.SOURCE: D,
}


def test_la_table_attendue_couvre_chaque_code_de_chaque_enumeration():
    assert set(PAR_CODE) | {Code.ENVELOPPE, Code.SORTIE} == set(Code)
    assert not set(PAR_CODE) & {Code.ENVELOPPE, Code.SORTIE}
    assert set(ENVELOPPE) == set(CodeEnveloppe)
    assert set(SORTIE) == set(CodeRejet)


@pytest.mark.parametrize("code", sorted(PAR_CODE, key=str))
def test_t_chaque_code_a_son_issue(code):
    assert lc.classer_refus(lc.LectureRefusee(code)) is PAR_CODE[code]


@pytest.mark.parametrize("detail", sorted(ENVELOPPE, key=str))
def test_t_chaque_code_d_enveloppe_a_son_issue(detail):
    refus = lc.LectureRefusee(Code.ENVELOPPE, detail)
    assert lc.classer_refus(refus) is ENVELOPPE[detail]


@pytest.mark.parametrize("detail", sorted(SORTIE, key=str))
def test_t_chaque_code_de_rejet_a_son_issue(detail):
    refus = lc.LectureRefusee(Code.SORTIE, detail)
    assert lc.classer_refus(refus) is SORTIE[detail]


@pytest.mark.parametrize("detail", [None, *CodePublication], ids=str)
@pytest.mark.parametrize("code", [Code.SORTIES, Code.SORTIE_PRESENTE, Code.PUBLICATION])
def test_t_les_codes_de_publication_sont_independants_du_detail(code, detail):
    assert lc.classer_refus(lc.LectureRefusee(code, detail)) is PAR_CODE[code]


@pytest.mark.parametrize("code", sorted(PAR_CODE, key=str))
def test_t_le_detail_des_autres_codes_est_ignore(code):
    refus = lc.LectureRefusee(code, CodeEnveloppe.TAILLE)
    assert lc.classer_refus(refus) is PAR_CODE[code]


# --- T' : erreurs de type ---------------------------------------------------------


@pytest.mark.parametrize(
    "detail", [None, CodeRejet.TAILLE, CodePublication.SORTIES, "taille"]
)
def test_t_prime_enveloppe_sans_code_d_enveloppe_leve_type_error(detail):
    with pytest.raises(TypeError):
        lc.classer_refus(lc.LectureRefusee(Code.ENVELOPPE, detail))


@pytest.mark.parametrize(
    "detail", [None, CodeEnveloppe.TAILLE, CodePublication.SORTIES, "taille"]
)
def test_t_prime_sortie_sans_code_de_rejet_leve_type_error(detail):
    with pytest.raises(TypeError):
        lc.classer_refus(lc.LectureRefusee(Code.SORTIE, detail))


@pytest.mark.parametrize(
    "intrus", [None, "enveloppe", Code.ENVELOPPE, ValueError("x"), 1, object()]
)
def test_t_prime_une_non_lecture_refusee_leve_type_error(intrus):
    with pytest.raises(TypeError):
        lc.classer_refus(intrus)


@pytest.mark.parametrize("code", ["document_nom", "echeance", "chemins"])
def test_t_prime_un_code_str_egal_a_une_valeur_leve_type_error(code):
    # Contrat de l'ecart accepte : une `str` n'est pas un `CodeLecture`.
    with pytest.raises(TypeError):
        lc.classer_refus(lc.LectureRefusee(code))


# --- P : propriete des OSError -----------------------------------------------------

# Codes qui naissent d'une OSError (liste du cadrage, DOCUMENT_ABSENT ajoute).
DEPUIS_OSERROR = [
    Code.CHEMINS,
    Code.CONFIG,
    Code.JOURNAL,
    Code.PROFIL,
    Code.VERSION,
    Code.VERROU,
    Code.MANAGED_RENDU,
    Code.MANAGED_ABSENT,
    Code.MANAGED_ILLISIBLE,
    Code.MANAGED_DIFFERENT,
    Code.MOTEUR_NON_LANCE,
    Code.MOTEUR_ARRETE,
    Code.DOCUMENT_ILLISIBLE,
    Code.DOCUMENT_ABSENT,
    Code.PREUVE_JOURNAL,
    Code.MAGASIN,
    Code.SORTIES,
    Code.PUBLICATION,
]


@pytest.mark.parametrize("code", DEPUIS_OSERROR, ids=str)
def test_p_un_code_issu_d_une_oserror_ne_compte_jamais_ni_ne_donne_echeance(code):
    issue = lc.classer_refus(lc.LectureRefusee(code))
    assert issue is not Issue.DOCUMENT
    assert issue is not Issue.ECHEANCE
    assert issue in (Issue.SYSTEMIQUE, Issue.ALTERATION)
