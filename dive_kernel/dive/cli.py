"""可执行入口：读取本地工程/事件流/快照，输出结果文件。"""

import argparse
import json
import os

from .adapters import adapt_project
from .compare import compare_engine_runs, compare_internal_models
from .engine import RetryEngine
from .errors import DiveError
from .generator import DeterministicGenerator
from .reference import verify_against_reference
from .reports import build_hop_report, build_per_call_records
from .serializers import SERIALIZERS


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")


def write_error_record(results_dir, error):
    os.makedirs(results_dir, exist_ok=True)
    path = os.path.join(results_dir, f"error-{error.code}.json")
    write_json(path, error.to_record())
    return path


def _normalize(args):
    project = adapt_project(read_json(args.project))
    payload = {
        "adapter_id": project["adapter_id"],
        "schema_version": project["schema_version"],
        "calls": [spec.to_dict() for spec in project["calls"]],
    }
    write_json(args.output, payload)
    print(f"normalized -> {args.output} ({len(payload['calls'])} calls)")


def _run(args):
    project = adapt_project(read_json(args.project))
    engine = RetryEngine(
        project["calls"], snapshot_path=args.snapshot
    )
    state = engine.run(stop_after=args.stop_after)
    result = {
        "adapter_id": project["adapter_id"],
        "state": state,
        "hop_report": build_hop_report(state),
        "per_call_records": build_per_call_records(state),
        "reference_check": verify_against_reference(project["calls"], state),
        "resolution_log": engine.resolution_log,
    }
    write_json(args.output, result)
    print(f"engine run -> {args.output}; reference matched={result['reference_check']['matched']}")


def _generate(args):
    generator = DeterministicGenerator(seed=args.seed)
    specs = generator.generate()
    write_json(args.canonical, generator.canonical_project())
    for version, serializer in SERIALIZERS.items():
        path = getattr(args, f"project_{version.replace('.', '_')}")
        write_json(path, serializer(specs))
        print(f"schema {version} -> {path}")
    print(f"canonical event stream -> {args.canonical}")


def _compare(args):
    projects = [adapt_project(read_json(path)) for path in args.projects]
    model_result = compare_internal_models(projects)
    run_results = []
    for project in projects:
        engine = RetryEngine(project["calls"])
        state = engine.run()
        run_results.append({
            "adapter_id": project["adapter_id"],
            "state": state,
        })
    run_result = compare_engine_runs(run_results)
    payload = {
        "model_comparison": model_result,
        "run_comparison": run_result,
        "hop_budget_sequences": {
            result["adapter_id"]: {
                call_id: state_call["remaining"]
                for call_id, state_call in result["state"]["calls"].items()
            }
            for result in run_results
        },
        "terminals": {
            result["adapter_id"]: result["state"]["terminals"]
            for result in run_results
        },
    }
    write_json(args.output, payload)
    print(
        "cross-version comparison -> "
        f"{args.output}; model_consistent={model_result['consistent']} "
        f"run_consistent={run_result['consistent']}"
    )


def _verify(args):
    project = adapt_project(read_json(args.project))
    state = read_json(args.state)
    check = verify_against_reference(project["calls"], state)
    write_json(args.output, check)
    print(f"reference verification -> {args.output}; matched={check['matched']}")


def build_parser():
    parser = argparse.ArgumentParser(description="潜水测量调用链重试预算内核")
    sub = parser.add_subparsers(dest="command", required=True)

    normalize = sub.add_parser("normalize", help="工程归一化为内部模型")
    normalize.add_argument("--project", required=True)
    normalize.add_argument("--output", required=True)
    normalize.set_defaults(func=_normalize)

    run = sub.add_parser("run", help="运行重试预算推进器")
    run.add_argument("--project", required=True)
    run.add_argument("--snapshot")
    run.add_argument("--stop-after", type=int, default=None)
    run.add_argument("--output", required=True)
    run.set_defaults(func=_run)

    generate = sub.add_parser("generate", help="确定性事件流与三版本工程生成")
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--canonical", required=True)
    generate.add_argument("--project-1_0", required=True)
    generate.add_argument("--project-2_0", required=True)
    generate.add_argument("--project-3_0", required=True)
    generate.set_defaults(func=_generate)

    compare = sub.add_parser("compare", help="跨版本一致性比对")
    compare.add_argument("--projects", nargs=3, required=True)
    compare.add_argument("--output", required=True)
    compare.set_defaults(func=_compare)

    verify = sub.add_parser("verify", help="以参考推进器核对引擎状态")
    verify.add_argument("--project", required=True)
    verify.add_argument("--state", required=True)
    verify.add_argument("--output", required=True)
    verify.set_defaults(func=_verify)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except DiveError as error:
        results_dir = os.environ.get("DIVE_RESULTS_DIR", ".")
        path = write_error_record(results_dir, error)
        print(f"rejected {error.code}: {error} (error record: {path})")
        return 2
    return 0
