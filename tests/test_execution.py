import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from icd.contracts import JobDefinition, JobStatus
from icd.execution import execute


@pytest.mark.parametrize("backend", ["process", "thread", "inprocess"])
def test_real_execution(backend):
    result = execute(
        JobDefinition(workload="primes", parameters={"limit": 10}, backend=backend)
    )
    assert result.status == JobStatus.SUCCEEDED, result.error
    assert result.output == {"primes": [2, 3, 5, 7]}
    assert result.duration_seconds >= 0


def test_spawn_timeout_confirmed_cleanup():
    result = execute(
        JobDefinition(
            workload="cpu", parameters={"iterations": 100000000}, timeout_seconds=0.001
        )
    )
    assert result.status == JobStatus.TIMED_OUT
    assert result.termination_confirmed


def test_running_process_cancellation_handshake():
    cancel = threading.Event()
    started = threading.Event()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            execute,
            JobDefinition(workload="cpu", parameters={"iterations": 100000000}),
            cancel,
            started,
        )
        assert started.wait(10)
        cancel.set()
        result = future.result(timeout=10)
    assert result.status == JobStatus.CANCELLED
    assert result.termination_confirmed


def test_pre_cancelled_job_never_starts():
    cancel = threading.Event()
    cancel.set()
    started = threading.Event()
    result = execute(JobDefinition(workload="primes"), cancel, started)
    assert result.status == JobStatus.CANCELLED
    assert not started.is_set()


def test_worker_crash_detected(monkeypatch):
    import subprocess

    import icd.execution as module

    original = subprocess.Popen

    def crash(*args, **kwargs):
        process = original(*args, **kwargs)
        process.kill()
        process.wait(timeout=5)
        return process

    monkeypatch.setattr(module.subprocess, "Popen", crash)
    result = execute(JobDefinition(workload="primes"))
    assert result.status == JobStatus.FAILED
    assert result.error == "WORKER_CRASH"


def test_thread_cooperative_cancel():
    cancel = threading.Event()
    started = threading.Event()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            execute,
            JobDefinition(
                workload="cpu", parameters={"iterations": 100000000}, backend="thread"
            ),
            cancel,
            started,
        )
        assert started.wait(5)
        cancel.set()
        result = future.result(timeout=2)
    assert result.status == JobStatus.CANCELLED


def test_global_deadline_before_execution():
    result = execute(JobDefinition(workload="primes", deadline_unix=1))
    assert result.status == JobStatus.TIMED_OUT


def test_parent_crash_terminates_windows_worker():
    import ctypes
    import os
    import subprocess
    import sys

    if os.name != "nt":
        pytest.skip("Windows process-handle termination check")
    script = """
import icd.execution as e
from icd.contracts import JobDefinition
original=e.subprocess.Popen
def launch(*a,**kw):
    p=original(*a,**kw)
    print(p.pid,flush=True)
    return p
e.subprocess.Popen=launch
e.execute(JobDefinition(workload="cpu",parameters={"iterations":100000000}))
"""
    parent = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True
    )
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = None
    try:
        child_pid = int(parent.stdout.readline())
        handle = kernel.OpenProcess(0x00100000, False, child_pid)
        assert handle
        parent.kill()
        parent.wait(timeout=5)
        assert kernel.WaitForSingleObject(handle, 10000) == 0
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        if parent.stdout:
            parent.stdout.close()
        if handle:
            kernel.CloseHandle(handle)
