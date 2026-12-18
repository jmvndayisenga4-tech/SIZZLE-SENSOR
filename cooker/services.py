"""Load / advance / save a user's cooker safely.

``open_cooker`` is the only door to a cooker's state. It
  1. takes an in-process lock for that cooker (so a phone and a laptop polling at
     the same time cannot both advance and overwrite each other),
  2. opens a transaction with ``select_for_update`` (the same guarantee across
     several worker processes on PostgreSQL),
  3. replays the elapsed real time, lets the caller read/command the simulator,
  4. books every cook that ended (cost at the REG tariff) and saves the new state if anything changed.
"""
import os
import threading
from contextlib import contextmanager

from django.db import connection, transaction
from django.utils import timezone

from .models import Cooker
from .simulator import SmartCooker

_locks = {}
_guard = threading.Lock()

# A cooker that is only being watched (polled) is written to the database at most this often (seconds).
# Its state is rebuilt from the last saved state + the real time that passed, so nothing is lost.
SAVE_EVERY = float(os.environ.get("COOKER_SAVE_EVERY", "15"))


_sqlite_lock = threading.Lock()


def _lock_for(pk):
    # SQLite allows one writer at a time, so on SQLite every cooker shares ONE lock
    # (writes take milliseconds). Other databases lock per cooker (+ select_for_update).
    if connection.vendor == "sqlite":
        return _sqlite_lock
    with _guard:
        lock = _locks.get(pk)
        if lock is None:
            lock = _locks[pk] = threading.Lock()
        return lock


class Handle:
    def __init__(self, obj, sim, dirty):
        self.obj = obj
        self.sim = sim
        self.dirty = dirty      # set True after changing the simulator

    def settle(self):
        """Write cooks that have ended since the last call to the database, priced at the REG tariff."""
        cooks = self.sim.finished_cooks
        if not cooks:
            return
        from .tariff import record_cook

        for d in list(cooks):
            record_cook(self.obj, d)
        self.sim.booked = int(getattr(self.sim, "booked", 0)) + len(cooks)
        self.sim.finished_cooks = []
        self.dirty = True


@contextmanager
def open_cooker(user, pk):
    """Yield a Handle for ``user``'s cooker ``pk``. Raises Cooker.DoesNotExist if not theirs."""
    with _open(pk, owner=user) as handle:
        yield handle


@contextmanager
def open_cooker_readonly(user, pk):
    """For polling (page refreshes, the My cookers list): no lock, no transaction and normally no write.

    That is 1 database query instead of 4+ (and no waiting behind other requests). If something has to be
    written (a cook just ended and must be billed, or the periodic save is due) it falls back to
    ``open_cooker``, which does it safely under the lock. Never use this to change the cooker.
    """
    obj = Cooker.objects.get(pk=pk, owner=user)
    sim = SmartCooker.from_dict(obj.state_data)
    sim.advance()
    due = (timezone.now() - obj.updated_at).total_seconds() >= SAVE_EVERY
    if sim.finished_cooks or due:
        with _open(pk, owner=user) as handle:
            yield handle
        return
    yield Handle(obj, sim, False)


@contextmanager
def open_cooker_by_key(pk, key):
    """Same, for a device (the solar-cell sensor) that proves itself with the cooker's device key."""
    if not key:
        raise Cooker.DoesNotExist
    with _open(pk, device_key=key) as handle:
        yield handle


@contextmanager
def _open(pk, **lookup):
    with _lock_for(pk):
        with transaction.atomic():
            obj = Cooker.objects.select_for_update().get(pk=pk, **lookup)
            sim = SmartCooker.from_dict(obj.state_data)
            handle = Handle(obj, sim, sim.advance())
            handle.settle()
            yield handle
            handle.settle()
            if handle.dirty:
                obj.state_data = sim.to_dict()
                obj.save(update_fields=["state_data", "updated_at"])


def new_state():
    return SmartCooker().to_dict()
