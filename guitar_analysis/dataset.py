"""Load all local input files and validate their business-level structure."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


REGISTER_NAMES = {
    "low": "低音区",
    "mid": "中音区",
    "high": "高音区",
}


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def resolve_relative(data_dir: Path, value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    if path.is_absolute():
        return path
    return data_dir / path


def infer_register(target_hz: float) -> str:
    if target_hz < 130.0:
        return "low"
    if target_hz < 220.0:
        return "mid"
    return "high"


@dataclass
class GuitarDataset:
    data_dir: Path
    manifest: dict[str, Any]
    records: dict[str, dict[str, Any]]
    annotations: dict[str, dict[str, Any]]
    truth: dict[str, Any]

    @property
    def reference_model_id(self) -> str | None:
        return self.manifest.get("reference_model_id")

    def annotation_path(self, guitar_id: str) -> Path | None:
        record = self.records.get(guitar_id)
        if not record:
            return None
        return resolve_relative(self.data_dir, record.get("annotation"))

    def recording_path(self, guitar_id: str, annotation: dict[str, Any] | None = None) -> Path | None:
        if annotation and annotation.get("recording"):
            return resolve_relative(self.data_dir, annotation["recording"])
        record = self.records.get(guitar_id)
        if not record:
            return None
        return resolve_relative(self.data_dir, record.get("recording"))

    def reference_record(self, guitar_id: str) -> dict[str, Any] | None:
        record = self.records.get(guitar_id)
        if not record:
            return None
        reference_id = record.get("reference_id") or record.get("reference_guitar_id")
        if reference_id:
            return self.records.get(str(reference_id))
        model = record.get("model")
        for candidate in self.records.values():
            if candidate.get("role") == "reference" and candidate.get("model") == model:
                return candidate
        if self.reference_model_id:
            return self.records.get(str(self.reference_model_id))
        return None


def load_dataset(data_dir: Path, truth_dir: Path | None = None) -> GuitarDataset:
    manifest_path = data_dir / "guitars.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"缺少数据集清单: {manifest_path}")
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("guitars"), list):
        raise ValueError(f"guitars.json 必须包含 guitars 数组: {manifest_path}")

    records: dict[str, dict[str, Any]] = {}
    for record in manifest["guitars"]:
        if not isinstance(record, dict) or not record.get("guitar_id"):
            raise ValueError("guitars.json 中的每条记录都必须有 guitar_id")
        guitar_id = str(record["guitar_id"])
        if guitar_id in records:
            raise ValueError(f"重复的 guitar_id: {guitar_id}")
        records[guitar_id] = record

    annotations: dict[str, dict[str, Any]] = {}
    for guitar_id, record in records.items():
        annotation_path = resolve_relative(data_dir, record.get("annotation"))
        if annotation_path and annotation_path.exists():
            loaded = read_json(annotation_path)
            if not isinstance(loaded, dict):
                raise ValueError(f"标注文件必须是 JSON 对象: {annotation_path}")
            annotations[guitar_id] = loaded

    truth: dict[str, Any] = {}
    truth_base = truth_dir or (data_dir / "truth")
    if truth_base.exists():
        for path in sorted(truth_base.glob("*.json")):
            loaded_truth = read_json(path)
            if isinstance(loaded_truth, dict):
                truth.update(loaded_truth)
            else:
                truth[path.stem] = loaded_truth

    return GuitarDataset(
        data_dir=data_dir,
        manifest=manifest,
        records=records,
        annotations=annotations,
        truth=truth,
    )
