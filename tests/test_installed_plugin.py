import importlib.metadata

import pytest

from icd.contracts import JobDefinition
from icd.dispatcher import Dispatcher


def test_installed_plugin_process_transport_and_workspace_isolation(tmp_path):
    if not any(
        e.name == "example.sum"
        for e in importlib.metadata.entry_points(group="icd.workloads")
    ):
        pytest.skip("explicit example plugin not installed in this environment")
    with (
        Dispatcher(tmp_path / "trusted") as trusted,
        Dispatcher(tmp_path / "default") as default,
    ):
        trusted.configure({"trusted_plugins": ["example.sum"]})
        job = trusted.submit(
            JobDefinition(workload="example.sum", parameters={"count": 4})
        )
        trusted.run_until_idle()
        assert trusted.result(job) == {"sum": 6}
        assert trusted.provenance(job)["workload_version"] == "1.0.0"
        with pytest.raises(ValueError, match="UNKNOWN_WORKLOAD"):
            default.submit(JobDefinition(workload="example.sum"))
