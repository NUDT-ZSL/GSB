"""Acceptance-oriented tests for the fused RoPE/reorder operator."""

from __future__ import annotations

import unittest

import numpy as np

from fp32_reference import full_error_report, reference_rope_reorder
from fused_rope_reorder import (
    RotaryTable,
    build_block_plan,
    fused_rope_reorder,
    two_stage_rope_then_reorder,
)
from reporting import (
    FP32_TOLERANCE,
    ORTHOGONALITY_TOLERANCE,
    build_main_report,
)
from rope_spec import RopeConfig, canonical_json_dumps
from sample_generator import generate_defect_tensors


class BlockPlanTests(unittest.TestCase):
    def test_coverage_boundary_and_unique_mapping(self) -> None:
        config = RopeConfig(
            seed=7,
            batch_size=2,
            num_heads=3,
            sequence_length=13,
            head_dim=8,
            block_positions=4,
            position_offset=0.25,
            input_layout="F",
        )
        plan = build_block_plan(config)
        report = plan.to_dict()
        self.assertTrue(report["coverage"]["complete"])
        self.assertTrue(report["coverage"]["non_overlapping"])
        self.assertEqual(report["coverage"]["covered_position_rows"], 2 * 3 * 13)
        self.assertEqual(report["total_blocks"], 2 * 3 * 4)
        self.assertEqual(len(report["boundary_blocks"]), 2 * 3)
        for entry in report["boundary_blocks"]:
            self.assertTrue(entry["is_boundary"])
            self.assertEqual(entry["start_position"], 12)
            self.assertEqual(entry["valid_positions"], 1)
            self.assertEqual(entry["valid_elements"], 8)
        mapping = report["row_mapping"]
        self.assertEqual(len(mapping), 2 * 3 * 13)
        self.assertEqual(
            [entry["destination_row"] for entry in mapping],
            list(range(2 * 3 * 13)),
        )
        self.assertEqual(
            len({entry["source_row"] for entry in mapping}),
            2 * 3 * 13,
        )
        self.assertTrue(report["row_mapping_unique"])


class FusedOperatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = RopeConfig(
            seed=11,
            batch_size=1,
            num_heads=3,
            sequence_length=7,
            head_dim=6,
            block_positions=3,
            position_offset=0.375,
            input_layout="F",
        )
        self.q, self.k = generate_defect_tensors(self.config)
        self.plan = build_block_plan(self.config)
        self.table = RotaryTable(self.config)

    def test_fused_matches_independent_fp32_reference(self) -> None:
        fused = fused_rope_reorder(
            self.q, self.k, self.config, plan=self.plan, table=self.table
        )
        reference = reference_rope_reorder(self.q, self.k, self.config)
        errors = full_error_report(
            fused.query,
            fused.key,
            reference.query,
            reference.key,
            FP32_TOLERANCE,
        )
        self.assertTrue(errors["all_elements_within_tolerance"])
        self.assertTrue(fused.query.flags.c_contiguous)
        self.assertTrue(fused.key.flags.c_contiguous)

    def test_two_stage_matches_fused(self) -> None:
        fused = fused_rope_reorder(
            self.q, self.k, self.config, plan=self.plan, table=self.table
        )
        two_stage = two_stage_rope_then_reorder(
            self.q, self.k, self.config, plan=self.plan, table=self.table
        )
        self.assertTrue(np.array_equal(fused.query, two_stage.query))
        self.assertTrue(np.array_equal(fused.key, two_stage.key))

    def test_rotation_norm_and_dot_invariants(self) -> None:
        fused = fused_rope_reorder(
            self.q, self.k, self.config, plan=self.plan, table=self.table
        )
        cos = self.table.cos.astype(np.float64)[None, None, :, :]
        for source, output in ((self.q, fused.query), (self.k, fused.key)):
            in_even = source[..., 0::2].astype(np.float64)
            in_odd = source[..., 1::2].astype(np.float64)
            out_even = output[..., 0::2].astype(np.float64)
            out_odd = output[..., 1::2].astype(np.float64)
            in_norm = in_even * in_even + in_odd * in_odd
            out_norm = out_even * out_even + out_odd * out_odd
            dot = in_even * out_even + in_odd * out_odd
            self.assertLessEqual(
                float(np.max(np.abs(out_norm - in_norm))),
                ORTHOGONALITY_TOLERANCE,
            )
            self.assertLessEqual(
                float(np.max(np.abs(dot - cos * in_norm))),
                ORTHOGONALITY_TOLERANCE,
            )
        self.assertLessEqual(
            self.table.max_orthogonality_error,
            ORTHOGONALITY_TOLERANCE,
        )


class ReproducibilityAndReportTests(unittest.TestCase):
    def test_fixed_seed_generation_is_identical(self) -> None:
        config = RopeConfig(
            seed=19,
            batch_size=1,
            num_heads=3,
            sequence_length=17,
            head_dim=8,
            block_positions=5,
            position_offset=0.125,
            input_layout="F",
        )
        q1, k1 = generate_defect_tensors(config)
        q2, k2 = generate_defect_tensors(config)
        self.assertTrue(np.array_equal(q1, q2))
        self.assertTrue(np.array_equal(k1, k2))
        self.assertEqual(q1.shape, q2.shape)
        self.assertEqual(q1.strides, q2.strides)

    def test_deterministic_report_is_byte_stable(self) -> None:
        config = RopeConfig(
            seed=23,
            batch_size=1,
            num_heads=5,
            sequence_length=13,
            head_dim=8,
            block_positions=4,
            position_offset=0.5,
            input_layout="F",
        )
        first, _, _ = build_main_report(config)
        second, _, _ = build_main_report(config)
        self.assertTrue(first["passed"])
        self.assertEqual(canonical_json_dumps(first), canonical_json_dumps(second))
        stability_names = [case["name"] for case in first["stability_cases"]]
        self.assertEqual(
            stability_names,
            [
                "non_divisible_boundary",
                "quarter_cycle_phase",
                "odd_head_count",
            ],
        )
        self.assertTrue(all(case["passed"] for case in first["stability_cases"]))
        quarter = first["stability_cases"][1]
        self.assertTrue(quarter["phase_focus"]["near_quarter_period"])


if __name__ == "__main__":
    unittest.main()
