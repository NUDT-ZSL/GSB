#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

LIMIT = 64


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def write_manifest(path: Path, paths: list[Path]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(str(p) for p in paths) + "\n", encoding="utf-8")


class Gen:
    def __init__(self, root: Path, seed: int):
        self.root = root
        self.rng = random.Random(seed)
        self.stream = 0

    def sid(self) -> int:
        value = self.stream
        self.stream += 1
        return value

    def event(self, batch: str, eid: str, op: str = "upsert") -> dict:
        return {"batch_id": batch, "event_id": eid, "stream_seq": self.sid(), "op": op}

    def segment(self, batch: str, eid: str, turn: str, lang: str, start: int,
                end: int, text: str, **extra) -> dict:
        row = self.event(batch, eid)
        row.update({
            "fragment_id": eid.replace("evt-", "fr-", 1),
            "turn_id": turn,
            "channel": "court-zh" if lang == "zh" else "court-en",
            "language": lang,
            "start_ms": start,
            "end_ms": end,
            "text": text,
            "boundary_role": "none",
            "piece_index": 0,
            "piece_count": 0,
        })
        row.update(extra)
        return row

    def revision(self, batch: str, rid: str, target: dict, seq: int, text: str) -> dict:
        row = self.event(batch, rid, "revision")
        row.update({
            "turn_id": target["turn_id"], "language": target["language"],
            "channel": target["channel"], "fragment_id": target["fragment_id"],
            "revision_id": rid, "revision_seq": seq,
            "target_event_id": target["event_id"],
            "target_fragment_id": target["fragment_id"],
            "revision_text": text, "reason": "clerk correction",
        })
        return row

    def cancel(self, batch: str, cid: str, target: dict, reason: str) -> dict:
        row = self.event(batch, cid, "cancel")
        row.update({
            "turn_id": target["turn_id"], "language": target["language"],
            "channel": target["channel"], "fragment_id": target["fragment_id"],
            "cancel_id": cid, "target_event_id": target["event_id"],
            "target_fragment_id": target["fragment_id"], "reason": reason,
        })
        return row

    def markers(self, batch: str, segments: list[dict], rate: float) -> list[dict]:
        ops: list[dict] = []
        probability = rate / (1.0 - rate) if rate < 0.95 else 0.95
        for i, target in enumerate(segments):
            if self.rng.random() > probability:
                continue
            if self.rng.random() < 0.34:
                ops.append(self.cancel(batch, f"{batch}-can-{i:04d}", target,
                                       self.rng.choice(["duplicate", "withdrawn", "noise"])))
            else:
                count = 1 + (self.rng.randint(2, 3) if self.rng.random() < 0.2 else 0)
                sequences = self.rng.sample(range(1, 99), count)
                for j, seq in enumerate(sorted(sequences)):
                    ops.append(self.revision(
                        batch, f"{batch}-rev-{i:04d}-{j}", target, seq,
                        f"{target['text']} [r{seq:02d}]"))
        return ops

    def finish(self, rows: list[dict]) -> list[dict]:
        for i, row in enumerate(rows):
            row["pos"] = i
        return rows

    def bench_batch(self, index: int, segments_count: int, rate: float) -> Path:
        batch = f"B{index:05d}"
        base = 1_700_000_000_000 + index * 45_000
        mode = self.rng.choices(["dual", "zh", "en"], [0.72, 0.14, 0.14])[0]
        turns = self.rng.randint(3, 6)
        segments: list[dict] = []
        ordinal = 0
        for turn_index in range(turns):
            turn = f"T{index:05d}-{turn_index:02d}"
            turn_start = base + turn_index * self.rng.randint(4000, 9000)
            langs = ["zh", "en"] if mode == "dual" else [mode]
            per_lane = max(1, segments_count // (turns * len(langs)))
            for lang in langs:
                for lane_index in range(per_lane):
                    start = turn_start + lane_index * self.rng.randint(700, 1500)
                    end = start + self.rng.randint(450, 900)
                    tied = self.rng.random() < 0.035 and lane_index + 2 < per_lane
                    if tied:
                        start, end = turn_start + 2000, turn_start + 2800
                    eid = f"evt-{batch}-{ordinal:05d}"
                    text = f"{'中文庭审片段' if lang == 'zh' else 'English court segment'} {index}-{turn_index}-{lang}-{lane_index}"
                    segments.append(self.segment(batch, eid, turn, lang, start, end, text))
                    ordinal += 1
                    if tied:
                        for offset in range(1, 3):
                            eid = f"evt-{batch}-{ordinal:05d}"
                            segments.append(self.segment(
                                batch, eid, turn, lang, start, end, f"{text}-tie{offset}"))
                            ordinal += 1
        rows = self.finish(segments + self.markers(batch, segments, rate))
        path = self.root / "bench" / f"batch-{index:05d}.jsonl"
        write_jsonl(path, rows)
        return path

    def extreme_batch(self, relative: str, batch: str, count: int, rate: float,
                      max_run: bool = False) -> Path:
        segments: list[dict] = []
        if max_run:
            turn_count = max(1, count // LIMIT)
            for turn_index in range(turn_count):
                lang = self.rng.choice(["zh", "en"])
                turn_id = f"T-{batch}-{turn_index:02d}"
                start = 2_000_000 + turn_index * 10_000 + self.rng.randint(0, 1000)
                for position in range(LIMIT):
                    event_id = f"evt-{batch}-{turn_index:02d}-{position:04d}"
                    segments.append(self.segment(
                        batch, event_id, turn_id, lang, start, start + 1000,
                        f"max-run-{turn_index}-{lang}-{position:04d}"))
        else:
            for i in range(count):
                lang = ["zh", "en"][i % 2]
                segments.append(self.segment(
                    batch, f"evt-{batch}-{i:04d}", f"T-{batch}-{i % 4:02d}",
                    lang, 1000 + i * 900, 1650 + i * 900, f"extreme-{batch}-{i:04d}"))
        rows = self.finish(segments + self.markers(batch, segments, rate))
        path = self.root / relative
        write_jsonl(path, rows)
        return path

    def edge_files(self) -> list[Path]:
        edge = self.root / "edge"
        paths: list[Path] = []

        dual = [
            self.segment("EDGE-DUAL", "evt-dual-z1", "T-DUAL-1", "zh", 1000, 1500, "审判长现在宣布开庭"),
            self.segment("EDGE-DUAL", "evt-dual-e1", "T-DUAL-1", "en", 1050, 1550, "The court is now in session"),
            self.segment("EDGE-DUAL", "evt-dual-z2", "T-DUAL-1", "zh", 1600, 2100, "请被告人陈述"),
            self.segment("EDGE-DUAL", "evt-dual-e2", "T-DUAL-1", "en", 1650, 2150, "Please state your plea"),
            self.segment("EDGE-DUAL", "evt-dual-z3", "T-DUAL-2", "zh", 3000, 3600, "证人请面向法庭"),
            self.segment("EDGE-DUAL", "evt-dual-e3", "T-DUAL-2", "en", 3050, 3650, "Witness face the court"),
        ]
        path = edge / "dual-mixed.jsonl"; write_jsonl(path, self.finish(dual)); paths.append(path)

        for name, batch, lang, prefix in [
            ("single-zh", "EDGE-ZH", "zh", "单通道中文片段"),
            ("single-en", "EDGE-EN", "en", "single English segment"),
        ]:
            rows = [self.segment(batch, f"evt-{lang}-{i}", "T-SINGLE", lang,
                                 500 + i * 1000, 1100 + i * 1000, f"{prefix} {i}")
                    for i in range(6)]
            path = edge / f"{name}.jsonl"; write_jsonl(path, self.finish(rows)); paths.append(path)

        ties = [self.segment("EDGE-TIE", f"evt-tie-{11-i:02d}", "T-TIE", "zh",
                             4200, 4900, f"TIE-ORDER-{i:02d}") for i in range(12)]
        path = edge / "same-time-tie.jsonl"; write_jsonl(path, self.finish(ties)); paths.append(path)

        adjacent = []
        for turn in ["T-ADJ-1", "T-ADJ-2", "T-ADJ-3"]:
            for lang in ["zh", "en"]:
                for i in range(3):
                    adjacent.append(self.segment(
                        "EDGE-ADJ", f"evt-adj-{turn[-1]}-{lang}-{i}", turn, lang,
                        1000 + int(turn[-1]) * 2000 + i * 300,
                        1600 + int(turn[-1]) * 2000 + i * 300,
                        f"adjacent {turn} {lang} {i}"))
        path = edge / "adjacent-turns.jsonl"; write_jsonl(path, self.finish(adjacent)); paths.append(path)

        targets = [
            self.segment("EDGE-REV", "evt-rev-target-1", "T-REV", "zh", 8000, 8700, "原始陈述一"),
            self.segment("EDGE-REV", "evt-rev-target-2", "T-REV", "en", 8800, 9500, "original statement two"),
            self.segment("EDGE-REV", "evt-rev-target-3", "T-REV", "zh", 9600, 10300, "将被取消的片段"),
        ]
        ops = [
            self.revision("EDGE-REV", "rev-a-3", targets[0], 3, "原始陈述一 [r03]"),
            self.revision("EDGE-REV", "rev-a-1", targets[0], 1, "原始陈述一 [r01]"),
            self.revision("EDGE-REV", "rev-a-2", targets[0], 2, "原始陈述一 [r02]"),
            self.revision("EDGE-REV", "rev-b-2", targets[1], 2, "original statement two [r02]"),
            self.cancel("EDGE-REV", "can-1", targets[2], "explicit withdrawal"),
        ]
        path = edge / "revisions-cancels.jsonl"
        write_jsonl(path, self.finish(targets + ops)); paths.append(path)

        head = self.segment("EDGE-CUT-A", "evt-cut-head", "T-CUT", "zh", 12000, 12800,
                           "跨批片段前半", fragment_id="fr-cross-001",
                           boundary_role="head", piece_index=0, piece_count=2)
        tail = self.segment("EDGE-CUT-B", "evt-cut-tail", "T-CUT", "zh", 12800, 13600,
                            "跨批片段后半", fragment_id="fr-cross-001",
                            boundary_role="tail", piece_index=1, piece_count=2)
        path = edge / "boundary-head.jsonl"; write_jsonl(path, self.finish([head])); paths.append(path)
        path = edge / "boundary-tail.jsonl"; write_jsonl(path, self.finish([tail])); paths.append(path)
        return paths

    def cut_schemes(self) -> list[Path]:
        canonical = []
        for turn_index in range(8):
            for lang in ["zh", "en"]:
                for position in range(5):
                    same = position >= 3
                    start = 5000 + turn_index * 3000 + (9000 if same else position * 400)
                    canonical.append(self.segment(
                        "CANON", f"evt-canon-{turn_index}-{lang}-{position}",
                        f"T-CUT-{turn_index:02d}", lang, start, start + 700,
                        f"cut-canonical-{turn_index}-{lang}-{position}"))
        paths = []
        for scheme, size in [("a", 37), ("b", 53)]:
            batch_paths = []
            for chunk_index, start in enumerate(range(0, len(canonical), size)):
                chunk = canonical[start:start + size]
                batch = f"CUT-{scheme.upper()}-{chunk_index:03d}"
                for row in chunk:
                    row["batch_id"] = batch
                path = self.root / "cuts" / f"scheme-{scheme}" / f"cut-{chunk_index:03d}.jsonl"
                write_jsonl(path, self.finish(chunk))
                batch_paths.append(path); paths.append(path)
            write_manifest(self.root / "cuts" / f"scheme-{scheme}" / "manifest.txt", batch_paths)
        return paths

    def extremes(self, batches: int, extreme_segments: int) -> list[Path]:
        paths = []
        rev = [self.extreme_batch(f"extreme/rev40-{i:04d}.jsonl", f"REV40-{i:04d}", 96, 0.40)
               for i in range(batches)]
        write_manifest(self.root / "extreme" / "rev40-manifest.txt", rev); paths.extend(rev)
        maxrun = [self.extreme_batch(f"extreme/maxrun64-{i:04d}.jsonl", f"MAXRUN-{i:04d}",
                                    extreme_segments, 0.0, True) for i in range(batches)]
        write_manifest(self.root / "extreme" / "maxrun64-manifest.txt", maxrun); paths.extend(maxrun)
        base = self.extreme_batch("scale/base.jsonl", "SCALE-BASE", 2048, 0.10)
        four = self.extreme_batch("scale/scale4x.jsonl", "SCALE-4X", 8192, 0.10)
        write_manifest(self.root / "scale" / "base-manifest.txt", [base])
        write_manifest(self.root / "scale" / "scale4-manifest.txt", [four])
        paths.extend([base, four])
        return paths


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("corpus"))
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--bench-batches", type=int, default=3000)
    parser.add_argument("--bench-segments", type=int, default=96)
    parser.add_argument("--marker-rate", type=float, default=0.18)
    parser.add_argument("--extreme-batches", type=int, default=300)
    parser.add_argument("--extreme-segments", type=int, default=512)
    args = parser.parse_args()
    root = args.root
    factory = Gen(root.resolve() if not root.is_absolute() else root, args.seed)
    bench = [factory.bench_batch(i, args.bench_segments, args.marker_rate)
             for i in range(args.bench_batches)]
    write_manifest(root / "bench" / "manifest.txt", bench)
    edge = factory.edge_files()
    cuts = factory.cut_schemes()
    extreme = factory.extremes(args.extreme_batches, args.extreme_segments)
    write_manifest(root / "correctness-manifest.txt", edge + cuts + extreme)
    print(json.dumps({"root": str(root), "bench": len(bench), "edge": len(edge),
                      "cuts": len(cuts), "extreme": len(extreme), "limit": LIMIT},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
