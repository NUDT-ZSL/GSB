from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from loom_bus.engine import RunConfig, run_pipeline
from loom_bus.schema import normalize_event, normalize_subscription
from loom_bus.storage import HandoverStore


def _write_json(path: Path, value) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)


def _write_jsonl(path: Path, rows) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


class Fixture:
    def __init__(self, root: Path, pending: bool = False) -> None:
        self.root = root
        self.looms = root / "looms.json"
        self.subscriptions = root / "subscriptions.json"
        self.events = root / "events.jsonl"
        _write_json(
            self.looms,
            [
                {
                    "loom_id": "L0001",
                    "variety": "V01",
                    "axes": ["A1", "A2", "A3"],
                },
                {
                    "loom_id": "L0002",
                    "variety": "V02",
                    "axes": ["B1", "B2"],
                },
            ],
        )
        _write_json(
            self.subscriptions,
            [
                {
                    "subscriber_id": "ATT-1",
                    "loom_min": 1,
                    "loom_max": 1,
                    "categories": ["task", "fault"],
                    "varieties": ["V01"],
                },
                {
                    "subscriber_id": "MNT-1",
                    "loom_min": 1,
                    "loom_max": 2,
                    "categories": ["fault"],
                    "varieties": ["*"],
                },
                {
                    "subscriber_id": "QC-1",
                    "loom_min": 2,
                    "loom_max": 2,
                    "categories": ["task"],
                    "varieties": ["*"],
                },
            ],
        )
        rows = [
            self._event("E01", 10, "ATT-1", "task_issue", "L0001", "V01", axis="A1", task="T1"),
            self._event("E02", 11, "ATT-1", "beam_change", "L0001", "V01", axis="A1", task="T1"),
            self._event("E03", 12, "ATT-1", "task_issue", "L0001", "V01", axis="A2", task="T2"),
            self._event("E04", 13, "ATT-1", "beam_change", "L0001", "V01", axis="A2", task="T2"),
            self._event("E05", 14, "ATT-1", "task_issue", "L0002", "V02", axis="B1", task="T20"),
            self._event("E06", 20, "ATT-1", "warp_break", "L0001", "V01", axis="A1", fault="F1"),
            self._event(
                "E07",
                30,
                "MNT-1",
                "warp_break",
                "L0001",
                "V01",
                axis="A1",
                fault="F1",
                related="E06",
            ),
            self._event("E08", 31, "MNT-1", "weft_break", "L0001", "V01", axis="A1", fault="F1"),
            self._event("E09", 32, "ATT-1", "task_issue", "L0001", "V01", axis="A3", task="T3"),
            self._event("E10", 33, "ATT-1", "task_cancel", "L0001", "V01", axis="A3", task="T3"),
            self._event("E11", 35, "ATT-1", "task_complete", "L0001", "V01", axis="A1", task="T1"),
            self._event("E12", 40, "ATT-1", "task_issue", "L0002", "V02", axis="B2", task="T21"),
        ]
        if not pending:
            rows.extend(
                [
                    self._event(
                        "E13",
                        50,
                        "MNT-1",
                        "maintenance_complete",
                        "L0001",
                        "V01",
                        axis="A1",
                        fault="F1",
                    ),
                    self._event(
                        "E14",
                        51,
                        "QC-1",
                        "maintenance_complete",
                        "L0001",
                        "V01",
                        axis="A1",
                        fault="F1",
                        related="E13",
                    ),
                ]
            )
        rows.sort(key=lambda row: (row["logical_time"], row["event_id"]))
        _write_jsonl(self.events, rows)

    @staticmethod
    def _event(
        event_id: str,
        at: int,
        source: str,
        event_type: str,
        loom: str,
        variety: str,
        *,
        axis: str = "",
        task: str = "",
        fault: str = "",
        related: str = "",
    ):
        return {
            "logical_time": at,
            "event_id": event_id,
            "source_id": source,
            "event_type": event_type,
            "loom_id": loom,
            "axis_id": axis,
            "task_id": task,
            "fault_id": fault,
            "related_id": related,
            "variety": variety,
        }


def _run(fixture: Fixture, output: Path, **kwargs):
    return run_pipeline(
        RunConfig(
            loom_file=fixture.looms,
            subscription_file=fixture.subscriptions,
            event_files=[fixture.events],
            output_dir=output,
            chunk_bytes=1024 * 1024,
            checkpoint_every=2,
            **kwargs,
        )
    )


class PipelineTests(unittest.TestCase):
    def test_aliases(self):
        event = normalize_event(
            {
                "逻辑时刻": "12",
                "事件类型": "断经",
                "织机编号": "L0042",
                "轴位号": "A7",
                "来源标识": "ATT",
                "品种": "V01",
            }
        )
        self.assertEqual(event.time, 12)
        self.assertEqual(event.event_type, "warp_break")
        self.assertEqual(event.loom_id, "L0042")
        subscription = normalize_subscription(
            {
                "终端编号": "T1",
                "织机范围": "L0001-L0100",
                "事件类别": ["fault"],
                "品种条件": ["V01"],
            }
        )
        self.assertEqual(subscription.loom_min, 1)
        self.assertEqual(subscription.loom_max, 100)
        self.assertIsNone(subscription.match_reason(event))

    def test_duplicate_faults_and_task_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(Path(directory))
            output = Path(directory) / "out"
            result = _run(fixture, output)
            self.assertEqual(result.metrics["duplicate_dispositions"], 0)
            dispositions = [
                json.loads(line)
                for line in (output / "dispositions.jsonl").read_text().splitlines()
            ]
            self.assertEqual(len(dispositions), 1)
            stop = dispositions[0]
            self.assertEqual(stop["loom_id"], "L0001")
            self.assertEqual(stop["status"], "completed")
            self.assertEqual(len(stop["reports"]), 3)
            self.assertEqual(stop["completion_event_ids"], ["E13", "E14"])
            suspended = {item["task_id"] for item in stop["suspended_tasks"]}
            self.assertEqual(suspended, {"T1", "T2", "T3"})
            cancelled = [item["task_id"] for item in stop["cancelled_tasks"]]
            self.assertEqual(len(cancelled), len(set(cancelled)))
            # T1 completes while the loom is down, so it is not silently
            # cancelled; T2 and T3 are cancelled exactly once.
            self.assertEqual(set(cancelled), {"T2", "T3"})
            self.assertEqual(result.metrics["residual_completed_stop_occupancy"], 0)

            dispatch = [
                json.loads(line)
                for line in (output / "dispatch_stream.jsonl").read_text().splitlines()
            ]
            self.assertEqual(len(dispatch), 14)
            manifest = json.loads((output / "delivery_manifest.json").read_text())
            channels = sorted(
                manifest["channels"], key=lambda row: row["channel_index"]
            )
            # L0002 task E05 is filtered by ATT-1's loom range but delivered
            # to QC-1; the L0001 stop does not reorder the L0002 stream.
            e05 = next(row for row in dispatch if row["e"] == "E05")
            delivered_channels = {
                channels[int(item[0])]["subscriber_id"] for item in e05["d"]
            }
            self.assertNotIn("ATT-1", delivered_channels)
            self.assertIn("QC-1", delivered_channels)

            handover = json.loads((output / "handover.json").read_text())
            self.assertEqual(handover["released_stop_count"], 1)
            self.assertEqual(handover["pending_stop_count"], 0)
            self.assertGreater(manifest["total_filtered"], 0)

    def test_pending_stop_keeps_occupancy_and_query(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(Path(directory), pending=True)
            output = Path(directory) / "out"
            result = _run(fixture, output)
            self.assertEqual(result.metrics["pending_stops"], 1)
            occupancy = json.loads((output / "occupancy.json").read_text())[
                "occupancy"
            ]
            self.assertTrue(any(row["loom_id"] == "L0001" for row in occupancy))
            handover = json.loads((output / "handover.json").read_text())
            self.assertEqual(handover["pending_stop_count"], 1)
            self.assertEqual(handover["released_stop_count"], 0)
            store = HandoverStore(Path(result.state_db_path))
            try:
                loom = store.query_loom("L0001")
                self.assertEqual(loom["loom"]["state"], "stopped")
                self.assertEqual(
                    loom["loom"]["current_stop_id"], handover["occupying_set"][0]["stop_id"]
                )
                self.assertTrue(loom["occupancy"])
                axis_id = loom["occupancy"][0]["axis_id"]
                axis = store.query_axis(axis_id)
                self.assertEqual(axis["current"]["loom_id"], "L0001")
            finally:
                store.close()

    def test_chunk_order_invariance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = Fixture(root)
            lines = fixture.events.read_text().splitlines(keepends=True)
            chunks = [
                root / "chunk-a.jsonl",
                root / "chunk-b.jsonl",
                root / "chunk-c.jsonl",
            ]
            chunks[0].write_text("".join(lines[:4]))
            chunks[1].write_text("".join(lines[4:9]))
            chunks[2].write_text("".join(lines[9:]))
            out_mono = root / "mono"
            out_reversed = root / "reversed"
            run_pipeline(
                RunConfig(
                    loom_file=fixture.looms,
                    subscription_file=fixture.subscriptions,
                    event_files=[fixture.events],
                    output_dir=out_mono,
                    chunk_bytes=1024 * 1024,
                    checkpoint_every=2,
                )
            )
            run_pipeline(
                RunConfig(
                    loom_file=fixture.looms,
                    subscription_file=fixture.subscriptions,
                    event_files=list(reversed(chunks)),
                    output_dir=out_reversed,
                    chunk_bytes=1024 * 1024,
                    checkpoint_every=2,
                )
            )
            for name in (
                "dispositions.jsonl",
                "occupancy.json",
                "dispatch_stream.jsonl",
                "delivery_manifest.json",
            ):
                self.assertEqual(
                    (out_mono / name).read_bytes(),
                    (out_reversed / name).read_bytes(),
                    name,
                )


if __name__ == "__main__":
    unittest.main()
