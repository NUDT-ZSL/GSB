from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tree_volume import (
    VolumeError,
    build_ledger,
    build_mapping,
    boundary_record,
    load_ledger,
    load_reference,
    load_requests,
    load_volume,
    render_replay,
    write_ledger,
)


class SampleVolumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.volume = load_volume(ROOT / "samples" / "volume.json")
        cls.requests = load_requests(ROOT / "samples" / "requests.json", cls.volume)
        cls.reference, cls.reference_path = load_reference(
            ROOT / "samples" / "reference.bin",
            cls.volume.data_length,
        )

    def test_mapping_and_boundary_conversion(self) -> None:
        expected = {
            "R1-prefix": [("D0", 0, 0, 0, 100)],
            "R2-single-stripe": [("D2", 0, 2, 188, 256), ("D3", 0, 3, 0, 112)],
            "R3-cross-stripe": [
                ("D3", 0, 3, 132, 256),
                ("D4", 1, 0, 0, 256),
                ("D5", 1, 1, 0, 220),
            ],
            "R4-volume-end": [("D15", 3, 3, 160, 256)],
            "R5-repeat-recovery": [("D5", 1, 1, 0, 256), ("D6", 1, 2, 0, 44)],
        }
        for request in self.requests:
            mapping = build_mapping(self.volume, request)
            actual = [
                (item.block_id, item.stripe, item.slot, item.block_start, item.block_end)
                for item in mapping
            ]
            self.assertEqual(actual, expected[request.id])

            boundary = boundary_record(self.volume, request, mapping)
            self.assertEqual(boundary["stripe_range"]["first"], mapping[0].stripe)
            self.assertEqual(boundary["stripe_range"]["last"], mapping[-1].stripe)
            self.assertEqual(
                boundary["first_block"]["block_offset"],
                [mapping[0].block_start, mapping[0].block_end],
            )
            self.assertEqual(
                boundary["last_block"]["block_offset"],
                [mapping[-1].block_start, mapping[-1].block_end],
            )

        prefix_boundary = boundary_record(
            self.volume,
            self.requests[0],
            build_mapping(self.volume, self.requests[0]),
        )
        cross_boundary = boundary_record(
            self.volume,
            self.requests[2],
            build_mapping(self.volume, self.requests[2]),
        )
        end_boundary = boundary_record(
            self.volume,
            self.requests[3],
            build_mapping(self.volume, self.requests[3]),
        )
        self.assertTrue(prefix_boundary["touches_volume_start"])
        self.assertTrue(cross_boundary["crosses_stripe_boundary"])
        self.assertTrue(end_boundary["touches_volume_end"])

    def test_sample_read_recovery_and_accounting(self) -> None:
        ledger = build_ledger(
            self.volume,
            self.requests,
            self.reference,
            self.reference_path,
        )
        self.assertTrue(ledger["summary"]["all_checks_passed"])
        self.assertEqual(ledger["summary"]["mismatch_count"], 0)
        self.assertEqual(ledger["summary"]["full_volume_read_bytes"], 4096)
        self.assertEqual(ledger["summary"]["total_requested_bytes"], 1276)
        self.assertEqual(ledger["summary"]["total_materialized_bytes"], 4348)

        by_id = {account["id"]: account for account in ledger["requests"]}
        self.assertEqual(by_id["R1-prefix"]["decoded_block_count"], 1)
        self.assertFalse(by_id["R1-prefix"]["recovery_triggered"])
        self.assertEqual(by_id["R2-single-stripe"]["decoded_block_count"], 2)
        self.assertFalse(by_id["R2-single-stripe"]["recovery_triggered"])
        self.assertTrue(by_id["R3-cross-stripe"]["recovery_triggered"])
        self.assertEqual(by_id["R3-cross-stripe"]["bytes"]["materialized"], 2136)
        self.assertTrue(by_id["R4-volume-end"]["boundary"]["touches_volume_end"])
        self.assertEqual(by_id["R4-volume-end"]["mapping"][0]["block_start"], 160)

        basis = by_id["R3-cross-stripe"]["recovery"][0]
        self.assertEqual(basis["block_id"], "D5")
        self.assertEqual(basis["stripe"], 1)
        self.assertEqual(basis["parity_block_id"], "P1")
        self.assertEqual(basis["participating_block_ids"], ["D4", "D5", "D6", "D7", "P1"])
        self.assertEqual(basis["recovered_bytes"], 256)

        recovered = ledger["summary"]["recovered_blocks"]
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["block_id"], "D5")
        self.assertEqual(recovered[0]["recovery_count"], 2)
        self.assertEqual(recovered[0]["recovered_bytes_total"], 512)

    def test_ledger_round_trip_and_replay(self) -> None:
        ledger = build_ledger(
            self.volume,
            self.requests,
            self.reference,
            self.reference_path,
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "ledger.json"
            write_ledger(path, ledger)
            loaded = load_ledger(path)
        self.assertEqual(loaded["schema_version"], 1)
        self.assertEqual(len(loaded["requests"]), 5)
        replay = render_replay(loaded, Path("ledger.json"))
        self.assertIn("R3-cross-stripe", replay)
        self.assertIn("恢复=D5(stripe=1,parity=P1)", replay)
        self.assertIn("差异=0", replay)

    def test_mismatch_list_contains_block_and_byte_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data0 = bytes.fromhex("00010203")
            original1 = bytes.fromhex("04050607")
            damaged1 = bytes.fromhex("aabbccdd")
            parity = bytes(a ^ b for a, b in zip(data0, damaged1))
            volume_path = root / "volume.json"
            volume_path.write_text(
                json.dumps(
                    {
                        "stripe_width": 4,
                        "data_blocks_per_stripe": 2,
                        "parity_blocks": 1,
                        "data_length": 8,
                        "blocks": [
                            {
                                "id": "D0",
                                "kind": "data",
                                "stripe": 0,
                                "index": 0,
                                "length": 4,
                                "content_hex": data0.hex(),
                            },
                            {
                                "id": "D1",
                                "kind": "data",
                                "stripe": 0,
                                "index": 1,
                                "length": 4,
                                "content_hex": damaged1.hex(),
                                "corrupted": True,
                            },
                            {
                                "id": "P0",
                                "kind": "parity",
                                "stripe": 0,
                                "index": 0,
                                "length": 4,
                                "content_hex": parity.hex(),
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            volume = load_volume(volume_path)
            request = load_requests(
                _write_json(
                    root / "requests.json",
                    {"requests": [{"id": "R-mismatch", "offset": 4, "length": 4}]},
                ),
                volume,
            )[0]
            reference = data0 + original1
            ledger = build_ledger(volume, [request], reference, "inline-reference")

        account = ledger["requests"][0]
        self.assertFalse(account["comparison"]["passed"])
        self.assertEqual(account["comparison"]["mismatch_count"], 4)
        mismatch = account["comparison"]["mismatches"][0]
        self.assertEqual(mismatch["block_id"], "D1")
        self.assertEqual(mismatch["block_offset"], 0)
        self.assertEqual(mismatch["reference_byte"], original1[0])
        self.assertEqual(mismatch["read_byte"], damaged1[0])
        self.assertEqual(mismatch["reference_hex"], f"0x{original1[0]:02x}")
        self.assertEqual(mismatch["read_hex"], f"0x{damaged1[0]:02x}")


class ValidationTests(unittest.TestCase):
    def test_invalid_json_returns_decode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "volume.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(VolumeError) as caught:
                load_volume(path)
        self.assertEqual(caught.exception.code, "E_DECODE")

    def test_stripe_width_must_be_positive_and_divide_data_length(self) -> None:
        configs = [
            (0, 4, "stripe_width", "must be >= 1"),
            (3, 4, "stripe_width", "must divide"),
        ]
        for width, length, field_name, message in configs:
            with self.subTest(width=width, length=length), tempfile.TemporaryDirectory() as temporary:
                path = _write_json(
                    Path(temporary) / "volume.json",
                    {
                        "stripe_width": width,
                        "data_blocks_per_stripe": 1,
                        "parity_blocks": 1,
                        "data_length": length,
                        "blocks": [],
                    },
                )
                with self.assertRaises(VolumeError) as caught:
                    load_volume(path)
                self.assertEqual(caught.exception.code, "E_PARA")
                self.assertEqual(caught.exception.field, field_name)
                self.assertIn(message, caught.exception.message)

    def test_parity_count_must_be_at_least_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write_json(
                Path(temporary) / "volume.json",
                {
                    "stripe_width": 4,
                    "data_blocks_per_stripe": 1,
                    "parity_blocks": 0,
                    "data_length": 4,
                    "blocks": [],
                },
            )
            with self.assertRaises(VolumeError) as caught:
                load_volume(path)
        self.assertEqual(caught.exception.code, "E_PARA")
        self.assertEqual(caught.exception.field, "parity_blocks")

    def test_content_length_mismatch_points_to_length_field(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write_json(
                Path(temporary) / "volume.json",
                {
                    "stripe_width": 4,
                    "data_blocks_per_stripe": 1,
                    "parity_blocks": 1,
                    "data_length": 4,
                    "blocks": [
                        {
                            "id": "D0",
                            "kind": "data",
                            "stripe": 0,
                            "index": 0,
                            "length": 4,
                            "content_hex": "000102",
                        },
                    ],
                },
            )
            with self.assertRaises(VolumeError) as caught:
                load_volume(path)
        self.assertEqual(caught.exception.code, "E_PARA")
        self.assertEqual(caught.exception.field, "blocks[0].length")
        self.assertIn("content length 3", caught.exception.message)

    def test_block_field_out_of_range(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write_json(
                Path(temporary) / "volume.json",
                {
                    "stripe_width": 4,
                    "data_blocks_per_stripe": 1,
                    "parity_blocks": 1,
                    "data_length": 4,
                    "blocks": [
                        {
                            "id": "D0",
                            "kind": "data",
                            "stripe": 1,
                            "index": 0,
                            "length": 4,
                            "content_hex": "00010203",
                        },
                    ],
                },
            )
            with self.assertRaises(VolumeError) as caught:
                load_volume(path)
        self.assertEqual(caught.exception.code, "E_PARA")
        self.assertEqual(caught.exception.field, "blocks[0].stripe")

    def test_undecodable_inline_content_returns_decode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write_json(
                Path(temporary) / "volume.json",
                {
                    "stripe_width": 4,
                    "data_blocks_per_stripe": 1,
                    "parity_blocks": 1,
                    "data_length": 4,
                    "blocks": [
                        {
                            "id": "D0",
                            "kind": "data",
                            "stripe": 0,
                            "index": 0,
                            "length": 4,
                            "content_hex": "zzzz",
                        },
                    ],
                },
            )
            with self.assertRaises(VolumeError) as caught:
                load_volume(path)
        self.assertEqual(caught.exception.code, "E_DECODE")
        self.assertEqual(caught.exception.field, "blocks[0].content_hex")

    def test_request_range_uses_request_length_field(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            volume = load_volume(ROOT / "samples" / "volume.json")
            path = _write_json(
                root / "requests.json",
                {"requests": [{"id": "R-bad", "offset": 4090, "length": 10}]},
            )
            with self.assertRaises(VolumeError) as caught:
                load_requests(path, volume)
        self.assertEqual(caught.exception.code, "E_PARA")
        self.assertEqual(caught.exception.field, "requests[0].length")


def _write_json(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    unittest.main()
