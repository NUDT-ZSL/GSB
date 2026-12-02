"""Topology registration normalization and conflict detection."""

from __future__ import annotations

from typing import Any

from .validation import IssueCollector


SOURCES = "topology.json"


def _missing(row: dict[str, Any], fields: tuple[str, ...]) -> list[str]:
    return [
        field
        for field in fields
        if field not in row or row[field] is None or row[field] == ""
    ]


def _duplicates(rows: list[dict[str, Any]], key: str) -> set[str]:
    seen: set[str] = set()
    duplicate: set[str] = set()
    for row in rows:
        value = row.get(key)
        if not isinstance(value, str) or not value:
            continue
        if value in seen:
            duplicate.add(value)
        seen.add(value)
    return duplicate


def validate_topology(
    raw: dict[str, Any],
    collector: IssueCollector,
    *,
    source_file: str = SOURCES,
) -> dict[str, Any]:
    """Return normalized registries with per-row usability flags.

    Invalid rows stay in the snapshot and in ``issues`` but are marked
    unusable. Only usable rows are allowed into the propagation graph.
    """
    keys = ("barns", "devices", "links", "individuals", "feed_batches")
    if not isinstance(raw, dict):
        collector.add(
            "E_REQUIRED_FIELD",
            "topology root must be a JSON object",
            source_file=source_file,
            source_locator="$",
            entity_type="topology",
        )
        raw = {}

    registries: dict[str, list[dict[str, Any]]] = {}
    for key in keys:
        value = raw.get(key, [])
        if not isinstance(value, list):
            collector.add(
                "E_REQUIRED_FIELD",
                f"topology.{key} must be an array",
                source_file=source_file,
                source_locator=f"$.{key}",
                field=key,
                entity_type="topology",
            )
            value = []
        registries[key] = [
            dict(row) if isinstance(row, dict) else {"__invalid__": row}
            for row in value
        ]

    id_fields = {
        "barns": "barn_id",
        "devices": "device_id",
        "links": "link_id",
        "individuals": "individual_id",
        "feed_batches": "batch_id",
    }
    required_fields = {
        "barns": ("barn_id", "name", "zone"),
        "devices": ("device_id", "device_type", "barn_id", "link_id"),
        "links": (
            "link_id",
            "barn_id",
            "upstream_device_id",
            "downstream_device_id",
            "capacity_mbps",
        ),
        "individuals": (
            "individual_id",
            "barn_id",
            "reader_device_id",
            "feeder_device_id",
            "link_id",
            "feed_batch_id",
        ),
        "feed_batches": ("batch_id", "barn_id", "scheduled_start", "individual_ids"),
    }

    duplicate_ids: dict[str, set[str]] = {}
    for key in keys:
        duplicate_ids[key] = _duplicates(registries[key], id_fields[key])
        for index, row in enumerate(registries[key]):
            locator = f"$.{key}[{index}]"
            row["_source_file"] = source_file
            row["_source_locator"] = locator
            row["_usable"] = True
            row["_issue_codes"] = []

            missing = _missing(row, required_fields[key])
            if missing:
                row["_usable"] = False
                row["_issue_codes"].append("E_REQUIRED_FIELD")
                collector.add(
                    "E_REQUIRED_FIELD",
                    f"missing required fields: {', '.join(missing)}",
                    source_file=source_file,
                    source_locator=locator,
                    record_id=str(row.get(id_fields[key], "")) or f"row:{index + 1}",
                    entity_type=key,
                    field=",".join(missing),
                )

            identifier = str(row.get(id_fields[key], ""))
            if identifier and identifier in duplicate_ids[key]:
                row["_usable"] = False
                row["_issue_codes"].append("E_DUPLICATE_ID")
                collector.add(
                    "E_DUPLICATE_ID",
                    f"duplicate {id_fields[key]} {identifier!r}",
                    source_file=source_file,
                    source_locator=locator,
                    record_id=identifier,
                    entity_type=key,
                    field=id_fields[key],
                )

    barns = {
        row["barn_id"]: row
        for row in registries["barns"]
        if row.get("barn_id") and row.get("_usable")
    }
    devices = {
        row["device_id"]: row
        for row in registries["devices"]
        if row.get("device_id") and row.get("_usable")
    }
    links = {
        row["link_id"]: row
        for row in registries["links"]
        if row.get("link_id") and row.get("_usable")
    }
    individuals = {
        row["individual_id"]: row
        for row in registries["individuals"]
        if row.get("individual_id") and row.get("_usable")
    }
    batches = {
        row["batch_id"]: row
        for row in registries["feed_batches"]
        if row.get("batch_id") and row.get("_usable")
    }

    def conflict(
        row: dict[str, Any],
        code: str,
        detail: str,
        *,
        entity_type: str,
        field: str,
        related_record: str = "",
    ) -> None:
        row["_usable"] = False
        if code in row["_issue_codes"]:
            return
        row["_issue_codes"].append(code)
        collector.add(
            code,
            detail,
            source_file=source_file,
            source_locator=row["_source_locator"],
            record_id=str(row.get(id_fields[entity_type], "")),
            entity_type=entity_type,
            field=field,
            related_record=related_record,
        )

    # Devices are validated before links are made usable.
    for row in registries["devices"]:
        if not row["_usable"]:
            continue
        barn_id = row["barn_id"]
        link_id = row["link_id"]
        if barn_id not in barns:
            conflict(
                row,
                "E_DANGLING_REF",
                f"device barn {barn_id!r} is not registered",
                entity_type="devices",
                field="barn_id",
                related_record=str(barn_id),
            )
            continue
        if link_id not in links:
            conflict(
                row,
                "E_DANGLING_REF",
                f"device link {link_id!r} is not registered",
                entity_type="devices",
                field="link_id",
                related_record=str(link_id),
            )
            continue
        if links[link_id].get("barn_id") != barn_id:
            conflict(
                row,
                "E_BARN_CONFLICT",
                f"device barn {barn_id!r} conflicts with link {link_id!r} barn "
                f"{links[link_id].get('barn_id')!r}",
                entity_type="devices",
                field="barn_id/link_id",
                related_record=str(link_id),
            )

    # A usable device map now excludes conflicting rows.
    devices = {
        row["device_id"]: row
        for row in registries["devices"]
        if row.get("device_id") and row.get("_usable")
    }

    for row in registries["links"]:
        if not row["_usable"]:
            continue
        barn_id = row["barn_id"]
        upstream = row["upstream_device_id"]
        downstream = row["downstream_device_id"]
        if barn_id not in barns:
            conflict(
                row,
                "E_DANGLING_REF",
                f"link barn {barn_id!r} is not registered",
                entity_type="links",
                field="barn_id",
                related_record=str(barn_id),
            )
            continue
        for field, device_id in (
            ("upstream_device_id", upstream),
            ("downstream_device_id", downstream),
        ):
            if device_id not in devices:
                conflict(
                    row,
                    "E_DANGLING_REF",
                    f"link device {device_id!r} is missing or unusable",
                    entity_type="links",
                    field=field,
                    related_record=str(device_id),
                )
                break
            if devices[device_id].get("barn_id") != barn_id:
                conflict(
                    row,
                    "E_BARN_CONFLICT",
                    f"link barn {barn_id!r} conflicts with device {device_id!r} "
                    f"barn {devices[device_id].get('barn_id')!r}",
                    entity_type="links",
                    field=field,
                    related_record=str(device_id),
                )
                break

    links = {
        row["link_id"]: row
        for row in registries["links"]
        if row.get("link_id") and row.get("_usable")
    }

    # Device and link dependencies can fail transitively. Remove only, never
    # re-enable, until both registries agree on the same usable graph.
    changed = True
    while changed:
        changed = False
        for row in registries["devices"]:
            if not row["_usable"]:
                continue
            link = links.get(row.get("link_id"))
            if link is None:
                conflict(
                    row,
                    "E_DANGLING_REF",
                    f"device link {row.get('link_id')!r} is unusable",
                    entity_type="devices",
                    field="link_id",
                    related_record=str(row.get("link_id")),
                )
                changed = True
            elif link.get("barn_id") != row.get("barn_id"):
                conflict(
                    row,
                    "E_BARN_CONFLICT",
                    f"device barn {row.get('barn_id')!r} conflicts with "
                    f"link barn {link.get('barn_id')!r}",
                    entity_type="devices",
                    field="barn_id",
                    related_record=str(row.get("link_id")),
                )
                changed = True
        if changed:
            devices = {
                row["device_id"]: row
                for row in registries["devices"]
                if row.get("device_id") and row.get("_usable")
            }
        for row in registries["links"]:
            if not row["_usable"]:
                continue
            for field in ("upstream_device_id", "downstream_device_id"):
                if row.get(field) not in devices:
                    conflict(
                        row,
                        "E_DANGLING_REF",
                        f"link {field} {row.get(field)!r} is unusable",
                        entity_type="links",
                        field=field,
                        related_record=str(row.get(field)),
                    )
                    changed = True
                    break
            else:
                for field in ("upstream_device_id", "downstream_device_id"):
                    if devices[row[field]].get("barn_id") != row.get("barn_id"):
                        conflict(
                            row,
                            "E_BARN_CONFLICT",
                            f"link barn {row.get('barn_id')!r} conflicts with "
                            f"device {row[field]!r} barn "
                            f"{devices[row[field]].get('barn_id')!r}",
                            entity_type="links",
                            field=field,
                            related_record=str(row.get(field)),
                        )
                        changed = True
                        break
        if changed:
            links = {
                row["link_id"]: row
                for row in registries["links"]
                if row.get("link_id") and row.get("_usable")
            }

    for row in registries["individuals"]:
        if not row["_usable"]:
            continue
        expected_barn = row["barn_id"]
        if expected_barn not in barns:
            conflict(
                row,
                "E_DANGLING_REF",
                f"individual barn {expected_barn!r} is not registered",
                entity_type="individuals",
                field="barn_id",
                related_record=str(expected_barn),
            )
            continue
        refs = (
            ("reader_device_id", "device", row["reader_device_id"], devices),
            ("feeder_device_id", "device", row["feeder_device_id"], devices),
            ("link_id", "link", row["link_id"], links),
            ("feed_batch_id", "batch", row["feed_batch_id"], batches),
        )
        for field, kind, value, registry in refs:
            if value not in registry:
                conflict(
                    row,
                    "E_DANGLING_REF",
                    f"individual {field} {value!r} is missing or unusable",
                    entity_type="individuals",
                    field=field,
                    related_record=str(value),
                )
                break
            if kind in {"device", "link"}:
                related_barn = registry[value].get("barn_id")
                if related_barn != expected_barn:
                    conflict(
                        row,
                        "E_BARN_CONFLICT",
                        f"individual barn {expected_barn!r} conflicts with "
                        f"{kind} {value!r} barn {related_barn!r}",
                        entity_type="individuals",
                        field=field,
                        related_record=str(value),
                    )
                    break
            if kind == "batch" and registry[value].get("barn_id") != expected_barn:
                conflict(
                    row,
                    "E_BARN_CONFLICT",
                    f"individual barn {expected_barn!r} conflicts with batch "
                    f"{value!r} barn {registry[value].get('barn_id')!r}",
                    entity_type="individuals",
                    field=field,
                    related_record=str(value),
                )
                break

    individuals = {
        row["individual_id"]: row
        for row in registries["individuals"]
        if row.get("individual_id") and row.get("_usable")
    }

    for row in registries["feed_batches"]:
        if not row["_usable"]:
            continue
        barn_id = row["barn_id"]
        member_ids = row.get("individual_ids")
        if barn_id not in barns:
            conflict(
                row,
                "E_DANGLING_REF",
                f"batch barn {barn_id!r} is not registered",
                entity_type="feed_batches",
                field="barn_id",
                related_record=str(barn_id),
            )
            continue
        if not isinstance(member_ids, list) or not member_ids:
            conflict(
                row,
                "E_REQUIRED_FIELD",
                "feed batch individual_ids must be a non-empty array",
                entity_type="feed_batches",
                field="individual_ids",
            )
            continue
        for individual_id in member_ids:
            if individual_id not in individuals:
                conflict(
                    row,
                    "E_DANGLING_REF",
                    f"batch member {individual_id!r} is missing or unusable",
                    entity_type="feed_batches",
                    field="individual_ids",
                    related_record=str(individual_id),
                )
                break
            if individuals[individual_id].get("barn_id") != barn_id:
                conflict(
                    row,
                    "E_BARN_CONFLICT",
                    f"batch barn {barn_id!r} conflicts with individual "
                    f"{individual_id!r} barn "
                    f"{individuals[individual_id].get('barn_id')!r}",
                    entity_type="feed_batches",
                    field="barn_id",
                    related_record=str(individual_id),
                )
                break

    batches = {
        row["batch_id"]: row
        for row in registries["feed_batches"]
        if row.get("batch_id") and row.get("_usable")
    }

    # Individual and batch ownership is also cyclic. Resolve it to a fixed
    # point after the initial checks.
    changed = True
    while changed:
        changed = False
        for row in registries["individuals"]:
            if not row["_usable"]:
                continue
            batch = batches.get(row.get("feed_batch_id"))
            if batch is None:
                conflict(
                    row,
                    "E_DANGLING_REF",
                    f"individual batch {row.get('feed_batch_id')!r} is unusable",
                    entity_type="individuals",
                    field="feed_batch_id",
                    related_record=str(row.get("feed_batch_id")),
                )
                changed = True
            elif batch.get("barn_id") != row.get("barn_id"):
                conflict(
                    row,
                    "E_BARN_CONFLICT",
                    f"individual barn {row.get('barn_id')!r} conflicts with "
                    f"batch barn {batch.get('barn_id')!r}",
                    entity_type="individuals",
                    field="feed_batch_id",
                    related_record=str(row.get("feed_batch_id")),
                )
                changed = True
        if changed:
            individuals = {
                row["individual_id"]: row
                for row in registries["individuals"]
                if row.get("individual_id") and row.get("_usable")
            }
        for row in registries["feed_batches"]:
            if not row["_usable"]:
                continue
            member_ids = row.get("individual_ids")
            if not isinstance(member_ids, list):
                continue
            for individual_id in member_ids:
                if individual_id not in individuals:
                    conflict(
                        row,
                        "E_DANGLING_REF",
                        f"batch member {individual_id!r} is unusable",
                        entity_type="feed_batches",
                        field="individual_ids",
                        related_record=str(individual_id),
                    )
                    changed = True
                    break
                if individuals[individual_id].get("barn_id") != row.get("barn_id"):
                    conflict(
                        row,
                        "E_BARN_CONFLICT",
                        f"batch barn {row.get('barn_id')!r} conflicts with "
                        f"individual {individual_id!r} barn "
                        f"{individuals[individual_id].get('barn_id')!r}",
                        entity_type="feed_batches",
                        field="barn_id",
                        related_record=str(individual_id),
                    )
                    changed = True
                    break
        if changed:
            batches = {
                row["batch_id"]: row
                for row in registries["feed_batches"]
                if row.get("batch_id") and row.get("_usable")
            }

    return {
        "raw": raw,
        "registries": registries,
        "barns": barns,
        "devices": devices,
        "links": links,
        "individuals": individuals,
        "feed_batches": batches,
    }
