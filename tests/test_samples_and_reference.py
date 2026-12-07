import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from gateway_router.engine import GatewayRouter
from gateway_router.reference import compare_with_reference, reference_adjudicate
from gateway_router.samples import (
    SAMPLE_BACKEND_DISABLED,
    SAMPLE_CERT_BOUNDARY_END,
    SAMPLE_CERT_BOUNDARY_START,
    SAMPLE_CERT_EXPIRED,
    SAMPLE_MALFORMED_EXTENSION_HEADER,
    SAMPLE_MALFORMED_EXTENSION_LENGTH,
    SAMPLE_MAPPING_MISSING,
    SAMPLE_NO_SNI,
    SAMPLE_VALID,
    build_sample_bundle,
    write_sample_files,
)


class SampleAndReferenceTests(unittest.TestCase):
    def test_same_seed_and_parameters_reproduce_every_byte(self):
        first = build_sample_bundle(seed=12345, base_time=2000.0)
        second = build_sample_bundle(seed=12345, base_time=2000.0)
        self.assertEqual(first.to_dict(), second.to_dict())
        for left, right in zip(first.scenario.events, second.scenario.events):
            self.assertEqual(left.client_hello_hex, right.client_hello_hex)

    def test_sample_coverage_contains_all_required_branches(self):
        bundle = build_sample_bundle()
        kind_values = set(bundle.event_kinds.values())
        required = {
            SAMPLE_VALID,
            SAMPLE_MALFORMED_EXTENSION_HEADER,
            SAMPLE_MALFORMED_EXTENSION_LENGTH,
            SAMPLE_NO_SNI,
            SAMPLE_CERT_BOUNDARY_START,
            SAMPLE_CERT_BOUNDARY_END,
            SAMPLE_CERT_EXPIRED,
            SAMPLE_MAPPING_MISSING,
            SAMPLE_BACKEND_DISABLED,
        }
        self.assertEqual(kind_values & required, required)

    def test_fixture_writer_is_deterministic_and_json_readable(self):
        bundle = build_sample_bundle()
        with tempfile.TemporaryDirectory() as first_dir:
            with tempfile.TemporaryDirectory() as second_dir:
                first = write_sample_files(bundle, first_dir)
                second = write_sample_files(
                    build_sample_bundle(), second_dir
                )
                for key in first:
                    self.assertEqual(
                        Path(first[key]).read_text(encoding="utf-8"),
                        Path(second[key]).read_text(encoding="utf-8"),
                    )
                    json.loads(Path(first[key]).read_text(encoding="utf-8"))

    def test_independent_reference_matches_initial_and_updated_router(self):
        bundle = build_sample_bundle()
        scenario = bundle.scenario
        router = GatewayRouter(
            scenario.events,
            scenario.mappings,
            scenario.backend_states,
            scenario.mapping_version,
        )
        comparison = compare_with_reference(router)
        self.assertTrue(comparison.equal)
        self.assertIsNone(comparison.first_difference)
        self.assertEqual(comparison.connection_count, 10)

        router.set_backend_enabled("collector-sanitizer", True)
        comparison = compare_with_reference(router)
        self.assertTrue(comparison.equal)

    def test_first_reference_difference_names_connection_and_field(self):
        bundle = build_sample_bundle()
        scenario = bundle.scenario
        router = GatewayRouter(
            scenario.events,
            scenario.mappings,
            scenario.backend_states,
            scenario.mapping_version,
        )

        reference = reference_adjudicate(
            router.events, router.mappings, router.backend_states
        )

        class TamperedRouter:
            events = router.events
            mappings = router.mappings
            backend_states = router.backend_states
            decisions = dict(router.decisions)
            decisions[7001] = replace(
                decisions[7001], status="REJECTED"
            )

        comparison = compare_with_reference(TamperedRouter())
        self.assertFalse(comparison.equal)
        self.assertEqual(comparison.first_difference.connection_id, 7001)
        self.assertEqual(comparison.first_difference.field, "status")
        self.assertNotEqual(reference[7001].status, "REJECTED")


if __name__ == "__main__":
    unittest.main()
