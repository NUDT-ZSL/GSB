from __future__ import annotations

import threading
from pathlib import Path

import requests

from battery_lab.db import LabRepository, load_config
from battery_lab.recommender import RecommendationEngine
from battery_lab.server import create_server


def test_http_api_contract_and_byte_stable_recommendations(tmp_path: Path) -> None:
    config = dict(load_config())
    config["database_path"] = str(tmp_path / "api.sqlite3")
    repository = LabRepository(config)
    repository.initialize(reset=True)
    engine = RecommendationEngine(repository, config)
    server = create_server("127.0.0.1", 0, repository, engine, config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        page = requests.get(base + "/", timeout=5)
        assert page.status_code == 200
        assert "电池可靠性试验优先级推荐台" in page.text
        assert page.headers["Content-Type"].startswith("text/html")

        first = requests.get(base + "/api/batches/B-2026-003/recommendations", timeout=5)
        second = requests.get(base + "/api/batches/B-2026-003/recommendations", timeout=5)
        assert first.status_code == 200
        assert first.content == second.content
        payload = first.json()
        assert payload["recommendations"]
        assert payload["feature_vector"]["values"]

        posted = requests.post(base + "/api/recommend", json={"batch_id": "B-2026-003"}, timeout=5)
        assert posted.status_code == 200
        assert posted.content == first.content

        missing = requests.get(base + "/api/batches/NO-SUCH-BATCH/recommendations", timeout=5)
        assert missing.status_code == 404
        assert missing.json()["error_code"] == "E_BATCH_MISSING"

        incomplete = requests.get(base + "/api/batches/B-2026-021/recommendations", timeout=5)
        assert incomplete.status_code == 422
        assert incomplete.json()["error_code"] == "E_CURVE_INCOMPLETE"
        assert "discharge_curves_missing" in incomplete.json()["details"]["reasons"]

        case_id = payload["recommendations"][0]["supporting_case_ids"][0]
        case_response = requests.get(base + f"/api/cases/{case_id}", timeout=5)
        assert case_response.status_code == 200
        assert case_response.json()["case"]["case_id"] == case_id

        mode_id = payload["recommendations"][0]["failure_modes"][0]["failure_mode_id"]
        mode_response = requests.get(base + f"/api/failure-modes/{mode_id}", timeout=5)
        assert mode_response.status_code == 200
        assert mode_response.json()["failure_mode"]["failure_mode_id"] == mode_id

        no_basis = requests.get(base + "/api/recommend?batch_id=B-2026-019", timeout=5)
        assert no_basis.status_code == 200
        assert no_basis.json()["basis_status"] == "NO_SAME_CHEMISTRY_EVIDENCE"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
