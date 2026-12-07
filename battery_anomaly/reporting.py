"""离线图表与 Markdown 汇总（matplotlib Agg 后端，无需显示环境）。"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from . import config
from .calibration import CalibrationArtifacts
from .decision import POLICIES, POLICY_LABELS, ThresholdSearch
from .modeling import ModelArtifacts, probability_histogram


def plot_roc(model_art: ModelArtifacts, path) -> None:
    fig, ax = plt.subplots(figsize=(6, 5))
    ax.plot(model_art.roc["fpr"], model_art.roc["tpr"], lw=2,
            label=f"holdout AUC={model_art.test_auc:.3f}")
    ax.plot([0, 1], [0, 1], "--", color="gray", lw=1)
    ax.set_xlabel("False Positive Rate")
    ax.set_ylabel("True Positive Rate")
    ax.set_title("ROC on hold-out cells")
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_probability_histogram(model_art: ModelArtifacts, labels: np.ndarray, path) -> None:
    hist = probability_histogram(model_art.raw_prob[model_art.test_idx],
                                 labels[model_art.test_idx])
    centers = [(r["bin_lo"] + r["bin_hi"]) / 2 for r in hist["rows"]]
    width = (hist["bins"][1] - hist["bins"][0]) * 0.8
    pos = [r["abnormal"] for r in hist["rows"]]
    neg = [r["normal"] for r in hist["rows"]]
    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.bar(centers, neg, width=width, label="normal", color="#4c72b0")
    ax.bar(centers, pos, width=width, bottom=neg, label="abnormal", color="#c44e52")
    ax.set_xlabel("raw anomaly probability")
    ax.set_ylabel("hold-out cell count")
    ax.set_title("Probability-stratified histogram (hold-out)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_calibration(calib: CalibrationArtifacts, path) -> None:
    def centers(table):
        return [(r["bin_lo"] + r["bin_hi"]) / 2 for r in table]

    fig, ax = plt.subplots(figsize=(6, 5))
    ax.plot([0, 1], [0, 1], "--", color="gray", lw=1, label="perfect calibration")
    ax.plot(centers(calib.raw_table),
            [r["observed_rate"] if not np.isnan(r["observed_rate"]) else np.nan
             for r in calib.raw_table], "o-", label="raw probabilities")
    ax.plot(centers(calib.cal_table),
            [r["observed_rate"] if not np.isnan(r["observed_rate"]) else np.nan
             for r in calib.cal_table], "s-", label="isotonic calibrated")
    knots_x = calib.calibrator.X_thresholds_
    knots_y = calib.calibrator.y_thresholds_
    ax.step(knots_x, knots_y, where="post", lw=1, alpha=0.4,
            label="isotonic mapping")
    ax.set_xlabel("mean predicted probability")
    ax.set_ylabel("observed anomaly rate")
    ax.set_title("Calibration curve on hold-out cells")
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_cost_grid(search: ThresholdSearch, path) -> None:
    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.plot(search.grid, search.grid_cost, lw=1.6, color="#55a868")
    ax.axvline(search.threshold, color="#c44e52", ls="--",
               label=f"optimal t={search.threshold:.3f}")
    ax.set_xlabel("decision threshold on calibrated probability")
    ax.set_ylabel("total expected cost")
    ax.set_title("Threshold grid search")
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def calibration_bias_df(calib: CalibrationArtifacts) -> pd.DataFrame:
    raw = pd.DataFrame(calib.raw_table).add_prefix("raw_")
    cal = pd.DataFrame(calib.cal_table).add_prefix("cal_")
    return pd.concat([raw, cal], axis=1)


def write_markdown_report(path, model_art: ModelArtifacts, calib: CalibrationArtifacts,
                          cost_search: ThresholdSearch, raw_cost_search: ThresholdSearch,
                          policy_frame: pd.DataFrame, ranking: pd.DataFrame,
                          comparison: pd.DataFrame, prep, n_cells: int) -> None:
    cm = cost_search.confusion
    counts = {p: int(policy_frame[f"{p}_decision"].sum()) for p in POLICIES}
    changes = comparison[comparison.change_source != "三口径一致"]
    lines = [
        f"# 批次 {config.BATCH_ID} 异常分流报告",
        "",
        "## 1. 模型证据",
        f"- 训练集 ROC AUC：{model_art.train_auc:.4f}",
        f"- 留出集 ROC AUC：{model_art.test_auc:.4f}",
        f"- 留出电池数：{model_art.test_idx.size}（训练 {model_art.train_idx.size}）",
        "",
        "## 2. 特征预处理",
        f"- 保留特征（稳定顺序）：{', '.join(prep.kept_features)}",
        f"- 近零方差回退特征：{', '.join(prep.near_zero) or '无'}",
        f"- 冗余剔除对：{', '.join(f'{p['dropped_feature']}<-{p['kept_feature']}' for p in prep.dropped_pairs) or '无'}",
        "",
        "## 3. 等渗校准",
        f"- 校准前 ECE/MCE：{calib.raw_ece:.4f} / {calib.raw_mce:.4f}",
        f"- 校准后 ECE/MCE：{calib.calibrated_ece:.4f} / {calib.calibrated_mce:.4f}",
        "- 处置阈值建议：期望代价按 p·C_FN 与 (1-p)·C_FP 线性加权，校准只改变概率的",
        "  数值尺度而不改变排序；固定 0.5 阈值在校准前后含义不同，应使用在**校准后概率**",
        "  上重新网格搜索得到的代价最优阈值，而非沿用 0.5。",
        "",
        "## 4. 代价最优判定（校准后概率）",
        f"- 最优阈值：{cost_search.threshold:.4f}",
        f"- 期望总代价：{cost_search.expected_total_cost:.2f}；按真值实现总代价：{cost_search.realized_total_cost:.2f}",
        f"- 混淆矩阵：TP={cm['tp']} FP={cm['fp']} FN={cm['fn']} TN={cm['tn']}",
        f"- 代价加权误检率：{cost_search.cw_fdr['cw_fdr']:.4f}；标准 FDR：{cost_search.cw_fdr['fdr']:.4f}",
        f"- 参考：未校准概率最优阈值 {raw_cost_search.threshold:.4f}，期望代价 {raw_cost_search.expected_total_cost:.2f}",
        "",
        "## 5. 送检排序与名单",
        "- 三种口径送检名单长度：" + "；".join(
            f"{POLICY_LABELS[p]}={counts[p]}" for p in POLICIES),
        "- 校准后概率排序前 10：" + ", ".join(
            f"{r.cell_id}({r.calibrated_prob:.3f})" for r in ranking.head(10).itertuples()),
        "",
        "## 6. 口径差异",
        f"- 存在分流变化的电池数：{len(changes)} / {n_cells}",
    ]
    if len(changes):
        lines.append("")
        lines.append("| cell_id | 真值 | 未校准0.5 | 校准0.5 | 代价最优 | 变化来源 |")
        lines.append("|---|---|---|---|---|---|")
        for r in changes.itertuples():
            lines.append(
                f"| {r.cell_id} | {r.true_label} | {r.raw_fixed_routing} | "
                f"{r.calibrated_fixed_routing} | {r.cost_optimal_routing} | {r.change_source} |")
    lines += [
        "",
        "## 7. 输出文件",
        "- `data/results/features.csv`：四项特征与缺失回退标记",
        "- `data/results/probabilities.csv`：原始/校准概率与三口径决策",
        "- `data/results/ranking.csv`：稳定送检排序",
        "- `data/results/calibration_bins.csv`：校准前后分箱偏差表",
        "- `data/results/cost_grid.csv`：阈值网格与期望代价",
        "- `data/results/battery_anomaly.sqlite`：SQLite 持久化库",
        "- `reports/`：ROC、概率直方图、校准曲线、代价网格四张图",
        "",
    ]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
