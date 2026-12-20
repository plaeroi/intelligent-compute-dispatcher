import time

from icd.contracts import JobDefinition, RetryPolicy
from icd.contracts import JobStatus as S
from icd.dispatcher import Dispatcher


def prepare_retry(dispatcher, job):
    dispatcher.submit(job)
    for state in (S.ADMITTED, S.STARTING, S.RUNNING, S.RETRY_WAIT):
        dispatcher.store.transition(job.id, state, "RETRY_RECOVERY_SETUP")


def test_restart_preserves_remaining_backoff_and_is_idempotent(tmp_path):
    ready = time.time() + 3600
    job = JobDefinition(
        id="waiting", workload="primes", retry=RetryPolicy(max_attempts=2)
    )
    with Dispatcher(tmp_path) as dispatcher:
        prepare_retry(dispatcher, job)
        with dispatcher.store.connection:
            dispatcher.store.connection.execute(
                "UPDATE jobs SET retry_not_before=? WHERE id=?", (ready, job.id)
            )
    for _ in range(2):
        with Dispatcher(tmp_path) as reopened:
            assert reopened.status(job.id)["status"] == "RETRY_WAIT"
            assert reopened.status(job.id)["retry_not_before"] == ready
            assert reopened._retry_at[job.id] - time.monotonic() > 3500
            assert len(reopened.events(job.id)) == 6


def test_expired_retry_is_resolved_during_recovery(tmp_path):
    job = JobDefinition(id="expired", workload="primes", deadline_unix=1)
    with Dispatcher(tmp_path) as dispatcher:
        prepare_retry(dispatcher, job)
    with Dispatcher(tmp_path) as reopened:
        assert reopened.status(job.id)["status"] == "TIMED_OUT"
        assert reopened.metrics()["attempts"] == []


def test_v3_migration_preserves_existing_jobs(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes", backend="thread"))
        dispatcher.run_until_idle()
        with dispatcher.store.connection:
            dispatcher.store.connection.execute(
                "ALTER TABLE jobs DROP COLUMN retry_not_before"
            )
            dispatcher.store.connection.execute("PRAGMA user_version=3")
    with Dispatcher(tmp_path) as migrated:
        assert (
            migrated.store.connection.execute("PRAGMA user_version").fetchone()[0] == 6
        )
        assert migrated.status(job_id)["retry_not_before"] is None
        assert migrated.result(job_id)["primes"]


def test_completed_attempt_persists_retry_wake_time(tmp_path):
    from icd.execution import ExecutionResult

    job = JobDefinition(
        id="retry-result",
        workload="primes",
        retry=RetryPolicy(max_attempts=2, backoff_seconds=120),
    )
    with Dispatcher(tmp_path) as dispatcher:
        dispatcher.submit(job)
        for state in (S.ADMITTED, S.STARTING, S.RUNNING):
            dispatcher.store.transition(job.id, state, "SETUP")
        dispatcher.scheduler.states[job.id] = S.RUNNING
        with dispatcher.store.transaction():
            dispatcher.store.connection.execute(
                "INSERT INTO attempts(job_id,number,started,status) VALUES (?,1,?,'RUNNING')",
                (job.id, time.time()),
            )
        dispatcher._complete(job, 1, ExecutionResult(S.TIMED_OUT, None, 0.01))
        ready = dispatcher.status(job.id)["retry_not_before"]
        assert ready > time.time() + 119
    with Dispatcher(tmp_path) as reopened:
        assert reopened.status(job.id)["retry_not_before"] == ready
        assert reopened.status(job.id)["status"] == "RETRY_WAIT"
