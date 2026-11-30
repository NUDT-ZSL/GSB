"""端到端流水线编排与增量缓存。

流程：文本规范化 -> 韵律预测 -> 时间线 -> 参考音色分析 -> 确定性声码器
      -> WAV -> 强制对齐 -> 相似度评分 -> 快照/清单落盘。

增量策略：每条告警的 fingerprint 由（文本、级别、班次、词典版本、配置版本、
音色向量摘要、随机种子、采样率）共同决定；fingerprint 不变则直接复用旧 WAV 与
快照，保证逐字节稳定。新增告警只重算新条目；仅当某班次音色向量变化时，该班次
条目才会失效重算。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .alignment import ForceAligner
from .errors import ErrorCode, TtsError
from .normalizer import TextNormalizer
from .prosody import ProsodyPredictor
from .similarity import SimilarityScorer
from .timeline import build_timeline
from .vocoder import DeterministicVocoder
from .voice import VoiceAnalyzer, VoiceVector
from .wavio import write_wav


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


class TtsPipeline:
    def __init__(self, repo_root: str | Path):
        self.root = Path(repo_root)
        self.config = json.loads((self.root / "config/tts_config.json").read_text("utf-8"))
        self.normalizer = TextNormalizer(self.root / "data/pronunciation_dictionary.json",
                                         self.config["normalizer_version"])
        self.prosody = ProsodyPredictor(self.config)
        self.analyzer = VoiceAnalyzer(self.config)
        self.vocoder = DeterministicVocoder(self.config)
        self.scorer = SimilarityScorer(self.config)
        self.aligner = ForceAligner(self.config)
        self.voice_cache: dict[str, VoiceVector] = {}

    # ------------------------------------------------------------------
    def load_voice(self, shift: str) -> tuple[VoiceVector, list[dict[str, Any]]]:
        if shift in self.voice_cache:
            return self.voice_cache[shift], []
        warnings: list[dict[str, Any]] = []
        path = self.root / f"data/voices/{shift}.wav"
        try:
            voice = self.analyzer.analyze_wav(path)
        except TtsError as exc:
            if exc.code in (ErrorCode.E2001_REFERENCE_TOO_SHORT,
                            ErrorCode.E2002_REFERENCE_MISSING):
                reason = f"{exc.code}:{exc.message}"
                voice = self.analyzer.default_voice(reason, source=f"{shift}.wav")
                warnings.append({
                    "code": ErrorCode.E2004_VOICE_DEGRADED, "fatal": False,
                    "shift": shift, "reason": reason,
                })
            else:
                raise
        self.voice_cache[shift] = voice
        return voice, warnings

    # ------------------------------------------------------------------
    def voice_fingerprint(self, voice: VoiceVector) -> str:
        payload = {
            "f0": round(voice.f0_median, 6),
            "hnr": round(voice.hnr_db, 6),
            "cep": [round(float(v), 6) for v in voice.cepstrum_mean],
            "degraded": voice.degraded,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def item_fingerprint(self, item: dict[str, Any], voice: VoiceVector) -> str:
        payload = {
            "text": item["text"],
            "level": item["level"],
            "shift": item["shift"],
            "dict": self.config["dictionary_version"],
            "norm": self.config["normalizer_version"],
            "config": self.config["config_version"],
            "seed": self.config["random_seed"],
            "sr": self.config["sample_rate"],
            "frame_length": self.config["frame_length"],
            "frame_shift": self.config["frame_shift"],
            "voice": self.voice_fingerprint(voice),
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

    # ------------------------------------------------------------------
    def synthesize_item(self, item: dict[str, Any]) -> dict[str, Any]:
        if not item.get("text") or not str(item["text"]).strip():
            raise TtsError(ErrorCode.E1001_EMPTY_TEXT, "告警文本为空",
                           context={"item_id": item.get("item_id")})
        voice, voice_warnings = self.load_voice(item["shift"])
        normalized = self.normalizer.normalize(item["text"], item["level"])
        prosody, schedule = self.prosody.predict(normalized, item["level"])
        timeline = build_timeline(schedule, prosody)
        pcm, segment_snapshots, f0_track = self.vocoder.synthesize(
            timeline, prosody, voice,
        )
        similarity, synth_voice = self.scorer.score(
            pcm, voice, item["item_id"],
        )
        alignment = self.aligner.align(pcm, timeline, schedule)

        warnings = list(normalized["warnings"]) + list(voice_warnings)
        fallback = None
        if similarity["fallback_suggested"]:
            fallback = {
                "code": ErrorCode.E3001_SIMILARITY_BELOW_THRESHOLD,
                "action": "fallback_default_voice",
                "reason": similarity["trigger"].get("reason"),
                "score": similarity["score"],
                "threshold": similarity["threshold"],
            }
        if voice.degraded:
            fallback = {
                "code": ErrorCode.E2004_VOICE_DEGRADED,
                "action": "use_default_voice",
                "reason": voice.degradation_reason,
            }

        snapshot = {
            "item_id": item["item_id"],
            "shift": item["shift"],
            "level": item["level"],
            "text": item["text"],
            "text_normalizer_version": normalized["normalizer_version"],
            "dictionary_version": normalized["dictionary_version"],
            "normalized": {
                "normalized_text": normalized["normalized_text"],
                "sentences": normalized["sentences"],
            },
            "prosody": prosody,
            "phoneme_schedule": schedule,
            "timeline": {
                "pause_ranges": timeline["pause_ranges"],
                "total_frames": timeline["total_frames"],
            },
            "alignment": alignment,
            "similarity": similarity,
            "voice_vector": voice.to_dict(
                self.config["voice_vector_summary_head"]),
            "segment_snapshots": segment_snapshots,
            "frame_length": self.config["frame_length"],
            "frame_shift": self.config["frame_shift"],
            "sample_rate": self.config["sample_rate"],
            "random_seed": self.config["random_seed"],
            "fallback": fallback,
            "warnings": warnings,
        }
        return {"snapshot": snapshot, "pcm": pcm, "f0_track": f0_track,
                "timeline": timeline, "voice": voice}

    # ------------------------------------------------------------------
    def run(self, items: list[dict[str, Any]], output_dir: str | Path,
            force: bool = False) -> dict[str, Any]:
        output_dir = Path(output_dir)
        wav_dir = output_dir / "wav"
        snapshot_dir = output_dir / "snapshots"
        wav_dir.mkdir(parents=True, exist_ok=True)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = output_dir / "manifest.json"
        manifest = self._load_manifest(manifest_path)

        results: list[dict[str, Any]] = []
        for item in items:
            voice, _ = self.load_voice(item["shift"])
            fingerprint = self.item_fingerprint(item, voice)
            previous = manifest["items"].get(item["item_id"])
            if (
                not force
                and previous is not None
                and previous["fingerprint"] == fingerprint
                and (output_dir / previous["wav"]).exists()
                and (output_dir / previous["snapshot"]).exists()
            ):
                # 增量复用：快照与波形逐字节保持不变，且不修改清单条目，
                # 保证相同输入下 manifest 本身也逐字节稳定
                snapshot = json.loads(
                    (output_dir / previous["snapshot"]).read_text("utf-8"))
                results.append({
                    "item_id": item["item_id"], "reused": True,
                    "snapshot": snapshot,
                })
                continue
                snapshot = json.loads(
                    (output_dir / previous["snapshot"]).read_text("utf-8"))
                results.append({"item_id": item["item_id"], "reused": True,
                                "snapshot": snapshot})
                continue

            result = self.synthesize_item(item)
            snapshot = result["snapshot"]
            wav_rel = f"wav/{item['item_id']}.wav"
            snapshot_rel = f"snapshots/{item['item_id']}.json"
            write_wav(output_dir / wav_rel, result["pcm"],
                      self.config["sample_rate"])
            (output_dir / snapshot_rel).write_text(
                json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n",
                encoding="utf-8",
            )
            manifest["items"][item["item_id"]] = {
                "fingerprint": fingerprint,
                "reused": False,
                "wav": wav_rel,
                "snapshot": snapshot_rel,
                "wav_sha256": sha256_file(output_dir / wav_rel),
            }
            results.append({"item_id": item["item_id"], "reused": False,
                            "snapshot": snapshot, "f0_track": result["f0_track"],
                            "timeline": result["timeline"],
                            "voice": result["voice"]})

        # 清理已删除条目的遗留产物
        active_ids = {item["item_id"] for item in items}
        for stale_id in list(manifest["items"].keys()):
            if stale_id not in active_ids:
                for key in ("wav", "snapshot"):
                    stale_path = output_dir / manifest["items"][stale_id][key]
                    if stale_path.exists():
                        stale_path.unlink()
                del manifest["items"][stale_id]

        manifest["random_seed"] = self.config["random_seed"]
        manifest["sample_rate"] = self.config["sample_rate"]
        manifest["config_version"] = self.config["config_version"]
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return {"manifest": manifest, "results": results}

    @staticmethod
    def _load_manifest(path: Path) -> dict[str, Any]:
        if path.exists():
            return json.loads(path.read_text("utf-8"))
        return {"config_version": "", "items": {},
                "random_seed": 0, "sample_rate": 0}
