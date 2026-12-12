"""端到端核算流水线：输入目录 -> 逐字期望/对齐/声学比对 -> 结论与清单 -> 产物与 SQLite。"""
from __future__ import annotations

import csv
import json
import resource
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from . import __version__
from .acoustic import analyze_char, reading_from_token
from .adjudicate import build_char_decisions, adjudicate_entry
from .align import align_chars
from .audio import read_wav
from .rules import evaluate_entry
from .schema import (Entry, load_entries, load_manifest, load_rules)
from .store import AuditStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) +
                    ("\n" if rows else ""), encoding="utf-8")


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _alternatives_for(entry: Entry, pos: int) -> list:
    alts = []
    for h in entry.polyphonic:
        if h.pos == pos:
            for tok in h.candidates:
                try:
                    alts.append(reading_from_token(tok))
                except Exception:
                    pass
    return alts


def run_pipeline(input_dir: str | Path, out_dir: str | Path,
                 batch_id: Optional[str] = None, publish: bool = False,
                 db_path: Optional[str | Path] = None) -> dict[str, Any]:
    input_dir = Path(input_dir).resolve()
    out_dir = Path(out_dir).resolve()
    (out_dir / "review").mkdir(parents=True, exist_ok=True)
    (out_dir / "review").chmod(0o755)
    manifest = load_manifest(input_dir)
    rules = load_rules(input_dir)
    entries = load_entries(input_dir)
    batch_id = batch_id or f"batch-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    db_path = Path(db_path) if db_path else out_dir / "audit.sqlite3"
    store = AuditStore(db_path)
    started = time.perf_counter()
    created_at = _now()

    expected_rows: list[dict] = []
    alignment_rows: list[dict] = []
    decision_rows: list[dict] = []
    conflict_rows: list[dict] = []
    conclusion_dicts: list[dict] = []
    queue_dicts: list[dict] = []
    mismatch_rows: list[dict] = []
    undecidable_rows: list[dict] = []
    all_char_records: list[dict] = []
    source_counter: Counter = Counter()
    phen_counter: Counter = Counter()
    conclusion_counter: Counter = Counter()
    total_chars = 0
    total_aligned = 0
    total_match = 0
    total_mismatch = 0
    total_undecidable = 0
    total_conflict = 0

    for entry in entries:
        expected = evaluate_entry(entry, rules)
        audio = None
        sr = 16000
        if entry.audio_path and Path(entry.audio_path).is_file():
            sr, audio = read_wav(entry.audio_path)
        elif entry.audio_path:
            raise FileNotFoundError(f"录音不存在: {entry.audio_path}")
        if audio is None:
            audio = np.zeros(16000, dtype=np.float32)

        alignments = align_chars(audio, entry.n, sr=sr,
                                 pause_after=set(entry.pauses),
                                 boundary=entry.boundary)
        acoustics = {}
        for ec in expected:
            al = alignments[ec.pos] if ec.pos < len(alignments) else None
            if al is None or not al.aligned:
                acoustics[ec.pos] = None
                continue
            alts = _alternatives_for(entry, ec.pos)
            acoustics[ec.pos] = analyze_char(audio, sr, al, ec.expected, alts)

        decisions = build_char_decisions(entry.entry_id, expected, alignments, acoustics)
        verdict = adjudicate_entry(entry.entry_id, entry.title, entry.author, decisions)
        conclusion_counter[verdict.conclusion] += 1

        for d in decisions:
            cd = d.to_dict()
            decision_rows.append(cd)
            all_char_records.append(cd)
            er = d.expected
            expected_rows.append({"entry_id": entry.entry_id, **er.to_dict()})
            alignment_rows.append({"entry_id": entry.entry_id, **d.alignment.to_dict()})
            source_counter[er.source] += 1
            for tag in er.phenomena:
                phen_counter[tag] += 1
            if er.conflict:
                total_conflict += 1
                conflict_rows.append({"entry_id": entry.entry_id, "pos": er.pos,
                                      "char": er.char, **er.to_dict()})
            total_chars += 1
            if d.alignment.aligned:
                total_aligned += 1
            if d.decision == "match":
                total_match += 1
            elif d.decision == "mismatch":
                total_mismatch += 1
                mismatch_rows.append({
                    "entry_id": entry.entry_id, "title": entry.title,
                    "pos": d.pos, "char": d.char,
                    "expected_token": er.expected.token, "initial_token": er.initial.token,
                    "source": er.source, "category": d.category, "detail": d.detail,
                    "conflict": er.conflict})
            else:
                total_undecidable += 1
                undecidable_rows.append({
                    "entry_id": entry.entry_id, "title": entry.title,
                    "pos": d.pos, "char": d.char,
                    "reason": d.detail, "alignment": d.alignment.to_dict()})

        vdict = verdict.to_dict()
        conclusion_dicts.append(vdict)
        if verdict.revise:
            queue_dicts.append(vdict)

        review = {
            "entry_id": entry.entry_id, "title": entry.title, "author": entry.author,
            "conclusion": verdict.conclusion, "consistent": verdict.consistent,
            "recommendation": verdict.recommendation,
            "basis_categories": verdict.basis_categories,
            "mismatch_positions": verdict.mismatch_positions,
            "undecidable_positions": verdict.undecidable_positions,
            "mismatch_categories": verdict.mismatch_categories,
            "chars": [d.to_dict() for d in decisions],
            "basis_evidence": verdict.basis_evidence,
            "generated_at": created_at, "batch_id": batch_id,
        }
        (out_dir / "review" / f"{entry.entry_id}.json").write_text(
            json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")

    wall = time.perf_counter() - started
    peak_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    resource_info = {"wall_s": round(wall, 3), "peak_rss_kb": peak_kb,
                     "peak_rss_mib": round(peak_kb / 1024.0, 1),
                     "measured_at": _now(), "python": "3", "numpy": np.__version__}

    # ---- 产物文件 ----
    _write_jsonl(out_dir / "expected_readings.jsonl", expected_rows)
    _write_jsonl(out_dir / "alignment.jsonl", alignment_rows)
    _write_jsonl(out_dir / "char_decisions.jsonl", decision_rows)
    _write_jsonl(out_dir / "conflicts.jsonl", conflict_rows)
    (out_dir / "entry_conclusions.json").write_text(
        json.dumps(conclusion_dicts, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "revision_queue.json").write_text(
        json.dumps(queue_dicts, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_csv(out_dir / "mismatches.csv",
               ["entry_id", "title", "pos", "char", "expected_token", "initial_token",
                "source", "category", "detail", "conflict"], mismatch_rows)
    _write_csv(out_dir / "undecidable_chars.csv",
               ["entry_id", "title", "pos", "char", "reason"], undecidable_rows)
    _write_csv(out_dir / "revision_queue.csv",
               ["entry_id", "title", "author", "recommendation", "basis_categories",
                "mismatch_count", "undecidable_count"],
               [{**{k: e.get(k) for k in ("entry_id", "title", "author", "recommendation")},
                 "basis_categories": ";".join(e["basis_categories"]),
                 "mismatch_count": len(e["mismatch_positions"]),
                 "undecidable_count": len(e["undecidable_positions"])} for e in queue_dicts])
    _write_csv(out_dir / "entry_conclusions.csv",
               ["entry_id", "title", "author", "conclusion", "consistent", "recommendation",
                "basis_categories", "mismatch_count", "undecidable_count",
                "aligned_count", "total_chars"],
               [{**{k: e.get(k) for k in ("entry_id", "title", "author", "conclusion",
                                          "consistent", "recommendation", "aligned_count",
                                          "total_chars")},
                 "basis_categories": ";".join(e["basis_categories"]),
                 "mismatch_count": len(e["mismatch_positions"]),
                 "undecidable_count": len(e["undecidable_positions"])}
                for e in conclusion_dicts])
    (out_dir / "resource.json").write_text(
        json.dumps(resource_info, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "kernel_version": __version__, "batch_id": batch_id, "created_at": created_at,
        "input_dir": str(input_dir), "out_dir": str(out_dir),
        "dataset_manifest": manifest,
        "entries": len(entries), "char_positions": total_chars,
        "aligned_positions": total_aligned,
        "alignment_coverage": round(total_aligned / max(1, total_chars), 6),
        "match_positions": total_match, "mismatch_positions": total_mismatch,
        "undecidable_positions": total_undecidable,
        "conflict_positions": total_conflict,
        "revision_queue_entries": len(queue_dicts),
        "revision_queue_ratio": round(len(queue_dicts) / max(1, len(entries)), 6),
        "conclusion_counts": dict(conclusion_counter),
        "source_counts": dict(source_counter),
        "phenomena_counts": dict(phen_counter),
        "resource": resource_info,
        "outputs": ["expected_readings.jsonl", "alignment.jsonl", "char_decisions.jsonl",
                    "conflicts.jsonl", "entry_conclusions.json", "revision_queue.json",
                    "mismatches.csv", "undecidable_chars.csv", "revision_queue.csv",
                    "entry_conclusions.csv", "review/<entry_id>.json", "audit.sqlite3",
                    "resource.json"],
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    store.record_batch(
        {"batch_id": batch_id, "created_at": created_at, "input_dir": str(input_dir),
         "seed": manifest.get("seed"), "preset": manifest.get("preset"),
         "entries": len(entries), "chars": total_chars, "manifest": manifest, "summary": summary},
        conclusion_dicts, all_char_records, queue_dicts, publish=publish, decided_at=created_at)
    store.close()
    return summary
