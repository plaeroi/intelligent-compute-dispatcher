import json
import math
import subprocess
import sys

import pytest

from icd.contracts import JobDefinition, ResourceRequest
from icd.workloads import registry


def test_contract_roundtrip_and_version():
    job = JobDefinition(workload="primes", parameters={"limit": 10})
    assert JobDefinition.from_dict(json.loads(job.to_json())) == job
    with pytest.raises(ValueError, match="version"):
        JobDefinition.from_dict({"schema_version": 99, "workload": "primes"})


@pytest.mark.parametrize("value", [0, -1, True, 1.5, math.inf])
def test_invalid_cpu(value):
    with pytest.raises(ValueError):
        ResourceRequest(cpu_cores=value)


def test_workload_reference_results():
    assert registry.run("primes", {"limit": 10}) == {"primes": [2, 3, 5, 7]}
    assert registry.run("integration", {"intervals": 1000})[
        "integral"
    ] == pytest.approx(1 / 3, abs=1e-6)
    assert registry.run("statistics", {"values": [1, 2, 3]})["mean"] == 2
    params = {"samples": 1000, "seed": 42}
    assert registry.run("monte_carlo", params) == registry.run("monte_carlo", params)
    assert registry.run("matrix", {"size": 2, "seed": 0})["shape"] == [2, 2]


def test_workload_bounds_and_allowlist():
    for name, params in [
        ("unknown", {}),
        ("primes", {"limit": 10000001}),
        ("primes", {"limit": True}),
        ("primes", {"path": "../secret"}),
    ]:
        with pytest.raises(ValueError):
            registry.validate(name, params)


def test_cli_smoke():
    import os

    env = dict(os.environ, PYTHONPATH="src")
    result = subprocess.run(
        [sys.executable, "-m", "icd", "workloads"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "primes" in json.loads(result.stdout)
