"""`sophia.lecture.lire_regulier` : fichier regulier, borne, sans blocage."""

import os
import signal
import threading

import pytest

from sophia.lecture import lire_regulier

LIMITE = 100


def test_un_fichier_regulier_est_lu(tmp_path):
    f = tmp_path / "f"
    f.write_text("bonjour é", encoding="utf-8")
    assert lire_regulier(f, LIMITE) == "bonjour é"


def test_un_fichier_vide_est_lu(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"")
    assert lire_regulier(f, LIMITE) == ""


def test_un_fichier_a_la_limite_passe(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"a" * LIMITE)
    assert lire_regulier(f, LIMITE) == "a" * LIMITE


def test_un_fichier_a_la_limite_plus_un_est_refuse(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"a" * (LIMITE + 1))
    with pytest.raises(ValueError):
        lire_regulier(f, LIMITE)


def test_un_lien_vers_un_regulier_est_suivi(tmp_path):
    cible = tmp_path / "cible"
    cible.write_text("ok")
    lien = tmp_path / "lien"
    lien.symlink_to(cible)
    assert lire_regulier(lien, LIMITE) == "ok"


def test_un_utf8_invalide_leve_une_valueerror(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError):
        lire_regulier(f, LIMITE)


def test_un_fifo_est_refuse_sans_blocage(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    resultat = []

    def lire():
        try:
            lire_regulier(fifo, LIMITE)
        except (ValueError, OSError) as erreur:
            resultat.append(erreur)

    fil = threading.Thread(target=lire, daemon=True)
    fil.start()
    fil.join(5)
    if fil.is_alive():
        pytest.fail("lire_regulier bloque sur un FIFO sans ecrivain")
    assert len(resultat) == 1 and isinstance(resultat[0], ValueError)


def test_un_lien_vers_dev_zero_est_refuse_sans_lecture_sans_fin(tmp_path):
    lien = tmp_path / "zero"
    lien.symlink_to("/dev/zero")
    signal.alarm(10)
    try:
        with pytest.raises((ValueError, OSError)):
            lire_regulier(lien, LIMITE)
    finally:
        signal.alarm(0)


def test_un_repertoire_est_refuse(tmp_path):
    with pytest.raises((OSError, ValueError)):
        lire_regulier(tmp_path, LIMITE)


def test_un_fichier_absent_leve_oserror(tmp_path):
    with pytest.raises(OSError):
        lire_regulier(tmp_path / "absent", LIMITE)
