"""Command line interface for the aviation maintenance release reviewer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .canonical import pretty_json
from .constants import DECISION_ZH
from .engine import review_batch
from .ledger import (
    LedgerError,
    clear_intermediate,
    connect,
    export_batch,
    init_schema,
    list_batches,
    query_artifact,
    replay_batch,
    store_batch,
)
from .policy import PolicyError, load_allowlist, load_policy
from .vectors import verify_signature_vectors


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ARTIFACTS = ROOT / "samples" / "artifacts"
DEFAULT_POLICY = ROOT / "samples" / "policy" / "admission_policy.json"
DEFAULT_ALLOWLIST = ROOT / "samples" / "policy" / "dependency_allowlist.json"
DEFAULT_VECTORS = ROOT / "samples" / "policy" / "signature_vectors.json"
DEFAULT_DB = ROOT / "build" / "review.sqlite3"


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pretty_json(value), encoding="utf-8")


def _decision_label(decision: str) -> str:
    return f"{DECISION_ZH.get(decision, decision)}({decision})"


def _print_run_summary(batch: dict[str, Any], ledger_info: dict[str, Any]) -> None:
    print(f"批次: {batch['batch_id']}")
    print(f"输入指纹: {batch['input_fingerprint']}")
    print(f"策略摘要: {batch['policy_sha256']}")
    print(f"白名单摘要: {batch['allowlist_sha256']}")
    print(f"账本头: {ledger_info['ledger_head']}")
    print(f"账本摘要: {ledger_info['ledger_digest']}")
    print("")
    print("制品裁决:")
    for artifact in batch["artifacts"]:
        top_clause = artifact["clauses"][0]["rule_id"] if artifact["clauses"] else "-"
        codes = ", ".join(item["code"] for item in artifact["findings"]) or "-"
        print(
            f"  {artifact['artifact_id']:<20} "
            f"{_decision_label(artifact['decision']):<26} "
            f"clauses={top_clause:<24} findings={codes}"
        )
    summary = batch["summary"]
    print("")
    print(
        "汇总: "
        f"总数={summary['total']} "
        f"准入={summary['admit']} "
        f"人工复核={summary['manual_review']} "
        f"隔离={summary['isolate']}"
    )


def _load_inputs(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    policy = load_policy(Path(args.policy))
    allowlist = load_allowlist(Path(args.allowlist))
    return policy, allowlist


def cmd_run(args: argparse.Namespace) -> int:
    try:
        policy, allowlist = _load_inputs(args)
    except PolicyError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

    try:
        batch = review_batch(
            Path(args.artifacts),
            policy,
            allowlist,
            Path(args.policy),
            Path(args.allowlist),
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2

    connection = connect(Path(args.db))
    try:
        init_schema(connection)
        ledger_info = store_batch(connection, batch)
        exported = export_batch(connection, batch["batch_id"])
    finally:
        connection.close()

    if args.export:
        _write_json(Path(args.export), exported)

    if args.json:
        print(pretty_json({"batch": batch["summary"], "ledger": ledger_info, "artifacts": [
            {
                "artifact_id": item["artifact_id"],
                "decision": item["decision"],
                "decision_rank": item["decision_rank"],
                "clauses": [clause["rule_id"] for clause in item["clauses"]],
                "error_codes": sorted(
                    {finding["error_code"] for finding in item["findings"]}
                ),
            }
            for item in batch["artifacts"]
        ]}), end="")
    elif not args.quiet:
        _print_run_summary(batch, ledger_info)
        print(f"SQLite 账本: {args.db}")
        if args.export:
            print(f"证据账本导出: {args.export}")

    if args.fail_on_isolate and batch["summary"]["isolate"] > 0:
        return 1
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    connection = connect(Path(args.db))
    try:
        init_schema(connection)
        result = query_artifact(connection, args.artifact, args.batch)
    except LedgerError as exc:
        print(f"查询失败: {exc}", file=sys.stderr)
        return 2
    finally:
        connection.close()

    if args.json:
        print(pretty_json(result), end="")
        return 0

    artifact = result["artifact"]
    batch = result["batch"]
    print(f"批次: {batch['batch_id']}")
    print(f"制品: {artifact['artifact_id']}")
    print(f"裁决: {_decision_label(artifact['decision'])} rank={artifact['decision_rank']}")
    print(
        f"策略冲突: {'是' if artifact['conflict'] else '否'} "
        f"解决方式: {artifact.get('resolution', '-')}"
    )
    print("")
    print("触发条款:")
    for clause in artifact["clauses"]:
        print(
            f"  - {clause['rule_id']} -> {_decision_label(clause['outcome'])} "
            f"[{','.join(clause['finding_codes']) or '-'}] {clause['clause']}"
        )
    facts = artifact["facts"]
    payload = facts.get("payload") or {}
    signature = facts.get("signature") or {}
    provenance = facts.get("provenance") or {}
    print("")
    print("摘要校验:")
    print(f"  declared_sha256 = {payload.get('declared_sha256')}")
    print(f"  actual_sha256   = {payload.get('actual_sha256')}")
    print(f"  digest_match    = {payload.get('digest_match')}")
    print("")
    print("签名中间值:")
    print(f"  value_sha256    = {signature.get('value_sha256')}")
    print(f"  message_sha256  = {signature.get('message_sha256')}")
    print(f"  verified        = {signature.get('verified')}")
    print(f"  covered_fields  = {signature.get('covered_fields')}")
    print("")
    print("来源字段比对:")
    for comparison in provenance.get("comparisons", []):
        print(
            f"  - {comparison['field']:<26} match={comparison['match']} "
            f"record={comparison['record']!r} provenance={comparison['provenance']!r}"
        )
    print("")
    print("发现与证据步骤:")
    if not artifact["findings"]:
        print("  - 无负面发现")
    for finding in artifact["findings"]:
        print(
            f"  - [{finding['stage']}] {finding['code']} {finding['error_code']} "
            f"field={finding['field']} expected={finding['expected']!r} "
            f"actual={finding['actual']!r}"
        )
    for step in result["evidence_steps"]:
        print(
            f"    step {step['step_no']:02d} rule={step['rule_id']} "
            f"outcome={step['rule_outcome']} digest={step['step_digest'][:16]}..."
        )
    print("")
    print("依赖风险:")
    if not result["dependency_risks"]:
        print("  - 无")
    for risk in result["dependency_risks"]:
        dependency = risk["dependency"]
        print(
            f"  - {dependency['name']}@{dependency['version']} "
            f"{risk['code']} {risk['error_code']} "
            f"admission={risk['admission_clause']} "
            f"allowlist={risk.get('allowlist_clause')}"
        )
    print("")
    print("账本条目:")
    for entry in result["ledger"]:
        print(
            f"  - seq={entry['seq']} type={entry['entry_type']} "
            f"hash={entry['entry_hash'][:16]}..."
        )
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    connection = connect(Path(args.db))
    try:
        init_schema(connection)
        if args.clear_intermediate:
            cleared_batch = clear_intermediate(connection, args.batch)
            if args.batch is None:
                args.batch = cleared_batch
        result = replay_batch(connection, args.batch, args.rebuild)
    except LedgerError as exc:
        print(f"重放失败: {exc}", file=sys.stderr)
        return 2
    finally:
        connection.close()

    if args.json:
        print(pretty_json(result), end="")
    else:
        print(f"批次: {result['batch_id']}")
        print(f"哈希链: {'通过' if result['chain_valid'] else '失败'} ({result['chain_message']})")
        print(f"账本头: {result['ledger_head']}")
        print(f"重建中间表: {'是' if result['rebuilt'] else '否'}")
        print("")
        for item in result["artifacts"]:
            print(
                f"  {item['artifact_id']:<20} "
                f"recorded={item.get('recorded_decision')} "
                f"replayed={item.get('replayed_decision')} "
                f"match={item.get('match')}"
            )
        print("")
        print(f"重放结论: {'全部一致' if result['all_match'] else '存在不一致'}")
    return 0 if result["all_match"] else 1


def cmd_export(args: argparse.Namespace) -> int:
    connection = connect(Path(args.db))
    try:
        init_schema(connection)
        exported = export_batch(connection, args.batch)
    except LedgerError as exc:
        print(f"导出失败: {exc}", file=sys.stderr)
        return 2
    finally:
        connection.close()
    if args.output:
        _write_json(Path(args.output), exported)
        print(f"已导出: {args.output}")
    else:
        print(pretty_json(exported), end="")
    return 0


def cmd_batches(args: argparse.Namespace) -> int:
    connection = connect(Path(args.db))
    try:
        init_schema(connection)
        batches = list_batches(connection)
    finally:
        connection.close()
    if args.json:
        print(pretty_json(batches), end="")
    else:
        for item in batches:
            summary = item["summary"]
            print(
                f"{item['batch_id']} total={summary['total']} "
                f"admit={summary['admit']} manual={summary['manual_review']} "
                f"isolate={summary['isolate']} head={item['ledger_head'][:16]}..."
            )
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    try:
        results = verify_signature_vectors(Path(args.vectors))
    except (OSError, ValueError) as exc:
        print(f"向量自检失败: {exc}", file=sys.stderr)
        return 2
    for item in results:
        print(
            f"{item['id']}: expected={item['expected_hex'][:16]}... "
            f"actual={item['actual_hex'][:16]}... match={item['match']}"
        )
    if all(item["match"] for item in results):
        print(f"签名向量自检通过: {len(results)} 条")
        return 0
    print("签名向量自检失败", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="review.py",
        description="航空维修软件发布准入审核与可重放证据账本",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="执行一批制品审核并写入 SQLite 账本")
    run_parser.add_argument("--artifacts", default=str(DEFAULT_ARTIFACTS))
    run_parser.add_argument("--policy", default=str(DEFAULT_POLICY))
    run_parser.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    run_parser.add_argument("--db", default=str(DEFAULT_DB))
    run_parser.add_argument("--export", help="将完整证据账本导出为 JSON")
    run_parser.add_argument("--json", action="store_true", help="输出机器可读摘要")
    run_parser.add_argument("--quiet", action="store_true")
    run_parser.add_argument(
        "--fail-on-isolate",
        action="store_true",
        help="存在隔离结论时返回退出码 1",
    )
    run_parser.set_defaults(func=cmd_run)

    query_parser = subparsers.add_parser("query", help="按制品编号查询单条证据链")
    query_parser.add_argument("--db", default=str(DEFAULT_DB))
    query_parser.add_argument("--artifact", required=True)
    query_parser.add_argument("--batch")
    query_parser.add_argument("--json", action="store_true")
    query_parser.set_defaults(func=cmd_query)

    replay_parser = subparsers.add_parser("replay", help="仅从账本重放并比较裁决")
    replay_parser.add_argument("--db", default=str(DEFAULT_DB))
    replay_parser.add_argument("--batch")
    replay_parser.add_argument(
        "--rebuild",
        action="store_true",
        help="从账本事件重建 artifact_facts/artifact_results/evidence_steps/dependency_risks",
    )
    replay_parser.add_argument(
        "--clear-intermediate",
        action="store_true",
        help="重放前删除规范化中间表，仅保留追加式账本事件",
    )
    replay_parser.add_argument("--json", action="store_true")
    replay_parser.set_defaults(func=cmd_replay)

    export_parser = subparsers.add_parser("export", help="导出完整证据账本 JSON")
    export_parser.add_argument("--db", default=str(DEFAULT_DB))
    export_parser.add_argument("--batch")
    export_parser.add_argument("--output")
    export_parser.set_defaults(func=cmd_export)

    batches_parser = subparsers.add_parser("batches", help="列出账本中的批次")
    batches_parser.add_argument("--db", default=str(DEFAULT_DB))
    batches_parser.add_argument("--json", action="store_true")
    batches_parser.set_defaults(func=cmd_batches)

    selftest_parser = subparsers.add_parser("selftest", help="核对标准 HMAC-SHA256 向量")
    selftest_parser.add_argument("--vectors", default=str(DEFAULT_VECTORS))
    selftest_parser.set_defaults(func=cmd_selftest)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
