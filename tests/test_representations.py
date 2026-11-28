from __future__ import annotations

import csv
import gzip
import io
import json
import unittest

from wwtp_http.representations import (
    compute_etag,
    encode_representation,
    serialize_csv,
    serialize_json,
)

RECORDS = [
    {
        "station_id": "WWTP-A1",
        "timestamp": "2026-11-01T00:00:00Z",
        "cod_mg_l": 12.345,
        "ammonia_n_mg_l": None,
        "ph": 7.2,
        "flow_m3_h": 100.5,
        "note": "校准,完成",
    },
    {
        "station_id": "WWTP-A1",
        "timestamp": "2026-11-01T00:30:00Z",
        "cod_mg_l": 13.0,
        "ammonia_n_mg_l": 1.2,
        "ph": 7.3,
        "flow_m3_h": 101.0,
        "note": '记录 "异常"\n复检',
    },
]


class RepresentationTests(unittest.TestCase):
    def test_csv_escapes_and_formats(self) -> None:
        body = serialize_csv(RECORDS)
        text = body.decode("utf-8")
        self.assertIn('"校准,完成"', text)
        self.assertIn('"记录 ""异常""\n复检"', text)
        rows = list(csv.DictReader(io.StringIO(text, newline="")))
        self.assertEqual(rows[0]["ammonia_n_mg_l"], "")
        self.assertEqual(rows[0]["ph"], "7.20")
        self.assertEqual(rows[1]["note"], '记录 "异常"\n复检')

    def test_json_preserves_types_and_nulls(self) -> None:
        body = serialize_json(
            RECORDS,
            query={"station_id": "WWTP-A1", "start": "a", "end": "b"},
        )
        document = json.loads(body)
        self.assertEqual(document["count"], 2)
        self.assertIsNone(document["records"][0]["ammonia_n_mg_l"])
        self.assertEqual(document["records"][0]["cod_mg_l"], 12.345)
        self.assertEqual(document["records"][1]["note"], '记录 "异常"\n复检')

    def test_gzip_is_deterministic(self) -> None:
        first = encode_representation(b"x" * 1000, "gzip")
        second = encode_representation(b"x" * 1000, "gzip")
        self.assertEqual(first, second)
        self.assertEqual(gzip.decompress(first), b"x" * 1000)

    def test_etag_depends_on_content_and_encoding(self) -> None:
        identity = b"hello"
        compressed = encode_representation(identity, "gzip")
        identity_etag = compute_etag(
            identity,
            media_type="text/plain",
            content_encoding="identity",
        )
        compressed_etag = compute_etag(
            compressed,
            media_type="text/plain",
            content_encoding="gzip",
        )
        changed_etag = compute_etag(
            b"hello!",
            media_type="text/plain",
            content_encoding="identity",
        )
        self.assertNotEqual(identity_etag, compressed_etag)
        self.assertNotEqual(identity_etag, changed_etag)


if __name__ == "__main__":
    unittest.main()
