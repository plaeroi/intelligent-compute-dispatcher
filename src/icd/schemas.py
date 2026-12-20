"""Publish the actual constructor/record schemas without loading plugins."""

from typing import Any

from pydantic import TypeAdapter

from . import records
from .contracts import JobDefinition, ResourceRequest, RetryPolicy
from .execution import ExecutionResult


def contract_schemas() -> dict[str, Any]:
    models = [
        JobDefinition,
        ResourceRequest,
        RetryPolicy,
        ExecutionResult,
        records.ResourceAllocation,
        records.WorkerCapabilities,
        records.WorkerDescriptor,
        records.ExecutionAttempt,
        records.JobEvent,
        records.TimeoutPolicy,
        records.CancellationRequest,
        records.SchedulerDecision,
        records.QueueSnapshot,
        records.ResourceSnapshot,
        records.ExecutionMetrics,
        records.ArtifactReference,
        records.ProvenanceRecord,
        records.RecoveryRecord,
        records.RuntimeSettings,
        records.RemoteWorkerDescriptor,
    ]
    return {model.__name__: TypeAdapter(model).json_schema() for model in models}
