"""Run from a clean environment to verify an installed wheel, outside the checkout."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import icd
from icd.sdk import Dispatcher, JobDefinition, ResourceRequest


def main() -> None:
    package = Path(icd.__file__).resolve()
    assert "site-packages" in str(package), package
    assert (package.parent / "static" / "index.html").is_file()
    with tempfile.TemporaryDirectory(prefix="icd-installed-") as root:
        with Dispatcher(root, capacity=ResourceRequest(2, 512, 2)) as dispatcher:
            job_id = dispatcher.submit(
                JobDefinition(workload="primes", parameters={"limit": 10})
            )
            dispatcher.run_until_idle()
            assert dispatcher.status(job_id)["status"] == "SUCCEEDED"
            assert dispatcher.result(job_id) == {"primes": [2, 3, 5, 7]}
            assert dispatcher.provenance(job_id)
        with Dispatcher(root) as reopened:
            assert reopened.result(job_id) == {"primes": [2, 3, 5, 7]}
    print(
        json.dumps(
            {
                "version": icd.__version__,
                "installed_from": str(package),
                "checks": "static assets, fresh process, numerical result, provenance, restart",
            }
        )
    )


if __name__ == "__main__":
    main()
