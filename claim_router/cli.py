from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .engine import (
    ContentIndex,
    RawMessage,
    build_error_summary,
    build_route_summary,
    build_version_diff,
    route_messages,
    validate_messages,
)
from .rules import (
    RuleSet,
    RuleValidation,
    ruleset_from_content,
    validate_rules,
)
from .storage import SnapshotError, SnapshotStore
from .util import sha256_bytes, write_json


MANAGED_OUTPUTS = (
    "rule_validation.json",
    "compiled_rules.json",
    "route_results.json",
    "match_traces.json",
    "content_index.json",
    "index_consistency.json",
    "routing_errors.json",
    "error_summary.json",
    "route_summary.json",
    "version_diff.json",
    "snapshot.json",
    "run_manifest.json",
    "run_errors.json",
)


class InputFailure(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class QueueCatalog:
    names: frozenset[str]
    fallback_queue: str


def _preflight_issue(
    code: str, message: str, **extra: Any
) -> dict[str, Any]:
    issue = {
        "code": code,
        "category": "queue_source_error",
        "message": message,
    }
    issue.update(extra)
    return issue


def load_queue_catalog(
    path: Path,
) -> tuple[QueueCatalog, list[dict[str, Any]], bool]:
    issues: list[dict[str, Any]] = []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        issues.append(
            _preflight_issue(
                "QUEUE_FILE_READ_ERROR", f"无法读取队列清单: {error}"
            )
        )
        return QueueCatalog(frozenset(), ""), issues, False
    except json.JSONDecodeError as error:
        issues.append(
            _preflight_issue(
                "QUEUE_JSON_ERROR", f"队列清单不是合法 JSON: {error}"
            )
        )
        return QueueCatalog(frozenset(), ""), issues, False

    fallback_queue = ""
    raw_queues: Any
    if isinstance(document, list):
        raw_queues = document
        issues.append(
            _preflight_issue(
                "QUEUE_FALLBACK_MISSING",
                "队列清单需要提供 fallback_queue",
            )
        )
    elif isinstance(document, dict):
        raw_queues = document.get("queues")
        fallback_queue = document.get("fallback_queue", "")
    else:
        issues.append(
            _preflight_issue(
                "QUEUE_DOCUMENT_ERROR", "队列清单必须是对象或数组"
            )
        )
        return QueueCatalog(frozenset(), ""), issues, False
    if not isinstance(raw_queues, list):
        issues.append(
            _preflight_issue(
                "QUEUE_LIST_ERROR", "queues 必须是数组"
            )
        )
        return QueueCatalog(frozenset(), fallback_queue), issues, False
    if not isinstance(fallback_queue, str) or not fallback_queue:
        if not any(
            issue["code"] == "QUEUE_FALLBACK_MISSING" for issue in issues
        ):
            issues.append(
                _preflight_issue(
                    "QUEUE_FALLBACK_INVALID",
                    "fallback_queue 必须是非空字符串",
                )
            )
        fallback_queue = ""

    names: list[str] = []
    for index, entry in enumerate(raw_queues, start=1):
        if isinstance(entry, str):
            name = entry
        elif isinstance(entry, dict):
            name = entry.get("name")
        else:
            name = None
        if not isinstance(name, str) or not name:
            issues.append(
                _preflight_issue(
                    "INVALID_QUEUE",
                    "队列条目必须是非空字符串或带 name 的对象",
                    queue_index=index,
                )
            )
            continue
        names.append(name)
    duplicates = sorted(
        name for name in set(names) if names.count(name) > 1
    )
    for name in duplicates:
        issues.append(
            _preflight_issue(
                "DUPLICATE_QUEUE", f"队列 {name!r} 重复定义", queue=name
            )
        )
    name_set = frozenset(names)
    if names and fallback_queue and fallback_queue not in name_set:
        issues.append(
            _preflight_issue(
                "FALLBACK_QUEUE_UNKNOWN",
                f"兜底队列 {fallback_queue!r} 不在队列清单中",
                queue=fallback_queue,
            )
        )
    if not names:
        issues.append(
            _preflight_issue("EMPTY_QUEUE_LIST", "队列清单不能为空")
        )
    return QueueCatalog(name_set, fallback_queue), issues, not issues


def load_rule_validation(
    path: Path,
    queue_catalog: QueueCatalog,
    queue_ok: bool,
    preflight_issues: list[dict[str, Any]],
) -> tuple[RuleValidation, str | None]:
    try:
        raw_bytes = path.read_bytes()
    except OSError as error:
        issue = {
            "code": "RULE_FILE_READ_ERROR",
            "category": "rule_file_error",
            "message": f"无法读取规则文件: {error}",
        }
        validation = RuleValidation(
            None,
            None,
            False,
            [issue] + preflight_issues,
            None,
            0,
        )
        return validation, None
    try:
        document = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        issue = {
            "code": "RULE_JSON_ERROR",
            "category": "rule_file_error",
            "message": f"规则文件不是合法 UTF-8 JSON: {error}",
        }
        validation = RuleValidation(
            None,
            None,
            False,
            [issue] + preflight_issues,
            None,
            0,
        )
        return validation, sha256_bytes(raw_bytes)
    validation = validate_rules(
        document,
        set(queue_catalog.names),
        queue_ok,
        preflight_issues,
    )
    return validation, sha256_bytes(raw_bytes)


def load_message_entries(
    path: Path,
) -> tuple[list[RawMessage], str]:
    try:
        raw_bytes = path.read_bytes()
    except OSError as error:
        raise InputFailure(
            "MESSAGE_FILE_READ_ERROR", f"无法读取消息流: {error}"
        ) from error
    digest = sha256_bytes(raw_bytes)
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise InputFailure(
            "MESSAGE_FILE_ENCODING_ERROR", f"消息流不是 UTF-8: {error}"
        ) from error
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        document = None
        whole_document = False
    else:
        whole_document = True
    if whole_document:
        if isinstance(document, list):
            values = document
        elif isinstance(document, dict) and isinstance(
            document.get("messages"), list
        ):
            values = document["messages"]
        else:
            raise InputFailure(
                "MESSAGE_STREAM_STRUCTURE_ERROR",
                "消息流必须是数组或包含 messages 数组的对象",
            )
        return [
            RawMessage(index, value)
            for index, value in enumerate(values, start=1)
        ], digest
    entries: list[RawMessage] = []
    index = 0
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        index += 1
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            entries.append(
                RawMessage(
                    index,
                    None,
                    f"第 {line_number} 行 JSON 解析失败: {error}",
                )
            )
            continue
        entries.append(RawMessage(index, value))
    return entries, digest


def _write_failure_outputs(
    output_dir: Path,
    status: str,
    issues: list[dict[str, Any]],
    **extra: Any,
) -> None:
    write_json(
        output_dir / "run_errors.json",
        {"status": status, "errors": issues},
    )
    manifest = {"status": status, "errors": issues}
    manifest.update(extra)
    write_json(output_dir / "run_manifest.json", manifest)


def _compiled_rules_document(ruleset: RuleSet) -> dict[str, Any]:
    active_order = {
        rule.rule_id: position
        for position, rule in enumerate(ruleset.active_rules, start=1)
    }
    rules = []
    for rule in ruleset.rules:
        rules.append(
            {
                "rule_id": rule.rule_id,
                "priority": rule.priority,
                "target_queue": rule.target_queue,
                "enabled": rule.enabled,
                "condition": rule.condition,
                "condition_ast": rule.expression.to_dict(),
                "adjudication_position": active_order.get(rule.rule_id),
            }
        )
    return {
        "version": ruleset.version,
        "effective_order": ruleset.effective_order,
        "digest": ruleset.digest,
        "rule_count": len(ruleset.rules),
        "active_rule_count": len(ruleset.active_rules),
        "rules": rules,
    }


def _snapshot_document(
    ruleset: RuleSet,
    activation_kind: str,
    previous_content: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "version": ruleset.version,
        "digest": ruleset.digest,
        "effective_order": ruleset.effective_order,
        "activation_kind": activation_kind,
        "previous_version": (
            previous_content.get("version") if previous_content else None
        ),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m claim_router",
        description="可配置理赔单证内容路由内核",
    )
    parser.add_argument(
        "--messages",
        "--message-file",
        "--message-stream",
        required=True,
        type=Path,
        help="消息流 JSON/JSONL 文件",
    )
    parser.add_argument(
        "--rules",
        "--rules-file",
        required=True,
        type=Path,
        help="版本化规则 JSON 文件",
    )
    parser.add_argument(
        "--queues",
        "--queue-file",
        "--queue-list",
        required=True,
        type=Path,
        help="队列清单 JSON 文件",
    )
    parser.add_argument(
        "--db",
        "--database",
        "--sqlite",
        required=True,
        help="SQLite 数据库路径",
    )
    parser.add_argument(
        "--output-dir",
        "--output",
        required=True,
        type=Path,
        help="审计输出目录（允许覆盖）",
    )
    return parser


def run(args: argparse.Namespace) -> int:
    output_dir: Path = args.output_dir
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        if not output_dir.is_dir():
            raise OSError("输出路径不是目录")
        for name in MANAGED_OUTPUTS:
            path = output_dir / name
            if path.exists():
                path.unlink()
    except OSError as error:
        print(f"无法准备输出目录: {error}", file=sys.stderr)
        return 1

    queue_catalog, queue_issues, queue_ok = load_queue_catalog(args.queues)
    validation, rules_file_digest = load_rule_validation(
        args.rules, queue_catalog, queue_ok, queue_issues
    )
    write_json(output_dir / "rule_validation.json", validation.to_dict())
    if not validation.valid or validation.ruleset is None:
        manifest = {
            "status": "rule_validation_failed",
            "rule_version": validation.version,
            "effective_order": validation.effective_order,
            "error_count": len(validation.issues),
            "rule_file_sha256": rules_file_digest,
            "outputs": ["rule_validation.json", "run_manifest.json"],
        }
        write_json(output_dir / "run_manifest.json", manifest)
        print(
            f"规则校验失败: {len(validation.issues)} 个错误，未执行路由",
            file=sys.stderr,
        )
        return 2

    ruleset = validation.ruleset
    try:
        entries, messages_digest = load_message_entries(args.messages)
    except InputFailure as error:
        _write_failure_outputs(
            output_dir,
            "input_failure",
            [{"code": error.code, "message": error.message}],
            rule_version=ruleset.version,
        )
        print(error.message, file=sys.stderr)
        return 2

    message_records = validate_messages(entries)
    try:
        store = SnapshotStore(args.db)
    except (OSError, SnapshotError) as error:
        _write_failure_outputs(
            output_dir,
            "snapshot_failure",
            [{"code": "SNAPSHOT_OPEN_ERROR", "message": str(error)}],
            rule_version=ruleset.version,
        )
        print(f"无法打开 SQLite 快照: {error}", file=sys.stderr)
        return 2
    try:
        current = store.load_current()
        if current is None:
            activation_kind = "initialized"
            previous_content = None
            store.replace(ruleset, activation_kind, previous_content)
        elif SnapshotStore.identity(ruleset) == SnapshotStore.snapshot_identity(
            current
        ):
            activation_kind = current.activation_kind
            previous_content = current.previous_content
        else:
            activation_kind = "switched"
            previous_content = current.content
            store.replace(ruleset, activation_kind, previous_content)
    except (OSError, SnapshotError) as error:
        _write_failure_outputs(
            output_dir,
            "snapshot_failure",
            [{"code": "SNAPSHOT_ERROR", "message": str(error)}],
            rule_version=ruleset.version,
        )
        print(f"SQLite 快照处理失败: {error}", file=sys.stderr)
        return 2
    finally:
        store.close()

    old_ruleset: RuleSet | None = None
    if previous_content is not None:
        try:
            old_ruleset = ruleset_from_content(previous_content)
        except (KeyError, TypeError, ValueError) as error:
            _write_failure_outputs(
                output_dir,
                "snapshot_failure",
                [
                    {
                        "code": "PREVIOUS_SNAPSHOT_INVALID",
                        "message": str(error),
                    }
                ],
                rule_version=ruleset.version,
            )
            print(f"上一版本规则快照无效: {error}", file=sys.stderr)
            return 2
    version_diff = build_version_diff(
        old_ruleset,
        ruleset,
        message_records,
        queue_catalog.fallback_queue,
    )
    if activation_kind == "initialized":
        version_diff["status"] = "initialized"
        version_diff["switched"] = False
    version_diff["replay"] = {
        "message_stream_sha256": messages_digest,
        "rule_file_sha256": rules_file_digest,
    }

    content_index = ContentIndex(ruleset)
    routing = route_messages(
        entries,
        ruleset,
        queue_catalog.fallback_queue,
        content_index,
        message_records,
    )
    records = routing["records"]
    summary = build_route_summary(records)
    errors = routing["errors"]
    error_summary = build_error_summary(records)

    write_json(output_dir / "compiled_rules.json", _compiled_rules_document(ruleset))
    write_json(
        output_dir / "route_results.json",
        {
            "rule_version": ruleset.version,
            "fallback_queue": queue_catalog.fallback_queue,
            "message_count": len(records),
            "records": records,
        },
    )
    write_json(
        output_dir / "match_traces.json",
        {
            "rule_version": ruleset.version,
            "trace_count": len(routing["traces"]),
            "records": routing["traces"],
        },
    )
    write_json(output_dir / "content_index.json", content_index.to_dict())
    write_json(
        output_dir / "index_consistency.json",
        routing["index_consistency"],
    )
    write_json(
        output_dir / "routing_errors.json",
        {
            "rule_version": ruleset.version,
            "error_message_count": len(errors),
            "errors": errors,
        },
    )
    write_json(output_dir / "error_summary.json", error_summary)
    write_json(output_dir / "route_summary.json", summary)
    write_json(output_dir / "version_diff.json", version_diff)
    write_json(
        output_dir / "snapshot.json",
        _snapshot_document(ruleset, activation_kind, previous_content),
    )

    index_consistent = routing["index_consistency"]["consistent"]
    summary_valid = summary["reconciliation"]["valid"]
    if not summary_valid:
        status = "completed_with_summary_error"
    elif not index_consistent:
        status = "completed_with_index_mismatch"
    else:
        status = "ok"
    outputs = sorted(
        {
            "run_manifest.json",
            *(
                name
                for name in MANAGED_OUTPUTS
                if (output_dir / name).exists()
            ),
        }
    )
    manifest = {
        "status": status,
        "rule_version": ruleset.version,
        "effective_order": ruleset.effective_order,
        "snapshot_activation": activation_kind,
        "counts": {
            "input_messages": len(records),
            "matched_messages": summary["totals"]["matched_message_count"],
            "unmatched_messages": summary["totals"][
                "unmatched_message_count"
            ],
            "error_messages": summary["totals"]["error_message_count"],
            "trace_records": len(routing["traces"]),
            "index_checks": routing["index_consistency"][
                "checked_messages"
            ],
        },
        "checks": {
            "index_consistent": index_consistent,
            "summary_valid": summary_valid,
        },
        "input_sha256": {
            "messages": messages_digest,
            "rules": rules_file_digest,
            "queues": sha256_bytes(args.queues.read_bytes()),
        },
        "outputs": outputs,
    }
    write_json(output_dir / "run_manifest.json", manifest)

    print(
        f"版本={ruleset.version} 消息={len(records)} "
        f"命中={summary['totals']['matched_message_count']} "
        f"未命中={summary['totals']['unmatched_message_count']} "
        f"错误={summary['totals']['error_message_count']} "
        f"分桶一致={str(index_consistent).lower()} "
        f"对账有效={str(summary_valid).lower()}"
    )
    if not summary_valid:
        return 5
    if not index_consistent:
        return 4
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as error:
        try:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            _write_failure_outputs(
                args.output_dir,
                "unexpected_failure",
                [
                    {
                        "code": "UNEXPECTED_ERROR",
                        "message": f"{type(error).__name__}: {error}",
                    }
                ],
            )
        except Exception:
            pass
        print(f"运行失败: {error}", file=sys.stderr)
        return 1
