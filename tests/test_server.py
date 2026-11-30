from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from workbench.server import WorkbenchHandler


ROOT = Path(__file__).resolve().parent.parent


class ServerApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), WorkbenchHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        host, port = cls.server.server_address
        cls.base = f"http://{host}:{port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request_json(self, path: str, payload: dict | None = None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read())
            finally:
                error.close()

    def test_bootstrap_and_static_ui_are_local(self) -> None:
        status, payload = self.request_json("/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(len(payload["samples"]), 3)
        with urllib.request.urlopen(f"{self.base}/", timeout=5) as response:
            body = response.read().decode("utf-8")
        self.assertIn("EVENT OPS", body)
        self.assertIn("/static/app.js", body)

    def test_execute_returns_complete_result(self) -> None:
        config = json.loads(
            (ROOT / "config" / "standard_event_batch.json").read_text(
                encoding="utf-8"
            )
        )
        status, payload = self.request_json("/api/execute", config)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        result = payload["result"]
        self.assertEqual(result["meta"]["event_count"], 64)
        self.assertTrue(result["comparison"]["all_matched"])
        self.assertEqual(result["adjudication"]["record_count"], 18)

    def test_business_error_has_no_partial_result(self) -> None:
        config = {
            "events": [0, 4],
            "windows": [0, 0],
            "embedding_table": [[1.0], [2.0]],
            "options": {"chunk_size": 1},
        }
        status, payload = self.request_json("/api/execute", config)
        self.assertEqual(status, 422)
        self.assertFalse(payload["ok"])
        self.assertNotIn("result", payload)
        self.assertEqual(payload["error"]["code"], "E_INDEX_OUT_OF_RANGE")
        self.assertEqual(payload["error"]["config_item"], "events[1]")


if __name__ == "__main__":
    unittest.main()
