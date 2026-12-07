"""Workspace layout, deterministic fixture generation and calibration tables."""

from __future__ import annotations

import csv
import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .templates import (
    canonical_json_bytes,
    library_hash,
    load_template_library,
    write_template_library,
)


@dataclass(frozen=True)
class Workspace:
    root: Path
    generated_dir: Path
    wav_dir: Path
    metadata_dir: Path
    ledger_dir: Path
    reports_dir: Path
    templates_path: Path
    rounds_path: Path
    cavity_path: Path
    annotations_path: Path
    ledger_path: Path
    recommendations_path: Path
    rejection_path: Path

    @classmethod
    def for_root(cls, root: str | Path) -> "Workspace":
        base = Path(root).resolve()
        generated = base / "artifacts" / "generated"
        ledger = base / "artifacts" / "ledger"
        reports = base / "artifacts" / "reports"
        return cls(
            root=base,
            generated_dir=generated,
            wav_dir=generated / "wav",
            metadata_dir=generated / "metadata",
            ledger_dir=ledger,
            reports_dir=reports,
            templates_path=base / "data" / "templates.json",
            rounds_path=base / "data" / "rounds.json",
            cavity_path=base / "data" / "cavity_measurements.csv",
            annotations_path=base / "data" / "manual_annotations.csv",
            ledger_path=ledger / "diagnostic_ledger.jsonl",
            recommendations_path=ledger / "training_recommendations.json",
            rejection_path=reports / "rejected_inputs.jsonl",
        )

    def mkdirs(self) -> None:
        for directory in (
            self.generated_dir,
            self.wav_dir,
            self.metadata_dir,
            self.ledger_dir,
            self.reports_dir,
            self.templates_path.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)


CATEGORY_PAIR_IDS = {
    "voicing": "voicing_qz",
    "aspiration": "aspiration_bs",
    "rounding": "rounding_yc",
    "front_back": "fronting_qh",
}

POSITIONS = {
    "occluded": "遮挡音孔",
    "near_panel": "贴面板",
}

_MATERIALS = [
    ("R01", "L01", 103.2, 2.45, "云杉", "印度玫瑰木", "X型切削"),
    ("R02", "L01", 108.8, 2.70, "西提卡云杉", "马达加斯加玫瑰木", "扇形音梁"),
    ("R01", "L02", 96.4, 2.35, "红松", "桃花心木", "梯形音梁"),
    ("R02", "L02", 111.0, 2.55, "阿迪朗达克云杉", "可可波罗", "双面音梁"),
]


def initialize_workspace(root: str | Path, seed: int = 20261208) -> Workspace:
    ws = Workspace.for_root(root)
    ws.mkdirs()
    write_template_library(ws.templates_path, sample_rate=16000)
    rounds = build_rounds(seed=seed)
    ws.rounds_path.write_bytes(canonical_json_bytes(rounds))
    _write_cavity_table(ws.cavity_path, rounds)
    _write_annotation_table(ws.annotations_path, rounds)
    return ws


def load_rounds(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        rounds = json.load(handle)
    if rounds.get("schema_version") != "1.0":
        raise ValueError("轮次配置 schema_version 必须为 1.0")
    if not isinstance(rounds.get("recordings"), list):
        raise ValueError("轮次配置缺少 recordings")
    return rounds


def build_rounds(seed: int = 20261208) -> dict[str, Any]:
    """Create deterministic fixtures for two luthiers and two rounds each."""

    recordings: list[dict[str, Any]] = []
    luthier_rounds: dict[tuple[str, str], bool] = {}
    base_f0 = {"L01": 108.0, "L02": 132.0}

    for round_id, luthier_id, depth, thickness, top, back, bracing in _MATERIALS:
        luthier_rounds[(luthier_id, round_id)] = True
        for pair_index, category_id in enumerate(CATEGORY_PAIR_IDS):
            pair_id = CATEGORY_PAIR_IDS[category_id]
            for position in POSITIONS:
                recording_id = f"{luthier_id}_{round_id}_{category_id}_{position}"
                config_seed = _stable_seed(seed, recording_id)
                produced_side, ambiguity_mix, snr = _case_choice(
                    luthier_id, round_id, category_id, position
                )
                phones = [
                    _make_phone(
                        index=0,
                        pair_id=pair_id,
                        category_id=category_id,
                        intended_side="A",
                        produced_side=produced_side,
                        ambiguity_mix=ambiguity_mix,
                        snr_db=snr,
                        f0_base=base_f0[luthier_id],
                        cavity=(depth, thickness),
                        rng_seed=_stable_seed(seed, recording_id + "_phone0"),
                    )
                ]
                recordings.append(
                    {
                        "recording_id": recording_id,
                        "luthier_id": luthier_id,
                        "round_id": round_id,
                        "position": position,
                        "seed": config_seed,
                        "cavity": {
                            "body_depth_mm": depth,
                            "top_thickness_mm": thickness,
                            "top_material": top,
                            "back_material": back,
                            "brace_pattern": bracing,
                        },
                        "target_sequence": phones,
                    }
                )

    # A two-phone recording exercises sequence alignment and monotone boundaries.
    recording_id = "L01_R02_sequence_near_panel"
    recordings.append(
        {
            "recording_id": recording_id,
            "luthier_id": "L01",
            "round_id": "R02",
            "position": "near_panel",
            "seed": _stable_seed(seed, recording_id),
            "cavity": {
                "body_depth_mm": 108.8,
                "top_thickness_mm": 2.70,
                "top_material": "西提卡云杉",
                "back_material": "马达加斯加玫瑰木",
                "brace_pattern": "扇形音梁",
            },
            "target_sequence": [
                _make_phone(
                    index=0,
                    pair_id="aspiration_bs",
                    category_id="aspiration",
                    intended_side="A",
                    produced_side="A",
                    ambiguity_mix=0.0,
                    snr_db=27.0,
                    f0_base=base_f0["L01"],
                    cavity=(108.8, 2.70),
                    rng_seed=_stable_seed(seed, recording_id + "_phone0"),
                ),
                _make_phone(
                    index=1,
                    pair_id="rounding_yc",
                    category_id="rounding",
                    intended_side="B",
                    produced_side="B",
                    ambiguity_mix=0.0,
                    snr_db=26.0,
                    f0_base=base_f0["L01"],
                    cavity=(108.8, 2.70),
                    rng_seed=_stable_seed(seed, recording_id + "_phone1"),
                ),
            ],
        }
    )

    luthiers: list[dict[str, Any]] = []
    for luthier_id in ("L01", "L02"):
        rounds_for_luthier = [
            round_id
            for (candidate_luthier, round_id) in luthier_rounds
            if candidate_luthier == luthier_id
        ]
        luthiers.append(
            {
                "luthier_id": luthier_id,
                "rounds": sorted(rounds_for_luthier),
                "display_name": {"L01": "制琴师甲", "L02": "制琴师乙"}[luthier_id],
            }
        )

    return {
        "schema_version": "1.0",
        "seed": int(seed),
        "sample_rate": 16000,
        "luthiers": luthiers,
        "recordings": recordings,
    }


def _case_choice(
    luthier_id: str, round_id: str, category_id: str, position: str
) -> tuple[str, float, float]:
    """Deliberately create a few confusions, one rejection and one location shift."""

    key = (luthier_id, round_id)
    if key == ("L01", "R01"):
        if category_id == "aspiration":
            return "B", 0.0, 25.0
        if category_id == "rounding" and position == "near_panel":
            return "B", 0.0, 27.0
        if category_id == "voicing":
            return "A", 0.0, 18.0
    elif key == ("L01", "R02"):
        if category_id == "aspiration" and position == "occluded":
            return "B", 0.0, 26.0
        if category_id == "rounding":
            return "B", 0.0, 24.0
    elif key == ("L02", "R01"):
        if category_id == "rounding":
            return "B", 0.0, 28.0
        if category_id == "front_back" and position == "near_panel":
            return "B", 0.0, 20.0
    elif key == ("L02", "R02"):
        if category_id == "voicing":
            return "B", 0.0, 26.0
        if category_id == "aspiration" and position == "near_panel":
            return "A", 0.50, 18.0
    return "A", 0.0, 29.0


def _make_phone(
    *,
    index: int,
    pair_id: str,
    category_id: str,
    intended_side: str,
    produced_side: str,
    ambiguity_mix: float,
    snr_db: float,
    f0_base: float,
    cavity: tuple[float, float],
    rng_seed: int,
) -> dict[str, Any]:
    rng = random.Random(rng_seed)
    depth, thickness = cavity
    jitter = rng.uniform(-7.0, 7.0)
    f1 = 455.0 + (thickness - 2.5) * 35.0 + (depth - 100.0) * 0.25 + jitter
    f2 = 1580.0 + (depth - 100.0) * 3.8 - (thickness - 2.5) * 45.0
    f3 = 2700.0 + (depth - 100.0) * 1.2
    formants = [
        [f1, f2 + rng.uniform(-15.0, 15.0), f3],
        [f1 - 15.0, f2 + rng.uniform(-20.0, 20.0), f3 - 20.0],
        [f1 - 30.0, f2 + rng.uniform(-25.0, 25.0), f3 - 40.0],
    ]
    template = _find_template(pair_id, produced_side)
    duration = float(template["expected_duration_s"]) + rng.uniform(-0.018, 0.018)
    f0_start = f0_base + rng.uniform(-4.0, 4.0)
    return {
        "phone_index": index,
        "phoneme": _phoneme_for_side(pair_id, intended_side),
        "pair_id": pair_id,
        "category_id": category_id,
        "intended_side": intended_side,
        "produced_side": produced_side,
        "template_id": template["template_id"],
        "f0_hz": [round(f0_start, 4), round(f0_start - rng.uniform(1.0, 5.0), 4)],
        "formants_hz": [[round(value, 4) for value in row] for row in formants],
        "duration_sec": round(max(0.11, duration), 6),
        "snr_db": float(snr_db),
        "ambiguity_mix": float(ambiguity_mix),
    }


def _find_template(pair_id: str, side: str) -> dict[str, Any]:
    # Imported lazily to keep fixture creation independent of the persistence API.
    from .templates import build_template_library

    library = build_template_library(16000)
    for pair in library["pairs"]:
        if pair["pair_id"] == pair_id:
            return pair["side_a"] if side == "A" else pair["side_b"]
    raise KeyError(pair_id)


def _phoneme_for_side(pair_id: str, side: str) -> str:
    template = _find_template(pair_id, side)
    return str(template["phoneme"])


def _stable_seed(base_seed: int, text: str) -> int:
    digest = hashlib.sha256(f"{base_seed}:{text}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little")


def _write_cavity_table(path: Path, rounds: dict[str, Any]) -> None:
    rows: list[dict[str, Any]] = []
    for recording in rounds["recordings"]:
        cavity = recording["cavity"]
        rows.append(
            {
                "luthier_id": recording["luthier_id"],
                "round_id": recording["round_id"],
                "position": recording["position"],
                "body_depth_mm": cavity["body_depth_mm"],
                "top_thickness_mm": cavity["top_thickness_mm"],
                "top_material": cavity["top_material"],
                "back_material": cavity["back_material"],
                "brace_pattern": cavity["brace_pattern"],
            }
        )
    # Measurements are per round; de-duplicate while preserving stable rows.
    seen: set[tuple[str, str]] = set()
    unique_rows: list[dict[str, Any]] = []
    for row in rows:
        key = (row["luthier_id"], row["round_id"])
        if key not in seen:
            seen.add(key)
            unique_rows.append(row)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(unique_rows[0]))
        writer.writeheader()
        writer.writerows(unique_rows)


def _write_annotation_table(path: Path, rounds: dict[str, Any]) -> None:
    rows: list[dict[str, Any]] = []
    for recording_number, recording in enumerate(rounds["recordings"]):
        # One pair at one luthier's second round is intentionally uncalibrated.
        if (
            recording["luthier_id"] == "L02"
            and recording["round_id"] == "R02"
            and any(
                phone["category_id"] == "front_back"
                for phone in recording["target_sequence"]
            )
        ):
            continue
        for phone in recording["target_sequence"]:
            if phone["ambiguity_mix"] >= 0.45:
                manual_side = "不可判定"
                manual_confusion: str | None = None
                confidence = 0.48
                notes = "两侧听感接近，未强行归边"
            else:
                manual_side = phone["produced_side"]
                manual_confusion = (
                    "是" if phone["produced_side"] != phone["intended_side"] else "否"
                )
                confidence = round(
                    0.72 + ((recording_number + phone["phone_index"]) % 19) / 100.0, 4
                )
                notes = "双位置复核后确认"
            rows.append(
                {
                    "annotation_id": (
                        f"{recording['recording_id']}_p{phone['phone_index']}"
                    ),
                    "luthier_id": recording["luthier_id"],
                    "round_id": recording["round_id"],
                    "recording_id": recording["recording_id"],
                    "position": recording["position"],
                    "phone_index": phone["phone_index"],
                    "pair_id": phone["pair_id"],
                    "manual_side": manual_side,
                    "manual_confusion": manual_confusion or "",
                    "confidence": confidence,
                    "notes": notes,
                }
            )
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def load_annotations(path: Path) -> dict[tuple[str, int], dict[str, str]]:
    if not path.exists():
        return {}
    result: dict[tuple[str, int], dict[str, str]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (row["recording_id"], int(row["phone_index"]))
            result[key] = dict(row)
    return result


def load_templates(ws: Workspace) -> dict[str, Any]:
    return load_template_library(ws.templates_path)


def template_fingerprint(ws: Workspace) -> str:
    return library_hash(load_templates(ws))

