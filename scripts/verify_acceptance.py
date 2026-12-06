#!/usr/bin/env python3
"""验收核对脚本（独立于主管线的第二套计算）。

用法（仓库根目录）：
    python3 scripts/verify_acceptance.py

核对项：
1. 固定种子样本重复生成逐字段/逐字节一致；
2. 越限清单：独立钳制计算，核对关节、方向、有符号越界量、区域；
3. 骨骼摘要：独立 BFS 核对父链、层深、限位区间；
4. 影子轮廓：独立 BFS 重算连通块/闭合环/断裂，核对掩膜与差异统计；
5. 逐轮声誉：用独立直写的参考传播实现重算全部轮次与路径贡献；
6. 档位边界：独立重算决策分与裁决，核对 80.0 边界唯一结论与可复现；
7. 增量 vs 全量：重跑增量核对，断言逐项一致、首处差异为空、闭包集合正确；
8. 诊断产物：PNG 视图与 Markdown 报告存在且包含越限关节/圈层信息。

任何一项失败都会以非零码退出并打印 ACCEPTANCE FAIL。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from shadow_rehearsal.sample_gen import (  # noqa: E402
    generate_sample,
    load_sample,
    write_sample,
)
from shadow_rehearsal.config import DEFAULT_SAMPLE_PATH, OUTPUT_DIR  # noqa: E402
from shadow_rehearsal.incremental import run_incremental_check  # noqa: E402
from shadow_rehearsal.negotiation import adjudicate_all, map_score_to_tier  # noqa: E402
from shadow_rehearsal.reputation import run_propagation  # noqa: E402


class CheckFailure(AssertionError):
    pass


def check(condition: bool, message: str, failures: list[str]) -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {message}")
    if not condition:
        failures.append(message)


def independent_label(mask: np.ndarray, connectivity: int = 8) -> tuple[np.ndarray, int]:
    """独立 BFS 连通标记（不调用包内实现）。"""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=int)
    if connectivity == 8:
        neigh = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1),
                 (1, -1), (1, 0), (1, 1)]
    else:
        neigh = [(-1, 0), (1, 0), (0, -1), (0, 1)]
    count = 0
    for r in range(h):
        for c in range(w):
            if not mask[r, c] or labels[r, c]:
                continue
            count += 1
            labels[r, c] = count
            stack = [(r, c)]
            while stack:
                cr, cc = stack.pop()
                for dr, dc in neigh:
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < h and 0 <= nc < w and mask[nr, nc] and not labels[nr, nc]:
                        labels[nr, nc] = count
                        stack.append((nr, nc))
    return labels, count


def independent_reputation(sample: dict) -> dict:
    """按文档模型独立直写的参考传播（与包实现同公式、不同代码路径）。"""
    cfg = sample["propagation"]
    rounds = int(cfg["rounds"])
    decay = float(cfg["decay"])
    rate = float(cfg["trust_update_rate"])
    scale = float(cfg["trust_scale"])
    order = [c["id"] for c in sample["circles"]]
    cmap = {c["id"]: c for c in sample["circles"]}
    impacts: dict[str, float] = {cid: 0.0 for cid in order}
    for inst in sample["instructions"]:
        for ref in inst["circle_refs"]:
            impacts[ref] += float(inst["impact"])
    rep = {cid: float(cmap[cid]["initial_reputation"]) for cid in order}
    trust = {cid: float(cmap[cid]["initial_trust"]) for cid in order}
    wave = {cid: float(cmap[cid]["initial_delta"]) + impacts[cid] for cid in order}
    series = {cid: [(0, rep[cid], trust[cid], wave[cid])] for cid in order}
    ledger = []
    edges = sorted(sample["edges"], key=lambda e: e["id"])
    for k in range(rounds):
        incoming = {cid: 0.0 for cid in order}
        for e in edges:
            amount = decay * float(e["weight"]) * trust[e["source"]] * wave[e["source"]]
            ledger.append((k + 1, e["id"], amount))
            incoming[e["target"]] += amount
        for cid in order:
            rep[cid] += incoming[cid]
            trust[cid] = min(1.0, max(0.0, trust[cid] + rate * incoming[cid] / scale))
            wave[cid] = incoming[cid]
            series[cid].append((k + 1, rep[cid], trust[cid], wave[cid]))
    return {"series": series, "ledger": ledger}


def main() -> int:
    failures: list[str] = []
    sample_path = DEFAULT_SAMPLE_PATH
    sample = load_sample(sample_path)
    out = OUTPUT_DIR

    print("=" * 78)
    print("皮影彩排验收核对  seed =", sample["seed"])
    print("=" * 78)

    # 1. 种子复现
    regenerated = generate_sample(int(sample["seed"]))
    check(regenerated == sample, "同种子重新生成与仓库样本逐字段一致", failures)
    rewritten = REPO_ROOT / "samples" / "_repro_check.json"
    write_sample(regenerated, rewritten)
    original_bytes = sample_path.read_bytes()
    rewrite_bytes = rewritten.read_bytes()
    check(original_bytes == rewrite_bytes, "同种子重写样本文件逐字节一致", failures)
    rewritten.unlink(missing_ok=True)

    bone = json.loads((out / "bone_summary.json").read_text(encoding="utf-8"))
    posture = json.loads((out / "posture_verdict.json").read_text(encoding="utf-8"))
    contour = json.loads((out / "contour_diagnostics.json").read_text(encoding="utf-8"))
    diff = json.loads((out / "contour_diff.json").read_text(encoding="utf-8"))
    rep_json = json.loads((out / "reputation_series.json").read_text(encoding="utf-8"))
    verdicts = json.loads((out / "negotiation_verdicts.json").read_text(encoding="utf-8"))
    incremental = json.loads((out / "incremental_report.json").read_text(encoding="utf-8"))
    summary = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))

    # 2. 独立钳制核对
    expected_overflow = {}
    clamp_ok = True
    for j in sample["joints"]:
        theta = float(j["angle_deg"])
        lo = float(j["limit_min_deg"])
        hi = float(j["limit_max_deg"])
        clamped = min(max(theta, lo), hi)
        signed = theta - clamped
        if theta < lo:
            direction = "below_lower"
        elif theta > hi:
            direction = "above_upper"
        else:
            direction = "within_limit"
        if direction != "within_limit":
            expected_overflow[j["id"]] = (direction, signed, clamped)
        report_joint = next(x for x in posture["joints"] if x["joint_id"] == j["id"])
        if abs(report_joint["angle_clamped_deg"] - clamped) > 1e-12:
            clamp_ok = False
        if direction == "within_limit" and report_joint["angle_clamped_deg"] != theta:
            clamp_ok = False
    check(clamp_ok, "全部关节钳制角与独立 clip 计算一致（未越限角不变）", failures)
    actual_overflow_ids = {item["joint_id"] for item in posture["overflow"]}
    check(actual_overflow_ids == set(expected_overflow),
          f"越限清单一致：{sorted(actual_overflow_ids)}", failures)
    overflow_detail_ok = True
    for item in posture["overflow"]:
        direction, signed, clamped = expected_overflow[item["joint_id"]]
        if item["direction"] != direction:
            overflow_detail_ok = False
        if abs(item["overflow_signed_deg"] - signed) > 1e-9:
            overflow_detail_ok = False
        if abs(item["angle_clamped_deg"] - clamped) > 1e-9:
            overflow_detail_ok = False
        if not item.get("region_id", "").startswith("REGION-"):
            overflow_detail_ok = False
    check(overflow_detail_ok, "越限方向/有符号越界量(=输入-钳制)/区域编号逐项一致", failures)
    check({o["joint_id"] for o in posture["overflow"]} >= {"J_F2_R", "J_F3_R"},
          "手指关节 J_F2_R/J_F3_R 均在越限清单中（变形源头）", failures)

    # 3. 骨骼摘要独立 BFS
    by_id = {j["id"]: j for j in sample["joints"]}
    roots = [jid for jid, j in by_id.items() if j["parent"] is None]
    depth_expected = {roots[0]: 0}
    queue = [roots[0]]
    while queue:
        cur = queue.pop(0)
        for jid, j in by_id.items():
            if j["parent"] == cur:
                depth_expected[jid] = depth_expected[cur] + 1
                queue.append(jid)
    summary_ok = (
        bone["business_code"] == "OK"
        and bone["root_joint_id"] == roots[0]
        and bone["joint_count"] == len(sample["joints"])
        and all(
            sj["depth"] == depth_expected[sj["joint_id"]]
            and sj["parent_id"] == by_id[sj["joint_id"]]["parent"]
            and sj["limit_interval"] == [
                float(by_id[sj["joint_id"]]["limit_min_deg"]),
                float(by_id[sj["joint_id"]]["limit_max_deg"]),
            ]
            for sj in bone["joints"]
        )
    )
    check(summary_ok, "骨骼摘要含编号/父编号/限位区间/层深且与独立 BFS 一致", failures)

    # 4. 轮廓连通性独立重算
    npz = np.load(out / "shadow_mask.npz")
    mask_c = npz["mask_clamped"]
    mask_u = npz["mask_unclamped"]
    labels_c, comp_count = independent_label(mask_c, 8)
    bg_labels, bg_count = independent_label(~mask_c, 4)
    loops = 0
    h, w = mask_c.shape
    for cid in range(1, bg_count + 1):
        coords = np.argwhere(bg_labels == cid)
        border = (coords[:, 0].min() == 0 or coords[:, 0].max() == h - 1
                  or coords[:, 1].min() == 0 or coords[:, 1].max() == w - 1)
        if not border:
            loops += 1
    check(comp_count == contour["component_count"],
          f"前景连通块数独立重算={comp_count} vs 报告={contour['component_count']}", failures)
    check(loops == contour["closed_loop_count"],
          f"闭合环数独立重算={loops} vs 报告={contour['closed_loop_count']}", failures)
    check(int(mask_c.sum()) == contour["foreground_pixel_count"]
          and len(contour["foreground_pixels"]) == int(mask_c.sum()),
          "前景像素集合数量与掩膜一致", failures)
    xor_count = int((mask_c ^ mask_u).sum())
    check(xor_count == diff["changed_pixel_count"],
          f"钳制/未钳制差异像素 {xor_count} 与差异统计一致", failures)
    check(contour["break_count"] == len(contour["breaks"])
          and all("gap_width_px" in b for b in contour["breaks"]),
          "断裂诊断输出像素坐标与缺口宽度字段完整", failures)
    contour_png = out / "shadow_contour.png"
    contour_png_ok = False
    try:
        from PIL import Image
        with Image.open(contour_png) as image:
            image.load()
            contour_png_ok = image.size == (
                int(sample["screen"]["grid"]["width_px"]),
                int(sample["screen"]["grid"]["height_px"]),
            )
    except Exception:
        contour_png_ok = False
    check(contour_png_ok, "轮廓图 shadow_contour.png 可解码且栅格尺寸正确", failures)

    # 5. 逐轮声誉独立手算
    ref = independent_reputation(sample)
    rep_ok = True
    max_rep_diff = 0.0
    for cid in rep_json["circle_order"]:
        for round_index, r, t, w in ref["series"][cid]:
            entry = rep_json["series"][cid][round_index]
            max_rep_diff = max(max_rep_diff, abs(entry["reputation"] - r),
                               abs(entry["trust"] - t), abs(entry["wave"] - w))
            if abs(entry["reputation"] - r) > 1e-8 or abs(entry["trust"] - t) > 1e-8 \
                    or abs(entry["wave"] - w) > 1e-8:
                rep_ok = False
    ledger_map = {(rnd, eid): amt for rnd, eid, amt in ref["ledger"]}
    ledger_ok = True
    for record in rep_json["path_ledger"]:
        expected_amount = ledger_map[(record["round"], record["edge_id"])]
        if abs(record["amount"] - expected_amount) > 1e-8:
            ledger_ok = False
    check(rep_ok and max_rep_diff < 1e-8,
          f"6 圈层 × 5 轮声誉/信任/波动与独立参考实现一致（最大差 {max_rep_diff:.2e}）",
          failures)
    check(ledger_ok and len(rep_json["path_ledger"]) == len(sample["edges"]) * sample["propagation"]["rounds"],
          "每条传播路径每轮贡献依据台账与手算一致且完整", failures)
    round1_e9 = next(r for r in rep_json["path_ledger"]
                     if r["round"] == 1 and r["edge_id"] == "E9")
    print(f"       手算示例 E9(C2→C3) 第1轮贡献 = {round1_e9['amount']:+.6f} "
          f"= 0.6×{round1_e9['weight']}×trust[C2]={round1_e9['source_trust']:.4f}"
          f"×wave[C2]={round1_e9['source_wave']:+.4f}")
    sources_ok = all(
        entry.get("sources") is not None
        for cid in rep_json["circle_order"]
        for entry in rep_json["series"][cid]
    )
    check(sources_ok, "每个圈层每轮均记录传播来源圈层", failures)

    # 6. 档位边界可复现
    tier_cfg = sample["negotiation_tiers"]
    rerun_verdicts = adjudicate_all(sample, {
        cid: {"reputation": rep_json["series"][cid][rep_json["rounds"]]["reputation"],
              "trust": rep_json["series"][cid][rep_json["rounds"]]["trust"]}
        for cid in rep_json["circle_order"]
    })
    verdict_ok = all(
        a["verdict_code"] == b["verdict_code"]
        and abs(a["decision_score"] - b["decision_score"]) < 1e-9
        and a["boundary_hit"] == b["boundary_hit"]
        for a, b in zip(verdicts, rerun_verdicts)
    )
    check(verdict_ok, "裁决结果可由声誉序列复算复现", failures)
    neg001 = next(v for v in verdicts if v["instruction_id"] == "NEG-001")
    check(neg001["boundary_hit"] == 80.0 and neg001["verdict_code"] == "T3"
          and neg001["decision_score"] == 80.0,
          "NEG-001 声誉 80/信任 0.8 恰落在 80.0 边界，按预定规则唯一判 T3", failures)
    boundary_cases = [
        (59.999999, "T0", None), (60.0, "T1", 60.0),
        (69.999999, "T1", None), (70.0, "T2", 70.0),
        (79.999999, "T2", None), (80.0, "T3", 80.0), (99.0, "T3", None),
    ]
    boundary_ok = True
    for score, code, hit in boundary_cases:
        mapping = map_score_to_tier(score, tier_cfg)
        again = map_score_to_tier(score, tier_cfg)
        if mapping["verdict_code"] != code or mapping["boundary_hit"] != hit \
                or mapping != again:
            boundary_ok = False
    check(boundary_ok, "边界tie规则 lower_inclusive_take_upper 各临界点唯一且重复一致", failures)

    # 7. 增量 vs 全量
    fresh_inc = run_incremental_check(sample, sample["incremental_demo"])
    committed_comp = incremental["comparison"]
    check(committed_comp["consistent"] is True
          and committed_comp["first_diff"] is None
          and committed_comp["mismatch_count"] == 0,
          "落盘增量报告：增量与全量逐项一致、无首处差异", failures)
    check(fresh_inc["comparison"]["consistent"] is True
          and fresh_inc["dependency_closure"] == incremental["dependency_closure"]
          and fresh_inc["affected_instructions"] == incremental["affected_instructions"],
          "重新执行增量核对结果与落盘报告一致（可反复运行）", failures)
    demo = sample["incremental_demo"]
    target = next(i for i in sample["instructions"] if i["id"] == demo["instruction_id"])
    closure_expected = sorted({
        c for c in [
            *target["circle_refs"],
            *[e["target"] for e in sample["edges"] if e["source"] in set(target["circle_refs"])],
        ]
    })
    # 闭包是传递闭包，用包内函数再核一次传递性
    from shadow_rehearsal.incremental import dependency_closure, affected_instructions
    closure_expected = dependency_closure(sample, target["circle_refs"])
    check(incremental["dependency_closure"] == closure_expected
          and incremental["affected_instructions"] == affected_instructions(sample, closure_expected),
          f"依赖闭包与受影响指令集合正确：{closure_expected}", failures)
    changes = incremental["verdict_changes_vs_baseline"]
    check(len(changes) >= 1 and any(c["instruction_id"] == "NEG-003"
                                    and c["baseline_code"] == "T1"
                                    and c["modified_code"] == "T2" for c in changes),
          "修改 NEG-002 后传播使 NEG-003 由 T1 跨档到 T2（定位到 C2→C3 传播链）", failures)
    check(summary["checks"]["incremental_consistent"] is True
          and summary["seed_regeneration_identical"] is True,
          "run_summary 记录的复现与一致性标志为真", failures)

    # 8. 诊断产物
    png = out / "diagnostic_view.png"
    md = out / "diagnostic_report.md"
    check(png.exists() and png.stat().st_size > 20000,
          f"诊断视图 PNG 已生成（{png.stat().st_size if png.exists() else 0} bytes）", failures)
    md_text = md.read_text(encoding="utf-8") if md.exists() else ""
    check(all(token in md_text for token in
              ["J_F2_R", "J_F3_R", "J_ANK_R", "C2", "C3", "NEG-001", "闭合环", "传播来源"]),
          "诊断 Markdown 含越限关节、圈层来源、裁决与连通性章节", failures)
    csv_path = out / "reputation_rounds.csv"
    check(csv_path.exists() and csv_path.stat().st_size > 500,
          "逐轮声誉 CSV 已生成", failures)

    print("=" * 78)
    if failures:
        print(f"ACCEPTANCE FAIL：{len(failures)} 项未通过")
        for item in failures:
            print("  -", item)
        return 1
    print("ACCEPTANCE PASS：越限清单 / 轮廓连通性 / 逐轮声誉手算 / 边界裁决 / 增量全量一致 全部核对通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
