from __future__ import annotations

from typing import Any


DECISION_CN = {
    "direct_reuse": "可直接沿用",
    "retrain_required": "需按站重训",
    "unavailable": "暂不可用",
}


def _fmt(value: Any, digits: int = 4) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}"
    return str(value)


def render_diagnostics_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 区域空气监测网迁移裁决与诊断报告")
    lines.append("")
    lines.append(f"- 协议版本：`{summary.get('protocol_version')}`")
    lines.append(f"- 运行 ID：`{summary.get('run_id')}`")
    resource = summary.get("resource", {})
    lines.append(
        f"- 端到端分析耗时：{resource.get('elapsed_seconds')} 秒；"
        f"进程峰值 RSS：{resource.get('peak_rss_mib')} MiB"
    )
    source = summary.get("source", {})
    source_metrics = source.get("metrics", {})
    lines.append(
        f"- 源站留出集：macro-F1={_fmt(source_metrics.get('macro_f1'))}，"
        f"重度召回={_fmt(source_metrics.get('heavy_recall'))}，"
        f"模型版本=`{source.get('model_version')}`"
    )
    lines.append("")
    lines.append("## 站点裁决总表")
    lines.append("")
    lines.append(
        "| 站点 | 类型 | 标注量 | 裁决 | 既有 Macro-F1 / 重度召回 | 选定模型 Macro-F1 / 重度召回 | 偏移指数 | 最少标注估计 95% CI | 稀疏条件 |"
    )
    lines.append("|---|---|---:|---|---|---|---:|---|---|")
    for station in summary.get("stations", []):
        baseline = station.get("baseline_metrics", {})
        selected = station.get("selected_metrics", {})
        estimate = station.get("sample_estimate_strict", {})
        sparse = station.get("conditions", {}).get("sparse", {})
        shift = station.get("shift_report", {})
        annotation = station.get("annotation", {})
        ci = f"{estimate.get('minimum_training_samples_estimate')} [{estimate.get('ci_lower')}, {estimate.get('ci_upper')}]"
        sparse_text = f"{'通过' if sparse.get('pass') else '未通过'} H={_fmt(sparse.get('heavy_recall'), 3)} F1={_fmt(sparse.get('macro_f1'), 3)}"
        lines.append(
            f"| {station.get('station_id')} | {station.get('station_type')} | "
            f"{annotation.get('n_labeled_total')}（训练 {annotation.get('n_train')}/留出 {annotation.get('n_holdout')}） | "
            f"{station.get('decision_cn')} | "
            f"{_fmt(baseline.get('macro_f1'), 3)} / {_fmt(baseline.get('heavy_recall'), 3)} | "
            f"{_fmt(selected.get('macro_f1'), 3)} / {_fmt(selected.get('heavy_recall'), 3)} | "
            f"{_fmt(shift.get('shift_index'), 3)} | {ci} | {sparse_text} |"
        )
    lines.append("")
    lines.append("## 逐站可读诊断")
    lines.append("")
    for station in summary.get("stations", []):
        lines.append(station.get("diagnosis_text", "").rstrip())
        lines.append("")
        evidence = station.get("decision_evidence", [])
        if evidence:
            lines.append("**裁决依据：**")
            for item in evidence:
                lines.append(f"- {item}")
            lines.append("")

    lines.append("## 版本与回查")
    lines.append("")
    output_dir = summary.get("paths", {}).get("output_dir", "artifacts/air_migration")
    registry_path = summary.get("paths", {}).get("registry", f"{output_dir}/models/model_registry.sqlite3")
    lines.append(f"- 模型文件位于 `{output_dir}/models/<model_version>/`，每个版本包含 `model.npz`、`preprocessor.json` 与 `metadata.json`。")
    lines.append(f"- SQLite 台账 `{registry_path}` 的 `models` 与 `evaluations` 表支持按 `station_id` 和 `model_version` 回查。")
    lines.append("- `model_versions.json` 是同一台账的 JSON 快照；`class_metrics.csv`、`confusion_matrices.csv` 保存按站点与等级交叉的统计。")
    lines.append("")
    lines.append("## 数据与方法口径")
    lines.append("")
    lines.append("- 共有浓度、气象与共同校准列使用中位数插补、中位数中心、标准差缩放和缺失指示符；站点特有校准列只在所属工业站有非空值，按结构缺失和校准语义单独诊断。")
    lines.append("- 列集合在训练与留出评估间保持一致；学习曲线只改变训练标注子集，不削减固定留出集。")
    lines.append("- 偏移度量使用源站留出集分箱 PSI（含缺失箱）、标准化均值差和缺失率；校准字段差异包含覆盖率、系数中心、分位数与归一化偏移评分。")
    lines.append("- 样本量估计来自多档标注学习曲线与 bootstrap 95% 置信区间（CI）；档位一致性由 `bin_alignment_ok` 和 `bin_deviation` 校验。")
    lines.append("")
    return "\n".join(lines)
