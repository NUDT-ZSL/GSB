#!/usr/bin/env python3
"""样本构造器入口：按固定种子生成边缘事件流、站点登记表与真值清单。

示例：
  python3 make_sample.py                         # 使用 config/generator_config.json 默认参数
  python3 make_sample.py --seed 20260601 --sites 30 --hierarchy-depth 4 \
      --budget-cap 64 --baseline-rate 5.0 \
      --burst-site S07 --burst-count 16 --burst-at 3180 --burst-span 120 --error-ratio 0.9
  python3 make_sample.py --no-inject-registry-conflicts --out-dir data_clean

同一种子与配置重复运行，data/ 下三个文件逐字节一致。仅使用标准库。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from edge_sampler.generator import DEFAULT_GENERATOR_CONFIG, generate_sample, merge_config
from edge_sampler.io_utils import PROJECT_ROOT, dump_json, load_json


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="固定种子边缘观测事件流样本构造器（标准库实现，可复现）"
    )
    parser.add_argument("--config", default=str(PROJECT_ROOT / "config" / "generator_config.json"),
                        help="生成器配置 JSON（默认 config/generator_config.json）")
    parser.add_argument("--out-dir", default=str(PROJECT_ROOT / "data"),
                        help="输出目录（默认 data/，事件流/登记表/清单写入其下）")
    parser.add_argument("--seed", type=int, default=None, help="随机种子（默认取配置 20260601）")
    parser.add_argument("--sites", type=int, default=None, help="站点数（默认 30）")
    parser.add_argument("--horizon-sec", type=int, default=None, help="观测总时长秒数（默认 3600）")
    parser.add_argument("--recent-window-sec", type=int, default=None, help="近时段窗口秒数（默认 600）")
    parser.add_argument("--baseline-rate", type=float, default=None,
                        help="各站点合计基线速率（事件/分钟，默认 5.0；各类型按权重拆分）")
    parser.add_argument("--hierarchy-depth", type=int, default=None,
                        help="链路层级深度/层数（默认 4）")
    parser.add_argument("--budget-cap", type=int, default=None, help="站点采样预算上限（默认 64）")
    parser.add_argument("--burst-site", default=None, help="主突发注入站点编号（默认 S07）")
    parser.add_argument("--burst-type", default=None, help="主突发事件类型（默认 FAULT）")
    parser.add_argument("--burst-at", type=int, default=None, help="突发起始逻辑时刻秒（默认 3180）")
    parser.add_argument("--burst-span", type=int, default=None, help="突发持续秒数（默认 120）")
    parser.add_argument("--burst-count", type=int, default=None, help="突发注入事件条数（默认 16）")
    parser.add_argument("--error-ratio", type=float, default=None, help="突发事件错误标记比例（默认 0.9）")
    parser.add_argument(
        "--inject-registry-conflicts",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="是否注入重复编号/缺失父引用/层级环登记表冲突（默认开启）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    config = dict(DEFAULT_GENERATOR_CONFIG)
    config_path = Path(args.config)
    if config_path.exists():
        config = merge_config(config, load_json(config_path))

    overrides: dict[str, object] = {}
    for key in (
        "seed", "site_count", "horizon_sec", "recent_window_sec",
        "baseline_rate_per_min", "hierarchy_depth", "budget_cap",
        "inject_registry_conflicts",
    ):
        cli_name = {
            "site_count": "sites",
            "baseline_rate_per_min": "baseline_rate",
        }.get(key, key)
        value = getattr(args, cli_name)
        if value is not None:
            overrides[key] = value

    burst_overrides = {
        "site_id": args.burst_site,
        "type": args.burst_type,
        "at_sec": args.burst_at,
        "span_sec": args.burst_span,
        "count": args.burst_count,
        "error_ratio": args.error_ratio,
    }
    burst_overrides = {k: v for k, v in burst_overrides.items() if v is not None}
    if burst_overrides:
        episodes = [dict(ep) for ep in config.get("burst_episodes", [])]
        if episodes:
            episodes[0].update(burst_overrides)
            overrides["burst_episodes"] = episodes
        else:
            overrides["burst_episodes"] = [burst_overrides]

    config = merge_config(config, overrides)
    out_dir = Path(args.out_dir)
    manifest = generate_sample(config, out_dir)
    data_dir = out_dir if out_dir.name == "data" else out_dir / "data"

    # 回写一份实际生效的生成器配置，便于复现核对（不覆盖用户配置文件）。
    dump_json(data_dir / "generator_effective_config.json", config)
    print(
        f"[make_sample] seed={manifest['seed']} sites={manifest['site_count']} "
        f"events={manifest['total_events']} -> {data_dir}"
    )
    print(f"[make_sample] manifest: {data_dir / 'edge_stream_manifest.json'}")
    print(f"[make_sample] burst episodes: {len(manifest['burst_episodes'])}; "
          f"registry conflicts applied: {len(manifest['registry_conflicts_applied'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
