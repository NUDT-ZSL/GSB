"""Caption-to-region and caption-to-body-reference linking."""

from __future__ import annotations

from typing import Any, Sequence

from .geometry import BBox, interval_overlap_ratio, iou
from .models import CaptionCandidate, LogicalTable, PageResult, Region
from .text_utils import (
    FIGURE_CN_RE,
    FIGURE_RE,
    TABLE_CN_RE,
    TABLE_RE,
    normalize_label,
    normalize_text,
)


def build_citation_report(
    paper_id: str,
    pages: Sequence[PageResult],
    logical_tables: Sequence[LogicalTable],
) -> dict[str, Any]:
    ordered_pages = sorted(pages, key=lambda page: (page.spec.sequence, page.spec.sample_id))
    all_captions: list[tuple[PageResult, CaptionCandidate]] = [
        (page, caption) for page in ordered_pages for caption in page.captions
    ]
    all_regions: list[tuple[PageResult, Region]] = [
        (page, region) for page in ordered_pages for region in page.regions
    ]
    used_caption_keys: set[tuple[str, str]] = set()
    links: list[dict[str, Any]] = []
    table_peers: dict[str, list[LogicalTable]] = {}
    for table in logical_tables:
        if table.label:
            table_peers.setdefault(normalize_label(table.label), []).append(table)

    for page, region in all_regions:
        if region.kind == "table":
            logical = next(
                (
                    table
                    for table in logical_tables
                    if any(segment.get("region_id") == region.id for segment in table.segments)
                ),
                None,
            )
            if logical is not None:
                key = ("table", logical.id)
                if any(item.get("internal_key") == key for item in links):
                    continue
                link = _logical_table_link(
                    paper_id,
                    logical,
                    ordered_pages,
                    table_peers.get(normalize_label(logical.label), [logical]) if logical.label else [logical],
                )
                if link is not None:
                    link["internal_key"] = key
                    links.append(link)
                    used_caption_keys.update(
                        ("caption", str(segment.get("caption_id")))
                        for segment in logical.segments
                        if segment.get("caption_id")
                    )
                continue
        if region.kind == "figure":
            link = _figure_link(paper_id, page, region, ordered_pages)
            if link is not None:
                links.append(link)
                if region.caption_id:
                    used_caption_keys.add(("caption", region.caption_id))

    unmatched_captions: list[dict[str, Any]] = []
    for page, caption in all_captions:
        key = ("caption", caption.id)
        if key in used_caption_keys:
            continue
        if any(
            page.spec.page_id == candidate_page.spec.page_id
            and region.caption_id == caption.id
            for candidate_page, region in all_regions
        ):
            continue
        unmatched_captions.append(
            {
                "caption_id": caption.id,
                "page_id": page.spec.page_id,
                "kind": caption.kind,
                "label": caption.label,
                "text": caption.text,
                "bbox": caption.bbox.as_list(2),
                "reason": "no_linked_region",
            }
        )

    for link in links:
        link.pop("internal_key", None)
    summary = {
        "links": len(links),
        "figures": sum(1 for link in links if link["kind"] == "figure"),
        "tables": sum(1 for link in links if link["kind"] == "table"),
        "references": sum(len(link["references"]) for link in links),
        "unmatched_captions": len(unmatched_captions),
    }
    return {
        "paper_id": paper_id,
        "links": links,
        "unmatched_captions": unmatched_captions,
        "summary": summary,
    }


def _logical_table_link(
    paper_id: str,
    table: LogicalTable,
    pages: Sequence[PageResult],
    peer_tables: Sequence[LogicalTable] = (),
) -> dict[str, Any] | None:
    segments = []
    captions = []
    for segment in table.segments:
        page = next((item for item in pages if item.spec.page_id == segment.get("page_id")), None)
        region = next((item for item in page.regions if item.id == segment.get("region_id")), None) if page else None
        if region is None:
            continue
        segments.append(
            {
                "page_id": page.spec.page_id,
                "logical_page_id": page.spec.logical_page_id,
                "region_id": region.id,
                "bbox": region.bbox.as_list(2),
                "confidence": round(region.confidence, 4),
            }
        )
        if region.caption_id:
            caption = next((item for item in page.captions if item.id == region.caption_id), None)
            if caption is not None:
                captions.append(
                    {
                        "caption_id": caption.id,
                        "text": caption.text,
                        "bbox": caption.bbox.as_list(2),
                        "page_id": page.spec.page_id,
                    }
                )
    if not segments:
        return None
    caption_text = captions[0]["text"] if captions else ""
    references = _find_references("table", table.label, pages, caption_text)
    if len(peer_tables) > 1:
        references = [
            reference
            for reference in references
            if _owns_reference(table, reference, peer_tables, pages)
        ]
    match_basis = _aggregate_match_basis(pages, table, segments)
    match_basis["caption_count"] = len(captions)
    match_basis["continuation_segments"] = len(segments)
    return {
        "link_id": f"link_{paper_id}_table_{_id_safe(table.label or table.id)}_{_id_safe(table.id)}",
        "kind": "table",
        "label": table.label,
        "display_label": f"Table {table.label}" if table.label else table.id,
        "logical_table_id": table.id,
        "regions": segments,
        "captions": captions,
        "caption_text": caption_text,
        "caption_region_confidence": round(
            sum(segment["confidence"] for segment in segments) / len(segments), 4
        ),
        "match_basis": match_basis,
        "references": references,
        "reference_count": len(references),
    }


def _figure_link(
    paper_id: str,
    page: PageResult,
    region: Region,
    pages: Sequence[PageResult],
) -> dict[str, Any] | None:
    caption = next((item for item in page.captions if item.id == region.caption_id), None)
    references = _find_references(
        "figure", region.label, pages, caption.text if caption else region.caption_text or ""
    )
    gap, direction, x_overlap = _caption_region_geometry(caption, region)
    caption_body = _caption_body(caption.text if caption else region.caption_text or "")
    reference_content_scores = [
        _content_overlap(caption_body, reference["text"]) for reference in references
    ]
    confidence = region.confidence
    if references:
        confidence = min(1.0, confidence + 0.04)
    return {
        "link_id": f"link_{paper_id}_figure_{page.spec.page_id}_{_id_safe(region.label or region.id)}",
        "kind": "figure",
        "label": region.label,
        "display_label": f"Figure {region.label}" if region.label else region.id,
        "region_id": region.id,
        "page_id": page.spec.page_id,
        "logical_page_id": page.spec.logical_page_id,
        "regions": [
            {
                "page_id": page.spec.page_id,
                "logical_page_id": page.spec.logical_page_id,
                "region_id": region.id,
                "bbox": region.bbox.as_list(2),
                "confidence": round(region.confidence, 4),
            }
        ],
        "captions": (
            [
                {
                    "caption_id": caption.id,
                    "text": caption.text,
                    "bbox": caption.bbox.as_list(2),
                    "page_id": page.spec.page_id,
                }
            ]
            if caption
            else []
        ),
        "caption_text": caption.text if caption else region.caption_text,
        "caption_region_confidence": round(min(1.0, confidence), 4),
        "match_basis": {
            "method": "caption_visual_adjacency",
            "caption_gap": round(gap, 2),
            "direction": direction,
            "x_overlap": round(x_overlap, 4),
        },
        "references": references,
        "reference_count": len(references),
        "text_content_score": round(
            sum(reference_content_scores) / len(reference_content_scores), 4
        ) if reference_content_scores else 0.0,
    }


def _aggregate_match_basis(
    pages: Sequence[PageResult],
    table: LogicalTable,
    segments: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    first = segments[0]
    page = next((item for item in pages if item.spec.page_id == first["page_id"]), None)
    region = next((item for item in page.regions if item.id == first["region_id"]), None) if page else None
    if region is not None and region.caption_match:
        return dict(region.caption_match)
    return {
        "method": "table_header_continuation",
        "segment_count": len(table.segments),
    }


def _find_references(
    kind: str,
    label: str | None,
    pages: Sequence[PageResult],
    caption_text: str = "",
) -> list[dict[str, Any]]:
    if not label:
        return []
    normalized_target = normalize_label(label)
    pattern = FIGURE_RE if kind == "figure" else TABLE_RE
    chinese_pattern = FIGURE_CN_RE if kind == "figure" else TABLE_CN_RE
    references: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    caption_boxes: list[tuple[str, BBox]] = []
    table_boxes: list[tuple[str, BBox]] = [
        (page.spec.page_id, region.bbox)
        for page in pages
        for region in page.regions
        if region.kind == "table"
    ]
    for page in pages:
        for caption in page.captions:
            caption_boxes.append((page.spec.page_id, caption.bbox))
        for line in sorted(page.ocr_lines, key=lambda item: (item.bbox.y0, item.bbox.x0)):
            center_x, center_y = line.bbox.center
            if any(
                table_page == page.spec.page_id
                and box.x0 <= center_x <= box.x1
                and box.y0 <= center_y <= box.y1
                for table_page, box in table_boxes
            ):
                continue
            if any(
                caption_page == page.spec.page_id and iou(line.bbox, box) >= 0.55
                for caption_page, box in caption_boxes
            ):
                continue
            matches = list(pattern.finditer(line.text)) + list(chinese_pattern.finditer(line.text))
            for match_index, match in enumerate(matches, start=1):
                found_label = normalize_label(match.group(1))
                if found_label != normalized_target:
                    continue
                key = (page.spec.page_id, line.id, str(match_index))
                if key in seen:
                    continue
                seen.add(key)
                references.append(
                    {
                        "reference_id": f"ref_{page.spec.page_id}_{line.id}_{match_index}",
                        "page_id": page.spec.page_id,
                        "logical_page_id": page.spec.logical_page_id,
                        "ocr_line_id": line.id,
                        "text": line.text,
                        "bbox": line.bbox.as_list(2),
                        "matched_number": found_label,
                        "match_method": "explicit_caption_number",
                        "content_overlap": round(
                            _content_overlap(_caption_body(caption_text), line.text), 4
                        ),
                    }
                )
    return references


def _owns_reference(
    table: LogicalTable,
    reference: dict[str, Any],
    peers: Sequence[LogicalTable],
    pages: Sequence[PageResult],
) -> bool:
    reference_page = reference["page_id"]
    for peer in peers:
        if reference_page in peer.page_ids:
            return peer.id == table.id
    sequences = {page.spec.page_id: page.spec.sequence for page in pages}
    reference_sequence = sequences.get(reference_page, 10**9)
    distances = {
        peer.id: min(
            (
                abs(sequences.get(page_id, 10**9) - reference_sequence)
                for page_id in peer.page_ids
            ),
            default=10**9,
        )
        for peer in peers
    }
    return min(distances, key=distances.get) == table.id


def _caption_region_geometry(
    caption: CaptionCandidate | None,
    region: Region,
) -> tuple[float, str, float]:
    if caption is None:
        return 0.0, "region_metadata", 0.0
    caption_box, region_box = caption.bbox, region.bbox
    if caption_box.y1 <= region_box.y0:
        gap = max(0.0, region_box.y0 - caption_box.y1)
        direction = "caption_above_region"
    elif caption_box.y0 >= region_box.y1:
        gap = max(0.0, caption_box.y0 - region_box.y1)
        direction = "caption_below_region"
    else:
        gap = 0.0
        direction = "overlapping"
    x_overlap = interval_overlap_ratio(
        caption_box.x0, caption_box.x1, region_box.x0, region_box.x1
    )
    return gap, direction, x_overlap


def _caption_body(text: str) -> str:
    text = FIGURE_RE.sub(" ", text)
    text = TABLE_RE.sub(" ", text)
    text = FIGURE_CN_RE.sub(" ", text)
    text = TABLE_CN_RE.sub(" ", text)
    return text.strip()


def _content_overlap(caption_text: str, reference_text: str) -> float:
    stopwords = {
        "the", "a", "an", "of", "and", "in", "on", "for", "to", "with", "as", "is",
        "are", "shows", "show", "shown", "figure", "table", "fig", "we", "our",
    }
    left = {token for token in normalize_text(caption_text).split() if token not in stopwords}
    right = {token for token in normalize_text(reference_text).split() if token not in stopwords}
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _id_safe(value: str) -> str:
    return "".join(character if character.isalnum() or character in "._-" else "_" for character in value)

