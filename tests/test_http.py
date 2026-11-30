from __future__ import annotations

import json
from threading import Thread
import time
import unittest
import urllib.error
import urllib.request

from gateway.canonical import sign_request
from gateway.http_api import create_server
from tests.helpers import EMPTY_BODY_SHA256, GatewayHarness


class HTTPGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = GatewayHarness()
        self.server = create_server(
            str(self.harness.config_path),
            str(self.harness.db_path),
            port=0,
            quiet=True,
        )
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.envelope = sign_request(
            {
                "method": "POST",
                "path": "/v1/cross-hospital/records/query",
                "query": "b=2&a=1",
                "body_sha256": EMPTY_BODY_SHA256,
                "timestamp": str(int(time.time())),
                "nonce": "http-nonce-001",
                "key_id": self.harness.key_id,
            },
            self.harness.secret,
        )

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.harness.close()

    def request_json(
        self, method: str, path: str, payload: dict | None = None
    ) -> tuple[int, dict]:
        body = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_adjudicate_and_audit_review_endpoints(self) -> None:
        status, decision = self.request_json(
            "POST", "/v1/adjudicate", self.envelope
        )
        self.assertEqual(status, 200)
        self.assertEqual(decision["decision"], "ALLOW")
        audit_id = decision["audit_id"]

        status, audit = self.request_json(
            "GET", f"/v1/audit/{audit_id}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(audit["audit"]["audit_id"], audit_id)
        self.assertEqual(
            audit["audit"]["payload"]["final_decision"], "ALLOW"
        )

        status, review = self.request_json(
            "POST", "/v1/audit/review", {"audit_id": audit_id}
        )
        self.assertEqual(status, 200)
        self.assertTrue(review["consistent"])

        status, health = self.request_json("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")

        status, ledger = self.request_json("GET", "/v1/audit/verify")
        self.assertEqual(status, 200)
        self.assertTrue(ledger["consistent"])

    def test_malformed_json_returns_business_error(self) -> None:
        request = urllib.request.Request(
            self.base_url + "/v1/adjudicate",
            data=b"{not-json",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as context:
            urllib.request.urlopen(request, timeout=5)
        error = context.exception
        self.assertEqual(error.code, 400)
        payload = json.loads(error.read().decode("utf-8"))
        error.close()
        self.assertEqual(payload["reason_code"], "INVALID_JSON")

    def test_unknown_route_is_json_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as context:
            urllib.request.urlopen(
                self.base_url + "/does-not-exist", timeout=5
            )
        error = context.exception
        self.assertEqual(error.code, 404)
        payload = json.loads(error.read().decode("utf-8"))
        error.close()
        self.assertEqual(payload["status"], "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
