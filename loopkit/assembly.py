"""把重映射后的各段按接合计划装配成无缝循环。

环形布局（以 S1→J1→S2→J2→S3→J3(回 S1) 为例，输出从 J3 淡化块开始）::

    [ block_J3(S3尾 + S1头) ][ S1 中段 ][ block_J1(S1尾 + S2头) ]
    [ S2 中段 ][ block_J2(S2尾 + S3头) ][ S3 中段 ]

每个淡化块长度为 F_j，块内两段使用互补升余弦权重；块外为各段完整权重主体。
循环总长 ``N = sum L_i - sum F_j``，首尾采样连续。
"""
from __future__ import annotations

import numpy as np


def shift_fragment(x: np.ndarray, offset: int) -> np.ndarray:
    """整数起始采样偏移。

    定义 ``y[n] = x[n - offset]``：``offset>0`` 内容右移（延迟），
    ``offset<0`` 内容左移（提前）；长度不变，越界部分补零。
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.zeros_like(x)
    offset = int(offset)
    if offset >= 0:
        if 0 < offset < len(x):
            y[offset:] = x[: len(x) - offset]
        elif offset == 0:
            y[:] = x
    else:
        keep = -offset
        if 0 < keep < len(x):
            y[: len(x) - keep] = x[keep:]
        elif keep == 0:
            y[:] = x
    return y


def build_ring(
    track_frags: dict[str, list[np.ndarray]],
    section_ids: list[str],
    linear_joint_ids: list[str],
    wrap_joint_id: str,
    fade_tables: dict[str, dict],
    shifts: dict[str, dict[str, int]] | None = None,
) -> tuple[dict[str, np.ndarray], list[dict]]:
    """构建逐轨循环与布局表。

    Parameters
    ----------
    track_frags : ``{track: [section array ...]}``，顺序与 ``section_ids`` 一致。
    linear_joint_ids : 按段落顺序的线性接合 id（S0→S1, S1→S2, ...）。
    wrap_joint_id : 末段→首段的回环接合 id。
    fade_tables : ``{joint_id: {"F": int, "w_out": array, "w_in": array}}``。
    shifts : ``{track: {section_id: offset_samples}}`` 相位对齐偏移。
    """
    shifts = shifts or {}
    tracks = list(track_frags.keys())
    n_sections = len(section_ids)
    lengths = [int(len(track_frags[tracks[0]][i])) for i in range(n_sections)]

    # 每个轨、每段先做相位偏移。
    placed: dict[str, list[np.ndarray]] = {}
    for track in tracks:
        track_shifts = shifts.get(track, {})
        placed[track] = [
            shift_fragment(track_frags[track][i], int(track_shifts.get(section_ids[i], 0)))
            for i in range(n_sections)
        ]

    # 生成与轨无关的段规格序列。
    specs: list[tuple] = []
    fw = int(fade_tables[wrap_joint_id]["F"])
    specs.append(("block", wrap_joint_id, n_sections - 1, 0))
    first_linear_f = int(fade_tables[linear_joint_ids[0]]["F"]) if linear_joint_ids else 0
    specs.append(("body", 0, fw, lengths[0] - first_linear_f))

    for k, jid in enumerate(linear_joint_ids):
        specs.append(("block", jid, k, k + 1))
        fk = int(fade_tables[jid]["F"])
        if k < n_sections - 2:
            f_next = int(fade_tables[linear_joint_ids[k + 1]]["F"])
            specs.append(("body", k + 1, fk, lengths[k + 1] - f_next))
        else:
            specs.append(("body", n_sections - 1, fk, lengths[n_sections - 1] - fw))

    layout: list[dict] = []
    loops: dict[str, list[np.ndarray]] = {track: [] for track in tracks}
    cursor = 0
    for spec in specs:
        if spec[0] == "body":
            _, sec_idx, start_in, end_in = spec
            for track in tracks:
                loops[track].append(placed[track][sec_idx][start_in:end_in])
            cursor += int(end_in - start_in)
        else:
            _, jid, a_idx, b_idx = spec
            table = fade_tables[jid]
            f_len = int(table["F"])
            w_out = table["w_out"]
            w_in = table["w_in"]
            start_pos = cursor
            for track in tracks:
                seg_a = placed[track][a_idx][lengths[a_idx] - f_len : lengths[a_idx]]
                seg_b = placed[track][b_idx][0:f_len]
                block = w_out * seg_a + w_in * seg_b
                loops[track].append(block)
            layout.append(
                {
                    "kind": "block",
                    "joint_id": jid,
                    "fade_start": int(start_pos),
                    "fade_end": int(start_pos + f_len),
                    "fade_length": f_len,
                    "wrap": jid == wrap_joint_id,
                    "from_section": section_ids[a_idx],
                    "to_section": section_ids[b_idx],
                }
            )
            cursor += f_len

    loops_out = {track: np.concatenate(loops[track]) for track in tracks}
    return loops_out, layout
