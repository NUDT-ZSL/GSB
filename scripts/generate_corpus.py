"""Generate reproducible base/growth tide corpora and independent oracles."""

from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tide_platform.engine import EngineConfig, TideEngine
from tide_platform.model import TideModel
from tide_platform.output import write_overall_artifacts
from tide_platform.parsing import load_observations

HEADER = [
    "样本编号",
    "站位编号",
    "深度档",
    "波长采样点数",
    "整数量化潮位值",
    "有效位置掩码",
    "尾部补位点位长度",
    "到达序号",
    "样本计权",
    "重复送检标记",
    "作废标记",
]


def make_record(
    rng: np.random.Generator,
    sample_id: str,
    station_id: str,
    depth_band: str,
    max_length: int,
    *,
    force_invalid: bool = False,
    force_single: bool = False,
    force_high_padding: bool = False,
    force_void: bool = False,
) -> dict[str, object]:
    if force_invalid:
        length = int(rng.integers(32, max(33, min(max_length, 300))))
    else:
        length = int(
            rng.choice(
                [max_length, max_length, max_length, max(48, max_length // 2), max(32, max_length // 4)]
            )
        )
    t = np.arange(length, dtype=np.float64) / float(max_length)
    phase = rng.uniform(0.0, 2.0 * math.pi)
    kind = int(rng.integers(0, 4))
    if kind == 0:
        signal = np.sin(2 * np.pi * 2.0 * t + phase)
        signal += 0.20 * np.sin(2 * np.pi * 4.0 * t)
    elif kind == 1:
        signal = np.sin(2 * np.pi * 1.0 * t + phase)
    elif kind == 2:
        signal = 0.8 * np.sin(2 * np.pi * 1.0 * t + phase)
        signal += 0.8 * np.sin(2 * np.pi * 2.0 * t + 0.4 * phase)
    else:
        signal = 0.7 * np.sin(2 * np.pi * 1.0 * t + phase)
        signal += 0.35 * np.sin(2 * np.pi * 0.5 * t)
    signal += rng.normal(0.0, 0.12, size=length)
    values = np.rint(signal * rng.uniform(40, 160) + rng.uniform(-60, 60)).astype(
        np.int32
    )
    mask = np.ones(length, dtype=bool)
    if force_high_padding:
        tail = int(length * rng.uniform(0.42, 0.60))
    else:
        tail = int(length * rng.uniform(0.0, 0.60))
    tail = min(tail, length)
    if tail:
        mask[length - tail :] = False

    if force_single:
        mask[:] = False
        mask[int(rng.integers(0, length))] = True
        tail = 0
    if force_invalid:
        mask[:] = False
        tail = length

    return {
        "sample_id": sample_id,
        "station_id": station_id,
        "depth_band": depth_band,
        "length": length,
        "values": values,
        "mask": mask,
        "tail": tail,
        "weight": float(rng.uniform(0.35, 2.5)),
        "void": bool(force_void),
    }


def format_row(record: dict[str, object], arrival_seq: int, duplicate: bool = False) -> list[str]:
    values = record["values"]
    mask = record["mask"]
    assert isinstance(values, np.ndarray) and isinstance(mask, np.ndarray)
    return [
        str(record["sample_id"]),
        str(record["station_id"]),
        str(record["depth_band"]),
        str(record["length"]),
        ",".join(str(int(value)) for value in values),
        "".join("1" if value else "0" for value in mask),
        str(record["tail"]),
        str(arrival_seq),
        format(float(record["weight"]), ".9g"),
        "1" if duplicate else "0",
        "1" if record["void"] else "0",
    ]


def write_corpus(
    path: Path,
    *,
    count: int,
    max_length: int,
    seed: int,
    station_count: int,
) -> int:
    rng = np.random.default_rng(seed)
    raw_rows = 0
    high_padding_target = max(1, int(count * 0.10))
    edge_invalid = 12
    edge_single = 12
    edge_void = 18
    edge_multi_depth = 15
    rows: list[list[str]] = []

    for index in range(count):
        station_number = (index % station_count) + 1
        station_id = f"ST{station_number:03d}"
        depth_band = ["D0", "D1", "D2"][index % 3] if index % 17 == 0 else "D0"
        sample_id = f"S{index + 1:06d}"
        force_high = index < high_padding_target
        force_invalid = index < edge_invalid
        force_single = edge_invalid <= index < edge_invalid + edge_single
        force_void = (
            edge_invalid + edge_single
            <= index
            < edge_invalid + edge_single + edge_void
        )
        if index < edge_multi_depth:
            station_id = f"MD{index // 3 + 1:03d}"
            depth_band = f"D{index % 3}"
        record = make_record(
            rng,
            sample_id,
            station_id,
            depth_band,
            max_length,
            force_invalid=force_invalid,
            force_single=force_single,
            force_high_padding=force_high,
            force_void=force_void,
        )
        copies = 1
        roll = rng.random()
        if roll < 0.025:
            copies = int(rng.integers(2, 4))
        for copy_index in range(copies):
            rows.append(
                format_row(
                    record,
                    arrival_seq=raw_rows,
                    duplicate=copy_index > 0,
                )
            )
            raw_rows += 1

    # An empty station: every record is either void or has no valid position.
    for index in range(4):
        record = make_record(
            rng,
            f"S9999{index + 1:02d}",
            "ST999",
            "D0",
            max_length,
            force_invalid=index % 2 == 0,
            force_void=index % 2 == 1,
        )
        rows.append(format_row(record, raw_rows))
        raw_rows += 1

    # Very small stations make the single-record sensitivity explicit.
    for station_index in range(3):
        station_id = f"SM{station_index + 1:03d}"
        for record_index in range(station_index + 1):
            record = make_record(
                rng,
                f"S8{station_index + 1:02d}{record_index + 1:02d}",
                station_id,
                "D0",
                max_length,
            )
            rows.append(format_row(record, raw_rows))
            raw_rows += 1

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(rows)
    return raw_rows


def write_reordered(source: Path, destination: Path, *, seed: int) -> None:
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        header = next(reader)
        arrival_index = header.index("到达序号")
        rows = list(reader)
    permutation = np.random.default_rng(seed + 99).permutation(len(rows))
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        for row, arrival in zip(rows, permutation):
            row[arrival_index] = str(int(arrival))
            writer.writerow(row)


def generate_oracle(observations_path: Path, oracle_dir: Path) -> None:
    model = TideModel(ROOT / "artifacts" / "model_spec.json", ROOT / "artifacts" / "model_weights.npz")
    engine = TideEngine(model, EngineConfig())
    observations = load_observations(observations_path)
    result = engine.run(observations)
    write_overall_artifacts(result, oracle_dir)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-records", type=int, default=4000)
    parser.add_argument("--growth-records", type=int, default=12000)
    parser.add_argument("--base-max-length", type=int, default=512)
    parser.add_argument("--growth-max-length", type=int, default=1536)
    parser.add_argument("--output", default=str(ROOT / "data"))
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--no-growth", action="store_true")
    parser.add_argument("--no-reordered", action="store_true")
    parser.add_argument("--no-oracle", action="store_true")
    args = parser.parse_args()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    base_path = output / "base_observations.tsv"
    rows = write_corpus(
        base_path,
        count=args.base_records,
        max_length=args.base_max_length,
        seed=args.seed,
        station_count=36,
    )
    print(f"base: {rows} deliveries -> {base_path}")
    if not args.no_reordered:
        reordered = output / "base_observations_reordered.tsv"
        write_reordered(base_path, reordered, seed=args.seed)
        print(f"base reordered -> {reordered}")
    if not args.no_oracle:
        generate_oracle(base_path, output / "base_oracle")
        print(f"base oracle -> {output / 'base_oracle'}")
    if not args.no_growth:
        growth_path = output / "growth_observations.tsv"
        growth_rows = write_corpus(
            growth_path,
            count=args.growth_records,
            max_length=args.growth_max_length,
            seed=args.seed + 1,
            station_count=36,
        )
        print(f"growth: {growth_rows} deliveries -> {growth_path}")
        if not args.no_oracle:
            generate_oracle(growth_path, output / "growth_oracle")
            print(f"growth oracle -> {output / 'growth_oracle'}")


if __name__ == "__main__":
    main()
