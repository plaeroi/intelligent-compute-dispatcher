import time

from icd.contracts import JobDefinition, ResourceRequest
from icd.contracts import JobStatus as S
from icd.dispatcher import Dispatcher
from icd.scheduler import Scheduler


def test_expired_queue_never_reserves_capacity():
    scheduler = Scheduler(ResourceRequest())
    job = JobDefinition(workload="primes", deadline_unix=1)
    scheduler.submit(job)
    assert scheduler.admit() is None
    assert scheduler.states[job.id] == S.TIMED_OUT
    assert scheduler.ledger.used.slots == 0


def test_dependency_blocked_job_deadline_persists_without_attempt(tmp_path):
    with Dispatcher(tmp_path, capacity=ResourceRequest(1, 128, 1)) as dispatcher:
        prerequisite = dispatcher.submit(
            JobDefinition(workload="primes", backend="thread")
        )
        child = dispatcher.submit(
            JobDefinition(
                workload="primes", dependencies=(prerequisite,), deadline_unix=1
            )
        )
        dispatcher.run_until_idle()
        assert dispatcher.status(child)["status"] == "TIMED_OUT"
        assert all(a["job_id"] != child for a in dispatcher.metrics()["attempts"])
        assert any(
            e["reason"] == "GLOBAL_DEADLINE_EXCEEDED" for e in dispatcher.events(child)
        )
    with Dispatcher(tmp_path) as reopened:
        assert reopened.status(child)["status"] == "TIMED_OUT"


def test_retry_wait_expires_before_long_backoff(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes", deadline_unix=1))
        for state in (S.ADMITTED, S.STARTING, S.RUNNING, S.RETRY_WAIT):
            dispatcher.store.transition(job_id, state, "SETUP_RETRY")
        dispatcher.scheduler.states[job_id] = S.RETRY_WAIT
        dispatcher._retry_at[job_id] = time.monotonic() + 3600
        # Expiry is inspected before backoff, without running the long wait.
        dispatcher._expire_waiting()
        assert dispatcher.status(job_id)["status"] == "TIMED_OUT"
        assert job_id not in dispatcher._retry_at
