from __future__ import annotations

import copy
import unittest
from dataclasses import replace

from streamguard.config import SpeechSeed, load_config
from streamguard.kernel import UNDERRUN_CAUSES, run_kernel
from streamguard.metrics import build_slot_network_stats
from streamguard.scenario import canonical_json, generate_scenario
from streamguard.snapshot import build_snapshot_payload, compare_snapshots
from streamguard.validation import validate_kernel


class ScenarioAndKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config("config/default.json")
        cls.scenario = generate_scenario(cls.config)
        cls.result = run_kernel(cls.scenario, cls.config)

    def test_scenario_is_bitwise_deterministic(self) -> None:
        first = generate_scenario(self.config)
        second = generate_scenario(self.config)
        self.assertEqual(canonical_json(first), canonical_json(second))
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(first["audio_packets"], second["audio_packets"])
        self.assertEqual(first["video_packets"], second["video_packets"])

    def test_jitter_burst_raises_weighted_jitter_and_minimum_buffer(self) -> None:
        calm = replace(
            self.config,
            jitter_bursts=(),
            loss_bursts=(),
            base_jitter_ms=3.0,
        )
        rough = replace(
            calm,
            jitter_bursts=tuple(
                replace(burst, amplitude_ms=80.0)
                for burst in self.config.jitter_bursts
            ),
        )
        calm_stats = build_slot_network_stats(generate_scenario(calm), calm)
        rough_stats = build_slot_network_stats(generate_scenario(rough), rough)
        slot = 5
        self.assertGreater(
            rough_stats[slot].audio.weighted_jitter_ms,
            calm_stats[slot].audio.weighted_jitter_ms,
        )
        self.assertGreater(
            rough_stats[slot].minimum_buffer_ms,
            calm_stats[slot].minimum_buffer_ms,
        )

    def test_decisions_never_relax_continuous_minimum(self) -> None:
        for row in self.result["slot_decisions"]:
            self.assertGreaterEqual(
                row["target_buffer_ms"] + 1e-9, row["minimum_buffer_ms"]
            )
            if row["status"] == "feasible":
                self.assertGreaterEqual(
                    row["target_buffer_ms"] + 1e-9, row["lower_buffer_ms"]
                )
                self.assertLessEqual(
                    row["target_buffer_ms"], row["upper_buffer_ms"] + 1e-9
                )
            else:
                self.assertGreater(
                    row["lower_buffer_ms"], row["upper_buffer_ms"]
                )
                self.assertAlmostEqual(
                    row["target_buffer_ms"], row["lower_buffer_ms"], places=6
                )

    def test_infeasible_lower_upper_conflict_is_marked_not_relaxed(self) -> None:
        short = replace(
            self.config,
            duration_s=6.0,
            slot_s=2.0,
            initial_buffer_ms=100.0,
            max_cumulative_delay_ms=50.0,
            jitter_bursts=(),
            loss_bursts=(),
            speech_events=(
                SpeechSeed("S1", "speaker-A", 0.0, 3.0),
                SpeechSeed("S2", "speaker-B", 2.0, 5.0),
            ),
        )
        scenario = generate_scenario(short)
        result = run_kernel(scenario, short)
        infeasible = [
            row for row in result["slot_decisions"] if row["status"] == "infeasible"
        ]
        self.assertTrue(infeasible)
        for row in infeasible:
            self.assertGreater(row["lower_buffer_ms"], row["upper_buffer_ms"])
            self.assertAlmostEqual(
                row["target_buffer_ms"], row["lower_buffer_ms"], places=6
            )
            self.assertIn("lower>upper", row["conflict_reason"])
            self.assertIn("not relaxed", row["conflict_reason"])
        validation = validate_kernel(scenario, short, result)
        self.assertTrue(validation["ok"], validation)

    def test_rate_curve_is_rational_capped_and_pitch_safe(self) -> None:
        rates = self.result["rate_curve"]
        for row in rates:
            self.assertIsInstance(row["rate_num"], int)
            self.assertIsInstance(row["rate_den"], int)
            self.assertAlmostEqual(
                row["rate"], row["rate_num"] / row["rate_den"], places=9
            )
            self.assertLessEqual(row["rate"], self.config.max_speedup_rate + 1e-12)
            self.assertLessEqual(
                abs(row["pitch_shift_cents"]),
                self.config.pitch_tolerance_cents + 1e-9,
            )
        self.assertLessEqual(
            rates[-1]["cumulative_planned_speedup_s"],
            self.config.max_total_speedup_s + 1e-9,
        )
        self.assertLessEqual(
            rates[-1]["cumulative_actual_speedup_s"],
            rates[-1]["cumulative_planned_speedup_s"] + 1e-9,
        )

    def test_underrun_causes_and_delay_ledger_align(self) -> None:
        causes = {row["cause"] for row in self.result["underruns"]}
        self.assertTrue(causes.issubset(set(UNDERRUN_CAUSES)))
        counts = {cause: 0 for cause in UNDERRUN_CAUSES}
        for row in self.result["underruns"]:
            counts[row["cause"]] += 1
        self.assertEqual(
            counts, self.result["summary"]["underrun_cause_counts"]
        )
        counted = sum(row["underrun_count"] for row in self.result["latency_ledger"])
        self.assertEqual(counted, len(self.result["underruns"]))

    def test_sync_warnings_match_recomputed_offsets(self) -> None:
        expected = {
            (row["double_talk_id"], row["slot_index"])
            for row in self.result["sync_checks"]
            if row["warning"]
        }
        actual = {
            (row["double_talk_id"], row["slot_index"])
            for row in self.result["sync_warnings"]
        }
        self.assertEqual(expected, actual)
        for row in self.result["sync_warnings"]:
            self.assertTrue(
                row["recomputed_av_offset_ms"]
                > row["av_sync_tolerance_ms"]
                or not row["aec_buffer_ok"]
            )
            self.assertGreaterEqual(
                row["rate_induced_offset_increment_ms"], 0.0
            )

    def test_validation_passes(self) -> None:
        validation = validate_kernel(self.scenario, self.config, self.result)
        self.assertTrue(validation["ok"], validation)

    def test_snapshot_comparison_identifies_changed_water_decision(self) -> None:
        current = build_snapshot_payload(
            version=2,
            engine_version="test",
            config=self.config,
            scenario=self.scenario,
            result=self.result,
            validation={"ok": True, "checks": []},
        )
        previous = copy.deepcopy(current)
        previous["snapshot_version"] = 1
        slot = 5
        previous["slot_decisions"][slot]["target_buffer_ms"] -= 10.0
        comparison = compare_snapshots(previous, current)
        self.assertTrue(comparison["has_previous"])
        self.assertFalse(comparison["event_signature_changed"])
        changed_slots = {
            row["slot_index"]
            for row in comparison[
                "changed_water_decisions_with_unchanged_events"
            ]
        }
        self.assertIn(slot, changed_slots)
        segment = next(
            row
            for row in comparison["double_talk_segments"]
            if "DT001" == row["double_talk_id"]
        )
        self.assertTrue(segment["event_unchanged"])
        self.assertEqual(segment["delta"]["min_target_buffer_ms"], 10.0)


if __name__ == "__main__":
    unittest.main()
