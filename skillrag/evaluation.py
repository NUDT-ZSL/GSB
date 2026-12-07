from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any

import numpy as np

from .ce import independent_token_losses
from .model import TinyCausalLM
from .tokenizer import CharTokenizer
from .util import ensure_dir, read_jsonl, write_json, write_jsonl


def evaluate_heldout(
    run_dir: str | Path,
    *,
    checkpoint: str | Path | None = None,
    max_len: int = 208,
) -> dict[str, Any]:
    run_path = Path(run_dir)
    eval_dir = ensure_dir(run_path / "eval")
    samples = read_jsonl(run_path / "samples" / "heldout_samples.jsonl")
    weights = read_jsonl(run_path / "samples" / "heldout_weights.jsonl")
    weights_by_id = {int(row["sample_id"]): row for row in weights}
    tokenizer = CharTokenizer.load(run_path / "samples" / "tokenizer.json")
    checkpoint_path = Path(checkpoint) if checkpoint else run_path / "training" / "final.npz"
    model = TinyCausalLM.load(checkpoint_path)
    effective_max_len = min(model.max_len, max_len)

    sample_rows: list[dict[str, Any]] = []
    category_tokens: dict[str, int] = {}
    category_ce_sum: dict[str, float] = {}
    category_weights: dict[str, list[float]] = {}
    total_tokens = 0
    total_ce_sum = 0.0
    for sample in samples:
        sample_id = int(sample["sample_id"])
        category = sample["category"]
        sequence = tokenizer.encode(sample["text"], max_len=effective_max_len)
        x = np.asarray([sequence[:-1]], dtype=np.int64)
        y = np.asarray([sequence[1:]], dtype=np.int64)
        logits = model.logits(x)
        token_losses, valid = independent_token_losses(
            logits, y, pad_id=tokenizer.pad_id
        )
        ce_sum = float(np.sum(token_losses * valid))
        token_count = int(valid.sum())
        mean_ce = ce_sum / token_count
        ppl = math.exp(mean_ce)
        sample_weight = float(weights_by_id[sample_id]["sample_weight"])
        sample_rows.append(
            {
                "sample_id": sample_id,
                "job_id": int(sample["job_id"]),
                "split": sample["split"],
                "category": category,
                "token_count": token_count,
                "mean_ce": mean_ce,
                "ppl": ppl,
                "sample_weight": sample_weight,
                "selected_evidence_ids": sample["selected_evidence_ids"],
            }
        )
        category_tokens[category] = category_tokens.get(category, 0) + token_count
        category_ce_sum[category] = category_ce_sum.get(category, 0.0) + ce_sum
        category_weights.setdefault(category, []).append(sample_weight)
        total_tokens += token_count
        total_ce_sum += ce_sum

    overall_mean_ce = total_ce_sum / total_tokens
    overall_ppl = math.exp(overall_mean_ce)
    categories: list[dict[str, Any]] = []
    for category in sorted(category_tokens):
        tokens = category_tokens[category]
        mean_ce = category_ce_sum[category] / tokens
        ppl = math.exp(mean_ce)
        avg_weight = float(np.mean(category_weights[category]))
        categories.append(
            {
                "category": category,
                "sample_count": len(category_weights[category]),
                "token_count": tokens,
                "mean_ce": mean_ce,
                "ppl": ppl,
                "overall_ppl": overall_ppl,
                "ppl_delta": ppl - overall_ppl,
                "ppl_ratio": ppl / overall_ppl if overall_ppl else 0.0,
                "avg_sample_weight": avg_weight,
                "above_overall_ppl": ppl > overall_ppl,
                "still_above_overall_ppl": ppl > overall_ppl,
            }
        )

    report = {
        "checkpoint": str(checkpoint_path.relative_to(run_path))
        if checkpoint_path.is_relative_to(run_path)
        else str(checkpoint_path),
        "overall": {
            "sample_count": len(samples),
            "token_count": total_tokens,
            "mean_ce": overall_mean_ce,
            "ppl": overall_ppl,
        },
        "categories": categories,
        "above_overall_categories": [
            row["category"] for row in categories if row["above_overall_ppl"]
        ],
        "category_count": len(categories),
    }
    write_jsonl(eval_dir / "heldout_sample_ppl.jsonl", sample_rows)
    write_json(eval_dir / "category_ppl.json", report)
    write_json(
        eval_dir / "evaluation_summary.json",
        {
            "overall_ppl": overall_ppl,
            "above_overall_categories": report["above_overall_categories"],
            "category_count": len(categories),
            "sample_count": len(samples),
        },
    )
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Held-out next-token perplexity by skill category.")
    parser.add_argument("--run", type=Path, default=Path("runs/seed42"))
    parser.add_argument("--checkpoint", type=Path, default=None)
    parser.add_argument("--max-len", type=int, default=208)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = evaluate_heldout(args.run, checkpoint=args.checkpoint, max_len=args.max_len)
    print(
        f"overall_ppl={report['overall']['ppl']:.4f} "
        f"above_overall={report['above_overall_categories']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
