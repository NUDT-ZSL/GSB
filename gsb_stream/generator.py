"""Deterministic, fixed-seed generator for book-repair document streams."""

from __future__ import annotations

import html
import random
from dataclasses import dataclass, field

from .kernel import DOCUMENT_SEPARATOR
from .reference import ReferenceDocument, ReferenceEvent, parse_document_reference


DEFAULT_SEED = 0x5EED_2026


def _text(value: str) -> str:
    return html.escape(value, quote=False)


def _attr(value: str) -> str:
    return html.escape(value, quote=True)


def _cdata(value: str) -> str:
    return value.replace("]]>", "]]&gt;")


@dataclass(frozen=True)
class GeneratedDocument:
    slot: int
    doc_id: str
    data: bytes
    start_byte: int
    end_byte: int
    separator_byte: int
    intentionally_invalid: bool
    invalid_kind: str
    reference: ReferenceDocument

    @property
    def expected_events(self) -> list[ReferenceEvent]:
        return self.reference.events

    def to_dict(self, include_node: bool = True) -> dict[str, object]:
        reference = self.reference.to_dict()
        if not include_node:
            reference["events"] = [
                {
                    "index": event.index,
                    "page_id": event.page_id,
                    "closed_at": event.closed_at,
                }
                for event in self.reference.events
            ]
        return {
            "slot": self.slot,
            "doc_id": self.doc_id,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
            "separator_byte": self.separator_byte,
            "intentionally_invalid": self.intentionally_invalid,
            "invalid_kind": self.invalid_kind,
            "reference": reference,
        }


@dataclass
class GeneratedCorpus:
    seed: int
    error_ratio: float
    order_seed: int | None
    order: list[int]
    data: bytes
    documents: list[GeneratedDocument] = field(default_factory=list)

    @property
    def separator(self) -> bytes:
        return DOCUMENT_SEPARATOR

    def expected_events(self) -> list[ReferenceEvent]:
        return [event for document in self.documents for event in document.expected_events]

    def reference_documents(self) -> list[ReferenceDocument]:
        return [document.reference for document in self.documents]

    def document_by_slot(self, slot: int) -> GeneratedDocument:
        for document in self.documents:
            if document.slot == slot:
                return document
        raise KeyError(slot)

    def to_truth_dict(self, include_node: bool = True) -> dict[str, object]:
        return {
            "seed": self.seed,
            "error_ratio": self.error_ratio,
            "order_seed": self.order_seed,
            "order": list(self.order),
            "separator": DOCUMENT_SEPARATOR.hex(),
            "stream_bytes": len(self.data),
            "document_count": len(self.documents),
            "expected_event_count": len(self.expected_events()),
            "documents": [
                document.to_dict(include_node=include_node)
                for document in self.documents
            ],
            "expected_events": [
                {
                    "doc_id": document.doc_id,
                    "doc_ordinal": ordinal,
                    **event.semantic_dict(include_position=True),
                }
                for ordinal, document in enumerate(self.documents)
                for event in document.expected_events
            ],
        }


def _page_xml(
    rng: random.Random,
    doc_id: str,
    page_number: int,
    *,
    target_bytes: int | None = None,
) -> bytes:
    folio = f"{page_number + 1:04d}"
    page_id = f"{doc_id}-P{folio}"
    width = rng.randint(1200, 2400) / 10
    height = rng.randint(1700, 3600) / 10
    thickness = rng.randint(1, 18) / 10
    region_count = rng.randint(1, 3)
    damage_xml: list[str] = []
    kinds = ("虫蛀", "水渍", "折痕", "酸化", "粘连")
    for region_index in range(region_count):
        kind = kinds[(page_number + region_index) % len(kinds)]
        wrong = _text(
            f"第{page_number + 1}页{kind}，边缘含 <、>、& 与引号\"，需补纸"
        )
        damage_xml.append(
            f'<damage code="{_attr(f"{page_id}-D{region_index + 1}")}" '
            f'kind="{_attr(kind)}">'
            '<polygon units="mm">'
            f'<point x="{rng.randint(0, 20)}.{rng.randint(0, 9)}" y="{rng.randint(0, 30)}.{rng.randint(0, 9)}"/>'
            f'<point x="{rng.randint(20, 40)}.{rng.randint(0, 9)}" y="{rng.randint(30, 60)}.{rng.randint(0, 9)}"/>'
            "</polygon>"
            '<severity><scale value="'
            f'{rng.choice(("minor", "moderate", "major"))}"/></severity>'
            f"<note><![CDATA[{_cdata(wrong)}]]></note>"
            "</damage>"
        )

    deep_depth = 6 + (page_number % 4)
    nested = "深层校勘记录：卷页坐标与修复批注"
    for level in range(deep_depth, 0, -1):
        nested = (
            f'<layer level="{level}" label="{_attr(f"第{level}层")}">'
            f"<text>{_text(nested)}</text>"
            "</layer>"
        )

    repair_note = (
        f"修复备注：{_text('托裱后阴干，避免暴晒；纸张酸碱度 7.2；编号 <{folio}>。')}"
        "多字节校验：漢字、繁體、📜、𠀀。"
    )
    escaped_attribute = (
        f'<escaped note="{_attr("A &amp; B < C > D; 引号 &quot;修复&quot;")}" '
        'path="archive://卷宗/第001册"/>'
    )

    page = (
        f'<page id="{_attr(page_id)}" folio="{folio}" side="'
        f'{rng.choice(("recto", "verso"))}">'
        f'<dimensions unit="mm" width="{width}" height="{height}" '
        f'thickness="{thickness}"/>'
        f'<damage-regions count="{region_count}">'
        + "".join(damage_xml)
        + "</damage-regions>"
        f"<repair-note><text>{repair_note}</text>{escaped_attribute}</repair-note>"
        f"<context>{nested}</context>"
        f"<remarks><![CDATA[{_cdata('校勘：字迹漫漶，依原本摹补；& 与 < 保留原样。')}]]>"
        "</remarks>"
        "</page>"
    )
    if target_bytes is not None and len(page.encode("utf-8")) > target_bytes:
        raise ValueError("target_bytes is too small for one full page")
    return page.encode("utf-8")


def _document_xml(
    seed: int,
    slot: int,
    page_count: int,
    invalid_mode: str | None,
    target_bytes: int | None = None,
) -> tuple[bytes, str]:
    rng = random.Random((seed << 16) ^ (slot * 0x9E3779B1))
    doc_id = f"REP-{seed & 0xFFFFFFFF:08X}-{slot:04d}"
    header = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<repair-document id="{doc_id}" slot="{slot}" '
        f'seed="{seed}" instrument="装帧记录工具">'
        f"<meta><title>{_text('古籍装帧与修复记录')}</title>"
        f"<project>{_text('古籍修复组·补纸托裱台账')}</project></meta>"
        "<pages>"
    ).encode("utf-8")
    footer = b"</pages></repair-document>"

    pages = bytearray()
    page_number = 0
    if target_bytes is not None:
        while len(header) + len(pages) + len(footer) + 8192 < target_bytes:
            page = _page_xml(rng, doc_id, page_number)
            pages.extend(page)
            page_number += 1
        remaining = target_bytes - len(header) - len(pages) - len(footer)
        if remaining < 0:
            raise ValueError("target size calculation failed")
        pages.extend(b" " * remaining)
    else:
        for page_number in range(page_count):
            pages.extend(_page_xml(rng, doc_id, page_number))

    body = header + bytes(pages) + footer
    invalid_kind = ""
    if invalid_mode is not None:
        body, invalid_kind = _inject_error(body, invalid_mode, page_count)
    return body, invalid_kind


def _inject_error(body: bytes, mode: str, page_count: int) -> tuple[bytes, str]:
    if mode == "page-close":
        page_index = 0 if page_count <= 1 else (page_count // 2)
        target = b"</page>"
        positions: list[int] = []
        start = 0
        while True:
            found = body.find(target, start)
            if found < 0:
                break
            positions.append(found)
            start = found + len(target)
        if not positions:
            return _inject_error(body, "root-close", page_count)
        position = positions[min(page_index, len(positions) - 1)]
        corrupted = body[:position] + b"</pge>" + body[position + len(target) :]
        return corrupted, "page-close"

    if mode == "root-close":
        target = b"</repair-document>"
        position = body.rfind(target)
        if position < 0:
            return body + b"</broken>", "root-close"
        corrupted = body[:position] + b"</repair-doc>" + body[position + len(target) :]
        return corrupted, "root-close"

    if mode == "attribute":
        target = b' side="'
        position = body.find(target)
        if position < 0:
            return _inject_error(body, "page-close", page_count)
        corrupted = body[:position] + b' side="&' + body[position + len(target) :]
        return corrupted, "attribute"

    raise ValueError(f"unknown invalid mode: {mode}")


def generate_corpus(
    seed: int = DEFAULT_SEED,
    document_count: int = 8,
    error_ratio: float = 0.1,
    order_seed: int | None = None,
    target_document_bytes: int | None = None,
) -> GeneratedCorpus:
    """Generate a deterministic stream and its whole-document truth.

    ``order_seed`` shuffles document slots without changing their IDs or
    contents.  Error selection follows slots, so a document's expected content
    is independent of stream position.
    """

    if document_count < 1:
        raise ValueError("document_count must be positive")
    if not 0.0 <= error_ratio <= 1.0:
        raise ValueError("error_ratio must be between 0 and 1")
    if target_document_bytes is not None and document_count != 1:
        raise ValueError("target_document_bytes is supported for a single document")

    selection_rng = random.Random((seed << 8) ^ 0xA51E)
    invalid_count = int(round(document_count * error_ratio))
    if error_ratio > 0 and document_count > 0 and invalid_count == 0:
        invalid_count = 1
    invalid_slots = set(selection_rng.sample(range(document_count), invalid_count))

    order = list(range(document_count))
    if order_seed is not None:
        random.Random(order_seed).shuffle(order)

    documents: list[GeneratedDocument] = []
    stream = bytearray()
    for slot in order:
        rng = random.Random((seed << 16) ^ (slot * 0x85EBCA6B))
        page_count = 1 if target_document_bytes is not None else rng.randint(2, 7)
        invalid = slot in invalid_slots
        invalid_mode = None
        if invalid:
            invalid_mode = ("page-close", "root-close", "attribute")[slot % 3]
        data, invalid_kind = _document_xml(
            seed,
            slot,
            page_count,
            invalid_mode,
            target_bytes=target_document_bytes,
        )
        start_byte = len(stream)
        stream.extend(data)
        separator_byte = len(stream)
        stream.extend(DOCUMENT_SEPARATOR)
        reference = parse_document_reference(
            data,
            start_byte=start_byte,
            fallback_doc_id=f"REP-{seed & 0xFFFFFFFF:08X}-{slot:04d}",
        )
        documents.append(
            GeneratedDocument(
                slot=slot,
                doc_id=reference.doc_id,
                data=data,
                start_byte=start_byte,
                end_byte=reference.end_byte,
                separator_byte=separator_byte,
                intentionally_invalid=invalid,
                invalid_kind=invalid_kind,
                reference=reference,
            )
        )

    return GeneratedCorpus(
        seed=seed,
        error_ratio=error_ratio,
        order_seed=order_seed,
        order=order,
        data=bytes(stream),
        documents=documents,
    )


def generate_stream(
    seed: int = DEFAULT_SEED,
    document_count: int = 8,
    error_ratio: float = 0.1,
    order_seed: int | None = None,
) -> bytes:
    return generate_corpus(
        seed=seed,
        document_count=document_count,
        error_ratio=error_ratio,
        order_seed=order_seed,
    ).data


def generate_large_document(
    seed: int = DEFAULT_SEED, target_bytes: int = 8 * 1024 * 1024
) -> GeneratedCorpus:
    return generate_corpus(
        seed=seed,
        document_count=1,
        error_ratio=0.0,
        target_document_bytes=target_bytes,
    )
