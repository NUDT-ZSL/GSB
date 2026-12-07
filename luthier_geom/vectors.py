"""统一条件向量：把结构化约束编码为固定 41 维浮点向量。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import VECTOR_DIM


RULE_ORDER = [
    "KW-MAT-SPRUCE", "KW-MAT-CEDAR", "KW-MAT-MAPLE",
    "KW-GRAIN-STRAIGHT", "KW-GRAIN-SLANT",
    "KW-PART-TOP", "KW-PART-BACK", "KW-FLAME",
    "KW-TIMBRE-RICH", "KW-TIMBRE-WARM", "KW-TIMBRE-TIGHT-BASS",
    "KW-TIMBRE-MIDTIGHT", "KW-TIMBRE-BRIGHT", "KW-TIMBRE-OPEN",
    "KW-DEFECT-FOLD", "KW-DEFECT-GAP",
    "NUM-TOP-THICK", "NUM-BODY-LENGTH", "NUM-BODY-WIDTH", "NUM-SCALE-LENGTH",
    "REG-LOWER", "REG-WAIST", "REG-UPPER",
]

NUMERIC_SLOTS = [
    "num_top_thick_mm", "body_length_mm", "body_width_mm", "scale_length_mm",
    "vol_target_L", "vol_span_L", "top_thick_target_mm", "back_thick_target_mm",
    "outline_scale_factor", "warmth", "tightness",
    "has_fold", "has_gap", "n_conflicts", "n_unknowns",
    "policy_code", "seed_fraction", "sample_hash_fraction",
]

VECTOR_LAYOUT = [f"rule::{rid}" for rid in RULE_ORDER] + [f"num::{name}" for name in NUMERIC_SLOTS]
assert len(VECTOR_LAYOUT) == VECTOR_DIM, len(VECTOR_LAYOUT)


def vector_hash(vector: list[float]) -> str:
    payload = json.dumps(vector, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


def sample_hash8(sample_id: str) -> str:
    return hashlib.sha256(sample_id.encode("utf-8")).hexdigest()[:8]


def encode_vector(analysis: dict[str, Any], sample_id: str, seed: int, policy: str,
                   params: dict[str, Any]) -> list[float]:
    """Encode the analyzed constraints + resolution into the 41-dim condition vector."""
    hits_rule_ids = set(analysis.get("parse_rule_ids", []))
    # parse_rule_ids comes from raw parse; analysis keeps constraints only; rebuild from constraints too.
    for c in analysis.get("constraints", []):
        hits_rule_ids.add(c["rule_id"])
    vector: list[float] = [1.0 if rid in hits_rule_ids else 0.0 for rid in RULE_ORDER]

    safe = analysis["resolution"]["safe"]
    faithful = analysis["resolution"]["faithful"]
    adopted = safe if policy == "safe" else faithful

    def constraint_value(kind: str) -> float:
        for c in analysis["constraints"]:
            if c.get("numeric_kind") == kind and c.get("value") is not None:
                return float(c["value"])
        return 0.0

    top_thick_explicit = constraint_value("top_thickness_mm")
    length = adopted.get("length_mm") or constraint_value("body_length_mm") or params["body"]["default_length_mm"]
    width = adopted.get("width_mm") or constraint_value("body_width_mm") or 360.0
    scale = adopted.get("scale_mm") or constraint_value("scale_length_mm") or params["body"]["default_scale_length_mm"]

    vol_ranges = adopted.get("volume_ranges_L") or []
    if vol_ranges:
        lo = min(r[0] for r in vol_ranges)
        hi = max(r[1] for r in vol_ranges)
        vol_target = (lo + hi) / 2.0
        vol_span = hi - lo
    else:
        vol_target = float(params["body"]["default_volume_L"])
        vol_span = 0.0

    # 厚度目标：显式覆盖优先，否则取工艺表区域中值（按出现的区域聚合）。
    top_targets = []
    back_targets = []
    for ov in adopted.get("thickness_overrides_mm", []):
        if ov["part"] == "top":
            top_targets.append(float(ov["value_mm"]))
        else:
            back_targets.append(float(ov["value_mm"]))
    if not top_targets:
        for region, (lo, hi) in params["thickness_mm"]["top"].items():
            top_targets.append((lo + hi) / 2.0)
            break
    if not back_targets:
        for region, (lo, hi) in params["thickness_mm"]["back"].items():
            back_targets.append((lo + hi) / 2.0)
            break
    top_thick_target = sum(top_targets) / len(top_targets)
    back_thick_target = sum(back_targets) / len(back_targets)

    outline_factor = 1.0
    warmth = 0.5
    tightness = 0.3
    for c in analysis["constraints"]:
        hint = c.get("range_hint")
        # 词权/音色倾向的量化（来自词典 value_hint 的扩展字段在约束中未保留，这里按规则映射）。
    timbre_map = {
        "KW-TIMBRE-RICH": (0.9, 0.2), "KW-TIMBRE-WARM": (0.95, 0.15),
        "KW-TIMBRE-TIGHT-BASS": (0.35, 0.9), "KW-TIMBRE-MIDTIGHT": (0.4, 0.85),
        "KW-TIMBRE-BRIGHT": (0.25, 0.5), "KW-TIMBRE-OPEN": (0.7, 0.2),
    }
    ws = []
    ts = []
    for c in analysis["constraints"]:
        if c["rule_id"] in timbre_map:
            w, t = timbre_map[c["rule_id"]]
            ws.append(w * c["weight"])
            ts.append(t * c["weight"])
    if ws:
        warmth = round(sum(ws) / sum(c["weight"] for c in analysis["constraints"]
                                     if c["rule_id"] in timbre_map), 4)
        tightness = round(sum(ts) / sum(c["weight"] for c in analysis["constraints"]
                                        if c["rule_id"] in timbre_map), 4)
    for c in analysis["constraints"]:
        if c["rule_id"] == "KW-GRAIN-SLANT":
            outline_factor = 0.96
        if c["rule_id"] == "KW-MAT-MAPLE":
            outline_factor = max(outline_factor, 1.02)

    defect_kinds = {d["defect"] for d in adopted.get("defects", [])}
    has_fold = 1.0 if "self_intersection" in defect_kinds else 0.0
    has_gap = 1.0 if "contour_broken" in defect_kinds else 0.0
    n_conflicts = float(len(analysis.get("conflicts", [])))
    n_unknowns = float(len(analysis.get("unknowns", [])))
    policy_code = 1.0 if policy == "safe" else 0.0
    seed_fraction = (seed % 997) / 997.0
    sample_hash_fraction = int(sample_hash8(sample_id), 16) / 0xFFFFFFFF

    numeric = [
        top_thick_explicit, float(length), float(width), float(scale),
        round(vol_target, 4), round(vol_span, 4),
        round(top_thick_target, 4), round(back_thick_target, 4),
        round(outline_factor, 4), round(warmth, 4), round(tightness, 4),
        has_fold, has_gap, n_conflicts, n_unknowns,
        policy_code, round(seed_fraction, 6), round(sample_hash_fraction, 8),
    ]
    vector.extend(float(x) for x in numeric)
    assert len(vector) == VECTOR_DIM
    return vector


def vector_component_names() -> list[str]:
    return list(VECTOR_LAYOUT)
