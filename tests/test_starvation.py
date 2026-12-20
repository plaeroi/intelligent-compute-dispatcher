from icd.contracts import JobDefinition, ResourceRequest
from icd.contracts import JobStatus as S
from icd.scheduler import Scheduler


def test_aging_does_not_backfill_forever_ahead_of_aged_large_request():
    now = [0.0]
    scheduler = Scheduler(
        ResourceRequest(2, 512, 2), policy="aging", clock=lambda: now[0]
    )
    scheduler.submit(
        JobDefinition(
            id="large",
            workload="primes",
            priority=-100,
            resources=ResourceRequest(2, 128, 1),
        )
    )
    scheduler.submit(JobDefinition(id="active", workload="primes", priority=100))
    assert scheduler.admit().id == "active"
    now[0] = 201 * 60
    scheduler.submit(JobDefinition(id="fresh", workload="primes", priority=100))
    assert scheduler.admit() is None
    scheduler.finish("active", S.SUCCEEDED)
    assert scheduler.admit().id == "large"


def test_fair_share_overdue_job_progresses_against_new_projects():
    now = [0.0]
    scheduler = Scheduler(ResourceRequest(), policy="fair_share", clock=lambda: now[0])
    scheduler.submit(JobDefinition(id="first", workload="primes", project="alpha"))
    scheduler.admit()
    scheduler.finish("first", S.SUCCEEDED)
    scheduler.submit(JobDefinition(id="waiting", workload="primes", project="alpha"))
    now[0] = 61
    scheduler.submit(JobDefinition(id="new", workload="primes", project="new-project"))
    assert scheduler.admit().id == "waiting"
