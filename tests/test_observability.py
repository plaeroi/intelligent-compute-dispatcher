import threading

from icd.contracts import JobDefinition
from icd.dispatcher import Dispatcher


def test_inline_backend_uses_dispatching_thread(tmp_path, monkeypatch):
    import icd.dispatcher as module

    original = module.execute
    observed = []

    def observe(*args):
        observed.append(threading.get_ident())
        return original(*args)

    monkeypatch.setattr(module, "execute", observe)
    with Dispatcher(tmp_path) as dispatcher:
        dispatcher.submit(JobDefinition(workload="primes", backend="inprocess"))
        dispatcher.run_until_idle()
    assert observed == [threading.get_ident()]


def test_attempt_measurements_and_worker_identity_persist(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes"))
        dispatcher.run_until_idle()
        metrics = dispatcher.metrics()
        attempt = metrics["attempts"][0]
        assert attempt["queue_wait_seconds"] >= 0
        assert attempt["scheduling_seconds"] >= 0
        assert attempt["startup_seconds"] >= 0
        assert attempt["computation_seconds"] >= 0
        assert attempt["cleanup_seconds"] >= 0
        assert attempt["queue_wait_estimated"] is False
        worker = dispatcher.workers()["items"][0]
        assert worker["health"] == "EXITED"
        assert worker["process_id"] > 0
        assert worker["job_id"] == job_id
    with Dispatcher(tmp_path) as reopened:
        assert reopened.workers()["items"][0]["process_id"] == worker["process_id"]
