from concurrent.futures import ThreadPoolExecutor

from icd.admission import finish_assignment, submit_immediate
from icd.contracts import JobDefinition, JobStatus, ResourceRequest
from icd.scheduler import Scheduler


def test_foreign_queue_is_untouched():
    scheduler = Scheduler(ResourceRequest(2, 256, 2))
    scheduler.submit(JobDefinition(workload="cpu", id="older"))
    assert submit_immediate(scheduler, JobDefinition(workload="cpu", id="new")) is None
    assert scheduler.states == {"older": JobStatus.QUEUED}
    assert scheduler.ledger.used.slots == 0


def test_concurrent_admission_and_duplicate_finish():
    scheduler = Scheduler(ResourceRequest(2, 256, 2))
    jobs = [JobDefinition(workload="cpu", id=f"test_{i}") for i in range(12)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda job: submit_immediate(scheduler, job), jobs))
        admitted = [r for r in results if r is not None]
        assert len(admitted) == scheduler.ledger.used.slots == 2
        assert all(r is None or r == j.id for j, r in zip(jobs, results, strict=True))
        assert JobStatus.QUEUED not in scheduler.states.values()
        outcomes = list(
            pool.map(
                lambda key: finish_assignment(scheduler, key, JobStatus.CANCELLED),
                admitted * 4,
            )
        )
    assert outcomes == [JobStatus.CANCELLED] * 8
    assert scheduler.ledger.used.slots == 0
    assert finish_assignment(scheduler, "unknown", JobStatus.FAILED) is None
    assert (
        finish_assignment(scheduler, admitted[0], JobStatus.SUCCEEDED)
        == JobStatus.CANCELLED
    )
