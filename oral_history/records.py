"""Speaker-attribution records and round boundary validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .audio import Recording
from .errors import turn_coverage_error, turn_record_error


def _get_any(record: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in record:
            return record[name]
    return None


def _sample_index(
    record: dict[str, Any],
    sample_rate: int,
    sample_names: tuple[str, ...],
    time_names: tuple[str, ...],
    *,
    round_id: str,
    which: str,
) -> int:
    sample_value = _get_any(record, sample_names)
    if sample_value is not None:
        try:
            return int(sample_value)
        except (TypeError, ValueError) as exc:
            raise turn_record_error(
                f"轮次 {round_id} 的 {which} 采样索引无效",
                round_id=round_id,
                field=sample_names[0],
                value=sample_value,
            ) from exc
    time_value = _get_any(record, time_names)
    if time_value is not None:
        try:
            return int(round(float(time_value) * sample_rate))
        except (TypeError, ValueError) as exc:
            raise turn_record_error(
                f"轮次 {round_id} 的 {which} 时刻无效",
                round_id=round_id,
                field=time_names[0],
                value=time_value,
            ) from exc
    raise turn_record_error(
        f"轮次 {round_id} 缺少 {which} 起止字段",
        round_id=round_id,
        accepted_sample_fields=list(sample_names),
        accepted_time_fields=list(time_names),
    )


def parse_turn_records(
    payload: dict[str, Any],
    recording: Recording,
    *,
    path: str | Path,
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise turn_record_error("轮次记录根节点必须是 JSON 对象", path=str(path))
    declared_rate = payload.get("sample_rate")
    if declared_rate is not None and int(declared_rate) != recording.sample_rate:
        raise turn_record_error(
            "轮次记录声明的采样率与录音不一致",
            path=str(path),
            declared_sample_rate=declared_rate,
            recording_sample_rate=recording.sample_rate,
        )
    declared_channels = payload.get("channels", payload.get("channel_count"))
    if declared_channels is not None and int(declared_channels) != recording.channel_count:
        raise turn_record_error(
            "轮次记录声明的声道数与录音不一致",
            path=str(path),
            declared_channels=declared_channels,
            recording_channels=recording.channel_count,
        )
    raw_records = payload.get("turns", payload.get("rounds"))
    if not isinstance(raw_records, list) or not raw_records:
        raise turn_record_error("轮次记录缺少非空 turns/rounds 数组", path=str(path))

    rounds: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_records, start=1):
        if not isinstance(raw, dict):
            raise turn_record_error(
                "轮次记录条目必须是对象",
                path=str(path),
                index=index,
            )
        round_id = str(
            _get_any(raw, ("round_id", "turn_id", "segment_id", "id")) or f"R{index}"
        )
        if round_id in seen_ids:
            raise turn_record_error(
                f"轮次编号重复: {round_id}",
                path=str(path),
                round_id=round_id,
            )
        seen_ids.add(round_id)
        speaker = _get_any(raw, ("speaker", "speaker_id", "role", "attribution"))
        if speaker is None or str(speaker).strip() == "":
            raise turn_record_error(
                f"轮次 {round_id} 缺少说话人归属",
                path=str(path),
                round_id=round_id,
            )
        start_sample = _sample_index(
            raw,
            recording.sample_rate,
            ("start_sample", "start_index"),
            ("start_time_sec", "start_time", "start_sec", "start"),
            round_id=round_id,
            which="起始",
        )
        end_sample = _sample_index(
            raw,
            recording.sample_rate,
            ("end_sample", "end_index"),
            ("end_time_sec", "end_time", "end_sec", "end"),
            round_id=round_id,
            which="结束",
        )
        rounds.append(
            {
                "round_id": round_id,
                "speaker": str(speaker),
                "start_sample": start_sample,
                "end_sample": end_sample,
                "source_start_time_sec": raw.get("start_time_sec", raw.get("start_time", raw.get("start_sec"))),
                "source_end_time_sec": raw.get("end_time_sec", raw.get("end_time", raw.get("end_sec"))),
            }
        )

    rounds.sort(key=lambda item: (item["start_sample"], item["end_sample"]))
    total = recording.frame_count
    for index, item in enumerate(rounds):
        start = item["start_sample"]
        end = item["end_sample"]
        if start < 0 or end > total or start >= end:
            raise turn_coverage_error(
                f"轮次 {item['round_id']} 的样本范围 [{start},{end}) 越界或为空",
                path=str(path),
                round_id=item["round_id"],
                start_sample=start,
                end_sample=end,
                recording_samples=total,
            )
        item["sample_count"] = end - start
        if index == 0:
            if start != 0:
                raise turn_coverage_error(
                    f"录音开头存在未说明空档: [0,{start})",
                    path=str(path),
                    unexplained_start=0,
                    unexplained_end=start,
                )
        else:
            previous_end = rounds[index - 1]["end_sample"]
            if start < previous_end:
                raise turn_coverage_error(
                    f"轮次 {rounds[index - 1]['round_id']} 与 {item['round_id']} 重叠",
                    path=str(path),
                    previous_end=previous_end,
                    current_start=start,
                    overlap_samples=previous_end - start,
                )
            if start > previous_end:
                raise turn_coverage_error(
                    f"轮次之间存在未说明空档: [{previous_end},{start})",
                    path=str(path),
                    previous_round_id=rounds[index - 1]["round_id"],
                    current_round_id=item["round_id"],
                    unexplained_start=previous_end,
                    unexplained_end=start,
                    gap_samples=start - previous_end,
                )
        if index == len(rounds) - 1 and end != total:
            raise turn_coverage_error(
                f"录音结尾存在未说明空档: [{end},{total})",
                path=str(path),
                unexplained_start=end,
                unexplained_end=total,
                gap_samples=total - end,
            )
    return rounds


def load_turn_records(path: str | Path, recording: Recording) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        raise turn_record_error("轮次记录文件不存在", path=str(path))
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise turn_record_error(
            f"无法读取轮次记录: {exc}",
            path=str(path),
        ) from exc
    return parse_turn_records(payload, recording, path=path)


def load_json(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise turn_record_error(f"无法读取 JSON: {exc}", path=str(path)) from exc
    if not isinstance(payload, dict):
        raise turn_record_error("JSON 根节点必须是对象", path=str(path))
    return payload
