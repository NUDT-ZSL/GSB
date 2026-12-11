"""逐条独立前向参照结果：生成（NumPy 独立路径）与读取。

生成的参照目录包含：
- ``predictions.jsonl``：每条唯一序列一行（类别、完整概率向量、置信度、计权和）；
- ``position_weights.jsonl``：每个有效位置一行（valid_position/obs_index/weight/...）；
- ``reference_meta.json``：格式版本、模型束 sha256、计数与类别表。

``load_reference`` 同时接受外部评测注入的同规格文件，以及若干常见字段别名。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .bundle import ModelBundle, bundle_sha256, load_bundle
from .errors import InputContractError
from .model import SequenceOutput, forward_sequence_np
from .packing import deduplicate
from .schema import load_sequences, parse_json_dicts

REFERENCE_FORMAT = "rootbatch-reference/1"


@dataclass
class SequenceReference:
    sequence_id: str
    class_code: int
    probs: np.ndarray
    confidence: float
    valid_positions: int
    weight_sum: float
    # (valid_position, obs_index, weight, score, attention)
    positions: list[tuple[int, int, float, float, float]] = field(default_factory=list)
    class_name: str = ""


def reference_results_for_records(
    records: list, bundle: ModelBundle
) -> dict[str, SequenceReference]:
    """对规范唯一记录逐条做独立前向（每次一条序列）。"""
    results: dict[str, SequenceReference] = {}
    for record in records:
        output: SequenceOutput = forward_sequence_np(
            record.feature_matrix(), bundle, sequence_id=record.sequence_id
        )
        positions = [
            (
                valid_index,
                obs.obs_index,
                float(output.weight[valid_index]),
                float(output.score[valid_index]),
                float(output.attention[valid_index]),
            )
            for valid_index, obs in enumerate(record.valid_observations)
        ]
        results[record.sequence_id] = SequenceReference(
            sequence_id=record.sequence_id,
            class_code=output.class_code,
            probs=output.probs.copy(),
            confidence=output.confidence,
            valid_positions=output.valid_count,
            weight_sum=output.weight_sum,
            positions=positions,
            class_name=bundle.class_zh[output.class_code]
            if output.class_code < len(bundle.class_zh)
            else "",
        )
    return results


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n")


def build_reference(
    sequences_path: str | Path,
    bundle_path: str | Path,
    out_dir: str | Path,
) -> dict[str, Any]:
    """从序列文件 + 模型束生成逐条独立前向参照。"""
    sequences_path = Path(sequences_path)
    bundle_path = Path(bundle_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    raw_records = load_sequences(sequences_path)
    canonical, _ledger, _conflicts = deduplicate(raw_records)
    bundle = load_bundle(bundle_path)
    references = reference_results_for_records(canonical, bundle)

    prediction_rows: list[dict[str, Any]] = []
    position_rows: list[dict[str, Any]] = []
    for record in canonical:
        ref = references[record.sequence_id]
        prediction_rows.append(
            {
                "format": REFERENCE_FORMAT,
                "sequence_id": ref.sequence_id,
                "box_id": record.box_id,
                "class_code": ref.class_code,
                "class_code_name": bundle.class_codes[ref.class_code],
                "class_name": ref.class_name,
                "probabilities": [float(value) for value in ref.probs],
                "confidence": ref.confidence,
                "valid_positions": ref.valid_positions,
                "weight_sum": ref.weight_sum,
            }
        )
        for valid_position, obs_index, weight, score, attention in ref.positions:
            position_rows.append(
                {
                    "sequence_id": ref.sequence_id,
                    "box_id": record.box_id,
                    "valid_position": valid_position,
                    "obs_index": obs_index,
                    "score": score,
                    "position_weight": weight,
                    "attention_weight": attention,
                }
            )

    _write_jsonl(out_dir / "predictions.jsonl", prediction_rows)
    _write_jsonl(out_dir / "position_weights.jsonl", position_rows)
    meta = {
        "format": REFERENCE_FORMAT,
        "sequences_file": str(sequences_path),
        "bundle_file": str(bundle_path),
        "bundle_sha256": bundle_sha256(bundle_path),
        "unique_sequence_count": len(canonical),
        "raw_report_count": len(raw_records),
        "position_weight_row_count": len(position_rows),
        "class_codes": list(bundle.class_codes),
        "class_names_zh": list(bundle.class_zh),
    }
    (out_dir / "reference_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return meta


def _load_json_rows(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    rows = parse_json_dicts(text, source=str(path))
    if not rows:
        raise InputContractError(f"无法从 {path} 识别参照结果行")
    if path.suffix == ".json" and any(key in rows[0] for key in ("predictions", "records", "results", "rows")):
        for key in ("predictions", "records", "results", "rows"):
            payload = json.loads(text)
            if isinstance(payload, dict) and isinstance(payload.get(key), list):
                return [row for row in payload[key] if isinstance(row, dict)]
    return rows


def _class_code_from_row(row: dict[str, Any], class_count: int) -> int | None:
    value = row.get("class_code", row.get("label", row.get("pred_class", row.get("class"))))
    if value is None:
        return None
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        code = int(value)
        return code if 0 <= code < class_count else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            code = int(stripped)
            return code if 0 <= code < class_count else None
        # 允许形如 ROOT_TYPE_DEEP_TAP 或中文名
        from .bundle import CLASS_CODES, CLASS_ZH

        for index, code in enumerate(CLASS_CODES):
            if stripped == code or stripped == CLASS_ZH[index]:
                return index
    return None


def load_reference(path: str | Path) -> dict[str, SequenceReference]:
    """读取参照目录或单个参照文件，返回 ``sequence_id -> SequenceReference``。"""
    target = Path(path)
    if target.is_dir():
        predictions_path = target / "predictions.jsonl"
        if not predictions_path.is_file():
            candidates = sorted(target.glob("*.jsonl"))
            if not candidates:
                raise InputContractError(f"参照目录 {target} 下没有 JSONL 参照文件")
            predictions_path = candidates[0]
        positions_path = target / "position_weights.jsonl"
    elif target.is_file():
        predictions_path = target
        positions_path = target.parent / "position_weights.jsonl"
    else:
        raise InputContractError(f"参照结果路径不存在: {target}")

    rows = _load_json_rows(predictions_path)
    position_map: dict[str, list[tuple[int, int, float, float, float]]] = {}
    if positions_path.is_file():
        for row in _load_json_rows(positions_path):
            sid = str(row["sequence_id"])
            position_map.setdefault(sid, []).append(
                (
                    int(row.get("valid_position", row.get("position", 0))),
                    int(row.get("obs_index", row.get("observation_index", -1))),
                    float(row.get("position_weight", row.get("weight", 0.0))),
                    float(row.get("score", 0.0)),
                    float(row.get("attention_weight", row.get("attention", 0.0))),
                )
            )
    for values in position_map.values():
        values.sort(key=lambda item: item[0])

    references: dict[str, SequenceReference] = {}
    for row in rows:
        sid = row.get("sequence_id", row.get("id"))
        if sid is None:
            raise InputContractError(f"{predictions_path}: 参照行缺少 sequence_id: {row!r}")
        sid = str(sid)
        probs_raw = row.get("probabilities", row.get("probs", row.get("p")))
        if probs_raw is None and isinstance(row.get("prob"), list):
            probs_raw = row["prob"]
        if probs_raw is None:
            raise InputContractError(f"{predictions_path}:{sid}: 参照缺少概率向量")
        probs = np.asarray(probs_raw, dtype=np.float64)
        class_code = _class_code_from_row(row, len(probs))
        if class_code is None:
            class_code = int(np.argmax(probs))
        confidence = float(row.get("confidence", probs[class_code]))
        positions = position_map.get(sid, [])
        if not positions and isinstance(row.get("position_weights"), list):
            for index, item in enumerate(row["position_weights"]):
                if isinstance(item, dict):
                    positions.append(
                        (
                            int(item.get("valid_position", index)),
                            int(item.get("obs_index", -1)),
                            float(item.get("position_weight", item.get("weight", 0.0))),
                            float(item.get("score", 0.0)),
                            float(item.get("attention_weight", item.get("attention", 0.0))),
                        )
                    )
                else:
                    positions.append((index, -1, float(item), 0.0, 0.0))
        weight_sum = float(
            row.get("weight_sum", sum(item[2] for item in positions))
        )
        references[sid] = SequenceReference(
            sequence_id=sid,
            class_code=class_code,
            probs=probs,
            confidence=confidence,
            valid_positions=int(row.get("valid_positions", len(positions))),
            weight_sum=weight_sum,
            positions=positions,
            class_name=str(row.get("class_name", "")),
        )
    if not references:
        raise InputContractError(f"{predictions_path}: 参照结果为空")
    return references
