import pytest

from icd.artifacts import ArtifactStore
from icd.contracts import JobDefinition, JobStatus, ResourceRequest
from icd.dispatcher import Dispatcher


def test_artifact_integrity_and_paths(tmp_path):
    store = ArtifactStore(tmp_path)
    ref = store.put_json({"value": 42})
    assert store.read_json(ref["sha256"]) == {"value": 42}
    assert store.put_json({"value": 42}) == ref
    with pytest.raises(ValueError):
        store.read_json("../secret")
    path = tmp_path / ref["sha256"][:2] / ref["sha256"]
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="INTEGRITY"):
        store.read_json(ref["sha256"])


def test_sdk_durable_execution_and_reopen(tmp_path):
    with Dispatcher(tmp_path, capacity=ResourceRequest(2, 256, 2)) as dispatcher:
        first = dispatcher.submit(
            JobDefinition(workload="primes", parameters={"limit": 10})
        )
        second = dispatcher.submit(
            JobDefinition(workload="integration", dependencies=(first,))
        )
        dispatcher.run_until_idle()
        assert dispatcher.status(first)["status"] == "SUCCEEDED"
        assert dispatcher.result(first) == {"primes": [2, 3, 5, 7]}
        assert dispatcher.status(second)["status"] == "SUCCEEDED"
        assert [e["target"] for e in dispatcher.events(first)] == [
            "VALIDATED",
            "QUEUED",
            "ADMITTED",
            "STARTING",
            "RUNNING",
            "SUCCEEDED",
        ]
        assert dispatcher.provenance(first)["spec_sha256"]
        assert dispatcher.metrics()["completed"] == 2
    with Dispatcher(tmp_path) as reopened:
        assert reopened.result(first)["primes"] == [2, 3, 5, 7]
        assert reopened.status(first)["status"] == "SUCCEEDED"


def test_single_owner_and_queued_recovery(tmp_path):
    with Dispatcher(tmp_path) as first:
        job_id = first.submit(JobDefinition(workload="statistics"))
        with pytest.raises(RuntimeError, match="WORKSPACE_IN_USE"):
            Dispatcher(tmp_path)
    with Dispatcher(tmp_path) as second:
        assert second.status(job_id)["status"] == "QUEUED"
        second.run_until_idle()
        assert second.result(job_id)["mean"] == 2


def test_ambiguous_recovery_is_idempotent(tmp_path):
    with Dispatcher(tmp_path) as first:
        job_id = first.submit(JobDefinition(workload="primes"))
        first.store.transition(job_id, JobStatus.ADMITTED, "TEST_CRASH_BOUNDARY")
    with Dispatcher(tmp_path) as second:
        assert second.status(job_id)["status"] == "FAILED"
        assert any(e["reason"] == "ABANDONED_ATTEMPT" for e in second.events(job_id))
        event_count = len(second.events(job_id))
    with Dispatcher(tmp_path) as third:
        assert len(third.events(job_id)) == event_count


def test_cancel_persists_and_unknown_version_fails(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(JobDefinition(workload="primes"))
        dispatcher.cancel(job_id)
        assert dispatcher.status(job_id)["status"] == "CANCELLED"
        dispatcher.store.connection.execute("PRAGMA user_version=999")
    with pytest.raises(ValueError, match="schema"):
        Dispatcher(tmp_path)


def test_timeout_retries_are_distinct_attempts(tmp_path):
    from icd.contracts import RetryPolicy

    with Dispatcher(tmp_path) as dispatcher:
        job_id = dispatcher.submit(
            JobDefinition(
                workload="cpu",
                parameters={"iterations": 100000000},
                timeout_seconds=0.001,
                retry=RetryPolicy(max_attempts=2, backoff_seconds=0),
            )
        )
        dispatcher.run_until_idle()
        assert dispatcher.status(job_id)["status"] == "TIMED_OUT"
        attempts = dispatcher.metrics()["attempts"]
        assert [a["number"] for a in attempts] == [1, 2]
        assert all(a["status"] == "TIMED_OUT" for a in attempts)
        assert len(dispatcher.provenance(job_id)["attempt_history"]) == 2
        assert (
            dispatcher.provenance(job_id)["ended_at"]
            >= dispatcher.provenance(job_id)["started_at"]
        )
        assert dispatcher.scheduler.ledger.snapshot()["used"]["slots"] == 0


def test_fair_share_history_survives_restart(tmp_path):
    with Dispatcher(tmp_path, policy="fair_share") as dispatcher:
        dispatcher.submit(JobDefinition(workload="primes", project="alpha"))
        dispatcher.run_until_idle()
        dispatcher.submit(
            JobDefinition(id="alpha-next", workload="primes", project="alpha")
        )
        dispatcher.submit(
            JobDefinition(id="beta-next", workload="primes", project="beta")
        )
    with Dispatcher(tmp_path, policy="fair_share") as reopened:
        assert reopened.scheduler.admit().id == "beta-next"
