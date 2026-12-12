from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .engine import _peak_rss_mib, process_run
from .http_input import parse_request_body
from .reporting import write_result_files
from .storage import (
    connect,
    create_run,
    init_db,
    metrics_row,
    query_assignments,
    query_inconsistencies,
    query_swaps,
    run_row,
    segment_summaries,
    set_run_status,
    store_metrics,
)


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("INSPECTION_DATA_DIR", ROOT / "results")).resolve()
DB_PATH = DATA_DIR / "inspection.db"
RESULTS_DIR = DATA_DIR / "runs"

app = FastAPI(
    title="区域巡检推理服务",
    version="1.0.0",
    description=(
        "提交副本、制品、请求与换版事件资料，得到逐请求执行归属、"
        "段级采信结论、版本不一致清单和换版审计指标。"
    ),
)

_THREAD_LOCK = threading.Lock()
_JOBS: dict[str, threading.Thread] = {}


@app.on_event("startup")
def startup() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    init_db(DB_PATH)


def _run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10]


def _process_and_report(
    run_id: str,
    inputs: Any,
    created_at: float,
) -> dict[str, Any]:
    result_dir = RESULTS_DIR / run_id
    result_dir.mkdir(parents=True, exist_ok=True)
    metrics = process_run(
        DB_PATH,
        result_dir,
        run_id,
        inputs,
        created_at=created_at,
    )
    conn = connect(DB_PATH)
    try:
        metrics["end_to_end_s"] = max(metrics["end_to_end_s"], time.time() - created_at)
        metrics["peak_rss_mib"] = max(metrics["peak_rss_mib"], _peak_rss_mib())
        metrics["memory_1024_time_240_met"] = (
            metrics["peak_rss_mib"] <= 1024.0 and metrics["end_to_end_s"] <= 240.0
        )
        metrics["memory_700_time_400_met"] = (
            metrics["peak_rss_mib"] <= 700.0 and metrics["end_to_end_s"] <= 400.0
        )
        store_metrics(conn, run_id, metrics)
        conn.commit()
    finally:
        conn.close()
    summary = write_result_files(DB_PATH, run_id, result_dir)
    return summary


def _job_payload(run_id: str, sync: bool) -> dict[str, Any]:
    conn = connect(DB_PATH)
    try:
        run = run_row(conn, run_id)
        metrics = metrics_row(conn, run_id)
    finally:
        conn.close()
    return {
        "run_id": run_id,
        "status": run["status"] if run else "queued",
        "result_dir": run["result_dir"] if run else None,
        "metrics": metrics,
        "endpoints": {
            "status": f"/api/v1/jobs/{run_id}/status",
            "segments": f"/api/v1/jobs/{run_id}/segments",
            "assignments": f"/api/v1/jobs/{run_id}/assignments",
            "inconsistencies": f"/api/v1/jobs/{run_id}/inconsistencies",
            "swaps": f"/api/v1/jobs/{run_id}/swaps",
            "metrics": f"/api/v1/jobs/{run_id}/metrics",
            "result": f"/api/v1/jobs/{run_id}/result",
        },
    }


def _mark_failed(run_id: str, exc: BaseException) -> None:
    conn = connect(DB_PATH)
    try:
        set_run_status(conn, run_id, "failed", f"{type(exc).__name__}: {exc}")
    finally:
        conn.close()


async def _submit(request: Request) -> JSONResponse:
    body = await request.body()
    if not body:
        return JSONResponse(status_code=400, content={"detail": "empty request body"})
    try:
        inputs = parse_request_body(request.headers.get("content-type", ""), body)
    except Exception as exc:
        return JSONResponse(
            status_code=422,
            content={"detail": f"input parse failed: {type(exc).__name__}: {exc}"},
        )
    run_id = _run_id()
    created_at = time.time()
    result_dir = RESULTS_DIR / run_id
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    result_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(DB_PATH)
    try:
        create_run(
            conn,
            run_id,
            len(inputs.requests),
            str(result_dir),
            inputs.warnings,
        )
    finally:
        conn.close()

    query = request.query_params
    requested_async = query.get("async", "").lower() in {"1", "true", "yes"}
    requested_sync = query.get("wait", "").lower() in {"1", "true", "yes"}
    synchronous = query.get("sync", "").lower() in {"1", "true", "yes"}
    run_async = requested_async and not requested_sync and not synchronous
    if query.get("wait", "").lower() in {"0", "false", "no"}:
        run_async = True

    if run_async:
        def worker() -> None:
            try:
                _process_and_report(run_id, inputs, created_at)
            except Exception as exc:
                _mark_failed(run_id, exc)
            finally:
                with _THREAD_LOCK:
                    _JOBS.pop(run_id, None)

        thread = threading.Thread(target=worker, name=f"inspection-{run_id}", daemon=True)
        with _THREAD_LOCK:
            _JOBS[run_id] = thread
        thread.start()
        payload = _job_payload(run_id, sync=False)
        payload["submitted_request_count"] = len(inputs.requests)
        payload["warnings"] = inputs.warnings
        return JSONResponse(status_code=202, content=payload)

    try:
        summary = await asyncio.to_thread(_process_and_report, run_id, inputs, created_at)
    except Exception as exc:
        _mark_failed(run_id, exc)
        return JSONResponse(
            status_code=500,
            content={"run_id": run_id, "status": "failed", "detail": f"{type(exc).__name__}: {exc}"},
        )
    payload = _job_payload(run_id, sync=True)
    payload.update({
        "summary": summary,
        "files": summary.get("files", {}),
        "counts": summary.get("counts", {}),
    })
    return JSONResponse(status_code=200, content=payload)


@app.post("/api/v1/jobs")
@app.post("/api/v1/submit")
@app.post("/api/v1/runs")
@app.post("/submit")
@app.post("/parse")
async def submit(request: Request) -> JSONResponse:
    return await _submit(request)


@app.get("/health")
def health() -> dict[str, Any]:
    ok = DB_PATH.exists()
    return {"status": "ok" if ok else "starting", "database": str(DB_PATH), "version": app.version}


@app.get("/", response_class=PlainTextResponse)
def index() -> str:
    return (
        "区域巡检推理服务\n"
        "POST /api/v1/jobs?wait=true  同步提交资料\n"
        "POST /api/v1/jobs            异步提交资料\n"
        "GET  /docs                   OpenAPI 文档\n"
    )


@app.get("/api/v1/jobs")
def list_jobs(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    conn = connect(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return {"jobs": [dict(row) for row in rows]}
    finally:
        conn.close()


@app.get("/api/v1/jobs/{run_id}")
@app.get("/api/v1/jobs/{run_id}/status")
def job_status(run_id: str) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        run = run_row(conn, run_id)
        if run is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        metrics = metrics_row(conn, run_id)
    finally:
        conn.close()
    run["metrics"] = metrics
    return JSONResponse(content=run)


@app.get("/api/v1/jobs/{run_id}/segments")
def segments(
    run_id: str,
    segment_id: str | None = None,
    include_request_ids: bool = True,
) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        if run_row(conn, run_id) is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        rows = segment_summaries(
            conn,
            run_id,
            segment_id=segment_id,
            include_request_ids=include_request_ids,
        )
    finally:
        conn.close()
    return JSONResponse(content={
        "run_id": run_id,
        "segment_id": segment_id,
        "count": len(rows),
        "segments": rows,
    })


@app.get("/api/v1/jobs/{run_id}/assignments")
def assignments(
    run_id: str,
    segment_id: str | None = None,
    request_id: str | None = None,
    artifact_version: str | None = None,
    status: str | None = None,
    limit: int = Query(1000, ge=1, le=10000),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        if run_row(conn, run_id) is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        rows = query_assignments(
            conn,
            run_id,
            segment_id=segment_id,
            request_id=request_id,
            artifact_version=artifact_version,
            status=status,
            limit=limit,
            offset=offset,
        )
    finally:
        conn.close()
    return JSONResponse(content={
        "run_id": run_id,
        "count": len(rows),
        "limit": limit,
        "offset": offset,
        "assignments": rows,
    })


@app.get("/api/v1/jobs/{run_id}/inconsistencies")
def inconsistencies(
    run_id: str,
    segment_id: str | None = None,
    limit: int = Query(1000, ge=1, le=10000),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        if run_row(conn, run_id) is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        rows = query_inconsistencies(
            conn,
            run_id,
            segment_id=segment_id,
            limit=limit,
            offset=offset,
        )
    finally:
        conn.close()
    return JSONResponse(content={
        "run_id": run_id,
        "segment_id": segment_id,
        "count": len(rows),
        "limit": limit,
        "offset": offset,
        "inconsistencies": rows,
    })


@app.get("/api/v1/jobs/{run_id}/swaps")
def swaps(run_id: str) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        if run_row(conn, run_id) is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        rows = query_swaps(conn, run_id)
    finally:
        conn.close()
    return JSONResponse(content={"run_id": run_id, "count": len(rows), "swaps": rows})


@app.get("/api/v1/jobs/{run_id}/metrics")
def metrics(run_id: str) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        run = run_row(conn, run_id)
        if run is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        value = metrics_row(conn, run_id)
    finally:
        conn.close()
    if value is None:
        return JSONResponse(content={
            "run_id": run_id,
            "status": run["status"],
            "processed_requests": run["processed_requests"],
            "total_requests": run["total_requests"],
            "metrics": None,
        })
    return JSONResponse(content=value)


@app.get("/api/v1/jobs/{run_id}/requests/{request_id}")
@app.get("/api/v1/results/{run_id}/{request_id}")
def request_result(run_id: str, request_id: str) -> JSONResponse:
    conn = connect(DB_PATH)
    try:
        if run_row(conn, run_id) is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        rows = query_assignments(conn, run_id, request_id=request_id, limit=2)
        segment = segment_summaries(
            conn,
            run_id,
            segment_id=rows[0]["segment_id"] if rows else None,
            include_request_ids=True,
        ) if rows else []
    finally:
        conn.close()
    if not rows:
        return JSONResponse(status_code=404, content={"detail": "request not found or not processed"})
    return JSONResponse(content={
        "run_id": run_id,
        "request_id": request_id,
        "assignment": rows[0],
        "segment": segment[0] if segment else None,
    })


@app.get("/api/v1/jobs/{run_id}/result")
def result(run_id: str) -> JSONResponse:
    summary_path = RESULTS_DIR / run_id / "summary.json"
    if not summary_path.exists():
        conn = connect(DB_PATH)
        try:
            run = run_row(conn, run_id)
        finally:
            conn.close()
        if run is None:
            return JSONResponse(status_code=404, content={"detail": "run not found"})
        return JSONResponse(status_code=202, content={
            "run_id": run_id,
            "status": run["status"],
            "detail": "result files are available after processing completes",
        })
    return JSONResponse(content=json.loads(summary_path.read_text(encoding="utf-8")))


@app.get("/api/v1/jobs/{run_id}/files/{filename}", response_model=None)
def result_file(run_id: str, filename: str) -> FileResponse | JSONResponse:
    safe_name = Path(filename).name
    allowed = {
        "assignments.jsonl",
        "inconsistencies.jsonl",
        "segments.json",
        "swaps.json",
        "metrics.json",
        "summary.json",
    }
    if safe_name not in allowed:
        return JSONResponse(status_code=404, content={"detail": "result file not found"})
    path = RESULTS_DIR / run_id / safe_name
    if not path.is_file():
        return JSONResponse(status_code=404, content={"detail": "result file not ready"})
    return FileResponse(path, filename=safe_name)


@app.get("/api/v1/segments")
def segments_query(
    run_id: str,
    segment_id: str | None = None,
    include_request_ids: bool = True,
) -> JSONResponse:
    return segments(run_id, segment_id, include_request_ids)


@app.get("/api/v1/assignments")
def assignments_query(
    run_id: str,
    segment_id: str | None = None,
    request_id: str | None = None,
    artifact_version: str | None = None,
    status: str | None = None,
    limit: int = Query(1000, ge=1, le=10000),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    return assignments(run_id, segment_id, request_id, artifact_version, status, limit, offset)
