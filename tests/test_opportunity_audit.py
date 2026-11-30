from __future__ import annotations

import unittest
from pathlib import Path

from rtfilter.plan import QueryPlan, audit_opportunities, load_dim_rows


ROOT = Path(__file__).resolve().parents[1]


class OpportunityAuditTest(unittest.TestCase):
    def test_null_key_and_type_mismatch_are_rejected(self) -> None:
        plan = QueryPlan.load(
            ROOT / "plans/opportunity_audit_plan.json", ROOT / "data"
        )
        build_rows = load_dim_rows(plan)
        partitions = {
            "fact_probe": plan.partitions_for("fact_probe")
        }
        probe_columns = {"fact_probe": plan.probe_columns("fact_probe")}
        opportunities = audit_opportunities(
            plan,
            build_rows,
            partitions,
            build_columns=plan.build_columns(),
            probe_columns=probe_columns,
        )
        by_id = {opp.opportunity_id: opp for opp in opportunities}
        self.assertTrue(by_id["rf_merchant_id"].eligible)
        self.assertTrue(by_id["rf_merchant_code"].eligible)
        self.assertEqual(
            by_id["rf_batch_no_with_null"].reason_code, "BUILD_KEY_HAS_NULL"
        )
        self.assertEqual(
            by_id["rf_missing_dim_key"].reason_code, "DIM_KEY_COLUMN_MISSING"
        )
        self.assertEqual(
            by_id["rf_type_mismatch"].reason_code, "KEY_TYPE_MISMATCH"
        )


if __name__ == "__main__":
    unittest.main()
