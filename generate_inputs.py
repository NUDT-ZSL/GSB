#!/usr/bin/env python3
"""固定种子事件生成脚本（任务要求 6 的工作区入口）。

仅使用 Python 标准库。运行后在 inputs/ 下生成五个可复现场景：
  lease_critical  租约临界超时 + 优先级选举
  multi_election  多节点同时竞选 + 优先级/健康/可服务分片三级决胜
  rejoin          故障节点恢复后重新加入并再次当选 + 位点回退重复段
  main            固定种子主故障链（两次心跳选举 + 恢复重加入 + 第三次选举）
  no_coordinator  无节点满足最低健康门槛

重复运行（相同 --seed）生成的文件字节一致，可供选举与迁移在同一输入上复核。
"""
import argparse
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from carbon_sync.generator import DEFAULT_SEED, PRESET_BUILDERS, generate_all  # noqa: E402


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="生成确定性推演样本输入")
    parser.add_argument("--out", default="inputs", help="输出根目录（默认 inputs）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--scenario", nargs="*", choices=list(PRESET_BUILDERS.keys()))
    args = parser.parse_args()

    paths = generate_all(args.out, seed=args.seed, names=args.scenario)
    print("seed=%d 生成 %d 个场景：" % (args.seed, len(paths)))
    for path in paths:
        events_path = os.path.join(path, "events.json")
        print("  %s  events.sha256=%s" % (path, _sha256_file(events_path)[:16]))
    print("复现校验：再次运行本脚本并比对 sha256 应完全一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
