"""一键验收：生成数据 -> 端到端跑流程（计时/测峰值内存）-> 全部业务要求判定。"""
from __future__ import annotations

import argparse
import json
import resource
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = ROOT / "outputs"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--regions", type=int, default=24)
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    from gsb.data_gen import generate
    from gsb.detect import detect, precision_recall
    from gsb.evaluate import evaluate

    print("== 生成输入数据 ==")
    meta = generate(DATA, seed=args.seed, n_regions=args.regions)
    print(f"行数={meta['n_rows']} 赛区数={meta['n_regions']} 变化赛区数={len(meta['changed_regions'])}")

    print("\n== 端到端运行（变化检测+在线更新+判级） ==")
    t0 = time.time()
    subprocess.run([sys.executable, "-m", "gsb.pipeline",
                    "--data", str(DATA), "--out", str(OUT), "--mode", "cumulative"],
                   check=True, cwd=ROOT, capture_output=True, text=True)
    elapsed = time.time() - t0
    peak_mb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0
    combo1 = peak_mb <= 512 and elapsed <= 90
    combo2 = peak_mb <= 768 and elapsed <= 50
    print(f"耗时={elapsed:.1f}s 峰值RSS={peak_mb:.0f}MiB")

    results = evaluate(DATA, OUT)

    print("\n== 要求6：驱动模式与结论稳健性 ==")
    df = pd.read_csv(DATA / "features.csv")
    truth = pd.read_csv(DATA / "change_truth.csv")
    run_meta = json.loads((OUT / "run_meta.json").read_text())
    zt, zlt = run_meta["z_thresh"], run_meta["zl_thresh"]
    rep_first, _ = detect(df, "first_batch", zt, zlt)
    rep_cum, dec_cum = detect(df, "cumulative", zt, zlt)
    rep_per, _ = detect(df, "per_batch", zt, zlt)
    _, r_first = precision_recall(rep_first, truth)
    _, r_cum = precision_recall(rep_cum, truth)
    _, r_per = precision_recall(rep_per, truth)
    latch_ok = True
    for r, d in dec_cum.items():
        seq = [d[t] for t in sorted(d)]
        if any(seq[i] and not seq[i + 1] for i in range(len(seq) - 1)):
            latch_ok = False
    report = pd.read_csv(OUT / "region_change_report.csv")
    min_region = report.loc[report["n_rows"].idxmin(), "region_id"]
    min_concl = report.loc[report["region_id"] == min_region, "conclusion"].iloc[0]
    req6_pass = (abs(r_first - r_cum) <= 0.10 and abs(r_per - r_cum) <= 0.10
                 and latch_ok and min_concl in ("变化", "未变化"))
    results["req6_modes"] = {
        "recall_first_batch": round(r_first, 4), "recall_per_batch": round(r_per, 4),
        "recall_cumulative": round(r_cum, 4), "no_retraction": latch_ok,
        "min_sample_region": min_region, "min_sample_conclusion": min_concl,
        "pass": bool(req6_pass),
    }

    print("\n== 要求8：条件偏移批次下的可解释性 ==")
    offset_batch = meta["offset_batch"]
    fp_at_offset = report[report["change_batch"] == offset_batch]
    fp_at_offset = fp_at_offset.merge(truth[["region_id", "changed"]], on="region_id")
    false_trig = int((fp_at_offset["changed_y"] == 0).sum()) if len(fp_at_offset) else 0
    req8_pass = (results["req1_change_detection"]["pass"]
                 and results["req3_stability"]["pass"] and false_trig == 0)
    results["req8_condition_shift"] = {
        "offset_batch": offset_batch,
        "false_triggers_at_offset_batch": false_trig,
        "pass": bool(req8_pass),
    }
    results["req5_resources"] = {
        "elapsed_sec": round(elapsed, 2), "peak_rss_mb": round(peak_mb, 1),
        "combo_512mb_90s": bool(combo1), "combo_768mb_50s": bool(combo2),
        "pass": bool(combo1 and combo2),
    }

    print("\n== 验收汇总 ==")
    all_pass = True
    for k, v in results.items():
        detail = {kk: vv for kk, vv in v.items() if kk not in ("pass", "bins")}
        print(f"[{'PASS' if v['pass'] else 'FAIL'}] {k}: {json.dumps(detail, ensure_ascii=False)}")
        if "bins" in v:
            for b in v["bins"]:
                print(f"       bin {b['bin']}: n={b['n']} conf={b['mean_conf']} "
                      f"acc={b['accuracy']} dev={b['deviation']}")
        all_pass = all_pass and v["pass"]
    (OUT / "acceptance.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"\n总体：{'全部达标' if all_pass else '存在未达标项'}")
    sys.exit(0 if all_pass else 1)


if __name__ == "__main__":
    main()
