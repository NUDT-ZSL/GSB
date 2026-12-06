#!/usr/bin/env python3
"""生成固定种子闸站录音样本与设备日志（离线，可重复，逐字节一致）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate_audio.generator import generate_dataset


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
    truth = generate_dataset(out_dir)
    print(f"录音与日志已生成于 {out_dir}/")
    print(f"  采样率 {truth['sample_rate']} Hz，样本数 {truth['num_samples']}，"
          f"事件 {len(truth['events'])} 个")
    print(f"  recording.wav sha256: {truth['sha256']}")


if __name__ == "__main__":
    main()
