from __future__ import annotations

import base64
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pondstore.crc32c import crc32c
from pondstore.digests import digest_bytes, manifest_digest, verify_declared_digest
from pondstore.http_api import make_server

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> dict[str, Any]:
        return json.loads(self.body.decode("utf-8"))


class RunningService:
    def __init__(self, data_dir: Path) -> None:
        self.server = make_server(
            "127.0.0.1", 0, data_dir, access_log=False
        )
        self.host, self.port = self.server.server_address[:2]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(
        self,
        method: str,
        path: str,
        body: bytes | dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        request_headers = dict(headers or {})
        payload: bytes | None
        if isinstance(body, dict):
            payload = json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        else:
            payload = body
        if payload is None:
            payload = b""
        connection = http.client.HTTPConnection(
            self.host, self.port, timeout=20
        )
        connection.request(method, path, body=payload, headers=request_headers)
        response = connection.getresponse()
        data = response.read()
        response_headers = {
            key.lower(): value for key, value in response.getheaders()
        }
        connection.close()
        return Response(response.status, response_headers, data)

    def put_part(
        self,
        session_id: str,
        part_number: int,
        data: bytes,
        algorithm: str,
        digest_override: str | None = None,
    ) -> Response:
        digest = digest_override or digest_bytes(data, algorithm)
        return self.request(
            "PUT",
            f"/api/uploads/{session_id}/parts/{part_number}",
            data,
            {
                "Content-Type": "application/octet-stream",
                "X-Segment-Digest": digest,
            },
        )


class UploadServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tempdir.name)
        self.service = RunningService(self.data_dir)

    def tearDown(self) -> None:
        self.service.stop()
        self.tempdir.cleanup()

    def restart_service(self) -> None:
        self.service.stop()
        self.service = RunningService(self.data_dir)

    def create_session(
        self,
        *,
        key: str = "camera/pond-1/recording.mp4",
        category: str = "video",
        content_type: str = "video/mp4",
        expected_parts: int = 3,
        lease_deadline: int | None = None,
        expected_merge_digest: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "bucket": "pond-archive",
            "key": key,
            "content_type": content_type,
            "category": category,
            "expected_parts": expected_parts,
        }
        if lease_deadline is not None:
            payload["lease_deadline"] = lease_deadline
        if expected_merge_digest is not None:
            payload["expected_merge_digest"] = expected_merge_digest
        response = self.service.request("POST", "/api/uploads", payload)
        self.assertEqual(response.status, 201, response.json)
        return response.json

    @staticmethod
    def object_path(bucket: str, key: str, suffix: str = "") -> str:
        base = f"/api/objects/{quote(bucket, safe='')}/{quote(key, safe='')}"
        return base + suffix

    def test_crc32c_known_vector(self) -> None:
        self.assertEqual(f"{crc32c(b'123456789'):08x}", "e3069283")
        payload = b"123456789"
        sha_digest = digest_bytes(payload, "sha256")
        prefix = sha_digest[7:23]
        matches, normalized = verify_declared_digest(
            prefix, "sha256", sha_digest
        )
        self.assertTrue(matches)
        self.assertEqual(normalized, f"sha256:{prefix}")

    def test_create_validation_and_active_conflict(self) -> None:
        invalid = self.service.request(
            "POST",
            "/api/uploads",
            {
                "bucket": "b",
                "key": "k",
                "content_type": "video/mp4",
                "category": "video",
                "expected_parts": 0,
            },
        )
        self.assertEqual(invalid.status, 400)
        self.assertEqual(invalid.json["code"], "E_INVALID_PART_COUNT")

        created = self.create_session(expected_parts=3)
        self.assertTrue(created["session_id"].startswith("upl_"))
        self.assertTrue(created["upload_id"].startswith("tmp_"))
        self.assertEqual(created["accepted_parts"], [])
        self.assertEqual(created["missing_parts"], [1, 2, 3])
        self.assertEqual(
            created["part_algorithms"],
            {"1": "crc32c", "2": "sha256", "3": "crc32c"},
        )

        conflict = self.service.request(
            "POST",
            "/api/uploads",
            {
                "bucket": "pond-archive",
                "key": "camera/pond-1/recording.mp4",
                "content_type": "video/mp4",
                "category": "video",
                "expected_parts": 2,
            },
        )
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.json["code"], "E_SESSION_CONFLICT")
        self.assertEqual(
            conflict.json["existing_session_id"], created["session_id"]
        )

        create_barrier = threading.Barrier(8)

        def create_same_key(_: int) -> Response:
            create_barrier.wait(timeout=10)
            return self.service.request(
                "POST",
                "/api/uploads",
                {
                    "bucket": "pond-archive",
                    "key": "camera/pond-1/create-race.mp4",
                    "content_type": "video/mp4",
                    "category": "video",
                    "expected_parts": 2,
                },
            )

        with ThreadPoolExecutor(max_workers=8) as executor:
            create_responses = list(executor.map(create_same_key, range(8)))
        self.assertEqual(
            sorted(response.status for response in create_responses),
            [201] + [409] * 7,
        )
        self.assertEqual(
            {
                response.json["code"]
                for response in create_responses
                if response.status == 409
            },
            {"E_SESSION_CONFLICT"},
        )

        missing = self.service.request(
            "PUT",
            "/api/uploads/upl_does_not_exist/parts/1",
            b"x",
            {"X-Segment-Digest": "crc32c:00000000"},
        )
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json["code"], "E_SESSION_NOT_FOUND")

    def test_digest_idempotency_conflict_and_lifecycle_events(self) -> None:
        session = self.create_session(
            key="logs/pond-1/monitor.log",
            category="log",
            content_type="text/plain",
            expected_parts=2,
        )
        session_id = session["session_id"]
        first = b"temperature=24.5\n oxygen=6.1\n"
        algorithm = session["part_algorithms"]["1"]
        self.assertEqual(algorithm, "sha256")

        bad = self.service.put_part(
            session_id,
            1,
            first,
            algorithm,
            digest_override="sha256:" + ("0" * 64),
        )
        self.assertEqual(bad.status, 422)
        self.assertEqual(bad.json["code"], "E_SEGMENT_DIGEST")
        after_bad = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(after_bad["accepted_parts"], [])

        accepted = self.service.put_part(session_id, 1, first, algorithm)
        self.assertEqual(accepted.status, 201, accepted.json)
        self.assertFalse(accepted.json["idempotent"])

        idempotent = self.service.put_part(session_id, 1, first, algorithm)
        self.assertEqual(idempotent.status, 200, idempotent.json)
        self.assertTrue(idempotent.json["idempotent"])
        self.assertEqual(idempotent.json["accepted_parts"], [1])

        second = b"temperature=25.1\n oxygen=5.9\n"
        conflict = self.service.put_part(
            session_id, 1, second, algorithm
        )
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.json["code"], "E_SEGMENT_CONFLICT")
        after_conflict = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(after_conflict["accepted_parts"], [1])
        self.assertEqual(after_conflict["missing_parts"], [2])

        invalid_zero = self.service.put_part(
            session_id, 0, b"x", algorithm
        )
        self.assertEqual(invalid_zero.status, 400)
        self.assertEqual(invalid_zero.json["code"], "E_INVALID_PART")
        invalid_high = self.service.put_part(
            session_id, 3, b"x", algorithm
        )
        self.assertEqual(invalid_high.status, 400)
        self.assertEqual(invalid_high.json["code"], "E_INVALID_PART")

        evidence = self.service.request(
            "GET", f"/api/uploads/{session_id}/evidence"
        ).json
        event_types = [event["event_type"] for event in evidence["events"]]
        self.assertIn("segment_digest_rejected", event_types)
        self.assertIn("segment_accepted", event_types)
        self.assertIn("segment_idempotent", event_types)
        self.assertIn("segment_conflict", event_types)
        self.assertEqual(
            evidence["integrity"]["db_parts"],
            evidence["integrity"]["disk_parts"],
        )

    def test_out_of_order_resume_survives_restart(self) -> None:
        session = self.create_session(expected_parts=4)
        session_id = session["session_id"]
        algorithms = session["part_algorithms"]
        chunks = {
            number: (f"segment-{number}|".encode() * (50 + number))
            for number in range(1, 5)
        }
        for number in (4, 2):
            response = self.service.put_part(
                session_id,
                number,
                chunks[number],
                algorithms[str(number)],
            )
            self.assertEqual(response.status, 201, response.json)

        before = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(before["accepted_parts"], [2, 4])
        self.assertEqual(before["missing_parts"], [1, 3])
        self.assertEqual(before["retry_parts"], [1, 3])

        incomplete = self.service.request(
            "POST", f"/api/uploads/{session_id}/complete", {}
        )
        self.assertEqual(incomplete.status, 409)
        self.assertEqual(incomplete.json["code"], "E_INCOMPLETE")
        self.assertEqual(incomplete.json["missing_parts"], [1, 3])

        self.restart_service()
        after = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(after["accepted_parts"], [2, 4])
        self.assertEqual(after["missing_parts"], [1, 3])
        self.assertEqual(after["retry_parts"], [1, 3])

        for number in after["retry_parts"]:
            response = self.service.put_part(
                session_id,
                number,
                chunks[number],
                after["part_algorithms"][str(number)],
            )
            self.assertEqual(response.status, 201, response.json)
        completed = self.service.request(
            "POST", f"/api/uploads/{session_id}/complete", {}
        )
        self.assertEqual(completed.status, 200, completed.json)
        content = self.service.request(
            "GET",
            self.object_path(
                "pond-archive", "camera/pond-1/recording.mp4", "/content"
            ),
        )
        self.assertEqual(
            content.body, b"".join(chunks[number] for number in range(1, 5))
        )

    def test_concurrent_distinct_parts_and_same_part_races(self) -> None:
        session = self.create_session(expected_parts=5)
        session_id = session["session_id"]
        algorithms = session["part_algorithms"]
        chunks = {
            number: (f"concurrent-part-{number}\n".encode() * (100 + number))
            for number in range(1, 6)
        }

        barrier = threading.Barrier(5)

        def upload(number: int) -> Response:
            barrier.wait(timeout=10)
            return self.service.put_part(
                session_id,
                number,
                chunks[number],
                algorithms[str(number)],
            )

        with ThreadPoolExecutor(max_workers=5) as executor:
            responses = list(executor.map(upload, range(1, 6)))
        self.assertEqual([response.status for response in responses], [201] * 5)
        query = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(query["accepted_parts"], [1, 2, 3, 4, 5])

        duplicate_session = self.create_session(
            key="camera/pond-1/same-content-race.mp4",
            expected_parts=2,
        )
        same_barrier = threading.Barrier(8)
        duplicate_chunk = b"same-content-race\n" * 91

        def duplicate() -> Response:
            same_barrier.wait(timeout=10)
            return self.service.put_part(
                duplicate_session["session_id"],
                1,
                duplicate_chunk,
                duplicate_session["part_algorithms"]["1"],
            )

        with ThreadPoolExecutor(max_workers=8) as executor:
            duplicate_responses = list(executor.map(lambda _: duplicate(), range(8)))
        statuses = sorted(response.status for response in duplicate_responses)
        self.assertEqual(statuses, [200] * 7 + [201])
        self.assertEqual(
            sum(1 for item in duplicate_responses if item.status == 201), 1
        )

        race_session = self.create_session(
            key="camera/pond-1/same-part-race.mp4",
            expected_parts=2,
        )
        conflict_barrier = threading.Barrier(6)
        variants = [f"variant-{index}".encode() * 80 for index in range(6)]

        def conflicting(index: int) -> Response:
            conflict_barrier.wait(timeout=10)
            return self.service.put_part(
                race_session["session_id"],
                1,
                variants[index],
                race_session["part_algorithms"]["1"],
            )

        with ThreadPoolExecutor(max_workers=6) as executor:
            conflicting_responses = list(
                executor.map(conflicting, range(6))
            )
        conflicting_statuses = sorted(
            response.status for response in conflicting_responses
        )
        self.assertEqual(conflicting_statuses, [201] + [409] * 5)
        conflict_codes = {
            response.json["code"]
            for response in conflicting_responses
            if response.status == 409
        }
        self.assertEqual(conflict_codes, {"E_SEGMENT_CONFLICT"})
        race_query = self.service.request(
            "GET", f"/api/uploads/{race_session['session_id']}"
        ).json
        self.assertEqual(race_query["accepted_parts"], [1])

        evidence = self.service.request(
            "GET", f"/api/uploads/{session_id}/evidence"
        ).json
        self.assertTrue(evidence["integrity"]["segment_set_consistent"])
        self.assertEqual(evidence["integrity"]["db_parts"], [1, 2, 3, 4, 5])

    def test_complete_versions_old_content_and_digest_failure(self) -> None:
        session = self.create_session(expected_parts=3)
        session_id = session["session_id"]
        algorithms = session["part_algorithms"]
        chunks = [
            b"REEL-ONE-A\n" * 31,
            b"REEL-ONE-B\n" * 47,
            b"REEL-ONE-C\n" * 59,
        ]
        merged_v1 = b"".join(chunks)
        for number in (3, 1, 2):
            response = self.service.put_part(
                session_id,
                number,
                chunks[number - 1],
                algorithms[str(number)],
            )
            self.assertEqual(response.status, 201, response.json)

        wrong = self.service.request(
            "POST",
            f"/api/uploads/{session_id}/complete",
            {"expected_merge_digest": "sha256:" + ("f" * 64)},
        )
        self.assertEqual(wrong.status, 422)
        self.assertEqual(wrong.json["code"], "E_MERGE_DIGEST")
        still_open = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(still_open["status"], "in_progress")

        expected_v1 = "sha256:" + hashlib.sha256(merged_v1).hexdigest()
        completed = self.service.request(
            "POST",
            f"/api/uploads/{session_id}/complete",
            {"expected_merge_digest": expected_v1},
        )
        self.assertEqual(completed.status, 200, completed.json)
        self.assertEqual(completed.json["version_id"], "v1")
        self.assertEqual(completed.json["object_sha256"], expected_v1)
        self.assertEqual(completed.json["size_bytes"], len(merged_v1))
        self.assertEqual(
            completed.json["merge_order_digest"],
            manifest_digest(completed.json["segment_manifest"]),
        )

        content = self.service.request(
            "GET", self.object_path("pond-archive", "camera/pond-1/recording.mp4", "/content")
        )
        self.assertEqual(content.status, 200)
        self.assertEqual(content.body, merged_v1)
        self.assertEqual(content.headers["x-object-version"], "v1")

        duplicate_complete = self.service.request(
            "POST", f"/api/uploads/{session_id}/complete", {}
        )
        self.assertEqual(duplicate_complete.status, 409)
        self.assertEqual(
            duplicate_complete.json["code"], "E_ALREADY_COMPLETED"
        )
        closed_part = self.service.put_part(
            session_id, 1, chunks[0], algorithms["1"]
        )
        self.assertEqual(closed_part.status, 410)
        self.assertEqual(closed_part.json["code"], "E_SESSION_CLOSED")

        session2 = self.create_session(expected_parts=2)
        chunks2 = [b"REEL-TWO-A\n" * 23, b"REEL-TWO-B\n" * 29]
        merged_v2 = b"".join(chunks2)
        for number in (2, 1):
            response = self.service.put_part(
                session2["session_id"],
                number,
                chunks2[number - 1],
                session2["part_algorithms"][str(number)],
            )
            self.assertEqual(response.status, 201, response.json)
        complete2 = self.service.request(
            "POST", f"/api/uploads/{session2['session_id']}/complete", {}
        )
        self.assertEqual(complete2.status, 200, complete2.json)
        self.assertEqual(complete2.json["version_id"], "v2")

        current = self.service.request(
            "GET", self.object_path("pond-archive", "camera/pond-1/recording.mp4")
        ).json
        self.assertEqual(current["version_id"], "v2")
        versions = self.service.request(
            "GET",
            self.object_path(
                "pond-archive", "camera/pond-1/recording.mp4", "/versions"
            ),
        ).json["versions"]
        self.assertEqual([item["version_id"] for item in versions], ["v1", "v2"])

        old_content = self.service.request(
            "GET",
            self.object_path(
                "pond-archive",
                "camera/pond-1/recording.mp4",
                "/versions/v1/content",
            ),
        )
        new_content = self.service.request(
            "GET",
            self.object_path(
                "pond-archive",
                "camera/pond-1/recording.mp4",
                "/versions/v2/content",
            ),
        )
        self.assertEqual(old_content.body, merged_v1)
        self.assertEqual(new_content.body, merged_v2)

        evidence = self.service.request(
            "GET", f"/api/uploads/{session_id}/evidence"
        ).json
        self.assertEqual(
            evidence["session"]["object_sha256"], expected_v1
        )
        self.assertEqual(
            evidence["merge_order_digest"],
            completed.json["merge_order_digest"],
        )
        self.assertTrue(evidence["integrity"]["segment_set_consistent"])
        self.assertTrue(evidence["integrity"]["visible_version_is_current"] is False)

    def test_cancel_timeout_cleanup_and_post_close_semantics(self) -> None:
        session = self.create_session(expected_parts=2)
        session_id = session["session_id"]
        response = self.service.put_part(
            session_id,
            1,
            b"cancelled segment\n" * 10,
            session["part_algorithms"]["1"],
        )
        self.assertEqual(response.status, 201)
        upload_id = session["upload_id"]
        self.assertTrue((self.data_dir / "tmp" / upload_id).exists())

        cancelled = self.service.request(
            "POST", f"/api/uploads/{session_id}/cancel", {}
        )
        self.assertEqual(cancelled.status, 200, cancelled.json)
        self.assertEqual(cancelled.json["status"], "cancelled")
        self.assertEqual(cancelled.json["accepted_parts"], [])
        self.assertFalse((self.data_dir / "tmp" / upload_id).exists())
        self.assertFalse((self.data_dir / "segments" / session_id).exists())
        self.assertEqual(
            list((self.data_dir / "objects").glob("**/*.bin")), []
        )

        after_cancel = self.service.put_part(
            session_id,
            1,
            b"late segment\n",
            session["part_algorithms"]["1"],
        )
        self.assertEqual(after_cancel.status, 410)
        self.assertEqual(after_cancel.json["code"], "E_SESSION_CLOSED")
        query = self.service.request(
            "GET", f"/api/uploads/{session_id}"
        ).json
        self.assertEqual(query["status"], "cancelled")
        self.assertEqual(query["accepted_parts"], [])
        self.assertFalse(query["available"])

        replacement = self.create_session(
            key="camera/pond-1/recording.mp4", expected_parts=2
        )
        self.assertNotEqual(replacement["session_id"], session_id)

        clock = self.service.request("GET", "/api/clock").json["logical_time"]
        expiring = self.create_session(
            key="camera/pond-2/timeout.mp4",
            expected_parts=2,
            lease_deadline=clock + 5,
        )
        expiring_id = expiring["session_id"]
        accepted = self.service.put_part(
            expiring_id,
            1,
            b"expires soon\n" * 9,
            expiring["part_algorithms"]["1"],
        )
        self.assertEqual(accepted.status, 201)
        cleanup = self.service.request(
            "POST",
            "/api/maintenance/cleanup",
            {"logical_time": clock + 6},
        )
        self.assertEqual(cleanup.status, 200, cleanup.json)
        self.assertIn(expiring_id, cleanup.json["expired_session_ids"])
        expired_query = self.service.request(
            "GET", f"/api/uploads/{expiring_id}"
        ).json
        self.assertEqual(expired_query["status"], "expired")
        self.assertEqual(expired_query["accepted_parts"], [])
        self.assertFalse(
            (self.data_dir / "tmp" / expiring["upload_id"]).exists()
        )
        late = self.service.put_part(
            expiring_id,
            1,
            b"too late\n",
            expiring["part_algorithms"]["1"],
        )
        self.assertEqual(late.status, 410)
        self.assertEqual(late.json["code"], "E_SESSION_CLOSED")
        completed_attempt = self.service.request(
            "POST", f"/api/uploads/{expiring_id}/complete", {}
        )
        self.assertEqual(completed_attempt.status, 410)
        self.assertEqual(
            completed_attempt.json["code"], "E_SESSION_CLOSED"
        )
        evidence = self.service.request(
            "GET", f"/api/uploads/{expiring_id}/evidence"
        ).json
        self.assertIn(
            "session_expired",
            [event["event_type"] for event in evidence["events"]],
        )

    def test_json_part_upload_and_malformed_request_recovery(self) -> None:
        session = self.create_session(
            key="logs/pond-1/json.log",
            category="log",
            content_type="text/plain",
            expected_parts=2,
        )
        data = b"json segment payload\n" * 7
        digest = digest_bytes(data, session["part_algorithms"]["1"])
        response = self.service.request(
            "POST",
            f"/api/uploads/{session['session_id']}/parts",
            {
                "part_number": 1,
                "data_base64": base64.b64encode(data).decode("ascii"),
                "digest": digest,
            },
        )
        self.assertEqual(response.status, 201, response.json)

        malformed = self.service.request(
            "POST",
            "/api/uploads",
            b"{not-json",
            {"Content-Type": "application/json"},
        )
        self.assertEqual(malformed.status, 400)
        self.assertEqual(malformed.json["code"], "E_INVALID_REQUEST")
        health = self.service.request("GET", "/healthz")
        self.assertEqual(health.status, 200)
        still_there = self.service.request(
            "GET", f"/api/uploads/{session['session_id']}"
        ).json
        self.assertEqual(still_there["accepted_parts"], [1])

    def test_nested_metadata_query_part_chunked_and_object_aliases(self) -> None:
        create = self.service.request(
            "POST",
            "/api/uploads",
            {
                "bucket": "pond-archive",
                "key": "nested/metadata.log",
                "metadata": {
                    "content_type": "text/plain",
                    "category": "monitoring_log",
                    "expected_parts": 2,
                },
            },
        )
        self.assertEqual(create.status, 201, create.json)
        session = create.json
        session_id = session["session_id"]
        self.assertEqual(session["category"], "log")
        self.assertEqual(session["temporary_object_id"], session["upload_id"])

        part_one = b"nested metadata segment one\n" * 11
        first = self.service.request(
            "POST",
            f"/api/uploads/{session_id}/parts?partNumber=1",
            part_one,
            {
                "Content-Type": "application/octet-stream",
                "X-Segment-Digest": digest_bytes(
                    part_one, session["part_algorithms"]["1"]
                ),
            },
        )
        self.assertEqual(first.status, 201, first.json)

        part_two = b"nested metadata segment two\n" * 13
        digest_two = digest_bytes(
            part_two, session["part_algorithms"]["2"]
        )
        connection = http.client.HTTPConnection(
            self.service.host, self.service.port, timeout=20
        )
        connection.putrequest(
            "PUT", f"/api/uploads/{session_id}/parts/2"
        )
        connection.putheader("Content-Type", "application/octet-stream")
        connection.putheader("X-Segment-Digest", digest_two)
        connection.putheader("Transfer-Encoding", "chunked")
        connection.endheaders()
        connection.send(
            f"{len(part_two):x}\r\n".encode("ascii")
            + part_two
            + b"\r\n0\r\n\r\n"
        )
        chunked_response = connection.getresponse()
        chunked_body = json.loads(chunked_response.read().decode("utf-8"))
        connection.close()
        self.assertEqual(chunked_response.status, 201, chunked_body)

        completed = self.service.request(
            "POST", f"/api/uploads/{session_id}/complete", {}
        )
        self.assertEqual(completed.status, 200, completed.json)
        meta = self.service.request(
            "GET",
            "/api/objects?bucket=pond-archive&key="
            + quote("nested/metadata.log", safe=""),
        )
        self.assertEqual(meta.status, 200, meta.json)
        self.assertEqual(meta.json["version_id"], "v1")

        versions = self.service.request(
            "GET",
            "/api/objects/versions?bucket=pond-archive&key="
            + quote("nested/metadata.log", safe=""),
        )
        self.assertEqual(versions.status, 200, versions.json)
        self.assertEqual(len(versions.json["versions"]), 1)

        content_path = self.object_path(
            "pond-archive", "nested/metadata.log", "/content"
        )
        head = self.service.request("HEAD", content_path)
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assertEqual(
            int(head.headers["content-length"]), len(part_one) + len(part_two)
        )

    def test_sample_vectors_end_to_end(self) -> None:
        vectors_path = ROOT / "samples" / "vectors.json"
        if not vectors_path.exists():
            self.skipTest("sample vectors have not been generated")
        vectors = json.loads(vectors_path.read_text(encoding="utf-8"))["vectors"]
        sample = vectors["video"]
        session = self.create_session(
            key="samples/camera-vector.mp4",
            category=sample["category"],
            content_type=sample["content_type"],
            expected_parts=sample["expected_parts"],
            expected_merge_digest=sample["object_sha256"],
        )
        for part in reversed(sample["parts"]):
            data = (ROOT / "samples" / part["file"]).read_bytes()
            self.assertEqual(len(data), part["size_bytes"])
            self.assertEqual(
                digest_bytes(data, part["algorithm"]), part["digest"]
            )
            response = self.service.put_part(
                session["session_id"],
                part["part_number"],
                data,
                part["algorithm"],
                digest_override=part["digest"],
            )
            self.assertEqual(response.status, 201, response.json)
        merged = (ROOT / "samples" / sample["merged_file"]).read_bytes()
        completed = self.service.request(
            "POST", f"/api/uploads/{session['session_id']}/complete", {}
        )
        self.assertEqual(completed.status, 200, completed.json)
        self.assertEqual(completed.json["object_sha256"], sample["object_sha256"])
        self.assertEqual(
            completed.json["merge_order_digest"],
            sample["merge_order_digest"],
        )
        fetched = self.service.request(
            "GET",
            self.object_path(
                "pond-archive", "samples/camera-vector.mp4", "/content"
            ),
        )
        self.assertEqual(fetched.body, merged)


if __name__ == "__main__":
    unittest.main()

