"""按 cue 展开的终端诊断视图：引用链各层命中状态、灯位姿态、冲突来源。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .conflicts import conflicts_for_cue
from .pose import compute_pose
from .util import cs_to_hms

STATE_LABEL = {
    "executable": "可执行 EXECUTABLE",
    "broken": "断链 BROKEN",
    "ambiguous": "歧义 AMBIGUOUS",
}
STATUS_LABEL = {
    "resolved": "唯一命中",
    "missing": "未命中(缺失)",
    "ambiguous": "多候选(歧义)",
    "blocked": "上游未解析/跳过",
}


def _fmt_vec(d: Dict[str, float]) -> str:
    return f"({d['x']:+.4f}, {d['y']:+.4f}, {d['z']:+.4f})"


def _render_time(row: Dict[str, Any]) -> List[str]:
    d = row["time_detail"]
    lines = ["[时码换算] 统一时间基 = 1/100 秒整数 tick (cs)"]
    if d["time_source"] == "beat":
        lines.append(
            f"  来源=拍号  bpm={d['bpm']}  beat={d['beat']}  拍内偏移={d['beat_offset_ms']}ms"
        )
        lines.append(
            f"  每拍毫秒 = 60000/{d['bpm']} = {float(d['beat_duration_ms']):.6f} ms"
        )
        lines.append(
            f"  原始时刻 = {d['beat']}×{float(d['beat_duration_ms']):.3f} + "
            f"{d['beat_offset_ms']} = {float(d['raw_time_ms']):.3f} ms "
            f"= {d['raw_time_cs']} cs"
        )
    else:
        lines.append(f"  来源=绝对时刻  输入={d.get('origin')}")
        lines.append(
            f"  原始 = {d.get('raw_time_s')} s = {d.get('raw_time_cs')} cs"
        )
    lines.append(
        f"  -> 取整({d.get('rounding', 'ROUND_HALF_UP')}) t_cs = {row['t_cs']} "
        f"= {row['timecode']}（{row['t_cs'] / 100:.2f} s）"
    )
    lines.append(
        f"  时长 {row['duration_s']}s={row['duration_cs']}cs；"
        f"淡入 {row['fade_in_s']}s={row['fade_in_cs']}cs；"
        f"淡出 {row['fade_out_s']}s={row['fade_out_cs']}cs"
    )
    return lines


def _render_fixture_node(node: Dict[str, Any]) -> List[str]:
    lines = [f"[引用链 · 灯位层] ref={node.get('ref')!r}  状态：{STATUS_LABEL[node['status']]}"]
    if node["status"] == "resolved":
        fx = node["resolved"]
        pos = fx.get("position")
        pos_text = "缺失" if pos is None else f"({pos['x']}, {pos['y']}, {pos['z']}) m"
        lines.append(f"  命中灯具：{fx['fixture_id']} {fx.get('name','')}  坐标={pos_text}")
        lines.append(f"  最小间隔：{fx.get('min_interval_ms')} ms；光束角：{(fx.get('beam') or {}).get('beam_angle_deg')}°")
    elif node["status"] == "ambiguous":
        for idx, cand in enumerate(node["candidates"], 1):
            lines.append(
                f"  候选{idx}: {cand.get('fixture_id')} {cand.get('name','')} "
                f"坐标={cand.get('position')} min_interval={cand.get('min_interval_ms')}ms"
            )
    elif node["status"] == "missing":
        lines.append("  ✗ 灯具台账中无此索引（断链层级在此）")
    return lines


def _render_asset_node(node: Dict[str, Any], level_name: str) -> List[str]:
    lines = [f"[引用链 · {level_name}层] ref={node.get('ref')!r}  状态：{STATUS_LABEL[node['status']]}"]
    if node["status"] == "resolved":
        asset = node["resolved"]
        lines.append(
            f"  命中：{asset.get('index')} {asset.get('name','')} 版本={asset.get('version')} "
            f"状态={asset.get('status')}"
            + (f"  -> material_ref={asset.get('material_ref')}" if asset.get("material_ref") else "")
        )
    elif node["status"] == "ambiguous":
        for idx, cand in enumerate(node["candidates"], 1):
            extra = f" -> material={cand.get('material_ref')}" if cand.get("material_ref") else ""
            lines.append(
                f"  候选{idx}: index={cand.get('index')} 版本={cand.get('version')} "
                f"状态={cand.get('status')} 名称={cand.get('name','')}{extra}"
            )
        lines.append("  ✗ 多候选命中，需设计师指定版本后方可执行")
    elif node["status"] == "missing":
        lines.append("  ✗ 素材索引中无此索引（断链层级在此，可能已被替换/删除）")
    elif node["status"] == "blocked":
        lines.append(f"  · {node.get('reason', '上游未唯一解析，本层不判定')}")
    return lines


def render_cue_diagnostic(row: Dict[str, Any], result: Dict[str, Any],
                          fixtures_doc: Optional[Dict[str, Any]] = None) -> str:
    cue_id = row["cue_id"]
    chain = row["chain"]
    out: List[str] = []
    out.append("=" * 78)
    out.append(
        f"Cue {cue_id}  {row['name']}   标记：{STATE_LABEL.get(row['cue_state'], row['cue_state'])}"
    )
    out.append(
        f"时刻：{row['timecode']}（t_cs={row['t_cs']}）  来源：{row['time_source']}  "
        f"姿态状态：{row['pose_state']}  关联冲突：{row['conflict_count']}"
    )
    out.append("-" * 78)
    out.extend(_render_time(row))
    out.append("-" * 78)

    out.append("[引用链逐级解析]  灯位 -> 图案片 -> 材质")
    for node in chain["fixtures"]:
        out.extend(_render_fixture_node(node))
    out.extend(_render_asset_node(chain["gobo"], "图案片"))
    out.extend(_render_asset_node(chain["material"], "材质"))

    # 缺参记录
    param_here = [p for p in result.get("param_issues", []) if p["cue_id"] == cue_id]
    if param_here:
        out.append("-" * 78)
        out.append("[缺参记录]")
        for issue in param_here:
            out.append(
                f"  ! 灯具 {issue['fixture_id']} 字段 {issue['field']}：{issue['reason']}"
            )
            out.append(f"    定位：{issue['locator']}")

    # 姿态：优先展示 cue 起点采样，再给出本 cue 全部采样数
    pose_here = [s for s in result.get("pose_samples", []) if s["cue_id"] == cue_id]
    start_poses = [s for s in pose_here if s["sample_cs"] == row["t_cs"]]
    out.append("-" * 78)
    out.append(f"[灯位姿态与光束方向] 本 cue 共 {len(pose_here)} 个采样点；起点时刻姿态：")
    if start_poses:
        for sample in start_poses:
            d = sample["direction_unit"]
            out.append(
                f"  灯具 {sample['fixture_id']}: 方位角 az={sample['azimuth_deg']:.3f}°  "
                f"俯仰角 el={sample['elevation_deg']:.3f}°"
            )
            out.append(
                f"    位置=({sample['position']['x']:.3f},"
                f"{sample['position']['y']:.3f},{sample['position']['z']:.3f}) "
                f"目标=({sample['target']['x']:.3f},{sample['target']['y']:.3f},"
                f"{sample['target']['z']:.3f})"
            )
            out.append(f"    光束单位向量 u={_fmt_vec(d)}  距离={sample['distance_m']:.3f}m")
    else:
        out.append("  （无可用姿态采样：灯具引用未唯一解析或坐标/目标缺失，见上述层级状态/缺参记录）")

    # 歧义灯位候选的参考姿态（用台账坐标独立现算，供设计师比对）
    if fixtures_doc is not None:
        for node in chain["fixtures"]:
            if node["status"] != "ambiguous":
                continue
            out.append(f"  歧义灯位 {node.get('ref')} 各候选参考姿态：")
            for cand in node["candidates"]:
                pos = cand.get("position")
                if not pos:
                    out.append(f"    - {cand.get('fixture_id')} {cand.get('name')}: 坐标缺失")
                    continue
                fx_records = [
                    f for f in fixtures_doc.get("fixtures", [])
                    if str(f.get("fixture_id")) == str(cand.get("fixture_id"))
                    and f.get("name") == cand.get("name")
                ]
                target = None
                if fx_records:
                    target = (fx_records[0].get("beam") or {}).get("aim_target")
                if target:
                    pose = compute_pose(pos, target)
                    out.append(
                        f"    - {cand.get('fixture_id')} {cand.get('name')}: "
                        f"az={pose['azimuth_deg']:.2f}° el={pose['elevation_deg']:.2f}° "
                        f"u={_fmt_vec(pose['direction_unit'])}"
                    )

    # 冲突来源
    conflicts_here = conflicts_for_cue(result.get("conflicts", []), cue_id)
    out.append("-" * 78)
    out.append(f"[冲突来源] 共 {len(conflicts_here)} 条：")
    if not conflicts_here:
        out.append("  无")
    for record in conflicts_here:
        others = [c for c in record["cue_ids"] if c != cue_id]
        out.append(
            f"  • [{record.get('conflict_type_label', record['conflict_type'])}] "
            f"灯具 {record['fixture_id']} 对端 cue={','.join(others)}"
        )
        out.append(f"    依据：{record.get('basis', '')}")
    out.append("=" * 78)
    return "\n".join(out)


def render_all_diagnostics(result: Dict[str, Any],
                           fixtures_doc: Optional[Dict[str, Any]] = None) -> str:
    return "\n\n".join(
        render_cue_diagnostic(row, result, fixtures_doc) for row in result["timetable"]
    )


def find_row(result: Dict[str, Any], cue_id: str) -> Optional[Dict[str, Any]]:
    for row in result["timetable"]:
        if row["cue_id"] == cue_id:
            return row
    return None
