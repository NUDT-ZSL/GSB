#!/usr/bin/env python3
"""项目根命令行入口。

用法与 `python3 -m preview_replay.cli` 完全一致，例如：
    python3 run.py validate --config config/replay_config.json
    python3 run.py replay   --config config/replay_config.json --out-dir outputs
    python3 run.py query    --out-dir outputs --instance shadow-b --view traces
"""

from preview_replay.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
