"""验收脚本：用生成器内嵌真值核对轨迹重连与边界样本行为。

运行（在仓库根目录）::

    python -m pipe_tracker.verify
    # 或 python verify_acceptance.py

流程：
1. 样本不存在时调用生成器产出固定种子样本；
2. 以子进程方式对每个样本运行 CLI（同时验证命令行入口与退出码）；
3. 断言主样本计数与真值完全一致、三类边界样本给出期望的重连/新建/竞争
   结论，并核对输出中的外观距离、位置偏差与阈值比较；
4. 构造缺帧、特征维度不一致的最小坏样本，断言 CLI 以退出码 2 和
   ``E_FRAME_MISSING`` / ``E_FEATURE_DIM_MISMATCH`` 终止；
5. 检查固定种子重复生成的产物字节级一致。

全部通过返回 0，否则返回 1。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT / "data" / "samples"
CONFIG = ROOT / "config" / "default.json"
OUTPUT_DIR = ROOT / "output"

SAMPLE_NAMES = [
    "sample_main",
    "case_exact_tolerance",
    "case_appearance_drift",
    "case_crossing",
    "case_competition",
]


class CheckReport:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        self.results.append((name, bool(condition), detail))
        flag = "PASS" if condition else "FAIL"
        print(f"[{flag}] {name}" + (f" -- {detail}" if detail and not condition else ""))
        return bool(condition)

    def expect(self, name: str, actual: Any, expected: Any) -> bool:
        ok = actual == expected
        self.check(name, ok, f"actual={actual!r} expected={expected!r}")
        return ok

    @property
    def all_passed(self) -> bool:
        return all(ok for _, ok, _ in self.results)

def run_cli(sample_dir: Path, output_dir: Path,
            config: Path = CONFIG) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pipe_tracker.cli",
         "--sample-dir", str(sample_dir),
         "--config", str(config),
         "--output-dir", str(output_dir)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120)


def load_outputs(sample_name: str) -> tuple[dict, dict, dict]:
    out = OUTPUT_DIR / sample_name
    trajectories = json.loads((out / "trajectories.json").read_text(encoding="utf-8"))
    review = json.loads((out / "review_list.json").read_text(encoding="utf-8"))
    report = json.loads((out / "count_report.json").read_text(encoding="utf-8"))
    return trajectories, review, report


def track_by_id(trajectories: dict) -> dict[str, dict]:
    return {t["track_id"]: t for t in trajectories["tracks"]}


def majority_truth_map(report: dict) -> dict[str, str]:
    mapping = {}
    for match in report["truth_reconciliation"]["track_truth_matches"]:
        mapping[match["track_id"]] = match["majority_truth_target_id"]
    return mapping


def verify_main(report: CheckReport) -> None:
    print("\n== 主样本 sample_main ==")
    traj, review, count = load_outputs("sample_main")
    recon = count["truth_reconciliation"]
    summary = recon["summary"]

    report.expect("主样本轨迹总数=7", traj["track_count"], 7)
    report.check("主样本计数与真值完全一致",
                 summary["counts_consistent"] is True,
                 json.dumps(summary, ensure_ascii=False))
    report.check("主样本无重复计数", recon["duplicate_counts"] == [],
                 json.dumps(recon["duplicate_counts"], ensure_ascii=False))
    report.check("主样本无漏计", recon["missing_truth_targets"] == [],
                 json.dumps(recon["missing_truth_targets"], ensure_ascii=False))
    seg_map = {item["segment_id"]: item for item in count["defect_count_by_segment"]}
    report.expect("SEG-01 计数=3", seg_map["SEG-01"]["track_count"], 3)
    report.expect("SEG-02 计数=4", seg_map["SEG-02"]["track_count"], 4)
    report.check("管段计数核对全部匹配",
                 all(item["match"] for item in recon["segment_count_checks"]))

    mapping = majority_truth_map(count)
    expected_map = {
        "TRK-0001": "T01-CRACK",
        "TRK-0002": "T03-MISALIGN",
        "TRK-0003": "T02-CORROSION",
        "TRK-0004": "T04-CRACK",
        "TRK-0005": "T05-CORROSION",
        "TRK-0006": "T07-MISALIGN",
        "TRK-0007": "T06-CRACK",
    }
    report.check("轨迹->真值目标映射正确", mapping == expected_map,
                 f"actual={mapping}")

    tracks = track_by_id(traj)
    expected_reconnect = {
        "TRK-0001": ([8, 10], 11, "missed_or_no_candidate"),
        "TRK-0003": ([15, 18], 19, "occluded_by_other"),
        "TRK-0004": ([29, 34], 35, "occluded_by_other"),
        "TRK-0007": ([37, 38], 39, "missed_or_no_candidate"),
    }
    for tid, (interval, reconnect_frame, reason) in expected_reconnect.items():
        occ = next((o for o in tracks[tid]["occlusions"]
                    if o["status"] == "reconnected"), None)
        ok = occ is not None and occ["start_frame"] == interval[0] \
            and occ["end_frame"] == interval[1] \
            and occ["reconnect_frame"] == reconnect_frame \
            and occ["reason"] == reason
        report.check(f"{tid} 遮挡{interval} 重连证据正确", ok,
                     json.dumps(occ, ensure_ascii=False)[:400] if occ else "missing")
        if occ:
            ev = occ["reconnection_evidence"]
            report.check(f"{tid} 外观/位置阈值比较均通过",
                         ev["appearance_check"]["pass"]
                         and ev["position_check"]["pass"]
                         and occ["tolerance_check"]["pass"])

    t07 = tracks["TRK-0006"]
    open_occ = next(o for o in t07["occlusions"]
                    if o["status"] == "not_reconnected_threshold")
    report.check("T07 末段遮挡[39,43]延续到管段末尾并记录拒绝候选",
                 open_occ["start_frame"] == 39 and open_occ["end_frame"] == 43
                 and open_occ["open_ended"] is True
                 and len(open_occ["recovery_attempts"]) >= 1,
                 json.dumps(open_occ, ensure_ascii=False)[:400])

    for check in recon["occlusion_checks"]:
        report.check(
            f"真值遮挡核对 {check['truth_target_id']} {check['truth_interval']}",
            check["has_match"],
            json.dumps(check["matched_tool_occlusions"], ensure_ascii=False)[:300])

    report.check("主样本置信度均高于复核阈值（无强制复核项）",
                 all(not t["needs_review"] for t in traj["tracks"]),
                 str([(t["track_id"], t["confidence"]) for t in traj["tracks"]]))


def verify_exact(report: CheckReport) -> None:
    print("\n== 边界样本 case_exact_tolerance ==")
    traj, review, count = load_outputs("case_exact_tolerance")
    report.expect("精确容忍样本轨迹数=1", traj["track_count"], 1)
    t = traj["tracks"][0]
    occ = t["occlusions"][0]
    report.expect("遮挡起止帧=[7,11]",
                   [occ["start_frame"], occ["end_frame"]], [7, 11])
    report.expect("空帧数=5", occ["missing_frames"], 5)
    report.expect("最大容忍=5（等式边界）", occ["max_tolerated_missing_frames"], 5)
    report.check("等式边界容忍判定通过", occ["tolerance_check"]["pass"] is True)
    report.check("结论为重连", occ["status"] == "reconnected"
                 and occ["reconnect_frame"] == 12)
    ev = occ["reconnection_evidence"]
    report.check("外观距离记录且小于阈值",
                 ev["appearance_distance"] < ev["appearance_check"]["threshold"]
                 and ev["appearance_check"]["pass"] is True,
                 ev["appearance_check"]["expression"])
    report.check("位置偏差记录且小于阈值",
                 ev["position_deviation_px"]
                 < ev["position_check"]["threshold"]
                 and ev["position_check"]["pass"] is True,
                 ev["position_check"]["expression"])
    audit = traj["reconnection_audit"]
    report.check("审计包含1条接受链接", len(audit["accepted_links"]) == 1)
    report.check("复核清单结构可生成（阈值内无需复核）",
                 review["review_item_count"] == 0)


def verify_drift(report: CheckReport) -> None:
    print("\n== 边界样本 case_appearance_drift ==")
    traj, review, count = load_outputs("case_appearance_drift")
    recon = count["truth_reconciliation"]
    report.expect("漂移样本输出轨迹数=2（旧片段+新片段）",
                  traj["track_count"], 2)
    dup = recon["duplicate_counts"]
    report.check("真值核对报告重复计数 D1-DRIFT -> 两条轨迹（预期边界行为）",
                 len(dup) == 1 and dup[0]["truth_target_id"] == "D1-DRIFT"
                 and set(dup[0]["duplicate_track_ids"]) ==
                 {"TRK-0001", "TRK-0002"},
                 json.dumps(dup, ensure_ascii=False))
    tracks = track_by_id(traj)
    old = tracks["TRK-0001"]
    new = tracks["TRK-0002"]
    report.expect("漂移重现片段首帧=12（新建轨迹）", new["first_frame"], 12)
    report.check("不存在跨 0..23 的合并轨迹",
                 not any(t["first_frame"] == 0 and t["last_frame"] == 23
                         for t in traj["tracks"]))
    occ = old["occlusions"][0]
    attempt = occ["recovery_attempts"][0]
    report.check("漂移候选外观距离>=阈值且判定不通过",
                 attempt["appearance_check"]["pass"] is False
                 and attempt["appearance_distance"] >=
                 attempt["appearance_check"]["threshold"],
                 attempt["appearance_check"]["expression"])
    report.check("漂移候选位置偏差仍小于阈值（排除位置因素）",
                 attempt["position_check"]["pass"] is True)
    report.check("明确结论为拒绝并新建",
                 "rejected:threshold_exceeded" in attempt["conclusion"]
                 and "外观距离" in attempt["conclusion"],
                 attempt["conclusion"])
    report.check("旧轨迹被标记需人工复核", old["needs_review"] is True)
    item = next(i for i in review["review_items"]
                if i["track_id"] == "TRK-0001")
    report.check("复核清单列明漂移阈值比较证据",
                 any(e.get("appearance_check", {}).get("pass") is False
                     for e in item["reconnection_evidence"]))
    invalid_edges = [e for e in traj["reconnection_audit"]["evaluations"]
                     if not e["edge_valid"]]
    report.check("审计中漂移边 edge_valid=False", len(invalid_edges) == 1)


def verify_crossing(report: CheckReport) -> None:
    print("\n== 边界样本 case_crossing ==")
    traj, review, count = load_outputs("case_crossing")
    recon = count["truth_reconciliation"]
    report.expect("交叉样本轨迹数=2", traj["track_count"], 2)
    report.check("交叉后两条轨迹均与真值一一对应、无重复漏计",
                 recon["summary"]["counts_consistent"] is True,
                 json.dumps(recon["summary"], ensure_ascii=False))
    mapping = majority_truth_map(count)
    report.check("交叉重连映射 X->TRK-0001 / Y->TRK-0002",
                 mapping.get("TRK-0001") == "X-CROSS"
                 and mapping.get("TRK-0002") == "Y-CROSS",
                 str(mapping))
    tracks = track_by_id(traj)
    for tid, cand_det in [("TRK-0001", "f0013-d00"),
                          ("TRK-0002", "f0013-d01")]:
        occ = tracks[tid]["occlusions"][0]
        report.check(f"{tid} 交叉遮挡[11,12]在帧13重连",
                     occ["start_frame"] == 11 and occ["end_frame"] == 12
                     and occ["status"] == "reconnected"
                     and occ["reconnect_frame"] == 13
                     and occ["candidate_det_id"] == cand_det)
        report.check(f"{tid} 记录交叉竞争证据",
                     tracks[tid]["competing_track_ids"] != [])

    audit = traj["reconnection_audit"]
    edges = {(e["row_fragment_id"], e["col_fragment_id"]): e
             for e in audit["evaluations"]}
    diag_x = edges[("F0001", "F0003")]
    off_x = edges[("F0001", "F0004")]
    diag_y = edges[("F0002", "F0004")]
    off_y = edges[("F0002", "F0003")]
    report.check("2x2 评估四条边均记录阈值比较",
                 all(e["appearance_check_pass"] is not None
                     and e["position_check_pass"] is not None
                     for e in audit["evaluations"]))
    report.check("对角代价均小于交叉代价（X）",
                 diag_x["weighted_cost"] < off_x["weighted_cost"],
                 f"diag={diag_x['weighted_cost']} off={off_x['weighted_cost']}")
    report.check("对角代价均小于交叉代价（Y）",
                 diag_y["weighted_cost"] < off_y["weighted_cost"],
                 f"diag={diag_y['weighted_cost']} off={off_y['weighted_cost']}")
    selected = {(a["row_index"], a["col_index"]): a["selected_edge_valid"]
                for a in audit["hungarian_assignment"]}
    report.check("匈牙利全局指派选中对角 (0,2)/(1,3)",
                 selected.get((0, 2)) is True and selected.get((1, 3)) is True
                 and selected.get((0, 3), False) is False
                 and selected.get((1, 2), False) is False)
    report.check("交叉样本无复核项（两条均高置信正确恢复）",
                 review["review_item_count"] == 0)


def verify_competition(report: CheckReport) -> None:
    print("\n== 竞争样本 case_competition ==")
    traj, review, count = load_outputs("case_competition")
    recon = count["truth_reconciliation"]
    report.expect("竞争样本轨迹数=2", traj["track_count"], 2)
    report.check("竞争样本真值计数一致（两个目标各一条轨迹）",
                 recon["summary"]["counts_consistent"] is True,
                 json.dumps(recon["summary"], ensure_ascii=False))
    mapping = majority_truth_map(count)
    report.check("映射 CMP-A->TRK-0001(胜) / CMP-B->TRK-0002(负)",
                 mapping.get("TRK-0001") == "CMP-A"
                 and mapping.get("TRK-0002") == "CMP-B", str(mapping))
    tracks = track_by_id(traj)
    winner = tracks["TRK-0001"]
    loser = tracks["TRK-0002"]
    w_occ = winner["occlusions"][0]
    l_occ = loser["occlusions"][0]
    report.check("胜出轨迹 A 在帧10重连候选 f0010-d00",
                 w_occ["status"] == "reconnected"
                 and w_occ["reconnect_frame"] == 10
                 and w_occ["candidate_det_id"] == "f0010-d00")
    report.check("失败轨迹 B 标记 interrupted_competition 且区间延续到末尾",
                 l_occ["status"] == "interrupted_competition"
                 and l_occ["start_frame"] == 6 and l_occ["end_frame"] == 19
                 and l_occ["open_ended"] is True)
    attempt = l_occ["recovery_attempts"][0]
    report.check("失败方候选通过双阈值但全局分配给 TRK-0001",
                 attempt["all_checks_pass"] is True
                 and attempt["assigned_winner_track_id"] == "TRK-0001"
                 and "competition_lost" in attempt["conclusion"])
    audit = traj["reconnection_audit"]
    edges = {(e["row_fragment_id"], e["col_fragment_id"]): e
             for e in audit["evaluations"]}
    cost_a = edges[("F0001", "F0003")]["weighted_cost"]
    cost_b = edges[("F0002", "F0003")]["weighted_cost"]
    report.check("同一候选代价 A < B，最小者赢得分配",
                 cost_a < cost_b, f"costA={cost_a} costB={cost_b}")
    assignment = {a["row_index"]: a for a in audit["hungarian_assignment"]}
    report.check("匈牙利仅接受 A->候选(F0003)",
                 assignment[0]["col_index"] == 2
                 and assignment[0]["selected_edge_valid"] is True
                 and assignment[1]["selected_edge_valid"] is False)
    report.check("失败轨迹进入复核清单且列出竞争轨迹编号",
                 loser["needs_review"] is True
                 and review["review_item_count"] == 1
                 and review["review_items"][0]["track_id"] == "TRK-0002"
                 and "TRK-0001" in review["review_items"][0][
                     "competing_track_ids"])
    item = review["review_items"][0]
    report.check("复核清单含遮挡区间与重连证据",
                 bool(item["occlusion_intervals"])
                 and bool(item["reconnection_evidence"]))


def verify_error_codes(report: CheckReport) -> None:
    print("\n== 业务错误码负向测试 ==")
    tmp = Path(tempfile.mkdtemp(prefix="gsb_verify_"))
    try:
        # 1) 缺帧：帧号 0,1,3 不连续
        missing_dir = tmp / "bad_missing_frame"
        missing_dir.mkdir()
        (missing_dir / "meta.json").write_text(json.dumps({
            "sample_id": "bad_missing", "seed": 1,
            "frame_width": 64, "frame_height": 48,
            "feature_dim": 8, "frame_count": 3}), encoding="utf-8")
        (missing_dir / "frames.json").write_text(json.dumps({
            "frame_count": 3,
            "frames": [
                {"frame_id": 0, "segment_id": "S1", "image": None},
                {"frame_id": 1, "segment_id": "S1", "image": None},
                {"frame_id": 3, "segment_id": "S1", "image": None},
            ]}), encoding="utf-8")
        (missing_dir / "detections.json").write_text(json.dumps({
            "feature_dim": 8, "detections": []}), encoding="utf-8")
        (missing_dir / "shot_boundaries.json").write_text(
            json.dumps({"shot_boundaries": []}), encoding="utf-8")
        proc = run_cli(missing_dir, tmp / "out_missing")
        report.check("缺帧样本退出码=2", proc.returncode == 2,
                     f"rc={proc.returncode} stderr={proc.stderr[-300:]}")
        report.check("缺帧错误码 E_FRAME_MISSING",
                     "E_FRAME_MISSING" in proc.stderr, proc.stderr[-300:])

        # 2) 特征维度不一致：声明 8 维，候选 4 维
        dim_dir = tmp / "bad_feature_dim"
        dim_dir.mkdir()
        (dim_dir / "meta.json").write_text(json.dumps({
            "sample_id": "bad_dim", "seed": 1,
            "frame_width": 64, "frame_height": 48,
            "feature_dim": 8, "frame_count": 2}), encoding="utf-8")
        (dim_dir / "frames.json").write_text(json.dumps({
            "frame_count": 2,
            "frames": [
                {"frame_id": 0, "segment_id": "S1", "image": None},
                {"frame_id": 1, "segment_id": "S1", "image": None},
            ]}), encoding="utf-8")
        (dim_dir / "detections.json").write_text(json.dumps({
            "feature_dim": 8,
            "detections": [{
                "frame": 0, "det_id": "f0000-d00",
                "bbox": [10, 10, 20, 20], "score": 0.9,
                "feature": [0.1, 0.2, 0.3, 0.4],
            }]}), encoding="utf-8")
        (dim_dir / "shot_boundaries.json").write_text(
            json.dumps({"shot_boundaries": []}), encoding="utf-8")
        proc = run_cli(dim_dir, tmp / "out_dim")
        report.check("维度不一致样本退出码=2", proc.returncode == 2,
                     f"rc={proc.returncode} stderr={proc.stderr[-300:]}")
        report.check("维度错误码 E_FEATURE_DIM_MISMATCH",
                     "E_FEATURE_DIM_MISMATCH" in proc.stderr,
                     proc.stderr[-300:])

        # 3) 样本目录不存在
        proc = run_cli(tmp / "no_such_sample", tmp / "out_none")
        report.check("样本目录不存在退出码=2 + E_SAMPLE_NOT_FOUND",
                     proc.returncode == 2
                     and "E_SAMPLE_NOT_FOUND" in proc.stderr,
                     proc.stderr[-200:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def verify_determinism(report: CheckReport) -> None:
    print("\n== 固定种子确定性 ==")
    tmp = Path(tempfile.mkdtemp(prefix="gsb_det_"))
    try:
        dirs = []
        for tag in ("a", "b"):
            out = tmp / f"gen_{tag}"
            proc = subprocess.run(
                [sys.executable, "-m", "pipe_tracker.generator",
                 "--only", "case_exact_tolerance",
                 "--output-dir", str(out), "--seed", "20261202"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=120)
            report.check(f"生成器运行({tag})成功", proc.returncode == 0,
                          proc.stderr[-300:])
            dirs.append(out / "case_exact_tolerance")
        for filename in ("detections.json", "meta.json",
                         "ground_truth.json", "frames.json"):
            hash_a = hashlib.sha256((dirs[0] / filename).read_bytes()).hexdigest()
            hash_b = hashlib.sha256((dirs[1] / filename).read_bytes()).hexdigest()
            report.check(f"重复生成 {filename} 字节一致", hash_a == hash_b)
        pgm_a = (dirs[0] / "frames" / "frame_0007.pgm").read_bytes()
        pgm_b = (dirs[1] / "frames" / "frame_0007.pgm").read_bytes()
        report.check("重复生成帧影像 PGM 字节一致", pgm_a == pgm_b)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ensure_samples_and_outputs(report: CheckReport) -> None:
    if not SAMPLES_DIR.is_dir() or not all(
            (SAMPLES_DIR / name / "meta.json").is_file()
            for name in SAMPLE_NAMES):
        print("样本缺失，先运行固定种子生成器 ...")
        proc = subprocess.run(
            [sys.executable, "-m", "pipe_tracker.generator",
             "--output-dir", str(SAMPLES_DIR), "--seed", "20261202"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        report.check("生成器产出全部样本", proc.returncode == 0, proc.stderr[-500:])

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name in SAMPLE_NAMES:
        proc = run_cli(SAMPLES_DIR / name, OUTPUT_DIR / name)
        report.check(f"CLI 运行 {name} 退出码=0", proc.returncode == 0,
                     proc.stderr[-800:])
        if proc.returncode == 0:
            for filename in ("trajectories.json", "review_list.json",
                            "count_report.json"):
                report.check(f"{name} 产出 {filename}",
                             (OUTPUT_DIR / name / filename).is_file())


def main() -> int:
    report = CheckReport()
    ensure_samples_and_outputs(report)
    if not all((OUTPUT_DIR / name / "trajectories.json").is_file()
               for name in SAMPLE_NAMES):
        print("输出缺失，终止验收")
        return 1
    verify_main(report)
    verify_exact(report)
    verify_drift(report)
    verify_crossing(report)
    verify_competition(report)
    verify_error_codes(report)
    verify_determinism(report)

    total = len(report.results)
    passed = sum(1 for _, ok, _ in report.results if ok)
    print("\n" + "=" * 60)
    print(f"验收检查：{passed}/{total} 通过")
    if report.all_passed:
        print("全部验收通过：轨迹重连、边界样本、缺陷计数与错误码均符合预期。")
        return 0
    print("存在失败检查：")
    for name, ok, detail in report.results:
        if not ok:
            print(f"  - {name} :: {detail}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
