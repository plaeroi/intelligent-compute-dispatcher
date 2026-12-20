import io

import numpy as np
import pytest

from icd.dispatcher import Dispatcher


def test_preview_preserves_nonfinite_and_large_integer_meaning(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        data = dispatcher.import_artifact(np.array([np.nan, np.inf, 1.0]), format="npy")
        assert dispatcher.preview_artifact(data["sha256"])["preview"] == [
            None,
            None,
            1.0,
        ]
        large = dispatcher.import_artifact(
            np.array([2**60], dtype=np.int64), format="npy"
        )
        assert dispatcher.preview_artifact(large["sha256"])["preview"] == [str(2**60)]


def test_malicious_numpy_shape_rejected_before_allocation(tmp_path):
    with Dispatcher(tmp_path) as dispatcher:
        stream = io.BytesIO()
        np.lib.format.write_array_header_1_0(
            stream, {"descr": "<f8", "fortran_order": False, "shape": (10**12,)}
        )
        with pytest.raises(ValueError, match="UNSUPPORTED_ARRAY"):
            dispatcher.catalog.import_bytes(stream.getvalue(), "npy")
