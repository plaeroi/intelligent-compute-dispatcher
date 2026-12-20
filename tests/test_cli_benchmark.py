import json

from icd.benchmarks import benchmark
from icd.cli import main


def test_cli_submit_and_result(tmp_path, capsys):
    spec = tmp_path / "job.json"
    spec.write_text(json.dumps({"workload": "primes", "parameters": {"limit": 10}}))
    assert (
        main(
            ["--workspace", str(tmp_path / "workspace"), "submit", str(spec), "--wait"]
        )
        == 0
    )
    job_id = json.loads(capsys.readouterr().out)["id"]
    assert main(["--workspace", str(tmp_path / "workspace"), "status", job_id]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "SUCCEEDED"


def test_benchmark_measures_validated_outputs():
    report = benchmark(trials=2, jobs=2, workers=2, iterations=1000)
    assert report["validated_outputs"]
    assert report["trials"] == 2
    assert report["parallel"]["median_seconds"] > 0
    assert report["sequential"]["median_seconds"] > 0
    assert report["hardware"]["python"]


def test_doctor_runs_real_process_check(capsys):
    assert main(["doctor"]) == 0
    assert json.loads(capsys.readouterr().out)["checks"]["process_execution"]


def test_failed_wait_returns_nonzero(tmp_path, capsys):
    spec = tmp_path / "timeout.json"
    spec.write_text(json.dumps({"workload": "cpu", "timeout_seconds": 0.001}))
    assert (
        main(
            ["--workspace", str(tmp_path / "workspace"), "submit", str(spec), "--wait"]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["status"] == "TIMED_OUT"
