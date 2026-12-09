#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from reference import build_reference  # noqa: E402


def event(event_id: str, *, pos: int, stream_seq: int, turn: str = "T1",
          language: str = "zh", start: int = 1000, end: int = 1200,
          fragment_id: str | None = None, text: str | None = None,
          op: str = "upsert", **extra) -> dict:
    row = {
        "batch_id": "TEST",
        "event_id": event_id,
        "pos": pos,
        "stream_seq": stream_seq,
        "op": op,
        "turn_id": turn,
        "language": language,
        "channel": "court-zh" if language == "zh" else "court-en",
        "fragment_id": fragment_id or event_id.replace("evt-", "fr-", 1),
        "start_ms": start,
        "end_ms": end,
        "text": text or event_id,
        "boundary_role": "none",
    }
    row.update(extra)
    return row


class ContractReferenceTests(unittest.TestCase):
    def test_identical_timecode_keeps_immutable_stream_order(self) -> None:
        events = [
            event("evt-c", pos=0, stream_seq=20, text="third"),
            event("evt-a", pos=1, stream_seq=0, text="first"),
            event("evt-b", pos=2, stream_seq=10, text="second"),
        ]
        result = build_reference(events)
        group = result["groups"][0]
        self.assertEqual(group["fragment_ids"], ["fr-a", "fr-b", "fr-c"])
        by_event = {item["event_id"]: item for item in result["fragments"]}
        self.assertEqual([by_event[e]["group_order"] for e in ("evt-a", "evt-b", "evt-c")],
                         [0, 1, 2])
        self.assertIn("same_timecode_tie", by_event["evt-a"]["review_reasons"])

    def test_language_lanes_and_turn_attribution(self) -> None:
        events = [
            event("evt-zh", pos=0, stream_seq=0, language="zh", turn="T1"),
            event("evt-en", pos=1, stream_seq=1, language="en", turn="T1",
                  start=1001, end=1201),
            event("evt-t2", pos=2, stream_seq=2, turn="T2", start=3000, end=3200),
        ]
        result = build_reference(events)
        self.assertEqual(result["group_count"], 2)
        self.assertEqual([group["turn_id"] for group in result["groups"]], ["T1", "T2"])
        t1 = result["groups"][0]
        self.assertEqual([lane["language"] for lane in t1["lanes"]], ["zh", "en"])
        self.assertEqual(t1["lanes"][0]["fragment_ids"], ["fr-zh"])
        self.assertEqual(t1["lanes"][1]["fragment_ids"], ["fr-en"])

    def test_revisions_sort_by_sequence_and_cancel_marks_fragment(self) -> None:
        target = event("evt-target", pos=0, stream_seq=0, text="original")
        revisions = [
            event("rev-3", pos=1, stream_seq=1, op="revision", revision_id="r3",
                  revision_seq=3, target_event_id="evt-target",
                  target_fragment_id="fr-target", revision_text="final-r3"),
            event("rev-1", pos=2, stream_seq=2, op="revision", revision_id="r1",
                  revision_seq=1, target_event_id="evt-target",
                  target_fragment_id="fr-target", revision_text="first-r1"),
        ]
        cancel = event("can-1", pos=3, stream_seq=3, op="cancel", cancel_id="c1",
                       target_event_id="evt-target", target_fragment_id="fr-target",
                       reason="withdrawn")
        result = build_reference([target, *revisions, cancel])
        fragment = result["fragments"][0]
        self.assertEqual(fragment["text"], "final-r3")
        self.assertEqual(fragment["revision_ids"], ["r1", "r3"])
        self.assertEqual(fragment["cancel_ids"], ["c1"])
        self.assertTrue(fragment["canceled"])
        self.assertEqual(fragment["decision"], "cancel")
        self.assertIn("cancel_marker", fragment["review_reasons"])
        self.assertEqual(result["audit_events"][0]["revision_ids"], ["r1", "r3"])

    def test_c_kernel_matches_reference_on_tiny_batch(self) -> None:
        binary = ROOT / "build" / "ttsubtitle"
        if not binary.exists():
            self.skipTest("build/ttsubtitle is not built; run make first")
        events = [
            event("evt-z1", pos=0, stream_seq=2, text="Z"),
            event("evt-z2", pos=1, stream_seq=0, text="A"),
            event("evt-e1", pos=2, stream_seq=1, language="en",
                  start=1001, end=1201, text="English"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            batch = Path(directory) / "tiny.jsonl"
            output = Path(directory) / "result.json"
            batch.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in events),
                             encoding="utf-8")
            completed = subprocess.run(
                [str(binary), "process", "--input", str(batch), "--result", str(output)],
                text=True, capture_output=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            actual = json.loads(output.read_text(encoding="utf-8"))
            expected = build_reference(events)
            self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
