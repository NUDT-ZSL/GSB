#!/usr/bin/env python3
"""陶器形态特征量化匹配流水线命令行入口。

用法：
    python3 run.py --config config/quant_match.json
    python3 run.py --config config/quant_match.json --run-id my_review
    python3 run.py --config config/quant_match.json --check-config

配置非法/字段缺失时输出业务错误码并以退出码 2 拒绝，已有运行记录保持不变。
"""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from pottery_quant.config import config_fingerprint, default_run_id, load_config  # noqa: E402
from pottery_quant.errors import BusinessError  # noqa: E402
from pottery_quant.pipeline import execute_run  # noqa: E402
from pottery_quant.store import reject_config  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="陶器形态特征整数量化匹配：合成、量化审计、分块乘、归因与配置推荐")
    parser.add_argument("--config", default="config/quant_match.json",
                        help="本地 JSON 配置路径（默认 config/quant_match.json）")
    parser.add_argument("--run-id", default=None, help="运行标识（默认由种子+配置指纹派生）")
    parser.add_argument("--check-config", action="store_true",
                        help="仅校验配置并打印指纹与派生 run_id，不执行流水线")
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    try:
        cfg = load_config(config_path)
    except BusinessError as exc:
        try:
            reject_config(ROOT / "output", exc.to_dict(), config_path=str(config_path))
        except OSError:
            pass
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        print(f"[拒绝] 业务错误码 {exc.code}: {exc.message}", file=sys.stderr)
        return 2

    fingerprint = config_fingerprint(cfg)
    run_id = args.run_id or cfg.get("run_id") or default_run_id(cfg)
    if args.check_config:
        print(json.dumps({
            "status": "valid",
            "config_path": str(config_path),
            "config_sha256": fingerprint,
            "run_id": run_id,
            "seed": cfg["seed"],
            "block_size_candidates": cfg["block_size_candidates"],
            "scale_granularities": cfg["scale_granularities"],
            "bit_width": cfg["bit_width"],
            "score_tolerance": cfg["score_tolerance"],
        }, ensure_ascii=False, indent=2))
        return 0

    try:
        result = execute_run(cfg, run_id=args.run_id, project_root=ROOT,
                             config_path=str(config_path))
    except BusinessError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底，保留 traceback 便于复核
        print(f"[内部错误] {type(exc).__name__}: {exc}", file=sys.stderr)
        raise

    m = result["manifest"]
    print(json.dumps({
        "status": "completed",
        "run_id": result["run_id"],
        "run_dir": result["run_dir"],
        "primary_combo": m["primary_combo"],
        "recommended_winner": m["recommended_winner"],
        "counts": m["counts"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
