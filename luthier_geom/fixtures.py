"""Deterministic seeded instrument descriptions with morphology constraint labels."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

from . import DEFAULT_SEED


DATA_DIR = Path(__file__).resolve().parent.parent / "data"

P000_TEXT = "云杉面板、纹理通直、低音醇厚、共鸣偏暖，背板枫木带虎纹、中频略紧。"

THICK_TEXT = (
    "制琴师笔记：云杉面板、纹理通直；琴身下部面板刮薄，显式记录厚度 1.4 毫米，"
    "低音醇厚、共鸣偏暖。（咖啡渍、墨点）"
)

CONFLICT_TEXT = (
    "制琴师笔记：云杉面板、纹理通直，低音醇厚、共鸣偏暖，要求共鸣箱容积取大档；"
    "背板枫木带虎纹。试奏记录：低音偏紧、中频略紧，要求箱体容积取小档，"
    "两组评语互相制约。（钢笔字迹）"
)

SELFINT_TEXT = (
    "制琴师笔记：云杉面板，纹理通直；背板枫木带虎纹；腰线处侧板截面回折、轮廓自交，"
    "试奏时该处共鸣箱截面在侧板上交叠。（绘图尺划痕）"
)

BROKEN_TEXT = (
    "制琴师笔记：云杉面板、纹理通直；腰线轮廓断链、侧板缺段，轮廓链不闭合。（残页缺角）"
)

RATIO_TEXT = (
    "制琴师笔记：琴身长 560 毫米，琴宽 300 毫米，有效弦长 650 毫米，"
    "云杉面板、纹理通直；背板枫木带虎纹。（录音笔编号留存）"
)

SPECIAL_EXPECTED_HITS: dict[str, list[tuple[str, str, int]]] = {
    "SMP-000-PROMPT": [
        ("KW-MAT-SPRUCE", "云杉", 0), ("KW-PART-TOP", "面板", 2),
        ("KW-GRAIN-STRAIGHT", "纹理通直", 5), ("KW-TIMBRE-RICH", "低音醇厚", 10),
        ("KW-TIMBRE-WARM", "共鸣偏暖", 15), ("KW-PART-BACK", "背板", 20),
        ("KW-MAT-MAPLE", "枫木", 22), ("KW-FLAME", "虎纹", 25),
        ("KW-TIMBRE-MIDTIGHT", "中频略紧", 28),
    ],
    "SMP-DEG-THICK": [
        ("KW-MAT-SPRUCE", "云杉", 6), ("KW-PART-TOP", "面板", 8),
        ("KW-GRAIN-STRAIGHT", "纹理通直", 11), ("KW-PART-TOP", "面板", 20),
        ("NUM-TOP-THICK", "1.4 毫米", 32), ("KW-TIMBRE-RICH", "低音醇厚", 39),
        ("KW-TIMBRE-WARM", "共鸣偏暖", 44),
    ],
    "SMP-DEG-CONFLICT": [
        ("KW-MAT-SPRUCE", "云杉", 6), ("KW-PART-TOP", "面板", 8),
        ("KW-GRAIN-STRAIGHT", "纹理通直", 11), ("KW-TIMBRE-RICH", "低音醇厚", 16),
        ("KW-TIMBRE-WARM", "共鸣偏暖", 21), ("KW-PART-BACK", "背板", 37),
        ("KW-MAT-MAPLE", "枫木", 39), ("KW-FLAME", "虎纹", 42),
        ("KW-TIMBRE-TIGHT-BASS", "低音偏紧", 50),
        ("KW-TIMBRE-MIDTIGHT", "中频略紧", 55),
    ],
    "SMP-DEG-SELFINT": [
        ("KW-MAT-SPRUCE", "云杉", 6), ("KW-PART-TOP", "面板", 8),
        ("KW-GRAIN-STRAIGHT", "纹理通直", 11), ("KW-PART-BACK", "背板", 16),
        ("KW-MAT-MAPLE", "枫木", 18), ("KW-FLAME", "虎纹", 21),
        ("KW-DEFECT-FOLD", "截面回折", 29), ("KW-DEFECT-FOLD", "轮廓自交", 34),
        ("KW-DEFECT-FOLD", "交叠", 53),
    ],
    "SMP-DEG-BROKEN": [
        ("KW-MAT-SPRUCE", "云杉", 6), ("KW-PART-TOP", "面板", 8),
        ("KW-GRAIN-STRAIGHT", "纹理通直", 11), ("KW-DEFECT-GAP", "轮廓断链", 18),
        ("KW-DEFECT-GAP", "侧板缺段", 23), ("KW-DEFECT-GAP", "轮廓链不闭合", 28),
    ],
    "SMP-DEG-RATIO": [
        ("NUM-BODY-LENGTH", "琴身长 560 毫米", 6),
        ("NUM-BODY-WIDTH", "琴宽 300 毫米", 17),
        ("NUM-SCALE-LENGTH", "有效弦长 650 毫米", 27),
        ("KW-MAT-SPRUCE", "云杉", 39), ("KW-PART-TOP", "面板", 41),
        ("KW-GRAIN-STRAIGHT", "纹理通直", 44), ("KW-PART-BACK", "背板", 49),
        ("KW-MAT-MAPLE", "枫木", 51), ("KW-FLAME", "虎纹", 54),
    ],
}

SPECIAL_UNKNOWN_EXPECTED: dict[str, list[str]] = {
    "SMP-000-PROMPT": [],
    "SMP-DEG-THICK": ["咖啡渍", "墨点"],
    "SMP-DEG-CONFLICT": ["钢笔字迹"],
    "SMP-DEG-SELFINT": ["绘图尺划痕"],
    "SMP-DEG-BROKEN": ["残页缺角"],
    "SMP-DEG-RATIO": ["录音笔编号留存"],
}

MORPH_LABELS: dict[str, dict[str, Any]] = {
    "SMP-000-PROMPT": {
        "degradation": None, "policy": "safe",
        "expected_findings": 0, "thickness_compliant": "10/10", "conflicts": 1,
        "volume_range_L": [12.0, 13.0], "volume_expected_L": 12.47,
    },
    "SMP-DEG-THICK": {
        "degradation": "thickness_oob", "localize_policy": "faithful", "safe_policy": "safe",
        "finding_type": "thickness_oob", "region": "lower_bout",
        "anchor": {"x": 80.64, "y": -81.97}, "tol": 15.0,
        "anchor_z_hint": 56.26,
        "rules": ["KW-GRAIN-STRAIGHT", "KW-MAT-SPRUCE", "KW-PART-TOP",
                  "KW-TIMBRE-RICH", "NUM-TOP-THICK"],
        "explicit_value_mm": 1.4, "process_range_mm": [2.2, 3.4], "safe_value_mm": 2.2,
        "safe_expected_findings": 0, "conflicts": 1,
    },
    "SMP-DEG-CONFLICT": {
        "degradation": "description_conflict", "policy": "safe",
        "conflict_type": "interval_disjoint",
        "winner_rules": ["KW-TIMBRE-RICH", "KW-TIMBRE-WARM"],
        "winner_claim": "C004", "retained_ids": ["C009", "C010"],
        "adopted_range": [12.0, 13.0], "expected_findings": 0, "conflicts": 1,
    },
    "SMP-DEG-SELFINT": {
        "degradation": "self_intersection", "policy": "safe",
        "finding_type": "self_intersection", "region": "waist",
        "anchor": {"x": 253.0, "y": 131.0}, "tol": 30.0,
        "actual_hint": {"x": 253.165, "y": 131.47, "z": 0.0},
        "rules": ["KW-DEFECT-FOLD"],
    },
    "SMP-DEG-BROKEN": {
        "degradation": "contour_broken", "policy": "safe",
        "finding_type": "contour_broken", "region": "waist",
        "anchor": {"x": 241.0, "y": 120.0}, "tol": 35.0,
        "actual_hint": {"x": 241.2, "y": 120.136, "z": 0.0},
        "gap_endpoints": {"a": [232.8, 123.328], "b": [249.6, 116.943]},
        "rules": ["KW-DEFECT-GAP"],
    },
    "SMP-DEG-RATIO": {
        "degradation": "ratio_infeasible", "localize_policy": "faithful",
        "finding_type": "ratio_infeasible", "region": "waist",
        "anchor": {"x": 280.0, "y": 0.0, "z": 46.0}, "tol": 200.0,
        "ratio": 0.8615, "rules": ["NUM-BODY-LENGTH", "NUM-BODY-WIDTH", "NUM-SCALE-LENGTH"],
        "body_length_mm": 560.0, "scale_length_mm": 650.0,
    },
}


def _unknown_spans(text: str, terms: list[str]) -> list[dict[str, Any]]:
    spans = []
    for term in terms:
        start = text.find(term)
        if start < 0:
            continue
        before = text[:start]
        spans.append({
            "text": term, "start_char": start, "end_char": start + len(term),
            "line": before.count("\n") + 1, "column": start - before.rfind("\n"),
        })
    return spans


def _special_sample(sid: str, text: str, kind: str, degradation: str | None) -> dict[str, Any]:
    expected_hits = [
        {"rule_id": rid, "matched": matched, "start_char": start,
         "end_char": start + len(matched)}
        for rid, matched, start in SPECIAL_EXPECTED_HITS[sid]
    ]
    unknown_terms = SPECIAL_UNKNOWN_EXPECTED[sid]
    return {
        "id": sid,
        "kind": kind,
        "degradation": degradation,
        "seed": DEFAULT_SEED,
        "text": text,
        "annotations": {
            "expected_hits": expected_hits,
            "expected_unknowns": unknown_terms,
            "expected_unknown_spans": _unknown_spans(text, unknown_terms),
            "morphology": MORPH_LABELS[sid],
        },
    }


BATCH_FIXED_TEXTS: dict[int, str] = {
    3: "制琴师笔记：杉木面板，纹理斜走，低音醇厚、共鸣偏暖，低音偏紧、中频略紧；背板枫木。",
    4: "制琴师笔记：云杉音板，纹理斜走，低音醇厚、共鸣偏暖；背板枫木带虎纹。（茶渍）",
    9: "制琴师笔记：琴身长 470 毫米，琴宽 370 毫米，有效弦长 650 毫米，杉木面板，纹理斜走，音色明亮、清亮；背板枫木带虎纹。（蜡笔痕）",
    11: "制琴师笔记：云杉音板，共鸣开阔、声场宽广；背板槭木带火焰纹。",
    14: "制琴师笔记：云杉面板，纹理斜走，音色明亮、清亮；背板枫木带虎纹。",
    16: "制琴师笔记：云杉面板，纹理斜走，低音醇厚、共鸣偏暖，低音偏紧、中频略紧；背板枫木带虎纹。（墨点）",
    17: "制琴师笔记：云杉音板，纹理通直，共鸣开阔、声场宽广；背板槭木带火焰纹。",
    19: "制琴师笔记：琴身长 480 毫米，琴宽 360 毫米，有效弦长 640 毫米，云杉面板，纹理斜走，低音醇厚、共鸣偏暖；背板枫木带虎纹。（雨声）",
    21: "制琴师笔记：琴身长 470 毫米，琴宽 360 毫米，有效弦长 655 毫米，杉木面板，纹理斜走，音色明亮、清亮；背板槭木带火焰纹。",
}
BATCH_FIXED_UNKNOWNS: dict[int, list[str]] = {
    3: [], 4: ["茶渍"], 9: ["蜡笔痕"], 11: [], 14: [], 16: ["墨点"],
    17: [], 19: ["雨声"], 21: [],
}

_MATERIAL_TOP = ["云杉面板", "云杉音板", "杉木面板"]
_MATERIAL_BACK = ["背板枫木带虎纹", "背板枫木", "背板槭木带火焰纹"]
_GRAIN = ["纹理通直", "纹理斜走"]
_TIMBRE_WARM = "低音醇厚、共鸣偏暖"
_TIMBRE_TIGHT = "低音偏紧、中频略紧"
_TIMBRE_BRIGHT = "音色明亮、清亮"
_TIMBRE_OPEN = "共鸣开阔、声场宽广"
_NOISE = ["茶渍", "蜡笔痕", "墨点", "雨声", "咖啡渍", "划痕"]


def _expected_rule_ids_for_text(text: str) -> list[str]:
    import re
    from .textparse import Lexicon
    lex = Lexicon()
    ids = []
    specific_spans: list[tuple[int, int]] = []
    for rule in lex.rules:
        if rule.get("regex") and rule.get("numeric_kind") in (
                "body_length_mm", "body_width_mm", "scale_length_mm"):
            for m in re.finditer(rule["regex"], text):
                specific_spans.append((m.start(), m.end()))
    for rule in lex.rules:
        hit = any(pat and pat in text for pat in rule.get("patterns", []))
        if not hit and rule.get("regex"):
            for m in re.finditer(rule["regex"], text):
                if rule.get("numeric_kind") == "top_thickness_mm":
                    overlaps = any(not (m.end() <= s or m.start() >= e) for s, e in specific_spans)
                    if not overlaps:
                        hit = True
                        break
                else:
                    hit = True
                    break
        if hit:
            ids.append(rule["id"])
    return ids


def _generate_batch_sample(index: int, seed: int) -> dict[str, Any]:
    sid = f"SMP-RND-{index:03d}"
    if index in BATCH_FIXED_TEXTS:
        text = BATCH_FIXED_TEXTS[index]
        unknowns = BATCH_FIXED_UNKNOWNS[index]
    else:
        rng = random.Random(seed * 1000 + index)
        parts = ["制琴师笔记："]
        if rng.random() < 0.35:
            length = rng.choice([470, 480, 490, 500, 510, 520])
            width = rng.choice([350, 360, 370, 380])
            scale = rng.choice([640, 650, 655, 660])
            parts.append(f"琴身长 {length} 毫米，琴宽 {width} 毫米，有效弦长 {scale} 毫米，")
        parts.append(rng.choice(_MATERIAL_TOP) + "，")
        parts.append(rng.choice(_GRAIN) + "，")
        timbre_choices = [_TIMBRE_WARM, _TIMBRE_BRIGHT, _TIMBRE_OPEN]
        if rng.random() < 0.45:
            parts.append(rng.choice(timbre_choices) + "，")
            parts.append(_TIMBRE_TIGHT + "；")
        else:
            parts.append(rng.choice(timbre_choices) + "；")
        parts.append(rng.choice(_MATERIAL_BACK) + "。")
        unknowns = []
        if rng.random() < 0.4:
            noise = rng.choice(_NOISE)
            unknowns = [noise]
            parts.append(f"（{noise}）")
        text = "".join(parts)
    expected_rule_ids = _expected_rule_ids_for_text(text)
    return {
        "id": sid,
        "kind": "seeded_batch",
        "degradation": None,
        "seed": seed,
        "text": text,
        "annotations": {
            "expected_unknowns": unknowns,
            "expected_unknown_spans": _unknown_spans(text, unknowns),
            "expected_rule_ids": expected_rule_ids,
            "morphology": {"degradation": None, "policy": "safe",
                           "expected_findings": 0, "batch_index": index},
        },
    }


def build_all_samples(seed: int = DEFAULT_SEED) -> list[dict[str, Any]]:
    samples = [
        _special_sample("SMP-000-PROMPT", P000_TEXT, "prompt", None),
        _special_sample("SMP-DEG-THICK", THICK_TEXT, "degradation", "thickness_oob"),
        _special_sample("SMP-DEG-CONFLICT", CONFLICT_TEXT, "degradation", "description_conflict"),
        _special_sample("SMP-DEG-SELFINT", SELFINT_TEXT, "degradation", "self_intersection"),
        _special_sample("SMP-DEG-BROKEN", BROKEN_TEXT, "degradation", "contour_broken"),
        _special_sample("SMP-DEG-RATIO", RATIO_TEXT, "degradation", "ratio_infeasible"),
    ]
    samples.extend(_generate_batch_sample(i, seed) for i in range(1, 25))
    return samples


def _generator_fingerprint() -> str:
    return hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode("utf-8")).hexdigest()[:16]


def build_descriptions_payload(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    samples = build_all_samples(seed)
    return {
        "schema": "luthier-descriptions/v1",
        "seed": seed,
        "generator": "luthier_geom.fixtures",
        "generator_sha256": _generator_fingerprint(),
        "count": len(samples),
        "samples": samples,
    }


def render_descriptions_bytes(seed: int = DEFAULT_SEED) -> bytes:
    payload = build_descriptions_payload(seed)
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_fixtures(data_dir: str | Path = DATA_DIR, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    desc_path = data_dir / "descriptions.json"
    desc_path.write_bytes(render_descriptions_bytes(seed))
    morph = {"schema": "luthier-morphology-annotations/v1", "seed": seed,
             "annotations": MORPH_LABELS}
    morph_path = data_dir / "morphology_annotations.json"
    morph_path.write_text(json.dumps(morph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"descriptions": desc_path, "morphology": morph_path}


def load_descriptions(path: str | Path | None = None) -> dict[str, Any]:
    return json.loads(Path(path or (DATA_DIR / "descriptions.json")).read_text(encoding="utf-8"))


def get_sample(payload: dict[str, Any], sample_id: str) -> dict[str, Any]:
    for sample in payload["samples"]:
        if sample["id"] == sample_id:
            return sample
    raise KeyError(sample_id)
