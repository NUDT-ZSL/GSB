#!/usr/bin/env python3

import argparse
import json
import os
import random
import struct
import subprocess
import tempfile
import time
from pathlib import Path


RECORD = struct.Struct("<HHI d")
MIB = 1024 * 1024


CONFIG = """\
format.version=1
format.record_size=16
format.endian=little
format.layout=station_id:u16le@0,channel_id:u16le@2,timestamp_s:u32le@4,value:f64le@8
timestamp.min=0
timestamp.max=86399
stations={stations}
channels={channels}
threshold.default=gt 27.5
"""


def generate_archive(path, count, station_ids, channel_ids, seed):
    random_generator = random.Random(seed)
    stations = [record for record in station_ids]
    channels = [record for record in channel_ids]
    series_count = len(stations) * len(channels)
    with open(path, "wb") as output:
        for block_start in range(0, count, 100_000):
            block_end = min(block_start + 100_000, count)
            packed = []
            for index in range(block_start, block_end):
                series = index % series_count
                station_id = stations[series // len(channels)]
                channel_id = channels[series % len(channels)]
                timestamp = (index // series_count) % 86400
                value = random_generator.uniform(-20.0, 60.0)
                packed.append(
                    RECORD.pack(station_id, channel_id, timestamp, value)
                )
            output.write(b"".join(packed))


def timed_run(binary, archive, config, output):
    command = [
        "/usr/bin/time",
        "-f",
        "%e %M",
        binary,
        "--archive",
        archive,
        "--config",
        config,
        "--output",
        output,
    ]
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"benchmark report failed:\n{result.stdout}\n{result.stderr}"
        )
    elapsed_text, memory_kib_text = result.stderr.strip().splitlines()[-1].split()
    return float(elapsed_text), int(memory_kib_text) / 1024.0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--records", type=int, default=2_000_000)
    parser.add_argument("--factor", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261210)
    arguments = parser.parse_args()

    binary = str(Path(arguments.binary).resolve())
    if not os.access(binary, os.X_OK):
        raise SystemExit(f"binary is not executable: {binary}")

    stations = list(range(1000, 1064))
    channels = list(range(1, 9))
    config_text = CONFIG.format(
        stations=",".join(str(value) for value in stations),
        channels=",".join(str(value) for value in channels),
    )

    with tempfile.TemporaryDirectory(prefix="volcano-report-bench-") as temp:
        directory = Path(temp)
        config = directory / "bench.conf"
        config.write_text(config_text, encoding="utf-8")

        small_records = arguments.records
        large_records = small_records * arguments.factor
        small_archive = directory / "small.bin"
        large_archive = directory / "large.bin"
        generate_archive(small_archive, small_records, stations, channels,
                         arguments.seed)
        generate_archive(large_archive, large_records, stations, channels,
                         arguments.seed + 1)

        small_output = directory / "small.json"
        large_output = directory / "large.json"
        run_report = lambda archive, output: timed_run(
            binary, archive, config, output
        )
        run_report(small_archive, small_output)
        run_report(large_archive, large_output)
        small_elapsed, small_memory = run_report(small_archive, small_output)
        large_elapsed, large_memory = run_report(large_archive, large_output)

        small_json = json.loads(small_output.read_text(encoding="utf-8"))
        large_json = json.loads(large_output.read_text(encoding="utf-8"))
        if small_json["archive"]["complete_records"] != small_records:
            raise AssertionError("small archive record count mismatch")
        if large_json["archive"]["complete_records"] != large_records:
            raise AssertionError("large archive record count mismatch")

        elapsed_ratio = large_elapsed / max(small_elapsed, 1e-9)
        memory_ratio = large_memory / max(small_memory, 1e-9)
        print(f"records: {small_records} -> {large_records}")
        print(
            f"elapsed: {small_elapsed:.3f}s -> {large_elapsed:.3f}s "
            f"(ratio {elapsed_ratio:.2f}x)"
        )
        print(
            f"peak RSS: {small_memory:.1f} MiB -> {large_memory:.1f} MiB "
            f"(ratio {memory_ratio:.2f}x)"
        )

        failures = []
        if large_elapsed > 20.0:
            failures.append("large elapsed time exceeds 20 seconds")
        if large_memory > 256.0:
            failures.append("large peak RSS exceeds 256 MiB")
        if elapsed_ratio > 2.2:
            failures.append("elapsed-time scaling ratio exceeds 2.2x")
        if memory_ratio > 1.3:
            failures.append("peak-memory scaling ratio exceeds 1.3x")
        if failures:
            for failure in failures:
                print(f"FAIL: {failure}")
            raise SystemExit(1)
        print("benchmark acceptance checks passed")


if __name__ == "__main__":
    main()
