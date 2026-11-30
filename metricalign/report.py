"""机器可读 JSON 报告与同目录人类可读摘要。"""

import json
import os

from .models import canonical


def write_report(report_path, bundle, incremental):
    os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
    payload = dict(bundle)
    payload["incremental"] = incremental
    with open(report_path, "wb") as handle:
        handle.write(canonical(payload))

    summary_path = report_path + ".txt"
    lines = []
    lines.append("多实验指标对齐与归因报告")
    lines.append("=" * 28)
    lines.append(f"实验数量: {len(bundle['experiments'])}")
    lines.append(
        "公共逻辑时间刻度点数: "
        f"{len(bundle['common_grid']['grid'])}"
    )
    lines.append("")
    lines.append("增量状态:")
    for key in (
        "changed_or_new",
        "removed",
        "dirty_data_versions",
        "reused_cached_experiments",
    ):
        lines.append(f"  {key}: {incremental.get(key)}")
    lines.append("")
    lines.append("降采样账目:")
    for experiment_id in sorted(bundle["downsampling"]):
        account = bundle["downsampling"][experiment_id]
        for channel, channel_account in sorted(account["channels"].items()):
            lines.append(
                f"  {experiment_id} {channel}: "
                f"{channel_account['kept_count']}/{channel_account['original_count']}"
                f" (budget={account['budget']}, overflow="
                f"{channel_account['budget_overflow']})"
            )
    lines.append("")
    lines.append("异常区间:")
    for experiment_id in sorted(bundle["anomalies"]):
        for anomaly in bundle["anomalies"][experiment_id]:
            lines.append(
                f"  {experiment_id} [{anomaly['type']}] "
                f"channel={anomaly['channel']} segment={anomaly['segment']} "
                f"step={anomaly['start_step']}..{anomaly['end_step']}"
            )
    lines.append("")
    lines.append("推荐排序:")
    for entry in bundle["ranking"]["overall_ranking"]:
        lines.append(
            f"  #{entry['rank']} {entry['experiment_id']} "
            f"version={entry['data_version']} "
            f"score={entry['composite_score']:.6f}"
        )
    for entry in bundle["ranking"]["excluded"]:
        lines.append(
            f"  EXCLUDED {entry['experiment_id']}: {entry['reason']} "
            f"missing={entry['missing_eval_count']}"
        )
    lines.append("")
    lines.append(
        f"同版本差异行数: {len(bundle['differences'])}; "
        f"跨版本切换差异行数: "
        f"{len(bundle['version_switch_differences'])}"
    )
    with open(summary_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return summary_path


def read_report(report_path):
    with open(report_path, "r", encoding="utf-8") as handle:
        return json.loads(handle.read())

