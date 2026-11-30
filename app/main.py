from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .audio import analyze_frames, detect_voice_activity, load_wav
from .config import SAMPLES_DIR, supported_rates_text
from .errors import ServiceError
from .service import (
    diagnose_audio,
    list_assignments,
    load_assignment,
    load_submission_assignment,
    parse_thresholds,
    resolve_audio_path,
    sha256_bytes,
)
from .storage import job_directory, load_artifact_json, load_report


app = FastAPI(
    title="Mandarin Read-Aloud Diagnosis",
    version="1.0.0",
    description=(
        "Offline, deterministic Mandarin read-aloud diagnosis: VAD, "
        "phoneme forced alignment, substitution/omission/insertion errors, "
        "word/sentence aggregation, advice and persisted auditable reports."
    ),
)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    del request
    return JSONResponse(status_code=exc.status_code, content=exc.as_dict())


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    del request
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "invalid_request",
                "error_code": "invalid_request",
                "message": "request validation failed",
                "details": {"errors": exc.errors()},
            }
        },
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    del request, exc
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "internal_error",
                "error_code": "internal_error",
                "message": "internal processing error",
            }
        },
    )


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "service": "Mandarin read-aloud diagnosis",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/health",
        "submit": (
            "POST /api/jobs (multipart: audio, target_text, "
            "assignment_id, thresholds, job_id)"
        ),
        "report": "GET /api/jobs/{job_id}/report",
        "ledger": "GET /api/jobs/{job_id}/phoneme-ledger",
        "errors": "GET /api/jobs/{job_id}/errors",
        "alignment": "GET /api/jobs/{job_id}/alignment",
        "vad_only": "POST /api/vad (multipart: audio)",
        "supported_sample_rates": supported_rates_text(),
    }


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "supported_sample_rates": supported_rates_text(),
        "mono_only": True,
    }


@app.get("/api/assignments")
async def assignments() -> dict[str, Any]:
    return {"assignments": list_assignments()}


@app.get("/api/assignments/{assignment_id}")
async def assignment(assignment_id: str) -> dict[str, Any]:
    return load_assignment(assignment_id)


@app.get("/api/assignments/{assignment_id}/annotation")
async def assignment_annotation(assignment_id: str) -> dict[str, Any]:
    payload = load_assignment(assignment_id)
    annotation_path = resolve_audio_path(payload["annotation_path"])
    if not annotation_path.exists():
        raise ServiceError(
            "annotation file not found",
            details={"path": str(annotation_path)},
            status_code=404,
        )
    with annotation_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


@app.get("/api/samples/{sample_name}")
async def sample_audio(sample_name: str) -> FileResponse:
    if not sample_name.endswith(".wav"):
        raise ServiceError(
            "sample name must end in .wav",
            details={"sample_name": sample_name},
            status_code=404,
        )
    path = SAMPLES_DIR / Path(sample_name).name
    if not path.exists():
        raise ServiceError(
            "sample not found",
            details={"sample_name": sample_name},
            status_code=404,
        )
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@app.post("/api/vad")
async def inspect_vad(
    audio: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    if audio is None:
        raise ServiceError(
            "audio file is required",
            details={"field": "audio"},
            status_code=422,
        )
    audio_bytes = await audio.read()
    wav = load_wav(audio_bytes, sha256=sha256_bytes(audio_bytes))
    analysis = analyze_frames(wav.samples, wav.sample_rate)
    vad = detect_voice_activity(analysis)
    return {
        "input": {
            "filename": audio.filename or "upload.wav",
            "sample_rate": wav.sample_rate,
            "channels": wav.channels,
            "sample_count": int(len(wav.samples)),
            "duration_ms": round(wav.duration_seconds * 1000.0, 3),
        },
        "vad": vad,
        "frame_grid": {
            "frame_length_samples": analysis.frame_length,
            "frame_hop_samples": analysis.frame_hop,
            "frame_length_ms": round(analysis.frame_length_ms, 3),
            "frame_hop_ms": round(analysis.frame_hop_ms, 3),
            "n_frames": analysis.n_frames,
        },
    }


async def _submit_multipart(
    *,
    audio: UploadFile | None,
    target_text: str | None,
    assignment_id: str | None,
    thresholds: str | None,
    job_id: str | None,
) -> dict[str, Any]:
    if audio is None:
        raise ServiceError(
            "audio file is required",
            details={"field": "audio"},
            status_code=422,
        )
    effective_assignment_id = assignment_id
    if target_text is None or not target_text.strip():
        assignment_payload = load_submission_assignment(assignment_id)
        effective_assignment_id = assignment_payload["assignment_id"]
        target_text = assignment_payload["target_text"]
    audio_bytes = await audio.read()
    parsed = parse_thresholds(thresholds)
    return diagnose_audio(
        audio_bytes=audio_bytes,
        input_filename=audio.filename or "upload.wav",
        target_text=target_text,
        assignment_id=effective_assignment_id,
        thresholds=parsed,
        job_id=job_id,
    )


@app.post("/api/jobs")
async def submit_job(
    audio: UploadFile | None = File(default=None),
    target_text: str | None = Form(default=None),
    assignment_id: str | None = Form(default=None),
    thresholds: str | None = Form(default=None),
    job_id: str | None = Form(default=None),
) -> dict[str, Any]:
    return await _submit_multipart(
        audio=audio,
        target_text=target_text,
        assignment_id=assignment_id,
        thresholds=thresholds,
        job_id=job_id,
    )


@app.post("/api/analyze")
async def analyze_alias(
    audio: UploadFile | None = File(default=None),
    target_text: str | None = Form(default=None),
    assignment_id: str | None = Form(default=None),
    thresholds: str | None = Form(default=None),
    job_id: str | None = Form(default=None),
) -> dict[str, Any]:
    return await _submit_multipart(
        audio=audio,
        target_text=target_text,
        assignment_id=assignment_id,
        thresholds=thresholds,
        job_id=job_id,
    )


class JsonSubmission(BaseModel):
    audio_base64: str = Field(description="base64-encoded mono PCM WAV")
    audio_filename: str = "upload.wav"
    target_text: str | None = None
    assignment_id: str | None = None
    thresholds: dict[str, float] | None = None
    job_id: str | None = None


@app.post("/api/jobs/json")
async def submit_job_json(payload: JsonSubmission) -> dict[str, Any]:
    try:
        audio_bytes = base64.b64decode(payload.audio_base64, validate=True)
    except ValueError as exc:
        raise ServiceError(
            "audio_base64 is not valid base64",
            details={"field": "audio_base64"},
            status_code=422,
        ) from exc
    target_text = payload.target_text
    assignment_id = payload.assignment_id
    if target_text is None or not target_text.strip():
        assignment_payload = load_submission_assignment(assignment_id)
        assignment_id = assignment_payload["assignment_id"]
        target_text = assignment_payload["target_text"]
    return diagnose_audio(
        audio_bytes=audio_bytes,
        input_filename=payload.audio_filename,
        target_text=target_text,
        assignment_id=assignment_id,
        thresholds=parse_thresholds(payload.thresholds),
        job_id=payload.job_id,
    )


class SampleSubmission(BaseModel):
    sample_name: str = "learner_errors.wav"
    target_text: str | None = None
    assignment_id: str | None = "lesson_001"
    thresholds: dict[str, float] | None = None
    job_id: str | None = None


@app.post("/api/jobs/from-sample")
async def submit_sample(payload: SampleSubmission) -> dict[str, Any]:
    path = SAMPLES_DIR / Path(payload.sample_name).name
    if not path.exists():
        raise ServiceError(
            "sample not found",
            details={"sample_name": payload.sample_name},
            status_code=404,
        )
    audio_bytes = path.read_bytes()
    target_text = payload.target_text
    assignment_id = payload.assignment_id
    if target_text is None or not target_text.strip():
        assignment_payload = load_submission_assignment(assignment_id)
        assignment_id = assignment_payload["assignment_id"]
        target_text = assignment_payload["target_text"]
    return diagnose_audio(
        audio_bytes=audio_bytes,
        input_filename=path.name,
        target_text=target_text,
        assignment_id=assignment_id,
        thresholds=parse_thresholds(payload.thresholds),
        job_id=payload.job_id,
        input_source=f"bundled_sample:{path.name}",
    )


@app.get("/api/jobs/{job_id}/report")
async def get_report(job_id: str) -> dict[str, Any]:
    return load_report(job_id)


@app.get("/api/jobs/{job_id}/phoneme-ledger")
async def get_phoneme_ledger(job_id: str) -> Any:
    return load_artifact_json(job_id, "phoneme_ledger")


@app.get("/api/jobs/{job_id}/ledger")
async def get_ledger_alias(job_id: str) -> Any:
    return load_artifact_json(job_id, "phoneme_ledger")


@app.get("/api/jobs/{job_id}/errors")
async def get_errors(job_id: str) -> Any:
    return load_artifact_json(job_id, "error_index")


@app.get("/api/jobs/{job_id}/alignment")
async def get_alignment(job_id: str) -> Any:
    return load_report(job_id)["alignment"]


@app.get("/api/jobs/{job_id}/snippets/{error_id}.wav")
async def get_error_snippet(job_id: str, error_id: str) -> FileResponse:
    safe_error = Path(error_id).name
    path = job_directory(job_id) / "error_snippets" / f"{safe_error}.wav"
    if not path.exists():
        raise ServiceError(
            "error snippet not found",
            details={"job_id": job_id, "error_id": error_id},
            status_code=404,
        )
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@app.get("/api/jobs/{job_id}")
async def get_job_summary(job_id: str) -> dict[str, Any]:
    report = load_report(job_id)
    return {
        "job_id": report["job_id"],
        "status": report["status"],
        "diagnosis_status": report["diagnosis_status"],
        "overall": report["overall"],
        "error_counts": report["error_counts"],
        "report_url": f"/api/jobs/{job_id}/report",
    }

