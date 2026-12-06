"""Command line entry point.

Examples:
    python -m oral_history.cli run --config oral_history_config.json
    python -m oral_history.cli verify-generation --config oral_history_config.json
    python -m oral_history.cli query --text "嗯，阿海在东关街……"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .config import load_config
from .generator import corpus_bytes, generate_corpus
from .index import EmbeddingIndex
from .model import DualTowerEncoder
from .pipeline import run_pipeline
from .utils import read_jsonl


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def _default_config_path() -> str | None:
    candidate = Path("oral_history_config.json")
    return str(candidate) if candidate.exists() else None


def command_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    result = run_pipeline(config, output_override=args.output_dir)
    _print_json(result["summary"])
    return 0


def command_verify_generation(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    first = generate_corpus(config)
    second = generate_corpus(config)
    first_bytes = corpus_bytes(first)
    second_bytes = corpus_bytes(second)
    first_hash = hashlib.sha256(first_bytes).hexdigest()
    second_hash = hashlib.sha256(second_bytes).hexdigest()
    result = {
        "first_sha256": first_hash,
        "second_sha256": second_hash,
        "byte_identical": first_bytes == second_bytes,
        "paragraphs": len(first["paragraphs"]),
        "entries": len(first["entries"]),
        "related_ids_per_paragraph": 3,
    }
    _print_json(result)
    return 0 if first_bytes == second_bytes else 1


def _resolve_index_dir(args: argparse.Namespace, config: dict[str, Any]) -> Path:
    if args.index_dir:
        return Path(args.index_dir)
    return Path(args.output_dir or config["output_dir"]) / config["retrieval"]["index_dir"]


def command_query(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    index_dir = _resolve_index_dir(args, config)
    model = DualTowerEncoder.load(index_dir / "model.npz")
    meta = json.loads((index_dir / "index_meta.json").read_text(encoding="utf-8"))
    entries = read_jsonl(index_dir / "entries.jsonl")
    embeddings = np.load(index_dir / "entry_embeddings.npy", allow_pickle=False)
    index = EmbeddingIndex(
        index_dir,
        entries,
        embeddings,
        meta["config_fingerprint"],
        int(args.top_k or meta["top_k"]),
    )
    if args.text_file:
        text = Path(args.text_file).read_text(encoding="utf-8").strip()
    elif args.text:
        text = args.text
    else:
        raise SystemExit("query requires --text or --text-file")
    record = index.query(
        model,
        text,
        meta["config_fingerprint"],
        related_entry_ids=None,
    )
    _print_json(record)
    return 0


def build_parser() -> argparse.ArgumentParser:
    default_config = _default_config_path()
    parser = argparse.ArgumentParser(
        description="Deterministic two-tower oral-history association retrieval"
    )
    parser.add_argument(
        "--config",
        default=default_config,
        help="JSON config path (default: ./oral_history_config.json when present)",
    )
    subparsers = parser.add_subparsers(dest="command", required=False)

    run = subparsers.add_parser("run", help="generate data, train, evaluate and index")
    run.add_argument("--config", default=default_config)
    run.add_argument("--output-dir", default=None)
    run.set_defaults(func=command_run)

    verify = subparsers.add_parser(
        "verify-generation", help="regenerate twice and compare canonical bytes"
    )
    verify.add_argument("--config", default=default_config)
    verify.set_defaults(func=command_verify_generation)

    query = subparsers.add_parser("query", help="query a persisted index")
    query.add_argument("--config", default=default_config)
    query.add_argument("--output-dir", default=None)
    query.add_argument("--index-dir", default=None)
    query.add_argument("--text", default=None)
    query.add_argument("--text-file", default=None)
    query.add_argument("--top-k", type=int, default=None)
    query.set_defaults(func=command_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.func = command_run
        args.output_dir = None
    try:
        return int(args.func(args))
    except (KeyError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

