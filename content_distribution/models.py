from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .util import (
    as_int,
    as_list,
    as_text_list,
    digest,
    first_present,
    stable_unique,
)

STATE_LABELS = {
    "pending": "待分发",
    "requested": "已请求",
    "accepted": "已受理",
    "published": "已发布",
    "rejected": "已拒绝",
    "timed_out": "已超时",
    "withdrawn": "已撤回",
}

RESPONSE_KINDS = {
    "accept": "accepted",
    "accepted": "accepted",
    "ack": "accepted",
    "acknowledged": "accepted",
    "受理": "accepted",
    "publish": "published",
    "published": "published",
    "release": "published",
    "发布": "published",
    "reject": "rejected",
    "rejected": "rejected",
    "refused": "rejected",
    "拒绝": "rejected",
    "timeout": "timed_out",
    "timed_out": "timed_out",
    "timedout": "timed_out",
    "超时": "timed_out",
}

ADJUSTMENT_KINDS = {
    "add": "add_channels",
    "add_channel": "add_channels",
    "add_channels": "add_channels",
    "新增渠道": "add_channels",
    "remove": "remove_channels",
    "remove_channel": "remove_channels",
    "remove_channels": "remove_channels",
    "移除渠道": "remove_channels",
    "withdraw": "withdraw_channels",
    "withdrawn": "withdraw_channels",
    "withdraw_channels": "withdraw_channels",
    "撤回渠道": "withdraw_channels",
    "set": "set_targets",
    "set_targets": "set_targets",
    "replace_targets": "set_targets",
    "调整渠道范围": "set_targets",
}


class InputError(ValueError):
    pass


@dataclass
class Channel:
    channel_id: str
    name: str
    formats: list[str]
    regions: list[str]
    currencies: list[str]
    max_retries: int = 0
    retry_delay_ticks: int = 1
    timeout_ticks: int = 3
    alternate_channels: list[str] = field(default_factory=list)
    min_price_minor: int = 0
    max_price_minor: int = 2_147_483_647
    min_publish_at: int = 0
    max_publish_at: int = 2_147_483_647
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "name": self.name,
            "formats": self.formats,
            "regions": self.regions,
            "currencies": self.currencies,
            "max_retries": self.max_retries,
            "retry_delay_ticks": self.retry_delay_ticks,
            "timeout_ticks": self.timeout_ticks,
            "alternate_channels": self.alternate_channels,
            "price_range_minor": [self.min_price_minor, self.max_price_minor],
            "publish_window": [self.min_publish_at, self.max_publish_at],
            "source": self.source,
        }


@dataclass
class Chapter:
    publication_id: str
    chapter_no: int
    content_format: str
    price_minor: int
    currency: str
    publish_at: int
    regions: list[str]
    target_channels: list[str]
    depends_on_chapters: list[int] = field(default_factory=list)
    title: str = ""

    @property
    def pair_base(self) -> str:
        return f"{self.publication_id}#C{self.chapter_no:03d}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "publication_id": self.publication_id,
            "chapter_no": self.chapter_no,
            "title": self.title,
            "content_format": self.content_format,
            "price_minor": self.price_minor,
            "currency": self.currency,
            "publish_at": self.publish_at,
            "regions": self.regions,
            "initial_target_channels": self.target_channels,
            "depends_on_chapters": self.depends_on_chapters,
        }


@dataclass
class Publication:
    publication_id: str
    title: str
    content_type: str
    chapters: list[Chapter]
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "publication_id": self.publication_id,
            "title": self.title,
            "content_type": self.content_type,
            "chapters": [chapter.to_dict() for chapter in self.chapters],
            "source": self.source,
        }


@dataclass
class Task:
    task_id: str
    at: int
    publication_id: str
    chapter_no: int
    channel_id: str
    request_id: str
    source: str = ""

    @property
    def pair_key(self) -> str:
        return pair_key(self.publication_id, self.chapter_no, self.channel_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "at": self.at,
            "publication_id": self.publication_id,
            "chapter_no": self.chapter_no,
            "channel_id": self.channel_id,
            "request_id": self.request_id,
            "pair_key": self.pair_key,
            "source": self.source,
        }


@dataclass
class Response:
    event_id: str
    at: int
    request_id: str
    publication_id: str
    chapter_no: int
    channel_id: str
    kind: str
    receipt_id: str
    reason: str = ""
    source: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def pair_key(self) -> str:
        return pair_key(self.publication_id, self.chapter_no, self.channel_id)

    @property
    def idempotency_key(self) -> str:
        return f"{self.request_id}|{self.kind}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "at": self.at,
            "request_id": self.request_id,
            "receipt_id": self.receipt_id,
            "publication_id": self.publication_id,
            "chapter_no": self.chapter_no,
            "channel_id": self.channel_id,
            "pair_key": self.pair_key,
            "kind": self.kind,
            "reason": self.reason,
            "idempotency_key": self.idempotency_key,
            "source": self.source,
        }


@dataclass
class Adjustment:
    adjustment_id: str
    at: int
    kind: str
    publication_id: str
    chapter_nos: list[int]
    channels: list[str]
    target_channels: list[str]
    reason: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "adjustment_id": self.adjustment_id,
            "at": self.at,
            "kind": self.kind,
            "publication_id": self.publication_id,
            "chapter_nos": self.chapter_nos,
            "channels": self.channels,
            "target_channels": self.target_channels,
            "reason": self.reason,
            "source": self.source,
        }


@dataclass
class Dataset:
    channels: dict[str, Channel]
    publications: dict[str, Publication]
    tasks: list[Task]
    responses: list[Response]
    adjustments: list[Adjustment]
    normalization_differences: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    input_digest: str = ""
    seed: int | None = None

    def chapters(self) -> Iterable[Chapter]:
        for publication in self.publications.values():
            yield from publication.chapters

    def chapter(self, publication_id: str, chapter_no: int) -> Chapter | None:
        publication = self.publications.get(publication_id)
        if publication is None:
            return None
        for chapter in publication.chapters:
            if chapter.chapter_no == chapter_no:
                return chapter
        return None

    def channel(self, channel_id: str) -> Channel | None:
        return self.channels.get(channel_id)

    def normalized_manifest(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "channels": [self.channels[key].to_dict() for key in sorted(self.channels)],
            "publications": [
                self.publications[key].to_dict() for key in sorted(self.publications)
            ],
            "tasks": [task.to_dict() for task in self.tasks],
            "responses": [response.to_dict() for response in self.responses],
            "adjustments": [item.to_dict() for item in self.adjustments],
            "normalization_differences": self.normalization_differences,
            "errors": self.errors,
        }


def pair_key(publication_id: str, chapter_no: int, channel_id: str) -> str:
    return f"{publication_id}#C{chapter_no:03d}@{channel_id}"


def _read_json_or_jsonl(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".jsonl", ".ndjson"}:
        rows = []
        for line_no, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise InputError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
        return rows
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: invalid JSON: {exc}") from exc


def _records(value: Any, *keys: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in keys:
            if key in value:
                nested = value[key]
                if isinstance(nested, dict):
                    return [
                        {"id": item_id, **item}
                        for item_id, item in sorted(nested.items())
                        if isinstance(item, dict)
                    ]
                return [item for item in as_list(nested) if isinstance(item, dict)]
        if "items" in value:
            return [item for item in as_list(value["items"]) if isinstance(item, dict)]
    return []


def _find_file(directory: Path, names: Iterable[str]) -> Path | None:
    lower = {path.name.lower(): path for path in directory.iterdir() if path.is_file()}
    for name in names:
        if name.lower() in lower:
            return lower[name.lower()]
    return None


@dataclass
class _ReadContext:
    normalization: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    seed: int | None = None

    def pick(
        self,
        mapping: dict[str, Any],
        canonical: str,
        aliases: Iterable[str],
        *,
        source: str,
        object_id: str,
        default: Any = None,
    ) -> Any:
        names = [canonical, *aliases]
        found, value = first_present(mapping, names)
        if found is None:
            return default
        if found != canonical:
            self.normalization.append(
                {
                    "source_file": source,
                    "object_id": object_id,
                    "source_field": found,
                    "canonical_field": canonical,
                    "value": value,
                    "action": "renamed",
                }
            )
        return value

    def error(self, code: str, message: str, **details: Any) -> None:
        self.errors.append({"code": code, "message": message, **details})


def _load_input_parts(input_path: Path) -> tuple[Any | None, list[tuple[str, str, Any]]]:
    if input_path.is_file():
        return _read_json_or_jsonl(input_path), []
    if not input_path.exists():
        raise InputError(f"input path does not exist: {input_path}")
    if not input_path.is_dir():
        raise InputError(f"input path is not a file or directory: {input_path}")

    dataset_file = _find_file(input_path, ["dataset.json", "distribution_dataset.json"])
    if dataset_file is not None:
        return _read_json_or_jsonl(dataset_file), []

    pairs = [
        (
            "channels",
            "channels.json",
            ["channels.json", "channel_catalog.json", "渠道.json"],
        ),
        (
            "publications",
            "publications.json",
            ["publications.json", "catalog.json", "出版物.json"],
        ),
        (
            "tasks",
            "tasks.json",
            ["tasks.json", "distribution_tasks.json", "dispatch_tasks.json", "分发任务.json"],
        ),
        (
            "responses",
            "responses.json",
            ["responses.json", "channel_responses.json", "events.json", "渠道响应.json"],
        ),
        (
            "adjustments",
            "adjustments.json",
            ["adjustments.json", "editor_adjustments.json", "operations.json", "编辑调整.json"],
        ),
    ]
    found: list[tuple[str, str, Any]] = []
    for part, label, names in pairs:
        path = _find_file(input_path, names)
        if path is not None:
            found.append((part, path.name, _read_json_or_jsonl(path)))
        else:
            found.append((part, label, None))
    return None, found


def _source_metadata(parts: list[tuple[str, str, Any]]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for _, _, value in parts:
        if isinstance(value, dict):
            for key in ("seed", "schema_version", "generated_by"):
                if key in value:
                    metadata[key] = value[key]
    return metadata


def load_dataset(input_path: str | Path) -> Dataset:
    path = Path(input_path)
    document, parts = _load_input_parts(path)
    ctx = _ReadContext()

    if document is not None:
        if not isinstance(document, dict):
            raise InputError("dataset JSON must be an object")
        source_name = path.name
        parts = [
            ("channels", source_name, document.get("channels")),
            ("publications", source_name, document.get("publications")),
            (
                "tasks",
                source_name,
                document.get("tasks", document.get("distribution_tasks")),
            ),
            (
                "responses",
                source_name,
                document.get("responses", document.get("channel_responses")),
            ),
            (
                "adjustments",
                source_name,
                document.get("adjustments", document.get("editor_adjustments")),
            ),
        ]
        ctx.seed = document.get("seed")
    else:
        metadata = _source_metadata(parts)
        ctx.seed = metadata.get("seed")

    payload_by_part: dict[str, tuple[str, Any]] = {}
    for part, source, value in parts:
        payload_by_part[part] = (source, value)
        if value is not None and source not in ctx.source_files:
            ctx.source_files.append(source)

    channel_records = _records(
        payload_by_part.get("channels", ("", None))[1], "channels", "items"
    )
    channels: dict[str, Channel] = {}
    for index, record in enumerate(channel_records):
        source = payload_by_part["channels"][0]
        fallback_id = str(record.get("id", f"CHANNEL_{index + 1}"))
        channel_id = str(
            ctx.pick(
                record,
                "channel_id",
                ["id", "channel", "identifier", "渠道标识", "渠道编号"],
                source=source,
                object_id=fallback_id,
                default=fallback_id,
            )
        ).strip()
        if not channel_id:
            ctx.error("EMPTY_CHANNEL_ID", "channel_id must not be empty", index=index)
            continue
        if channel_id in channels:
            ctx.error(
                "DUPLICATE_CHANNEL",
                f"duplicate channel_id {channel_id}",
                channel_id=channel_id,
            )
            continue
        capabilities = record.get("capabilities")
        if not isinstance(capabilities, dict):
            capabilities = {}
        formats = [
            value.upper()
            for value in as_text_list(
            ctx.pick(
                record,
                "formats",
                ["supported_formats", "content_formats", "格式"],
                source=source,
                object_id=channel_id,
                default=capabilities.get("formats"),
            )
            )
        ]
        regions = [
            value.upper()
            for value in as_text_list(
            ctx.pick(
                record,
                "regions",
                ["territories", "supported_regions", "地域范围", "地区"],
                source=source,
                object_id=channel_id,
                default=capabilities.get("regions"),
            )
            )
        ]
        currencies = [
            value.upper()
            for value in as_text_list(
            ctx.pick(
                record,
                "currencies",
                ["supported_currencies", "currency", "币种", "货币"],
                source=source,
                object_id=channel_id,
                default=capabilities.get("currencies"),
            )
            )
        ]
        if not formats:
            ctx.error(
                "EMPTY_CHANNEL_CAPABILITY",
                "channel must declare at least one format",
                channel_id=channel_id,
            )
        channel = Channel(
            channel_id=channel_id,
            name=str(
                ctx.pick(
                    record,
                    "name",
                    ["display_name", "title", "名称"],
                    source=source,
                    object_id=channel_id,
                    default=channel_id,
                )
            ),
            formats=formats,
            regions=regions,
            currencies=currencies,
            max_retries=max(
                0,
                as_int(
                    ctx.pick(
                        record,
                        "max_retries",
                        ["retry_limit", "retries", "最大重试次数"],
                        source=source,
                        object_id=channel_id,
                        default=capabilities.get("max_retries", 0),
                    ),
                    0,
                ),
            ),
            retry_delay_ticks=max(
                0,
                as_int(
                    ctx.pick(
                        record,
                        "retry_delay_ticks",
                        ["retry_delay", "retry_after_ticks", "重试间隔"],
                        source=source,
                        object_id=channel_id,
                        default=capabilities.get("retry_delay_ticks", 1),
                    ),
                    1,
                ),
            ),
            timeout_ticks=max(
                1,
                as_int(
                    ctx.pick(
                        record,
                        "timeout_ticks",
                        ["timeout", "response_timeout_ticks", "超时时刻"],
                        source=source,
                        object_id=channel_id,
                        default=capabilities.get("timeout_ticks", 3),
                    ),
                    3,
                ),
            ),
            alternate_channels=as_text_list(
                ctx.pick(
                    record,
                    "alternate_channels",
                    ["fallback_channels", "alternates", "替代渠道"],
                    source=source,
                    object_id=channel_id,
                    default=capabilities.get("alternate_channels"),
                )
            ),
            min_price_minor=as_int(
                ctx.pick(
                    record,
                    "min_price_minor",
                    ["min_price", "price_minor_min"],
                    source=source,
                    object_id=channel_id,
                    default=capabilities.get("min_price_minor", 0),
                ),
                0,
            ),
            max_price_minor=as_int(
                ctx.pick(
                    record,
                    "max_price_minor",
                    ["max_price", "price_minor_max"],
                    source=source,
                    object_id=channel_id,
                    default=capabilities.get("max_price_minor", 2_147_483_647),
                ),
                2_147_483_647,
            ),
            min_publish_at=as_int(
                ctx.pick(
                    record,
                    "min_publish_at",
                    ["earliest_publish_at", "publish_window_start"],
                    source=source,
                    object_id=channel_id,
                    default=capabilities.get("min_publish_at", 0),
                ),
                0,
            ),
            max_publish_at=as_int(
                ctx.pick(
                    record,
                    "max_publish_at",
                    ["latest_publish_at", "publish_window_end"],
                    source=source,
                    object_id=channel_id,
                    default=capabilities.get("max_publish_at", 2_147_483_647),
                ),
                2_147_483_647,
            ),
            source=source,
        )
        channels[channel_id] = channel
        if channel.min_price_minor > channel.max_price_minor:
            ctx.error(
                "INVALID_PRICE_RANGE",
                "min_price_minor must not exceed max_price_minor",
                channel_id=channel_id,
                min_price_minor=channel.min_price_minor,
                max_price_minor=channel.max_price_minor,
            )
        if channel.min_publish_at > channel.max_publish_at:
            ctx.error(
                "INVALID_PUBLISH_WINDOW",
                "min_publish_at must not exceed max_publish_at",
                channel_id=channel_id,
                min_publish_at=channel.min_publish_at,
                max_publish_at=channel.max_publish_at,
            )

    publication_records = _records(
        payload_by_part.get("publications", ("", None))[1],
        "publications",
        "catalog",
        "items",
    )
    publications: dict[str, Publication] = {}
    for index, record in enumerate(publication_records):
        source = payload_by_part["publications"][0]
        fallback_id = str(record.get("id", f"PUBLICATION_{index + 1}"))
        publication_id = str(
            ctx.pick(
                record,
                "publication_id",
                ["pub_id", "book_id", "id", "出版物标识", "出版物编号"],
                source=source,
                object_id=fallback_id,
                default=fallback_id,
            )
        ).strip()
        if not publication_id:
            ctx.error("EMPTY_PUBLICATION_ID", "publication_id must not be empty", index=index)
            continue
        if publication_id in publications:
            ctx.error(
                "DUPLICATE_PUBLICATION",
                f"duplicate publication_id {publication_id}",
                publication_id=publication_id,
            )
            continue
        publication_targets = as_text_list(
            ctx.pick(
                record,
                "target_channels",
                ["channels", "targets", "目标渠道"],
                source=source,
                object_id=publication_id,
                default=[],
            )
        )
        chapter_records = _records(
            ctx.pick(
                record,
                "chapters",
                ["chapter_list", "sections", "章节"],
                source=source,
                object_id=publication_id,
                default=[],
            ),
            "chapters",
            "items",
        )
        chapters: list[Chapter] = []
        seen_chapters: set[int] = set()
        for chapter_index, chapter_record in enumerate(chapter_records):
            chapter_no = as_int(
                ctx.pick(
                    chapter_record,
                    "chapter_no",
                    ["chapter_index", "seq", "chapter_seq", "章节序号", "章节"],
                    source=source,
                    object_id=f"{publication_id}/chapter[{chapter_index}]",
                    default=chapter_index + 1,
                ),
                chapter_index + 1,
            )
            if chapter_no in seen_chapters:
                ctx.error(
                    "DUPLICATE_CHAPTER",
                    f"duplicate chapter {chapter_no}",
                    publication_id=publication_id,
                    chapter_no=chapter_no,
                )
                continue
            seen_chapters.add(chapter_no)
            price_raw = ctx.pick(
                chapter_record,
                "price",
                ["price_minor", "price_cents", "定价", "价格"],
                source=source,
                object_id=f"{publication_id}#C{chapter_no:03d}",
                default=0,
            )
            if isinstance(price_raw, dict):
                price_minor = as_int(
                    price_raw.get("amount_minor", price_raw.get("amount", price_raw.get("cents", 0))),
                    0,
                )
                currency = str(price_raw.get("currency", chapter_record.get("currency", "CNY")))
                ctx.normalization.append(
                    {
                        "source_file": source,
                        "object_id": f"{publication_id}#C{chapter_no:03d}",
                        "source_field": "price.amount/currency",
                        "canonical_field": "price_minor/currency",
                        "value": price_raw,
                        "action": "flattened",
                    }
                )
            else:
                price_minor = as_int(price_raw, 0)
                currency = str(
                    ctx.pick(
                        chapter_record,
                        "currency",
                        ["price_currency", "币种"],
                        source=source,
                        object_id=f"{publication_id}#C{chapter_no:03d}",
                        default="CNY",
                    )
                )
            targets = as_text_list(
                ctx.pick(
                    chapter_record,
                    "target_channels",
                    ["channels", "targets", "目标渠道"],
                    source=source,
                    object_id=f"{publication_id}#C{chapter_no:03d}",
                    default=publication_targets,
                )
            )
            chapter = Chapter(
                publication_id=publication_id,
                chapter_no=chapter_no,
                title=str(chapter_record.get("title", chapter_record.get("name", ""))),
                content_format=str(
                    ctx.pick(
                        chapter_record,
                        "content_format",
                        ["format", "file_format", "内容格式", "格式"],
                        source=source,
                        object_id=f"{publication_id}#C{chapter_no:03d}",
                        default="EPUB",
                    )
                ).upper(),
                price_minor=price_minor,
                currency=currency.upper(),
                publish_at=as_int(
                    ctx.pick(
                        chapter_record,
                        "publish_at",
                        ["release_at", "publish_time", "发布时间"],
                        source=source,
                        object_id=f"{publication_id}#C{chapter_no:03d}",
                        default=0,
                    ),
                    0,
                ),
                regions=[
                    value.upper()
                    for value in as_text_list(
                        ctx.pick(
                            chapter_record,
                            "regions",
                            ["territories", "region", "地域范围", "地区"],
                            source=source,
                            object_id=f"{publication_id}#C{chapter_no:03d}",
                            default=["CN"],
                        )
                    )
                ],
                target_channels=targets,
                depends_on_chapters=[
                    as_int(item, -1)
                    for item in as_list(
                        chapter_record.get(
                            "depends_on_chapters",
                            chapter_record.get("depends_on", []),
                        )
                    )
                    if str(item).strip()
                ],
            )
            for channel_id in chapter.target_channels:
                if channel_id not in channels:
                    ctx.error(
                        "UNKNOWN_TARGET_CHANNEL",
                        f"unknown target channel {channel_id}",
                        publication_id=publication_id,
                        chapter_no=chapter_no,
                        channel_id=channel_id,
                    )
            chapters.append(chapter)
        chapters.sort(key=lambda item: item.chapter_no)
        publications[publication_id] = Publication(
            publication_id=publication_id,
            title=str(
                ctx.pick(
                    record,
                    "title",
                    ["name", "书名", "标题"],
                    source=source,
                    object_id=publication_id,
                    default=publication_id,
                )
            ),
            content_type=str(
                ctx.pick(
                    record,
                    "content_type",
                    ["type", "format_type", "内容类型"],
                    source=source,
                    object_id=publication_id,
                    default="ebook",
                )
            ),
            chapters=chapters,
            source=source,
        )

    tasks: list[Task] = []
    task_records = _records(
        payload_by_part.get("tasks", ("", None))[1],
        "tasks",
        "distribution_tasks",
        "items",
    )
    seen_task_ids: set[str] = set()
    task_sequence = 0
    for index, record in enumerate(task_records):
        source = payload_by_part["tasks"][0]
        publication_id = str(
            ctx.pick(
                record,
                "publication_id",
                ["pub_id", "book_id", "publication", "出版物标识"],
                source=source,
                object_id=f"task[{index}]",
                default="",
            )
        ).strip()
        chapter_no = as_int(
            ctx.pick(
                record,
                "chapter_no",
                ["chapter_index", "seq", "chapter_seq", "章节序号"],
                source=source,
                object_id=f"task[{index}]",
                default=-1,
            ),
            -1,
        )
        channel_values = as_text_list(
            ctx.pick(
                record,
                "channel_id",
                ["channel", "channel_ids", "channels", "渠道标识"],
                source=source,
                object_id=f"task[{index}]",
                default=[],
            )
        )
        at = as_int(
            ctx.pick(
                record,
                "at",
                ["logical_time", "time", "tick", "逻辑时刻"],
                source=source,
                object_id=f"task[{index}]",
                default=0,
            ),
            0,
        )
        for channel_id in channel_values:
            task_sequence += 1
            task_id = str(
                ctx.pick(
                    record,
                    "task_id",
                    ["event_id", "id", "任务标识"],
                    source=source,
                    object_id=f"task[{index}]",
                    default=f"TASK-{task_sequence:04d}",
                )
            )
            if task_id in seen_task_ids:
                task_id = f"{task_id}-{task_sequence:02d}"
            seen_task_ids.add(task_id)
            request_id = str(
                ctx.pick(
                    record,
                    "request_id",
                    ["request", "请求标识"],
                    source=source,
                    object_id=task_id,
                    default="",
                )
            )
            if not request_id:
                request_id = (
                    f"REQ-{publication_id}-C{chapter_no:03d}-{channel_id}-A0"
                )
            task = Task(
                task_id=task_id,
                at=at,
                publication_id=publication_id,
                chapter_no=chapter_no,
                channel_id=channel_id,
                request_id=request_id,
                source=source,
            )
            if (
                publication_id not in publications
                or publication_id not in {p.publication_id for p in publications.values()}
            ):
                ctx.error(
                    "TASK_UNKNOWN_PUBLICATION",
                    f"task references unknown publication {publication_id}",
                    task_id=task_id,
                )
                continue
            if publications[publication_id].chapters and all(
                chapter.chapter_no != chapter_no
                for chapter in publications[publication_id].chapters
            ):
                ctx.error(
                    "TASK_UNKNOWN_CHAPTER",
                    f"task references unknown chapter {publication_id}#C{chapter_no}",
                    task_id=task_id,
                )
                continue
            if channel_id not in channels:
                ctx.error(
                    "TASK_UNKNOWN_CHANNEL",
                    f"task references unknown channel {channel_id}",
                    task_id=task_id,
                )
                continue
            tasks.append(task)

    responses: list[Response] = []
    response_records = _records(
        payload_by_part.get("responses", ("", None))[1],
        "responses",
        "events",
        "items",
    )
    for index, record in enumerate(response_records):
        source = payload_by_part["responses"][0]
        event_id = str(
            ctx.pick(
                record,
                "event_id",
                ["id", "receipt_id", "事件标识"],
                source=source,
                object_id=f"response[{index}]",
                default=f"EVT-{index + 1:05d}",
            )
        )
        raw_kind = str(
            ctx.pick(
                record,
                "kind",
                ["type", "status", "event_type", "receipt_type", "结果", "类型"],
                source=source,
                object_id=event_id,
                default="",
            )
        ).strip().lower()
        kind = RESPONSE_KINDS.get(raw_kind, raw_kind)
        if kind not in {"accepted", "published", "rejected", "timed_out"}:
            ctx.error(
                "INVALID_RESPONSE_KIND",
                f"unsupported channel response kind {raw_kind!r}",
                event_id=event_id,
            )
            continue
        publication_id = str(
            ctx.pick(
                record,
                "publication_id",
                ["pub_id", "book_id", "publication", "出版物标识"],
                source=source,
                object_id=event_id,
                default="",
            )
        ).strip()
        chapter_no = as_int(
            ctx.pick(
                record,
                "chapter_no",
                ["chapter_index", "seq", "chapter_seq", "章节序号"],
                source=source,
                object_id=event_id,
                default=-1,
            ),
            -1,
        )
        channel_id = str(
            ctx.pick(
                record,
                "channel_id",
                ["channel", "渠道标识"],
                source=source,
                object_id=event_id,
                default="",
            )
        ).strip()
        request_id = str(
            ctx.pick(
                record,
                "request_id",
                ["request", "请求标识"],
                source=source,
                object_id=event_id,
                default="",
            )
        ).strip()
        if not request_id:
            ctx.error(
                "MISSING_REQUEST_ID",
                "response requires request_id for idempotency",
                event_id=event_id,
            )
            continue
        response = Response(
            event_id=event_id,
            at=as_int(
                ctx.pick(
                    record,
                    "at",
                    ["logical_time", "time", "tick", "逻辑时刻"],
                    source=source,
                    object_id=event_id,
                    default=0,
                ),
                0,
            ),
            request_id=request_id,
            publication_id=publication_id,
            chapter_no=chapter_no,
            channel_id=channel_id,
            kind=kind,
            receipt_id=str(
                ctx.pick(
                    record,
                    "receipt_id",
                    ["receipt", "回执标识"],
                    source=source,
                    object_id=event_id,
                    default=event_id,
                )
            ),
            reason=str(
                ctx.pick(
                    record,
                    "reason",
                    ["reject_reason", "message", "原因"],
                    source=source,
                    object_id=event_id,
                    default="",
                )
            ),
            source=source,
            raw=record,
        )
        if response.publication_id not in publications:
            ctx.error(
                "RESPONSE_UNKNOWN_PUBLICATION",
                f"response references unknown publication {response.publication_id}",
                event_id=event_id,
            )
            continue
        if response.channel_id not in channels:
            ctx.error(
                "RESPONSE_UNKNOWN_CHANNEL",
                f"response references unknown channel {response.channel_id}",
                event_id=event_id,
            )
            continue
        if all(
            chapter.chapter_no != response.chapter_no
            for chapter in publications[response.publication_id].chapters
        ):
            ctx.error(
                "RESPONSE_UNKNOWN_CHAPTER",
                f"response references unknown chapter "
                f"{response.publication_id}#C{response.chapter_no}",
                event_id=event_id,
            )
            continue
        responses.append(response)

    adjustments: list[Adjustment] = []
    adjustment_records = _records(
        payload_by_part.get("adjustments", ("", None))[1],
        "adjustments",
        "editor_adjustments",
        "items",
    )
    for index, record in enumerate(adjustment_records):
        source = payload_by_part["adjustments"][0]
        adjustment_id = str(
            ctx.pick(
                record,
                "adjustment_id",
                ["id", "event_id", "调整标识"],
                source=source,
                object_id=f"adjustment[{index}]",
                default=f"ADJ-{index + 1:04d}",
            )
        )
        raw_kind = str(
            ctx.pick(
                record,
                "kind",
                ["type", "action", "调整类型"],
                source=source,
                object_id=adjustment_id,
                default="",
            )
        ).strip().lower()
        kind = ADJUSTMENT_KINDS.get(raw_kind, raw_kind)
        if kind not in {"add_channels", "remove_channels", "withdraw_channels", "set_targets"}:
            ctx.error(
                "INVALID_ADJUSTMENT_KIND",
                f"unsupported adjustment kind {raw_kind!r}",
                adjustment_id=adjustment_id,
            )
            continue
        publication_id = str(
            ctx.pick(
                record,
                "publication_id",
                ["pub_id", "book_id", "publication", "出版物标识"],
                source=source,
                object_id=adjustment_id,
                default="",
            )
        ).strip()
        chapter_values = as_list(
            ctx.pick(
                record,
                "chapter_nos",
                ["chapters", "chapter_indexes", "seqs", "章节序号"],
                source=source,
                object_id=adjustment_id,
                default=[],
            )
        )
        chapter_nos: list[int] = []
        for value in chapter_values:
            if isinstance(value, dict):
                value = value.get("chapter_no", value.get("seq", value.get("chapter_index", -1)))
            try:
                chapter_nos.append(as_int(value, -1))
            except (TypeError, ValueError):
                ctx.error(
                    "INVALID_ADJUSTMENT_CHAPTER",
                    f"invalid chapter number {value!r}",
                    adjustment_id=adjustment_id,
                )
        channels_to_change = as_text_list(
            ctx.pick(
                record,
                "channels",
                ["channel_ids", "channel", "渠道"],
                source=source,
                object_id=adjustment_id,
                default=[],
            )
        )
        target_channels = as_text_list(
            ctx.pick(
                record,
                "target_channels",
                ["targets", "new_channels", "目标渠道"],
                source=source,
                object_id=adjustment_id,
                default=[],
            )
        )
        if kind == "set_targets" and not target_channels and channels_to_change:
            target_channels = list(channels_to_change)
            channels_to_change = []
        adjustment = Adjustment(
            adjustment_id=adjustment_id,
            at=as_int(
                ctx.pick(
                    record,
                    "at",
                    ["logical_time", "time", "tick", "逻辑时刻"],
                    source=source,
                    object_id=adjustment_id,
                    default=0,
                ),
                0,
            ),
            kind=kind,
            publication_id=publication_id,
            chapter_nos=sorted(set(chapter_nos)),
            channels=channels_to_change,
            target_channels=target_channels,
            reason=str(
                ctx.pick(
                    record,
                    "reason",
                    ["comment", "note", "原因"],
                    source=source,
                    object_id=adjustment_id,
                    default="",
                )
            ),
            source=source,
        )
        if adjustment.publication_id not in publications:
            ctx.error(
                "ADJUSTMENT_UNKNOWN_PUBLICATION",
                f"adjustment references unknown publication {adjustment.publication_id}",
                adjustment_id=adjustment_id,
            )
            continue
        valid_chapters = {
            chapter.chapter_no for chapter in publications[adjustment.publication_id].chapters
        }
        if any(value not in valid_chapters for value in adjustment.chapter_nos):
            ctx.error(
                "ADJUSTMENT_UNKNOWN_CHAPTER",
                "adjustment references an unknown chapter",
                adjustment_id=adjustment_id,
                chapter_nos=adjustment.chapter_nos,
            )
            continue
        for channel_id in stable_unique([*adjustment.channels, *adjustment.target_channels]):
            if channel_id not in channels:
                ctx.error(
                    "ADJUSTMENT_UNKNOWN_CHANNEL",
                    f"adjustment references unknown channel {channel_id}",
                    adjustment_id=adjustment_id,
                )
        adjustments.append(adjustment)

    tasks.sort(key=lambda item: (item.at, item.task_id, item.pair_key))
    responses.sort(key=lambda item: (item.at, item.event_id, item.pair_key, item.kind))
    adjustments.sort(key=lambda item: (item.at, item.adjustment_id))
    dataset = Dataset(
        channels=channels,
        publications=publications,
        tasks=tasks,
        responses=responses,
        adjustments=adjustments,
        normalization_differences=sorted(
            ctx.normalization,
            key=lambda item: (
                item.get("source_file", ""),
                item.get("object_id", ""),
                item.get("canonical_field", ""),
                item.get("source_field", ""),
            ),
        ),
        errors=ctx.errors,
        source_files=sorted(stable_unique(ctx.source_files)),
        seed=ctx.seed,
    )
    dataset.input_digest = digest(dataset.normalized_manifest())
    return dataset


def load_dataset_json(path: str | Path) -> Dataset:
    """Alias kept for callers that prefer an explicit loader name."""

    return load_dataset(path)
