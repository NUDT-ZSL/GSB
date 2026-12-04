"""把渲染诊断 JSON 渲染为研究员可读的 Markdown 报告。"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _fmt(value: Any, digits: int = 3) -> str:
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_diagnostics_markdown(report: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    room = report["room"]
    ac = report["acoustics"]
    gm = report["global_metrics"]
    lines: list[str] = []
    lines.append(f"# 祠堂仪式双耳还原诊断报告（{report.get('mode', 'full')}）")
    lines.append("")
    lines.append(f"- 厅堂：{room['name']}")
    lines.append(f"- 尺寸（整数厘米）：x={room['dims_cm'][0]}，y={room['dims_cm'][1]}，z={room['dims_cm'][2]}")
    lines.append(f"- 采样率：{room['sample_rate']} Hz；固定种子：{room['seed']}")
    lines.append(f"- 房间参数指纹：`{room['fingerprint']}`")
    lines.append(f"- 材质版本：`{room['material_version']}`")
    lines.append(f"- 工具版本：{report.get('tool_version', '?')}")
    lines.append("")
    lines.append("## 1. Sabine 频段混响时间")
    lines.append("")
    lines.append(f"公式：`RT60_b = {ac['sabine_constant']} · V / A_b`，体积 V={ac['volume_m3']} m³。")
    lines.append("")
    lines.append("| 频带 Hz | 吸声面积 A (m²) | RT60 (s) |")
    lines.append("| --- | --- | --- |")
    for band, rt in ac["rt60_s_per_band"].items():
        a = ac["absorption_area_m2_per_band"][band]
        lines.append(f"| {band} | {_fmt(a, 2)} | {_fmt(rt, 3)} |")
    lines.append("")
    lines.append(f"平均 RT60={ac['rt_mean_s']} s，最大 RT60={ac['rt_max_s']} s。")
    ew = report.get("early_window", {})
    if ew:
        lines.append(
            f"早期窗 {ew.get('early_window_s', 0) * 1000:.0f} ms；"
            f"窗口推导阶数几何上界 {ew.get('order_cap_geometric_bound')}（{ew.get('formula')}）。"
        )
    lines.append("")
    lines.append("## 2. 声源方位与双耳电平/时间差")
    lines.append("")
    lines.append("方位角以听音点正前方（朝向神龛 +y）为 0°，向右为正；与声源排布表坐标直接对应。")
    lines.append("")
    lines.append("| 声源 | 坐标 cm | 方位角° | 仰角° | ILD R-L dB | ITD s | L/R 相关 | 直达占比 | 早期反射占比 | 尾音占比 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for s in report["sources"]:
        b = s["binaural"]
        sh = s["energy_shares"]
        pos = ",".join(str(v) for v in s["position_cm"])
        lines.append(
            f"| {s['name']} | ({pos}) | {_fmt(s['azimuth_deg'], 2)} | {_fmt(s['elevation_deg'], 2)} "
            f"| {_fmt(b['ild_db_right_minus_left'], 2)} | {_fmt(b['itd_s'], 5)} "
            f"| {_fmt(s['stereo_correlation'], 3)} | {_fmt(sh['direct'], 3)} "
            f"| {_fmt(sh['early'], 3)} | {_fmt(sh['tail'], 3)} |"
        )
    lines.append("")
    lines.append("## 3. 早期反射阶数统计")
    lines.append("")
    lines.append("| 声源 | 窗内反射数 | 各阶计数（order: 条数） |")
    lines.append("| --- | --- | --- |")
    for s in report["sources"]:
        counts = ", ".join(f"{k}阶:{v}" for k, v in sorted(s["reflection_order_counts"].items(), key=lambda kv: int(kv[0])))
        lines.append(f"| {s['name']} | {s['reflection_count_total']} | {counts} |")
    lines.append("")
    lines.append("各阶镜像的到达时刻、方向与幅度链见 `diagnostics.json` 中每个声源的 `reflections` 数组。")
    lines.append("")
    lines.append("## 4. 全局能量占比与双耳相关度")
    lines.append("")
    en = gm["energy"]
    ash = en["attributed_shares"]
    lines.append(f"- 最终双耳文件时长：{gm['duration_s']} s；峰值：{_fmt(gm['peak'], 4)}；RMS：{_fmt(gm['rms'], 4)}")
    lines.append(f"- 双耳声道间皮尔逊相关度：**{gm['binaural_channel_correlation']}**")
    lines.append(
        "- 能量归因占比（按声源分量累加）：直达 "
        f"**{ash['direct'] * 100:.1f}%**，早期反射 **{ash['early'] * 100:.1f}%**，"
        f"混响尾音 **{ash['tail'] * 100:.1f}%**"
    )
    if en.get("bus_share_of_final_mix"):
        bs = en["bus_share_of_final_mix"]
        lines.append(
            "- 分量总线占最终混音能量：直达 "
            f"{bs['direct'] * 100:.1f}%，早期 {bs['early'] * 100:.1f}%，尾音 {bs['tail'] * 100:.1f}%（含交叉项）"
        )
    lines.append("")
    lines.append("## 5. 分段时窗能量分布")
    lines.append("")
    lines.append("| 段 | 起 s | 止 s | 能量占比 | RMS | 左 RMS | 右 RMS |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for seg in gm["segment_energy"]:
        lines.append(
            f"| {seg['index']} | {seg['start_s']} | {seg['end_s']} "
            f"| {seg['energy_share'] * 100:.2f}% | {_fmt(seg['rms'], 4)} "
            f"| {_fmt(seg['left_rms'], 4)} | {_fmt(seg['right_rms'], 4)} |"
        )
    lines.append("")
    inc = report.get("incremental")
    if inc and inc.get("mode", "").startswith("path_dependency"):
        lines.append("## 6. 材质修改增量清单")
        lines.append("")
        lines.append(f"- 修改面：{', '.join(inc['changed_surfaces'])}")
        lines.append(f"- 重算声源（受影响）：{', '.join(inc['affected_sources']) or '无'}")
        lines.append(f"- 复用声源（未受影响，逐样本不变）：{', '.join(inc['unaffected_sources']) or '无'}")
        lines.append("")
        lines.append("| 声源 | 处置 | 判定依据 | 新/旧 WAV 哈希一致 |")
        lines.append("| --- | --- | --- | --- |")
        for d in inc["decisions"]:
            same = "是" if d.get("samples_unchanged") or (d["status"] == "recomputed" and d.get("samples_changed")) else "—"
            if d["status"] == "reused":
                same = "逐样本复用"
            else:
                same = "重算（与全量一致由验收脚本核对）"
            lines.append(f"| {d['source_id']} | {d['status']} | {d['basis']} | {same} |")
        lines.append("")
    lines.append("## 7. 产物清单")
    lines.append("")
    for key, value in report.get("outputs", {}).items():
        lines.append(f"- `{key}`: `{value}`")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
