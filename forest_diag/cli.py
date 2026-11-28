"""Command-line interface for the offline diagnostics workbench."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from .constants import DEFAULT_OUTPUT_DIR, DEFAULT_SEED
from .diagnose import diagnose
from .page_codec import encode_field
from .page_defs import load_definitions
from .pages import parse_page
from .sample import collect_manifest_files, generate_sample


def _cmd_generate(args: argparse.Namespace) -> int:
    try:
        result = generate_sample(args.out, args.seed)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"样本生成失败: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "command": "generate",
                "output": result["output"],
                "seed": result["seed"],
                "file_count": result["file_count"],
                "damaged_pages": result["damaged_pages"],
                "status": "ok",
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    report, code = diagnose(
        args.input,
        args.output,
        definitions_path=args.defs,
        database_path=args.db,
        pages_dir=getattr(args, "pages", None),
    )
    summary = report["summary"]
    print(
        json.dumps(
            {
                "command": "diagnose",
                "input": str(Path(args.input)),
                "output": str(Path(args.output) if args.output else Path(args.input) / "diagnosis"),
                "status": report["status"],
                "exit_code": code,
                "page_count": summary.get("page_count", 0),
                "status_counts": summary.get("status_counts", {}),
                "damaged_pages": summary.get("damaged_pages", []),
                "affected_record_count": summary.get("affected_record_count", 0),
                "incremental_consistent": summary.get("incremental_consistent", False),
                "consistency_ok": summary.get("consistency_ok", False),
                "business_codes": [
                    item["code"] for item in report.get("business_errors", [])
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return code


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        generated = generate_sample(args.out, args.seed)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"样本生成失败: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "command": "run",
                "phase": "generate",
                "output": generated["output"],
                "seed": generated["seed"],
                "damaged_pages": generated["damaged_pages"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return _cmd_diagnose(
        argparse.Namespace(
            input=str(Path(args.out)),
            output=str(Path(args.out) / "diagnosis"),
            defs=None,
            db=None,
        )
    )


def _get_slot_offset(layout: Any, page: bytes, slot_index: int) -> tuple[int, int]:
    slot_count = layout.fields["slot_count"].decode(page)
    if slot_index < 0 or slot_index >= slot_count:
        raise ValueError(f"slot {slot_index} 超出范围 0..{slot_count - 1}")
    entry = layout.slot_offset + slot_index * layout.slot_entry_length
    offset = layout.slot_fields["record_offset"].decode(
        page[entry : entry + layout.slot_entry_length]
    )
    length = layout.slot_fields["record_length"].decode(
        page[entry : entry + layout.slot_entry_length]
    )
    return int(offset), int(length)


def _update_sample_manifest(out: Path) -> None:
    manifest_path = out / "sample_manifest.json"
    if not manifest_path.exists():
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    files = collect_manifest_files(out)
    manifest["files"] = files
    manifest["file_count"] = len(files) + 1
    manifest["hashed_file_count"] = len(files)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _cmd_inject(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    definitions = load_definitions(input_path / "page_defs")
    if not definitions.ok:
        print(
            json.dumps(
                {
                    "command": "inject",
                    "status": "error",
                    "business_codes": ["E_PAGEDEF"],
                    "errors": [error.to_dict() for error in definitions.errors],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 3
    page_path = input_path / "data_pages" / f"page_{args.page:04d}.bin"
    if not page_path.exists():
        print(f"页文件不存在: {page_path}", file=sys.stderr)
        return 2
    page = bytearray(page_path.read_bytes())
    parsed = parse_page(page_path, definitions, file_page_no=args.page)
    layout = parsed.observed_layout
    if layout is None:
        print("无法识别目标页版本", file=sys.stderr)
        return 3
    slot_offset, slot_length = _get_slot_offset(layout, bytes(page), args.slot)
    injection: dict[str, Any]
    if args.type == "checksum_mismatch":
        field_name = args.field or "ranger"
        field = layout.record_fields.get(field_name)
        if field is None or field.offset >= slot_length:
            print(f"字段不存在或超出记录: {field_name}", file=sys.stderr)
            return 2
        target = args.offset if args.offset is not None else slot_offset + field.offset
        if target < 0 or target >= len(page):
            print("偏移超出页范围", file=sys.stderr)
            return 2
        original = bytes(page[target : target + 1])
        page[target] ^= 0x01
        injection = {
            "page_no": args.page,
            "type": "checksum_mismatch",
            "description": "命令行新增页校验和错误注入",
            "field": field_name,
            "offset": target,
            "length": 1,
            "original_hex": original.hex(),
            "damaged_hex": bytes(page[target : target + 1]).hex(),
            "expected_status": "校验和不符",
        }
    elif args.type == "record_truncation":
        field_name = args.field or "event"
        field = layout.record_fields.get(field_name)
        if field is None:
            print(f"字段不存在: {field_name}", file=sys.stderr)
            return 2
        target = args.offset if args.offset is not None else slot_offset + field.offset
        length = args.length or max(1, slot_length - field.offset)
        original = bytes(page[target : target + length])
        page[target : target + length] = b"\x00" * len(original)
        injection = {
            "page_no": args.page,
            "type": "record_truncation",
            "description": "命令行新增记录尾部截断注入",
            "field": field_name,
            "offset": target,
            "length": len(original),
            "original_hex": original.hex(),
            "damaged_hex": bytes(page[target : target + len(original)]).hex(),
            "expected_status": "记录截断",
        }
    else:
        field = layout.fields["header_len"]
        target = args.offset if args.offset is not None else field.offset
        original = bytes(page[target : target + field.length])
        page[target : target + field.length] = encode_field(field, 0xFFFF)
        from .page_codec import rewrite_page_checksum

        page = bytearray(rewrite_page_checksum(layout, bytes(page)))
        injection = {
            "page_no": args.page,
            "type": "header_corruption",
            "description": "命令行新增页头长度损坏注入",
            "field": "header_len",
            "offset": target,
            "length": field.length,
            "original_hex": original.hex(),
            "damaged_hex": bytes(page[target : target + field.length]).hex(),
            "expected_status": "页头损坏",
        }
    page_path.write_bytes(bytes(page))
    manifest_path = input_path / "corruption_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        manifest = {
            "format": "forest-corruption-manifest/v1",
            "seed": DEFAULT_SEED,
            "injections": [],
            "count": 0,
        }
    manifest.setdefault("injections", []).append(injection)
    manifest["count"] = len(manifest["injections"])
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _update_sample_manifest(input_path)
    print(
        json.dumps(
            {
                "command": "inject",
                "status": "ok",
                "page_no": args.page,
                "type": args.type,
                "offset": injection["offset"],
                "expected_status": injection["expected_status"],
                "output": str(page_path),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    base = Path(args.workdir) if args.workdir else None
    if base:
        base.mkdir(parents=True, exist_ok=True)
        first = base / "run_a"
        second = base / "run_b"
        for path in (first, second):
            if path.exists():
                import shutil

                shutil.rmtree(path)
    else:
        temp = tempfile.TemporaryDirectory(prefix="forest-diag-verify-")
        first = Path(temp.name) / "run_a"
        second = Path(temp.name) / "run_b"
    try:
        generate_sample(first, args.seed)
        generate_sample(second, args.seed)
        manifest_a = json.loads((first / "sample_manifest.json").read_text(encoding="utf-8"))
        manifest_b = json.loads((second / "sample_manifest.json").read_text(encoding="utf-8"))
        determinism = manifest_a.get("files") == manifest_b.get("files")
        report, code = diagnose(first, first / "diagnosis")
        truth = json.loads((first / "truth.json").read_text(encoding="utf-8"))
        expected_status = {
            item["page_no"]: item["expected_status"] for item in truth["pages"]
        }
        actual_status = {
            item["page_no"]: item["status"] for item in report.get("page_validation", [])
        }
        statuses_ok = expected_status == actual_status
        consistency = report.get("rebuild", {}).get("compare", {}).get("consistent", False)
        result = {
            "command": "verify",
            "status": (
                "ok"
                if determinism and statuses_ok and consistency and code == 0
                else "failed"
            ),
            "determinism": determinism,
            "statuses_match_truth": statuses_ok,
            "incremental_consistent": consistency,
            "diagnose_exit_code": code,
            "first": str(first),
            "truth_pages": expected_status,
            "actual_pages": actual_status,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if result["status"] == "ok" else 1
    finally:
        if not base and "temp" in locals():
            temp.cleanup()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="forest-diag",
        description="林区巡护通信基站页诊断工作台（离线、标准库 + SQLite）",
    )
    parser.add_argument("--version", action="version", version="forest-diag 1.0.0")
    parser.add_argument("--out", "-o", dest="global_out", default=None)
    parser.add_argument("--input", "-i", dest="global_input", default=None)
    parser.add_argument("--seed", type=int, dest="global_seed", default=DEFAULT_SEED)
    parser.add_argument("--generate", action="store_true", dest="global_generate")
    parser.add_argument("--diagnose", action="store_true", dest="global_diagnose")
    parser.add_argument("--verify", action="store_true", dest="global_verify")
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser(
        "generate", aliases=["sample"], help="生成固定种子的三类损坏样本"
    )
    generate.add_argument("--out", "-o", default=DEFAULT_OUTPUT_DIR)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.set_defaults(func=_cmd_generate)

    diagnose_parser = subparsers.add_parser(
        "diagnose", aliases=["check"], help="诊断已有样本输入"
    )
    diagnose_parser.add_argument("--input", "-i", required=True)
    diagnose_parser.add_argument("--output", "-o", default=None)
    diagnose_parser.add_argument("--defs", default=None)
    diagnose_parser.add_argument("--db", default=None)
    diagnose_parser.add_argument("--pages", default=None)
    diagnose_parser.set_defaults(func=_cmd_diagnose)

    run = subparsers.add_parser("run", help="生成并立即诊断")
    run.add_argument("--out", "-o", default=DEFAULT_OUTPUT_DIR)
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.set_defaults(func=_cmd_run)

    inject = subparsers.add_parser("inject", help="向已生成样本注入新的损坏")
    inject.add_argument("--input", "-i", required=True)
    inject.add_argument("--page", type=int, required=True)
    inject.add_argument(
        "--type",
        choices=("checksum_mismatch", "record_truncation", "header_corruption"),
        default="checksum_mismatch",
    )
    inject.add_argument("--slot", type=int, default=0)
    inject.add_argument("--field", default=None)
    inject.add_argument("--offset", type=int, default=None)
    inject.add_argument("--length", type=int, default=None)
    inject.set_defaults(func=_cmd_inject)

    verify = subparsers.add_parser(
        "verify", aliases=["selftest"], help="重复生成并验证确定性与增量一致性"
    )
    verify.add_argument("--workdir", default=None)
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        output = args.global_out or DEFAULT_OUTPUT_DIR
        if args.global_verify:
            args = parser.parse_args(["verify", "--seed", str(args.global_seed)])
        elif args.global_diagnose:
            args = parser.parse_args(
                ["diagnose", "--input", args.global_input or output]
            )
        elif args.global_generate:
            args = parser.parse_args(
                ["generate", "--out", output, "--seed", str(args.global_seed)]
            )
        else:
            args = parser.parse_args(
                ["run", "--out", output, "--seed", str(args.global_seed)]
            )
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130
    except Exception as exc:
        if getattr(args, "command", None) in ("diagnose", "check"):
            print(f"诊断内部错误: {exc}", file=sys.stderr)
            return 2
        print(f"内部错误: {exc}", file=sys.stderr)
        return 2

