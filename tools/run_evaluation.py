"""批量跑全部合成通话，依据真值输出可重复核验的质量报告。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ccqa.evaluation import evaluate_call  # noqa: E402
from ccqa.pipeline import run_offline_pipeline  # noqa: E402


def main() -> None:
    audio_dir = ROOT / "data" / "audio"
    truth_dir = ROOT / "data" / "ground_truth"
    slots_path = ROOT / "data" / "slots.json"
    intents_path = ROOT / "data" / "intents.json"
    output_dir = ROOT / "outputs"
    output_dir.mkdir(exist_ok=True)

    per_call: list[dict] = []
    for wav_path in sorted(audio_dir.glob("*.wav")):
        call_id = wav_path.stem
        truth = json.loads((truth_dir / f"{call_id}.json").read_text("utf-8"))
        result = run_offline_pipeline(str(wav_path), str(slots_path), str(intents_path))
        (output_dir / f"{call_id}.result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        per_call.append(evaluate_call(result, truth))

    report = build_report(per_call)
    report_path = output_dir / "quality_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report["aggregate"], ensure_ascii=False, indent=2))
    print(f"完整质量报告: {report_path}")


def build_report(per_call: list[dict]) -> dict:
    def avg(key_chain: str) -> float:
        values = []
        for item in per_call:
            node = item
            for part in key_chain.split("."):
                node = node[part]
            values.append(node)
        return round(sum(values) / len(values), 4) if values else 0.0

    aggregate = {
        "call_count": len(per_call),
        "mean_speaker_frame_accuracy": avg("speaker_diarization.speaker_frame_accuracy"),
        "mean_voiced_frame_coverage": avg("speaker_diarization.voiced_frame_coverage"),
        "mean_token_accuracy": avg("transcription.token_accuracy"),
        "mean_token_speaker_accuracy": avg(
            "transcription.token_speaker_accuracy"
        ),
        "mean_start_boundary_deviation": avg(
            "boundary.mean_start_deviation_seconds"
        ),
        "mean_end_boundary_deviation": avg("boundary.mean_end_deviation_seconds"),
        "max_boundary_deviation": max(
            (item["boundary"]["max_deviation_seconds"] for item in per_call),
            default=0.0,
        ),
        "intent_accuracy": round(
            sum(1 for item in per_call if item["intent"]["correct"])
            / max(len(per_call), 1),
            4,
        ),
        "mean_slot_recall": avg("slots.slot_recall"),
        "mean_slot_exact_accuracy": avg("slots.slot_exact_accuracy"),
        "streaming_calls": [
            item["call_id"]
            for item in per_call
            if item["processing_mode"] == "streaming"
        ],
        "cross_chunk_speaker_consistency": [
            {
                "call_id": item["call_id"],
                **item["cross_chunk_speaker_consistency"],
            }
            for item in per_call
            if item["cross_chunk_speaker_consistency"].get("applicable")
        ],
        "low_confidence_call_count": sum(
            1 for item in per_call if item["low_confidence_fragments"]
        ),
        "low_confidence_intent_call_count": sum(
            1 for item in per_call if item["intent"]["low_confidence"]
        ),
        "low_confidence_intent_calls": [
            item["call_id"]
            for item in per_call
            if item["intent"]["low_confidence"]
        ],
    }
    return {"aggregate": aggregate, "per_call": per_call}


if __name__ == "__main__":
    main()
