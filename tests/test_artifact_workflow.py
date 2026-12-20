import numpy as np
import pytest

from icd.contracts import JobDefinition
from icd.dispatcher import Dispatcher


def test_input_array_csv_preview_download_and_gc(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        ref = dispatcher.import_artifact(np.array([1.0, 2.0, 3.0]), format="npy")
        job = dispatcher.submit(
            JobDefinition(
                workload="statistics", input_artifacts={"values": ref["sha256"]}
            )
        )
        dispatcher.run_until_idle()
        assert dispatcher.result(job)["mean"] == 2
        assert dispatcher.provenance(job)["input_artifact_hashes"] == [ref["sha256"]]
        preview = dispatcher.preview_artifact(ref["sha256"])
        assert preview["shape"] == [3]
        assert preview["preview"] == [1.0, 2.0, 3.0]
        csv = dispatcher.import_artifact(
            np.array([[1.0, 2.0], [3.0, 4.0]]), format="csv", pin=False
        )
        assert dispatcher.preview_artifact(csv["sha256"])["preview"] == [
            [1.0, 2.0],
            [3.0, 4.0],
        ]
        assert (
            csv["sha256"]
            in dispatcher.collect_artifacts(dry_run=True, min_age_seconds=0)["eligible"]
        )
        dispatcher.collect_artifacts(dry_run=False, min_age_seconds=0)
        assert dispatcher.artifacts.read_array(ref["sha256"]).tolist() == [
            1.0,
            2.0,
            3.0,
        ]
        with pytest.raises(FileNotFoundError):
            dispatcher.artifacts._read_bytes(csv["sha256"])


def test_matrix_multiplies_referenced_arrays(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        a = dispatcher.import_artifact(np.array([[1.0, 2.0], [3.0, 4.0]]), format="npy")
        b = dispatcher.import_artifact(np.eye(2), format="npy")
        job = dispatcher.submit(
            JobDefinition(
                workload="matrix", input_artifacts={"a": a["sha256"], "b": b["sha256"]}
            )
        )
        dispatcher.run_until_idle()
        assert dispatcher.result(job)["values"] == [[1.0, 2.0], [3.0, 4.0]]


def test_missing_input_and_object_arrays_rejected(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        with pytest.raises(ValueError):
            dispatcher.submit(
                JobDefinition(
                    workload="statistics", input_artifacts={"values": "0" * 64}
                )
            )
        with pytest.raises(ValueError):
            dispatcher.import_artifact(np.array([object()]), format="npy")
