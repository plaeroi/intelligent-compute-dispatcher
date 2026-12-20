"""Content-addressed JSON artifacts with bounded, integrity-checked reads."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import tempfile
from array import array as numeric_array
from pathlib import Path
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray


class ArtifactStore:
    max_bytes = 16 * 1024 * 1024

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, digest: str) -> Path:
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("INVALID_ARTIFACT_ID")
        path = self.root / digest[:2] / digest
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("UNSAFE_ARTIFACT_PATH")
        return path

    def put_json(self, value: Any) -> dict[str, Any]:
        data = json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
        return self._metadata({**self._put_bytes(data), "format": "json"})

    def _put_bytes(self, data: bytes) -> dict[str, Any]:
        if len(data) > self.max_bytes:
            raise ValueError("ARTIFACT_TOO_LARGE")
        digest = hashlib.sha256(data).hexdigest()
        path = self._path(digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if self._read_bytes(digest) != data:
                raise ValueError("ARTIFACT_HASH_COLLISION")
            return {"schema_version": 1, "sha256": digest, "size_bytes": len(data)}
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return {
            "schema_version": 1,
            "sha256": digest,
            "size_bytes": len(data),
        }

    def _read_bytes(self, digest: str) -> bytes:
        path = self._path(digest)
        with path.open("rb") as stream:
            data = stream.read(self.max_bytes + 1)
        if len(data) > self.max_bytes:
            raise ValueError("ARTIFACT_TOO_LARGE")
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("ARTIFACT_INTEGRITY_FAILURE")
        return data

    def read_json(self, digest: str) -> Any:
        return json.loads(self._read_bytes(digest))

    def put_array(self, array: NDArray[Any]) -> dict[str, Any]:
        if (
            array.dtype.kind not in "biufc"
            or array.ndim > 8
            or array.nbytes > self.max_bytes - 16384
        ):
            raise ValueError("UNSUPPORTED_ARRAY")
        stream = io.BytesIO()
        np.save(stream, array, allow_pickle=False)
        return self._metadata(
            {
                **self._put_bytes(stream.getvalue()),
                "format": "npy",
                "dtype": str(array.dtype),
                "shape": list(array.shape),
            }
        )

    def _metadata(self, reference: dict[str, Any]) -> dict[str, Any]:
        path = self._path(reference["sha256"]).with_suffix(".meta.json")
        if path.exists():
            with path.open("rb") as stream:
                encoded = stream.read(4097)
            if len(encoded) > 4096:
                raise ValueError("INVALID_ARTIFACT_METADATA")
            previous = json.loads(encoded)
            if previous.get("format") != reference["format"]:
                raise ValueError("ARTIFACT_FORMAT_CONFLICT")
            if previous == reference:
                return reference
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".metadata-")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(reference, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return reference

    def describe(self, digest: str) -> dict[str, Any]:
        path = self._path(digest)
        data = self._read_bytes(digest)
        metadata = path.with_suffix(".meta.json")
        if metadata.exists():
            from .records import ArtifactReference

            with metadata.open("rb") as stream:
                raw = stream.read(4097)
            if len(raw) > 4096:
                raise ValueError("INVALID_ARTIFACT_METADATA")
            reference = ArtifactReference.model_validate_json(raw).model_dump(
                mode="json", exclude_none=True
            )
            if reference["sha256"] != digest or reference["size_bytes"] != len(data):
                raise ValueError("INVALID_ARTIFACT_METADATA")
            return reference
        if data.startswith(b"\x93NUMPY"):
            values = self.read_array(digest)
            return {
                "schema_version": 1,
                "sha256": digest,
                "size_bytes": len(data),
                "format": "npy",
                "shape": list(values.shape),
                "dtype": str(values.dtype),
            }
        self.read_json(digest)
        return {
            "schema_version": 1,
            "sha256": digest,
            "size_bytes": len(data),
            "format": "json",
        }

    def put_csv(self, values: NDArray[Any]) -> dict[str, Any]:
        if (
            values.ndim != 2
            or values.dtype.kind not in "biuf"
            or values.nbytes > self.max_bytes
            or not np.isfinite(values).all()
        ):
            raise ValueError("UNSUPPORTED_CSV_ARRAY")
        stream = io.StringIO()
        np.savetxt(stream, values, delimiter=",", fmt="%.17g")
        return self._metadata(
            {
                **self._put_bytes(stream.getvalue().encode()),
                "format": "csv",
                "dtype": "float64",
                "shape": list(values.shape),
            }
        )

    def read_csv(self, digest: str) -> NDArray[Any]:
        values = numeric_array("d")
        rows = 0
        width = None
        for row in csv.reader(io.StringIO(self._read_bytes(digest).decode("utf-8"))):
            if not row or len(row) > 4096 or (width is not None and len(row) != width):
                raise ValueError("INVALID_CSV_SHAPE")
            width = len(row)
            for value in row:
                number = float(value)
                if not math.isfinite(number) or len(values) >= self.max_bytes // 8:
                    raise ValueError("INVALID_CSV_VALUES")
                values.append(number)
            rows += 1
        if width is None:
            raise ValueError("EMPTY_CSV")
        return np.frombuffer(values, dtype=np.float64).reshape(rows, width).copy()

    def parameters(self, job: Any) -> dict[str, Any]:
        parameters = dict(job.parameters)
        for name, digest in job.input_artifacts.items():
            format = self.describe(digest)["format"]
            parameters[name] = (
                self.read_json(digest)
                if format == "json"
                else (
                    self.read_array(digest)
                    if format == "npy"
                    else self.read_csv(digest)
                ).tolist()
            )
        return parameters

    def read_array(self, digest: str) -> NDArray[Any]:
        stream = io.BytesIO(self._read_bytes(digest))
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise ValueError("UNSUPPORTED_ARRAY_VERSION")
        if (
            dtype.kind not in "biufc"
            or len(shape) > 8
            or any(d < 0 for d in shape)
            or math.prod(shape) * dtype.itemsize > self.max_bytes
        ):
            raise ValueError("UNSUPPORTED_ARRAY")
        expected = math.prod(shape) * dtype.itemsize
        if len(stream.getbuffer()) - stream.tell() != expected:
            raise ValueError("ARRAY_SIZE_MISMATCH")
        stream.seek(0)
        return cast(NDArray[Any], np.load(stream, allow_pickle=False))
