from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .util import atomic_write_json


DEFAULT_SEED = 20261130


CHANNELS: list[dict[str, Any]] = [
    {
        "channel_id": "READER_APP",
        "name": "自有阅读 App",
        "formats": ["EPUB", "M4B"],
        "regions": ["CN", "US"],
        "currencies": ["CNY", "USD"],
        "max_retries": 2,
        "retry_delay_ticks": 1,
        "timeout_ticks": 4,
        "alternate_channels": ["EBOOK_STORE"],
        "min_price_minor": 0,
        "max_price_minor": 100000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
    {
        "channel_id": "EBOOK_STORE",
        "name": "第三方电子书商店",
        "formats": ["EPUB", "PDF"],
        "regions": ["CN", "US", "GB"],
        "currencies": ["CNY", "USD"],
        "max_retries": 1,
        "retry_delay_ticks": 2,
        "timeout_ticks": 5,
        "alternate_channels": ["READER_APP"],
        "min_price_minor": 100,
        "max_price_minor": 50000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
    {
        "channel_id": "AUDIO_PLATFORM",
        "name": "有声平台",
        "formats": ["M4B", "MP3"],
        "regions": ["CN"],
        "currencies": ["CNY"],
        "max_retries": 0,
        "retry_delay_ticks": 1,
        "timeout_ticks": 3,
        "alternate_channels": ["READER_APP"],
        "min_price_minor": 0,
        "max_price_minor": 30000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
    {
        "channel_id": "LIBRARY",
        "name": "公共图书馆渠道",
        "formats": ["EPUB", "MP3"],
        "regions": ["CN"],
        "currencies": ["CNY"],
        "max_retries": 2,
        "retry_delay_ticks": 2,
        "timeout_ticks": 6,
        "alternate_channels": ["READER_APP"],
        "min_price_minor": 0,
        "max_price_minor": 20000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
    {
        "channel_id": "INTL_STORE",
        "name": "海外电子书商店",
        "formats": ["EPUB", "PDF", "M4B"],
        "regions": ["US", "GB"],
        "currencies": ["USD", "GBP"],
        "max_retries": 1,
        "retry_delay_ticks": 1,
        "timeout_ticks": 4,
        "alternate_channels": ["EBOOK_STORE"],
        "min_price_minor": 0,
        "max_price_minor": 100000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
    {
        "channel_id": "MOBILE_READER",
        "name": "移动阅读联运",
        "formats": ["EPUB", "M4B"],
        "regions": ["CN", "US"],
        "currencies": ["CNY", "USD"],
        "max_retries": 1,
        "retry_delay_ticks": 1,
        "timeout_ticks": 4,
        "alternate_channels": ["READER_APP"],
        "min_price_minor": 0,
        "max_price_minor": 80000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
    {
        "channel_id": "EDU_CHANNEL",
        "name": "教育内容渠道",
        "formats": ["EPUB"],
        "regions": ["CN"],
        "currencies": ["CNY"],
        "max_retries": 0,
        "retry_delay_ticks": 1,
        "timeout_ticks": 3,
        "alternate_channels": [],
        "min_price_minor": 0,
        "max_price_minor": 10000,
        "min_publish_at": 0,
        "max_publish_at": 30,
    },
]


PUBLICATIONS: list[dict[str, Any]] = [
    {
        "publication_id": "PUB-EBOOK-001",
        "title": "分布式系统实践",
        "content_type": "ebook",
        "chapters": [
            {
                "chapter_no": 1,
                "title": "一致性基础",
                "content_format": "EPUB",
                "price_minor": 2999,
                "currency": "CNY",
                "publish_at": 10,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE", "LIBRARY"],
            },
            {
                "chapter_no": 2,
                "title": "复制与分区",
                "content_format": "EPUB",
                "price_minor": 2999,
                "currency": "CNY",
                "publish_at": 11,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE", "LIBRARY"],
            },
            {
                "chapter_no": 3,
                "title": "可观测性",
                "content_format": "EPUB",
                "price_minor": 3299,
                "currency": "CNY",
                "publish_at": 12,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE", "EDU_CHANNEL"],
            },
        ],
    },
    {
        "publication_id": "PUB-AUDIO-002",
        "title": "架构访谈录（有声版）",
        "content_type": "audiobook",
        "chapters": [
            {
                "chapter_no": 1,
                "title": "从单体到服务化",
                "content_format": "M4B",
                "price_minor": 4999,
                "currency": "CNY",
                "publish_at": 13,
                "regions": ["CN"],
                "target_channels": ["AUDIO_PLATFORM", "LIBRARY"],
            },
            {
                "chapter_no": 2,
                "title": "组织与交付",
                "content_format": "M4B",
                "price_minor": 4999,
                "currency": "CNY",
                "publish_at": 14,
                "regions": ["CN"],
                "target_channels": ["AUDIO_PLATFORM", "LIBRARY"],
            },
        ],
    },
    {
        "publication_id": "PUB-SERIAL-003",
        "title": "云原生手记",
        "content_type": "serial",
        "chapters": [
            {
                "chapter_no": 1,
                "title": "容器之前",
                "content_format": "EPUB",
                "price_minor": 199,
                "currency": "CNY",
                "publish_at": 15,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE"],
            },
            {
                "chapter_no": 2,
                "title": "镜像与不可变交付",
                "content_format": "EPUB",
                "price_minor": 199,
                "currency": "CNY",
                "publish_at": 16,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE"],
                "depends_on_chapters": [1],
            },
            {
                "chapter_no": 3,
                "title": "编排的边界",
                "content_format": "EPUB",
                "price_minor": 199,
                "currency": "CNY",
                "publish_at": 17,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE"],
                "depends_on_chapters": [2],
            },
            {
                "chapter_no": 4,
                "title": "运行时治理",
                "content_format": "EPUB",
                "price_minor": 199,
                "currency": "CNY",
                "publish_at": 18,
                "regions": ["CN"],
                "target_channels": ["READER_APP", "EBOOK_STORE"],
                "depends_on_chapters": [3],
            },
        ],
    },
    {
        "publication_id": "PUB-INTL-004",
        "title": "Platform Reliability",
        "content_type": "ebook",
        "chapters": [
            {
                "chapter_no": 1,
                "title": "Failure Is Normal",
                "content_format": "EPUB",
                "price_minor": 999,
                "currency": "USD",
                "publish_at": 19,
                "regions": ["US"],
                "target_channels": ["INTL_STORE", "EBOOK_STORE"],
            },
            {
                "chapter_no": 2,
                "title": "Observable Systems",
                "content_format": "EPUB",
                "price_minor": 999,
                "currency": "USD",
                "publish_at": 20,
                "regions": ["US"],
                "target_channels": ["INTL_STORE", "EBOOK_STORE"],
            },
        ],
    },
]


SCENARIO_OVERRIDES = {
    ("PUB-EBOOK-001", 1, "READER_APP"): "accept_publish_duplicate",
    ("PUB-EBOOK-001", 1, "LIBRARY"): "accept_only",
    ("PUB-EBOOK-001", 2, "EBOOK_STORE"): "reject_retry_publish",
    ("PUB-AUDIO-002", 1, "AUDIO_PLATFORM"): "timeout_all_then_alt",
    ("PUB-AUDIO-002", 1, "LIBRARY"): "accept_only",
    ("PUB-AUDIO-002", 2, "AUDIO_PLATFORM"): "accept_publish",
    ("PUB-AUDIO-002", 2, "LIBRARY"): "timeout_all_then_alt",
    ("PUB-SERIAL-003", 2, "READER_APP"): "accept_only",
    ("PUB-INTL-004", 1, "EBOOK_STORE"): "accept_only",
    ("PUB-INTL-004", 2, "EBOOK_STORE"): "accept_only",
    ("PUB-EBOOK-001", 3, "EDU_CHANNEL"): "reject_retry_publish",
}


SCENARIO_CYCLE = [
    "accept_publish",
    "reject_retry_publish",
    "accept_only",
    "no_response",
    "timeout_all_then_alt",
    "accept_publish_duplicate",
    "timeout_all_then_alt",
    "reject_retry_publish",
]


REJECTION_REASONS = [
    "PRICE_MISMATCH",
    "METADATA_INVALID",
    "REGION_RESTRICTED",
    "CHANNEL_BUSY",
]


class _SampleBuilder:
    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.random = random.Random(seed)
        self.tasks: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []
        self.adjustments: list[dict[str, Any]] = []
        self._event_number = 0
        self._task_number = 0
        self._channel_by_id = {row["channel_id"]: row for row in CHANNELS}
        self._targets = {
            publication["publication_id"]: {
                chapter["chapter_no"]: list(chapter["target_channels"])
                for chapter in publication["chapters"]
            }
            for publication in PUBLICATIONS
        }
        self._chapters = {
            (publication["publication_id"], chapter["chapter_no"]): chapter
            for publication in PUBLICATIONS
            for chapter in publication["chapters"]
        }

    def build(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        pair_index = 0
        for publication in PUBLICATIONS:
            publication_id = publication["publication_id"]
            for chapter in publication["chapters"]:
                chapter_no = chapter["chapter_no"]
                for channel_id in chapter["target_channels"]:
                    task_at = 2 + (pair_index % 7)
                    scenario = SCENARIO_OVERRIDES.get(
                        (publication_id, chapter_no, channel_id),
                        SCENARIO_CYCLE[pair_index % len(SCENARIO_CYCLE)],
                    )
                    task = self._add_task(
                        at=task_at,
                        publication_id=publication_id,
                        chapter_no=chapter_no,
                        channel_id=channel_id,
                    )
                    self._emit_scenario(task, scenario)
                    pair_index += 1

        self._add_adjustments_and_added_tasks()
        self.tasks.sort(key=lambda row: (row["logical_time"], row["task_id"]))
        self.responses.sort(key=lambda row: (row["at"], row["event_id"]))
        self.adjustments.sort(key=lambda row: (row["logical_time"], row["adjustment_id"]))
        return self.tasks, self.responses, self.adjustments

    def _add_task(
        self,
        *,
        at: int,
        publication_id: str,
        chapter_no: int,
        channel_id: str,
    ) -> dict[str, Any]:
        self._task_number += 1
        task_id = f"TASK-{self._task_number:04d}"
        request_id = (
            f"REQ-{publication_id}-C{chapter_no:03d}-{channel_id}-A0"
        )
        task = {
            "task_id": task_id,
            "book_id": publication_id,
            "seq": chapter_no,
            "channel": channel_id,
            "logical_time": at,
            "request_id": request_id,
        }
        self.tasks.append(task)
        return task

    def _emit(
        self,
        task: dict[str, Any],
        *,
        kind: str,
        at: int,
        request_id: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        self._event_number += 1
        event = {
            "event_id": f"EVT-{self._event_number:05d}",
            "request_id": request_id or task["request_id"],
            "book_id": task["book_id"],
            "chapter_index": task["seq"],
            "channel": task["channel"],
            "status": kind,
            "at": at,
            "receipt_id": f"RCPT-{self._event_number:05d}",
        }
        if reason:
            event["reason"] = reason
        self.responses.append(event)
        return event

    def _reason(self) -> str:
        return self.random.choice(REJECTION_REASONS)

    def _emit_accepted_published(
        self,
        task: dict[str, Any],
        *,
        request_id: str,
        start_at: int,
        duplicate: bool = False,
    ) -> None:
        accepted = self._emit(
            task, kind="accepted", at=start_at, request_id=request_id
        )
        self._emit(task, kind="published", at=start_at + 1, request_id=request_id)
        if duplicate:
            self._emit(
                task,
                kind="accepted",
                at=start_at + 2,
                request_id=request_id,
            )
            self._emit(
                task,
                kind="published",
                at=start_at + 3,
                request_id=request_id,
            )

    def _emit_scenario(self, task: dict[str, Any], scenario: str) -> None:
        channel = self._channel_by_id[task["channel"]]
        chapter = self._chapters[(task["book_id"], task["seq"])]
        if (
            chapter["content_format"] not in channel["formats"]
            or chapter["currency"] not in channel["currencies"]
            or not all(
                region in channel["regions"] for region in chapter["regions"]
            )
            or not (
                channel["min_price_minor"]
                <= chapter["price_minor"]
                <= channel["max_price_minor"]
            )
            or not (
                channel["min_publish_at"]
                <= chapter["publish_at"]
                <= channel["max_publish_at"]
            )
        ):
            return
        max_retries = int(channel["max_retries"])
        delay = int(channel["retry_delay_ticks"])
        if scenario == "accept_publish":
            self._emit_accepted_published(
                task, request_id=task["request_id"], start_at=task["logical_time"] + 1
            )
            return
        if scenario == "accept_publish_duplicate":
            self._emit_accepted_published(
                task,
                request_id=task["request_id"],
                start_at=task["logical_time"] + 1,
                duplicate=True,
            )
            return
        if scenario == "accept_only":
            self._emit(
                task,
                kind="accepted",
                at=task["logical_time"] + 1,
                request_id=task["request_id"],
            )
            return
        if scenario == "no_response":
            return
        if scenario in {"reject_retry_publish", "reject_all_then_alt"}:
            first_at = task["logical_time"] + 1
            request_id = task["request_id"]
            kind = "rejected"
            current_at = first_at
            self._emit(
                task,
                kind=kind,
                at=current_at,
                request_id=request_id,
                reason=self._reason(),
            )
            for retry_no in range(1, max_retries + 1):
                request_id = f"{task['request_id']}-R{retry_no}"
                current_at = current_at + delay + 1
                if scenario == "reject_retry_publish":
                    self._emit_accepted_published(
                        task,
                        request_id=request_id,
                        start_at=current_at,
                    )
                    return
                self._emit(
                    task,
                    kind="rejected",
                    at=current_at,
                    request_id=request_id,
                    reason=self._reason(),
                )
            self._emit_alternate_if_available(task, base_at=current_at, delay=delay)
            return
        if scenario in {"timeout_all_then_alt", "timeout_alt"}:
            current_at = task["logical_time"] + 1
            request_id = task["request_id"]
            self._emit(
                task,
                kind="timed_out",
                at=current_at,
                request_id=request_id,
                reason="RESPONSE_TIMEOUT",
            )
            for retry_no in range(1, max_retries + 1):
                request_id = f"{task['request_id']}-R{retry_no}"
                current_at = current_at + delay + 1
                self._emit(
                    task,
                    kind="timed_out",
                    at=current_at,
                    request_id=request_id,
                    reason="RESPONSE_TIMEOUT",
                )
            self._emit_alternate_if_available(task, base_at=current_at, delay=delay)

    def _emit_alternate_if_available(
        self,
        task: dict[str, Any],
        *,
        base_at: int,
        delay: int,
    ) -> None:
        source_channel = self._channel_by_id[task["channel"]]
        chapter = self._chapters[(task["book_id"], task["seq"])]
        initial_targets = self._targets[task["book_id"]][task["seq"]]
        for alternate_id in source_channel["alternate_channels"]:
            alternate = self._channel_by_id.get(alternate_id)
            if alternate is None:
                continue
            if alternate_id in initial_targets:
                continue
            if chapter["content_format"] not in alternate["formats"]:
                continue
            if not all(region in alternate["regions"] for region in chapter["regions"]):
                continue
            if chapter["currency"] not in alternate["currencies"]:
                continue
            if not (
                alternate["min_price_minor"]
                <= chapter["price_minor"]
                <= alternate["max_price_minor"]
            ):
                continue
            if not (
                alternate["min_publish_at"]
                <= chapter["publish_at"]
                <= alternate["max_publish_at"]
            ):
                continue
            alt_request_id = f"{task['request_id']}-ALT-{alternate_id}"
            alternate_task = {
                **task,
                "channel": alternate_id,
                "request_id": alt_request_id,
            }
            self._emit_accepted_published(
                alternate_task,
                request_id=alt_request_id,
                start_at=base_at + delay + 1,
            )
            return

    def _add_adjustments_and_added_tasks(self) -> None:
        self.adjustments.extend(
            [
                {
                    "adjustment_id": "ADJ-0001",
                    "logical_time": 10,
                    "kind": "add_channels",
                    "publication": "PUB-AUDIO-002",
                    "chapter_nos": [1],
                    "channels": ["MOBILE_READER"],
                    "reason": "运营增加移动联运渠道",
                },
                {
                    "adjustment_id": "ADJ-0002",
                    "logical_time": 10,
                    "kind": "add_channels",
                    "publication": "PUB-EBOOK-001",
                    "chapter_nos": [2],
                    "channels": ["MOBILE_READER"],
                    "reason": "重点章节增加联运触达",
                },
                {
                    "adjustment_id": "ADJ-0003",
                    "logical_time": 12,
                    "kind": "withdraw_channels",
                    "publication": "PUB-EBOOK-001",
                    "chapter_nos": [1],
                    "channels": ["LIBRARY"],
                    "reason": "图书馆渠道授权暂停",
                },
                {
                    "adjustment_id": "ADJ-0004",
                    "logical_time": 12,
                    "kind": "withdraw_channels",
                    "publication": "PUB-SERIAL-003",
                    "chapter_nos": [2],
                    "channels": ["READER_APP"],
                    "reason": "连载章节调整自有 App 投放",
                },
                {
                    "adjustment_id": "ADJ-0005",
                    "logical_time": 13,
                    "kind": "set_targets",
                    "publication": "PUB-INTL-004",
                    "chapter_nos": [1],
                    "target_channels": ["INTL_STORE", "READER_APP"],
                    "reason": "海外首章切换主渠道",
                },
                {
                    "adjustment_id": "ADJ-0006",
                    "logical_time": 14,
                    "kind": "add_channels",
                    "publication": "PUB-EBOOK-001",
                    "chapter_nos": [3],
                    "channels": ["MOBILE_READER"],
                    "reason": "补录联运渠道但暂不下发",
                },
            ]
        )
        for publication_id, chapter_no in [
            ("PUB-AUDIO-002", 1),
            ("PUB-EBOOK-001", 2),
        ]:
            task = self._add_task(
                at=11,
                publication_id=publication_id,
                chapter_no=chapter_no,
                channel_id="MOBILE_READER",
            )
            self._emit_accepted_published(
                task,
                request_id=task["request_id"],
                start_at=12,
            )


def generate_sample(
    output_dir: str | Path,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    builder = _SampleBuilder(seed)
    tasks, responses, adjustments = builder.build()

    channels_doc = {
        "seed": seed,
        "schema_version": "channel-catalog/v1",
        "generated_by": "content_distribution.generator",
        "channels": CHANNELS,
    }
    publication_doc = {
        "seed": seed,
        "schema_version": "publication-catalog/v2",
        "generated_by": "content_distribution.generator",
        "publications": [
            {
                "pub_id": publication["publication_id"],
                "title": publication["title"],
                "type": publication["content_type"],
                "chapters": [
                    {
                        "chapter_index": chapter["chapter_no"],
                        "title": chapter["title"],
                        "format": chapter["content_format"],
                        "price": {
                            "amount": chapter["price_minor"],
                            "currency": chapter["currency"],
                        },
                        "release_at": chapter["publish_at"],
                        "regions": chapter["regions"],
                        "channels": chapter["target_channels"],
                        **(
                            {"depends_on": chapter["depends_on_chapters"]}
                            if chapter.get("depends_on_chapters")
                            else {}
                        ),
                    }
                    for chapter in publication["chapters"]
                ],
            }
            for publication in PUBLICATIONS
        ],
    }
    task_doc = {
        "seed": seed,
        "schema_version": "distribution-task-stream/v1",
        "tasks": tasks,
    }
    response_doc = {
        "seed": seed,
        "schema_version": "channel-response-events/v1",
        "responses": responses,
    }
    adjustment_doc = {
        "seed": seed,
        "schema_version": "editor-adjustments/v1",
        "adjustments": adjustments,
    }

    atomic_write_json(root / "channels.json", channels_doc)
    atomic_write_json(root / "publications.json", publication_doc)
    atomic_write_json(root / "tasks.json", task_doc)
    atomic_write_json(root / "responses.json", response_doc)
    atomic_write_json(root / "adjustments.json", adjustment_doc)
    return {
        "seed": seed,
        "files": [
            "channels.json",
            "publications.json",
            "tasks.json",
            "responses.json",
            "adjustments.json",
        ],
        "task_count": len(tasks),
        "response_count": len(responses),
        "adjustment_count": len(adjustments),
    }
