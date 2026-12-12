"""生成模拟输入数据，复现题述赛季中段场景：

- 赛区特征样本表 features.csv（含可达性标签列）
- 批次划分与巡查条件说明 batches.csv（含全局偏移/样本骤减/时段异常批次）
- 人工复核可达性标注 manual_labels.csv（独立于特征表）
- 人工变化真值 change_truth.csv
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

FEATURES = ["relief", "vegetation", "water", "road", "contour"]
LABEL_W = {"relief": -2.0, "vegetation": -1.9, "water": -2.3, "road": 1.7, "contour": -1.5}
ROW_NOISE = 0.35


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def generate(out_dir, seed=42, n_regions=24, n_batches=6):
    rng = np.random.default_rng(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    regions = [f"R{i:02d}" for i in range(n_regions)]
    small_region = regions[0]          # 样本量最小的赛区
    reduced_region = regions[5]        # 某批次样本骤减的赛区
    reduced_batch = 2
    offset_batch = 3                   # 植被/水体整体偏移批次（条件偏移，非真变化）
    span_batch = 4                     # 巡查时段跨度异常批次

    region_base = {f: rng.normal(0.0, 1.0, n_regions) for f in FEATURES}
    intercept = rng.normal(0.2, 0.3, n_regions)

    cp_counts = {r: (8 if r == small_region else int(rng.integers(45, 66))) for r in regions}
    cp_offset = {}
    for r in regions:
        for j in range(cp_counts[r]):
            cp_offset[f"{r}-CP{j:03d}"] = {f: rng.normal(0.0, 0.7) for f in FEATURES}

    # ---- 真实变化：9 个赛区，全部自批次 1 起（赛季前半段已开始），其中 4 个渐变 ----
    changed_regions = list(rng.choice(regions[1:], size=9, replace=False))
    change_info = {}
    for i, r in enumerate(changed_regions):
        gradual = i >= 5
        dims = ["vegetation", "water"]
        if rng.random() < 0.6:
            dims.append(str(rng.choice(["relief", "road", "contour"])))
        shifts = {}
        for d in dims:
            sign = 1.0 if d in ("vegetation", "water", "road") else -1.0
            shifts[d] = sign * float(rng.uniform(1.2, 1.8))
        change_info[r] = dict(
            change_batch=1,
            gradual=gradual,
            dims=dims,
            shifts=shifts,
            logit_shift=float(rng.uniform(3.0, 4.0)),
        )

    def change_frac(info, t):
        if t < info["change_batch"]:
            return 0.0
        if not info["gradual"]:
            return 1.0
        # 渐变：起始批次已达 55%，之后线性爬升至 100%
        span = max(1, n_batches - 1 - info["change_batch"])
        return min(1.0, 0.55 + 0.45 * (t - info["change_batch"]) / span)

    batch_rows = []
    for t in range(n_batches):
        cond = "normal"
        if t == offset_batch:
            cond = "global_offset:vegetation+1.0,water+0.7"
        elif t == span_batch:
            cond = "abnormal_patrol_span"
        elif t == reduced_batch:
            cond = f"reduced_sample:{reduced_region}"
        batch_rows.append({"batch": t, "condition": cond})

    w = np.array([LABEL_W[f] for f in FEATURES])
    recs = []
    cp_p_final = {}
    for ri, r in enumerate(regions):
        info = change_info.get(r)
        cids = [f"{r}-CP{j:03d}" for j in range(cp_counts[r])]
        offs = np.array([[cp_offset[c][f] for f in FEATURES] for c in cids])
        base = np.array([region_base[f][ri] for f in FEATURES])
        for t in range(n_batches):
            frac = change_frac(info, t) if info else 0.0
            n_samples = rng.integers(6, 11, size=len(cids))
            if r == reduced_region and t == reduced_batch:
                n_samples = np.where(rng.random(len(cids)) < 0.12, 1, 0)
            shift_vec = np.zeros(len(FEATURES))
            logit_shift = 0.0
            if info and frac > 0:
                for d, s in info["shifts"].items():
                    shift_vec[FEATURES.index(d)] = s * frac
                logit_shift = info["logit_shift"] * frac
            cond_offset = np.zeros(len(FEATURES))
            if t == offset_batch:
                cond_offset[FEATURES.index("vegetation")] = 1.0
                cond_offset[FEATURES.index("water")] = 0.7
            mean_feat = base + offs + shift_vec + cond_offset
            # 标签只受真实地貌影响，不受批次测量条件偏移影响
            logit = intercept[ri] + (base + offs + shift_vec) @ w + logit_shift
            p = _sigmoid(logit)
            if t == n_batches - 1:
                for c, pp in zip(cids, p):
                    cp_p_final[c] = float(pp)
            for ci, cid in enumerate(cids):
                k = int(n_samples[ci])
                if k == 0:
                    continue
                feat = mean_feat[ci] + rng.normal(0, ROW_NOISE, size=(k, len(FEATURES)))
                if t == span_batch:
                    hours = rng.uniform(0, 24, size=k)
                else:
                    hours = np.clip(rng.normal(12, 2.5, size=k), 6, 20)
                labels = (rng.random(k) < p[ci]).astype(int)
                for a in range(k):
                    recs.append((cid, r, t, *feat[a], hours[a], int(labels[a])))

    df = pd.DataFrame(recs, columns=["checkpoint_id", "region_id", "batch", *FEATURES, "patrol_hour", "label"])
    df.to_csv(out / "features.csv", index=False)

    manual = []
    for cid, pf in cp_p_final.items():
        manual.append({
            "checkpoint_id": cid,
            "manual_label": int(rng.random() < pf),
            "verified": int(rng.random() < 0.9),
        })
    pd.DataFrame(manual).to_csv(out / "manual_labels.csv", index=False)

    truth = []
    for r in regions:
        info = change_info.get(r)
        truth.append({
            "region_id": r,
            "changed": int(info is not None),
            "change_batch": info["change_batch"] if info else "",
            "changed_dims": ";".join(info["dims"]) if info else "",
        })
    pd.DataFrame(truth).to_csv(out / "change_truth.csv", index=False)
    pd.DataFrame(batch_rows).to_csv(out / "batches.csv", index=False)

    meta = {
        "seed": seed, "n_regions": n_regions, "n_batches": n_batches,
        "n_rows": int(len(df)), "small_region": small_region,
        "reduced_region": reduced_region, "reduced_batch": reduced_batch,
        "offset_batch": offset_batch, "span_batch": span_batch,
        "changed_regions": sorted(changed_regions),
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    return meta


if __name__ == "__main__":
    m = generate(Path(__file__).resolve().parent.parent / "data")
    print(json.dumps(m, ensure_ascii=False, indent=2))
