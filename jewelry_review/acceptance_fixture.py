"""用 tests/fixtures 下人工构造的类别矛盾/部分重叠候选组驱动同一套引擎，
验证拒绝证据回溯与同组择优配对的关键验收场景。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .adjudicate import adjudicate
from .config import ensure_dir, resolve_path
from .io_utils import write_json
from .pairing import build_preference_pairs
from .rules import evaluate_rules
from .stats import build_review_checklist


def default_fixture_path(cfg: Dict[str, Any]) -> Path:
    return Path(cfg["_repo_root"]) / "tests" / "fixtures" / "contradiction_groups.json"


def load_fixture(path: str | Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def fixture_to_runtime(
    fixture: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    groups: List[Dict[str, Any]] = []
    for group in fixture["groups"]:
        member_ids = []
        categories = []
        for member in group["members"]:
            candidate = {
                "candidate_id": member["candidate_id"],
                "image_id": fixture["image_id"],
                "group_id": group["group_id"],
                "source_profile": member["source_profile"],
                "detector_stage": "handcrafted_fixture",
                "category": member["category"],
                "bbox_xyxy": [int(v) for v in member["bbox_xyxy"]],
                "confidence": float(member["confidence"]),
                "cluster_evidence": member.get("cluster_evidence", {}),
            }
            candidates.append(candidate)
            member_ids.append(candidate["candidate_id"])
            categories.append(candidate["category"])
        groups.append({
            "group_id": group["group_id"],
            "image_id": fixture["image_id"],
            "group_index_in_image": 0,
            "member_count": len(member_ids),
            "member_candidate_ids": member_ids,
            "member_categories": categories,
            "category_set": sorted(set(categories)),
            "has_category_contradiction": len(set(categories)) > 1,
            "max_pair_iou": 0.0,
            "pair_marks": [],
            "review_pair_iou_threshold": 0.45,
            "has_overlap_flag": False,
            "note": group.get("note", ""),
        })
    inputs = [{
        "image_id": fixture["image_id"],
        "scenario": "handcrafted_contradiction_fixture",
        "reference": {"boxes": fixture["references"]},
    }]
    references_by_image = {fixture["image_id"]: {"boxes": fixture["references"]}}
    return candidates, groups, inputs, references_by_image  # type: ignore[return-value]


def evaluate_fixture_expectations(
    fixture: Dict[str, Any],
    candidates: List[Dict[str, Any]],
    adjudications: List[Dict[str, Any]],
    pairing_result: Dict[str, Any],
    checklist: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    adj = {a["candidate_id"]: a for a in adjudications}
    pairs = pairing_result["pairs"]
    unpaired = {u["group_id"]: u for u in pairing_result["unpaired_groups"]}
    checks: List[Dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(ok), "detail": detail})

    c02 = adj["FIX-C02"]
    record(
        "矛盾候选 FIX-C02 因类别不符被拒绝且证据指向 FIX-REF-CHIP-01",
        c02["decision"] == "reject" and c02["primary_reason_code"] == "REJ_CATEGORY_MISMATCH"
        and c02["rejection_reasons"][0]["evidence"].get("matched_ref_box_id") == "FIX-REF-CHIP-01",
        f"decision={c02['decision']}, primary={c02['primary_reason_code']}, evidence={c02['rejection_reasons'][0]['evidence']}",
    )
    c04 = adj["FIX-C04"]
    record(
        "低置信度候选 FIX-C04 以 R-CONF-01 拒绝并记录数值与下限",
        c04["decision"] == "reject" and c04["primary_reason_code"] == "REJ_LOW_CONFIDENCE"
        and abs(c04["rejection_reasons"][0]["evidence"]["confidence_value"] - 0.47) < 1e-9
        and c04["rejection_reasons"][0]["evidence"]["required_min_confidence"] == 0.55,
        f"decision={c04['decision']}, reasons={[r['reason_code'] for r in c04['rejection_reasons']]}",
    )
    c01 = adj["FIX-C01"]
    c03 = adj["FIX-C03"]
    record("强崩边 FIX-C01 与偏移崩边 FIX-C03 均接受",
           c01["decision"] == "accept" and c03["decision"] == "accept",
           f"C01={c01['decision']}, C03={c03['decision']}")
    grp01_pairs = [p for p in pairs if p["group_id"] == "FIX-GRP-01"]
    record(
        "FIX-GRP-01 在两个接受候选间构建且仅构建 1 个偏好对，选中 FIX-C01 落选 FIX-C03",
        len(grp01_pairs) == 1 and grp01_pairs[0]["chosen_candidate_id"] == "FIX-C01"
        and grp01_pairs[0]["loser_candidate_id"] == "FIX-C03"
        and 0.2 <= grp01_pairs[0]["basis"]["pair_box_iou"] <= 0.4,
        f"pairs={[(p['pair_id'], p['chosen_candidate_id'], p['loser_candidate_id'], p['basis']['pair_box_iou']) for p in grp01_pairs]}",
    )
    grp04_pairs = [p for p in pairs if p["group_id"] == "FIX-GRP-04"]
    record(
        "FIX-GRP-04 跨类别（表面瑕疵 vs 划痕）接受候选形成分歧偏好对，选中证据更强的 FIX-C09",
        len(grp04_pairs) == 1 and grp04_pairs[0]["pair_type"] == "cross_category_divergence"
        and grp04_pairs[0]["chosen_candidate_id"] == "FIX-C09"
        and grp04_pairs[0]["basis"]["category_divergence"] is True,
        f"pairs={[(p['pair_id'], p['chosen_candidate_id'], p['loser_candidate_id'], p['pair_type']) for p in grp04_pairs]}",
    )
    u02 = unpaired.get("FIX-GRP-02")
    record("FIX-GRP-02 仅一个接受候选，输出 ONLY_ONE_ACCEPTED 不可配对标记",
           u02 is not None and u02["reason_code"] == "ONLY_ONE_ACCEPTED" and u02["accepted_candidate_id"] == "FIX-C05",
           f"unpaired={u02}")
    u03 = unpaired.get("FIX-GRP-03")
    c07 = adj["FIX-C07"]
    c08 = adj["FIX-C08"]
    record(
        "FIX-GRP-03 近重复高重叠候选双双触发 R-IOU-01 并输出 NO_ACCEPTED",
        u03 is not None and u03["reason_code"] == "NO_ACCEPTED_CANDIDATE"
        and c07["primary_reason_code"] == "REJ_BOX_OVERLAP_EXCEEDED"
        and c08["primary_reason_code"] == "REJ_BOX_OVERLAP_EXCEEDED",
        f"C07={c07['primary_reason_code']}, C08={c08['primary_reason_code']}, unpaired={u03 and u03['reason_code']}",
    )
    review_ids = {item["group_id"] for item in checklist}
    record("人工复检清单覆盖全部 4 个构造组（类别矛盾/重叠触发）",
           {"FIX-GRP-01", "FIX-GRP-03", "FIX-GRP-04"} <= review_ids
           and "FIX-GRP-02" not in review_ids,
           f"checklist_groups={sorted(review_ids)}（GRP-02 仅低置信拒绝、无矛盾/重叠，不应入清单）")
    cross_group = [p["pair_id"] for p in pairs if not p["pair_id"].startswith("PAIR-FIX-GRP")]
    record("所有偏好对均在夹具组内，无跨组配对", len(cross_group) == 0, f"cross_group_pairs={cross_group}")
    return checks


def run_fixture_demo(cfg: Dict[str, Any], fixture_path: str | Path | None = None, write_output: bool = True) -> Dict[str, Any]:
    path = Path(fixture_path) if fixture_path else default_fixture_path(cfg)
    fixture = load_fixture(path)
    candidates, groups, inputs, refs_by_image = fixture_to_runtime(fixture)
    rule_result = evaluate_rules(candidates, groups, refs_by_image, cfg)
    adjudications = adjudicate(candidates, rule_result, cfg)
    pairing_result = build_preference_pairs(candidates, adjudications, groups, cfg, rule_result["checks_by_candidate"])
    checklist = build_review_checklist(cfg, groups, adjudications, inputs)
    checks = evaluate_fixture_expectations(fixture, candidates, adjudications, pairing_result, checklist)
    result = {
        "fixture_id": fixture["fixture_id"],
        "fixture_path": str(path),
        "all_checks_passed": all(c["passed"] for c in checks),
        "checks": checks,
        "adjudications": adjudications,
        "rule_matrix": rule_result["matrix"],
        "preference_pairs": pairing_result["pairs"],
        "unpaired_groups": pairing_result["unpaired_groups"],
        "review_checklist": checklist,
    }
    if write_output:
        out_dir = ensure_dir(resolve_path(cfg, "output_dir") / "acceptance_fixture")
        write_json(out_dir / "contradiction_pairing_result.json", result)
    return result
