import pytest

from icd.contracts import JobDefinition, JobStatus, ResourceRequest
from icd.scheduler import Scheduler


@pytest.mark.parametrize(
    "policy,expected",
    [
        ("fifo", "a"),
        ("priority", "b"),
        ("shortest", "b"),
        ("best_fit", "b"),
        ("aging", "b"),
        ("fair_share", "a"),
    ],
)
def test_policy_order(policy, expected):
    scheduler = Scheduler(ResourceRequest(4, 1024, 4), policy=policy)
    scheduler.submit(
        JobDefinition(id="a", workload="primes", priority=0, estimated_seconds=5)
    )
    scheduler.submit(
        JobDefinition(
            id="b",
            workload="primes",
            priority=10,
            estimated_seconds=1,
            resources=ResourceRequest(2, 256, 1),
        )
    )
    assert scheduler.admit().id == expected


def test_fair_share_interleaves_projects():
    scheduler = Scheduler(ResourceRequest(), policy="fair_share")
    for job_id, project in [("a", "alpha"), ("b", "alpha"), ("c", "beta")]:
        scheduler.submit(JobDefinition(id=job_id, workload="primes", project=project))
    assert scheduler.admit().id == "a"
    scheduler.finish("a", JobStatus.SUCCEEDED)
    assert scheduler.admit().id == "c"


def test_aging_old_low_priority_eventually_wins():
    now = [0.0]
    scheduler = Scheduler(ResourceRequest(), policy="aging", clock=lambda: now[0])
    scheduler.submit(JobDefinition(id="old", workload="primes", priority=-100))
    now[0] = 201 * 60
    scheduler.submit(JobDefinition(id="new", workload="primes", priority=100))
    assert scheduler.admit().id == "old"


def test_unknown_policy():
    with pytest.raises(ValueError, match="policy"):
        Scheduler(ResourceRequest(), policy="optimal")
