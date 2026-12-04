#!/usr/bin/env python3
"""验收检查脚本（仅依赖标准库 + NumPy，可直接 `python3 tests/run_checks.py`）。

覆盖任务验收三条主线：
1. 合成样本内嵌真值与候选接受率/拒绝理由核对；
2. 人工构造的类别矛盾与框位部分重叠候选组的择优配对；
3. 固定种子重跑的候选标识/裁决/理由编号/配对关系一致性。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from jewelry_review.acceptance_fixture import run_fixture_demo  # noqa: E402
from jewelry_review.config import load_config  # noqa: E402
from jewelry_review.geometry import iou_xyxy  # noqa: E402
from jewelry_review.pngio import read_png_with_text, write_png  # noqa: E402
from jewelry_review.pipeline import run_pipeline  # noqa: E402
from jewelry_review.reproducibility import verify_reproducibility  # noqa: E402
from jewelry_review.synthesis import render_scenario  # noqa: E402


class CheckRunner:
    def __init__(self) -> None:
        self.failures = []
        self.passes = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if ok:
            self.passes += 1
            print(f"  [PASS] {name}")
        else:
            self.failures.append((name, detail))
            print(f"  [FAIL] {name}  {detail}")

    def section(self, title: str) -> None:
        print(f"\n=== {title} ===")


def main() -> int:
    runner = CheckRunner()
    cfg = load_config(REPO_ROOT / "config" / "jewelry_review.json")

    runner.section("A. 几何与 PNG 基础")
    runner.check("IoU 已知值：完全重合=1", abs(iou_xyxy([0, 0, 10, 10], [0, 0, 10, 10]) - 1.0) < 1e-9)
    runner.check("IoU 已知值：无交集=0", iou_xyxy([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0)
    runner.check("IoU 已知值：内含半高框 IoU=0.5", abs(iou_xyxy([0, 0, 10, 10], [0, 0, 10, 5]) - 0.5) < 1e-9)
    runner.check("IoU 已知值：错位等大框 IoU=1/3", abs(iou_xyxy([0, 0, 10, 10], [5, 0, 15, 10]) - 1.0 / 3.0) < 1e-9)
    with tempfile.TemporaryDirectory() as tmp:
        arr = np.zeros((16, 20, 3), dtype=np.uint8)
        arr[:, :, 0] = np.arange(20, dtype=np.uint8)[None, :]
        png_path = Path(tmp) / "t.png"
        write_png(png_path, arr, text={"defect_truth": json.dumps({"ok": True, "中文": "x"}, ensure_ascii=True)})
        back, text = read_png_with_text(png_path)
        runner.check("PNG 写入/读回数组一致", np.array_equal(back, arr))
        runner.check("PNG tEXt 内嵌真值可读", json.loads(text["defect_truth"])["ok"] is True)

    runner.section("B. 固定种子合成确定性")
    spec = cfg["sample"]["scenarios"][4]
    rgb1, truth1 = render_scenario(cfg, spec)
    rgb2, truth2 = render_scenario(cfg, spec)
    runner.check("同种子两次渲染图像数组完全一致", np.array_equal(rgb1, rgb2))
    runner.check("同种子真值 JSON 完全一致", json.dumps(truth1, sort_keys=True) == json.dumps(truth2, sort_keys=True))
    runner.check("矛盾场景包含崩边真值", any(d["category"] == "chip" for d in truth1["defects"]))
    for scenario_key, expected_tag in [
        ("scratch_near_facet_edge", "scratch_near_facet_edge"),
        ("tiny_chip", "tiny_chip"),
        ("reflection_covers_scratch", "reflection_covers_scratch"),
    ]:
        spec_s = next(s for s in cfg["sample"]["scenarios"] if s["scenario"] == scenario_key)
        _, truth_s = render_scenario(cfg, spec_s)
        tags = {tag for d in truth_s["defects"] for tag in d.get("degenerate_tags", [])}
        runner.check(f"退化场景 {scenario_key} 携带标记 {expected_tag}", expected_tag in tags, f"tags={tags}")

    runner.section("C. 人工构造矛盾组夹具验收")
    fixture_result = run_fixture_demo(cfg)
    for check in fixture_result["checks"]:
        runner.check(f"夹具：{check['check']}", check["passed"], check.get("detail", ""))
    runner.check("夹具全部检查通过", fixture_result["all_checks_passed"])

    runner.section("D. 全流程（仓库配置与数据）")
    bundle = run_pipeline(cfg)
    candidates = bundle["candidates"]
    adjudications = bundle["adjudications"]
    groups = bundle["groups"]
    pairs = bundle["pairing_result"]["pairs"]
    unpaired = bundle["pairing_result"]["unpaired_groups"]
    evaluation = bundle["evaluation"]

    ids = [c["candidate_id"] for c in candidates]
    runner.check("候选标识唯一且非空", len(ids) == len(set(ids)) and all(ids))
    runner.check("每个候选都有组归属", all(c.get("group_id") for c in candidates))
    matrix = bundle["rule_result"]["matrix"]
    rule_ids = [r["rule_id"] for r in cfg["rules"]]
    runner.check("规则矩阵覆盖 候选×规则", all(set(matrix[cid]) == set(rule_ids) for cid in ids))
    reject_with_evidence = all(
        all(r["evidence"] for r in a["rejection_reasons"])
        for a in adjudications if a["decision"] == "reject"
    )
    runner.check("每条拒绝都携带结构化证据", reject_with_evidence)
    reason_codes = {r["reason_code"] for a in adjudications for r in a["rejection_reasons"]}
    runner.check("拒绝理由编号均在配置目录内", reason_codes <= set(cfg["reason_catalog"]), f"codes={reason_codes}")
    same_group = all(p["group_id"] == next(c["group_id"] for c in candidates if c["candidate_id"] == p["chosen_candidate_id"])
                     and p["group_id"] == next(c["group_id"] for c in candidates if c["candidate_id"] == p["loser_candidate_id"])
                     for p in pairs)
    runner.check("所有偏好对均为同组配对（禁止跨组）", same_group)
    pair_ids = [p["pair_id"] for p in pairs]
    runner.check("偏好对编号唯一", len(pair_ids) == len(set(pair_ids)))
    runner.check("每个偏好对都有选中/落选依据", all(p["basis"]["rationale"] and "chosen_evidence_score" in p["basis"] for p in pairs))
    valid_unpaired = all(u["reason_code"] in ("ONLY_ONE_ACCEPTED", "NO_ACCEPTED_CANDIDATE") for u in unpaired)
    runner.check("不可配对标记原因合法", valid_unpaired)
    review = bundle["checklist"]
    trace_ok = all(
        item["traceability"]["image_file"].startswith("data/images/")
        and Path(REPO_ROOT / item["traceability"]["image_file"]).exists()
        and all(m["candidate_id"] in ids for m in item["members"])
        for item in review
    )
    runner.check("复检清单每组可回溯到图像文件与成员候选", trace_ok, f"review_groups={len(review)}")
    runner.check("存在类别矛盾组", any(g["has_category_contradiction"] for g in groups))
    runner.check("产出偏好数据集（>=10 对）", len(pairs) >= 10, f"pairs={len(pairs)}")
    runner.check("产出不可配对标记（至少 1 组）", len(unpaired) >= 1, f"unpaired={len(unpaired)}")
    runner.check("GT 核对 overall_pass", evaluation["checks"]["overall_pass"], json.dumps(evaluation["checks"], ensure_ascii=False))
    runner.check("接受精确率 >= 0.95", (evaluation["accepted_precision_against_gt"] or 0) >= 0.95,
                 f"precision={evaluation['accepted_precision_against_gt']}")
    runner.check("拒绝理由一致率 >= 0.90", (evaluation["rejection_reason_consistency_rate"] or 0) >= 0.90,
                 f"rate={evaluation['rejection_reason_consistency_rate']}")
    runner.check("PNG 内嵌真值全部可读且一致", all(i["embedded_truth_ok"] for i in bundle["inputs"]))

    runner.section("E. 固定种子双跑一致性")
    report = verify_reproducibility(cfg)
    for dim in report["dimensions"]:
        runner.check(f"一致性维度 {dim['dimension']}", dim["match"], json.dumps({k: v for k, v in dim.items() if k in ('differences', 'only_in_run_a', 'only_in_run_b', 'field_level_differences')}, ensure_ascii=False)[:300])
    runner.check("重跑总体完全一致", report["identical"], "; ".join(report["difference_sources"]))

    runner.section("结果汇总")
    print(f"通过 {runner.passes} 项，失败 {len(runner.failures)} 项")
    if runner.failures:
        print("\n失败明细：")
        for name, detail in runner.failures:
            print(f"- {name}: {detail}")
        return 1
    print("全部验收检查通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
