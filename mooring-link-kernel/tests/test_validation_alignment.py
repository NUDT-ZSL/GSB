from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from _support import workspace  # noqa: E402
from mooring_kernel.alignment import align_probes  # noqa: E402
from mooring_kernel.reportio import read_jsonl  # noqa: E402
from mooring_kernel.validation import validate_probe_records  # noqa: E402


class ValidationAlignmentTests(unittest.TestCase):
    def test_generated_rejection_list_distribution_and_alignment(self):
        with workspace() as (root, config, truth, result):
            records, parse_errors = read_jsonl(root / "generated" / "probes.jsonl")
            validation = validate_probe_records(records, parse_errors)

            self.assertEqual(validation["received_total"], 723)
            self.assertEqual(validation["structurally_valid_total"], 720)
            self.assertEqual(validation["rejected_total"], 3)
            self.assertEqual(
                validation["received_distribution"]["by_direction"],
                {"uplink": 363, "downlink": 359, "sideways": 1},
            )
            self.assertEqual(
                validation["received_distribution"]["by_source"],
                {"SHIP_PROBE": 364, "SHORE_PROBE": 359},
            )
            self.assertEqual(
                validation["accepted_distribution"]["by_direction"],
                {"uplink": 361, "downlink": 359},
            )

            rejection_by_id = {item["record_id"]: item for item in validation["rejections"]}
            for expected in truth["data_quality_truth"]["expected_structural_rejections"]:
                rejection = rejection_by_id[expected["record_id"]]
                self.assertEqual(rejection["reason_code"], expected["reason_code"])

            alignment = align_probes(validation["valid_records"])
            duplicate_truth = truth["data_quality_truth"]["expected_duplicate_replacement"]
            self.assertEqual(alignment["stats"]["replaced_sample_count"], 1)
            replacement = alignment["replaced_samples"][0]
            self.assertEqual(replacement["link_id"], duplicate_truth["link_id"])
            self.assertEqual(replacement["cycle_index"], duplicate_truth["cycle_index"])
            self.assertEqual(replacement["direction"], duplicate_truth["direction"])
            self.assertEqual(
                replacement["retained_record_id"], duplicate_truth["retained_record_id"]
            )
            self.assertEqual(
                replacement["replaced_record_id"], duplicate_truth["replaced_record_id"]
            )
            self.assertEqual(replacement["retained_source_seq"], 400)

            unpaired_truth = truth["data_quality_truth"]["expected_unpaired_cycle"]
            self.assertEqual(len(alignment["unpaired_cycles"]), 1)
            unpaired = alignment["unpaired_cycles"][0]
            self.assertEqual(unpaired["link_id"], unpaired_truth["link_id"])
            self.assertEqual(unpaired["cycle_index"], unpaired_truth["cycle_index"])
            self.assertEqual(unpaired["missing_direction"], unpaired_truth["missing_direction"])

            cycle_110 = next(
                cycle
                for cycle in alignment["cycles"]
                if cycle["link_id"] == "MOOR-A07" and cycle["cycle_index"] == 110
            )
            self.assertEqual(cycle_110["pair_state"], "missing_downlink")
            self.assertFalse(cycle_110["included_in_window_stats"])
            self.assertIsNotNone(cycle_110["uplink"])
            self.assertIsNone(cycle_110["downlink"])

            report_rejections = result["validation"]["rejections"]
            rejection_codes = {(item["record_id"], item["reason_code"]) for item in report_rejections}
            self.assertIn(
                ("PRB-A07-UL-C0110", "cycle_not_paired"),
                rejection_codes,
            )
            self.assertEqual(result["validation"]["summary"]["all_rejected_total"], 4)
            self.assertEqual(result["alignment"]["stats"]["paired_cycles"], 359)

    def test_synthetic_sequence_and_direction_rules(self):
        base_record = {
            "record_id": "R-1",
            "business_key": "L1|C0001|uplink",
            "link_id": "L1",
            "cycle_id": "C0001",
            "cycle_index": 1,
            "logical_time": "2026-12-06T00:00:00+08:00",
            "direction": "uplink",
            "source_id": "SRC",
            "source_seq": 1,
            "latency_ms": 10.0,
            "jitter_ms": 1.0,
            "packet_count": 10,
            "lost_packets": 0,
            "loss_rate": 0.0,
        }
        duplicate_sequence = dict(base_record)
        duplicate_sequence["record_id"] = "R-2"
        duplicate_sequence["source_seq"] = 1
        illegal_direction = dict(base_record)
        illegal_direction["record_id"] = "R-3"
        illegal_direction["business_key"] = "L1|C0001|sideways"
        illegal_direction["direction"] = "sideways"
        illegal_direction["source_seq"] = 2

        validation = validate_probe_records([base_record, duplicate_sequence, illegal_direction])
        codes_by_id = {
            rejection["record_id"]: rejection["reason_codes"]
            for rejection in validation["rejections"]
        }
        self.assertIn("source_seq_non_increasing", codes_by_id["R-2"])
        self.assertIn("illegal_direction", codes_by_id["R-3"])
        self.assertEqual(len(validation["valid_records"]), 1)


if __name__ == "__main__":
    unittest.main()
