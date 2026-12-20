import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from icd.artifacts import ArtifactStore
from icd.contracts import JobDefinition, ResourceRequest, RetryPolicy
from icd.dispatcher import Dispatcher


def test_nested_contract_types_rejected():
    with pytest.raises(ValueError):
        JobDefinition(workload="primes", resources={"cpu_cores": 1})
    with pytest.raises(ValueError):
        RetryPolicy(backoff_seconds=True)
    cyclic = {}
    cyclic["cycle"] = cyclic
    with pytest.raises(ValueError):
        JobDefinition(workload="primes", parameters=cyclic)


def test_numpy_artifact_roundtrip_and_objects_forbidden(tmp_path):
    store = ArtifactStore(tmp_path)
    values = np.arange(12, dtype=np.float64).reshape(3, 4)
    ref = store.put_array(values)
    assert ref["dtype"] == "float64"
    assert ref["shape"] == [3, 4]
    np.testing.assert_array_equal(store.read_array(ref["sha256"]), values)
    with pytest.raises(ValueError):
        store.put_array(np.array([object()], dtype=object))


def test_shutdown_leaves_queued_jobs_unstarted(tmp_path, monkeypatch):
    import icd.dispatcher as module
    from icd.contracts import JobStatus
    from icd.execution import ExecutionResult

    entered = threading.Event()

    def controlled_execute(job, cancel, started):
        started.set()
        entered.set()
        assert cancel.wait(10)
        return ExecutionResult(JobStatus.CANCELLED, None, 0.01)

    monkeypatch.setattr(module, "execute", controlled_execute)
    dispatcher = Dispatcher(tmp_path, capacity=ResourceRequest(1, 128, 1))
    first = dispatcher.submit(JobDefinition(workload="primes"))
    second = dispatcher.submit(JobDefinition(workload="primes"))
    with ThreadPoolExecutor() as pool:
        future = pool.submit(dispatcher.run_until_idle)
        assert entered.wait(10)
        dispatcher.close()
        future.result(timeout=10)
    with Dispatcher(tmp_path) as reopened:
        assert reopened.status(first)["status"] == "CANCELLED"
        assert reopened.status(second)["status"] == "QUEUED"


def test_recovery_obeys_retry_budget(tmp_path):
    from icd.contracts import JobStatus

    with Dispatcher(tmp_path) as first:
        job_id = first.submit(
            JobDefinition(workload="primes", retry=RetryPolicy(max_attempts=2))
        )
        first.store.transition(job_id, JobStatus.ADMITTED, "TEST_CRASH")
        first.store.transition(job_id, JobStatus.STARTING, "TEST_CRASH")
        first.store.transition(job_id, JobStatus.RUNNING, "TEST_CRASH")
        with first.store.connection:
            first.store.connection.execute(
                "INSERT INTO attempts(job_id,number,started,status) VALUES (?,1,0,'RUNNING')",
                (job_id,),
            )
    with Dispatcher(tmp_path) as recovered:
        assert recovered.status(job_id)["status"] == "RETRY_WAIT"
        recovered.run_until_idle()
        assert recovered.status(job_id)["status"] == "SUCCEEDED"
        assert len(recovered.metrics()["attempts"]) == 2


def test_starting_waits_for_worker_handshake(tmp_path, monkeypatch):
    import icd.dispatcher as module
    from icd.contracts import JobStatus
    from icd.execution import ExecutionResult

    entered = threading.Event()
    release = threading.Event()

    def controlled(job, cancel, started):
        entered.set()
        assert release.wait(5)
        started.set()
        return ExecutionResult(JobStatus.SUCCEEDED, {"ok": True}, 0.01)

    monkeypatch.setattr(module, "execute", controlled)
    with Dispatcher(tmp_path) as dispatcher, ThreadPoolExecutor() as pool:
        job_id = dispatcher.submit(JobDefinition(workload="primes"))
        future = pool.submit(dispatcher.run_until_idle)
        assert entered.wait(5)
        try:
            assert dispatcher.status(job_id)["status"] == "STARTING"
        finally:
            release.set()
        future.result(timeout=5)
