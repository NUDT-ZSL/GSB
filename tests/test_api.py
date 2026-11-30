from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from voice_forensics.api import create_app


def _segment(
    segment_id: str,
    path: Path,
    channel: str,
    *,
    start: float = 0.0,
    end: float = 4.0,
) -> dict:
    return {
        "segment_id": segment_id,
        "channel": channel,
        "channels": 1,
        "sample_rate": 8000,
        "start_time": start,
        "end_time": end,
        "wav_path": str(path),
    }


def _register(client: TestClient, make_wav, speaker_id: str = "spkA") -> None:
    segments = [
        _segment(
            "a-land-1",
            make_wav("a-land-1", channel="clean", seed=1),
            "landline",
        ),
        _segment(
            "a-land-2",
            make_wav("a-land-2", channel="clean", seed=2),
            "landline",
        ),
        _segment(
            "a-mob-1",
            make_wav("a-mob-1", channel="mobile", seed=3),
            "mobile",
        ),
        _segment(
            "a-mob-2",
            make_wav("a-mob-2", channel="mobile", seed=4),
            "mobile",
        ),
    ]
    response = client.post(
        "/api/v1/registrations",
        json={"speaker_id": speaker_id, "segments": segments},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid_segment_count"] == 4
    assert body["computed_embedding_count"] == 4


def test_cross_channel_accept_and_same_channel_impostor_reject(
    tmp_path: Path, make_wav
) -> None:
    app = create_app(db_path=tmp_path / "api.sqlite3")
    with TestClient(app) as client:
        _register(client, make_wav)
        same = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "spkA",
                "recording_id": "same-cross-channel",
                "segments": [
                    _segment(
                        "p-same-mobile",
                        make_wav(
                            "p-same-mobile", channel="mobile", seed=7
                        ),
                        "mobile",
                    )
                ],
                "target_far": 0.01,
            },
        )
        assert same.status_code == 200, same.text
        same_report = same.json()["report"]
        assert same_report["overall"]["decision"] == "accept"
        assert same_report["segments"][0]["quality"] == "ok"
        assert same_report["segments"][0]["raw_similarity"] is not None
        assert same_report["threshold"] < 0
        assert same_report["key_evidence"]

        different = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "spkA",
                "recording_id": "different-same-channel",
                "segments": [
                    _segment(
                        "p-diff-mobile",
                        make_wav(
                            "p-diff-mobile",
                            speaker="B",
                            channel="mobile",
                            seed=8,
                        ),
                        "mobile",
                    )
                ],
                "target_far": 0.01,
            },
        )
        assert different.status_code == 200, different.text
        diff_report = different.json()["report"]
        assert diff_report["overall"]["decision"] == "reject"
        assert diff_report["segments"][0]["decision"] == "reject"

        report = client.get(
            f"/api/v1/tasks/{same.json()['task_id']}/report"
        ).json()
        assert report["task_id"] == same.json()["task_id"]
        assert report["text_summary"]
        assert report["calibration"]["method"] == "gaussian_left_tail_fallback"


def test_insufficient_quality_and_errors(tmp_path: Path, make_wav) -> None:
    app = create_app(db_path=tmp_path / "errors.sqlite3")
    with TestClient(app) as client:
        missing_channel = client.post(
            "/api/v1/registrations",
            json={
                "speaker_id": "spkA",
                "segments": [
                    {
                        "segment_id": "x",
                        "channels": 1,
                        "sample_rate": 8000,
                        "samples": [0.0] * 16000,
                    }
                ],
            },
        )
        assert missing_channel.status_code == 422
        assert (
            missing_channel.json()["error"]["code"]
            == "MISSING_CHANNEL_METADATA"
        )

        _register(client, make_wav)
        short = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "spkA",
                "recording_id": "short-record",
                "segments": [
                    _segment(
                        "short",
                        make_wav(
                            "short",
                            channel="mobile",
                            seed=9,
                            duration=1.2,
                        ),
                        "mobile",
                        end=1.2,
                    )
                ],
            },
        )
        assert short.status_code == 422
        assert short.json()["error"]["code"] == "INSUFFICIENT_VOICE"

        invalid_far = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "spkA",
                "recording_id": "bad-far",
                "target_far": 1.5,
                "segments": [
                    _segment(
                        "p-mobile",
                        make_wav("p-mobile", channel="mobile", seed=10),
                        "mobile",
                    )
                ],
            },
        )
        assert invalid_far.status_code == 422
        assert invalid_far.json()["error"]["code"] == "INVALID_TARGET_FAR"

        non_numeric_far = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "spkA",
                "recording_id": "bad-far-type",
                "target_far": "not-a-number",
                "segments": [
                    _segment(
                        "p-mobile-2",
                        make_wav("p-mobile-2", channel="mobile", seed=11),
                        "mobile",
                    )
                ],
            },
        )
        assert non_numeric_far.status_code == 422
        assert (
            non_numeric_far.json()["error"]["code"]
            == "INVALID_TARGET_FAR"
        )

        missing_task = client.get("/api/v1/tasks/not-a-task/report")
        assert missing_task.status_code == 404
        assert missing_task.json()["error"]["code"] == "TASK_NOT_FOUND"


def test_duplicate_reuses_embedding_and_append_keeps_history(
    tmp_path: Path, make_wav
) -> None:
    app = create_app(db_path=tmp_path / "reuse.sqlite3")
    with TestClient(app) as client:
        _register(client, make_wav)
        probe = _segment(
            "p-same",
            make_wav("p-same", channel="mobile", seed=11),
            "mobile",
        )
        body = {
            "speaker_id": "spkA",
            "recording_id": "incremental",
            "segments": [probe],
        }
        first = client.post("/api/v1/verifications", json=body)
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["computed_embedding_count"] == 1
        assert first_body["version_created"] is True
        first_version = first_body["report"]["version"]

        duplicate = client.post("/api/v1/verifications", json=body)
        assert duplicate.status_code == 200, duplicate.text
        duplicate_body = duplicate.json()
        assert duplicate_body["reused_embedding_count"] == 1
        assert duplicate_body["computed_embedding_count"] == 0
        assert duplicate_body["version_created"] is False
        assert duplicate_body["report"]["version"] == first_version
        assert duplicate_body["report"]["score_cache"]["hits"] == 1

        second_probe = _segment(
            "p-second",
            make_wav("p-second", channel="mobile", seed=12),
            "mobile",
        )
        appended = client.post(
            "/api/v1/verifications",
            json={**body, "segments": [probe, second_probe]},
        )
        assert appended.status_code == 200, appended.text
        appended_body = appended.json()
        assert appended_body["reused_embedding_count"] == 1
        assert appended_body["computed_embedding_count"] == 1
        assert appended_body["version_created"] is True
        assert appended_body["report"]["version"] == first_version + 1
        assert (
            len(appended_body["report"]["decision_history"])
            == first_version + 1
        )
        assert appended_body["report"]["score_cache"]["hits"] == 1
        assert appended_body["report"]["score_cache"]["computed"] == 1

        history = client.get(
            f"/api/v1/tasks/{appended_body['task_id']}/history"
        )
        assert history.status_code == 200
        assert len(history.json()["versions"]) == first_version + 1

        version_one = client.get(
            f"/api/v1/tasks/{appended_body['task_id']}/versions/1"
        )
        assert version_one.status_code == 200
        assert version_one.json()["overall"]["valid_segment_count"] == 1


def test_explicit_calibration_is_applied(tmp_path: Path, make_wav) -> None:
    app = create_app(db_path=tmp_path / "calibration.sqlite3")
    with TestClient(app) as client:
        _register(client, make_wav)
        impostors = [-9.0 + index * 0.01 for index in range(100)]
        response = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "spkA",
                "recording_id": "calibrated",
                "target_far": 0.01,
                "calibration": {
                    "impostor_scores": impostors,
                    "target_scores": [-1.0, -0.8, -1.2],
                },
                "segments": [
                    _segment(
                        "p-cal",
                        make_wav("p-cal", channel="mobile", seed=13),
                        "mobile",
                    )
                ],
            },
        )
        assert response.status_code == 200, response.text
        report = response.json()["report"]
        assert (
            report["calibration"]["method"]
            == "empirical_non_target_quantile"
        )
        assert report["calibration"]["non_target_score_count"] == 100
        assert report["calibration"]["estimated_far"] <= 0.01
        assert report["overall"]["decision"] == "accept"


def test_single_registration_uses_explicit_cosine_fallback(
    tmp_path: Path,
) -> None:
    from .conftest import SPEAKER_A, SPEAKER_B, speech_signal

    app = create_app(db_path=tmp_path / "single.sqlite3")
    with TestClient(app) as client:
        enrollment = client.post(
            "/api/v1/registrations",
            json={
                "speaker_id": "single",
                "segments": [
                    {
                        "segment_id": "reg-single",
                        "channel": "mobile",
                        "channels": 1,
                        "sample_rate": 8000,
                        "samples": speech_signal(
                            f0=110,
                            formants=SPEAKER_A,
                            seed=1,
                            channel="mobile",
                        ).tolist(),
                    }
                ],
            },
        )
        assert enrollment.status_code == 200, enrollment.text
        assert enrollment.json()["valid_segment_count"] == 1

        same = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "single",
                "recording_id": "single-same",
                "segments": [
                    {
                        "segment_id": "probe-single-same",
                        "channel": "mobile",
                        "channels": 1,
                        "sample_rate": 8000,
                        "samples": speech_signal(
                            f0=110,
                            formants=SPEAKER_A,
                            seed=2,
                            channel="mobile",
                        ).tolist(),
                    }
                ],
            },
        )
        assert same.status_code == 200, same.text
        report = same.json()["report"]
        assert report["overall"]["decision"] == "accept"
        assert report["threshold"] == 0.60
        assert report["calibration"]["source"] == "builtin_single_registration"
        assert report["segments"][0]["normalization"]["source"] == (
            "single_registration_uncentered"
        )

        different = client.post(
            "/api/v1/verifications",
            json={
                "speaker_id": "single",
                "recording_id": "single-different",
                "segments": [
                    {
                        "segment_id": "probe-single-different",
                        "channel": "mobile",
                        "channels": 1,
                        "sample_rate": 8000,
                        "samples": speech_signal(
                            f0=190,
                            formants=SPEAKER_B,
                            seed=3,
                            channel="mobile",
                        ).tolist(),
                    }
                ],
            },
        )
        assert different.status_code == 200, different.text
        assert different.json()["report"]["overall"]["decision"] == "reject"
