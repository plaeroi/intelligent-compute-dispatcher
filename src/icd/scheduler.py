"""Deterministic scheduling and atomic advisory reservations."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .contracts import (
    TERMINAL,
    JobDefinition,
    ResourceRequest,
    ResourceUsage,
    resource_values,
)
from .contracts import JobStatus as S
from .workloads import Registry, registry

EDGES = {
    S.CREATED: {S.VALIDATED, S.FAILED},
    S.VALIDATED: {S.QUEUED, S.FAILED},
    S.QUEUED: {S.ADMITTED, S.CANCELLED, S.FAILED, S.TIMED_OUT},
    S.ADMITTED: {S.STARTING, S.CANCELLING, S.FAILED, S.RECOVERING},
    S.STARTING: {
        S.RUNNING,
        S.CANCELLING,
        S.FAILED,
        S.TIMED_OUT,
        S.RECOVERING,
        S.RETRY_WAIT,
    },
    S.RUNNING: {
        S.SUCCEEDED,
        S.FAILED,
        S.TIMED_OUT,
        S.CANCELLING,
        S.RECOVERING,
        S.RETRY_WAIT,
    },
    S.CANCELLING: {S.CANCELLED, S.FAILED, S.RECOVERING},
    S.RETRY_WAIT: {S.QUEUED, S.CANCELLED, S.FAILED, S.TIMED_OUT},
    S.RECOVERING: {S.RETRY_WAIT, S.FAILED, S.CANCELLED, S.TIMED_OUT},
    S.FAILED: set(),
    S.TIMED_OUT: set(),
    S.SUCCEEDED: set(),
    S.CANCELLED: set(),
}


def transition(source: S, target: S) -> S:
    if target not in EDGES[source]:
        raise ValueError(f"INVALID_TRANSITION:{source.value}:{target.value}")
    return target


class ResourceLedger:
    """Accounting only; does not impose operating-system quotas."""

    def __init__(self, capacity: ResourceRequest):
        self.capacity = capacity
        self.allocations: dict[str, ResourceRequest] = {}
        self._lock = threading.RLock()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            used = {
                key: sum(getattr(v, key) for v in self.allocations.values())
                for key in resource_values(self.capacity)
            }
            return {
                "capacity": resource_values(self.capacity),
                "used": used,
                "advisory": True,
            }

    @property
    def used(self) -> ResourceUsage:
        return ResourceUsage(**self.snapshot()["used"])

    def fits_capacity(self, request: ResourceRequest) -> bool:
        return all(
            value <= getattr(self.capacity, key)
            for key, value in resource_values(request).items()
        )

    def reserve(self, job_id: str, request: ResourceRequest) -> bool:
        with self._lock:
            if job_id in self.allocations:
                raise ValueError("DUPLICATE_RESERVATION")
            used = self.snapshot()["used"]
            if any(
                used[key] + value > getattr(self.capacity, key)
                for key, value in resource_values(request).items()
            ):
                return False
            self.allocations[job_id] = request
            return True

    def release(self, job_id: str) -> None:
        with self._lock:
            self.allocations.pop(job_id, None)


POLICIES = ("fifo", "priority", "shortest", "best_fit", "aging", "fair_share")


class Scheduler:
    def __init__(
        self,
        capacity: ResourceRequest,
        queue_capacity: int = 1000,
        policy: str = "fifo",
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        workloads: Registry | None = None,
    ):
        if policy not in POLICIES:
            raise ValueError("unsupported scheduler policy")
        if type(queue_capacity) is not int or not 1 <= queue_capacity <= 100000:
            raise ValueError("invalid queue capacity")
        self.policy = policy
        self.registry = workloads or registry
        self.clock = clock
        self.wall_clock = wall_clock
        self.submitted_at: dict[str, float] = {}
        self.project_service: dict[str, float] = {}
        self.ledger = ResourceLedger(capacity)
        self.queue_capacity = queue_capacity
        self.jobs: dict[str, JobDefinition] = {}
        self.states: dict[str, S] = {}
        self.events: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.last_decision_seconds = 0.0
        self._lock = threading.RLock()

    def _move(self, job_id: str, target: S, reason: str) -> None:
        source = self.states[job_id]
        self.states[job_id] = transition(source, target)
        self.events.append(
            {
                "schema_version": 1,
                "job_id": job_id,
                "source": source.value,
                "target": target.value,
                "reason": reason,
                "timestamp": time.time(),
            }
        )

    def submit(self, job: JobDefinition) -> str:
        # Freeze caller-owned nested values through the validated JSON boundary.
        import json

        job = JobDefinition.from_dict(json.loads(job.to_json()))
        self.registry.validate(job.workload, job.parameters)
        with self._lock:
            if job.id in self.jobs:
                raise ValueError("DUPLICATE_JOB")
            if not self.ledger.fits_capacity(job.resources):
                raise ValueError("CAPACITY_EXCEEDED")
            if any(dep not in self.jobs for dep in job.dependencies):
                raise ValueError("MISSING_DEPENDENCY")
            # Existing nodes are immutable and only backward references are accepted;
            # this is a stable topological submission order and excludes cycles.
            if self.queue_positions_used() >= self.queue_capacity:
                raise ValueError("QUEUE_FULL")
            self.jobs[job.id] = job
            self.states[job.id] = S.CREATED
            self.submitted_at[job.id] = self.clock()
            self._move(job.id, S.VALIDATED, "INPUT_VALID")
            self._move(job.id, S.QUEUED, "SUBMITTED")
            return job.id

    def queue_positions_used(self) -> int:
        with self._lock:
            return sum(
                state in {S.QUEUED, S.RETRY_WAIT}
                or (
                    state not in TERMINAL
                    and job_id in self.jobs
                    and self.jobs[job_id].retry.max_attempts > 1
                )
                for job_id, state in self.states.items()
            )

    def expire_waiting(self) -> list[str]:
        with self._lock:
            now = self.wall_clock()
            expired = []
            for job_id, job in self.jobs.items():
                if (
                    self.states[job_id] in {S.QUEUED, S.RETRY_WAIT}
                    and job.deadline_unix is not None
                    and job.deadline_unix <= now
                ):
                    self._move(job_id, S.TIMED_OUT, "GLOBAL_DEADLINE_EXCEEDED")
                    expired.append(job_id)
            return expired

    def admit(self) -> JobDefinition | None:
        begin = time.monotonic()
        try:
            return self._admit()
        finally:
            self.last_decision_seconds = max(0, time.monotonic() - begin)

    def _admit(self) -> JobDefinition | None:
        with self._lock:
            self.expire_waiting()
            ordered = list(self.jobs.values())
            now = self.clock()
            if self.policy == "priority":
                ordered.sort(key=lambda job: -job.priority)
            elif self.policy == "shortest":
                ordered.sort(key=lambda job: job.estimated_seconds)
            elif self.policy == "best_fit":
                ordered.sort(
                    key=lambda job: (
                        -sum(
                            value / getattr(self.ledger.capacity, key)
                            for key, value in resource_values(job.resources).items()
                        )
                    )
                )
            elif self.policy == "aging":
                ordered.sort(
                    key=lambda job: (
                        -(job.priority + (now - self.submitted_at[job.id]) / 60)
                    )
                )
            elif self.policy == "fair_share":
                ordered.sort(
                    key=lambda job: (
                        (0, self.submitted_at[job.id])
                        if now - self.submitted_at[job.id] >= 60
                        else (1, self.project_service.get(job.project, 0))
                    )
                )
            for job in ordered:
                job_id = job.id
                if self.states[job_id] != S.QUEUED:
                    continue
                dependencies = [self.states[d] for d in job.dependencies]
                if any(s in TERMINAL and s != S.SUCCEEDED for s in dependencies):
                    self._move(job_id, S.FAILED, "DEPENDENCY_UNSUCCESSFUL")
                    continue
                if any(s != S.SUCCEEDED for s in dependencies):
                    continue
                if self.ledger.reserve(job_id, job.resources):
                    self._move(
                        job_id, S.ADMITTED, f"{self.policy.upper()}_RESOURCE_FIT"
                    )
                    # Estimated core-seconds charged on admission, including
                    # active work. This is project fairness, not measured CPU.
                    self.project_service[job.project] = (
                        self.project_service.get(job.project, 0)
                        + job.resources.cpu_cores * job.estimated_seconds
                    )
                    self.decisions.append(
                        {
                            "schema_version": 1,
                            "job_id": job_id,
                            "policy": self.policy,
                            "reason": "POLICY_ORDER_ELIGIBLE_RESOURCE_FIT",
                            "timestamp": time.time(),
                        }
                    )
                    return job
                if self.policy in {"aging", "fair_share"} and self.ledger.fits_capacity(
                    job.resources
                ):
                    # Drain existing work instead of indefinitely backfilling
                    # smaller requests ahead of the policy's selected ready job.
                    return None
            return None

    def queue_snapshot(self) -> dict[str, Any]:
        with self._lock:
            used = self.ledger.snapshot()["used"]
            items = []
            for job_id, job in self.jobs.items():
                status = self.states[job_id]
                if status not in {S.QUEUED, S.RETRY_WAIT}:
                    continue
                deps = [self.states[d] for d in job.dependencies]
                reason = "READY"
                if status == S.RETRY_WAIT:
                    reason = "RETRY_BACKOFF"
                elif any(s in TERMINAL and s != S.SUCCEEDED for s in deps):
                    reason = "DEPENDENCY_UNSUCCESSFUL"
                elif any(s != S.SUCCEEDED for s in deps):
                    reason = "DEPENDENCY_WAIT"
                elif not self.ledger.fits_capacity(job.resources):
                    reason = "CAPACITY_EXCEEDED"
                elif any(
                    used[k] + v > getattr(self.ledger.capacity, k)
                    for k, v in resource_values(job.resources).items()
                ):
                    reason = "RESOURCES_BUSY"
                items.append(
                    {
                        "job_id": job_id,
                        "status": status.value,
                        "reason": reason,
                        "priority": job.priority,
                        "wait_seconds": max(
                            0, self.clock() - self.submitted_at[job_id]
                        ),
                    }
                )
            return {
                "schema_version": 1,
                "policy": self.policy,
                "capacity": self.queue_capacity,
                "items": items,
            }

    def finish(self, job_id: str, status: S) -> None:
        with self._lock:
            if status not in TERMINAL:
                raise ValueError("terminal status required")
            if self.states[job_id] == S.ADMITTED:
                self._move(job_id, S.STARTING, "EXECUTION_START")
                self._move(job_id, S.RUNNING, "EXECUTION_STARTED")
            self._move(job_id, status, "EXECUTION_FINISHED")
            self.ledger.release(job_id)

    def cancel(self, job_id: str) -> None:
        with self._lock:
            if self.states[job_id] in {S.QUEUED, S.RETRY_WAIT}:
                self._move(job_id, S.CANCELLED, "CANCELLED_BEFORE_EXECUTION")
            elif (
                self.states[job_id] not in TERMINAL
                and self.states[job_id] != S.CANCELLING
            ):
                self._move(job_id, S.CANCELLING, "CANCELLATION_REQUESTED")
