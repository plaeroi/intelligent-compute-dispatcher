from concurrent.futures import ThreadPoolExecutor

from icd.contracts import JobDefinition, ResourceRequest
from icd.dispatcher import Dispatcher


def test_concurrent_submissions_preserve_capacity_results_and_events(tmp_path):
    with Dispatcher(tmp_path, capacity=ResourceRequest(4, 512, 4)) as dispatcher:
        with ThreadPoolExecutor(max_workers=12) as clients:
            ids = list(
                clients.map(
                    lambda n: dispatcher.submit(
                        JobDefinition(
                            id=f"job-{n}",
                            workload="primes",
                            parameters={"limit": 100},
                            backend="thread",
                        )
                    ),
                    range(80),
                )
            )
        dispatcher.run_until_idle()
        assert all(dispatcher.result(job_id)["primes"][-1] == 97 for job_id in ids)
        assert dispatcher.scheduler.ledger.used.slots == 0
        assert len(set(ids)) == 80
        assert all(
            dispatcher.events(job_id)[-1]["target"] == "SUCCEEDED" for job_id in ids
        )


def test_reservation_history_records_real_busy_intervals(tmp_path):
    with Dispatcher(tmp_path, capacity=ResourceRequest(2, 256, 2)) as dispatcher:
        dispatcher.submit(JobDefinition(workload="primes", backend="thread"))
        dispatcher.run_until_idle()
        history = dispatcher.metrics()["history"]
        assert any(sample["active_slots"] > 0 for sample in history)
        assert history[-1]["active_slots"] == 0
