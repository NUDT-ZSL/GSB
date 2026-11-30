from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .config import JOBS_DIR
from .errors import JobNotFoundError


JOB_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
REPORT_ARTIFACTS = {
    "input_wav": "input.wav",
    "metadata": "metadata.json",
    "report": "report.json",
    "phoneme_ledger": "phoneme_ledger.json",
    "error_index": "error_index.json",
    "error_snippets_dir": "error_snippets",
}


def valid_job_id(job_id: str) -> bool:
    return bool(JOB_ID_PATTERN.fullmatch(job_id))


def atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")
    atomic_write_bytes(path, encoded)


def job_directory(job_id: str) -> Path:
    if not valid_job_id(job_id):
        raise JobNotFoundError(
            "invalid job id", details={"job_id": job_id}
        )
    return JOBS_DIR / job_id


def job_exists(job_id: str) -> bool:
    return valid_job_id(job_id) and (job_directory(job_id) / "report.json").exists()


def load_metadata(job_id: str) -> dict[str, Any]:
    path = job_directory(job_id) / "metadata.json"
    if not path.exists():
        raise JobNotFoundError(
            f"job {job_id!r} not found", details={"job_id": job_id}
        )
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_report(job_id: str) -> dict[str, Any]:
    path = job_directory(job_id) / "report.json"
    if not path.exists():
        raise JobNotFoundError(
            f"job {job_id!r} not found", details={"job_id": job_id}
        )
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_artifact_json(job_id: str, artifact_key: str) -> Any:
    filename = REPORT_ARTIFACTS.get(artifact_key, artifact_key)
    path = job_directory(job_id) / filename
    if not path.exists():
        raise JobNotFoundError(
            f"artifact {filename!r} for job {job_id!r} not found",
            details={"job_id": job_id, "artifact": filename},
        )
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def persist_job(
    *,
    job_id: str,
    audio_bytes: bytes,
    metadata: dict[str, Any],
    report: dict[str, Any],
    samples: np.ndarray,
    sample_rate: int,
) -> None:
    directory = job_directory(job_id)
    if directory.exists():
        raise FileExistsError(f"job directory already exists: {directory}")
    directory.mkdir(parents=True)
    atomic_write_bytes(directory / "input.wav", audio_bytes)
    atomic_write_json(directory / "metadata.json", metadata)

    snippet_directory = directory / REPORT_ARTIFACTS["error_snippets_dir"]
    snippet_directory.mkdir(parents=True, exist_ok=True)
    for error in report["errors"]:
        start = error.get("start_sample")
        end = error.get("end_sample")
        if start is None or end is None or int(end) <= int(start):
            error["snippet_path"] = None
            continue
        relative = f"{REPORT_ARTIFACTS['error_snippets_dir']}/{error['error_id']}.wav"
        _write_wav_slice(
            directory / relative,
            samples[int(start) : int(end)],
            sample_rate,
        )
        error["snippet_path"] = relative

    atomic_write_json(directory / "phoneme_ledger.json", report["phoneme_ledger"])
    atomic_write_json(directory / "error_index.json", report["errors"])
    atomic_write_json(directory / "report.json", report)


def _write_wav_slice(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    import wave

    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).round().astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    os.close(descriptor)
    try:
        with wave.open(str(temporary), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(pcm.tobytes())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def delete_job(job_id: str) -> None:
    directory = job_directory(job_id)
    if not directory.exists():
        raise JobNotFoundError(f"job {job_id!r} not found")
    shutil.rmtree(directory)

