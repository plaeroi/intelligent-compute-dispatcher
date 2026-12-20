"""Workspace-owned artifact metadata, previews and conservative garbage collection."""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any

import numpy as np

from .artifacts import ArtifactStore
from .persistence import Store
from .records import ArtifactReference


def json_preview(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if type(value) is int and abs(value) > 2**53 - 1:
        return str(value)
    if isinstance(value, list):
        return [json_preview(x) for x in value]
    if isinstance(value, dict):
        return {k: json_preview(v) for k, v in value.items()}
    return value


class ArtifactCatalog:
    def __init__(self, store: Store, artifacts: ArtifactStore):
        self.store = store
        self.artifacts = artifacts

    def register(self, ref: dict[str, Any], pin: bool = False) -> dict[str, Any]:
        record = ArtifactReference.model_validate_json(json.dumps(ref))
        with self.store.transaction():
            self.store.connection.execute(
                "INSERT INTO artifacts(sha256,record,pinned,created) VALUES (?,?,?,?) ON CONFLICT(sha256) DO UPDATE SET pinned=MAX(artifacts.pinned,excluded.pinned)",
                (record.sha256, record.model_dump_json(), int(pin), time.time()),
            )
        return ref

    def import_value(
        self, value: Any, format: str = "json", pin: bool = True
    ) -> dict[str, Any]:
        if type(pin) is not bool:
            raise ValueError("invalid pin")
        if format == "json":
            ref = self.artifacts.put_json(value)
        elif format in {"npy", "csv"}:
            values = np.asarray(value)
            ref = (
                self.artifacts.put_array(values)
                if format == "npy"
                else self.artifacts.put_csv(values)
            )
        else:
            raise ValueError("unsupported artifact format")
        return self.register(ref, pin)

    def import_bytes(
        self, data: bytes, format: str, pin: bool = True
    ) -> dict[str, Any]:
        if len(data) > self.artifacts.max_bytes:
            raise ValueError("ARTIFACT_TOO_LARGE")
        if format == "json":
            try:
                return self.import_value(json.loads(data), "json", pin)
            except RecursionError as error:
                raise ValueError("JSON_TOO_DEEP") from error
        if format not in {"npy", "csv"}:
            raise ValueError("unsupported artifact format")
        ref = self.artifacts._put_bytes(data)
        values = (
            self.artifacts.read_array(ref["sha256"])
            if format == "npy"
            else self.artifacts.read_csv(ref["sha256"])
        )
        ref.update(
            {"format": format, "dtype": str(values.dtype), "shape": list(values.shape)}
        )
        self.artifacts._metadata(ref)
        return self.register(ref, pin)

    def list(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid pagination")
        with self.store._lock:
            rows = self.store.connection.execute(
                "SELECT record,pinned,created FROM artifacts ORDER BY created DESC,sha256 LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            total = self.store.connection.execute(
                "SELECT COUNT(*) FROM artifacts"
            ).fetchone()[0]
        return {
            "schema_version": 1,
            "items": [
                {
                    **ArtifactReference.model_validate_json(r["record"]).model_dump(
                        mode="json"
                    ),
                    "pinned": bool(r["pinned"]),
                    "created": r["created"],
                }
                for r in rows
            ],
            "total": total,
        }

    def preview(self, digest: str, limit: int = 1024) -> dict[str, Any]:
        if not 1 <= limit <= 4096:
            raise ValueError("invalid preview limit")
        ref = self.artifacts.describe(digest)
        if ref["format"] == "json":
            value = self.artifacts.read_json(digest)
            encoded = json.dumps(value, allow_nan=False)
            return {
                **ref,
                "preview": value if len(encoded) <= 65536 else None,
                "truncated": len(encoded) > 65536,
            }
        values = (
            self.artifacts.read_array(digest)
            if ref["format"] == "npy"
            else self.artifacts.read_csv(digest)
        )
        if values.size <= limit:
            preview = values.tolist()
        else:
            preview = values.reshape(-1)[:limit].tolist()
        if values.dtype.kind == "c":
            preview = {
                "real": values.real.reshape(-1)[:limit].tolist(),
                "imaginary": values.imag.reshape(-1)[:limit].tolist(),
            }
        return {
            **ref,
            "preview": json_preview(preview),
            "truncated": values.size > limit,
            "preview_encoding": "Non-finite floats use null; integers beyond JavaScript's exact range use decimal strings. Downloads retain the original numeric data.",
        }

    def pin(self, digest: str, pinned: bool) -> None:
        if type(pinned) is not bool:
            raise ValueError("invalid pin")
        self.register(self.artifacts.describe(digest))
        with self.store.transaction():
            self.store.connection.execute(
                "UPDATE artifacts SET pinned=? WHERE sha256=?", (int(pinned), digest)
            )

    def collect(
        self, dry_run: bool = True, min_age_seconds: float = 86400
    ) -> dict[str, Any]:
        if (
            type(dry_run) is not bool
            or not math.isfinite(min_age_seconds)
            or min_age_seconds < 0
        ):
            raise ValueError("invalid collection policy")
        with self.store.transaction():
            roots = {
                r[0]
                for r in self.store.connection.execute(
                    "SELECT sha256 FROM artifacts WHERE pinned=1"
                )
            }
            for row in self.store.jobs():
                if row["output_hash"]:
                    roots.add(row["output_hash"])
                roots.update(
                    json.loads(row["spec"]).get("input_artifacts", {}).values()
                )
            eligible = []
            removed = []
            for path in sorted(self.artifacts.root.glob("[0-9a-f][0-9a-f]/*")):
                digest = path.name
                if (
                    not re.fullmatch(r"[0-9a-f]{64}", digest)
                    or digest[:2] != path.parent.name
                    or path.is_symlink()
                    or path.parent.is_symlink()
                    or not path.is_file()
                ):
                    continue
                if (
                    digest in roots
                    or time.time() - path.stat().st_mtime < min_age_seconds
                ):
                    continue
                safe = self.artifacts._path(digest)
                eligible.append(digest)
                if not dry_run:
                    safe.unlink()
                    safe.with_suffix(".meta.json").unlink(missing_ok=True)
                    self.store.connection.execute(
                        "DELETE FROM artifacts WHERE sha256=?", (digest,)
                    )
                    removed.append(digest)
        return {
            "schema_version": 1,
            "dry_run": dry_run,
            "eligible": eligible,
            "removed": removed,
            "protected_references": len(roots),
        }
