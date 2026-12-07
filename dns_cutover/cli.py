"""命令行入口：generate / run / serve，均不依赖网络。"""

from __future__ import annotations

import argparse
import json
import os

from .app import create_app
from .generator import generate_project
from .service import submit_and_run
from .storage import AuditStore


def _write_json(path: str, payload) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DNS 切换裁决内核")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="按固定种子生成发布工程")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", default="projects/sample_project.json")

    run = sub.add_parser("run", help="对工程执行完整裁决并落库")
    run.add_argument("--project", required=True)
    run.add_argument("--db", default="instance/cutover_audit.db")
    run.add_argument("--out", default="artifacts/last_run.json")

    serve = sub.add_parser("serve", help="启动本地 Flask 服务")
    serve.add_argument("--db", default="instance/cutover_audit.db")
    serve.add_argument("--port", type=int, default=5000)

    args = parser.parse_args(argv)
    if args.command == "generate":
        project = generate_project(seed=args.seed)
        _write_json(args.out, project)
        print(f"已生成工程 {project['project_id']} -> {args.out}")
        return 0

    if args.command == "run":
        with open(args.project, encoding="utf-8") as handle:
            project = json.load(handle)
        with AuditStore(args.db) as store:
            outcome = submit_and_run(store, project)
        _write_json(args.out, outcome["result"])
        print(json.dumps({"run_id": outcome["run_id"], "summary": outcome["result"]["summary"]},
                         ensure_ascii=False, indent=2))
        return 0

    if args.command == "serve":
        app = create_app(db_path=args.db)
        app.run(host="127.0.0.1", port=args.port, debug=False, threaded=True)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
