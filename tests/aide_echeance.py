"""Aide de tests partagee : une echeance (`SIGALRM`) autour d'un appel qui pourrait bloquer.

Une ouverture qui bloque (FIFO sans ecrivain) fait rougir le banc au lieu de le
suspendre. Importee par `test_sorties.py` et `test_magasin.py`.
"""

import contextlib
import signal

DELAI = 5.0


class Bloque(BaseException):
    """L'echeance est tombee : l'appel teste ne revenait pas."""


@contextlib.contextmanager
def echeance(secondes: float = DELAI):
    def lever(*_):
        raise Bloque("appel bloque au-dela de l'echeance")

    ancien = signal.signal(signal.SIGALRM, lever)
    signal.setitimer(signal.ITIMER_REAL, secondes)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, ancien)
