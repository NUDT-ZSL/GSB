"""命令行入口：合成 + 核验 + 增量重跑。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import ErrorCode, TtsError
from .pipeline import TtsPipeline
from .reference_synth import VerificationEngine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="分拣告警确定性语音合成与核验")
    parser.add_argument("--root", default=".")
    parser.add_argument("--alerts", default="data/alerts.json")
    parser.add_argument("--canonical", default="data/canonical_pronunciation.json")
    parser.add_argument("--output", default="artifacts/tts_output")
    parser.add_argument("--force", action="store_true",
                        help="忽略增量缓存强制重算（默认按指纹增量执行）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    pipeline = TtsPipeline(root)
    items = json.loads((root / args.alerts).read_text("utf-8"))
    canonical = json.loads((root / args.canonical).read_text("utf-8"))["items"]

    try:
        run = pipeline.run(items, root / args.output, force=args.force)
    except TtsError as exc:
        print(json.dumps({"error": exc.to_dict()}, ensure_ascii=False, indent=2),
              file=sys.stderr)
        return 2

    # 核验阶段（含独立参考合成器对照）。无论条目是否复用，都从快照重建时间线并
    # 重新驱动确定性声码器取得模型 F0 轨迹；波形与快照本身仍按指纹逐字节复用。
    engine = VerificationEngine(pipeline.config)
    reports = []
    from .timeline import build_timeline
    for result in run["results"]:
        item_id = result["item_id"]
        item = next(entry for entry in items if entry["item_id"] == item_id)
        if item_id not in canonical:
            raise TtsError(
                ErrorCode.E1004_CANONICAL_MISSING,
                f"标准发音表缺少条目 {item_id}，无法做可懂度核验",
                context={"item_id": item_id},
            )
        snapshot = result["snapshot"]
        timeline = build_timeline(snapshot["phoneme_schedule"], snapshot["prosody"])
        voice, _ = pipeline.load_voice(item["shift"])
        _, _, f0_track = pipeline.vocoder.synthesize(
            timeline, snapshot["prosody"], voice
        )
        report = engine.verify_item(
            snapshot,
            [{"pinyin": py} for py in canonical[item_id]["pinyin"]],
            f0_track, timeline, voice.f0_median,
        )
        reports.append(report)

    shift_report = engine.shift_report(reports)
    verification = {
        "items": reports,
        "shifts": shift_report,
        "all_shifts_pass": all(bucket["all_pass"] for bucket in shift_report.values()),
    }
    report_path = root / args.output / "verification_report.json"
    report_path.write_text(
        json.dumps(verification, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    reused = sum(1 for result in run["results"] if result["reused"])
    print(json.dumps({
        "items": len(items),
        "reused": reused,
        "recomputed": len(items) - reused,
        "all_shifts_pass": verification["all_shifts_pass"],
        "report": str(report_path),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
