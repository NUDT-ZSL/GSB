from __future__ import annotations

import copy
import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .assets import load_task_assets
from .engine import (
    AccountingEngine,
    CompressionChoice,
    RunSettings,
    normalize_settings,
)
from .errors import NotFoundError, ServiceError


TERMINAL_STATUSES = {"completed", "cancelled", "failed"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


@dataclass
class JobRecord:
    job_id: str
    fingerprint: str
    status: str
    settings: RunSettings
    report: dict[str, object] | None = None
    progress: dict[str, object] = field(default_factory=dict)
    error: dict[str, object] | None = None
    cancel_requested: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)

    def summary(self) -> dict[str, object]:
        recommendation = None
        if self.report is not None:
            recommendation = self.report.get("recommendation")
        return {
            "job_id": self.job_id,
            "fingerprint": self.fingerprint,
            "status": self.status,
            "progress": copy.deepcopy(self.progress),
            "recommendation": copy.deepcopy(recommendation),
            "error": copy.deepcopy(self.error),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "links": {
                "self": f"/api/jobs/{self.job_id}",
                "result": f"/api/jobs/{self.job_id}/result",
                "cancel": f"/api/jobs/{self.job_id}",
            },
        }


class JobManager:
    SCHEMA_VERSION = "1.0"

    def __init__(self, base_dir: Path, job_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.job_dir = job_dir.resolve()
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._records: dict[str, JobRecord] = {}
        self._load_persisted()

    def _record_path(self, job_id: str) -> Path:
        return self.job_dir / f"{job_id}.json"

    def _load_persisted(self) -> None:
        for path in sorted(self.job_dir.glob("job_*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                settings_payload = payload["settings"]
                configurations = tuple(
                    CompressionChoice(
                        bitwidth=int(choice["bitwidth"]),
                        sparsity_rate=float(choice["sparsity_rate"]),
                    )
                    for choice in settings_payload.get("configurations", [])
                )
                settings = RunSettings(
                    model_spec_path=Path(settings_payload["model_spec_path"]),
                    manifest_path=Path(settings_payload["manifest_path"]),
                    dataset_path=Path(settings_payload["dataset_path"]),
                    block_size=int(settings_payload["block_size"]),
                    configurations=configurations,
                    rounds=settings_payload.get("rounds"),
                    seed=settings_payload.get("seed"),
                    max_loss_deviation=float(
                        settings_payload["convergence_tolerance"]["max_loss_deviation"]
                    ),
                    final_loss_deviation=float(
                        settings_payload["convergence_tolerance"]["final_loss_deviation"]
                    ),
                    include_block_values=bool(
                        settings_payload.get("include_block_values", True)
                    ),
                )
                status = str(payload.get("status", "failed"))
                if status in {"queued", "running", "cancelling"}:
                    status = "failed"
                    payload["error"] = {
                        "code": "service_restarted",
                        "message": "the service stopped while this job was active",
                    }
                    report = payload.get("report")
                    if isinstance(report, dict):
                        report["completion_status"] = "failed"
                record = JobRecord(
                    job_id=str(payload["job_id"]),
                    fingerprint=str(payload["fingerprint"]),
                    status=status,
                    settings=settings,
                    report=payload.get("report"),
                    progress=payload.get("progress", {}),
                    error=payload.get("error"),
                    cancel_requested=status == "cancelled",
                    created_at=str(payload.get("created_at", _utc_now())),
                    updated_at=str(payload.get("updated_at", _utc_now())),
                )
                self._records[record.job_id] = record
            except Exception:
                continue

    def _persist(self, record: JobRecord) -> None:
        payload = {
            "job_id": record.job_id,
            "fingerprint": record.fingerprint,
            "status": record.status,
            "settings": record.settings.to_dict(),
            "report": record.report,
            "progress": record.progress,
            "error": record.error,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }
        target = self._record_path(record.job_id)
        temporary = target.with_suffix(".json.tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
        temporary.replace(target)

    def _fingerprint(self, settings: RunSettings, assets_files: list[Path]) -> str:
        digest = hashlib.sha256()
        digest.update(
            _canonical_json(
                {
                    "schema_version": self.SCHEMA_VERSION,
                    "settings": settings.to_dict(),
                }
            ).encode("utf-8")
        )
        for path in assets_files:
            digest.update(str(path.resolve()).encode("utf-8"))
            digest.update(b"\0")
            digest.update(_sha256_file(path).encode("ascii"))
            digest.update(b"\0")
        return digest.hexdigest()

    def submit(self, request: Mapping[str, object]) -> tuple[dict[str, object], bool]:
        """Submit a job, returning its summary and whether it was newly created."""

        settings = normalize_settings(request, base_dir=self.base_dir)
        assets = load_task_assets(
            settings.model_spec_path,
            settings.manifest_path,
            settings.dataset_path,
            rounds=settings.rounds,
            seed=settings.seed,
        )
        asset_files = [assets.model_spec_path, assets.manifest_path, assets.dataset_path]
        asset_files.extend(round_data.source_path for round_data in assets.rounds)
        fingerprint = self._fingerprint(settings, asset_files)
        job_id = f"job_{fingerprint[:24]}"

        with self._lock:
            existing = self._records.get(job_id)
            if existing is not None:
                return existing.summary(), False

            record = JobRecord(
                job_id=job_id,
                fingerprint=fingerprint,
                status="queued",
                settings=settings,
                progress={
                    "phase": "queued",
                    "configs_completed": 0,
                    "configs_total": len(settings.configurations),
                    "rounds_completed": 0,
                    "rounds_total": len(assets.rounds),
                },
            )
            self._records[job_id] = record
            self._persist(record)

        worker = threading.Thread(
            target=self._run,
            args=(job_id, assets),
            name=f"accounting-{job_id}",
            daemon=True,
        )
        worker.start()
        return record.summary(), True

    def _run(self, job_id: str, assets: Any) -> None:
        with self._lock:
            record = self._records[job_id]
            if record.cancel_requested:
                record.status = "cancelled"
                record.report = {
                    "schema_version": self.SCHEMA_VERSION,
                    "job_id": record.job_id,
                    "input_fingerprint": record.fingerprint,
                    "completion_status": "cancelled",
                    "baseline": {"rounds": [], "final_validation_loss": None},
                    "feasible_configurations": [],
                    "configurations": [],
                    "recommendation": {
                        "status": "cancelled",
                        "feasible": None,
                        "config_id": None,
                        "compressed_bytes": None,
                        "reason": "cancelled while queued; no training round was started",
                    },
                    "progress": {
                        "phase": "cancelled",
                        "configs_completed": 0,
                        "configs_total": len(record.settings.configurations),
                        "rounds_completed": 0,
                        "rounds_total": len(assets.rounds),
                    },
                }
                record.progress = copy.deepcopy(record.report["progress"])
                record.updated_at = _utc_now()
                self._persist(record)
                return
            record.status = "running"
            record.progress["phase"] = "starting"
            record.updated_at = _utc_now()
            self._persist(record)

        persisted_configs_completed = -1

        def publish(report: dict[str, object], progress: dict[str, object]) -> None:
            nonlocal persisted_configs_completed
            report["job_id"] = job_id
            report["input_fingerprint"] = record.fingerprint
            with self._lock:
                record.report = report
                record.progress = progress
                record.status = "cancelling" if record.cancel_requested else "running"
                if record.cancel_requested:
                    record.progress["phase"] = "cancelling"
                record.updated_at = _utc_now()
                completed = int(progress.get("configs_completed", 0))
                if completed != persisted_configs_completed:
                    persisted_configs_completed = completed
                    self._persist(record)

        try:
            engine = AccountingEngine(assets, record.settings)
            report = engine.run(
                should_cancel=record.cancel_event.is_set,
                progress_callback=publish,
            )
            report["job_id"] = job_id
            report["input_fingerprint"] = record.fingerprint
            with self._lock:
                record.report = report
                record.progress = copy.deepcopy(report["progress"])
                completion = report.get("completion_status")
                if completion == "cancelled":
                    record.status = "cancelled"
                else:
                    record.status = "completed"
                record.updated_at = _utc_now()
                self._persist(record)
        except Exception as exc:
            with self._lock:
                if isinstance(exc, ServiceError):
                    error = exc.to_dict()
                else:
                    error = {
                        "code": "internal_error",
                        "message": str(exc),
                    }
                record.error = error
                record.status = "failed"
                if record.report is not None:
                    record.report["completion_status"] = "failed"
                    record.report["error"] = error
                record.updated_at = _utc_now()
                self._persist(record)

    def get(self, job_id: str) -> JobRecord:
        with self._lock:
            record = self._records.get(job_id)
            if record is None:
                raise NotFoundError(f"job '{job_id}' was not found")
            return copy.copy(record)

    def summary(self, job_id: str) -> dict[str, object]:
        return self.get(job_id).summary()

    def report(self, job_id: str) -> dict[str, object]:
        record = self.get(job_id)
        if record.report is None:
            with self._lock:
                live = self._records[job_id]
                return {
                    "schema_version": self.SCHEMA_VERSION,
                    "job_id": live.job_id,
                    "input_fingerprint": live.fingerprint,
                    "completion_status": live.status,
                    "baseline": {"rounds": [], "final_validation_loss": None},
                    "feasible_configurations": [],
                    "configurations": [],
                    "recommendation": {
                        "status": "pending",
                        "feasible": None,
                        "config_id": None,
                        "compressed_bytes": None,
                        "reason": "no round has completed yet",
                    },
                    "progress": copy.deepcopy(live.progress),
                }
        return copy.deepcopy(record.report)

    def cancel(self, job_id: str) -> dict[str, object]:
        with self._lock:
            record = self._records.get(job_id)
            if record is None:
                raise NotFoundError(f"job '{job_id}' was not found")
            if record.status in TERMINAL_STATUSES:
                return record.summary()
            record.cancel_requested = True
            record.cancel_event.set()
            record.status = "cancelling"
            record.progress["phase"] = "cancelling"
            record.updated_at = _utc_now()
            self._persist(record)
            return record.summary()

    def list(self) -> list[dict[str, object]]:
        with self._lock:
            records = sorted(
                self._records.values(),
                key=lambda record: (record.created_at, record.job_id),
                reverse=True,
            )
            return [record.summary() for record in records]
