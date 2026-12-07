import unittest

from gateway_router.engine import GatewayRouter
from gateway_router.models import (
    ATTR_BACKEND_DISABLED,
    ATTR_CERT_EXPIRED,
    BACKEND_DISABLED,
    CERT_DISABLED,
    MAPPING_MISSING,
    NO_USABLE_CERTIFICATE,
    ROUTE_OK,
    ROUTE_REJECTED,
    Certificate,
    SNIMapping,
)
from gateway_router.samples import build_sample_bundle


class EngineTests(unittest.TestCase):
    def setUp(self):
        bundle = build_sample_bundle()
        self.bundle = bundle
        scenario = bundle.scenario
        self.router = GatewayRouter(
            scenario.events,
            scenario.mappings,
            scenario.backend_states,
            scenario.mapping_version,
        )

    def test_all_sample_branches_match_expected_decisions(self):
        for connection_id, expected in self.bundle.expected_decisions.items():
            decision = self.router.decision_for(connection_id)
            self.assertEqual(decision.status, expected["status"])
            self.assertEqual(
                decision.rejection_code, expected["rejection_code"]
            )

    def test_input_order_is_normalized_by_time_then_connection_id(self):
        order = [
            event.connection_id for event in self.router.events
        ]
        base_ids = [7001, 7003, 7005, 7006, 7007, 7008, 7009, 7010]
        self.assertEqual(order[: len(base_ids)], base_ids)
        self.assertEqual(order[-1], 7004)

    def test_certificate_validity_bounds_are_inclusive(self):
        start = self.router.decision_for(7003)
        end = self.router.decision_for(7004)
        self.assertEqual(start.status, ROUTE_OK)
        self.assertEqual(start.certificate_fingerprint, "cert-boundary-open")
        self.assertEqual(end.status, ROUTE_OK)
        self.assertEqual(end.certificate_fingerprint, "cert-boundary-close")

    def test_mapping_missing_and_certificate_unavailable_are_distinct(self):
        missing = self.router.decision_for(7009)
        expired = self.router.decision_for(7008)
        self.assertEqual(missing.rejection_code, MAPPING_MISSING)
        self.assertEqual(expired.rejection_code, NO_USABLE_CERTIFICATE)
        self.assertEqual(expired.primary_attribution, ATTR_CERT_EXPIRED)

    def test_backend_disabled_is_distinct_and_rejections_use_no_backend_slot(self):
        disabled = self.router.decision_for(7010)
        self.assertEqual(disabled.rejection_code, BACKEND_DISABLED)
        self.assertEqual(disabled.primary_attribution, ATTR_BACKEND_DISABLED)
        usage = self.router.backend_usage()
        self.assertEqual(usage, {
            "collector-boundary": 2,
            "collector-monitor": 2,
        })

    def test_certificate_renewal_recomputes_only_dependent_connections(self):
        base = self.bundle.scenario.events[0].arrival_time
        updated = SNIMapping(
            "expired.monitor.local",
            "collector-expired",
            (
                Certificate(
                    "cert-expired-v0",
                    base - 100.0,
                    base + 300.0,
                    True,
                ),
            ),
        )
        result = self.router.update_mapping(
            updated.sni, updated, mapping_version=2
        )
        self.assertEqual(result.recomputed_connection_ids, (7008,))
        self.assertEqual(result.map_version, 2)
        self.assertEqual(len(result.changes), 1)
        change = result.changes[0]
        self.assertEqual(change.connection_id, 7008)
        self.assertIsNone(change.old_route_target)
        self.assertEqual(change.new_route_target, "collector-expired")
        self.assertEqual(change.source, "certificate_validity")
        self.assertEqual(
            self.router.decision_for(7001).certificate_fingerprint,
            "cert-seedling-v1",
        )
        self.assertEqual(
            self.router.ledger_entry(7001).mapping_version, 1
        )

    def test_enabled_and_mapping_changes_have_explicit_sources(self):
        seedling = self.router.mappings["seedling.monitor.local"]
        disabled = SNIMapping(
            seedling.sni,
            seedling.backend,
            (
                Certificate(
                    "cert-seedling-v1",
                    seedling.certificates[0].valid_from,
                    seedling.certificates[0].valid_until,
                    False,
                ),
            ),
        )
        result = self.router.update_mapping(
            disabled.sni, disabled, mapping_version=2
        )
        self.assertEqual(result.recomputed_connection_ids, (7001, 7002))
        self.assertEqual(
            {change.source for change in result.changes},
            {"certificate_enabled"},
        )
        self.assertIn(
            CERT_DISABLED,
            self.router.decision_for(7001).reason_codes,
        )

        boundary = self.router.mappings["boundary.monitor.local"]
        remapped = SNIMapping(
            boundary.sni,
            "collector-boundary-next",
            boundary.certificates,
        )
        result = self.router.update_mapping(
            remapped.sni, remapped, mapping_version=3
        )
        self.assertEqual(result.recomputed_connection_ids, (7003, 7004))
        self.assertEqual(
            {change.source for change in result.changes},
            {"mapping_entry"},
        )

    def test_backend_stop_and_recovery_use_fresh_rules(self):
        result = self.router.set_backend_enabled(
            "collector-monitor", False
        )
        self.assertEqual(result.recomputed_connection_ids, (7001, 7002))
        self.assertEqual(
            {change.new_rejection_code for change in result.changes},
            {BACKEND_DISABLED},
        )
        self.assertNotIn("collector-monitor", self.router.backend_usage())

        result = self.router.set_backend_enabled("collector-monitor", True)
        self.assertEqual(
            {change.new_status for change in result.changes}, {ROUTE_OK}
        )
        self.assertNotEqual(
            self.router.decision_for(7001).rejection_code, BACKEND_DISABLED
        )

    def test_aggregate_lists_primary_and_secondary_attribution(self):
        scenario = self.bundle.scenario
        # Make one connection both certificate-expired and backend-disabled.
        mapping = SNIMapping(
            "expired.monitor.local",
            "collector-expired",
            (
                Certificate(
                    "cert-expired-v0",
                    900.0,
                    999.0,
                    True,
                ),
            ),
        )
        router = GatewayRouter(
            self.bundle.scenario.events,
            {
                **scenario.mappings,
                mapping.sni: mapping,
            },
            {
                **scenario.backend_states,
                "collector-expired": False,
            },
        )
        decision = router.decision_for(7008)
        self.assertEqual(decision.primary_attribution, ATTR_CERT_EXPIRED)
        self.assertEqual(
            decision.secondary_attributions, (ATTR_BACKEND_DISABLED,)
        )
        bucket = router.aggregate().by_sni["expired.monitor.local"]
        self.assertEqual(
            bucket.rejections_by_category, {ATTR_CERT_EXPIRED: 1}
        )
        self.assertEqual(
            bucket.secondary_attribution_counts, {ATTR_BACKEND_DISABLED: 1}
        )

    def test_ledger_keeps_latest_and_queries_full_history(self):
        base = self.bundle.scenario.events[0].arrival_time
        mapping = SNIMapping(
            "expired.monitor.local",
            "collector-expired",
            (
                Certificate(
                    "cert-expired-v0",
                    base - 100.0,
                    base + 300.0,
                    True,
                ),
            ),
        )
        self.router.update_mapping(
            mapping.sni, mapping, mapping_version=2
        )
        latest = self.router.ledger_entry(7008)
        self.assertEqual(latest.connection_revision, 2)
        self.assertEqual(latest.mapping_version, 2)
        self.assertEqual(latest.status, ROUTE_OK)
        history = self.router.ledger_history(connection_id=7008)
        self.assertEqual(len(history), 2)
        self.assertIn(latest, history)
        by_sni = self.router.ledger_history(sni="expired.monitor.local")
        self.assertEqual(len(by_sni), 2)

    def test_incremental_result_matches_full_recompute(self):
        base = self.bundle.scenario.events[0].arrival_time
        mapping = SNIMapping(
            "expired.monitor.local",
            "collector-expired",
            (
                Certificate(
                    "cert-expired-v0",
                    base - 100.0,
                    base + 300.0,
                    True,
                ),
            ),
        )
        self.router.update_mapping(
            mapping.sni, mapping, mapping_version=2
        )
        self.router.set_backend_enabled("collector-monitor", False)
        self.assertEqual(
            self.router.incremental_consistency_differences(), ()
        )


if __name__ == "__main__":
    unittest.main()
