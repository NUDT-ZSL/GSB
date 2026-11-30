from __future__ import annotations

import hashlib
import json
import uuid

from fastapi.testclient import TestClient

from app.config import SAMPLES_DIR
from app.main import app
from app.storage import delete_job, load_report


client = TestClient(app)


def _upload(name: str, data: dict[str, str] | None = None):
    with (SAMPLES_DIR / name).open("rb") as handle:
        return client.post(
            "/api/jobs",
            files={"audio": (name, handle, "audio/wav")},
            data=data or {},
        )


def test_submit_and_retrieve_report_exactly():
    job_id = f"pytest-{uuid.uuid4().hex[:16]}"
    response = _upload(
        "learner_errors.wav",
        {"assignment_id": "lesson_001", "job_id": job_id},
    )
    assert response.status_code == 200
    report = response.json()
    assert report["error_counts"] == {
        "substitution": 1,
        "omission": 2,
        "insertion": 2,
    }
    fetched = client.get(f"/api/jobs/{job_id}/report")
    assert fetched.status_code == 200
    assert fetched.json() == report
    ledger = client.get(f"/api/jobs/{job_id}/phoneme-ledger")
    assert ledger.status_code == 200
    assert ledger.json() == report["phoneme_ledger"]
    error_index = client.get(f"/api/jobs/{job_id}/errors")
    assert error_index.status_code == 200
    assert error_index.json() == report["errors"]
    integrity_payload = {
        key: value for key, value in report.items() if key != "integrity"
    }
    assert report["integrity"]["report_sha256"] == hashlib.sha256(
        json.dumps(
            integrity_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()

    repeated = _upload(
        "learner_errors.wav",
        {"assignment_id": "lesson_001", "job_id": job_id},
    )
    assert repeated.status_code == 200
    assert repeated.json() == report
    delete_job(job_id)


def test_vad_endpoint_classifications():
    expected = {
        "silence.wav": "silence",
        "stationary_noise.wav": "noise_only",
        "single_syllable.wav": "single_syllable",
    }
    for filename, classification in expected.items():
        with (SAMPLES_DIR / filename).open("rb") as handle:
            response = client.post(
                "/api/vad",
                files={"audio": (filename, handle, "audio/wav")},
            )
        assert response.status_code == 200
        assert response.json()["vad"]["input_classification"] == classification


def test_distinct_business_error_codes():
    with (SAMPLES_DIR.parent / "invalid_audio.wav").open("rb") as handle:
        invalid = client.post(
            "/api/jobs",
            files={"audio": ("invalid.wav", handle, "audio/wav")},
            data={"target_text": "好"},
        )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "invalid_audio"

    with (SAMPLES_DIR / "silence.wav").open("rb") as handle:
        missing = client.post(
            "/api/jobs",
            files={"audio": ("silence.wav", handle, "audio/wav")},
            data={"target_text": "我是外星人"},
        )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "missing_dictionary_entry"
    assert missing.json()["error"]["details"]["word"] == "外星人"

    with (SAMPLES_DIR / "unsupported_44100.wav").open("rb") as handle:
        rate = client.post(
            "/api/jobs",
            files={"audio": ("unsupported.wav", handle, "audio/wav")},
            data={"target_text": "好"},
        )
    assert rate.status_code == 415
    assert rate.json()["error"]["code"] == "unsupported_sample_rate"
    assert rate.json()["error"]["details"]["sample_rate"] == 44100


def test_no_speech_report_is_not_an_empty_result():
    job_id = f"pytest-{uuid.uuid4().hex[:16]}"
    response = _upload(
        "silence.wav",
        {"target_text": "好", "job_id": job_id},
    )
    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "no_speech"
    assert report["diagnosis_status"] == "silence"
    assert report["audio_analysis"]["vad"]["speech_segments"] == []
    assert len(report["phoneme_ledger"]) == 2
    assert report["overall"]["score"] is None
    assert load_report(job_id) == report
    delete_job(job_id)

