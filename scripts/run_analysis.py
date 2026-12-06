#!/usr/bin/env python3
"""运行离线分析主流程，输出事件清单、告警建议与边界核对报告。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate_audio.pipeline import run_pipeline


def main() -> None:
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("outputs")
    result = run_pipeline(data_dir, out_dir)
    print(f"分析完成：候选 {len(result['candidates'])} 段，"
          f"事件 {len(result['events'])} 个，告警 {len(result['alerts'])} 条")
    for ev in result["events"]:
        print(f"  {ev['type']:<11} {ev['start_s']:8.3f}s - {ev['end_s']:8.3f}s "
              f"置信度 {ev['confidence']:.2f}")
    print(f"报告：{out_dir}/report.md，明细：{out_dir}/events.json")


if __name__ == "__main__":
    main()
