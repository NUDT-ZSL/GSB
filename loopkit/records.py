"""可读处理记录：每轮快照 JSON + Markdown 对照表（含上一轮差异）。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config_util import ensure_dir


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def append_round(record_path: str | Path, snapshot: dict[str, Any]) -> dict:
    """把一轮快照追加到处理记录，并写出独立快照文件。返回带 round 编号的快照。"""
    record_path = Path(record_path)
    ensure_dir(record_path.parent)
    record: dict = {"schema": "battle-loop-record/v1", "rounds": []}
    if record_path.exists():
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            record = {"schema": "battle-loop-record/v1", "rounds": []}
    round_no = len(record["rounds"]) + 1
    snapshot = dict(snapshot)
    snapshot["round"] = round_no
    snapshot["recorded_at"] = _now_iso()
    record["rounds"].append(snapshot)
    record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    snap_dir = record_path.parent / "snapshots"
    ensure_dir(snap_dir)
    (snap_dir / f"round_{round_no:03d}.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    render_markdown(record_path)
    return snapshot


def _fmt(value: Any, digits: int = 4) -> str:
    if isinstance(value, float):
        if abs(value) >= 1000:
            return f"{value:,.0f}"
        return f"{value:.{digits}f}"
    if value is None:
        return "-"
    return str(value)


def _section_row(sec: dict) -> str:
    f0_dev = sec.get("f0_deviation_rel")
    f0_text = f"{f0_dev:.2e}" if isinstance(f0_dev, (int, float)) else "-"
    return "| {id} | {label} | {start}–{end} | {bars}×{bpb} | {marked:.4f} | {est:.6f} | {inj:.6f} | {err:.3e} | {alpha:.6f} | {L} | {rs}–{re} | {f0dev} |".format(
        id=sec["id"],
        label=sec.get("label", ""),
        start=sec["raw_start_sample"],
        end=sec["raw_end_sample"],
        bars=sec["bars"],
        bpb=sec["beats_per_bar"],
        marked=sec["marked_beat_seconds"],
        est=sec["estimated_beat_seconds"],
        inj=sec.get("injected_beat_seconds", float("nan")),
        err=sec.get("beat_error_rel", float("nan")),
        alpha=sec["stretch_alpha"],
        L=sec["remapped_length_samples"],
        rs=sec.get("remap_start_sample", "-"),
        re=sec.get("remap_end_sample", "-"),
        f0dev=f0_text,
    )


def render_markdown(record_path: str | Path) -> Path:
    record_path = Path(record_path)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    rounds = record["rounds"]
    lines: list[str] = []
    lines.append("# 战斗循环处理记录")
    lines.append("")
    lines.append(f"记录文件：`{record_path.name}`；共 {len(rounds)} 轮。所有采样位置均为 44.1kHz 下的采样号。")
    lines.append("")

    for idx, snap in enumerate(rounds):
        lines.append(f"## 第 {snap['round']} 轮 · {snap.get('recorded_at', '')}")
        lines.append("")
        lines.append(f"- 配置签名：`{snap.get('config_signature', '-')}`；备注：{snap.get('note', '') or '（无）'}")
        cache = snap.get("cache_stats", {})
        lines.append(
            f"- 缓存：命中 {cache.get('hits', 0)} 个单元，重算 {cache.get('misses', 0)} 个单元"
            f"（重算：{', '.join(cache.get('recomputed_units', [])) or '无'}）"
        )
        lines.append(f"- 循环总长：{snap.get('loop_length_samples', '-')} 采样（{snap.get('loop_length_seconds', '-'):.3f} s）" if isinstance(snap.get("loop_length_seconds"), (int, float)) else "- 循环总长：-")
        lines.append("")
        lines.append("### 逐段拍长 / 伸缩 / 重映射位置")
        lines.append("")
        lines.append(
            "| 段落 | 说明 | 原始起止 | 小节×拍 | 标记拍长(s) | 估计拍长(s) | 注入真值(s) | 估计相对误差 | 伸缩比例 α | 重映射长度 | 循环内起止 | 基频偏差 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for sec in snap.get("sections", []):
            lines.append(_section_row(sec))
        sine = snap.get("sine_check")
        if sine:
            lines.append(
                f"| __SINE__ | 纯正弦校验 | - | - | - | - | {sine['frequency_hz']:.1f} Hz | - | {sine['stretch_alpha']:.4f} | {sine['output_samples']} | - | - | {sine['f0_deviation_rel']:.3e} |"
            )
        lines.append("")

        lines.append("### 接合相位差修正量表")
        lines.append("")
        lines.append(
            "| 接合 | 段落 | 接合采样 | 鼓相位 φd | 贝斯相位 φb | 相位差 Δ=φb−φd | 互相关滞后 | 公共偏移 | 贝斯附加偏移 | 修正后残差 | 结论 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for j in snap.get("joints", []):
            ph = j.get("phase", {})
            lines.append(
                "| {jid} | {frm}→{to} | {seam} | {pd:.1f} | {pb:.1f} | {delta:.1f} | {cc:.1f} | {common} | {bass_extra} | {res:.1f} | {ok} |".format(
                    jid=j["id"],
                    frm=j["from_section"],
                    to=j["to_section"],
                    seam=j.get("fade_start_sample", "-"),
                    pd=ph.get("drum_phase_samples", float("nan")),
                    pb=ph.get("bass_phase_samples", float("nan")),
                    delta=ph.get("phase_diff_samples", float("nan")),
                    cc=ph.get("cc_lag_samples", float("nan")),
                    common=ph.get("common_fragment_offset_samples", "-"),
                    bass_extra=ph.get("bass_relative_offset_samples", "-"),
                    res=ph.get("post_correction_residual_samples", float("nan")),
                    ok="PASS" if ph.get("post_correction_pass") else "CHECK",
                )
            )
        lines.append("")

        lines.append("### 淡化窗")
        lines.append("")
        lines.append("| 接合 | 比例 | 窗长 F | 淡化区起止 | 权重和最大误差 |")
        lines.append("|---|---|---|---|---|")
        for j in snap.get("joints", []):
            fade = j.get("fade", {}) if isinstance(j.get("fade"), dict) else {}
            ratio = fade.get("fade_ratio", j.get("fade_ratio"))
            f_len = fade.get("fade_length_samples", j.get("fade_length_samples"))
            f_start = fade.get("fade_start_sample", j.get("fade_start_sample"))
            f_end = fade.get("fade_end_sample", j.get("fade_end_sample"))
            sum_err = fade.get("weight_sum_max_error", j.get("weight_sum_max_error"))
            lines.append(
                f"| {j['id']} | {ratio} | {f_len} | [{f_start}, {f_end}) | {sum_err:.2e} |"
                if isinstance(sum_err, (int, float))
                else f"| {j['id']} | {ratio} | {f_len} | [{f_start}, {f_end}) | - |"
            )
        lines.append("")

        lines.append("### 逐段增益与响度")
        lines.append("")
        lines.append("| 段落 | 增益 | 无约束增益 | 目标电平(dBFS) | 实测电平(dBFS) | 响度偏差(dB) | 峰值(处理后) | 峰值限制 | 生效窗数 |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for g in snap.get("gains", []):
            lines.append(
                "| {sid} | {gain:.5f} | {gls:.5f} | {t:.2f} | {m:.2f} | {dev:+.3f} | {pk:.4f} | {lim} | {cnt} |".format(
                    sid=g["section_id"],
                    gain=g["gain"],
                    gls=g["gain_unconstrained"],
                    t=g["target_level_dbfs"],
                    m=g["measured_level_dbfs"],
                    dev=g["loudness_deviation_db"],
                    pk=g["peak_final"],
                    lim="是" if g["limiter_engaged"] else "否",
                    cnt=g["limiter_activation_count"],
                )
            )
        lines.append("")
        lines.append(f"- 总线安全增益：{snap.get('master_safety_gain', 1.0):.6f}；循环混合峰值：{snap.get('loop_mix_peak', '-')}")
        lines.append("")

        lines.append("### 节奏残差清单")
        lines.append("")
        residuals = snap.get("residuals", [])
        if not residuals:
            lines.append("本轮所有接合均未超过残差阈值，清单为空。")
        else:
            lines.append("| 接合 | 片段号 | 接合采样 | 归因 | 相位残差 | 电平跳变(dB) | 相邻差分RMS | 削波计数 |")
            lines.append("|---|---|---|---|---|---|---|---|")
            for r in residuals:
                m = r["metrics"]
                lines.append(
                    f"| {r['joint_id']} | {','.join(r['segment_ids'])} | {r['seam_sample']} "
                    f"| {r['cause_label']}({r['cause']}) | {m['phase_residual_samples']} "
                    f"| {m['level_jump_db']} | {m['adj_diff_rms']} | {m['clip_count']} |"
                )
        lines.append("")

        if idx > 0:
            prev = rounds[idx - 1]
            lines.append(f"### 与第 {prev['round']} 轮快照对照")
            lines.append("")
            lines.extend(_diff_rounds(prev, snap))
            lines.append("")

    md_path = record_path.with_suffix(".md")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path


def _diff_rounds(prev: dict, cur: dict) -> list[str]:
    out: list[str] = []
    prev_sec = {s["id"]: s for s in prev.get("sections", [])}
    cur_sec = {s["id"]: s for s in cur.get("sections", [])}
    changed_sec = []
    for sid, s in cur_sec.items():
        old = prev_sec.get(sid)
        if old is None:
            changed_sec.append(f"- 新增段落 {sid}")
            continue
        changes = []
        for key, label in (
            ("marked_beat_seconds", "标记拍长"),
            ("estimated_beat_seconds", "估计拍长"),
            ("stretch_alpha", "伸缩比例"),
            ("remap_start_sample", "重映射起点"),
            ("remap_end_sample", "重映射终点"),
        ):
            if old.get(key) != s.get(key):
                changes.append(f"{label}: {_fmt(old.get(key))} → {_fmt(s.get(key))}")
        if changes:
            changed_sec.append(f"- 段落 {sid}：" + "；".join(changes))
    out.extend(changed_sec or ["- 段落参数无变化。"])

    prev_j = {j["id"]: j for j in prev.get("joints", [])}
    cur_j = {j["id"]: j for j in cur.get("joints", [])}

    def _fade_field(row: dict, key: str) -> Any:
        fade = row.get("fade")
        if isinstance(fade, dict) and key in fade:
            return fade[key]
        return row.get(key)

    for jid, j in cur_j.items():
        old = prev_j.get(jid)
        changes = []
        if old is None:
            changes.append("新增接合")
        else:
            old_ratio = _fade_field(old, "fade_ratio")
            cur_ratio = _fade_field(j, "fade_ratio")
            if old_ratio != cur_ratio:
                changes.append(f"淡化比例 {old_ratio} → {cur_ratio}")
            old_len = _fade_field(old, "fade_length_samples")
            cur_len = _fade_field(j, "fade_length_samples")
            if old_len != cur_len:
                changes.append(f"窗长 {old_len} → {cur_len} 采样")
            op = old.get("phase", {})
            cp = j.get("phase", {})
            if op.get("phase_diff_samples") != cp.get("phase_diff_samples"):
                changes.append(
                    f"相位差 {_fmt(op.get('phase_diff_samples'), 2)} → {_fmt(cp.get('phase_diff_samples'), 2)} 采样"
                )
        if changes:
            seam = j.get("fade_start_sample", "-")
            out.append(f"- 接合 {jid}（采样位置 {seam}）：" + "；".join(changes))

    prev_res = {r["joint_id"]: r.get("cause") for r in prev.get("residuals", [])}
    cur_res = {r["joint_id"]: r.get("cause") for r in cur.get("residuals", [])}
    for jid in sorted(set(prev_res) | set(cur_res)):
        if prev_res.get(jid) != cur_res.get(jid):
            out.append(f"- 残差清单 {jid}：{prev_res.get(jid) or '无'} → {cur_res.get(jid) or '无'}")
    if not any("残差清单" in line for line in out):
        out.append("- 残差清单无变化。")
    out.append(f"- 循环总长：{prev.get('loop_length_samples')} → {cur.get('loop_length_samples')} 采样")
    return out
