"""裁决内核测试：TLS 编解码、时序边界、池规则、转投、确定性与独立比对。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from gw_kernel.engine import adjudicate  # noqa: E402
from gw_kernel.generate import generate_inputs  # noqa: E402
from gw_kernel.tls_codec import (  # noqa: E402
    EXT_SERVER_NAME,
    build_client_hello,
    is_valid_domain,
    locate_extensions,
    parse_client_hello_hex,
    patch_u16,
)


def hello(sni: str = "svc.example", **kwargs) -> str:
    return build_client_hello(sni=sni, alpn=("h2", "http/1.1"), **kwargs).hex()


def simple_mapping(backends=("B1",), service="svc.example"):
    return {
        "schema": "test",
        "services": [
            {
                "service": service,
                "backend_id": backends[0],
                "certificates": [
                    {"cert_id": "c1", "issuer_batch": "b1", "fingerprint": "sha256:aaa",
                     "not_before_t": 0, "not_after_t": 10_000_000, "enabled": True}
                ],
            }
        ],
    }


def simple_health(backends=("B1",), outages=None, weights=None):
    return {
        "schema": "test",
        "backends": [
            {"backend_id": bid, "name": bid, "weight": (weights or {}).get(bid, 1)}
            for bid in backends
        ],
        "outages": outages or [],
    }


class TlsCodecTests(unittest.TestCase):
    def test_roundtrip_valid_hello(self):
        raw = build_client_hello(
            sni="ultra.hull.dockyard.local",
            alpn=("h2", "http/1.1"),
            supported_versions=(0x0303, 0x0304),
        )
        result = parse_client_hello_hex(raw.hex())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["sni"], "ultra.hull.dockyard.local")
        self.assertEqual(result["alpn"], ["h2", "http/1.1"])
        self.assertEqual(result["protocol_version"], "TLS 1.3")
        self.assertIsNone(result["error_offset"])

    def test_tls12_only(self):
        result = parse_client_hello_hex(hello(supported_versions=(0x0303,)))
        self.assertTrue(result["ok"])
        self.assertEqual(result["protocol_version"], "TLS 1.2")

    def test_missing_sni(self):
        raw = build_client_hello(sni=None, alpn=("h2",))
        result = parse_client_hello_hex(raw.hex())
        self.assertFalse(result["ok"])
        self.assertEqual(result["failure_code"], "SNI_MISSING")
        self.assertIsInstance(result["error_offset"], int)

    def test_extension_length_mismatch_offset(self):
        raw = build_client_hello(sni="edge.malformed.dockyard.local", alpn=("h2",))
        locations = locate_extensions(raw)
        length_off = locations[EXT_SERVER_NAME]["len_off"]
        mutated = patch_u16(raw, length_off, 0xFFFF)
        result = parse_client_hello_hex(mutated.hex())
        self.assertFalse(result["ok"])
        self.assertEqual(result["failure_code"], "EXTENSION_LENGTH_MISMATCH")
        self.assertEqual(result["error_offset"], length_off)

    def test_invalid_domain_offset_points_at_name(self):
        bad = "bad..domain.local"
        raw = build_client_hello(sni=bad)
        result = parse_client_hello_hex(raw.hex())
        self.assertEqual(result["failure_code"], "SNI_DOMAIN_INVALID")
        offset = result["error_offset"]
        self.assertEqual(raw[offset:offset + len(bad)].decode("ascii"), bad)

    def test_truncated(self):
        raw = build_client_hello(sni="trunc.example")
        result = parse_client_hello_hex(raw[:24].hex())
        self.assertEqual(result["failure_code"], "CLIENTHELLO_TRUNCATED")

    def test_domain_validator(self):
        self.assertTrue(is_valid_domain("ultra.hull.dockyard.local"))
        self.assertTrue(is_valid_domain("a.b"))
        self.assertFalse(is_valid_domain("bad..domain.local"))
        self.assertFalse(is_valid_domain("-leading.local"))
        self.assertFalse(is_valid_domain("trailing-.local"))
        self.assertFalse(is_valid_domain("under_score.local"))
        self.assertFalse(is_valid_domain("a" * 64 + ".local"))
        self.assertFalse(is_valid_domain(""))


class PoolOrderingTests(unittest.TestCase):
    def _run(self, events, mapping=None, health=None, params=None):
        return adjudicate(
            events,
            mapping or simple_mapping(),
            health or simple_health(),
            params or {"max_connections": 2, "max_per_connection": 2, "idle_timeout_ms": 1000},
            "test-seed",
        )

    def test_idle_close_boundary_before_same_t_arrival(self):
        events = [
            {"conn_id": 1, "arrival_t": 0, "clienthello_hex": hello(), "upstream_hold_ms": 0},
            {"conn_id": 2, "arrival_t": 10, "clienthello_hex": hello(), "upstream_hold_ms": 100},
        ]
        result = self._run(
            events,
            params={"max_connections": 1, "max_per_connection": 1, "idle_timeout_ms": 10},
        )
        decisions = [row for row in result["ledger"] if row["kind"] == "pool_decision"]
        self.assertEqual([(d["conn_id"], d["action"], d["conn_ordinal"]) for d in decisions],
                         [(1, "create", 1), (2, "create", 2)])
        closes = [row for row in result["ledger"] if row["kind"] == "conn_closed"]
        boundary_closes = [row for row in closes if row["t"] == 10]
        self.assertEqual(len(boundary_closes), 1)
        self.assertEqual(boundary_closes[0]["conn_ordinal"], 1)
        self.assertEqual(boundary_closes[0]["close_reason"], "idle_timeout")
        self.assertTrue(all(row["conn_ordinal"] != 1 or row["t"] == 10 for row in closes))
        self.assertTrue(result["summary"]["invariants"]["open_cap_never_exceeded"])

    def test_same_time_events_sorted_by_conn_id_and_reuse(self):
        events = [
            {"conn_id": 2, "arrival_t": 0, "clienthello_hex": hello(), "upstream_hold_ms": 100},
            {"conn_id": 1, "arrival_t": 0, "clienthello_hex": hello(), "upstream_hold_ms": 100},
        ]
        result = self._run(events)
        decisions = [row for row in result["ledger"] if row["kind"] == "pool_decision"]
        self.assertEqual([d["conn_id"] for d in decisions], [1, 2])
        self.assertEqual([d["action"] for d in decisions], ["create", "reuse"])
        self.assertEqual(decisions[1]["conn_ordinal"], 1)
        self.assertEqual(decisions[1]["reuse_count_after"], 1)

    def test_fifo_queue_wait(self):
        events = [
            {"conn_id": cid, "arrival_t": 0, "clienthello_hex": hello(), "upstream_hold_ms": 100}
            for cid in (1, 2, 3)
        ]
        result = self._run(
            events,
            params={"max_connections": 1, "max_per_connection": 1, "idle_timeout_ms": 1000},
        )
        decisions = [row for row in result["ledger"] if row["kind"] == "pool_decision"]
        self.assertEqual([(d["conn_id"], d["action"], d["t"], d["wait_ms"]) for d in decisions],
                         [(1, "create", 0, 0), (2, "reuse", 100, 100), (3, "reuse", 200, 200)])
        accounts = result["backend_accounts"][0]
        self.assertEqual(accounts["cap_touch_count"], 2)
        self.assertEqual(accounts["max_queue_wait_ms"], 200)

    def test_rejection_does_not_consume_pool(self):
        mapping = {
            "services": [
                {"service": "known.example", "backend_id": "B1",
                 "certificates": [{"cert_id": "c", "issuer_batch": "b", "fingerprint": "sha256:x",
                                   "not_before_t": 0, "not_after_t": 0, "enabled": True}]},
            ]
        }
        events = [
            {"conn_id": 1, "arrival_t": 0, "clienthello_hex": hello(sni="known.example"), "upstream_hold_ms": 10},
            {"conn_id": 2, "arrival_t": 0, "clienthello_hex": hello(sni="missing.example"), "upstream_hold_ms": 10},
            {"conn_id": 3, "arrival_t": 0,
             "clienthello_hex": build_client_hello(sni=None).hex(), "upstream_hold_ms": 10},
        ]
        result = self._run(events, mapping=mapping)
        route_codes = {row["conn_id"]: row["rejection_code"] for row in result["route_records"]}
        self.assertEqual(route_codes[1], "CERT_NO_USABLE")
        self.assertEqual(route_codes[2], "SNI_NOT_REGISTERED")
        self.assertIsNone(route_codes[3])  # 解析失败在路由层为 not_routed
        decisions = [row for row in result["ledger"] if row["kind"] == "pool_decision"]
        self.assertEqual(len(decisions), 0)
        self.assertEqual(result["summary"]["counts"]["pool_assignments"], 0)


class FailoverTests(unittest.TestCase):
    def test_outage_sweep_transfers_by_weight(self):
        mapping = simple_mapping(backends=("A", "B"), service="svc.example")
        health = simple_health(
            backends=("A", "B"), weights={"A": 1, "B": 1},
            outages=[{"outage_id": "OUT-1", "backend_id": "A", "start_t": 50,
                      "end_t": 60, "cause": "test"}],
        )
        events = [
            {"conn_id": 1, "arrival_t": 0, "clienthello_hex": hello(), "upstream_hold_ms": 200},
        ]
        result = adjudicate(events, mapping, health,
                            {"max_connections": 4, "max_per_connection": 2, "idle_timeout_ms": 1000}, "seed")
        self.assertEqual(len(result["transfers"]), 1)
        transfer = result["transfers"][0]
        self.assertEqual(transfer["trigger"], "outage_sweep")
        self.assertEqual(transfer["source_backend"], "A")
        self.assertEqual(transfer["target_backend"], "B")
        self.assertEqual(transfer["status"], "redirected")
        self.assertEqual(transfer["new_attempt_no"], 2)
        account_a = next(a for a in result["backend_accounts"] if a["backend_id"] == "A")
        account_b = next(a for a in result["backend_accounts"] if a["backend_id"] == "B")
        self.assertEqual(account_a["connections_closed_backend_outage"], 1)
        self.assertEqual(account_b["transfer_in_count"], 1)
        trace = next(t for t in result["traces"] if t["conn_id"] == 1)
        self.assertEqual(trace["final_status"], "routed_completed")
        self.assertEqual(len(trace["transfer_chain"]), 1)

    def test_no_healthy_backend_marked_unreachable(self):
        mapping = simple_mapping(backends=("A",))
        health = simple_health(
            backends=("A",),
            outages=[{"outage_id": "OUT-1", "backend_id": "A", "start_t": 50,
                      "end_t": 90, "cause": "test"}],
        )
        events = [{"conn_id": 1, "arrival_t": 0, "clienthello_hex": hello(), "upstream_hold_ms": 200}]
        result = adjudicate(events, mapping, health,
                            {"max_connections": 4, "max_per_connection": 2, "idle_timeout_ms": 1000}, "seed")
        self.assertEqual(result["transfers"][0]["status"], "unreachable")
        self.assertEqual(result["summary"]["counts"]["transfers_unreachable"], 1)
        trace = result["traces"][0]
        self.assertEqual(trace["final_status"], "unreachable")


class GenerationAndCliTests(unittest.TestCase):
    def test_generation_deterministic_and_covers_categories(self):
        first = generate_inputs("unit-seed", 120)
        second = generate_inputs("unit-seed", 120)
        self.assertEqual(first, second)
        events, mapping, health = first
        self.assertEqual(len(events), 120)
        self.assertEqual(len(mapping["services"]), 9)
        self.assertTrue(health["outages"])
        result = adjudicate(events, mapping, health,
                            {"max_connections": 5, "max_per_connection": 3, "idle_timeout_ms": 120},
                            "unit-seed")
        codes = {row["failure_code"] for row in result["parse_records"] if row["status"] == "failed"}
        self.assertIn("SNI_MISSING", codes)
        self.assertIn("EXTENSION_LENGTH_MISMATCH", codes)
        self.assertIn("SNI_DOMAIN_INVALID", codes)
        self.assertTrue(result["summary"]["accounting_identities"]["reuse_identity_ok"])
        self.assertTrue(result["summary"]["invariants"]["open_cap_never_exceeded"])

    def test_cli_rerun_byte_identical_and_checker_passes(self):
        from gw_kernel.cli import run_cli

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_a = tmp_path / "data_a"
            dir_b = tmp_path / "data_b"
            run_a = run_cli(["--seed", "repro-seed", "--events", "40",
                             "--max-connections", "3", "--max-concurrency", "2",
                             "--idle-timeout", "80", "--data-dir", str(dir_a)])
            run_b = run_cli(["--seed", "repro-seed", "--events", "40",
                             "--max-connections", "3", "--max-concurrency", "2",
                             "--idle-timeout", "80", "--data-dir", str(dir_b)])

            files_a = {p.relative_to(run_a): p for p in run_a.rglob("*") if p.is_file()}
            files_b = {p.relative_to(run_b): p for p in run_b.rglob("*") if p.is_file()}
            self.assertEqual(set(files_a), set(files_b))
            for relative, path_a in files_a.items():
                self.assertEqual(path_a.read_bytes(), files_b[relative].read_bytes(),
                                 f"重跑产物不一致: {relative}")

            checker = PROJECT_ROOT / "tools" / "independent_pool_check.py"
            proc = subprocess.run(
                [sys.executable, str(checker), str(run_a)],
                capture_output=True, text=True, cwd=str(PROJECT_ROOT),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads((run_a / "verification_report.json").read_text("utf-8"))
            self.assertTrue(report["ok"], report["mismatches"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
