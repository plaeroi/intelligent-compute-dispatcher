"""Versioned, JSON-only public job contracts."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4


def positive_integer(value: Any, name: str, maximum: int = 2**40) -> None:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in [1, {maximum}]")


def known_version(value: int) -> None:
    if type(value) is not int or value != 1:
        raise ValueError("unsupported schema version")


def validate_json_tree(value: Any) -> None:
    pending = [(value, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if depth > 16 or count > 10000:
            raise ValueError("parameters exceed structural limits")
        if isinstance(node, dict):
            if any(not isinstance(key, str) for key in node):
                raise ValueError("JSON object keys must be strings")
            pending.extend((child, depth + 1) for child in node.values())
        elif isinstance(node, list):
            pending.extend((child, depth + 1) for child in node)
        elif type(node) not in (str, int, float, bool, type(None)):
            raise ValueError("parameters must contain only JSON values")
        elif isinstance(node, float) and not math.isfinite(node):
            raise ValueError("non-finite parameter")


class JobStatus(StrEnum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    QUEUED = "QUEUED"
    ADMITTED = "ADMITTED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    CANCELLING = "CANCELLING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    RETRY_WAIT = "RETRY_WAIT"
    RECOVERING = "RECOVERING"


TERMINAL = frozenset(
    {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.TIMED_OUT}
)


@dataclass(frozen=True)
class ResourceRequest:
    cpu_cores: int = 1
    memory_mb: int = 128
    slots: int = 1
    schema_version: Literal[1] = field(default=1, kw_only=True)

    def __post_init__(self) -> None:
        known_version(self.schema_version)
        for name, value in resource_values(self).items():
            positive_integer(value, name)


@dataclass(frozen=True)
class ResourceUsage:
    cpu_cores: int = 0
    memory_mb: int = 0
    slots: int = 0

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in asdict(self).values()):
            raise ValueError("invalid resource usage")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    backoff_seconds: float = 0.1
    schema_version: Literal[1] = field(default=1, kw_only=True)

    def __post_init__(self) -> None:
        known_version(self.schema_version)
        positive_integer(self.max_attempts, "max_attempts", 10)
        if (
            type(self.backoff_seconds) not in (int, float)
            or not math.isfinite(self.backoff_seconds)
            or not 0 <= self.backoff_seconds <= 3600
        ):
            raise ValueError("invalid retry backoff")


def resource_values(request: ResourceRequest) -> dict[str, int]:
    return {
        "cpu_cores": request.cpu_cores,
        "memory_mb": request.memory_mb,
        "slots": request.slots,
    }


@dataclass(frozen=True)
class JobDefinition:
    workload: str
    parameters: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid4().hex)
    schema_version: Literal[1] = 1
    resources: ResourceRequest = field(default_factory=ResourceRequest)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    backend: str = "process"
    timeout_seconds: float = 60.0
    deadline_unix: float | None = None
    grace_seconds: float = 0.2
    priority: int = 0
    project: str = "default"
    estimated_seconds: float = 1.0
    dependencies: tuple[str, ...] = ()
    input_artifacts: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("unsupported schema version")
        if not isinstance(self.resources, ResourceRequest) or not isinstance(
            self.retry, RetryPolicy
        ):
            raise ValueError("invalid nested contracts")
        for name in ("workload", "id", "project"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value or len(value) > 128:
                raise ValueError(f"invalid {name}")
        if self.backend not in {"process", "thread", "inprocess"}:
            raise ValueError("unsupported backend")
        if self.deadline_unix is not None and (
            type(self.deadline_unix) not in (int, float)
            or not math.isfinite(self.deadline_unix)
            or self.deadline_unix <= 0
        ):
            raise ValueError("invalid global deadline")
        if (
            type(self.grace_seconds) not in (int, float)
            or not math.isfinite(self.grace_seconds)
            or not 0 <= self.grace_seconds <= 10
        ):
            raise ValueError("invalid grace period")
        if type(self.priority) is not int or not -100 <= self.priority <= 100:
            raise ValueError("priority must be an integer in [-100, 100]")
        for value in (self.timeout_seconds, self.estimated_seconds):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 < value <= 86400
            ):
                raise ValueError("invalid time budget or estimate")
        if not isinstance(self.parameters, dict):
            raise ValueError("parameters must be an object")
        validate_json_tree(self.parameters)
        if (
            not isinstance(self.input_artifacts, dict)
            or len(self.input_artifacts) > 32
            or any(
                not isinstance(k, str)
                or not k
                or not isinstance(v, str)
                or not re.fullmatch(r"[0-9a-f]{64}", v)
                for k, v in self.input_artifacts.items()
            )
            or self.input_artifacts.keys() & self.parameters.keys()
        ):
            raise ValueError("invalid or ambiguous input artifact references")
        if len(self.dependencies) > 100 or any(
            not isinstance(x, str) or not x or len(x) > 128 for x in self.dependencies
        ):
            raise ValueError("invalid dependencies")
        if self.id in self.dependencies or len(set(self.dependencies)) != len(
            self.dependencies
        ):
            raise ValueError("cyclic or duplicate dependencies")
        if len(self.to_json().encode()) > 65536:
            raise ValueError("job exceeds 64 KiB")

    def to_json(self) -> str:
        return json.dumps(
            asdict(self), sort_keys=True, allow_nan=False, separators=(",", ":")
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> JobDefinition:
        values = dict(data)
        if "resources" in values:
            values["resources"] = ResourceRequest(**values["resources"])
        if "retry" in values:
            values["retry"] = RetryPolicy(**values["retry"])
        if "dependencies" in values:
            values["dependencies"] = tuple(values["dependencies"])
        try:
            return cls(**values)
        except TypeError as error:
            raise ValueError("invalid job fields") from error
