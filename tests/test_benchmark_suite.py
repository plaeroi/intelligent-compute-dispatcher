from icd.benchmark_suite import benchmark_suite


def test_all_ten_scenarios_measure_and_validate():
    report = benchmark_suite(trials=1, jobs=3, workers=2)
    assert len(report["scenarios"]) == 10
    assert all(s["validated"] for s in report["scenarios"])
    assert all(s["median_seconds"] > 0 for s in report["scenarios"])
    assert all(s["runs"][0]["definitions"] for s in report["scenarios"])
