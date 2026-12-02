"""Deterministic text timeline rendering for draw sequences."""

from __future__ import annotations

from typing import Any

from .errors import InputError
from .model import Event


def build_code_map(events: list[Event], rare_ids: set[int] | frozenset[int]) -> dict[int, str]:
    rare_cursor = 0
    common_cursor = 0
    code_map: dict[int, str] = {}
    for event in events:
        if event.event_id in rare_ids:
            rare_cursor += 1
            code_map[event.event_id] = f"R{rare_cursor}"
        else:
            common_cursor += 1
            code_map[event.event_id] = f"C{common_cursor}"
    return code_map


def render_timeline(
    records: list[dict[str, Any]],
    events: list[Event],
    rare_ids: set[int] | frozenset[int],
    *,
    start_round: int = 1,
    end_round: int | None = None,
    chunk_width: int = 24,
) -> str:
    if isinstance(start_round, bool) or not isinstance(start_round, int) or start_round < 1:
        raise InputError("时间轴起始轮次必须是正整数")
    if isinstance(chunk_width, bool) or not isinstance(chunk_width, int) or chunk_width <= 0:
        raise InputError("时间轴块宽度必须是正整数")

    max_round = max(int(record["round"]) for record in records)
    if end_round is None:
        end_round = max_round
    if isinstance(end_round, bool) or not isinstance(end_round, int) or end_round < start_round:
        raise InputError("时间轴结束轮次必须不小于起始轮次")
    if start_round > max_round or end_round > max_round:
        raise InputError(
            f"时间轴范围超出记录范围：请求 {start_round}-{end_round}，实际 1-{max_round}"
        )

    code_map = build_code_map(events, rare_ids)
    selected_records = [
        record
        for record in sorted(records, key=lambda item: int(item["round"]))
        if start_round <= int(record["round"]) <= end_round
    ]
    if not selected_records:
        raise InputError("指定时间轴范围内没有抽取记录")

    tokens: dict[int, str] = {}
    for record in selected_records:
        round_number = int(record["round"])
        code = code_map[int(record["selected_event_id"])]
        if bool(record["forced_by_guarantee"]):
            tokens[round_number] = f"{code}*"
        else:
            tokens[round_number] = code

    cell_width = max(3, max(len(token) for token in tokens.values()))
    lines: list[str] = [
        f"抽取结果时间轴（轮次 {start_round}-{end_round}；每块最多 {chunk_width} 轮）",
        "每个单元格对应一轮；Marker 为事件简写，后缀 * 表示保底强制。",
    ]

    for chunk_start in range(start_round, end_round + 1, chunk_width):
        chunk_end = min(chunk_start + chunk_width - 1, end_round)
        rounds = list(range(chunk_start, chunk_end + 1))
        chunk_records = [
            record for record in selected_records if chunk_start <= int(record["round"]) <= chunk_end
        ]

        lines.append("")
        lines.append(f"-- rounds {chunk_start}-{chunk_end} --")
        lines.append(
            "Round  "
            + " ".join(f"{round_number:>{cell_width}}" for round_number in rounds)
        )
        lines.append(
            "Marker "
            + " ".join(
                f"{tokens[round_number]:<{cell_width}}" for round_number in rounds
            )
        )
        lines.append(
            "Pity   "
            + " ".join(
                f"{'*' if bool(record['forced_by_guarantee']) else '·':^{cell_width}}"
                for record in chunk_records
            )
        )
        lines.append(
            "Counter"
            + " "
            + " ".join(
                f"{int(record['pity_counter_after']):>{cell_width}}"
                for record in chunk_records
            )
        )

    rare_rounds = [
        int(record["round"])
        for record in selected_records
        if bool(record["selected_in_rare_set"])
    ]
    forced_rounds = [
        int(record["round"])
        for record in selected_records
        if bool(record["forced_by_guarantee"])
    ]
    rare_gaps = [
        current - previous
        for previous, current in zip(rare_rounds, rare_rounds[1:])
    ]

    lines.append("")
    lines.append("分布摘要")
    lines.append(f"  范围内稀有结果轮次（{len(rare_rounds)}）: {', '.join(map(str, rare_rounds)) or '无'}")
    lines.append(f"  范围内保底触发轮次（{len(forced_rounds)}）: {', '.join(map(str, forced_rounds)) or '无'}")
    lines.append(f"  相邻稀有结果间隔: {', '.join(map(str, rare_gaps)) or '无'}")

    lines.append("")
    lines.append("图例")
    for event in events:
        code = code_map[event.event_id]
        rare_tag = "稀有集合" if event.event_id in rare_ids else "普通事件"
        lines.append(
            f"  {code:<5} event_id={event.event_id} | {rare_tag} | "
            f"rarity={event.rarity} | base_weight={event.weight} | "
            f"name={event.name or ''}"
        )
    lines.append("  Marker 后缀 `*` 与 Pity 行的 `*` 均表示该轮由保底规则强制。")
    lines.append("  Pity 行的 `·` 表示该轮为普通抽取；Counter 行为抽取后的保底计数器。")

    return "\n".join(lines) + "\n"
