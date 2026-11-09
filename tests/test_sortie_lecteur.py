"""Contrat de sortie du Lecteur : cas valides, bancs hostiles, rejet sans extrait."""

import copy
import json
import re
import traceback

import pytest

from sophia import sortie_lecteur as sl
from sophia.sortie_lecteur import TAILLE_MAX, SortieRejetee, valider_sortie

TEMOIN = "TEMOIN_a7Q9zx"
HASH = "ab" * 32
EMETTEURS = {"banque_1", "fournisseur_2"}

AUTRE = {
    "type_document": "autre",
    "langue": "fr",
    "categorie": None,
    "emetteur_id": None,
    "date_document": None,
    "ref_texte": None,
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
    "ref_libelle": HASH,
}
INVITATION = {
    "statut": "demande",
    "debut": "2024-05-01T10:00:00+02:00",
    "fin": "2024-05-01T11:00:00+02:00",
    "journee_entiere": False,
    "organisateur_id": "fournisseur_2",
    "ref_titre": HASH,
    "ref_lieu": None,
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
        ref_libelle=None,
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
    rejeter("﻿" + j(AUTRE))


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
        ("ref_libelle", HASH),
    ],
)
@pytest.mark.parametrize("suffixe", ["\n", "\r\n", " ", "\t", "\x00", " "])
def test_un_suffixe_apres_une_valeur_a_grammaire_est_rejete(champ, bon, suffixe):
    rejeter(j(doc_ligne(**{champ: bon + suffixe})), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc_ligne(**{champ: suffixe + bon})), code=sl.CodeRejet.VALEUR)


@pytest.mark.parametrize("suffixe", ["\n", " "])
def test_un_suffixe_apres_date_horodatage_ref_est_rejete(suffixe):
    rejeter(j(doc(date_document="2024-02-29" + suffixe)), code=sl.CodeRejet.VALEUR)
    rejeter(j(doc(ref_texte=HASH + suffixe)), code=sl.CodeRejet.VALEUR)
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
        ("ref_libelle", "０" * 64),
        ("ref_libelle", "٠" * 64),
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


def test_une_ref_non_hexadecimale_minuscule_est_rejetee():
    for ref in ("AB" * 32, "ab" * 31, "ab" * 33, "g" * 64, TEMOIN):
        rejeter(j(doc(ref_texte=ref)), code=sl.CodeRejet.VALEUR)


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
    }  # fmt: skip


def test_sortie_rejetee_est_une_value_error():
    assert issubclass(SortieRejetee, ValueError)


# --- introspection du schema -------------------------------------------

TYPES_AUTORISES = (
    sl.Objet,
    sl.Enumeration,
    sl.Grammaire,
    sl.EntierBorne,
    sl.Booleen,
    sl.IdentifiantLocal,
    sl.ListeBornee,
)
NOMS_DE_TEXTE_LIBRE = {
    "commentaire", "resume", "texte", "libelle", "titre", "lieu", "description",
    "note", "message", "contenu", "extrait", "citation", "nom", "url", "email",
    "mail", "adresse", "corps", "objet", "sujet",
}  # fmt: skip


def noeuds(noeud, chemin="$"):
    yield chemin, noeud
    if isinstance(noeud, sl.Objet):
        for nom, champ in noeud.champs.items():
            assert isinstance(champ, sl.Champ), f"{chemin}.{nom}"
            assert isinstance(champ.nullable, bool)
            yield from noeuds(champ.type, f"{chemin}.{nom}")
    if isinstance(noeud, sl.ListeBornee):
        yield from noeuds(noeud.element, f"{chemin}[]")


def test_le_schema_est_un_objet_ferme_de_noeuds_autorises():
    assert isinstance(sl.SCHEMA_LECTEUR, sl.Objet)
    tous = list(noeuds(sl.SCHEMA_LECTEUR))
    assert len(tous) > 20
    for chemin, noeud in tous:
        assert type(noeud) in TYPES_AUTORISES, chemin


def test_aucun_noeud_ne_peut_porter_de_texte_libre():
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        assert type(noeud) not in (str, dict, list, object, type(None)), chemin


def test_aucun_champ_n_a_un_nom_de_texte_libre():
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        if isinstance(noeud, sl.Objet):
            assert not set(noeud.champs) & NOMS_DE_TEXTE_LIBRE, chemin


def test_toute_reference_a_un_texte_tiers_est_une_empreinte_et_porte_le_prefixe_ref():
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        if isinstance(noeud, sl.Objet):
            for nom, champ in noeud.champs.items():
                if nom.startswith("ref_"):
                    assert isinstance(champ.type, sl.Grammaire), chemin
                    assert champ.type.motif.fullmatch(HASH), chemin
                    assert not champ.type.motif.fullmatch(HASH + "0"), chemin


def test_les_enumerations_sont_finies_et_non_vides():
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        if isinstance(noeud, sl.Enumeration):
            assert 0 < len(noeud.valeurs) < 50, chemin
            assert all(type(v) is str and v for v in noeud.valeurs), chemin


def test_les_entiers_sont_bornes_des_deux_cotes():
    trouves = 0
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        if isinstance(noeud, sl.EntierBorne):
            trouves += 1
            assert type(noeud.minimum) is int and type(noeud.maximum) is int
            assert noeud.minimum <= noeud.maximum
            assert abs(noeud.minimum) < 10**15 and abs(noeud.maximum) < 10**15
    assert trouves >= 1


def test_les_listes_sont_bornees_et_d_enumeration_et_sans_place_pour_un_doublon():
    trouvees = 0
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        if isinstance(noeud, sl.ListeBornee):
            trouvees += 1
            assert isinstance(noeud.element, sl.Enumeration), chemin
            assert type(noeud.maximum) is int and 0 <= noeud.maximum <= len(
                noeud.element.valeurs
            )
    assert trouvees >= 1


@pytest.mark.parametrize("lettre", ["a", "A", "0", "_", " ", "\n", "é", "٠", "０"])
def test_aucune_grammaire_n_accepte_une_chaine_longue_quelconque(lettre):
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
        if isinstance(noeud, sl.Grammaire):
            for n in (1, 40, 200, 2000):
                assert noeud.motif.fullmatch(lettre * n) is None, chemin


def test_chaque_grammaire_est_ascii_et_nommee():
    for chemin, noeud in noeuds(sl.SCHEMA_LECTEUR):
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


def test_les_champs_obligatoires_du_schema_sont_ceux_du_contrat():
    assert set(sl.SCHEMA_LECTEUR.champs) == set(AUTRE)
    assert set(sl.LIGNE_BANCAIRE.champs) == set(LIGNE)
    assert set(sl.INVITATION_AGENDA.champs) == set(INVITATION)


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
