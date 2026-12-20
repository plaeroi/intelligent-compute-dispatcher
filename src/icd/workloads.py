"""Bounded built-in workloads. These are trusted code, not a sandbox."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import numpy as np

from .contracts import positive_integer


class CooperativeCancellation(Exception):
    """Raised only at a trusted workload cancellation checkpoint."""


_checkpoint: ContextVar[Callable[[], None]] = ContextVar(
    "icd_checkpoint", default=lambda: None
)


def checkpoint() -> None:
    _checkpoint.get()()


@dataclass(frozen=True)
class Workload:
    defaults: dict[str, Any]
    limits: dict[str, int]
    function: Callable[[dict[str, Any]], dict[str, Any]]
    version: str = "1"


def primes(p: dict[str, Any]) -> dict[str, Any]:
    limit = p["limit"]
    sieve = bytearray(b"\x01") * (limit + 1)
    sieve[:2] = b"\x00\x00"
    for number in range(2, math.isqrt(limit) + 1):
        checkpoint()
        if sieve[number]:
            start = number * number
            sieve[start::number] = b"\x00" * ((limit - start) // number + 1)
    return {"primes": [i for i in range(2, limit + 1) if sieve[i]]}


def matrix(p: dict[str, Any]) -> dict[str, Any]:
    if p.get("a") is not None:
        output = np.asarray(p["a"], dtype=float) @ np.asarray(p["b"], dtype=float)
        return {
            "shape": list(output.shape),
            "sum": float(output.sum()),
            "values": output.tolist(),
        }
    rng = np.random.default_rng(p["seed"])
    shape = (p["size"], p["size"])
    output = rng.random(shape) @ rng.random(shape)
    return {"shape": list(shape), "sum": float(output.sum()), "values": output.tolist()}


def integration(p: dict[str, Any]) -> dict[str, Any]:
    n = p["intervals"]
    # Composite trapezoidal rule for x**2 on [0, 1].
    total = 0.0
    for start in range(1, n, 4096):
        checkpoint()
        total += math.fsum((i / n) ** 2 for i in range(start, min(start + 4096, n)))
    return {"integral": (total + 0.5) / n, "reference": 1 / 3, "method": "trapezoidal"}


def monte_carlo(p: dict[str, Any]) -> dict[str, Any]:
    points = np.random.default_rng(p["seed"]).random((p["samples"], 2))
    inside = np.sum(np.sum(points * points, axis=1) <= 1)
    return {"pi_estimate": float(4 * inside / p["samples"]), "seed": p["seed"]}


def statistics(p: dict[str, Any]) -> dict[str, Any]:
    a = np.asarray(p["values"], dtype=float)
    return {
        "count": len(a),
        "mean": float(a.mean()),
        "variance": float(a.var()),
        "min": float(a.min()),
        "max": float(a.max()),
    }


def cpu(p: dict[str, Any]) -> dict[str, Any]:
    total = 0
    for start in range(0, p["iterations"], 4096):
        checkpoint()
        total += sum(i * i for i in range(start, min(start + 4096, p["iterations"])))
    return {"checksum": total}


def memory(p: dict[str, Any]) -> dict[str, Any]:
    data = np.arange(p["elements"], dtype=np.int64)
    return {"bytes": data.nbytes, "checksum": int(data.sum())}


def file_processing(p: dict[str, Any]) -> dict[str, Any]:
    # Generated data only: no user-controlled filesystem paths.
    import tempfile

    data = b"ICD\n" * p["lines"]
    with tempfile.TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"bytes": len(data), "sha256": digest}


class Registry:
    def __init__(self) -> None:
        self.entries = {
            "primes": Workload({"limit": 100}, {"limit": 1_000_000}, primes),
            "matrix": Workload(
                {"size": 16, "seed": 1, "a": None, "b": None},
                {"size": 256, "seed": 2**32},
                matrix,
            ),
            "integration": Workload(
                {"intervals": 1000}, {"intervals": 2_000_000}, integration
            ),
            "monte_carlo": Workload(
                {"samples": 1000, "seed": 1},
                {"samples": 1_000_000, "seed": 2**32},
                monte_carlo,
            ),
            "statistics": Workload({"values": [1.0, 2.0, 3.0]}, {}, statistics),
            "cpu": Workload({"iterations": 10000}, {"iterations": 100_000_000}, cpu),
            "memory": Workload({"elements": 10000}, {"elements": 8_000_000}, memory),
            "file_processing": Workload(
                {"lines": 1000}, {"lines": 1_000_000}, file_processing
            ),
        }

    def load_trusted(self, names: tuple[str, ...]) -> None:
        import importlib.metadata
        import re

        if len(names) > 32 or len(set(names)) != len(names):
            raise ValueError("invalid trusted plugin list")
        if not names:
            return
        entries = list(importlib.metadata.entry_points(group="icd.workloads"))
        for name in names:
            if (
                not isinstance(name, str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name)
                or name in self.entries
            ):
                raise ValueError("invalid or conflicting plugin name")
            matches = [e for e in entries if e.name == name]
            if len(matches) != 1:
                raise ValueError("PLUGIN_NOT_INSTALLED_OR_AMBIGUOUS")
            value = matches[0].load()()
            if not isinstance(value, Workload) or not callable(value.function):
                raise ValueError("INVALID_PLUGIN_CONTRACT")
            self.entries[name] = value

    def validate(self, name: str, parameters: dict[str, Any]) -> dict[str, Any]:
        if name not in self.entries:
            raise ValueError("UNKNOWN_WORKLOAD")
        entry = self.entries[name]
        if (
            not isinstance(parameters, dict)
            or parameters.keys() - entry.defaults.keys()
        ):
            raise ValueError("INVALID_PARAMETERS")
        p = {**entry.defaults, **parameters}
        if name == "matrix" and (p["a"] is not None or p["b"] is not None):
            for matrix_values in (p["a"], p["b"]):
                if (
                    not isinstance(matrix_values, list)
                    or not 1 <= len(matrix_values) <= 256
                    or any(
                        not isinstance(row, list)
                        or not 1 <= len(row) <= 256
                        or len(row) != len(matrix_values[0])
                        or any(
                            type(x) not in (int, float)
                            or not math.isfinite(x)
                            or abs(x) > 1e100
                            for x in row
                        )
                        for row in matrix_values
                    )
                ):
                    raise ValueError("INVALID_MATRIX_INPUT")
            if len(p["a"][0]) != len(p["b"]):
                raise ValueError("MATRIX_DIMENSION_MISMATCH")
        for key, maximum in entry.limits.items():
            if key == "seed" and type(p[key]) is int and p[key] == 0:
                continue
            positive_integer(p[key], key, maximum)
        if name == "statistics":
            values = p["values"]
            if (
                not isinstance(values, list)
                or not 1 <= len(values) <= 4096
                or any(
                    type(x) not in (int, float)
                    or not math.isfinite(x)
                    or abs(x) > 1e100
                    for x in values
                )
            ):
                raise ValueError("invalid statistics values")
        return p

    def run(
        self,
        name: str,
        parameters: dict[str, Any],
        check: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        token = _checkpoint.set(check or (lambda: None))
        try:
            checkpoint()
            validated = self.validate(name, parameters)
            output = self.entries[name].function(validated)
            try:
                if (
                    not isinstance(output, dict)
                    or len(json.dumps(output, allow_nan=False).encode())
                    > 16 * 1024 * 1024
                ):
                    raise ValueError("unsupported output")
            except (TypeError, ValueError, RecursionError) as error:
                raise ValueError("WORKLOAD_OUTPUT_INVALID") from error
            checkpoint()
            return output
        finally:
            _checkpoint.reset(token)


registry = Registry()
