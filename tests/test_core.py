from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import numpy as np
import pytest

from app.audio import analyze_frames, detect_voice_activity, load_wav
from app.config import DATA_DIR, SAMPLES_DIR, SETTINGS
from app.errors import MissingDictionaryEntryError
from app.features import extract_phoneme_features
from app.lexicon import expand_target, load_lexicon
from app.service import diagnose_audio, parse_thresholds
from app.storage import delete_job


TARGET_TEXT = "我是中国人。今天天气很好。谁在门口？"


def _sample_bytes(name: str) -> bytes:
    return (SAMPLES_DIR / name).read_bytes()


@pytest.fixture(scope="module")
def error_report():
    job_id = f"pytest-{uuid.uuid4().hex[:16]}"
    report = diagnose_audio(
        audio_bytes=_sample_bytes("learner_errors.wav"),
        input_filename="learner_errors.wav",
        target_text=TARGET_TEXT,
        assignment_id="lesson_001",
        thresholds=parse_thresholds(None),
        job_id=job_id,
    )
    yield report
    delete_job(job_id)


def test_vad_distinguishes_silence_noise_and_single_syllable():
    classifications = {}
    for name in (
        "silence.wav",
        "stationary_noise.wav",
        "single_syllable.wav",
    ):
        raw = _sample_bytes(name)
        wav = load_wav(raw, sha256=hashlib.sha256(raw).hexdigest())
        analysis = analyze_frames(wav.samples, wav.sample_rate)
        vad = detect_voice_activity(analysis)
        classifications[name] = vad["input_classification"]
        assert vad["frame_length_ms"] == 25.0
        assert vad["frame_hop_ms"] == 10.0
        if name != "single_syllable.wav":
            assert vad["speech_segments"] == []
        else:
            assert len(vad["speech_segments"]) == 1
            segment = vad["speech_segments"][0]
            assert segment["start_sample"] < segment["end_sample"]
    assert classifications == {
        "silence.wav": "silence",
        "stationary_noise.wav": "noise_only",
        "single_syllable.wav": "single_syllable",
    }


def test_error_fixture_matches_manual_annotation(error_report):
    assert error_report["error_counts"] == {
        "substitution": 1,
        "omission": 2,
        "insertion": 2,
    }
    errors = error_report["errors"]
    omission_phones = {
        error["target_phoneme"] for error in errors if error["type"] == "omission"
    }
    assert omission_phones == {"sh", "i4"}
    substitutions = [
        error
        for error in errors
        if error["type"] == "substitution"
    ]
    assert substitutions[0]["target_phoneme"] == "uo2"
    assert substitutions[0]["observed_phoneme"] == "a"
    inserted = [
        error["observed_phoneme"]
        for error in errors
        if error["type"] == "insertion"
    ]
    assert inserted == ["l", "e5"]


def test_alignment_boundaries_are_monotonic_and_inside_speech(error_report):
    alignment = error_report["alignment"]
    vad = error_report["audio_analysis"]["vad"]
    assert alignment["status"] == "aligned"
    assert alignment["boundaries_monotonic"] is True
    assert alignment["boundary_validation"]["valid"] is True
    speech_start = min(item["start_sample"] for item in vad["speech_segments"])
    speech_end = max(item["end_sample"] for item in vad["speech_segments"])
    previous_end = speech_start
    for phone in error_report["phoneme_ledger"]:
        if phone["kind"] != "target" or phone["status"] != "matched":
            continue
        assert phone["start_sample"] >= previous_end
        assert phone["start_sample"] < phone["end_sample"]
        assert phone["start_sample"] >= speech_start
        assert phone["end_sample"] <= speech_end
        previous_end = phone["end_sample"]


def test_sentence_omission_yields_twelve_target_deletions():
    job_id = f"pytest-{uuid.uuid4().hex[:16]}"
    report = diagnose_audio(
        audio_bytes=_sample_bytes("learner_sentence_omission.wav"),
        input_filename="learner_sentence_omission.wav",
        target_text=TARGET_TEXT,
        assignment_id=None,
        thresholds=parse_thresholds(None),
        job_id=job_id,
    )
    try:
        assert report["error_counts"]["omission"] == 12
        omitted = {
            error["target_phoneme"]
            for error in report["errors"]
            if error["type"] == "omission"
        }
        assert omitted == {"j", "in1", "t", "ian1", "q", "i4", "h", "en3", "ao3"}
        assert report["overall"]["omission_count"] == 12
    finally:
        delete_job(job_id)


def test_threshold_change_does_not_move_alignment(error_report):
    job_id = f"pytest-{uuid.uuid4().hex[:16]}"
    high_thresholds = parse_thresholds(
        {
            "substitution_spectral_distance": 0.4,
            "insertion_min_confidence": 0.9,
            "omission_min_confidence": 0.9,
        }
    )
    report = diagnose_audio(
        audio_bytes=_sample_bytes("learner_errors.wav"),
        input_filename="learner_errors.wav",
        target_text=TARGET_TEXT,
        assignment_id="lesson_001",
        thresholds=high_thresholds,
        job_id=job_id,
    )
    try:
        assert report["alignment"]["phonemes"] == error_report["alignment"]["phonemes"]
        assert report["alignment"]["insertions"] == error_report["alignment"]["insertions"]
        assert report["diagnosis_fingerprint"] != error_report["diagnosis_fingerprint"]
    finally:
        delete_job(job_id)


def test_boundary_dependent_feature_extraction():
    raw = _sample_bytes("learner_errors.wav")
    wav = load_wav(raw, sha256=hashlib.sha256(raw).hexdigest())
    analysis = analyze_frames(wav.samples, wav.sample_rate)
    lexicon = load_lexicon()
    reference = lexicon.phonemes["uo2"]
    first = list(range(120, 145))
    second = list(range(145, 165))
    first_features = extract_phoneme_features(
        analysis, first, reference, lexicon, target_name="uo2"
    )
    second_features = extract_phoneme_features(
        analysis, second, reference, lexicon, target_name="uo2"
    )
    assert (
        first_features["spectral_envelope_distance"]
        != second_features["spectral_envelope_distance"]
    )
    assert first_features["duration_ms"] != second_features["duration_ms"]


def test_missing_dictionary_entry_reports_word_and_position():
    lexicon = load_lexicon()
    with pytest.raises(MissingDictionaryEntryError) as caught:
        expand_target("我是中国人。外星人 来了。", lexicon)
    error = caught.value
    assert error.details["word"] == "外星人"
    assert error.details["position"] == 6


def test_all_fixture_files_exist_and_are_offline():
    expected = {
        "learner_clean.wav",
        "learner_errors.wav",
        "learner_sentence_omission.wav",
        "single_syllable.wav",
        "silence.wav",
        "stationary_noise.wav",
        "unsupported_44100.wav",
        "reference_calibration.wav",
    }
    assert expected.issubset({path.name for path in SAMPLES_DIR.glob("*.wav")})
    assert (DATA_DIR / "lexicon.json").exists()
    assert (DATA_DIR / "annotations" / "learner_errors.json").exists()

