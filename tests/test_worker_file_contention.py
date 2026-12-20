import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from icd.contracts import JobDefinition
from icd.dispatcher import Dispatcher
from icd.execution import _read_worker_file


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing semantics")
@pytest.mark.parametrize(
    "stop,expected", [("cancel", 1), ("deadline", 1), ("persistent", 5)]
)
def test_denied_read_is_bounded(tmp_path, monkeypatch, stop, expected):
    calls = []
    cancel = threading.Event()
    deadline = time.monotonic() + (0 if stop == "deadline" else 5)

    def denied(*args, **kwargs):
        calls.append(1)
        if stop == "cancel":
            cancel.set()
        raise PermissionError

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(PermissionError):
        _read_worker_file(tmp_path / "response.json", cancel, deadline)
    assert len(calls) == expected


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing semantics")
@pytest.mark.parametrize("filename", ["ready", "response.json"])
def test_statistics_with_transient_sharing_violation(tmp_path, monkeypatch, filename):
    import _winapi

    original = Path.read_text
    observed = []

    def busy(path, *args, **kwargs):
        if (
            path.name == filename
            and not observed
            and path.parent.name.startswith("icd-attempt-")
        ):
            handle = _winapi.CreateFile(str(path), 0x80000000, 0, 0, 3, 0, 0)
            try:
                with pytest.raises(PermissionError) as exc:
                    original(path, *args, **kwargs)
                with pytest.raises(PermissionError) as native:
                    _winapi.CreateFile(str(path), 0x80000000, 0, 0, 3, 0, 0)
                observed.append(native.value.winerror)
                raise exc.value
            finally:
                _winapi.CloseHandle(handle)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy)
    with Dispatcher(tmp_path) as dispatcher:
        ref = dispatcher.import_artifact(np.array([1.0, 2.0, 3.0]), format="npy")
        job = dispatcher.submit(
            JobDefinition(
                workload="statistics", input_artifacts={"values": ref["sha256"]}
            )
        )
        dispatcher.run_until_idle()
        assert observed == [32]
        assert dispatcher.result(job)["mean"] == 2
        assert dispatcher.provenance(job)["input_artifact_hashes"] == [ref["sha256"]]
