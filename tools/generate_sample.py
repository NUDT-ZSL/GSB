"""Generate the deterministic local sample corpus used by the acceptance tests."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STORE = DATA / "object_store"
CONFIG = ROOT / "config"
SEED = 20260418


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main() -> None:
    rng = random.Random(SEED)
    base_pages: list[dict[str, Any]] = []
    event_groups: list[dict[str, Any]] = []
    object_records: list[dict[str, Any]] = []
    shard_number = 0

    def page(
        branch: str,
        lineage: str,
        page_id: str,
        *,
        version: int = 1,
        object_id: str | None = None,
        effective_at: int = 0,
        shard: str | None = None,
    ) -> dict[str, Any]:
        nonlocal shard_number
        component = page_id.replace("page-", "").lower()
        object_id = object_id or f"scan-{component}-v{version}"
        if shard is None:
            shard_number += 1
            shard = f"shard-{shard_number:04d}"
        return {
            "object_id": object_id,
            "page_id": page_id,
            "branch": branch,
            "lineage": lineage,
            "version": version,
            "shard": shard,
            "effective_at": effective_at,
            "source_note": f"fixed-seed:{SEED}",
        }

    # A支 has three lineages and enough rows to exercise multi-page traversal.
    for number in range(1, 6):
        base_pages.append(page("A支", "一世", f"page-A-{number:03d}"))
    for number in range(6, 10):
        base_pages.append(page("A支", "二世", f"page-A-{number:03d}"))
    for number in range(10, 12):
        base_pages.append(page("A支", "三世", f"page-A-{number:03d}"))

    # A支二号 is the adjacent branch that must not match the A支 prefix.
    for number in range(1, 4):
        base_pages.append(page("A支二号", "一世", f"page-A2-{number:03d}"))
    for number in range(4, 6):
        base_pages.append(page("A支二号", "二世", f"page-A2-{number:03d}"))

    for number in range(1, 5):
        base_pages.append(page("B支", "一世", f"page-B-{number:03d}"))
    for number in range(5, 8):
        base_pages.append(page("B支", "二世", f"page-B-{number:03d}"))

    for number in range(1, 3):
        base_pages.append(page("北岸陈氏", "长房", f"page-N-{number:03d}"))
    for number in range(3, 5):
        base_pages.append(page("北岸陈氏", "二房", f"page-N-{number:03d}"))

    valid_base = list(base_pages)
    for record in valid_base:
        object_records.append(dict(record))

    # Invalid records coexist with valid records and must be rejected as E_INDEX.
    invalid_pages = [
        {
            "object_id": "scan-b-001-v1",
            "page_id": "page-B-duplicate",
            "branch": "B支",
            "lineage": "一世",
            "version": 1,
            "shard": "shard-invalid-0001",
            "effective_at": 0,
        },
        {
            "object_id": "scan-invalid-empty-branch",
            "page_id": "page-invalid-branch",
            "branch": "   ",
            "lineage": "一世",
            "version": 1,
            "shard": "shard-invalid-0002",
            "effective_at": 0,
        },
        {
            "object_id": "scan-invalid-empty-lineage",
            "page_id": "page-invalid-lineage",
            "branch": "C支",
            "lineage": "",
            "version": 1,
            "shard": "shard-invalid-0003",
            "effective_at": 0,
        },
        {
            "object_id": "scan-invalid-zero-version",
            "page_id": "page-invalid-zero",
            "branch": "C支",
            "lineage": "一世",
            "version": 0,
            "shard": "shard-invalid-0004",
            "effective_at": 0,
        },
        {
            "object_id": "scan-invalid-string-version",
            "page_id": "page-invalid-string",
            "branch": "C支",
            "lineage": "一世",
            "version": "1",
            "shard": "shard-invalid-0005",
            "effective_at": 0,
        },
    ]
    base_pages.extend(invalid_pages)

    def event_page(
        branch: str,
        lineage: str,
        page_id: str,
        *,
        version: int = 1,
        object_id: str | None = None,
        effective_at: int,
    ) -> dict[str, Any]:
        record = page(
            branch,
            lineage,
            page_id,
            version=version,
            object_id=object_id,
            effective_at=effective_at,
        )
        object_records.append(dict(record))
        return record

    snap_2_events = [
        {
            "event_id": "ev-0001",
            "op": "add",
            "page": event_page("A支", "二世", "page-A-012", effective_at=200),
        },
        {
            "event_id": "ev-0002",
            "op": "add",
            "page": event_page("A支", "三世", "page-A-013", effective_at=200),
        },
        {
            "event_id": "ev-0003",
            "op": "replace",
            "page": event_page(
                "A支",
                "二世",
                "page-A-007",
                version=2,
                object_id="scan-a-007-v2",
                effective_at=200,
            ),
        },
        {
            "event_id": "ev-0004",
            "op": "add",
            "page": event_page("A支二号", "一世", "page-A2-006", effective_at=200),
        },
        {
            "event_id": "ev-0005",
            "op": "add",
            "page": event_page("C支", "一世", "page-C-001", effective_at=200),
        },
        {
            "event_id": "ev-0006",
            "op": "add",
            "page": {
                "object_id": "scan-event-invalid-lineage",
                "page_id": "page-event-invalid",
                "branch": "C支",
                "lineage": "  ",
                "version": 1,
                "shard": "shard-invalid-0006",
                "effective_at": 200,
            },
        },
    ]
    event_groups.append(
        {
            "snapshot_id": "snap-0002",
            "logical_time": 200,
            "parent_snapshot": "snap-0001",
            "created_by": "fixed-seed",
            "events": snap_2_events,
        }
    )

    snap_3_events = [
        {
            "event_id": "ev-0101",
            "op": "add",
            "page": event_page("A支", "一世", "page-A-014", effective_at=300),
        },
        {
            "event_id": "ev-0102",
            "op": "add",
            "page": event_page("B支", "一世", "page-B-008", effective_at=300),
        },
        {
            "event_id": "ev-0103",
            "op": "replace",
            "page": event_page(
                "A支",
                "二世",
                "page-A-009",
                version=2,
                object_id="scan-a-009-v2",
                effective_at=300,
            ),
        },
        {
            "event_id": "ev-0104",
            "op": "add",
            "page": {
                "object_id": "scan-event-zero-version",
                "page_id": "page-event-zero",
                "branch": "C支",
                "lineage": "一世",
                "version": 0,
                "shard": "shard-invalid-0007",
                "effective_at": 300,
            },
        },
    ]
    event_groups.append(
        {
            "snapshot_id": "snap-0003",
            "logical_time": 300,
            "parent_snapshot": "snap-0002",
            "created_by": "fixed-seed",
            "events": snap_3_events,
        }
    )

    # Keep a few deterministic ordering shuffles without changing source order
    # semantics inside the base snapshot.
    rng.shuffle(valid_base)
    # Shuffling would change tie-breaking and rejection evidence; restore the
    # original order deliberately and only expose the seed in metadata.
    base_pages = valid_base + invalid_pages

    # Every valid object revision is stored in its own local shard.
    STORE.mkdir(parents=True, exist_ok=True)
    for path in STORE.glob("*.json"):
        path.unlink()
    written_shards: set[str] = set()
    for record in object_records:
        shard = record["shard"]
        if shard in written_shards:
            raise RuntimeError(f"sample shard collision: {shard}")
        written_shards.add(shard)
        _write_json(STORE / f"{shard}.json", {"shard": shard, "records": [record]})
    # A duplicate object can also physically exist in a shard; the index still
    # rejects it because two visible rows in the same lineage are not allowed.
    _write_json(
        STORE / "shard-invalid-0001.json",
        {"shard": "shard-invalid-0001", "records": [invalid_pages[0]]},
    )

    _write_json(
        DATA / "pages.json",
        {
            "seed": SEED,
            "base_snapshot": {
                "snapshot_id": "snap-0001",
                "logical_time": 100,
                "description": "固定种子初始谱页快照",
            },
            "pages": base_pages,
        },
    )
    _write_json(
        DATA / "events.json",
        {
            "seed": SEED,
            "snapshots": event_groups,
        },
    )
    _write_json(
        CONFIG / "traversal.json",
        {
            "base_pages": "data/pages.json",
            "events": "data/events.json",
            "object_store": "data/object_store",
            "db": "var/catalog.db",
            "default_page_size": 4,
            "traversals": [
                {
                    "id": "a-branch-old",
                    "kind": "page",
                    "snapshot": "snap-0001",
                    "prefix": "A支",
                    "page_size": 3,
                },
                {
                    "id": "a-first-lineage",
                    "kind": "scan",
                    "snapshot": "snap-0001",
                    "prefix": "A支/一世",
                    "page_size": 100,
                },
                {
                    "id": "all-pages-old",
                    "kind": "page",
                    "snapshot": "snap-0001",
                    "prefix": "",
                    "page_size": 7,
                },
            ],
        },
    )
    print(f"generated seed={SEED} base_pages={len(base_pages)} object_shards={len(written_shards) + 1}")


if __name__ == "__main__":
    main()
