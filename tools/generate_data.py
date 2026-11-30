"""读取 data/scripts 下的人工脚本，合成 WAV 与真值标注。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ccqa.synthesize import synthesize_call  # noqa: E402


def main() -> None:
    scripts_dir = ROOT / "data" / "scripts"
    audio_dir = ROOT / "data" / "audio"
    truth_dir = ROOT / "data" / "ground_truth"
    audio_dir.mkdir(parents=True, exist_ok=True)
    truth_dir.mkdir(parents=True, exist_ok=True)

    for script_path in sorted(scripts_dir.glob("*.json")):
        script = json.loads(script_path.read_text(encoding="utf-8"))
        wav_path = audio_dir / f"{script['call_id']}.wav"
        truth_path = truth_dir / f"{script['call_id']}.json"
        ground_truth = synthesize_call(script, str(wav_path), str(truth_path))
        print(
            f"{script['call_id']}: {len(script['turns'])} 话轮, "
            f"{ground_truth['duration']}s -> {wav_path.name}"
        )


if __name__ == "__main__":
    main()
