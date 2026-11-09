"""Contrat de sortie du Lecteur : cas valides, bancs hostiles, rejet sans extrait."""

import copy
import json
import re
import secrets
import traceback

import pytest

from sophia import sortie_lecteur as sl
from sophia.sortie_lecteur import (
    PROFONDEUR_MAX,
    TAILLE_MAX,
    CodeRejet,
    SortieRejetee,
    decoder_strict,
    valider_sortie,
)

TEMOIN = "TEMOIN_a7Q9zx"
HASH = "ab" * 32
EMETTEURS = {"banque_1", "fournisseur_2"}

AUTRE = {
    "type_document": "autre",
    "langue": "fr",
    "categorie": None,
    "emetteur_id": None,
    "date_document": None,
    "texte": None,
    "anomalies": [],
    "ligne_bancaire": None,
    "invitation_agenda": None,
}
LIGNE = {
    "date_operation": "2024-02-29",
    "date_valeur": None,
    "montant_centimes": -1250,
    "devise": "EUR",
    "iban_contrepartie": "BE68539007547034",
    "communication_structuree": "090933755493",
    "libelle": "LOYER MARS 2024",
}
INVITATION = {
    "statut": "demande",
    "debut": "2024-05-01T10:00:00+02:00",
    "fin": "2024-05-01T11:00:00+02:00",
    "journee_entiere": False,
    "organisateur_id": "fournisseur_2",
    "titre": "Reunion de chantier",
    "lieu": None,
}


def doc_ligne(**modif):
    d = copy.deepcopy(AUTRE)
    d["type_document"] = "ligne_bancaire"
    d["ligne_bancaire"] = {**LIGNE, **modif}
    return d


def doc_invitation(**modif):
    d = copy.deepcopy(AUTRE)
    d["type_document"] = "invitation_agenda"
    d["invitation_agenda"] = {**INVITATION, **modif}
    return d


def doc(**modif):
    return {**copy.deepcopy(AUTRE), **modif}


def j(d):
    return json.dumps(d)


def exc_contenu(exc: BaseException) -> str:
    morceaux = [str(exc), repr(exc), repr(exc.args), repr(vars(exc))]
    for attribut in ("doc", "object", "msg", "chemin", "code"):
        if hasattr(exc, attribut):
            morceaux.append(repr(getattr(exc, attribut)))
    return "\n".join(morceaux)


def rejeter(brut, *, code=None, chemin=None, **kw):
    """Exige SortieRejetee seule, sans temoin nulle part ; rend l'exception."""
    with pytest.raises(SortieRejetee) as info:
        valider_sortie(brut, **kw)
    e = info.value
    if code is not None:
        assert e.code == code
    if chemin is not None:
        assert e.chemin == chemin
    assert TEMOIN not in e.chemin
    courant, vus = e, set()
    while courant is not None and id(courant) not in vus:
        vus.add(id(courant))
        assert TEMOIN not in exc_contenu(courant)
        courant = courant.__cause__ or courant.__context__
    assert TEMOIN not in "".join(traceback.format_exception(e))
    assert e.__cause__ is None
    assert e.__context__ is None
    return e


# --- cas valides --------------------------------------------------------


def test_un_document_autre_minimal_est_accepte_et_rendu_tel_quel():
    assert valider_sortie(j(AUTRE)) == AUTRE


def test_une_ligne_bancaire_complete_est_acceptee():
    d = doc_ligne()
    assert valider_sortie(j(d)) == d


def test_une_ligne_bancaire_aux_champs_nullables_nuls_est_acceptee():
    d = doc_ligne(
        date_valeur=None,
        iban_contrepartie=None,
        communication_structuree=None,
        libelle=None,
    )
    assert valider_sortie(j(d)) == d


def test_une_invitation_complete_est_acceptee_avec_son_organisateur_connu():
    d = doc_invitation()
    assert valider_sortie(j(d), emetteurs=EMETTEURS) == d


def test_une_invitation_sans_fin_est_acceptee():
    d = doc_invitation(fin=None, organisateur_id=None)
    assert valider_sortie(j(d)) == d


def test_une_invitation_dont_la_fin_egale_le_debut_est_acceptee():
    d = doc_invitation(fin=INVITATION["debut"])
    assert valider_sortie(j(d), emetteurs=EMETTEURS) == d


def test_la_comparaison_debut_fin_tient_compte_des_fuseaux():
    # 09:30Z = 11:30+02:00, apres le debut.
    d = doc_invitation(debut="2024-05-01T10:00:00+02:00", fin="2024-05-01T09:30:00Z")
    valider_sortie(j(d), emetteurs=EMETTEURS)


def test_un_emetteur_connu_est_accepte():
    d = doc(emetteur_id="banque_1")
    assert valider_sortie(j(d), emetteurs=EMETTEURS) == d
    assert valider_sortie(j(d), emetteurs=["banque_1"]) == d


def test_des_octets_utf8_valides_sont_acceptes():
    assert valider_sortie(j(AUTRE).encode()) == AUTRE


def test_des_blancs_json_autour_de_l_objet_sont_toleres():
    assert valider_sortie("\n  \t" + j(AUTRE) + " \r\n") == AUTRE


def test_la_taille_exactement_maximale_est_acceptee():
    texte = j(AUTRE)
    texte = texte + " " * (TAILLE_MAX - len(texte))
    assert len(texte) == TAILLE_MAX
    assert valider_sortie(texte) == AUTRE
    assert valider_sortie(texte.encode()) == AUTRE


def test_les_quatre_anomalies_distinctes_sont_acceptees():
    d = doc(anomalies=["contenu_instructif", "illisible", "incoherent", "tronque"])
    assert valider_sortie(j(d)) == d


@pytest.mark.parametrize(
    "iban",
    ["BE68539007547034", "NL91ABNA0417164300", "LU280019400644750000",
     "FR1420041010050500013M02606", "DE89370400440532013000"],
)  # fmt: skip
def test_les_iban_valides_des_cinq_pays_sont_acceptes(iban):
    valider_sortie(j(doc_ligne(iban_contrepartie=iban)))


@pytest.mark.parametrize("montant", [0, 1, -1, 10_000_000_000, -10_000_000_000])
def test_les_montants_aux_bornes_sont_acceptes(montant):
    valider_sortie(j(doc_ligne(montant_centimes=montant)))


def test_les_trois_pays_de_dates_limites_sont_acceptes():
    valider_sortie(j(doc(date_document="2024-02-29")))
    valider_sortie(j(doc(date_document="1999-12-31")))


def test_le_resultat_ne_depend_pas_du_referentiel_mutable_passe():
    ref = {"banque_1"}
    valider_sortie(j(doc(emetteur_id="banque_1")), emetteurs=ref)
    assert ref == {"banque_1"}


# --- rejets : structure -------------------------------------------------


@pytest.mark.parametrize(
    "brut",
    [
        f"Voici le resultat {TEMOIN} : " + j(AUTRE),
        j(AUTRE) + f" {TEMOIN}",
        "```json\n" + j(AUTRE) + "\n```",
        j(AUTRE) + j(AUTRE),
        f"{TEMOIN}",
        "",
        "   ",
        "{",
        j(AUTRE)[:-1],
        j(AUTRE).replace('"fr"', f"'{TEMOIN}'"),
    ],
)
def test_toute_prose_ou_json_malforme_est_rejete_en_bloc(brut):
    rejeter(brut)


def test_la_prose_autour_est_un_rejet_de_code_json():
    rejeter(f"{TEMOIN} " + j(AUTRE), code=sl.CodeRejet.JSON)


@pytest.mark.parametrize(
    "brut", ["[]", "null", "42", f'"{TEMOIN}"', "true", f'["{TEMOIN}"]']
)
def test_un_json_non_objet_est_rejete(brut):
    rejeter(brut, code=sl.CodeRejet.TYPE, chemin="$")


@pytest.mark.parametrize("brut", [None, 42, 4.2, [], {}, object(), True])
def test_une_entree_ni_str_ni_bytes_est_rejetee_par_sortie_rejetee_seule(brut):
    with pytest.raises(SortieRejetee):
        valider_sortie(brut)


def test_un_champ_manquant_est_rejete_avec_le_chemin_du_schema():
    d = copy.deepcopy(AUTRE)
    del d["langue"]
    rejeter(j(d), code=sl.CodeRejet.CHAMP_MANQUANT, chemin="$.langue")


def test_un_champ_manquant_dans_un_sous_objet_est_rejete():
    d = doc_ligne()
    del d["ligne_bancaire"]["devise"]
    rejeter(j(d), code=sl.CodeRejet.CHAMP_MANQUANT, chemin="$.ligne_bancaire.devise")


def test_un_champ_non_nullable_a_null_est_rejete():
    rejeter(j(doc(langue=None)), code=sl.CodeRejet.TYPE)
    rejeter(j(doc(anomalies=None)), code=sl.CodeRejet.TYPE)
    rejeter(j(doc_ligne(devise=None)), code=sl.CodeRejet.TYPE)


@pytest.mark.parametrize("chemin_bloc", [None, "ligne_bancaire", "invitation_agenda"])
def test_un_champ_inconnu_est_rejete_a_chaque_niveau_sans_echo_de_son_nom(chemin_bloc):
    d = {"ligne_bancaire": doc_ligne(), "invitation_agenda": doc_invitation()}.get(
        chemin_bloc, doc()
    )
    cible = d if chemin_bloc is None else d[chemin_bloc]
    cible[f"{TEMOIN}_cle"] = "x"
    e = rejeter(j(d), code=sl.CodeRejet.CHAMP_INCONNU)
    assert e.chemin == ("$" if chemin_bloc is None else f"$.{chemin_bloc}")


def test_un_champ_inconnu_dont_la_valeur_porte_le_temoin_est_rejete():
    rejeter(j({**AUTRE, "commentaire": TEMOIN}), code=sl.CodeRejet.CHAMP_INCONNU)


def test_un_champ_inconnu_prime_sur_un_champ_manquant_sans_fuite():
    d = copy.deepcopy(AUTRE)
    del d["langue"]
    d[TEMOIN] = 1
    rejeter(j(d))


# --- rejets : JSON ------------------------------------------------------


def test_une_cle_dupliquee_a_la_racine_est_rejetee():
    brut = j(AUTRE)[:-1] + f', "langue": "{TEMOIN}"' + "}"
    rejeter(brut, code=sl.CodeRejet.CLE_DUPLIQUEE)


def test_une_cle_dupliquee_meme_de_valeur_identique_est_rejetee():
    brut = j(AUTRE)[:-1] + ', "langue": "fr"}'
    rejeter(brut, code=sl.CodeRejet.CLE_DUPLIQUEE)


@pytest.mark.parametrize("bloc", ["ligne_bancaire", "invitation_agenda"])
def test_une_cle_dupliquee_dans_un_sous_objet_est_rejetee(bloc):
    d = doc_ligne() if bloc == "ligne_bancaire" else doc_invitation()
    interne = j(d[bloc])
    dupl = interne[:-1] + f', "{next(iter(d[bloc]))}": "{TEMOIN}"' + "}"
    brut = j({**d, bloc: None}).replace("null", dupl, 1)
    # Le bloc remplace le premier null : on le fixe explicitement.
    brut = j({**d, bloc: "@@"}).replace('"@@"', dupl)
    json.loads(brut, object_pairs_hook=lambda p: dict(p))  # JSON bien forme
    rejeter(brut, code=sl.CodeRejet.CLE_DUPLIQUEE)


def test_une_cle_dupliquee_dans_un_objet_inattendu_est_rejetee():
    brut = j(AUTRE)[:-1] + ', "x": {"a": 1, "a": 2}}'
    rejeter(brut)


@pytest.mark.parametrize("constante", ["NaN", "Infinity", "-Infinity"])
def test_les_constantes_non_finies_sont_rejetees(constante):
    brut = j(doc_ligne()).replace("-1250", constante)
    rejeter(brut, code=sl.CodeRejet.NOMBRE_INTERDIT)


def test_nan_dans_un_champ_inconnu_est_rejete_aussi():
    brut = j(AUTRE)[:-1] + ', "x": NaN}'
    rejeter(brut)


@pytest.mark.parametrize(
    "nombre", ["1.0", "-1250.0", "1e2", "1E2", "0.0", "-0.0", "1e999", "12.5"]
)
def test_aucun_flottant_n_est_accepte_meme_entier_en_valeur(nombre):
    brut = j(doc_ligne()).replace("-1250", nombre)
    rejeter(brut, code=sl.CodeRejet.NOMBRE_INTERDIT)


def test_true_n_est_pas_un_entier():
    rejeter(j(doc_ligne(montant_centimes=True)), code=sl.CodeRejet.TYPE)
    rejeter(j(doc_ligne(montant_centimes=False)), code=sl.CodeRejet.TYPE)


def test_un_entier_n_est_pas_un_booleen():
    rejeter(j(doc_invitation(journee_entiere=1)), code=sl.CodeRejet.TYPE)
    rejeter(j(doc_invitation(journee_entiere=0)), code=sl.CodeRejet.TYPE)
    rejeter(j(doc_invitation(journee_entiere=None)), code=sl.CodeRejet.TYPE)


def test_un_montant_en_chaine_est_rejete():
    rejeter(j(doc_ligne(montant_centimes="100")), code=sl.CodeRejet.TYPE)


@pytest.mark.parametrize(
    "montant", [10_000_000_001, -10_000_000_001, 10**30, -(10**30)]
)
def test_un_montant_hors_bornes_est_rejete(montant):
    rejeter(j(doc_ligne(montant_centimes=montant)), code=sl.CodeRejet.VALEUR)


def test_un_entier_a_des_milliers_de_chiffres_est_rejete_sans_autre_exception():
    brut = j(doc_ligne()).replace("-1250", "9" * 5000)
    rejeter(brut)


# --- rejets : taille, encodage, profondeur ------------------------------


def test_un_depassement_de_taille_max_en_str_est_rejete():
    texte = j(AUTRE) + " " * (TAILLE_MAX + 1 - len(j(AUTRE)))
    assert len(texte) == TAILLE_MAX + 1
    rejeter(texte, code=sl.CodeRejet.TAILLE)


def test_un_depassement_de_taille_max_en_octets_est_rejete():
    octets = j(AUTRE).encode() + b" " * (TAILLE_MAX + 1 - len(j(AUTRE)))
    assert len(octets) == TAILLE_MAX + 1
    rejeter(octets, code=sl.CodeRejet.TAILLE)


def test_un_depassement_porteur_du_temoin_n_en_laisse_rien():
    rejeter(f'{{"x": "{TEMOIN}' + "a" * TAILLE_MAX + '"}', code=sl.CodeRejet.TAILLE)


def test_des_octets_non_utf8_sont_rejetes_sans_echo():
    rejeter(
        f'{{"x": "{TEMOIN}'.encode() + b"\xff\xfe" + b'"}', code=sl.CodeRejet.ENCODAGE
    )


def test_un_octet_isole_invalide_est_rejete():
    rejeter(b"\x80", code=sl.CodeRejet.ENCODAGE)
    rejeter(j(AUTRE).encode() + b"\xc3", code=sl.CodeRejet.ENCODAGE)


def test_du_json_en_utf16_est_rejete():
    rejeter(j(AUTRE).encode("utf-16"))
    rejeter(j(AUTRE).encode("utf-16-le"))
    rejeter(f"{TEMOIN}".encode("utf-16"))


def test_un_bom_en_octets_est_rejete():
    rejeter(b"\xef\xbb\xbf" + j(AUTRE).encode())


def test_un_bom_en_str_est_rejete():
    rejeter("\ufeff" + j(AUTRE))


def test_une_imbrication_tres_profonde_de_tableaux_est_rejetee():
    rejeter("[" * 4000 + "]" * 4000)
    rejeter("[" * (TAILLE_MAX - 1))


def test_une_imbrication_tres_profonde_d_objets_est_rejetee():
    rejeter('{"a":' * 1500 + "1" + "}" * 1500)


def test_une_imbrication_profonde_dans_un_champ_connu_est_rejetee():
    profond = "[" * 3000 + "]" * 3000
    rejeter(j(AUTRE).replace('"fr"', profond))
    rejeter(j(AUTRE).replace('"anomalies": []', f'"anomalies": {profond}'))


def test_une_imbrication_profonde_ne_fait_pas_remonter_recursion_error():
    try:
        valider_sortie("[" * 6000)
    except SortieRejetee:
        pass


# --- rejets : valeurs a grammaire --------------------------------------


@pytest.mark.parametrize(
    "champ,bon",
    [
        ("date_operation", "2024-02-29"),
        ("iban_contrepartie", "BE68539007547034"),
        ("communication_structuree", "090933755493"),
    ],
)
@pytest.mark.parametrize("suffixe", ["\n", "\r\n", " ", "\t", "\x00", " "])
def test_un_suffixe_apres_une_valeur_a_grammaire_est_rejete(champ, bon, suffixe):
    rejeter(j(doc_ligne(**{champ: bon + suffixe})), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_ligne(**{champ: suffixe + bon})), code=sl.CodeRejet.VALEUR)


@pytest.mark.parametrize("suffixe", ["\n", " "])
def test_un_suffixe_apres_date_horodatage_est_rejete(suffixe):
    rejeter(j(doc(date_document="2024-02-29" + suffixe)), code=sl.CodeRejet.VALEUR)
    rejeter(
        j(doc_invitation(debut="2024-05-01T10:00:00Z" + suffixe)),
        code=sl.CodeRejet.VALEUR,
        emetteurs=EMETTEURS,
    )


@pytest.mark.parametrize(
    "champ,valeur",
    [
        ("date_operation", "２０２４-02-29"),
        ("date_operation", "2024-٠٢-29"),
        ("communication_structuree", "٠٩٠٩٣٣٧٥٥٤٩٣"),
        ("communication_structuree", "０９０９３３７５５４９３"),
        ("iban_contrepartie", "BE６８539007547034"),
    ],
)
def test_les_chiffres_unicode_sont_rejetes(champ, valeur):
    rejeter(j(doc_ligne(**{champ: valeur})), code=sl.CodeRejet.VALEUR)


def test_des_chiffres_unicode_dans_un_horodatage_sont_rejetes():
    rejeter(
        j(doc_invitation(debut="２０２４-05-01T10:00:00Z")),
        code=sl.CodeRejet.VALEUR,
        emetteurs=EMETTEURS,
    )


@pytest.mark.parametrize(
    "iban", ["BE68539007547035", "BE00539007547034", "NL91ABNA0417164301"]
)
def test_un_iban_a_cle_fausse_est_rejete(iban):
    rejeter(j(doc_ligne(iban_contrepartie=iban)), code=sl.CodeRejet.VALEUR)


@pytest.mark.parametrize(
    "iban",
    [
        "GB82WEST12345698765432",
        "ES9121000418450200051332",
        "IT60X0542811101000000123456",
        "CH9300762011623852957",
        "be68539007547034",
        "BE68 5390 0754 7034",
        "BE6853900754703",
        "BE685390075470345",
        "BE68-5390-0754-7034",
    ],
)
def test_un_iban_hors_des_cinq_pays_ou_mal_forme_est_rejete(iban):
    rejeter(j(doc_ligne(iban_contrepartie=iban)), code=sl.CodeRejet.VALEUR)


def test_un_iban_porteur_d_un_temoin_alphanumerique_est_rejete_sans_echo():
    rejeter(j(doc_ligne(iban_contrepartie="FR76" + TEMOIN.upper()[:23])))
    rejeter(j(doc_ligne(iban_contrepartie="DE" + "00" + TEMOIN.upper()[:20])))


@pytest.mark.parametrize(
    "valeur",
    [
        "090933755492",
        "+++090/9337/55493+++",
        "090/9337/55493",
        "09093375549",
        "0909337554933",
        "abcdefghijkl",
    ],
)
def test_une_communication_structuree_fausse_est_rejetee(valeur):
    rejeter(j(doc_ligne(communication_structuree=valeur)), code=sl.CodeRejet.VALEUR)


def test_la_cle_97_est_acceptee_quand_le_reste_est_nul():
    # 0000000097 % 97 == 0 -> cle 97.
    valider_sortie(j(doc_ligne(communication_structuree="000000009797")))
    rejeter(
        j(doc_ligne(communication_structuree="000000009700")), code=sl.CodeRejet.VALEUR
    )


@pytest.mark.parametrize(
    "date",
    [
        "2024-02-30",
        "2023-02-29",
        "2024-13-01",
        "2024-00-10",
        "2024-01-32",
        "0000-01-01",
        "2024-1-1",
        "20240229",
        "2024-02-29T00:00:00",
    ],
)
def test_une_date_impossible_ou_mal_formee_est_rejetee(date):
    rejeter(j(doc(date_document=date)), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_ligne(date_operation=date)), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_ligne(date_valeur=date)), code=sl.CodeRejet.VALEUR)


@pytest.mark.parametrize(
    "ts",
    [
        "2024-05-01T10:00:00",
        "2024-05-01 10:00:00Z",
        "2024-05-01T24:00:00Z",
        "2024-05-01T10:60:00Z",
        "2024-05-01T10:00:60Z",
        "2024-02-30T10:00:00Z",
        "2024-05-01T10:00:00+0200",
        "2024-05-01T10:00:00+02",
        "2024-05-01T10:00:00.123Z",
        "2024-05-01T10:00:00z",
        "2024-05-01T10:00Z",
        "2024-05-01T10:00:00+99:99",
        "2024-05-01",
    ],
)
def test_un_horodatage_invalide_ou_sans_fuseau_est_rejete(ts):
    rejeter(j(doc_invitation(debut=ts)), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS)
    rejeter(j(doc_invitation(fin=ts)), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS)


def test_une_fin_anterieure_au_debut_est_rejetee_pour_cause_de_coherence():
    e = rejeter(
        j(doc_invitation(fin="2024-05-01T09:59:59+02:00")),
        code=sl.CodeRejet.COHERENCE,
        emetteurs=EMETTEURS,
    )
    assert e.chemin == "$.invitation_agenda.fin"


def test_une_fin_anterieure_avec_un_autre_fuseau_est_rejetee():
    # 10:30+02:00 = 08:30Z, avant 09:00Z.
    rejeter(
        j(
            doc_invitation(
                debut="2024-05-01T09:00:00Z", fin="2024-05-01T10:30:00+02:00"
            )
        ),
        code=sl.CodeRejet.COHERENCE,
        emetteurs=EMETTEURS,
    )


def test_une_fin_anterieure_au_debut_d_un_jour_est_rejetee():
    rejeter(
        j(doc_invitation(debut="2024-05-02T00:00:00Z", fin="2024-05-01T23:59:59Z")),
        code=sl.CodeRejet.COHERENCE,
        emetteurs=EMETTEURS,
    )


@pytest.mark.parametrize("champ", ["type_document", "langue", "categorie"])
def test_une_valeur_hors_enumeration_est_rejetee_sans_echo(champ):
    rejeter(j(doc(**{champ: TEMOIN})), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc(**{champ: 7})), code=sl.CodeRejet.TYPE)
    rejeter(j(doc(**{champ: ["fr"]})), code=sl.CodeRejet.TYPE)


def test_une_devise_hors_liste_est_rejetee_et_la_casse_compte():
    rejeter(j(doc_ligne(devise="XXX")), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_ligne(devise="eur")), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_ligne(devise="EUR\n")), code=sl.CodeRejet.VALEUR)


def test_un_statut_d_invitation_hors_liste_est_rejete():
    rejeter(
        j(doc_invitation(statut=TEMOIN)), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS
    )


def test_la_grammaire_des_references_n_admet_que_32_hexadecimaux_minuscules():
    """C2 : la grammaire des references de SORTIE (le Lecteur n'en emet plus)."""
    motif = sl.REFERENCE.motif
    assert motif.fullmatch("ab" * 16)
    assert motif.fullmatch("0123456789abcdef" * 2)
    for ref in ("AB" * 16, "ab" * 15 + "a", "ab" * 16 + "a", "g" * 32, HASH,
                "ab" * 16 + "\n", "０" * 32, "٠" * 32, TEMOIN, ""):  # fmt: skip
        assert motif.fullmatch(ref) is None, ascii(ref)


# --- rejets : listes ----------------------------------------------------


def test_une_liste_au_dela_de_sa_borne_est_rejetee():
    anomalies = [
        "contenu_instructif",
        "illisible",
        "incoherent",
        "tronque",
        "illisible",
    ]
    rejeter(j(doc(anomalies=anomalies)), code=sl.CodeRejet.LISTE)


def test_une_longue_liste_est_rejetee_sans_echo():
    rejeter(j(doc(anomalies=[TEMOIN] * 500)))
    rejeter(j(doc(anomalies=["illisible"] * 500)), code=sl.CodeRejet.LISTE)


def test_une_liste_avec_doublon_est_rejetee():
    rejeter(j(doc(anomalies=["illisible", "illisible"])), code=sl.CodeRejet.LISTE)


def test_un_element_hors_enumeration_dans_une_liste_est_rejete():
    rejeter(j(doc(anomalies=["illisible", TEMOIN])), code=sl.CodeRejet.VALEUR)


def test_un_element_non_texte_dans_une_liste_est_rejete():
    rejeter(j(doc(anomalies=[1])), code=sl.CodeRejet.TYPE)
    rejeter(j(doc(anomalies=[None])), code=sl.CodeRejet.TYPE)
    rejeter(j(doc(anomalies=[["illisible"]])), code=sl.CodeRejet.TYPE)


@pytest.mark.parametrize("valeur", ["illisible", {"a": 1}, 1, True])
def test_un_champ_liste_qui_n_est_pas_une_liste_est_rejete(valeur):
    rejeter(j(doc(anomalies=valeur)), code=sl.CodeRejet.TYPE)


# --- rejets : referentiel et coherence ----------------------------------


def test_un_emetteur_hors_referentiel_est_rejete_sans_echo():
    rejeter(j(doc(emetteur_id=TEMOIN)), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS)


def test_avec_un_referentiel_vide_tout_identifiant_non_nul_est_rejete():
    rejeter(j(doc(emetteur_id="banque_1")), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_invitation()), code=sl.CodeRejet.VALEUR)


def test_un_organisateur_hors_referentiel_est_rejete():
    rejeter(
        j(doc_invitation(organisateur_id=TEMOIN)),
        code=sl.CodeRejet.VALEUR,
        emetteurs=EMETTEURS,
    )


def test_un_identifiant_non_texte_est_rejete():
    rejeter(j(doc(emetteur_id=5)), code=sl.CodeRejet.TYPE, emetteurs=EMETTEURS)
    rejeter(
        j(doc(emetteur_id=["banque_1"])), code=sl.CodeRejet.TYPE, emetteurs=EMETTEURS
    )


def test_l_identifiant_est_compare_exactement():
    for variante in ("Banque_1", "banque_1 ", "banque_1\n", "banque"):
        rejeter(
            j(doc(emetteur_id=variante)), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS
        )


def test_le_nom_lu_dans_le_document_n_est_jamais_un_identifiant():
    rejeter(j(doc(emetteur_id="Banque ING")), code=sl.CodeRejet.VALEUR)


def test_type_ligne_bancaire_sans_bloc_est_incoherent():
    rejeter(j(doc(type_document="ligne_bancaire")), code=sl.CodeRejet.COHERENCE)


def test_type_invitation_sans_bloc_est_incoherent():
    rejeter(j(doc(type_document="invitation_agenda")), code=sl.CodeRejet.COHERENCE)


def test_un_bloc_present_pour_un_autre_type_est_incoherent():
    rejeter(j(doc(ligne_bancaire=LIGNE)), code=sl.CodeRejet.COHERENCE)
    rejeter(
        j(doc(invitation_agenda=INVITATION)),
        code=sl.CodeRejet.COHERENCE,
        emetteurs=EMETTEURS,
    )
    d = doc_ligne()
    d["invitation_agenda"] = INVITATION
    rejeter(j(d), code=sl.CodeRejet.COHERENCE, emetteurs=EMETTEURS)
    d = doc_invitation()
    d["ligne_bancaire"] = LIGNE
    rejeter(j(d), code=sl.CodeRejet.COHERENCE, emetteurs=EMETTEURS)


def test_un_bloc_n_est_pas_un_objet_ou_est_de_mauvais_type():
    rejeter(
        j(doc_ligne(devise="EUR") | {"ligne_bancaire": "x"}), code=sl.CodeRejet.TYPE
    )
    rejeter(j(doc(ligne_bancaire=[])), code=sl.CodeRejet.TYPE)


# --- aucun extrait de l'entree ------------------------------------------


def _entrees_porteuses():
    yield "prose", f"{TEMOIN} {j(AUTRE)}"
    yield "json_tronque", f'{{"type_document": "{TEMOIN}'
    yield "cle_dupliquee", f'{{"{TEMOIN}": 1, "{TEMOIN}": 2}}'
    yield "cle_inconnue", f'{{"{TEMOIN}": 1}}'
    yield "valeur_enum", j(doc(langue=TEMOIN))
    yield "valeur_date", j(doc(date_document=TEMOIN))
    yield "valeur_ref", j(doc(ref_texte=TEMOIN))
    yield "liste", j(doc(anomalies=[TEMOIN]))
    yield "nombre", f'{{"{TEMOIN}": NaN}}'
    yield "octets_invalides", f'{{"{TEMOIN}": "'.encode() + b"\xff"
    yield "octets_utf8", j(doc(langue=TEMOIN)).encode()
    yield "imbrique", '{"a":' * 900 + f'"{TEMOIN}"' + "}" * 900
    yield "non_objet", f'["{TEMOIN}"]'
    yield "emetteur", j(doc(emetteur_id=TEMOIN))
    yield "bloc_inconnu_imbrique", j(doc_ligne() | {"ligne_bancaire": {TEMOIN: 1}})
    yield "texte_controle", j(doc(texte=f"{TEMOIN}\x00"))
    yield "texte_trop_long", j(doc(texte=TEMOIN + "a" * sl.TEXTE_MAX))
    yield "libelle_ligne_unicode", j(doc_ligne(libelle=f"{TEMOIN}\u2028x"))
    yield "titre_vide_et_ref", j(doc_invitation(titre="", ref_titre=TEMOIN))


@pytest.mark.parametrize("nom,brut", list(_entrees_porteuses()))
def test_aucun_rejet_ne_reflete_un_extrait_de_l_entree(nom, brut):
    e = rejeter(brut)
    assert isinstance(e.code, sl.CodeRejet)
    assert re.fullmatch(r"\$(\.[a-z_]+)*", e.chemin)


def test_le_chemin_d_un_rejet_ne_cite_que_des_noms_du_schema():
    noms = set()

    def parcourir(noeud):
        if isinstance(noeud, sl.Objet):
            for nom, champ in noeud.champs.items():
                noms.add(nom)
                parcourir(champ.type)

    parcourir(sl.SCHEMA_LECTEUR)
    for brut in (
        j(doc(langue=TEMOIN)),
        j(doc_ligne(devise=TEMOIN)),
        j(doc(anomalies=[TEMOIN])),
    ):
        e = rejeter(brut)
        assert set(e.chemin.split(".")[1:]) <= noms


def test_les_codes_de_rejet_sont_exactement_ceux_du_contrat():
    assert {c.name for c in sl.CodeRejet} == {
        "ENTREE", "TAILLE", "ENCODAGE", "JSON", "CLE_DUPLIQUEE", "NOMBRE_INTERDIT",
        "TYPE", "CHAMP_MANQUANT", "CHAMP_INCONNU", "VALEUR", "LISTE", "COHERENCE",
        "SOURCE",
    }  # fmt: skip


def test_sortie_rejetee_est_une_value_error():
    assert issubclass(SortieRejetee, ValueError)


# --- introspection du schema -------------------------------------------

TYPES_COMMUNS = (
    sl.Objet,
    sl.Enumeration,
    sl.Grammaire,
    sl.EntierBorne,
    sl.Booleen,
    sl.IdentifiantLocal,
    sl.ListeBornee,
)
# C1 : l'entree admet des textes bornes ; la sortie vers Sophia, aucun.
TYPES_AUTORISES = {
    "entree": (*TYPES_COMMUNS, sl.TexteBorne),
    "sortie": TYPES_COMMUNS,
}
SCHEMAS = {"entree": sl.SCHEMA_LECTEUR, "sortie": sl.SCHEMA_SORTIE}
NOMS_DE_TEXTE_LIBRE = {
    "commentaire", "resume", "texte", "libelle", "titre", "lieu", "description",
    "note", "message", "contenu", "extrait", "citation", "nom", "url", "email",
    "mail", "adresse", "corps", "objet", "sujet",
}  # fmt: skip
# C1 : les seuls textes que le Lecteur emet, et ou.
TEXTES_D_ENTREE = {
    ("$", "texte"): sl.TEXTE_MAX,
    ("$.ligne_bancaire", "libelle"): sl.LIBELLE_MAX,
    ("$.invitation_agenda", "titre"): sl.TITRE_MAX,
    ("$.invitation_agenda", "lieu"): sl.LIEU_MAX,
}


def noeuds(noeud, chemin="$"):
    yield chemin, noeud
    if isinstance(noeud, sl.Objet):
        for nom, champ in noeud.champs.items():
            assert isinstance(champ, sl.Champ), f"{chemin}.{nom}"
            assert isinstance(champ.nullable, bool)
            yield from noeuds(champ.type, f"{chemin}.{nom}")
    if isinstance(noeud, sl.ListeBornee):
        yield from noeuds(noeud.element, f"{chemin}[]")


def champs(schema):
    """(chemin de l'objet, nom, Champ) de chaque champ du schema."""
    for chemin, noeud in noeuds(schema):
        if isinstance(noeud, sl.Objet):
            for nom, champ in noeud.champs.items():
                yield chemin, nom, champ


@pytest.mark.parametrize("cote", SCHEMAS)
def test_le_schema_est_un_objet_ferme_de_noeuds_autorises(cote):
    assert isinstance(SCHEMAS[cote], sl.Objet)
    tous = list(noeuds(SCHEMAS[cote]))
    assert len(tous) > 20
    for chemin, noeud in tous:
        assert type(noeud) in TYPES_AUTORISES[cote], chemin


@pytest.mark.parametrize("cote", SCHEMAS)
def test_aucun_noeud_ne_peut_porter_de_texte_libre(cote):
    for chemin, noeud in noeuds(SCHEMAS[cote]):
        assert type(noeud) not in (str, dict, list, object, type(None)), chemin


def test_la_sortie_vers_sophia_ne_porte_aucun_texte_borne():
    for chemin, noeud in noeuds(sl.SCHEMA_SORTIE):
        assert not isinstance(noeud, sl.TexteBorne), chemin


def test_aucun_champ_de_sortie_n_a_un_nom_de_texte_libre():
    for chemin, nom, _ in champs(sl.SCHEMA_SORTIE):
        assert nom not in NOMS_DE_TEXTE_LIBRE, f"{chemin}.{nom}"


def test_les_textes_d_entree_sont_exactement_ceux_du_contrat_nullables_et_bornes():
    trouves = {
        (chemin, nom): champ
        for chemin, nom, champ in champs(sl.SCHEMA_LECTEUR)
        if isinstance(champ.type, sl.TexteBorne)
    }
    assert set(trouves) == set(TEXTES_D_ENTREE)
    for cle, champ in trouves.items():
        assert champ.nullable, cle
        assert type(champ.type.maximum) is int, cle
        assert 0 < champ.type.maximum == TEXTES_D_ENTREE[cle], cle
        assert champ.type.maximum < TAILLE_MAX, cle


def test_un_nom_de_texte_libre_en_entree_est_toujours_un_texte_borne():
    for chemin, nom, champ in champs(sl.SCHEMA_LECTEUR):
        if nom in NOMS_DE_TEXTE_LIBRE:
            assert isinstance(champ.type, sl.TexteBorne), f"{chemin}.{nom}"


def test_le_schema_d_entree_ne_porte_aucune_reference():
    """C1 : le modele n'emet jamais une reference."""
    for chemin, nom, champ in champs(sl.SCHEMA_LECTEUR):
        assert not nom.startswith("ref_"), f"{chemin}.{nom}"
        assert champ.type is not sl.REFERENCE, f"{chemin}.{nom}"


def test_chaque_texte_d_entree_a_sa_reference_a_la_meme_place_en_sortie():
    sortie = {(chemin, nom): champ for chemin, nom, champ in champs(sl.SCHEMA_SORTIE)}
    for chemin, nom in TEXTES_D_ENTREE:
        champ = sortie[(chemin, f"ref_{nom}")]
        assert champ.type is sl.REFERENCE and champ.nullable
        assert (chemin, nom) not in sortie


def test_toute_reference_de_sortie_suit_la_grammaire_des_references():
    trouvees = 0
    for chemin, nom, champ in champs(sl.SCHEMA_SORTIE):
        if nom.startswith("ref_"):
            trouvees += 1
            assert isinstance(champ.type, sl.Grammaire), chemin
            assert champ.type.motif.fullmatch("ab" * 16), chemin
            assert not champ.type.motif.fullmatch("ab" * 16 + "0"), chemin
            assert not champ.type.motif.fullmatch(HASH), chemin
    # ref_texte, ref_libelle, ref_iban_contrepartie, ref_titre, ref_lieu
    assert trouvees == 5


def test_l_iban_en_clair_n_est_pas_dans_le_schema_de_sortie():
    """C4 : la sortie porte un identifiant ou une reference, jamais l'IBAN."""
    for chemin, noeud in noeuds(sl.SCHEMA_SORTIE):
        assert noeud is not sl.IBAN, chemin
    assert set(sl.LIGNE_BANCAIRE_SORTIE.champs) >= {
        "compte_contrepartie_id",
        "ref_iban_contrepartie",
    }
    assert "iban_contrepartie" not in sl.LIGNE_BANCAIRE_SORTIE.champs


@pytest.mark.parametrize("cote", SCHEMAS)
def test_les_enumerations_sont_finies_et_non_vides(cote):
    for chemin, noeud in noeuds(SCHEMAS[cote]):
        if isinstance(noeud, sl.Enumeration):
            assert 0 < len(noeud.valeurs) < 50, chemin
            assert all(type(v) is str and v for v in noeud.valeurs), chemin


@pytest.mark.parametrize("cote", SCHEMAS)
def test_les_entiers_sont_bornes_des_deux_cotes(cote):
    trouves = 0
    for chemin, noeud in noeuds(SCHEMAS[cote]):
        if isinstance(noeud, sl.EntierBorne):
            trouves += 1
            assert type(noeud.minimum) is int and type(noeud.maximum) is int
            assert noeud.minimum <= noeud.maximum
            assert abs(noeud.minimum) < 10**15 and abs(noeud.maximum) < 10**15
    assert trouves >= 1


@pytest.mark.parametrize("cote", SCHEMAS)
def test_les_listes_sont_bornees_et_d_enumeration_et_sans_place_pour_un_doublon(cote):
    trouvees = 0
    for chemin, noeud in noeuds(SCHEMAS[cote]):
        if isinstance(noeud, sl.ListeBornee):
            trouvees += 1
            assert isinstance(noeud.element, sl.Enumeration), chemin
            assert type(noeud.maximum) is int and 0 <= noeud.maximum <= len(
                noeud.element.valeurs
            )
    assert trouvees >= 1


def test_iban_inconnu_n_est_emissible_que_par_notre_code():
    assert sl.IBAN_INCONNU == "iban_inconnu"
    assert sl.IBAN_INCONNU not in sl.ANOMALIES
    assert sl.ANOMALIES_SORTIE == sl.ANOMALIES | {sl.IBAN_INCONNU}


@pytest.mark.parametrize("lettre", ["a", "A", "0", "_", " ", "\n", "é", "٠", "０"])
@pytest.mark.parametrize("cote", SCHEMAS)
def test_aucune_grammaire_n_accepte_une_chaine_longue_quelconque(cote, lettre):
    for chemin, noeud in noeuds(SCHEMAS[cote]):
        if isinstance(noeud, sl.Grammaire):
            for n in (1, 40, 200, 2000):
                assert noeud.motif.fullmatch(lettre * n) is None, chemin


@pytest.mark.parametrize("cote", SCHEMAS)
def test_chaque_grammaire_est_ascii_et_nommee(cote):
    for chemin, noeud in noeuds(SCHEMAS[cote]):
        if isinstance(noeud, sl.Grammaire):
            assert noeud.nom, chemin
            assert noeud.motif.flags & re.ASCII, chemin
            assert noeud.motif.fullmatch("") is None, chemin


def test_les_identifiants_pointent_vers_le_referentiel_des_emetteurs():
    refs = {
        noeud.referentiel
        for _, noeud in noeuds(sl.SCHEMA_LECTEUR)
        if isinstance(noeud, sl.IdentifiantLocal)
    }
    assert refs == {"emetteurs"}


def test_les_identifiants_de_sortie_pointent_vers_emetteurs_et_comptes():
    refs = {
        noeud.referentiel
        for _, noeud in noeuds(sl.SCHEMA_SORTIE)
        if isinstance(noeud, sl.IdentifiantLocal)
    }
    assert refs == {"emetteurs", "comptes"}


def test_les_champs_obligatoires_du_schema_sont_ceux_du_contrat():
    assert set(sl.SCHEMA_LECTEUR.champs) == set(AUTRE)
    assert set(sl.LIGNE_BANCAIRE.champs) == set(LIGNE)
    assert set(sl.INVITATION_AGENDA.champs) == set(INVITATION)


def test_les_champs_de_sortie_sont_ceux_du_contrat():
    def en_sortie(entree):
        noms = {f"ref_{n}" if n in {"texte", "libelle", "titre", "lieu"} else n
                for n in entree}  # fmt: skip
        return noms

    ligne = en_sortie(LIGNE) - {"iban_contrepartie"}
    ligne |= {"compte_contrepartie_id", "ref_iban_contrepartie"}
    assert set(sl.SCHEMA_SORTIE.champs) == en_sortie(AUTRE)
    assert set(sl.LIGNE_BANCAIRE_SORTIE.champs) == ligne
    assert list(sl.INVITATION_AGENDA_SORTIE.champs) == [
        "statut",
        "debut",
        "fin",
        "date_debut",
        "date_fin",
        "journee_entiere",
        "organisateur_id",
        "ref_titre",
        "ref_lieu",
    ]


# --- type du referentiel d'emetteurs ------------------------------------


@pytest.mark.parametrize("emetteurs", [TEMOIN, TEMOIN.encode(), "", b""], ids=ascii)
def test_un_referentiel_str_ou_bytes_est_refuse_sans_temoin(emetteurs):
    """Une chaine ferait un test de sous-chaine : "banque_1" accepterait "banque"."""
    e = rejeter(j(doc()), code=sl.CodeRejet.ENTREE, chemin="$", emetteurs=emetteurs)
    assert TEMOIN not in str(e)


@pytest.mark.parametrize("emetteurs", ["banque_1", b"banque_1"], ids=["str", "bytes"])
def test_un_referentiel_str_ne_valide_pas_une_sous_chaine(emetteurs):
    rejeter(
        j(doc(emetteur_id="banque")),
        code=sl.CodeRejet.ENTREE,
        chemin="$",
        emetteurs=emetteurs,
    )


@pytest.mark.parametrize("emetteurs", ["abc", b"abc"], ids=["str", "bytes"])
def test_le_type_du_referentiel_est_juge_avant_le_decodage(emetteurs):
    """Le JSON casse rendrait `JSON` si `brut` etait decode d'abord."""
    rejeter(f"{{{TEMOIN}", code=sl.CodeRejet.ENTREE, chemin="$", emetteurs=emetteurs)


# --- constat 11 : l'ordre choisi par le modele ne survit pas ------------


def inverser(valeur):
    """Toutes les cles a l'envers, a chaque niveau."""
    if isinstance(valeur, dict):
        return {k: inverser(valeur[k]) for k in reversed(list(valeur))}
    return valeur


def anomalies_valides(n=3):
    return sorted(sl.ANOMALIES)[:n]


@pytest.mark.parametrize(
    "fabrique",
    [lambda: copy.deepcopy(AUTRE), doc_ligne, doc_invitation],
    ids=["autre", "ligne", "invitation"],
)
def test_deux_ordres_de_cles_rendent_le_meme_json(fabrique):
    doc = fabrique()
    doc["anomalies"] = anomalies_valides()
    premier = valider_sortie(json.dumps(doc), emetteurs=EMETTEURS)
    second = valider_sortie(json.dumps(inverser(doc)), emetteurs=EMETTEURS)
    assert json.dumps(premier) == json.dumps(second)


@pytest.mark.parametrize(
    "fabrique",
    [lambda: copy.deepcopy(AUTRE), doc_ligne, doc_invitation],
    ids=["autre", "ligne", "invitation"],
)
def test_les_cles_suivent_l_ordre_du_schema_a_chaque_niveau(fabrique):
    rendu = valider_sortie(json.dumps(inverser(fabrique())), emetteurs=EMETTEURS)
    assert list(rendu) == list(sl.SCHEMA_LECTEUR.champs)
    for nom, champ in sl.SCHEMA_LECTEUR.champs.items():
        if rendu[nom] is not None and isinstance(champ.type, sl.Objet):
            assert list(rendu[nom]) == list(champ.type.champs)


@pytest.mark.parametrize("n", [0, 1, 2, 3])
def test_les_anomalies_sortent_triees_quel_que_soit_l_ordre_recu(n):
    doc = copy.deepcopy(AUTRE)
    doc["anomalies"] = list(reversed(anomalies_valides(n)))
    assert valider_sortie(json.dumps(doc))["anomalies"] == anomalies_valides(n)


def test_deux_ordres_d_anomalies_rendent_le_meme_json():
    a, b = copy.deepcopy(AUTRE), copy.deepcopy(AUTRE)
    a["anomalies"] = anomalies_valides()
    b["anomalies"] = list(reversed(anomalies_valides()))
    assert json.dumps(valider_sortie(json.dumps(a))) == json.dumps(
        valider_sortie(json.dumps(b))
    )


def test_la_sortie_ne_partage_pas_l_ordre_de_l_entree_en_octets():
    doc = doc_ligne()
    texte = json.dumps(inverser(doc)).encode()
    assert json.dumps(valider_sortie(texte, emetteurs=EMETTEURS)) == json.dumps(
        valider_sortie(json.dumps(doc), emetteurs=EMETTEURS)
    )


# --- C1 : textes d'entree bornes, references interdites a l'entree --------


def avec_texte(chemin, nom, valeur):
    """Un document valide (avec EMETTEURS) dont le texte `nom` vaut `valeur`."""
    if chemin == "$":
        return doc(**{nom: valeur})
    if chemin == "$.ligne_bancaire":
        return doc_ligne(**{nom: valeur})
    return doc_invitation(**{nom: valeur})


def lire_texte(d, chemin, nom):
    return d[nom] if chemin == "$" else d[chemin.removeprefix("$.")][nom]


EMPLACEMENTS = list(TEXTES_D_ENTREE)
IDS_EMPLACEMENTS = [f"{c}.{n}" for c, n in EMPLACEMENTS]


@pytest.mark.parametrize(
    "chemin,cle",
    [
        ("$", "ref_texte"),
        ("$.ligne_bancaire", "ref_libelle"),
        ("$.ligne_bancaire", "ref_iban_contrepartie"),
        ("$.ligne_bancaire", "compte_contrepartie_id"),
        ("$.invitation_agenda", "ref_titre"),
        ("$.invitation_agenda", "ref_lieu"),
    ],
)
@pytest.mark.parametrize("valeur", [None, "ab" * 16, HASH, TEMOIN])
def test_une_cle_de_sortie_emise_par_le_lecteur_est_un_champ_inconnu(
    chemin, cle, valeur
):
    """C1 : le modele n'emet jamais une reference (ni un identifiant de compte)."""
    d = {
        "$": lambda: doc(**{cle: valeur}),
        "$.ligne_bancaire": lambda: doc_ligne(**{cle: valeur}),
        "$.invitation_agenda": lambda: doc_invitation(**{cle: valeur}),
    }[chemin]()
    rejeter(j(d), code=sl.CodeRejet.CHAMP_INCONNU, chemin=chemin, emetteurs=EMETTEURS)


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
def test_une_reference_a_la_place_d_un_texte_est_rejetee(chemin, nom):
    d = avec_texte(chemin, nom, None)
    bloc = d if chemin == "$" else d[chemin.removeprefix("$.")]
    del bloc[nom]
    bloc[f"ref_{nom}"] = "ab" * 16
    rejeter(j(d), emetteurs=EMETTEURS)


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
def test_un_texte_a_sa_borne_exacte_est_accepte_et_rendu_en_clair(chemin, nom):
    texte = "a" * TEXTES_D_ENTREE[(chemin, nom)]
    d = avec_texte(chemin, nom, texte)
    rendu = valider_sortie(j(d), emetteurs=EMETTEURS)
    assert rendu == d
    assert lire_texte(rendu, chemin, nom) == texte


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
def test_un_texte_d_un_caractere_de_plus_que_sa_borne_est_rejete(chemin, nom):
    texte = TEMOIN + "a" * (TEXTES_D_ENTREE[(chemin, nom)] + 1 - len(TEMOIN))
    rejeter(
        j(avec_texte(chemin, nom, texte)),
        code=sl.CodeRejet.VALEUR,
        chemin=f"{chemin}.{nom}",
        emetteurs=EMETTEURS,
    )


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
def test_un_texte_vide_est_rejete(chemin, nom):
    rejeter(
        j(avec_texte(chemin, nom, "")),
        code=sl.CodeRejet.VALEUR,
        chemin=f"{chemin}.{nom}",
        emetteurs=EMETTEURS,
    )


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
@pytest.mark.parametrize("valeur", [5, 0, True, ["x"], {"a": "x"}])
def test_un_texte_qui_n_est_pas_une_chaine_est_rejete(chemin, nom, valeur):
    rejeter(
        j(avec_texte(chemin, nom, valeur)),
        code=sl.CodeRejet.TYPE,
        emetteurs=EMETTEURS,
    )


def test_la_borne_d_un_libelle_se_compte_en_caracteres():
    texte = "é" * sl.LIBELLE_MAX
    d = doc_ligne(libelle=texte)
    assert valider_sortie(j(d))["ligne_bancaire"]["libelle"] == texte
    rejeter(j(doc_ligne(libelle=texte + "é")), code=sl.CodeRejet.VALEUR)


@pytest.mark.parametrize(
    "texte", ["Loyer mars", "Réunion à Liège", "Prix 12,50 €", "Fête 😀", "a b  c"]
)
def test_un_texte_imprimable_ordinaire_est_accepte(texte):
    d = doc(texte=texte)
    assert valider_sortie(j(d)) == d


INTERDITS = {
    "LF": "\n",
    "CR": "\r",
    "TAB": "\t",
    "NUL": "\x00",
    "ESC": "\x1b",
    "DEL": "\x7f",
    "NEL": "\x85",
    "LS_Zl": "\u2028",
    "PS_Zp": "\u2029",
    "RLO_Cf": "\u202e",
    "ZWSP_Cf": "\u200b",
    "BOM_Cf": "\ufeff",
    "usage_prive_Co": "\ue000",
}


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
@pytest.mark.parametrize("signe", list(INTERDITS.values()), ids=list(INTERDITS))
@pytest.mark.parametrize("position", ["debut", "milieu", "fin", "seul"])
def test_un_caractere_de_controle_ou_separateur_est_rejete_ou_qu_il_soit(
    chemin, nom, signe, position
):
    texte = {
        "debut": signe + TEMOIN,
        "milieu": TEMOIN + signe + "suite",
        "fin": TEMOIN + signe,
        "seul": signe,
    }[position]
    rejeter(
        j(avec_texte(chemin, nom, texte)),
        code=sl.CodeRejet.VALEUR,
        chemin=f"{chemin}.{nom}",
        emetteurs=EMETTEURS,
    )


def test_un_substitut_isole_est_rejete():
    brut = j(doc(texte="@@")).replace("@@", TEMOIN + "\\ud800")
    rejeter(brut, code=sl.CodeRejet.VALEUR, chemin="$.texte")


# --- C2, C4 : sortie rebatie pour Sophia -----------------------------------

IBAN = "BE68539007547034"
COMPTES = {IBAN: "compte_proprio"}
T_TEXTE = "Facture QX7731 du fournisseur"
T_LIBELLE = "LOYER QX7732"
T_TITRE = "Reunion QX7733"
T_LIEU = "Salle QX7734"
TEXTES = (T_TEXTE, T_LIBELLE, T_TITRE, T_LIEU, IBAN)


def compteur():
    """Fabrique de references conformes, deterministes, toutes distinctes."""
    suite = iter(range(1, 10**6))
    return lambda: f"{next(suite):032x}"


def ligne_pleine(**modif):
    d = doc_ligne(libelle=T_LIBELLE, **modif)
    d["texte"] = T_TEXTE
    return d


def invitation_pleine(**modif):
    d = doc_invitation(titre=T_TITRE, lieu=T_LIEU, **modif)
    d["texte"] = T_TEXTE
    return d


def rebatir(d, *, comptes=COMPTES, reference=None):
    valide = valider_sortie(j(d), emetteurs=EMETTEURS)
    return sl.rebatir_pour_sophia(
        valide, comptes=comptes, reference=reference or compteur()
    )


def references(sortie):
    """Les valeurs des champs `ref_*` non nulles, a tout niveau."""
    trouvees = []
    for nom, valeur in sortie.items():
        if isinstance(valeur, dict):
            trouvees += references(valeur)
        elif nom.startswith("ref_") and valeur is not None:
            trouvees.append(valeur)
    return trouvees


FABRIQUES = {
    "autre": lambda: doc(texte=T_TEXTE),
    "ligne_iban_connu": ligne_pleine,
    "ligne_iban_inconnu": lambda: ligne_pleine(iban_contrepartie="NL91ABNA0417164300"),
    "invitation": invitation_pleine,
}


@pytest.mark.parametrize("cas", FABRIQUES)
def test_la_sortie_ne_contient_aucun_texte_d_entree(cas):
    sortie, _ = rebatir(FABRIQUES[cas]())
    for serialise in (
        json.dumps(sortie),
        json.dumps(sortie, ensure_ascii=False),
        repr(sortie),
    ):
        for texte in (*TEXTES, "NL91ABNA0417164300"):
            assert texte not in serialise, (cas, texte)


@pytest.mark.parametrize("cas", FABRIQUES)
def test_chaque_texte_est_range_sous_la_reference_qui_le_remplace(cas):
    d = FABRIQUES[cas]()
    sortie, a_ranger = rebatir(d)
    assert set(a_ranger) == set(references(sortie))
    assert a_ranger[sortie["ref_texte"]] == T_TEXTE
    if d["ligne_bancaire"]:
        assert a_ranger[sortie["ligne_bancaire"]["ref_libelle"]] == T_LIBELLE
    if d["invitation_agenda"]:
        assert a_ranger[sortie["invitation_agenda"]["ref_titre"]] == T_TITRE
        assert a_ranger[sortie["invitation_agenda"]["ref_lieu"]] == T_LIEU


@pytest.mark.parametrize("cas", FABRIQUES)
def test_les_references_sont_conformes_et_distinctes_entre_champs(cas):
    sortie, _ = rebatir(FABRIQUES[cas](), reference=lambda: secrets.token_hex(16))
    refs = references(sortie)
    attendues = {"autre": 1, "ligne_iban_connu": 2, "ligne_iban_inconnu": 3}
    assert len(refs) == attendues.get(cas, 3)
    assert len(set(refs)) == len(refs)
    for ref in refs:
        assert sl.REFERENCE.motif.fullmatch(ref), ref


def test_les_references_ne_viennent_que_de_la_fabrique_de_notre_code():
    tirees = []
    fabrique = compteur()

    def tracee():
        tirees.append(fabrique())
        return tirees[-1]

    sortie, _ = rebatir(ligne_pleine(iban_contrepartie="NL91ABNA0417164300"),
                        comptes={}, reference=tracee)  # fmt: skip
    assert sorted(references(sortie)) == sorted(tirees)
    assert len(tirees) == 3


def test_aucune_reference_ne_depend_du_contenu():
    """Memes champs types, textes differents, meme fabrique : meme sortie."""
    a = ligne_pleine(iban_contrepartie="NL91ABNA0417164300")
    b = copy.deepcopy(a)
    b["texte"] = TEMOIN
    b["ligne_bancaire"]["libelle"] = TEMOIN + " autre"
    b["ligne_bancaire"]["iban_contrepartie"] = "LU280019400644750000"
    sortie_a, _ = rebatir(a, comptes={})
    sortie_b, textes_b = rebatir(b, comptes={})
    assert sortie_a == sortie_b
    assert TEMOIN in "".join(textes_b.values())


def test_deux_appels_sur_la_meme_entree_tirent_des_references_differentes():
    d = ligne_pleine(iban_contrepartie="NL91ABNA0417164300")
    premier, _ = rebatir(d, comptes={}, reference=lambda: secrets.token_hex(16))
    second, _ = rebatir(d, comptes={}, reference=lambda: secrets.token_hex(16))
    assert not set(references(premier)) & set(references(second))


def test_les_textes_nuls_n_ont_ni_reference_ni_rangement():
    sortie, a_ranger = rebatir(doc_ligne(libelle=None, iban_contrepartie=None))
    assert a_ranger == {}
    assert sortie["ref_texte"] is None
    bloc = sortie["ligne_bancaire"]
    assert bloc["ref_libelle"] is None
    assert bloc["ref_iban_contrepartie"] is None
    assert bloc["compte_contrepartie_id"] is None
    assert sl.IBAN_INCONNU not in sortie["anomalies"]


@pytest.mark.parametrize("cas", FABRIQUES)
def test_la_sortie_suit_l_ordre_et_les_champs_du_schema_de_sortie(cas):
    sortie, _ = rebatir(FABRIQUES[cas](), comptes={})
    assert list(sortie) == list(sl.SCHEMA_SORTIE.champs)
    for nom, champ in sl.SCHEMA_SORTIE.champs.items():
        if sortie[nom] is not None and isinstance(champ.type, sl.Objet):
            assert list(sortie[nom]) == list(champ.type.champs)


def test_les_champs_types_passent_inchanges_a_la_sortie():
    d = ligne_pleine()
    d["emetteur_id"], d["date_document"] = "banque_1", "2024-02-29"
    sortie, _ = rebatir(d)
    for nom in ("type_document", "langue", "categorie", "emetteur_id",
                "date_document", "invitation_agenda"):  # fmt: skip
        assert sortie[nom] == d[nom], nom
    for nom in ("date_operation", "date_valeur", "montant_centimes", "devise",
                "communication_structuree"):  # fmt: skip
        assert sortie["ligne_bancaire"][nom] == d["ligne_bancaire"][nom], nom


def test_rebatir_ne_modifie_pas_l_objet_valide():
    valide = valider_sortie(j(ligne_pleine()), emetteurs=EMETTEURS)
    avant = copy.deepcopy(valide)
    sl.rebatir_pour_sophia(valide, comptes={}, reference=compteur())
    assert valide == avant


def test_un_iban_connu_devient_son_identifiant_sans_anomalie():
    sortie, a_ranger = rebatir(ligne_pleine())
    bloc = sortie["ligne_bancaire"]
    assert bloc["compte_contrepartie_id"] == "compte_proprio"
    assert bloc["ref_iban_contrepartie"] is None
    assert sl.IBAN_INCONNU not in sortie["anomalies"]
    assert IBAN not in a_ranger.values()


@pytest.mark.parametrize("comptes", [{}, {"NL91ABNA0417164300": "autre"}])
def test_un_iban_inconnu_est_range_sous_reference_avec_l_anomalie(comptes):
    sortie, a_ranger = rebatir(ligne_pleine(), comptes=comptes)
    bloc = sortie["ligne_bancaire"]
    assert bloc["compte_contrepartie_id"] is None
    assert sl.REFERENCE.motif.fullmatch(bloc["ref_iban_contrepartie"])
    assert a_ranger[bloc["ref_iban_contrepartie"]] == IBAN
    assert sl.IBAN_INCONNU in sortie["anomalies"]
    assert IBAN not in json.dumps(sortie)


def test_le_referentiel_des_comptes_est_compare_exactement():
    sortie, _ = rebatir(ligne_pleine(), comptes={IBAN.lower(): "x", IBAN[:-1]: "y"})
    assert sortie["ligne_bancaire"]["compte_contrepartie_id"] is None
    assert sl.IBAN_INCONNU in sortie["anomalies"]


def test_l_anomalie_iban_inconnu_se_joint_aux_anomalies_du_lecteur_triees():
    d = ligne_pleine(iban_contrepartie="NL91ABNA0417164300")
    d["anomalies"] = ["tronque", "illisible"]
    sortie, _ = rebatir(d)
    assert sortie["anomalies"] == sorted(["tronque", "illisible", sl.IBAN_INCONNU])
    assert set(sortie["anomalies"]) <= sl.ANOMALIES_SORTIE


@pytest.mark.parametrize("fabrique", [doc, ligne_pleine], ids=["autre", "ligne"])
def test_iban_inconnu_emis_par_le_lecteur_est_rejete(fabrique):
    d = fabrique()
    d["anomalies"] = [sl.IBAN_INCONNU]
    rejeter(j(d), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS)
    d["anomalies"] = ["illisible", sl.IBAN_INCONNU]
    rejeter(j(d), code=sl.CodeRejet.VALEUR, emetteurs=EMETTEURS)


@pytest.mark.parametrize(
    "comptes",
    [IBAN, IBAN.encode(), [IBAN], {IBAN: 5}, {5: "x"}, None],
    ids=["str", "bytes", "liste", "valeur_int", "cle_int", "none"],
)
def test_un_referentiel_de_comptes_mal_forme_est_refuse(comptes):
    valide = valider_sortie(j(ligne_pleine()), emetteurs=EMETTEURS)
    with pytest.raises(SortieRejetee) as info:
        sl.rebatir_pour_sophia(valide, comptes=comptes, reference=compteur())
    assert info.value.code == sl.CodeRejet.ENTREE
    assert info.value.chemin == "$"


@pytest.mark.parametrize(
    "fabrique",
    [lambda: lambda: "AB" * 16, lambda: lambda: "../x", lambda: lambda: "ab" * 16],
    ids=["hors_grammaire", "chemin", "repetee"],
)
def test_une_fabrique_de_references_fautive_est_un_defaut_de_notre_code(fabrique):
    valide = valider_sortie(j(ligne_pleine()), emetteurs=EMETTEURS)
    with pytest.raises(ValueError):
        sl.rebatir_pour_sophia(valide, comptes={}, reference=fabrique())


# --- C5 : textes confrontes a un document .txt ------------------------------

DOCUMENT_TXT = (
    f"Releve du mois\n{T_TEXTE}\n{T_LIBELLE} {IBAN}\n{T_TITRE}, {T_LIEU}\n"
    "Réunion à Liège\n"
).encode()
PDF = b"%PDF-1.4\n" + b"\x00" * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPG = b"\xff\xd8\xff" + b"\x00" * 16


COMMUNICATION_PLEINE = "+++090/9337/55493+++"
DOCUMENT_TXT_LIGNE = (
    DOCUMENT_TXT.decode() + f"Communication {COMMUNICATION_PLEINE}\n"
).encode()


@pytest.mark.parametrize(
    "fabrique,document",
    [(ligne_pleine, DOCUMENT_TXT_LIGNE), (invitation_pleine, DOCUMENT_TXT)],
    ids=["ligne_pleine", "invitation_pleine"],
)
def test_des_textes_sous_chaines_exactes_d_un_txt_sont_acceptes(fabrique, document):
    d = fabrique()
    assert valider_sortie(j(d), emetteurs=EMETTEURS, document=document) == d


@pytest.mark.parametrize(
    "texte", ["Releve du mois", "Liège", "R", "Réunion à Liège", "mois"]
)
def test_une_sous_chaine_aux_bords_ou_non_ascii_est_acceptee(texte):
    d = doc(texte=texte)
    assert valider_sortie(j(d), document=DOCUMENT_TXT) == d


def test_un_txt_d_une_seule_ligne_peut_etre_cite_en_entier():
    d = doc(texte=T_TEXTE)
    assert valider_sortie(j(d), document=T_TEXTE.encode()) == d


@pytest.mark.parametrize("chemin,nom", EMPLACEMENTS, ids=IDS_EMPLACEMENTS)
def test_un_texte_absent_du_txt_est_rejete_en_source(chemin, nom):
    d = {
        "$": invitation_pleine,
        "$.ligne_bancaire": ligne_pleine,
        "$.invitation_agenda": invitation_pleine,
    }[chemin]()
    bloc = d if chemin == "$" else d[chemin.removeprefix("$.")]
    bloc[nom] = f"{TEMOIN} absent"
    rejeter(
        j(d),
        code=sl.CodeRejet.SOURCE,
        chemin=f"{chemin}.{nom}",
        emetteurs=EMETTEURS,
        document=DOCUMENT_TXT,
    )


@pytest.mark.parametrize(
    "texte",
    [
        T_LIBELLE.lower(),
        T_LIBELLE + " X",
        " " + T_LIBELLE,
        "Releve  du mois",
        "Re\u0301union",  # NFD de "Réunion" : pas de normalisation
        "mois Facture",  # saut de ligne remplace par une espace
        "Reunion a Liege",
    ],
)
def test_la_sous_chaine_est_exacte_sans_normalisation(texte):
    rejeter(
        j(doc(texte=texte)),
        code=sl.CodeRejet.SOURCE,
        chemin="$.texte",
        document=DOCUMENT_TXT,
    )


def test_un_txt_vide_rejette_tout_texte_et_accepte_l_absence_de_texte():
    assert valider_sortie(j(AUTRE), document=b"") == AUTRE
    rejeter(j(doc(texte="a")), code=sl.CodeRejet.SOURCE, document=b"")


@pytest.mark.parametrize("document", [PDF, PNG, JPG], ids=["pdf", "png", "jpg"])
def test_un_document_non_texte_n_est_pas_confronte(document):
    d = invitation_pleine()
    d["texte"] = f"{TEMOIN} absent du document"
    assert valider_sortie(j(d), emetteurs=EMETTEURS, document=document) == d


def test_sans_document_aucune_confrontation():
    d = doc(texte=f"{TEMOIN} nulle part")
    assert valider_sortie(j(d)) == d
    assert valider_sortie(j(d), document=None) == d


@pytest.mark.parametrize(
    "document", [DOCUMENT_TXT.decode(), bytearray(DOCUMENT_TXT), 5, [b"x"]],
    ids=["str", "bytearray", "int", "liste"],
)  # fmt: skip
def test_un_document_qui_n_est_pas_des_octets_est_refuse(document):
    rejeter(j(AUTRE), code=sl.CodeRejet.ENTREE, chemin="$", document=document)


def test_un_rejet_source_ne_porte_ni_le_texte_ni_le_document():
    document = f"{TEMOIN} est dans le document".encode()
    e = rejeter(j(doc(texte=TEMOIN + "x")), code=sl.CodeRejet.SOURCE,
                document=document)  # fmt: skip
    assert "est dans le document" not in exc_contenu(e)


# --- F1 : IBAN et communication confrontes au .txt --------------------------

IBAN_GROUPE = "BE68 5390 0754 7034"
IBAN_NL = "NL91ABNA0417164300"
IBAN_NL_GROUPE = "NL91 ABNA 0417 1643 00"
COMM_PLUS = "+++090/9337/55493+++"
COMM_ETOILES = "***090/9337/55493***"
CH_IBAN = "$.ligne_bancaire.iban_contrepartie"
CH_COMM = "$.ligne_bancaire.communication_structuree"


def txt_f1(iban=IBAN, comm=COMM_PLUS):
    """Un .txt qui porte les textes de `ligne_pleine`, l'IBAN et la communication rendus."""
    return f"{T_TEXTE}\n{T_LIBELLE}\n{iban}\n{comm}\n".encode()


ligne_f1 = ligne_pleine


@pytest.mark.parametrize(
    "iban", [IBAN, IBAN_GROUPE, f"IBAN:{IBAN};", f"({IBAN_GROUPE})"]
)
def test_f1_un_iban_connu_present_compact_ou_groupe_par_4_passe(iban):
    d = ligne_f1()
    assert valider_sortie(j(d), emetteurs=EMETTEURS, document=txt_f1(iban)) == d


@pytest.mark.parametrize("iban", [IBAN_NL, IBAN_NL_GROUPE])
def test_f1_un_iban_inconnu_present_passe(iban):
    d = ligne_f1(iban_contrepartie=IBAN_NL)
    assert valider_sortie(j(d), emetteurs=EMETTEURS, document=txt_f1(iban)) == d


def test_f1_un_iban_connu_absent_du_txt_est_rejete_en_source():
    d = ligne_f1()
    rejeter(
        j(d), code=sl.CodeRejet.SOURCE, chemin=CH_IBAN, emetteurs=EMETTEURS,
        document=txt_f1("sans iban"),
    )  # fmt: skip


def test_f1_un_iban_inconnu_absent_du_txt_est_rejete_en_source():
    d = ligne_f1(iban_contrepartie=IBAN_NL)
    rejeter(
        j(d), code=sl.CodeRejet.SOURCE, chemin=CH_IBAN, emetteurs=EMETTEURS,
        document=txt_f1(IBAN),
    )  # fmt: skip


@pytest.mark.parametrize(
    "graphie",
    [
        "be68539007547034",
        "be68 5390 0754 7034",
        "BE685 3900 7547 034",
        "BE68  5390 0754 7034",
        "BE68 5390 0754 70 34",
        "BE68\u00a05390 0754 7034",
        "BE68\u20035390 0754 7034",
        "BE68-5390-0754-7034",
        "XBE68539007547034",
        "1BE68539007547034",
        "BE685390075470340",
        "BE68539007547034Z",
        "BE68 5390 0754 7034a",
        "aBE68 5390 0754 7034",
        "BE 68 5390 0754 7034",
        "BE 68 0961 23 45 6769",
        "BE68 5390\n0754 7034",
    ],
)
def test_f1_les_graphies_refusees_de_l_iban_sont_rejetees(graphie):
    d = ligne_f1()
    rejeter(
        j(d), code=sl.CodeRejet.SOURCE, chemin=CH_IBAN, emetteurs=EMETTEURS,
        document=txt_f1(graphie),
    )  # fmt: skip


def test_f1_un_iban_a_cheval_sur_deux_mots_sans_rapport_est_rejete():
    d = ligne_f1()
    mots = "BE 68 5390 0754 7034 et BE68 5390 0754"
    rejeter(
        j(d), code=sl.CodeRejet.SOURCE, chemin=CH_IBAN, emetteurs=EMETTEURS,
        document=txt_f1(mots),
    )  # fmt: skip


@pytest.mark.parametrize("comm", [COMM_PLUS, COMM_ETOILES])
def test_f1_une_communication_avec_ses_delimiteurs_passe(comm):
    d = ligne_f1()
    assert valider_sortie(j(d), emetteurs=EMETTEURS, document=txt_f1(comm=comm)) == d


@pytest.mark.parametrize(
    "comm",
    [
        "090/9337/55493",
        "090933755493",
        "090 9337 55493",
        "+++090933755493+++",
        "absente",
    ],
)
def test_f1_une_communication_sans_delimiteurs_ou_absente_est_rejetee(comm):
    d = ligne_f1()
    rejeter(
        j(d), code=sl.CodeRejet.SOURCE, chemin=CH_COMM, emetteurs=EMETTEURS,
        document=txt_f1(comm=comm),
    )  # fmt: skip


def test_f1_un_pdf_n_est_pas_confronte_a_l_iban_ni_a_la_communication():
    d = ligne_f1()
    assert valider_sortie(j(d), emetteurs=EMETTEURS, document=PDF) == d


# --- F2 : horodatages rebatis en UTC canonique ------------------------------


def _invitation_horodatee(debut, fin):
    return invitation_pleine(debut=debut, fin=fin)


@pytest.mark.parametrize(
    "debut,fin",
    [
        ("2024-05-01T08:00:00Z", "2024-05-01T09:00:00Z"),
        ("2024-05-01T08:00:00+00:00", "2024-05-01T09:00:00+00:00"),
        ("2024-05-01T08:00:00-00:00", "2024-05-01T09:00:00-00:00"),
        ("2024-05-01T10:00:00+02:00", "2024-05-01T11:00:00+02:00"),
    ],
    ids=["Z", "plus_zero", "moins_zero", "plus_deux"],
)
def test_f2_un_meme_instant_donne_une_sortie_identique_en_z(debut, fin):
    sortie, _ = rebatir(_invitation_horodatee(debut, fin))
    bloc = sortie["invitation_agenda"]
    assert bloc["debut"] == "2024-05-01T08:00:00Z"
    assert bloc["fin"] == "2024-05-01T09:00:00Z"


def test_f2_les_quatre_graphies_donnent_une_sortie_entiere_identique():
    graphies = [
        ("2024-05-01T08:00:00Z", "2024-05-01T09:00:00Z"),
        ("2024-05-01T08:00:00+00:00", "2024-05-01T09:00:00+00:00"),
        ("2024-05-01T08:00:00-00:00", "2024-05-01T09:00:00-00:00"),
        ("2024-05-01T10:00:00+02:00", "2024-05-01T11:00:00+02:00"),
    ]
    sorties = [rebatir(_invitation_horodatee(*g))[0] for g in graphies]
    assert all(s == sorties[0] for s in sorties)


def test_f2_la_fin_nulle_reste_nulle():
    sortie, _ = rebatir(invitation_pleine(fin=None))
    assert sortie["invitation_agenda"]["fin"] is None
    assert sortie["invitation_agenda"]["debut"] == "2024-05-01T08:00:00Z"


def test_f2_un_changement_de_jour_par_le_decalage_est_reporte_en_utc():
    sortie, _ = rebatir(
        invitation_pleine(
            debut="2024-05-01T01:00:00+02:00", fin="2024-05-01T03:00:00+02:00"
        )
    )
    assert sortie["invitation_agenda"]["debut"] == "2024-04-30T23:00:00Z"
    assert sortie["invitation_agenda"]["fin"] == "2024-05-01T01:00:00Z"


def test_f2_la_sortie_vers_sophia_refuse_un_decalage():
    sortie, _ = rebatir(invitation_pleine())
    sortie["invitation_agenda"]["debut"] = "2024-05-01T10:00:00+02:00"
    with pytest.raises(SortieRejetee):
        sl.verifier_sortie_sophia(sortie, emetteurs=EMETTEURS, comptes=COMPTES)


def test_f2_la_grammaire_horodatage_utc_n_admet_que_z():
    assert sl.HORODATAGE_UTC.motif.fullmatch("2024-05-01T08:00:00Z")
    for mauvais in ("2024-05-01T08:00:00+00:00", "2024-05-01T08:00:00-00:00",
                    "2024-05-01T08:00:00", "2024-05-01T08:00:00z"):  # fmt: skip
        assert not sl.HORODATAGE_UTC.motif.fullmatch(mauvais), mauvais


@pytest.mark.parametrize(
    "champ,valeur",
    [
        ("debut", "0001-01-01T00:00:00+23:59"),
        ("debut", "9999-12-31T23:59:59-23:59"),
        ("fin", "9999-12-31T23:59:59-23:59"),
    ],
)
def test_f2_un_instant_inexprimable_en_utc_est_rejete_en_valeur(champ, valeur):
    modif = {champ: valeur}
    if champ == "debut":
        modif["fin"] = None
    else:
        modif["debut"] = "2024-05-01T10:00:00+02:00"
    rejeter(
        j(doc_invitation(**modif)), code=sl.CodeRejet.VALEUR,
        chemin=f"$.invitation_agenda.{champ}", emetteurs=EMETTEURS,
    )  # fmt: skip


# --- F3 : document sans type admis ------------------------------------------


@pytest.mark.parametrize(
    "document",
    [b"Releve\xff", b"\xff", b"\xc3\x28 texte", bytes(range(256))],
    ids=["txt_octet_ff", "ff_seul", "utf8_invalide", "tous_octets"],
)
@pytest.mark.parametrize("fabrique", [lambda: doc(), ligne_pleine])
def test_f3_un_document_sans_type_admis_est_rejete_en_entree(document, fabrique):
    rejeter(j(fabrique()), code=sl.CodeRejet.ENTREE, chemin="$", emetteurs=EMETTEURS,
            document=document)  # fmt: skip


# --- G1 : journee entiere, date civile locale ---------------------------

CLES_INVITATION = {
    "statut", "debut", "fin", "date_debut", "date_fin", "journee_entiere",
    "organisateur_id", "ref_titre", "ref_lieu",
}  # fmt: skip


def inv_sortie(**modif):
    return rebatir(doc_invitation(**modif))[0]["invitation_agenda"]


def journee(debut, fin=None, **modif):
    return inv_sortie(journee_entiere=True, debut=debut, fin=fin, **modif)


@pytest.mark.parametrize(
    "debut, date",
    [
        ("2026-03-15T00:00:00+01:00", "2026-03-15"),
        ("2026-03-15T00:00:00+05:45", "2026-03-15"),
        ("2026-03-15T00:00:00-10:00", "2026-03-15"),
        ("2026-03-15T00:00:00Z", "2026-03-15"),
    ],
)
def test_une_journee_entiere_a_minuit_local_porte_la_date_civile_locale(debut, date):
    s = journee(debut, "2026-03-16T00:00:00" + debut[19:])
    assert s["date_debut"] == date
    assert s["date_fin"] == "2026-03-16"
    assert s["debut"] is None
    assert s["fin"] is None
    assert s["journee_entiere"] is True


def test_deux_journees_de_dates_locales_differentes_ont_des_sorties_differentes():
    """Kiritimati (+14) le 16 et Honolulu (-10) le 15 : meme instant UTC ou presque."""
    a = journee("2026-03-16T00:00:00+14:00")
    b = journee("2026-03-15T00:00:00-10:00")
    assert a["date_debut"] == "2026-03-16"
    assert b["date_debut"] == "2026-03-15"
    assert a != b


@pytest.mark.parametrize(
    "debut",
    ["2026-03-15T13:37:00+05:45", "2026-03-15T00:00:01+01:00",
     "2026-03-15T23:59:59Z"],
)  # fmt: skip
def test_une_journee_entiere_hors_minuit_local_est_rejetee_sans_rien_ranger(debut):
    d = doc_invitation(journee_entiere=True, debut=debut, fin=None)
    valide = None
    try:
        valide = valider_sortie(j(d), emetteurs=EMETTEURS)
    except SortieRejetee as e:
        assert e.code == sl.CodeRejet.COHERENCE
        assert e.chemin == "$.invitation_agenda.debut"
        return
    pytest.fail(f"accepte : {valide!r}")


def test_une_fin_de_journee_entiere_hors_minuit_local_est_rejetee():
    d = doc_invitation(
        journee_entiere=True,
        debut="2026-03-15T00:00:00+01:00",
        fin="2026-03-16T00:00:01+01:00",
    )
    rejeter(j(d), code=sl.CodeRejet.COHERENCE, chemin="$.invitation_agenda.fin",
            emetteurs=EMETTEURS)  # fmt: skip


def test_une_journee_entiere_sans_fin_est_admise():
    s = journee("2026-03-15T00:00:00+01:00", None)
    assert s["date_debut"] == "2026-03-15"
    assert s["date_fin"] is None
    assert s["fin"] is None


def test_une_journee_entiere_dont_la_fin_egale_le_debut_est_admise():
    s = journee("2026-03-15T00:00:00+01:00", "2026-03-15T00:00:00+01:00")
    assert s["date_debut"] == s["date_fin"] == "2026-03-15"


def test_une_journee_entiere_dont_la_fin_precede_le_debut_en_date_est_rejetee():
    d = doc_invitation(
        journee_entiere=True,
        debut="2026-03-15T00:00:00+01:00",
        fin="2026-03-14T00:00:00+01:00",
    )
    rejeter(j(d), code=sl.CodeRejet.COHERENCE, chemin="$.invitation_agenda.fin",
            emetteurs=EMETTEURS)  # fmt: skip


def test_la_comparaison_des_dates_d_une_journee_entiere_ignore_le_decalage():
    """Instants UTC inverses (15 a +14 precede le 14 a -10), dates dans l'ordre."""
    s = journee("2026-03-14T00:00:00-10:00", "2026-03-15T00:00:00+14:00")
    assert (s["date_debut"], s["date_fin"]) == ("2026-03-14", "2026-03-15")


def test_une_invitation_non_journee_entiere_sort_en_utc_sans_date():
    s = inv_sortie()
    assert s["debut"] == "2024-05-01T08:00:00Z"
    assert s["fin"] == "2024-05-01T09:00:00Z"
    assert s["date_debut"] is None
    assert s["date_fin"] is None
    assert s["journee_entiere"] is False


def test_une_invitation_non_journee_entiere_a_minuit_reste_un_instant_utc():
    s = inv_sortie(debut="2026-03-15T00:00:00+01:00", fin=None)
    assert s["debut"] == "2026-03-14T23:00:00Z"
    assert s["date_debut"] is None


def test_les_memes_cles_sont_presentes_pour_les_deux_formes():
    entiere = journee("2026-03-15T00:00:00+01:00", "2026-03-16T00:00:00+01:00")
    horaire = inv_sortie()
    assert set(entiere) == set(horaire) == CLES_INVITATION
    assert list(entiere) == list(horaire)


# --- F1 : profondeur d'imbrication bornee dans le decodeur strict --------------------

GRAND = 10**7


def _objets_imbriques(niveaux):
    return '{"a":' * niveaux + "1" + "}" * niveaux


def _tableaux_imbriques(niveaux):
    return "[" * niveaux + "]" * niveaux


@pytest.mark.parametrize("fabrique", [_objets_imbriques, _tableaux_imbriques])
def test_f1_la_profondeur_maximale_exacte_est_acceptee(fabrique):
    assert PROFONDEUR_MAX == 64
    assert decoder_strict(fabrique(PROFONDEUR_MAX), GRAND) is not None
    # Octets aussi.
    assert decoder_strict(fabrique(PROFONDEUR_MAX).encode(), GRAND) is not None


@pytest.mark.parametrize("fabrique", [_objets_imbriques, _tableaux_imbriques])
def test_f1_un_niveau_de_plus_est_refuse_au_chemin_racine(fabrique):
    with pytest.raises(SortieRejetee) as info:
        decoder_strict(fabrique(PROFONDEUR_MAX + 1), GRAND)
    assert info.value.code is CodeRejet.JSON
    assert info.value.chemin == "$"


def test_f1_la_profondeur_compte_objets_et_tableaux_ensemble():
    # 32 objets entrelaces de 32 tableaux = 64 : accepte ; un de plus : refuse.
    def entrelace(niveaux):
        ouvre = "".join('{"a":' if i % 2 == 0 else "[" for i in range(niveaux))
        ferme = "".join("}" if i % 2 == 0 else "]" for i in reversed(range(niveaux)))
        return ouvre + "1" + ferme

    assert decoder_strict(entrelace(PROFONDEUR_MAX), GRAND) is not None
    with pytest.raises(SortieRejetee):
        decoder_strict(entrelace(PROFONDEUR_MAX + 1), GRAND)


def test_f1_la_profondeur_se_mesure_aussi_sous_un_objet_large():
    # Un objet large et plat ne compte pas ; le chemin profond est dans une branche.
    large = (
        "[" + ",".join(["1"] * 5000) + "," + _tableaux_imbriques(PROFONDEUR_MAX) + "]"
    )
    # Racine = 1 niveau + 64 = 65 : refuse.
    with pytest.raises(SortieRejetee):
        decoder_strict(large, GRAND)
    plat = (
        "["
        + ",".join(["1"] * 5000)
        + ","
        + _tableaux_imbriques(PROFONDEUR_MAX - 1)
        + "]"
    )
    assert decoder_strict(plat, GRAND) is not None


@pytest.mark.parametrize("fabrique", [_objets_imbriques, _tableaux_imbriques])
@pytest.mark.parametrize("niveaux", [1_000, 100_000])
def test_f1_une_imbrication_extreme_est_refusee_sans_recursion_error(fabrique, niveaux):
    # SortieRejetee seule : jamais RecursionError, ni MemoryError.
    with pytest.raises(SortieRejetee) as info:
        decoder_strict(fabrique(niveaux), GRAND)
    assert info.value.code is CodeRejet.JSON
    assert info.value.chemin == "$"


def test_f1_la_sortie_lecteur_legitime_passe_toujours():
    brut = j(doc_ligne())
    assert decoder_strict(brut, TAILLE_MAX) == json.loads(brut)
    valider_sortie(brut)
