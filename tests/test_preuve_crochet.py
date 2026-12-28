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
    Comptes,
    ComptesReprise,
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
    # Motif par defaut non systemique : un refus `journal_indisponible` classe la
    # preuve PREUVE_CROCHET a lui seul (SL4b2b), il se pose explicitement.
    base = {"verdict": Verdict.REFUSE, "motif": Motif.HORS_BOITE}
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
    # Read d'un autre chemin refuse, puis Read permis ; StructuredOutput annule, puis
    # reessaye et permis. (Un refus du Read de l'empreinte attendue n'est plus un
    # reessai admis : PREUVE_CROCHET, banc k1 plus bas.)
    exiger(
        [
            refus(
                tool_use_id="toolu_r0",
                motif=Motif.HORS_BOITE,
                empreinte_entree=empreinte({"file_path": AUTRE_DOCUMENT}),
            ),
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


def test_preuve_un_refus_du_read_attendu_suivi_d_un_permis_n_est_pas_un_reessai():
    # Meme exact tool_input refuse puis permis : panne transitoire du crochet, pas un
    # reessai du modele (contrat correctif passe 1 SL4b2b, C2).
    refuse(
        [
            refus(tool_use_id="toolu_r0", motif=Motif.HORS_BOITE),
            lecture(tool_use_id="toolu_r1"),
            sortie(),
        ],
        Code.PREUVE_CROCHET,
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


# --- Regle 2 : PREUVE_PRINCIPAL ---------------------------------------------------


@pytest.mark.parametrize("principal", ["sophia", ABSENT, None])
def test_preuve_une_ligne_de_la_session_d_un_autre_principal_est_principal(principal):
    # V2 : la regle 2 ne porte que sur les `PreToolUse` ; l'intruse en est un.
    if principal is None:
        intruse = Entree(
            **{**vars(ligne(outil="Agent", tool_use_id="toolu_x")), "principal": None}
        )  # ligne v1
    elif principal == ABSENT:
        intruse = forcer(lecture(tool_use_id="toolu_x"), principal=ABSENT)
    else:
        intruse = ligne(principal=principal, outil="Agent", tool_use_id="toolu_x")
    refuse([lecture(), sortie(), intruse], Code.PREUVE_PRINCIPAL)


@pytest.mark.parametrize("appelant", ["redacteur", ABSENT, "h:" + "1" * 64])
def test_preuve_une_ligne_de_la_session_hors_fil_principal_est_principal(appelant):
    # V2 : un sous-agent est pris par ses `PreToolUse`, quel qu'en soit le verdict.
    intruse = ligne(appelant=appelant, tool_use_id="toolu_x")
    refuse([lecture(), sortie(), intruse], Code.PREUVE_PRINCIPAL)
    refuse(
        [lecture(), sortie(), refus(appelant=appelant, tool_use_id="toolu_x")],
        Code.PREUVE_PRINCIPAL,
    )


@pytest.mark.parametrize("appelant", ["redacteur", "h:" + "1" * 64])
def test_preuve_un_sous_agent_reste_principal_parmi_des_lignes_apres_coup(appelant):
    # Ses lignes apres coup ignorees n'effacent pas son `PreToolUse`.
    lignes = [
        lecture(),
        apres(tool_use_id="toolu_read_1", appelant=ABSENT),
        sortie(),
        apres(appelant=appelant, tool_use_id="toolu_x"),
        ligne(appelant=appelant, outil="Bash", tool_use_id="toolu_x"),
    ]
    refuse(lignes, Code.PREUVE_PRINCIPAL)


# M-b : session, principal, appelant et mode d'une ligne conforme.
ATTRIBUTION_MB = {
    Evenement.OUVERTURE: (ABSENT, "sophia", ABSENT, "sans_memoire"),
    Evenement.DEMANDE_MEMOIRE: (
        "5e55a01c-0000-4000-8000-000000000001",
        "sophia",
        APPELANT_PRINCIPAL,
        "confidentiel",
    ),
}


def _hors_avant_outil(evenement, **champs):
    """Ligne de la session qui n'est pas un `PreToolUse`, aux identifiants propres."""
    champs.setdefault("tool_use_id", "toolu_autre")
    if evenement in (Evenement.APRES_OUTIL, Evenement.ECHEC_OUTIL):
        return apres(evenement=evenement, **champs)
    if evenement in (
        Evenement.DEBUT_SESSION,
        Evenement.DEBUT_MEMOIRE,
        Evenement.DEBUT_REPRISE,
    ):
        # SL5b C1 : constat sans objet, l'empreinte du texte injecte, ni outil ni
        # identifiant d'appel (comme le crochet l'ecrit).
        # SL5b1 K2 : son principal est celui de Sophia (la grammaire refuse tout autre).
        # V0-3e1 : `debut_memoire` a la forme de `debut_session` (registre sophia-v0-3).
        champs["tool_use_id"] = ABSENT
        champs.setdefault("principal", "sophia")
        if evenement is Evenement.DEBUT_MEMOIRE:
            # Correctifs de relecture V0-3e1 (N2/K1) : un succes porte ses comptes.
            champs.setdefault("comptes", Comptes(1, 0, 0, 0))
        if evenement is Evenement.DEBUT_REPRISE:
            # M-a (registre sophia-memoire-auto, B5) : ses propres comptes.
            champs.setdefault("comptes", ComptesReprise(1, 0, 0, 0, 0))
        return apres(
            evenement=evenement,
            outil=ABSENT,
            empreinte_entree=empreinte("texte injecte"),
            **champs,
        )
    if evenement is Evenement.ARRET_EN_ERREUR:
        # V0-2c2 (S2, S3) : constat sans objet, un type d'erreur, ni outil, ni
        # identifiant d'appel, ni empreinte (comme le crochet l'ecrit). Les deux
        # profils le portent : le principal n'y est pas contraint.
        champs["tool_use_id"] = ABSENT
        champs.setdefault("erreur", "overloaded")
        return apres(
            evenement=evenement,
            outil=ABSENT,
            empreinte_entree=ABSENT,
            **champs,
        )
    if evenement is Evenement.OUBLI:
        # V0-3f2 : la ligne de `sophia-oublier`, de la session meme de la preuve :
        # constat sans objet, la session seule, tout le reste « - » (principal et
        # appelant compris : la personne n'est ni un agent ni un fil).
        champs["tool_use_id"] = ABSENT
        champs.setdefault("principal", ABSENT)
        champs.setdefault("appelant", ABSENT)
        return apres(
            evenement=evenement,
            outil=ABSENT,
            mode=ABSENT,
            empreinte_entree=ABSENT,
            **champs,
        )
    if evenement in ATTRIBUTION_MB:
        # M-b (registre sophia-memoire-auto, contrat §1) : constat sans objet, un `mode`
        # de sa liste, tout le reste « - ». Sa session (aucune, ou un UUID complet) ne
        # peut pas etre celle de ces bancs : elle y est forcee apres la grammaire, pour
        # que la ligne soit ignoree pour son evenement, pas pour sa session.
        session, principal, appelant, mode = ATTRIBUTION_MB[evenement]
        champs["tool_use_id"] = ABSENT
        champs.setdefault("principal", principal)
        champs.setdefault("appelant", appelant)
        conforme = apres(
            evenement=evenement,
            session=session,
            outil=ABSENT,
            mode=mode,
            empreinte_entree=ABSENT,
            **champs,
        )
        return forcer(conforme, session=SESSION)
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
    if evenement in (
        Evenement.DEBUT_SESSION,
        Evenement.DEBUT_MEMOIRE,
        Evenement.DEBUT_REPRISE,
    ) and champs.get("principal", "sophia") != ("sophia"):
        # K2 : le cas « principal faux » n'est plus constructible pour cet
        # evenement : c'est un refus a la construction, pas une ligne ignoree.
        # V0-3e1, M-a : `debut_memoire` et `debut_reprise` suivent la meme regle.
        with pytest.raises(ValueError):
            _hors_avant_outil(evenement, **champs)
        return
    if evenement is Evenement.ARRET_EN_ERREUR and champs.get("principal", "") is None:
        # V0-2c2 : une ligne v1 (sans principal) ne porte pas de type d'erreur, donc
        # pas d'arret en erreur : refus a la construction, pas une ligne ignoree.
        with pytest.raises(ValueError):
            _hors_avant_outil(evenement, **champs)
        return
    if evenement is Evenement.OUBLI and (
        champs.get("principal", ABSENT) != ABSENT
        or champs.get("appelant", ABSENT) != ABSENT
    ):
        # V0-3f2 : une ligne `oubli` n'a ni principal ni appelant ; toute autre
        # valeur est un refus a la construction, pas une ligne ignoree.
        with pytest.raises(ValueError):
            _hors_avant_outil(evenement, **champs)
        return
    if evenement in ATTRIBUTION_MB:
        _, principal, appelant, _ = ATTRIBUTION_MB[evenement]
        if (
            champs.get("principal", principal) != principal
            or champs.get("appelant", appelant) != appelant
        ):
            # M-b : principal et appelant fixes par le contrat ; toute autre valeur est
            # un refus a la construction, pas une ligne ignoree.
            with pytest.raises(ValueError):
                _hors_avant_outil(evenement, **champs)
            return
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


# --- V0-2c2 : une ligne `arret_en_erreur` ne prouve rien (registre V0-2c, S5) ------


def _arret(**champs):
    return _hors_avant_outil(Evenement.ARRET_EN_ERREUR, **champs)


@pytest.mark.parametrize("principal", ["lecteur", "sophia"])
def test_c2_des_arrets_en_erreur_seuls_ne_valent_jamais_preuve(principal):
    # Au principal du Lecteur en fil principal, de la session : toujours absente.
    arrets = [
        _arret(principal=principal, erreur=erreur)
        for erreur in ("rate_limit", "server_error", "hors_liste")
    ]
    refuse(arrets, Code.PREUVE_ABSENTE)
    # Meme posee comme si elle portait les identifiants d'une preuve : ignoree.
    forgees = [
        forcer(
            _arret(principal=principal),
            outil="Read",
            tool_use_id="toolu_read_1",
            empreinte_entree=empreinte({"file_path": DOCUMENT}),
            verdict=Verdict.PERMIS,
        ),
        forcer(
            _arret(principal=principal),
            outil="StructuredOutput",
            tool_use_id="toolu_so_1",
            verdict=Verdict.PERMIS,
        ),
    ]
    refuse(forgees, Code.PREUVE_ABSENTE)


@pytest.mark.parametrize(
    "champs",
    [
        {"principal": "sophia"},
        {"appelant": ABSENT},
        {"appelant": "redacteur"},
        {"appelant": "h:" + "2" * 64},
        {"principal": "sophia", "appelant": "redacteur"},
    ],
    ids=["sophia", "appelant-absent", "sous-agent", "appelant-borne", "deux"],
)
def test_c2_un_arret_en_erreur_hors_fil_principal_ne_declenche_pas_preuve_principal(
    champs,
):
    # Une regle 2 qui compterait l'arret refuserait PREUVE_PRINCIPAL : il est ignore.
    for erreur in ("rate_limit", "hors_liste"):
        intruse = _arret(erreur=erreur, **champs)
        exiger([intruse, lecture(), intruse, sortie(), intruse])


def test_c2_un_arret_en_erreur_en_entree_invalide_ne_prouve_rien():
    invalide = _arret(
        motif=Motif.ENTREE_INVALIDE,
        erreur=ABSENT,
        session=ABSENT,
        appelant=ABSENT,
        mode=ABSENT,
    )
    refuse([invalide], Code.PREUVE_ABSENTE)
    exiger([invalide, lecture(), sortie()])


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
# Defense : un permis annule par un refus au meme id ne compte pas. Le refus est
# pose sur une AUTRE empreinte que l'attendue : sur l'attendue, il est PREUVE_CROCHET
# avant toute annulation (C2). Ces couples ne sont pas ecrits par le crochet
# aujourd'hui : ces bancs gardent une defense, pas un comportement observe.
AUTRE_EMPREINTE = empreinte({"file_path": AUTRE_DOCUMENT})


@pytest.mark.parametrize("refus_d_abord", [False, True], ids=["apres", "avant"])
def test_preuve_defense_couple_non_ecrit_par_le_crochet_read_permis_puis_refuse_ne_compte_pas(
    refus_d_abord,
):
    annule = refus(empreinte_entree=AUTRE_EMPREINTE)
    lignes = [lecture(), annule, sortie()]
    if refus_d_abord:
        lignes = [annule, lecture(), sortie()]
    refuse(lignes, Code.PREUVE_LECTURE)


def test_preuve_defense_couple_non_ecrit_par_le_crochet_structured_output_refuse_ne_compte_pas():
    annule = refus(
        outil="StructuredOutput", classe=ClasseAction.SORTIE, tool_use_id="toolu_so_1"
    )
    refuse([lecture(), sortie(), annule], Code.PREUVE_SORTIE)


def test_preuve_un_refus_au_meme_id_dans_une_autre_session_n_annule_pas():
    exiger([lecture(), sortie(), refus(session=AUTRE_SESSION)])


def test_preuve_un_refus_d_un_autre_id_n_annule_pas():
    exiger(
        [
            lecture(),
            refus(tool_use_id="toolu_autre", empreinte_entree=AUTRE_EMPREINTE),
            sortie(),
        ]
    )


def test_preuve_un_permis_sans_identifiant_ne_compte_pas():
    refuse([lecture(tool_use_id=ABSENT), sortie()], Code.PREUVE_LECTURE)
    refuse([lecture(), sortie(tool_use_id=ABSENT)], Code.PREUVE_SORTIE)


def test_preuve_un_refus_sans_identifiant_n_annule_pas_les_permis_identifies():
    exiger(
        [
            lecture(),
            sortie(),
            refus(tool_use_id=ABSENT, empreinte_entree=AUTRE_EMPREINTE),
        ]
    )


def test_preuve_les_identifiants_bornes_s_apparient():
    long = "toolu_" + "x" * 100  # hors IDENTIFIANT : borne en h:<sha256>
    borne = borner(long, IDENTIFIANT)
    assert borne.startswith("h:")
    assert borner(long, IDENTIFIANT) == borne
    exiger([lecture(tool_use_id=borne), sortie()])
    refuse(
        [
            lecture(tool_use_id=borne),
            refus(tool_use_id=borne, empreinte_entree=AUTRE_EMPREINTE),
            sortie(),
        ],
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
        # Sur l'empreinte attendue, un Read refuse est PREUVE_CROCHET (C2) : banc k1.
        {
            "verdict": Verdict.REFUSE,
            "motif": Motif.DOCUMENT_INVALIDE,
            "empreinte_entree": AUTRE_EMPREINTE,
        },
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
        ([lecture(), sortie(), ligne(principal="sophia")], Code.PREUVE_PRINCIPAL),
    ):
        erreur = refuse(lignes, code)
        assert str(erreur) == str(code)
        assert erreur.args == (code,)
        for texte in (str(erreur), repr(erreur)):
            assert SESSION not in texte
            assert NOM not in texte
            assert "boite_entree" not in texte
        assert erreur.__cause__ is None


# --- SL4b2b (R) : PREUVE_CROCHET, PREUVE_AUTRE_DOCUMENT, PREUVE_PRINCIPAL ---------------


def autre_document(**champs):
    base = {
        "motif": Motif.AUTRE_DOCUMENT,
        "empreinte_entree": empreinte({"file_path": AUTRE_DOCUMENT}),
        "tool_use_id": "toolu_b1",
    }
    base.update(champs)
    return refus(**base)


def sur_le_document(**champs):
    """Refus `autre_document` sur l'empreinte du document attendu lui-meme."""
    return autre_document(empreinte_entree=empreinte({"file_path": DOCUMENT}), **champs)


def test_sl4b2b_b1_un_refus_autre_document_d_une_autre_empreinte_est_autre_document():
    refuse([lecture(), sortie(), autre_document()], Code.PREUVE_AUTRE_DOCUMENT)


def test_sl4b2b_b1_le_refus_precede_le_controle_du_read():
    refuse([sortie(), autre_document()], Code.PREUVE_AUTRE_DOCUMENT)
    refuse([autre_document()], Code.PREUVE_AUTRE_DOCUMENT)


@pytest.mark.parametrize("avec_permis", [True, False], ids=["avec", "sans"])
def test_sl4b2b_un_refus_autre_document_sur_l_empreinte_attendue_est_crochet(
    avec_permis,
):
    lignes = [sortie(), sur_le_document()]
    if avec_permis:
        lignes.append(lecture())
    refuse(lignes, Code.PREUVE_CROCHET)


def test_sl4b2b_un_refus_journal_indisponible_au_meme_id_qu_un_read_permis_est_crochet():
    refuse(
        [
            lecture(),
            sortie(),
            refus(motif=Motif.JOURNAL_INDISPONIBLE, tool_use_id="toolu_read_1"),
        ],
        Code.PREUVE_CROCHET,
    )


def test_sl4b2b_un_refus_journal_indisponible_sans_lien_avec_un_read_permis_est_crochet():
    # Lecture large (decision de l'orchestrateur) : tout refus `journal_indisponible`
    # de la session refuse, meme quand les permis suffiraient, meme sans identifiant.
    permis = [lecture(), sortie()]
    for extra in (
        refus(motif=Motif.JOURNAL_INDISPONIBLE, tool_use_id="toolu_autre"),
        refus(motif=Motif.JOURNAL_INDISPONIBLE, tool_use_id=ABSENT),
        refus(
            motif=Motif.JOURNAL_INDISPONIBLE,
            outil="Bash",
            classe=ClasseAction.LECTURE,
            tool_use_id="toolu_b",
        ),
    ):
        refuse([*permis, extra], Code.PREUVE_CROCHET)
        refuse([extra, *permis], Code.PREUVE_CROCHET)


def test_sl4b2b_un_refus_journal_indisponible_d_une_autre_session_est_ignore():
    exiger(
        [
            lecture(),
            sortie(),
            refus(motif=Motif.JOURNAL_INDISPONIBLE, session=AUTRE_SESSION),
        ]
    )


def test_sl4b2b_un_refus_autre_document_d_une_autre_session_est_ignore():
    exiger([lecture(), sortie(), autre_document(session=AUTRE_SESSION)])
    exiger([lecture(), sortie(), sur_le_document(session=AUTRE_SESSION)])


@pytest.mark.parametrize("appelant", ["redacteur", ABSENT, "h:" + "1" * 64])
@pytest.mark.parametrize("variante", ["permis", "refus"])
def test_sl4b2b_un_autre_principal_ou_un_sous_agent_est_principal(appelant, variante):
    intruse = (
        ligne(appelant=appelant, tool_use_id="toolu_x")
        if variante == "permis"
        else refus(appelant=appelant, tool_use_id="toolu_x")
    )
    refuse([lecture(), sortie(), intruse], Code.PREUVE_PRINCIPAL)


def test_sl4b2b_l_ordre_est_principal_puis_crochet_puis_autre_document():
    etranger = ligne(principal="sophia", outil="Agent", tool_use_id="toolu_x")
    crochet = refus(motif=Motif.JOURNAL_INDISPONIBLE, tool_use_id="toolu_j")
    b1 = autre_document()
    base = [lecture(), sortie()]
    refuse([*base, etranger, b1], Code.PREUVE_PRINCIPAL)
    refuse([*base, etranger, crochet], Code.PREUVE_PRINCIPAL)
    refuse([*base, crochet, b1], Code.PREUVE_CROCHET)
    refuse([*base, b1, crochet], Code.PREUVE_CROCHET)
    refuse([*base, sur_le_document(tool_use_id="toolu_c"), b1], Code.PREUVE_CROCHET)


@pytest.mark.parametrize(
    "motif",
    [Motif.HORS_BOITE, Motif.OPERATION_INCONNUE, Motif.ENTREE_INVALIDE],
    ids=str,
)
def test_sl4b2b_b1_strict_refus_sur_une_empreinte_etrangere_avec_bons_permis_est_accepte(
    motif,
):
    # B1 strict (D2) : un refus sur une AUTRE empreinte que l'attendue ne regarde pas
    # le document traite ; hors motifs systemiques, la preuve est acceptee.
    exiger(
        [
            lecture(),
            sortie(),
            refus(
                motif=motif,
                empreinte_entree=empreinte({"file_path": AUTRE_DOCUMENT}),
                tool_use_id="toolu_y",
            ),
        ]
    )


@pytest.mark.parametrize("motif", list(Motif), ids=str)
@pytest.mark.parametrize("meme_id", [True, False], ids=["meme_id", "id_distinct"])
def test_sl4b2b_k1_tout_refus_du_read_attendu_est_preuve_crochet(motif, meme_id):
    # Liste blanche videe (C2) : aucun motif n'est imputable au document, ni avec un
    # permis du meme id (qu'il annulerait), ni avec un id distinct.
    identifiant = "toolu_read_1" if meme_id else "toolu_autre"
    erreur = refuse(
        [lecture(), sortie(), refus(motif=motif, tool_use_id=identifiant)],
        Code.PREUVE_CROCHET,
    )
    assert erreur.code is not Code.PREUVE_AUTRE_DOCUMENT


@pytest.mark.parametrize(
    "motif", [m for m in Motif if m is not Motif.JOURNAL_INDISPONIBLE], ids=str
)
def test_sl4b2b_k1_un_autre_outil_que_read_sur_l_entree_identique_n_est_pas_crochet(
    motif,
):
    # La restriction a Read est neuve : meme `tool_input`, autre outil, refuse.
    intrus = refus(motif=motif, outil="Glob", tool_use_id="toolu_g")
    try:
        exiger([lecture(), sortie(), intrus])
    except lc.LectureRefusee as erreur:
        assert erreur.code is not Code.PREUVE_CROCHET
        assert erreur.code is Code.PREUVE_AUTRE_DOCUMENT
        assert motif is Motif.AUTRE_DOCUMENT


def test_sl4b2b_k1_un_refus_hors_boite_d_un_autre_outil_est_accepte():
    exiger([lecture(), sortie(), refus(outil="Glob", tool_use_id="toolu_g")])


# --- V0-3f2 : une ligne `oubli` relue dans la fenetre ne casse pas la preuve --------


def _relues(tmp_path, journal_prive, entrees):
    """Ecrit `entrees` au vrai journal (append-only injecte), puis les relit par la
    fenetre de `relire_depuis`, comme le Lecteur."""
    from sophia.journal import FS_APPEND_FL, ecrire, relire_depuis, reperer

    rep = tmp_path / "journal"
    rep.mkdir(mode=0o700)
    journal_prive(rep)

    def attributs(descripteur):
        return FS_APPEND_FL

    repere = reperer(rep, lire_attributs=attributs)
    for entree in entrees:
        ecrire(rep, entree, lire_attributs=attributs)
    return relire_depuis(rep, repere, maximum=2**20, lire_attributs=attributs)


def test_f2_une_ligne_oubli_de_la_session_relue_n_affecte_pas_la_preuve(
    tmp_path, journal_prive
):
    oubli = _hors_avant_outil(Evenement.OUBLI)
    entrees = [oubli, lecture(), oubli, sortie(), oubli]
    relues = _relues(tmp_path, journal_prive, entrees)
    assert tuple(relues) == tuple(entrees)
    assert exiger(relues) is None


def test_f2_des_lignes_oubli_seules_ne_valent_jamais_preuve(tmp_path, journal_prive):
    relues = _relues(tmp_path, journal_prive, [_hors_avant_outil(Evenement.OUBLI)] * 3)
    refuse(relues, Code.PREUVE_ABSENTE)
