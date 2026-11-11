"""Preuve de crochet (D20), partie pure : `exiger_preuve_crochet`.

Bancs tires du contrat SL4b1b2a (registre sophia-sl4b1b2, « Expert-domaine
SL4b1b2a », regles 1 a 5, et « Decisions de l'orchestrateur ») : pour la session de
l'enveloppe, au moins un `PreToolUse` Read permis sur le document attendu (tool_input
exactement `{"file_path": document}`) et au moins un `PreToolUse` StructuredOutput
permis, d'un principal `lecteur` en fil principal ; un permis suivi d'un refus au
meme tool_use_id ne compte pas. Rien n'est lu ni ecrit.

Les lignes sont des `Entree` construites comme le crochet les ecrit
(`crochet_claude_code._entree_journal`). Les champs hors grammaire (valeurs egales
mais d'un autre type que l'enumeration) sont poses par `object.__setattr__` sur une
`Entree` valide : `Entree` les refuse a la construction, la preuve doit les refuser
aussi si une ligne lui parvenait ainsi (enums par `is`).
"""

import builtins
import itertools
import os

import pytest

from sophia import lecteur_claude_code as lc
from sophia.journal import (
    ABSENT,
    APPELANT_PRINCIPAL,
    IDENTIFIANT,
    Constat,
    Entree,
    Evenement,
    MotifInterne,
    SansObjet,
    borner,
    empreinte,
)
from sophia.politique import ClasseAction, Motif, Verdict

Code = lc.CodeLecture
SESSION = "5e55a0-1c"
AUTRE_SESSION = "0dd-77"
NOM = "a" * 64 + ".pdf"
DOCUMENT = f"/srv/sophia/lecteur/boite_entree/{NOM}"
AUTRE_DOCUMENT = f"/srv/sophia/lecteur/boite_entree/{'b' * 64}.pdf"


def ligne(**champs) -> Entree:
    base = {
        "evenement": Evenement.AVANT_OUTIL,
        "session": SESSION,
        "principal": "lecteur",
        "appelant": APPELANT_PRINCIPAL,
        "outil": "Read",
        "classe": ClasseAction.LECTURE,
        "verdict": Verdict.PERMIS,
        "motif": None,
        "mode": "dontAsk",
        "empreinte_entree": empreinte({"file_path": DOCUMENT}),
        "tool_use_id": "toolu_read_1",
    }
    base.update(champs)
    return Entree(**base)


def lecture(**champs) -> Entree:
    return ligne(**champs)


def sortie(**champs) -> Entree:
    base = {
        "outil": "StructuredOutput",
        "classe": ClasseAction.SORTIE,
        "empreinte_entree": empreinte({"champ": "valeur"}),
        "tool_use_id": "toolu_so_1",
    }
    base.update(champs)
    return ligne(**base)


def refus(**champs) -> Entree:
    base = {"verdict": Verdict.REFUSE, "motif": Motif.JOURNAL_INDISPONIBLE}
    base.update(champs)
    return ligne(**base)


def apres(**champs) -> Entree:
    base = {
        "evenement": Evenement.APRES_OUTIL,
        "classe": SansObjet.SANS_OBJET,
        "verdict": Constat.CONSTATE,
        "motif": None,
    }
    base.update(champs)
    return ligne(**base)


def forcer(entree: Entree, **champs) -> Entree:
    """Copie de `entree` dont `champs` sont poses sans passer par la grammaire."""
    copie = object.__new__(Entree)
    for nom in Entree.__dataclass_fields__:
        object.__setattr__(copie, nom, getattr(entree, nom))
    for nom, valeur in champs.items():
        object.__setattr__(copie, nom, valeur)
    return copie


def exiger(entrees, *, session=SESSION, document=DOCUMENT):
    return lc.exiger_preuve_crochet(entrees, session=session, document=document)


def refuse(entrees, code, **kw):
    with pytest.raises(lc.LectureRefusee) as erreur:
        exiger(entrees, **kw)
    assert erreur.value.code is code
    return erreur.value


# --- Chemin nominal --------------------------------------------------------------


def test_preuve_un_read_et_un_structured_output_permis_passent():
    assert exiger([lecture(), sortie()]) is None


def test_preuve_l_ordre_des_lignes_est_indifferent():
    lignes = [
        lecture(),
        sortie(),
        apres(tool_use_id="toolu_read_1"),
        ligne(session=AUTRE_SESSION, principal="sophia"),
    ]
    for ordre in itertools.permutations(lignes):
        exiger(list(ordre))


def test_preuve_accepte_un_iterable_quelconque():
    exiger(entree for entree in (lecture(), sortie()))


def test_preuve_les_reessais_sont_admis():
    # Read refuse, puis permis ; StructuredOutput annule, puis reessaye et permis.
    exiger(
        [
            refus(tool_use_id="toolu_r0", motif=Motif.HORS_BOITE),
            lecture(tool_use_id="toolu_r1"),
            lecture(tool_use_id="toolu_r2"),
            sortie(tool_use_id="toolu_s0"),
            refus(
                outil="StructuredOutput",
                classe=ClasseAction.SORTIE,
                tool_use_id="toolu_s0",
            ),
            sortie(tool_use_id="toolu_s1"),
        ]
    )


def test_preuve_un_read_refuse_d_un_autre_document_ne_fait_pas_echouer():
    exiger(
        [
            refus(
                motif=Motif.HORS_BOITE,
                empreinte_entree=empreinte({"file_path": "/etc/passwd"}),
                tool_use_id="toolu_r9",
            ),
            lecture(),
            sortie(),
        ]
    )


def test_preuve_un_read_permis_d_un_autre_document_ne_fait_pas_echouer():
    # Decision de l'orchestrateur : non refuse en 2a (Inv2).
    exiger(
        [
            lecture(
                empreinte_entree=empreinte({"file_path": AUTRE_DOCUMENT}),
                tool_use_id="toolu_r9",
            ),
            lecture(),
            sortie(),
        ]
    )


def test_preuve_les_lignes_d_autres_sessions_et_principaux_sont_ignorees():
    exiger(
        [
            ligne(session=AUTRE_SESSION, principal="sophia", outil="Agent"),
            ligne(session=AUTRE_SESSION, appelant="redacteur"),
            refus(session=AUTRE_SESSION, tool_use_id="toolu_read_1"),
            refus(session=AUTRE_SESSION, tool_use_id="toolu_so_1"),
            lecture(),
            sortie(),
        ]
    )


def test_preuve_les_lignes_d_erreur_interne_sans_session_sont_ignorees():
    interne = Entree(
        evenement=Evenement.AVANT_OUTIL,
        session=ABSENT,
        principal=ABSENT,
        appelant=ABSENT,
        outil=ABSENT,
        classe=ClasseAction.INCONNUE,
        verdict=Verdict.REFUSE,
        motif=MotifInterne.ERREUR_INTERNE,
        mode=ABSENT,
        empreinte_entree=ABSENT,
        tool_use_id=ABSENT,
    )
    exiger([interne, lecture(), sortie(), interne])


def test_preuve_les_lignes_apres_coup_de_la_session_ne_genent_pas():
    exiger(
        [
            lecture(),
            apres(tool_use_id="toolu_read_1"),
            sortie(),
            apres(
                evenement=Evenement.ECHEC_OUTIL,
                outil="StructuredOutput",
                tool_use_id="toolu_so_1",
            ),
        ]
    )


def test_preuve_le_temps_des_lignes_n_entre_pas_dans_la_decision():
    exiger(
        [
            lecture(t="2099-01-01T00:00:00Z"),
            sortie(t="1970-01-01T00:00:00Z"),
        ]
    )


def test_preuve_ne_lit_ni_n_ecrit_rien(monkeypatch):
    def interdit(*a, **kw):
        raise AssertionError("la preuve pure a touche au systeme de fichiers")

    lignes = [lecture(), sortie()]
    monkeypatch.setattr(os, "open", interdit)
    monkeypatch.setattr(builtins, "open", interdit)
    exiger(lignes)


# --- Regle 1 : PREUVE_ABSENTE ----------------------------------------------------


def test_preuve_aucune_ligne_est_absente():
    refuse([], Code.PREUVE_ABSENTE)


def test_preuve_aucune_ligne_de_la_session_est_absente():
    refuse(
        [lecture(session=AUTRE_SESSION), sortie(session=AUTRE_SESSION)],
        Code.PREUVE_ABSENTE,
    )


@pytest.mark.parametrize(
    "session",
    [ABSENT, "", "h:" + "0" * 64, "ABC", "5e55 a0", "a" * 65, "-5e55"],
    ids=["absent", "vide", "bornee", "majuscules", "espace", "trop-longue", "tiret"],
)
def test_preuve_une_session_hors_grammaire_est_absente(session):
    # Ecart 4 accepte : session hors SESSION -> PREUVE_ABSENTE. Les lignes portent
    # exactement cette session : elles ne doivent pas servir.
    lignes = [forcer(lecture(), session=session), forcer(sortie(), session=session)]
    refuse(lignes, Code.PREUVE_ABSENTE, session=session)


@pytest.mark.parametrize("session", [None, 0, 1, b"5e55a0-1c", ["5e55a0-1c"]])
def test_preuve_une_session_qui_n_est_pas_une_chaine_est_absente(session):
    refuse([lecture(), sortie()], Code.PREUVE_ABSENTE, session=session)


def test_preuve_une_session_prefixe_de_celle_des_lignes_est_absente():
    refuse([lecture(), sortie()], Code.PREUVE_ABSENTE, session=SESSION[:-1])


# --- Regle 2 : PREUVE_JOURNAL ----------------------------------------------------


@pytest.mark.parametrize("principal", ["sophia", ABSENT, None])
def test_preuve_une_ligne_de_la_session_d_un_autre_principal_est_journal(principal):
    # V2 : la regle 2 ne porte que sur les `PreToolUse` ; l'intruse en est un.
    if principal is None:
        intruse = Entree(
            **{**vars(ligne(outil="Agent", tool_use_id="toolu_x")), "principal": None}
        )  # ligne v1
    elif principal == ABSENT:
        intruse = forcer(lecture(tool_use_id="toolu_x"), principal=ABSENT)
    else:
        intruse = ligne(principal=principal, outil="Agent", tool_use_id="toolu_x")
    refuse([lecture(), sortie(), intruse], Code.PREUVE_JOURNAL)


@pytest.mark.parametrize("appelant", ["redacteur", ABSENT, "h:" + "1" * 64])
def test_preuve_une_ligne_de_la_session_hors_fil_principal_est_journal(appelant):
    # V2 : un sous-agent est pris par ses `PreToolUse`, quel qu'en soit le verdict.
    intruse = ligne(appelant=appelant, tool_use_id="toolu_x")
    refuse([lecture(), sortie(), intruse], Code.PREUVE_JOURNAL)
    refuse(
        [lecture(), sortie(), refus(appelant=appelant, tool_use_id="toolu_x")],
        Code.PREUVE_JOURNAL,
    )


@pytest.mark.parametrize("appelant", ["redacteur", "h:" + "1" * 64])
def test_preuve_un_sous_agent_reste_journal_parmi_des_lignes_apres_coup(appelant):
    # Ses lignes apres coup ignorees n'effacent pas son `PreToolUse`.
    lignes = [
        lecture(),
        apres(tool_use_id="toolu_read_1", appelant=ABSENT),
        sortie(),
        apres(appelant=appelant, tool_use_id="toolu_x"),
        ligne(appelant=appelant, outil="Bash", tool_use_id="toolu_x"),
    ]
    refuse(lignes, Code.PREUVE_JOURNAL)


def _hors_avant_outil(evenement, **champs):
    """Ligne de la session qui n'est pas un `PreToolUse`, aux identifiants propres."""
    champs.setdefault("tool_use_id", "toolu_autre")
    if evenement in (Evenement.APRES_OUTIL, Evenement.ECHEC_OUTIL):
        return apres(evenement=evenement, **champs)
    return ligne(
        evenement=evenement,
        classe=SansObjet.SANS_OBJET,
        verdict=Verdict.REFUSE,
        motif=MotifInterne.REGLE_FIXE,
        **champs,
    )


HORS_AVANT_OUTIL = [e for e in Evenement if e is not Evenement.AVANT_OUTIL]


@pytest.mark.parametrize("evenement", HORS_AVANT_OUTIL, ids=str)
@pytest.mark.parametrize(
    "champs",
    [
        {"principal": "sophia"},
        {"principal": None},
        {"appelant": ABSENT},
        {"appelant": "redacteur"},
        {"appelant": "h:" + "1" * 64},
        {"principal": "sophia", "appelant": ABSENT},
    ],
    ids=["sophia", "v1", "appelant-absent", "sous-agent", "appelant-borne", "deux"],
)
def test_preuve_une_ligne_hors_avant_outil_au_principal_faux_est_ignoree(
    evenement, champs
):
    # V2 : un `PostToolUse` sans agent_type s'ecrit a appelant absent (vrai crochet,
    # passe adverse 1/3) ; ces lignes n'entrent pas dans la regle 2.
    intruse = _hors_avant_outil(evenement, **champs)
    exiger([lecture(), intruse, sortie()])
    exiger([intruse, lecture(), sortie(), intruse])


@pytest.mark.parametrize("evenement", HORS_AVANT_OUTIL, ids=str)
def test_preuve_une_ligne_hors_avant_outil_au_principal_absent_force_est_ignoree(
    evenement,
):
    intruse = forcer(_hors_avant_outil(evenement), principal=ABSENT, appelant=ABSENT)
    exiger([lecture(), sortie(), intruse])


def test_preuve_une_session_sans_avant_outil_est_absente():
    # V2, regle 1 : seules les lignes `PreToolUse` de la session comptent.
    refuse(
        [
            apres(tool_use_id="toolu_read_1"),
            apres(
                outil="StructuredOutput",
                tool_use_id="toolu_so_1",
                empreinte_entree=empreinte({"champ": "valeur"}),
            ),
        ],
        Code.PREUVE_ABSENTE,
    )
    refuse(
        [_hors_avant_outil(e) for e in HORS_AVANT_OUTIL] * 2,
        Code.PREUVE_ABSENTE,
    )


def test_preuve_une_session_sans_avant_outil_mais_au_principal_faux_est_absente():
    # Ses lignes apres coup a principal faux ne la font pas passer a la regle 2.
    refuse(
        [
            apres(appelant=ABSENT),
            apres(evenement=Evenement.ECHEC_OUTIL, principal="sophia"),
            lecture(session=AUTRE_SESSION),
            sortie(session=AUTRE_SESSION),
        ],
        Code.PREUVE_ABSENTE,
    )


def test_preuve_une_ligne_intruse_d_une_autre_session_ne_compte_pas():
    exiger([lecture(), sortie(), ligne(session=AUTRE_SESSION, principal="sophia")])


# --- Regle 3 : annulations -------------------------------------------------------


@pytest.mark.parametrize("refus_d_abord", [False, True], ids=["apres", "avant"])
def test_preuve_un_read_permis_puis_refuse_au_meme_id_ne_compte_pas(refus_d_abord):
    lignes = [lecture(), refus(), sortie()]
    if refus_d_abord:
        lignes = [refus(), lecture(), sortie()]
    refuse(lignes, Code.PREUVE_LECTURE)


def test_preuve_un_structured_output_permis_puis_refuse_ne_compte_pas():
    annule = refus(
        outil="StructuredOutput", classe=ClasseAction.SORTIE, tool_use_id="toolu_so_1"
    )
    refuse([lecture(), sortie(), annule], Code.PREUVE_SORTIE)


def test_preuve_un_refus_au_meme_id_dans_une_autre_session_n_annule_pas():
    exiger([lecture(), sortie(), refus(session=AUTRE_SESSION)])


def test_preuve_un_refus_d_un_autre_id_n_annule_pas():
    exiger([lecture(), refus(tool_use_id="toolu_autre"), sortie()])


def test_preuve_un_permis_sans_identifiant_ne_compte_pas():
    refuse([lecture(tool_use_id=ABSENT), sortie()], Code.PREUVE_LECTURE)
    refuse([lecture(), sortie(tool_use_id=ABSENT)], Code.PREUVE_SORTIE)


def test_preuve_un_refus_sans_identifiant_n_annule_pas_les_permis_identifies():
    exiger([lecture(), sortie(), refus(tool_use_id=ABSENT)])


def test_preuve_les_identifiants_bornes_s_apparient():
    long = "toolu_" + "x" * 100  # hors IDENTIFIANT : borne en h:<sha256>
    borne = borner(long, IDENTIFIANT)
    assert borne.startswith("h:")
    assert borner(long, IDENTIFIANT) == borne
    exiger([lecture(tool_use_id=borne), sortie()])
    refuse(
        [lecture(tool_use_id=borne), refus(tool_use_id=borne), sortie()],
        Code.PREUVE_LECTURE,
    )


# --- Regle 4 : PREUVE_LECTURE ----------------------------------------------------


def test_preuve_sans_read_est_lecture():
    refuse([sortie()], Code.PREUVE_LECTURE)


@pytest.mark.parametrize(
    "entree",
    [
        {"file_path": AUTRE_DOCUMENT},
        {"file_path": DOCUMENT, "offset": 0},
        {"file_path": DOCUMENT, "limit": 2000},
        {"file_path": DOCUMENT, "offset": 1, "limit": 10},
        {"file_path": "/" + DOCUMENT},
        {"file_path": DOCUMENT + "/"},
        {"file_path": DOCUMENT.replace("/boite_entree/", "/./boite_entree/")},
        {"file_path": DOCUMENT.replace("/boite_entree/", "//boite_entree/")},
        {"file_path": f"boite_entree/{NOM}"},
        {"file_path": [DOCUMENT]},
        {},
        DOCUMENT,
    ],
    ids=[
        "autre-chemin",
        "offset",
        "limit",
        "offset-limit",
        "double-barre-en-tete",
        "barre-finale",
        "point",
        "double-barre-interne",
        "relatif",
        "liste",
        "vide",
        "chaine-seule",
    ],
)
def test_preuve_un_read_d_un_autre_tool_input_est_lecture(entree):
    refuse([lecture(empreinte_entree=empreinte(entree)), sortie()], Code.PREUVE_LECTURE)


def test_preuve_un_document_attendu_a_double_barre_n_est_pas_normalise():
    # Piege V0-2b1 : `//` en tete est conserve ; un Read du chemin normalise ne le
    # prouve pas.
    attendu = "/" + DOCUMENT
    exiger(
        [lecture(empreinte_entree=empreinte({"file_path": attendu})), sortie()],
        document=attendu,
    )
    refuse([lecture(), sortie()], Code.PREUVE_LECTURE, document=attendu)


def test_preuve_un_read_sans_empreinte_est_lecture():
    refuse([lecture(empreinte_entree=ABSENT), sortie()], Code.PREUVE_LECTURE)


@pytest.mark.parametrize(
    "champs",
    [
        {"verdict": Verdict.REFUSE, "motif": Motif.DOCUMENT_INVALIDE},
        {"verdict": Verdict.A_VALIDER},
        {"classe": ClasseAction.INCONNUE},
        {"classe": ClasseAction.SORTIE},
        {"outil": "read"},
        {"outil": "Glob"},
        {
            "evenement": Evenement.DEMANDE_PERMISSION,
            "verdict": Verdict.REFUSE,
            "motif": Motif.DROIT_ABSENT,
        },
    ],
    ids=[
        "refuse",
        "a-valider",
        "classe-inconnue",
        "classe-sortie",
        "casse",
        "autre-outil",
        "demande-permission",
    ],
)
def test_preuve_un_read_qui_n_est_pas_un_avant_outil_permis_lecture_est_lecture(
    champs,
):
    refuse([lecture(**champs), sortie()], Code.PREUVE_LECTURE)


def test_preuve_un_read_seulement_apres_coup_est_lecture():
    refuse([apres(), sortie()], Code.PREUVE_LECTURE)
    refuse([apres(evenement=Evenement.ECHEC_OUTIL), sortie()], Code.PREUVE_LECTURE)


@pytest.mark.parametrize(
    "champs",
    [
        # Valeurs egales aux membres (StrEnum == str) mais pas les membres : `is`.
        {"evenement": "avant_outil"},
        {"classe": "lecture"},
        {"verdict": "permis"},
        # Pieges `0 == False`, `True == 1` : ni None, ni membre.
        {"motif": 0},
        {"motif": False},
        {"motif": ""},
        {"motif": ABSENT},
        {"motif": Motif.HORS_BOITE},
        {"verdict": True},
        {"verdict": 1},
        {"classe": 0},
        {"evenement": 0},
    ],
    ids=lambda champs: "-".join(f"{k}={v!r}" for k, v in champs.items()),
)
def test_preuve_un_read_aux_champs_d_un_autre_type_est_lecture(champs):
    refuse([forcer(lecture(), **champs), sortie()], Code.PREUVE_LECTURE)


# --- Regle 5 : PREUVE_SORTIE -----------------------------------------------------


def test_preuve_sans_structured_output_est_sortie():
    refuse([lecture()], Code.PREUVE_SORTIE)


@pytest.mark.parametrize(
    "champs",
    [
        {"verdict": Verdict.REFUSE, "motif": Motif.ENTREE_INVALIDE},
        {"verdict": Verdict.A_VALIDER},
        {"classe": ClasseAction.LECTURE},
        {"classe": ClasseAction.INCONNUE},
        {"outil": "structuredoutput"},
        {"outil": "StructuredOutputs"},
    ],
    ids=[
        "refuse",
        "a-valider",
        "classe-lecture",
        "classe-inconnue",
        "casse",
        "autre-outil",
    ],
)
def test_preuve_un_structured_output_non_conforme_est_sortie(champs):
    refuse([lecture(), sortie(**champs)], Code.PREUVE_SORTIE)


def test_preuve_un_structured_output_seulement_apres_coup_est_sortie():
    refuse(
        [lecture(), apres(outil="StructuredOutput", tool_use_id="toolu_so_1")],
        Code.PREUVE_SORTIE,
    )


def test_preuve_un_structured_output_d_une_autre_session_est_sortie():
    refuse([lecture(), sortie(session=AUTRE_SESSION)], Code.PREUVE_SORTIE)


@pytest.mark.parametrize(
    "champs",
    [
        {"evenement": "avant_outil"},
        {"classe": "sortie"},
        {"verdict": "permis"},
        {"verdict": True},
        {"verdict": 1},
        {"classe": 0},
    ],
    ids=lambda champs: "-".join(f"{k}={v!r}" for k, v in champs.items()),
)
def test_preuve_un_structured_output_aux_champs_d_un_autre_type_est_sortie(champs):
    refuse([lecture(), forcer(sortie(), **champs)], Code.PREUVE_SORTIE)


# --- Le refus ne porte que son code ----------------------------------------------


def test_preuve_le_refus_ne_porte_ni_session_ni_document():
    for lignes, code in (
        ([], Code.PREUVE_ABSENTE),
        ([sortie()], Code.PREUVE_LECTURE),
        ([lecture()], Code.PREUVE_SORTIE),
        ([lecture(), sortie(), ligne(principal="sophia")], Code.PREUVE_JOURNAL),
    ):
        erreur = refuse(lignes, code)
        assert str(erreur) == str(code)
        assert erreur.args == (code,)
        for texte in (str(erreur), repr(erreur)):
            assert SESSION not in texte
            assert NOM not in texte
            assert "boite_entree" not in texte
        assert erreur.__cause__ is None
