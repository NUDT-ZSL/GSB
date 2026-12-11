#!/usr/bin/env python3
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path


def run(cmd, **kwargs):
    return subprocess.run(cmd, check=True, text=True, **kwargs)


def load_jsonl(path):
    with open(path, "r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def normalize_block(block):
    if block["status"] == "accepted":
        return (
            block.get("batch"),
            block.get("band"),
            block.get("arrival"),
            block.get("range"),
            "accepted",
            block["channel_total"],
            block["valid_count"],
            tuple(block["powers"]),
            tuple(block["indices"]),
        )
    return (
        block.get("batch"),
        block.get("band"),
        block.get("arrival"),
        block.get("range"),
        "rejected",
        block.get("channel_total"),
        block["reject_category"],
        block["reject_field"],
    )


def stable_sort(items):
    return sorted(items, key=lambda item: json.dumps(item, ensure_ascii=False))


def run_analysis(binary, inputs, workdir, tag, batch_size=4096, separate=True):
    output = workdir / f"{tag}.blocks.jsonl"
    summary = workdir / f"{tag}.summary.jsonl"
    resend = workdir / f"{tag}.resend.jsonl"
    cmd = [
        binary,
        "analyze",
        "--batch-size",
        str(batch_size),
        "--output",
        str(output),
        "--summary-output",
        str(summary),
        "--quiet",
    ]
    if separate:
        cmd.extend(["--resend-output", str(resend)])
    cmd.extend(str(item) for item in inputs)
    run(cmd)
    blocks = load_jsonl(output)
    summaries = load_jsonl(summary)
    resends = load_jsonl(resend) if separate else []
    return blocks, summaries, resends


def main():
    if len(sys.argv) != 2:
        print("usage: test_gsb.py /path/to/gsb", file=sys.stderr)
        return 2
    binary = os.path.abspath(sys.argv[1])

    with tempfile.TemporaryDirectory(prefix="gsb-test-") as tmp:
        workdir = Path(tmp)
        corpus = workdir / "corpus.tsv"

        lines = [
            # All valid, empty mask, all-zero mask, first-only, last-only, one channel.
            "OBS-A\t频带-α\t5\t11111\t10,20,30,40,50\t1\tG0",
            "OBS-A\t频带-α\t5\t\t10,20,30,40,50\t2\tG0",
            "OBS-A\tB2\t5\t00000\t10,20,30,40,50\t3\tG0",
            "OBS-A\tB2\t5\t10000\t10,20,30,40,50\t4\tG0",
            "OBS-B\tB3\t5\t00001\t10,20,30,40,50\t5\tG1",
            "OBS-B\tB3\t1\t1\t77\t6\tG1",
            "OBS-B\tB4\t0\t\t\t7\tG1",
            # Rejections, each followed by a valid block later.
            "OBS-C\tB5\t5\t1010\t10,20,30,40,50\t8\tG1",
            "OBS-C\tB5\t5\t10x10\t10,20,30,40,50\t9\tG1",
            "OBS-C\tB5\t5\t10101\t10,20\t10\tG1",
            "OBS-C\tB5\t5\t10101\t10,20,30,40,50",
            "OBS-C\tB6\t3\t111\t1,2\t12\tG2",
            "OBS-C\tB6\t3\t111\t1,2,no\t13\tG2",
            "OBS-C\tB6\tx\t111\t1,2,3\t14\tG2",
            "OBS-C\tB6\t3\t101\t1,2,3\twrong\tG2",
            # Recover after all malformed records.
            "OBS-D\tB7\t4\t1010\t7,8,9,10\t16\tG3",
            "OBS-D\tB7\t4\t0101\t7,8,9,10\t17\tG3",
            "OBS-D\tB7\t4\t1111\t7,8,9,10\t18\tG3",
        ]
        corpus.write_text("\ufeff" + "\r\n".join(lines) + "\r\n", encoding="utf-8")

        blocks, summaries, resends = run_analysis(
            binary, [corpus], workdir, "base", batch_size=4096
        )
        assert len(blocks) == len(lines)

        by_arrival = {
            block["arrival"]: block for block in blocks if block["arrival"] is not None
        }
        by_record = {block["record_no"]: block for block in blocks}
        expected = {
            1: ("accepted", [10, 20, 30, 40, 50], [0, 1, 2, 3, 4]),
            2: ("accepted", [], []),
            3: ("accepted", [], []),
            4: ("accepted", [10], [0]),
            5: ("accepted", [50], [4]),
            6: ("accepted", [77], [0]),
            7: ("accepted", [], []),
            8: ("rejected", "MASK_LENGTH_MISMATCH", "mask"),
            9: ("rejected", "INVALID_MASK_CHAR", "mask"),
            10: ("rejected", "POWER_COUNT_MISMATCH", "powers"),
            12: ("rejected", "POWER_COUNT_MISMATCH", "powers"),
            13: ("rejected", "INVALID_POWER", "powers"),
            14: ("rejected", "INVALID_FIELD", "channel_total"),
            15: ("rejected", "INVALID_FIELD", "arrival"),
            11: ("rejected", "MISSING_FIELD", "arrival"),
            16: ("accepted", [7, 9], [0, 2]),
            17: ("accepted", [8, 10], [1, 3]),
            18: ("accepted", [7, 8, 9, 10], [0, 1, 2, 3]),
        }
        for record_no, want in expected.items():
            got = by_record[record_no]
            if want[0] == "accepted":
                assert got["status"] == "accepted", (record_no, got)
                assert got["powers"] == want[1], (record_no, got["powers"])
                assert got["indices"] == want[2], (record_no, got["indices"])
                assert got["valid_count"] == len(want[1])
            else:
                assert got["status"] == "rejected", (record_no, got)
                assert got["reject_category"] == want[1], (record_no, got)
                assert got["reject_field"] == want[2], (record_no, got)
                assert "powers" not in got and "indices" not in got

        missing_arrival = [block for block in blocks if block["arrival"] is None]
        assert len(missing_arrival) == 2
        assert {block["reject_category"] for block in missing_arrival} == {
            "MISSING_FIELD",
            "INVALID_FIELD",
        }

        assert by_arrival[2]["channel_total"] == 5
        assert by_arrival[2]["valid_count"] == 0
        assert by_arrival[7]["channel_total"] == 0
        assert by_arrival[7]["valid_count"] == 0
        assert all(isinstance(block["reject_offset"], int)
                   for block in missing_arrival)
        assert all(item["kind"] == "resend" for item in resends)
        assert len(resends) == 8
        assert len({item["record_start"] for item in resends}) == len(resends)
        assert {item["band"] for item in resends} == {"B5", "B6"}

        # Independent reference calculation for every accepted block.
        source_lines = [line.rstrip("\r") for line in corpus.read_text(
            encoding="utf-8-sig" if sys.version_info >= (3, 9) else "utf-8"
        ).splitlines()]
        for block, line in zip(blocks, source_lines):
            fields = line.split("\t")
            if block["status"] != "accepted":
                continue
            total = int(fields[2])
            mask = fields[3]
            powers = [int(item) for item in fields[4].split(",") if item]
            assert len(powers) == total
            expected_indices = [] if not mask else [
                i for i, bit in enumerate(mask) if bit == "1"
            ]
            assert block["indices"] == expected_indices
            assert block["powers"] == [powers[i] for i in expected_indices]
            assert block["valid_count"] == len(expected_indices)

        base_normalized = stable_sort(normalize_block(item) for item in blocks)
        base_bands = {
            item["band"]: item for item in summaries if item["kind"] == "band"
        }
        base_batches = {
            item["batch"]: item for item in summaries if item["kind"] == "batch"
        }
        assert set(base_bands) == {"频带-α", "B2", "B3", "B4", "B7"}
        assert base_bands["B2"]["participating_valid_channels"] == 1
        assert base_bands["B7"]["power_occupancy"]["sum"] == 68
        assert base_bands["B7"]["declared_index_span"] == {"min": 0, "max": 3}
        final = [item for item in summaries if item["kind"] == "summary"][-1]
        assert final["blocks"] == len(lines)
        assert final["accepted_blocks"] == 10
        assert final["rejected_blocks"] == 8
        assert final["bytes"] == corpus.stat().st_size

        # Same records, different batch sizes: per-block conclusions do not move.
        for batch_size in (1, 3, 257):
            blocks2, summaries2, _ = run_analysis(
                binary,
                [corpus],
                workdir,
                f"batch{batch_size}",
                batch_size=batch_size,
                separate=False,
            )
            assert stable_sort(normalize_block(item) for item in blocks2) == base_normalized
            bands2 = {
                item["band"]: item for item in summaries2 if item["kind"] == "band"
            }
            assert bands2 == base_bands
            batches2 = {
                item["batch"]: item for item in summaries2 if item["kind"] == "batch"
            }
            for batch, stats in base_batches.items():
                assert batches2[batch]["blocks"] == stats["blocks"]
                assert batches2[batch]["bytes"] == stats["bytes"]

        # Reordered upload: stable block fields and exact band accumulation.
        reordered = list(lines)
        random.Random(7).shuffle(reordered)
        reordered_path = workdir / "reordered.tsv"
        reordered_path.write_text("\r\n".join(reordered) + "\r\n", encoding="utf-8")
        blocks3, summaries3, _ = run_analysis(
            binary, [reordered_path], workdir, "reorder", batch_size=5, separate=False
        )
        assert stable_sort(normalize_block(item) for item in blocks3) == base_normalized
        bands3 = {
            item["band"]: item for item in summaries3 if item["kind"] == "band"
        }
        assert bands3 == base_bands

        # Arbitrary byte-boundary splitting, including inside CRLF and UTF-8.
        raw = corpus.read_bytes()
        chunks = []
        cursor = 0
        rng = random.Random(19)
        while cursor < len(raw):
            width = rng.randint(1, 17)
            chunk_path = workdir / f"chunk-{len(chunks):04d}.bin"
            chunk_path.write_bytes(raw[cursor : cursor + width])
            chunks.append(chunk_path)
            cursor += width
        blocks4, summaries4, resends4 = run_analysis(
            binary, chunks, workdir, "split", batch_size=11
        )
        assert stable_sort(normalize_block(item) for item in blocks4) == base_normalized
        bands4 = {
            item["band"]: item for item in summaries4 if item["kind"] == "band"
        }
        assert bands4 == base_bands
        assert len(resends4) == len(resends)

        # Explicit stdin input with the same concatenated stream semantics.
        stdin_blocks = workdir / "stdin.blocks.jsonl"
        stdin_summary = workdir / "stdin.summary.jsonl"
        run(
            [
                binary,
                "analyze",
                "--format=jsonl",
                "--batch-size=9",
                "--output",
                str(stdin_blocks),
                "--summary-output",
                str(stdin_summary),
                "--quiet",
                "-",
            ],
            input=corpus.read_text(encoding="utf-8"),
        )
        assert (
            stable_sort(normalize_block(item) for item in load_jsonl(stdin_blocks))
            == base_normalized
        )
        assert {
            item["band"]: item
            for item in load_jsonl(stdin_summary)
            if item["kind"] == "band"
        } == base_bands

        # Neighbor independence: insert unrelated valid blocks around one record.
        probe = "OBS-Z\tPROBE\t5\t10101\t11,22,33,44,55\t900\tG3"
        probe_corpus = workdir / "probe.tsv"
        probe_corpus.write_text(
            "\n".join([probe, lines[0], probe]) + "\n", encoding="utf-8"
        )
        blocks5, _, _ = run_analysis(
            binary, [probe_corpus], workdir, "probe", batch_size=2, separate=False
        )
        assert len(blocks5) == 3
        assert blocks5[1]["status"] == "accepted"
        assert blocks5[1]["powers"] == [10, 20, 30, 40, 50]
        assert blocks5[1]["indices"] == [0, 1, 2, 3, 4]
        assert blocks5[0]["powers"] == [11, 33, 55]
        assert blocks5[0]["indices"] == [0, 2, 4]

        print(
            f"gsb integration tests passed: {len(lines)} records, "
            f"{len(chunks)} arbitrary byte chunks"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
