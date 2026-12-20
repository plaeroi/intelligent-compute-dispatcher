import pytest

from icd.contracts import JobDefinition, ResourceRequest, RetryPolicy
from icd.contracts import JobStatus as S
from icd.scheduler import EDGES, Scheduler, transition


def test_nested_versions_fail_closed():
    for contract in (ResourceRequest, RetryPolicy):
        with pytest.raises(ValueError, match="version"):
            contract(schema_version=2)


def test_retry_wait_counts_toward_queue_capacity():
    scheduler = Scheduler(ResourceRequest(), queue_capacity=1)
    job = JobDefinition(workload="primes")
    scheduler.submit(job)
    scheduler.admit()
    for state in (S.STARTING, S.RUNNING, S.RETRY_WAIT):
        scheduler._move(job.id, state, "TEST")
    scheduler.ledger.release(job.id)
    with pytest.raises(ValueError, match="QUEUE_FULL"):
        scheduler.submit(JobDefinition(workload="primes"))


@pytest.mark.parametrize("source", list(S))
@pytest.mark.parametrize("target", list(S))
def test_every_state_edge(source, target):
    if target in EDGES[source]:
        assert transition(source, target) == target
    else:
        with pytest.raises(ValueError, match="INVALID_TRANSITION"):
            transition(source, target)


def test_queue_explains_dependency_and_resource_gates():
    scheduler = Scheduler(ResourceRequest())
    scheduler.submit(JobDefinition(id="a", workload="primes"))
    scheduler.submit(JobDefinition(id="b", workload="primes", dependencies=("a",)))
    assert scheduler.queue_snapshot()["items"][1]["reason"] == "DEPENDENCY_WAIT"
    scheduler.admit()
    scheduler.submit(JobDefinition(id="c", workload="primes"))
    assert scheduler.queue_snapshot()["items"][-1]["reason"] == "RESOURCES_BUSY"


def test_running_retry_job_keeps_its_queue_reservation():
    scheduler = Scheduler(ResourceRequest(2, 256, 2), queue_capacity=1)
    scheduler.submit(
        JobDefinition(workload="primes", retry=RetryPolicy(max_attempts=2))
    )
    scheduler.admit()
    with pytest.raises(ValueError, match="QUEUE_FULL"):
        scheduler.submit(JobDefinition(workload="primes"))
