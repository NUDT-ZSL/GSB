import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from jewelsim.domain import (
    adjudicate_setting,
    apply_instruction_operations,
    compare_results,
    compute_valuation,
    negotiate,
    tier_for_reputation,
)
from jewelsim.samplegen import default_settings, default_tiers, generate_sample, write_sample_files
from jewelsim.server import run_server
from jewelsim.simulator import (
    compare_incremental_and_full,
    simulate,
    synthetic_scale_sample,
)
from jewelsim.store import Store
from jewelsim.util import payload_hash


def small_payload(seed=7, circles=3, orders=3):
    return generate_sample(seed, gem_count=4, circle_count=circles, order_count=orders)


class DomainTests(unittest.TestCase):
    def test_setting_repair_and_factor_sum(self):
        gem = {
            "gem_id": "G-X",
            "cut_faces": 40,
            "facet_angle_deg": 45.0,
            "clarity": "VS1",
            "color": "G",
            "carat": 1.0,
        }
        setting = default_settings()[0]
        adjudication = adjudicate_setting(gem, setting, repair_requested=False)
        self.assertFalse(adjudication["success"])
        self.assertEqual(adjudication["defects"][0]["code"], "ANGLE_TOLERANCE_EXCEEDED")
        self.assertAlmostEqual(adjudication["fit"]["raw_deviation_deg"], 3.0)

        repaired = adjudicate_setting(gem, setting, repair_requested=True)
        self.assertTrue(repaired["success"])
        self.assertTrue(repaired["correction"]["success"])
        self.assertEqual(repaired["fit"]["effective_deviation_deg"], 0.0)
        self.assertEqual(repaired["resolved_defects"][0]["code"], "ANGLE_TOLERANCE_EXCEEDED")

        pre = compute_valuation(
            gem,
            setting,
            adjudication["fit"]["raw_deviation_deg"],
            adjudication["defects_before_repair"],
            adjudication["raw_success"],
        )
        post = compute_valuation(
            gem,
            setting,
            repaired["fit"]["effective_deviation_deg"],
            repaired["defects"],
            repaired["success"],
            correction_cost_cents=setting["correction_penalty_cents"],
        )
        expected_factor_cents = {
            "facet_light": 8020,
            "clarity": 6300,
            "color": 5250,
            "carat": 38000,
            "craft": 13100,
        }
        self.assertEqual(
            {item["key"]: item["cents"] for item in post["factors"]},
            expected_factor_cents,
        )
        self.assertEqual(post["total_cents"], 70670)
        for valuation in (pre, post):
            self.assertEqual(
                sum(item["cents"] for item in valuation["factors"]),
                valuation["total_cents"],
            )
            self.assertTrue(valuation["sum_matches_total"])
        self.assertLess(pre["total_cents"], post["total_cents"])

    def test_tier_boundaries_are_lower_inclusive(self):
        tiers = default_tiers()
        cases = [
            (0.0, "cold"),
            (24.999999, "cold"),
            (25.0, "cautious"),
            (49.999999, "cautious"),
            (50.0, "trusted"),
            (74.999999, "trusted"),
            (75.0, "patron"),
            (100.0, "patron"),
        ]
        for reputation, expected in cases:
            self.assertEqual(
                tier_for_reputation(reputation, tiers)["tier_id"], expected
            )

    def test_negotiation_exact_boundaries(self):
        tier = tier_for_reputation(60.0, default_tiers())
        value = 100000
        exact_cap = negotiate(
            value,
            60.0,
            tier,
            [{"seq": 1, "action": "offer", "amount_cents": 90000}],
        )
        self.assertEqual(exact_cap["final_outcome"], "deal")
        self.assertEqual(exact_cap["commands"][0]["reason"], "AT_OR_BELOW_CAP")
        self.assertTrue(
            exact_cap["commands"][0]["basis"]["boundary_checks"][
                "amount_equals_cap_is_deal"
            ]
        )

        one_cent_over = negotiate(
            value,
            60.0,
            tier,
            [
                {"seq": 1, "action": "offer", "amount_cents": 90001},
                {"seq": 2, "action": "accept"},
            ],
        )
        self.assertEqual(one_cent_over["commands"][0]["outcome"], "concession")
        self.assertEqual(one_cent_over["final_outcome"], "deal")
        self.assertEqual(one_cent_over["deal_price_cents"], 90000)

        exact_floor = negotiate(
            value,
            60.0,
            tier,
            [{"seq": 1, "action": "offer", "amount_cents": 72000}],
        )
        self.assertEqual(exact_floor["final_outcome"], "deal")
        self.assertTrue(
            exact_floor["commands"][0]["basis"]["boundary_checks"][
                "amount_equals_floor_is_deal"
            ]
        )

        below_floor = negotiate(
            value,
            60.0,
            tier,
            [{"seq": 1, "action": "offer", "amount_cents": 71999}],
        )
        self.assertEqual(below_floor["final_outcome"], "break")
        self.assertEqual(below_floor["commands"][0]["reason"], "BELOW_SELLER_FLOOR")

    def test_compare_reports_first_difference_path(self):
        left = {"orders": [{"valuation": {"total_cents": 10}}]}
        right = {"orders": [{"valuation": {"total_cents": 11}}]}
        difference = compare_results(left, right)
        self.assertEqual(difference["path"], "orders[0].valuation.total_cents")

    def test_validation_error_codes(self):
        payload = small_payload()
        with self.assertRaises(Exception) as duplicate:
            apply_instruction_operations(
                payload,
                [
                    {
                        "op": "add_order",
                        "order": {
                            "order_id": "ORD-0001",
                            "sequence": 99,
                            "customer_circle_id": "C-00",
                            "gem_id": "G-001",
                            "setting_id": "SET-PRONG",
                            "repair": False,
                            "negotiation": [],
                        },
                    }
                ],
            )
        self.assertEqual(duplicate.exception.code, "E_DUPLICATE_ORDER")

        with self.assertRaises(Exception) as unknown_circle:
            apply_instruction_operations(
                payload,
                [
                    {
                        "op": "add_order",
                        "order": {
                            "order_id": "ORD-NEW",
                            "sequence": 99,
                            "customer_circle_id": "C-MISSING",
                            "gem_id": "G-001",
                            "setting_id": "SET-PRONG",
                            "repair": False,
                            "negotiation": [],
                        },
                    }
                ],
            )
        self.assertEqual(unknown_circle.exception.code, "E_UNKNOWN_CIRCLE")

        with self.assertRaises(Exception) as negative_carat:
            apply_instruction_operations(
                payload,
                [{"op": "update_gem", "gem_id": "G-001", "changes": {"carat": -0.1}}],
            )
        self.assertEqual(negative_carat.exception.code, "E_NEGATIVE_CARAT")


class SimulationTests(unittest.TestCase):
    def test_sample_is_deterministic_and_files_are_written(self):
        first = generate_sample(123, gem_count=9, circle_count=6, order_count=10)
        second = generate_sample(123, gem_count=9, circle_count=6, order_count=10)
        self.assertEqual(payload_hash(first), payload_hash(second))
        self.assertEqual(len(first["gems"]), 9)
        self.assertEqual(len(first["circles"]), 6)
        self.assertEqual(len(first["orders"]), 10)
        with tempfile.TemporaryDirectory() as directory:
            files = write_sample_files(first, directory)
            for path in files.values():
                self.assertTrue(os.path.exists(path))
            with open(files["sample"], "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            self.assertEqual(payload_hash(loaded), payload_hash(first))

    def test_all_valuations_sum_and_repair_deltas_exist(self):
        result = simulate(generate_sample(42), snapshot_id="base")
        self.assertEqual(result["status"], "ok")
        self.assertGreater(result["summary"]["order_count"], 0)
        for order in result["orders"]:
            for key in ("valuation", "valuation_pre_repair"):
                valuation = order[key]
                self.assertEqual(
                    sum(item["cents"] for item in valuation["factors"]),
                    valuation["total_cents"],
                )
                self.assertTrue(valuation["sum_matches_total"])
            effect = order["repair_effect"]
            self.assertEqual(len(effect["factors"]), 5)
            self.assertEqual(
                effect["delta_total_cents"],
                effect["post_repair_total_cents"] - effect["pre_repair_total_cents"],
            )
            for factor in effect["factors"]:
                self.assertEqual(
                    factor["delta_cents"],
                    factor["post_cents"] - factor["pre_cents"],
                )
            self.assertEqual(
                sum(factor["delta_cents"] for factor in effect["factors"]),
                effect["delta_total_cents"],
            )
            for interpretation in order["interpretations"]:
                self.assertEqual(
                    sum(item["cents"] for item in interpretation["factors"]),
                    interpretation["total_cents"],
                )
                self.assertTrue(interpretation["sum_matches_total"])

    def test_decay_zero_and_explicit_nonconvergence(self):
        payload = small_payload(circles=3, orders=1)
        payload["simulation"]["decay"] = 0.0
        zero = simulate(payload)
        propagation = zero["orders"][0]["delivery"]["reputation_propagation"]
        self.assertTrue(propagation["converged"])
        self.assertEqual(propagation["round_count"], 1)

        unstable = generate_sample(9, gem_count=3, circle_count=3, order_count=1)
        for edge in unstable["edges"]:
            edge["weight"] = 1.0
        for circle in unstable["circles"]:
            circle["initial_trust"] = 0.95
        unstable["simulation"].update(
            {"decay": 1.0, "max_rounds": 2, "tolerance": 1e-15, "trust_learning_rate": 0.0}
        )
        errored = simulate(unstable)
        self.assertEqual(errored["status"], "error")
        self.assertEqual(errored["errors"][0]["code"], "E_PROPAGATION_NOT_CONVERGED")
        self.assertFalse(
            errored["orders"][0]["delivery"]["reputation_propagation"]["converged"]
        )

    def test_edge_weight_boundaries(self):
        for weight in (0.0, 1.0):
            payload = synthetic_scale_sample(
                31, circle_count=4, orders_per_circle=1
            )
            payload["simulation"].update({"decay": 1.0, "max_rounds": 128})
            for edge in payload["edges"]:
                edge["weight"] = weight
            result = simulate(payload)
            self.assertEqual(result["status"], "ok")
            for order in result["orders"]:
                propagation = order["delivery"]["reputation_propagation"]
                self.assertTrue(propagation["converged"])
                self.assertLessEqual(
                    propagation["rounds"][-1]["next_residual"],
                    result["config"]["tolerance"],
                )

    def test_incremental_matches_full_and_reuses_prefix(self):
        payload = generate_sample(42)
        base = simulate(payload, snapshot_id="base")
        modified = apply_instruction_operations(
            payload,
            [
                {
                    "op": "update_order",
                    "order_id": "ORD-0003",
                    "changes": {"repair": True},
                }
            ],
        )
        comparison = compare_incremental_and_full(
            modified, payload, base, snapshot_id="snap-test"
        )
        self.assertTrue(comparison["consistency"]["identical"])
        self.assertIsNone(comparison["consistency"]["first_difference"])
        self.assertGreater(
            comparison["incremental_recompute"]["reused_order_count"], 0
        )
        self.assertLess(
            comparison["incremental_recompute"]["computed_order_count"],
            comparison["full_recompute"]["computed_order_count"],
        )

    def test_incremental_add_order_respects_normalization_denominator(self):
        payload = generate_sample(42)
        base = simulate(payload, snapshot_id="base")
        modified = apply_instruction_operations(
            payload,
            [
                {
                    "op": "add_order",
                    "order": {
                        "order_id": "ORD-NEW",
                        "work_id": "WORK-NEW",
                        "sequence": 9,
                        "customer_circle_id": "C-03",
                        "gem_id": "G-001",
                        "setting_id": "SET-BEZEL",
                        "repair": True,
                        "negotiation": [
                            {
                                "seq": 1,
                                "action": "offer",
                                "amount_cents": 50000,
                            }
                        ],
                    },
                }
            ],
        )
        comparison = compare_incremental_and_full(
            modified, payload, base, snapshot_id="snap-add"
        )
        self.assertTrue(comparison["consistency"]["identical"])
        self.assertIn(
            "ORD-0004",
            comparison["incremental_recompute"]["recomputed_order_ids"],
        )

    def test_snapshot_restart_reproduces_state(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "simulation.db")
            payload = generate_sample(44)
            store = Store(db_path)
            store.create_base_snapshot(payload)
            base = simulate(payload, snapshot_id="base")
            store.save_run("base", base, mode="full")
            modified = apply_instruction_operations(
                payload,
                [
                    {
                        "op": "update_order",
                        "order_id": "ORD-0002",
                        "changes": {"repair": True},
                    }
                ],
            )
            child = store.create_snapshot(modified, "base", label="repair edit")
            comparison = compare_incremental_and_full(
                modified, payload, base, snapshot_id=child["snapshot_id"]
            )
            store.save_run(child["snapshot_id"], comparison["full"], mode="full")
            original_hash = payload_hash(comparison["full"])

            restarted = Store(db_path)
            loaded = restarted.get_snapshot(child["snapshot_id"])
            rerun = simulate(loaded["payload"], snapshot_id=child["snapshot_id"])
            rerun.pop("recompute", None)
            expected = json.loads(json.dumps(comparison["full"]))
            expected.pop("recompute", None)
            self.assertEqual(payload_hash(rerun), payload_hash(expected))
            self.assertEqual(
                restarted.get_latest_run(child["snapshot_id"], "full")["result_hash"],
                original_hash,
            )

    def test_scale_growth_remains_bounded(self):
        comparable = []
        for circle_count in (5, 8):
            payload = synthetic_scale_sample(
                88, circle_count=circle_count, orders_per_circle=2
            )
            result = simulate(payload)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(len(result["final_circle_state"]), circle_count)
            for state in result["final_circle_state"].values():
                self.assertGreaterEqual(state["final_reputation"], 0.0)
                self.assertLessEqual(state["final_reputation"], 100.0)
                self.assertGreaterEqual(state["final_trust"], 0.05)
                self.assertLessEqual(state["final_trust"], 0.95)
            for order in result["orders"]:
                self.assertTrue(
                    order["delivery"]["reputation_propagation"]["converged"]
                )
            c00_order_ids = {
                order["order_id"]
                for order in payload["orders"]
                if order["customer_circle_id"] == "C-00"
            }
            comparable.append(
                [
                    {
                        "order_id": item["order_id"],
                        "round": item["round"],
                        "delta": item["delta"],
                        "reputation": item["reputation"],
                        "trust": item["trust"],
                    }
                    for item in result["final_circle_state"]["C-00"]["history"]
                    if item["order_id"] in c00_order_ids
                    and abs(item["delta"]) > 1e-15
                ]
            )
        self.assertEqual(comparable[0], comparable[1])


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.temp.name, "http.db")
        cls.payload = generate_sample(55, gem_count=5, circle_count=4, order_count=5)
        cls.store = Store(cls.db_path)
        cls.store.create_base_snapshot(cls.payload)
        cls.httpd = run_server(cls.db_path, host="127.0.0.1", port=0)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)
        cls.temp.cleanup()

    def request(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_health_and_error_codes(self):
        status, health = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])

        duplicate_body = {
            "snapshot_id": "base",
            "operations": [
                {
                    "op": "add_order",
                    "order": {
                        "order_id": "ORD-0001",
                        "sequence": 99,
                        "customer_circle_id": "C-00",
                        "gem_id": "G-001",
                        "setting_id": "SET-PRONG",
                        "repair": False,
                        "negotiation": [],
                    },
                }
            ],
        }
        status, payload = self.request("POST", "/api/instructions", duplicate_body)
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "E_DUPLICATE_ORDER")

        unknown_circle_body = json.loads(json.dumps(duplicate_body))
        unknown_circle_body["operations"][0]["order"]["order_id"] = "ORD-NEW"
        unknown_circle_body["operations"][0]["order"]["customer_circle_id"] = "C-404"
        status, payload = self.request("POST", "/api/instructions", unknown_circle_body)
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "E_UNKNOWN_CIRCLE")

        negative_body = {
            "snapshot_id": "base",
            "operations": [
                {"op": "update_gem", "gem_id": "G-001", "changes": {"carat": -2}}
            ],
        }
        status, payload = self.request("POST", "/api/instructions", negative_body)
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "E_NEGATIVE_CARAT")

    def test_instruction_recompute_and_diagnostics(self):
        body = {
            "snapshot_id": "base",
            "operations": [
                {
                    "op": "update_order",
                    "order_id": "ORD-0002",
                    "changes": {"repair": True},
                }
            ],
        }
        status, submitted = self.request("POST", "/api/instructions", body)
        self.assertEqual(status, 200)
        self.assertTrue(submitted["ok"])
        snapshot_id = submitted["snapshot"]["snapshot_id"]

        status, recompute = self.request(
            "POST", "/api/recompute", {"snapshot_id": snapshot_id, "mode": "compare"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(recompute["ok"])
        self.assertTrue(recompute["consistency"]["identical"])

        status, diagnostics = self.request(
            "GET", f"/api/diagnostics?snapshot_id={snapshot_id}&order_id=ORD-0002"
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(diagnostics["orders"]), 1)
        order = diagnostics["orders"][0]
        self.assertIn("valuation", order)
        self.assertIn("repair_effect", order)
        self.assertIn("path_contributions", order["delivery"])
        self.assertTrue(order["delivery"]["converged"])

        status, unknown = self.request(
            "GET", f"/api/diagnostics?snapshot_id={snapshot_id}&circle_id=C-404"
        )
        self.assertEqual(status, 400)
        self.assertEqual(unknown["error"]["code"], "E_UNKNOWN_CIRCLE")


if __name__ == "__main__":
    unittest.main()
