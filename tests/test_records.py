import json

import pytest
from pydantic import ValidationError

from icd.records import (
    ArtifactReference,
    ExecutionAttempt,
    JobEvent,
    RemoteWorkerDescriptor,
)


def test_records_reject_unknown_versions_and_fields():
    for version in (2, True):
        with pytest.raises(ValidationError):
            JobEvent.model_validate_json(
                json.dumps(
                    {
                        "schema_version": version,
                        "sequence": 1,
                        "job_id": "job",
                        "source": "CREATED",
                        "target": "VALIDATED",
                        "timestamp": 1,
                        "reason": "VALID",
                    }
                )
            )
    with pytest.raises(ValidationError):
        ArtifactReference(sha256="../path", size_bytes=1, format="json")


def test_attempt_json_roundtrip():
    record = ExecutionAttempt.model_validate_json(
        '{"job_id":"j","number":1,"started":1,"ended":2,"status":"SUCCEEDED","duration":1,"error":null}'
    )
    assert ExecutionAttempt.model_validate_json(record.model_dump_json()) == record
    assert record.schema_version == 1


def test_remote_boundary_disabled():
    with pytest.raises(ValidationError):
        RemoteWorkerDescriptor(id="worker", enabled=True)
