"""端到端与边界条件测试（仅依赖 NumPy + 标准库）。"""

from __future__ import annotations

import json
import shutil
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from recycling_tts.alignment import ForceAligner
from recycling_tts.errors import ErrorCode, TtsError
from recycling_tts.normalizer import TextNormalizer
from recycling_tts.pipeline import TtsPipeline
from recycling_tts.prosody import ProsodyPredictor
from recycling_tts.timeline import build_timeline
from recycling_tts.voice import VoiceAnalyzer


@pytest.fixture(scope="session")
def config():
    return json.loads((ROOT / "config/tts_config.json").read_text("utf-8"))


@pytest.fixture(scope="session")
def normalizer():
    return TextNormalizer(ROOT / "data/pronunciation_dictionary.json")


@pytest.fixture(scope="session")
def pipeline():
    return TtsPipeline(ROOT)


# ----------------------------------------------------------------------
# 1. 正则化
# ----------------------------------------------------------------------
def test_normalize_percentage_and_decimal(normalizer):
    result = normalizer.normalize("金属含量达18.5%", "HIGH")
    text = result["normalized_text"]
    assert "百分之十八点五" in text


def test_normalize_weight_units(normalizer):
    assert "二点三吨" in normalizer.normalize("超载2.3吨", "NORMAL")["normalized_text"]
    result = normalizer.normalize("重量45千克", "LOW")
    assert "四十五千克" in result["normalized_text"]


def test_normalize_temperature(normalizer):
    result = normalizer.normalize("温度86.5℃", "CRITICAL")
    assert "八十六点五摄氏度" in result["normalized_text"]


def test_normalize_clock_range(normalizer):
    result = normalizer.normalize("请在08:00-12:00完成处置", "LOW")
    assert "八点至十二点" in result["normalized_text"]


def test_normalize_material_code(normalizer):
    result = normalizer.normalize("物料编号WL-07", "HIGH")
    sentence = result["sentences"][0]
    # 数字逐位 + 号，字母名展开为多音节
    joined = "".join(sentence["hanzi"])
    assert "零七号" in joined
    assert len(sentence["pinyin"]) == len(sentence["tones"]) == len(sentence["hanzi"])


def test_polyphone_context_disambiguation(normalizer):
    heavy = normalizer.normalize("重量超标", "NORMAL")["sentences"][0]
    assert heavy["pinyin"][0] == "zhong4"
    block = normalizer.normalize("堵塞风险", "CRITICAL")["sentences"][0]
    assert block["pinyin"][1] == "se4"


def test_illegal_glyph_is_skipped_not_crashed(normalizer):
    result = normalizer.normalize("告警ABC★分拣", "HIGH")
    warnings = result["warnings"]
    assert any(w["code"] == ErrorCode.E1003_UNREGISTERED_GLYPH for w in warnings)
    assert all(w["fatal"] is False for w in warnings)


def test_empty_text_raises_structured_error(normalizer):
    with pytest.raises(TtsError) as exc:
        normalizer.normalize("   ", "HIGH")
    assert exc.value.code == ErrorCode.E1001_EMPTY_TEXT
    assert exc.value.fatal is True
    assert exc.value.to_dict()["code"] == ErrorCode.E1001_EMPTY_TEXT


def test_only_number_and_unit_is_pronounceable(normalizer):
    result = normalizer.normalize("12%", "LOW")
    assert result["sentences"][0]["hanzi"]


# ----------------------------------------------------------------------
# 2. 韵律
# ----------------------------------------------------------------------
def test_prosody_budget_within_tolerance(config, normalizer):
    predictor = ProsodyPredictor(config)
    for level in config["levels"]:
        normalized = normalizer.normalize(
            "白班告警：物料编号WL-07金属含量达18.5%，请立即分拣！", level)
        prosody, schedule = predictor.predict(normalized, level)
        pause = sum(m["frames"] for m in prosody["marks"] if m["kind"] == "pause")
        assert sum(p["frames"] for p in schedule) + pause == prosody["total_frames"]
        assert abs(prosody["total_frames"] - prosody["target_frames"]) \
            <= config["duration_tolerance_frames"]


def test_pause_scaling_changes_budget(config, normalizer):
    predictor = ProsodyPredictor(config)
    text = "夜班紧急告警：电池组温度86.5℃，存在堵塞风险，请立即停机检查！"
    critical = predictor.predict(normalizer.normalize(text, "CRITICAL"), "CRITICAL")[0]
    low = predictor.predict(normalizer.normalize(text, "LOW"), "LOW")[0]
    assert critical["pause_scale"] != low["pause_scale"]
    # 停顿帧数随班次配置变化，且音素预算重新分配后仍精确闭合
    assert critical["total_frames"] == critical["target_frames"]
    assert low["total_frames"] == low["target_frames"]


# ----------------------------------------------------------------------
# 3. 确定性声码器
# ----------------------------------------------------------------------
def test_vocoder_bit_exact(pipeline, normalizer, config):
    item = {"item_id": "T1", "shift": "day", "level": "HIGH",
            "text": "白班告警：物料编号WL-07金属含量达18.5%，请立即分拣！"}
    first = pipeline.synthesize_item(item)
    second = pipeline.synthesize_item(item)
    assert np.array_equal(first["pcm"], second["pcm"])
    assert first["snapshot"]["segment_snapshots"] == second["snapshot"]["segment_snapshots"]


def test_voice_vector_fields(pipeline):
    voice, _ = pipeline.load_voice("day")
    payload = voice.to_dict(8)
    for key in ("f0_median", "hnr_db", "cepstrum_mean_head", "cepstrum_norm",
                "frame_count", "voiced_count", "degraded"):
        assert key in payload
    assert len(payload["cepstrum_mean_head"]) == 8


# ----------------------------------------------------------------------
# 4. 对齐
# ----------------------------------------------------------------------
def test_alignment_keeps_phoneme_index(pipeline):
    item = {"item_id": "T2", "shift": "night", "level": "CRITICAL",
            "text": "夜班紧急告警：电池组温度86.5℃，存在堵塞风险，请立即停机检查！"}
    result = pipeline.synthesize_item(item)
    indices = [e["phoneme_index"] for e in result["snapshot"]["alignment"]["entries"]]
    assert indices == list(range(len(indices)))
    for entry in result["snapshot"]["alignment"]["entries"]:
        assert "confidence" in entry and "frame_bias" in entry


# ----------------------------------------------------------------------
# 5. 相似度
# ----------------------------------------------------------------------
def test_similarity_score_and_threshold(pipeline):
    item = {"item_id": "T3", "shift": "swing", "level": "NORMAL",
            "text": "中班提示：传送带超载2.3吨，请注意运行安全。"}
    similarity = pipeline.synthesize_item(item)["snapshot"]["similarity"]
    assert 0.0 <= similarity["score"] <= 1.0
    assert set(similarity["trigger"]["weights"]) == {"f0", "cep", "hnr"}


# ----------------------------------------------------------------------
# 8. 异常边界
# ----------------------------------------------------------------------
def test_reference_too_short_degrades(config, tmp_path):
    analyzer = VoiceAnalyzer(config)
    short = np.zeros(config["frame_length"] - 1, dtype=np.float64)
    with pytest.raises(TtsError) as exc:
        analyzer.analyze_samples(short, "short.wav", config["sample_rate"])
    assert exc.value.code == ErrorCode.E2001_REFERENCE_TOO_SHORT
    # 流水线层面降级为默认音色而非崩溃
    pipeline = TtsPipeline(ROOT)
    voice = pipeline.analyzer.default_voice("E2001:unit test")
    assert voice.degraded is True and voice.degradation_reason


def test_sample_rate_mismatch(config):
    analyzer = VoiceAnalyzer(config)
    samples = np.zeros(config["frame_length"] * 2, dtype=np.float64)
    with pytest.raises(TtsError) as exc:
        analyzer.analyze_samples(samples, "x.wav", config["sample_rate"] + 8000)
    assert exc.value.code == ErrorCode.E2003_SAMPLE_RATE_MISMATCH


def test_missing_reference_fallback(tmp_path, monkeypatch, config):
    pipeline = TtsPipeline(ROOT)
    monkeypatch.setattr(pipeline, "root", tmp_path)
    (tmp_path / "data/voices").mkdir(parents=True)
    voice, warnings = pipeline.load_voice("ghost")
    assert voice.degraded is True
    assert warnings and warnings[0]["code"] == ErrorCode.E2004_VOICE_DEGRADED


def test_no_half_wav_on_fatal_error(pipeline, tmp_path):
    item = {"item_id": "BROKEN", "shift": "day", "level": "HIGH", "text": ""}
    with pytest.raises(TtsError):
        pipeline.synthesize_item(item)
    assert not (tmp_path / "BROKEN.wav").exists()


def test_wav_is_valid_pcm16(config, pipeline, tmp_path):
    from recycling_tts.wavio import write_wav
    item = {"item_id": "T4", "shift": "day", "level": "LOW",
            "text": "白班提示：纸张含水率12%，重量45千克；请在08:00-12:00完成处置。"}
    pcm = pipeline.synthesize_item(item)["pcm"]
    path = tmp_path / "x.wav"
    write_wav(path, pcm, config["sample_rate"])
    with wave.open(str(path)) as wav:
        assert wav.getframerate() == config["sample_rate"]
        assert wav.getsampwidth() == 2 and wav.getnchannels() == 1
        assert wav.getnframes() == len(pcm)


# ----------------------------------------------------------------------
# 降级与人工复核路径
# ----------------------------------------------------------------------
def test_short_reference_wav_degrades_with_structured_reason(config, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    (repo / "data/voices").mkdir(parents=True)
    shutil.copytree(ROOT / "data", repo / "data", dirs_exist_ok=True)
    shutil.copytree(ROOT / "src", repo / "src", dirs_exist_ok=True)
    shutil.copy(ROOT / "config/tts_config.json", repo / "config/tts_config.json")
    # 写入不足一帧的参考 WAV
    with wave.open(str(repo / "data/voices/day.wav"), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(config["sample_rate"])
        wav.writeframes(np.zeros(10, dtype=np.int16).tobytes())
    pipe = TtsPipeline(repo)
    item = {"item_id": "D1", "shift": "day", "level": "HIGH",
            "text": "白班告警：请立即分拣！"}
    result = pipe.synthesize_item(item)
    snapshot = result["snapshot"]
    assert snapshot["voice_vector"]["degraded"] is True
    assert snapshot["voice_vector"]["degradation_reason"]
    assert snapshot["fallback"]["action"] == "use_default_voice"
    assert any(w["code"] == ErrorCode.E2004_VOICE_DEGRADED for w in snapshot["warnings"])
    assert len(result["pcm"]) > 0


def test_low_confidence_phonemes_are_marked_not_dropped(config):
    aligner = ForceAligner(config)
    rng = np.random.default_rng(0)
    pcm = (rng.standard_normal(config["frame_length"] * 8) * 100).astype(np.int16)
    schedule = []
    for index in range(8):
        schedule.append({
            "phoneme_index": index, "syllable_index": index // 2,
            "hanzi": "白", "pinyin": "bai2", "tone": 2,
            "initial": "b", "final": "ai",
            "is_initial": index % 2 == 0, "stress": False,
            "frames": 2, "start_frame": index * 2,
        })
    dummy_prosody = {"total_frames": 16, "marks": []}
    timeline = build_timeline(schedule, dummy_prosody)
    report = aligner.align(pcm, timeline, schedule)
    assert report["phoneme_count"] == 8
    assert [e["phoneme_index"] for e in report["entries"]] == list(range(8))
    for entry in report["entries"]:
        if entry["review_required"]:
            assert entry["review_code"] == ErrorCode.E3002_LOW_CONFIDENCE_ALIGNMENT
    assert report["review_policy"]["action"] == "mark_review_keep_index"
