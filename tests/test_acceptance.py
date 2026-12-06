#!/usr/bin/env python3
"""验收测试：真值核对边界偏差与类型准确率，参考检测器交叉比对。"""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate_audio.generator import EVENT_HOIST, EVENT_KNOCK, EVENT_SURGE, generate_dataset
from gate_audio.pipeline import run_pipeline

BOUNDARY_MEAN_TOL_S = 0.5
BOUNDARY_MAX_TOL_S = 1.0
TYPE_ACCURACY_MIN = 0.9
MATCH_COLLAR_S = 0.15


def _match(truth_events: list, det_events: list, sr: int) -> list:
    pairs = []
    used = set()
    for t in truth_events:
        t0 = t["start_sample"] / sr - MATCH_COLLAR_S
        t1 = t["end_sample"] / sr + MATCH_COLLAR_S
        best, best_ov = None, 0.0
        for i, d in enumerate(det_events):
            if i in used:
                continue
            ov = max(0.0, min(t1, d["end_s"]) - max(t0, d["start_s"]))
            if ov > best_ov:
                best, best_ov = (i, d), ov
        if best is not None and best_ov > 0.02:
            used.add(best[0])
            pairs.append((t, best[1]))
    return pairs


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        truth1 = generate_dataset(tmp / "run1")
        truth2 = generate_dataset(tmp / "run2")
        h1 = hashlib.sha256((tmp / "run1" / "recording.wav").read_bytes()).hexdigest()
        h2 = hashlib.sha256((tmp / "run2" / "recording.wav").read_bytes()).hexdigest()
        ok = h1 == h2 == truth1["sha256"] == truth2["sha256"]
        print(f"[1] 生成器逐字节一致性: {'PASS' if ok else 'FAIL'} (sha256={h1[:16]}...)")
        if not ok:
            failures.append("生成器重复生成不一致")

        result = run_pipeline(tmp / "run1", tmp / "out")
        sr = truth1["sample_rate"]
        det = result["events"]
        pairs = _match(truth1["events"], det, sr)
        recall = len(pairs) / len(truth1["events"])
        print(f"[2] 事件检出: {len(pairs)}/{len(truth1['events'])} "
              f"(检出率 {recall:.2f}) -> {'PASS' if recall == 1.0 else 'FAIL'}")
        if recall < 1.0:
            failures.append(f"存在漏检事件（检出率 {recall:.2f}）")

        start_err = [abs(d["start_s"] - t["start_sample"] / sr) for t, d in pairs]
        end_err = [abs(d["end_s"] - t["end_sample"] / sr) for t, d in pairs]
        mean_err = (sum(start_err) + sum(end_err)) / (2 * len(pairs))
        max_err = max(max(start_err), max(end_err))
        ok = mean_err < BOUNDARY_MEAN_TOL_S and max_err < BOUNDARY_MAX_TOL_S
        print(f"[3] 细化边界偏差: 均值 {mean_err:.3f}s, 最大 {max_err:.3f}s "
              f"-> {'PASS' if ok else 'FAIL'}")
        if not ok:
            failures.append(f"边界偏差超限（均值 {mean_err:.3f}s，最大 {max_err:.3f}s）")

        type_ok = sum(1 for t, d in pairs if t["type"] == d["type"])
        acc = type_ok / len(pairs)
        ok = acc >= TYPE_ACCURACY_MIN
        print(f"[4] 类型准确率: {acc:.2%} ({type_ok}/{len(pairs)}) "
              f"-> {'PASS' if ok else 'FAIL'}")
        if not ok:
            failures.append(f"类型准确率不足（{acc:.2%}）")

        nested_truth = [t for t in truth1["events"]
                        if t["type"] == EVENT_KNOCK
                        and any(o["type"] == EVENT_HOIST
                                and o["start_sample"] < t["start_sample"]
                                and o["end_sample"] > t["end_sample"]
                                for o in truth1["events"])]
        nested_ok = all(
            any(d["overlap"] and abs(d["start_s"] - t["start_sample"] / sr) < 0.5
                for d in det) for t in nested_truth)
        print(f"[5] 叠加敲击单独标注: {'PASS' if nested_ok and nested_truth else 'FAIL'}")
        if not nested_ok:
            failures.append("叠加在持续事件上的敲击未被单独分离标注")

        adj_truth = sorted(
            (t for t in truth1["events"] if t["type"] in (EVENT_HOIST, EVENT_SURGE)),
            key=lambda t: t["start_sample"])
        adj_pair = None
        for a, b in zip(adj_truth, adj_truth[1:]):
            gap = (b["start_sample"] - a["end_sample"]) / sr
            if 0 < gap < 0.5:
                adj_pair = (a, b)
                break
        adj_ok = False
        if adj_pair:
            a, b = adj_pair
            da = [d for d in det if abs(d["start_s"] - a["start_sample"] / sr) < 0.6]
            db = [d for d in det if abs(d["start_s"] - b["start_sample"] / sr) < 0.6]
            adj_ok = bool(da) and bool(db) and da[0] is not db[0] \
                and da[0]["end_s"] <= db[0]["start_s"]
        print(f"[6] 紧邻事件分离: {'PASS' if adj_ok else 'FAIL'}")
        if not adj_ok:
            failures.append("紧邻的启闭机/水流突变事件未被正确分离")

        rc = result["reference_compare"]
        ok = rc["num_pairs"] >= len(det) - 1 and not rc["out_of_tolerance"]
        print(f"[7] 参考检测器比对: 配对 {rc['num_pairs']}，"
              f"最大偏差 {rc['max_abs_dev_s']}s，"
              f"超差 {len(rc['out_of_tolerance'])} 个 -> {'PASS' if ok else 'FAIL'}")
        if not ok:
            failures.append("参考检测器比对存在超差或未配对事件")

        knock_alerts = [a for a in result["alerts"]]
        hi_conf_knocks = [e for e in det
                          if e["type"] == EVENT_KNOCK and e["confidence"] >= 0.8]
        ok = len(knock_alerts) == len(hi_conf_knocks) and len(knock_alerts) > 0
        print(f"[8] 联动告警: 高置信敲击 {len(hi_conf_knocks)} 个，"
              f"告警 {len(knock_alerts)} 条 -> {'PASS' if ok else 'FAIL'}")
        if not ok:
            failures.append("高置信度异常敲击未全部生成联动告警")

        degraded = [e for e in det
                    if abs(e["start_s"] - 78.0) < 1.0 and e["confidence"] < 0.6]
        ok = bool(degraded)
        print(f"[9] 日志超窗置信度下调: {'PASS' if ok else 'FAIL'}")
        if not ok:
            failures.append("日志偏差超窗的事件未被下调置信度")

    print()
    if failures:
        print("验收未通过：")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("全部验收项通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
