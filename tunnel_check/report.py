"""质量报告与待复核清单：内容仅取决于班次输入与配置，重跑逐字段一致。"""
from __future__ import annotations

import json


def build_report(run_data: dict, cfg) -> str:
    run = run_data["run"]
    shift_id, shift_time, config_hash = run[1], run[2], run[3]
    lines = []
    lines.append("=" * 78)
    lines.append("隧道声学自检终端分频带质量报告")
    lines.append(f"班次: {shift_id}    班次时间: {shift_time}")
    lines.append(f"配置哈希: {config_hash}    扫频: {cfg.sweep_f0:.0f}-{cfg.sweep_f1:.0f}Hz"
                 f"    帧长/帧移: {cfg.frame_length}/{cfg.frame_hop}"
                 f"    逆增益上限: {cfg.max_inverse_gain_db:.1f}dB")
    lines.append("=" * 78)

    attr_map = {row[1]: row for row in run_data["attribution"]}
    tr_map = {row[1]: row for row in run_data["transfer"]}
    status_map = {row[1]: row for row in run_data["status"]}

    lines.append("")
    lines.append("[终端汇总]")
    lines.append(f"{'终端':<6}{'位置m':>7}  {'状态':<10}{'时延偏差':>8}{'置信':>7}"
                 f"{'降级':>4}  {'归因':<18}{'置信度':>6}  建议动作")
    for tid in sorted(status_map):
        st = status_map[tid]
        attr = attr_map[tid]
        if st[3] == "ok":
            tr = tr_map[tid]
            lines.append(f"{tid:<6}{st[2]:>7.0f}  {'可评估':<10}{tr[3]:>8}{tr[4]:>7.3f}"
                         f"{'是' if tr[5] else '否':>4}  {attr[2]:<18}{attr[3]:>6.2f}  {attr[4]}")
        else:
            lines.append(f"{tid:<6}{st[2]:>7.0f}  {'不可评估':<10}{'-':>8}{'-':>7}"
                         f"{'-':>4}  {attr[2]:<18}{attr[3]:>6.2f}  {attr[4]} [{st[4]}]")

    lines.append("")
    lines.append("[逐终端分频带指标]")
    lines.append(f"{'终端':<6}{'频带':>3}{'范围Hz':>12}{'SNRdB':>8}{'THD':>7}{'削波比':>9}"
                 f"{'补偿前dB':>9}{'补偿后dB':>9}  越限标记")
    for row in run_data["metrics"]:
        _rid, tid, band_idx, lo, hi, snr, thd, clip, before, after, flags = row
        flag_str = ",".join(json.loads(flags)) if flags else ""
        lines.append(f"{tid:<6}{band_idx:>3}{f'{lo:.0f}-{hi:.0f}':>12}{snr:>8.2f}"
                     f"{thd:>7.3f}{clip:>9.5f}{before:>9.2f}{after:>9.2f}  {flag_str}")

    lines.append("")
    lines.append("[越限频带清单]")
    exceed = [row for row in run_data["metrics"] if row[10] and json.loads(row[10])]
    if not exceed:
        lines.append("（无）")
    for row in exceed:
        _rid, tid, band_idx, lo, hi = row[:5]
        lines.append(f"  {tid} 频带{band_idx} ({lo:.0f}-{hi:.0f}Hz): "
                     + ",".join(json.loads(row[10])))

    lines.append("")
    lines.append("[归因结论与置信依据]")
    for tid in sorted(attr_map):
        attr = attr_map[tid]
        lines.append(f"  {tid}: {attr[2]} (置信度 {attr[3]:.2f}) -> {attr[4]}")
        for reason in json.loads(attr[5]):
            lines.append(f"    - {reason}")

    lines.append("")
    lines.append("[待复核终端清单]")
    review = []
    for tid in sorted(status_map):
        st = status_map[tid]
        attr = attr_map[tid]
        if st[3] != "ok":
            review.append(f"  {tid}: 不可评估 [{st[4]}] {st[5] or ''}")
        elif attr[2] in ("ENV_INTERFERENCE", "COMMON_MODE"):
            review.append(f"  {tid}: {attr[2]} -> {attr[4]}")
        elif tid in tr_map and tr_map[tid][5]:
            review.append(f"  {tid}: 时延降级，建议复测")
    lines.extend(review if review else ["（无）"])
    lines.append("")
    return "\n".join(lines)


def build_review_list(run_data: dict) -> str:
    attr_map = {row[1]: row for row in run_data["attribution"]}
    status_map = {row[1]: row for row in run_data["status"]}
    tr_map = {row[1]: row for row in run_data["transfer"]}
    lines = []
    for tid in sorted(status_map):
        st, attr = status_map[tid], attr_map[tid]
        if st[3] != "ok":
            lines.append(f"{tid}\tNOT_EVALUABLE\t{st[4]}")
        elif attr[2] != "NORMAL" or (tid in tr_map and tr_map[tid][5]):
            degraded = "\tDEGRADED" if tid in tr_map and tr_map[tid][5] else ""
            lines.append(f"{tid}\t{attr[2]}\t{attr[4]}{degraded}")
    return "\n".join(lines) + ("\n" if lines else "")
