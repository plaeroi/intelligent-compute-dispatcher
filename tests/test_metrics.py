from icd.contracts import JobDefinition
from icd.dispatcher import Dispatcher


def test_metrics_history_is_durable_bounded_and_labeled(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        dispatcher.submit(JobDefinition(workload="primes"))
        dispatcher.run_until_idle()
        metrics = dispatcher.metrics()
        assert len(metrics["history"]) >= 1
        assert metrics["history"][-1]["queue_depth"] == 0
        assert metrics["telemetry_scope"] == "host"
        if metrics["history"][-1]["cpu_percent"] is not None:
            assert 0 <= metrics["history"][-1]["cpu_percent"] <= 100
    with Dispatcher(tmp_path) as reopened:
        assert len(reopened.metrics()["history"]) >= 2


def test_retry_wait_is_included_without_loading_all_job_specs(tmp_path, monkeypatch):
    from icd.contracts import JobStatus as S

    with Dispatcher(tmp_path) as dispatcher:
        job = dispatcher.submit(JobDefinition(workload="primes"))
        for state in (S.ADMITTED, S.STARTING, S.RUNNING, S.RETRY_WAIT):
            dispatcher.store.transition(job, state, "SETUP")
        monkeypatch.setattr(
            dispatcher,
            "jobs",
            lambda: (_ for _ in ()).throw(
                AssertionError("metrics must aggregate in SQL")
            ),
        )
        metrics = dispatcher.metrics()
        assert metrics["jobs"] == 1
        assert metrics["queue_depth"] == 1
