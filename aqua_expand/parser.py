from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .codec import (
    as_int,
    decode_content,
    first_present,
    normalize_identifier,
    pad_to,
    read_content_file,
)
from .errors import InputError
from .model import (
    InputSet,
    Snapshot,
    SourceBlock,
    SourceLayout,
    SourceStripe,
    WriteOperation,
)


def load_json(path: str | Path) -> Any:
    file_path = Path(path)
    try:
        with file_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise InputError(f"cannot read JSON file {file_path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON in {file_path}: {exc}") from exc


def parse_inputs(
    layout_path: str | Path,
    snapshots_path: str | Path | None = None,
    writes_path: str | Path | None = None,
) -> InputSet:
    layout_payload = load_json(layout_path)
    base_dir = Path(layout_path).resolve().parent

    layout_payload, inline_snapshots, inline_writes = _unwrap_layout(layout_payload)
    snapshot_payload = (
        load_json(snapshots_path) if snapshots_path is not None else inline_snapshots
    )
    write_payload = load_json(writes_path) if writes_path is not None else inline_writes

    snapshots = parse_snapshots(snapshot_payload)
    writes_base = (
        Path(writes_path).resolve().parent
        if writes_path is not None
        else base_dir
    )
    writes = parse_writes(write_payload, base_dir=writes_base)
    layout = parse_layout(layout_payload, base_dir=base_dir)
    return InputSet(layout=layout, snapshots=snapshots, writes=writes)


def _unwrap_layout(payload: Any) -> tuple[dict[str, Any], Any, Any]:
    if not isinstance(payload, dict):
        raise InputError("layout root must be a JSON object")
    if isinstance(payload.get("layout"), dict):
        outer = payload
        inner = dict(payload["layout"])
        for key in ("volume_id", "layout_version", "volume"):
            if key not in inner and key in outer:
                inner[key] = outer[key]
        return (
            inner,
            outer.get("snapshots", inner.get("snapshots")),
            outer.get("writes", outer.get("active_writes", inner.get("writes"))),
        )
    return (
        payload,
        payload.get("snapshots"),
        payload.get("writes", payload.get("active_writes")),
    )


def _extract_layout_version(payload: dict[str, Any]) -> int:
    value = first_present(
        payload,
        ("layout_version", "version", "layoutVersion", "layout_revision"),
        default=1,
    )
    version = as_int(value, "layout_version")
    if version < 0:
        raise InputError("layout_version cannot be negative")
    return version


def _extract_target_version(payload: dict[str, Any], source_version: int) -> int:
    value = first_present(
        payload,
        ("target_layout_version", "new_layout_version", "next_layout_version"),
        default=source_version + 1,
    )
    target = as_int(value, "target_layout_version")
    if target <= source_version:
        raise InputError("target layout version must be greater than source version")
    return target


def _extract_disks(payload: dict[str, Any]) -> tuple[int, int]:
    disk_list = payload.get("disks")
    existing_value = first_present(
        payload,
        (
            "disk_count",
            "existing_disk_count",
            "old_disk_count",
            "existing_disks",
            "old_disks",
            "num_disks",
        ),
    )
    if existing_value is None and isinstance(disk_list, list):
        existing = len(disk_list)
    elif existing_value is None:
        existing = 0
    else:
        existing = as_int(existing_value, "disk_count")

    total_value = first_present(
        payload,
        ("new_disk_count", "target_disk_count", "expanded_disk_count"),
    )
    added_value = first_present(
        payload, ("added_disks", "add_disks", "new_disks", "expansion_disks")
    )

    if added_value is not None:
        added = as_int(added_value, "added_disks")
    elif total_value is not None:
        total = as_int(total_value, "new_disk_count")
        if existing <= 0:
            raise InputError("disk_count is required when new_disk_count is used")
        if total > existing:
            added = total - existing
        elif total > 0:
            added = total
        else:
            raise InputError("new_disk_count must be positive")
    else:
        added = 1

    if existing <= 0:
        existing = _infer_disk_count(payload)
    if existing < 2:
        raise InputError("at least two source disks are required")
    if added <= 0:
        raise InputError("expansion must add at least one disk")
    return existing, added


def _infer_disk_count(payload: dict[str, Any]) -> int:
    stripes = payload.get("stripes", payload.get("stripes_layout", []))
    if isinstance(stripes, dict):
        stripes = list(stripes.values())
    max_disk = -1
    for stripe in stripes if isinstance(stripes, list) else []:
        if not isinstance(stripe, dict):
            continue
        disks = stripe.get("disk_ids", stripe.get("disks"))
        if isinstance(disks, list):
            for disk in disks:
                try:
                    max_disk = max(max_disk, int(disk))
                except (TypeError, ValueError):
                    pass
        for raw in stripe.get("data_blocks", stripe.get("data", [])) or []:
            if isinstance(raw, dict) and first_present(raw, ("disk_id", "disk")) is not None:
                max_disk = max(
                    max_disk,
                    as_int(first_present(raw, ("disk_id", "disk")), "disk_id"),
                )
        parity = stripe.get("parity_block", stripe.get("parity"))
        if isinstance(parity, dict):
            disk = first_present(parity, ("disk_id", "disk"))
            if disk is not None:
                max_disk = max(max_disk, as_int(disk, "parity disk_id"))
    return max_disk + 1 if max_disk >= 0 else 0


def _block_store(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("block_data", "block_store", "blocks_data", "blocks"):
        value = payload.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, list):
            return {
                str(item["block_id"]): item
                for item in value
                if isinstance(item, dict)
                and ("block_id" in item or "id" in item)
            }
    return {}


def _merge_reference(raw: Any, index: int, store: dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, (str, int)):
        identifier = str(raw)
        if identifier in store:
            stored = store[identifier]
            if isinstance(stored, dict):
                merged = dict(stored)
                merged.setdefault("block_id", identifier)
                return merged
            return {"block_id": identifier, "content": stored}
        return {"block_id": identifier}
    raise InputError(f"block at index {index} must be an object or reference")


def _decode_pair(
    raw: dict[str, Any],
    *,
    base_dir: Path,
    default_length: int,
) -> tuple[bytes, bytes, int]:
    expected_value = first_present(
        raw, ("expected_hex", "correct_hex", "canonical_hex")
    )
    canonical_value = first_present(
        raw,
        (
            "content_hex",
            "data_hex",
            "hex",
            "content_b64",
            "data_b64",
            "content",
            "data",
            "value",
        ),
    )
    encoding = None
    if any(key in raw for key in ("content_hex", "data_hex", "hex")):
        source_value = canonical_value
        encoding = "hex"
    elif any(key in raw for key in ("content_b64", "data_b64")):
        source_value = canonical_value
        encoding = "base64"
    elif isinstance(canonical_value, str) and raw.get("encoding") in ("hex", "base64"):
        source_value = canonical_value
        encoding = raw["encoding"]
    else:
        source_value = canonical_value

    if expected_value is not None:
        canonical = decode_content(expected_value, encoding="hex")
    elif source_value is not None:
        canonical = decode_content(source_value, encoding=encoding, base_dir=base_dir)
    elif first_present(raw, ("content_file", "data_file", "file", "path")) is not None:
        canonical = read_content_file(
            first_present(raw, ("content_file", "data_file", "file", "path")),
            base_dir,
        )
    else:
        canonical = b""

    stored_value = first_present(
        raw, ("stored_hex", "actual_hex", "faulty_hex", "corrupt_hex")
    )
    if stored_value is not None:
        stored = decode_content(stored_value, encoding="hex")
    elif expected_value is not None and canonical_value is not None:
        stored = decode_content(source_value, encoding=encoding, base_dir=base_dir)
    elif raw.get("corrupt") or raw.get("fault"):
        stored = bytes([canonical[0] ^ 0x5A]) + canonical[1:] if canonical else b"\x5a"
    else:
        stored = canonical

    explicit_length = first_present(raw, ("length", "size", "block_length"))
    if explicit_length is not None:
        length = as_int(explicit_length, "block length")
        if length < 0:
            raise InputError("block length cannot be negative")
    elif canonical or stored:
        length = max(len(canonical), len(stored))
    else:
        length = default_length
    if length <= 0:
        raise InputError("block length must be positive")
    if raw.get("missing") and stored_value is None and not raw.get("corrupt"):
        stored = b"\x00" * length
    return pad_to(canonical, length), pad_to(stored, length), length


def _parse_block(
    raw: Any,
    *,
    index: int,
    stripe_id: int | str,
    role: str,
    position: int,
    disk_id: int,
    store: dict[str, Any],
    base_dir: Path,
    chunk_size: int,
    parity_offset: int,
) -> SourceBlock:
    block = _merge_reference(raw, index, store)
    block_id = str(
        first_present(
            block,
            ("block_id", "id", "chunk_id", "name"),
            default=f"s{stripe_id}-{'p' if role == 'parity' else f'd{position}'}",
        )
    )
    logical_offset = as_int(
        first_present(
            block,
            ("logical_offset", "offset", "logical_start", "lba"),
            default=parity_offset,
        ),
        "logical_offset",
    )
    canonical, stored, length = _decode_pair(
        block, base_dir=base_dir, default_length=chunk_size
    )
    missing = bool(block.get("missing", False))
    content_keys = (
        "expected_hex",
        "correct_hex",
        "canonical_hex",
        "content_hex",
        "data_hex",
        "hex",
        "content_b64",
        "data_b64",
        "content",
        "data",
        "value",
        "content_file",
        "data_file",
        "file",
        "path",
    )
    metadata = dict(block)
    metadata["canonical_content_present"] = any(
        key in block and block[key] is not None for key in content_keys
    )
    if role == "parity" and "logical_offset" not in block and "offset" not in block:
        logical_offset = parity_offset
    return SourceBlock(
        block_id=block_id,
        stripe_id=stripe_id,
        role=role,
        position=position,
        disk_id=disk_id,
        logical_offset=logical_offset,
        length=length,
        canonical_original=canonical,
        stored_original=stored,
        missing=missing,
        metadata=metadata,
    )


def parse_layout(payload: dict[str, Any], base_dir: Path | None = None) -> SourceLayout:
    if not isinstance(payload, dict):
        raise InputError("layout root must be a JSON object")
    base_dir = base_dir or Path.cwd()
    volume_id = first_present(
        payload, ("volume_id", "volume", "volumeId", "id"), default="default-volume"
    )
    source_version = _extract_layout_version(payload)
    target_version = _extract_target_version(payload, source_version)
    existing_disks, added_disks = _extract_disks(payload)

    chunk_size = as_int(
        first_present(payload, ("chunk_size", "block_size", "unit_size"), default=0),
        "chunk_size",
    )
    if chunk_size < 0:
        raise InputError("chunk_size cannot be negative")

    raw_stripes = payload.get("stripes", payload.get("stripes_layout"))
    if isinstance(raw_stripes, dict):
        raw_stripes = [
            {"stripe_id": key, **value} if isinstance(value, dict) else value
            for key, value in raw_stripes.items()
        ]
    if not isinstance(raw_stripes, list) or not raw_stripes:
        raise InputError("layout must contain a non-empty stripes array")

    store = _block_store(payload)
    stripes: list[SourceStripe] = []
    seen_ids: set[int | str] = set()
    max_disk = existing_disks - 1
    max_length = chunk_size
    for stripe_index, raw_stripe in enumerate(raw_stripes):
        if not isinstance(raw_stripe, dict):
            raise InputError(f"stripe at index {stripe_index} must be an object")
        stripe_id = normalize_identifier(
            first_present(
                raw_stripe,
                ("stripe_id", "id", "stripe_index", "index", "number"),
                default=stripe_index,
            ),
            stripe_index,
        )
        if stripe_id in seen_ids:
            raise InputError(f"duplicate stripe_id: {stripe_id!r}")
        seen_ids.add(stripe_id)

        raw_disks = first_present(
            raw_stripe, ("disk_ids", "disks", "disk_order", "physical_disks")
        )
        disk_ids: list[int] = []
        if isinstance(raw_disks, list):
            disk_ids = [
                as_int(disk, "disk_id") for disk in raw_disks
            ]
        stripe_width = as_int(
            first_present(
                raw_stripe,
                ("width", "stripe_width", "disk_count"),
                default=(len(disk_ids) if disk_ids else existing_disks),
            ),
            "stripe width",
        )
        if stripe_width < 2:
            raise InputError(f"stripe {stripe_id!r} width must be at least 2")
        if not disk_ids:
            disk_ids = list(range(stripe_width))
        if len(disk_ids) < stripe_width:
            disk_ids.extend(
                disk for disk in range(stripe_width) if disk not in disk_ids
            )
        disk_ids = disk_ids[:stripe_width]
        max_disk = max(max_disk, max(disk_ids))

        raw_data = first_present(
            raw_stripe, ("data_blocks", "data", "data_chunks", "blocks")
        )
        if isinstance(raw_data, dict):
            raw_data = list(raw_data.values())
        if not isinstance(raw_data, list) or not raw_data:
            raise InputError(f"stripe {stripe_id!r} has no data blocks")

        data_blocks: list[SourceBlock] = []
        for data_index, raw_block in enumerate(raw_data):
            resolved = _merge_reference(raw_block, data_index, store)
            position = as_int(
                first_present(
                    resolved,
                    ("position", "slot", "block_index", "data_index"),
                    default=data_index,
                ),
                "data block position",
            )
            disk_value = first_present(resolved, ("disk_id", "disk"))
            if disk_value is None:
                disk_value = disk_ids[position] if position < len(disk_ids) else position
            disk_id = as_int(disk_value, "data block disk_id")
            block = _parse_block(
                resolved,
                index=data_index,
                stripe_id=stripe_id,
                role="data",
                position=position,
                disk_id=disk_id,
                store=store,
                base_dir=base_dir,
                chunk_size=chunk_size,
                parity_offset=0,
            )
            max_length = max(max_length, block.length)
            data_blocks.append(block)

        parity_raw = first_present(
            raw_stripe,
            ("parity_block", "parity", "checksum_block", "p_block"),
        )
        if parity_raw is None:
            raise InputError(f"stripe {stripe_id!r} is missing its parity block")
        parity_dict = _merge_reference(parity_raw, 0, store)
        parity_position = as_int(
            first_present(
                parity_dict,
                ("position", "slot", "block_index"),
                default=stripe_width - 1,
            ),
            "parity position",
        )
        parity_disk_value = first_present(parity_dict, ("disk_id", "disk"))
        if parity_disk_value is None:
            parity_disk_value = first_present(
                raw_stripe, ("parity_disk_id", "parity_disk")
            )
        if parity_disk_value is None:
            parity_disk_value = (
                disk_ids[parity_position]
                if parity_position < len(disk_ids)
                else parity_position
            )
        parity_disk = as_int(parity_disk_value, "parity disk_id")
        parity_offset = min(block.logical_offset for block in data_blocks)
        parity_block = _parse_block(
            parity_dict,
            index=0,
            stripe_id=stripe_id,
            role="parity",
            position=parity_position,
            disk_id=parity_disk,
            store=store,
            base_dir=base_dir,
            chunk_size=chunk_size or max_length,
            parity_offset=parity_offset,
        )
        max_length = max(max_length, parity_block.length)
        max_disk = max(max_disk, parity_disk)
        stripes.append(
            SourceStripe(
                stripe_id=stripe_id,
                data_blocks=data_blocks,
                parity_block=parity_block,
                width=stripe_width,
                disk_ids=disk_ids,
            )
        )

    if chunk_size <= 0:
        chunk_size = max_length
    if chunk_size <= 0:
        raise InputError("chunk_size could not be determined")
    existing_disks = max(existing_disks, max_disk + 1)
    metadata = {
        "target_layout_version": target_version,
        "faults": payload.get("faults", payload.get("injected_faults", [])),
        "allow_missing": bool(payload.get("allow_missing", False)),
    }
    return SourceLayout(
        volume_id=str(volume_id),
        layout_version=source_version,
        disk_count=existing_disks,
        added_disks=added_disks,
        chunk_size=chunk_size,
        stripes=stripes,
        metadata=metadata,
    )


def _iter_objects(payload: Any, keys: Iterable[str]) -> list[Any]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                if _looks_like_single_object(value):
                    return [value]
                return [
                    {"snapshot_id": item_key, "write_id": item_key, **item}
                    if isinstance(item, dict)
                    else {"snapshot_id": item_key, "write_id": item_key, "content": item}
                    for item_key, item in value.items()
                ]
        return [payload]
    raise InputError("snapshot/write root must be an object or array")


def _looks_like_single_object(value: dict[str, Any]) -> bool:
    markers = {
        "snapshot_id",
        "snap_id",
        "id",
        "start",
        "offset",
        "logical_offset",
        "write_id",
        "content",
        "content_hex",
        "data",
    }
    return any(marker in value for marker in markers)


def parse_snapshots(payload: Any) -> list[Snapshot]:
    entries = _iter_objects(payload, ("snapshots", "snapshot_ranges", "references"))
    snapshots: list[Snapshot] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise InputError(f"snapshot at index {index} must be an object")
        snapshot_id = str(
            first_present(entry, ("snapshot_id", "snap_id", "id"), default=f"snap-{index}")
        )
        start = as_int(
            first_present(
                entry,
                ("start", "offset", "logical_offset", "start_offset", "logical_start"),
            ),
            "snapshot start",
        )
        length_value = first_present(
            entry, ("length", "size", "logical_length", "interval_length")
        )
        end_value = first_present(
            entry,
            ("end", "logical_end", "end_offset", "logical_offset_end"),
        )
        if end_value is not None:
            end = as_int(end_value, "snapshot end")
        elif length_value is not None:
            end = start + as_int(length_value, "snapshot length")
        else:
            raise InputError(f"snapshot {snapshot_id!r} has no end or length")
        if start < 0 or end < start:
            raise InputError(f"snapshot {snapshot_id!r} has an invalid range")
        read_only = bool(
            first_present(entry, ("read_only", "readonly", "ro"), default=True)
        )
        snapshots.append(
            Snapshot(
                snapshot_id=snapshot_id,
                start=start,
                end=end,
                read_only=read_only,
            )
        )
    snapshots.sort(key=lambda item: (item.start, item.end, item.snapshot_id))
    unique: dict[tuple[str, int, int, bool], Snapshot] = {}
    for snapshot in snapshots:
        unique[
            (
                snapshot.snapshot_id,
                snapshot.start,
                snapshot.end,
                snapshot.read_only,
            )
        ] = snapshot
    return sorted(
        unique.values(),
        key=lambda item: (item.start, item.end, item.snapshot_id),
    )


def parse_writes(
    payload: Any, base_dir: Path | None = None
) -> list[WriteOperation]:
    if payload is None:
        return []
    if isinstance(payload, dict) and not any(
        key in payload
        for key in (
            "writes",
            "pending_writes",
            "active_writes",
            "write_log",
            "positions",
            "write_positions",
            "active_write_positions",
        )
    ):
        if any(
            key in payload
            for key in ("logical_offset", "offset", "content_hex", "data_hex")
        ):
            payload = [payload]
    entries = _iter_objects(
        payload,
        (
            "writes",
            "pending_writes",
            "active_writes",
            "write_log",
            "positions",
            "write_positions",
            "active_write_positions",
        ),
    )
    writes: list[WriteOperation] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise InputError(f"write at index {index} must be an object")
        write_id = str(
            first_present(entry, ("write_id", "id", "position_id"), default=f"write-{index}")
        )
        offset = as_int(
            first_present(
                entry,
                (
                    "logical_offset",
                    "offset",
                    "start",
                    "active_write_offset",
                    "write_position",
                    "active_write_position",
                ),
            ),
            "write logical_offset",
        )
        content_value = first_present(
            entry,
            (
                "content_hex",
                "data_hex",
                "hex",
                "content_b64",
                "data_b64",
                "content",
                "data",
                "value",
            ),
        )
        content_missing = False
        if content_value is None and first_present(
            entry, ("content_file", "data_file", "file", "path")
        ):
            content = read_content_file(
                first_present(entry, ("content_file", "data_file", "file", "path")),
                base_dir,
            )
        elif content_value is None:
            content = b""
            content_missing = True
        else:
            if any(key in entry for key in ("content_hex", "data_hex", "hex")):
                encoding = "hex"
            elif any(key in entry for key in ("content_b64", "data_b64")):
                encoding = "base64"
            else:
                encoding = entry.get("encoding")
            content = decode_content(content_value, encoding=encoding)
        length_value = first_present(entry, ("length", "size", "write_length"))
        end_value = first_present(entry, ("end", "logical_end", "end_offset"))
        if end_value is not None:
            length = as_int(end_value, "write end") - offset
        elif length_value is None:
            length = len(content)
        else:
            length = as_int(length_value, "write length")
        if offset < 0 or length < 0:
            raise InputError(f"write {write_id!r} has an invalid range")
        if content_missing:
            content = b""
        elif len(content) < length:
            content = pad_to(content, length)
        elif len(content) > length:
            content = content[:length]
        sequence = as_int(
            first_present(entry, ("sequence", "seq", "order"), default=index),
            "write sequence",
        )
        writes.append(
            WriteOperation(
                write_id=write_id,
                sequence=sequence,
                logical_offset=offset,
                length=length,
                content=content,
                metadata={**entry, "content_missing": content_missing},
            )
        )
    writes.sort(
        key=lambda item: (
            item.sequence,
            item.logical_offset,
            item.write_id,
            item.length,
        )
    )
    return writes

