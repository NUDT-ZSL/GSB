from __future__ import annotations

import tempfile
import unittest

from endpoint_kernel.engine import EndpointKernel, replay_agent_view
from endpoint_kernel.input import bundle_from_dict


def _bundle(
    *,
    events: list[dict],
    agents: list[str] | None = None,
    subscriptions: list[dict] | None = None,
    snapshots: list[dict] | None = None,
    offline: list[dict] | None = None,
) -> object:
    return bundle_from_dict(
        {
            "agents": agents or ["agent-a", "agent-b"],
            "initial_endpoints": {"ep-a": False, "ep-b": False},
            "events": events,
            "subscriptions": subscriptions
            if subscriptions is not None
            else [
                {"agent_id": "agent-a", "endpoint": "ep-a", "from_version": 1},
                {"agent_id": "agent-b", "endpoint": "ep-b", "from_version": 1},
            ],
            "snapshots": snapshots or [],
            "offline_windows": offline or [],
        }
    )


class EngineTests(unittest.TestCase):
    def test_ordered_views_and_unsubscribed_no_version_bump(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 4, "endpoint": "ep-a", "ready": False, "arrival_seq": 8},
                {"version": 2, "endpoint": "ep-a", "ready": True, "arrival_seq": 6},
                {"version": 3, "endpoint": "ep-b", "ready": False, "arrival_seq": 7},
                {"version": 1, "endpoint": "ep-b", "ready": True, "arrival_seq": 5},
            ]
        )
        kernel = EndpointKernel(bundle)
        result = kernel.ingest_bundle()
        self.assertTrue(result["ok"], result)
        self.assertEqual(kernel.state.global_version, 4)
        self.assertEqual(kernel.state.views["agent-a"].version, 4)
        self.assertEqual(kernel.state.views["agent-a"].endpoints, {"ep-a": False})
        self.assertEqual(kernel.state.views["agent-b"].version, 3)
        self.assertEqual(kernel.state.views["agent-b"].endpoints, {"ep-b": False})

    def test_subscription_activation_imports_current_state(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
                {"version": 2, "endpoint": "ep-b", "ready": False, "arrival_seq": 2},
                {"version": 3, "endpoint": "ep-b", "ready": True, "arrival_seq": 3},
                {"version": 4, "endpoint": "ep-b", "ready": False, "arrival_seq": 4},
            ],
            subscriptions=[
                {"agent_id": "agent-a", "endpoint": "ep-a", "from_version": 1},
                {
                    "agent_id": "agent-a",
                    "endpoint": "ep-b",
                    "from_version": 3,
                },
                {"agent_id": "agent-b", "endpoint": "ep-a", "from_version": 1},
            ],
        )
        kernel = EndpointKernel(bundle)
        kernel.ingest_bundle()
        self.assertEqual(
            kernel.state.views["agent-a"].endpoints,
            {"ep-a": True, "ep-b": False},
        )
        self.assertEqual(kernel.state.views["agent-a"].version, 4)

    def test_delay_uses_subscription_and_offline_window(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 3},
                {"version": 2, "endpoint": "ep-b", "ready": True, "arrival_seq": 4},
                {"version": 3, "endpoint": "ep-a", "ready": False, "arrival_seq": 5},
            ],
            offline=[{"agent_id": "agent-a", "from_clock": 4, "to_clock": 8}],
        )
        kernel = EndpointKernel(bundle, delay_limit=4)
        kernel.ingest_bundle()
        visibility = kernel.visibility_report()
        self.assertEqual(visibility["agents"]["agent-a"]["count"], 2)
        self.assertEqual(visibility["agents"]["agent-a"]["min"], 2)
        self.assertEqual(visibility["agents"]["agent-a"]["max"], 5)
        self.assertEqual(visibility["agents"]["agent-b"]["count"], 1)
        self.assertEqual(visibility["over_limit_agents"], ["agent-a"])

    def test_gap_rejects_batch_atomically(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
                {"version": 2, "endpoint": "ep-b", "ready": True, "arrival_seq": 2},
            ]
        )
        kernel = EndpointKernel(bundle)
        kernel.ingest_bundle()
        before = {
            agent: (view.version, dict(view.endpoints))
            for agent, view in kernel.state.views.items()
        }
        result = kernel.apply_batch(
            [{"version": 4, "endpoint": "ep-a", "ready": False, "arrival_seq": 4}]
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "E_GAP")
        self.assertEqual(result["details"]["holes"][0]["missing_versions"], [3])
        after = {
            agent: (view.version, dict(view.endpoints))
            for agent, view in kernel.state.views.items()
        }
        self.assertEqual(before, after)
        self.assertEqual(kernel.state.commit_seq, 1)

        result = kernel.apply_batch(
            [
                {"version": 3, "endpoint": "ep-b", "ready": False, "arrival_seq": 3},
                {"version": 4, "endpoint": "ep-a", "ready": False, "arrival_seq": 4},
            ]
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(kernel.state.global_version, 4)

    def test_unknown_agent_rejects_batch_atomically(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1}
            ]
        )
        kernel = EndpointKernel(bundle)
        kernel.ingest_bundle()
        seq = kernel.state.commit_seq
        result = kernel.apply_batch(
            [{"version": 2, "endpoint": "ep-a", "ready": False, "arrival_seq": 2}],
            agent_ids=["ghost-agent"],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "E_UNKNOWN_AGENT")
        self.assertEqual(kernel.state.commit_seq, seq)
        self.assertEqual(kernel.state.global_version, 1)

    def test_duplicate_is_warning_and_is_not_reapplied(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
                {"version": 2, "endpoint": "ep-b", "ready": True, "arrival_seq": 2},
            ]
        )
        kernel = EndpointKernel(bundle)
        kernel.ingest_bundle()
        result = kernel.apply_batch(
            [
                {"version": 1, "endpoint": "ep-a", "ready": False, "arrival_seq": 9},
                {"version": 3, "endpoint": "ep-a", "ready": False, "arrival_seq": 10},
            ]
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(
            any(item["code"] == "DUPLICATE_VERSION" for item in result["warnings"])
        )
        self.assertEqual(result["applied_versions"], [3])
        self.assertEqual(kernel.state.views["agent-a"].endpoints, {"ep-a": False})
        self.assertEqual(kernel.state.commit_seq, 2)

    def test_difference_report_has_agent_versions_and_severity(self) -> None:
        bundle = _bundle(
            events=[
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
                {"version": 2, "endpoint": "ep-b", "ready": True, "arrival_seq": 2},
            ],
            agents=["agent-a", "agent-b", "agent-c"],
            subscriptions=[
                {"agent_id": "agent-a", "endpoint": "ep-a", "from_version": 1},
                {"agent_id": "agent-b", "endpoint": "ep-b", "from_version": 1},
                {"agent_id": "agent-c", "endpoint": "ep-a", "from_version": 1},
            ],
        )
        kernel = EndpointKernel(bundle)
        kernel.ingest_bundle()

        kernel.state.views["agent-a"].endpoints.pop("ep-a")
        kernel.state.views["agent-b"].endpoints["ep-b"] = False
        kernel.state.views["agent-c"].endpoints["ep-extra"] = True
        report = kernel.differences_report()
        kinds = {(item["agent_id"], item["kind"]) for item in report["differences"]}
        self.assertIn(("agent-a", "missing_endpoint"), kinds)
        self.assertIn(("agent-b", "readiness_mismatch"), kinds)
        self.assertIn(("agent-c", "extra_endpoint"), kinds)
        self.assertEqual(report["alerts"][0]["severity"], "CRITICAL")
        for item in report["differences"]:
            self.assertIn("agent_id", item)
            self.assertIn("view_version", item)


class SnapshotTests(unittest.TestCase):
    def _snapshot_bundle(self, snapshot_endpoints: dict | None = None) -> object:
        events = [
            {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
            {"version": 2, "endpoint": "ep-b", "ready": True, "arrival_seq": 2},
            {"version": 3, "endpoint": "ep-a", "ready": False, "arrival_seq": 3},
            {"version": 4, "endpoint": "ep-b", "ready": False, "arrival_seq": 4},
            {"version": 5, "endpoint": "ep-a", "ready": True, "arrival_seq": 5},
            {"version": 6, "endpoint": "ep-b", "ready": True, "arrival_seq": 6},
            {"version": 7, "endpoint": "ep-a", "ready": False, "arrival_seq": 7},
            {"version": 8, "endpoint": "ep-b", "ready": False, "arrival_seq": 8},
            {"version": 9, "endpoint": "ep-a", "ready": True, "arrival_seq": 9},
            {"version": 10, "endpoint": "ep-b", "ready": False, "arrival_seq": 10},
        ]
        return _bundle(
            events=events,
            agents=["agent-a"],
            subscriptions=[
                {"agent_id": "agent-a", "endpoint": "ep-a", "from_version": 1}
            ],
            snapshots=[
                {
                    "agent_id": "agent-a",
                    "version": 5,
                    "created_clock": 6,
                    "endpoints": snapshot_endpoints or {"ep-a": True},
                }
            ],
        )

    def test_lag_triggered_snapshot_matches_direct_replay(self) -> None:
        bundle = self._snapshot_bundle()
        kernel = EndpointKernel(bundle, lag_threshold=0)
        result = kernel.ingest_bundle()
        self.assertTrue(result["ok"], result)
        self.assertGreaterEqual(len(kernel.state.sync_records), 1)
        self.assertTrue(
            all(
                item["reason"] == "LAG_EXCEEDED"
                for item in kernel.state.sync_records
            )
        )
        self.assertTrue(kernel.snapshot_report()["all_consistent"])
        self.assertEqual(
            kernel.state.views["agent-a"].endpoints,
            {"ep-a": True},
        )
        reference = replay_agent_view(
            kernel.state.event_history,
            kernel.state.subscriptions,
            kernel.state.initial_endpoints,
            "agent-a",
            kernel.state.global_version,
        )
        self.assertEqual(
            kernel.state.views["agent-a"].endpoints,
            dict(reference.endpoints),
        )
        record = kernel.state.sync_records[0]
        for field in (
            "reason",
            "before_version",
            "after_version",
            "snapshot_version",
            "consistent_with_direct_replay",
        ):
            self.assertIn(field, record)

    def test_bad_snapshot_metadata_falls_back_to_direct_replay(self) -> None:
        bundle = self._snapshot_bundle({"ep-a": False})
        kernel = EndpointKernel(bundle)
        kernel.apply_batch(
            [
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
                {"version": 2, "endpoint": "ep-b", "ready": True, "arrival_seq": 2},
                {"version": 3, "endpoint": "ep-a", "ready": False, "arrival_seq": 3},
                {"version": 4, "endpoint": "ep-b", "ready": False, "arrival_seq": 4},
                {"version": 5, "endpoint": "ep-a", "ready": True, "arrival_seq": 5},
            ]
        )
        result = kernel.sync_agent("agent-a")
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["sync"]["fallback_used"])
        self.assertTrue(result["sync"]["consistent_with_direct_replay"])
        self.assertEqual(
            kernel.state.views["agent-a"].endpoints,
            {"ep-a": True},
        )
        self.assertTrue(kernel.snapshot_report()["all_consistent"])


if __name__ == "__main__":
    unittest.main()
