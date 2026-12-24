"""Verrou des données, partagé par tous les processus (site web, commandes en ligne, cron).

Un verrou de fichier (`flock` sur donnees/.verrou) sérialise les écritures entre processus ;
un verrou de thread fait de même à l'intérieur du serveur web. Réentrant dans un même thread.
"""
from __future__ import annotations

import fcntl
import threading
import time
from contextlib import contextmanager

from .config import Chemins

_local = threading.local()
_thread = threading.Lock()


class VerrouOccupe(RuntimeError):
    """Le verrou n'a pas pu être obtenu dans le délai imparti."""


@contextmanager
def verrou_donnees(chemins: Chemins, delai: float = 30.0):
    if getattr(_local, "profondeur", 0):  # déjà tenu par ce thread
        _local.profondeur += 1
        try:
            yield
        finally:
            _local.profondeur -= 1
        return
    if not _thread.acquire(timeout=delai):
        raise VerrouOccupe("Une autre modification est en cours, réessayez dans un instant.")
    try:
        chemins.donnees.mkdir(parents=True, exist_ok=True)
        with open(chemins.donnees / ".verrou", "a+") as f:
            fin = time.monotonic() + delai
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > fin:
                        raise VerrouOccupe("Une autre modification est en cours, réessayez dans un instant.")
                    time.sleep(0.05)
            _local.profondeur = 1
            try:
                yield
            finally:
                _local.profondeur = 0
                fcntl.flock(f, fcntl.LOCK_UN)
    finally:
        _thread.release()
