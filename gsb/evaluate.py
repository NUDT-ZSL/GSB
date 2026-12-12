"""验收指标计算：与人工复核标注、人工变化真值对照，输出各条业务要求的达标情况。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .detect import precision_recall

# 分档：不确定区间加宽，高置信区间细分；最低档上界与复检标记阈值一致
BINS = [0.5, 0.65, 0.75, 0.85, 0.93, 1.0000001]


def evaluate(data_dir, out_dir):
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    report = pd.read_csv(out_dir / "region_change_report.csv")
    cps = pd.read_csv(out_dir / "checkpoint_list.csv")
    truth = pd.read_csv(data_dir / "change_truth.csv")
    manual = pd.read_csv(data_dir / "manual_labels.csv")
    res = {}
    # 要求1：变化识别精确率与召回率
    p, r = precision_recall(report, truth)
    res["req1_change_detection"] = {
        "precision": round(p, 4), "recall": round(r, 4),
        "pass": bool(p >= 0.80 and r >= 0.80),
    }
    # 要求2：判级一致率（人工标注为判级正确的检查点）
    m = cps.merge(manual, on="checkpoint_id")
    ver = m[m["verified"] == 1]
    agree = float((ver["grade"] == ver["manual_label"]).mean())
    changed_regions = truth.loc[truth["changed"] == 1, "region_id"]
    verc = ver[ver["region_id"].isin(changed_regions)]
    agree_c = float((verc["grade"] == verc["manual_label"]).mean())
    res["req2_grading_agreement"] = {
        "overall": round(agree, 4), "changed_regions": round(agree_c, 4),
        "pass": bool(agree >= 0.85 and agree_c >= 0.80),
    }
    # 要求3：未变化赛区翻转比例与无依据翻转
    unchanged_pred = report.loc[report["changed"] == 0, "region_id"]
    cu = cps[cps["region_id"].isin(unchanged_pred)]
    flip_ratio = float(cu["flipped"].mean()) if len(cu) else 0.0
    unsupported = int(((cps["flipped"] == 1) & (cps["flip_evidence"].fillna("") == "")).sum())
    res["req3_stability"] = {
        "flip_ratio_unchanged": round(flip_ratio, 4),
        "unsupported_flips": unsupported,
        "pass": bool(flip_ratio <= 0.05 and unsupported == 0),
    }
    # 要求4：置信度分档校准与复检标记
    vb = ver.copy()
    vb["bin"] = pd.cut(vb["confidence"], bins=BINS, right=False, labels=False)
    bin_stats, calib_ok, lowest = [], True, None
    for b in range(len(BINS) - 1):
        sub = vb[vb["bin"] == b]
        if len(sub) == 0:
            continue
        mc = float(sub["confidence"].mean())
        acc = float((sub["grade"] == sub["manual_label"]).mean())
        dev = abs(mc - acc)
        bin_stats.append({
            "bin": f"[{BINS[b]:.1f},{BINS[b + 1]:.1f})", "n": int(len(sub)),
            "mean_conf": round(mc, 4), "accuracy": round(acc, 4), "deviation": round(dev, 4),
        })
        if dev > 0.10:
            calib_ok = False
        if lowest is None:
            lowest = b
    low = vb[vb["bin"] == lowest]
    low_unflagged = int((low["recheck_flag"] == 0).sum()) if len(low) else 0
    coverage = float(cps["recheck_flag"].mean())
    res["req4_calibration"] = {
        "bins": bin_stats,
        "lowest_bin_unflagged": low_unflagged,
        "recheck_coverage": round(coverage, 4),
        "pass": bool(calib_ok and low_unflagged == 0 and coverage <= 0.25),
    }
    # 要求7：跨层一致性
    same = set(report["region_id"]) == set(cps["region_id"])
    orphan = int((~cps["region_id"].isin(set(report["region_id"]))).sum())
    res["req7_consistency"] = {
        "region_sets_equal": bool(same), "cross_layer_mismatch": orphan,
        "pass": bool(same and orphan == 0),
    }
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="outputs")
    args = ap.parse_args()
    res = evaluate(args.data, args.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
