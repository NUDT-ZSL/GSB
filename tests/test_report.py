#!/usr/bin/env python3

import argparse
import json
import math
import os
import struct
import subprocess
import tempfile
from pathlib import Path


RECORD = struct.Struct("<HHI d")


BASE_CONFIG = """\
format.version=1
format.record_size=16
format.endian=little
format.layout=station_id:u16le@0,channel_id:u16le@2,timestamp_s:u32le@4,value:f64le@8
timestamp.min=0
timestamp.max=86399
stations=10,20,30
channels=1,2
threshold.default=gt 6.0
threshold.channel.2=ge 20.0
threshold.series.20.1=gt 100.0
"""


def pack_record(station_id, channel_id, timestamp, value):
    return RECORD.pack(station_id, channel_id, timestamp, value)


def write_archive(path, records, tail_bytes=0):
    with open(path, "wb") as output:
        for record in records:
            output.write(pack_record(*record))
        if tail_bytes:
            output.write(bytes(range(1, tail_bytes + 1)))


def run_report(binary, archive, config, output):
    result = subprocess.run(
        [binary, "--archive", archive, "--config", config, "--output", output],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"report failed with {result.returncode}:\n{result.stdout}\n{result.stderr}"
        )
    return output.read_bytes()


def expected_report(records, tail_bytes, legal_stations, legal_channels,
                    thresholds, timestamp_min, timestamp_max):
    station_index = {value: index for index, value in enumerate(legal_stations)}
    channel_index = {value: index for index, value in enumerate(legal_channels)}
    series = []
    for station_id in legal_stations:
        for channel_id in legal_channels:
            series.append(
                {
                    "station_id": station_id,
                    "channel_id": channel_id,
                    "record_count": 0,
                    "first_timestamp_s": None,
                    "last_timestamp_s": None,
                    "max_value": None,
                    "threshold_operator": thresholds[(station_id, channel_id)][0],
                    "threshold": thresholds[(station_id, channel_id)][1],
                    "threshold_crossings": 0,
                    "rejected_records": 0,
                    "rejected_duplicate_timestamp_records": 0,
                    "rejected_invalid_timestamp_records": 0,
                    "rejected_invalid_value_records": 0,
                }
            )

    counts = {
        "accepted_records": 0,
        "rejected_records": 0,
        "invalid_station_records": 0,
        "invalid_channel_records": 0,
        "invalid_timestamp_records": 0,
        "invalid_value_records": 0,
        "duplicate_timestamp_records": 0,
    }
    accepted_timestamps = set()

    for station_id, channel_id, timestamp, value in records:
        if station_id not in station_index:
            counts["invalid_station_records"] += 1
            continue
        if channel_id not in channel_index:
            counts["invalid_channel_records"] += 1
            continue

        item = series[station_index[station_id] * len(legal_channels) +
                      channel_index[channel_id]]
        if timestamp < timestamp_min or timestamp > timestamp_max:
            counts["invalid_timestamp_records"] += 1
            item["rejected_invalid_timestamp_records"] += 1
            continue
        if not math.isfinite(value):
            counts["invalid_value_records"] += 1
            item["rejected_invalid_value_records"] += 1
            continue

        key = (station_id, channel_id, timestamp)
        if key in accepted_timestamps:
            counts["duplicate_timestamp_records"] += 1
            item["rejected_duplicate_timestamp_records"] += 1
            continue
        accepted_timestamps.add(key)

        counts["accepted_records"] += 1
        item["record_count"] += 1
        operator, threshold = thresholds[(station_id, channel_id)]
        if (operator == "gt" and value > threshold) or (
            operator == "ge" and value >= threshold
        ):
            item["threshold_crossings"] += 1
        if item["max_value"] is None or value > item["max_value"]:
            item["max_value"] = value
        if item["first_timestamp_s"] is None:
            item["first_timestamp_s"] = timestamp
            item["last_timestamp_s"] = timestamp
        else:
            item["first_timestamp_s"] = min(item["first_timestamp_s"], timestamp)
            item["last_timestamp_s"] = max(item["last_timestamp_s"], timestamp)

    counts["rejected_records"] = (
        counts["invalid_station_records"]
        + counts["invalid_channel_records"]
        + counts["invalid_timestamp_records"]
        + counts["invalid_value_records"]
        + counts["duplicate_timestamp_records"]
    )
    for item in series:
        item["rejected_records"] = (
            item["rejected_duplicate_timestamp_records"]
            + item["rejected_invalid_timestamp_records"]
            + item["rejected_invalid_value_records"]
        )

    complete_records = len(records)
    total_size = complete_records * RECORD.size + tail_bytes
    return {
        "schema": "volcano-telemetry-report-v1",
        "archive": {
            "file_size_bytes": total_size,
            "record_size_bytes": RECORD.size,
            "complete_records": complete_records,
            "truncated": tail_bytes != 0,
            "rejected_trailer_offset": complete_records * RECORD.size,
            "rejected_trailer_bytes": tail_bytes,
        },
        "validation": {
            "timestamp_min_s": timestamp_min,
            "timestamp_max_s": timestamp_max,
        },
        "counts": counts,
        "legal_series_count": len(legal_stations) * len(legal_channels),
        "series": series,
    }


def comparable(report):
    report = json.loads(json.dumps(report))
    report.pop("checksum", None)
    return report


def assert_report_equal(actual, expected, label):
    actual = comparable(actual)
    if actual != expected:
        for key in expected:
            if actual.get(key) != expected[key]:
                raise AssertionError(
                    f"{label}: field {key} differs\n"
                    f"actual={actual.get(key)!r}\n"
                    f"expected={expected[key]!r}"
                )
        raise AssertionError(f"{label}: report differs")


def make_thresholds(legal_stations, legal_channels, default_threshold,
                    channel_thresholds, series_thresholds):
    result = {}
    default = ("gt", default_threshold)
    for station_id in legal_stations:
        for channel_id in legal_channels:
            value = series_thresholds.get(
                (station_id, channel_id),
                channel_thresholds.get(channel_id, default),
            )
            result[(station_id, channel_id)] = value
    return result


def deterministic_records(count):
    legal_stations = [10, 20, 30]
    legal_channels = [1, 2]
    illegal_stations = [0, 9, 31, 65535]
    illegal_channels = [0, 3, 4, 65535]
    timestamps = [0, 1, 2, 3, 4, 5, 6, 100, 86398, 86399, 86400, 400000]
    values = [
        0.0,
        -0.0,
        1.0,
        -1.0,
        5.999999999999999,
        6.0,
        6.000000000000001,
        19.999999999999996,
        20.0,
        20.000000000000004,
        99.0,
        100.0,
        100.00000000000001,
        1.7976931348623157e308,
        -1.7976931348623157e308,
        float("nan"),
        float("inf"),
        float("-inf"),
    ]
    records = []
    seed = 0x12345678
    for _ in range(count):
        seed = (seed * 1103515245 + 12345) & 0x7fffffff
        station_id = legal_stations[seed % len(legal_stations)]
        channel_id = legal_channels[(seed >> 4) % len(legal_channels)]
        timestamp = timestamps[(seed >> 8) % len(timestamps)]
        value = values[(seed >> 16) % len(values)]
        sieve = seed % 17
        if sieve == 0:
            station_id = illegal_stations[seed % len(illegal_stations)]
        elif sieve == 1:
            channel_id = illegal_channels[seed % len(illegal_channels)]
        records.append((station_id, channel_id, timestamp, value))
    return records


def run_case(binary, directory, records, tail_bytes, config_text,
             legal_stations, legal_channels, thresholds,
             timestamp_min, timestamp_max, label):
    archive = directory / f"{label}.bin"
    config = directory / f"{label}.conf"
    output_one = directory / f"{label}.one.json"
    output_two = directory / f"{label}.two.json"
    write_archive(archive, records, tail_bytes)
    config.write_text(config_text, encoding="utf-8")
    first_bytes = run_report(binary, archive, config, output_one)
    second_bytes = run_report(binary, archive, config, output_two)
    if first_bytes != second_bytes:
        raise AssertionError(f"{label}: repeated report bytes differ")
    actual = json.loads(first_bytes)
    expected = expected_report(
        records,
        tail_bytes,
        legal_stations,
        legal_channels,
        thresholds,
        timestamp_min,
        timestamp_max,
    )
    assert_report_equal(actual, expected, label)


def run_tail_cases(binary, directory):
    records = [
        (10, 1, 0, 1.0),
        (10, 1, 1, 2.0),
        (20, 2, 2, 30.0),
    ]
    legal_stations = [10, 20, 30]
    legal_channels = [1, 2]
    thresholds = make_thresholds(
        legal_stations,
        legal_channels,
        6.0,
        {2: ("ge", 20.0)},
        {(20, 1): ("gt", 100.0)},
    )
    for tail_bytes in range(16):
        run_case(
            binary,
            directory,
            records,
            tail_bytes,
            BASE_CONFIG,
            legal_stations,
            legal_channels,
            thresholds,
            0,
            86399,
            f"tail-{tail_bytes}",
        )


def run_empty_cases(binary, directory):
    legal_stations = [10, 20, 30]
    legal_channels = [1, 2]
    thresholds = make_thresholds(
        legal_stations,
        legal_channels,
        6.0,
        {2: ("ge", 20.0)},
        {(20, 1): ("gt", 100.0)},
    )
    run_case(
        binary,
        directory,
        [],
        0,
        BASE_CONFIG,
        legal_stations,
        legal_channels,
        thresholds,
        0,
        86399,
        "empty",
    )


def write_cross_chunk_archive(path, record_count, tail_bytes):
    with open(path, "wb") as output:
        for block_start in range(0, record_count, 100_000):
            block_end = min(block_start + 100_000, record_count)
            packed = [
                pack_record(10, 1, index % 86400, float(index % 86400))
                for index in range(block_start, block_end)
            ]
            output.write(b"".join(packed))
        output.write(bytes(range(1, tail_bytes + 1)))


def run_cross_chunk_case(binary, directory):
    record_count = 2_097_200
    tail_bytes = 5
    archive = directory / "cross-chunk.bin"
    config = directory / "cross-chunk.conf"
    output_one = directory / "cross-chunk.one.json"
    output_two = directory / "cross-chunk.two.json"
    write_cross_chunk_archive(archive, record_count, tail_bytes)
    config.write_text(BASE_CONFIG, encoding="utf-8")
    first_bytes = run_report(binary, archive, config, output_one)
    second_bytes = run_report(binary, archive, config, output_two)
    if first_bytes != second_bytes:
        raise AssertionError("cross-chunk: repeated report bytes differ")

    report = json.loads(first_bytes)
    accepted = 86400
    duplicates = record_count - accepted
    if report["archive"]["complete_records"] != record_count:
        raise AssertionError("cross-chunk: complete record count mismatch")
    if report["archive"]["rejected_trailer_offset"] != record_count * 16:
        raise AssertionError("cross-chunk: trailer offset mismatch")
    if report["archive"]["rejected_trailer_bytes"] != tail_bytes:
        raise AssertionError("cross-chunk: trailer byte count mismatch")
    if report["counts"]["accepted_records"] != accepted:
        raise AssertionError("cross-chunk: accepted count mismatch")
    if report["counts"]["duplicate_timestamp_records"] != duplicates:
        raise AssertionError("cross-chunk: duplicate count mismatch")
    if report["counts"]["rejected_records"] != duplicates:
        raise AssertionError("cross-chunk: rejected count mismatch")

    item = next(
        value
        for value in report["series"]
        if value["station_id"] == 10 and value["channel_id"] == 1
    )
    if item["record_count"] != accepted:
        raise AssertionError("cross-chunk: series record count mismatch")
    if item["first_timestamp_s"] != 0 or item["last_timestamp_s"] != 86399:
        raise AssertionError("cross-chunk: series time bounds mismatch")
    if item["max_value"] != 86399.0:
        raise AssertionError("cross-chunk: series maximum mismatch")
    if item["threshold_crossings"] != 86393:
        raise AssertionError("cross-chunk: series threshold count mismatch")
    if item["rejected_duplicate_timestamp_records"] != duplicates:
        raise AssertionError("cross-chunk: series duplicate count mismatch")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    arguments = parser.parse_args()
    binary = str(Path(arguments.binary).resolve())
    if not os.access(binary, os.X_OK):
        raise SystemExit(f"binary is not executable: {binary}")

    with tempfile.TemporaryDirectory(prefix="volcano-report-tests-") as temp:
        directory = Path(temp)
        legal_stations = [10, 20, 30]
        legal_channels = [1, 2]
        thresholds = make_thresholds(
            legal_stations,
            legal_channels,
            6.0,
            {2: ("ge", 20.0)},
            {(20, 1): ("gt", 100.0)},
        )
        records = deterministic_records(200_000)
        run_case(
            binary,
            directory,
            records,
            7,
            BASE_CONFIG,
            legal_stations,
            legal_channels,
            thresholds,
            0,
            86399,
            "mixed-200k",
        )
        run_tail_cases(binary, directory)
        run_empty_cases(binary, directory)
        run_cross_chunk_case(binary, directory)
    print("all correctness tests passed")


if __name__ == "__main__":
    main()
