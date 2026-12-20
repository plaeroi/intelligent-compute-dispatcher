import json

import pytest

from icd.cli import main
from icd.schemas import contract_schemas
from icd.workloads import Registry, Workload


def test_json_schemas_describe_supported_versions():
    schemas = contract_schemas()
    assert schemas["JobDefinition"]["properties"]["schema_version"]["const"] == 1
    assert schemas["ArtifactReference"]["properties"]["format"]["enum"] == [
        "json",
        "npy",
        "csv",
    ]


def test_cli_artifact_roundtrip_and_configuration(tmp_path, capsys):
    source = tmp_path / "values.json"
    source.write_text("[2,4,6]", encoding="utf-8")
    common = ["--workspace", str(tmp_path / "workspace")]
    assert main(common + ["artifact-import", str(source)]) == 0
    digest = json.loads(capsys.readouterr().out)["sha256"]
    assert main(common + ["artifact-preview", digest]) == 0
    assert json.loads(capsys.readouterr().out)["preview"] == [2, 4, 6]
    assert main(common + ["settings"]) == 0
    assert json.loads(capsys.readouterr().out)["policy"] == "fifo"


def test_bad_plugin_outputs_are_permanent_contract_errors():
    registry = Registry()
    registry.entries["bad"] = Workload({}, {}, lambda p: {"unsafe": object()})
    with pytest.raises(ValueError, match="WORKLOAD_OUTPUT_INVALID"):
        registry.run("bad", {})
