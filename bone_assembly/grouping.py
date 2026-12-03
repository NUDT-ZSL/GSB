"""Assembly-group construction and low-confidence review routing.

Validated fracture edges define a graph; connected components become
assembly groups.  Part labels come from reference-template aggregation.
Fragments without sufficient evidence or with contradictory part signals are
routed to the review list and are never force-assigned to a confirmed group.
"""

from __future__ import annotations

from collections import defaultdict

from .errors import ReviewReason
from .matching import parse_pair_key
from .templates import assign_group_part, classify_assembled_group


class UnionFind:
    def __init__(self, items):
        self.parent = {x: x for x in items}
        self.size = {x: 1 for x in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != x:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.size[ra] < self.size[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.size[ra] += self.size[rb]


def _group_id(part_template_id: str | None, used: dict[str, int]) -> str:
    base = f"GRP-{str(part_template_id or 'UNASSIGNED').upper().replace('TPL_', '')}"
    if base not in used:
        used[base] = 1
        return base
    used[base] += 1
    return f"{base}-{used[base]}"


def build_groups(*, reps: dict[str, dict], annotations: dict[str, dict],
                 verifications: dict[str, dict], templates: list, cfg: dict) -> dict:
    """Build groups + review entries.

    ``verifications`` maps pair_key -> validation record (with
    ``pair_passed`` bool).  Only passed records create graph edges.
    """
    gcfg = cfg.get("grouping", {})
    ids = sorted(reps.keys())
    uf = UnionFind(ids)
    passed_edges = []
    failed_records = []

    for key, rec in sorted(verifications.items()):
        a, b = parse_pair_key(key)
        if a not in reps or b not in reps:
            continue
        if rec.get("pair_passed"):
            uf.union(a, b)
            passed_edges.append((key, a, b, rec))
        else:
            failed_records.append((key, a, b, rec))

    components: dict[str, list[str]] = defaultdict(list)
    for fid in ids:
        components[uf.find(fid)].append(fid)
    for root in components:
        components[root].sort()

    edge_by_pair = {key: (a, b, rec) for key, a, b, rec in passed_edges}
    edges_by_member: dict[str, list[dict]] = defaultdict(list)
    for key, a, b, rec in passed_edges:
        evidence = _edge_evidence(key, a, b, rec)
        edges_by_member[a].append(evidence)
        edges_by_member[b].append(evidence)

    groups = []
    reviews: dict[str, dict] = {}
    used_ids: dict[str, int] = {}

    def add_review(fid: str, reason: str, detail: str, extra: dict | None = None):
        entry = reviews.setdefault(fid, {
            "fragment_id": fid,
            "layer": reps[fid].get("layer"),
            "reasons": [],
            "details": [],
            "texture_usable": bool(reps[fid].get("texture", {}).get("usable")),
        })
        if reason not in entry["reasons"]:
            entry["reasons"].append(reason)
        entry["details"].append({"reason": reason, "detail": detail, **(extra or {})})

    # Stable ordering: components with edges first by smallest member id.
    comps = sorted(components.values(), key=lambda members: (len(members) < 2, members[0]))

    for members in comps:
        if len(members) >= 2:
            group = _build_assembly_group(
                members, reps, annotations, templates, gcfg,
                edges_by_member, edge_by_pair, add_review, used_ids, cfg,
            )
            groups.append(group)
        else:
            fid = members[0]
            rep = reps[fid]
            has_fracture = len(rep.get("edges", [])) > 0
            if not has_fracture:
                part_call = classify_assembled_group(
                    members=[fid], reps=reps, annotations=annotations,
                    edge_by_pair={}, templates=templates, cfg=cfg,
                )
            else:
                part_call = assign_group_part([rep], annotations, templates, gcfg)
            if not has_fracture and part_call["confident"]:
                gid = _group_id(part_call["part_template_id"], used_ids)
                groups.append({
                    "group_id": gid,
                    "status": "confirmed",
                    "part_template_id": part_call["part_template_id"],
                    "part_name": part_call["part_name"],
                    "part_name_zh": part_call["part_name_zh"],
                    "part_confidence": round(
                        float(min(1.0, part_call["margin"] / max(gcfg.get("template_margin_min", 0.08), 1e-6))),
                        4),
                    "part_margin": part_call["margin"],
                    "members": [fid],
                    "member_count": 1,
                    "pair_count": 0,
                    "evidence": [{
                        "type": "template_reference_only",
                        "fragment_id": fid,
                        "template_id": part_call["part_template_id"],
                        "distance": part_call["mean_distance"],
                        "margin": part_call["margin"],
                        "note": "完整无断裂边碎片，按骨骼部位参考模板归类",
                    }],
                    "template_scores": part_call["scores"],
                    "assembled": part_call.get("assembled"),
                    "member_template_rankings": {fid: part_call["per_fragment"][fid]},
                })
            else:
                top = part_call["scores"][0] if part_call["scores"] else None
                add_review(
                    fid,
                    ReviewReason.INSUFFICIENT_EVIDENCE,
                    "碎片存在断裂边但没有任何通过几何验证的拼接对"
                    if has_fracture else "无断裂边且模板匹配置信不足",
                    {
                        "top_template": top["template_id"] if top else None,
                        "top_part": top["part_name_zh"] if top else None,
                        "mean_distance": top["mean_distance"] if top else None,
                        "margin": part_call["margin"],
                        "template_confident": part_call["confident"],
                        "validated_degree": len(edges_by_member.get(fid, [])),
                    },
                )

    review_list = sorted(reviews.values(), key=lambda r: r["fragment_id"])
    group_map = {}
    for g in groups:
        for fid in g["members"]:
            group_map[fid] = g["group_id"]

    return {
        "groups": sorted(groups, key=lambda g: g["group_id"]),
        "reviews": review_list,
        "fragment_group": group_map,
        "passed_edge_count": len(passed_edges),
        "failed_pair_count": len(failed_records),
    }


def _edge_evidence(key: str, a: str, b: str, rec: dict) -> dict:
    best = rec.get("best") or {}
    return {
        "type": "fracture_geometry",
        "pair_key": key,
        "fragment_a": a,
        "fragment_b": b,
        "edge_a": best.get("edge_a_id"),
        "edge_b": best.get("edge_b_id"),
        "combinations_tried": rec.get("combinations"),
        "normal_angle_rmse_deg": best.get("normal_angle_rmse_deg"),
        "curvature_corr": best.get("curvature_corr"),
        "curvature_rmse_norm": best.get("curvature_rmse_norm"),
        "direction_continuity": best.get("direction_continuity"),
        "alignment_orientation": best.get("orientation"),
        "alignment_shift_fraction": best.get("shift_fraction"),
        "rotation_offset_deg": best.get("rotation_offset_deg"),
        "cost": best.get("cost"),
    }


def _build_assembly_group(members, reps, annotations, templates, gcfg,
                          edges_by_member, edge_by_pair, add_review, used_ids, cfg) -> dict:
    part_call = classify_assembled_group(
        members=members, reps=reps, annotations=annotations,
        edge_by_pair=edge_by_pair, templates=templates, cfg=cfg,
    )
    gid = _group_id(part_call["part_template_id"], used_ids)

    evidence = []
    for fid in members:
        evidence.extend(edges_by_member.get(fid, []))
    # Deduplicate edge evidence by pair_key (each edge appears for both ends).
    seen = set()
    unique_evidence = []
    for ev in evidence:
        if ev["pair_key"] in seen:
            continue
        seen.add(ev["pair_key"])
        unique_evidence.append(ev)
    unique_evidence.sort(key=lambda e: e["pair_key"])

    status = "confirmed"
    review_reasons = []

    if not part_call["confident"]:
        status = "needs_review"
        review_reasons.append(ReviewReason.TEMPLATE_AMBIGUOUS)
        for fid in members:
            add_review(
                fid, ReviewReason.TEMPLATE_AMBIGUOUS,
                f"拼接组 {gid} 部位模板归属置信不足 "
                f"(best={part_call['part_template_id']}, "
                f"dist={part_call['mean_distance']}, margin={part_call['margin']:.3f})",
                {"group_id": gid, "part_call": {
                    "template_id": part_call["part_template_id"],
                    "mean_distance": part_call["mean_distance"],
                    "margin": part_call["margin"],
                }},
            )

    for disagree in part_call["disagreeing_members"]:
        status = "needs_review"
        review_reasons.append(ReviewReason.GROUP_CONFLICT)
        add_review(
            disagree["fragment_id"], ReviewReason.GROUP_CONFLICT,
            f"碎片个人最佳模板 {disagree['personal_best']} 与组判定 "
            f"{part_call['part_template_id']} 冲突",
            {"group_id": gid, "conflict": disagree},
        )

    # Pair-level cross-part contradiction: geometry passes but both endpoints
    # confidently match different part templates.
    personal_best = {}
    for fid, ranking in part_call["per_fragment"].items():
        top = ranking[0]
        personal_best[fid] = top
    for key, (a, b, rec) in edge_by_pair.items():
        ta = personal_best.get(a)
        tb = personal_best.get(b)
        if not ta or not tb:
            continue
        if ta["template_id"] != tb["template_id"] and \
                ta.get("margin_to_second", 0) >= float(gcfg.get("part_pair_margin", 0.10)) and \
                tb.get("margin_to_second", 0) >= float(gcfg.get("part_pair_margin", 0.10)):
            status = "needs_review"
            review_reasons.append(ReviewReason.CROSS_PART_CONFLICT)
            for fid, top in ((a, ta), (b, tb)):
                add_review(
                    fid, ReviewReason.CROSS_PART_CONFLICT,
                    f"通过几何验证的配对 {key} 两端分别强匹配不同部位模板 "
                    f"({a}->{ta['template_id']}, {b}->{tb['template_id']})",
                    {"group_id": gid, "pair_key": key,
                     "fragment_template": top["template_id"]},
                )

    confidence = float(min(1.0, max(0.0, part_call["margin"] / 0.20)))
    return {
        "group_id": gid,
        "status": status,
        "part_template_id": part_call["part_template_id"],
        "part_name": part_call["part_name"],
        "part_name_zh": part_call["part_name_zh"],
        "part_confidence": round(confidence, 4),
        "part_margin": part_call["margin"],
        "part_mean_distance": part_call["mean_distance"],
        "members": members,
        "member_count": len(members),
        "pair_count": len(unique_evidence),
        "evidence": unique_evidence,
        "template_scores": part_call["scores"],
        "member_template_rankings": part_call["per_fragment"],
        "review_reasons": sorted(set(review_reasons)),
        "assembled": part_call.get("assembled"),
    }
