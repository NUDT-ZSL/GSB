#!/usr/bin/env python3
"""从 ``data/scenes/<profile>`` 持久化场景（含解析参考）重建结果并运行验收套件。

与 ``verify_acceptance.py`` 的区别：本脚本不重新生成场景/地图/快照，
而是加载最近一次 ``run_pipeline.py`` 落盘的场景与参考，重跑逐视角引擎，
用于在不重复完整产物流程的情况下复算验收断言并刷新
``output/acceptance_report.json``。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from gardenvis.acceptance import run_acceptance  # noqa: E402
from gardenvis.config import load_config  # noqa: E402
from gardenvis.diff import build_diff_report  # noqa: E402
from gardenvis.engine import PipelineEngine  # noqa: E402
from gardenvis.generator import load_scene  # noqa: E402


def main() -> int:
    cfg = load_config(str(REPO_ROOT / "config" / "default_config.json"))
    artifacts = {}
    for profile in cfg.profiles:
        scene_dir = Path(cfg.data_dir) / profile
        scene = load_scene(scene_dir, cfg)
        engine = PipelineEngine(scene, cfg)
        results = engine.run_all()
        diff_report = build_diff_report(scene, results)
        artifacts[profile] = types.SimpleNamespace(
            profile=profile, scene=scene, engine=engine,
            results=results, diff_report=diff_report,
        )
        print(f"[recheck] {profile}: 差异 {diff_report.totals['total']}")
    report = run_acceptance(cfg, pipeline_result={"artifacts": artifacts})
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
