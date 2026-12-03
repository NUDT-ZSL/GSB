#!/usr/bin/env python3
"""跨语种古籍检索内核命令行入口。

用法:
    python main.py [--seed 20231201] [--samples-dir samples]
                   [--traces-dir traces] [--top-k 5] [--query Q01]

退出码: 0=全部查询完成; 2=部分查询失败(详见 stderr 的 E_xxx 行);
        4=参数/查询号错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kernel.engine import Engine, build_diagnostics, format_table
from kernel.errors import KernelError
from kernel.generator import generate


def _dump(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2,
                               sort_keys=True) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="离线跨语种古籍检索内核")
    parser.add_argument("--seed", type=int, default=20231201)
    parser.add_argument("--samples-dir", default="samples")
    parser.add_argument("--traces-dir", default="traces")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--query", default=None, help="只运行指定查询号")
    args = parser.parse_args(argv)

    samples = generate(args.seed, Path(args.samples_dir))
    engine = Engine(samples["documents"], samples["dictionary"])
    truth = {g["query_id"]: g for g in samples["ground_truth"]}
    queries = samples["queries"]
    if args.query:
        queries = [q for q in queries if q["query_id"] == args.query]
        if not queries:
            print(f"E_NO_QUERY: 未找到查询 {args.query}", file=sys.stderr)
            return 4

    traces_dir = Path(args.traces_dir)
    traces_dir.mkdir(parents=True, exist_ok=True)
    traces = []
    failed = 0
    for query in queries:
        qid = query["query_id"]
        try:
            trace = engine.run_query(query, truth[qid], top_k=args.top_k)
        except KernelError as exc:
            failed += 1
            trace = {"query_id": qid, "status": "failed",
                     "error_code": exc.code, "message": str(exc),
                     "query": query}
            print(f"{exc.code} {qid}: {exc}", file=sys.stderr)
        for warning in trace.get("warnings", []):
            print(warning, file=sys.stderr)
        _dump(traces_dir / f"{qid}.json", trace)
        traces.append(trace)

    diagnostics = build_diagnostics(traces)
    _dump(traces_dir / "diagnostics.json", diagnostics)
    print(format_table(diagnostics))
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
