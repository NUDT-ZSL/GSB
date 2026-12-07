"""Structured constraint list plus conflict detection and dual-policy resolution."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .textparse import Lexicon, parse_text


PARAMS_PATH = Path(__file__).resolve().parent.parent / "data" / "process_params.json"
NUMBERED_CATEGORIES = {"material", "grain", "part", "figure", "timbre", "numeric", "defect"}


def load_params(path: str | Path | None = None) -> dict[str, Any]:
    return json.loads(Path(path or PARAMS_PATH).read_text(encoding="utf-8"))


def scan_volume_tiers(text: str) -> list[dict[str, Any]]:
    out = []
    for m in re.finditer(r"(?:容积)?\s*取?\s*(大档|小档)", text):
        tier = "big" if m.group(1) == "大档" else "small"
        hint = [12.0, 13.2] if tier == "big" else [9.6, 10.8]
        out.append({
            "tier": tier,
            "matched": m.group(0),
            "start_char": m.start(),
            "end_char": m.end(),
            "range_L": hint,
            "source": "luthier_note",
        })
    return out


@dataclass
class Constraint:
    cid: str
    rule_id: str
    matched: str
    start_char: int
    end_char: int
    line: int
    column: int
    category: str
    target_class: str
    region: str | None
    part: str | None
    weight: int
    source: str
    value: float | None = None
    range_hint: list[float] | None = None
    defect: str | None = None
    numeric_kind: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _line_col(text: str, pos: int) -> tuple[int, int]:
    before = text[:pos]
    return before.count("\n") + 1, pos - before.rfind("\n")


def build_constraints(text: str, params: dict[str, Any] | None = None,
                      lexicon: Lexicon | None = None) -> dict[str, Any]:
    """Parse text into structured constraints, unknown terms and volume-tier evidence."""
    params = params or load_params()
    parsed = parse_text(text, lexicon)
    constraints: list[Constraint] = []
    cindex = 0
    for hit in parsed["hits"]:
        if hit["category"] not in NUMBERED_CATEGORIES:
            continue
        cindex += 1
        line, column = _line_col(text, hit["start_char"])
        part = (hit.get("value_hint") or {}).get("target_part")
        if hit["rule_id"] == "KW-PART-TOP":
            part = "top"
        elif hit["rule_id"] == "KW-PART-BACK":
            part = "back"
        range_hint = None
        hint = hit.get("value_hint") or {}
        for key in ("top_thickness_mm", "back_thickness_mm", "volume_L"):
            if key in hint:
                range_hint = list(hint[key])
                break
        constraints.append(Constraint(
            cid=f"C{cindex:03d}",
            rule_id=hit["rule_id"],
            matched=hit["matched"],
            start_char=hit["start_char"],
            end_char=hit["end_char"],
            line=line,
            column=column,
            category=hit["category"],
            target_class=hit["maps_to"],
            region=hit.get("region"),
            part=part,
            weight=hit.get("weight", 1),
            source=hit.get("source", "luthier_note"),
            value=hit.get("value"),
            range_hint=range_hint,
            defect=hit.get("defect"),
            numeric_kind=hit.get("numeric_kind"),
        ))
    tiers = scan_volume_tiers(text)
    return {
        "text": text,
        "constraints": [c.to_dict() for c in constraints],
        "unknowns": parsed["unknowns"],
        "unknown_terms": parsed["unknown_terms"],
        "volume_tier_claims": tiers,
        "parse_rule_ids": parsed["rule_ids"],
    }


def _intervals_disjoint(a: list[float], b: list[float], tol: float = 1e-9) -> bool:
    return a[1] < b[0] - tol or b[1] < a[0] - tol


def _merge_intervals(intervals: list[list[float]]) -> list[float]:
    return [round(min(i[0] for i in intervals), 4), round(max(i[1] for i in intervals), 4)]


def _source_rank(source: str, params: dict[str, Any]) -> int:
    return params.get("source_tier_weight", {}).get(source, 1)


def detect_conflicts(bundle: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect volume interval clashes, thickness vs process limits and envelope infeasibility."""
    conflicts: list[dict[str, Any]] = []
    cs = bundle["constraints"]

    # 显式档位声明只作为冲突旁证与理由，不改变音色关键词推导出的优势区间。
    vol_claims = [c for c in cs if c["target_class"] == "volume" and c["range_hint"]]
    clusters: list[dict[str, Any]] = []
    for claim in sorted(vol_claims, key=lambda c: (c["range_hint"][0], c["start_char"])):
        for cluster in clusters:
            if not _intervals_disjoint(cluster["range"], claim["range_hint"]):
                cluster["claims"].append(claim)
                cluster["range"] = _merge_intervals([cluster["range"], claim["range_hint"]])
                break
        else:
            clusters.append({"range": list(claim["range_hint"]), "claims": [claim]})
    clusters = [cl for cl in clusters if cl["claims"]]
    if len(clusters) >= 2:
        def cluster_score(cl: dict[str, Any]) -> tuple[int, int, int]:
            best_src = max(_source_rank(c.get("source", "derived_default"), params) for c in cl["claims"])
            best_w = max(c.get("weight", 1) for c in cl["claims"])
            earliest = min(c["start_char"] for c in cl["claims"])
            return (best_src, best_w, -earliest)

        ranked = sorted(clusters, key=cluster_score, reverse=True)
        winner_cluster = ranked[0]
        loser_clusters = ranked[1:]
        winner_claims = [c for c in winner_cluster["claims"] if c.get("cid")]
        winner_claims_sorted = sorted(winner_claims, key=lambda c: (-c["weight"], c["start_char"]))
        winner_claim = winner_claims_sorted[0]["cid"] if winner_claims_sorted else None
        adopted_ids = [c["cid"] for c in sorted(winner_claims, key=lambda c: c["start_char"])]
        winner_rules = sorted({c["rule_id"] for c in winner_cluster["claims"]})
        retained_ids = [c["cid"] for cl in loser_clusters for c in cl["claims"] if c.get("cid")]
        retained_rules = sorted({c["rule_id"] for cl in loser_clusters for c in cl["claims"]})
        all_ranges = [cl["range"] for cl in clusters]
        vol_lo, vol_hi = params["body"]["volume_range_L"]
        conflict = {
            "conflict_id": f"CF-VOL-{len(conflicts) + 1:03d}",
            "type": "interval_disjoint",
            "severity": "hard" if any(not (vol_lo <= r[0] and r[1] <= vol_hi) for r in all_ranges) else "soft",
            "target_class": "volume",
            "region": None,
            "claims": [{
                "cid": c.get("cid"), "rule_id": c["rule_id"], "matched": c["matched"],
                "start_char": c["start_char"], "source": c["source"], "weight": c["weight"],
                "range_L": c["range_hint"],
            } for cl in clusters for c in cl["claims"]],
            "cluster_ranges_L": all_ranges,
            "safe": {
                "policy": "safe=按来源级/词权/出现顺序取优势区间；faithful=取最先出现区间",
                "adopted_policy": "safe",
                "adopted_constraint_ids": adopted_ids,
                "adopted_rule_ids": winner_rules,
                "adopted_range": winner_cluster["range"],
                "winner_claim": winner_claim,
                "retained_alternative_ids": retained_ids,
                "retained_rule_ids": retained_rules,
                "resolution_order": params["resolution_order"],
            },
            "faithful": {
                "policy": "faithful=保留最先出现的容积区间",
                "adopted_policy": "faithful",
                "adopted_range": clusters[0]["range"],
                "adopted_rule_ids": sorted({c["rule_id"] for c in clusters[0]["claims"]}),
                "adopted_constraint_ids": [c.get("cid") for c in clusters[0]["claims"] if c.get("cid")],
                "retained_alternative_ids": retained_ids,
            },
        }
        top_w = max(c.get("weight", 1) for c in winner_cluster["claims"])
        first_off = min(c["start_char"] for c in winner_cluster["claims"])
        conflict["rationale"] = (
            f"容积评语出现互不相交区间 {all_ranges} L；按消解顺序 "
            f"{' > '.join(params['resolution_order'])}：来源优先级中 {winner_rules[0]}（权重{top_w}、"
            f"原文偏移{first_off}）所在暖/大档簇胜出，safe 采用优势区间 "
            f"{winner_cluster['range']} L（winner_claim={winner_claim}）；落选约束 "
            f"{retained_ids or retained_rules} 原样保留为备选，不丢弃。faithful 策略取最先出现区间 "
            f"{clusters[0]['range']} L。"
        )
        conflicts.append(conflict)

    thick_limits = params["thickness_mm"]
    for c in cs:
        if c["target_class"] != "thickness":
            continue
        if c["rule_id"] in ("KW-PART-TOP", "KW-MAT-SPRUCE", "KW-MAT-CEDAR"):
            part = "top"
        elif c["rule_id"] in ("KW-PART-BACK", "KW-MAT-MAPLE", "KW-FLAME"):
            part = "back"
        else:
            part = c.get("part") or "top"
        region = c.get("region")
        if c["numeric_kind"] == "top_thickness_mm":
            region = region or "lower_bout"
        else:
            region = region or "waist"
        if c["numeric_kind"] == "top_thickness_mm" and c["value"] is not None:
            lo, hi = thick_limits["top"][region]
            if c["value"] < lo or c["value"] > hi:
                clipped = min(max(c["value"], lo), hi)
                conflicts.append({
                    "conflict_id": f"CF-THK-{len(conflicts) + 1:03d}",
                    "type": "thickness_below_process_min" if c["value"] < lo else "thickness_above_process_max",
                    "severity": "hard",
                    "target_class": "thickness",
                    "part": "top",
                    "region": region,
                    "constraint_ids": [c["cid"]],
                    "rule_ids": [c["rule_id"]],
                    "original_value_mm": c["value"],
                    "process_range_mm": [lo, hi],
                    "safe": {
                        "adopted_policy": "safe",
                        "adopted_value": round(clipped, 3),
                        "region": region,
                        "adopted_constraint_ids": [c["cid"]],
                        "adopted_rule_ids": [c["rule_id"]],
                        "resolution_order": params["resolution_order"],
                    },
                    "faithful": {
                        "adopted_policy": "faithful",
                        "adopted_value": c["value"],
                        "region": region,
                        "adopted_constraint_ids": [c["cid"]],
                        "adopted_rule_ids": [c["rule_id"]],
                    },
                    "rationale": (
                        f"显式数值来自制琴师笔记（{c['cid']}，偏移{c['start_char']}，原文“{c['matched']}”），"
                        f"但工艺参数表对 {region} 面板的可加工范围为 [{lo},{hi}]mm；按消解顺序工艺硬限优先，"
                        f"safe 方案裁剪采用 {clipped}mm，faithful 方案保留 {c['value']:.2f}mm "
                        f"并由厚度核验在该区域定位越界坐标。"
                    ),
                })

    nums = {c["numeric_kind"]: c for c in cs if c.get("numeric_kind")}
    body = params["body"]
    length_c = nums.get("body_length_mm")
    width_c = nums.get("body_width_mm")
    scale_c = nums.get("scale_length_mm")
    if length_c and length_c["value"] is not None:
        lo, hi = body["length_range_mm"]
        if length_c["value"] < lo or length_c["value"] > hi:
            clipped = min(max(length_c["value"], lo), hi)
            conflicts.append({
                "conflict_id": f"CF-ENV-{len(conflicts) + 1:03d}",
                "type": "envelope_length_out_of_range",
                "severity": "hard",
                "target_class": "outline",
                "region": None,
                "constraint_ids": [length_c["cid"]],
                "rule_ids": [length_c["rule_id"]],
                "original_value_mm": length_c["value"],
                "process_range_mm": [lo, hi],
                "safe": {"adopted_policy": "safe", "adopted_value": clipped,
                         "adopted_constraint_ids": [length_c["cid"]],
                         "adopted_rule_ids": [length_c["rule_id"]]},
                "faithful": {"adopted_policy": "faithful", "adopted_value": length_c["value"],
                             "adopted_constraint_ids": [length_c["cid"]],
                             "adopted_rule_ids": [length_c["rule_id"]]},
                "rationale": (
                    f"琴身长 {length_c['value']:.0f}mm 超出工艺表 {body['length_range_mm']}mm；"
                    f"safe 裁剪至 {clipped:.0f}mm，faithful 保留原值并由包络核验定位。"
                ),
            })
    if length_c and scale_c and length_c["value"] and scale_c["value"]:
        ratio = length_c["value"] / scale_c["value"]
        rlo, rhi = body["ratio_length_to_scale"]
        if ratio < rlo or ratio > rhi:
            involved = [c["cid"] for c in (length_c, width_c, scale_c) if c]
            involved_rules = [c["rule_id"] for c in (length_c, width_c, scale_c) if c]
            conflicts.append({
                "conflict_id": f"CF-RAT-{len(conflicts) + 1:03d}",
                "type": "envelope_ratio_infeasible",
                "severity": "hard",
                "target_class": "outline",
                "region": "waist",
                "constraint_ids": involved,
                "rule_ids": involved_rules,
                "ratio": round(ratio, 4),
                "ratio_band": [rlo, rhi],
                "safe": {"adopted_policy": "safe",
                         "adopted_ratio": round(min(max(ratio, rlo), rhi), 4),
                         "adopted_constraint_ids": [length_c["cid"], scale_c["cid"]]},
                "faithful": {"adopted_policy": "faithful", "adopted_ratio": round(ratio, 4),
                             "adopted_constraint_ids": [length_c["cid"], scale_c["cid"]]},
                "rationale": (
                    f"琴身长/有效弦长={length_c['value']:.0f}/{scale_c['value']:.0f}={ratio:.4f}，"
                    f"超出可行比例带 {body['ratio_length_to_scale']}；长宽与弦长无法同时成立，"
                    f"需在开料前调整其一，冲突条目保留全部三个数值来源。"
                ),
            })
    return conflicts


def resolve_bundle(bundle: dict[str, Any], params: dict[str, Any] | None = None,
                   policy: str = "safe") -> dict[str, Any]:
    """Produce the adopted geometry knobs for one policy without mutating constraints."""
    params = params or load_params()
    conflicts = detect_conflicts(bundle, params)
    adopted: dict[str, Any] = {
        "policy": policy,
        "volume_ranges_L": [],
        "thickness_overrides_mm": [],
        "length_mm": None,
        "width_mm": None,
        "scale_mm": None,
        "ratio": None,
        "defects": [],
    }
    for cf in conflicts:
        branch = cf.get(policy, cf.get("safe"))
        if cf["type"] == "interval_disjoint":
            adopted["volume_ranges_L"].append(branch["adopted_range"])
        elif cf["type"].startswith("thickness") and policy == "safe":
            # safe 策略把显式值裁剪到工艺限并作为区域目标；faithful 保留原值，
            # 由几何层的局部薄点缺陷与核验器定位越界，不做全区覆盖。
            adopted["thickness_overrides_mm"].append({
                "part": cf["part"], "region": cf["region"],
                "value_mm": branch["adopted_value"], "constraint_id": cf["constraint_ids"][0],
            })
        elif cf["type"] == "envelope_length_out_of_range":
            adopted["length_mm"] = branch["adopted_value"]
        elif cf["type"] == "envelope_ratio_infeasible":
            adopted["ratio"] = branch["adopted_ratio"]
    for c in bundle["constraints"]:
        if c["numeric_kind"] == "body_length_mm" and c["value"] is not None:
            adopted["length_mm"] = adopted["length_mm"] or c["value"]
        if c["numeric_kind"] == "body_width_mm" and c["value"] is not None:
            adopted["width_mm"] = c["value"]
        if c["numeric_kind"] == "scale_length_mm" and c["value"] is not None:
            adopted["scale_mm"] = c["value"]
        if c.get("defect"):
            adopted["defects"].append({
                "defect": c["defect"], "rule_id": c["rule_id"],
                "region": c.get("region") or "waist", "cid": c["cid"],
                "start_char": c["start_char"], "matched": c["matched"],
            })
    return {"policy": policy, "conflicts": conflicts, "adopted": adopted}


def analyze_text(text: str, params: dict[str, Any] | None = None,
                 lexicon: Lexicon | None = None) -> dict[str, Any]:
    """One-stop parse -> constraints -> conflicts -> dual-policy resolution."""
    params = params or load_params()
    bundle = build_constraints(text, params, lexicon)
    safe = resolve_bundle(bundle, params, "safe")
    faithful = resolve_bundle(bundle, params, "faithful")
    return {
        "text": text,
        "constraints": bundle["constraints"],
        "unknowns": bundle["unknowns"],
        "unknown_terms": bundle["unknown_terms"],
        "volume_tier_claims": bundle["volume_tier_claims"],
        "parse_rule_ids": bundle["parse_rule_ids"],
        "conflicts": safe["conflicts"],
        "resolution": {"safe": safe["adopted"], "faithful": faithful["adopted"],
                       "order": params["resolution_order"]},
    }
