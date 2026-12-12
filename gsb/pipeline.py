"""端到端流程：变化检测，仅对变化赛区重估判级，输出检查点清单。

用法：python -m gsb.pipeline --data data --out outputs --mode cumulative
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .detect import DEFAULT_Z, DEFAULT_ZL, FEATURES, calibrate, detect
from .grade import predict_proba, train_model

RECHECK_CONF = 0.65   # 与评估分档的最低置信档上界一致


def run(data_dir, out_dir, mode="cumulative", z_thresh=None, zl_thresh=None):
    t0 = time.time()
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(data_dir / "features.csv")
    truth_path = data_dir / "change_truth.csv"
    truth = pd.read_csv(truth_path) if truth_path.exists() else None
    if z_thresh is None or zl_thresh is None:
        if truth is not None:
            z_thresh, zl_thresh = calibrate(df, truth)
        else:
            z_thresh, zl_thresh = DEFAULT_Z, DEFAULT_ZL

    report, decisions = detect(df, mode, z_thresh, zl_thresh)
    report.to_csv(out_dir / "region_change_report.csv", index=False)
    dec_rows = []
    for r, d in decisions.items():
        for t, v in d.items():
            dec_rows.append({"region_id": r, "batch": t, "changed": int(v)})
    pd.DataFrame(dec_rows).to_csv(out_dir / "detection_decisions.csv", index=False)

    # 批次条件说明：全局偏移批次不参与判级模型训练（检测已通过差分免疫）
    offset_batches = set()
    batches_csv = data_dir / "batches.csv"
    if batches_csv.exists():
        binfo = pd.read_csv(batches_csv)
        offset_batches = set(binfo.loc[binfo["condition"].str.contains("global_offset", na=False), "batch"])
    clean_df = df[~df["batch"].isin(offset_batches)]

    batches = sorted(df["batch"].unique())
    last, prev = batches[-1], batches[-2]
    cpf = df.groupby(["region_id", "checkpoint_id", "batch"])[FEATURES].mean().reset_index()
    prev_feat = cpf[cpf["batch"] == prev].set_index("checkpoint_id")
    last_feat = cpf[cpf["batch"] == last].set_index("checkpoint_id")

    changed = report[report["changed"] == 1]
    change_batch_map = dict(zip(changed["region_id"], changed["change_batch"]))
    unchanged_regions = set(report.loc[report["changed"] == 0, "region_id"])

    # 上一轮定案模型：只用未变化赛区、非偏移批次训练，避免变化赛区共线污染
    stable = clean_df[(clean_df["batch"] < last) & (clean_df["region_id"].isin(unchanged_regions))]
    prior_model, prior_temp = train_model(stable, seed=1)
    p_prior = predict_proba(prior_model, prior_temp, prev_feat[FEATURES].to_numpy())
    prior_df = pd.DataFrame({
        "checkpoint_id": prev_feat.index,
        "prior_grade": (p_prior >= 0.5).astype(int),
        "prior_conf": np.maximum(p_prior, 1 - p_prior),
    }).set_index("checkpoint_id")

    recent_global = train_model(clean_df[clean_df["batch"] >= prev], seed=2)
    region_models = {}
    for r in change_batch_map:
        sub = clean_df[(clean_df["region_id"] == r) & (clean_df["batch"] >= prev)]
        region_models[r] = train_model(sub, seed=3) if len(sub) >= 150 else recent_global

    report_idx = report.set_index("region_id")
    recs = []
    for cid, row in last_feat.iterrows():
        rid = row["region_id"]
        if rid in region_models:
            m, tp = region_models[rid]
            p = float(predict_proba(m, tp, row[FEATURES].to_numpy().reshape(1, -1))[0])
            grade, conf = int(p >= 0.5), max(p, 1.0 - p)
        elif cid in prior_df.index:
            pr = prior_df.loc[cid]
            grade, conf = int(pr["prior_grade"]), float(pr["prior_conf"])
        else:
            p = float(predict_proba(prior_model, prior_temp,
                                    row[FEATURES].to_numpy().reshape(1, -1))[0])
            grade, conf = int(p >= 0.5), max(p, 1.0 - p)
        if cid in prior_df.index:
            prior_grade = int(prior_df.loc[cid, "prior_grade"])
            flipped = int(grade != prior_grade)
        else:
            prior_grade, flipped = "", 0
        evidence = ""
        if flipped:
            rep = report_idx.loc[rid]
            evidence = (
                f"赛区{rid}变化判定(批次{rep['change_batch']})触发维度[{rep['trigger_dims']}]; "
                f"z: vegetation={rep['z_vegetation']}, water={rep['z_water']}, "
                f"relief={rep['z_relief']}, road={rep['z_road']}, "
                f"contour={rep['z_contour']}, label={rep['z_label']}"
            )
        recheck = int(conf < RECHECK_CONF)
        action = "赛前复测" if recheck else ("改点" if flipped else "沿用")
        recs.append({
            "checkpoint_id": cid, "region_id": rid,
            "grade": grade, "grade_text": "可达" if grade else "不可达",
            "confidence": round(conf, 4), "recheck_flag": recheck,
            "action": action, "flipped": flipped,
            "prior_grade": prior_grade, "flip_evidence": evidence,
        })
    cps = pd.DataFrame(recs)
    cps.to_csv(out_dir / "checkpoint_list.csv", index=False)

    meta = {
        "mode": mode, "z_thresh": z_thresh, "zl_thresh": zl_thresh,
        "n_rows": int(len(df)), "n_regions": int(df["region_id"].nunique()),
        "n_checkpoints": int(len(cps)),
        "n_changed_regions": int(report["changed"].sum()),
        "n_reevaluated_regions": int(len(region_models)),
        "elapsed_sec": round(time.time() - t0, 3),
    }
    (out_dir / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="outputs")
    ap.add_argument("--mode", default="cumulative",
                    choices=["cumulative", "per_batch", "first_batch"])
    ap.add_argument("--z-thresh", type=float, default=None)
    ap.add_argument("--zl-thresh", type=float, default=None)
    args = ap.parse_args()
    meta = run(args.data, args.out, args.mode, args.z_thresh, args.zl_thresh)
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
