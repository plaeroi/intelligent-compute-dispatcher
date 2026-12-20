import os
import subprocess
import sys

from icd.process_family import ProcessFamily


def test_owned_descendant_is_terminated_with_family():
    script = "import sys,subprocess;sys.stdin.buffer.read(1);p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);print(p.pid,flush=True);sys.stdin.buffer.read()"
    parent = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=False,
        start_new_session=os.name != "nt",
    )
    family = ProcessFamily(parent)
    try:
        parent.stdin.write(b"R")
        parent.stdin.flush()
        child_pid = int(parent.stdout.readline())
        import psutil

        child = psutil.Process(child_pid)
        family.close()
        parent.wait(timeout=5)
        child.wait(timeout=5)
    finally:
        family.close()
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        parent.stdin.close()
        parent.stdout.close()
