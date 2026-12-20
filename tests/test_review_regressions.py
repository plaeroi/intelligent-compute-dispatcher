import sqlite3
import threading

import pytest

from icd.contracts import JobDefinition, ResourceRequest
from icd.contracts import JobStatus as S
from icd.dispatcher import Dispatcher


def test_shutdown_signals_and_releases_owner_even_if_journal_fails(
    tmp_path, monkeypatch
):
    dispatcher = Dispatcher(tmp_path)
    event = threading.Event()
    dispatcher._cancels["active"] = event
    dispatcher.scheduler.states["active"] = S.RUNNING

    def unavailable(*args):
        raise sqlite3.OperationalError("injected storage failure")

    monkeypatch.setattr(dispatcher, "_move", unavailable)
    try:
        dispatcher.close()
    except sqlite3.OperationalError:
        pass
    dispatcher.close()
    assert event.is_set()
    assert dispatcher.store._owner.closed
    with Dispatcher(tmp_path):
        pass


def test_capacity_reduction_checks_aggregate_reservations(tmp_path):
    with Dispatcher(tmp_path, capacity=ResourceRequest(4, 1024, 4)) as dispatcher:
        for _ in range(2):
            dispatcher.submit(
                JobDefinition(workload="primes", resources=ResourceRequest(2, 256, 1))
            )
        dispatcher.scheduler.admit()
        dispatcher.scheduler.admit()
        before = dispatcher.settings()
        with pytest.raises(ValueError, match="CAPACITY_IN_USE"):
            dispatcher.configure(
                {"capacity": {"cpu_cores": 2, "memory_mb": 512, "slots": 2}}
            )
        assert dispatcher.settings() == before
