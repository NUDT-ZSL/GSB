from __future__ import annotations

import copy
import json
import pathlib
import socket
import unittest

from gateway import huffman
from gateway.cli import _receive_response, _send_request
from gateway.engine import GatewayEngine, run_workload
from gateway.qpack import encode_string
from gateway.udp_service import EchoGatewayServer


ROOT = pathlib.Path(__file__).resolve().parents[1]
VECTORS = ROOT / "vectors"


def load_vector(name: str) -> dict:
    with (VECTORS / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def block_headers(report: dict) -> dict:
    return {
        block["event_id"]: [tuple(item) for item in block["headers"]]
        for block in report["blocks"]
    }


class QpackStandardTests(unittest.TestCase):
    def test_rfc_header_blocks_and_table_state(self) -> None:
        report = run_workload(load_vector("qpack_standard.json"))
        self.assertTrue(report["ok"])
        self.assertEqual(
            block_headers(report)[1], [(":path", "/index.html")]
        )
        self.assertEqual(block_headers(report)[2], [(":method", "GET")])
        self.assertEqual(
            block_headers(report)[4],
            [
                (":authority", "www.example.com"),
                (":path", "/sample/path"),
            ],
        )
        self.assertEqual(
            block_headers(report)[7],
            [
                (":authority", "www.example.com"),
                (":path", "/"),
                ("custom-key", "custom-value"),
            ],
        )
        encoder = report["snapshot"]["encoder"]
        decoder = report["snapshot"]["decoder"]
        self.assertEqual(encoder["insert_count"], 5)
        self.assertEqual(decoder["insert_count"], 5)
        self.assertEqual(encoder["occupied_bytes"], 215)
        self.assertEqual(decoder["occupied_bytes"], 215)
        self.assertTrue(
            report["snapshot"]["consistency"]["entries_consistent"]
        )
        self.assertEqual(report["metrics"]["evictions"]["encoder"]["count"], 1)
        self.assertEqual(report["metrics"]["evictions"]["encoder"]["bytes"], 57)
        self.assertEqual(report["metrics"]["evictions"]["decoder"]["bytes"], 57)
        for block in report["blocks"]:
            self.assertIn("table_snapshot", block)
            self.assertTrue(
                block["table_snapshot"]["consistency"]["entries_consistent"]
            )

    def test_huffman_string_is_decoded(self) -> None:
        encoded = huffman.encode(b"/index.html")
        self.assertEqual(huffman.decode(encoded), b"/index.html")
        raw = (
            b"\x00\x00"
            + bytes([0x51])
            + encode_string("/index.html", 7, 0, use_huffman=True)
        )
        report = run_workload(
            {
                "config": {
                    "dynamic_table_capacity": 128,
                    "max_blocked_streams": 2,
                },
                "events": [
                    {
                        "event_id": 1,
                        "logical_time": 0,
                        "type": "header_block",
                        "stream_id": 0,
                        "encoded": raw.hex(),
                    }
                ],
            }
        )
        self.assertTrue(report["ok"])
        self.assertEqual(
            block_headers(report)[1], [(":path", "/index.html")]
        )

    def test_initial_counts_and_initial_entries(self) -> None:
        report = run_workload(
            {
                "config": {
                    "dynamic_table_capacity": 256,
                    "max_blocked_streams": 2,
                    "encoder_insert_count": 2,
                    "decoder_insert_count": 2,
                    "initial_entries": [
                        {"absolute_index": 0, "name": "a", "value": "1"},
                        {"absolute_index": 1, "name": "b", "value": "2"},
                    ],
                },
                "events": [
                    {
                        "event_id": 1,
                        "logical_time": 0,
                        "type": "insert",
                        "insertion_count": 3,
                        "name": "c",
                        "value": "3",
                    }
                ],
            }
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["snapshot"]["encoder"]["insert_count"], 3)
        self.assertEqual(report["snapshot"]["decoder"]["insert_count"], 3)
        self.assertEqual(
            report["snapshot"]["encoder"]["relative_index_to_entry"]["0"][
                "absolute_index"
            ],
            2,
        )

    def test_initial_decoder_can_catch_up_from_encoder_history(self) -> None:
        report = run_workload(
            {
                "config": {
                    "dynamic_table_capacity": 256,
                    "max_blocked_streams": 2,
                    "encoder_insert_count": 2,
                    "decoder_insert_count": 0,
                    "initial_encoder_entries": [["x", "1"], ["y", "2"]],
                },
                "events": [
                    {
                        "event_id": 1,
                        "logical_time": 0,
                        "type": "header_block",
                        "stream_id": 4,
                        "field_section": {
                            "required_insert_count": 2,
                            "base": 2,
                            "field_lines": [
                                {
                                    "kind": "indexed",
                                    "table": "dynamic",
                                    "index": 1,
                                }
                            ],
                        },
                    },
                    {
                        "event_id": 2,
                        "logical_time": 1,
                        "type": "decoder_advance",
                        "target_insert_count": 2,
                    },
                ],
            }
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["blocks"][0]["status"], "resumed")
        self.assertEqual(report["blocks"][0]["headers"], [["x", "1"]])
        self.assertEqual(report["blocks"][0]["waited_logical_time"], 1)
        self.assertTrue(
            report["snapshot"]["consistency"]["entries_consistent"]
        )


class BlockingAndAttributionTests(unittest.TestCase):
    def test_out_of_order_resume_priority_and_eviction(self) -> None:
        report = run_workload(
            load_vector("out_of_order_eviction_cancel.json")
        )
        self.assertTrue(report["ok"])
        by_event = {block["event_id"]: block for block in report["blocks"]}
        self.assertEqual(by_event[3]["status"], "resumed")
        self.assertEqual(by_event[3]["resumption_order"], 1)
        self.assertEqual(by_event[3]["waited_logical_time"], 5)
        self.assertEqual(
            by_event[3]["decoded_headers"],
            [
                {"name": "x-c", "value": "3"},
                {"name": "x-d", "value": "4"},
            ],
        )
        self.assertEqual(by_event[6]["status"], "resumed")
        self.assertEqual(by_event[6]["resumption_order"], 2)
        self.assertEqual(by_event[6]["waited_logical_time"], 2)
        self.assertEqual(by_event[4]["cause"], "blocking_limit_cancelled")
        self.assertEqual(by_event[4]["waited_logical_time"], 2)
        self.assertEqual(by_event[5]["cause"], "blocking_limit_cancelled")
        self.assertEqual(by_event[5]["waited_logical_time"], 0)
        self.assertEqual(by_event[9]["cause"], "capacity_evicted")
        self.assertEqual(
            by_event[9]["attribution"]["evicted_entries"][0][
                "absolute_index"
            ],
            0,
        )
        self.assertEqual(
            [stream["stream_id"] for stream in report["streams"]],
            [4, 8, 12, 16, 20],
        )
        blocking = report["metrics"]["blocking"]
        self.assertEqual(blocking["total_completed_wait_logical_time"], 9)
        self.assertEqual(blocking["max_wait_logical_time"], 5)
        reconciliation = report["metrics"]["reconciliation"]
        self.assertTrue(reconciliation["stream_wait_sum_matches_completed"])
        self.assertTrue(reconciliation["eviction_count_matches_tables"])
        self.assertTrue(
            report["replay_verification"]["final_table_state_matches"]
        )

    def test_equal_priority_cancels_earlier_waiter(self) -> None:
        workload = {
            "config": {
                "dynamic_table_capacity": 256,
                "max_blocked_streams": 1,
            },
            "events": [
                {
                    "event_id": 1,
                    "logical_time": 0,
                    "type": "header_block",
                    "stream_id": 4,
                    "priority": 5,
                    "encoded": "03811011",
                },
                {
                    "event_id": 2,
                    "logical_time": 5,
                    "type": "header_block",
                    "stream_id": 8,
                    "priority": 5,
                    "encoded": "03811011",
                },
                {
                    "event_id": 3,
                    "logical_time": 6,
                    "type": "insert",
                    "name": "x",
                    "value": "a",
                },
                {
                    "event_id": 4,
                    "logical_time": 7,
                    "type": "insert",
                    "name": "y",
                    "value": "b",
                },
            ],
        }
        report = run_workload(workload)
        by_event = {block["event_id"]: block for block in report["blocks"]}
        self.assertEqual(by_event[1]["status"], "cancelled")
        self.assertEqual(by_event[1]["waited_logical_time"], 5)
        self.assertIn(
            "same priority",
            by_event[1]["attribution"]["decision"]["basis"],
        )
        self.assertEqual(by_event[2]["status"], "resumed")
        self.assertEqual(by_event[2]["waited_logical_time"], 2)

    def test_waiting_reference_evicted_by_capacity_shrink(self) -> None:
        workload = {
            "config": {
                "dynamic_table_capacity": 100,
                "max_blocked_streams": 2,
            },
            "events": [
                {
                    "event_id": 1,
                    "logical_time": 0,
                    "type": "insert",
                    "name": "x",
                    "value": "a",
                },
                {
                    "event_id": 2,
                    "logical_time": 1,
                    "type": "insert",
                    "name": "y",
                    "value": "b",
                },
                {
                    "event_id": 3,
                    "logical_time": 2,
                    "type": "header_block",
                    "stream_id": 4,
                    "field_section": {
                        "required_insert_count": 3,
                        "base": 2,
                        "field_lines": [
                            {
                                "kind": "indexed",
                                "table": "dynamic",
                                "index": 1,
                            },
                            {
                                "kind": "indexed",
                                "table": "dynamic",
                                "absolute_index": 2,
                            },
                        ],
                    },
                },
                {
                    "event_id": 4,
                    "logical_time": 3,
                    "type": "config",
                    "capacity": 34,
                },
            ],
        }
        report = run_workload(workload)
        block = report["blocks"][0]
        self.assertEqual(block["status"], "failed")
        self.assertEqual(block["cause"], "capacity_evicted")
        self.assertEqual(block["waited_logical_time"], 1)
        self.assertEqual(
            block["attribution"]["evicted_entries"][0]["absolute_index"], 0
        )
        self.assertGreater(
            block["attribution"]["evicted_entries"][0]["overflow_bytes"], 0
        )

    def test_cancelled_stream_does_not_wait_again(self) -> None:
        workload = {
            "config": {
                "dynamic_table_capacity": 256,
                "max_blocked_streams": 0,
            },
            "events": [
                {
                    "event_id": 1,
                    "logical_time": 0,
                    "type": "header_block",
                    "stream_id": 4,
                    "encoded": "03811011",
                },
                {
                    "event_id": 2,
                    "logical_time": 1,
                    "type": "header_block",
                    "stream_id": 4,
                    "encoded": "03811011",
                },
            ],
        }
        report = run_workload(workload)
        self.assertTrue(report["ok"])
        self.assertEqual(report["blocks"][0]["status"], "cancelled")
        self.assertEqual(report["blocks"][1]["status"], "cancelled")
        self.assertEqual(
            report["blocks"][1]["attribution"]["decision"]["policy"],
            "terminal_stream_no_additional_wait",
        )
        self.assertEqual(report["pending_waits"], [])

    def test_same_stream_can_log_multiple_waits_in_event_order(self) -> None:
        workload = {
            "config": {
                "dynamic_table_capacity": 128,
                "max_blocked_streams": 1,
            },
            "events": [
                {
                    "event_id": 1,
                    "logical_time": 0,
                    "type": "header_block",
                    "stream_id": 4,
                    "encoded": "03811011",
                },
                {
                    "event_id": 2,
                    "logical_time": 1,
                    "type": "header_block",
                    "stream_id": 4,
                    "encoded": "03811011",
                },
                {
                    "event_id": 3,
                    "logical_time": 2,
                    "type": "insert",
                    "name": "x",
                    "value": "1",
                },
                {
                    "event_id": 4,
                    "logical_time": 3,
                    "type": "insert",
                    "name": "y",
                    "value": "2",
                },
            ],
        }
        report = run_workload(workload)
        self.assertTrue(report["ok"])
        stream = report["streams"][0]
        self.assertEqual(stream["stream_id"], 4)
        self.assertEqual(stream["block_event_ids"], [1, 2])
        self.assertEqual(
            [item["event_id"] for item in stream["attributions"]], [1, 2]
        )
        self.assertEqual(stream["wait_count"], 2)
        self.assertEqual(stream["resumption_order"], [1, 2])
        self.assertEqual(
            [block["resumption_order"] for block in report["blocks"]], [1, 2]
        )


class ReplanTests(unittest.TestCase):
    def test_config_replan_audit_and_preservation(self) -> None:
        report = run_workload(load_vector("config_replan.json"))
        self.assertTrue(report["ok"])
        by_event = {block["event_id"]: block for block in report["blocks"]}
        self.assertEqual(by_event[4]["status"], "decoded")
        self.assertEqual(by_event[5]["cause"], "capacity_evicted")
        self.assertEqual(by_event[5]["waited_logical_time"], 2)
        self.assertEqual(by_event[7]["cause"], "blocking_limit_cancelled")
        self.assertEqual(by_event[7]["waited_logical_time"], 1)
        self.assertEqual(by_event[6]["cause"], "capacity_evicted")
        self.assertEqual(by_event[10]["status"], "decoded")
        first, second = report["replans"]
        self.assertEqual(first["preserved_successful_streams"], [2])
        self.assertEqual(first["cancelled_event_ids"], [5, 7])
        self.assertEqual(second["changed"]["max_blocked_streams"]["after"], 2)
        self.assertTrue(first["replay_check"]["consistent"])
        self.assertTrue(report["replay_verification"]["consistent"])
        self.assertTrue(
            report["snapshot"]["consistency"]["entries_consistent"]
        )


class ValidationTests(unittest.TestCase):
    def test_invalid_cases_are_atomic(self) -> None:
        cases = load_vector("invalid_inputs.json")
        for case in cases["cases"]:
            with self.subTest(case=case["name"]):
                response = run_workload(case["workload"])
                self.assertFalse(response["ok"])
                self.assertEqual(response["code"], case["expect_code"])
                self.assertTrue(response["state_preserved"])

    def test_state_is_unchanged_after_rejected_batch(self) -> None:
        engine = GatewayEngine(
            {
                "config": {
                    "dynamic_table_capacity": 128,
                    "max_blocked_streams": 2,
                },
                "events": [],
            }
        )
        accepted = engine.submit_one(
            {
                "event_id": 1,
                "logical_time": 0,
                "type": "insert",
                "name": "stable",
                "value": "state",
            }
        )
        self.assertTrue(accepted["ok"])
        before = copy.deepcopy(engine.snapshot())
        rejected = engine.submit(
            [
                {
                    "event_id": 2,
                    "logical_time": 1,
                    "type": "insert",
                    "insertion_count": 5,
                    "name": "bad",
                    "value": "count",
                },
                {
                    "event_id": 3,
                    "logical_time": 2,
                    "type": "insert",
                    "name": "not",
                    "value": "committed",
                },
            ]
        )
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected["code"], "E_COUNT_GAP")
        self.assertEqual(engine.snapshot(), before)

    def test_duplicate_stream_at_same_logical_time_is_rejected(self) -> None:
        engine = GatewayEngine(
            {
                "config": {
                    "dynamic_table_capacity": 128,
                    "max_blocked_streams": 2,
                }
            }
        )
        response = engine.submit(
            [
                {
                    "event_id": 1,
                    "logical_time": 0,
                    "type": "header_block",
                    "stream_id": 4,
                    "headers": {"a": "1"},
                },
                {
                    "event_id": 2,
                    "logical_time": 0,
                    "type": "header_block",
                    "stream_id": 4,
                    "headers": {"b": "2"},
                },
            ]
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["code"], "E_DUP_STREAM")
        self.assertEqual(engine.report()["blocks"], [])


class UdpServiceTests(unittest.TestCase):
    def test_full_report_round_trip_and_bad_request_preserves_state(self) -> None:
        server = EchoGatewayServer()
        host, port = server.start()
        server.serve_in_thread()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(5)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        try:
            workload = load_vector("out_of_order_eviction_cancel.json")
            _send_request(
                sock,
                (host, port),
                {"op": "run", "session_id": "udp-test", "workload": workload},
            )
            response = _receive_response(sock)
            self.assertTrue(response["ok"])
            self.assertEqual(len(response["result"]["blocks"]), 5)
            self.assertTrue(
                response["result"]["replay_verification"]["consistent"]
            )
            before = response["result"]["snapshot"]
            _send_request(
                sock,
                (host, port),
                {"op": "snapshot", "session_id": "udp-test"},
            )
            snapshot = _receive_response(sock)
            self.assertEqual(snapshot["result"]["snapshot"], before)
            _send_request(
                sock,
                (host, port),
                {
                    "op": "submit",
                    "session_id": "udp-test",
                    "events": [
                        {
                            "logical_time": 99,
                            "type": "insert",
                            "name": "bad",
                            "value": "missing-id",
                        }
                    ],
                },
            )
            rejected = _receive_response(sock)
            self.assertFalse(rejected["ok"])
            self.assertEqual(rejected["code"], "E_BAD_BLOCK")
            _send_request(
                sock,
                (host, port),
                {"op": "snapshot", "session_id": "udp-test"},
            )
            unchanged = _receive_response(sock)
            self.assertEqual(unchanged["result"]["snapshot"], before)
            _send_request(
                sock,
                (host, port),
                {"op": "ping"},
            )
            self.assertTrue(_receive_response(sock)["ok"])
        finally:
            sock.close()
            server.stop()


if __name__ == "__main__":
    unittest.main()
