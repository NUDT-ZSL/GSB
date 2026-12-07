import unittest

from prefetch_orchestrator.assembler import assemble_queue


class AssemblerTests(unittest.TestCase):
    def test_drop_duplicate_and_missing_and_defer_late_arrival(self):
        manifest = [
            self._record(0, "T01", "S001", 5),
            self._record(1, "T02", "S002", 6),
            self._record(2, "T03", "S003", 9),
            self._record(3, "T04", "S004", 10),
            self._record(4, "T05", "S005", 15),
            self._record(5, "T06", "S006", 16),
            self._record(6, "T01", "S001", 20),
            self._record(7, "T02", "S901", 21, annotation=""),
            self._record(8, "T03", "S008", 8),
            self._record(9, "T04", "S009", 31),
        ]
        queue = assemble_queue(manifest, batch_size=3, load_time_per_sample=2)
        self.assertEqual(queue.summary["accepted_sample_count"], 8)
        self.assertEqual(queue.summary["dropped_sample_count"], 2)
        self.assertEqual(queue.summary["deferred_sample_count"], 1)
        self.assertEqual(queue.summary["batch_count"], 3)
        self.assertEqual(queue.summary["last_batch_sample_count"], 2)
        self.assertEqual(
            {anomaly["reason"] for anomaly in queue.anomalies},
            {
                "duplicate_segment_id",
                "missing_annotation",
                "arrival_before_frontier",
            },
        )
        late = next(
            anomaly
            for anomaly in queue.anomalies
            if anomaly["reason"] == "arrival_before_frontier"
        )
        self.assertEqual(late["terminal_id"], "T03")
        self.assertEqual(late["segment_id"], "S008")
        self.assertEqual(late["action"], "defer")
        self.assertGreaterEqual(late["effective_arrival"], late["declared_arrival"])

    def test_every_sample_is_assigned_once_and_features_move_together(self):
        manifest = [
            self._record(
                index,
                f"T{index:02d}",
                f"S{index:03d}",
                index,
                annotation=f"标注-{index}",
            )
            for index in range(7)
        ]
        queue = assemble_queue(manifest, batch_size=4, load_time_per_sample=1)
        assigned = [sample.segment_id for batch in queue.batches for sample in batch.samples]
        self.assertEqual(assigned, [f"S{index:03d}" for index in range(7)])
        self.assertEqual(len(set(assigned)), len(assigned))
        for batch in queue.batches:
            for sample in batch.samples:
                number = int(sample.segment_id[1:])
                self.assertEqual(sample.recording_id, f"R{number:03d}")
                self.assertEqual(sample.terminal_id, f"T{number:02d}")
                self.assertEqual(sample.annotation, f"标注-{number}")

    @staticmethod
    def _record(index, terminal, segment, arrival, annotation="默认标注"):
        number = int(segment[1:]) if segment[1:].isdigit() else index
        return {
            "manifest_index": index,
            "terminal_id": terminal,
            "segment_id": segment,
            "recording_id": f"R{number:03d}",
            "annotation": annotation,
            "declared_arrival": arrival,
        }


if __name__ == "__main__":
    unittest.main()
