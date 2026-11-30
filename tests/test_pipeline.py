"""核心模块单元测试，仅依赖 NumPy 与标准库，可直接 python3 -m unittest。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np

from ccqa.config import SAMPLE_RATE
from ccqa.pipeline import run_offline_pipeline
from ccqa.slots import extract_slots, load_slot_definitions
from ccqa.speaker import cluster_speakers, extract_embedding
from ccqa.transcribe import TokenEvent, _tokens_to_text
from ccqa.vad import run_vad
from ccqa.vocab import DIGIT_IDS, WORD_TO_ID
from ccqa.wavio import read_wav


class VadTests(unittest.TestCase):
    def test_silence_produces_no_speaker_segment(self) -> None:
        rng = np.random.default_rng(0)
        silence = rng.normal(0, 0.001, size=SAMPLE_RATE // 2).astype(np.float32)
        segments, _, _ = run_vad(silence)
        self.assertEqual(segments, [])

    def test_short_gap_does_not_split_turn(self) -> None:
        wav_path = ROOT / "data" / "audio" / "call_02_short_confirm.wav"
        samples, _ = read_wav(str(wav_path))
        segments, _, _ = run_vad(samples)
        # 9 个真值话轮应被切成 9 个语音段（短词内停顿不切分）
        self.assertEqual(len(segments), 9)
        for previous, current in zip(segments, segments[1:]):
            self.assertGreater(current.start, previous.end)


class SpeakerTests(unittest.TestCase):
    def test_two_speakers_separated(self) -> None:
        wav_path = ROOT / "data" / "audio" / "call_02_short_confirm.wav"
        samples, _ = read_wav(str(wav_path))
        segments, _, _ = run_vad(samples)
        embeddings = np.stack(
            [
                extract_embedding(samples[seg.start_sample : seg.end_sample])
                for seg in segments
            ]
        )
        cluster = cluster_speakers(embeddings)
        self.assertEqual(set(cluster.labels.tolist()), {0, 1})
        self.assertEqual(set(cluster.cluster_to_role.values()), {"客服", "客户"})
        self.assertTrue((cluster.similarities > 0.5).all())


class TranscriptionTests(unittest.TestCase):
    def test_digits_merge_into_number(self) -> None:
        events = [
            TokenEvent(
                word=word,
                word_id=WORD_TO_ID[word],
                speaker="客户",
                start=index * 0.17,
                end=index * 0.17 + 0.12,
            )
            for index, word in enumerate(["一", "三", "九"])
        ]
        self.assertEqual(_tokens_to_text(events), "139")

    def test_repeated_digits_kept(self) -> None:
        events = [
            TokenEvent(
                word="五",
                word_id=WORD_TO_ID["五"],
                speaker="客户",
                start=index * 0.17,
                end=index * 0.17 + 0.12,
            )
            for index in range(4)
        ]
        self.assertEqual(_tokens_to_text(events), "5555")
        self.assertTrue(all(event.word_id in DIGIT_IDS for event in events))

    def test_segment_text_does_not_mix_speakers(self) -> None:
        result = run_offline_pipeline(
            str(ROOT / "data" / "audio" / "call_02_short_confirm.wav"),
            str(ROOT / "data" / "slots.json"),
            str(ROOT / "data" / "intents.json"),
        )
        for segment in result["segments"]:
            # 段内所有词事件都带说话人标记，且段文本只由主导说话人词构成
            self.assertTrue(
                all(
                    "speaker" in token
                    for token in segment["token_boundaries"]
                )
            )
            dominant_words = [
                token["word"]
                for token in segment["token_boundaries"]
                if token["speaker"] == segment["speaker"]
            ]
            self.assertGreater(len(dominant_words), 0)
            # 非主导说话人（插话）的词不得出现在段文本中
            intruder_words = {
                token["word"]
                for token in segment["token_boundaries"]
                if token["speaker"] != segment["speaker"]
            }
            self.assertTrue(
                all(word not in segment["text"] for word in intruder_words)
            )


class SlotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.definition = load_slot_definitions(
            str(ROOT / "data" / "slots.json")
        )

    def test_conflicting_numbers_are_flagged(self) -> None:
        result = run_offline_pipeline(
            str(ROOT / "data" / "audio" / "call_03_slot_conflict.wav"),
            str(ROOT / "data" / "slots.json"),
            str(ROOT / "data" / "intents.json"),
        )
        phone = next(
            slot for slot in result["slots"] if slot["name"] == "联系电话"
        )
        self.assertTrue(phone["conflict"])
        self.assertEqual(phone["value"], "13755556666")
        self.assertGreaterEqual(len(phone["occurrences"]), 2)

    def test_multi_value_slot_keeps_all_occurrences(self) -> None:
        events = [
            TokenEvent("宽带", WORD_TO_ID["宽带"], "客户", 0, 0.12),
            TokenEvent("流量", WORD_TO_ID["流量"], "客户", 0.2, 0.32),
        ]
        slots = extract_slots(events, self.definition)
        business = next(slot for slot in slots if slot.name == "业务类型")
        self.assertEqual(sorted(business.value), ["宽带", "流量"])


class EvaluationTests(unittest.TestCase):
    def test_all_calls_meet_quality_targets(self) -> None:
        report = json.loads(
            (ROOT / "outputs" / "quality_report.json").read_text("utf-8")
        )
        aggregate = report["aggregate"]
        self.assertEqual(aggregate["intent_accuracy"], 1.0)
        self.assertEqual(aggregate["mean_slot_recall"], 1.0)
        self.assertGreaterEqual(
            aggregate["mean_speaker_frame_accuracy"], 0.9
        )
        self.assertLessEqual(
            aggregate["mean_start_boundary_deviation"], 0.2
        )
        for item in report["per_call"]:
            if item["cross_chunk_speaker_consistency"].get("applicable"):
                self.assertEqual(
                    item["cross_chunk_speaker_consistency"][
                        "segment_consistency"
                    ],
                    1.0,
                )

    def test_missing_agent_speech_flags_low_confidence(self) -> None:
        result = run_offline_pipeline(
            str(ROOT / "data" / "audio" / "call_05_missing_agent.wav"),
            str(ROOT / "data" / "slots.json"),
            str(ROOT / "data" / "intents.json"),
        )
        self.assertTrue(result["intent"]["low_confidence"])
        self.assertEqual(result["intent"]["label"], "未知意图")


if __name__ == "__main__":
    unittest.main()
