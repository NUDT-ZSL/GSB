#!/usr/bin/env python3
"""随题固定种子生成器的独立脚本包装：在项目目录产出全部样本。"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fabric_inspect.config import PipelineConfig  # noqa: E402
from fabric_inspect.generator import generate_dataset  # noqa: E402


def main() -> int:
    config = PipelineConfig()
    manifest = generate_dataset(ROOT, master_seed=config.master_seed, size=config.size)
    print(f"已生成主样本与 {len(manifest['batch'])} 个批次样本：{os.path.join(ROOT, 'data')}")
    print(f"固定种子 master_seed={config.master_seed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
