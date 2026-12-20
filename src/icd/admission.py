"""Atomic immediate placement for trusted callers of the local scheduler."""

from .contracts import TERMINAL, JobDefinition, JobStatus
from .scheduler import Scheduler


def submit_immediate(scheduler: Scheduler, job: JobDefinition) -> str | None:
    """Return this job's assignment or decline without dispatching queued peers."""
    with scheduler._lock:
        if JobStatus.QUEUED in scheduler.states.values():
            return None
        key = scheduler.submit(job)
        admitted = scheduler.admit()
        if admitted is None:
            if scheduler.states[key] == JobStatus.QUEUED:
                scheduler.cancel(key)
            return None
        if admitted.id != key:
            raise RuntimeError("Unexpected admission identity")
        return key


def finish_assignment(
    scheduler: Scheduler, assignment_id: str, outcome: JobStatus
) -> JobStatus | None:
    """Finish once, returning the actual terminal state or None for unknown IDs."""
    if outcome not in TERMINAL:
        raise ValueError("terminal status required")
    with scheduler._lock:
        state = scheduler.states.get(assignment_id)
        if state is None or state in TERMINAL:
            return state
        if state == JobStatus.QUEUED:
            scheduler.cancel(assignment_id)
        else:
            if outcome == JobStatus.CANCELLED:
                scheduler.cancel(assignment_id)
            scheduler.finish(assignment_id, outcome)
        return scheduler.states[assignment_id]
