"""Per-round SVG and HTML diagnostic views."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .audio import Recording, read_wav


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _x_for_sample(sample: int, start: int, end: int, x0: int, x1: int) -> float:
    if end <= start:
        return float(x0)
    return x0 + (sample - start) * (x1 - x0) / (end - start)


def _waveform_polygon(
    samples: list[int],
    start: int,
    end: int,
    x0: int,
    x1: int,
    center: int,
    half_height: int,
    scale_peak: float | None = None,
) -> str:
    width = max(1, x1 - x0)
    counts = [0] * width
    minimum = [0.0] * width
    maximum = [0.0] * width
    span = max(1, end - start)
    for sample_index in range(start, end):
        column = min(width - 1, int((sample_index - start) * width / span))
        value = float(samples[sample_index])
        if counts[column] == 0:
            minimum[column] = value
            maximum[column] = value
        else:
            minimum[column] = min(minimum[column], value)
            maximum[column] = max(maximum[column], value)
        counts[column] += 1
    peak = scale_peak if scale_peak is not None else max(
        1.0,
        max(abs(value) for value in minimum + maximum),
    )
    scale = half_height / peak
    lower_points = []
    upper_points = []
    for column in range(width):
        x = x0 + column
        lower_points.append(f"{x},{center + minimum[column] * scale:.2f}")
        upper_points.append(f"{x},{center + maximum[column] * scale:.2f}")
    points = lower_points + list(reversed(upper_points))
    return " ".join(points)


def _waveform_scale(samples: list[int], start: int, end: int) -> float:
    peak = max((abs(value) for value in samples[start:end]), default=1)
    return max(1, peak)


def _wrap_reasons(reasons: list[dict[str, Any]], width: int = 92) -> list[str]:
    lines: list[str] = []
    for reason in reasons:
        text = f"{reason.get('code', 'REASON')}: {reason.get('message', '')}"
        if len(text) <= width:
            lines.append(text)
            continue
        while len(text) > width:
            split = text.rfind(" ", 0, width)
            if split < width // 2:
                split = width
            lines.append(text[:split])
            text = text[split:].lstrip()
        if text:
            lines.append(text)
    return lines


def _render_round_svg(
    file_result: dict[str, Any],
    round_result: dict[str, Any],
    original: Recording,
    repaired: Recording,
) -> str:
    round_start = int(round_result["start_sample"])
    round_end = int(round_result["end_sample"])
    sample_rate = original.sample_rate
    quality = round_result.get("quality") or {}
    failed = quality.get("status") == "fail" or round_result.get("status") == "error"
    reasons = quality.get("reasons", [])
    if round_result.get("status") == "error":
        reasons = [round_result.get("error", {})]
    header_color = "#b42318" if failed else "#067647"
    panel_color = "#fff1f0" if failed else "#f0fdf4"
    width = 1240
    height = 460
    x0 = 72
    x1 = 1188
    original_center = 118
    repaired_center = 292
    half_height = 62
    original_mono = original.mono()
    repaired_mono = repaired.mono()
    shared_scale = max(
        _waveform_scale(original_mono, round_start, round_end),
        _waveform_scale(repaired_mono, round_start, round_end),
    )
    original_polygon = _waveform_polygon(
        original_mono,
        round_start,
        round_end,
        x0,
        x1,
        original_center,
        half_height,
        shared_scale,
    )
    repaired_polygon = _waveform_polygon(
        repaired_mono,
        round_start,
        round_end,
        x0,
        x1,
        repaired_center,
        half_height,
        shared_scale,
    )
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{panel_color}"/>',
        f'<text x="24" y="34" font-family="sans-serif" font-size="22" font-weight="700" fill="{header_color}">'
        f'{_escape(file_result.get("file_id"))} / {_escape(round_result.get("round_id"))} '
        f'({_escape(round_result.get("speaker"))}) — {_escape("未达标" if failed else "达标")}</text>',
        f'<text x="24" y="59" font-family="sans-serif" font-size="13" fill="#344054">'
        f'samples [{round_start}, {round_end}) · '
        f'{round_start / sample_rate:.3f}s–{round_end / sample_rate:.3f}s · '
        f'waveform scale ±{shared_scale:g}</text>',
    ]
    reason_y = 384
    reason_lines = _wrap_reasons(reasons)[:4]
    for index, reason_line in enumerate(reason_lines):
        parts.append(
            f'<text x="24" y="{reason_y + index * 15}" '
            f'font-family="sans-serif" font-size="12" fill="#b42318">{_escape(reason_line)}</text>'
        )
    for center, label in ((original_center, "原始"), (repaired_center, "修复后")):
        parts.append(
            f'<line x1="{x0}" y1="{center}" x2="{x1}" y2="{center}" stroke="#98a2b3" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="18" y="{center + 4}" font-family="sans-serif" font-size="12" fill="#475467">{label}</text>'
        )
    pulse_intervals = round_result.get("detection", {}).get("intervals", [])
    for interval in pulse_intervals:
        px0 = _x_for_sample(int(interval["start_sample"]), round_start, round_end, x0, x1)
        px1 = _x_for_sample(max(int(interval["end_sample"]), int(interval["start_sample"]) + 1), round_start, round_end, x0, x1)
        px1 = max(px1, px0 + 2)
        parts.append(
            f'<rect x="{px0:.2f}" y="74" width="{px1 - px0:.2f}" height="278" fill="#f04438" opacity="0.17"/>'
        )
        parts.append(
            f'<text x="{px0 + 2:.2f}" y="84" font-family="sans-serif" font-size="10" fill="#b42318">'
            f'{_escape(interval.get("interval_id"))}</text>'
        )
        peak_x = _x_for_sample(int(interval["peak_sample"]), round_start, round_end, x0, x1)
        parts.append(
            f'<polygon points="{peak_x - 4:.2f},92 {peak_x + 4:.2f},92 {peak_x:.2f},102" fill="#b42318"/>'
        )
    cues = [
        cue for cue in file_result.get("cues", [])
        if cue["start_sample"] < round_end and cue["end_sample"] > round_start
    ]
    for cue in cues:
        cue_x0 = _x_for_sample(max(cue["start_sample"], round_start), round_start, round_end, x0, x1)
        cue_x1 = _x_for_sample(min(cue["end_sample"], round_end), round_start, round_end, x0, x1)
        parts.append(
            f'<rect x="{cue_x0:.2f}" y="70" width="{max(1.0, cue_x1 - cue_x0):.2f}" height="286" '
            'fill="#12b76a" opacity="0.055"/>'
        )
        parts.append(
            f'<line x1="{cue_x0:.2f}" y1="72" x2="{cue_x0:.2f}" y2="354" stroke="#027a48" stroke-width="2"/>'
        )
        if cue["end_sample"] <= round_end:
            parts.append(
                f'<line x1="{cue_x1:.2f}" y1="72" x2="{cue_x1:.2f}" y2="354" stroke="#027a48" stroke-width="2"/>'
            )
        parts.append(
            f'<text x="{cue_x0 + 3:.2f}" y="364" font-family="sans-serif" font-size="10" fill="#027a48">'
            f'CUE {_escape(cue.get("cue_id"))}</text>'
        )
    truth_cues = [
        cue for cue in file_result.get("truth_cues", [])
        if cue.get("round_id") == round_result["round_id"]
    ]
    for truth in truth_cues:
        tx0 = _x_for_sample(int(truth["start_sample"]), round_start, round_end, x0, x1)
        tx1 = _x_for_sample(int(truth["end_sample"]), round_start, round_end, x0, x1)
        for tx in (tx0, tx1):
            parts.append(
                f'<line x1="{tx:.2f}" y1="72" x2="{tx:.2f}" y2="354" stroke="#101828" '
                'stroke-width="1.5" stroke-dasharray="7,5"/>'
            )
        parts.append(
            f'<text x="{tx0 - 4:.2f}" y="66" font-family="sans-serif" font-size="10" fill="#101828">'
            f'真值 {_escape(truth.get("truth_cue_id"))}</text>'
        )
    pairs = [
        pair for pair in (file_result.get("cue_comparison") or {}).get("pairs", [])
        if pair.get("round_id") == round_result["round_id"]
    ]
    if pairs:
        bias_text = "；".join(
            f"{pair['truth_cue_id']}: start {pair['start_bias_samples']:+d}, end {pair['end_bias_samples']:+d} samples"
            for pair in pairs
        )
        parts.append(
            f'<text x="24" y="368" font-family="sans-serif" font-size="12" fill="#344054">'
            f'边界偏差 {_escape(bias_text)}</text>'
        )
    parts.append(
        f'<polygon points="{original_polygon}" fill="#475467" opacity="0.78"/>'
    )
    parts.append(
        f'<polygon points="{repaired_polygon}" fill="#1570ef" opacity="0.76"/>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def write_diagnostics(
    output_dir: Path,
    state: dict[str, Any],
    repaired_recordings: dict[str, Recording],
) -> dict[str, Any]:
    diagnostics_dir = output_dir / "diagnostics"
    rounds_dir = diagnostics_dir / "rounds"
    rounds_dir.mkdir(parents=True, exist_ok=True)
    index_entries: list[dict[str, Any]] = []
    for file_result in state.get("files", []):
        file_id = str(file_result.get("file_id"))
        repaired = repaired_recordings.get(file_id)
        if repaired is None or not file_result.get("rounds"):
            continue
        try:
            original = read_wav(file_result["recording_path"])
        except Exception:
            continue
        file_entries: list[dict[str, Any]] = []
        for round_result in file_result["rounds"]:
            if not isinstance(round_result.get("detection"), dict):
                continue
            quality = round_result.get("quality") or {}
            failed = quality.get("status") == "fail" or round_result.get("status") == "error"
            reasons = quality.get("reasons", [])
            if round_result.get("status") == "error":
                reasons = [round_result.get("error", {})]
            safe_file = "".join(character if character.isalnum() or character in "-_." else "_" for character in file_id)
            safe_round = "".join(character if character.isalnum() or character in "-_." else "_" for character in str(round_result["round_id"]))
            svg_name = f"{safe_file}_{safe_round}.svg"
            svg_path = rounds_dir / svg_name
            svg_path.write_text(
                _render_round_svg(file_result, round_result, original, repaired),
                encoding="utf-8",
            )
            entry = {
                "file_id": file_id,
                "round_id": round_result["round_id"],
                "speaker": round_result.get("speaker"),
                "status": "fail" if failed else "pass",
                "reasons": reasons,
                "svg": str(Path("diagnostics") / "rounds" / svg_name),
                "pulse_intervals": round_result.get("detection", {}).get("intervals", []),
                "cues": [
                    cue for cue in file_result.get("cues", [])
                    if cue["start_sample"] < round_result["end_sample"]
                    and cue["end_sample"] > round_result["start_sample"]
                ],
                "truth_cues": [
                    cue for cue in file_result.get("truth_cues", [])
                    if cue.get("round_id") == round_result["round_id"]
                ],
                "boundary_bias": [
                    pair for pair in (file_result.get("cue_comparison") or {}).get("pairs", [])
                    if pair.get("round_id") == round_result["round_id"]
                ],
            }
            entry["svg_link_from_index"] = str(Path("rounds") / svg_name)
            file_entries.append(entry)
            index_entries.append(entry)
        file_result.setdefault("outputs", {})["diagnostics"] = str(
            Path("diagnostics") / "rounds"
        )
    diagnostics_payload = {
        "schema_version": 1,
        "rounds": index_entries,
    }
    (diagnostics_dir / "diagnostics.json").write_text(
        json.dumps(diagnostics_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    rows = []
    for entry in index_entries:
        reason_text = "；".join(
            f"{reason.get('code', '')}: {reason.get('message', '')}"
            for reason in entry["reasons"]
        )
        badge = (
            '<span class="badge fail">未达标</span>'
            if entry["status"] == "fail"
            else '<span class="badge pass">达标</span>'
        )
        rows.append(
            "<tr class=\"" + ("failed" if entry["status"] == "fail" else "ok") + "\">"
            f"<td>{_escape(entry['file_id'])}</td>"
            f"<td>{_escape(entry['round_id'])}</td>"
            f"<td>{_escape(entry['speaker'])}</td>"
            f"<td>{badge}</td>"
            f"<td>{_escape(reason_text)}</td>"
            f"<td><a href=\"{_escape(entry['svg_link_from_index'])}\">查看波形</a></td>"
            "</tr>"
        )
    html_text = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<title>口述历史逐轮诊断</title>
<style>
body{font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:28px;color:#101828;background:#f9fafb}
h1{font-size:24px;margin-bottom:6px}
p{color:#475467;margin-top:0}
table{border-collapse:collapse;width:100%;background:#fff;box-shadow:0 1px 3px #0001}
th,td{padding:10px 12px;border-bottom:1px solid #eaecf0;text-align:left;vertical-align:top;font-size:14px}
th{background:#f2f4f7}
tr.failed{background:#fff1f0}
.badge{display:inline-block;border-radius:10px;padding:2px 9px;color:#fff;font-size:12px}
.badge.fail{background:#b42318}.badge.pass{background:#067647}
a{color:#1570ef}
</style>
<h1>口述历史逐轮诊断</h1>
<p>红色行为未达标轮次；SVG 中灰色为原始波形，蓝色为修复后波形，红色带为检测脉冲，绿色为生成字幕边界，黑色虚线为真值边界。</p>
<table>
<thead><tr><th>录音</th><th>轮次</th><th>说话人</th><th>状态</th><th>触发原因</th><th>视图</th></tr></thead>
<tbody>
""" + "\n".join(rows) + """
</tbody>
</table>
</html>
"""
    (diagnostics_dir / "index.html").write_text(html_text, encoding="utf-8")
    return diagnostics_payload
