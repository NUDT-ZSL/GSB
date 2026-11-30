"""Batch pipeline orchestration and output assembly."""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, UnidentifiedImageError

from .citations import build_citation_report
from .config import Config
from .continuation import merge_continuations
from .errors import (
    E_IMAGE_DECODE,
    E_MISSING_IMAGE,
    E_PAGE_PROCESSING,
    InputError,
)
from .geometry import iou, overlap_ratio
from .io_utils import derive_caption_candidates, load_captions, load_ocr
from .models import (
    CaptionCandidate,
    ContinuationDecision,
    DocumentSpec,
    LogicalTable,
    OCRLine,
    PageResult,
)
from .segmentation import detect_regions
from .table_structure import recover_tables


@dataclass
class PipelineOutputs:
    regions: dict[str, Any]
    cells: dict[str, Any]
    merged_tables: dict[str, Any]
    citation_report: dict[str, Any]
    quality_consistency: dict[str, Any]
    errors: list[dict[str, Any]]
    summary: dict[str, Any]


@dataclass
class PaperPass:
    paper_id: str
    quality: str
    pages: list[PageResult]
    logical_tables: list[LogicalTable]
    continuation_decisions: list[ContinuationDecision]
    errors: list[dict[str, Any]] = field(default_factory=list)


def run_batch(
    documents: Sequence[DocumentSpec],
    config: Config,
    *,
    output_dir: Path | None = None,
) -> PipelineOutputs:
    started = time.monotonic()
    page_results: dict[tuple[str, str, str], PageResult] = {}
    errors: list[dict[str, Any]] = []
    for spec in sorted(documents, key=lambda item: (item.paper_id, item.sequence, item.quality, item.sample_id)):
        try:
            result = process_page(spec, config)
            page_results[(spec.paper_id, spec.quality, spec.page_id)] = result
        except InputError as exc:
            errors.append(_error_record(spec, exc))
        except Exception as exc:  # A bad page must not abort the rest of the batch.
            wrapped = InputError(
                E_PAGE_PROCESSING,
                f"{type(exc).__name__}: {exc}",
                stage="processing",
            )
            errors.append(_error_record(spec, wrapped))

    grouped: dict[tuple[str, str], list[PageResult]] = defaultdict(list)
    for result in page_results.values():
        grouped[(result.spec.paper_id, result.spec.quality)].append(result)

    paper_ids = sorted({paper_id for paper_id, _ in grouped})
    primary_quality_by_paper: dict[str, str] = {}
    for paper_id in paper_ids:
        qualities = sorted({quality for candidate, quality in grouped if candidate == paper_id})
        if config.primary_quality in qualities:
            primary_quality_by_paper[paper_id] = config.primary_quality
        elif qualities:
            primary_quality_by_paper[paper_id] = qualities[0]

    passes: dict[tuple[str, str], PaperPass] = {}
    for (paper_id, quality), pages in sorted(grouped.items()):
        ordered = sorted(pages, key=lambda page: (page.spec.sequence, page.spec.sample_id))
        logical_tables, decisions = merge_continuations(paper_id, ordered, config)
        passes[(paper_id, quality)] = PaperPass(
            paper_id=paper_id,
            quality=quality,
            pages=ordered,
            logical_tables=logical_tables,
            continuation_decisions=decisions,
        )

    primary_passes = [
        passes[(paper_id, primary_quality_by_paper[paper_id])]
        for paper_id in paper_ids
        if (paper_id, primary_quality_by_paper.get(paper_id)) in passes
    ]
    primary_pages = [
        page for paper_pass in primary_passes for page in paper_pass.pages
    ]
    primary_pages.sort(key=lambda page: (page.spec.paper_id, page.spec.sequence, page.spec.sample_id))

    regions_output = {
        "schema_version": "1.0",
        "primary_quality": config.primary_quality,
        "documents": [page.to_region_document() for page in primary_pages],
        "regions": [
            {
                **region.to_dict(),
                "paper_id": page.spec.paper_id,
                "sample_id": page.spec.sample_id,
                "quality": page.spec.quality,
                "sequence": page.spec.sequence,
                "image": str(page.spec.image_path),
            }
            for page in primary_pages
            for region in page.regions
        ],
    }
    cells_output = {
        "schema_version": "1.0",
        "primary_quality": config.primary_quality,
        "documents": [page.to_cell_document() for page in primary_pages],
    }
    merged_output = {
        "schema_version": "1.0",
        "primary_quality": config.primary_quality,
        "papers": [_paper_tables_dict(paper_pass) for paper_pass in primary_passes],
        "logical_tables": [
            table.to_dict()
            for paper_pass in primary_passes
            for table in paper_pass.logical_tables
        ],
        "continuation_decisions": [
            decision.to_dict()
            for paper_pass in primary_passes
            for decision in paper_pass.continuation_decisions
        ],
    }
    citation_reports = [
        build_citation_report(paper_pass.paper_id, paper_pass.pages, paper_pass.logical_tables)
        for paper_pass in primary_passes
    ]
    citation_output = {
        "schema_version": "1.0",
        "primary_quality": config.primary_quality,
        "papers": citation_reports,
        "summary": {
            "papers": len(citation_reports),
            "links": sum(report["summary"]["links"] for report in citation_reports),
            "references": sum(report["summary"]["references"] for report in citation_reports),
            "unmatched_captions": sum(report["summary"]["unmatched_captions"] for report in citation_reports),
        },
    }
    quality_consistency = build_quality_consistency(
        paper_ids=paper_ids,
        primary_quality_by_paper=primary_quality_by_paper,
        passes=passes,
        config=config,
    )
    elapsed = time.monotonic() - started
    summary = {
        "status": "completed_with_errors" if errors else "completed",
        "documents_discovered": len(documents),
        "pages_processed": len(page_results),
        "pages_failed": len(errors),
        "papers": len(paper_ids),
        "regions": len(regions_output["regions"]),
        "table_instances": sum(len(page.tables) for page in primary_pages),
        "logical_tables": len(merged_output["logical_tables"]),
        "continuation_decisions": len(merged_output["continuation_decisions"]),
        "citation_links": citation_output["summary"]["links"],
        "quality_consistency": quality_consistency["all_consistent"],
        "elapsed_seconds": round(elapsed, 3),
        "primary_quality_by_paper": primary_quality_by_paper,
        "outputs": {
            "regions": "regions.json",
            "cells": "cells.json",
            "merged_tables": "merged_tables.json",
            "citation_report": "citation_report.json",
            "quality_consistency": "quality_consistency.json",
            "errors": "errors.json",
            "summary": "run_summary.json",
        },
    }
    outputs = PipelineOutputs(
        regions=regions_output,
        cells=cells_output,
        merged_tables=merged_output,
        citation_report=citation_output,
        quality_consistency=quality_consistency,
        errors=errors,
        summary=summary,
    )
    if output_dir is not None:
        write_outputs(outputs, output_dir)
    return outputs


def process_page(spec: DocumentSpec, config: Config) -> PageResult:
    if not spec.image_path.is_file():
        raise InputError(E_MISSING_IMAGE, f"image does not exist: {spec.image_path}", stage="image")
    try:
        with Image.open(spec.image_path) as image:
            gray_image = image.convert("L")
            gray = np.asarray(gray_image, dtype=np.uint8)
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise InputError(E_IMAGE_DECODE, f"cannot decode image {spec.image_path}: {exc}", stage="image") from exc
    if gray.size == 0:
        raise InputError(E_IMAGE_DECODE, f"empty image: {spec.image_path}", stage="image")
    height, width = gray.shape

    ocr_lines = _clip_ocr_lines(load_ocr(spec.ocr_path, spec.ocr_inline), width, height)
    explicit_captions = load_captions(
        spec.captions_path,
        spec.captions_inline,
        page_keys=(spec.sample_id, spec.page_id, spec.logical_page_id),
    )
    explicit_captions = _clip_captions(explicit_captions, width, height)
    derived_captions = derive_caption_candidates(ocr_lines)
    regions, filtered = detect_regions(
        page_id=spec.page_id,
        logical_page_id=spec.logical_page_id,
        sequence=spec.sequence,
        gray=gray,
        ocr_lines=ocr_lines,
        captions=explicit_captions,
        config=config,
        derived_captions=derived_captions,
    )
    tables = recover_tables(
        regions,
        gray,
        ocr_lines,
        page_id=spec.page_id,
        logical_page_id=spec.logical_page_id,
        sequence=spec.sequence,
        config=config,
    )
    warnings = []
    if not regions:
        warnings.append("W_NO_REGIONS")
    all_captions = list(explicit_captions)
    attached_caption_ids = {region.caption_id for region in regions if region.caption_id}
    for caption in derived_captions:
        if (
            caption.id not in attached_caption_ids
            and any(overlap_ratio(caption.bbox, table.bbox) > 0.72 for table in tables)
        ):
            continue
        if not any(
            iou(caption.bbox, existing.bbox) > 0.72
            or (caption.text.strip() == existing.text.strip() and iou(caption.bbox, existing.bbox) > 0.35)
            for existing in all_captions
        ):
            all_captions.append(caption)
    all_captions.sort(key=lambda item: (item.bbox.y0, item.bbox.x0))
    return PageResult(
        spec=spec,
        width=width,
        height=height,
        regions=regions,
        tables=tables,
        ocr_lines=ocr_lines,
        captions=all_captions,
        filtered_candidates=filtered,
        warnings=warnings,
    )


def _clip_ocr_lines(lines: Sequence[OCRLine], width: int, height: int) -> list[OCRLine]:
    result = []
    for line in lines:
        bbox = line.bbox.clip(width, height)
        if bbox.width < 1 or bbox.height < 1:
            continue
        result.append(
            OCRLine(
                id=line.id,
                text=line.text,
                bbox=bbox,
                confidence=line.confidence,
            )
        )
    return result


def _clip_captions(
    captions: Sequence[CaptionCandidate], width: int, height: int
) -> list[CaptionCandidate]:
    result: list[CaptionCandidate] = []
    for caption in captions:
        bbox = caption.bbox.clip(width, height)
        if bbox.width < 2 or bbox.height < 2:
            continue
        result.append(
            CaptionCandidate(
                id=caption.id,
                kind=caption.kind,
                text=caption.text,
                bbox=bbox,
                confidence=caption.confidence,
                label=caption.label,
                raw=caption.raw,
            )
        )
    return result


def _error_record(spec: DocumentSpec, error: InputError) -> dict[str, Any]:
    return {
        "sample_id": spec.sample_id,
        "page_id": spec.page_id,
        "logical_page_id": spec.logical_page_id,
        "paper_id": spec.paper_id,
        "quality": spec.quality,
        "image": str(spec.image_path),
        **error.to_dict(),
    }


def _paper_tables_dict(paper_pass: PaperPass) -> dict[str, Any]:
    return {
        "paper_id": paper_pass.paper_id,
        "quality": paper_pass.quality,
        "logical_tables": [table.to_dict() for table in paper_pass.logical_tables],
        "continuation_decisions": [
            decision.to_dict() for decision in paper_pass.continuation_decisions
        ],
    }


def build_quality_consistency(
    *,
    paper_ids: Sequence[str],
    primary_quality_by_paper: dict[str, str],
    passes: dict[tuple[str, str], PaperPass],
    config: Config,
) -> dict[str, Any]:
    paper_reports = []
    all_consistent = True
    for paper_id in paper_ids:
        primary_quality = primary_quality_by_paper.get(paper_id)
        primary_pass = passes.get((paper_id, primary_quality or ""))
        if primary_pass is None:
            continue
        qualities = sorted({quality for candidate, quality in passes if candidate == paper_id})
        variants = [quality for quality in qualities if quality != primary_quality]
        primary_by_page = {page.spec.logical_page_id: page for page in primary_pass.pages}
        variant_reports = []
        for quality in variants:
            variant_pass = passes[(paper_id, quality)]
            variant_by_page = {page.spec.logical_page_id: page for page in variant_pass.pages}
            page_reports = []
            for logical_page_id, reference_page in sorted(primary_by_page.items()):
                candidate_page = variant_by_page.get(logical_page_id)
                report = _compare_page(reference_page, candidate_page, config)
                page_reports.append(
                    {
                        "logical_page_id": logical_page_id,
                        **report,
                    }
                )
            continuation = _compare_continuations(primary_pass, variant_pass)
            stable = all(page["stable"] for page in page_reports) and continuation["stable"]
            all_consistent = all_consistent and stable
            variant_reports.append(
                {
                    "quality": quality,
                    "pages": page_reports,
                    "continuation": continuation,
                    "stable": stable,
                }
            )
        paper_reports.append(
            {
                "paper_id": paper_id,
                "reference_quality": primary_quality,
                "variants": variant_reports,
                "stable": all(report["stable"] for report in variant_reports) if variant_reports else True,
            }
        )
    return {
        "reference_primary_quality": config.primary_quality,
        "region_iou_threshold": config.quality_region_iou_threshold,
        "papers": paper_reports,
        "all_consistent": all_consistent,
    }


def _compare_page(
    reference: PageResult,
    candidate: PageResult | None,
    config: Config,
) -> dict[str, Any]:
    if candidate is None:
        return {
            "regions": {"stable": False, "reason": "page_missing_in_variant"},
            "tables": {"stable": False, "reason": "page_missing_in_variant"},
            "stable": False,
        }
    region_comparison = _compare_regions(reference, candidate, config)
    table_comparison = _compare_tables(reference, candidate)
    return {
        "regions": region_comparison,
        "tables": table_comparison,
        "stable": bool(region_comparison["stable"] and table_comparison["stable"]),
    }


def _compare_regions(reference: PageResult, candidate: PageResult, config: Config) -> dict[str, Any]:
    candidates = list(candidate.regions)
    used: set[int] = set()
    matches = []
    for reference_region in reference.regions:
        options = [
            (iou(reference_region.bbox, item.bbox), index)
            for index, item in enumerate(candidates)
            if index not in used and item.kind == reference_region.kind
        ]
        if not options:
            continue
        best_iou, best_index = max(options)
        used.add(best_index)
        target = candidates[best_index]
        delta = [
            target.bbox.x0 - reference_region.bbox.x0,
            target.bbox.y0 - reference_region.bbox.y0,
            target.bbox.x1 - reference_region.bbox.x1,
            target.bbox.y1 - reference_region.bbox.y1,
        ]
        matches.append(
            {
                "kind": reference_region.kind,
                "reference_region_id": reference_region.id,
                "candidate_region_id": target.id,
                "iou": round(best_iou, 4),
                "bbox_delta": [round(value, 2) for value in delta],
            }
        )
    expected_count = len(reference.regions)
    matched_count = len(matches)
    mean_iou = sum(match["iou"] for match in matches) / matched_count if matches else 0.0
    min_iou = min((match["iou"] for match in matches), default=0.0)
    stable = (
        expected_count == len(candidate.regions)
        and matched_count == expected_count
        and min_iou >= config.quality_region_iou_threshold
    )
    return {
        "reference_count": expected_count,
        "candidate_count": len(candidate.regions),
        "matched_count": matched_count,
        "mean_iou": round(mean_iou, 4),
        "min_iou": round(min_iou, 4),
        "matches": matches,
        "stable": stable,
    }


def _compare_tables(reference: PageResult, candidate: PageResult) -> dict[str, Any]:
    remaining = list(candidate.tables)
    matches = []
    for reference_table in reference.tables:
        if not remaining:
            continue
        scored = [
            (iou(reference_table.bbox, table.bbox), index)
            for index, table in enumerate(remaining)
        ]
        best_iou, best_index = max(scored)
        target = remaining.pop(best_index)
        matches.append(
            {
                "reference_table_id": reference_table.id,
                "candidate_table_id": target.id,
                "bbox_iou": round(best_iou, 4),
                "reference_rows": reference_table.n_rows,
                "candidate_rows": target.n_rows,
                "reference_cols": reference_table.n_cols,
                "candidate_cols": target.n_cols,
                "structure_signature_match": reference_table.structure_signature() == target.structure_signature(),
                "stable": (
                    reference_table.n_rows == target.n_rows
                    and reference_table.n_cols == target.n_cols
                    and reference_table.structure_signature() == target.structure_signature()
                ),
            }
        )
    stable = (
        len(reference.tables) == len(candidate.tables)
        and len(matches) == len(reference.tables)
        and all(match["stable"] for match in matches)
    )
    return {
        "reference_count": len(reference.tables),
        "candidate_count": len(candidate.tables),
        "matches": matches,
        "stable": stable,
    }


def _compare_continuations(reference: PaperPass, candidate: PaperPass) -> dict[str, Any]:
    reference_groups = sorted(
        (table.label or "", tuple(table.page_ids), len(table.segments), table.n_cols, table.n_rows)
        for table in reference.logical_tables
    )
    candidate_groups = sorted(
        (table.label or "", tuple(table.page_ids), len(table.segments), table.n_cols, table.n_rows)
        for table in candidate.logical_tables
    )
    reference_decisions = sorted(
        (decision.from_page_id, decision.to_page_id, decision.source_label or "", decision.target_label or "", decision.accepted)
        for decision in reference.continuation_decisions
    )
    candidate_decisions = sorted(
        (decision.from_page_id, decision.to_page_id, decision.source_label or "", decision.target_label or "", decision.accepted)
        for decision in candidate.continuation_decisions
    )
    groups_stable = reference_groups == candidate_groups
    decisions_stable = reference_decisions == candidate_decisions
    return {
        "reference_groups": reference_groups,
        "candidate_groups": candidate_groups,
        "groups_stable": groups_stable,
        "decisions_stable": decisions_stable,
        "stable": groups_stable and decisions_stable,
    }


def write_outputs(outputs: PipelineOutputs, output_dir: Path) -> None:
    from .io_utils import write_json

    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "regions.json", outputs.regions)
    write_json(output_dir / "cells.json", outputs.cells)
    write_json(output_dir / "merged_tables.json", outputs.merged_tables)
    write_json(output_dir / "citation_report.json", outputs.citation_report)
    write_json(output_dir / "quality_consistency.json", outputs.quality_consistency)
    write_json(output_dir / "errors.json", outputs.errors)
    write_json(output_dir / "run_summary.json", outputs.summary)

