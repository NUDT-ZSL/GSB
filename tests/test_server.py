from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from wwtp_http.dataset import generate_dataset
from wwtp_http.server import create_server

QUERY = (
    "/api/monitoring?station=WWTP-A1"
    "&start=2026-11-01T00:00:00Z"
    "&end=2026-11-01T06:00:00Z"
)


class ServerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary_dir = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.temporary_dir.name)
        cls.dataset = generate_dataset(cls.data_dir)
        cls.server = create_server(
            "127.0.0.1",
            0,
            data_dir=cls.data_dir,
            verbose=False,
        )
        cls.thread = threading.Thread(
            target=cls.server.serve_forever,
            daemon=True,
        )
        cls.thread.start()
        cls.port = int(cls.server.server_address[1])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.temporary_dir.cleanup()

    def request(
        self,
        path: str,
        headers: dict[str, str] | None = None,
        method: str = "GET",
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            body = response.read()
            response_headers = {
                name.lower(): value for name, value in response.getheaders()
            }
            return response.status, response_headers, body
        finally:
            connection.close()

    def test_default_export_matches_manifest(self) -> None:
        entry = self.dataset.files["monitoring.json"]
        status, headers, body = self.request(
            "/api/monitoring",
            {"Accept": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, (self.data_dir / "monitoring.json").read_bytes())
        self.assertEqual(headers["etag"], entry["etag"])

    def test_range_is_raw_identity_slice(self) -> None:
        status, headers, full = self.request(
            QUERY,
            {"Accept": "text/csv", "Accept-Encoding": "identity"},
        )
        self.assertEqual(status, 200)
        status, range_headers, partial = self.request(
            QUERY,
            {"Accept": "text/csv", "Range": "bytes=10-29"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(partial, full[10:30])
        self.assertEqual(
            range_headers["content-range"],
            f"bytes 10-29/{len(full)}",
        )

    def test_if_range_stale_returns_full_200(self) -> None:
        status, headers, full = self.request(
            QUERY,
            {"Accept": "text/csv", "Accept-Encoding": "identity"},
        )
        self.assertEqual(status, 200)
        status, range_headers, body = self.request(
            QUERY,
            {
                "Accept": "text/csv",
                "Range": "bytes=0-9",
                "If-Range": '"not-current"',
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, full)
        self.assertNotIn("content-range", range_headers)

    def test_416_reports_length(self) -> None:
        status, headers, body = self.request(
            QUERY,
            {"Accept": "text/csv", "Range": "bytes=999999-"},
        )
        self.assertEqual(status, 416)
        self.assertTrue(headers["content-range"].startswith("bytes */"))
        document = json.loads(body)
        self.assertEqual(document["error"]["code"], "range_not_satisfiable")

    def test_406_lists_supported_combinations(self) -> None:
        status, _headers, body = self.request(
            QUERY,
            {"Accept": "application/xml"},
        )
        self.assertEqual(status, 406)
        document = json.loads(body)
        self.assertEqual(
            len(document["supported_representations"]),
            4,
        )


if __name__ == "__main__":
    unittest.main()
