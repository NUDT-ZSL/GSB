#!/usr/bin/env python3
"""Generate a reproducible measurement/reconnect fixture using standard Python."""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any


def read_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    required = {
        "seed",
        "batch_size",
        "base_record_count",
        "gateways",
        "instruments",
        "unit_variants",
        "reconnects",
        "late_update_cases",
        "boundary_cases",
    }
    missing = sorted(required - set(config))
    if missing:
        raise ValueError(f"配置缺少字段: {', '.join(missing)}")
    return config


def choose_instrument(
    config: dict[str, Any], base_seq: int
) -> dict[str, Any]:
    instruments = config["instruments"]
    return instruments[(base_seq - 1) % len(instruments)]


def choose_gateway(config: dict[str, Any], base_seq: int) -> str:
    gateways = config["gateways"]
    return gateways[(base_seq - 1) % len(gateways)]


def measurement_value(
    rng: random.Random, declaration: dict[str, Any]
) -> float:
    return round(
        rng.uniform(
            float(declaration["value_min"]),
            float(declaration["value_max"]),
        ),
        6,
    )


def make_record(
    *,
    arrival_seq: int,
    instrument: dict[str, Any],
    gateway_id: str,
    measurement_tick: int,
    value: float,
    rng: random.Random,
    config: dict[str, Any],
    source_type: str,
    original_arrival_seq: int | None = None,
) -> dict[str, Any]:
    variants = config["unit_variants"][instrument["canonical_unit"]]
    return {
        "arrival_seq": arrival_seq,
        "batch_id": "",
        "gateway_id": gateway_id,
        "instrument_id": instrument["instrument_id"],
        "measurement_tick": measurement_tick,
        "measurement_value": value,
        "original_arrival_seq": original_arrival_seq,
        "source_type": source_type,
        "unit": rng.choice(variants),
    }


def generate(config: dict[str, Any]) -> dict[str, Any]:
    rng = random.Random(int(config["seed"]))
    rows: list[dict[str, Any]] = []
    base_history: list[dict[str, Any]] = []
    reconnect_output: list[dict[str, Any]] = []
    cumulative_gap = 0
    reconnect_by_base = {
        int(item["after_base_seq"]): item for item in config["reconnects"]
    }

    for base_seq in range(1, int(config["base_record_count"]) + 1):
        instrument = choose_instrument(config, base_seq)
        gateway_id = choose_gateway(config, base_seq)
        arrival_seq = len(rows) + 1
        logical_tick = arrival_seq + cumulative_gap
        row = make_record(
            arrival_seq=arrival_seq,
            instrument=instrument,
            gateway_id=gateway_id,
            measurement_tick=logical_tick,
            value=measurement_value(rng, instrument),
            rng=rng,
            config=config,
            source_type="base",
        )
        rows.append(row)
        base_history.append(dict(row))

        reconnect = reconnect_by_base.get(base_seq)
        if reconnect is None:
            continue

        target_gateway = str(reconnect["gateway_id"])
        candidates = [
            record
            for record in base_history
            if record["gateway_id"] == target_gateway
        ]
        resent_records: list[dict[str, Any]] = []
        seen_indices: set[int] = set()
        for offset in reconnect["resent_offsets"]:
            candidate_index = max(0, len(candidates) - int(offset))
            if candidate_index in seen_indices:
                continue
            seen_indices.add(candidate_index)
            source = candidates[candidate_index]
            resent = dict(source)
            resent["arrival_seq"] = len(rows) + 1
            resent["batch_id"] = ""
            resent["original_arrival_seq"] = source["arrival_seq"]
            resent["source_type"] = "resend"
            rows.append(resent)
            resent_records.append(resent)

        reconnect_output.append(
            {
                "after_arrival_seq": len(rows) - len(resent_records),
                "after_base_seq": base_seq,
                "gateway_id": target_gateway,
                "gap_ticks": int(reconnect["gap_ticks"]),
                "resent_base_seqs": [
                    int(record["original_arrival_seq"])
                    for record in resent_records
                ],
            }
        )
        cumulative_gap += int(reconnect["gap_ticks"])

    used_ticks = {int(row["measurement_tick"]) for row in rows}

    def next_unused_tick(preferred: int) -> int:
        tick = preferred
        while tick in used_ticks:
            tick -= 1
        used_ticks.add(tick)
        return tick

    declarations = {
        item["instrument_id"]: item for item in config["instruments"]
    }

    for case in config["late_update_cases"]:
        instrument = declarations[case["instrument_id"]]
        next_logical = len(rows) + 1 + cumulative_gap
        tick = next_unused_tick(next_logical - 2)
        for gateway_id in case["gateways"]:
            row = make_record(
                arrival_seq=len(rows) + 1,
                instrument=instrument,
                gateway_id=gateway_id,
                measurement_tick=tick,
                value=measurement_value(rng, instrument),
                rng=rng,
                config=config,
                source_type=f"late_update_{case['kind']}",
            )
            rows.append(row)

    for case in config["boundary_cases"]:
        instrument = declarations[case["instrument_id"]]
        arrival_seq = len(rows) + 1
        logical_tick = arrival_seq + cumulative_gap
        window = int(instrument["late_window_ticks"])
        tick = logical_tick - window - int(case["relative_to_window"])
        row = make_record(
            arrival_seq=arrival_seq,
            instrument=instrument,
            gateway_id=choose_gateway(config, arrival_seq),
            measurement_tick=tick,
            value=measurement_value(rng, instrument),
            rng=rng,
            config=config,
            source_type=str(case["source_type"]),
        )
        rows.append(row)

    batch_size = int(config["batch_size"])
    for index, row in enumerate(rows):
        row["batch_id"] = f"B{index // batch_size + 1:03d}"

    declarations_output = [
        {
            "canonical_unit": item["canonical_unit"],
            "dedup_scheme": item["dedup_scheme"],
            "instrument_id": item["instrument_id"],
            "late_window_ticks": int(item["late_window_ticks"]),
        }
        for item in config["instruments"]
    ]
    return {
        "records": rows,
        "reconnect_events": reconnect_output,
        "instrument_declarations": declarations_output,
    }


def write_outputs(output_dir: Path, generated: dict[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "records.jsonl").open("w", encoding="utf-8") as handle:
        for row in generated["records"]:
            handle.write(
                json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
            )
    for filename, key in (
        ("reconnect_events.json", "reconnect_events"),
        ("instrument_declarations.json", "instrument_declarations"),
    ):
        (output_dir / filename).write_text(
            json.dumps(
                generated[key],
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成固定种子的测量记录流与重连事件")
    parser.add_argument("--config", default="sample_config.json")
    parser.add_argument(
        "--out-dir",
        default=None,
        help="覆盖 sample_config.json 中的 output_dir",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="允许覆盖输出目录中已有的三个样本文件",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config)
    try:
        config = read_config(config_path)
        output_dir = Path(args.out_dir or config.get("output_dir", "generated_fixture"))
        existing = [
            output_dir / name
            for name in (
                "records.jsonl",
                "reconnect_events.json",
                "instrument_declarations.json",
            )
            if (output_dir / name).exists()
        ]
        if existing and not args.force:
            raise FileExistsError(
                f"输出文件已存在: {', '.join(str(path) for path in existing)}; "
                "使用 --force 覆盖"
            )
        generated = generate(config)
        write_outputs(output_dir, generated)
        print(
            json.dumps(
                {
                    "seed": config["seed"],
                    "output_dir": str(output_dir),
                    "record_count": len(generated["records"]),
                    "reconnect_count": len(generated["reconnect_events"]),
                    "instrument_count": len(
                        generated["instrument_declarations"]
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        print(f"生成样本失败: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

