from __future__ import annotations

import copy
import unittest
from pathlib import Path

from scheduler.compare import compare_schedulers
from scheduler.engine import Scheduler, percentile
from scheduler.errors import ValidationError
from scheduler.input import (
    aggregate_requests,
    load_changes,
    load_config,
    load_requests,
    merge_requests,
    parse_config,
    parse_requests,
)


ROOT = Path(__file__).resolve().parents[1]


def raw_config(
    tenants=None,
    device=None,
    simulation=None,
):
    config = {
        "schema_version": 1,
        "device": {
            "name": "test-device",
            "queue_depth": 8,
            "block_size_kb": 4,
            "service_iops": 2000,
            "service_bandwidth_mbps": 100,
            "priority_min": 0,
            "priority_max": 3,
        },
        "simulation": {
            "stats_window_ms": 1000,
            "overlimit_windows": 2,
            "recovery_windows": 2,
            "recovery_usage_ratio": 0.7,
            "starvation_threshold_ms": 10,
            "max_pending_requests": 64,
            "max_queue_wait_ms": 10000,
        },
        "tenants": tenants
        or [
            {
                "tenant_id": "a",
                "iops_limit": 20,
                "bandwidth_limit_mbps": 10,
                "weight": 1,
                "priority": 1,
                "burst_window_ms": 1000,
            }
        ],
    }
    if device:
        config["device"].update(device)
    if simulation:
        config["simulation"].update(simulation)
    return config


def request_rows(count, tenant="a", arrival=0, blocks=1, prefix="r"):
    return [
        {
            "request_id": f"{prefix}-{index:03d}",
            "tenant_id": tenant,
            "arrival_ms": arrival,
            "blocks": blocks,
            "op": "read" if index % 2 == 0 else "write",
        }
        for index in range(count)
    ]


class ValidationTests(unittest.TestCase):
    def test_rejects_duplicate_tenant(self):
        config = raw_config()
        config["tenants"].append(copy.deepcopy(config["tenants"][0]))
        with self.assertRaises(ValidationError) as ctx:
            parse_config(config)
        self.assertIn("duplicate tenant_id: a", str(ctx.exception))

    def test_rejects_nonpositive_weight(self):
        config = raw_config()
        config["tenants"][0]["weight"] = 0
        with self.assertRaises(ValidationError) as ctx:
            parse_config(config)
        self.assertIn("weight must be a positive number", str(ctx.exception))

    def test_rejects_priority_out_of_range(self):
        config = raw_config()
        config["tenants"][0]["priority"] = 9
        with self.assertRaises(ValidationError) as ctx:
            parse_config(config)
        self.assertIn("priority must be in", str(ctx.exception))

    def test_rejects_nonpositive_queue_depth(self):
        config = raw_config(device={"queue_depth": 0})
        with self.assertRaises(ValidationError) as ctx:
            parse_config(config)
        self.assertIn(
            "device.queue_depth must be a positive integer",
            str(ctx.exception),
        )

    def test_rejects_tenant_limit_above_device(self):
        config = raw_config()
        config["tenants"][0]["iops_limit"] = 5000
        with self.assertRaises(ValidationError) as ctx:
            parse_config(config)
        self.assertIn(
            "iops_limit must not exceed device.service_iops",
            str(ctx.exception),
        )

    def test_rejects_duplicate_request_and_unknown_tenant(self):
        config = parse_config(raw_config())
        known = {tenant.tenant_id for tenant in config.tenants}
        duplicate = request_rows(2)
        duplicate[1]["request_id"] = duplicate[0]["request_id"]
        with self.assertRaises(ValidationError) as ctx:
            parse_requests(duplicate, known)
        self.assertIn("duplicate request_id", str(ctx.exception))

        unknown = request_rows(1)
        unknown[0]["tenant_id"] = "missing"
        with self.assertRaises(ValidationError) as ctx:
            parse_requests(unknown, known)
        self.assertIn("is not declared", str(ctx.exception))

    def test_stable_aggregation(self):
        config = parse_config(
            raw_config(
                tenants=[
                    {
                        "tenant_id": "a",
                        "iops_limit": 10,
                        "bandwidth_limit_mbps": 10,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    },
                    {
                        "tenant_id": "b",
                        "iops_limit": 10,
                        "bandwidth_limit_mbps": 10,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    },
                ]
            )
        )
        requests = parse_requests(
            [
                {
                    "request_id": "b-1",
                    "tenant_id": "b",
                    "arrival_ms": 0,
                    "blocks": 1,
                    "op": "read",
                },
                {
                    "request_id": "a-1",
                    "tenant_id": "a",
                    "arrival_ms": 0,
                    "blocks": 1,
                    "op": "read",
                },
                {
                    "request_id": "b-2",
                    "tenant_id": "b",
                    "arrival_ms": 0,
                    "blocks": 1,
                    "op": "write",
                },
            ],
            {"a", "b"},
        )
        groups = aggregate_requests(requests, config)
        self.assertEqual(list(groups), ["a", "b"])
        self.assertEqual(
            [request.request_id for request in groups["b"]], ["b-1", "b-2"]
        )
        self.assertEqual(groups["b"][0].input_order, 0)
        self.assertEqual(groups["b"][1].input_order, 2)


class SchedulingTests(unittest.TestCase):
    def test_iops_shortage_queues_then_grants(self):
        config = parse_config(
            raw_config(
                tenants=[
                    {
                        "tenant_id": "a",
                        "iops_limit": 1,
                        "bandwidth_limit_mbps": 100,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    }
                ]
            )
        )
        requests = parse_requests(request_rows(2), {"a"})
        result = Scheduler(config, requests).run().result()
        rows = result["request_outcomes"]
        self.assertEqual(rows[0]["decision"], "immediate")
        self.assertEqual(rows[1]["decision"], "quota_wait")
        self.assertEqual(rows[1]["token_wait_cause"], "iops")
        self.assertGreaterEqual(rows[1]["service_start_ms"], 1000)
        self.assertEqual(result["quota_ledger"]["totals"]["quota_wait"], 1)

    def test_bandwidth_shortage_is_explicit(self):
        config = parse_config(
            raw_config(
                tenants=[
                    {
                        "tenant_id": "a",
                        "iops_limit": 100,
                        "bandwidth_limit_mbps": 0.1,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    }
                ]
            )
        )
        requests = parse_requests(request_rows(2, blocks=3), {"a"})
        result = Scheduler(config, requests).run().result()
        rows = result["request_outcomes"]
        self.assertEqual(rows[1]["token_wait_cause"], "bandwidth")
        self.assertGreater(rows[1]["token_wait_ms"], 900)
        self.assertEqual(
            rows[1]["trace"]["token_shortfall_history"], ["bandwidth"]
        )

    def test_request_larger_than_bucket_is_rejected(self):
        config = parse_config(
            raw_config(
                tenants=[
                    {
                        "tenant_id": "a",
                        "iops_limit": 100,
                        "bandwidth_limit_mbps": 0.1,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    }
                ]
            )
        )
        requests = parse_requests(request_rows(1, blocks=4), {"a"})
        result = Scheduler(config, requests).run().result()
        row = result["request_outcomes"][0]
        self.assertEqual(row["record_type"], "rejected")
        self.assertEqual(
            row["reject_reason"], "bandwidth_exceeds_bucket_capacity"
        )
        self.assertEqual(row["token_decision_reason"], "bandwidth")
        self.assertEqual(row["rejected_at_ms"], 0)

    def test_weighted_fair_queue_prefers_higher_weight(self):
        config = parse_config(
            raw_config(
                device={"queue_depth": 20, "service_iops": 1000},
                tenants=[
                    {
                        "tenant_id": "heavy",
                        "iops_limit": 50,
                        "bandwidth_limit_mbps": 50,
                        "weight": 4,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    },
                    {
                        "tenant_id": "light",
                        "iops_limit": 50,
                        "bandwidth_limit_mbps": 50,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    },
                ],
            )
        )
        parsed = parse_requests(
            request_rows(10, tenant="heavy", prefix="h")
            + request_rows(10, tenant="light", prefix="l"),
            {"heavy", "light"},
        )
        result = Scheduler(config, parsed).run().result()
        first_ten = result["schedule"][:10]
        heavy = sum(1 for row in first_ten if row["tenant_id"] == "heavy")
        self.assertGreater(heavy, 5)

    def test_device_queue_depth_blocks_without_dropping(self):
        config = parse_config(
            raw_config(
                device={"queue_depth": 2},
                simulation={"starvation_threshold_ms": 1000},
            )
        )
        requests = parse_requests(request_rows(5), {"a"})
        scheduler = Scheduler(config, requests).run()
        result = scheduler.result()
        self.assertEqual(result["summary"]["dispatched"], 5)
        self.assertEqual(
            result["summary"]["device_queue_blocking_events"], 3
        )
        event = result["device_queue_blocking"][0]
        self.assertIn("queue depth 2 reached", event["reason"])
        self.assertIn("priority", event["reason"])
        self.assertIn("oldest ready wait", event["reason"])

    def test_starvation_reports_weighted_queue_deferral(self):
        config = parse_config(
            raw_config(
                device={"queue_depth": 40, "service_iops": 1000},
                simulation={"starvation_threshold_ms": 5},
                tenants=[
                    {
                        "tenant_id": "heavy",
                        "iops_limit": 100,
                        "bandwidth_limit_mbps": 100,
                        "weight": 100,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    },
                    {
                        "tenant_id": "light",
                        "iops_limit": 100,
                        "bandwidth_limit_mbps": 100,
                        "weight": 1,
                        "priority": 1,
                        "burst_window_ms": 1000,
                    },
                ],
            )
        )
        requests = parse_requests(
            request_rows(20, tenant="heavy", prefix="h")
            + request_rows(20, tenant="light", prefix="l"),
            {"heavy", "light"},
        )
        result = Scheduler(config, requests).run().result()
        reasons = {
            alert["reason"]
            for alert in result["fairness"]["starvation_alerts"]
        }
        self.assertIn("wfq_weighted_deferral", reasons)

    def test_suppression_actions_follow_priority_order(self):
        config = parse_config(
            raw_config(
                device={"queue_depth": 100},
                simulation={"recovery_windows": 2},
                tenants=[
                    {
                        "tenant_id": "low",
                        "iops_limit": 10,
                        "bandwidth_limit_mbps": 50,
                        "weight": 1,
                        "priority": 2,
                        "burst_window_ms": 3000,
                    },
                    {
                        "tenant_id": "high",
                        "iops_limit": 10,
                        "bandwidth_limit_mbps": 50,
                        "weight": 1,
                        "priority": 0,
                        "burst_window_ms": 3000,
                    },
                ],
            )
        )
        raw = request_rows(20, tenant="low", prefix="l")
        raw += request_rows(20, tenant="high", prefix="h")
        raw += request_rows(20, tenant="low", arrival=1000, prefix="l1")
        raw += request_rows(20, tenant="high", arrival=1000, prefix="h1")
        raw += request_rows(1, tenant="high", arrival=2100, prefix="tail")
        requests = parse_requests(raw, {"low", "high"})
        result = Scheduler(config, requests).run().result()
        suppressions = [
            event
            for event in result["suppression_ledger"]
            if event["action"] == "suppress"
        ]
        self.assertGreaterEqual(len(suppressions), 2)
        self.assertEqual(
            [event["tenant_id"] for event in suppressions[:2]],
            ["high", "low"],
        )
        self.assertEqual(
            [event["action_order"] for event in suppressions[:2]], [1, 2]
        )

    def test_percentile_nearest_rank(self):
        self.assertIsNone(percentile([], 0.5))
        self.assertEqual(percentile([1, 2, 3, 4], 0.5), 2)
        self.assertEqual(percentile([1, 2, 3, 4], 0.95), 4)

    def test_same_input_is_deterministic(self):
        config = parse_config(raw_config())
        requests = parse_requests(request_rows(12), {"a"})
        first = Scheduler(config, requests).run().result()
        second = Scheduler(config, requests).run().result()
        self.assertEqual(first, second)


class SampleIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "samples" / "declarations.json")
        cls.requests = load_requests(
            ROOT / "samples" / "requests.json", cls.config
        )
        cls.changes = load_changes(
            ROOT / "samples" / "config_changes.json", cls.config
        )

    def test_suppression_recovery_and_rejection_ledger(self):
        result = Scheduler(self.config, self.requests).run().result()
        actions = [
            (event["action"], event["tenant_id"], event["at_ms"])
            for event in result["suppression_ledger"]
        ]
        self.assertIn(("suppress", "dept-audit", 2000), actions)
        self.assertIn(("recover", "dept-audit", 5000), actions)
        recovery = next(
            event
            for event in result["suppression_ledger"]
            if event["action"] == "recover"
        )
        self.assertLess(
            recovery["bucket_after"]["iops_tokens"],
            recovery["bucket_after"]["iops_capacity"],
        )
        rejects = {
            row["request_id"]: row
            for row in result["request_outcomes"]
            if row["record_type"] == "rejected"
        }
        self.assertIn("small-000", rejects)
        self.assertEqual(
            rejects["small-000"]["reject_reason"],
            "bandwidth_exceeds_bucket_capacity",
        )
        self.assertTrue(
            any(
                row["reject_reason"] == "suppressed_over_quota"
                for row in rejects.values()
            )
        )
        self.assertGreater(
            result["summary"]["device_queue_blocking_events"], 0
        )
        self.assertGreater(result["summary"]["starvation_alerts"], 0)
        self.assertTrue(
            all(
                "weighted_delay_deviation_ms" in tenant
                for tenant in result["fairness"]["tenants"]
            )
        )

    def test_incremental_matches_full_with_limit_adjustment(self):
        base = load_requests(
            ROOT / "samples" / "requests_base.json", self.config
        )
        append_raw = load_requests(
            ROOT / "samples" / "requests_append.json", self.config
        )
        merged = merge_requests(base, append_raw, len(base))
        append = [
            request
            for request in merged
            if request.input_order >= len(base)
        ]
        affected = 4000
        baseline = Scheduler(
            self.config,
            base,
            changes=[],
            snapshot_at_ms=affected,
        ).run(stop_after_snapshot=True)
        incremental = baseline.clone_for_incremental(
            append, self.changes, affected
        ).run()
        full = Scheduler(
            self.config, merged, changes=self.changes
        ).run()
        comparison = compare_schedulers(full, incremental, affected)
        self.assertTrue(comparison["consistent"])
        self.assertIsNone(comparison["first_divergence"])
        self.assertEqual(comparison["checked_requests"], len(merged))
        self.assertEqual(incremental.resumed_from_ms, affected)
        self.assertEqual(
            full.result()["quota_ledger"],
            incremental.result()["quota_ledger"],
        )

    def test_comparison_reports_first_divergence(self):
        base = load_requests(
            ROOT / "samples" / "requests_base.json", self.config
        )
        append_raw = load_requests(
            ROOT / "samples" / "requests_append.json", self.config
        )
        merged = merge_requests(base, append_raw, len(base))
        append = [
            request
            for request in merged
            if request.input_order >= len(base)
        ]
        baseline = Scheduler(
            self.config, base, changes=[], snapshot_at_ms=5200
        ).run(stop_after_snapshot=True)
        incremental = baseline.clone_for_incremental(
            append, [], 5200
        ).run()
        full = Scheduler(self.config, merged).run()
        first_id = full.request_rows()[0]["request_id"]
        incremental.records[first_id].dispatch_sequence = 999999
        comparison = compare_schedulers(full, incremental, 5200)
        self.assertFalse(comparison["consistent"])
        divergence = comparison["first_divergence"]
        self.assertEqual(divergence["request_id"], first_id)
        self.assertIn("dispatch_sequence", divergence["path"])


if __name__ == "__main__":
    unittest.main()
