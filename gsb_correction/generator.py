"""Generate a deterministic scanned-page batch and model declarations.

The generated data is intentionally local and synthetic.  It contains no
images or model weights, but it carries enough information to exercise the
same speculative accept/truncate/fallback path as a real drafting service.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .deterministic import stable_index, stable_unit

VOCABULARY: tuple[str, ...] = tuple(
    "天地玄黄宇宙洪荒日月盈昃辰宿列张寒来暑往秋收冬藏闰余成岁律吕调阳"
    "云腾致雨露结为霜金生丽水玉出昆冈剑号巨阙珠称夜光果珍李柰菜重芥姜"
    "海咸河淡鳞潜羽翔龙师火帝鸟官人皇始制文字乃服衣裳推位让国有虞陶唐"
    "吊民伐罪周发殷汤坐朝问道垂拱平章爱育黎首臣伏戎羌遐迩一体率宾归王"
)

DEFAULT_SEED = 1095
DEFAULT_PAGE_COUNT = 10

# These fixed positions exercise the non-text page states without relying on
# random status selection.  The states are also copied into the embedded truth.
SKIPPED_PAGE_ORDERS = {4}
ABORTED_PAGE_ORDERS = {8}


def _source_tokens(seed: int, page_id: str, count: int) -> list[str]:
    return [
        VOCABULARY[stable_index(len(VOCABULARY), seed, page_id, "source", position)]
        for position in range(count)
    ]


def derive_truth_tokens(
    seed: int, page_id: str, source_tokens: list[str], vocabulary: list[str] | tuple[str, ...]
) -> list[str]:
    """Derive the synthetic target model's canonical corrected tokens.

    Both the generator and simulator call this pure function.  A switch changes
    the distributions and residence ledger, not the page's canonical text, so
    interrupted and resumed page runs remain comparable.
    """

    if not vocabulary:
        raise ValueError("vocabulary must not be empty")
    result: list[str] = []
    for position, source in enumerate(source_tokens):
        roll = stable_unit(seed, page_id, "truth", position, source)
        if roll < 0.34 and len(vocabulary) > 1:
            current = vocabulary.index(source) if source in vocabulary else -1
            offset = 1 + stable_index(len(vocabulary) - 1, seed, page_id, "correction", position)
            replacement = vocabulary[(current + offset) % len(vocabulary)]
            result.append(replacement)
        else:
            result.append(source)
    return result


def _render_lines(tokens: list[str], line_lengths: list[int]) -> list[str]:
    lines: list[str] = []
    cursor = 0
    for length in line_lengths:
        lines.append("".join(tokens[cursor : cursor + length]))
        cursor += length
    if cursor < len(tokens):
        lines.append("".join(tokens[cursor:]))
    return lines


def _build_pages(seed: int, volume_id: str, page_count: int) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    for page_order in range(1, page_count + 1):
        page_id = f"{volume_id}-p{page_order:04d}"
        if page_order in SKIPPED_PAGE_ORDERS:
            pages.append(
                {
                    "page_id": page_id,
                    "page_order": page_order,
                    "status": "skipped",
                    "derived_lines": [],
                    "line_token_counts": [],
                    "max_new_tokens": 0,
                }
            )
            continue

        first_length = 9 + stable_index(2, seed, page_id, "line-length")
        second_length = 9 + stable_index(2, seed, page_id, "line-length-2")
        line_lengths = [first_length, second_length]
        source_tokens = _source_tokens(seed, page_id, first_length + second_length)
        status = "aborted" if page_order in ABORTED_PAGE_ORDERS else "ready"
        pages.append(
            {
                "page_id": page_id,
                "page_order": page_order,
                "status": status,
                "derived_lines": _render_lines(source_tokens, line_lengths),
                "line_token_counts": line_lengths,
                "max_new_tokens": len(source_tokens) if status == "ready" else 0,
            }
        )
    return pages


def build_sample(seed: int = DEFAULT_SEED, page_count: int = DEFAULT_PAGE_COUNT) -> tuple[dict[str, Any], dict[str, Any]]:
    if page_count < 1:
        raise ValueError("page_count must be positive")

    volume_id = f"vol-{seed}-A01"
    pages = _build_pages(seed, volume_id, page_count)
    batch_id = f"{volume_id}-batch-{seed}"
    skipped_orders = sorted(order for order in SKIPPED_PAGE_ORDERS if order <= page_count)
    aborted_orders = sorted(order for order in ABORTED_PAGE_ORDERS if order <= page_count)

    truth_pages: dict[str, dict[str, Any]] = {}
    for page in pages:
        page_id = page["page_id"]
        if page["status"] == "ready":
            source_tokens = list("".join(page["derived_lines"]))
            target_tokens = derive_truth_tokens(seed, page_id, source_tokens, VOCABULARY)
            target_lines = _render_lines(target_tokens, page["line_token_counts"])
            corrected_text = "\n".join(target_lines)
            expected_final_status = "corrected"
        else:
            target_lines = []
            corrected_text = ""
            expected_final_status = page["status"]
        truth_pages[str(page["page_order"])] = {
            "page_id": page_id,
            "initial_status": page["status"],
            "expected_final_status": expected_final_status,
            "corrected_lines": target_lines,
            "corrected_text": corrected_text,
        }

    batch = {
        "schema_version": 1,
        "generator_version": "gsb-synthetic-v1",
        "batch_id": batch_id,
        "volume_id": volume_id,
        "seed": seed,
        "page_count": len(pages),
        "pages": pages,
        "switch_events": [
            event
            for event in (
                {
                    "event_id": "switch-after-p0003",
                    "sequence": 1,
                    "after_page_order": 3,
                    "draft_version": "draft-v2",
                    "target_version": "target-v2",
                    "inflight_disposition": "retain",
                }
                if page_count >= 3
                else None,
                {
                    "event_id": "switch-after-p0006",
                    "sequence": 2,
                    "after_page_order": 6,
                    "draft_version": "draft-v3",
                    "target_version": None,
                    "inflight_disposition": "retain",
                }
                if page_count >= 6
                else None,
            )
            if event is not None
        ],
        "truth": {
            "page_orders": [page["page_order"] for page in pages],
            "pages": truth_pages,
            "expected_processed_pages": [
                page["page_order"] for page in pages if page["status"] == "ready"
            ],
            "expected_skipped_pages": skipped_orders,
            "expected_aborted_pages": aborted_orders,
            "expected_unprocessed_pages": [],
        },
    }

    models = {
        "schema_version": 1,
        "volume_id": volume_id,
        "seed": seed,
        "budget_mb": 1024.0,
        "runtime_overhead_mb": 192.0,
        "selection_policy": "declaration_order",
        "acceptance_threshold": 0.08,
        "low_confidence_threshold": 0.02,
        "draft_lookahead": 4,
        "max_rounds_per_page": 128,
        "vocabulary": list(VOCABULARY),
        "draft_models": [
            {"version": "draft-v1", "kind": "draft", "vram_mb": 176.0, "priority": 1},
            {"version": "draft-v2", "kind": "draft", "vram_mb": 224.0, "priority": 2},
            {"version": "draft-v3", "kind": "draft", "vram_mb": 288.0, "priority": 3},
        ],
        "target_models": [
            {"version": "target-v1", "kind": "target", "vram_mb": 448.0, "priority": 1},
            {"version": "target-v2", "kind": "target", "vram_mb": 512.0, "priority": 2},
            {"version": "target-v3", "kind": "target", "vram_mb": 640.0, "priority": 3},
        ],
    }
    return batch, models


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    tmp_path.replace(path)


def generate_sample(
    seed: int = DEFAULT_SEED,
    out_dir: str | Path = "samples",
    page_count: int = DEFAULT_PAGE_COUNT,
) -> dict[str, str]:
    batch, models = build_sample(seed=seed, page_count=page_count)
    out_path = Path(out_dir)
    batch_path = out_path / "batch.json"
    models_path = out_path / "models.json"
    write_json(batch_path, batch)
    write_json(models_path, models)
    return {
        "batch_path": str(batch_path.resolve()),
        "models_path": str(models_path.resolve()),
        "batch_id": batch["batch_id"],
    }

