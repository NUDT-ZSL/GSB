from __future__ import annotations

import copy
import unittest

from railway_sre import db
from railway_sre.config import AppConfig, load_config, validate_environment, validate_structure
from railway_sre.samples import generate_sample_stream
from railway_sre.stress import evaluate_request, make_stress_id, verify_stress_id


class StressIdentifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config()
        cls.stress_config = cls.config.app["stress"]

    def _generated_headers(self) -> dict[str, str]:
        return {
            "X-Load-Test": "1",
            "X-Stress-Batch": "UNIT-BATCH-1",
            "X-Stress-Seq": "17",
            "X-Business-Request-Id": "BIZ-UNIT-17",
        }

    def test_identifier_is_deterministic_and_verifiable(self) -> None:
        first = make_stress_id(
            self.stress_config["secret"],
            self.stress_config["id_prefix"],
            "UNIT-BATCH-1",
            17,
            "BIZ-UNIT-17",
        )
        second = make_stress_id(
            self.stress_config["secret"],
            self.stress_config["id_prefix"],
            "UNIT-BATCH-1",
            17,
            "BIZ-UNIT-17",
        )
        self.assertEqual(first, second)
        valid, reason, batch_id, request_seq = verify_stress_id(
            first,
            self.stress_config["secret"],
            self.stress_config["id_prefix"],
            "UNIT-BATCH-1",
            17,
            "BIZ-UNIT-17",
        )
        self.assertTrue(valid)
        self.assertIsNone(reason)
        self.assertEqual(batch_id, "UNIT-BATCH-1")
        self.assertEqual(request_seq, 17)

    def test_tampered_identifier_fails_signature(self) -> None:
        original = make_stress_id(
            self.stress_config["secret"], "ST1", "UNIT-BATCH-1", 17, "BIZ-UNIT-17"
        )
        tampered = original[:-1] + ("0" if original[-1] != "0" else "1")
        valid, reason, _, _ = verify_stress_id(
            tampered,
            self.stress_config["secret"],
            "ST1",
            "UNIT-BATCH-1",
            17,
            "BIZ-UNIT-17",
        )
        self.assertFalse(valid)
        self.assertEqual(reason, "stress_signature_mismatch")

    def test_replayed_load_intent_generates_same_identifier(self) -> None:
        first = evaluate_request(self.config.app, self._generated_headers(), {})
        second = evaluate_request(self.config.app, self._generated_headers(), {})
        self.assertTrue(first.is_stress)
        self.assertEqual(first.stress_id, second.stress_id)
        self.assertIn("UNIT-BATCH-1", first.stress_id or "")
        self.assertIn("000017", first.stress_id or "")

    def test_expected_but_missing_identifier_is_pending_production(self) -> None:
        headers = self._generated_headers()
        headers.pop("X-Load-Test")
        headers["X-Stress-Expected"] = "1"
        decision = evaluate_request(self.config.app, headers, {})
        self.assertFalse(decision.is_stress)
        self.assertTrue(decision.pending_review)
        self.assertEqual(decision.pending_reason, "missing_stress_id")

    def test_malformed_supplied_identifier_is_pending_production(self) -> None:
        headers = self._generated_headers()
        headers["X-Stress-Id"] = "ST1-UNIT-BATCH-1-000017-NOT_A_HASH"
        decision = evaluate_request(self.config.app, headers, {})
        self.assertFalse(decision.is_stress)
        self.assertTrue(decision.pending_review)
        self.assertEqual(decision.pending_reason, "malformed_stress_id")


class SampleStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config()

    def test_fixed_seed_is_reproducible(self) -> None:
        first = generate_sample_stream(self.config.app, count=30, seed=99)
        second = generate_sample_stream(self.config.app, count=30, seed=99)
        self.assertEqual(first, second)
        self.assertEqual(first["stress_requests"], 26)
        self.assertGreater(first["production_requests"], 0)
        self.assertEqual(first["malformed_requests"], 0)

    def test_injection_is_opt_in(self) -> None:
        clean = generate_sample_stream(self.config.app, count=12)
        fault = generate_sample_stream(self.config.app, count=12, inject_fault=True)
        malformed = generate_sample_stream(
            self.config.app, count=12, inject_malformed=True
        )
        self.assertFalse(any("_faults" in item["body"] for item in clean["requests"]))
        self.assertTrue(any("_faults" in item["body"] for item in fault["requests"]))
        self.assertGreater(malformed["malformed_requests"], 0)


class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config()
        errors = validate_environment(cls.config)
        if errors:
            raise unittest.SkipTest("数据库尚未初始化: " + "; ".join(errors))

    def _context(self, is_stress: bool) -> dict:
        return db.route_context(
            "maintenance",
            "write",
            is_stress=is_stress,
            stress_id="ST1-B-1-000001-0123456789ABCDEF0123" if is_stress else None,
            id_valid=is_stress,
            stress_expected=is_stress,
            batch_id="B-1",
            request_seq=1,
            business_request_id="BIZ-1",
        )

    def test_stress_routes_to_shadow_and_production_to_production(self) -> None:
        stress = db.choose_route(
            self.config, "maintenance", "write", self._context(True)
        )
        production = db.choose_route(
            self.config, "maintenance", "write", self._context(False)
        )
        self.assertEqual(stress.role, "shadow")
        self.assertEqual(production.role, "production")
        self.assertNotEqual(stress.path, production.path)


class ConfigValidationTests(unittest.TestCase):
    def test_unknown_match_field_is_rejected(self) -> None:
        config = load_config()
        routing = copy.deepcopy(config.routing)
        routing["rules"][0]["match"]["all"][0]["field"] = "request.unsupported_field"
        candidate = AppConfig(config.root, config.app, config.topology, routing)
        errors = validate_structure(candidate)
        self.assertTrue(any("不是可匹配字段" in item for item in errors), errors)

    def test_missing_rule_target_table_is_rejected(self) -> None:
        config = load_config()
        routing = copy.deepcopy(config.routing)
        routing["rules"][0]["target"]["table"] = "table_that_does_not_exist"
        candidate = AppConfig(config.root, config.app, config.topology, routing)
        errors = validate_environment(candidate)
        self.assertTrue(any("目标表" in item and "不存在" in item for item in errors), errors)


if __name__ == "__main__":
    unittest.main()
