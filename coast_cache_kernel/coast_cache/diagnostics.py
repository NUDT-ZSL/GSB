"""一致性差异诊断视图：按区域编码列出缓存键、版本、最近命中与等级比对。"""

from __future__ import annotations

import csv
import os
from typing import Any

from .spec import LEVEL_LABELS, write_json


def build_diagnostic_view(
    request_rows: list[dict[str, Any]],
    key_index: dict[str, Any],
    final_versions: dict[str, str],
    resident_keys: set[str],
) -> dict[str, Any]:
    """聚合逐请求日志，生成每个缓存键的诊断行。"""
    latest_hit: dict[str, dict[str, Any]] = {}
    hit_totals: dict[str, int] = {}
    divergence_totals: dict[str, int] = {}
    latest_divergence: dict[str, dict[str, Any]] = {}

    for row in request_rows:
        key = row["cache_key"]
        if row.get("cache_hit"):
            hit_totals[key] = hit_totals.get(key, 0) + 1
            latest_hit[key] = row
        if row.get("business_code") == "E_DIVERGE":
            divergence_totals[key] = divergence_totals.get(key, 0) + 1
            divergence_obj = row.get("divergence")
            latest_divergence[key] = divergence_obj if isinstance(divergence_obj, dict) else row

    rows: list[dict[str, Any]] = []
    for key in sorted(key_index, key=lambda item: (key_index[item].region_code, item)):
        info = key_index[key]
        last_hit_row = latest_hit.get(key)
        divergence_count = divergence_totals.get(key, 0)
        current_version = final_versions.get(info.region_code)
        version_is_current = info.model_version == current_version
        still_resident = key in resident_keys

        if divergence_count > 0:
            status = "DIVERGED"
        elif not version_is_current:
            status = "RETIRED_VERSION_KEY"
        else:
            status = "CONSISTENT"

        if still_resident and not version_is_current:
            action = "FULL_CLEAR_REQUIRED: 仍有旧版本归属条目驻留"
        elif divergence_count > 0 and version_is_current:
            action = "TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测"
        elif divergence_count > 0 and not version_is_current:
            action = "NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除"
        elif not version_is_current:
            action = "NO_ACTION: 旧版本键已退役"
        else:
            action = "KEEP: 一致且为当前版本"

        latest_div = latest_divergence.get(key)
        rows.append(
            {
                "region_code": info.region_code,
                "cache_key": key,
                "key_hash": info.key_hash,
                "model_version": info.model_version,
                "final_active_version": current_version,
                "version_is_current": version_is_current,
                "still_resident_at_end": still_resident,
                "first_seen_request_id": info.first_request_id,
                "first_seen_terminal": info.first_terminal_id,
                "first_seen_at": info.first_seen_at,
                "first_seen_iso": info.first_seen_iso,
                "request_count": info.request_count,
                "hit_count": hit_totals.get(key, 0),
                "last_hit_at": last_hit_row["timestamp"] if last_hit_row else None,
                "last_hit_iso": last_hit_row["time_iso"] if last_hit_row else None,
                "last_hit_request_id": last_hit_row["request_id"] if last_hit_row else None,
                "last_hit_terminal": last_hit_row["terminal_id"] if last_hit_row else None,
                "last_hit_cache_level": (
                    last_hit_row["cache_returned_level"] if last_hit_row else None
                ),
                "last_hit_cache_level_label": (
                    LEVEL_LABELS[last_hit_row["cache_returned_level"]] if last_hit_row else None
                ),
                "last_hit_direct_level": (
                    last_hit_row["direct_level"] if last_hit_row else None
                ),
                "last_hit_direct_level_label": (
                    LEVEL_LABELS[last_hit_row["direct_level"]] if last_hit_row else None
                ),
                "divergence_count": divergence_count,
                "latest_divergence_request_id": (
                    (latest_div.get("recorded_at_request_id") or latest_div.get("request_id"))
                    if latest_div else None
                ),
                "latest_divergence_cache_level": (
                    latest_div.get("cache_level") if latest_div else None
                ),
                "latest_divergence_direct_level": (
                    latest_div.get("direct_level") if latest_div else None
                ),
                "status": status,
                "suggested_action": action,
            }
        )

    diverged_regions = sorted({row["region_code"] for row in rows if row["divergence_count"] > 0})
    stale_resident = [
        row for row in rows if row["still_resident_at_end"] and not row["version_is_current"]
    ]
    current_diverged_regions = sorted(
        {row["region_code"] for row in rows
         if row["divergence_count"] > 0 and row["version_is_current"]}
    )

    if stale_resident:
        clear_scope = "FULL_CACHE_CLEAR"
        decision = "发现仍驻留的旧版本归属条目，必须整体清空缓存并排查失效链路"
    elif current_diverged_regions:
        clear_scope = "TARGETED_REGION_CLEAR"
        decision = (
            f"当前版本存在 E_DIVERGE 差异区域 {current_diverged_regions}，"
            "建议按区域定向清缓存并核对观测/模型；旧版本差异键已随版本切换退役"
        )
    elif diverged_regions:
        clear_scope = "NO_CLEAR_ONLY_AUDIT"
        decision = f"差异均来自已退役版本区域 {diverged_regions}，无需清空当前缓存"
    else:
        clear_scope = "NO_CLEAR_NEEDED"
        decision = "缓存与直接推理全部一致，且无旧版本残留，无需清空缓存"

    return {
        "generated_view": "consistency_diagnostic",
        "row_count": len(rows),
        "diverged_regions": diverged_regions,
        "current_version_diverged_regions": current_diverged_regions,
        "stale_resident_keys": [row["cache_key"] for row in stale_resident],
        "clear_scope": clear_scope,
        "ops_decision": decision,
        "rows": rows,
    }


def write_diagnostic_outputs(view: dict[str, Any], output_dir: str) -> None:
    write_json(os.path.join(output_dir, "diagnostics_view.json"), view)

    csv_path = os.path.join(output_dir, "diagnostics_view.csv")
    columns = [
        "region_code", "cache_key", "key_hash", "model_version", "final_active_version",
        "version_is_current", "still_resident_at_end", "first_seen_request_id",
        "first_seen_terminal", "first_seen_iso", "request_count", "hit_count",
        "last_hit_iso", "last_hit_request_id", "last_hit_terminal",
        "last_hit_cache_level", "last_hit_cache_level_label",
        "last_hit_direct_level", "last_hit_direct_level_label",
        "divergence_count", "latest_divergence_request_id",
        "latest_divergence_cache_level", "latest_divergence_direct_level",
        "status", "suggested_action",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in view["rows"]:
            writer.writerow(row)

    md_lines = [
        "# 一致性差异诊断视图",
        "",
        f"- 缓存键行数: {view['row_count']}",
        f"- 出现 E_DIVERGE 的区域: {', '.join(view['diverged_regions']) or '无'}",
        f"- 当前版本仍有差异的区域: {', '.join(view['current_version_diverged_regions']) or '无'}",
        f"- 结束时仍驻留的旧版本键: {len(view['stale_resident_keys'])}",
        f"- 运维判定: **{view['clear_scope']}** — {view['ops_decision']}",
        "",
        "| 区域 | 缓存键 | 模型版本 | 当前版本 | 最近命中时刻 | 缓存等级 | 直接推理等级 | 差异数 | 状态 | 建议动作 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in view["rows"]:
        md_lines.append(
            "| {region} | `{key}` | {version} | {current} | {last_hit} | {cache_level} | "
            "{direct_level} | {divs} | {status} | {action} |".format(
                region=row["region_code"],
                key=row["cache_key"],
                version=row["model_version"],
                current="是" if row["version_is_current"] else "否",
                last_hit=row["last_hit_iso"] or "-",
                cache_level=(
                    f"{row['last_hit_cache_level']} {row['last_hit_cache_level_label'] or ''}".strip()
                    if row["last_hit_cache_level"] is not None else "-"
                ),
                direct_level=(
                    f"{row['last_hit_direct_level']} {row['last_hit_direct_level_label'] or ''}".strip()
                    if row["last_hit_direct_level"] is not None else "-"
                ),
                divs=row["divergence_count"],
                status=row["status"],
                action=row["suggested_action"],
            )
        )
    md_lines.extend(["", "## 清空范围判定", "", f"{view['ops_decision']}", ""])

    divergence_rows = [row for row in view["rows"] if row["divergence_count"] > 0]
    if divergence_rows:
        md_lines.extend([
            "## E_DIVERGE 差异明细（每个键最近一次）",
            "",
            "| 区域 | 缓存键 | 所属版本 | 最近差异请求 | 缓存等级 | 直接推理等级 | 累计差异数 | 处置 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for row in divergence_rows:
            md_lines.append(
                "| {region} | `{key}` | {version} | {req} | L{cache} {cache_label} | "
                "L{direct} {direct_label} | {count} | {action} |".format(
                    region=row["region_code"],
                    key=row["cache_key"],
                    version=row["model_version"],
                    req=row["latest_divergence_request_id"] or "-",
                    cache=row["latest_divergence_cache_level"],
                    cache_label=LEVEL_LABELS.get(row["latest_divergence_cache_level"], "")
                    if row["latest_divergence_cache_level"] is not None else "",
                    direct=row["latest_divergence_direct_level"],
                    direct_label=LEVEL_LABELS.get(row["latest_divergence_direct_level"], "")
                    if row["latest_divergence_direct_level"] is not None else "",
                    count=row["divergence_count"],
                    action=row["suggested_action"],
                )
            )
        md_lines.append("")
    with open(os.path.join(output_dir, "diagnostics_view.md"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(md_lines))
