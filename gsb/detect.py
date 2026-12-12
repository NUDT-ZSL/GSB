"""赛区级变化检测。

核心思路：先对每个批次求全赛区全局中位数并做差分，消除批次级条件偏移
（如某批植被/水体整体抬高、测量口径变化），再按赛区与基准批次比较各特征
分布与标签率的残余位移。残余位移超过阈值即判定该赛区发生判定分布变化，
并记录触发的特征维度作为证据。

三种驱动模式：
- first_batch：仅用基准批次与首个后续批次判定；
- per_batch：每个批次单独与基准批次比较，结论一旦做出即锁定（不回撤）；
- cumulative：累积全部后续批次与基准批次比较，结论锁定（不回撤）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

FEATURES = ["relief", "vegetation", "water", "road", "contour"]
LABEL_SCALE = 0.05      # 标签率位移的固有容差
DEFAULT_Z = 0.45        # 特征位移阈值（以特征稳健标准差为单位）
DEFAULT_ZL = 1.5        # 标签率位移阈值


def _robust_sigma(s: pd.Series) -> float:
    iqr = s.quantile(0.75) - s.quantile(0.25)
    return float(max(iqr / 1.349, 1e-6))


def _zscores(df: pd.DataFrame, b0, sigma: dict, level_df: pd.DataFrame | None = None):
    """返回 (特征位移 z 值, 标签率位移 z 值)，索引均为 (region_id, batch)，已剔除基准批次。"""
    if level_df is None:
        level_df = df
    g = df.groupby(["region_id", "batch"])
    med = g[FEATURES].median()
    rate = g["label"].mean()
    n = g.size()
    # 全局批次水平只在判为干净的赛区上估计，避免变化赛区污染基准
    gm = level_df.groupby("batch")[FEATURES].median()
    grate = level_df.groupby("batch")["label"].mean()
    # 差分批次全局水平，消除批次级条件偏移
    rel = med.sub(gm, level="batch")
    rel_l = rate.sub(grate, level="batch")
    base = rel.xs(b0, level="batch")
    base_l = rel_l.xs(b0, level="batch")
    shift = rel.sub(base, level="region_id").drop(index=b0, level="batch", errors="ignore")
    shift_l = rel_l.sub(base_l, level="region_id").drop(index=b0, level="batch", errors="ignore")
    nn = n.reindex(shift.index).fillna(1.0).astype(float)
    # 小样本赛区/批次收缩，避免样本骤减批次引发误判
    shrink = np.sqrt(nn / (nn + 30.0))
    z = shift.div(pd.Series(sigma)).mul(shrink, axis=0)
    # 标签率位移按抽样标准误自适应放大容差
    se_l = 0.5 * np.sqrt(1.0 / nn + 1.0 / float(max(len(df), 1)))
    zl = shift_l / (LABEL_SCALE + se_l)
    return z, zl


def _triggers(z1: pd.DataFrame, zl1: pd.Series, z_thresh: float, zl_thresh: float):
    out = {}
    for rid in z1.index:
        dims = [f for f in FEATURES if abs(z1.loc[rid, f]) >= z_thresh]
        if abs(zl1.loc[rid]) >= zl_thresh:
            dims.append("label_rate")
        if dims:
            out[rid] = dims
    return out


def _detect_pass(df: pd.DataFrame, mode: str, z_thresh: float, zl_thresh: float,
                 level_mask=None):
    """单遍检测。level_mask 指定用于估计全局批次水平的行（干净赛区）。"""
    batches = sorted(df["batch"].unique())
    b0 = batches[0]
    sigma = {f: _robust_sigma(df[f]) for f in FEATURES}
    regions = sorted(df["region_id"].unique())
    level_df = df[level_mask] if level_mask is not None else None
    latched = {r: False for r in regions}
    decisions = {r: {} for r in regions}
    trigger_dims = {r: [] for r in regions}
    change_batch = {}
    evidence = {}
    final_z = final_zl = None

    def step(z1, zl1, t):
        trig = _triggers(z1, zl1, z_thresh, zl_thresh)
        for r in regions:
            newly = (r in trig) and not latched[r]
            latched[r] = latched[r] or (r in trig)   # 锁定：已判变化不回撤
            decisions[r][t] = latched[r]
            if newly:
                trigger_dims[r] = trig[r]
                change_batch[r] = t
                evidence[r] = {f: float(z1.loc[r, f]) for f in FEATURES}
                evidence[r]["label_rate"] = float(zl1.loc[r])

    if mode == "first_batch":
        sub = df[df["batch"].isin([b0, batches[1]])]
        lv = level_df[level_df["batch"].isin([b0, batches[1]])] if level_df is not None else None
        z, zl = _zscores(sub, b0, sigma, lv)
        z1, zl1 = z.xs(batches[1], level="batch"), zl.xs(batches[1], level="batch")
        step(z1, zl1, batches[1])
        final_z, final_zl = z1, zl1
    elif mode == "per_batch":
        z, zl = _zscores(df, b0, sigma, level_df)
        for t in batches[1:]:
            step(z.xs(t, level="batch"), zl.xs(t, level="batch"), t)
        final_z = z.xs(batches[-1], level="batch")
        final_zl = zl.xs(batches[-1], level="batch")
    elif mode == "cumulative":
        for t in batches[1:]:
            sub = df[df["batch"] <= t].copy()
            sub.loc[sub["batch"] != b0, "batch"] = -1
            lv = None
            if level_df is not None:
                lv = level_df[level_df["batch"] <= t].copy()
                lv.loc[lv["batch"] != b0, "batch"] = -1
            z, zl = _zscores(sub, b0, sigma, lv)
            step(z.xs(-1, level="batch"), zl.xs(-1, level="batch"), t)
        final_z = z.xs(-1, level="batch")
        final_zl = zl.xs(-1, level="batch")
    else:
        raise ValueError(f"unknown mode: {mode}")

    n_rows = df.groupby("region_id").size()
    rows = []
    for r in regions:
        src = evidence.get(r) or {**{f: float(final_z.loc[r, f]) for f in FEATURES},
                                  "label_rate": float(final_zl.loc[r])}
        row = {
            "region_id": r,
            "changed": int(latched[r]),
            "conclusion": "变化" if latched[r] else "未变化",
            "change_batch": change_batch.get(r, ""),
            "trigger_dims": ";".join(trigger_dims[r]),
            "n_rows": int(n_rows.get(r, 0)),
        }
        for f in FEATURES:
            row[f"z_{f}"] = round(src[f], 3)
        row["z_label"] = round(src["label_rate"], 3)
        rows.append(row)
    return pd.DataFrame(rows), decisions


def detect(df: pd.DataFrame, mode: str = "cumulative",
           z_thresh: float = DEFAULT_Z, zl_thresh: float = DEFAULT_ZL):
    """两遍检测：先以保守阈值找出疑似变化赛区，再在干净赛区上估计批次全局水平后正式判定。"""
    prelim, _ = _detect_pass(df, mode, 0.6, 1.5)
    clean = prelim.loc[prelim["changed"] == 0, "region_id"]
    mask = df["region_id"].isin(set(clean)) if len(clean) >= 5 else None
    return _detect_pass(df, mode, z_thresh, zl_thresh, level_mask=mask)


def precision_recall(report: pd.DataFrame, truth: pd.DataFrame):
    t = truth.set_index("region_id")["changed"].astype(int)
    m = report.set_index("region_id")["changed"].astype(int)
    tp = int(((m == 1) & (t == 1)).sum())
    fp = int(((m == 1) & (t == 0)).sum())
    fn = int(((m == 0) & (t == 1)).sum())
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return p, r


def calibrate(df: pd.DataFrame, truth: pd.DataFrame):
    """用人工变化真值标定阈值：在精确率与召回率的最小值最大的组合中取最优。"""
    best = None
    for zt in (0.30, 0.35, 0.40, 0.45, 0.50, 0.60):
        for zlt in (1.0, 1.25, 1.5, 1.75, 2.0):
            report, _ = detect(df, "cumulative", zt, zlt)
            p, r = precision_recall(report, truth)
            score = (min(p, r), p + r)
            if best is None or score > best[0]:
                best = (score, zt, zlt)
    return best[1], best[2]
