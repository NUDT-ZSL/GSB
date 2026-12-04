import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path

from tunnel_adjudicator.config import load_config
from tunnel_adjudicator.generator import RequestGenerator
from tunnel_adjudicator.pipeline import run_pipeline
from tunnel_adjudicator.server import build_server


ROOT = Path(__file__).resolve().parents[1]


class GeneratorDeterminismTest(unittest.TestCase):
    def test_same_seed_produces_identical_events(self):
        config = load_config(ROOT / "configs" / "sample.json")
        first = RequestGenerator(config).generate()
        second = RequestGenerator(config).generate()
        self.assertEqual(
            json.dumps([item.to_dict() for item in first], sort_keys=True),
            json.dumps([item.to_dict() for item in second], sort_keys=True),
        )
        for record in first:
            if not record.crafted or record.crafted_kind.startswith("anomaly"):
                continue
            self.assertLessEqual(record.arrival_ms, record.process_start_ms)
            self.assertLessEqual(record.process_start_ms, record.process_end_ms)
            for dep in record.dependencies:
                self.assertGreaterEqual(dep.start, record.process_start_ms)
                self.assertLessEqual(dep.end, record.process_end_ms)


class ReadOnlyApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory(prefix="adjudicator-api-")
        config = load_config(ROOT / "configs" / "sample.json")
        run_pipeline(config, cls.tempdir.name)
        cls.server = build_server(str(Path(cls.tempdir.name) / "adjudicator.db"), "127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.tempdir.cleanup()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_health_and_budget_lookup(self):
        status, payload = self._get("/health")
        self.assertEqual(status, 200)
        status, payload = self._get("/api/budget?interface=image_upload")
        self.assertEqual(status, 200)
        self.assertTrue(payload["budget_by_window"])

    def test_window_diff_is_readable(self):
        status, payload = self._get(
            "/api/diff?interface=image_upload&window_a=1&window_b=2"
        )
        self.assertEqual(status, 200)
        self.assertIn("share_delta", payload)
        self.assertIn("dominant_switched", payload)

    def test_post_is_rejected(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/health", data=b"{}", method="POST"
        )
        try:
            urllib.request.urlopen(request, timeout=5).close()
            self.fail("POST 应被拒绝")
        except urllib.error.HTTPError as exc:
            exc.close()
            self.assertEqual(exc.code, 405)
            self.assertEqual(exc.headers["Allow"], "GET, HEAD")


if __name__ == "__main__":
    unittest.main()
