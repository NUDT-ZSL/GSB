"""对单通 WAV 运行离线质检管线并保存结构化结果。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ccqa.pipeline import run_offline_pipeline  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="离线双人通话质检管线")
    parser.add_argument("wav", help="输入单声道 WAV 路径")
    parser.add_argument(
        "--slots",
        default=str(ROOT / "data" / "slots.json"),
        help="业务槽位定义 JSON",
    )
    parser.add_argument(
        "--intents",
        default=str(ROOT / "data" / "intents.json"),
        help="服务意图定义 JSON",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="输出 JSON 路径，默认写入 outputs/<音频名>.result.json",
    )
    args = parser.parse_args()

    result = run_offline_pipeline(args.wav, args.slots, args.intents)
    out_path = (
        Path(args.out)
        if args.out
        else ROOT / "outputs" / f"{Path(args.wav).stem}.result.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"处理模式: {result['processing_mode']}")
    print(f"意图: {result['intent']['label']} ({result['intent']['confidence']})")
    print(f"说话人段数: {len(result['segments'])}")
    print(f"结果已写入: {out_path}")


if __name__ == "__main__":
    main()
