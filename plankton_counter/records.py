"""视野记录（manifest）读取、字段校验与结构化拒收异常。"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import REJECT_REASONS


@dataclass(frozen=True)
class FieldRecord:
    field_id: str
    image_file: str
    scene_id: str
    depth_m: float
    captured_at: str
    field_area_mm2: float
    chamber_depth_mm: float
    count_volume_ml: float
    concentration_factor: float
    expected_width: int
    expected_height: int
    expected_bit_depth: int
    note: str = ""

    @property
    def timestamp(self) -> datetime:
        return datetime.fromisoformat(self.captured_at)

    def image_path(self, data_dir: str | Path) -> Path:
        return Path(data_dir) / self.image_file

    def to_dict(self) -> dict:
        return {
            "field_id": self.field_id,
            "image_file": self.image_file,
            "scene_id": self.scene_id,
            "depth_m": self.depth_m,
            "captured_at": self.captured_at,
            "field_area_mm2": self.field_area_mm2,
            "chamber_depth_mm": self.chamber_depth_mm,
            "count_volume_ml": self.count_volume_ml,
            "concentration_factor": self.concentration_factor,
            "expected_width": self.expected_width,
            "expected_height": self.expected_height,
            "expected_bit_depth": self.expected_bit_depth,
            "note": self.note,
        }


class FieldRejection(Exception):
    """视野无法纳入统计时抛出，携带结构化拒收原因。"""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        if code not in REJECT_REASONS:
            raise ValueError(f"未知拒收代码: {code}")
        self.code = code
        self.message = message
        self.details = details or {}

    def to_row(self) -> dict:
        return {
            "field_id": self.details.get("field_id", ""),
            "image_file": self.details.get("image_file", ""),
            "reject_code": self.code,
            "reject_reason_zh": REJECT_REASONS[self.code],
            "message": self.message,
            "details_json": json_dumps(self.details),
        }


def json_dumps(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


MANIFEST_REQUIRED_COLUMNS = {
    "field_id", "image_file", "depth_m", "captured_at", "field_area_mm2",
    "count_volume_ml", "concentration_factor", "expected_width",
    "expected_height", "expected_bit_depth",
}


def load_manifest(data_dir: str | Path) -> list[FieldRecord]:
    manifest_path = Path(data_dir) / "manifest.csv"
    if not manifest_path.exists():
        raise FileNotFoundError(f"未找到视野记录: {manifest_path}")
    records: list[FieldRecord] = []
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = MANIFEST_REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"manifest 缺少必需列: {sorted(missing)}")
        for row in reader:
            if not row.get("field_id"):
                continue
            records.append(
                FieldRecord(
                    field_id=row["field_id"].strip(),
                    image_file=row["image_file"].strip(),
                    scene_id=(row.get("scene_id") or "").strip(),
                    depth_m=float(row["depth_m"]),
                    captured_at=row["captured_at"].strip(),
                    field_area_mm2=float(row["field_area_mm2"]),
                    chamber_depth_mm=float(row.get("chamber_depth_mm") or 0.0),
                    count_volume_ml=float(row["count_volume_ml"]),
                    concentration_factor=float(row["concentration_factor"]),
                    expected_width=int(row["expected_width"]),
                    expected_height=int(row["expected_height"]),
                    expected_bit_depth=int(row["expected_bit_depth"]),
                    note=(row.get("note") or "").strip(),
                )
            )
    records.sort(key=lambda record: record.field_id)
    return records
