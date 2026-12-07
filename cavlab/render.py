"""控制台/文本报表渲染与 CSV 表格导出。"""

from __future__ import annotations

import csv
import unicodedata
from pathlib import Path
from typing import Any


def disp_width(text: str) -> int:
    """按终端显示宽度计算（东亚宽字符记 2）。"""
    width = 0
    for char in str(text):
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def pad_text(text: Any, width: int, align: str = "left") -> str:
    text = "" if text is None else str(text)
    gap = max(0, width - disp_width(text))
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def format_table(headers: list[str], rows: list[list[Any]], aligns: list[str] | None = None) -> str:
    """渲染带边框的等宽文本表。"""
    aligns = aligns or ["left"] * len(headers)
    string_rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [disp_width(header) for header in headers]
    for row in string_rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], disp_width(cell))
    widths = [min(width, 48) for width in widths]

    def clip(cell: str, width: int) -> str:
        if disp_width(cell) <= width:
            return cell
        clipped = ""
        used = 0
        for char in cell:
            char_width = 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
            if used + char_width > width - 1:
                break
            clipped += char
            used += char_width
        return clipped + "…"

    def render_line(cells: list[str]) -> str:
        return "| " + " | ".join(pad_text(clip(cell, widths[i]), widths[i], aligns[i])
                                 for i, cell in enumerate(cells)) + " |"

    separator = "+-" + "-+-".join("-" * width for width in widths) + "-+"
    lines = [separator, render_line(headers), separator]
    for row in string_rows:
        lines.append(render_line(row))
    lines.append(separator)
    return "\n".join(lines)


def fmt_ratio(value: float | None) -> str:
    if value is None:
        return "SILENT"
    return f"{value * 100:6.2f}%"


def fmt_float(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        return value
    return f"{float(value):.{digits}f}"


def loading_rows(loading: dict[str, Any]) -> list[list[Any]]:
    rows = []
    for row in loading["rows"]:
        rows.append([
            row["point_id"], row["condition_name"], row["channel_id"],
            Path(row["file"]).name,
            fmt_float(row["fs_hz"], 0), fmt_float(row["n_samples"], 0),
            row["status"], ",".join(row["reason_codes"]) or "-",
        ])
    return rows


def point_load_rows(loading: dict[str, Any]) -> list[list[Any]]:
    rows = []
    for entry in loading.get("point_load_table", []):
        rows.append([
            entry["point_id"], entry.get("point_name", ""), entry["files"],
            entry["ok_files"], entry["rejected_files"],
            ",".join(str(channel) for channel in entry.get("channels", [])),
            len(entry.get("conditions", [])),
            ",".join(entry.get("reason_codes", [])) or "-",
        ])
    return rows


def anomaly_rows(loading: dict[str, Any]) -> list[list[Any]]:
    rows = []
    for row in loading["anomalies"]:
        rows.append([
            row["point_id"], row["point_name"] or "-", row["condition_name"],
            row["record_id"], row["channel_id"], Path(row["file"]).name,
            ",".join(row["reason_codes"]), row["reason_text"],
        ])
    return rows


def ratio_matrix_rows(keys: list[dict[str, Any]]) -> list[list[Any]]:
    rows = []
    for key in keys:
        rows.append([
            key["point_id"], key["condition_name"],
            *[fmt_ratio(value) for value in key["ratios"]],
            fmt_float(key["main_freq_refined_hz"], 2),
            key["match"]["decision"],
        ])
    return rows


def sequence_rows(keys: list[dict[str, Any]]) -> list[list[Any]]:
    rows = []
    for key in keys:
        for index, band_id in enumerate(key["band_ids"]):
            ratio = key["ratios"][index]
            rows.append([
                key["point_id"], key["condition_name"], band_id,
                key["band_names"][index],
                f"{key['band_energies'][index]:.6e}",
                "SILENT" if ratio is None else f"{ratio:.6f}",
            ])
    return rows


def refine_rows(keys: list[dict[str, Any]]) -> list[list[Any]]:
    rows = []
    for key in keys:
        ref = key["refine"]
        crossing = ref.get("boundary_crossing") or {}
        rows.append([
            key["point_id"], key["condition_name"], key["representative_channel_id"],
            fmt_float(ref["coarse_freq_hz"], 2),
            fmt_float(ref["f_zero_pad_hz"], 2),
            fmt_float(ref["f_refined_hz"], 3),
            fmt_float(ref["delta_vs_coarse_hz"], 3),
            fmt_float(ref["residual_vs_zeropad_hz"], 4),
            ref["zero_pad_factor"],
            f"{ref['window_correction_coef']:.5f}",
            "是" if ref.get("phase_diff_applied") else "否",
            crossing.get("nearest_edge_id", "-"),
            f"{crossing.get('boundary_energy', 0.0):.3e}",
        ])
    return rows


def match_rows(keys: list[dict[str, Any]]) -> list[list[Any]]:
    rows = []
    for key in keys:
        match = key["match"]
        for rank, candidate in enumerate(match["ranking"], start=1):
            score = candidate["score"]
            rows.append([
                key["point_id"], key["condition_name"],
                match["decision"] if rank == 1 else "",
                rank, candidate["template_id"], candidate["grade_name"],
                "-" if score is None else f"{score:.4f}",
                "-" if candidate.get("cosine_similarity") is None else f"{candidate['cosine_similarity']:.4f}",
                ",".join(candidate.get("reason_band_ids", [])) or "-",
            ])
    return rows


def render_run_report(meta: dict[str, Any], loading: dict[str, Any],
                      segments: list[dict[str, Any]], keys: list[dict[str, Any]],
                      templates: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("=" * 100)
    lines.append(f"cavlab 空蚀振动分析报告  run_id={meta['run_id']}  kind={meta.get('kind', 'field')}")
    lines.append(f"生成时间(UTC): {meta['created_at_utc']}   种子: {meta.get('seed')}   配置SHA256: {meta.get('config_sha256','')[:16]}")
    counts = meta["counts"]
    lines.append(
        f"波形文件 {counts['waveform_files']} 个：通过 {counts['ok_files']}，"
        f"异常 {counts['rejected_files']}；分析段 {counts['segments_analyzed']}；测点工况键 {counts['point_condition_keys']}"
    )
    lines.append("=" * 100)

    lines.append("\n[1] 逐测点装载表")
    lines.append(format_table(
        ["测点", "测点名称", "文件数", "通过", "异常", "通道编号", "工况数", "原因码"],
        point_load_rows(loading),
        aligns=["left", "left", "right", "right", "right", "left", "right", "left"],
    ))
    lines.append("\n[1.1] 逐波形文件装载校验明细")
    lines.append(format_table(
        ["测点", "工况", "通道", "文件", "采样率Hz", "样点数", "状态", "原因码"],
        loading_rows(loading),
        aligns=["left", "left", "right", "left", "right", "right", "center", "left"],
    ))

    lines.append("\n[2] 异常波形清单（带测点/工况/失败原因码）")
    if loading["anomalies"]:
        lines.append(format_table(
            ["测点", "测点名称", "工况名称", "记录组", "通道", "文件", "原因码", "说明"],
            anomaly_rows(loading),
        ))
    else:
        lines.append("无异常波形。")

    band_headers = ["测点", "工况"] + [band["band_id"] for band in templates["bands"]] + ["细化主频Hz", "匹配判定"]
    lines.append("\n[3] 逐测点逐工况频带能量占比矩阵（SILENT=静默门限约定标记，不输出零占比）")
    lines.append(format_table(band_headers, ratio_matrix_rows(keys)))

    lines.append("\n[4] 逐测点频带能量序列（长表）")
    lines.append(format_table(
        ["测点", "工况", "频带", "频带名称", "频带能量(DFT功率和)", "能量占比"],
        sequence_rows(keys),
    ))

    lines.append("\n[5] 主频细化与频带边界能量（补零倍数/窗修正系数/校正残差）")
    lines.append(format_table(
        ["测点", "工况", "代表通道", "粗主频", "补零峰", "细化主频", "校正差", "对补零残差",
         "补零倍数", "窗修正系数", "相位差", "最近边界", "边界能量"],
        refine_rows(keys),
        aligns=["left", "left", "right", "right", "right", "right", "right", "right",
                "center", "right", "center", "left", "right"],
    ))

    lines.append("\n[6] 形态模板匹配评分与等级候选排序（含入选理由频带）")
    lines.append(format_table(
        ["测点", "工况", "最终判定", "排序", "模板", "形态/等级", "得分", "余弦", "理由频带"],
        match_rows(keys),
    ))
    lines.append("\n说明：得分=余弦形状相似度×频带覆盖置信度；最高得分低于判定下限时判定为 UNDETERMINED（无法判定）。")
    return "\n".join(lines) + "\n"


def write_csv_exports(run_dir: str | Path, loading: dict[str, Any],
                      keys: list[dict[str, Any]]) -> list[Path]:
    run_dir = Path(run_dir)
    exports = []

    def write_csv(name: str, headers: list[str], rows: list[list[Any]]) -> Path:
        path = run_dir / name
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            writer.writerows(rows)
        exports.append(path)
        return path

    write_csv("point_load_table.csv",
              ["point_id", "point_name", "files", "ok_files", "rejected_files",
               "channels", "condition_count", "reason_codes"],
              [[entry["point_id"], entry.get("point_name", ""), entry["files"],
                entry["ok_files"], entry["rejected_files"],
                ";".join(str(channel) for channel in entry.get("channels", [])),
                len(entry.get("conditions", [])),
                ";".join(entry.get("reason_codes", []))]
               for entry in loading.get("point_load_table", [])])

    write_csv("loading_table.csv",
              ["point_id", "point_name", "condition_code", "condition_name", "record_id",
               "channel_id", "file", "fs_hz", "n_samples", "duration_s", "status",
               "reason_codes", "reason_text"],
              [[row["point_id"], row.get("point_name", ""), row["condition_code"],
                row["condition_name"], row["record_id"], row["channel_id"], row["file"],
                row["fs_hz"], row["n_samples"], row["duration_s"], row["status"],
                ";".join(row["reason_codes"]), row["reason_text"]] for row in loading["rows"]])

    write_csv("anomalies.csv",
              ["point_id", "point_name", "condition_code", "condition_name", "record_id",
               "channel_id", "file", "reason_codes", "reason_text"],
              [[row["point_id"], row.get("point_name", ""), row["condition_code"],
                row["condition_name"], row["record_id"], row["channel_id"], row["file"],
                ";".join(row["reason_codes"]), row["reason_text"]] for row in loading["anomalies"]])

    write_csv("band_energy_sequence.csv",
              ["point_id", "condition_code", "band_id", "band_name", "band_energy",
               "total_energy", "ratio", "silent"],
              [[key["point_id"], key["condition_code"], band_id, key["band_names"][i],
                key["band_energies"][i], key["total_energy"],
                "SILENT" if key["ratios"][i] is None else key["ratios"][i],
                key["silent"]] for key in keys for i, band_id in enumerate(key["band_ids"])])

    ratio_headers = [f"{band_id}_ratio" for band_id in (keys[0]["band_ids"] if keys else [])]
    write_csv("band_ratio_matrix.csv",
              ["point_id", "condition_code", "condition_name", *ratio_headers,
               "main_coarse_hz", "main_refined_hz", "decision"],
              [[key["point_id"], key["condition_code"], key["condition_name"],
                *["SILENT" if value is None else round(value, 8) for value in key["ratios"]],
                key["main_freq_coarse_hz"], key["main_freq_refined_hz"],
                key["match"]["decision"]] for key in keys])

    write_csv("refine_table.csv",
              ["point_id", "condition_code", "representative_channel_id", "coarse_freq_hz",
               "zero_pad_peak_hz", "refined_freq_hz", "delta_vs_coarse_hz",
               "residual_vs_zeropad_hz", "zero_pad_factor", "window_correction_coef",
               "phase_diff_applied", "companion_frame_index", "shift_samples",
               "nearest_edge_id", "nearest_edge_hz", "boundary_energy",
               "energy_side_low", "energy_side_high"],
              [[key["point_id"], key["condition_code"], key["representative_channel_id"],
                key["refine"]["coarse_freq_hz"], key["refine"]["f_zero_pad_hz"],
                key["refine"]["f_refined_hz"], key["refine"]["delta_vs_coarse_hz"],
                key["refine"]["residual_vs_zeropad_hz"], key["refine"]["zero_pad_factor"],
                key["refine"]["window_correction_coef"], key["refine"]["phase_diff_applied"],
                key["refine"].get("companion_frame_index"), key["refine"].get("shift_samples"),
                (key["refine"].get("boundary_crossing") or {}).get("nearest_edge_id"),
                (key["refine"].get("boundary_crossing") or {}).get("nearest_edge_hz"),
                (key["refine"].get("boundary_crossing") or {}).get("boundary_energy"),
                (key["refine"].get("boundary_crossing") or {}).get("energy_on_low_side"),
                (key["refine"].get("boundary_crossing") or {}).get("energy_on_high_side")]
               for key in keys])

    write_csv("match_ranking.csv",
              ["point_id", "condition_code", "final_decision", "rank", "template_id",
               "template_name", "grade", "score", "cosine_similarity", "coverage_confidence",
               "reason_band_ids"],
              [[key["point_id"], key["condition_code"], key["match"]["decision"], rank,
                candidate["template_id"], candidate["template_name"], candidate["grade"],
                candidate["score"], candidate.get("cosine_similarity"),
                candidate.get("coverage_confidence"),
                ";".join(candidate.get("reason_band_ids", []))]
               for key in keys for rank, candidate in enumerate(key["match"]["ranking"], start=1)])
    return exports
