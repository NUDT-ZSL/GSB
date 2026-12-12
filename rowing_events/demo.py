from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .textutil import int_to_cn


NAMES = [
    "阿海", "林涛", "周宁", "许峰", "陈舟", "苏杭", "高远", "沈川",
    "罗帆", "叶青", "何露", "顾城", "白鹭", "江潮", "程野", "唐舟",
    "陆川", "宋宁", "韩松", "秦岚", "夏禾", "黎舟", "余航", "杜若",
    "邵原", "贺川", "常青", "温宁", "莫帆", "席远",
]

ACTION_LABELS = {
    "rate_up": "提桨频",
    "rate_down": "降桨频",
    "rate_hold": "稳住桨频",
    "paddle_drop": "掉桨",
    "form_fail": "动作跟不上",
    "rhythm_not_back": "节奏未恢复",
}


def _seat_for(index: int) -> str:
    if index < 8:
        return f"右{int_to_cn(index + 1)}"
    if index < 16:
        return f"左{int_to_cn(index - 7)}"
    return f"{index + 1}号位"


def _seat_variant(seat: str, rng: random.Random) -> str:
    if seat.startswith(("右", "左")) and len(seat) >= 2:
        side = seat[0]
        number = seat[1:]
        # 转为阿拉伯数字的等价称谓。
        from .textutil import chinese_to_int

        value = chinese_to_int(number)
        if value is not None and rng.random() < 0.5:
            return f"{side}{value}"
    return seat


def _time_spec(index: int, rng: random.Random) -> tuple[str, str, str, str]:
    """返回 (key, oral_surface, handwritten_surface, canonical_label)。"""
    if index is None:
        index = rng.randint(1, 8)
    mode = rng.choice(("segment", "half", "last"))
    if mode == "segment":
        return f"W:{index}", f"第{int_to_cn(index)}段", f"训练第{index}组", f"第{index}段"
    if mode == "half":
        return "H2", "后半程", "后半段", "后半程"
    return "LAST:2", "最后两分钟", "最后2分钟", "最后2分钟"


def _rate_surface(value: int, handwritten: bool, rng: random.Random) -> tuple[str, str]:
    if handwritten:
        return str(value), str(value)
    if rng.random() < 0.5:
        return f"{int_to_cn(value)}桨", str(value)
    return f"{value} 桨", str(value)


def _anchor_span(text: str, anchor: str, cursor: int = 0) -> tuple[int, int, int]:
    pos = text.find(anchor, cursor)
    if pos < 0:
        pos = text.find(anchor)
    if pos < 0:
        return cursor, cursor, cursor
    return pos, pos + len(anchor), pos + len(anchor)


def _build_content(rng: random.Random, index: int, athlete: dict[str, Any],
                   sequence: int, unknown: bool = False, empty: bool = False) -> dict[str, Any]:
    name = athlete["name"]
    seat = athlete["seat"]
    if unknown:
        subject_o = "五号位"
        subject_h = "5号位"
    else:
        subject_o = name if rng.random() < 0.55 else seat
        subject_h = name if rng.random() < 0.5 else _seat_variant(seat, rng)
    base_rate = rng.choice((24, 26, 28, 30, 32, 34, 36))
    time_index = rng.randint(1, 8)
    tkey, t_oral, t_hand, t_label = _time_spec(time_index, rng)
    template = rng.choice(("up_fail", "hold_speed", "drop_rhythm", "down", "hold_only", "two_windows"))
    events: list[dict[str, Any]] = []
    if empty:
        oral = f"{subject_o}今日按计划完成热身。"
        hand = f"{subject_h} 今日正常。"
        return {
            "index": index,
            "oral": oral,
            "hand": hand,
            "events": [],
            "athlete": athlete,
            "unknown": unknown,
            "sequence": sequence,
        }
    if template == "up_fail":
        rate = min(38, base_rate + rng.choice((2, 4, 6)))
        r_o, r_expected = _rate_surface(rate, False, rng)
        r_h, _ = _rate_surface(rate, True, rng)
        oral = f"{subject_o}在{t_oral}把桨频提到{r_o}，动作明显跟不上。"
        hand = f"{subject_h} {t_hand} 提频{r_h} 跟不上"
        events = [
            {"action": "rate_up", "anchor": "提到", "rate": str(r_expected), "time": t_label},
            {"action": "form_fail", "anchor": "跟不上", "rate": str(r_expected), "time": t_label},
        ]
    elif template == "hold_speed":
        rate = base_rate
        r_o, r_expected = _rate_surface(rate, False, rng)
        r_h, _ = _rate_surface(rate, True, rng)
        oral = f"{subject_o}在{t_oral}稳住{r_o}，船速上来了。"
        hand = f"{subject_h} {t_hand} 稳住{r_h} 船速上来了"
        events = [{"action": "rate_hold", "anchor": "稳住", "rate": str(r_expected), "time": t_label}]
    elif template == "drop_rhythm":
        oral = f"{subject_o}在{t_oral}掉桨，节奏一直没回来。"
        hand = f"{subject_h} {t_hand} 掉桨 节奏没回来"
        events = [
            {"action": "paddle_drop", "anchor": "掉桨", "rate": "drop", "time": t_label},
            {"action": "rhythm_not_back", "anchor": "没回来", "rate": "drop", "time": t_label},
        ]
    elif template == "down":
        rate = max(22, base_rate - rng.choice((2, 4, 6)))
        r_o, r_expected = _rate_surface(rate, False, rng)
        r_h, _ = _rate_surface(rate, True, rng)
        oral = f"{subject_o}在{t_oral}把桨频降到{r_o}。"
        hand = f"{subject_h} {t_hand} 降频{r_h}"
        events = [{"action": "rate_down", "anchor": "降到", "rate": str(r_expected), "time": t_label}]
    elif template == "hold_only":
        rate = base_rate
        r_o, r_expected = _rate_surface(rate, False, rng)
        r_h, _ = _rate_surface(rate, True, rng)
        oral = f"{subject_o}在{t_oral}保持{r_o}，船速掉了。"
        hand = f"{subject_h} {t_hand} 保持{r_h} 船速掉了"
        events = [{"action": "rate_hold", "anchor": "保持", "rate": str(r_expected), "time": t_label}]
    else:
        rate1 = max(24, base_rate - 2)
        rate2 = max(22, base_rate - rng.choice((4, 6, 8)))
        r1_o, rate1_expected = _rate_surface(rate1, False, rng)
        r1_h, _ = _rate_surface(rate1, True, rng)
        oral = f"前半程{subject_o}保持{r1_o}，后半程掉桨，节奏没回来。"
        hand = f"{subject_h} 前半程 保持{r1_h} 后半程 掉桨 节奏没回来"
        events = [
            {"action": "rate_hold", "anchor": "保持", "rate": str(rate1_expected), "time": "前半程"},
            {"action": "paddle_drop", "anchor": "掉桨", "rate": "drop", "time": "后半程"},
            {"action": "rhythm_not_back", "anchor": "没回来", "rate": "drop", "time": "后半程"},
        ]
    return {
        "index": index,
        "oral": oral,
        "hand": hand,
        "events": events,
        "athlete": athlete,
        "unknown": unknown,
        "sequence": sequence,
    }


def _record_and_annotations(content: dict[str, Any], date: str, content_id: str,
                            annotate: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    athlete = content["athlete"]
    records = [
        {
            "record_id": f"O{content['index']:07d}",
            "sequence_id": f"S{content['sequence'] + 1:03d}",
            "date": date,
            "mode": "oral",
            "content_id": content_id,
            "text": content["oral"],
            "athlete_id": "" if content["unknown"] else athlete["athlete_id"],
            "seat": "" if content["unknown"] else athlete["seat"],
        },
        {
            "record_id": f"H{content['index']:07d}",
            "sequence_id": f"S{content['sequence'] + 1:03d}",
            "date": date,
            "mode": "handwritten",
            "content_id": content_id,
            "text": content["hand"],
            "athlete_id": "" if content["unknown"] else athlete["athlete_id"],
            "seat": "" if content["unknown"] else athlete["seat"],
        },
    ]
    annotations: list[dict[str, Any]] = []
    if not annotate or content["unknown"] or not content["events"]:
        return records, annotations
    for mode_idx, record in enumerate(records):
        text = record["text"]
        cursor = 0
        for event_idx, event in enumerate(content["events"]):
            start, end, cursor = _anchor_span(text, event["anchor"], cursor)
            annotations.append(
                {
                    "annotation_id": f"AN{record['record_id']}-{event_idx + 1}",
                    "record_id": record["record_id"],
                    "action_type": ACTION_LABELS[event["action"]],
                    "athlete": athlete["name"],
                    "seat": athlete["seat"],
                    "rate_level": event["rate"],
                    "time_window": event["time"],
                    "predicate_start": start,
                    "predicate_end": end,
                    "span_start": 0,
                    "span_end": len(text),
                }
            )
    return records, annotations


def generate_demo(output_dir: str | Path, record_count: int = 1500,
                  athlete_count: int = 16, seed: int = 20261212,
                  sequences: int = 20) -> dict[str, Any]:
    rng = random.Random(seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    athlete_count = max(8, min(30, athlete_count))
    athletes = []
    for i in range(athlete_count):
        athletes.append(
            {
                "athlete_id": f"A{i + 1:03d}",
                "name": NAMES[i % len(NAMES)],
                "seat": _seat_for(i),
                "aliases": [NAMES[i % len(NAMES)]],
            }
        )
    records: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    date = "2026-12-12"
    target_contents = max(1, (record_count + 1) // 2)
    for idx in range(target_contents):
        athlete = rng.choice(athletes)
        seq = idx % max(1, sequences)
        unknown = idx > 0 and idx % 47 == 0
        empty = idx > 0 and idx % 113 == 0
        content = _build_content(rng, idx, athlete, seq, unknown=unknown, empty=empty)
        content_id = f"C{idx + 1:07d}"
        recs, anns = _record_and_annotations(content, date, content_id, annotate=True)
        for rec in recs:
            if len(records) < record_count:
                records.append(rec)
        annotations.extend(anns)
    # 保证记录数恰为请求值；奇数时最后一条保留口述记录。
    records = records[:record_count]
    valid_record_ids = {r["record_id"] for r in records}
    annotations = [a for a in annotations if a["record_id"] in valid_record_ids]

    manifest = {
        "records": "records.jsonl",
        "annotations": "annotations.jsonl",
        "roster": "roster.json",
        "positions": "positions.json",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "records.jsonl").open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False))
            fh.write("\n")
    with (out / "annotations.jsonl").open("w", encoding="utf-8") as fh:
        for ann in annotations:
            fh.write(json.dumps(ann, ensure_ascii=False))
            fh.write("\n")
    (out / "roster.json").write_text(json.dumps(athletes, ensure_ascii=False, indent=2), encoding="utf-8")
    positions = {}
    for athlete in athletes:
        seat = athlete["seat"]
        positions[seat] = {"athlete_id": athlete["athlete_id"], "seat": seat}
        from .textutil import chinese_to_int

        value = chinese_to_int(seat[1:]) if seat.startswith(("右", "左")) else None
        if value is not None:
            positions[f"{seat[0]}{value}"] = {"athlete_id": athlete["athlete_id"], "seat": seat}
    (out / "positions.json").write_text(json.dumps(positions, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_dir": str(out),
        "records": len(records),
        "annotations": len(annotations),
        "athletes": len(athletes),
        "sequences": sequences,
        "seed": seed,
    }
