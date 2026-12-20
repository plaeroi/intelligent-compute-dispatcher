"""Optional measured host telemetry; absent collectors produce nulls."""

from __future__ import annotations

import importlib
from typing import Any


def host_sample() -> dict[str, Any]:
    try:
        psutil = importlib.import_module("psutil")
        return {
            "cpu_percent": psutil.cpu_percent(interval=0.05),
            "host_memory_mb": psutil.virtual_memory().used / 1024**2,
            "cpu_sample_interval_seconds": 0.05,
        }
    except (ImportError, OSError, RuntimeError):
        return {
            "cpu_percent": None,
            "host_memory_mb": None,
            "cpu_sample_interval_seconds": None,
        }
