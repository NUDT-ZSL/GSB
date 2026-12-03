"""FastAPI business interface for the road-inspection completion workbench.

Start with::

    uvicorn app.main:app --host 127.0.0.1 --port 8000

The persistent segment index lives at ``data/index/completion_index.json``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from . import __version__
from .config import DEFAULT_SEED, CompletionParams, ensure_dirs
from .errors import E_REQUEST_INVALID, BusinessError
from .generator import generate_bundle, list_dataset_dirs, load_meta
from .masking import validate_intervals
from .pipeline import reverify_segment, run_inspection
from .schemas import GenerateRequest, InspectionRequest, MaskValidateRequest
from .store import IndexStore, load_dataset_bundle

ensure_dirs()

app = FastAPI(
    title="步道巡检缺帧补全工作台",
    description="确定性视频生成、缺帧定位、潜变量补全、评分裁决与持久化索引",
    version=__version__,
)

index_store = IndexStore()
WEB_INDEX = Path(__file__).resolve().parent / "web" / "index.html"


@app.exception_handler(BusinessError)
async def business_error_handler(_request: Request, exc: BusinessError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content={"error": exc.to_payload()})


@app.exception_handler(RequestValidationError)
async def request_validation_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = [
        {"loc": list(error.get("loc", [])), "msg": error.get("msg"), "type": error.get("type")}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": E_REQUEST_INVALID,
                "message": "请求参数校验失败",
                "details": {"errors": errors},
            }
        },
    )


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(WEB_INDEX)


@app.get("/api/v1/health", tags=["system"])
def health() -> dict[str, Any]:
    import numpy as np

    return {
        "status": "ok",
        "service": "road-gap-completion-workbench",
        "version": __version__,
        "numpy": np.__version__,
        "index_path": str(index_store.path),
        "indexed_segments": len(index_store.load().get("segments", {})),
    }


@app.post("/api/v1/datasets/generate", tags=["datasets"])
def generate_dataset(request: GenerateRequest) -> dict[str, Any]:
    gaps = None if request.gaps is None else [[gap.start, gap.end] for gap in request.gaps]
    bundle = generate_bundle(
        seed=request.seed,
        scenario=request.scenario,
        n_frames=request.n_frames,
        height=request.height,
        width=request.width,
        fps=request.fps,
        intervals=gaps,
        diff_threshold=request.diff_threshold,
    )
    return {
        "dataset_id": bundle["dataset_id"],
        "dir": bundle["dir"],
        "meta": bundle["meta"],
        "mask_runs": bundle["meta"]["gaps"],
        "truth_gap_count": len(bundle["truth"]["gaps"]),
        "next_step": "POST /api/v1/inspections with {\"dataset_id\": ...}",
    }


@app.get("/api/v1/datasets", tags=["datasets"])
def list_datasets() -> dict[str, Any]:
    datasets = []
    for directory in list_dataset_dirs():
        meta = load_meta(directory)
        datasets.append(
            {
                "dataset_id": meta["dataset_id"],
                "scenario": meta.get("scenario"),
                "seed": meta.get("seed"),
                "frame_count": meta.get("frame_count"),
                "width": meta.get("width"),
                "height": meta.get("height"),
                "fps": meta.get("fps"),
                "gaps": meta.get("gaps"),
                "dir": str(directory),
            }
        )
    datasets.sort(key=lambda item: item["dataset_id"])
    return {"count": len(datasets), "datasets": datasets}


@app.get("/api/v1/datasets/{dataset_id}", tags=["datasets"])
def get_dataset(dataset_id: str) -> dict[str, Any]:
    meta, frames, mask = load_dataset_bundle(dataset_id)
    from .masking import intervals_from_mask

    return {
        "meta": meta,
        "frame_shape": list(frames.shape),
        "mask_runs": [list(run) for run in intervals_from_mask(mask)],
        "mask_missing_frame_count": int(mask.sum()),
        "indexed_segments": [
            record["segment_id"]
            for record in index_store.all_records(dataset_id=dataset_id)
        ],
    }


@app.post("/api/v1/masks/validate", tags=["masks"])
def validate_mask(request: MaskValidateRequest) -> dict[str, Any]:
    intervals = validate_intervals(request.n_frames, request.intervals)
    return {
        "valid": True,
        "n_frames": request.n_frames,
        "normalized_intervals": [[start, end] for start, end in intervals],
    }


def _params_from_request(dataset_id: str, params_in: Any) -> CompletionParams:
    _meta, _frames, _mask = load_dataset_bundle(dataset_id)
    data = params_in.model_dump(exclude_unset=True) if params_in is not None else {}
    data.setdefault("seed", int(_meta.get("seed", DEFAULT_SEED)))
    data.setdefault("fps", float(_meta.get("fps", 10.0)))
    return CompletionParams.from_dict(data)


@app.post("/api/v1/inspections", tags=["inspection"])
def create_inspection(request: InspectionRequest) -> dict[str, Any]:
    params = _params_from_request(request.dataset_id, request.params)
    return run_inspection(request.dataset_id, params=params, store=index_store)


@app.get("/api/v1/index", tags=["index"])
def get_index(dataset_id: str | None = Query(default=None)) -> dict[str, Any]:
    records = index_store.all_records(dataset_id=dataset_id)
    return {
        "index_path": str(index_store.path),
        "count": len(records),
        "segments": records,
    }


@app.get("/api/v1/segments/at-time", tags=["index"])
def segments_at_time(
    time_sec: float | None = Query(default=None, description="原视频时刻（秒）"),
    frame: int | None = Query(default=None, description="原视频帧号"),
    dataset_id: str | None = Query(default=None),
) -> dict[str, Any]:
    if time_sec is None and frame is None:
        raise BusinessError(
            E_REQUEST_INVALID,
            "必须提供 time_sec 或 frame 之一用于时刻查询",
            details={"time_sec": time_sec, "frame": frame},
        )
    matches = index_store.query_by_time(
        time_sec=time_sec, frame=frame, dataset_id=dataset_id
    )
    return {
        "query": {"time_sec": time_sec, "frame": frame, "dataset_id": dataset_id},
        "match_count": len(matches),
        "segments": matches,
    }


@app.get("/api/v1/segments/{segment_id}", tags=["index"])
def get_segment(segment_id: str) -> dict[str, Any]:
    return index_store.get(segment_id)


@app.post("/api/v1/segments/{segment_id}/reverify", tags=["index"])
def reverify(segment_id: str) -> dict[str, Any]:
    return reverify_segment(segment_id, store=index_store)


@app.get("/api/v1/segments/{segment_id}/flow-crosscheck", tags=["index"])
def flow_crosscheck(segment_id: str) -> dict[str, Any]:
    record = index_store.get(segment_id)
    return {
        "segment_id": segment_id,
        "flow_crosscheck": record.get("flow_crosscheck"),
    }
