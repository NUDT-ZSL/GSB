"""本地 JSON 记录存储：批次记录、基准关键点坐标与历史查询。

记录带 ``schema_version``；内核只接受当前支持的主版本，遇到更高/缺失版本
抛出 ``E_RECORD_VERSION``（中文说明），绝不静默兼容。
基准坐标以 JSON 浮点原文写入，重新载入后与写入值逐字段（位级）一致。
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import SCHEMA_VERSION
from .codes import BusinessError, E_RECORD_VERSION

STORE_FORMAT = "artguard-record-store"
SUPPORTED_VERSIONS = {1}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp", prefix=path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BusinessError(E_RECORD_VERSION, f"记录文件不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise BusinessError(E_RECORD_VERSION, f"记录文件已损坏，无法解析：{path}（{exc}）") from exc


def check_version(data: dict, where: str) -> None:
    version = data.get("schema_version")
    if version is None:
        raise BusinessError(
            E_RECORD_VERSION,
            f"记录缺少格式版本号，拒绝读取：{where}",
            {"where": where},
            http_status=409,
        )
    if int(version) not in SUPPORTED_VERSIONS:
        raise BusinessError(
            E_RECORD_VERSION,
            f"记录格式版本 v{version} 与当前内核支持的版本 {sorted(SUPPORTED_VERSIONS)} 不兼容，"
            f"拒绝读取：{where}，请使用匹配版本的内核或迁移记录",
            {"where": where, "found_version": version, "supported": sorted(SUPPORTED_VERSIONS)},
            http_status=409,
        )


class RecordStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.batches_dir = self.root / "batches"
        self.recompute_dir = self.root / "recomputes"
        self.batches_dir.mkdir(parents=True, exist_ok=True)
        self.recompute_dir.mkdir(parents=True, exist_ok=True)
        self.format_path = self.root / "format.json"
        self.baseline_path = self.root / "baseline.json"
        self._ensure_format()

    def _ensure_format(self) -> None:
        if self.format_path.exists():
            data = read_json(self.format_path)
            if data.get("format") != STORE_FORMAT:
                raise BusinessError(E_RECORD_VERSION, "存储目录格式标识不匹配，拒绝使用")
            check_version(data, str(self.format_path))
        else:
            atomic_write_json(
                self.format_path,
                {
                    "format": STORE_FORMAT,
                    "schema_version": SCHEMA_VERSION,
                    "created_at": _utc_now(),
                    "supported_versions": sorted(SUPPORTED_VERSIONS),
                },
            )

    # -- 批次记录 ----------------------------------------------------------
    def batch_path(self, batch_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in batch_id)
        return self.batches_dir / f"{safe}.json"

    def save_batch(self, record: dict) -> Path:
        record["schema_version"] = SCHEMA_VERSION
        record.setdefault("saved_at", _utc_now())
        path = self.batch_path(record["batch_id"])
        atomic_write_json(path, record)
        return path

    def load_batch(self, batch_id: str) -> dict:
        path = self.batch_path(batch_id)
        if not path.exists():
            raise BusinessError(
                "E_MISSING_FILE",
                f"未找到巡检批次记录：{batch_id}",
                {"batch_id": batch_id, "path": str(path)},
                http_status=404,
            )
        data = read_json(path)
        check_version(data, str(path))
        return data

    def list_batches(self) -> list[dict]:
        out = []
        for path in sorted(self.batches_dir.glob("*.json")):
            try:
                data = read_json(path)
                check_version(data, str(path))
                out.append(
                    {
                        "batch_id": data.get("batch_id"),
                        "inspection_dir": data.get("inspection_dir"),
                        "submitted_at": data.get("submitted_at"),
                        "saved_at": data.get("saved_at"),
                        "is_baseline": bool(data.get("is_baseline")),
                        "views_total": len(data.get("views", [])),
                        "views_ok": sum(1 for v in data.get("views", []) if v.get("status") == "ok"),
                        "keypoints_measured": sum(
                            1 for k in data.get("keypoints", []) if k.get("status") == "measured"
                        ),
                        "regions": len(data.get("regions", [])),
                    }
                )
            except BusinessError:
                raise
        out.sort(key=lambda b: b.get("saved_at") or "", reverse=True)
        return out

    def latest_batch_id(self) -> str | None:
        batches = self.list_batches()
        return batches[0]["batch_id"] if batches else None

    # -- 基准坐标 ----------------------------------------------------------
    def set_baseline(self, batch_id: str, keypoint_coords: dict[str, dict]) -> None:
        payload = {
            "format": "artguard-baseline",
            "schema_version": SCHEMA_VERSION,
            "baseline_batch_id": batch_id,
            "updated_at": _utc_now(),
            "keypoints": keypoint_coords,
        }
        atomic_write_json(self.baseline_path, payload)

    def get_baseline(self) -> dict | None:
        if not self.baseline_path.exists():
            return None
        data = read_json(self.baseline_path)
        check_version(data, str(self.baseline_path))
        return data

    # -- 局部重算留痕 ------------------------------------------------------
    def save_recompute(self, batch_id: str, result: dict) -> Path:
        existing = list(self.recompute_dir.glob(f"{batch_id}__*.json"))
        seq = len(existing) + 1
        path = self.recompute_dir / f"{batch_id}__{seq:03d}.json"
        payload = {"schema_version": SCHEMA_VERSION, "created_at": _utc_now(), "batch_id": batch_id, **result}
        atomic_write_json(path, payload)
        return path

    # -- 历史查询 ----------------------------------------------------------
    def query_keypoint(self, kp_id: str) -> list[dict]:
        history = []
        for meta in self.list_batches():
            rec = self.load_batch(meta["batch_id"])
            for k in rec.get("keypoints", []):
                if k.get("kp_id") == kp_id:
                    history.append(
                        {
                            "batch_id": rec["batch_id"],
                            "submitted_at": rec.get("submitted_at"),
                            "is_baseline": bool(rec.get("is_baseline")),
                            **k,
                        }
                    )
        history.sort(key=lambda h: h.get("submitted_at") or "")
        return history

    def query_part(self, part_id: str) -> dict:
        kp_history = []
        region_history = []
        for meta in self.list_batches():
            rec = self.load_batch(meta["batch_id"])
            for k in rec.get("keypoints", []):
                if k.get("part_id") == part_id:
                    kp_history.append({"batch_id": rec["batch_id"], **k})
            for r in rec.get("regions", []):
                if r.get("part_id") == part_id:
                    region_history.append({"batch_id": rec["batch_id"], **r})
        return {"part_id": part_id, "keypoint_history": kp_history, "regions": region_history}

    def query_regions(self, batch_id: str | None = None) -> list[dict]:
        if batch_id is None:
            batch_id = self.latest_batch_id()
        if batch_id is None:
            return []
        return self.load_batch(batch_id).get("regions", [])
