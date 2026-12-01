from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path


DB_FILE = tempfile.NamedTemporaryFile(prefix="gsb-test-", suffix=".sqlite3", delete=False)
DB_FILE.close()
os.environ["GSB_DB_PATH"] = DB_FILE.name

from fastapi.testclient import TestClient  # noqa: E402

from gsb.api import app  # noqa: E402
from gsb.engine import Simulation, compare_ledgers, replay  # noqa: E402
from gsb.loader import canonical_json, load_project  # noqa: E402


ROOT = Path(__file__).resolve().parent.parent
SAMPLE = json.loads((ROOT / "data" / "project.json").read_text(encoding="utf-8"))


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def load(self, project_id: str) -> dict:
        response = self.client.post(
            "/api/projects/load",
            json={
                "project_path": "data/project.json",
                "project_id": project_id,
                "reset": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_event_ledgers_obey_capacity_and_compare(self) -> None:
        pid = "acceptance-batch"
        self.load(pid)
        response = self.client.post(f"/api/projects/{pid}/advance", json={})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertTrue(result["finalized"])
        self.assertEqual(result["advanced_event_count"], 8)

        previous_ledger = None
        for step in result["steps"]:
            ledger = step["ledger"]
            group_map = {group["group_id"]: group for group in ledger["groups"]}
            expected_affected: dict[str, list[int]] = {}
            if previous_ledger is not None:
                link_id = step["event"]["link_id"]
                candidate_groups = list(previous_ledger["groups"])
                candidate_groups.extend(
                    group
                    for group in step["admission"]["admitted"]
                    if group["status"] == "allocated"
                )
                for group in candidate_groups:
                    if group["status"] != "allocated":
                        continue
                    indexes = [
                        segment["segment_index"]
                        for segment in group["segments"]
                        if any(
                            hop["link_id"] == link_id
                            for hop in segment["hops"]
                        )
                    ]
                    if indexes and step["event"]["type"] == "interrupt":
                        expected_affected[group["group_id"]] = indexes
                if step["event"]["type"] == "interrupt":
                    self.assertEqual(
                        step["affected_segment_indexes"], expected_affected
                    )

            for link in ledger["links"]:
                self.assertLessEqual(
                    float(link["used_capacity"]),
                    float(link["capacity"]) + 1e-9,
                )
                self.assertGreaterEqual(float(link["remaining_capacity"]), 0)
            for station in ledger["stations"]:
                self.assertLessEqual(
                    float(station["used_capacity"]),
                    float(station["relay_limit"]) + 1e-9,
                )
            for group in ledger["groups"]:
                if group["status"] != "allocated":
                    continue
                self.assertEqual(
                    group["station_sequence"][0],
                    group["source"],
                )
                self.assertEqual(
                    group["station_sequence"][-1],
                    group["destination"],
                )
                self.assertEqual(
                    len(group["station_sequence"]),
                    len(set(group["station_sequence"])),
                )
                for segment in group["segments"]:
                    self.assertEqual(segment["allocated"], group["length"])
                    for hop in segment["hops"]:
                        self.assertEqual(hop["allocation"], group["length"])
            for group in ledger["unreachable"]:
                self.assertIsInstance(group["primary_cause"], dict)
                self.assertIn(
                    group["primary_cause"]["code"],
                    {
                        "CAPACITY_INSUFFICIENT",
                        "PATH_UNREACHABLE",
                        "LINK_HEALTH_UNQUALIFIED",
                    },
                )
            previous_ledger = ledger

        compare = self.client.post(
            f"/api/projects/{pid}/rebuild/compare"
        )
        self.assertEqual(compare.status_code, 200, compare.text)
        self.assertTrue(compare.json()["consistent"])
        self.assertIsNone(compare.json()["first_divergence"])

    def test_repeated_advance_is_byte_stable(self) -> None:
        pid = "acceptance-repeat"
        self.load(pid)
        first = self.client.post(f"/api/projects/{pid}/advance", json={}).json()
        second = self.client.post(f"/api/projects/{pid}/advance", json={}).json()
        self.assertEqual(first["ledger_digest"], second["ledger_digest"])
        self.assertEqual(canonical_json(first["ledger"]), canonical_json(second["ledger"]))

        ledger_one = self.client.get(f"/api/projects/{pid}/ledger").json()
        ledger_two = self.client.get(f"/api/projects/{pid}/ledger").json()
        self.assertEqual(
            canonical_json(ledger_one["ledger"]),
            canonical_json(ledger_two["ledger"]),
        )

    def test_one_by_one_and_batch_have_same_engine_ledger(self) -> None:
        project = load_project(SAMPLE, provided_project_id="engine-check")
        batch = replay(project, project.events, finalize=True)
        incremental = replay(project, project.events[:4], finalize=False)
        for event in project.events[4:]:
            incremental.advance_event(event)
        incremental.finalize()
        self.assertEqual(
            canonical_json(batch.ledger()),
            canonical_json(incremental.ledger()),
        )
        self.assertTrue(
            compare_ledgers(incremental.ledger(), batch.ledger())["consistent"]
        )

    def test_load_error_is_unified_and_rejects_whole_project(self) -> None:
        bad = {
            "project_id": "invalid-project",
            "stations": [{"id": "A", "relay_limit": 10}],
            "links": [
                {
                    "id": "BAD",
                    "source": "A",
                    "target": "MISSING",
                    "capacity": 0,
                }
            ],
            "groups": [],
            "events": [],
        }
        response = self.client.post(
            "/api/projects/load",
            json={"project": bad, "project_id": "invalid-project"},
        )
        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertEqual(body["error"]["code"], "LINK_ENDPOINT_NOT_FOUND")
        self.assertEqual(body["field"], "links[0].target")
        self.assertGreaterEqual(len(body["errors"]), 2)
        self.assertFalse(
            self.client.get("/api/projects/invalid-project").status_code == 200
        )

    def test_unknown_references_are_reported_with_field_position(self) -> None:
        response = self.client.post(
            "/api/projects/load",
            json={
                "project_id": "bad-capacity",
                "stations": [{"id": "A", "relay_limit": 10}],
                "links": [
                    {
                        "id": "L",
                        "source": "A",
                        "target": "A",
                        "capacity": -1,
                    }
                ],
                "groups": [],
                "events": [],
            },
        )
        self.assertEqual(response.status_code, 422)
        codes = {error["code"] for error in response.json()["errors"]}
        self.assertIn("LINK_CAPACITY_INVALID", codes)
        self.assertIn("LINK_SELF_LOOP", codes)

    def test_per_event_snapshot_query(self) -> None:
        pid = "acceptance-snapshot"
        self.load(pid)
        self.client.post(f"/api/projects/{pid}/advance", json={})
        response = self.client.get(f"/api/projects/{pid}/ledger?step=5")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["step"], 5)
        self.assertEqual(response.json()["logical_time"], 28)

    def test_full_rebuild_reports_first_tampered_allocation(self) -> None:
        pid = "acceptance-divergence"
        self.load(pid)
        self.client.post(f"/api/projects/{pid}/advance", json={})
        ledger = self.client.get(f"/api/projects/{pid}/ledger").json()["ledger"]
        expected_group = None
        expected_segment = None
        expected_hop = None
        for group in ledger["groups"]:
            for segment in group["segments"]:
                if segment["hops"]:
                    expected_group = group["group_id"]
                    expected_segment = segment["segment_index"]
                    expected_hop = segment["hops"][0]
                    expected_hop["allocation"] += 1
                    break
            if expected_hop is not None:
                break
        self.assertIsNotNone(expected_hop)
        with sqlite3.connect(DB_FILE.name) as connection:
            connection.execute(
                "UPDATE projects SET ledger_json = ? WHERE project_id = ?",
                (canonical_json(ledger), pid),
            )
        response = self.client.post(
            f"/api/projects/{pid}/rebuild/compare"
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["consistent"])
        first = body["first_divergence"]
        self.assertEqual(first["group_id"], expected_group)
        self.assertEqual(first["segment_index"], expected_segment)
        self.assertEqual(first["link_id"], expected_hop["link_id"])
        self.assertEqual(
            first["incremental_allocation"],
            expected_hop["allocation"],
        )
        self.assertNotEqual(
            first["incremental_allocation"],
            first["full_rebuild_allocation"],
        )

    def test_unreachable_primary_cause_is_single_and_classified(self) -> None:
        base = {
            "stations": [
                {"id": station_id, "relay_limit": 1000}
                for station_id in ("A", "B", "D", "C")
            ],
            "links": [
                {
                    "id": "L1",
                    "source": "A",
                    "target": "B",
                    "capacity": 100,
                },
                {
                    "id": "L2",
                    "source": "B",
                    "target": "D",
                    "capacity": 100,
                },
            ],
            "events": [],
        }

        capacity_project = dict(base)
        capacity_project["groups"] = [
            {
                "id": "G",
                "source": "A",
                "destination": "D",
                "length": 150,
                "priority": 1,
            }
        ]
        path_project = dict(base)
        path_project["groups"] = [
            {
                "id": "G",
                "source": "C",
                "destination": "D",
                "length": 10,
                "priority": 1,
            }
        ]
        health_project = dict(base)
        health_project["groups"] = [
            {
                "id": "G",
                "source": "A",
                "destination": "D",
                "length": 10,
                "priority": 1,
                "arrival_time": 5,
            }
        ]
        health_project["events"] = [
            {"id": "E", "time": 1, "type": "interrupt", "link_id": "L1"}
        ]

        capacity_sim = Simulation(load_project(capacity_project))
        capacity_sim.finalize()
        self.assertEqual(
            capacity_sim.ledger()["unreachable"][0]["primary_cause"]["code"],
            "CAPACITY_INSUFFICIENT",
        )

        path_sim = Simulation(load_project(path_project))
        path_sim.finalize()
        self.assertEqual(
            path_sim.ledger()["unreachable"][0]["primary_cause"]["code"],
            "PATH_UNREACHABLE",
        )

        health_sim = Simulation(load_project(health_project))
        health_sim.advance_event(health_sim.project.events[0])
        health_sim.finalize()
        self.assertEqual(
            health_sim.ledger()["unreachable"][0]["primary_cause"]["code"],
            "LINK_HEALTH_UNQUALIFIED",
        )


if __name__ == "__main__":
    unittest.main()
