from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from rowing_events.chains import build_chains
from rowing_events.demo import generate_demo
from rowing_events.extractor import ExtractionContext, Extractor
from rowing_events.lexer import tokenize
from rowing_events.model import Athlete, Record
from rowing_events.pipeline import run_pipeline
from rowing_events.store import query_athlete_day
from rowing_events.textutil import chinese_to_int


ATHLETES = [
    Athlete("A03", "阿海", "三号位", "三号位", ["阿海", "三号位"]),
    Athlete("A02", "林涛", "右二", "右二", ["林涛", "右二"]),
]


def _record(rid: str, text: str, **kwargs) -> Record:
    return Record(
        record_id=rid,
        text=text,
        sequence_id=kwargs.get("sequence_id", "S1"),
        date=kwargs.get("date", "2026-12-01"),
        mode=kwargs.get("mode", "oral"),
        order=kwargs.get("order", 0),
        athlete_hint=kwargs.get("athlete_hint", ""),
    )


class CoreTests(unittest.TestCase):
    def test_chinese_numbers(self) -> None:
        self.assertEqual(chinese_to_int("三十四"), 34)
        self.assertEqual(chinese_to_int("二十"), 20)
        self.assertEqual(chinese_to_int("十"), 10)

    def test_offsets_are_exact(self) -> None:
        ctx = ExtractionContext.build(ATHLETES)
        text = "三号位在第四段把桨频提到34桨"
        tokens, _, times, _, mentions = tokenize(text, ctx.alias_index)
        self.assertEqual(tokens[0].start, 0)
        self.assertEqual(tokens[0].end, 3)
        self.assertTrue(times and times[0].key == "W:4")
        self.assertTrue(mentions and mentions[0].athlete_id == "A03")
        for tok in tokens:
            self.assertEqual(text[tok.start : tok.end], tok.form)

    def test_example_actions_and_evidence(self) -> None:
        ctx = ExtractionContext.build(ATHLETES)
        ex = Extractor(ctx)
        result = ex.parse_record(
            _record("R1", "三号位在第四段把桨频提到 34 桨后动作明显跟不上。")
        )
        self.assertEqual([e["action_code"] for e in result["events"]], ["rate_up", "form_fail"])
        for event in result["events"]:
            self.assertTrue(event["complete"])
            self.assertEqual(event["athlete_id"], "A03")
            self.assertEqual(event["seat_id"], "三号位")
            self.assertEqual(event["time_key"], "W:4")
            self.assertEqual(event["rate_value"], 34)
            self.assertTrue(event["evidence_ok"])
            self.assertTrue(event["evidence_paths"]["athlete"]["edges"])
            self.assertTrue(event["evidence_paths"]["rate"]["edges"])

    def test_tail_action_inherits_topic_not_neighbor(self) -> None:
        ctx = ExtractionContext.build(ATHLETES)
        ex = Extractor(ctx)
        result = ex.parse_record(_record("R2", "阿海在前半程保持30桨，后半程掉桨，节奏没回来。"))
        events = result["events"]
        self.assertEqual(len(events), 3)
        self.assertTrue(all(e["athlete_id"] == "A03" for e in events))
        self.assertEqual(events[0]["time_key"], "H1")
        self.assertEqual(events[1]["time_key"], "H2")
        self.assertEqual(events[2]["time_key"], "H2")
        self.assertEqual(events[2]["rate_state"], "drop")

    def test_unknown_seat_is_unbound(self) -> None:
        ctx = ExtractionContext.build(ATHLETES)
        ex = Extractor(ctx)
        result = ex.parse_record(_record("R3", "五号位在第四段掉桨，节奏没回来。"))
        for event in result["events"]:
            self.assertFalse(event["complete"])
            self.assertIn("athlete", event["missing_arguments"])
            self.assertIn("seat", event["missing_arguments"])
            self.assertEqual(event["unmatched_mentions"][0]["surface"], "五号位")

    def test_chain_nodes_do_not_merge_adjacent_windows(self) -> None:
        ctx = ExtractionContext.build(ATHLETES)
        ex = Extractor(ctx)
        result = ex.parse_record(_record("R4", "阿海在前半程保持30桨，后半程掉桨，节奏没回来。"))
        for idx, event in enumerate(result["events"]):
            event["event_order"] = idx
            event["global_order"] = 0
        chains, unbound = build_chains(result["events"])
        self.assertEqual(len(chains), 1)
        self.assertEqual(len(chains[0]["nodes"]), 2)
        self.assertEqual([n["time_key"] for n in chains[0]["nodes"]], ["H1", "H2"])
        self.assertEqual(unbound, [])

    def test_demo_end_to_end_and_query(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            out = Path(tmp) / "out"
            generate_demo(data, record_count=200, athlete_count=10, seed=99, sequences=5)
            summary = run_pipeline(data, out)
            self.assertTrue(summary["validation"]["all_required_checks_passed"])
            metrics = summary["validation"]["annotation_metrics"]
            self.assertGreaterEqual(metrics["exact_event_ratio"], 0.90)
            self.assertEqual(metrics["category_vs_all_gap"]["athlete"], 0.0)
            self.assertEqual(summary["validation"]["chains"]["order_error_chain_count"], 0)
            self.assertEqual(summary["validation"]["chains"]["adjacent_window_merge_count"], 0)
            result = query_athlete_day(out / "rowing_events.sqlite3", "阿海", "2026-12-12")
            self.assertIn(result["status"], {"ready", "partial_pending", "pending_supplement"})
            self.assertTrue(result["rows"])

    def test_pending_day_view_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            out = Path(tmp) / "out"
            data.mkdir()
            roster = [{"athlete_id": "A03", "name": "阿海", "seat": "三号位", "aliases": ["阿海", "三号位"]}]
            records = [
                {
                    "record_id": "R1",
                    "sequence_id": "S1",
                    "date": "2026-12-01",
                    "mode": "oral",
                    "text": "阿海掉桨，节奏没回来。",
                }
            ]
            (data / "records.jsonl").write_text(
                "\n".join(json.dumps(x, ensure_ascii=False) for x in records),
                encoding="utf-8",
            )
            (data / "roster.json").write_text(json.dumps(roster, ensure_ascii=False), encoding="utf-8")
            summary = run_pipeline(data, out)
            self.assertTrue(summary["validation"]["athlete_day_view"]["passed"])
            result = query_athlete_day(out / "rowing_events.sqlite3", "阿海", "2026-12-01")
            self.assertEqual(result["status"], "pending_supplement")
            self.assertEqual(result["rows"][0]["bound_count"], 0)
            self.assertTrue(result["rows"][0]["pending_events"])


if __name__ == "__main__":
    unittest.main()
