"""Strict versioned interchange records; all schemas are exportable as JSON Schema.

JobDefinition, ResourceRequest and RetryPolicy are constructor-validated SDK
dataclasses in contracts.py. These records describe execution/audit boundaries.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .contracts import JobStatus, ResourceRequest

JobIdentifier = Annotated[str, Field(min_length=1, max_length=128)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class JobPriority(IntEnum):
    LOW = -10
    NORMAL = 0
    HIGH = 10


class VersionedRecord(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False
    )
    schema_version: Literal[1] = 1

    @field_validator("schema_version", mode="before")
    @classmethod
    def known_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("unsupported schema version")
        return value


class ResourceAllocation(VersionedRecord):
    job_id: JobIdentifier
    worker_id: JobIdentifier
    resources: ResourceRequest
    advisory: Literal[True] = True


class WorkerCapabilities(VersionedRecord):
    backends: tuple[Literal["process", "thread", "inprocess"], ...]
    workloads: tuple[str, ...]
    strong_isolation: Literal[False] = False


class WorkerDescriptor(VersionedRecord):
    id: JobIdentifier
    capabilities: WorkerCapabilities
    health: Literal["STARTING", "READY", "BUSY", "EXITED", "LOST"]
    process_id: int | None = Field(default=None, gt=0)
    job_id: JobIdentifier | None = None
    attempt: int = Field(default=1, ge=1)
    backend: str = "process"
    last_seen_at: float | None = None
    resources: ResourceRequest | None = None


class RemoteWorkerDescriptor(VersionedRecord):
    id: JobIdentifier
    enabled: Literal[False] = False
    protocol: Literal["icd-json-v1"] = "icd-json-v1"
    gating_requirements: tuple[str, ...] = (
        "authentication",
        "transport_security",
        "resource_accounting",
        "isolation",
    )


class ExecutionAttempt(VersionedRecord):
    job_id: JobIdentifier
    number: int = Field(ge=1)
    started: float = Field(ge=0)
    ended: float | None = Field(default=None, ge=0)
    status: JobStatus
    duration: float | None = Field(default=None, ge=0)
    error: str | None = None


class JobEvent(VersionedRecord):
    sequence: int = Field(ge=1)
    job_id: JobIdentifier
    source: JobStatus
    target: JobStatus
    timestamp: float = Field(ge=0)
    reason: str = Field(min_length=1, max_length=256)


class TimeoutPolicy(VersionedRecord):
    attempt_seconds: float = Field(gt=0, le=86400)
    deadline_unix: float | None = Field(default=None, gt=0)
    grace_seconds: float = Field(default=0.2, ge=0, le=10)


class CancellationRequest(VersionedRecord):
    job_id: JobIdentifier
    requested_at: float = Field(ge=0)
    reason: str = Field(default="USER_REQUEST", max_length=256)


class SchedulerDecision(VersionedRecord):
    sequence: int = Field(ge=1)
    job_id: JobIdentifier
    timestamp: float = Field(ge=0)
    policy: Literal["fifo", "priority", "shortest", "best_fit", "aging", "fair_share"]
    reason: str


class QueueSnapshot(VersionedRecord):
    timestamp: float = Field(ge=0)
    job_ids: tuple[JobIdentifier, ...]
    capacity: int = Field(ge=1)


class ResourceSnapshot(VersionedRecord):
    timestamp: float = Field(ge=0)
    cpu_reserved: int = Field(ge=0)
    memory_reserved_mb: int = Field(ge=0)
    slots_reserved: int = Field(ge=0)
    capacity: ResourceRequest
    advisory: Literal[True] = True


class ExecutionMetrics(VersionedRecord):
    duration_seconds: float | None = Field(default=None, ge=0)
    queue_wait_seconds: float | None = Field(default=None, ge=0)
    startup_seconds: float | None = Field(default=None, ge=0)
    computation_seconds: float | None = Field(default=None, ge=0)
    duration_clock: Literal["monotonic"] = "monotonic"
    cleanup_seconds: float | None = Field(default=None, ge=0)
    admission_seconds: float | None = Field(default=None, ge=0)
    scheduling_seconds: float | None = Field(default=None, ge=0)
    queue_wait_estimated: bool = False
    peak_memory_mb: float | None = Field(default=None, ge=0)


class MetricSample(VersionedRecord):
    sequence: int = Field(ge=1)
    timestamp: float = Field(ge=0)
    queue_depth: int = Field(ge=0)
    active_slots: int = Field(ge=0)
    reserved_cpu: int = Field(ge=0)
    reserved_memory_mb: int = Field(ge=0)
    cpu_percent: float | None = Field(default=None, ge=0, le=100)
    host_memory_mb: float | None = Field(default=None, ge=0)


class ArtifactReference(VersionedRecord):
    sha256: Digest
    size_bytes: int = Field(ge=0, le=16 * 1024 * 1024)
    format: Literal["json", "npy", "csv"]
    dtype: str | None = None
    shape: list[Annotated[int, Field(ge=0)]] | None = Field(default=None, max_length=8)


class ProvenanceRecord(VersionedRecord):
    spec_sha256: Digest
    workload: str
    workload_version: str
    python: str
    platform: str
    numpy: str
    seed: int | None
    scheduler: str
    backend: Literal["process", "thread", "inprocess"]
    attempt: int = Field(ge=1)
    resources: ResourceRequest
    output_sha256: Digest | None
    error: str | None
    started_at: float | None = Field(default=None, ge=0)
    ended_at: float | None = Field(default=None, ge=0)
    duration_seconds: float | None = Field(default=None, ge=0)
    input_artifact_hashes: tuple[Digest, ...] = ()


class RecoveryRecord(VersionedRecord):
    job_id: JobIdentifier
    timestamp: float = Field(ge=0)
    action: Literal["REQUEUED", "ABANDONED", "CANCELLED", "PRESERVED"]
    reason: str


class RuntimeSettings(VersionedRecord):
    capacity: ResourceRequest
    policy: Literal[
        "fifo", "priority", "shortest", "best_fit", "aging", "fair_share"
    ] = "fifo"
    queue_capacity: int = Field(default=1000, ge=1, le=100000)
    max_job_cpu_cores: int | None = Field(default=None, ge=1)
    max_job_memory_mb: int | None = Field(default=None, ge=1)
    trusted_plugins: tuple[str, ...] = Field(default=(), max_length=32)


class ArtifactImport(VersionedRecord):
    format: Literal["json", "npy", "csv"] = "json"
    values: object
    pin: bool = True


class ArtifactPin(VersionedRecord):
    pinned: bool


class ArtifactCollection(VersionedRecord):
    dry_run: bool = True
    min_age_seconds: float = Field(default=86400, ge=0, le=31536000)
