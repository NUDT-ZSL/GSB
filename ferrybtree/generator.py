"""按固定整数种子生成渡轮验票事件样本与操作脚本（仅用 random/json/文件系统）。"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

DEFAULT_SEED = 20261207

VOYAGES = [f"V{index:02d}" for index in range(1, 7)]
DOCKS = ["D01", "D02", "D03", "D04"]
TICKET_TYPES = ["ADULT", "CHILD", "SENIOR", "GROUP"]
TERMINAL_STATUSES = ["VERIFIED", "VERIFIED", "VERIFIED", "RECHECKED", "VOID"]

# 2026-12-07 当天的紧凑整数时刻基数：202612070000，编码 hh*100+mm
DAY_BASE = 202612070000

VOYAGE_WINDOWS: dict[str, tuple[int, int, int, int]] = {
    "V01": (5, 40, 8, 20),
    "V02": (6, 0, 9, 30),
    "V03": (7, 10, 10, 40),
    "V04": (8, 0, 12, 10),
    "V05": (12, 0, 15, 30),
    "V06": (16, 0, 21, 30),
}


def encode_time(hour: int, minute: int) -> int:
    return DAY_BASE + hour * 100 + minute


def _minutes_between(start_h: int, start_m: int, end_h: int, end_m: int) -> int:
    return (end_h * 60 + end_m) - (start_h * 60 + start_m)


def _decode_offset(start_h: int, start_m: int, offset_minutes: int) -> int:
    total = start_h * 60 + start_m + offset_minutes
    return encode_time(total // 60, total % 60)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def generate_samples(workspace: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    """生成 ``samples/`` 下的事件 JSONL 与操作脚本，重复调用结果完全一致。"""

    workspace = Path(workspace)
    sample_dir = workspace / "samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    script_rng = random.Random(seed + 1009)

    good_records: list[dict[str, Any]] = []
    voyage_times: dict[str, list[int]] = {voyage: [] for voyage in VOYAGES}
    serial_counter = 0

    for voyage in VOYAGES:
        start_h, start_m, end_h, end_m = VOYAGE_WINDOWS[voyage]
        span = _minutes_between(start_h, start_m, end_h, end_m)
        count = rng.randint(26, 34)
        offsets = sorted(rng.sample(range(span + 1), count))
        times = [_decode_offset(start_h, start_m, offset) for offset in offsets]
        voyage_times[voyage] = times
        for logic_time in times:
            serial_counter += 1
            good_records.append(
                {
                    "serial": f"F{serial_counter:06d}",
                    "voyage_id": voyage,
                    "dock_id": rng.choice(DOCKS),
                    "logic_time": logic_time,
                    "ticket_type": rng.choices(
                        TICKET_TYPES, weights=[60, 15, 12, 13], k=1
                    )[0],
                    "status": rng.choice(TERMINAL_STATUSES),
                }
            )

    # 终端补传顺序与船次生成顺序不同：固定种子洗牌，模拟多终端交错上传。
    upload_order = list(good_records)
    rng.shuffle(upload_order)
    good_by_serial = {record["serial"]: record for record in good_records}

    # 缺陷插入位置（相对于洗牌后正常记录列表的下标）。复用既有流水号/键的缺陷，
    # 其来源正本必须位于插入点之前，保证解析器按行序先见到正本、再把缺陷行判错。
    defect_plans: list[tuple[str, int]] = [
        ("DUPLICATE_SERIAL", 24),
        ("DUPLICATE_SERIAL", 64),
        ("MISSING_VOYAGE_ABSENT", 96),
        ("MISSING_VOYAGE_BLANK", 128),
        ("DUPLICATE_KEY", 150),
        ("DUPLICATE_KEY", 172),
    ]
    defect_items = _build_defect_rows(upload_order, voyage_times, rng, defect_plans)

    final_rows: list[dict[str, Any]] = list(upload_order)
    for position, defect in sorted(defect_items, key=lambda item: item[0], reverse=True):
        final_rows.insert(position, defect)

    events_path = sample_dir / "ticket_events.jsonl"
    events_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in final_rows) + "\n",
        encoding="utf-8",
    )

    # ---- 操作脚本：第二批补传插入段 -------------------------------------
    steps: list[dict[str, Any]] = []
    catchup_serials: list[str] = []
    extra_times: dict[str, set[int]] = {v: set(voyage_times[v]) for v in VOYAGES}
    for index in range(24):
        voyage = VOYAGES[index % len(VOYAGES)]
        start_h, start_m, end_h, end_m = VOYAGE_WINDOWS[voyage]
        base_offset = _minutes_between(start_h, start_m, end_h, end_m)
        for attempt in range(50):
            offset = base_offset + script_rng.randint(10, 180)
            logic_time = _decode_offset(start_h, start_m, offset)
            if logic_time not in extra_times[voyage]:
                break
        extra_times[voyage].add(logic_time)
        voyage_times[voyage].append(logic_time)
        serial_counter += 1
        serial = f"F{serial_counter:06d}"
        catchup_serials.append(serial)
        record = {
            "serial": serial,
            "voyage_id": voyage,
            "dock_id": script_rng.choice(DOCKS),
            "logic_time": logic_time,
            "ticket_type": script_rng.choices(TICKET_TYPES, weights=[60, 15, 12, 13], k=1)[0],
            "status": script_rng.choice(TERMINAL_STATUSES),
        }
        steps.append({"op": "insert", "phase": "catchup_insert", "record": record})

    # ---- 按流水号撤回的删除段 -------------------------------------------
    all_serials = list(good_by_serial.keys()) + catchup_serials
    delete_serials = script_rng.sample(all_serials, 34)
    for serial in delete_serials:
        steps.append(
            {
                "op": "delete",
                "phase": "withdraw_recheck",
                "serial": serial,
                "reason": "撤回重验：检票员按流水号撤回该验票事件并删除索引键",
            }
        )

    # ---- 跨页时间范围查询点 ---------------------------------------------
    query_index = 0
    for voyage in VOYAGES:
        times = sorted(voyage_times[voyage])
        steps.append(
            {
                "op": "range_query",
                "phase": "range_lookup",
                "voyage": voyage,
                "time_from": times[0],
                "time_to": times[-1],
                "label": f"{voyage}-全时段宽范围（跨全部叶页）",
            }
        )
        query_index += 1
        middle = len(times) // 2
        low_index = max(0, middle - 1)
        high_index = min(len(times) - 1, middle + 1)
        steps.append(
            {
                "op": "range_query",
                "phase": "range_lookup",
                "voyage": voyage,
                "time_from": times[low_index],
                "time_to": times[high_index],
                "label": f"{voyage}-中段窄范围（可能跨相邻叶页）",
            }
        )
        query_index += 1
    exact_voyage = "V03"
    exact_time = sorted(voyage_times[exact_voyage])[len(voyage_times[exact_voyage]) // 2]
    steps.append(
        {
            "op": "range_query",
            "phase": "range_lookup",
            "voyage": exact_voyage,
            "time_from": exact_time,
            "time_to": exact_time,
            "label": "V03-精确时刻点查（边界等值）",
        }
    )

    script_payload = {
        "seed": seed,
        "generator": "ferrybtree.generator.generate_samples",
        "description": "固定种子操作脚本：第二批补传插入段 -> 按流水号撤回删除段 -> 跨页范围查询点",
        "segment_order": ["catchup_insert", "withdraw_recheck", "range_lookup"],
        "step_count": len(steps),
        "steps": steps,
    }
    script_path = sample_dir / "operation_script.json"
    _write_json(script_path, script_payload)

    meta = {
        "seed": seed,
        "event_file": "samples/ticket_events.jsonl",
        "script_file": "samples/operation_script.json",
        "voyages": VOYAGES,
        "dock_count": len(DOCKS),
        "good_record_count": len(good_records),
        "defect_row_count": len(defect_items),
        "catchup_insert_count": len(catchup_serials),
        "delete_count": len(delete_serials),
        "query_count": query_index + 1,
        "serial_scheme": "F%06d，初始批按船次生成顺序编号，文件内按种子洗牌",
        "time_encoding": "YYYYMMDDHHMM 紧凑整数（Asia/Shanghai 当日逻辑时刻）",
    }
    _write_json(sample_dir / "generation_meta.json", meta)
    return {
        "events": events_path,
        "script": script_path,
        "meta": sample_dir / "generation_meta.json",
    }


def _build_defect_rows(
    upload_order: list[dict[str, Any]],
    voyage_times: dict[str, list[int]],
    rng: random.Random,
    plans: list[tuple[str, int]],
) -> list[tuple[int, dict[str, Any]]]:
    """按计划构造 6 条缺陷记录，返回 ``(插入位置, 记录)``。

    2 条重复流水号、2 条船次缺失（缺键/空串各一）、2 条键重复。
    复用既有流水号或键的缺陷，其来源从插入点之前的正常记录中选取。
    """

    items: list[tuple[int, dict[str, Any]]] = []
    fresh_serial = 9000001
    dup_key_seq = 0

    for kind, position in plans:
        if kind == "DUPLICATE_SERIAL":
            source = rng.choice(upload_order[:position])
            other_voyage = rng.choice([v for v in VOYAGES if v != source["voyage_id"]])
            dup_time = _fresh_time(other_voyage, set(voyage_times[other_voyage]), rng)
            row = {
                "serial": source["serial"],
                "voyage_id": other_voyage,
                "dock_id": rng.choice(DOCKS),
                "logic_time": dup_time,
                "ticket_type": rng.choice(TICKET_TYPES),
                "status": rng.choice(TERMINAL_STATUSES),
                "_defect": "DUPLICATE_SERIAL",
            }
        elif kind == "MISSING_VOYAGE_ABSENT":
            row = {
                "serial": f"F{fresh_serial:06d}",
                "dock_id": rng.choice(DOCKS),
                "logic_time": encode_time(rng.randint(5, 21), rng.randint(0, 59)),
                "ticket_type": "SENIOR",
                "status": "VERIFIED",
                "_defect": "MISSING_VOYAGE_ABSENT",
            }
            fresh_serial += 1
        elif kind == "MISSING_VOYAGE_BLANK":
            row = {
                "serial": f"F{fresh_serial:06d}",
                "voyage_id": "",
                "dock_id": rng.choice(DOCKS),
                "logic_time": encode_time(rng.randint(5, 21), rng.randint(0, 59)),
                "ticket_type": "GROUP",
                "status": "VERIFIED",
                "_defect": "MISSING_VOYAGE_BLANK",
            }
            fresh_serial += 1
        elif kind == "DUPLICATE_KEY":
            source = rng.choice(upload_order[:position])
            row = {
                "serial": f"F{fresh_serial + dup_key_seq:06d}",
                "voyage_id": source["voyage_id"],
                "dock_id": rng.choice(DOCKS),
                "logic_time": source["logic_time"],
                "ticket_type": rng.choice(TICKET_TYPES),
                "status": rng.choice(TERMINAL_STATUSES),
                "_defect": "DUPLICATE_KEY",
            }
            dup_key_seq += 1
        else:
            raise ValueError(f"未知缺陷类型：{kind}")
        items.append((position, row))
    return items


def _fresh_time(voyage: str, used: set[int], rng: random.Random) -> int:
    start_h, start_m, end_h, end_m = VOYAGE_WINDOWS[voyage]
    for _ in range(200):
        offset = _minutes_between(start_h, start_m, end_h, end_m) + rng.randint(5, 240)
        candidate = _decode_offset(start_h, start_m, offset)
        if candidate not in used:
            return candidate
    return encode_time(23, 59)
