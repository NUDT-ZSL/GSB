from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .context import apply_cli_overrides, load_context
from .dictionary import DictionaryLoadError, PhonemeDictionary
from .errors import ErrorCode, Severity, diagnostic
from .models import DocumentPrediction
from .output import write_outputs
from .pipeline import predict_document


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ferry-prosody",
        description="渡轮码头中文广播韵律与音素级时长预测组件",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command, help_text in (
        ("predict", "整稿全量预测"),
        ("incremental", "基于上次缓存执行增量预测"),
    ):
        sub = subparsers.add_parser(command, help=help_text)
        sub.add_argument(
            "--text",
            default="data/ferry_broadcast.txt",
            help="播报文本文件路径",
        )
        sub.add_argument(
            "--dict",
            dest="dictionary",
            default="data/syllable_phonemes.json",
            help="音节音素词典 JSON",
        )
        sub.add_argument(
            "--context",
            default="data/context.json",
            help="潮位与登船事件上下文 JSON",
        )
        sub.add_argument(
            "--out",
            default="out",
            help="输出目录",
        )
        sub.add_argument("--window-min", type=int, default=None)
        sub.add_argument("--window-max", type=int, default=None)
        sub.add_argument(
            "--delayed",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="覆盖上下文中的延误状态",
        )
        sub.add_argument(
            "--berth-changed",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="覆盖上下文中的泊位变更状态",
        )
        if command == "incremental":
            sub.add_argument(
                "--previous-cache",
                required=True,
                help="上一次预测的 prediction_cache.json",
            )
            sub.add_argument(
                "--verify-full",
                action=argparse.BooleanOptionalAction,
                default=True,
                help="校验增量结果与全量预测逐句逐音素一致",
            )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    text_path = Path(args.text)
    try:
        text = text_path.read_text(encoding="utf-8")
    except OSError as exc:
        _emit_fatal(
            ErrorCode.EMPTY_TEXT,
            f"无法读取播报文本 {text_path}: {exc}",
        )
        return 2

    try:
        dictionary_load = PhonemeDictionary.load(args.dictionary)
    except DictionaryLoadError as exc:
        _emit_fatal_list([item.to_dict() for item in exc.diagnostics])
        return 2
    dictionary = dictionary_load.dictionary

    context = load_context(args.context)
    context = apply_cli_overrides(
        context,
        window_min_ms=args.window_min,
        window_max_ms=args.window_max,
        delayed=args.delayed,
        berth_changed=args.berth_changed,
    )

    previous: DocumentPrediction | None = None
    if args.command == "incremental":
        try:
            previous_payload = json.loads(
                Path(args.previous_cache).read_text(encoding="utf-8")
            )
            previous = DocumentPrediction.from_dict(previous_payload)
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            _emit_fatal(
                ErrorCode.INCREMENTAL_FULL_MISMATCH,
                f"无法读取上次预测缓存 {args.previous_cache}: {exc}",
            )
            return 2

    prediction = predict_document(
        text,
        dictionary,
        context,
        previous=previous,
        verify_full=bool(
            getattr(args, "verify_full", False) if previous is not None else False
        ),
        dictionary_diagnostics=dictionary_load.diagnostics,
    )
    paths = write_outputs(prediction, args.out)

    payload = {
        "ok": True,
        "annotations": str(paths.annotations),
        "diagnostics": str(paths.diagnostics),
        "window_report": str(paths.window_report),
        "incremental_report": str(paths.incremental_report),
        "sentence_count": len(prediction.sentences),
        "syllable_count": len(prediction.syllables),
        "diagnostic_count": len(prediction.diagnostics),
        "incremental": prediction.incremental_report,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _emit_fatal(code: ErrorCode, message: str) -> None:
    _emit_fatal_list(
        [
            {
                "code": code.value,
                "severity": Severity.ERROR.value,
                "message": message,
                "recoverable": False,
            }
        ]
    )


def _emit_fatal_list(items: list[dict]) -> None:
    print(
        json.dumps(
            {"ok": False, "diagnostics": items},
            ensure_ascii=False,
            indent=2,
        ),
        file=sys.stderr,
    )
