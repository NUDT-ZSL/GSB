"""命令行入口：本地反复运行的对齐审计。"""

from __future__ import annotations

import argparse

from .audit import run_full_audit
from .benchmark import benchmark_matrix, evaluate_resource_limits
from .config import DEFAULT_CONFIG, AuditConfig
from .reference import generate_reference
from .reporting import write_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="电梯遥测窗口续接对齐审计（输出/梯度/快照/内存/吞吐）")
    parser.add_argument("--reference-dir", default="artifacts/reference",
                        help="独立全序列参考产物目录")
    parser.add_argument("--audit-dir", default="artifacts/audit",
                        help="审计结论与快照凭据输出目录")
    parser.add_argument("--skip-benchmark", action="store_true",
                        help="跳过内存与吞吐基准（子进程较慢）")
    parser.add_argument("--threads", type=int, default=DEFAULT_CONFIG.torch_threads)
    args = parser.parse_args(argv)

    cfg = AuditConfig(torch_threads=args.threads)
    print("[1/4] 生成/加载独立全序列参考（scale=1 与 scale=3）...")
    generate_reference(cfg, scale=1, out_dir=args.reference_dir)
    generate_reference(cfg, scale=3, out_dir=args.reference_dir)

    print("[2/4] 执行窗口/批配置/梯度/隔离/快照对齐审计...")
    result = run_full_audit(cfg, artifact_dir=args.audit_dir)

    resources = None
    if not args.skip_benchmark:
        print("[3/4] 子进程测量峰值常驻内存与有效步数吞吐...")
        bench = benchmark_matrix(cfg)
        resources = evaluate_resource_limits(cfg, bench)
        resources["raw_measurements"] = bench
    else:
        print("[3/4] 已跳过资源基准")

    print("[4/4] 写出 Markdown / JSON 报告...")
    json_path, md_path = write_reports(result, resources, args.audit_dir)
    print(f"JSON 结论：{json_path}")
    print(f"Markdown 报告：{md_path}")
    print(f"总体对齐结论：{'通过' if result['overall_ok'] else '不通过'}")
    if resources:
        print(f"资源结论：{'通过' if resources['all_ok'] else '不通过'}")
    return 0 if result["overall_ok"] and (resources is None or resources["all_ok"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
