"""Inject failures at real SQLite/artifact boundaries, not scheduler mocks."""

import sqlite3

import pytest

from icd.contracts import JobDefinition, ResourceRequest, RetryPolicy
from icd.contracts import JobStatus as S
from icd.dispatcher import Dispatcher
from icd.persistence import Store


def test_nested_transition_does_not_commit_outer_transaction(tmp_path):
    store = Store(tmp_path)
    try:
        job = JobDefinition(workload="primes")
        store.add(job)
        with pytest.raises(RuntimeError, match="interrupted"):
            with store.transaction():
                store.transition(job.id, S.VALIDATED, "VALID")
                raise RuntimeError("interrupted")
        assert store.jobs()[0]["status"] == "CREATED"
        assert store.events(job.id) == []
    finally:
        store.close()


def test_submission_failure_rolls_back_the_whole_job(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        dispatcher.store.connection.execute("""CREATE TRIGGER reject_queue
            BEFORE UPDATE OF status ON jobs WHEN NEW.status='QUEUED'
            BEGIN SELECT RAISE(ABORT, 'injected queue failure'); END""")
        job = JobDefinition(id="not-committed", workload="primes")
        with pytest.raises(sqlite3.IntegrityError):
            dispatcher.submit(job)
        assert dispatcher.jobs() == []
        assert job.id not in dispatcher.scheduler.jobs
        assert dispatcher.store.events(job.id) == []


def test_artifact_failure_finishes_job_and_releases_resources(tmp_path, monkeypatch):
    with Dispatcher(tmp_path, capacity=ResourceRequest(1, 128, 1)) as dispatcher:
        original = dispatcher.artifacts.put_json
        calls = 0

        def fail_first(value):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("injected artifact disk failure")
            return original(value)

        monkeypatch.setattr(dispatcher.artifacts, "put_json", fail_first)
        failed = dispatcher.submit(JobDefinition(workload="primes", backend="thread"))
        following = dispatcher.submit(
            JobDefinition(workload="primes", backend="thread")
        )
        dispatcher.run_until_idle()
        assert dispatcher.status(failed)["status"] == "FAILED"
        assert dispatcher.status(failed)["output_hash"] is None
        assert dispatcher.provenance(failed)["error"] == "ARTIFACT_PUBLICATION_FAILED"
        assert dispatcher.status(following)["status"] == "SUCCEEDED"
        assert dispatcher.scheduler.ledger.used.slots == 0


def test_failed_result_commit_never_publishes_partial_metadata(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes", backend="thread"))
        dispatcher.store.connection.execute("""CREATE TRIGGER reject_success
            BEFORE INSERT ON events WHEN NEW.target='SUCCEEDED'
            BEGIN SELECT RAISE(ABORT, 'injected commit failure'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            dispatcher.run_until_idle()
        row = dispatcher.status(job_id)
        assert row["status"] == "RUNNING"
        assert row["output_hash"] is None
        assert row["provenance"] is None
        assert (
            dispatcher.store.connection.execute(
                "SELECT ended FROM attempts"
            ).fetchone()[0]
            is None
        )
        assert (
            dispatcher.store.connection.execute(
                "SELECT COUNT(*) FROM attempt_provenance"
            ).fetchone()[0]
            == 0
        )
        assert dispatcher.scheduler.ledger.used.slots == 0
        with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
            dispatcher.run_until_idle()
        with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
            dispatcher.submit(JobDefinition(workload="primes"))
    with Dispatcher(tmp_path) as recovered:
        assert recovered.status(job_id)["status"] == "FAILED"
        assert recovered.status(job_id)["output_hash"] is None


def test_interrupted_cancellation_recovery_never_reexecutes(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(
            JobDefinition(workload="primes", retry=RetryPolicy(max_attempts=3))
        )
        for state in (S.ADMITTED, S.STARTING, S.RUNNING, S.CANCELLING, S.RECOVERING):
            dispatcher.store.transition(job_id, state, "SIMULATED_CRASH")
    with Dispatcher(tmp_path) as recovered:
        assert recovered.status(job_id)["status"] == "CANCELLED"
        recovered.run_until_idle()
        assert recovered.metrics()["attempts"] == []


def test_failed_admission_never_starts_or_partially_records_attempt(
    tmp_path, monkeypatch
):
    import icd.dispatcher as module

    calls = []
    monkeypatch.setattr(module, "execute", lambda *args: calls.append(args))
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes"))
        dispatcher.store.connection.execute("""CREATE TRIGGER reject_start
            BEFORE UPDATE OF status ON jobs WHEN NEW.status='STARTING'
            BEGIN SELECT RAISE(ABORT, 'injected start failure'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            dispatcher.run_until_idle()
        assert calls == []
        assert dispatcher.status(job_id)["status"] == "QUEUED"
        assert (
            dispatcher.store.connection.execute(
                "SELECT COUNT(*) FROM attempts"
            ).fetchone()[0]
            == 0
        )
        assert (
            dispatcher.store.connection.execute(
                "SELECT COUNT(*) FROM decisions"
            ).fetchone()[0]
            == 0
        )
        assert dispatcher.scheduler.ledger.used.slots == 0


def test_nested_failure_can_be_caught_without_losing_outer_work(tmp_path):
    store = Store(tmp_path)
    try:
        job = JobDefinition(workload="primes")
        with store.transaction():
            store.add(job)
            with pytest.raises(RuntimeError):
                with store.transaction():
                    store.transition(job.id, S.VALIDATED, "WILL_ROLL_BACK")
                    raise RuntimeError("rollback savepoint")
            assert store.jobs()[0]["status"] == "CREATED"
            store.transition(job.id, S.VALIDATED, "COMMITTED")
        assert [e["reason"] for e in store.events(job.id)] == ["COMMITTED"]
    finally:
        store.close()


def test_commit_failure_rolls_back_state_and_events(tmp_path):
    store = Store(tmp_path)
    try:
        job = JobDefinition(workload="primes")
        store.add(job)

        def deny_commit(action, value, *args):
            if action == sqlite3.SQLITE_TRANSACTION and value == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        store.connection.set_authorizer(deny_commit)
        with pytest.raises(sqlite3.DatabaseError):
            with store.transaction():
                store.transition(job.id, S.VALIDATED, "UNCOMMITTED")
        store.connection.set_authorizer(None)
        assert store.jobs()[0]["status"] == "CREATED"
        assert store.events(job.id) == []
    finally:
        store.close()


def test_commit_failure_cancels_and_releases_other_active_workers(
    tmp_path, monkeypatch
):
    import threading

    import icd.dispatcher as module
    from icd.execution import ExecutionResult

    other_started = threading.Event()

    def controlled(job, cancel, started):
        started.set()
        if job.id == "first":
            assert other_started.wait(5)
            return ExecutionResult(S.SUCCEEDED, {"ok": True}, 0.01)
        other_started.set()
        assert cancel.wait(5)
        return ExecutionResult(S.CANCELLED, None, 0.01)

    monkeypatch.setattr(module, "execute", controlled)
    with Dispatcher(tmp_path, capacity=ResourceRequest(2, 256, 2)) as dispatcher:
        for job_id in ("first", "other"):
            dispatcher.submit(JobDefinition(id=job_id, workload="primes"))
        dispatcher.store.connection.execute("""CREATE TRIGGER reject_success
            BEFORE INSERT ON events WHEN NEW.target='SUCCEEDED'
            BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            dispatcher.run_until_idle()
        assert dispatcher.scheduler.ledger.used.slots == 0
        assert dispatcher._cancels == {}


def test_executor_startup_failure_is_a_bounded_retryable_attempt(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import icd.dispatcher as module

    class BrokenPool(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            raise RuntimeError("injected executor startup failure")

    monkeypatch.setattr(module, "ThreadPoolExecutor", BrokenPool)
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(
            JobDefinition(
                workload="primes", retry=RetryPolicy(max_attempts=2, backoff_seconds=0)
            )
        )
        dispatcher.run_until_idle()
        assert dispatcher.status(job_id)["status"] == "FAILED"
        assert len(dispatcher.metrics()["attempts"]) == 2
        assert dispatcher.provenance(job_id)["error"] == "WORKER_START_FAILED"
        assert not any(e["target"] == "RUNNING" for e in dispatcher.events(job_id))
        assert dispatcher.scheduler.ledger.used.slots == 0


@pytest.mark.parametrize("committed", [False, True])
def test_actual_process_exit_at_transaction_boundary(tmp_path, committed):
    import subprocess
    import sys

    script = """
import os,sys
from pathlib import Path
from icd.persistence import Store
from icd.contracts import JobDefinition, JobStatus as S
store=Store(Path(sys.argv[1]))
with store.transaction():
    store.add(JobDefinition(id="crash-job",workload="primes"))
    store.transition("crash-job",S.VALIDATED,"VALID")
    store.transition("crash-job",S.QUEUED,"QUEUED")
    if sys.argv[2]=="before":
        os._exit(23)
os._exit(23)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(tmp_path),
            "after" if committed else "before",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 23, result.stderr
    reopened = Store(tmp_path)
    try:
        if committed:
            assert reopened.jobs()[0]["status"] == "QUEUED"
            assert [e["target"] for e in reopened.events("crash-job")] == [
                "VALIDATED",
                "QUEUED",
            ]
        else:
            assert reopened.jobs() == []
            assert reopened.events("crash-job") == []
    finally:
        reopened.close()


@pytest.mark.parametrize("cancelled", [False, True])
def test_failed_recovery_rolls_back_all_of_its_job_changes(tmp_path, cancelled):
    target = "CANCELLED" if cancelled else "FAILED"
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes"))
        for state in (S.ADMITTED, S.STARTING, S.RUNNING):
            dispatcher.store.transition(job_id, state, "CRASH_SETUP")
        if cancelled:
            dispatcher.store.transition(job_id, S.CANCELLING, "CANCEL_BEFORE_CRASH")
        with dispatcher.store.transaction():
            dispatcher.store.connection.execute(
                "INSERT INTO attempts(job_id,number,started,status) VALUES (?,1,0,'RUNNING')",
                (job_id,),
            )
            dispatcher.store.connection.execute(f"""CREATE TRIGGER reject_recovery
                BEFORE INSERT ON events WHEN NEW.target='{target}'
                BEGIN SELECT RAISE(ABORT, 'injected recovery failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        Dispatcher(tmp_path)
    with sqlite3.connect(tmp_path / "state.db") as connection:
        assert connection.execute("SELECT status FROM jobs").fetchone()[0] == (
            "CANCELLING" if cancelled else "RUNNING"
        )
        assert connection.execute("SELECT ended FROM attempts").fetchone()[0] is None
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM events WHERE target='RECOVERING'"
            ).fetchone()[0]
            == 0
        )
        connection.execute("DROP TRIGGER reject_recovery")
    with Dispatcher(tmp_path) as recovered:
        assert recovered.status(job_id)["status"] == target
