"""Persistent batch result store with readback and configuration drift flags."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ResultStore:
    """JSONL-backed store under ``<root>/batches/<batch_id>/``."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.batches_dir = self.root / "batches"
        self.batches_dir.mkdir(parents=True, exist_ok=True)

    def batch_dir(self, batch_id: str) -> Path:
        return self.batches_dir / batch_id

    def _manifest_path(self, batch_id: str) -> Path:
        return self.batch_dir(batch_id) / "manifest.json"

    def _records_path(self, batch_id: str) -> Path:
        return self.batch_dir(batch_id) / "records.jsonl"

    def list_batches(self) -> list[str]:
        if not self.batches_dir.is_dir():
            return []
        return sorted(p.name for p in self.batches_dir.iterdir() if p.is_dir())

    def save_batch(
        self,
        batch_id: str,
        records: list[dict[str, Any]],
        config: Config,
        *,
        model_info: dict[str, Any] | None = None,
        page_dirs: list[str] | None = None,
    ) -> Path:
        batch_dir = self.batch_dir(batch_id)
        batch_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "batch_id": batch_id,
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
            "config_hash": config.detection_fingerprint(),
            "feature_fingerprint": config.feature_fingerprint(),
            "template_version": config.template.version,
            "config": config.to_dict(),
            "model_info": model_info or {},
            "page_dirs": page_dirs or [],
            "page_ids": [record["page_id"] for record in records],
            "record_count": len(records),
        }
        self._write_json(self._manifest_path(batch_id), manifest)
        self._write_records(batch_id, records)
        return batch_dir

    def upsert_record(self, batch_id: str, record: dict[str, Any]) -> None:
        """Insert or replace one page record (incremental recompute)."""
        batch_dir = self.batch_dir(batch_id)
        batch_dir.mkdir(parents=True, exist_ok=True)
        records = self.read_raw_records(batch_id)
        replaced = False
        for index, existing in enumerate(records):
            if existing.get("page_id") == record["page_id"]:
                record.setdefault("review_status", existing.get("review_status", "pending"))
                record.setdefault("reviewer", existing.get("reviewer"))
                record.setdefault("review_note", existing.get("review_note"))
                record.setdefault("reviewed_at", existing.get("reviewed_at"))
                records[index] = record
                replaced = True
                break
        if not replaced:
            record.setdefault("review_status", "pending")
            records.append(record)
        self._write_records(batch_id, records)
        manifest_path = self._manifest_path(batch_id)
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            page_ids = [r["page_id"] for r in records]
            manifest["page_ids"] = page_ids
            manifest["record_count"] = len(records)
            manifest["updated_at"] = utc_now_iso()
            self._write_json(manifest_path, manifest)
        else:
            self._write_json(
                manifest_path,
                {
                    "batch_id": batch_id,
                    "created_at": utc_now_iso(),
                    "updated_at": utc_now_iso(),
                    "config_hash": record.get("config_hash"),
                    "template_version": record.get("template_version"),
                    "page_dirs": [],
                    "page_ids": [r["page_id"] for r in records],
                    "record_count": len(records),
                },
            )

    def append_page_dir(self, batch_id: str, page_dir: str) -> None:
        manifest_path = self._manifest_path(batch_id)
        if not manifest_path.exists():
            return
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        page_dirs = manifest.setdefault("page_dirs", [])
        if page_dir not in page_dirs:
            page_dirs.append(page_dir)
        manifest["updated_at"] = utc_now_iso()
        self._write_json(manifest_path, manifest)

    def read_manifest(self, batch_id: str) -> dict[str, Any]:
        path = self._manifest_path(batch_id)
        if not path.exists():
            raise KeyError(f"batch {batch_id!r} not found in store {self.root}")
        return json.loads(path.read_text(encoding="utf-8"))

    def read_raw_records(self, batch_id: str) -> list[dict[str, Any]]:
        path = self._records_path(batch_id)
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
        return records

    def read_batch(
        self,
        batch_id: str,
        current_config: Config | None = None,
    ) -> dict[str, Any]:
        """Read a batch and mark records produced under stale config/template."""
        manifest = self.read_manifest(batch_id)
        records = self.read_raw_records(batch_id)
        current_hash = current_config.detection_fingerprint() if current_config else None
        current_template = current_config.template.version if current_config else None

        stale_page_ids: list[str] = []
        for record in records:
            reasons: list[str] = []
            if current_hash is not None and record.get("config_hash") != current_hash:
                reasons.append(
                    f"config_changed(record={record.get('config_hash')}, "
                    f"current={current_hash})"
                )
            if (
                current_template is not None
                and record.get("template_version") != current_template
            ):
                reasons.append(
                    f"template_version_changed(record={record.get('template_version')}, "
                    f"current={current_template})"
                )
            record["stale"] = bool(reasons)
            record["stale_reasons"] = reasons
            if reasons:
                stale_page_ids.append(record["page_id"])

        return {
            "batch_id": batch_id,
            "manifest": manifest,
            "records": records,
            "stale_page_ids": stale_page_ids,
            "current_config_hash": current_hash,
            "current_template_version": current_template,
        }

    def set_review_status(
        self,
        batch_id: str,
        page_id: str,
        status: str,
        *,
        reviewer: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if status not in ("pending", "confirmed", "rejected"):
            raise ValueError(f"invalid review status {status!r}")
        records = self.read_raw_records(batch_id)
        for record in records:
            if record.get("page_id") == page_id:
                record["review_status"] = status
                record["reviewer"] = reviewer
                if note is not None:
                    record["review_note"] = note
                record["reviewed_at"] = utc_now_iso()
                self._write_records(batch_id, records)
                return record
        raise KeyError(f"page {page_id!r} not found in batch {batch_id!r}")

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _write_records(self, batch_id: str, records: list[dict[str, Any]]) -> None:
        path = self._records_path(batch_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".jsonl.tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                for record in records:
                    handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
                    handle.write("\n")
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
