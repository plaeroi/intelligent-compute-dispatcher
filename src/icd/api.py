"""Optional authenticated loopback management API, with no cookie sessions."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .contracts import TERMINAL, JobDefinition, JobStatus
from .dispatcher import Dispatcher, RecoveryRequired
from .records import ArtifactCollection, ArtifactImport, ArtifactPin
from .security import SessionManager, bounded_json_depth


def _dispatcher(request: Request) -> Dispatcher:
    return cast(Dispatcher, request.app.state.dispatcher)


def create_app(
    workspace: str | Path,
    *,
    token: str,
    session_ttl_seconds: float = 86400,
    token_file: Path | None = None,
) -> FastAPI:
    session = SessionManager(token, session_ttl_seconds, token_file=token_file)
    stop = threading.Event()
    wake = threading.Event()
    streams = asyncio.Semaphore(8)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        dispatcher = Dispatcher(workspace)
        app.state.dispatcher = dispatcher
        app.state.runner_error = None

        def runner() -> None:
            while not stop.is_set():
                try:
                    dispatcher.run_until_idle()
                except Exception as error:
                    app.state.runner_error = type(error).__name__
                    break
                wake.wait(0.1)
                wake.clear()

        thread = threading.Thread(target=runner, name="icd-api-dispatch", daemon=False)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            await asyncio.to_thread(dispatcher.close)
            await asyncio.to_thread(thread.join)

    app = FastAPI(
        title="Intelligent Compute Dispatcher",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Any:
        if request.url.path.startswith("/api/"):
            authorization = request.headers.get("authorization", "")
            if not authorization.startswith("Bearer ") or not session.verify(
                authorization[7:]
            ):
                return JSONResponse(
                    {"error": {"code": "UNAUTHORIZED"}}, status_code=401
                )
            origin = request.headers.get("origin")
            if (
                origin
                and origin != f"{request.url.scheme}://{request.headers.get('host')}"
            ):
                return JSONResponse(
                    {"error": {"code": "ORIGIN_REJECTED"}}, status_code=403
                )
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > (
                    16 * 1024 * 1024
                    if request.url.path in {"/api/artifacts", "/api/artifacts/upload"}
                    else 65536
                ):
                    return JSONResponse(
                        {"error": {"code": "REQUEST_TOO_LARGE"}}, status_code=413
                    )
                data.extend(chunk)
            request._body = bytes(data)
            if request.url.path != "/api/artifacts/upload":
                try:
                    bounded_json_depth(request._body)
                except ValueError:
                    return JSONResponse(
                        {"error": {"code": "JSON_NESTING_LIMIT"}}, status_code=422
                    )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(ValueError)
    async def invalid(request: Request, error: ValueError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": "INVALID_INPUT", "message": str(error)[:256]}},
            status_code=422,
        )

    @app.exception_handler(KeyError)
    async def missing(request: Request, error: KeyError) -> JSONResponse:
        return JSONResponse({"error": {"code": "NOT_FOUND"}}, status_code=404)

    @app.exception_handler(RecoveryRequired)
    async def recovery_required(
        request: Request, error: RecoveryRequired
    ) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": "DISPATCHER_RECOVERY_REQUIRED"}}, status_code=503
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_query(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse({"error": {"code": "INVALID_QUERY"}}, status_code=422)

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        return {
            "ok": request.app.state.runner_error is None,
            "runner_error": request.app.state.runner_error,
        }

    @app.get("/api/info")
    def info(request: Request) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "name": "Intelligent Compute Dispatcher",
            "version": __version__,
            "remote_execution": False,
            "resource_limits": "advisory",
            "workloads": {
                name: {"defaults": w.defaults, "limits": w.limits}
                for name, w in _dispatcher(request).registry.entries.items()
            },
        }

    @app.get("/api/jobs")
    def jobs(
        request: Request,
        limit: int = Query(100, ge=1, le=100),
        offset: int = Query(0, ge=0, le=1000000),
    ) -> dict[str, Any]:
        dispatcher = _dispatcher(request)
        with dispatcher.store._lock:
            total = dispatcher.store.connection.execute(
                "SELECT COUNT(*) FROM jobs"
            ).fetchone()[0]
        return {"items": dispatcher.jobs(limit, offset), "total": total}

    @app.post("/api/jobs", status_code=201)
    async def submit(request: Request) -> dict[str, str]:
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("job must be an object")
            job = JobDefinition.from_dict(payload)
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError("invalid job JSON") from error
        job_id = _dispatcher(request).submit(job)
        wake.set()
        return {"id": job_id}

    @app.get("/api/jobs/{job_id}")
    def status(job_id: str, request: Request) -> dict[str, Any]:
        return _dispatcher(request).status(job_id)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str, request: Request) -> dict[str, Any]:
        _dispatcher(request).cancel(job_id)
        return _dispatcher(request).status(job_id)

    @app.get("/api/jobs/{job_id}/events")
    def events(
        job_id: str, request: Request, after: int = Query(0, ge=0)
    ) -> list[dict[str, Any]]:
        _dispatcher(request).status(job_id)
        return _dispatcher(request).store.events(job_id, after, 1000)

    @app.get("/api/jobs/{job_id}/provenance")
    def provenance(job_id: str, request: Request) -> dict[str, Any]:
        return _dispatcher(request).provenance(job_id)

    @app.get("/api/jobs/{job_id}/events/stream")
    async def stream(
        job_id: str,
        request: Request,
        after: int = Query(0, ge=0),
        max_events: int = Query(1000, ge=1, le=1000),
        max_duration_seconds: float = Query(30, gt=0, le=30),
    ) -> Response:
        dispatcher = _dispatcher(request)
        dispatcher.status(job_id)
        if streams.locked():
            return JSONResponse({"error": {"code": "STREAM_LIMIT"}}, status_code=503)
        await streams.acquire()
        credential = request.headers.get("authorization", "")[7:]

        async def generate() -> AsyncIterator[str]:
            import time

            cursor = after
            count = 0
            end = time.monotonic() + max_duration_seconds
            try:
                while (
                    count < max_events
                    and time.monotonic() < end
                    and session.verify(credential)
                ):
                    if await request.is_disconnected():
                        break
                    # A terminal status must precede the final event snapshot.
                    terminal = (
                        JobStatus(dispatcher.status(job_id)["status"]) in TERMINAL
                    )
                    rows = dispatcher.store.events(job_id, cursor, max_events - count)
                    for row in rows:
                        cursor = row["sequence"]
                        count += 1
                        yield "data: " + json.dumps(row) + "\n\n"
                    if terminal or count >= max_events:
                        break
                    await asyncio.sleep(0.05)
            finally:
                streams.release()

        return StreamingResponse(generate(), media_type="text/event-stream")

    @app.get("/api/jobs/{job_id}/result")
    def result(job_id: str, request: Request) -> Any:
        return _dispatcher(request).result(job_id)

    @app.get("/api/resources")
    def resources(request: Request) -> dict[str, Any]:
        return _dispatcher(request).scheduler.ledger.snapshot()

    @app.get("/api/metrics")
    def metrics(request: Request) -> dict[str, Any]:
        return _dispatcher(request).metrics()

    @app.get("/api/queue")
    def queue(request: Request) -> list[dict[str, Any]]:
        return [
            r
            for r in _dispatcher(request).jobs()
            if r["status"] in {"QUEUED", "RETRY_WAIT"}
        ][:100]

    @app.get("/api/workers")
    def workers(request: Request) -> dict[str, Any]:
        return _dispatcher(request).workers()

    @app.get("/api/queue/snapshot")
    def queue_snapshot(request: Request) -> dict[str, Any]:
        snapshot = _dispatcher(request).scheduler.queue_snapshot()
        snapshot["total"] = len(snapshot["items"])
        snapshot["items"] = snapshot["items"][:100]
        return snapshot

    @app.get("/api/plugins")
    def plugins() -> dict[str, Any]:
        import importlib.metadata

        return {
            "items": [
                {
                    "name": entry.name,
                    "distribution": entry.dist.name if entry.dist else "unknown",
                    "version": entry.dist.version if entry.dist else "unknown",
                }
                for entry in importlib.metadata.entry_points(group="icd.workloads")
            ]
        }

    @app.get("/api/contracts")
    def schemas() -> dict[str, Any]:
        from .schemas import contract_schemas

        return contract_schemas()

    @app.post("/api/artifacts/upload", status_code=201)
    async def upload_artifact(
        request: Request, format: str = Query(..., pattern="^(json|npy|csv)$")
    ) -> dict[str, Any]:
        dispatcher = _dispatcher(request)
        data = await request.body()
        with dispatcher._lock:
            return dispatcher.catalog.import_bytes(data, format)

    @app.get("/api/settings")
    def settings(request: Request) -> dict[str, Any]:
        return _dispatcher(request).settings()

    @app.patch("/api/settings")
    async def configure(request: Request) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("settings must be an object")
        result = _dispatcher(request).configure(payload)
        wake.set()
        return result

    @app.get("/api/session")
    def session_info() -> dict[str, Any]:
        return session.info()

    @app.post("/api/session/rotate")
    def rotate() -> dict[str, Any]:
        return {"token": session.rotate(), **session.info()}

    @app.get("/api/artifacts")
    def artifacts(
        request: Request,
        limit: int = Query(100, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        return _dispatcher(request).list_artifacts(limit, offset)

    @app.post("/api/artifacts", status_code=201)
    async def import_artifact(request: Request) -> dict[str, Any]:
        payload = ArtifactImport.model_validate_json(await request.body())
        return _dispatcher(request).import_artifact(
            payload.values,
            payload.format,
            payload.pin,
        )

    @app.get("/api/artifacts/{digest}/preview")
    def preview(digest: str, request: Request) -> dict[str, Any]:
        return _dispatcher(request).preview_artifact(digest)

    @app.get("/api/artifacts/{digest}/download")
    def download(digest: str, request: Request) -> Response:
        store = _dispatcher(request).artifacts
        ref = store.describe(digest)
        return Response(
            store._read_bytes(digest),
            media_type={
                "json": "application/json",
                "csv": "text/csv",
                "npy": "application/octet-stream",
            }[ref["format"]],
            headers={
                "Content-Disposition": f'attachment; filename="{digest}.{ref["format"]}"'
            },
        )

    @app.post("/api/artifacts/{digest}/pin")
    async def pin(digest: str, request: Request) -> dict[str, bool]:
        payload = ArtifactPin.model_validate_json(await request.body())
        with _dispatcher(request)._lock:
            _dispatcher(request).catalog.pin(digest, payload.pinned)
        return {"ok": True}

    @app.post("/api/artifacts/collect")
    async def collect(request: Request) -> dict[str, Any]:
        payload = ArtifactCollection.model_validate_json(await request.body())
        return _dispatcher(request).collect_artifacts(
            dry_run=payload.dry_run,
            min_age_seconds=payload.min_age_seconds,
        )

    @app.get("/api/artifacts/{digest}")
    def artifact(digest: str, request: Request) -> Any:
        try:
            return _dispatcher(request).artifacts.read_json(digest)
        except FileNotFoundError as error:
            raise KeyError(digest) from error

    static = Path(__file__).parent / "static"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="studio")
    return app
