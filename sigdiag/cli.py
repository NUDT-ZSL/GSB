"""命令行入口: generate / rebuild / serve / query / verify.

非法 span 集等错误: 向 stderr 输出 E_xxx 业务码并以整数退出码退出.
"""

import argparse
import hashlib
import json
import sys

from . import engine
from .errors import DiagError
from .models import parse_batch
from .store import Store


def _print_json(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_generate(args):
    from .generator import write_samples

    paths = write_samples(args.out)
    for path in paths:
        print("written: %s" % path)
    return 0


def cmd_rebuild(args):
    store = Store(args.db)
    try:
        last = None
        for batch_path in args.batch:
            with open(batch_path, "r", encoding="utf-8") as fh:
                text = fh.read()
            spans, events, retract, batch_id = parse_batch(text)
            payload_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            version = store.ingest_batch(batch_id, spans, events, retract, payload_hash)
            last = engine.rebuild(store, version=version, full=args.full)
        if last is None:
            last = engine.rebuild(store, full=args.full)
        _print_json(
            {
                "version": last["version"],
                "skew": last["skew"],
                "rebuilt_trace_ids": last["rebuilt_trace_ids"],
                "skipped_trace_ids": last["skipped_trace_ids"],
                "traces": [last["results"][t] for t in sorted(last["results"])],
            }
        )
        return 0
    finally:
        store.close()


def cmd_serve(args):
    from .server import serve

    store = Store(args.db)
    httpd = serve(store, host=args.host, port=args.port)
    print("sigdiag listening on http://%s:%d (db=%s)" % (args.host, args.port, args.db),
          file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        store.close()
    return 0


def cmd_query(args):
    from .errors import UnknownTraceError

    store = Store(args.db)
    try:
        result = store.get_trace_result(args.trace, version=args.version)
        if result is None:
            raise UnknownTraceError("未知 trace: %s" % args.trace)
        _print_json(result)
        return 0
    finally:
        store.close()


def cmd_verify(args):
    from .verify import run_verification

    report = run_verification(workdir=args.workdir)
    _print_json(report)
    return 0 if report["passed"] else 1


def build_parser():
    parser = argparse.ArgumentParser(prog="sigdiag", description="签署调用链时钟偏差校正与增量重建诊断工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="生成固定种子样本批次")
    p.add_argument("--out", default="artifacts/sample")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("rebuild", help="摄入批次并重建 (默认增量)")
    p.add_argument("--db", default="artifacts/sigdiag.db")
    p.add_argument("--batch", action="append", default=[])
    p.add_argument("--full", action="store_true", help="强制全量重建")
    p.set_defaults(func=cmd_rebuild)

    p = sub.add_parser("serve", help="启动本地 HTTP 服务")
    p.add_argument("--db", default="artifacts/sigdiag.db")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("query", help="按 trace 查询最新诊断结果")
    p.add_argument("--db", default="artifacts/sigdiag.db")
    p.add_argument("--trace", required=True)
    p.add_argument("--version", type=int, default=None)
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("verify", help="运行验收检查")
    p.add_argument("--workdir", default="artifacts/verify")
    p.set_defaults(func=cmd_verify)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except DiagError as exc:
        print(json.dumps({"error": exc.to_dict()}, ensure_ascii=False), file=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        print(json.dumps({"error": {"code": "E_IO", "message": str(exc)}},
                         ensure_ascii=False), file=sys.stderr)
        return 66


if __name__ == "__main__":
    sys.exit(main())
