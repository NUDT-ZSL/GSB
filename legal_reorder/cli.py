"""命令行入口：python3 -m legal_reorder.cli"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .errors import (
    ERROR_CODE_TABLE,
    AnchorOutOfRangeError,
    DuplicateIdError,
    EmptyInputError,
    InjectionError,
    ReorderError,
    RevisionTargetError,
    TermNotFoundError,
)
from .evaluation import evaluate_samples
from .persistence import Store
from .pipeline import run_pipeline
from .revision import apply_revision

INJECTION_HELP = (
    "注入异常输入：empty_input / duplicate_id / missing_term / "
    "anchor_out_of_range / revision_missing"
)


def emit(payload: dict, output: str | None) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def inject(kind: str) -> None:
    if not kind:
        return
    messages = {
        "empty_input": EmptyInputError(
            "注入异常：条文片段为空", hint="由 --inject-error 触发"
        ),
        "duplicate_id": DuplicateIdError(
            "注入异常：句子编号 S1 重复", hint="由 --inject-error 触发"
        ),
        "missing_term": TermNotFoundError(
            "注入异常：术语表缺失条目“行政许可”",
            hint="由 --inject-error 触发",
        ),
        "anchor_out_of_range": AnchorOutOfRangeError(
            "注入异常：引用锚点指向不存在的条项 99",
            hint="由 --inject-error 触发",
        ),
        "revision_missing": RevisionTargetError(
            "注入异常：修订目标句 S999 不存在",
            hint="由 --inject-error 触发",
        ),
    }
    if kind not in messages:
        raise InjectionError(
            f"未知注入类型 {kind}",
            hint="可选：" + "、".join(sorted(messages)),
        )
    raise messages[kind]


def cmd_reorder(args: argparse.Namespace) -> dict:
    inject(args.inject_error)
    result = run_pipeline(
        args.fragments,
        args.terms,
        args.citations,
        strict_terms=args.strict_terms,
    )
    graph = result.pop("_graph")
    fragment_data = result.pop("_fragment_data")
    surface_index = result.pop("_surface_index")
    result.pop("_citations")

    run_id = args.run_id or f"run-{uuid.uuid4().hex[:12]}"
    created_at = datetime.now(timezone.utc).isoformat()
    if args.db:
        with Store(args.db) as store:
            store.save_run(
                run_id=run_id,
                version_id=result["version_id"],
                content_hash=result["content_hash"],
                created_at=created_at,
                graph=graph,
                reorder_result=result["reorder"],
                confidence=result["confidence"],
                coherence=result["coherence"],
                baseline_coherence=result["baseline"]["coherence"],
                reviews=graph.clues and _review_objects(graph, result),
                payload=result,
            )
    result["run_id"] = run_id
    result["persisted"] = bool(args.db)
    result["db_path"] = args.db
    return result


def _review_objects(graph, result: dict):
    from .review import build_review_list

    return build_review_list(graph, result["reorder"]["order"])


def cmd_evidence(args: argparse.Namespace) -> dict:
    inject(args.inject_error)
    with Store(args.db) as store:
        run = store.require_run(run_id=args.run_id, version_id=args.version_id)
        if args.version_id:
            store.assert_version(run, args.version_id)
        if args.clue_id:
            payload = store.evidence_for_clue(run["run_id"], args.clue_id)
        else:
            if not args.sentence_id:
                raise ReorderError(
                    "evidence 子命令需要 --sentence-id 或 --clue-id",
                    hint="二选一指定回看对象",
                )
            payload = store.evidence_for_sentence(
                run["run_id"], args.sentence_id
            )
        payload["version_id"] = run["version_id"]
        payload["snapshot"] = {
            "run_id": run["run_id"],
            "content_hash": run["content_hash"],
            "created_at": run["created_at"],
        }
        return payload


def cmd_revise(args: argparse.Namespace) -> dict:
    inject(args.inject_error)
    revision = json.loads(Path(args.revision_file).read_text(encoding="utf-8"))
    result = apply_revision(
        args.fragments,
        args.terms,
        args.citations,
        args.sentence_id,
        revision,
        strict_terms=args.strict_terms,
    )
    graph = result.pop("_graph")
    reorder_result = result.pop("_reorder")
    confidence = result.pop("_confidence")
    coherence = result.pop("_coherence")
    reviews = result.pop("_reviews")

    revision_id = f"rev-{uuid.uuid4().hex[:12]}"
    if args.db:
        with Store(args.db) as store:
            prior = store.latest_run(result["version_id"])
            run_id = prior["run_id"] if prior else f"run-{uuid.uuid4().hex[:12]}"
            if prior is None:
                baseline = run_pipeline(
                    args.fragments, args.terms, args.citations,
                    strict_terms=args.strict_terms,
                )
                base_graph = baseline.pop("_graph")
                baseline.pop("_fragment_data")
                baseline.pop("_surface_index")
                baseline.pop("_citations")
                store.save_run(
                    run_id=run_id,
                    version_id=result["version_id"],
                    content_hash=result["content_hash"],
                    created_at=datetime.now(timezone.utc).isoformat(),
                    graph=base_graph,
                    reorder_result=baseline["reorder"],
                    confidence=baseline["confidence"],
                    coherence=baseline["coherence"],
                    baseline_coherence=baseline["baseline"]["coherence"],
                    reviews=_review_objects(base_graph, baseline),
                    payload=baseline,
                )
            store.save_revision(
                revision_id=revision_id,
                run_id=run_id,
                version_id=result["version_id"],
                target_sentence=args.sentence_id,
                closure=result["dependency_closure"],
                consistency=result["consistent"],
                first_divergence=(
                    json.dumps(result["first_divergence"], ensure_ascii=False)
                    if result["first_divergence"]
                    else None
                ),
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            store.save_run(
                run_id=run_id,
                version_id=result["version_id"],
                content_hash=result["content_hash"] + "-rev",
                created_at=datetime.now(timezone.utc).isoformat(),
                graph=graph,
                reorder_result=reorder_result,
                confidence=confidence,
                coherence=coherence,
                baseline_coherence=coherence,
                reviews=reviews,
                payload={"revision_result": {
                    key: value
                    for key, value in result.items()
                    if not key.startswith("_")
                }},
            )
    result["revision_id"] = revision_id
    result["persisted"] = bool(args.db)
    return result


def cmd_evaluate(args: argparse.Namespace) -> dict:
    inject(args.inject_error)
    return evaluate_samples(
        args.annotations,
        args.terms,
        args.citations,
        strict_terms=args.strict_terms,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m legal_reorder.cli",
        description="法律条文片段重排工作台（标准库实现）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    reorder_p = sub.add_parser("reorder", help="重排条文片段并持久化证据快照")
    reorder_p.add_argument("--fragments", required=True)
    reorder_p.add_argument("--terms", required=True)
    reorder_p.add_argument("--citations")
    reorder_p.add_argument("--db", default="artifacts/legal_reorder.sqlite")
    reorder_p.add_argument("--output")
    reorder_p.add_argument("--run-id")
    reorder_p.add_argument("--strict-terms", action="store_true")
    reorder_p.add_argument("--inject-error", choices=sorted(_injection_choices()))
    reorder_p.set_defaults(func=cmd_reorder)

    evidence_p = sub.add_parser("evidence", help="按句子或线索编号回看证据")
    evidence_p.add_argument("--db", default="artifacts/legal_reorder.sqlite")
    evidence_p.add_argument("--run-id")
    evidence_p.add_argument("--version-id")
    evidence_p.add_argument("--sentence-id")
    evidence_p.add_argument("--clue-id")
    evidence_p.add_argument("--output")
    evidence_p.add_argument("--inject-error", choices=sorted(_injection_choices()))
    evidence_p.set_defaults(func=cmd_evidence)

    revise_p = sub.add_parser("revise", help="单句修订并局部重算")
    revise_p.add_argument("--fragments", required=True)
    revise_p.add_argument("--terms", required=True)
    revise_p.add_argument("--citations")
    revise_p.add_argument("--sentence-id", required=True)
    revise_p.add_argument("--revision-file", required=True)
    revise_p.add_argument("--db", default="artifacts/legal_reorder.sqlite")
    revise_p.add_argument("--output")
    revise_p.add_argument("--strict-terms", action="store_true")
    revise_p.add_argument("--inject-error", choices=sorted(_injection_choices()))
    revise_p.set_defaults(func=cmd_revise)

    eval_p = sub.add_parser("evaluate", help="人工标注样本评估")
    eval_p.add_argument("--annotations", required=True)
    eval_p.add_argument("--terms", required=True)
    eval_p.add_argument("--citations")
    eval_p.add_argument("--output")
    eval_p.add_argument("--strict-terms", action="store_true")
    eval_p.add_argument("--inject-error", choices=sorted(_injection_choices()))
    eval_p.set_defaults(func=cmd_evaluate)
    return parser


def _injection_choices() -> set[str]:
    return {
        "empty_input",
        "duplicate_id",
        "missing_term",
        "anchor_out_of_range",
        "revision_missing",
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        payload = args.func(args)
    except ReorderError as exc:
        error_payload = {
            "ok": False,
            "exit_code": exc.exit_code,
            "error_type": type(exc).__name__,
            "message": exc.message,
            "hint": exc.hint,
            "code_meaning": ERROR_CODE_TABLE.get(exc.exit_code, ""),
        }
        print(json.dumps(error_payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return exc.exit_code
    emit({"ok": True, **payload}, getattr(args, "output", None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
