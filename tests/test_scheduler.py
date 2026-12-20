from concurrent.futures import ThreadPoolExecutor

import pytest

from icd.contracts import JobDefinition, JobStatus, ResourceRequest
from icd.scheduler import ResourceLedger, Scheduler, transition


def test_state_machine_terminal_and_invalid():
    assert transition(JobStatus.CREATED, JobStatus.VALIDATED) == JobStatus.VALIDATED
    for source, target in [
        (JobStatus.CREATED, JobStatus.RUNNING),
        (JobStatus.SUCCEEDED, JobStatus.RUNNING),
        (JobStatus.CANCELLED, JobStatus.QUEUED),
    ]:
        with pytest.raises(ValueError, match="INVALID_TRANSITION"):
            transition(source, target)


def test_atomic_reservations():
    ledger = ResourceLedger(ResourceRequest(2, 256, 2))
    with ThreadPoolExecutor(max_workers=10) as pool:
        admitted = list(
            pool.map(lambda i: ledger.reserve(str(i), ResourceRequest()), range(20))
        )
    assert sum(admitted) == 2
    assert ledger.used.cpu_cores == 2
    assert ledger.used.memory_mb == 256
    assert ledger.used.slots == 2
    for i, ok in enumerate(admitted):
        if ok:
            ledger.release(str(i))
    assert ledger.snapshot()["used"] == {"cpu_cores": 0, "memory_mb": 0, "slots": 0}
    assert ledger.used.cpu_cores == 0


def test_fifo_dependencies_and_capacity():
    scheduler = Scheduler(ResourceRequest(1, 128, 1), queue_capacity=3)
    first = JobDefinition(workload="primes", id="a")
    second = JobDefinition(workload="primes", id="b", dependencies=("a",))
    scheduler.submit(first)
    scheduler.submit(second)
    assert scheduler.admit().id == "a"
    assert scheduler.admit() is None
    scheduler.finish("a", JobStatus.SUCCEEDED)
    assert scheduler.admit().id == "b"


def test_permanent_rejection_and_dependency_failure():
    scheduler = Scheduler(ResourceRequest())
    with pytest.raises(ValueError, match="CAPACITY_EXCEEDED"):
        scheduler.submit(JobDefinition(workload="primes", resources=ResourceRequest(2)))
    with pytest.raises(ValueError, match="MISSING_DEPENDENCY"):
        scheduler.submit(JobDefinition(workload="primes", dependencies=("absent",)))
    scheduler.submit(JobDefinition(workload="primes", id="a"))
    scheduler.submit(JobDefinition(workload="primes", id="b", dependencies=("a",)))
    scheduler.admit()
    scheduler.finish("a", JobStatus.FAILED)
    assert scheduler.admit() is None
    assert scheduler.states["b"] == JobStatus.FAILED


def test_cancel_queued_and_duplicate_id():
    scheduler = Scheduler(ResourceRequest())
    job = JobDefinition(workload="primes")
    scheduler.submit(job)
    with pytest.raises(ValueError, match="DUPLICATE_JOB"):
        scheduler.submit(job)
    scheduler.cancel(job.id)
    assert scheduler.states[job.id] == JobStatus.CANCELLED
    assert scheduler.admit() is None


def test_queue_capacity():
    scheduler = Scheduler(ResourceRequest(), queue_capacity=1)
    scheduler.submit(JobDefinition(workload="primes"))
    with pytest.raises(ValueError, match="QUEUE_FULL"):
        scheduler.submit(JobDefinition(workload="primes"))
